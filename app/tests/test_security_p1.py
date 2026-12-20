# coding=utf-8
"""第 2 批 P1 安全与稳定性回归测试（H5/M1/M2/M3/M4/M5/M6，不访问真实网络/服务器）。"""

from __future__ import annotations

import asyncio
import inspect
import secrets
import subprocess
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect as sa_inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import main as main_mod
from app import models as app_models
from app.api import ai_analysis as ai_analysis_api
from app.api import ai_filter as ai_filter_api
from app.api import articles as articles_api
from app.api import assistant as assistant_api
from app.api import auth as auth_api
from app.api import config as config_api
from app.api import favorites as favorites_api
from app.api import hotspots as hotspots_api
from app.api import kb as kb_api
from app.api import keywords as keywords_api
from app.api import media as media_api
from app.api import notifications as notifications_api
from app.api import rss as rss_api
from app.api import sources as sources_api
from app.api import sso as sso_api
from app.api import users as users_api
from app.api import wechat as wechat_api
from app.api import wechat_login as wechat_login_api
from app.core import ai_config as ai_config_mod
from app.core import request_guard
from app.core.database import get_db as core_get_db
from app.core.security import hash_password, verify_password
from app.models import (
    Base,
    NotificationLog,
    Subscription,
    User,
    UserOperationLog,
    UserSession,
    get_db as models_get_db,
)
from app.services import article_analysis_service as article_analysis_mod
from app.services import assistant_service as assistant_service_mod
from app.services import kb_import as kb_import_mod
from app.services import notification_service as notif_svc_mod
from app.services.notification_service import NotificationService


# ========== 公共夹具 ==========


@pytest.fixture()
def db_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    def gen():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    env = SimpleNamespace(engine=engine, Session=Session, db=db, gen=gen)
    try:
        yield env
    finally:
        db.close()


@pytest.fixture()
def main_app(monkeypatch, db_env):
    """挂载 main.app 并临时替换数据库依赖，退出时恢复 dependency_overrides。"""
    app = main_mod.app
    saved = dict(app.dependency_overrides)
    _wire_db(monkeypatch, app, db_env)
    try:
        yield app, db_env
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)


def _wire_db(monkeypatch, app: FastAPI, env):
    """让权限校验与路由依赖都使用测试用内存数据库。"""
    monkeypatch.setattr(auth_api, "get_db", env.gen)
    monkeypatch.setattr(app_models, "get_db", env.gen)
    app.dependency_overrides[core_get_db] = env.gen
    app.dependency_overrides[models_get_db] = env.gen


def _create_user(env, username: str, role: str = "user", password: str | None = None):
    password = password or ("Aa1!" + secrets.token_hex(8))
    user = User(
        username=username,
        password_hash=hash_password(password),
        role=role,
        is_active=True,
    )
    env.db.add(user)
    env.db.commit()
    return user, password


def _add_session(
    env,
    username: str,
    role: str = "user",
    token: str | None = None,
    hashed: bool = True,
    expires_delta: timedelta = timedelta(hours=1),
):
    raw = token or secrets.token_hex(32)
    stored = auth_api.hash_session_token(raw) if hashed else raw
    env.db.add(
        UserSession(
            token=stored,
            username=username,
            role=role,
            created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + expires_delta,
        )
    )
    env.db.commit()
    return raw


def _create_user_session(env, username: str, role: str = "user"):
    user, _password = _create_user(env, username, role)
    token = _add_session(env, username, role)
    return user, token


def _make_request(
    method: str = "GET",
    headers: dict | None = None,
    cookies: dict | None = None,
    client: tuple | None = ("127.0.0.1", 12345),
    scheme: str = "http",
    server: tuple = ("testserver", 80),
) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    if cookies:
        cookie_value = "; ".join(f"{k}={v}" for k, v in cookies.items())
        raw_headers.append((b"cookie", cookie_value.encode("latin-1")))
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": scheme,
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "root_path": "",
        "headers": raw_headers,
        "server": server,
        "client": client,
    }
    return Request(scope)


# ========== H5：全站接口鉴权补齐（Deny by Default） ==========


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/hotspots"),
        ("GET", "/api/articles/example"),
        ("GET", "/api/ai-analysis/html-reports"),
        ("GET", "/api/assistant/sessions"),
        ("GET", "/api/assistant/tools"),
        ("GET", "/api/media/items"),
        ("GET", "/api/wechat/status"),
        ("GET", "/api/rss/feeds"),
        ("GET", "/api/kb/status"),
        ("GET", "/api/keywords/config"),
        ("GET", "/api/sources/hot-sources"),
        ("GET", "/api/notifications/stats"),
        ("GET", "/api/sso/status"),
        ("GET", "/api/config/schema"),
        ("GET", "/api/config"),
        ("GET", "/api/ai-filter/interests"),
        ("GET", "/api/users"),
        ("GET", "/api/favorites"),
        ("POST", "/api/crawl/trigger"),
    ],
)
def test_h5_protected_routes_require_login(main_app, method, path):
    app, _env = main_app
    client = TestClient(app)
    resp = client.request(method, path)
    assert resp.status_code == 401, f"{method} {path} -> {resp.status_code} {resp.text[:120]}"


@pytest.mark.parametrize(
    "path",
    [
        "/api/status",
        "/api/media/health",
        "/api/auth/casdoor/status",
        "/api/wechat-login/qr/status?ticket=not-exists",
    ],
)
def test_h5_public_readonly_endpoints_stay_public(main_app, path):
    app, _env = main_app
    client = TestClient(app)
    resp = client.get(path)
    assert resp.status_code != 401, f"GET {path} 不应要求登录"
    assert resp.status_code != 403, f"GET {path} 不应要求管理员"


@pytest.mark.parametrize(
    "method,path,kwargs",
    [
        ("GET", "/api/sources/hot-sources", {}),
        ("GET", "/api/keywords/config", {}),
        ("GET", "/api/config/schema", {}),
        ("GET", "/api/config", {}),
        ("POST", "/api/kb/import", {}),
        ("POST", "/api/crawl/trigger", {}),
        (
            "POST",
            "/api/rss/feeds",
            {"json": {"name": "x", "url": "https://example.com/feed.xml"}},
        ),
    ],
)
def test_h5_superuser_routes_reject_normal_user(main_app, method, path, kwargs):
    app, env = main_app
    _user, token = _create_user_session(env, "alice", "user")
    client = TestClient(app)
    resp = client.request(method, path, headers={"X-Session-Token": token}, **kwargs)
    assert resp.status_code == 403, f"{method} {path} -> {resp.status_code} {resp.text[:120]}"


def test_h5_users_routes_require_permission(main_app):
    app, env = main_app
    _user, token = _create_user_session(env, "alice", "user")
    client = TestClient(app)
    # 普通用户没有 user:list 权限
    assert (
        client.get("/api/users", headers={"X-Session-Token": token}).status_code
        == 403
    )
    assert (
        client.get("/api/users/meta/roles", headers={"X-Session-Token": token}).status_code
        == 403
    )


# ========== 个人资源归属 ==========


def test_h5_assistant_sessions_owned_by_user(monkeypatch, tmp_path):
    monkeypatch.setattr(assistant_service_mod, "_db_path", tmp_path / "assistant.db")
    monkeypatch.setattr(assistant_service_mod, "_engine", None)
    monkeypatch.setattr(assistant_service_mod, "_session_factory", None)

    # 存量库 owner 列迁移
    legacy_engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE chat_sessions ("
                "id VARCHAR(64) PRIMARY KEY, title VARCHAR(256), "
                "created_at DATETIME, updated_at DATETIME, message_count INTEGER)"
            )
        )
    assistant_service_mod._migrate_chat_sessions_owner(legacy_engine)
    cols = {c["name"] for c in sa_inspect(legacy_engine).get_columns("chat_sessions")}
    assert "owner" in cols
    legacy_engine.dispose()

    svc = assistant_service_mod.AssistantService.__new__(
        assistant_service_mod.AssistantService
    )
    svc._contexts = {}
    svc._system_prompt = ""

    factory = assistant_service_mod._get_session_factory()
    db = factory()
    now = datetime.utcnow()
    db.add_all(
        [
            assistant_service_mod.ChatSession(
                id="s-alice", title="alice title", owner="alice",
                message_count=1, created_at=now, updated_at=now,
            ),
            assistant_service_mod.ChatSession(
                id="s-bob", title="bob title", owner="bob",
                message_count=1, created_at=now, updated_at=now,
            ),
            assistant_service_mod.ChatSession(
                id="s-legacy", title="legacy", owner=None,
                message_count=1, created_at=now, updated_at=now,
            ),
            assistant_service_mod.ChatMessage(
                session_id="s-alice", role="user", content="hello alice",
                created_at=now,
            ),
            assistant_service_mod.ChatMessage(
                session_id="s-bob", role="user", content="hello bob",
                created_at=now,
            ),
            assistant_service_mod.ChatMessage(
                session_id="s-legacy", role="user", content="hello legacy",
                created_at=now,
            ),
        ]
    )
    db.commit()
    db.close()

    # 会话列表只返回本人会话
    listed = asyncio.run(svc.list_sessions(owner="alice"))
    assert [item["id"] for item in listed["items"]] == ["s-alice"]
    assert listed["total"] == 1

    # 历史查询不能读取他人会话
    history = asyncio.run(svc.get_history(session_id="s-bob", owner="alice"))
    assert history["total"] == 0
    history_all = asyncio.run(svc.get_history(owner="alice"))
    assert [item["content"] for item in history_all["items"]] == ["hello alice"]

    # 删除 / 清空他人会话被拒绝
    with pytest.raises(PermissionError):
        asyncio.run(svc.delete_session("s-bob", owner="alice"))
    with pytest.raises(PermissionError):
        asyncio.run(svc.clear_history(session_id="s-bob", owner="alice"))

    # 批量删除跳过非本人会话
    assert asyncio.run(svc.delete_sessions_batch(["s-alice", "s-bob"], owner="alice")) == 1
    db = factory()
    assert db.query(assistant_service_mod.ChatSession).filter_by(id="s-alice").first() is None
    assert db.query(assistant_service_mod.ChatSession).filter_by(id="s-bob").first() is not None
    db.close()

    # 流式访问前校验：他人会话拒绝；历史无主会话普通用户不可认领，仅超管可认领
    with pytest.raises(PermissionError):
        asyncio.run(svc.ensure_session_access("s-bob", "alice"))
    with pytest.raises(PermissionError):
        asyncio.run(svc.ensure_session_access("s-legacy", "alice"))
    db = factory()
    legacy = db.query(assistant_service_mod.ChatSession).filter_by(id="s-legacy").first()
    assert legacy.owner is None
    db.close()
    asyncio.run(svc.ensure_session_access("s-legacy", "root", allow_claim=True))
    db = factory()
    legacy = db.query(assistant_service_mod.ChatSession).filter_by(id="s-legacy").first()
    assert legacy.owner == "root"
    db.close()

    # 助手 API 需要登录且带归属参数
    env = SimpleNamespace(gen=None)  # 占位，不使用
    app = FastAPI()
    app.include_router(assistant_api.router, prefix="/api")
    assert TestClient(app).get("/api/assistant/sessions").status_code == 401


def test_h5_notifications_stats_filter_by_owner(monkeypatch, db_env):
    @contextmanager
    def _db_ctx():
        session = db_env.Session()
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(notif_svc_mod, "get_db_session", _db_ctx)
    now = datetime.utcnow()
    db_env.db.add_all(
        [
            Subscription(
                id=1, name="alice-sub", owner="alice",
                subscription_type="webhook", is_active=True,
            ),
            Subscription(
                id=2, name="bob-sub", owner="bob",
                subscription_type="webhook", is_active=True,
            ),
            NotificationLog(
                subscription_id=1, status="sent", created_at=now,
            ),
            NotificationLog(
                subscription_id=2, status="failed", created_at=now,
            ),
        ]
    )
    db_env.db.commit()

    svc = NotificationService()
    alice_stats = asyncio.run(svc.get_stats(owner="alice"))
    assert alice_stats["total_subscriptions"] == 1
    assert alice_stats["active_subscriptions"] == 1
    assert alice_stats["today_triggers"] == 1
    assert alice_stats["today_sent"] == 1
    assert alice_stats["today_failed"] == 0
    assert alice_stats["by_type"]["webhook"] == 1

    all_stats = asyncio.run(svc.get_stats(owner=None))
    assert all_stats["total_subscriptions"] == 2
    assert all_stats["today_triggers"] == 2
    assert all_stats["today_sent"] == 1
    assert all_stats["today_failed"] == 1

    # API 层：普通用户传 owner，超管传 None
    class _FakeStatsService:
        def __init__(self):
            self.owner = "unset"

        async def get_stats(self, owner=None):
            self.owner = owner
            return {}

    fake = _FakeStatsService()
    monkeypatch.setattr(notifications_api, "get_notification_service", lambda: fake)
    app = FastAPI()
    app.include_router(notifications_api.router, prefix="/api/notifications")
    _wire_db(monkeypatch, app, db_env)
    _create_user(db_env, "normal", "user")
    normal_token = _add_session(db_env, "normal", "user")
    _create_user(db_env, "root", "super_admin")
    root_token = _add_session(db_env, "root", "super_admin")
    client = TestClient(app)

    assert client.get(
        "/api/notifications/stats", headers={"X-Session-Token": normal_token}
    ).status_code == 200
    assert fake.owner == "normal"

    assert client.get(
        "/api/notifications/stats", headers={"X-Session-Token": root_token}
    ).status_code == 200
    assert fake.owner is None


# ========== M1：CORS 白名单 + Cookie 写请求防 CSRF + /me 补发 Cookie ==========


def test_m1_cors_origins_whitelist(monkeypatch):
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    defaults = request_guard.get_cors_allowed_origins()
    assert "*" not in defaults
    assert "http://localhost:5173" in defaults
    assert "http://127.0.0.1:3000" in defaults

    monkeypatch.setenv(
        "CORS_ALLOWED_ORIGINS",
        "https://a.example.com/, *, not-a-url, https://b.example.com",
    )
    origins = request_guard.get_cors_allowed_origins()
    assert origins == ["https://a.example.com", "https://b.example.com"]
    assert "*" not in origins

    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "*")
    fallback = request_guard.get_cors_allowed_origins()
    assert "*" not in fallback
    assert fallback == request_guard.DEFAULT_CORS_ALLOWED_ORIGINS


def test_m1_cookie_write_csrf_guard_unit():
    cookie = {"trendradar_session": "dummy"}

    # 仅 Cookie 且无 Origin/Referer 的写请求拦截
    assert request_guard.should_block_cookie_write(
        _make_request("POST", cookies=cookie)
    ) is True

    # 同源 Origin / Referer 放行
    assert request_guard.should_block_cookie_write(
        _make_request("POST", headers={"Origin": "http://testserver"}, cookies=cookie)
    ) is False
    assert request_guard.should_block_cookie_write(
        _make_request("POST", headers={"Referer": "http://testserver/page"}, cookies=cookie)
    ) is False

    # 跨站 / 同站子域 / null Origin 拦截
    for origin in (
        "https://evil.example.com",
        "https://sub.testserver",
        "http://testserver.evil.com",
        "null",
    ):
        assert request_guard.should_block_cookie_write(
            _make_request("POST", headers={"Origin": origin}, cookies=cookie)
        ) is True, origin

    assert request_guard.should_block_cookie_write(
        _make_request("POST", headers={"Referer": "https://evil.example.com/x"}, cookies=cookie)
    ) is True

    # 携带 X-Session-Token Header 或非写请求 / 无 Cookie 放行
    assert request_guard.should_block_cookie_write(
        _make_request(
            "POST",
            headers={"Origin": "https://evil.example.com", "X-Session-Token": "tok"},
            cookies=cookie,
        )
    ) is False
    assert request_guard.should_block_cookie_write(
        _make_request("GET", headers={"Origin": "https://evil.example.com"}, cookies=cookie)
    ) is False
    assert request_guard.should_block_cookie_write(
        _make_request("POST", headers={"Origin": "https://evil.example.com"})
    ) is False

    # 反向代理场景按 X-Forwarded-Proto/Host 判定同源
    proxy_headers = {
        "Host": "hotspot.example.com",
        "X-Forwarded-Proto": "https",
        "Origin": "https://hotspot.example.com",
    }
    assert request_guard.should_block_cookie_write(
        _make_request("PUT", headers=proxy_headers, cookies=cookie)
    ) is False
    proxy_headers["Origin"] = "http://hotspot.example.com"
    assert request_guard.should_block_cookie_write(
        _make_request("PUT", headers=proxy_headers, cookies=cookie)
    ) is True


def test_m1_main_cors_and_csrf_middleware(main_app):
    app, _env = main_app
    client = TestClient(app)

    # 白名单来源预检通过，非白名单来源被拒绝
    ok = client.options(
        "/api/status",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok.status_code == 200
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert ok.headers.get("access-control-allow-credentials") == "true"

    bad = client.options(
        "/api/status",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert bad.status_code == 400
    assert bad.headers.get("access-control-allow-origin") is None

    # 实际请求也不回显非白名单 Origin
    actual = client.get("/api/status", headers={"Origin": "https://evil.example.com"})
    assert actual.status_code == 200
    assert actual.headers.get("access-control-allow-origin") is None

    # 仅凭 Cookie 的跨站/子域写请求 403
    blocked = client.post(
        "/api/auth/logout",
        cookies={"trendradar_session": "dummy"},
        headers={"Origin": "https://evil.example.com"},
    )
    assert blocked.status_code == 403
    sub = client.post(
        "/api/auth/logout",
        cookies={"trendradar_session": "dummy"},
        headers={"Origin": "https://sub.testserver"},
    )
    assert sub.status_code == 403

    # 同源 Origin / Referer 放行
    assert client.post(
        "/api/auth/logout",
        cookies={"trendradar_session": "dummy"},
        headers={"Origin": "http://testserver"},
    ).status_code == 200
    assert client.post(
        "/api/auth/logout",
        cookies={"trendradar_session": "dummy"},
        headers={"Referer": "http://testserver/login"},
    ).status_code == 200

    # 带 X-Session-Token Header 的跨源写请求由 Header 鉴权，不被 CSRF 中间件拦截
    with_header = client.post(
        "/api/auth/logout",
        cookies={"trendradar_session": "dummy"},
        headers={"Origin": "https://evil.example.com", "X-Session-Token": "dummy"},
    )
    assert with_header.status_code == 200


def test_m1_auth_me_reissues_cookie_and_hashes_session(monkeypatch, db_env):
    _user, password = _create_user(db_env, "alice", "user")
    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    login = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": password, "remember_me": False},
    )
    assert login.status_code == 200
    token = login.json()["token"]
    assert "trendradar_session=" in login.headers.get("set-cookie", "")

    # 数据库仅保存 sha256(token)
    rows = db_env.db.query(UserSession).filter_by(username="alice").all()
    assert len(rows) == 1
    stored = rows[0].token
    assert stored != token
    assert stored == auth_api.hash_session_token(token)
    assert len(stored) == 64

    # 老用户仅有 Header 无 Cookie：/me 补发 HttpOnly 会话 Cookie
    header_only = TestClient(app)
    me = header_only.get("/api/auth/me", headers={"X-Session-Token": token})
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    set_cookie = me.headers.get("set-cookie", "")
    assert f"trendradar_session={token}" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "samesite=lax" in set_cookie.lower()

    # 后续仅 Cookie 也能访问
    cookie_only = TestClient(app)
    me2 = cookie_only.get("/api/auth/me", cookies={"trendradar_session": token})
    assert me2.status_code == 200
    assert me2.json()["username"] == "alice"

    # 锁定期间已有会话失效
    user = db_env.db.query(User).filter_by(username="alice").first()
    user.locked_until = datetime.utcnow() + timedelta(minutes=10)
    db_env.db.commit()
    assert header_only.get(
        "/api/auth/me", headers={"X-Session-Token": token}
    ).status_code == 401
    user.locked_until = None
    db_env.db.commit()
    assert header_only.get(
        "/api/auth/me", headers={"X-Session-Token": token}
    ).status_code == 200


def test_m1_legacy_plaintext_session_token_migrates(monkeypatch, db_env):
    _create_user(db_env, "legacy_user", "user")
    raw_token = _add_session(db_env, "legacy_user", "user", hashed=False)

    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    resp = client.get("/api/auth/me", headers={"X-Session-Token": raw_token})
    assert resp.status_code == 200
    assert resp.json()["username"] == "legacy_user"

    row = db_env.db.query(UserSession).filter_by(username="legacy_user").first()
    db_env.db.refresh(row)
    assert row.token == auth_api.hash_session_token(raw_token)

    # 迁移后原 token 仍可继续使用
    assert client.get(
        "/api/auth/me", headers={"X-Session-Token": raw_token}
    ).status_code == 200


# ========== M2：改密/重置密码吊销会话 ==========


def test_m2_change_password_revokes_all_sessions(monkeypatch, db_env):
    old_password = "Old!" + secrets.token_hex(8)
    new_password = "Aa1!" + secrets.token_hex(8)
    _user, _ = _create_user(db_env, "alice", "user", password=old_password)
    t1 = _add_session(db_env, "alice", "user")
    t2 = _add_session(db_env, "alice", "user")

    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    resp = client.post(
        "/api/auth/profile/change-password",
        json={
            "old_password": old_password,
            "new_password": new_password,
            "confirm_password": new_password,
        },
        headers={"X-Session-Token": t1},
    )
    assert resp.status_code == 200

    assert db_env.db.query(UserSession).filter_by(username="alice").count() == 0
    user = db_env.db.query(User).filter_by(username="alice").first()
    db_env.db.refresh(user)
    assert verify_password(new_password, user.password_hash)

    # 旧会话 token 全部失效
    for token in (t1, t2):
        assert client.get(
            "/api/auth/me", headers={"X-Session-Token": token}
        ).status_code == 401


def test_m2_reset_password_revokes_target_sessions(monkeypatch, db_env):
    _admin, _ = _create_user(db_env, "admin", "super_admin")
    admin_token = _add_session(db_env, "admin", "super_admin")
    _bob, _ = _create_user(db_env, "bob", "user")
    bob_token = _add_session(db_env, "bob", "user")
    _normal, _ = _create_user(db_env, "normal", "user")
    normal_token = _add_session(db_env, "normal", "user")

    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    # 普通用户无权重置
    assert client.put(
        "/api/auth/users/bob/reset-password",
        headers={"X-Session-Token": normal_token},
    ).status_code == 403

    resp = client.put(
        "/api/auth/users/bob/reset-password",
        headers={"X-Session-Token": admin_token},
    )
    assert resp.status_code == 200
    assert resp.json()["temp_password"]
    assert db_env.db.query(UserSession).filter_by(username="bob").count() == 0
    assert client.get(
        "/api/auth/me", headers={"X-Session-Token": bob_token}
    ).status_code == 401


def test_m2_frontend_report_iframe_sandbox_hardened():
    jsx = (
        Path(__file__).resolve().parents[2]
        / "web"
        / "frontend"
        / "src"
        / "pages"
        / "AIAnalysis.jsx"
    ).read_text(encoding="utf-8")
    assert "allow-same-origin" not in jsx
    assert "allow-scripts" in jsx
    assert "allow-popups" in jsx


# ========== M4：路由遮蔽修复 ==========


def test_m4_status_route_not_shadowed_by_spa(main_app):
    app, _env = main_app
    resp = TestClient(app).get("/api/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "pipeline_daemon" in body


def test_m4_users_logs_route_not_shadowed_by_username(main_app):
    app, env = main_app
    _admin, _ = _create_user(env, "admin", "super_admin")
    admin_token = _add_session(env, "admin", "super_admin")
    env.db.add(
        UserOperationLog(
            operator="admin",
            action="update_info",
            target_user="alice",
            detail='{"nickname":"A"}',
            ip_address="127.0.0.1",
            user_agent="pytest",
        )
    )
    env.db.commit()

    client = TestClient(app)
    resp = client.get("/api/users/logs", headers={"X-Session-Token": admin_token})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["items"][0]["operator"] == "admin"
    assert data["items"][0]["target_user"] == "alice"


# ========== M3 / M5 / M6：稳定性、并发锁与错误信息收敛 ==========


def test_m3_blocking_routes_are_sync_or_offloaded():
    # 含 time.sleep / 同步 IO 的路由已改为同步 def（由线程池执行）
    assert inspect.iscoroutinefunction(wechat_api.fetch_wechat_article_content) is False
    assert inspect.iscoroutinefunction(wechat_api.get_wechat_articles) is False
    assert inspect.iscoroutinefunction(auth_api.login) is False
    assert inspect.iscoroutinefunction(wechat_login_api.prepare_qr) is False
    # 异步封装走 asyncio.to_thread
    assert inspect.iscoroutinefunction(ai_config_mod.acall_llm) is True
    assert inspect.iscoroutinefunction(kb_import_mod.arun_kb_import) is True
    assert inspect.iscoroutinefunction(
        article_analysis_mod.ArticleAnalysisService.aget_analysis
    ) is True


def test_m3_acall_llm_offloads_to_worker_thread(monkeypatch):
    main_tid = threading.get_ident()
    seen = {}

    def fake_call_llm(system_prompt, user_prompt, **kwargs):
        seen["tid"] = threading.get_ident()
        seen["system_prompt"] = system_prompt
        seen["user_prompt"] = user_prompt
        seen["kwargs"] = kwargs
        return "llm-ok"

    monkeypatch.setattr(ai_config_mod, "call_llm", fake_call_llm)
    result = asyncio.run(
        ai_config_mod.acall_llm("sys", "user", temperature=0.1, max_tokens=32)
    )
    assert result == "llm-ok"
    assert seen["tid"] != main_tid
    assert seen["system_prompt"] == "sys"
    assert seen["user_prompt"] == "user"
    assert seen["kwargs"]["temperature"] == 0.1
    assert seen["kwargs"]["max_tokens"] == 32


def test_m3_background_precompute_sends_internal_token(monkeypatch):
    captured = {}
    monkeypatch.setenv("AI_PRECOMPUTE_TOKEN", "internal-test-token")

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"message":"ok"}'

    def fake_urlopen(req, timeout=None):
        captured["headers"] = {
            k.lower(): v for k, v in req.header_items()
        }
        captured["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    kb_import_mod._background_precompute()
    assert captured["headers"].get("x-internal-token") == "internal-test-token"


def test_m3_ai_filter_internal_guard(monkeypatch):
    monkeypatch.delenv("AI_PRECOMPUTE_TOKEN", raising=False)
    # 本机直连放行
    assert ai_filter_api._is_internal_call(
        _make_request("POST", client=("127.0.0.1", 1234))
    ) is True
    # 带反代转发头一律视为外部请求
    assert ai_filter_api._is_internal_call(
        _make_request(
            "POST",
            headers={"X-Forwarded-For": "203.0.113.10"},
            client=("127.0.0.1", 1234),
        )
    ) is False
    # 非本机来源拒绝
    assert ai_filter_api._is_internal_call(
        _make_request("POST", client=("203.0.113.10", 1234))
    ) is False

    # 配置了 Token 时严格校验 X-Internal-Token
    monkeypatch.setenv("AI_PRECOMPUTE_TOKEN", "internal-test-token")
    assert ai_filter_api._is_internal_call(
        _make_request("POST", headers={"X-Internal-Token": "internal-test-token"})
    ) is True
    assert ai_filter_api._is_internal_call(
        _make_request("POST", headers={"X-Internal-Token": "wrong"})
    ) is False
    assert ai_filter_api._is_internal_call(_make_request("POST")) is False


def test_m5_sources_retry_popen_no_pipe_and_reaped(monkeypatch):
    captured = {}

    class _FakeProc:
        pid = 4242

        def wait(self):
            captured["waited"].set()
            return 0

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return _FakeProc()

    monkeypatch.setattr(sources_api.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        sources_api,
        "load_config_yaml",
        lambda: {"platforms": {"sources": [{"id": "toutiao"}]}},
    )
    captured["waited"] = threading.Event()

    resp = asyncio.run(
        sources_api.retry_platform(
            "toutiao", sources_api.PlatformRetryRequest(mode="quick")
        )
    )
    assert resp["success"] is True
    assert resp["data"]["pid"] == 4242
    kwargs = captured["kwargs"]
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] != subprocess.PIPE
    assert kwargs["stderr"] != subprocess.PIPE
    assert captured["waited"].wait(2), "后台应调用 proc.wait() 回收子进程"


def test_m5_crawl_trigger_lock_prevents_concurrent_runs(monkeypatch, main_app):
    app, env = main_app
    _admin, _ = _create_user(env, "admin", "super_admin")
    admin_token = _add_session(env, "admin", "super_admin")
    _alice, _ = _create_user(env, "alice", "user")
    alice_token = _add_session(env, "alice", "user")

    started = threading.Event()
    release = threading.Event()
    runs = []

    class _FakeDaemon:
        def run_once(self):
            runs.append(1)
            started.set()
            release.wait(3)

    monkeypatch.setattr(main_mod, "_daemon", _FakeDaemon())
    monkeypatch.setattr(main_mod, "_crawl_trigger_lock", threading.Lock())

    client = TestClient(app)
    # 未登录 401 / 普通用户 403
    assert client.post("/api/crawl/trigger").status_code == 401
    assert client.post(
        "/api/crawl/trigger", headers={"X-Session-Token": alice_token}
    ).status_code == 403

    # 首次触发启动后台任务
    first = client.post(
        "/api/crawl/trigger", headers={"X-Session-Token": admin_token}
    )
    assert first.status_code == 200
    assert first.json()["success"] is True
    assert started.wait(2), "后台爬取任务应已启动"

    # 执行期间再次触发被并发锁拒绝，不启动第二个任务
    second = client.post(
        "/api/crawl/trigger", headers={"X-Session-Token": admin_token}
    )
    assert second.status_code == 200
    assert second.json()["success"] is False
    assert "已有爬取任务正在执行" in second.json()["message"]
    assert len(runs) == 1

    release.set()
    deadline = time.time() + 3
    while main_mod._crawl_trigger_lock.locked() and time.time() < deadline:
        time.sleep(0.01)
    assert main_mod._crawl_trigger_lock.locked() is False
    assert len(runs) == 1


def test_m6_error_messages_do_not_leak_internal_exception(monkeypatch, db_env):
    _admin, _ = _create_user(db_env, "admin", "super_admin")
    admin_token = _add_session(db_env, "admin", "super_admin")

    secret_error = "SECRET_INTERNAL_DETAIL_9f3a"
    monkeypatch.setattr(
        sources_api,
        "load_config_yaml",
        lambda: (_ for _ in ()).throw(RuntimeError(secret_error)),
    )

    app = FastAPI()
    app.include_router(sources_api.router, prefix="/api/sources")
    _wire_db(monkeypatch, app, db_env)
    resp = TestClient(app).get(
        "/api/sources/hot-sources", headers={"X-Session-Token": admin_token}
    )
    assert resp.status_code == 500
    assert secret_error not in resp.text
    assert resp.json()["detail"] == "获取热榜源配置失败，请稍后重试"

    # 通知统计路由异常同样返回通用提示
    class _BrokenNotifService:
        async def get_stats(self, owner=None):
            raise RuntimeError(secret_error)

    monkeypatch.setattr(
        notifications_api, "get_notification_service", lambda: _BrokenNotifService()
    )
    user = User(
        username="alice", password_hash="x", role="user", is_active=True
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(notifications_api.get_notification_stats(current_user=user))
    assert exc.value.status_code == 500
    assert secret_error not in str(exc.value.detail)
    assert exc.value.detail == "获取通知统计失败，请稍后重试"


def test_m6_assistant_error_message_generic(monkeypatch, db_env):
    _alice, _ = _create_user(db_env, "alice", "user")
    token = _add_session(db_env, "alice", "user")
    secret_error = "SECRET_ASSISTANT_INTERNAL_2b7c"

    class _BrokenAssistantService:
        def __init__(self, *args, **kwargs):
            pass

        async def list_sessions(self, **kwargs):
            raise RuntimeError(secret_error)

    monkeypatch.setattr(
        assistant_service_mod, "AssistantService", _BrokenAssistantService
    )
    app = FastAPI()
    app.include_router(assistant_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    resp = TestClient(app).get(
        "/api/assistant/sessions", headers={"X-Session-Token": token}
    )
    assert resp.status_code == 500
    assert secret_error not in resp.text
    assert resp.json()["detail"] == "获取会话列表失败，请稍后重试"


def test_env_example_cors_documented_without_wildcard():
    env_example = (
        Path(__file__).resolve().parents[2] / ".env.example"
    ).read_text(encoding="utf-8")
    assert "CORS_ALLOWED_ORIGINS=" in env_example
    cors_lines = [
        line for line in env_example.splitlines()
        if line.startswith("CORS_ALLOWED_ORIGINS=")
    ]
    assert cors_lines and "*" not in cors_lines[0]
