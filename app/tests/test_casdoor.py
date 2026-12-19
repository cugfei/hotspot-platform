# coding=utf-8
"""Casdoor 统一登录单元测试（不访问真实网络）。"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import inspect
import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import auth as auth_api
from app.api import casdoor as casdoor_api
from app.core.database import get_db
from app.models import (
    Base,
    CasdoorExchangeCode,
    LoginLog,
    User,
    UserSession,
    migrate_user_wechat_columns,
)
from app.services import casdoor_service as svc_mod
from app.services.casdoor_service import (
    CasdoorConfig,
    CasdoorError,
    CasdoorForbidden,
    CasdoorService,
    map_casdoor_user,
    sanitize_next,
)

BINDING_COOKIE = casdoor_api.BINDING_COOKIE_NAME


def _make_config(**overrides) -> CasdoorConfig:
    base = dict(
        enabled=True,
        endpoint="https://sso.example.com",
        client_id="test-client",
        client_secret="test-secret",
        organization="built-in",
        application="hotspot-platform",
        redirect_uri="http://localhost:8000/api/auth/casdoor/callback",
        scopes="openid profile email",
        state_secret="unit-test-state-secret",
        super_admin_users=frozenset({"admin"}),
    )
    base.update(overrides)
    return CasdoorConfig(**base)


def _fake_discovery() -> dict:
    return {
        "issuer": "https://sso.example.com",
        "authorization_endpoint": "https://sso.example.com/login/oauth/authorize",
        "token_endpoint": "https://sso.example.com/api/login/oauth/access_token",
        "userinfo_endpoint": "https://sso.example.com/api/userinfo",
        "jwks_uri": "https://sso.example.com/.well-known/jwks",
        "end_session_endpoint": "https://sso.example.com/api/logout",
    }


@pytest.fixture(scope="module")
def rsa_key():
    return RSAKey.generate_key(2048, parameters={"kid": "test-key"})


def _sign_id_token(key: RSAKey, claims: dict) -> str:
    return jwt.encode({"alg": "RS256", "kid": "test-key"}, claims, key)


def _claims(**overrides) -> dict:
    now = int(time.time())
    base = {
        "iss": "https://sso.example.com",
        "aud": ["test-client"],
        "sub": "sub-1",
        "owner": "built-in",
        "name": "admin",
        "displayName": "Admin",
        "email": "admin@example.com",
        "isAdmin": True,
        "isForbidden": False,
        "nonce": "n-1",
        "iat": now,
        "nbf": now,
        "exp": now + 300,
    }
    base.update(overrides)
    return base


def _userinfo(**overrides) -> dict:
    base = {
        "sub": "sub-1",
        "preferred_username": "admin",
        "name": "Admin",
        "email": "admin@example.com",
        "picture": "https://example.com/a.png",
    }
    base.update(overrides)
    return base


# ---------- 基础工具 ----------


def test_sanitize_next_blocks_open_redirect():
    assert sanitize_next("/hotspots?x=1") == "/hotspots?x=1"
    assert sanitize_next("https://evil.com") == "/"
    assert sanitize_next("//evil.com") == "/"
    assert sanitize_next("/\\evil.com") == "/"
    assert sanitize_next("") == "/"


def test_state_cookie_roundtrip_and_tamper():
    svc = CasdoorService(_make_config())
    cookie, payload = svc.create_state_cookie(next_path="/abc", remember_me=True)
    decoded = svc.verify_state_cookie(cookie)
    assert decoded["state"] == payload["state"]
    assert decoded["code_verifier"] == payload["code_verifier"]
    assert decoded["bind"] == payload["bind"]
    assert decoded["next"] == "/abc"
    assert decoded["remember_me"] is True

    with pytest.raises(CasdoorError):
        svc.verify_state_cookie(cookie + "x")
    with pytest.raises(CasdoorError):
        svc.verify_state_cookie("garbage")


def test_pkce_challenge_is_s256():
    verifier = "abc123"
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert svc_mod._pkce_challenge(verifier) == expected


# ---------- id_token 校验 ----------


def _service_with_keys(monkeypatch, rsa_key: RSAKey) -> CasdoorService:
    svc = CasdoorService(_make_config())
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    monkeypatch.setattr(svc, "get_jwks", lambda force=False: {"keys": [rsa_key.as_dict(private=False)]})
    return svc


def test_validate_id_token_ok_with_clock_skew(monkeypatch, rsa_key):
    svc = _service_with_keys(monkeypatch, rsa_key)
    now = int(time.time())
    token = _sign_id_token(rsa_key, _claims(nbf=now + 5, iat=now + 5, nonce="n-1"))
    claims = svc.validate_id_token(token, nonce="n-1")
    assert claims["sub"] == "sub-1"
    assert claims["isAdmin"] is True


def test_validate_id_token_rejects_bad_aud_and_signature(monkeypatch, rsa_key):
    svc = _service_with_keys(monkeypatch, rsa_key)
    bad_aud = _sign_id_token(rsa_key, _claims(aud=["other-client"]))
    with pytest.raises(CasdoorError):
        svc.validate_id_token(bad_aud, nonce="n-1")

    other_key = RSAKey.generate_key(2048, parameters={"kid": "test-key"})
    bad_sig = _sign_id_token(other_key, _claims())
    with pytest.raises(CasdoorError):
        svc.validate_id_token(bad_sig, nonce="n-1")

    expired = _sign_id_token(rsa_key, _claims(exp=int(time.time()) - 3600))
    with pytest.raises(CasdoorError):
        svc.validate_id_token(expired, nonce="n-1")


def test_validate_id_token_rejects_nonce_mismatch(monkeypatch, rsa_key):
    svc = _service_with_keys(monkeypatch, rsa_key)
    token = _sign_id_token(rsa_key, _claims(nonce="n-1"))
    with pytest.raises(CasdoorError):
        svc.validate_id_token(token, nonce="different")


def test_validate_id_token_rejects_missing_nonce(monkeypatch, rsa_key):
    svc = _service_with_keys(monkeypatch, rsa_key)
    claims = _claims()
    claims.pop("nonce")
    token = _sign_id_token(rsa_key, claims)
    with pytest.raises(CasdoorError):
        svc.validate_id_token(token, nonce="n-1")


# ---------- 用户映射 ----------


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[User.__table__, UserSession.__table__, LoginLog.__table__, CasdoorExchangeCode.__table__],
    )
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        yield db
    finally:
        db.close()


def test_map_user_creates_admin_when_whitelisted(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    user = map_casdoor_user(db_session, claims, _userinfo(sub="sub-admin"), cfg)
    assert user.username == "admin"
    assert user.role == "super_admin"
    assert user.casdoor_sub == "sub-admin"


def test_map_user_requires_whitelist_for_super_admin(db_session):
    cfg = _make_config(super_admin_users=frozenset({"other"}))
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    user = map_casdoor_user(db_session, claims, _userinfo(sub="sub-admin"), cfg)
    assert user.username == "admin"
    assert user.role == "user"

    cfg2 = _make_config(super_admin_users=frozenset({"admin"}))
    claims2 = _claims(sub="sub-admin2", name="admin", isAdmin=False)
    user2 = map_casdoor_user(db_session, claims2, _userinfo(sub="sub-admin2"), cfg2)
    assert user2.role == "user"


def test_map_user_rejects_cross_org(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-x", owner="other-org", name="admin", isAdmin=True)
    with pytest.raises(CasdoorError):
        map_casdoor_user(db_session, claims, _userinfo(sub="sub-x"), cfg)

    claims_ok = _claims(sub="sub-y", owner="built-in", name="admin", isAdmin=True)
    with pytest.raises(CasdoorError):
        map_casdoor_user(db_session, claims_ok, _userinfo(sub="sub-y", owner="other-org"), cfg)


def test_map_user_does_not_takeover_unlinked_same_name_account(db_session):
    seed = User(username="admin", password_hash="x", role="super_admin", is_active=True, nickname="系统管理员")
    db_session.add(seed)
    db_session.commit()

    cfg = _make_config()
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    user = map_casdoor_user(db_session, claims, _userinfo(sub="sub-admin"), cfg)
    assert user.username != "admin"
    assert user.username.startswith("admin")
    assert user.casdoor_sub == "sub-admin"
    assert user.role == "super_admin"

    local = db_session.query(User).filter(User.username == "admin").first()
    assert local.casdoor_sub is None
    assert local.nickname == "系统管理员"
    assert db_session.query(User).count() == 2


def test_map_user_existing_casdoor_user_preserves_role_when_not_whitelisted(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-1", name="admin", isAdmin=True)
    user = map_casdoor_user(db_session, claims, _userinfo(), cfg)
    assert user.role == "super_admin"

    # 非白名单老用户不再被每次登录降级，保留管理员手动提升的本地角色
    cfg2 = _make_config(super_admin_users=frozenset())
    user2 = map_casdoor_user(db_session, claims, _userinfo(), cfg2)
    assert user2.username == user.username
    assert user2.role == "super_admin"
    assert db_session.query(User).count() == 1


def test_map_user_existing_normal_user_promoted_when_whitelisted(db_session):
    cfg = _make_config(super_admin_users=frozenset())
    claims = _claims(sub="sub-1", name="admin", isAdmin=True)
    user = map_casdoor_user(db_session, claims, _userinfo(), cfg)
    assert user.role == "user"
    cfg2 = _make_config(super_admin_users=frozenset({"admin"}))
    user2 = map_casdoor_user(db_session, claims, _userinfo(), cfg2)
    assert user2.role == "super_admin"


def test_map_user_uses_preferred_username_not_display_name(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-p", name="Display Name", isAdmin=False)
    userinfo = _userinfo(sub="sub-p", preferred_username="realuser", name="Display Name")
    user = map_casdoor_user(db_session, claims, userinfo, cfg)
    assert user.username == "realuser"
    assert user.casdoor_username == "realuser"


def test_map_user_requires_preferred_username(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-p", name="admin", isAdmin=False)
    userinfo = {"sub": "sub-p", "name": "Display Name"}
    with pytest.raises(CasdoorError):
        map_casdoor_user(db_session, claims, userinfo, cfg)


def test_map_user_rejects_userinfo_sub_mismatch(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-a", name="admin", isAdmin=False)
    userinfo = _userinfo(sub="sub-b", preferred_username="admin")
    with pytest.raises(CasdoorError):
        map_casdoor_user(db_session, claims, userinfo, cfg)


def test_map_user_forbidden_raises(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-x", name="bad", isForbidden=True)
    with pytest.raises(CasdoorForbidden):
        map_casdoor_user(db_session, claims, _userinfo(sub="sub-x", preferred_username="bad"), cfg)


def test_map_user_local_disabled_raises(db_session):
    db_session.add(User(username="admin", password_hash="x", role="super_admin", is_active=False, casdoor_sub="sub-1"))
    db_session.commit()
    cfg = _make_config()
    claims = _claims(sub="sub-1", name="admin", isAdmin=True)
    with pytest.raises(CasdoorForbidden):
        map_casdoor_user(db_session, claims, _userinfo(), cfg)


def test_map_user_locked_until_raises(db_session):
    db_session.add(
        User(
            username="admin",
            password_hash="x",
            role="super_admin",
            is_active=True,
            casdoor_sub="sub-1",
            locked_until=datetime.utcnow() + timedelta(minutes=15),
        )
    )
    db_session.commit()
    cfg = _make_config()
    claims = _claims(sub="sub-1", name="admin", isAdmin=True)
    with pytest.raises(CasdoorForbidden):
        map_casdoor_user(db_session, claims, _userinfo(), cfg)


# ---------- 老库迁移：casdoor_sub 唯一索引 ----------


def test_migration_adds_casdoor_columns_and_unique_index():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (username VARCHAR(50) PRIMARY KEY)"))
    migrate_user_wechat_columns(engine)
    migrate_user_wechat_columns(engine)  # 幂等

    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(users)"))}
        assert "casdoor_sub" in cols
        assert "casdoor_username" in cols
        indexes = list(conn.execute(text("PRAGMA index_list(users)")))
        unique_indexes = [row[1] for row in indexes if row[2] == 1]
        assert unique_indexes, "应存在唯一索引"
        target = None
        for idx in unique_indexes:
            info = list(conn.execute(text(f"PRAGMA index_info({idx})")))
            if [r[2] for r in info] == ["casdoor_sub"]:
                target = idx
                break
        assert target is not None, "应存在基于 casdoor_sub 的唯一索引"

        # 多个 NULL 允许；重复的非空 casdoor_sub 被唯一约束拒绝
        conn.execute(text("INSERT INTO users (username, casdoor_sub) VALUES ('u1', NULL), ('u2', NULL)"))
        conn.execute(text("INSERT INTO users (username, casdoor_sub) VALUES ('u3', 'sub-1')"))
        with pytest.raises(IntegrityError):
            conn.execute(text("INSERT INTO users (username, casdoor_sub) VALUES ('u4', 'sub-1')"))


# ---------- API 路由 ----------


@pytest.fixture()
def app_client(monkeypatch, db_session):
    svc = CasdoorService(_make_config())
    monkeypatch.setattr(casdoor_api, "get_casdoor_service", lambda: svc)

    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    app.include_router(casdoor_api.router, prefix="/api")

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app, follow_redirects=False)
    client.svc = svc
    client.db = db_session
    yield client


def test_status_disabled_and_enabled(app_client, monkeypatch):
    resp = app_client.get("/api/auth/casdoor/status")
    assert resp.status_code == 200
    assert resp.json()["enabled"] is True
    assert "client_secret" not in resp.text

    disabled = CasdoorService(_make_config(enabled=False))
    monkeypatch.setattr(casdoor_api, "get_casdoor_service", lambda: disabled)
    resp2 = app_client.get("/api/auth/casdoor/status")
    assert resp2.json()["enabled"] is False


def test_login_redirect_sets_state_and_binding_cookies(app_client, monkeypatch):
    monkeypatch.setattr(app_client.svc, "get_discovery", lambda force=False: _fake_discovery())
    resp = app_client.get("/api/auth/casdoor/login?next=//evil.com&remember_me=true")
    assert resp.status_code == 302
    loc = resp.headers["location"]
    parsed = urlparse(loc)
    q = parse_qs(parsed.query)
    assert parsed.netloc == "sso.example.com"
    assert q["response_type"] == ["code"]
    assert q["client_id"] == ["test-client"]
    assert q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == ["http://localhost:8000/api/auth/casdoor/callback"]
    assert q["state"] and q["code_challenge"] and q["nonce"]

    cookie = resp.cookies.get("casdoor_oauth_state")
    binding = resp.cookies.get(BINDING_COOKIE)
    assert cookie and binding
    payload = app_client.svc.verify_state_cookie(cookie)
    assert payload["next"] == "/"
    assert payload["remember_me"] is True
    assert payload["bind"] == binding


def _prepare_callback(
    app_client,
    monkeypatch,
    claims: dict,
    userinfo: dict,
    remember_me: bool = True,
    userinfo_error: Exception | None = None,
):
    svc = app_client.svc
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    login_resp = app_client.get(
        f"/api/auth/casdoor/login?next=/dashboard&remember_me={'true' if remember_me else 'false'}"
    )
    cookie = login_resp.cookies.get("casdoor_oauth_state")
    binding = login_resp.cookies.get(BINDING_COOKIE)
    payload = svc.verify_state_cookie(cookie)

    monkeypatch.setattr(svc, "exchange_code", lambda **kwargs: {"access_token": "at", "id_token": "idt"})
    monkeypatch.setattr(svc, "validate_id_token", lambda id_token, nonce=None: claims)
    if userinfo_error is not None:
        def boom(access_token):
            raise userinfo_error

        monkeypatch.setattr(svc, "fetch_userinfo", boom)
    else:
        monkeypatch.setattr(svc, "fetch_userinfo", lambda access_token: userinfo)

    app_client.cookies.set("casdoor_oauth_state", cookie, path="/api/auth/casdoor")
    app_client.cookies.set(BINDING_COOKIE, binding, path="/api/auth/casdoor")
    resp = app_client.get(f"/api/auth/casdoor/callback?code=abc&state={payload['state']}")
    return resp, payload, binding


def _extract_exchange_code(location: str) -> tuple[str, str]:
    fragment = parse_qs(location.split("#", 1)[1])
    return fragment["casdoor_code"][0], fragment["casdoor_next"][0]


def test_callback_exchange_flow_admin_and_single_use(app_client, monkeypatch):
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    userinfo = _userinfo(sub="sub-admin", preferred_username="admin")
    resp, _, binding = _prepare_callback(app_client, monkeypatch, claims, userinfo, remember_me=True)
    assert resp.status_code == 302
    loc = resp.headers["location"]
    assert loc.startswith("/login#casdoor_code=")
    assert "casdoor_token" not in loc
    assert "casdoor_next=/dashboard" in loc
    exchange_code, next_path = _extract_exchange_code(loc)
    assert next_path == "/dashboard"

    # 无绑定 Cookie / 错误绑定 Cookie 均拒绝，且不消费短码
    other = TestClient(app_client.app, follow_redirects=False)
    r_missing = other.post("/api/auth/casdoor/exchange", json={"code": exchange_code})
    assert r_missing.status_code == 400
    other.cookies.set(BINDING_COOKIE, "wrong-binding", path="/api/auth/casdoor")
    r_wrong = other.post("/api/auth/casdoor/exchange", json={"code": exchange_code})
    assert r_wrong.status_code == 400

    # 正确绑定 Cookie 换取会话，remember_me 原样返回
    r_ok = app_client.post("/api/auth/casdoor/exchange", json={"code": exchange_code})
    assert r_ok.status_code == 200
    data = r_ok.json()
    assert data["success"] is True
    assert data["remember_me"] is True
    assert data["token"]
    assert data["user"]["username"] == "admin"
    assert data["user"]["role"] == "super_admin"

    me = app_client.get("/api/auth/me", headers={"X-Session-Token": data["token"]})
    assert me.status_code == 200
    assert me.json()["username"] == "admin"
    assert me.json()["role"] == "super_admin"
    assert app_client.db.query(LoginLog).filter(LoginLog.username == "admin", LoginLog.success.is_(True)).count() == 1

    # 一次性：同一短码再次交换失败
    r_replay = app_client.post("/api/auth/casdoor/exchange", json={"code": exchange_code})
    assert r_replay.status_code == 400


def test_exchange_expired_code_rejected(app_client, monkeypatch):
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    resp, _, _ = _prepare_callback(app_client, monkeypatch, claims, _userinfo(sub="sub-admin"))
    code, _ = _extract_exchange_code(resp.headers["location"])
    row = (
        app_client.db.query(CasdoorExchangeCode)
        .filter(CasdoorExchangeCode.code_hash == casdoor_api._hash_exchange_code(code))
        .first()
    )
    assert row is not None
    row.expires_at = datetime.utcnow() - timedelta(seconds=1)
    app_client.db.commit()
    r = app_client.post("/api/auth/casdoor/exchange", json={"code": code})
    assert r.status_code == 400


def test_callback_creates_normal_user(app_client, monkeypatch):
    claims = _claims(sub="sub-bob", name="bob", displayName="Bob", isAdmin=False, email="bob@example.com")
    userinfo = _userinfo(sub="sub-bob", preferred_username="bob", name="Bob", email="bob@example.com")
    resp, _, _ = _prepare_callback(app_client, monkeypatch, claims, userinfo, remember_me=False)
    assert resp.status_code == 302
    code, _ = _extract_exchange_code(resp.headers["location"])
    r = app_client.post("/api/auth/casdoor/exchange", json={"code": code})
    assert r.status_code == 200
    data = r.json()
    assert data["remember_me"] is False
    assert data["user"]["username"] == "bob"
    assert data["user"]["role"] == "user"


def test_callback_does_not_takeover_local_admin(app_client, monkeypatch):
    db = app_client.db
    db.add(User(username="admin", password_hash="x", role="super_admin", is_active=True, nickname="系统管理员"))
    db.commit()
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    resp, _, _ = _prepare_callback(app_client, monkeypatch, claims, _userinfo(sub="sub-admin"))
    assert resp.status_code == 302
    code, _ = _extract_exchange_code(resp.headers["location"])
    r = app_client.post("/api/auth/casdoor/exchange", json={"code": code})
    assert r.status_code == 200
    assert r.json()["user"]["username"] != "admin"
    local = db.query(User).filter(User.username == "admin").first()
    assert local.casdoor_sub is None
    assert db.query(User).count() == 2


def test_callback_non_whitelisted_admin_not_elevated(app_client, monkeypatch):
    app_client.svc.config = _make_config(super_admin_users=frozenset())
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    resp, _, _ = _prepare_callback(app_client, monkeypatch, claims, _userinfo(sub="sub-admin"))
    assert resp.status_code == 302
    code, _ = _extract_exchange_code(resp.headers["location"])
    r = app_client.post("/api/auth/casdoor/exchange", json={"code": code})
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "user"


def test_callback_cross_org_rejected(app_client, monkeypatch):
    claims = _claims(sub="sub-x", owner="other-org", name="admin", isAdmin=True)
    resp, _, _ = _prepare_callback(app_client, monkeypatch, claims, _userinfo(sub="sub-x"))
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=casdoor_failed")


def test_callback_state_mismatch(app_client, monkeypatch):
    svc = app_client.svc
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    login_resp = app_client.get("/api/auth/casdoor/login")
    cookie = login_resp.cookies.get("casdoor_oauth_state")
    binding = login_resp.cookies.get(BINDING_COOKIE)
    app_client.cookies.set("casdoor_oauth_state", cookie, path="/api/auth/casdoor")
    app_client.cookies.set(BINDING_COOKIE, binding, path="/api/auth/casdoor")
    resp = app_client.get("/api/auth/casdoor/callback?code=abc&state=wrong")
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=state_invalid")


def test_callback_binding_cookie_mismatch(app_client, monkeypatch):
    svc = app_client.svc
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    login_resp = app_client.get("/api/auth/casdoor/login")
    cookie = login_resp.cookies.get("casdoor_oauth_state")
    payload = svc.verify_state_cookie(cookie)
    app_client.cookies.set("casdoor_oauth_state", cookie, path="/api/auth/casdoor")
    app_client.cookies.set(BINDING_COOKIE, "wrong-binding", path="/api/auth/casdoor")
    resp = app_client.get(f"/api/auth/casdoor/callback?code=abc&state={payload['state']}")
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=state_invalid")


def test_callback_missing_cookie(app_client, monkeypatch):
    app_client.cookies.clear()
    resp = app_client.get("/api/auth/casdoor/callback?code=abc&state=anything")
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=state_invalid")


def test_callback_userinfo_failure_rejected(app_client, monkeypatch):
    claims = _claims(sub="sub-admin", name="admin", isAdmin=True)
    resp, _, _ = _prepare_callback(
        app_client, monkeypatch, claims, _userinfo(sub="sub-admin"), userinfo_error=CasdoorError("userinfo down")
    )
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=casdoor_failed")


def test_callback_userinfo_sub_mismatch_rejected(app_client, monkeypatch):
    claims = _claims(sub="sub-a", name="admin", isAdmin=True)
    resp, _, _ = _prepare_callback(
        app_client, monkeypatch, claims, _userinfo(sub="sub-b", preferred_username="admin")
    )
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=casdoor_failed")


def test_callback_forbidden_account(app_client, monkeypatch):
    claims = _claims(sub="sub-bad", name="bad", isForbidden=True)
    userinfo = _userinfo(sub="sub-bad", preferred_username="bad")
    resp, _, _ = _prepare_callback(app_client, monkeypatch, claims, userinfo)
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=account_disabled")


def test_callback_locked_local_account(app_client, monkeypatch):
    db = app_client.db
    db.add(
        User(
            username="admin",
            password_hash="x",
            role="super_admin",
            is_active=True,
            casdoor_sub="sub-1",
            locked_until=datetime.utcnow() + timedelta(minutes=15),
        )
    )
    db.commit()
    claims = _claims(sub="sub-1", name="admin", isAdmin=True)
    resp, _, _ = _prepare_callback(app_client, monkeypatch, claims, _userinfo())
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=account_locked")


def test_callback_exchange_failure(app_client, monkeypatch):
    svc = app_client.svc
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    login_resp = app_client.get("/api/auth/casdoor/login")
    cookie = login_resp.cookies.get("casdoor_oauth_state")
    binding = login_resp.cookies.get(BINDING_COOKIE)
    payload = svc.verify_state_cookie(cookie)

    def boom(**kwargs):
        raise CasdoorError("bad code")

    monkeypatch.setattr(svc, "exchange_code", boom)
    app_client.cookies.set("casdoor_oauth_state", cookie, path="/api/auth/casdoor")
    app_client.cookies.set(BINDING_COOKIE, binding, path="/api/auth/casdoor")
    resp = app_client.get(f"/api/auth/casdoor/callback?code=abc&state={payload['state']}")
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("#casdoor_error=casdoor_failed")


# ================= PR #1 评审修复回归测试 =================


def test_casdoor_routes_are_sync_def():
    for fn in (
        casdoor_api.casdoor_status,
        casdoor_api.casdoor_login,
        casdoor_api.casdoor_callback,
        casdoor_api.casdoor_exchange,
        casdoor_api.casdoor_logout,
    ):
        assert not inspect.iscoroutinefunction(fn), f"{fn.__name__} 应为同步 def"


def test_state_cookie_requires_nonce():
    svc = CasdoorService(_make_config())
    now = int(time.time())
    payload = {
        "state": "s-1",
        "code_verifier": "v-1",
        "next": "/",
        "remember_me": False,
        "redirect_uri": "http://localhost:8000/api/auth/casdoor/callback",
        "bind": "b-1",
        "ts": now,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = svc_mod._b64url_encode(raw)
    cookie = f"{b64}.{svc._sign(b64)}"
    with pytest.raises(CasdoorError):
        svc.verify_state_cookie(cookie)


def test_exchange_codes_sqlite_persist_atomic_and_cleanup(db_session):
    from sqlalchemy.orm import sessionmaker

    code = casdoor_api._issue_exchange_code(
        db_session,
        username="alice",
        remember_me=True,
        bind="bind-secret",
        next_path="/abc",
        ip="127.0.0.1",
        ua="pytest",
    )
    row = db_session.query(CasdoorExchangeCode).first()
    assert row is not None
    assert row.code_hash == casdoor_api._hash_exchange_code(code)
    assert row.code_hash != code  # 不存明文短码

    # 另一个独立 Session（模拟另一 worker）可消费，且绑定不匹配不会消费
    Session2 = sessionmaker(bind=db_session.get_bind())
    db2 = Session2()
    try:
        with pytest.raises(CasdoorError):
            casdoor_api._consume_exchange_code(db2, code, "wrong-bind")
        assert db2.query(CasdoorExchangeCode).count() == 1
        entry = casdoor_api._consume_exchange_code(db2, code, "bind-secret")
        assert entry["username"] == "alice"
        assert entry["remember_me"] is True
        assert entry["next_path"] == "/abc"
        assert db2.query(CasdoorExchangeCode).count() == 0
        # 单次原子消费：再次消费失败
        with pytest.raises(CasdoorError):
            casdoor_api._consume_exchange_code(db_session, code, "bind-secret")
    finally:
        db2.close()


def test_exchange_codes_expired_cleanup(db_session):
    now = casdoor_api._utcnow_naive()
    expired = CasdoorExchangeCode(
        code_hash=casdoor_api._hash_exchange_code("expired-code"),
        username="alice",
        remember_me=False,
        bind_hash=casdoor_api._hash_binding("b"),
        next_path="/",
        expires_at=now - timedelta(seconds=5),
        created_at=now - timedelta(minutes=5),
    )
    db_session.add(expired)
    db_session.commit()
    deleted = casdoor_api._cleanup_expired_exchange_codes(db_session)
    assert deleted == 1
    assert db_session.query(CasdoorExchangeCode).count() == 0

    # 颁发新短码时也会顺带清理过期记录
    db_session.add(
        CasdoorExchangeCode(
            code_hash=casdoor_api._hash_exchange_code("expired-code-2"),
            username="alice",
            remember_me=False,
            bind_hash=casdoor_api._hash_binding("b"),
            next_path="/",
            expires_at=now - timedelta(seconds=5),
            created_at=now - timedelta(minutes=5),
        )
    )
    db_session.commit()
    casdoor_api._issue_exchange_code(db_session, "alice", False, "b2", "/", None, "")
    rows = db_session.query(CasdoorExchangeCode).all()
    assert len(rows) == 1
    assert rows[0].username == "alice"


def test_validate_id_token_refreshes_jwks_on_rotation(monkeypatch):
    old_key = RSAKey.generate_key(2048, parameters={"kid": "old"})
    new_key = RSAKey.generate_key(2048, parameters={"kid": "new"})
    svc = CasdoorService(_make_config())
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    calls = []

    def fake_get_jwks(force=False):
        calls.append(force)
        if force:
            return {"keys": [new_key.as_dict(private=False)]}
        return {"keys": [old_key.as_dict(private=False)]}

    monkeypatch.setattr(svc, "get_jwks", fake_get_jwks)
    token = jwt.encode({"alg": "RS256", "kid": "new"}, _claims(), new_key)
    claims = svc.validate_id_token(token, nonce="n-1")
    assert claims["sub"] == "sub-1"
    assert calls == [False, True]


def test_validate_id_token_jwks_refresh_retry_fails_twice(monkeypatch):
    old_key = RSAKey.generate_key(2048, parameters={"kid": "old"})
    new_key = RSAKey.generate_key(2048, parameters={"kid": "new"})
    svc = CasdoorService(_make_config())
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    calls = []

    def fake_get_jwks(force=False):
        calls.append(force)
        return {"keys": [old_key.as_dict(private=False)]}

    monkeypatch.setattr(svc, "get_jwks", fake_get_jwks)
    token = jwt.encode({"alg": "RS256", "kid": "new"}, _claims(), new_key)
    with pytest.raises(CasdoorError):
        svc.validate_id_token(token, nonce="n-1")
    assert calls == [False, True]


def test_validate_id_token_multi_aud_requires_matching_azp(monkeypatch, rsa_key):
    svc = _service_with_keys(monkeypatch, rsa_key)
    ok_token = _sign_id_token(rsa_key, _claims(aud=["test-client", "other-client"], azp="test-client"))
    assert svc.validate_id_token(ok_token, nonce="n-1")["sub"] == "sub-1"

    bad_azp = _sign_id_token(rsa_key, _claims(aud=["test-client", "other-client"], azp="other-client"))
    with pytest.raises(CasdoorError):
        svc.validate_id_token(bad_azp, nonce="n-1")

    missing_azp_claims = _claims(aud=["test-client", "other-client"])
    missing_azp = _sign_id_token(rsa_key, missing_azp_claims)
    with pytest.raises(CasdoorError):
        svc.validate_id_token(missing_azp, nonce="n-1")


class _FakeHttpResponse:
    def __init__(self, data: dict):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


def test_discovery_requires_same_origin_http_endpoints(monkeypatch):
    svc = CasdoorService(_make_config())

    monkeypatch.setattr(svc_mod.httpx, "get", lambda url, timeout=15: _FakeHttpResponse(_fake_discovery()))
    assert svc.get_discovery(force=True)["issuer"] == "https://sso.example.com"

    bad = _fake_discovery()
    bad["authorization_endpoint"] = "https://evil.example.com/login/oauth/authorize"
    svc2 = CasdoorService(_make_config())
    monkeypatch.setattr(svc_mod.httpx, "get", lambda url, timeout=15: _FakeHttpResponse(bad))
    with pytest.raises(CasdoorError):
        svc2.get_discovery(force=True)

    bad_scheme = _fake_discovery()
    bad_scheme["jwks_uri"] = "ftp://sso.example.com/.well-known/jwks"
    svc3 = CasdoorService(_make_config())
    monkeypatch.setattr(svc_mod.httpx, "get", lambda url, timeout=15: _FakeHttpResponse(bad_scheme))
    with pytest.raises(CasdoorError):
        svc3.get_discovery(force=True)

    # 不同端口视为不同源
    bad_port = _fake_discovery()
    bad_port["token_endpoint"] = "https://sso.example.com:8443/api/login/oauth/access_token"
    svc4 = CasdoorService(_make_config())
    monkeypatch.setattr(svc_mod.httpx, "get", lambda url, timeout=15: _FakeHttpResponse(bad_port))
    with pytest.raises(CasdoorError):
        svc4.get_discovery(force=True)


def test_cookie_secure_with_forwarded_proto_and_https_redirect(app_client, monkeypatch):
    monkeypatch.setattr(app_client.svc, "get_discovery", lambda force=False: _fake_discovery())
    resp = app_client.get("/api/auth/casdoor/login", headers={"X-Forwarded-Proto": "https"})
    set_cookies = resp.headers.get_list("set-cookie")
    state_cookie = [c for c in set_cookies if c.startswith("casdoor_oauth_state=")]
    binding_cookie = [c for c in set_cookies if c.startswith(BINDING_COOKIE + "=")]
    assert state_cookie and "Secure" in state_cookie[0]
    assert binding_cookie and "Secure" in binding_cookie[0]

    # 无 X-Forwarded-Proto 且 redirect_uri 为 http 时不应带 Secure
    resp_http = app_client.get("/api/auth/casdoor/login")
    http_cookies = resp_http.headers.get_list("set-cookie")
    assert all("Secure" not in c for c in http_cookies)

    # redirect_uri 为 https 时也带 Secure
    https_svc = CasdoorService(
        _make_config(redirect_uri="https://app.example.com/api/auth/casdoor/callback")
    )
    monkeypatch.setattr(casdoor_api, "get_casdoor_service", lambda: https_svc)
    monkeypatch.setattr(https_svc, "get_discovery", lambda force=False: _fake_discovery())
    resp_https = app_client.get("/api/auth/casdoor/login")
    https_cookies = resp_https.headers.get_list("set-cookie")
    assert https_cookies and all("Secure" in c for c in https_cookies)


def test_delete_cookie_secure_matches_set_cookie(app_client, monkeypatch):
    svc = app_client.svc
    monkeypatch.setattr(svc, "get_discovery", lambda force=False: _fake_discovery())
    login_resp = app_client.get("/api/auth/casdoor/login")
    state_cookie = login_resp.cookies.get("casdoor_oauth_state")
    binding = login_resp.cookies.get(BINDING_COOKIE)
    payload = svc.verify_state_cookie(state_cookie)

    monkeypatch.setattr(svc, "exchange_code", lambda **kwargs: {"access_token": "at", "id_token": "idt"})
    monkeypatch.setattr(svc, "validate_id_token", lambda id_token, nonce=None: _claims(sub="sub-1", name="admin"))
    monkeypatch.setattr(svc, "fetch_userinfo", lambda access_token: _userinfo())
    app_client.cookies.set("casdoor_oauth_state", state_cookie, path="/api/auth/casdoor")
    app_client.cookies.set(BINDING_COOKIE, binding, path="/api/auth/casdoor")

    cb = app_client.get(
        f"/api/auth/casdoor/callback?code=abc&state={payload['state']}",
        headers={"X-Forwarded-Proto": "https"},
    )
    assert cb.status_code == 302
    cb_cookies = cb.headers.get_list("set-cookie")
    state_del = [c for c in cb_cookies if c.startswith("casdoor_oauth_state=")]
    assert state_del and "Secure" in state_del[0]

    code, _ = _extract_exchange_code(cb.headers["location"])
    r = app_client.post(
        "/api/auth/casdoor/exchange",
        json={"code": code},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert r.status_code == 200
    ex_cookies = r.headers.get_list("set-cookie")
    bind_del = [c for c in ex_cookies if c.startswith(BINDING_COOKIE + "=")]
    assert bind_del and "Secure" in bind_del[0]


def test_state_secret_warning_when_missing(monkeypatch, caplog):
    monkeypatch.setattr(svc_mod, "_state_secret_warning_emitted", False)
    monkeypatch.setenv("CASDOOR_ENABLED", "true")
    monkeypatch.setenv("CASDOOR_CLIENT_ID", "cid")
    monkeypatch.setenv("CASDOOR_CLIENT_SECRET", "csecret")
    monkeypatch.delenv("CASDOOR_STATE_SECRET", raising=False)
    with caplog.at_level(logging.WARNING, logger=svc_mod.__name__):
        cfg = CasdoorConfig.from_env()
    assert cfg.state_secret == "csecret"
    assert any("CASDOOR_STATE_SECRET" in r.getMessage() for r in caplog.records)


def test_state_secret_warning_logged_only_once(monkeypatch, caplog):
    monkeypatch.setattr(svc_mod, "_state_secret_warning_emitted", False)
    monkeypatch.setenv("CASDOOR_ENABLED", "true")
    monkeypatch.setenv("CASDOOR_CLIENT_ID", "cid")
    monkeypatch.setenv("CASDOOR_CLIENT_SECRET", "csecret")
    monkeypatch.delenv("CASDOOR_STATE_SECRET", raising=False)
    with caplog.at_level(logging.WARNING, logger=svc_mod.__name__):
        for _ in range(5):
            CasdoorConfig.from_env()
    warnings = [r for r in caplog.records if "CASDOOR_STATE_SECRET" in r.getMessage()]
    assert len(warnings) == 1


def test_service_cache_key_covers_full_config(monkeypatch):
    monkeypatch.setenv("CASDOOR_ENABLED", "true")
    monkeypatch.setenv("CASDOOR_ENDPOINT", "https://sso.example.com")
    monkeypatch.setenv("CASDOOR_CLIENT_ID", "cid")
    monkeypatch.setenv("CASDOOR_CLIENT_SECRET", "secret-1")
    monkeypatch.setenv("CASDOOR_ORGANIZATION", "built-in")
    monkeypatch.setenv("CASDOOR_APPLICATION", "hotspot-platform")
    monkeypatch.setenv("CASDOOR_REDIRECT_URI", "http://localhost:8000/api/auth/casdoor/callback")
    monkeypatch.setenv("CASDOOR_SCOPES", "openid profile email")
    monkeypatch.setenv("CASDOOR_STATE_SECRET", "state-secret")
    monkeypatch.setenv("CASDOOR_SUPER_ADMIN_USERS", "admin")
    svc_mod._service_cache.clear()
    try:
        s1 = svc_mod.get_casdoor_service()
        monkeypatch.setenv("CASDOOR_SCOPES", "openid profile")
        s2 = svc_mod.get_casdoor_service()
        assert s2 is not s1
        monkeypatch.setenv("CASDOOR_CLIENT_SECRET", "secret-2")
        s3 = svc_mod.get_casdoor_service()
        assert s3 is not s2
        monkeypatch.setenv("CASDOOR_SUPER_ADMIN_USERS", "admin,ops")
        s4 = svc_mod.get_casdoor_service()
        assert s4 is not s3
        monkeypatch.setenv("CASDOOR_STATE_SECRET", "state-secret-2")
        s5 = svc_mod.get_casdoor_service()
        assert s5 is not s4
    finally:
        svc_mod._service_cache.clear()


def test_map_user_sanitizes_email_and_avatar(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-e", name="eve", isAdmin=False)
    userinfo = _userinfo(
        sub="sub-e",
        preferred_username="eve",
        email="not-an-email",
        picture="javascript:alert(1)",
    )
    user = map_casdoor_user(db_session, claims, userinfo, cfg)
    assert user.email is None
    assert user.avatar is None

    claims2 = _claims(sub="sub-e2", name="eve2", isAdmin=False)
    userinfo2 = _userinfo(
        sub="sub-e2",
        preferred_username="eve2",
        email="eve2@example.com",
        picture="https://cdn.example.com/a.png",
    )
    user2 = map_casdoor_user(db_session, claims2, userinfo2, cfg)
    assert user2.email == "eve2@example.com"
    assert user2.avatar == "https://cdn.example.com/a.png"

    # 已存在用户收到非法邮箱/头像时不覆盖原值
    userinfo3 = _userinfo(
        sub="sub-e2",
        preferred_username="eve2",
        email="still-not-an-email",
        picture="data:image/png;base64,xxx",
    )
    user3 = map_casdoor_user(db_session, claims2, userinfo3, cfg)
    assert user3.email == "eve2@example.com"
    assert user3.avatar == "https://cdn.example.com/a.png"


def test_casdoor_sub_column_length():
    assert User.__table__.c.casdoor_sub.type.length == 255


def _load_provision_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "casdoor_provision.py"
    spec = importlib.util.spec_from_file_location("casdoor_provision_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _DummyClient:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _setup_provision(monkeypatch, tmp_path, mod, app: dict):
    monkeypatch.setattr(mod, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(mod, "ENDPOINT", "https://sso.example.com")
    monkeypatch.setattr(mod, "REDIRECT_URI", "http://localhost:8000/api/auth/casdoor/callback")
    monkeypatch.setattr(mod, "REDIRECT_URIS", ["http://localhost:8000/api/auth/casdoor/callback"])
    monkeypatch.setenv("CASDOOR_ADMIN_USER", "admin")
    monkeypatch.setenv("CASDOOR_ADMIN_PASSWORD", "pw")
    state = {"app": dict(app), "updates": []}
    monkeypatch.setattr(mod, "_login", lambda client, u, p: None)

    def fake_get(client, app_id):
        return dict(state["app"])

    def fake_update(client, app_id, payload):
        state["updates"].append(dict(payload))
        state["app"] = dict(payload)

    monkeypatch.setattr(mod, "_get_application", fake_get)
    monkeypatch.setattr(mod, "_update_application", fake_update)
    monkeypatch.setattr(mod.httpx, "Client", lambda *a, **k: _DummyClient())
    return state


def test_provision_masked_secret_refuses_reset_without_flag(tmp_path, monkeypatch, capsys):
    mod = _load_provision_module()
    app = {
        "owner": "admin",
        "name": "hotspot-platform",
        "clientId": "cid",
        "clientSecret": "***",
        "redirectUris": ["http://localhost:8000/api/auth/casdoor/callback"],
        "grantTypes": ["authorization_code", "refresh_token"],
    }
    state = _setup_provision(monkeypatch, tmp_path, mod, app)
    rc = mod.main([])
    captured = capsys.readouterr()
    assert rc != 0
    assert state["updates"] == []
    assert not (tmp_path / ".env").exists()
    assert "--rotate-secret" in captured.err


def test_provision_rotate_secret_only_with_flag_and_no_secret_output(tmp_path, monkeypatch, capsys):
    mod = _load_provision_module()
    app = {
        "owner": "admin",
        "name": "hotspot-platform",
        "clientId": "cid",
        "clientSecret": "***",
        "redirectUris": ["http://localhost:8000/api/auth/casdoor/callback"],
        "grantTypes": ["authorization_code", "refresh_token"],
    }
    state = _setup_provision(monkeypatch, tmp_path, mod, app)
    rc = mod.main(["--rotate-secret"])
    captured = capsys.readouterr()
    assert rc == 0
    assert len(state["updates"]) == 1
    new_secret = state["updates"][0]["clientSecret"]
    assert new_secret and new_secret != "***"
    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert f"CASDOOR_CLIENT_SECRET={new_secret}" in env_text
    assert new_secret not in captured.out
    assert new_secret not in captured.err
    assert new_secret[:6] not in captured.out
    assert "client_secret=rotated" in captured.out


def test_provision_keeps_existing_secret_without_flag(tmp_path, monkeypatch, capsys):
    mod = _load_provision_module()
    app = {
        "owner": "admin",
        "name": "hotspot-platform",
        "clientId": "cid",
        "clientSecret": "existing-secret-value",
        "redirectUris": ["http://localhost:8000/api/auth/casdoor/callback"],
        "grantTypes": ["authorization_code", "refresh_token"],
    }
    state = _setup_provision(monkeypatch, tmp_path, mod, app)
    rc = mod.main([])
    captured = capsys.readouterr()
    assert rc == 0
    assert state["updates"] == []
    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "CASDOOR_CLIENT_SECRET=existing-secret-value" in env_text
    assert "existing-secret-value" not in captured.out
    assert "client_secret=configured" in captured.out


def test_provision_script_has_no_hardcoded_mixed_redirects():
    path = Path(__file__).resolve().parents[2] / "scripts" / "casdoor_provision.py"
    text = path.read_text(encoding="utf-8")
    assert "hotplat.isxrtv.cn" not in text
    assert "127.0.0.1:5173" not in text


def test_provision_default_merges_existing_redirects(tmp_path, monkeypatch, capsys):
    mod = _load_provision_module()
    existing_prod = "https://prod.example.com/api/auth/casdoor/callback"
    app = {
        "owner": "admin",
        "name": "hotspot-platform",
        "clientId": "cid",
        "clientSecret": "existing-secret-value",
        "redirectUris": [existing_prod],
        "grantTypes": ["authorization_code", "refresh_token"],
    }
    state = _setup_provision(monkeypatch, tmp_path, mod, app)
    rc = mod.main([])
    captured = capsys.readouterr()
    assert rc == 0
    assert len(state["updates"]) == 1
    merged = state["updates"][0]["redirectUris"]
    assert existing_prod in merged
    assert "http://localhost:8000/api/auth/casdoor/callback" in merged
    assert merged == sorted(merged)
    assert "将移除回调地址" not in captured.out


def test_provision_replace_redirects_flag_removes_and_prints(tmp_path, monkeypatch, capsys):
    mod = _load_provision_module()
    existing_prod = "https://prod.example.com/api/auth/casdoor/callback"
    local_cb = "http://localhost:8000/api/auth/casdoor/callback"
    app = {
        "owner": "admin",
        "name": "hotspot-platform",
        "clientId": "cid",
        "clientSecret": "existing-secret-value",
        "redirectUris": [existing_prod, local_cb],
        "grantTypes": ["authorization_code", "refresh_token"],
    }
    state = _setup_provision(monkeypatch, tmp_path, mod, app)
    rc = mod.main(["--replace-redirects"])
    captured = capsys.readouterr()
    assert rc == 0
    assert len(state["updates"]) == 1
    assert state["updates"][0]["redirectUris"] == [local_cb]
    removed_lines = [line for line in captured.out.splitlines() if "将移除回调地址" in line]
    assert len(removed_lines) == 1
    assert existing_prod in removed_lines[0]
