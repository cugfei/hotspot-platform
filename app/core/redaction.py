# coding=utf-8
"""敏感配置字段脱敏工具。"""

from __future__ import annotations

import re
from typing import Any

MASK_VALUE = "***"

_EXACT_SENSITIVE = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "apikey",
    "accesskey",
    "privatekey",
    "secretkey",
    "appsecret",
    "clientsecret",
    "webhooksecret",
    "authtoken",
    "accesstoken",
    "refreshtoken",
    "apitoken",
    "authorization",
}

_SENSITIVE_SUFFIXES = (
    "password",
    "passwd",
    "secret",
    "apikey",
    "accesskey",
    "privatekey",
    "secretkey",
)


def is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    if normalized in _EXACT_SENSITIVE:
        return True
    if normalized.endswith(_SENSITIVE_SUFFIXES):
        return True
    # 如 max_tokens 不应被脱敏；仅明确 token 类字段名才脱敏
    if normalized.endswith(("accesstoken", "refreshtoken", "authtoken", "apitoken", "webhooktoken")):
        return True
    return False


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def mask_sensitive_data(value: Any) -> Any:
    """递归脱敏 dict/list 中的密钥字段，非空值替换为 ``***``。"""
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            if is_sensitive_key(key):
                masked[key] = MASK_VALUE if not _is_empty(item) else item
            else:
                masked[key] = mask_sensitive_data(item)
        return masked
    if isinstance(value, list):
        return [mask_sensitive_data(item) for item in value]
    return value
