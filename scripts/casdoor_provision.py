#!/usr/bin/env python
# coding=utf-8
"""在 Casdoor 中幂等创建热点平台专用应用，并把 OIDC 配置写入本地 .env。

用法：
    CASDOOR_ADMIN_USER=admin CASDOOR_ADMIN_PASSWORD=... \
        .venv/bin/python scripts/casdoor_provision.py

凭据只从环境变量读取，不写入任何文件；生成的 .env 已在 .gitignore 中忽略。
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"

ENDPOINT = os.environ.get("CASDOOR_ENDPOINT", "https://sso.yizhidao858.com").rstrip("/")
APP_OWNER = os.environ.get("CASDOOR_APP_OWNER", "admin")
APP_NAME = os.environ.get("CASDOOR_APPLICATION", "hotspot-platform")
ORG = os.environ.get("CASDOOR_ORGANIZATION", "built-in")
REDIRECT_URI = os.environ.get("CASDOOR_REDIRECT_URI", "http://localhost:8000/api/auth/casdoor/callback")

REDIRECT_URIS = [
    "http://localhost:8000/api/auth/casdoor/callback",
    "http://127.0.0.1:8000/api/auth/casdoor/callback",
    "http://localhost:5173/api/auth/casdoor/callback",
    "http://127.0.0.1:5173/api/auth/casdoor/callback",
    "https://hotplat.isxrtv.cn/api/auth/casdoor/callback",
]
if REDIRECT_URI not in REDIRECT_URIS:
    REDIRECT_URIS.insert(0, REDIRECT_URI)


def _login(client: httpx.Client, username: str, password: str) -> None:
    resp = client.post(
        f"{ENDPOINT}/api/login",
        json={
            "application": "app-built-in",
            "organization": ORG,
            "username": username,
            "password": password,
            "type": "login",
        },
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != "ok":
        raise RuntimeError(f"Casdoor 管理员登录失败: {data.get('msg')}")
    if not client.cookies.get("casdoor_session_id"):
        raise RuntimeError("Casdoor 管理员登录成功但未返回 casdoor_session_id Cookie")


def _get_application(client: httpx.Client, app_id: str) -> dict | None:
    resp = client.get(f"{ENDPOINT}/api/get-application", params={"id": app_id})
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != "ok":
        raise RuntimeError(f"读取应用失败: {data.get('msg')}")
    return data.get("data")


def _build_application(base: dict, client_id: str, client_secret: str) -> dict:
    app = dict(base or {})
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    app.update(
        {
            "owner": APP_OWNER,
            "name": APP_NAME,
            "organization": ORG,
            "displayName": "Hotspot Platform",
            "description": "热点发现平台统一身份认证",
            "clientId": client_id,
            "clientSecret": client_secret,
            "redirectUris": REDIRECT_URIS,
            "grantTypes": ["authorization_code", "refresh_token"],
            "enablePassword": True,
            "enableSignUp": False,
            "enableSigninSession": False,
            "tokenFormat": "JWT",
            "createdTime": now,
        }
    )
    # 清理只读/敏感占位字段
    for key in ("previousClientSecret", "previousClientSecretExpireTime"):
        app.pop(key, None)
    return app


def _read_env_value(key: str) -> str:
    if not ENV_PATH.exists():
        return ""
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def _upsert_env(values: dict[str, str]) -> None:
    lines: list[str] = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()

    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in values:
            if key not in seen:
                out.append(f"{key}={values[key]}")
                seen.add(key)
            continue
        out.append(line)
    if out and out[-1].strip():
        out.append("")
    for key, value in values.items():
        if key not in seen:
            out.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
    try:
        os.chmod(ENV_PATH, 0o600)
    except OSError:
        pass


def main() -> int:
    username = os.environ.get("CASDOOR_ADMIN_USER", "").strip()
    password = os.environ.get("CASDOOR_ADMIN_PASSWORD", "")
    if not username or not password:
        print("请通过环境变量 CASDOOR_ADMIN_USER / CASDOOR_ADMIN_PASSWORD 提供 Casdoor 管理员凭据", file=sys.stderr)
        return 2

    app_id = f"{APP_OWNER}/{APP_NAME}"
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        _login(client, username, password)
        existing = _get_application(client, app_id)

        if existing:
            print(f"[provision] 应用已存在: {app_id}，跳过创建")
            client_id = existing.get("clientId") or ""
            client_secret = existing.get("clientSecret") or ""
            if not client_secret or client_secret == "***":
                # 已存在但 secret 被掩码时，生成新 secret 并更新应用
                client_secret = secrets.token_hex(20)
                existing["clientSecret"] = client_secret
                existing["redirectUris"] = sorted(set((existing.get("redirectUris") or []) + REDIRECT_URIS))
                existing["grantTypes"] = ["authorization_code", "refresh_token"]
                existing["enablePassword"] = True
                existing["enableSignUp"] = False
                resp = client.post(
                    f"{ENDPOINT}/api/update-application",
                    params={"id": app_id},
                    json=existing,
                )
                resp.raise_for_status()
                if resp.json().get("status") != "ok":
                    raise RuntimeError(f"更新应用失败: {resp.json().get('msg')}")
                print("[provision] 已更新应用回调地址与密钥")
            else:
                # 确保回调地址完整
                merged = sorted(set((existing.get("redirectUris") or []) + REDIRECT_URIS))
                if merged != sorted(existing.get("redirectUris") or []):
                    existing["redirectUris"] = merged
                    resp = client.post(
                        f"{ENDPOINT}/api/update-application",
                        params={"id": app_id},
                        json=existing,
                    )
                    resp.raise_for_status()
                    if resp.json().get("status") != "ok":
                        raise RuntimeError(f"更新应用失败: {resp.json().get('msg')}")
                    print("[provision] 已补充应用回调地址")
            if not client_id:
                raise RuntimeError("现有应用缺少 clientId")
        else:
            base = _get_application(client, "admin/app-built-in")
            if not base:
                raise RuntimeError("无法读取 admin/app-built-in 作为模板")
            client_id = secrets.token_hex(10)
            client_secret = secrets.token_hex(20)
            payload = _build_application(base, client_id, client_secret)
            resp = client.post(f"{ENDPOINT}/api/add-application", json=payload)
            resp.raise_for_status()
            data = resp.json()
            if data.get("status") != "ok":
                raise RuntimeError(f"创建应用失败: {data.get('msg')}")
            print(f"[provision] 已创建应用: {app_id}")

        # 回读校验
        saved = _get_application(client, app_id)
        if not saved:
            raise RuntimeError("创建后回读应用失败")
        if saved.get("clientId") != client_id:
            raise RuntimeError("回读 clientId 与预期不一致")
        if REDIRECT_URI not in (saved.get("redirectUris") or []):
            raise RuntimeError(f"回读回调地址缺少 {REDIRECT_URI}")

    state_secret = (
        os.environ.get("CASDOOR_STATE_SECRET")
        or _read_env_value("CASDOOR_STATE_SECRET")
        or secrets.token_hex(32)
    )
    super_admin_users = (
        os.environ.get("CASDOOR_SUPER_ADMIN_USERS")
        or _read_env_value("CASDOOR_SUPER_ADMIN_USERS")
        or "admin"
    )
    _upsert_env(
        {
            "CASDOOR_ENABLED": "true",
            "CASDOOR_ENDPOINT": ENDPOINT,
            "CASDOOR_CLIENT_ID": client_id,
            "CASDOOR_CLIENT_SECRET": client_secret,
            "CASDOOR_ORGANIZATION": ORG,
            "CASDOOR_APPLICATION": APP_NAME,
            "CASDOOR_REDIRECT_URI": REDIRECT_URI,
            "CASDOOR_SCOPES": "openid profile email",
            "CASDOOR_STATE_SECRET": state_secret,
            "CASDOOR_SUPER_ADMIN_USERS": super_admin_users,
        }
    )
    print(f"[provision] 已写入 {ENV_PATH}")
    print(f"[provision] client_id={client_id} client_secret={client_secret[:6]}...")
    print(f"[provision] redirect_uris={json.dumps(saved.get('redirectUris') or [], ensure_ascii=False)}")
    print("PROVISION OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
