#!/usr/bin/env python
# coding=utf-8
"""在 Casdoor 中幂等创建热点平台专用应用，并把 OIDC 配置写入本地 .env。

用法：
    CASDOOR_ADMIN_USER=admin CASDOOR_ADMIN_PASSWORD=... \
        .venv/bin/python scripts/casdoor_provision.py [--rotate-secret]

回调地址通过 CASDOOR_REDIRECT_URIS（逗号分隔）或 CASDOOR_REDIRECT_URI 指定，
不在脚本中混写 localhost 与生产域名。凭据只从环境变量读取，不写入任何文件；
生成的 .env 已在 .gitignore 中忽略。
"""

from __future__ import annotations

import argparse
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


def _parse_redirect_uris() -> list[str]:
    raw = os.environ.get("CASDOOR_REDIRECT_URIS", "")
    items = [item.strip() for item in raw.split(",") if item.strip()]
    if REDIRECT_URI and REDIRECT_URI not in items:
        items.insert(0, REDIRECT_URI)
    return items


REDIRECT_URIS = _parse_redirect_uris()
MASKED_SECRET = "***"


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
            "redirectUris": list(REDIRECT_URIS),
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


def _update_application(client: httpx.Client, app_id: str, app: dict) -> None:
    resp = client.post(
        f"{ENDPOINT}/api/update-application",
        params={"id": app_id},
        json=app,
    )
    resp.raise_for_status()
    if resp.json().get("status") != "ok":
        raise RuntimeError(f"更新应用失败: {resp.json().get('msg')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Provision Casdoor application for hotspot-platform")
    parser.add_argument(
        "--rotate-secret",
        action="store_true",
        help="显式轮换 clientSecret（当 Casdoor 返回掩码 *** 时必须传入才会更新密钥）",
    )
    parser.add_argument(
        "--replace-redirects",
        action="store_true",
        help="用 CASDOOR_REDIRECT_URIS / CASDOOR_REDIRECT_URI 整体替换已有回调地址（默认合并保留已有回调）",
    )
    args = parser.parse_args(argv)

    username = os.environ.get("CASDOOR_ADMIN_USER", "").strip()
    password = os.environ.get("CASDOOR_ADMIN_PASSWORD", "")
    if not username or not password:
        print("请通过环境变量 CASDOOR_ADMIN_USER / CASDOOR_ADMIN_PASSWORD 提供 Casdoor 管理员凭据", file=sys.stderr)
        return 2

    app_id = f"{APP_OWNER}/{APP_NAME}"
    secret_rotated = False
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        _login(client, username, password)
        existing = _get_application(client, app_id)

        if existing:
            print(f"[provision] 应用已存在: {app_id}，跳过创建")
            client_id = existing.get("clientId") or ""
            if not client_id:
                raise RuntimeError("现有应用缺少 clientId")
            current_secret = existing.get("clientSecret") or ""
            masked = (not current_secret) or current_secret == MASKED_SECRET
            if masked and not args.rotate_secret:
                print(
                    "[provision] Casdoor 返回的 clientSecret 为掩码或为空，拒绝自动重置密钥。"
                    "如确需轮换请显式传入 --rotate-secret。",
                    file=sys.stderr,
                )
                return 1

            changed = False
            if args.rotate_secret:
                existing["clientSecret"] = secrets.token_hex(20)
                secret_rotated = True
                changed = True
            current_redirects = list(existing.get("redirectUris") or [])
            if args.replace_redirects:
                removed_redirects = [uri for uri in current_redirects if uri not in REDIRECT_URIS]
                print(
                    "[provision] --replace-redirects 将移除回调地址: "
                    + json.dumps(removed_redirects, ensure_ascii=False)
                )
                if sorted(set(current_redirects)) != sorted(set(REDIRECT_URIS)):
                    existing["redirectUris"] = list(REDIRECT_URIS)
                    changed = True
            else:
                merged_redirects = sorted(set(current_redirects) | set(REDIRECT_URIS))
                if merged_redirects != sorted(current_redirects):
                    existing["redirectUris"] = merged_redirects
                    changed = True
            if existing.get("grantTypes") != ["authorization_code", "refresh_token"]:
                existing["grantTypes"] = ["authorization_code", "refresh_token"]
                changed = True
            if changed:
                _update_application(client, app_id, existing)
                print("[provision] 已更新应用配置" + ("（含密钥轮换）" if secret_rotated else ""))
            client_secret = existing.get("clientSecret") or ""
            if not client_secret or client_secret == MASKED_SECRET:
                print("[provision] 无法获取有效 clientSecret，请检查 Casdoor 管理员权限或使用 --rotate-secret", file=sys.stderr)
                return 1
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
        missing = [uri for uri in REDIRECT_URIS if uri not in (saved.get("redirectUris") or [])]
        if missing:
            raise RuntimeError(f"回读回调地址缺少: {missing}")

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
    print(f"[provision] client_id={client_id} client_secret={'rotated' if secret_rotated else 'configured'}")
    print(f"[provision] redirect_uris={json.dumps(saved.get('redirectUris') or [], ensure_ascii=False)}")
    print("PROVISION OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
