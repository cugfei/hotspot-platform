#!/usr/bin/env python
# coding=utf-8
"""针对已启动后端的 Casdoor 登录端到端 HTTP 验证。

用法：
    # 先启动后端（.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000）
    CASDOOR_ADMIN_USER=admin CASDOOR_ADMIN_PASSWORD=... \
        .venv/bin/python scripts/casdoor_e2e_http.py

流程：请求 /api/auth/casdoor/login 拿 state Cookie 与 authorize 参数 -> 用测试账号在
Casdoor /api/login 签发 code（模拟 Casdoor 登录页）-> 回跳本平台 /api/auth/casdoor/callback
-> 从 Location fragment 取 session token -> 调 /api/auth/me 验证身份与角色。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.services.casdoor_service import get_casdoor_service  # noqa: E402

BASE_URL = os.environ.get("CASDOOR_E2E_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def main() -> int:
    username = os.environ.get("CASDOOR_ADMIN_USER", "").strip()
    password = os.environ.get("CASDOOR_ADMIN_PASSWORD", "")
    if not username or not password:
        print("请通过环境变量 CASDOOR_ADMIN_USER / CASDOOR_ADMIN_PASSWORD 提供测试凭据", file=sys.stderr)
        return 2

    svc = get_casdoor_service()
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        status = client.get(f"{BASE_URL}/api/auth/casdoor/status")
        status.raise_for_status()
        st = status.json()
        if not st.get("enabled"):
            print(f"后端 Casdoor 未启用: {st}", file=sys.stderr)
            return 1
        print(f"[e2e] status: enabled={st['enabled']} endpoint={st['endpoint']}")

        login = client.get(f"{BASE_URL}/api/auth/casdoor/login", params={"next": "/", "remember_me": "true"})
        if login.status_code != 302:
            print(f"/login 未返回 302: {login.status_code} {login.text[:200]}", file=sys.stderr)
            return 1
        authorize_url = login.headers["location"]
        auth_q = parse_qs(urlparse(authorize_url).query)
        state_cookie = login.cookies.get("casdoor_oauth_state")
        binding_cookie = login.cookies.get("casdoor_exchange_binding")
        if not state_cookie or not binding_cookie:
            print("未收到 state / binding Cookie", file=sys.stderr)
            return 1
        print(f"[e2e] authorize 参数: client_id={auth_q['client_id'][0]} redirect_uri={auth_q['redirect_uri'][0]}")

        # 模拟 Casdoor 登录页提交（真实浏览器中由 Casdoor 前端完成）
        params = {
            "clientId": auth_q["client_id"][0],
            "redirectUri": auth_q["redirect_uri"][0],
            "responseType": "code",
            "scope": auth_q["scope"][0],
            "state": auth_q["state"][0],
            "nonce": auth_q["nonce"][0],
            "code_challenge": auth_q["code_challenge"][0],
            "code_challenge_method": auth_q["code_challenge_method"][0],
        }
        body = {
            "application": svc.config.application,
            "organization": svc.config.organization,
            "username": username,
            "password": password,
            "type": "code",
            "signinMethod": "Password",
        }
        code_resp = httpx.post(f"{svc.config.endpoint}/api/login", params=params, json=body, timeout=30)
        code_resp.raise_for_status()
        code_data = code_resp.json()
        if code_data.get("status") != "ok":
            print(f"Casdoor 签发 code 失败: {code_data.get('msg')}", file=sys.stderr)
            return 1
        code = code_data["data"]

        cb = client.get(
            f"{BASE_URL}/api/auth/casdoor/callback",
            params={"code": code, "state": auth_q["state"][0]},
        )
        if cb.status_code != 302:
            print(f"callback 未返回 302: {cb.status_code} {cb.text[:300]}", file=sys.stderr)
            return 1
        location = cb.headers.get("location", "")
        print(f"[e2e] callback -> {location.split('#')[0]}#...")
        if "#casdoor_code=" not in location:
            print(f"callback 未返回一次性短码: {location}", file=sys.stderr)
            return 1
        if "casdoor_token" in location:
            print("callback 不应在 URL 中直接返回会话 token", file=sys.stderr)
            return 1
        fragment = parse_qs(location.split("#", 1)[1])
        exchange_code = fragment["casdoor_code"][0]

        # 缺少绑定 Cookie 的客户端无法兑换短码
        other = httpx.Client(timeout=30, follow_redirects=False)
        try:
            r_no_bind = other.post(f"{BASE_URL}/api/auth/casdoor/exchange", json={"code": exchange_code})
            if r_no_bind.status_code != 400:
                print(f"无绑定 Cookie 兑换应失败，实际: {r_no_bind.status_code} {r_no_bind.text[:200]}", file=sys.stderr)
                return 1
        finally:
            other.close()

        r_ok = client.post(f"{BASE_URL}/api/auth/casdoor/exchange", json={"code": exchange_code})
        if r_ok.status_code != 200:
            print(f"短码兑换会话失败: {r_ok.status_code} {r_ok.text[:300]}", file=sys.stderr)
            return 1
        exchange_data = r_ok.json()
        token = exchange_data.get("token")
        if not token or exchange_data.get("remember_me") is not True:
            print(f"兑换响应异常: {exchange_data}", file=sys.stderr)
            return 1
        exchange_user = exchange_data.get("user") or {}
        if exchange_user.get("role") != "super_admin":
            print(f"管理员白名单映射失败: {exchange_user}", file=sys.stderr)
            return 1

        # 一次性：重复兑换必须失败
        r_replay = client.post(f"{BASE_URL}/api/auth/casdoor/exchange", json={"code": exchange_code})
        if r_replay.status_code != 400:
            print(f"重复兑换短码应失败，实际: {r_replay.status_code}", file=sys.stderr)
            return 1

        me = client.get(f"{BASE_URL}/api/auth/me", headers={"X-Session-Token": token})
        if me.status_code != 200:
            print(f"/api/auth/me 失败: {me.status_code} {me.text[:200]}", file=sys.stderr)
            return 1
        user = me.json()
        assert user["username"] == exchange_user.get("username"), user
        assert user["role"] == "super_admin", user
        print(
            f"[e2e] /api/auth/me: username={user['username']} role={user['role']} "
            f"nickname={user.get('nickname')} remember_me={exchange_data.get('remember_me')}"
        )
        print("E2E OK")
        return 0

if __name__ == "__main__":
    raise SystemExit(main())
