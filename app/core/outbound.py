# coding=utf-8
"""统一出站 URL 安全校验（SSRF 防护）。

规则：
- 仅允许 http/https；
- 解析 DNS 后校验所有解析出的 IP 必须满足 ``ipaddress.ip_address(...).is_global``；
- 禁止 loopback / private / link-local / multicast / reserved / unspecified 等地址；
- HTTP 重定向逐跳复验目标 URL 及其解析 IP（禁止从公网跳转到内网）。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Iterable, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx

REDIRECT_STATUSES = {301, 302, 303, 307, 308}


class OutboundURLBlocked(ValueError):
    """出站 URL 被安全策略拒绝。"""


class OutboundResponseTooLarge(OutboundURLBlocked):
    """响应体超过大小上限。"""


def _resolve_host_ips(host: str, port: int) -> List[ipaddress._BaseAddress]:
    """解析主机名的所有 IP（独立函数便于测试 monkeypatch）。"""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise OutboundURLBlocked(f"无法解析目标主机: {host}") from exc
    ips: List[ipaddress._BaseAddress] = []
    for info in infos or []:
        try:
            addr = info[4][0]
            if isinstance(addr, bytes):
                addr = addr.decode("ascii", errors="ignore")
            # 去掉 IPv6 scope id（如 fe80::1%en0）
            addr = str(addr).split("%", 1)[0]
            ip = ipaddress.ip_address(addr)
            if ip not in ips:
                ips.append(ip)
        except ValueError:
            continue
    if not ips:
        raise OutboundURLBlocked(f"目标主机无可用解析地址: {host}")
    return ips


def _is_public_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def validate_outbound_url(url: str) -> str:
    """校验出站 URL 合法性，返回规范化后的 URL。

    Raises:
        OutboundURLBlocked: URL 非法、协议不支持、解析失败或解析到非公网 IP。
    """
    if not url or not isinstance(url, str):
        raise OutboundURLBlocked("目标 URL 不能为空")

    candidate = url.strip()
    try:
        parsed = urlparse(candidate)
    except Exception as exc:  # noqa: BLE001
        raise OutboundURLBlocked("目标 URL 格式非法") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise OutboundURLBlocked("仅允许 http/https 协议")

    if parsed.username or parsed.password:
        raise OutboundURLBlocked("目标 URL 不允许携带认证信息")

    host = parsed.hostname
    if not host:
        raise OutboundURLBlocked("目标 URL 缺少主机名")

    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise OutboundURLBlocked("目标 URL 端口非法") from exc
    if not (1 <= port <= 65535):
        raise OutboundURLBlocked("目标 URL 端口非法")

    # 字面量 IP 也走统一校验（_resolve_host_ips 同样支持 IP 字面量）
    ips = _resolve_host_ips(host, port)
    for ip in ips:
        if not _is_public_ip(ip):
            raise OutboundURLBlocked(f"目标地址不允许访问（非公网地址）: {host} -> {ip}")

    return candidate


async def validate_outbound_url_async(url: str) -> str:
    return await asyncio.to_thread(validate_outbound_url, url)


def _request_kwargs(timeout: Optional[float], extra: dict) -> dict:
    kwargs = dict(extra)
    if timeout is not None:
        kwargs["timeout"] = timeout
    return kwargs


async def safe_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: Optional[dict] = None,
    timeout: Optional[float] = None,
    follow_redirects: bool = True,
    max_redirects: int = 5,
    **kwargs,
) -> httpx.Response:
    """发送出站请求：每一跳（含重定向）都重新校验 URL 与解析 IP。"""
    current_url = url
    method_upper = method.upper()
    request_kwargs = dict(kwargs)
    for _hop in range(max_redirects + 1):
        await validate_outbound_url_async(current_url)
        response = await client.request(
            method_upper,
            current_url,
            headers=headers,
            follow_redirects=False,
            **_request_kwargs(timeout, request_kwargs),
        )
        if follow_redirects and response.status_code in REDIRECT_STATUSES:
            location = response.headers.get("location")
            if not location:
                return response
            try:
                await response.aclose()
            except Exception:  # noqa: BLE001
                pass
            current_url = urljoin(current_url, location)
            if response.status_code == 303:
                method_upper = "GET"
                request_kwargs.pop("json", None)
                request_kwargs.pop("content", None)
                request_kwargs.pop("data", None)
            continue
        return response
    raise OutboundURLBlocked("重定向次数过多")


async def safe_get_limited(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: Optional[dict] = None,
    timeout: Optional[float] = 30.0,
    max_bytes: int = 10 * 1024 * 1024,
    max_redirects: int = 5,
) -> Tuple[int, httpx.Headers, bytes]:
    """带响应大小上限的 GET（流式读取，逐跳校验重定向目标）。"""
    current_url = url
    for _hop in range(max_redirects + 1):
        await validate_outbound_url_async(current_url)
        async with client.stream(
            "GET",
            current_url,
            headers=headers,
            follow_redirects=False,
            **_request_kwargs(timeout, {}),
        ) as response:
            if response.status_code in REDIRECT_STATUSES:
                location = response.headers.get("location")
                if not location:
                    return response.status_code, response.headers, b""
                current_url = urljoin(current_url, location)
                continue

            if response.status_code < 200 or response.status_code >= 300:
                return response.status_code, response.headers, b""

            content_length = response.headers.get("content-length")
            if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                raise OutboundResponseTooLarge(
                    f"响应体过大: {content_length} 字节 > 上限 {max_bytes} 字节"
                )

            chunks: List[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise OutboundResponseTooLarge(f"响应体超过上限 {max_bytes} 字节")
                chunks.append(chunk)
            return response.status_code, response.headers, b"".join(chunks)

    raise OutboundURLBlocked("重定向次数过多")
