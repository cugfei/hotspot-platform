# coding=utf-8
"""
项目 AI 智能配置统一读取（trendRadar/config/config.yaml 的 ai 模块）。

所有 AI 能力（文章分析、助手 RAG、意图识别）统一从这里取 key / base / model，
避免在多处各自读不同的环境变量，导致“在「AI 智能配置」页面填了 key 却不生效”。

优先级：config.yaml 的 ai 模块  >  环境变量  >  默认值。
"""
from __future__ import annotations

import asyncio
import functools
import json as _json
import logging
import os
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional

import yaml

logger = logging.getLogger("ai_config")

_DEFAULT_AI: Dict[str, object] = {
    "model": "openai/glm-4-flash",
    "api_base": "https://openrouter.ai/api/v1",
    "api_key": "",
    "timeout": 120,
    "temperature": 0.7,
    "max_tokens": 2000,
    "num_retries": 1,
}


def _get_config_path() -> Path:
    """与 app/api/config.py 保持一致的配置路径解析逻辑。"""
    project_root = Path(__file__).parent.parent.parent
    config_path = project_root / "trendRadar" / "config" / "config.yaml"
    if not config_path.exists():
        alt = Path("trendRadar/config/config.yaml")
        if alt.exists():
            return alt.resolve()
        env_path = os.environ.get("TRENDRADAR_CONFIG")
        if env_path:
            return Path(env_path)
    return config_path


@lru_cache(maxsize=1)
def _load_ai_config() -> Dict[str, object]:
    try:
        p = _get_config_path()
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            ai = cfg.get("ai") or {}
            merged = dict(_DEFAULT_AI)
            for k, v in ai.items():
                if v is not None:
                    merged[k] = v
            return merged
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[AI配置] 读取 config.yaml 失败，使用默认值: {e}")
    return dict(_DEFAULT_AI)


def get_ai_config() -> Dict[str, object]:
    """返回合并默认值后的 ai 模块配置。"""
    return _load_ai_config()


def clear_ai_config_cache() -> None:
    """配置热更新后调用，清除缓存。"""
    _load_ai_config.cache_clear()


def resolve_llm() -> Optional[Dict[str, object]]:
    """
    解析出可直接用于 /chat/completions 调用的参数。

    返回 {endpoint, model, api_key, timeout, temperature, max_tokens}；
    无 api_key 时返回 None（调用方应降级处理）。
    """
    ai = get_ai_config()
    api_key = (
        ai.get("api_key")
        or os.environ.get("OPENROUTER_API_KEY")
        or os.environ.get("ZHIPU_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
    )
    if not api_key:
        return None

    api_base = (
        ai.get("api_base")
        or os.environ.get("OPENAI_BASE_URL")
        or "https://openrouter.ai/api/v1"
    )
    model = ai.get("model") or "openai/glm-4-flash"

    # 不同供应商的模型命名兼容
    if "open.bigmodel.cn" in api_base or "bigmodel" in api_base:
        # 智谱：去掉 openai/ 前缀
        model = model.replace("openai/", "").replace("zhipu/", "")
    elif "api.openai.com" in api_base:
        model = model.replace("openai/", "")

    endpoint = api_base.rstrip("/") + "/chat/completions"

    return {
        "endpoint": endpoint,
        "model": model,
        "api_key": api_key,
        "timeout": int(ai.get("timeout") or 60),
        "temperature": float(ai.get("temperature") if ai.get("temperature") is not None else 0.3),
        "max_tokens": int(ai.get("max_tokens") or 1024),
    }


def call_llm(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.3,
    max_tokens: int = 1024,
    timeout: Optional[int] = None,
    json_mode: bool = False,
) -> Optional[str]:
    """
    调用项目 AI 配置对应的 LLM，返回文本内容；
    失败 / 无 key 时返回 None（调用方降级）。
    """
    cfg = resolve_llm()
    if not cfg:
        return None

    payload: Dict[str, object] = {
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }

    req = urllib.request.Request(
        cfg["endpoint"],
        data=_json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout or cfg["timeout"]) as resp:
            raw = resp.read().decode("utf-8")
        data = _json.loads(raw)
        return data["choices"][0]["message"]["content"].strip()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[AI配置] LLM 调用失败: {e}")
        return None


async def acall_llm(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.3,
    max_tokens: int = 1024,
    timeout: Optional[int] = None,
    json_mode: bool = False,
) -> Optional[str]:
    """
    异步封装：在线程池执行阻塞式 call_llm，避免 urllib 的同步 IO 冻结事件循环。

    复用 call_llm 的异常吞没与降级语义（失败 / 无 key 返回 None），调用方降级行为不变。
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        functools.partial(
            call_llm,
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            json_mode=json_mode,
        ),
    )
