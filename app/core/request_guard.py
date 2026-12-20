# coding=utf-8
"""请求来源与 Cookie 写请求防护工具。

- CORS 白名单从环境变量 ``CORS_ALLOWED_ORIGINS`` 读取，禁止 ``*`` + credentials。
- 仅凭 ``trendradar_session`` Cookie 鉴权的写请求必须通过同源 Origin/Referer
  校验，或显式携带 ``X-Session-Token`` 请求头，防止同站点子域 CSRF。
"""

from __future__ import annotations

import os
from typing import List
from urllib.parse import urlsplit

from starlette.requests import Request

SESSION_COOKIE_NAME = "trendradar_session"
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SESSION_HEADER_NAME = "X-Session-Token"

DEFAULT_CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
]


def _normalize_origin(value: str) -> str:
    """把 URL/origin 归一化为 scheme://host[:port]（省略默认端口，小写）。"""
    if not value:
        return ""
    raw = value.strip()
    if raw.lower() == "null":
        return ""
    try:
        parsed = urlsplit(raw)
    except Exception:  # noqa: BLE001
        return ""
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port is None:
        if scheme == "https":
            port = 443
        elif scheme == "http":
            port = 80
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def get_cors_allowed_origins() -> List[str]:
    """读取 CORS 白名单；未配置时仅放行本机开发端口，绝不返回 ``*``。"""
    raw = os.getenv("CORS_ALLOWED_ORIGINS", "").strip()
    if not raw:
        return list(DEFAULT_CORS_ALLOWED_ORIGINS)
    origins: List[str] = []
    for item in raw.split(","):
        origin = item.strip().rstrip("/")
        if not origin or origin == "*":
            continue
        # 仅接受明确的 scheme://host[:port] 来源
        normalized = _normalize_origin(origin)
        if normalized and normalized not in origins:
            origins.append(normalized)
    return origins or list(DEFAULT_CORS_ALLOWED_ORIGINS)


def _request_expected_origin(request: Request) -> str:
    """根据请求推导当前站点 origin（兼容反向代理转发头）。"""
    proto = request.headers.get("x-forwarded-proto") or ""
    scheme = proto.split(",")[0].strip().lower() if proto else request.url.scheme
    host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
    )
    if host:
        host = host.split(",")[0].strip()
    return _normalize_origin(f"{scheme}://{host}")


def is_same_origin_request(request: Request) -> bool:
    """校验 Origin/Referer 是否与当前请求同源（精确匹配 host，不信任同站点子域）。"""
    expected = _request_expected_origin(request)
    if not expected:
        return False

    origin = request.headers.get("origin")
    if origin is not None:
        # 浏览器跨站/隐私场景可能发送 Origin: null，必须拒绝
        return bool(origin.strip()) and _normalize_origin(origin) == expected

    referer = request.headers.get("referer")
    if referer:
        return _normalize_origin(referer) == expected
    return False


def should_block_cookie_write(request: Request) -> bool:
    """仅凭 HttpOnly 会话 Cookie 的写请求，若不同源且未带 X-Session-Token 则拦截。"""
    if request.method.upper() not in WRITE_METHODS:
        return False
    if not request.cookies.get(SESSION_COOKIE_NAME):
        return False
    header_token = (request.headers.get(SESSION_HEADER_NAME) or "").strip()
    if header_token:
        return False
    return not is_same_origin_request(request)
