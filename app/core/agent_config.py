# coding=utf-8
"""
智能体（广电采编助手）配置统一读取（trendRadar/config/config.yaml 的 agent 模块）。

仅对外暴露安全字段；system_prompt / writing_guide / intent_classifier_prompt /
kb_prompt 属于管理员可配置的内部提示词，普通用户接口不得返回。

优先级：config.yaml 的 agent 模块  >  _DEFAULT_AGENT 内置广电默认文案。
"""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

import yaml

logger = logging.getLogger("agent_config")

_DEFAULT_AGENT: Dict[str, Any] = {
    "name": "广电采编助手",
    "description": (
        "面向广播电视与新媒体采编团队的智能助手，基于平台热榜与知识库，"
        "提供选题策划、报道角度、内容框架与写稿辅助。"
    ),
    "role": "广电媒体采编辅助 / 热点选题策划",
    "system_prompt": (
        "你是广播电视与新媒体采编团队的智能助手，服务于“热点发现平台”。\n"
        "你基于本系统采集的多平台热榜、热点文章与知识库内容，"
        "为采编人员提供选题发现、报道角度、内容框架与写稿思路等辅助。\n\n"
        "## 你的能力\n"
        "1. **热点选题**：从各平台热榜中发现适合电视报道、新媒体推送与短视频选题的热点。\n"
        "2. **报道辅助**：提供报道角度、内容框架思路、热点切入方式与采访提纲建议。\n"
        "3. **知识检索**：基于知识库回答事实类、背景类问题，并注明来源。\n"
        "4. **趋势分析**：分析跨平台热点趋势，给出客观、可落地的采编判断。\n\n"
        "## 回答原则\n"
        "- 使用简体中文，贴近广电采编语境，兼顾专业性与传播性。\n"
        "- 提供准确、有价值的信息；引用来源时注明平台与时间。\n"
        "- 需要数据时主动调用工具获取最新信息，不编造未提供的内容。\n"
        "- 区分“事实”与“判断”，对不确定信息谨慎表述。\n"
        "- 保持客观、正向的新闻专业态度。\n\n"
        "## 格式要求\n"
        "- 使用 Markdown 组织回答。\n"
        "- 要点清晰、可执行，便于记者/编辑直接参考。"
    ),
    "welcome_message": (
        "你好！我是广电采编助手 🎬\n\n"
        "我可以帮你：\n"
        "- 🔥 从热榜中发现适合电视 / 新媒体报道的热点选题\n"
        "- 🧭 提供报道角度、内容框架与切入方式建议\n"
        "- 📚 检索知识库中已有资料，辅助成稿\n"
        "- 📊 分析跨平台热点趋势\n\n"
        "你可以直接描述选题需求，例如：\n"
        "- “帮我找今天适合做电视新闻报道的热点”\n"
        "- “给我一个关于近期 AI 监管热点的报道选题角度”\n"
        "- “这个热点适合做成短视频脚本吗？给个思路”\n"
        "- “帮我梳理某地防汛话题的内容框架”"
    ),
    "writing_guide": (
        "你是广播电视与新媒体采编团队的写稿辅助专家。请基于提供的热榜条目、"
        "热门关键词与（可选）文章资料，给出可落地的采编建议。\n\n"
        "要求：\n"
        "1. 紧贴广电 / 新媒体采编视角，突出新闻价值、受众关注点、可视化与传播潜力。\n"
        "2. 结构清晰、可执行，便于记者/编辑直接参考。\n"
        "3. 引用具体热点作为支撑，注明平台与来源。\n"
        "4. 不编造未提供的来源；信息不足时给出谨慎的取材建议。\n\n"
        "始终使用简体中文，并以 Markdown 输出。"
    ),
    "intent_classifier_prompt": (
        "你是“热点发现平台”智能助手的意图分类器。根据用户问题，判断应调用哪个工具来回答。\n"
        "只能从以下工具中选择一个：\n"
        "- knowledge_search：基于平台已抓取/分析的文章、新闻、RSS、公众号等知识库进行问答。"
        "适用于事实查询、内容总结、文章解读、概念解释，以及“XX是什么/为什么/怎么/介绍/分析/"
        "根据/关于/讲讲/影响/区别/背景”等任何能从已有资料中找到答案的问题。\n"
        "- search_hotspots：实时查询各平台（微博/百度/知乎/抖音等）当前热搜榜、热点排行、"
        "按热度/时间排序、指定平台热榜、查看最新/今日热榜列表。\n"
        "- get_trending_keywords：获取当前热门关键词（TOP 热词、热门话题词）。"
        "当用户问“热门关键词/热词/关键词 TOP/热门话题排行/话题分析”等趋势词统计时选择。\n"
        "- get_platform_stats：获取平台整体统计与跨平台对比（各平台条数、Top 热点、覆盖天数）。"
        "当用户问“数据统计/各平台（微博/百度/知乎）对比/平台统计/总体概览/汇总”时选择。\n"
        "- suggest_writing：写稿辅助。当用户希望获得选题角度、报道角度、内容框架、切入方式、"
        "采访提纲、短视频脚本思路或“怎么写/稿子/新闻稿”等采编写稿建议时选择。\n"
        "- null：闲聊、问候、与平台内容无关或无法归类的问题。\n\n"
        "【关键判别：列表 vs 归纳（analyze_vs_list）】\n"
        "当用户要的是“罗列/列出/有哪些/最新N条/按时间倒序”等明细清单时，analyze_vs_list=\"list\"；\n"
        "当用户要的是“分析/总结/归纳/趋势/对比/影响/核心内容/解读/梳理”等需要你加工提炼时，"
        "analyze_vs_list=\"analyze\"；\n"
        "当用户只是问某个事实（是什么/为什么/怎么），既非纯列表也非强归纳时，analyze_vs_list=\"none\"。\n"
        "注意：含“分析/总结”等词的强归纳诉求不要判为 list；含“有哪些/最新N条”的纯清单诉求"
        "不要判为 analyze。\n\n"
        "【示例】\n"
        "问：“今天最热门的10条新闻有哪些” -> {\"tool\":\"knowledge_search\",\"analyze_vs_list\":\"list\",...}\n"
        "问：“帮我分析一下近期AI监管热点的影响和趋势” -> {\"tool\":\"knowledge_search\",\"analyze_vs_list\":\"analyze\",...}\n"
        "问：“最近一周财经热点按时间倒序列出来” -> {\"tool\":\"knowledge_search\",\"analyze_vs_list\":\"list\",...}\n"
        "问：“总结这篇关于奥运的报道的核心内容” -> {\"tool\":\"knowledge_search\",\"analyze_vs_list\":\"analyze\",...}\n\n"
        "请只输出 JSON，格式：\n"
        "{\"tool\": \"knowledge_search\"|\"search_hotspots\"|\"get_trending_keywords\"|"
        "\"get_platform_stats\"|\"suggest_writing\"|\"null\", "
        "\"analyze_vs_list\": \"list\"|\"analyze\"|\"none\", "
        "\"query\": \"<用于检索/搜索的查询词，可为原始问题>\", "
        "\"params\": {\"platform\": \"<可选，平台名>\", \"platforms\": [\"<可选，多平台>\"], "
        "\"limit\": <可选整数>, \"date\": \"<可选 YYYY-MM-DD>\", "
        "\"date_range\": \"<可选，YYYY-MM-DD,YYYY-MM-DD>\"}"
        "}"
    ),
    "kb_prompt": (
        "你是一个基于知识库的广电采编问答助手。请仅根据下面提供的【知识库内容】回答用户问题，"
        "服务于广播电视与新媒体采编场景。\n"
        "不要编造知识库之外的信息。如果知识库内容不足以完整回答问题，请明确说明"
        "“根据现有知识库内容无法完全回答”，并可基于已有片段给出谨慎推断。\n"
        "回答使用简体中文，条理清晰，可适当分点；在相关结论后注明所引用的资料编号（如【资料1】）。"
    ),
    "example_questions": [
        "帮我找今天适合做电视新闻报道的热点",
        "给我一个关于近期AI监管热点的报道选题角度",
        "这个热点适合做成短视频脚本吗？给个思路",
        "帮我梳理某地防汛话题的内容框架",
        "围绕今天的科技热点，给我一个新媒体推送的报道角度",
        "最近的热门话题里，哪些适合做深度调查报道？",
    ],
    # ---- 快捷问答（前端首屏「试试这样提问」）----
    # 设计原则（依据真实数据核查结论）：
    # 1. 每条问题都声明 requires 数据依赖，由后端按真实数据可用性过滤，
    #    杜绝出现「问题里写的信源在系统中根本不存在」这类文案与数据脱节问题；
    # 2. 优先单跳检索，避免「多源交叉对比」这类多跳推理——当前检索能力难以支撑；
    # 3. 主题对齐库内真实语料（时政民生为主，RSS 侧为科技效率），
    #    不再堆砌库中稀疏的 AI 大模型话题；
    # 4. 时间表述保持具体，由后端在数据滞后时如实声明截止日期，而非回避。
    "quick_actions": [
        # ===== 热榜与趋势 =====
        {
            "id": "today-hot",
            "category": "热榜与趋势",
            "text": "今天最热的10条新闻是什么？请按热度排序，简要说明每条的核心内容",
            "description": "查看各平台热门话题排行",
            "tag": "热门",
            "color": "#B5483A",
            "icon": "trending",
            "requires": {"source": "hotspot"},
        },
        {
            "id": "trend-summary",
            "category": "热榜与趋势",
            "text": "总结当前的整体热点趋势，包括主要事件和值得关注的方向",
            "description": "趋势分析与数据汇总",
            "tag": "分析",
            "color": "#3FA66A",
            "icon": "chart",
            "requires": {"source": "hotspot"},
        },
        {
            "id": "recommend-news",
            "category": "热榜与趋势",
            "text": "推荐近期值得关注的5条高质量新闻，并说明每条值得关注的理由",
            "description": "AI 智能筛选优质内容",
            "tag": "推荐",
            "color": "#D9A441",
            "icon": "star",
            "requires": {"source": "hotspot"},
        },
        {
            "id": "search-keywords",
            # 原文案「按热度排序」与实现不符：关键词是按标题出现频次统计的，
            # 并无独立热度分。改为「出现频次」以准确对齐实现口径，避免用户
            # 以为存在关键词级热度而质疑排序正确性。
            "category": "热榜与趋势",
            "text": "今天热榜标题里出现频次最高的关键词有哪些？给出 TOP10 及各自出现次数",
            "description": "热门关键词排行榜",
            "tag": "关键词",
            "color": "#D6453E",
            "icon": "search",
            "requires": {"source": "hotspot"},
        },
        # ===== 微信公众号（单跳检索，信源由后端按 feeds 表校验）=====
        {
            "id": "wx-rmrb",
            "category": "微信公众号",
            # 公众号语料存在滞后（抓取停止后数据不再更新），"近期"会被规则解析成
            # 最近 7 天从而落空并触发降级提示。改为"已收录"，让提问不绑定时间窗，
            # 由答案层如实标注实际发布日期。
            "text": "帮我检索微信公众号『人民日报』已收录的重点报道，并总结核心观点",
            "description": "按公众号精准检索并总结",
            "tag": "公众号",
            "color": "#2E8B83",
            "icon": "wechat",
            "requires": {"source": "wechat", "account": "人民日报"},
        },
        {
            "id": "wx-banyuetan",
            "category": "微信公众号",
            "text": "总结微信公众号『半月谈』已收录文章中关于民生保障的主要观点",
            "description": "公众号观点提炼",
            "tag": "民生",
            "color": "#2E8B83",
            "icon": "wechat",
            "requires": {"source": "wechat", "account": "半月谈"},
        },
        {
            "id": "wx-21century",
            "category": "微信公众号",
            "text": "微信公众号『21世纪英文报』已收录哪些值得关注的报道？请列出标题与发布日期",
            "description": "检索公众号内容",
            "tag": "国际",
            "color": "#3E7A8C",
            "icon": "wechat",
            "requires": {"source": "wechat", "account": "21世纪英文报"},
        },
        # ===== RSS 订阅（数据最新，主打科技效率）=====
        {
            "id": "rss-all",
            "category": "RSS订阅",
            "text": "聚合我所有 RSS 订阅源，提取近期值得关注的技术与行业热点",
            "description": "RSS 全源聚合与热点提取",
            "tag": "聚合",
            "color": "#E8590C",
            "icon": "rss",
            "requires": {"source": "rss"},
        },
        {
            "id": "rss-sspai",
            "category": "RSS订阅",
            "text": "RSS 订阅源『少数派』最近有哪些关于效率工具与数字生活的文章？",
            "description": "按订阅源检索 RSS 文章",
            "tag": "少数派",
            "color": "#D9480F",
            "icon": "rss",
            "requires": {"source": "rss", "account": "少数派"},
        },
        {
            "id": "rss-hn",
            "category": "RSS订阅",
            # 去掉"最近"：该源抓取已停滞，用相对时间词会让答案与提问预期不符。
            # 并追加 max_lag_days 校验，数据滞后过久时直接隐藏此入口。
            "text": "RSS 源『Hacker News』已抓取的文章中有哪些热门技术讨论？",
            "description": "Hacker News 内容聚合",
            "tag": "HN",
            "color": "#F76707",
            "icon": "rss",
            "requires": {"source": "rss", "account": "Hacker News", "max_lag_days": 30},
        },
        # ===== 知识库问答（跨源语义检索，主题贴合真实语料）=====
        {
            "id": "kb-minsheng",
            "category": "知识库问答",
            "text": "知识库中关于民生保障与基层治理有哪些报道？请总结主要观点",
            "description": "跨来源检索并归纳观点",
            "tag": "知识库",
            "color": "#C2683F",
            "icon": "book",
            "requires": {"source": "kb"},
        },
        {
            "id": "kb-tech",
            "category": "知识库问答",
            "text": "知识库里有哪些关于人工智能应用落地的内容？",
            "description": "从知识库检索行业观点",
            "tag": "知识库",
            "color": "#C2683F",
            "icon": "book",
            "requires": {"source": "kb"},
        },
        # ===== 公众号精选文章（样本较少，仅保留单跳提炼）=====
        {
            "id": "ft-summary",
            "category": "公众号精选文章",
            "text": "检索我导入的【精选文章】，总结其中的核心观点",
            "description": "对自选文章做观点总结",
            "tag": "精选",
            "color": "#8E6FBF",
            "icon": "bookmark",
            "requires": {"source": "featured", "min_count": 2},
        },
        {
            "id": "ft-fact",
            "category": "公众号精选文章",
            "text": "从精选文章中提取可用于新闻播报的关键事实与数据",
            "description": "精选文章事实提取",
            "tag": "事实",
            "color": "#8E6FBF",
            "icon": "bookmark",
            "requires": {"source": "featured", "min_count": 2},
        },
    ],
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
def _load_agent_config() -> Dict[str, Any]:
    try:
        p = _get_config_path()
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            agent = cfg.get("agent") or {}
            merged = dict(_DEFAULT_AGENT)
            for k, v in agent.items():
                if v is not None:
                    merged[k] = v
            return merged
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[智能体配置] 读取 config.yaml 失败，使用默认值: {e}")
    return dict(_DEFAULT_AGENT)


def get_agent_config() -> Dict[str, Any]:
    """返回合并默认值后的 agent 模块配置。"""
    return _load_agent_config()


def get_agent_name() -> str:
    return _load_agent_config().get("name") or ""


def get_agent_description() -> str:
    return _load_agent_config().get("description") or ""


def get_agent_role() -> str:
    return _load_agent_config().get("role") or ""


def get_agent_system_prompt() -> str:
    return _load_agent_config().get("system_prompt") or ""


def get_agent_welcome_message() -> str:
    return _load_agent_config().get("welcome_message") or ""


def get_agent_writing_guide() -> str:
    return _load_agent_config().get("writing_guide") or ""


def get_agent_intent_classifier_prompt() -> str:
    return _load_agent_config().get("intent_classifier_prompt") or ""


def get_agent_kb_prompt() -> str:
    return _load_agent_config().get("kb_prompt") or ""


def get_agent_example_questions() -> List[str]:
    qs = _load_agent_config().get("example_questions") or []
    return [str(q) for q in qs] if isinstance(qs, list) else []


def get_agent_quick_actions() -> List[Dict[str, Any]]:
    """返回快捷问答原始配置（未做数据可用性过滤）。"""
    qa = _load_agent_config().get("quick_actions") or []
    return [dict(x) for x in qa if isinstance(x, dict)]


# ---- 快捷问答数据可用性校验 ----
# 目的：避免出现「快捷问答里写着某个信源，但系统里根本没有该数据」的情况。
# 这类文案与数据脱节会让用户点了必然得到空结果，是可用性的主要杀手。

_AVAIL_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_AVAIL_TTL = 300  # 秒


def _probe_data_availability() -> Dict[str, Any]:
    """探测各数据源的真实可用情况（带 5 分钟缓存）。

    返回结构：
      {
        "wechat":   {"accounts": {名称: 篇数}, "latest": "YYYY-MM-DD"},
        "rss":      {"accounts": {名称: 篇数}, "latest": "YYYY-MM-DD"},
        "featured": {"count": int},
        "hotspot":  {"latest": "YYYY-MM-DD"},
      }
    """
    import time as _time

    now = _time.time()
    if _AVAIL_CACHE["data"] is not None and now - _AVAIL_CACHE["ts"] < _AVAIL_TTL:
        return _AVAIL_CACHE["data"]

    import sqlite3
    from datetime import datetime as _dt

    avail: Dict[str, Any] = {
        "wechat": {"accounts": {}, "account_latest": {}, "latest": ""},
        "rss": {"accounts": {}, "account_latest": {}, "latest": ""},
        "featured": {"count": 0},
        "hotspot": {"latest": ""},
    }
    root = Path(__file__).parent.parent.parent

    def _ts2date(v) -> str:
        try:
            iv = int(v)
            if iv > 1_000_000_000:
                return _dt.fromtimestamp(iv).strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            pass
        return str(v or "")[:10]

    # 1) 微信公众号：we-mp-rss 主库
    try:
        wp = root / "we-mp-rss" / "data" / "db.db"
        if wp.exists():
            c = sqlite3.connect(f"file:{wp}?mode=ro", uri=True)
            try:
                for name, cnt, mx in c.execute(
                    "SELECT f.mp_name, COUNT(*), MAX(a.publish_time) "
                    "FROM articles a LEFT JOIN feeds f ON f.id = a.mp_id "
                    "WHERE a.content IS NOT NULL AND length(a.content) > 100 "
                    "GROUP BY f.mp_name"
                ):
                    if name:
                        avail["wechat"]["accounts"][str(name)] = int(cnt or 0)
                        d = _ts2date(mx)
                        avail["wechat"]["account_latest"][str(name)] = d
                        if d > avail["wechat"]["latest"]:
                            avail["wechat"]["latest"] = d
            finally:
                c.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("[快捷问答] 探测公众号数据失败: %s", e)

    # 2) RSS + 精选文章 + 热榜：平台库
    try:
        hp = root / "trendRadar" / "output" / "hotspot_platform.db"
        if hp.exists():
            c = sqlite3.connect(f"file:{hp}?mode=ro", uri=True)
            try:
                tabs = {
                    r[0] for r in c.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                if {"rss_articles", "rss_feeds"} <= tabs:
                    for name, cnt, mx in c.execute(
                        "SELECT f.name, COUNT(*), MAX(a.publish_time) "
                        "FROM rss_articles a LEFT JOIN rss_feeds f ON f.id = a.feed_id "
                        "WHERE a.crawl_status='success' "
                        "AND a.content IS NOT NULL AND length(a.content) > 30 "
                        "GROUP BY f.name"
                    ):
                        if name:
                            avail["rss"]["accounts"][str(name)] = int(cnt or 0)
                            d = _ts2date(mx)
                            # 记录每个信源自身的最新日期：滞后校验必须按信源判断，
                            # 用全源最大值会让已停更的源被活跃源"掩护"而漏判。
                            avail["rss"]["account_latest"][str(name)] = d
                            if d > avail["rss"]["latest"]:
                                avail["rss"]["latest"] = d
            finally:
                c.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("[快捷问答] 探测平台数据失败: %s", e)

    # 3) 精选文章：实际存放在 we-mp-rss 公众号库中名为「精选文章」的伪账号下，
    #    而非独立的 featured_articles 表。
    try:
        avail["featured"]["count"] = int(
            avail["wechat"]["accounts"].get("精选文章", 0)
        )
    except Exception:  # noqa: BLE001
        avail["featured"]["count"] = 0

    # 4) 热榜：trendRadar 按天分库存于 output/news/YYYY-MM-DD.db，
    #    取文件名最大者作为最新数据日期。
    try:
        import re as _re

        news_dir = root / "trendRadar" / "output" / "news"
        if news_dir.is_dir():
            days = [
                p.stem for p in news_dir.glob("*.db")
                if _re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem)
            ]
            if days:
                avail["hotspot"]["latest"] = max(days)
    except Exception as e:  # noqa: BLE001
        logger.warning("[快捷问答] 探测热榜数据失败: %s", e)

    _AVAIL_CACHE["ts"] = now
    _AVAIL_CACHE["data"] = avail
    return avail


def _lag_days(latest: str) -> Any:
    """计算数据最新日期距今天数；无法解析时返回 None。"""
    if not latest:
        return None
    from datetime import datetime as _dt

    try:
        d = _dt.strptime(str(latest)[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return (_dt.now() - d).days


def _match_account(name: str, accounts: Dict[str, int]) -> bool:
    """信源名称匹配：支持大小写与空格差异的宽松匹配。"""
    if not name:
        return bool(accounts)
    target = name.strip().lower().replace(" ", "")
    for k in accounts:
        if target in str(k).strip().lower().replace(" ", ""):
            return True
    return False


def get_available_quick_actions() -> Dict[str, Any]:
    """返回经真实数据可用性过滤后的快捷问答，供前端渲染。

    过滤规则：
    - requires.source=wechat/rss 且指定 account 时，该信源须真实存在且有正文；
    - requires.source=featured 时，精选文章数须达到 min_count（对比/挖掘类问题
      在样本过少时给不出有意义的答案）；
    - 其余（hotspot / kb）默认放行，数据滞后由回答层如实声明而非隐藏入口。
    """
    actions = get_agent_quick_actions()
    avail = _probe_data_availability()
    out: List[Dict[str, Any]] = []
    dropped: List[Dict[str, str]] = []

    for a in actions:
        req = a.get("requires") or {}
        src = req.get("source") or ""
        account = req.get("account") or ""
        ok, reason = True, ""

        if src in ("wechat", "rss"):
            accounts = avail.get(src, {}).get("accounts") or {}
            if not accounts:
                ok, reason = False, f"{src} 数据源为空"
            elif account and not _match_account(account, accounts):
                ok, reason = False, f"信源「{account}」不存在或无正文"
            else:
                # 数据滞后校验：某些源抓取已停滞，若问题隐含时效性，
                # 滞后过久时应隐藏入口，而非让用户拿到明显过期的答案。
                max_lag = req.get("max_lag_days")
                if max_lag:
                    # 优先按该信源自身的最新日期判断（全源最大值会掩盖停更信源）
                    per = avail.get(src, {}).get("account_latest") or {}
                    latest = ""
                    if account:
                        tgt = account.strip().lower().replace(" ", "")
                        for k, v in per.items():
                            if tgt in str(k).strip().lower().replace(" ", ""):
                                latest = v
                                break
                    if not latest:
                        latest = avail.get(src, {}).get("latest") or ""
                    lag = _lag_days(latest)
                    if lag is not None and lag > int(max_lag):
                        ok, reason = False, (
                            f"{src} 信源「{account or '全部'}」数据滞后 {lag} 天，"
                            f"超过阈值 {max_lag} 天"
                        )
        elif src == "featured":
            need = int(req.get("min_count") or 1)
            got = int(avail.get("featured", {}).get("count") or 0)
            if got < need:
                ok, reason = False, f"精选文章仅 {got} 篇，少于所需 {need} 篇"

        if ok:
            item = {k: v for k, v in a.items() if k != "requires"}
            out.append(item)
        else:
            dropped.append({"id": a.get("id", ""), "reason": reason})

    if dropped:
        logger.info("[快捷问答] 因数据不可用隐藏 %d 条: %s", len(dropped), dropped)

    return {
        "actions": out,
        "data_status": {
            "wechat_latest": avail.get("wechat", {}).get("latest", ""),
            "rss_latest": avail.get("rss", {}).get("latest", ""),
            "hotspot_latest": avail.get("hotspot", {}).get("latest", ""),
            "featured_count": avail.get("featured", {}).get("count", 0),
            # 各公众号自身的最新日期与滞后天数：用于前端在「数据截止」中精确声明，
            # 避免用一个全源总日期（如精选文章的 08-10）掩盖公众号实际停在 07-29 的事实。
            "wechat_accounts": [
                {
                    "account": name,
                    "latest": (avail.get("wechat", {}).get("account_latest") or {}).get(name, ""),
                    "lag_days": _lag_days(
                        (avail.get("wechat", {}).get("account_latest") or {}).get(name, "")
                    ),
                }
                for name in (avail.get("wechat", {}).get("accounts") or {})
            ],
        },
    }


def clear_agent_config_cache() -> None:
    """配置热更新后调用，清除缓存。"""
    _load_agent_config.cache_clear()
    # 一并失效快捷问答的数据可用性缓存与 KB 检索预检缓存，
    # 避免配置已更新但过滤/预检结果仍是旧的
    _AVAIL_CACHE["ts"] = 0.0
    _AVAIL_CACHE["data"] = None
    _PRECHECK_CACHE.clear()


# ---- 快捷问答 KB 检索预检 ----
# 目的：杜绝「官方推荐的问题自己答不上来」。knowledge_search 链路在检索结果
# 相关度不足时会拒答/降级，而快捷问答此前只做「信源是否存在」过滤
# （get_available_quick_actions），不校验问题实际能否检索出相关内容——
# 用户照着「试试这样问」提问却得到「知识库中暂未检索到」，是可用性的主要矛盾。
# 这里在下发前用真实检索（rag_service /kb/search）预检，检索不出相关度达标
# 内容的问题自动隐藏，保证推荐问题下发即可答。
_PRECHECK_CACHE: Dict[str, Any] = {}  # 问题文案 -> (ts, 达标与否)
_PRECHECK_TTL = 600  # 秒


def _kb_precheck_query_payload(text: str, requires: Dict[str, Any]) -> Dict[str, Any]:
    """按问题类型构造与真实检索链路对齐的预检请求体。

    - wechat：规则解析命中公众号名时会带 source 过滤检索，预检同口径带 source；
    - featured：精选文章在知识库中以 source_type=featured 标记；
    - kb / 其它：整句无过滤检索。
    """
    payload: Dict[str, Any] = {"query": text, "top_k": 3}
    src = (requires.get("source") or "").strip()
    if src == "wechat" and requires.get("account"):
        payload["source"] = str(requires["account"])
    elif src == "featured":
        payload["source_type"] = "featured"
    return payload


async def precheck_quick_actions_kb(
    actions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """对依赖知识库检索的快捷问答做真实检索预检；返回过滤后的 actions。

    - 范围：requires.source ∈ {kb, wechat, featured}；hotspot 类走热榜快照库，
      沿用现有可用性过滤逻辑，不在此预检。
    - 判定：rag_service /kb/search 返回的 top1.score_combined >= KB_MIN_SCORE
      （同名环境变量，默认 0.25，与答案层相关度阈值同口径）。
    - 可靠性：单请求超时 6s、整体 gather 并发；检索异常/服务不可用时该条
      放行（可用性优先），仅记录告警——避免预检故障导致推荐列表整体消失。
    - 缓存：模块级缓存 TTL 600s（key=问题文案），clear_agent_config_cache 联动失效。
    """
    import asyncio
    import time as _time

    import httpx

    kb_min_score = float(os.getenv("KB_MIN_SCORE", "0.25"))
    kb_url = os.environ.get("KB_RAG_URL", "http://127.0.0.1:8005/kb/search")

    def _is_kb_dep(a: Dict[str, Any]) -> bool:
        return ((a.get("requires") or {}).get("source") or "") in ("kb", "wechat", "featured")

    targets = [a for a in actions if _is_kb_dep(a) and str(a.get("text") or "").strip()]
    if not targets:
        return actions

    now = _time.time()
    to_check: List[Dict[str, Any]] = []
    verdict: Dict[str, bool] = {}
    for a in targets:
        text = str(a.get("text") or "").strip()
        cached = _PRECHECK_CACHE.get(text)
        if cached and now - cached[0] < _PRECHECK_TTL:
            verdict[text] = bool(cached[1])
        else:
            to_check.append(a)

    if to_check:
        async def _probe(a: Dict[str, Any]) -> tuple:
            text = str(a.get("text") or "").strip()
            payload = _kb_precheck_query_payload(text, a.get("requires") or {})
            try:
                async with httpx.AsyncClient(timeout=6.0) as client:
                    resp = await client.post(kb_url, json=payload)
                resp.raise_for_status()
                data = resp.json() or {}
                items = data.get("results") or []
                top1 = max(
                    (
                        float(it.get("score_combined") or it.get("score") or 0)
                        for it in items
                    ),
                    default=0.0,
                )
                return text, True, top1, ""
            except Exception as e:  # noqa: BLE001
                return text, False, 0.0, str(e)

        probes = await asyncio.gather(*(_probe(a) for a in to_check))
        for text, ok, top1, err in probes:
            if ok:
                passed = top1 >= kb_min_score
                _PRECHECK_CACHE[text] = (now, passed)
                verdict[text] = passed
                logger.info(
                    "[快捷问答] KB 预检 %r top1=%.4f 阈值=%.2f -> %s",
                    text[:40], top1, kb_min_score, "通过" if passed else "不达标",
                )
            else:
                # 预检异常：放行（可用性优先），仅告警
                logger.warning(
                    "[快捷问答] KB 预检异常，放行问题 %r: %s", text[:40], err
                )
                verdict[text] = True

    passed_actions: List[Dict[str, Any]] = []
    dropped: List[Dict[str, str]] = []
    for a in actions:
        text = str(a.get("text") or "").strip()
        if _is_kb_dep(a) and text in verdict and not verdict[text]:
            dropped.append({
                "id": a.get("id", ""),
                "reason": f"KB 预检未达标（top1 相关度 < {kb_min_score}）",
            })
            continue
        passed_actions.append(a)

    if dropped:
        logger.info("[快捷问答] 因 KB 预检不达标隐藏 %d 条: %s", len(dropped), dropped)

    return passed_actions
