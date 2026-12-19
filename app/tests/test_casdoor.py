# coding=utf-8
"""Casdoor 统一登录单元测试（不访问真实网络）。"""

from __future__ import annotations

import base64
import hashlib
import time
from datetime import datetime, timedelta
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
from app.models import Base, LoginLog, User, UserSession, migrate_user_wechat_columns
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
    Base.metadata.create_all(engine, tables=[User.__table__, UserSession.__table__, LoginLog.__table__])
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


def test_map_user_existing_casdoor_user_syncs_role(db_session):
    cfg = _make_config()
    claims = _claims(sub="sub-1", name="admin", isAdmin=True)
    user = map_casdoor_user(db_session, claims, _userinfo(), cfg)
    assert user.role == "super_admin"

    # 移除白名单后再次登录应降级为普通用户
    cfg2 = _make_config(super_admin_users=frozenset())
    user2 = map_casdoor_user(db_session, claims, _userinfo(), cfg2)
    assert user2.username == user.username
    assert user2.role == "user"
    assert db_session.query(User).count() == 1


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
    casdoor_api._reset_exchange_codes()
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
    casdoor_api._reset_exchange_codes()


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
    with casdoor_api._EXCHANGE_LOCK:
        casdoor_api._EXCHANGE_CODES[code]["expires_at"] = time.time() - 1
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
