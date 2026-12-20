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


def merge_masked_secrets(incoming: Any, existing: Any) -> Any:
    """合并前端提交的配置与磁盘现有配置，避免脱敏占位符覆盖真实密钥。

    当敏感字段的提交值为 ``***`` 时，保留磁盘上已有的真实值；其他字段以
    ``incoming`` 为准。对嵌套 dict / list 递归处理。
    """
    if isinstance(incoming, dict):
        existing_dict = existing if isinstance(existing, dict) else {}
        merged = {}
        for key, item in incoming.items():
            if is_sensitive_key(key) and item == MASK_VALUE:
                if key in existing_dict:
                    merged[key] = existing_dict[key]
                else:
                    merged[key] = item
            else:
                merged[key] = merge_masked_secrets(item, existing_dict.get(key))
        return merged
    if isinstance(incoming, list):
        existing_list = existing if isinstance(existing, list) else []
        merged_list = []
        for idx, item in enumerate(incoming):
            old_item = existing_list[idx] if idx < len(existing_list) else None
            merged_list.append(merge_masked_secrets(item, old_item))
        return merged_list
    return incoming
