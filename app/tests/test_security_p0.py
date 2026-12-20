# coding=utf-8
"""第 1 批 P0 安全止血回归测试（H1/H2/H3/H4/H6/H7/H8，不访问真实网络/服务器）。"""

from __future__ import annotations

import ipaddress
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import models as app_models
from app.api import auth as auth_api
from app.api import config as config_api
from app.api import media as media_api
from app.api import notifications as notifications_api
from app.api import sso as sso_api
from app.api import sources as sources_api
from app.api import wechat as wechat_api
from app.api import wechat_login as wechat_login_api
from app.core import outbound, permission
from app.core.database import get_db as core_get_db
from app.core.redaction import is_sensitive_key, mask_sensitive_data
from app.core.security import hash_password, verify_password
from app.models import (
    Base,
    LoginLog,
    MediaItem,
    NotificationLog,
    Subscription,
    User,
    UserSession,
    get_db as models_get_db,
)
from app.services import notification_service as notif_svc_mod
from app.services import sso_service as sso_service_mod
from app.services import wechat_login_service as wx_svc
from app.services.notification_service import NotificationService, resolve_rss_export_path
from app.services.sso_service import SSOService


# ========== 公共夹具 ==========


@pytest.fixture()
def db_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            UserSession.__table__,
            LoginLog.__table__,
            Subscription.__table__,
            NotificationLog.__table__,
            MediaItem.__table__,
        ],
    )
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


def _create_user_session(env, username: str, role: str = "user"):
    user = User(
        username=username,
        password_hash=hash_password(secrets.token_urlsafe(24)),
        role=role,
        is_active=True,
    )
    env.db.add(user)
    env.db.flush()
    token = secrets.token_hex(32)
    env.db.add(
        UserSession(
            token=token,
            username=username,
            role=role,
            created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(hours=1),
        )
    )
    env.db.commit()
    return user, token


def _wire_db(monkeypatch, app: FastAPI, env):
    """让权限校验与路由依赖都使用测试用内存数据库。"""
    monkeypatch.setattr(auth_api, "get_db", env.gen)
    monkeypatch.setattr(app_models, "get_db", env.gen)
    app.dependency_overrides[core_get_db] = env.gen
    app.dependency_overrides[models_get_db] = env.gen


def _make_request(headers: dict | None = None, cookies: dict | None = None) -> Request:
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
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "root_path": "",
        "headers": raw_headers,
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope)


def _make_subscription(owner: str = "alice", sid: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        id=sid,
        name="test-sub",
        description=None,
        owner=owner,
        subscription_type="webhook",
        target_url=None,
        target_config={},
        filter_config={},
        format_template=None,
        schedule_cron=None,
        trigger_mode="manual",
        is_active=True,
        last_triggered_at=None,
        last_success_at=None,
        total_triggers=0,
        success_count=0,
        failure_count=0,
        success_rate=0.0,
        created_at=None,
        updated_at=None,
    )


# ========== H1：移除无签名鉴权回退 ==========


def test_h1_permission_ignores_x_username_and_cookie(monkeypatch):
    monkeypatch.setattr(auth_api, "get_current_user_from_token", lambda token: None)

    req_header = _make_request(headers={"X-Username": "admin"})
    assert permission._extract_username_from_request(req_header) is None

    req_cookie = _make_request(cookies={"trendradar_user": "admin"})
    assert permission._extract_username_from_request(req_cookie) is None

    req_both = _make_request(
        headers={"X-Username": "admin", "X-Session-Token": "invalid-token"},
        cookies={"trendradar_user": "admin"},
    )
    assert permission._extract_username_from_request(req_both) is None


def test_h1_valid_server_session_token_required(monkeypatch, db_env):
    _user, token = _create_user_session(db_env, "alice", "user")
    monkeypatch.setattr(auth_api, "get_db", db_env.gen)
    monkeypatch.setattr(app_models, "get_db", db_env.gen)

    req = _make_request(headers={"X-Session-Token": token})
    assert permission._extract_username_from_request(req) == "alice"

    # X-Username 单独无法通过鉴权
    req_spoof = _make_request(headers={"X-Username": "alice"})
    with pytest.raises(HTTPException) as exc:
        import asyncio

        asyncio.run(permission.require_superuser()(req_spoof))
    assert exc.value.status_code == 401


def test_h1_frontend_no_x_username_injection():
    api_js = Path(__file__).resolve().parents[2] / "web" / "frontend" / "src" / "services" / "api.js"
    text = api_js.read_text(encoding="utf-8")
    assert "X-Username" not in text
    assert "X-Session-Token" in text


# ========== H2：通知 API 鉴权/归属 + Jinja2 SSTI ==========


class _FakeNotificationService:
    def __init__(self):
        self.created_data = None
        self.list_owner = "unset"
        self.logs_owner = "unset"

    async def create_subscription(self, data):
        self.created_data = data
        return _make_subscription(owner=data.get("owner"))

    async def list_subscriptions(self, **kwargs):
        self.list_owner = kwargs.get("owner")
        return [], 0

    async def get_subscription(self, subscription_id):
        return _make_subscription(owner="alice", sid=subscription_id)

    async def update_subscription(self, subscription_id, data):
        return _make_subscription(owner="alice", sid=subscription_id)

    async def delete_subscription(self, subscription_id):
        return True

    async def trigger_subscription(self, subscription_id):
        return SimpleNamespace(
            id=1,
            subscription_id=subscription_id,
            content_summary="0 条目",
            status="sent",
            error_message=None,
            items_count=0,
            retry_count=0,
            created_at=None,
            sent_at=None,
        )

    async def test_subscription(self, subscription_id):
        return {"success": True}

    async def get_notification_logs(self, **kwargs):
        self.logs_owner = kwargs.get("owner")
        return [], 0

    async def get_stats(self):
        return {}

    async def get_templates(self):
        return []


def test_h2_notifications_require_auth_and_ownership(monkeypatch, db_env):
    _create_user_session(db_env, "alice", "user")
    _create_user_session(db_env, "bob", "user")
    _, alice_token = _create_user_session(db_env, "carol", "user")  # 避免重复
    # 重新取 alice/bob token：直接查 DB
    alice_token = db_env.db.query(UserSession).filter_by(username="alice").first().token
    bob_token = db_env.db.query(UserSession).filter_by(username="bob").first().token

    fake = _FakeNotificationService()
    monkeypatch.setattr(notifications_api, "get_notification_service", lambda: fake)

    app = FastAPI()
    app.include_router(notifications_api.router, prefix="/api/notifications")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    # 未登录拒绝
    assert client.get("/api/notifications/subscriptions").status_code == 401
    assert client.post("/api/notifications/subscriptions", json={"name": "x"}).status_code == 401

    # 越权读取他人订阅 -> 403
    resp = client.get(
        "/api/notifications/subscriptions/1",
        headers={"X-Session-Token": bob_token},
    )
    assert resp.status_code == 403

    # 本人可读
    resp = client.get(
        "/api/notifications/subscriptions/1",
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 200

    # 创建时强制归属当前用户（即使请求试图伪造 owner）
    resp = client.post(
        "/api/notifications/subscriptions",
        json={"name": "my-sub", "subscription_type": "webhook", "target_url": "https://example.com/hook"},
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 200
    assert fake.created_data["owner"] == "alice"

    # 列表按用户过滤
    resp = client.get(
        "/api/notifications/subscriptions",
        headers={"X-Session-Token": bob_token},
    )
    assert resp.status_code == 200
    assert fake.list_owner == "bob"

    # 越权触发/测试 -> 403
    assert (
        client.post(
            "/api/notifications/subscriptions/1/trigger",
            headers={"X-Session-Token": bob_token},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/notifications/subscriptions/1/test",
            headers={"X-Session-Token": bob_token},
        ).status_code
        == 403
    )


async def test_h2_template_sandbox_blocks_ssti():
    svc = NotificationService()

    payloads = [
        "{{ ''.__class__.__mro__ }}",
        "{{ ''.__class__.__mro__[1].__subclasses__() }}",
        "{{ cycler.__init__.__globals__.os.popen('id').read() }}",
    ]
    for payload in payloads:
        rendered = await svc.format_content([], payload)
        assert "subclasses" not in rendered
        assert "popen" not in rendered
        assert "uid=" not in rendered
        assert "class" not in rendered

    normal = await svc.format_content(
        [{"title": "热点A", "url": "https://example.com/a", "hot_score": 10, "platform": "test"}],
        "{% for item in items %}{{ item.title }}{% endfor %}",
    )
    assert normal == "热点A"


# ========== H3：RSS 任意文件写入 + 配置鉴权/脱敏/路径穿越 ==========


async def test_h3_rss_export_path_restricted(monkeypatch):
    valid = resolve_rss_export_path("feed-test.xml")
    assert valid.parent == notif_svc_mod.RSS_EXPORT_DIR.resolve()

    for bad in ["../evil.xml", "../../etc/passwd", "/tmp/evil.xml", "a/b.xml", "..\\evil.xml", "bad name.xml"]:
        with pytest.raises(ValueError):
            resolve_rss_export_path(bad)

    svc = NotificationService()
    sub = SimpleNamespace(target_url="../../evil.xml", target_config={})
    assert await svc.send_rss_notification(sub, []) is False

    # 合法纯文件名可写入固定目录
    filename = f"test-{secrets.token_hex(6)}.xml"
    sub_ok = SimpleNamespace(target_url=filename, target_config={})
    try:
        assert await svc.send_rss_notification(sub_ok, [{"title": "t", "url": "https://e.com"}]) is True
        target = notif_svc_mod.RSS_EXPORT_DIR / filename
        assert target.exists()
    finally:
        target = notif_svc_mod.RSS_EXPORT_DIR / filename
        if target.exists():
            target.unlink()


def test_h3_redaction_masks_secret_fields():
    secret_a = secrets.token_urlsafe(16)
    secret_b = secrets.token_urlsafe(16)
    data = {
        "ai": {"api_key": secret_a, "max_tokens": 100},
        "wechat": {"secret": secret_b, "appid": "wx-demo", "mock_mode": False},
        "password": "",
    }
    masked = mask_sensitive_data(data)
    assert masked["ai"]["api_key"] == "***"
    assert masked["ai"]["max_tokens"] == 100
    assert masked["wechat"]["secret"] == "***"
    assert masked["wechat"]["appid"] == "wx-demo"
    assert masked["password"] == ""
    assert is_sensitive_key("api_key") is True
    assert is_sensitive_key("max_tokens") is False


def test_h3_config_requires_superuser_masks_and_restore_safe(monkeypatch, db_env, tmp_path):
    _create_user_session(db_env, "admin", "super_admin")
    _create_user_session(db_env, "alice", "user")
    admin_token = db_env.db.query(UserSession).filter_by(username="admin").first().token
    alice_token = db_env.db.query(UserSession).filter_by(username="alice").first().token

    secret_a = secrets.token_urlsafe(16)
    secret_b = secrets.token_urlsafe(16)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "\n".join(
            [
                "ai:",
                f"  api_key: {secret_a}",
                "  max_tokens: 2048",
                "wechat:",
                f"  secret: {secret_b}",
                "  appid: wx-demo",
                "  mock_mode: false",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config_api, "_get_config_path", lambda: config_path)

    app = FastAPI()
    app.include_router(config_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    assert client.get("/api/config").status_code == 401
    assert client.get("/api/config", headers={"X-Session-Token": alice_token}).status_code == 403

    resp = client.get("/api/config", headers={"X-Session-Token": admin_token})
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert secret_a not in resp.text and secret_b not in resp.text
    assert body["parsed"]["ai"]["api_key"] == "***"
    assert body["parsed"]["ai"]["max_tokens"] == 2048
    assert body["parsed"]["wechat"]["secret"] == "***"
    assert secret_a not in body["raw"] and secret_b not in body["raw"]

    # 模块读取也需要管理员且脱敏
    assert client.get("/api/config/module?module=ai").status_code == 401
    resp_mod = client.get(
        "/api/config/module?module=ai",
        headers={"X-Session-Token": admin_token},
    )
    assert resp_mod.status_code == 200
    assert resp_mod.json()["data"]["value"]["api_key"] == "***"
    assert secret_a not in resp_mod.text

    # restore：未登录 401 / 非管理员 403 / 路径穿越与非法文件名 400
    assert client.post("/api/config/restore?filename=config_20260101_000000.yaml.bak").status_code == 401
    assert (
        client.post(
            "/api/config/restore?filename=config_20260101_000000.yaml.bak",
            headers={"X-Session-Token": alice_token},
        ).status_code
        == 403
    )
    for bad_name in ["../etc/passwd", "config_../x.yaml.bak", "/tmp/config_20260101_000000.yaml.bak", "evil.yaml"]:
        r = client.post(
            f"/api/config/restore?filename={bad_name}",
            headers={"X-Session-Token": admin_token},
        )
        assert r.status_code == 400

    # 合法备份可恢复
    backup_dir = config_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_name = "config_20260101_000000.yaml.bak"
    (backup_dir / backup_name).write_text("ai:\n  api_key: x\n", encoding="utf-8")
    r = client.post(
        f"/api/config/restore?filename={backup_name}",
        headers={"X-Session-Token": admin_token},
    )
    assert r.status_code == 200


def test_h3_sources_config_yaml_protected_and_masked(monkeypatch, db_env):
    _create_user_session(db_env, "admin", "super_admin")
    _create_user_session(db_env, "alice", "user")
    admin_token = db_env.db.query(UserSession).filter_by(username="admin").first().token
    alice_token = db_env.db.query(UserSession).filter_by(username="alice").first().token
    secret = secrets.token_urlsafe(16)
    monkeypatch.setattr(sources_api, "load_config_yaml", lambda: {"ai": {"api_key": secret}})

    app = FastAPI()
    app.include_router(sources_api.router, prefix="/api/sources")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    assert client.get("/api/sources/config-yaml").status_code == 401
    assert (
        client.get(
            "/api/sources/config-yaml",
            headers={"X-Session-Token": alice_token},
        ).status_code
        == 403
    )
    resp = client.get(
        "/api/sources/config-yaml",
        headers={"X-Session-Token": admin_token},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["ai"]["api_key"] == "***"
    assert secret not in resp.text


# ========== H4：SSRF / MIME / 路径穿越 ==========


def test_h4_outbound_url_validator_blocks_non_global(monkeypatch):
    ips = {
        "public.example.com": [ipaddress.ip_address("93.184.216.34")],
        "private.example.com": [ipaddress.ip_address("10.0.0.5")],
        "loopback.example.com": [ipaddress.ip_address("127.0.0.1")],
        "mixed.example.com": [ipaddress.ip_address("8.8.8.8"), ipaddress.ip_address("192.168.1.1")],
        "v6loop.example.com": [ipaddress.ip_address("::1")],
        "linklocal.example.com": [ipaddress.ip_address("169.254.169.254")],
    }
    def fake_resolve(host, port):
        if host in ips:
            return ips[host]
        try:
            return [ipaddress.ip_address(host)]
        except ValueError:
            raise outbound.OutboundURLBlocked(f"无法解析目标主机: {host}")

    monkeypatch.setattr(outbound, "_resolve_host_ips", fake_resolve)

    assert outbound.validate_outbound_url("https://public.example.com/a.png") == "https://public.example.com/a.png"

    for bad in [
        "http://private.example.com/a",
        "http://loopback.example.com/a",
        "http://mixed.example.com/a",
        "http://v6loop.example.com/a",
        "http://linklocal.example.com/a",
        "file:///etc/passwd",
        "ftp://public.example.com/a",
        "http://user:pass@public.example.com/a",
        "http://127.0.0.1:8000/",
        "http://[::1]/",
        "javascript:alert(1)",
    ]:
        with pytest.raises(outbound.OutboundURLBlocked):
            outbound.validate_outbound_url(bad)


async def test_h4_redirect_revalidates_each_hop(monkeypatch):
    ips = {
        "public.example.com": [ipaddress.ip_address("93.184.216.34")],
        "public2.example.com": [ipaddress.ip_address("93.184.216.35")],
        "private.example.com": [ipaddress.ip_address("10.0.0.5")],
    }
    monkeypatch.setattr(outbound, "_resolve_host_ips", lambda host, port: ips[host])

    class FakeResponse:
        def __init__(self, status_code, headers=None):
            self.status_code = status_code
            self.headers = headers or {}

        async def aclose(self):
            pass

    class FakeClient:
        def __init__(self, responses):
            self.responses = list(responses)
            self.urls = []
            self.redirect_flags = []

        async def request(self, method, url, **kwargs):
            self.urls.append(url)
            self.redirect_flags.append(kwargs.get("follow_redirects"))
            return self.responses.pop(0)

    # 公网 -> 内网：必须在发起第二跳前拦截
    client = FakeClient(
        [
            FakeResponse(302, {"location": "http://private.example.com/secret"}),
        ]
    )
    with pytest.raises(outbound.OutboundURLBlocked):
        await outbound.safe_request(client, "GET", "https://public.example.com/start")
    assert client.urls == ["https://public.example.com/start"]
    assert all(flag is False for flag in client.redirect_flags)

    # 公网 -> 公网：允许逐跳跟随
    client2 = FakeClient(
        [
            FakeResponse(302, {"location": "https://public2.example.com/final"}),
            FakeResponse(200),
        ]
    )
    resp = await outbound.safe_request(client2, "GET", "https://public.example.com/start")
    assert resp.status_code == 200
    assert client2.urls == [
        "https://public.example.com/start",
        "https://public2.example.com/final",
    ]


def test_h4_media_proxy_auth_mime_and_headers(monkeypatch, db_env):
    _create_user_session(db_env, "alice", "user")
    alice_token = db_env.db.query(UserSession).filter_by(username="alice").first().token

    app = FastAPI()
    app.include_router(media_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    # 未登录拒绝
    assert client.get("/api/media/proxy?url=https://public.example.com/a.png").status_code == 401

    # 内网地址 SSRF 拒绝
    resp = client.get(
        "/api/media/proxy?url=http://127.0.0.1:8000/admin",
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 400

    # 禁止 text/html 与 svg
    async def fake_limited_html(*args, **kwargs):
        return 200, {"content-type": "text/html; charset=utf-8"}, b"<script>alert(1)</script>"

    monkeypatch.setattr(media_api, "safe_get_limited", fake_limited_html)
    resp = client.get(
        "/api/media/proxy?url=https://public.example.com/a.png",
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 415

    async def fake_limited_svg(*args, **kwargs):
        return 200, {"content-type": "image/svg+xml"}, b"<svg></svg>"

    monkeypatch.setattr(media_api, "safe_get_limited", fake_limited_svg)
    resp = client.get(
        "/api/media/proxy?url=https://public.example.com/a.svg",
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 415

    # 合法图片：nosniff + CSP sandbox
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"0" * 16

    async def fake_limited_png(*args, **kwargs):
        return 200, {"content-type": "image/png"}, png_bytes

    monkeypatch.setattr(media_api, "safe_get_limited", fake_limited_png)
    resp = client.get(
        "/api/media/proxy?url=https://public.example.com/a.png",
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/png")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in resp.headers["content-security-policy"]
    assert resp.content == png_bytes


def test_h4_media_download_auth_and_ssrf(monkeypatch, db_env):
    _create_user_session(db_env, "alice", "user")
    alice_token = db_env.db.query(UserSession).filter_by(username="alice").first().token

    app = FastAPI()
    app.include_router(media_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    assert (
        client.post(
            "/api/media/download",
            json={"url": "http://127.0.0.1/a.png", "media_type": "image"},
        ).status_code
        == 401
    )

    resp = client.post(
        "/api/media/download",
        json={"url": "http://127.0.0.1/a.png", "media_type": "image"},
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 400
    assert db_env.Session().query(MediaItem).count() == 0


async def test_h4_webhook_push_blocks_ssrf(monkeypatch):
    monkeypatch.setattr(
        outbound,
        "_resolve_host_ips",
        lambda host, port: [ipaddress.ip_address("127.0.0.1")],
    )
    svc = NotificationService()
    sub = SimpleNamespace(
        target_url="http://hooks.example.com/internal",
        target_config={},
    )
    try:
        assert await svc.send_webhook_notification(sub, {"items": []}) is False
    finally:
        await svc.close()


async def test_h4_wechat_files_path_traversal():
    assert wechat_api._validate_wemp_file_path("avatars/a.jpg") == "avatars/a.jpg"
    for bad in [
        "../config.yaml",
        "avatars/../../etc/passwd",
        "/etc/passwd",
        "%2e%2e/secret",
        "avatars/%2e%2e/%2e%2e/config.yaml",
        "other/a.jpg",
        "avatars/..\\config.yaml",
    ]:
        with pytest.raises(HTTPException) as exc:
            await wechat_api.proxy_wemp_files(bad, None)
        assert exc.value.status_code == 400


# ========== H6：SSO Token 越权 + 硬编码密钥 ==========


def test_h6_sso_secret_must_come_from_env(monkeypatch):
    monkeypatch.delenv("WEMP_SSO_SECRET", raising=False)
    svc = SSOService()
    assert svc.sso_secret == ""
    svc._cache_token("alice", {"access_token": "tok-demo", "expires_in": 3600})

    with pytest.raises(RuntimeError):
        svc.generate_sso_url("alice")

    params = {
        "sso_user": "alice",
        "sso_token": "tok-demo",
        "sso_time": str(int(datetime.now().timestamp())),
        "sso_sign": "0" * 64,
    }
    assert svc.verify_sso_params(params) is False

    secret = secrets.token_urlsafe(32)
    monkeypatch.setenv("WEMP_SSO_SECRET", secret)
    svc2 = SSOService()
    svc2._cache_token("alice", {"access_token": "tok-demo", "expires_in": 3600})
    url = svc2.generate_sso_url("alice")
    query = parse_qs(urlparse(url).query)
    params = {k: v[0] for k, v in query.items()}
    assert svc2.verify_sso_params(params) is True
    assert params["sso_sign"] != "0" * 64

    # 篡改参数后验签失败
    tampered = dict(params)
    tampered["sso_token"] = "other-token"
    assert svc2.verify_sso_params(tampered) is False


def test_h6_sso_api_requires_auth_and_self_only(monkeypatch, db_env):
    _create_user_session(db_env, "alice", "user")
    _create_user_session(db_env, "bob", "user")
    alice_token = db_env.db.query(UserSession).filter_by(username="alice").first().token
    bob_token = db_env.db.query(UserSession).filter_by(username="bob").first().token

    fake_sso = SimpleNamespace(
        _token_cache={
            "alice": {"expires_at": datetime.now() + timedelta(hours=1)},
            "bob": {"expires_at": datetime.now() + timedelta(hours=1)},
        },
        _get_cached_token=lambda username: fake_sso._token_cache.get(username),
        generate_sso_url=lambda username, target="/": f"/wemp?user={username}&target={target}",
    )
    monkeypatch.setattr(sso_service_mod, "get_sso_service", lambda: fake_sso)

    app = FastAPI()
    app.include_router(sso_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    client = TestClient(app)

    assert client.get("/api/sso/generate-url?username=alice").status_code == 401
    assert client.post("/api/sso/logout", json={"username": "alice"}).status_code == 401

    # 越权读取/操作他人 SSO Token -> 403
    resp = client.get(
        "/api/sso/generate-url?username=bob",
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 403
    resp = client.post(
        "/api/sso/logout",
        json={"username": "bob"},
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 403
    assert "bob" in fake_sso._token_cache

    # 本人操作允许
    resp = client.get(
        "/api/sso/generate-url?username=alice",
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 200
    assert resp.json()["success"] is True

    resp = client.post(
        "/api/sso/logout",
        json={"username": "alice"},
        headers={"X-Session-Token": alice_token},
    )
    assert resp.status_code == 200
    assert "alice" not in fake_sso._token_cache


# ========== H7：种子账号 + 脚本硬编码凭据 ==========


def test_h7_seed_users_no_testuser_and_random_or_env_password(monkeypatch, db_env):
    generated = secrets.token_urlsafe(20)
    monkeypatch.delenv("INIT_ADMIN_PASSWORD", raising=False)
    monkeypatch.setattr(auth_api, "generate_temp_password", lambda length=16: generated)

    auth_api.init_seed_users(db_env.db)

    users = db_env.db.query(User).all()
    assert [u.username for u in users] == ["admin"]
    admin = users[0]
    assert admin.role == "super_admin"
    assert admin.force_change_password is True
    assert verify_password(generated, admin.password_hash) is True
    assert db_env.db.query(User).filter_by(username="testuser").first() is None


def test_h7_seed_admin_password_from_env(monkeypatch, db_env):
    env_password = secrets.token_urlsafe(20)
    monkeypatch.setenv("INIT_ADMIN_PASSWORD", env_password)
    monkeypatch.setattr(
        auth_api,
        "generate_temp_password",
        lambda length=16: (_ for _ in ()).throw(AssertionError("不应生成随机密码")),
    )

    auth_api.init_seed_users(db_env.db)
    admin = db_env.db.query(User).filter_by(username="admin").first()
    assert admin is not None
    assert admin.force_change_password is False
    assert verify_password(env_password, admin.password_hash) is True
    assert db_env.db.query(User).filter_by(username="testuser").first() is None


def test_h7_scripts_have_no_hardcoded_credentials():
    root = Path(__file__).resolve().parents[2]
    helper = (root / "deploy_ssh_helper.py").read_text(encoding="utf-8")
    assert "DEPLOY_SSH_PASSWORD" in helper
    assert "DEPLOY_SSH_KEY" in helper
    assert 'parser.add_argument("--password", default=None' in helper
    assert 'default="' not in helper.split('parser.add_argument("--password"', 1)[1].split(")", 1)[0]

    for name in ["2_upload.ps1", "deploy_testplatv1.ps1", "deploy_to_ubuntu.ps1"]:
        text = (root / name).read_text(encoding="utf-8")
        assert "DEPLOY_SSH_PASSWORD" in text
        # 不再出现硬编码密码参数默认值
        assert not any(
            line.strip().startswith(("$ServerPassword = \"", "[string]$Password      = \"", "[string]$Password = \""))
            for line in text.splitlines()
        )
        assert "写入密码" not in text

    remote_sh = (root / "deploy_remote_testplatv1.sh").read_text(encoding="utf-8")
    assert "DEPLOY_SUDO_PASSWORD" in remote_sh
    import re

    assert not re.search(r'sudo\s+-S[^\n]*<<<\s*"\d+', remote_sh)
    assert '<<< "$SUDO_PASSWORD"' in remote_sh


# ========== H8：微信扫码 mock 模式默认关闭 ==========


def test_h8_wechat_mock_disabled_by_default(monkeypatch):
    monkeypatch.delenv("WECHAT_LOGIN_MOCK_MODE", raising=False)
    monkeypatch.setattr(wx_svc, "get_wechat_config", lambda: {"enabled": False})
    wx_svc.QR_SESSIONS.clear()

    with pytest.raises(ValueError):
        wx_svc.prepare_qr(False, "http://localhost:8000")

    result = wx_svc.mock_scan("any-ticket")
    assert result["ok"] is False
    assert result["reason"] == "mock_disabled"

    # 显式开启开发环境变量后才允许 mock 扫码
    monkeypatch.setenv("WECHAT_LOGIN_MOCK_MODE", "true")
    data = wx_svc.prepare_qr(False, "http://localhost:8000")
    assert data["mode"] == "mock"
    assert "mock-scan" in data["qr_content"]
    scan = wx_svc.mock_scan(data["ticket"])
    assert scan["ok"] is True
    wx_svc.QR_SESSIONS.clear()


def test_h8_wechat_real_mode_default_and_api_rejects_mock(monkeypatch):
    monkeypatch.delenv("WECHAT_LOGIN_MOCK_MODE", raising=False)
    wx_svc.QR_SESSIONS.clear()
    cfg = {
        "enabled": True,
        "appid": "wx" + secrets.token_hex(4),
        "secret": secrets.token_hex(16),
    }
    monkeypatch.setattr(wx_svc, "get_wechat_config", lambda: cfg)
    data = wx_svc.prepare_qr(False, "http://localhost:8000")
    assert data["mode"] == "wechat"
    assert data["qr_url"].startswith("https://open.weixin.qq.com/connect/qrconnect")
    wx_svc.QR_SESSIONS.clear()

    # 未开启 mock 环境变量时，API 拒绝 mock-scan / prepare（无真实配置）
    monkeypatch.setattr(wx_svc, "get_wechat_config", lambda: {})
    app = FastAPI()
    app.include_router(wechat_login_api.router, prefix="/api")
    client = TestClient(app)

    assert client.post("/api/wechat-login/qr/prepare", json={"remember_me": False}).status_code == 400
    assert client.post("/api/wechat-login/qr/mock-scan?ticket=x").status_code == 403
    assert client.get("/api/wechat-login/qr/mock-scan?ticket=x").status_code == 403

    monkeypatch.setenv("WECHAT_LOGIN_MOCK_MODE", "true")
    resp = client.post("/api/wechat-login/qr/prepare", json={"remember_me": False})
    assert resp.status_code == 200
    ticket = resp.json()["data"]["ticket"]
    assert client.post(f"/api/wechat-login/qr/mock-scan?ticket={ticket}").status_code == 200
    wx_svc.QR_SESSIONS.clear()
