# coding=utf-8
"""PR #3 审核问题回归测试（2 个功能回归 + 3 个中危加固，不访问真实网络）。"""

from __future__ import annotations

import asyncio
import ipaddress
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models as app_models
from app.api import assistant as assistant_api
from app.api import auth as auth_api
from app.api import keywords as keywords_api
from app.api import media as media_api
from app.core import outbound, request_guard
from app.core.database import get_db as core_get_db
from app.core.security import hash_password
from app.models import (
    Base,
    MediaItem,
    User,
    UserSession,
    get_db as models_get_db,
)
from app.services import assistant_service as assistant_service_mod
from app.services import mcp_tools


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


def _wire_db(monkeypatch, app: FastAPI, env):
    monkeypatch.setattr(auth_api, "get_db", env.gen)
    monkeypatch.setattr(app_models, "get_db", env.gen)
    app.dependency_overrides[core_get_db] = env.gen
    app.dependency_overrides[models_get_db] = env.gen


def _create_user_session(env, username: str, role: str = "user"):
    user = User(
        username=username,
        password_hash=hash_password(secrets.token_urlsafe(24)),
        role=role,
        is_active=True,
    )
    env.db.add(user)
    env.db.commit()
    token = secrets.token_hex(32)
    env.db.add(
        UserSession(
            token=auth_api.hash_session_token(token),
            username=username,
            role=role,
            created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(hours=1),
        )
    )
    env.db.commit()
    return user, token


# ========== 1. 关键词批量匹配：普通用户可用，管理接口仍限超管 ==========


def test_keywords_batch_match_allows_normal_user(monkeypatch, db_env, tmp_path):
    cfg = tmp_path / "frequency_words.txt"
    cfg.write_text("[GLOBAL_FILTER]\n\n[WORD_GROUPS]\n[AI]\nAI\n", encoding="utf-8")
    monkeypatch.setattr(keywords_api, "_get_config_path", lambda: cfg)

    app = FastAPI()
    app.include_router(keywords_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    _user, token = _create_user_session(db_env, "alice", "user")
    client = TestClient(app)

    # 热榜页关键词筛选：普通登录用户可调用 batch-match
    resp = client.post(
        "/api/keywords/batch-match",
        json={"titles": ["AI 新进展", "无关标题"]},
        headers={"X-Session-Token": token},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["total"] == 2
    assert body["data"]["results"][0]["has_match"] is True
    assert body["data"]["results"][1]["has_match"] is False

    # 管理接口仍拒绝普通用户
    assert client.get(
        "/api/keywords/config", headers={"X-Session-Token": token}
    ).status_code == 403
    assert client.put(
        "/api/keywords/config",
        json={"content": "x"},
        headers={"X-Session-Token": token},
    ).status_code == 403
    assert client.get(
        "/api/keywords/parsed", headers={"X-Session-Token": token}
    ).status_code == 403
    assert client.post(
        "/api/keywords/validate",
        json={"content": "x"},
        headers={"X-Session-Token": token},
    ).status_code == 403
    assert client.post(
        "/api/keywords/test-match?title=AI",
        headers={"X-Session-Token": token},
    ).status_code == 403
    assert client.get(
        "/api/keywords/backups", headers={"X-Session-Token": token}
    ).status_code == 403

    # 未登录仍 401
    assert client.post(
        "/api/keywords/batch-match", json={"titles": ["AI"]}
    ).status_code == 401


# ========== 2. 个人中心改密后前端清理登录态并跳转登录页 ==========


def test_change_password_frontend_clears_session_and_redirects():
    jsx = (
        Path(__file__).resolve().parents[2]
        / "web"
        / "frontend"
        / "src"
        / "pages"
        / "ProfilePage.jsx"
    ).read_text(encoding="utf-8")
    assert "useNavigate" in jsx
    assert "navigate('/login'" in jsx
    # 改密成功后必须清理本地登录态（logout -> clearAuth 清除 trendradar_token 等）
    assert "await logout(false)" in jsx
    assert "重新登录" in jsx

    auth_jsx = (
        Path(__file__).resolve().parents[2]
        / "web"
        / "frontend"
        / "src"
        / "contexts"
        / "AuthContext.jsx"
    ).read_text(encoding="utf-8")
    assert "localStorage.removeItem(TOKEN_KEY)" in auth_jsx
    assert "TOKEN_KEY = 'trendradar_token'" in auth_jsx


# ========== 3. 历史无主 assistant 会话：普通用户不能认领，仅超管可访问 ==========


def _seed_legacy_session(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant_service_mod, "_db_path", tmp_path / "assistant.db")
    monkeypatch.setattr(assistant_service_mod, "_engine", None)
    monkeypatch.setattr(assistant_service_mod, "_session_factory", None)
    factory = assistant_service_mod._get_session_factory()
    db = factory()
    now = datetime.utcnow()
    db.add(
        assistant_service_mod.ChatSession(
            id="s-legacy",
            title="legacy",
            owner=None,
            message_count=1,
            created_at=now,
            updated_at=now,
        )
    )
    db.add(
        assistant_service_mod.ChatMessage(
            session_id="s-legacy", role="user", content="secret history", created_at=now
        )
    )
    db.commit()
    db.close()
    return factory


def _new_service():
    svc = assistant_service_mod.AssistantService.__new__(
        assistant_service_mod.AssistantService
    )
    svc._contexts = {}
    svc._system_prompt = ""
    return svc


def test_assistant_legacy_session_normal_user_cannot_claim(monkeypatch, tmp_path):
    factory = _seed_legacy_session(tmp_path, monkeypatch)
    svc = _new_service()

    with pytest.raises(PermissionError):
        asyncio.run(svc.ensure_session_access("s-legacy", "alice"))
    with pytest.raises(PermissionError):
        asyncio.run(
            svc._get_or_create_context("s-legacy", owner="alice", allow_claim=False)
        )

    db = factory()
    legacy = db.query(assistant_service_mod.ChatSession).filter_by(id="s-legacy").first()
    assert legacy.owner is None
    db.close()
    assert "s-legacy" not in svc._contexts

    # 内存 context 分支同样不可被普通用户认领
    svc._contexts["s-mem-legacy"] = assistant_service_mod.DialogueContext(
        session_id="s-mem-legacy", messages=[], owner=None
    )
    with pytest.raises(PermissionError):
        asyncio.run(svc._get_or_create_context("s-mem-legacy", owner="alice"))
    with pytest.raises(PermissionError):
        asyncio.run(svc.ensure_session_access("s-mem-legacy", "alice"))
    assert svc._contexts["s-mem-legacy"].owner is None

    # 超管可访问并认领
    ctx = asyncio.run(
        svc._get_or_create_context("s-legacy", owner="root", allow_claim=True)
    )
    assert ctx.owner == "root"
    assert any(m.get("content") == "secret history" for m in ctx.messages)
    db = factory()
    legacy = db.query(assistant_service_mod.ChatSession).filter_by(id="s-legacy").first()
    assert legacy.owner == "root"
    db.close()

    # 超管同样可经 ensure_session_access 认领无主会话
    db = factory()
    now = datetime.utcnow()
    db.add(
        assistant_service_mod.ChatSession(
            id="s-legacy-2",
            title="legacy2",
            owner=None,
            message_count=0,
            created_at=now,
            updated_at=now,
        )
    )
    db.commit()
    db.close()
    asyncio.run(svc.ensure_session_access("s-legacy-2", "root", allow_claim=True))
    db = factory()
    assert (
        db.query(assistant_service_mod.ChatSession).filter_by(id="s-legacy-2").first().owner
        == "root"
    )
    db.close()


def test_assistant_route_rejects_normal_user_claiming_legacy_session(
    monkeypatch, db_env, tmp_path
):
    factory = _seed_legacy_session(tmp_path, monkeypatch)
    app = FastAPI()
    app.include_router(assistant_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    _user, token = _create_user_session(db_env, "alice", "user")
    client = TestClient(app)

    resp = client.post(
        "/api/assistant/chat",
        json={"message": "hi", "session_id": "s-legacy"},
        headers={"X-Session-Token": token},
    )
    assert resp.status_code == 403
    stream_resp = client.post(
        "/api/assistant/chat",
        json={"message": "hi", "session_id": "s-legacy", "stream": True},
        headers={"X-Session-Token": token},
    )
    assert stream_resp.status_code == 403
    db = factory()
    legacy = db.query(assistant_service_mod.ChatSession).filter_by(id="s-legacy").first()
    assert legacy.owner is None
    db.close()


# ========== 4. CORS 白名单写入归一化后的来源 ==========


def test_cors_allowed_origins_are_normalized(monkeypatch):
    monkeypatch.setenv(
        "CORS_ALLOWED_ORIGINS",
        "HTTPS://Example.COM:443/, HTTP://LocalHost:80, https://b.example.com:8443/, https://example.com",
    )
    origins = request_guard.get_cors_allowed_origins()
    assert origins == [
        "https://example.com",
        "http://localhost",
        "https://b.example.com:8443",
    ]
    # 不再保留原始未归一化字符串
    assert "HTTPS://Example.COM:443/" not in origins


# ========== 5a. 删除媒体接口收紧为超管 ==========


def test_delete_media_item_requires_superuser(monkeypatch, db_env, tmp_path):
    storage_root = tmp_path / "storage"
    storage_root.mkdir()
    monkeypatch.setattr(media_api.media_service, "storage_root", storage_root)

    file_path = storage_root / "sample.png"
    file_path.write_bytes(b"png-data")
    item = MediaItem(
        original_url="https://example.com/sample.png",
        stored_path="sample.png",
        status="success",
    )
    db_env.db.add(item)
    db_env.db.commit()
    item_id = item.id

    app = FastAPI()
    app.include_router(media_api.router, prefix="/api")
    _wire_db(monkeypatch, app, db_env)
    _user, normal_token = _create_user_session(db_env, "alice", "user")
    _admin, admin_token = _create_user_session(db_env, "root", "super_admin")
    client = TestClient(app)

    # 普通用户禁止删除，文件与记录保持不变
    resp = client.delete(
        f"/api/media/items/{item_id}", headers={"X-Session-Token": normal_token}
    )
    assert resp.status_code == 403
    assert file_path.exists()
    assert db_env.db.query(MediaItem).filter_by(id=item_id).first() is not None

    # 超管可删除
    resp = client.delete(
        f"/api/media/items/{item_id}", headers={"X-Session-Token": admin_token}
    )
    assert resp.status_code == 200
    assert not file_path.exists()
    assert db_env.db.query(MediaItem).filter_by(id=item_id).first() is None


# ========== 5b. live_fetch 实时抓取补统一 SSRF 校验 ==========


def test_crawl_url_blocks_private_and_metadata_addresses(monkeypatch):
    monkeypatch.setattr(
        outbound,
        "_resolve_host_ips",
        lambda host, port: [ipaddress.ip_address(host)],
    )
    for url in (
        "http://127.0.0.1:8000/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "file:///etc/passwd",
    ):
        with pytest.raises(outbound.OutboundURLBlocked):
            asyncio.run(mcp_tools._crawl_url(url))


def test_crawl_url_allows_public_and_passes_validated_url(monkeypatch):
    captured = {}

    class _FakeCrawler:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def arun(self, url):
            captured["url"] = url
            return SimpleNamespace(markdown="# ok")

    fake_mod = ModuleType("crawl4ai")
    fake_mod.AsyncWebCrawler = _FakeCrawler
    monkeypatch.setitem(sys.modules, "crawl4ai", fake_mod)
    monkeypatch.setattr(
        outbound,
        "_resolve_host_ips",
        lambda host, port: [ipaddress.ip_address("93.184.216.34")],
    )
    assert asyncio.run(mcp_tools._crawl_url("https://example.com/a")) == "# ok"
    assert captured["url"] == "https://example.com/a"


def test_live_fetch_validates_url_when_live_crawl_enabled(monkeypatch):
    monkeypatch.setenv("LIVE_CRAWL", "1")

    async def _empty_rss(limit=20):
        return {"articles": []}

    async def _empty_hotspots(limit=20):
        return {"items": []}

    monkeypatch.setattr(mcp_tools, "rss_aggregate_handler", _empty_rss)
    monkeypatch.setattr(mcp_tools, "search_hotspots_handler", _empty_hotspots)

    result = asyncio.run(
        mcp_tools.live_fetch_handler(url="http://127.0.0.1:8000/admin", limit=5)
    )
    assert result["url_content"] is None
    assert "url_error" in result
    assert "非公网" in result["url_error"] or "不允许" in result["url_error"]