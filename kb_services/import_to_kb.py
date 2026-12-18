# coding=utf-8
"""
数据导入脚本 import_to_kb

读取 trendRadar/output 下全部 SQLite：
  - news/*.db  -> article_contents.markdown（文章正文）+ news_items/platforms（标题/来源）
  - rss/*.db   -> rss_items（标题+摘要）
  - article_analysis.db -> AI 分析（summary/key_points/arguments/conclusion）
  - hotspot_platform.db -> wechat_articles（公众号正文）
清洗分块 -> 调 embed_service 嵌入 -> 稳定 ID upsert 进 Qdrant（可重复执行，幂等增量）。
"""
import os
import re
import glob
import sqlite3
import hashlib
import uuid
import time
import datetime
import logging
import httpx
import fcntl
import sys

# 单实例互斥锁：防止多通道（systemd / keepalive / 手动）并发导入抢 embed 服务导致雪崩。
# 非阻塞抢夺，抢不到锁直接退出；即使双通道误启，也只有一个实例真正工作。
_LOCK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".kb_import.lock")
_LOCK_FD = None


def acquire_lock() -> bool:
    """非阻塞独占锁。返回 True 表示抢到锁，False 表示已被其他实例持有。"""
    global _LOCK_FD
    try:
        _LOCK_FD = open(_LOCK_PATH, "a+")
        fcntl.flock(_LOCK_FD, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _LOCK_FD.write("locked by pid %d @ %s\n" % (os.getpid(), datetime.datetime.now()))
        _LOCK_FD.flush()
        return True
    except (OSError, IOError):
        if _LOCK_FD:
            _LOCK_FD.close()
            _LOCK_FD = None
        return False
# 热榜综合热度分（与 trendRadar 保持一致）：用于热榜入库时的 heat_score
try:
    from hotness import calculate_news_weight, DEFAULT_WEIGHT_CONFIG
except ImportError:  # 作为包导入时的回退路径
    from kb_services.hotness import calculate_news_weight, DEFAULT_WEIGHT_CONFIG
# 导入不再直接打开 Qdrant：所有向量写入/读取经 rag_service（Qdrant 唯一持有者）的 HTTP 接口，
# 避免「导入(写)与检索(读)抢同一目录锁」导致检索 500 / “暂未检索到”。
_RAG_RAW = os.getenv("KB_RAG_URL", "http://127.0.0.1:8005/kb/search")
RAG_URL = _RAG_RAW.replace("/kb/search", "").rstrip("/")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("import_to_kb")

ROOT = "/home/ceshi/testplatv1/trendRadar/output"
# 微信公众号正文真实来源：we-mp-rss 主数据库
WEMP_DB = "/home/ceshi/testplatv1/we-mp-rss/data/db.db"
# Qdrant 本地嵌入式模式（无需 Docker 镜像）
QDRANT_PATH = "/home/ceshi/testplatv1/kb_services/qdrant_local"
COLLECTION = "plat_kb"
EMBED_URL = "http://127.0.0.1:8004/embed"
EMBED_DIM = 512
CHUNK_SIZE = 500
BATCH_EMBED = 256

# 微信公众号文章 id 形态：<mp_id>-<article_id>_<n>，例如 2392014380-2667022056_1
_WECHAT_ID_RE = re.compile(r"^\d+-\d+_\d+$")

# 原文元数据映射：url_key -> (标题, 来源)，供 AI 分析分块回显原文来源
_ORIG_META: dict = {}


def build_orig_meta():
    """预构建 url -> (标题, 来源) 映射，供 AI 分析分块回显原文来源。

    - 微信/精选文章：读 WEMP_DB 的 articles（经 feeds 取 mp_name）。
    - 平台文章：读各 news/*.db 的 article_contents（经 platforms 取来源名）。
    仅用于导入期，非运行时查库。
    """
    global _ORIG_META
    meta: dict = {}
    # 1) 微信 & 精选文章（we-mp-rss 主库）
    try:
        c = sqlite3.connect(f"file:{WEMP_DB}?mode=ro", uri=True, timeout=30)
        for aid, title, mp in c.execute(
            "SELECT a.id, a.title, f.mp_name FROM articles a "
            "LEFT JOIN feeds f ON f.id=a.mp_id"
        ):
            if not aid:
                continue
            meta[f"wechat-{aid}"] = (title or "微信文章", mp or "微信公众号")
        c.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("构建原文元数据(wechat)失败: %s", e)
    # 2) 平台文章（news/*.db）
    try:
        for db in sorted(glob.glob(os.path.join(ROOT, "news", "*.db"))):
            c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
            if "article_contents" not in _tables(c):
                c.close()
                continue
            cols = [r[0] for r in c.execute("SELECT name FROM pragma_table_info('article_contents')")]
            has_items = "news_item_id" in cols
            has_plat = "platform_id" in cols
            q = "SELECT ac.url_norm, ac.title_snapshot"
            if has_items:
                q += ", ni.title"
            if has_plat:
                q += ", p.name"
            q += " FROM article_contents ac"
            if has_items:
                q += " LEFT JOIN news_items ni ON ni.id=ac.news_item_id"
            if has_plat:
                q += " LEFT JOIN platforms p ON p.id=ac.platform_id"
            q += " WHERE ac.url_norm IS NOT NULL"
            for row in c.execute(q):
                d = dict(zip(
                    ["url_norm", "title_snapshot"]
                    + (["ni_title"] if has_items else [])
                    + (["p_name"] if has_plat else []),
                    row,
                ))
                u = d.get("url_norm")
                if not u:
                    continue
                title = d.get("title_snapshot") or d.get("ni_title") or "未命名文章"
                source = d.get("p_name") or "平台文章"
                meta[u] = (title, source)
            c.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("构建原文元数据(news)失败: %s", e)
    _ORIG_META = meta
    logger.info("已构建 %d 条原文元数据映射", len(meta))
    return meta


def _lookup_orig_by_url(url: str):
    """兜底：按真实链接从 article_contents 查原文标题/平台名。

    _ORIG_META 由 build_orig_meta() 在导入期预构建，覆盖当前 ROOT 下的 news/*.db；
    当某条 AI 分析块在 _ORIG_META 中查不到时，这里即时再查一次，返回
    (title, source_name) 或 (None, None)，避免回显成 AI 摘要 / 裸域名。
    """
    if not url or not url.startswith("http"):
        return None, None
    try:
        for db in sorted(glob.glob(os.path.join(ROOT, "news", "*.db"))):
            c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
            try:
                if "article_contents" not in _tables(c):
                    continue
                cols = [r[0] for r in c.execute("SELECT name FROM pragma_table_info('article_contents')")]
                has_items = "news_item_id" in cols
                has_plat = "platform_id" in cols
                q = "SELECT ac.title_snapshot"
                if has_items:
                    q += ", ni.title"
                if has_plat:
                    q += ", p.name"
                q += " FROM article_contents ac"
                if has_items:
                    q += " LEFT JOIN news_items ni ON ni.id=ac.news_item_id"
                if has_plat:
                    q += " LEFT JOIN platforms p ON p.id=ac.platform_id"
                q += " WHERE ac.url_norm=?"
                for row in c.execute(q, (url,)):
                    d = dict(zip(
                        ["title_snapshot"] + (["ni_title"] if has_items else []) + (["p_name"] if has_plat else []),
                        row,
                    ))
                    title = d.get("title_snapshot") or d.get("ni_title") or ""
                    source = d.get("p_name") or "平台文章"
                    if title:
                        return title, source
            finally:
                c.close()
    except Exception:  # noqa: BLE001
        return None, None
    return None, None


def strip_html(html: str) -> str:
    if not html:
        return ""
    t = re.sub(r"<script.*?</script>", "", html, flags=re.S | re.I)
    t = re.sub(r"<style.*?</style>", "", t, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"&[a-z#0-9]+;", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def strip_md(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def chunk_text(text: str, size: int = CHUNK_SIZE, title: str = "", source: str = ""):
    """将长文切分为不超过 size 字的分块。

    切片策略改进（修复「语义割裂导致检索答非所问」）：
    - 每个分块前追加「标题/来源」前缀（形如「【标题】xxx · 来源：yyy」），
      使单块脱离原文语境后仍有可检索的主题锚点，避免向量表示被稀释。
    - 前缀计入 size 预算，保证总块长不超限（前缀过长时压缩）。
    - 不改变分块数量之外的 pid 派生体系（pid 仍由 source|url|idx 决定），
      因此仅会触发对应块的向量重算（符合全量补灌预期），不会孤儿累积。
    """
    text = text.strip()
    if not text:
        return []
    # 构造前缀（控制长度，避免挤占正文预算）
    prefix = ""
    if title or source:
        head = (title or "").strip()
        if len(head) > 40:
            head = head[:39] + "…"
        if head and source:
            prefix = f"【标题】{head} · 来源：{source}\n"
        elif head:
            prefix = f"【标题】{head}\n"
        elif source:
            prefix = f"【来源】{source}\n"
    # 前置预算：前缀占用部分 size，正文可用空间相应减少
    body_size = max(60, size - len(prefix))

    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]

    def _split_long(para: str):
        """超长段落按句子边界再切，避免硬切断语义。"""
        if len(para) <= body_size:
            return [para]
        parts, cur = [], ""
        for sent in re.split(r"(?<=[。！？!?；;\n])", para):
            sent = sent.strip()
            if not sent:
                continue
            if len(cur) + len(sent) <= body_size:
                cur = (cur + sent).strip()
            else:
                if cur:
                    parts.append(cur)
                # 单句仍超长则允许按字符硬切，保证不超限
                if len(sent) > body_size:
                    for i in range(0, len(sent), body_size):
                        parts.append(sent[i:i + body_size])
                    cur = ""
                else:
                    cur = sent
        if cur:
            parts.append(cur)
        return parts or [para[:body_size]]

    raw_chunks, cur = [], ""
    for p in paras:
        for seg in _split_long(p):
            if len(cur) + len(seg) <= body_size:
                cur = (cur + "\n" + seg).strip()
            else:
                if cur:
                    raw_chunks.append(cur)
                cur = seg
    if cur:
        raw_chunks.append(cur)
    raw_chunks = raw_chunks or [text[:body_size]]

    # 拼接前缀：首块带完整前缀，后续块带轻量「（续）」标记以维持归属
    chunks = []
    for i, blk in enumerate(raw_chunks):
        if i == 0:
            chunks.append((prefix + blk).strip())
        else:
            chunks.append(f"（{title or '上文'}·续）\n{blk}".strip() if title else blk)
    return chunks or [text[:size]]


def embed(texts, task=None):
    payload = {"texts": texts}
    if task:
        payload["task"] = task
    r = httpx.post(EMBED_URL, json=payload, timeout=300)
    r.raise_for_status()
    return r.json()["vectors"]


def _tables(c):
    return [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]


def _cols(c, t):
    return [r[1] for r in c.execute(f"PRAGMA table_info({t})")]


def extract_article_contents(c):
    out = []
    if "article_contents" not in _tables(c):
        return out
    has_items = "news_items" in _tables(c)
    has_plat = "platforms" in _tables(c)
    q = "SELECT ac.markdown, ac.title_snapshot, ac.url_norm, ac.created_at"
    if has_items:
        q += ", ni.title, ni.url"
    if has_plat:
        q += ", p.name"
    q += " FROM article_contents ac"
    if has_items:
        q += " LEFT JOIN news_items ni ON ni.id=ac.news_item_id"
    if has_plat:
        q += " LEFT JOIN platforms p ON p.id=ac.platform_id"
    q += " WHERE ac.markdown IS NOT NULL AND length(ac.markdown)>30"
    rows = c.execute(q).fetchall()
    names = [d[0] for d in c.execute(q).description]
    for row in rows:
        d = dict(zip(names, row))
        text = strip_md(d.get("markdown", ""))
        title = d.get("title") or d.get("title_snapshot") or "未命名文章"
        url = d.get("url") or d.get("url_norm") or ""
        source = d.get("name") or "平台文章"
        date = (d.get("created_at") or "")[:10]
        if text:
            out.append({"title": title, "text": text, "source": source, "date": date, "url": url, "source_type": "platform"})
    return out


def extract_rss_items(c):
    out = []
    if "rss_items" not in _tables(c):
        return out
    rows = c.execute(
        "SELECT title, url, summary, published_at FROM rss_items "
        "WHERE summary IS NOT NULL AND length(summary)>20"
    ).fetchall()
    for title, url, summary, published in rows:
        out.append({
            "title": title or "RSS 条目",
            "text": strip_html(summary),
            "source": "RSS 订阅",
            "date": (published or "")[:10],
            "url": url or "",
            "source_type": "rss",
        })
    return out


def extract_rss_articles(c):
    """提取 RSS 订阅源已爬取的正文（markdown），纳入知识库。

    这是「RSS 爬取后自动进入知识库」的核心数据源：此前只导入了
    rss_items 的标题+摘要，正文（rss_articles.content）处于「入库真空」。

    KB 中 url 统一写为 rss-<文章id>，与前端 /articles/rss-<id> 详情页、
    以及自动分析落库的 url_norm（rss-<id>）保持一致，确保检索结果可回跳、
    且分析与正文能归并到同一文档。
    """
    out = []
    if "rss_articles" not in _tables(c):
        return out
    rows = c.execute(
        "SELECT a.id, a.title, a.url, a.content, a.publish_time, f.name "
        "FROM rss_articles a LEFT JOIN rss_feeds f ON f.id = a.feed_id "
        "WHERE a.crawl_status = 'success' "
        "AND a.content IS NOT NULL AND length(a.content) > 30"
    ).fetchall()
    for aid, title, url, content, pub, feed_name in rows:
        text = strip_md(content or "")
        if len(text) < 30:
            continue
        date = str(pub)[:10] if pub else ""
        out.append({
            "title": title or "RSS 文章",
            "text": text,
            "source": feed_name or "RSS 订阅",
            "date": date,
            "url": f"rss-{aid}",
            "source_type": "rss",
        })
    return out


def extract_wechat(c):
    """提取微信公众号文章正文。

    真实公众号正文存储在 we-mp-rss 主数据库 (WEMP_DB) 的 articles 表中，
    经 feeds 关联得到公众号名称；trendRadar 本地 hotspot_platform.db 的
    wechat_articles 当前为空，保留兜底兼容。

    KB 中 url 统一写为 wechat-<文章id>，与前端 /articles/wechat-<id> 文章
    详情页以及「参考来源跳转」功能保持一致。
    """
    out = []
    # 1) trendRadar 本地 hotspot_platform.db.wechat_articles（兜底，当前为空）
    if "wechat_articles" in _tables(c):
        rows = c.execute(
            "SELECT title, url, content, content_html, author, publish_time "
            "FROM wechat_articles WHERE (content IS NOT NULL OR content_html IS NOT NULL)"
        ).fetchall()
        for title, url, content, html, author, pub in rows:
            text = strip_html(content or html or "")
            if len(text) < 30:
                continue
            out.append({
                "title": title or "微信文章",
                "text": text,
                "source": author or "微信公众号",
                "date": (pub or "")[:10],
                "url": url or "",
                "source_type": "wechat",
            })
    # 2) we-mp-rss 主库 articles（真实来源，仅取已完成正文抓取的内容）
    if "articles" in _tables(c) and "content" in _cols(c, "articles"):
        try:
            rows = c.execute(
                "SELECT a.id, a.title, a.url, a.content, a.content_html, "
                "a.publish_time, f.mp_name "
                "FROM articles a LEFT JOIN feeds f ON f.id = a.mp_id "
                "WHERE a.has_content = 1 "
                "AND a.content IS NOT NULL AND length(a.content) > 30"
            ).fetchall()
        except Exception:
            rows = c.execute(
                "SELECT id, title, url, content, content_html, publish_time, NULL "
                "FROM articles WHERE content IS NOT NULL AND length(content) > 30"
            ).fetchall()
        for aid, title, url, content, html, pub, mp_name in rows:
            text = strip_html(content or html or "")
            if len(text) < 30:
                continue
            # publish_time 为 unix 时间戳（秒），转 YYYY-MM-DD
            date = ""
            if pub:
                try:
                    date = datetime.datetime.fromtimestamp(int(pub)).strftime("%Y-%m-%d")
                except Exception:
                    date = ""
            # url 仍用 wechat-<aid> 伪 id 以匹配前端 /articles/wechat-<id> 路由，
            # 同时保留 orig_url 存真实链接，供知识库自身回链与参考来源优先跳转。
            out.append({
                "title": title or "微信文章",
                "text": text,
                "source": mp_name or "微信公众号",
                "date": date,
                "url": f"wechat-{aid}",
                "orig_url": (url or "").strip(),
                "source_type": "wechat",
            })
    return out


def extract_analysis(c):
    out = []
    if "article_analysis" not in _tables(c):
        return out
    rows = c.execute(
        "SELECT summary, key_points, arguments, conclusion, url_norm, created_at FROM article_analysis"
    ).fetchall()
    for summary, kp, args, concl, url, created in rows:
        parts = [p for p in (summary, kp, args, concl) if p]
        text = "\n\n".join(parts)
        if len(text) < 30:
            continue
        # 微信公众号文章分析的 url_norm 为裸文章 id（如 2392014380-2667022056_1），
        # 需归一化为 wechat-<id>，与正文来源及文章详情页 /articles/wechat-<id>
        # 路由保持一致，否则参考来源点击会跳到坏链接（/articles/<id> 查不到）。
        norm_url = url or ""
        if norm_url and _WECHAT_ID_RE.match(norm_url):
            norm_url = f"wechat-{norm_url}"
        # 解析原文标题/来源，使检索结果回显原文而非『AI 分析』
        orig_title, orig_source = _ORIG_META.get(norm_url, (None, None))
        if orig_title is None:
            # 兜底：尝试从 article_contents 直接查该 url 的原文标题/平台名，
            # 避免回显成 AI 摘要截断 / 裸域名（如 www.cls.cn）导致"参考来源"不可读。
            _fb_title, _fb_source = _lookup_orig_by_url(url)
            if _fb_title:
                orig_title, orig_source = _fb_title, _fb_source
            elif _WECHAT_ID_RE.match(url or ""):
                orig_title, orig_source = "微信文章", "微信公众号"
            elif (url or "").startswith("FEATURED_ARTICLES"):
                orig_title, orig_source = "精选文章", "精选文章"
            elif (url or "").startswith("http"):
                from urllib.parse import urlparse
                netloc = urlparse(url).netloc or ""
                # 裸域名不可读（www.cls.cn），归一到"文章"来源，避免参考来源显示成裸域名
                orig_source = netloc if netloc and "www." not in netloc else "平台文章"
                # 不把 AI 摘要截断当标题：至少用可读的「原文分析」占位
                orig_title = "原文分析"
            else:
                orig_source = "文章"
                orig_title = (summary or "原文")[:40]
        # 根据 url 模式推断 source_type
        _st = "platform"
        if norm_url.startswith("wechat-"):
            _st = "wechat"
        elif norm_url.startswith("rss-"):
            _st = "rss"
        elif norm_url.startswith("FEATURED_ARTICLES"):
            _st = "featured"
        out.append({
            "title": orig_title,
            "text": text,
            "source": orig_source,
            "date": (created or "")[:10],
            "url": norm_url,
            "orig_source": orig_source,
            "is_analysis": True,
            "source_type": _st,
            "ai_summary": (summary or "")[:300],
        })
    return out


def _fetch_ai_tags(items):
    """调用后端内部 /precompute 端点，为一批条目计算 AI 多话题标签。

    返回 {key: [{tag_id, tag, score}, ...]}（多标签）。失败时返回 {}（不影响 KB 导入）。
    内部按 150 条一批分桶调用，降低单请求耗时/超时风险。
    """
    if not items:
        return {}
    url = os.getenv("AI_PRECOMPUTE_URL", "http://127.0.0.1:8000/api/ai-filter/precompute")
    mapping: dict = {}
    for i in range(0, len(items), 150):
        chunk = items[i:i + 150]
        try:
            with httpx.Client(timeout=180.0) as client:
                resp = client.post(url, json={"items": chunk})
            if resp.status_code == 200:
                data = resp.json()
                if data.get("success"):
                    mapping.update((data.get("data") or {}).get("mapping", {}) or {})
                else:
                    logger.warning("AI 预计算返回非成功: %s %s", resp.status_code, resp.text[:200])
            else:
                logger.warning("AI 预计算 HTTP %s: %s", resp.status_code, resp.text[:200])
        except Exception as e:  # noqa: BLE001
            logger.warning("调用 AI 预计算端点失败（已忽略，相关文档不含 ai_tags）: %s", e)
    return mapping


def _ai_summary_budget() -> int:
    """读取 config.yaml 的 ai_filter.ai_summary_llm_budget（每轮 LLM 摘要上限，0=关闭）。"""
    try:
        import yaml as _yaml
        cfg = _yaml.safe_load(open("/home/ceshi/testplatv1/trendRadar/config/config.yaml", encoding="utf-8")) or {}
        return int((cfg.get("ai_filter") or {}).get("ai_summary_llm_budget", 0))
    except Exception:  # noqa: BLE001
        return 0


def _fetch_ai_summaries(items, budget):
    """调用内部 /summarize 端点为缺失摘要的文章生成一句话摘要（best-effort）。

    返回 {key: summary_text}。budget<=0 或失败返回 {}，不影响导入主流程。
    """
    if not items or budget <= 0:
        return {}
    items = items[:budget]
    url = os.getenv("AI_SUMMARY_URL", "http://127.0.0.1:8000/api/ai-filter/summarize")
    try:
        with httpx.Client(timeout=300.0) as client:
            resp = client.post(url, json={"items": items})
        if resp.status_code == 200:
            data = resp.json()
            if data.get("success"):
                return (data.get("data") or {}).get("mapping", {}) or {}
        logger.warning("AI 摘要返回非成功: %s %s", resp.status_code, resp.text[:200])
    except Exception as e:  # noqa: BLE001
        logger.warning("调用 AI 摘要端点失败（已忽略）: %s", e)
    return {}


def _apply_domain_tags_and_summary(docs):
    """为全部文档统一打多领域标签并补全 AI 摘要（best-effort，不阻塞导入）。

    - 多标签：经 /precompute 端点批量计算，写入 doc["ai_tags"](list) 与 doc["ai_tag_ids"]。
    - AI 摘要：优先用既有 ai_summary；缺失项按预算做轻量 LLM 摘要；仍缺失则回退首段摘录。
    """
    # 1) 多领域标签：所有文档统一计算（以 url 为 key）
    ai_items = []
    for d in docs:
        if not d.get("url") or not d.get("title"):
            continue
        ai_items.append({
            "key": d["url"],
            "title": d["title"],
            "source": d.get("source", ""),
            "summary": (d.get("text") or "")[:200],
        })
    mapping = _fetch_ai_tags(ai_items)
    if mapping:
        for d in docs:
            tags = mapping.get(d.get("url"))
            if tags:
                d["ai_tags"] = tags
                d["ai_tag_ids"] = [t["tag_id"] for t in tags]

    # 2) AI 摘要：既有摘要保留；缺失项按预算 LLM 生成；仍缺失回退首段摘录
    budget = _ai_summary_budget()
    need = [d for d in docs if d.get("url") and not d.get("ai_summary")]
    sm_items = [{"key": d["url"], "title": d["title"], "text": (d.get("text") or "")[:1500]} for d in need]
    sm = _fetch_ai_summaries(sm_items, budget) if sm_items else {}
    for d in docs:
        if d.get("ai_summary"):
            continue
        s = sm.get(d.get("url"))
        if s:
            d["ai_summary"] = s
        else:
            d["ai_summary"] = (d.get("text") or "")[:120]
    logger.info("领域标签/摘要：标签映射 %d 条，LLM 摘要 %d 条", len(mapping), len(sm))


# 轻量领域兜底关键词表（tag_id 与通用 taxonomy 对齐：1~13 见 app/api/ai_filter.py）。
# 用途：当 AI 预计算端点不可达、文档 ai_tag_ids 为空时，用关键词保守归类，
# 保证领域标签不为空，避免按领域过滤/加权因空标签而完全失效。
# 仅作兜底，不覆盖 LLM 已打的多标签。
_DOMAIN_KEYWORDS: dict[int, list[str]] = {
    1: ["政策", "政务", "法规", "治理", "两会", "国务院", "部委", "条例", "通知"],
    2: ["国际", "外交", "地缘", "中美", "俄乌", "中东", "经贸博弈", "关税"],
    3: ["财经", "股市", "A股", "港股", "美股", "央行", "货币", "汇率", "上市", "财报", "基金"],
    4: ["互联网", "平台", "腾讯", "阿里", "字节", "美团", "百度", "电商", "App"],
    5: ["大模型", "人工智能", "AI", "GPT", "算力", "机器学习", "生成式"],
    6: ["手机", "消费电子", "可穿戴", "XR", "PC", "笔记本", "平板"],
    7: ["芯片", "半导体", "集成电路", "光刻", "国产替代", "先进制造"],
    8: ["新能源", "自动驾驶", "智能汽车", "车企", "电动车", "比亚迪", "特斯拉", "销量"],
    9: ["短视频", "影视", "综艺", "版权", "创作者", "媒体", "新闻业", "平台规则"],
    10: ["数据安全", "个人信息", "隐私", "反垄断", "合规", "监管"],
    11: ["融资", "独角兽", "风投", "并购", "创业", "投资"],
    12: ["民生", "教育", "医疗", "就业", "公共安全", "社会", "突发事件"],
    13: ["航天", "量子", "科研", "生命科学", "卫星", "突破"],
}


def _apply_domain_fallback(docs):
    """领域标签兜底：AI 预计算不可达时，用关键词保守归类，保证 ai_tag_ids 非空。

    仅补充（不覆盖）LLM 已打的多标签；命中多个领域时取分数（命中词数）最高的 1~2 个，
    避免噪声。归类结果写入 doc["ai_tags"]/doc["ai_tag_ids"]，与 _apply_domain_tags_and_summary
    输出格式一致（{tag_id, tag, score}）。
    """
    hits_total = 0
    for d in docs:
        if d.get("ai_tag_ids"):
            continue  # 已有 LLM 标签，跳过
        text_blob = f"{d.get('title', '')} {d.get('text', '')}"
        if not text_blob.strip():
            continue
        # 统计各领域命中词数
        scores: dict[int, int] = {}
        for tid, kws in _DOMAIN_KEYWORDS.items():
            cnt = sum(1 for kw in kws if kw in text_blob)
            if cnt:
                scores[tid] = cnt
        if not scores:
            # 无任何关键词命中：归入「社会民生与突发事件」(12) 作为宽口径兜底，
            # 避免标签完全为空导致领域过滤失效（score 取 0.3，明显低于 LLM 命中）。
            d["ai_tag_ids"] = [12]
            d["ai_tags"] = [{"tag_id": 12, "tag": "社会民生与突发事件", "score": 0.3}]
            hits_total += 1
            continue
        # 取命中最多的前 2 个领域（按命中数降序）
        ranked = sorted(scores.items(), key=lambda x: -x[1])[:2]
        tags = []
        for tid, cnt in ranked:
            tag_name = next(
                (t["tag"] for t in _GENERAL_TAG_NAMES if t["id"] == tid), f"领域{tid}"
            )
            tags.append({"tag_id": tid, "tag": tag_name, "score": min(1.0, 0.5 + 0.1 * cnt)})
        d["ai_tag_ids"] = [t["tag_id"] for t in tags]
        d["ai_tags"] = tags
        hits_total += 1
    if hits_total:
        logger.info("领域标签兜底：补充 %d 篇文档的 ai_tag_ids", hits_total)


# 与通用 taxonomy 对齐的领域名（id 1~13），用于兜底时回填 tag 名称。
_GENERAL_TAG_NAMES: list[dict] = [
    {"id": 1, "tag": "时政与公共政策"},
    {"id": 2, "tag": "国际与地缘政治"},
    {"id": 3, "tag": "财经与资本市场"},
    {"id": 4, "tag": "科技公司与互联网"},
    {"id": 5, "tag": "人工智能与大模型"},
    {"id": 6, "tag": "智能终端与消费电子"},
    {"id": 7, "tag": "半导体与硬科技"},
    {"id": 8, "tag": "智能汽车与出行"},
    {"id": 9, "tag": "内容与媒体行业"},
    {"id": 10, "tag": "数据与互联网治理"},
    {"id": 11, "tag": "创业与投资"},
    {"id": 12, "tag": "社会民生与突发事件"},
    {"id": 13, "tag": "科学前沿与航天"},
]


def extract_hotspots(c):
    """从 news 库提取热榜快照，计算综合热度分，构造知识库文档（source_type=hotspot）。

    仅在最新一份 news db 上调用（run_import 中已保证：先删旧热榜再入新）。
    每条热榜独立成文档，payload 携带 heat_score，供按热度排序检索（knowledge_search sort_by=heat）。
    同时收集热点条目调用后端内部 /precompute 端点打 AI 话题标签（ai_tags），
    写入文档后可供知识库按话题过滤/加权检索；端点不可达时优雅跳过。
    """
    out = []
    tables = _tables(c)
    if "news_items" not in tables:
        return out
    rows = c.execute(
        """
        SELECT n.id AS news_id, n.title, n.platform_id,
               COALESCE(p.name, n.platform_id) AS platform_name,
               n.rank, n.url AS url_norm, n.mobile_url,
               n.first_crawl_time, n.last_crawl_time, n.crawl_count
        FROM news_items n
        LEFT JOIN platforms p ON n.platform_id = p.id
        WHERE n.last_crawl_time = (
            SELECT MAX(n2.last_crawl_time)
            FROM news_items n2
            WHERE n2.platform_id = n.platform_id
        )
        """
    ).fetchall()
    for (news_id, title, platform_id, platform_name, rank, url_norm,
         mobile_url, first_ct, last_ct, crawl_count) in rows:
        ranks = []
        if "rank_history" in tables:
            rh = c.execute(
                "SELECT rank FROM rank_history WHERE news_item_id=? ORDER BY crawl_time DESC LIMIT 10",
                (news_id,),
            ).fetchall()
            ranks = [r[0] for r in rh if r[0] is not None]
        if not ranks and rank is not None:
            ranks = [rank]
        title_data = {"ranks": ranks, "count": len(ranks) or crawl_count or 1}
        heat = calculate_news_weight(title_data, 10, DEFAULT_WEIGHT_CONFIG)
        platform = platform_name or platform_id
        # 入库 url 统一用真实链接（url_norm 优先，回退 mobile_url），
        # 不再使用伪 id（hotspot-{platform_id}-{news_id}），否则向量兜底路径
        # 召回热榜时参考来源点不开文章详情页。空链接时留空，来源层会标注。
        real_url = (url_norm or mobile_url or "").strip()
        # 入库文本：含热度/排名/平台，便于语义检索召回，也便于直接展示
        text = f"【热榜】{platform} 排名第{rank} 热度{heat} 在榜{crawl_count or 1}次：{title}"
        if real_url:
            text += f"\n链接：{real_url}"
        out.append({
            "title": f"热榜 | {platform}：{title}",
            "text": text,
            "source": platform,
            "date": (last_ct or "")[:10],
            "url": real_url,
            "source_type": "hotspot",
            "heat_score": heat,
            "rank": rank,
            "platform_name": platform,
            "crawl_count": crawl_count or 1,
        })
    return out


EXTRACTORS = [extract_article_contents, extract_rss_items, extract_rss_articles, extract_wechat, extract_analysis]


def extract_all_from_db(path):
    # 以只读 + 超时方式打开，避免与正在写入的 we-mp-rss 主库相互阻塞
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    docs = []
    try:
        for ex in EXTRACTORS:
            try:
                docs += ex(c)
            except Exception as e:  # noqa: BLE001
                logger.warning("提取器 %s 在 %s 失败: %s", ex.__name__, path, e)
    finally:
        c.close()
    return docs


# NOTE: 导入不再直接打开 Qdrant 客户端（见 RAG_URL + /kb/upsert）。
# Qdrant 的本地嵌入式存储目录现由 rag_service 作为唯一持有者，避免多进程抢锁。


def _existing_point_ids(with_flags: bool = False):
    """从 rag_service 拉取集合内已有 point id（及携带 orig_source 的分析块 id）。

    用于增量跳过（避免每次全量重算）。Qdrant 由 rag_service 作为唯一持有者，
    导入通过 HTTP 接口查询，不再直接打开存储目录。
    """
    r = httpx.get(f"{RAG_URL}/kb/ids", timeout=120)
    r.raise_for_status()
    data = r.json()
    ids = set(data.get("ids", []))
    if not with_flags:
        return ids
    return ids, set(data.get("with_orig", []))


def _delete_legacy_analysis_chunks(collection: str) -> int:
    """清理遗留的 AI 分析分块（不含 orig_source 字段的旧版本分块）。

    通过 rag_service 的 /kb/cleanup_legacy_analysis 接口执行（Qdrant 唯一持有者）。
    删除后由增量 upsert 以新 payload 重建（强制重建逻辑见 run_import）。
    """
    r = httpx.post(f"{RAG_URL}/kb/cleanup_legacy_analysis", timeout=180)
    r.raise_for_status()
    deleted = r.json().get("deleted", 0)
    if deleted:
        logger.info("已清理 %d 个遗留 AI 分析分块", deleted)
    return deleted


def _delete_hotspot_chunks() -> int:
    """删除 source_type=hotspot 的全部分块：热榜快照每次刷新前调用，避免多日热榜累积。"""
    r = httpx.post(f"{RAG_URL}/kb/delete_by_source_type", json={"source_type": "hotspot"}, timeout=180)
    r.raise_for_status()
    deleted = r.json().get("deleted", 0)
    if deleted:
        logger.info("已删除 %d 个旧热榜分块", deleted)
    return deleted


def run_import(days_window: int = 20, wechat_only: bool = False) -> dict:
    """
    扫描 trendRadar/output，增量将新分块嵌入并 upsert 进 Qdrant。

    仅对尚未入库（uuid5 id 不在集合中）的分块执行嵌入与写入，
    避免每次全量重算，控制定时运行的资源开销。
    首次运行集合为空 => 等价于全量补灌。

    wechat_only: 仅导入微信文章（we-mp-rss 主库），用于快速验证链路/分钟级可检索。

    days_window: 导入时间窗口（天）。仅保留日期在「今天 - days_window」之后的文档，
    更早的数据视为不规范/低质，不入库以维护知识库质量（默认 20 天）。
    热榜快照仅取最新一份 db（天然落在窗口内），不受影响。

    Returns:
        {'scanned': int, 'embedded_new': int, 'upserted': int, 'skipped': int}
    """
    dbs = []
    # 小源优先：微信 / RSS 正文 / AI 分析 / rss 摘要 置前，news 大 backlog 置后，
    # 保证体量小的源（微信 529、RSS 239）能第一时间进库，news 16k+ 篇后台消化，
    # 避免大源排在前面时小源长期进不了知识库。
    # 微信公众号正文（真实来源）：we-mp-rss 主库
    dbs.append(WEMP_DB)
    dbs.append(os.path.join(ROOT, "hotspot_platform.db"))
    dbs.append(os.path.join(ROOT, "article_analysis.db"))
    dbs += sorted(glob.glob(os.path.join(ROOT, "rss", "*.db")))
    dbs += sorted(glob.glob(os.path.join(ROOT, "news", "*.db")))
    if wechat_only:
        # 仅微信：跳过其余所有源
        dbs = [d for d in dbs if os.path.abspath(d) == os.path.abspath(WEMP_DB)]
    dbs = [d for d in dbs if os.path.exists(d)]
    logger.info("找到 %d 个数据库文件（wechat_only=%s）", len(dbs), bool(wechat_only))

    # 预构建原文元数据映射，供 AI 分析分块回显原文来源
    build_orig_meta()

    docs = []
    for p in dbs:
        d = extract_all_from_db(p)
        logger.info("  %s -> %d 篇文档", os.path.basename(p), len(d))
        docs += d
    logger.info("共 %d 篇原始文档", len(docs))

    # 时间窗口过滤：丢弃日期早于 (今天 - days_window) 的文档，避免不规范历史数据污染知识库。
    # 无日期字段的文档（极少数）保守保留，由后续 cleanup 的 include_no_date 控制。
    if days_window and days_window > 0:
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=days_window)).strftime("%Y-%m-%d")
        before = len(docs)
        docs = [d for d in docs if not d.get("date") or d["date"] >= cutoff]
        logger.info("时间窗口过滤（近 %d 天，cutoff=%s）：%d -> %d 篇文档",
                    days_window, cutoff, before, len(docs))

    # 热榜快照：仅取最新一份 news db，刷新（先删旧的再插入最新的），避免多日热榜累积。
    news_dbs = sorted(glob.glob(os.path.join(ROOT, "news", "*.db")))
    if news_dbs:
        latest_news_db = news_dbs[-1]
        try:
            _delete_hotspot_chunks()
        except Exception as e:  # noqa: BLE001
            logger.warning("清理旧热榜分块失败: %s", e)
        try:
            hc = sqlite3.connect(f"file:{latest_news_db}?mode=ro", uri=True, timeout=30)
            try:
                hd = extract_hotspots(hc)
            finally:
                hc.close()
            # 日期取库文件名（news/<YYYY-MM-DD>.db）；库内 last_crawl_time 仅存时分，
            # 不能直接当 source.date，否则知识库按日期过滤/展示会出错。
            hd_date = os.path.basename(latest_news_db)[:-3]
            for d in hd:
                d["date"] = hd_date
            logger.info("  热榜快照 %s -> %d 篇文档", os.path.basename(latest_news_db), len(hd))
            docs += hd
        except Exception as e:  # noqa: BLE001
            logger.warning("提取热榜失败: %s", e)

    # 统一为【全部文档】打多领域标签 + 补全 AI 摘要（best-effort，失败不影响导入）
    _apply_domain_tags_and_summary(docs)
    # 领域标签兜底：AI 预计算不可达时，用关键词保守归类，保证 ai_tag_ids 非空
    _apply_domain_fallback(docs)

    import gc as _gc

    def _log_mem(tag: str) -> None:
        try:
            with open("/proc/self/status") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        rss_kb = int(line.split()[1])
                        logger.info("[mem] %s VmRSS=%.1f MiB", tag, rss_kb / 1024.0)
                        break
        except Exception:
            pass

    _log_mem("run_import:start")

    # Qdrant 由 rag_service 作为唯一持有者：集合于首次 /kb/upsert 时自动创建，
    # 无需导入侧建集合；以下经 HTTP 接口完成遗留清理与增量比对。
    # 清理历史遗留的 AI 分析孤儿分块（旧版本未携带 orig_source）
    _delete_legacy_analysis_chunks(COLLECTION)

    # 取出已有 id（含 AI 分析块是否已携带原文元数据标记），仅对新分块做嵌入
    existing, analysis_with_orig = _existing_point_ids(with_flags=True)
    logger.info("集合内已有 %d 个分块，进入增量比对", len(existing))

    def _flush(batch):
        """对一批 (doc, text, idx, pid) 执行嵌入+upsert，并立即释放大对象以控制内存峰值。

        关键修复：旧实现把所有分块一次性累积成全量 vectors/points（159 万块同时驻留，
        RSS 推到 10GiB 且不归还 OS）。这里改为每批处理完即 del + gc.collect()，
        峰值从「全量」降到「仅单批」，彻底消除内存高水位问题。
        """
        if not batch:
            return 0
        texts = [ch for _, ch, _, _ in batch]
        vectors = []
        for i in range(0, len(texts), BATCH_EMBED):
            b = texts[i:i + BATCH_EMBED]
            vectors += embed(b, task="retrieval_passage")
            logger.info("  已嵌入 %d/%d", min(i + BATCH_EMBED, len(texts)), len(texts))
        points = []
        for (d, ch, idx, pid), vec in zip(batch, vectors):
            points.append({
                "id": pid,
                "vector": vec,
                "payload": {
                    "text": ch, "title": d["title"], "source": d["source"],
                    "date": d["date"], "url": d["url"], "chunk_index": idx,
                    "orig_url": d.get("orig_url", ""),
                    "orig_source": d.get("orig_source", ""),
                    "is_analysis": bool(d.get("is_analysis", False)),
                    "source_type": d.get("source_type", ""),
                    "heat_score": d.get("heat_score", 0),
                    "rank": d.get("rank"),
                    "platform_name": d.get("platform_name", ""),
                    "crawl_count": d.get("crawl_count", 0),
                    "ai_tags": d.get("ai_tags", []),
                    "ai_tag_ids": d.get("ai_tag_ids", []),
                    "ai_summary": d.get("ai_summary", ""),
                },
            })
        done = 0
        for i in range(0, len(points), 200):
            bb = points[i:i + 200]
            r = httpx.post(f"{RAG_URL}/kb/upsert", json={"points": bb}, timeout=180)
            r.raise_for_status()
            done += r.json().get("upserted", 0)
        # 立即释放本批向量/点位，避免 159 万块同时驻留把 RSS 推到 10GiB
        del texts, vectors, points
        _gc.collect()
        return done

    # 流式遍历：边切块边按 BATCH_UPSERT 批次嵌入+写入，杜绝全量 points/vectors 驻留。
    BATCH_UPSERT = 4000
    batch = []          # (doc, text, idx, pid)
    skipped = 0
    embedded_new = 0
    upserted = 0
    total_chunks = 0
    for d in docs:
        for i, ch in enumerate(chunk_text(
            d["text"], title=d.get("title", ""), source=d.get("source", "")
        )):
            total_chunks += 1
            # 幂等 key 与历史一致（source|url|idx），确保增量跳过生效
            pid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{d['source']}|{d['url']}|{i}"))
            if pid in existing:
                # 已存在：若是未携带原文元数据的旧 AI 分析块，强制重建以写入 orig_source
                if d.get("is_analysis") and pid not in analysis_with_orig:
                    pass
                else:
                    skipped += 1
                    continue
            batch.append((d, ch, i, pid))
            if len(batch) >= BATCH_UPSERT:
                upserted += _flush(batch)
                embedded_new += len(batch)
                batch.clear()
    if batch:
        upserted += _flush(batch)
        embedded_new += len(batch)

    logger.info("共遍历 %d 个文本块，需新嵌入 %d 个，跳过 %d 个", total_chunks, embedded_new, skipped)
    if total_chunks == 0:
        logger.warning("无可用文本块，终止")
        del docs, existing, analysis_with_orig, batch
        _gc.collect()
        return {"scanned": 0, "embedded_new": 0, "upserted": 0, "skipped": 0}
    if embedded_new == 0:
        logger.info("无新增内容，跳过嵌入与写入")

    # 释放大对象，避免 RSS 长期维持高水位
    del docs, existing, analysis_with_orig, batch
    _gc.collect()
    _log_mem("run_import:end")

    # 取集合当前点数（经 rag_service，不直连 Qdrant）
    try:
        cnt = httpx.get(f"{RAG_URL}/health", timeout=30).json().get("points", 0)
    except Exception:
        cnt = 0
    logger.info(
        "增量导入完成。本次新嵌入 %d 个，跳过 %d 个；集合 %s 当前点数: %d",
        upserted, skipped, COLLECTION, cnt,
    )
    return {
        "scanned": total_chunks,
        "embedded_new": upserted,
        "upserted": upserted,
        "skipped": skipped,
    }


def main():
    stats = run_import()
    logger.info("导入统计: %s", stats)


def run_wechat_only() -> dict:
    """定向导入微信文章（we-mp-rss 主库），分钟级灌入知识库供快速验证。

    分块 id 与全量一致（uuid5 source|url|idx），后续全量导入会自动跳过、不重复嵌入。
    """
    stats = run_import(wechat_only=True)
    logger.info("微信定向导入统计: %s", stats)
    return stats


def run_import_hotspots() -> dict:
    """定向补灌热榜快照（source_type=hotspot），不触碰其他分块，开销极小。

    仅取最新一份 news db，调用 extract_hotspots 提取热榜文档，嵌入后 upsert。
    供「今日最热十条」这类走 knowledge_search(sort_by=heat, source_type=hotspot)
    的请求使用，也作为 search_hotspots 之外的向量检索兜底。
    幂等：先删旧热榜再入新，避免多日热榜累积。
    """
    news_dbs = sorted(glob.glob(os.path.join(ROOT, "news", "*.db")))
    if not news_dbs:
        logger.warning("未找到任何 news db，跳过热榜补灌")
        return {"scanned": 0, "embedded_new": 0, "upserted": 0, "skipped": 0}
    latest_news_db = news_dbs[-1]
    try:
        _delete_hotspot_chunks()
    except Exception as e:  # noqa: BLE001
        logger.warning("清理旧热榜分块失败（继续）: %s", e)

    hc = sqlite3.connect(f"file:{latest_news_db}?mode=ro", uri=True, timeout=30)
    try:
        docs = extract_hotspots(hc)
    finally:
        hc.close()
    if not docs:
        logger.warning("热榜提取为空，跳过：%s", latest_news_db)
        return {"scanned": 0, "embedded_new": 0, "upserted": 0, "skipped": 0}

    hd_date = os.path.basename(latest_news_db)[:-3]
    for d in docs:
        d["date"] = hd_date
    _apply_domain_tags_and_summary(docs)
    _apply_domain_fallback(docs)
    logger.info("热榜快照 %s -> %d 篇文档", hd_date, len(docs))

    chunks = []
    for d in docs:
        for i, ch in enumerate(chunk_text(
            d["text"], title=d.get("title", ""), source=d.get("source", "")
        )):
            chunks.append((d, ch, i))

    existing = _existing_point_ids()
    to_embed, skipped = [], 0
    for d, ch, idx in chunks:
        # 幂等 key 与历史一致（source|url|idx），避免改 key 引发孤儿爆炸。
        pid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{d['source']}|{d['url']}|{idx}"))
        if pid in existing:
            skipped += 1
            continue
        to_embed.append((d, ch, idx, pid))

    if not to_embed:
        logger.info("无新增热榜分块（已存在），跳过嵌入")
        return {"scanned": len(chunks), "embedded_new": 0, "upserted": 0, "skipped": skipped}

    texts = [ch for _, ch, _, _ in to_embed]
    vectors = []
    for i in range(0, len(texts), BATCH_EMBED):
        vectors += embed(texts[i:i + BATCH_EMBED], task="retrieval_passage")

    points = []
    for (d, ch, idx, pid), vec in zip(to_embed, vectors):
        points.append({
            "id": pid,
            "vector": vec,
            "payload": {
                "text": ch, "title": d["title"], "source": d["source"],
                "date": d["date"], "url": d["url"], "chunk_index": idx,
                "orig_url": d.get("orig_url", ""),
                "orig_source": d.get("orig_source", ""),
                "is_analysis": bool(d.get("is_analysis", False)),
                "source_type": d.get("source_type", ""),
                "heat_score": d.get("heat_score", 0),
                "rank": d.get("rank"),
                "platform_name": d.get("platform_name", ""),
                "crawl_count": d.get("crawl_count", 0),
                "ai_tags": d.get("ai_tags", []),
                "ai_tag_ids": d.get("ai_tag_ids", []),
                "ai_summary": d.get("ai_summary", ""),
            },
        })
    upserted = 0
    for i in range(0, len(points), 200):
        batch = points[i:i + 200]
        r = httpx.post(f"{RAG_URL}/kb/upsert", json={"points": batch}, timeout=180)
        r.raise_for_status()
        upserted += r.json().get("upserted", 0)
    logger.info("热榜补灌完成：新嵌入 %d，跳过 %d", upserted, skipped)
    return {"scanned": len(chunks), "embedded_new": upserted, "upserted": upserted, "skipped": skipped}


def run_cleanup(older_than_days: int = 20) -> int:
    """清理过期分块，维持知识库新鲜度（解决『知识库陈旧』）。

    默认阈值 20 天，与 run_import 的导入窗口保持一致：仅保留近 20 天内容，
    更早的不规范数据不入库/不留库。
    仅删除 payload.date 早于阈值的普通分块，保留热榜快照（hotspot）与 AI 分析（analysis）。
    经 rag_service 的 /kb/cleanup_expired 接口执行（Qdrant 唯一持有者）。
    """
    try:
        r = httpx.post(
            f"{RAG_URL}/kb/cleanup_expired",
            json={"older_than_days": older_than_days},
            timeout=300,
        )
        r.raise_for_status()
        deleted = r.json().get("deleted", 0)
        logger.info("过期清理完成：删除 %d 个分块（阈值 %d 天）", deleted, older_than_days)
        return deleted
    except Exception as e:  # noqa: BLE001
        logger.warning("过期清理失败: %s", e)
        return 0


def schedule_import(interval_hours: int = 6, cleanup_days: int = 20):
    """轻量定时调度：周期性增量导入 + 过期清理，实现知识库自动新陈代谢。

    无需外部 cron：单进程内 APScheduler 风格循环（用 threading.Timer 自调度），
    避免引入额外依赖。启动后每 interval_hours 小时跑一次 run_import，
    每 24 小时跑一次 run_cleanup。

    cleanup_days: 知识库时间窗口（天），同时作为导入窗口与过期清理阈值（默认 20 天）。
    仅保留近 cleanup_days 天的内容，更早的不规范数据不入/不留知识库。
    """
    import threading

    logger.info("启动知识库定时新陈代谢：导入间隔 %d 小时，时间窗口 %d 天",
                interval_hours, cleanup_days)

    def _loop():
        try:
            run_import(days_window=cleanup_days)
        except Exception as e:  # noqa: BLE001
            logger.warning("定时增量导入异常: %s", e)
        # 每天清理一次（按导入次数近似：24 / interval_hours）
        if not hasattr(_loop, "tick"):
            _loop.tick = 0
        _loop.tick += 1
        if _loop.tick * interval_hours >= 24:
            _loop.tick = 0
            try:
                run_cleanup(cleanup_days)
            except Exception as e:  # noqa: BLE001
                logger.warning("定时过期清理异常: %s", e)
        threading.Timer(interval_hours * 3600, _loop).start()

    threading.Timer(interval_hours * 3600, _loop).start()
    logger.info("定时新陈代谢已注册（首次运行在 %d 小时后）", interval_hours)


def run_once_with_cleanup(older_than_days: int = 20) -> dict:
    """单次完整新陈代谢：过期清理 + 增量导入（近 older_than_days 天），供手动/脚本调用与评测基线。

    顺序：先 cleanup 清掉存量超窗口旧块，再 run_import 只入近 N 天，确保知识库最终仅含近 N 天内容。
    """
    run_cleanup(older_than_days)
    stats = run_import(days_window=older_than_days)
    return stats


if __name__ == "__main__":
    import sys
    # 单实例互斥：任何运行模式（一次性/--schedule/--wechat-only）都需先抢锁，
    # 抢不到锁直接退出，从根本上杜绝并发雪崩。
    if not acquire_lock():
        logger.warning("另一实例正在运行，本进程退出（flock 互斥）")
        sys.exit(0)
    # 导入间隔可由环境变量覆盖（默认 6 小时，向后兼容）
    try:
        interval_hours = int(os.getenv("KB_IMPORT_INTERVAL_HOURS", "6"))
    except ValueError:
        interval_hours = 6

    if "--schedule" in sys.argv:
        # 首次立即跑一次，然后进入定时循环
        run_once_with_cleanup()
        schedule_import(interval_hours=interval_hours)
    elif "--cleanup" in sys.argv:
        run_cleanup()
    elif "--wechat-only" in sys.argv:
        # 仅定向导入微信文章（分钟级），便于快速验证链路
        run_wechat_only()
    elif "--hotspots-only" in sys.argv:
        # 仅定向补灌热榜快照（开销极小，供「今日最热」类查询使用）
        stats = run_import_hotspots()
        logger.info("热榜补灌统计: %s", stats)
    else:
        main()
