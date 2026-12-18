# coding=utf-8
"""
检索服务 rag_service

POST /kb/search:  接收用户问题 -> 调 embed_service 向量化 -> Qdrant 检索
                  -> 返回带 title/source/date/url/score 的结果。
这是智慧助手模块(knowledge_search MCP 工具)真正调用的入口。

本服务是 Qdrant 本地嵌入式存储的【唯一持有者】：客户端常驻单例，
导入脚本(import_to_kb.py)通过 /kb/upsert、/kb/ids 等 HTTP 接口与本服务交互，
不再直接打开 Qdrant 存储目录。这样彻底消除「导入(写)与检索(读)抢同一目录锁」
导致的 500 / “暂未检索到” 问题，自动导入与检索可真正并发。
"""
import os
import re
import math
import time
import threading
import logging
from datetime import datetime
import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Filter,
    FieldCondition,
    MatchValue,
    MatchAny,
    PointStruct,
    VectorParams,
    Distance,
)
import uvicorn

def _setup_logging() -> logging.Logger:
    """配置日志：同时输出到 stderr 与滚动文件。

    修复说明：此前仅调用 logging.basicConfig(level=INFO)，日志只进 stderr，
    取决于启动方式（systemd / nohup）可能完全不落盘，导致 rag_service.log 中
    grep 不到任何 [KB-SEARCH] 埋点，线上检索质量无法追溯。
    """
    lg = logging.getLogger("rag_service")
    if lg.handlers:  # 避免 reload 时重复挂载
        return lg

    level = getattr(logging, os.getenv("KB_LOG_LEVEL", "INFO").upper(), logging.INFO)
    lg.setLevel(level)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    lg.addHandler(sh)

    log_path = os.getenv(
        "KB_LOG_FILE",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "rag_service.log"),
    )
    try:
        from logging.handlers import RotatingFileHandler

        fh = RotatingFileHandler(
            log_path, maxBytes=20 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        fh.setFormatter(fmt)
        lg.addHandler(fh)
    except Exception as e:  # noqa: BLE001
        lg.warning("日志文件handler挂载失败(%s)，仅输出到stderr: %s", log_path, e)

    lg.propagate = False
    return lg


logging.basicConfig(level=logging.INFO)
logger = _setup_logging()

# Qdrant 本地嵌入式模式（无需 Docker 镜像，数据存于本地目录）
QDRANT_PATH = os.getenv("QDRANT_PATH", "/home/ceshi/testplatv1/kb_services/qdrant_local")
COLLECTION = os.getenv("QDRANT_COLLECTION", "plat_kb")
EMBED_URL = os.getenv("EMBED_URL", "http://127.0.0.1:8004/embed")
HOST = os.getenv("RAG_HOST", "127.0.0.1")
PORT = int(os.getenv("RAG_PORT", "8005"))

# Qdrant 本地嵌入式客户端常驻单例（进程内唯一持有者）。
# 检索与导入均通过本服务访问，避免多进程抢锁。
_client = None
_client_lock = threading.Lock()   # 保护单例创建
_op_lock = threading.Lock()       # 串行化进程内 Qdrant 读写（本地模式非并发安全）


def _get_client(retries: int = 30, delay: float = 1.0) -> QdrantClient:
    """返回常驻单例 Qdrant 客户端；首次访问时创建（带锁冲突退避）。"""
    global _client
    if _client is not None:
        return _client
    with _client_lock:
        if _client is not None:
            return _client
        last_err = None
        for _ in range(retries):
            try:
                _client = QdrantClient(path=QDRANT_PATH)
                logger.info("Qdrant 客户端已创建(path=%s)", QDRANT_PATH)
                return _client
            except Exception as e:  # noqa: BLE001
                last_err = e
                if "already accessed" in str(e).lower():
                    time.sleep(delay)
                    continue
                raise
        raise last_err


def _ensure_collection(client: QdrantClient, dim: int) -> None:
    """集合不存在时按向量维度创建（余弦距离）。"""
    if not client.collection_exists(COLLECTION):
        client.create_collection(
            COLLECTION,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )
        logger.info("已创建集合 %s (dim=%d)", COLLECTION, dim)


app = FastAPI(title="rag-service", version="1.1.0")


class SearchReq(BaseModel):
    query: str = ""                 # heat 排序模式下可为空
    top_k: int = 5
    score_threshold: float = 0.45
    min_combined_score: float = 0.0  # 应用层融合分硬过滤（默认 0.0 不过滤，向后兼容）；业务侧按需传 KB_MIN_SCORE
    source: str | None = None
    date_start: str | None = None   # YYYY-MM-DD 起始日期（含）
    date_end: str | None = None     # YYYY-MM-DD 截止日期（含）
    source_type: str | None = None  # 来源类型过滤：wechat / platform / hotspot / rss / featured / analysis
    ai_tags: list[int] | None = None  # AI 话题标签过滤：命中 ai_tag_ids 中任一即保留
    sort_by: str | None = None      # 排序方式：relevance（默认，向量相似度）/ heat（按 heat_score 降序，配合 source_type=hotspot）


class UpsertReq(BaseModel):
    points: list[dict]  # 每项: {"id": str, "vector": list[float], "payload": dict}


class PayloadByUrlsReq(BaseModel):
    urls: list[str]  # 按 url 批量取回聚合后的 payload 字段


class EmbedServiceUnavailable(Exception):
    """嵌入服务不可用时抛出，供上层转换为明确的 503 而非裸 500。"""


def _embed(texts: list[str], task: str | None = None) -> list[list[float]]:
    """向量化。嵌入服务未就绪（Connection refused 等）时抛出
    EmbedServiceUnavailable，让调用方走「检索服务暂不可用」的友好降级，
    而不是把底层 httpx 异常冒泡成不可读的 500（曾导致整类知识库问答"消失"）。

    注意：仅捕获网络层错误；嵌入服务本身返回的业务错误仍按 500 处理。
    """
    payload: dict = {"texts": texts}
    if task:
        payload["task"] = task
    try:
        r = httpx.post(EMBED_URL, json=payload, timeout=60)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.HTTPError) as e:
        raise EmbedServiceUnavailable(
            f"嵌入服务不可达（{EMBED_URL}）：{type(e).__name__}"
        ) from e
    r.raise_for_status()
    return r.json()["vectors"]


# 中文口语化停用词：这些词在「有什么值得报道的进展」这类长问句中占比很高，
# 若参与关键词命中率计算会严重稀释分母，导致语义相关文档被误压低。
# 同时用于 _tokenize 的切段，防止滑窗跨越语义边界产生无意义碎片。
_CN_STOPWORDS = {
    "有什么", "什么", "哪些", "怎么", "怎样", "如何", "为什么", "是否", "可以",
    "我们", "他们", "这个", "那个", "这些", "那些", "一些", "值得", "关于",
    "进行", "已经", "还是", "或者", "但是", "因为", "所以", "如果", "以及",
    "最近", "目前", "现在", "今天", "近期", "相关", "内容", "情况", "方面",
    "报道", "介绍", "说明", "帮我", "请问", "告诉", "分析", "总结", "推荐",
    "的", "了", "和", "与", "是", "在", "有", "对", "等", "及", "并",
}


def _is_meaningful_term(t: str) -> bool:
    """过滤停用词与无区分度的短词，避免稀释关键词命中率分母。"""
    if t in _CN_STOPWORDS:
        return False
    if len(t) < 2:
        return False
    return True


def _tokenize(text: str) -> list[str]:
    """把查询切分为用于关键词匹配的 term（英文按词，中文按停用词切段后取实词）。

    用于源内重排序的关键词加成：当分块标题/正文包含查询 term 时给予加分，
    提升「精确信源匹配」——即指定信源内与查询字面最相关的历史文章排在前面。

    修正说明（v3）：
      旧版对整句做 2~4 字滑窗，18 字问句会炸出 48 个 term，其中大量是
      「最近人」「近人工」这类跨越语义边界的碎片。这些碎片既无法被停用词表
      过滤，又极难在文档中命中，导致关键词命中率的分母被严重虚高、
      kw 恒定偏低（实测仅 0.15），关键词信号事实上失效。
      新版先用停用词与非中文字符把句子切成「实词片段」，再在片段内做滑窗，
      从源头杜绝跨边界碎片。
    """
    if not text:
        return []
    terms: list[str] = []
    # 英文/数字词
    for m in re.findall(r"[A-Za-z0-9][A-Za-z0-9\.\+#\-]*", text):
        if len(m) >= 2:
            terms.append(m.lower())

    # 中文：先按停用词切段，避免滑窗跨越语义边界产生碎片
    cn_raw = re.sub(r"[^\u4e00-\u9fff]", " ", text)
    segments: list[str] = []
    for seg in cn_raw.split():
        # 在片段内部按停用词进一步切分
        parts = [seg]
        for sw in _CN_STOPWORDS:
            nxt: list[str] = []
            for pt in parts:
                nxt.extend(pt.split(sw))
            parts = nxt
        segments.extend(p for p in parts if len(p) >= 2)

    for seg in segments:
        if len(seg) <= 4:
            # 短片段本身就是一个实词，直接作为 term
            terms.append(seg)
        else:
            # 长片段（多为复合短语）在段内做 2~4 字滑窗
            for n in (2, 3, 4):
                for i in range(len(seg) - n + 1):
                    terms.append(seg[i:i + n])

    # 去重保序
    seen = set()
    out = []
    for t in terms:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _keyword_boost(query_terms: list[str], title: str, text: str) -> float:
    """返回 [0,1] 的关键词匹配加成：命中查询 term 的比例（标题命中权重更高）。

    修正说明（v3）：
    - 旧版分母为 len(terms)*2，意味着「每个 term 都必须命中标题」才能得 1.0，
      中文长问句几乎不可能达到，导致 kw 普遍偏低、语义相关文档被系统性压制。
    - 新版分母改为 len(terms)，标题命中记 1.0、正文命中记 0.6，
      使「大部分词在正文出现」即可获得合理的 kw（~0.6），符合直觉。
    - 同时剔除停用词，避免口语化表述稀释分母。
    """
    terms = [t for t in query_terms if _is_meaningful_term(t)]
    if not terms:
        # 全是停用词时不做惩罚，交由向量分主导
        return 0.5
    title_lower = (title or "").lower()
    body_lower = (text or "").lower()
    hit = 0.0
    for t in terms:
        if t in title_lower:
            hit += 1.0  # 标题命中：满权重
        elif t in body_lower:
            hit += 0.6  # 正文命中：次权重
    return min(1.0, hit / len(terms))


def _freshness_score(date_str: str, now: datetime | None = None) -> float:
    """按文档日期计算时效性得分 [0,1]，半衰期 30 天的指数衰减。

    知识库内容以新闻热点为主，时效性是核心相关性维度之一。
    旧版融合公式完全没有时间因子，导致三个月前的旧闻与今日新闻同等竞争，
    用户问「最近」时会被检索出过期内容。

    - 当天发布：1.0
    - 30 天前：约 0.5
    - 90 天前：约 0.125
    - 日期缺失：返回 0.3（中性偏低，不因缺失而获得优势）
    """
    d = (date_str or "").strip()[:10]
    if not d:
        return 0.3
    try:
        doc_dt = datetime.strptime(d, "%Y-%m-%d")
    except ValueError:
        return 0.3
    ref = now or datetime.now()
    delta_days = (ref - doc_dt).days
    if delta_days < 0:
        # 未来日期（数据异常）按当天处理
        return 1.0
    return math.exp(-delta_days / 43.28)  # ln2*30/... 使 30 天≈0.5


def _rule_rank(hits, query_terms: list[str],
               date_start: str | None = None,
               date_end: str | None = None,
               min_combined: float = 0.0) -> list:
    """规则加权打分（v3 加法融合 + AI分析优先加成），返回按分降序且已做日期过滤的元组列表。

    元组结构：(combined, hit, payload, norm_vec, kw, fresh)

    抽为独立函数的原因：此前 _rerank 与 _semantic_rerank 各写了一份打分逻辑，
    且两份公式不一致（前者乘法调制、后者旧加法），导致配置 RERANK_URL 后
    行为悄然改变。现统一由本函数提供唯一实现。

    权重可通过环境变量覆盖，便于灰度对比：KB_W_VEC / KB_W_KW / KB_W_FRESH
    AI 分析优先：is_analysis=True 的分块（文章详情页 AI 分析区域）在融合分基础上加固定
    boost（KB_W_ANALYSIS），使其排在原文块之前——符合「优先看 AI 分析、省去整篇阅读」
    的产品语义；仅当 AI 分析为空/缺失时，原文块自然成为候选。
    硬过滤（min_combined）：在融合分上做应用层过滤，低于阈值的噪声块不进重排/生成/展示，
    与 assistant_service 的 KB_MIN_SCORE 同源，保证「展示来源」与「喂给 LLM 的上下文」一致。
    """
    w_vec = float(os.getenv("KB_W_VEC", "0.65"))
    w_kw = float(os.getenv("KB_W_KW", "0.20"))
    w_fresh = float(os.getenv("KB_W_FRESH", "0.15"))
    w_analysis = float(os.getenv("KB_W_ANALYSIS", "0.15"))  # AI 分析块优先加成

    scores = [float(h.score) for h in hits]
    lo, hi = min(scores), max(scores)
    span = (hi - lo) or 1.0

    _now = datetime.now()
    ranked = []
    for h in hits:
        p = h.payload or {}
        norm_vec = (float(h.score) - lo) / span
        kw = _keyword_boost(query_terms, p.get("title", ""), p.get("text", ""))
        fresh = _freshness_score(p.get("date", ""), _now)
        text_len = len((p.get("text") or "").strip())
        # 长度因子：20~600 字为最佳区间(1.0)，过短或过长线性衰减到 0.6
        if text_len < 20:
            len_factor = 0.6 + 0.4 * (text_len / 20.0)
        elif text_len > 600:
            len_factor = max(0.6, 1.0 - 0.0002 * (text_len - 600))
        else:
            len_factor = 1.0
        # 加权加法融合：关键词与时效为加分项，不对语义分构成一票否决
        combined = (w_vec * norm_vec + w_kw * kw + w_fresh * fresh) * len_factor
        # AI 分析块优先加成（仅当确实携带分析内容时生效，避免空分析占位被虚高）
        if p.get("is_analysis") and (p.get("text") or "").strip():
            combined = min(1.0, combined + w_analysis)
        ranked.append((combined, h, p, norm_vec, kw, fresh))
    ranked.sort(key=lambda x: x[0], reverse=True)

    # 应用层日期过滤（支持范围）
    out = []
    for item in ranked:
        d = (item[2].get("date") or "").strip()
        if date_start and d < date_start:
            continue
        if date_end and d > date_end:
            continue
        # 融合分硬过滤：低于阈值视为噪声，不进入重排/生成/展示
        if min_combined and item[0] < min_combined:
            continue
        out.append(item)
    return out


def _semantic_rerank(hits, query_terms: list[str], top_k: int,
                     date_start: str | None = None,
                     date_end: str | None = None,
                     query_text: str = "",
                     min_combined: float = 0.0) -> list[dict]:
    """交叉编码器语义重排（配置 RERANK_URL 时启用）。

    启用条件：设置环境变量 RERANK_URL，指向独立重排服务
    （如 bge-reranker-v2-m3），服务需提供 POST /rerank，
    入参 {"pairs":[{"query":..,"text":..}]}，返回 {"scores":[float,..]}。

    修复说明：旧版此处直接 raise NotImplementedError，导致一旦配置
    RERANK_URL 反而回退到已废弃的加法公式(0.7vec+0.3kw)并每次吞异常打
    warning——是个隐藏的配置陷阱。现已补全真实调用，并在失败时回退到
    与 _rerank 完全一致的规则打分（_rule_rank），保证两条路径行为一致。
    """
    rerank_url = os.getenv("RERANK_URL")
    if rerank_url and query_text:
        try:
            pairs = [
                {"query": query_text, "text": (h.payload or {}).get("text", "")}
                for h in hits
            ]
            resp = httpx.post(
                rerank_url.rstrip("/") + "/rerank",
                json={"pairs": pairs},
                timeout=float(os.getenv("RERANK_TIMEOUT", "20")),
            )
            resp.raise_for_status()
            rr_scores = resp.json().get("scores") or []
            if len(rr_scores) != len(hits):
                raise ValueError(
                    f"重排服务返回长度不匹配: got={len(rr_scores)} want={len(hits)}"
                )
            _now = datetime.now()
            ranked = []
            for h, rs in zip(hits, rr_scores):
                p = h.payload or {}
                fresh = _freshness_score(p.get("date", ""), _now)
                # 交叉编码器分已含语义与字面双重信号，仅叠加时效
                comb = 0.85 * float(rs) + 0.15 * fresh
                ranked.append((comb, h, p, float(rs), 0.0, fresh))
            ranked.sort(key=lambda x: x[0], reverse=True)
            date_filtered = []
            for item in ranked:
                d = (item[2].get("date") or "").strip()
                if date_start and d < date_start:
                    continue
                if date_end and d > date_end:
                    continue
                # 融合分硬过滤：低于阈值视为噪声，不进入重排/生成/展示
                if min_combined and item[0] < min_combined:
                    continue
                date_filtered.append(item)
            return date_filtered
        except Exception as e:  # noqa: BLE001
            logger.warning("语义重排(RERANK_URL)失败，回退规则重排: %s", e)
    elif rerank_url and not query_text:
        logger.warning("RERANK_URL 已配置但未透传 query_text，回退规则重排")

    # 离线/未就绪/重排失败：回退到与 _rerank 一致的规则加权，避免两条路径行为不一致
    return _rule_rank(hits, query_terms, date_start=date_start, date_end=date_end,
                     min_combined=min_combined)


def _dedup_near_duplicates(
    items: list[dict],
    url_key: str = "url",
    text_key: str = "text",
    jaccard_threshold: float = 0.82,
) -> list[dict]:
    """URL 去重 + 近重复文本聚类。

    策略：
    1. 先按 url 去重（同一 URL 的不同分块仅保留得分最高的那个）。
    2. 对余下条目做 Jaccard 相似度聚类（基于 3-gram），
       高相似度（jaccard_threshold）视为近重复，仅保留组内得分最高的。

    Args:
        items: 已按得分降序排列的结果列表
        url_key: URL 字段名
        text_key: 文本字段名
        jaccard_threshold: Jaccard 相似度阈值，超过视为近重复

    Returns:
        去重+聚类后的结果列表
    """
    if not items:
        return []

    # 1) URL 去重（保留第一个即得分最高的）
    seen_url: set = set()
    url_deduped: list[dict] = []
    for it in items:
        u = (it.get(url_key) or "").strip()
        if not u or u not in seen_url:
            seen_url.add(u)
            url_deduped.append(it)

    # 2) 近重复聚类：仅对无 url（两者都为空）或文本高度相似的条目做合并
    if len(url_deduped) <= 1:
        return url_deduped

    def _make_shingles(text: str, n: int = 3) -> set:
        """提取 n-gram 集合用于 Jaccard 计算。"""
        t = (text or "").lower().strip()
        if not t:
            return set()
        return {t[i:i + n] for i in range(len(t) - n + 1)}

    kept: list[dict] = []
    for it in url_deduped:
        t1 = _make_shingles(it.get(text_key, ""))
        is_dup = False
        for kept_item in kept:
            t2 = _make_shingles(kept_item.get(text_key, ""))
            if not t1 or not t2:
                continue
            union = len(t1 | t2)
            if union == 0:
                continue
            jaccard = len(t1 & t2) / union
            if jaccard >= jaccard_threshold:
                is_dup = True
                break
        if not is_dup:
            kept.append(it)

    return kept


def _rerank(hits, query_terms: list[str], top_k: int,
            date_start: str | None = None,
            date_end: str | None = None,
            query_text: str = "",
            min_combined: float = 0.0) -> list[dict]:
    """源内重排序 + 应用层日期过滤 + 近重复聚类。

    重排策略（v3）：
    - 向量分：候选集内 min-max 归一化到 [0,1]（来自 Qdrant 召回的 cosine 相似度）；
    - 关键词分：查询 term 在标题/正文的命中比例（见 _keyword_boost），保留字面强信号；
    - 时效分：按发布日期做半衰期 30 天的指数衰减（见 _freshness_score）；
    - 【加权加法融合】综合分 = (0.65*vec + 0.20*kw + 0.15*fresh) * len_factor；
    - 【AI 分析优先】is_analysis=True 分块额外加成（见 _rule_rank），使其排在原文块之前。

    为何从 v2 的乘法调制改回加法：
      v2 使用 norm_vec * (0.1 + 0.9*kw)，本意是压制「向量高分但字面无关」的噪声，
      但实测中它会把语义正确、仅措辞不同的文档一并压死——例如查询
      「最近人工智能领域有什么值得报道的进展」命中 WAIC 报道，vec=0.7075 却被
      压到 0.2688（衰减 62%）。乘法让关键词对语义分具有一票否决权，与 RAG
      「语义召回」的初衷相悖。改为加法后关键词退化为加分项而非否决项，
      同时新增时效分以满足新闻场景对新鲜度的硬需求。

    - 长度归一化 len_factor：过短(<20字)或过长的分块给予轻微惩罚，避免噪声块排前；
    - 若启用真实交叉编码器（RERANK_MODEL / RERANK_URL），则交由 _semantic_rerank 接管。
    - 日期过滤（应用层，支持范围）；
    - 近重复聚类（URL 去重 + 文本 Jaccard 聚类）；
    - 应用层融合分硬过滤（min_combined）：低于阈值的噪声块直接丢弃，保证展示来源
      与喂给 LLM 的上下文同源（与 assistant_service 的 KB_MIN_SCORE 一致）。

    权重可通过环境变量覆盖，便于灰度对比：
      KB_W_VEC / KB_W_KW / KB_W_FRESH / KB_W_ANALYSIS
    """
    if not hits:
        return []

    # 真实重排模型接入点：设置 RERANK_URL 指向独立重排服务时转交语义重排。
    # 注意需透传 query_text，否则重排服务无法计算 (query, chunk) 相关性。
    rerank_url = os.getenv("RERANK_URL")
    if rerank_url:
        date_filtered = _semantic_rerank(
            hits, query_terms, top_k,
            date_start=date_start, date_end=date_end,
            query_text=query_text, min_combined=min_combined,
        )
    else:
        date_filtered = _rule_rank(
            hits, query_terms, date_start=date_start, date_end=date_end,
            min_combined=min_combined,
        )

    # 构造结果集
    raw_results = []
    for comb, h, p, nv, kw, fr in date_filtered:
        raw_results.append({
            "id": h.id,
            "score": round(float(h.score), 4),
            "score_combined": round(float(comb), 4),
            # 分量透出：便于线上诊断「为何这条排前/排后」
            "score_vec": round(float(nv), 4),
            "score_kw": round(float(kw), 4),
            "score_fresh": round(float(fr), 4),
            "text": p.get("text", ""),
            "title": p.get("title", ""),
            "source": p.get("source", ""),
            "date": p.get("date", ""),
            "url": p.get("url", ""),
            # 原文元数据：AI 分析分块携带，用于检索结果显示原文来源而非「AI 分析」
            "orig_source": p.get("orig_source", ""),
            "orig_title": p.get("orig_title", ""),
            "is_analysis": p.get("is_analysis", False),
            "source_type": p.get("source_type", ""),
            "ai_tags": p.get("ai_tags"),
            "ai_tag_ids": p.get("ai_tag_ids"),
        })

    # 近重复聚类：URL 去重 + Jaccard 文本聚类
    deduped = _dedup_near_duplicates(raw_results)

    return deduped[:top_k]


@app.post("/kb/search")
def search(req: SearchReq):
    # 热度排序模式：按 source_type 过滤后，按 payload 中的 heat_score 降序返回，
    # 不依赖向量相似度（用于『最热 N 条新闻』这类明确排序诉求）。
    if req.sort_by == "heat":
        return _search_by_heat(req)
    if not req.query.strip():
        raise HTTPException(400, "query 不能为空")
    # 向量化走 embed_service（HTTP），不占用 Qdrant 锁
    _t0 = time.time()
    try:
        vec = _embed([req.query], task="retrieval_query")[0]
    except EmbedServiceUnavailable as e:
        # 嵌入服务未就绪：返回 503 让上游走「检索服务暂不可用」的友好降级，
        # 而不是裸 500 导致整类知识库问答报错中断。
        logger.warning("[KB-SEARCH] 嵌入服务不可用：%s", e)
        raise HTTPException(status_code=503, detail="检索服务暂不可用，请稍后重试")
    client = _get_client()
    try:
        with _op_lock:
            # 构建过滤条件
            filter_conditions = []

            # 1) 来源名称过滤（如指定公众号名）
            if req.source:
                filter_conditions.append(
                    FieldCondition(key="source", match=MatchValue(value=req.source))
                )

            # 2) 来源类型过滤（wechat / platform / rss / featured / analysis）
            if req.source_type:
                filter_conditions.append(
                    FieldCondition(key="source_type", match=MatchValue(value=req.source_type))
                )

            # 3) AI 话题标签过滤（命中 ai_tag_ids 中任一即保留）
            if req.ai_tags:
                filter_conditions.append(
                    FieldCondition(key="ai_tag_ids", match=MatchAny(any=req.ai_tags))
                )

            query_filter = Filter(must=filter_conditions) if filter_conditions else None

            # 扩大召回池：精排需要更多候选。默认取 top_k*6（至少 30），
            # 有来源/日期过滤时再放宽，确保过滤+去重后仍有足够结果。
            if req.source or req.date_start or req.date_end:
                fetch_limit = max(req.top_k * 6, 30)
                score_threshold = min(req.score_threshold, 0.2)
            else:
                fetch_limit = max(req.top_k * 6, 30)
                score_threshold = req.score_threshold

            resp = client.query_points(
                collection_name=COLLECTION,
                query=vec,
                limit=fetch_limit,
                score_threshold=score_threshold,
                with_payload=True,
                query_filter=query_filter,
            )
        query_terms = _tokenize(req.query)
        results = _rerank(resp.points, query_terms, req.top_k,
                          date_start=req.date_start, date_end=req.date_end,
                          query_text=req.query,
                          min_combined=req.min_combined_score)
        # 结构化埋点日志：检索链路可观测（召回数/重排后数/分数分布/耗时）
        # 分数分布是判断「召回质量」的核心信号：
        #   top1 偏低 -> 该 query 在库中无好答案，上层应触发拒答；
        #   top1 高但 top5 骤降 -> 只有孤例命中，可能是长尾问题。
        _combs = [float(r.get("score_combined") or 0) for r in results]
        _top1 = _combs[0] if _combs else 0.0
        _top5_avg = (sum(_combs[:5]) / len(_combs[:5])) if _combs else 0.0
        _weak = sum(1 for s in _combs if s < 0.25)
        logger.info(
            "[KB-SEARCH] query=%r recall=%d reranked=%d top_k=%d "
            "top1=%.4f top5avg=%.4f weak=%d/%d "
            "source=%s source_type=%s date=%s~%s cost=%.3fs",
            req.query[:60], len(resp.points), len(results), req.top_k,
            _top1, _top5_avg, _weak, len(_combs),
            req.source, req.source_type, req.date_start, req.date_end,
            time.time() - _t0,
        )
        if _combs and _top1 < 0.25:
            # 全部低分：上层将触发拒答，这里显式记录便于统计「无答案率」
            logger.info(
                "[KB-LOWSCORE] query=%r top1=%.4f 全部低于拒答阈值",
                req.query[:60], _top1,
            )
        return {
            "query": req.query,
            "count": len(results),
            "results": results,
            "recall": len(resp.points),
            "cost_ms": round((time.time() - _t0) * 1000, 1),
        }
    except Exception as e:  # noqa: BLE001
        logger.exception("检索失败")
        raise HTTPException(500, f"检索失败: {e}")


def _search_by_heat(req: SearchReq):
    """按综合热度分（heat_score）降序返回，不依赖向量相似度。

    用于『最热 N 条新闻』『今天最热门的热点』这类明确排序诉求：
    通过 source_type=hotspot 过滤出热榜快照分块，按 payload.heat_score 降序取 top_k。
    """
    client = _get_client()
    filter_conditions = []
    if req.source_type:
        filter_conditions.append(
            FieldCondition(key="source_type", match=MatchValue(value=req.source_type))
        )
    if req.source:
        filter_conditions.append(
            FieldCondition(key="source", match=MatchValue(value=req.source))
        )
    if req.ai_tags:
        filter_conditions.append(
            FieldCondition(key="ai_tag_ids", match=MatchAny(any=req.ai_tags))
        )
    qf = Filter(must=filter_conditions) if filter_conditions else None
    try:
        with _op_lock:
            if not client.collection_exists(COLLECTION):
                points = []
            else:
                points, _ = client.scroll(
                    COLLECTION,
                    with_payload=True,
                    with_vectors=False,
                    limit=2000,
                    scroll_filter=qf,
                )
        items = []
        for p in points:
            pl = p.payload or {}
            if req.date_start and (pl.get("date") or "") < req.date_start:
                continue
            if req.date_end and (pl.get("date") or "") > req.date_end:
                continue
            items.append({
                "id": p.id,
                "score": pl.get("heat_score", 0),
                "score_combined": pl.get("heat_score", 0),
                "text": pl.get("text", ""),
                "title": pl.get("title", ""),
                "source": pl.get("source", ""),
                "date": pl.get("date", ""),
                "url": pl.get("url", ""),
                "orig_source": pl.get("orig_source", ""),
                "orig_title": pl.get("orig_title", ""),
                "is_analysis": pl.get("is_analysis", False),
                "source_type": pl.get("source_type", ""),
                "ai_tags": pl.get("ai_tags"),
                "ai_tag_ids": pl.get("ai_tag_ids"),
            })
        items.sort(key=lambda x: -(x.get("score") or 0))
        return {
            "query": req.query or "(按热度排序)",
            "count": len(items[: req.top_k]),
            "results": items[: req.top_k],
            "mode": "heat",
        }
    except Exception as e:  # noqa: BLE001
        logger.exception("热度排序检索失败")
        raise HTTPException(500, f"热度排序检索失败: {e}")


@app.get("/kb/ids")
def get_ids():
    """返回集合内已有 point id（及携带 orig_source 的 AI 分析块 id），供导入增量跳过。"""
    client = _get_client()
    ids: list = []
    with_orig: list = []
    with _op_lock:
        if not client.collection_exists(COLLECTION):
            return {"ids": [], "with_orig": []}
        next_offset = None
        while True:
            points, next_offset = client.scroll(
                COLLECTION,
                with_payload=True,
                with_vectors=False,
                limit=1000,
                offset=next_offset,
            )
            for p in points:
                ids.append(p.id)
                pl = p.payload or {}
                if pl.get("source") == "AI 分析" and "orig_source" in pl:
                    with_orig.append(p.id)
            if next_offset is None:
                break
    return {"ids": ids, "with_orig": with_orig}


@app.post("/kb/payload-by-urls")
def payload_by_urls(req: PayloadByUrlsReq):
    """按 url 批量取回聚合后的 payload 字段（ai_tag_ids / ai_tags / ai_summary 等）。

    单篇文档可能被切分为多个 chunk（point），此处按 url 聚合：
    - ai_tag_ids：所有 chunk 的并集；
    - ai_tags：按 tag_id 去重，score 取各 chunk 最大值；
    - ai_summary：取首个非空且最长的摘要。
    供前端 AI 筛选即时读取预存领域标签，无需再调大模型。
    """
    if not req.urls:
        return {"data": {}}
    client = _get_client()
    if not client.collection_exists(COLLECTION):
        return {"data": {}}
    urls = list(dict.fromkeys(req.urls))  # 去重保序
    # url -> {"scores": {tag_id: best_score}, "summary": str}
    agg: dict = {u: {"scores": {}, "summary": ""} for u in urls}
    with _op_lock:
        next_offset = None
        while True:
            points, next_offset = client.scroll(
                COLLECTION,
                with_payload=True,
                with_vectors=False,
                limit=1000,
                offset=next_offset,
                scroll_filter=Filter(
                    must=[FieldCondition(key="url", match=MatchAny(any=urls))]
                ),
            )
            for p in points:
                pl = p.payload or {}
                u = pl.get("url")
                if u not in agg:
                    continue
                for t in (pl.get("ai_tags") or []):
                    if not isinstance(t, dict):
                        continue
                    tid = t.get("tag_id")
                    if tid is None:
                        continue
                    try:
                        score = float(t.get("score", 0.0))
                    except (TypeError, ValueError):
                        score = 0.0
                    cur = agg[u]["scores"].get(tid)
                    if cur is None or score > cur:
                        agg[u]["scores"][tid] = score
                s = (pl.get("ai_summary") or "").strip()
                if s and len(s) > len(agg[u]["summary"]):
                    agg[u]["summary"] = s
            if next_offset is None:
                break
    out = {}
    for u in urls:
        scores = agg[u]["scores"]
        tag_ids = sorted(scores.keys())
        out[u] = {
            "ai_tag_ids": tag_ids,
            "ai_tags": [{"tag_id": tid, "score": scores[tid]} for tid in tag_ids],
            "ai_summary": agg[u]["summary"],
        }
    return {"data": out}


@app.post("/kb/upsert")
def upsert(req: UpsertReq):
    """导入脚本调用的写入接口：批量 upsert 预计算好的向量与 payload。"""
    if not req.points:
        return {"upserted": 0}
    client = _get_client()
    dim = len(req.points[0]["vector"])
    with _op_lock:
        _ensure_collection(client, dim)
        structs = [
            PointStruct(id=p["id"], vector=p["vector"], payload=p["payload"])
            for p in req.points
        ]
    for i in range(0, len(structs), 200):
        client.upsert(COLLECTION, structs[i:i + 200])
    return {"upserted": len(structs)}


class CleanupExpiredReq(BaseModel):
    # 删除 payload.date 早于 (今天 - older_than_days) 的分块；保留热榜快照(hotspot)
    # 与 AI 分析(analysis)等需长期持有类型。默认 30 天。
    older_than_days: int = 30
    # 是否同时清理无 date 字段的孤立分块（谨慎，默认 False）
    include_no_date: bool = False


@app.post("/kb/cleanup_expired")
def cleanup_expired(req: CleanupExpiredReq):
    """过期清理：删除过旧的普通分块，维持知识库新鲜度，缓解『知识库陈旧』。

    保留 source_type 为 hotspot / analysis 的分块（热榜快照每次刷新、AI 分析长期有效）。
    按 payload.date（YYYY-MM-DD）字符串比较，早于阈值即删除。
    """
    from datetime import datetime as _dt, timedelta as _td
    client = _get_client()
    if not client.collection_exists(COLLECTION):
        return {"deleted": 0}
    cutoff = (_dt.now() - _td(days=req.older_than_days)).strftime("%Y-%m-%d")
    keep_types = {"hotspot", "analysis"}
    to_delete: list = []
    with _op_lock:
        next_offset = None
        while True:
            points, next_offset = client.scroll(
                COLLECTION, with_payload=True, with_vectors=False,
                limit=1000, offset=next_offset,
            )
            for p in points:
                pl = p.payload or {}
                st = pl.get("source_type") or ""
                if st in keep_types:
                    continue
                d = (pl.get("date") or "").strip()
                if not d:
                    if req.include_no_date:
                        to_delete.append(p.id)
                    continue
                if d < cutoff:
                    to_delete.append(p.id)
            if next_offset is None:
                break
        if to_delete:
            for i in range(0, len(to_delete), 500):
                client.delete(COLLECTION, to_delete[i:i + 500])
    logger.info("过期清理：阈值 %s 天，删除 %d 个分块", req.older_than_days, len(to_delete))
    return {"deleted": len(to_delete), "cutoff": cutoff}


@app.post("/kb/cleanup_legacy_analysis")
def cleanup_legacy_analysis():
    """清理遗留的 AI 分析分块（不含 orig_source 字段的旧版本分块）。"""
    client = _get_client()
    if not client.collection_exists(COLLECTION):
        return {"deleted": 0}
    to_delete: list = []
    with _op_lock:
        flt = Filter(must=[FieldCondition(key="source", match=MatchValue(value="AI 分析"))])
        next_offset = None
        while True:
            points, next_offset = client.scroll(
                COLLECTION,
                with_payload=True,
                with_vectors=False,
                limit=1000,
                offset=next_offset,
                scroll_filter=flt,
            )
            for p in points:
                pl = p.payload or {}
                if pl.get("source") == "AI 分析":
                    to_delete.append(p.id)
            if next_offset is None:
                break
        if to_delete:
            for i in range(0, len(to_delete), 500):
                client.delete(COLLECTION, to_delete[i:i + 500])
    logger.info("已清理 %d 个遗留 AI 分析分块", len(to_delete))
    return {"deleted": len(to_delete)}


@app.post("/kb/cleanup_bare_domain_analysis")
def cleanup_bare_domain_analysis():
    """清理「裸域名来源」的 AI 分析脏分块。

    历史入库缺陷：部分 AI 分析分块在查不到原文元数据时，把 urlparse 的裸域名
    （如 www.cls.cn / www.thepaper.cn）当作 orig_source，且 orig_title 为空，
    title 被存成 AI 摘要截断（如"本文报道了……"）。这类分块在知识检索时会让
    「参考来源」显示成内容片段 + 裸域名，不可读。

    本端点删除满足以下条件的分块：
    - is_analysis=True
    - orig_source 为裸域名（含 '.' 且不含中文），或 title 为 AI 摘要截断占位
    删除后由 import_to_kb 以修复后的入库逻辑（_lookup_orig_by_url 查原文标题）
    重建，生成携带正确 title/source 的新分块。
    """
    client = _get_client()
    if not client.collection_exists(COLLECTION):
        return {"deleted": 0}
    to_delete: list = []
    bare_re = re.compile(r"^(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+$", re.I)
    with _op_lock:
        flt = Filter(must=[FieldCondition(key="is_analysis", match=MatchValue(value=True))])
        next_offset = None
        while True:
            points, next_offset = client.scroll(
                COLLECTION,
                with_payload=True,
                with_vectors=False,
                limit=1000,
                offset=next_offset,
                scroll_filter=flt,
            )
            for p in points:
                pl = p.payload or {}
                src = (pl.get("orig_source") or pl.get("source") or "").strip()
                # 裸域名：含 '.' 且不含中文（中文平台名如"财联社热门"不含 '.'，不会被误删）
                if src and "." in src and not re.search(r"[\u4e00-\u9fff]", src):
                    to_delete.append(p.id)
                    continue
                # 标题是"本文报道了……"这类摘要截断占位（orig_title 为空 + is_analysis）
                ttl = (pl.get("title") or "").strip()
                if ttl.startswith("本文报道") and not pl.get("orig_title"):
                    to_delete.append(p.id)
            if next_offset is None:
                break
        if to_delete:
            # 去重（同一 id 可能因两个条件重复收集）
            to_delete = list(dict.fromkeys(to_delete))
            for i in range(0, len(to_delete), 500):
                client.delete(COLLECTION, to_delete[i:i + 500])
    logger.info("已清理 %d 个裸域名 AI 分析脏分块", len(to_delete))
    return {"deleted": len(to_delete)}


class SourceTypeReq(BaseModel):
    source_type: str


@app.post("/kb/delete_by_source_type")
def delete_by_source_type(req: SourceTypeReq):
    """删除指定 source_type 的全部分块（用于热榜快照刷新：先删旧的再插入最新的）。"""
    client = _get_client()
    if not client.collection_exists(COLLECTION):
        return {"deleted": 0}
    to_delete: list = []
    with _op_lock:
        flt = Filter(must=[FieldCondition(key="source_type", match=MatchValue(value=req.source_type))])
        next_offset = None
        while True:
            points, next_offset = client.scroll(
                COLLECTION,
                with_payload=True,
                with_vectors=False,
                limit=1000,
                offset=next_offset,
                scroll_filter=flt,
            )
            for p in points:
                to_delete.append(p.id)
            if next_offset is None:
                break
        if to_delete:
            for i in range(0, len(to_delete), 500):
                client.delete(COLLECTION, to_delete[i:i + 500])
    logger.info("已删除 %d 个 source_type=%s 分块", len(to_delete), req.source_type)
    return {"deleted": len(to_delete)}


@app.get("/health")
def health():
    try:
        client = _get_client()
        with _op_lock:
            if not client.collection_exists(COLLECTION):
                count = 0
            else:
                count = client.count(COLLECTION).count
        return {"status": "ok", "collection": COLLECTION, "points": count}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "detail": str(e)}


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
