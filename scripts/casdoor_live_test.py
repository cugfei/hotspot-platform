#!/usr/bin/env python
# coding=utf-8
"""真实 Casdoor 联调测试（不依赖浏览器）。

用法：
    CASDOOR_ADMIN_USER=admin CASDOOR_ADMIN_PASSWORD=... \
        .venv/bin/python scripts/casdoor_live_test.py

流程：管理员会话登录 Casdoor -> 模拟 Casdoor 登录页以 type=code 签发授权码
-> 调用 CasdoorService 换 token / 校验 id_token / 拉 userinfo / 映射本地用户。
凭据仅从环境变量读取，不落盘。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.models import Base, User  # noqa: E402
from app.services.casdoor_service import (  # noqa: E402
    _pkce_challenge,
    get_casdoor_service,
    map_casdoor_user,
)


def main() -> int:
    username = os.environ.get("CASDOOR_ADMIN_USER", "").strip()
    password = os.environ.get("CASDOOR_ADMIN_PASSWORD", "")
    if not username or not password:
        print("请通过环境变量 CASDOOR_ADMIN_USER / CASDOOR_ADMIN_PASSWORD 提供测试凭据", file=sys.stderr)
        return 2

    svc = get_casdoor_service()
    if not svc.enabled:
        print("Casdoor 未启用或 .env 配置不完整，请先运行 scripts/casdoor_provision.py", file=sys.stderr)
        return 2

    discovery = svc.get_discovery()
    print(f"[live] discovery issuer={discovery['issuer']}")

    _, payload = svc.create_state_cookie(next_path="/", remember_me=False)
    challenge = _pkce_challenge(payload["code_verifier"])
    params = {
        "clientId": svc.config.client_id,
        "redirectUri": payload["redirect_uri"],
        "responseType": "code",
        "scope": svc.config.scopes,
        "state": payload["state"],
        "nonce": payload["nonce"],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    body = {
        "application": svc.config.application,
        "organization": svc.config.organization,
        "username": username,
        "password": password,
        "type": "code",
        "signinMethod": "Password",
    }
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        resp = client.post(f"{svc.config.endpoint}/api/login", params=params, json=body)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "ok":
            print(f"Casdoor 授权码签发失败: {data.get('msg')}", file=sys.stderr)
            return 1
        code = data.get("data")
        if not code:
            print("Casdoor 未返回授权码", file=sys.stderr)
            return 1
        print(f"[live] 已获取授权码: {str(code)[:12]}...")

    token_data = svc.exchange_code(code, payload["code_verifier"], payload["redirect_uri"])
    assert token_data.get("access_token") and token_data.get("id_token"), "token 响应缺少必要字段"
    claims = svc.validate_id_token(token_data["id_token"], nonce=payload["nonce"])
    userinfo = svc.fetch_userinfo(token_data["access_token"])

    assert claims.get("sub") == userinfo.get("sub"), "id_token sub 与 userinfo sub 不一致"
    assert userinfo.get("preferred_username") == username, f"用户名不一致: {userinfo.get('preferred_username')}"
    assert claims.get("isAdmin") is True, "测试账号应为 Casdoor 管理员"
    print(
        f"[live] id_token/userinfo 校验通过: sub={claims['sub']} "
        f"preferred_username={userinfo.get('preferred_username')} isAdmin={claims.get('isAdmin')}"
    )

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[User.__table__])
    db = sessionmaker(bind=engine)()
    try:
        user = map_casdoor_user(db, claims, userinfo, svc.config)
        assert user.username == username
        assert user.role == "super_admin", "测试账号需配置在 CASDOOR_SUPER_ADMIN_USERS 白名单中"
        assert user.casdoor_sub == claims["sub"]
        user2 = map_casdoor_user(db, claims, userinfo, svc.config)
        assert user2.username == user.username and db.query(User).count() == 1
        print(f"[live] 本地用户映射通过: username={user.username} role={user.role}")
    finally:
        db.close()

    print("LIVE TEST OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
