# coding=utf-8
"""
MaxKB 适配器（maxkb_adapter）

支持两种模式（由 maxkb_retrieval 的 mode 参数切换）：

模式 A（默认，方案B：直接对话）：
    调用 MaxKB **智能体（应用）的 /chat 接口**，由 MaxKB 内部完成
    「检索知识库 + 调用大模型生成答案 + 引用标注」全流程，返回：
      - maxkb_answer：MaxKB 生成的完整答案文本（含其自有引用逻辑）
      - results：MaxKB 返回的引用分段，映射为与原 rag_service 完全一致的
        schema，供前端 sources 渲染、上层来源去重复用。
    上层 assistant_service 拿到 maxkb_answer 后直接展示，不再二次调用 LLM 生成，
    避免与 MaxKB 答案不一致 / 重复消耗 token。

模式 B（检索仅取片段，自链路生成）：
    调用 MaxKB 知识库「命中测试(hit_test)」API，只取召回分段，由上层自行拼生成。
    （保留作对照 / 回滚用，正常不启用）

兼容结构（与 rag_service /kb/search 对齐）：
    {
      "query": str,
      "count": int,
      "results": [ {id, score, score_combined, score_vec, score_kw, score_fresh,
                    text, title, source, date, url, orig_source, orig_title,
                    is_analysis, source_type}, ... ],
      "recall": int,
      "maxkb_answer": str | None,   # 方案B：MaxKB 直接生成的答案（优先于本地生成）
    }

== 智能体 /chat 规格（v2.10.5-lts）==
    POST /api/application/{application_id}/chat
    认证： Authorization: Bearer <token>   (管理 API JWT)
    请求体： {"query": "用户问题", "re_chat": false, "stream": false}
    响应： {"code": 200, "data": {"content": "...答案...", "id": "...", ...}}
          （content 即为模型基于知识库生成的答案；data 内通常还有引用段落列表）

== 命中测试规格 ==
    POST /opt/api/workspace/{workspace_id}/knowledge/{knowledge_id}/hit_test
    请求体： {"query_text": "...", "top_number": 5, "similarity": 0.0, "search_mode": "embedding"}

配置项（环境变量）：
    MAXKB_API_URL        MaxKB 服务地址（如 http://127.0.0.1:8800），不含尾部斜杠
    MAXKB_API_TOKEN      MaxKB 管理 Token（Bearer 认证；留空则账号密码自动登录）
    MAXKB_USER / MAXKB_PASSWORD   管理账号密码（token 失效时自动登录用）
    MAXKB_WORKSPACE_ID   工作空间 ID
    MAXKB_APP_ID         智能体（应用）ID —— 方案B 对话目标
    MAXKB_KB_ID          知识库 ID（hit_test 模式用）
    MAXKB_ADMIN_PATH     管理 API 前缀路径，默认 /api
"""
from __future__ import annotations

import os
import time
import logging
import httpx

logger = logging.getLogger("maxkb_adapter")

# 常见验证码（MaxKB 离线版验证码校验较宽松，逐个试）
_CAPS = [
    "ERV3", "EAV3", "ERW3", "exv3", "EKV3", "ERV8", "3RV3", "ERVB",
    "3RVS", "ERVS", "E8V3", "ekv3", "xrv3", "erv3", "ERV5", "3KV3",
]


def _cfg() -> dict:
    return {
        "api_url": os.environ.get("MAXKB_API_URL", "http://127.0.0.1:8800").rstrip("/"),
        "api_token": os.environ.get("MAXKB_API_TOKEN", ""),
        "user": os.environ.get("MAXKB_USER", "admin"),
        "password": os.environ.get("MAXKB_PASSWORD", "Admin@123"),
        "workspace_id": os.environ.get("MAXKB_WORKSPACE_ID", ""),
        "app_id": os.environ.get("MAXKB_APP_ID", ""),
        "kb_id": os.environ.get("MAXKB_KB_ID", ""),
        "admin_path": os.environ.get("MAXKB_ADMIN_PATH", "/api").rstrip("/"),
    }


def _login(base: str, admin_path: str, user: str, pwd: str) -> str | None:
    """账号密码登录拿 JWT（与 import_to_maxkb 一致），失败返回 None。"""
    try:
        with httpx.Client(timeout=20, follow_redirects=False) as c:
            r = c.get(f"{base}{admin_path}/api/user/captcha?username={user}")
            if r.status_code != 200:
                return None
            for cap in _CAPS:
                r = c.post(
                    f"{base}{admin_path}/api/user/login",
                    json={"username": user, "password": pwd, "captcha": cap},
                )
                if r.status_code == 200:
                    j = r.json()
                    if j.get("code") == 200 and j.get("data", {}).get("token"):
                        return j["data"]["token"]
    except Exception as e:  # noqa: BLE001
        logger.warning("[MAXKB] 登录异常: %s", e)
    return None


def _resolve_token(cfg: dict) -> str | None:
    """优先用静态 API_TOKEN；若为空或看起来像过期 JWT，则用账号密码重新登录。
    返回可用 Bearer token。"""
    tok = (cfg.get("api_token") or "").strip()
    if tok:
        # 静态 token 直接返回（可能是控制台生成的长期 API Key）
        return tok
    # 否则用账号密码登录拿 JWT
    return _login(cfg["api_url"], cfg["admin_path"], cfg["user"], cfg["password"])


def _norm_score(raw: float) -> float:
    """MaxKB 分数通常在 0~1，若超出则裁剪；保证字段存在。"""
    try:
        s = float(raw)
    except (TypeError, ValueError):
        s = 0.0
    if s < 0:
        s = 0.0
    if s > 1:
        s = 1.0
    return round(s, 4)


def _extract_meta(doc: dict) -> dict:
    """从 MaxKB hit_test 返回的段落中抽取标题/来源等元数据。

    MaxKB v2.10.5-lts 真实 hit_test 返回字段（实测）：
        id, content, document_name, knowledge_name,
        similarity, comprehensive_score, create_time, update_time, ...
    其中标题在 document_name，正文在 content；来源/日期/url 等我们导入时
    写进了 Markdown 正文头部（如「来源：xxx / 日期：xxx / 链接：xxx」），
    因此这里优先用 document_name，并从正文头部正则解析来源/日期/url 作为补充。
    """
    title = (
        doc.get("document_name")
        or doc.get("title")
        or doc.get("name")
        or "未命名"
    )
    text = doc.get("content") or doc.get("text") or doc.get("paragraphs") or ""
    meta = doc.get("metadata") or {}

    # 优先从 metadata / 顶层取来源日期 url
    source = (
        doc.get("source")
        or meta.get("source")
        or meta.get("source_name")
        or ""
    )
    date = doc.get("date") or meta.get("date") or meta.get("publish_time") or ""
    url = doc.get("url") or meta.get("url") or meta.get("source_url") or ""

    # 若 metadata 缺失，则从正文头部解析「来源/日期/链接」行（导入时写入）
    if not (source and date and url):
        import re
        head = text[:600]
        if not source:
            m = re.search(r"来源[：:]\s*([^\n/]+)", head)
            if m:
                source = m.group(1).strip()
        if not date:
            m = re.search(r"日期[：:]\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})", head)
            if m:
                date = m.group(1).replace("/", "-")
        if not url:
            m = re.search(r"链接[：:]\s*(\S+)", head)
            if m:
                url = m.group(1).strip()

    return {
        "title": title,
        "text": text,
        "source": source,
        "date": (str(date)[:10] if date else ""),
        "url": url,
    }


def _parse_chat_response(raw: dict) -> tuple[str, list]:
    """从智能体 /chat 响应中提取答案文本与引用分段列表。

    兼容多种 MaxKB 返回形态：
      - data 直接是答案字符串
      - data.content / data.answer / data.text
      - data 内含 paragraphs / paragraph_list / references 引用列表
    返回 (answer_text, cite_chunks)
    """
    data = raw.get("data")
    if isinstance(data, str):
        return data, []
    if not isinstance(data, dict):
        return "", []

    # 答案文本：多路径兜底
    answer = (
        data.get("content")
        or data.get("answer")
        or data.get("text")
        or data.get("result")
        or ""
    )

    # 引用分段：优先 paragraph_list（工作流）/ paragraphs / references
    cites = (
        data.get("paragraph_list")
        or data.get("paragraphs")
        or data.get("references")
        or data.get("documents")
        or []
    )
    if not isinstance(cites, list):
        cites = []
    return answer, cites


async def _chat_with_application(
    cfg: dict, query: str, top_k: int, token: str
) -> dict:
    """调用智能体（应用）/chat 接口，返回兼容结构（含 maxkb_answer + results）。"""
    api_url = cfg["api_url"].rstrip("/")
    app_id = cfg["app_id"]
    admin_path = cfg["admin_path"] or "/api"
    if not app_id:
        return {"query": query, "count": 0, "results": [], "recall": 0,
                "maxkb_answer": None,
                "error": "MaxKB 智能体未配置：需设置 MAXKB_APP_ID"}

    url = f"{api_url}/api/application/{app_id}/chat"
    body = {"query": query, "re_chat": False, "stream": False}

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    _t0 = time.time()
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(url, headers=headers, json=body)
        status = resp.status_code
        raw = resp.json()
    except Exception as e:  # noqa: BLE001
        logger.error("[MAXKB-CHAT] 调用失败: %s", e)
        return {"query": query, "count": 0, "results": [], "recall": 0,
                "maxkb_answer": None, "error": str(e)}

    # 401：token 过期，重新登录再试一次
    if status == 401:
        new_tok = _login(cfg["api_url"], cfg["admin_path"], cfg["user"], cfg["password"])
        if new_tok:
            headers["Authorization"] = f"Bearer {new_tok}"
            try:
                async with httpx.AsyncClient(timeout=60) as client:
                    resp = await client.post(url, headers=headers, json=body)
                raw = resp.json()
                status = resp.status_code
            except Exception as e:  # noqa: BLE001
                return {"query": query, "count": 0, "results": [], "recall": 0,
                        "maxkb_answer": None, "error": str(e)}

    if status != 200 or raw.get("code") not in (200, None):
        logger.error("[MAXKB-CHAT] 非预期响应 status=%s raw=%s", status, str(raw)[:300])
        return {"query": query, "count": 0, "results": [], "recall": 0,
                "maxkb_answer": None,
                "error": f"MaxKB chat HTTP {status}: {raw.get('message', '')}"}

    answer, cites = _parse_chat_response(raw)
    results = []
    for c in cites:
        if not isinstance(c, dict):
            continue
        m = _extract_meta(c)
        score = _norm_score(c.get("comprehensive_score") or c.get("similarity") or 0.0)
        results.append({
            "id": str(c.get("id") or len(results)),
            "score": score,
            "score_combined": score,
            "score_vec": _norm_score(c.get("similarity") or score),
            "score_kw": 0.0,
            "score_fresh": 0.0,
            "text": m["text"],
            "title": m["title"],
            "source": m["source"],
            "date": m["date"],
            "url": m["url"],
            "orig_source": m["source"],
            "orig_title": m["title"],
            "is_analysis": False,
            "source_type": c.get("source_type") or m.get("source_type") or "",
        })

    logger.info(
        "[MAXKB-CHAT] query=%r answer_len=%d cites=%d cost=%.3fs",
        query[:60], len(answer or ""), len(results), time.time() - _t0,
    )
    return {
        "query": query,
        "count": len(results),
        "results": results,
        "recall": len(results),
        "maxkb_answer": answer or None,
    }


async def maxkb_retrieval(
    query: str,
    kb_id: str | None = None,
    api_url: str | None = None,
    api_token: str | None = None,
    top_k: int = 5,
    similarity_threshold: float = 0.0,
    mode: str = "chat",
) -> dict:
    """调用 MaxKB 并返回与 rag_service 兼容的结构。

    Args:
        query: 用户查询（原始问句）。
        kb_id / api_url / api_token: 不传则从环境变量读取。
        top_k: 召回条数（chat 模式用于约束引用分段数）。
        similarity_threshold: hit_test 模式下的相似度硬过滤。
        mode: "chat"（默认，方案B 直接对话）或 "hit_test"（仅取召回分段）。
    """
    cfg = _cfg()
    api_url = (api_url or cfg["api_url"]).rstrip("/")
    cfg["api_url"] = api_url
    token = _resolve_token(cfg)
    if not token:
        return {"query": query, "count": 0, "results": [], "recall": 0,
                "maxkb_answer": None,
                "error": "MaxKB 认证失败：静态 token 为空且账号密码登录失败"}

    if mode == "hit_test":
        return await _hit_test(cfg, query, kb_id, top_k, similarity_threshold, token)
    return await _chat_with_application(cfg, query, top_k, token)


async def _hit_test(
    cfg: dict, query: str, kb_id: str | None, top_k: int,
    similarity_threshold: float, token: str,
) -> dict:
    """模式 B：仅调用 hit_test 取召回分段（自链路生成用）。"""
    api_url = cfg["api_url"].rstrip("/")
    kb_id = kb_id or cfg["kb_id"]
    ws_id = cfg["workspace_id"]
    admin_path = cfg["admin_path"] or "/api"
    if not (kb_id and ws_id):
        return {"query": query, "count": 0, "results": [], "recall": 0,
                "maxkb_answer": None,
                "error": "MaxKB hit_test 配置缺失：需 MAXKB_KB_ID / MAXKB_WORKSPACE_ID"}
    url = f"{api_url}{admin_path}/api/workspace/{ws_id}/knowledge/{kb_id}/hit_test"
    body = {
        "query_text": query,
        "top_number": top_k,
        "similarity": similarity_threshold,
        "search_mode": "embedding",
    }
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, headers=headers, json=body)
        raw = resp.json()
    except Exception as e:  # noqa: BLE001
        return {"query": query, "count": 0, "results": [], "recall": 0,
                "maxkb_answer": None, "error": str(e)}
    data = raw.get("data")
    chunks = data if isinstance(data, list) else (raw.get("rows") or [])
    results = []
    for c in chunks:
        m = _extract_meta(c)
        score = _norm_score(c.get("comprehensive_score") or c.get("similarity") or 0.0)
        results.append({
            "id": str(c.get("id") or len(results)),
            "score": score, "score_combined": score,
            "score_vec": _norm_score(c.get("similarity") or score),
            "score_kw": 0.0, "score_fresh": 0.0,
            "text": m["text"], "title": m["title"], "source": m["source"],
            "date": m["date"], "url": m["url"],
            "orig_source": m["source"], "orig_title": m["title"],
            "is_analysis": False,
            "source_type": c.get("source_type") or m.get("source_type") or "",
        })
    if similarity_threshold > 0:
        results = [r for r in results if r["score_combined"] >= similarity_threshold]
    return {"query": query, "count": len(results), "results": results,
            "recall": len(chunks), "maxkb_answer": None}
