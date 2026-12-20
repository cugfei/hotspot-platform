# coding=utf-8
"""
智能助手对话服务

核心业务逻辑层，负责：
- 多轮对话上下文管理
- 工具调用路由和结果回传
- 对话历史持久化（SQLite）
- 流式响应支持
"""

import logging
import json
import re
import os
import uuid
import asyncio
from typing import Dict, Any, List, Optional, AsyncGenerator

# 合法日期格式（YYYY-MM-DD），用于校验 LLM 下发的 date 参数，避免非法值（如 "today"）
# 污染检索、导致回退异常。
_INTENT_DATE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")

# 归纳分析意图信号词：命中这些词的问题需要对热榜/统计结果「真正调用 LLM」做归纳分析，
# 而非仅返回列表 + 建议。
_ANALYSIS_SIGNALS = (
    "分析", "总结", "归纳", "趋势", "对比", "变化", "推荐", "核心内容",
    "主要事件", "数据变化", "值得关注", "梳理", "解读", "影响", "整体",
    "演变", "走向", "说明每条", "理由",
)
# 纯列表明细诉求：命中时不触发 LLM 归纳，直接返回列表（如「按时间倒序的最新新闻」）。
_LIST_ONLY_SIGNALS = (
    "按时间倒序", "最新新闻有哪些", "最新发布", "有哪些新闻",
    "是什么新闻", "最新新闻",
)
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field, asdict

from sqlalchemy import (
    Column, Integer, String, Text, DateTime, JSON, ForeignKey,
    create_engine, Index, inspect, text
)
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.ai_config import call_llm, acall_llm
from app.core.agent_config import (
    get_agent_system_prompt,
    get_agent_welcome_message,
    get_agent_intent_classifier_prompt,
    get_agent_kb_prompt,
    get_agent_writing_guide,
)

logger = logging.getLogger(__name__)


# ========== 数据库模型 ==========

class Base(DeclarativeBase):
    pass


class ChatSession(Base):
    """对话会话表"""
    __tablename__ = "chat_sessions"

    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    title = Column(String(256), nullable=True, comment="会话标题")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    message_count = Column(Integer, default=0, comment="消息数量")
    owner = Column(String(50), nullable=True, comment="归属用户名")

    __table_args__ = (
        Index("idx_chat_sessions_updated", "updated_at"),
        Index("idx_chat_sessions_owner", "owner"),
    )


class ChatMessage(Base):
    """聊天消息表"""
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(
        String(64),
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role = Column(String(16), nullable=False, comment="角色: user/assistant/system/tool")
    content = Column(Text, nullable=True, comment="消息内容")
    tool_calls = Column(JSON, nullable=True, comment="工具调用信息")
    tool_call_id = Column(String(64), nullable=True, comment="工具调用ID")
    metadata_ = Column(JSON, nullable=True, comment="元数据")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_chat_messages_session_created", "session_id", "created_at"),
    )


# ========== 数据库管理 ==========

_db_path = None
_engine = None
_session_factory = None


def _get_database_path():
    """获取数据库路径"""
    global _db_path
    if _db_path is None:
        from hot_content_bridge.config import BridgeConfig
        cfg = BridgeConfig.load()
        _db_path = cfg.data_dir / "assistant.db"
    return _db_path


def _get_engine():
    """获取数据库引擎"""
    global _engine
    if _engine is None:
        db_path = _get_database_path()
        _engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
            echo=False,
        )
        Base.metadata.create_all(_engine)
        _migrate_chat_sessions_owner(_engine)
    return _engine


def _migrate_chat_sessions_owner(engine) -> None:
    """为存量 assistant.db 的 chat_sessions 表补充 owner 列与索引。"""
    try:
        columns = {c.get("name") for c in inspect(engine).get_columns("chat_sessions")}
        if "owner" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN owner VARCHAR(50)"))
                conn.execute(
                    text("CREATE INDEX IF NOT EXISTS idx_chat_sessions_owner ON chat_sessions (owner)")
                )
    except Exception:  # noqa: BLE001
        logger.exception("chat_sessions owner 列迁移失败")


def _get_session_factory():
    """获取 Session 工厂"""
    global _session_factory
    if _session_factory is None:
        engine = _get_engine()
        _session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    return _session_factory


# ========== 服务类 ==========

@dataclass
class DialogueContext:
    """对话上下文"""
    session_id: str
    messages: List[Dict[str, Any]] = field(default_factory=list)
    max_history: int = 20  # 最大保留消息数
    owner: Optional[str] = None


@dataclass
class ChatResponse:
    """对话响应"""
    content: str
    role: str = "assistant"
    session_id: str = ""
    message_id: int = 0
    tool_calls: Optional[List[Dict[str, Any]]] = None
    sources: Optional[List[Dict[str, Any]]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


# ============ 知识库检索增强：公众号来源过滤 + AI 分析回显原文 ============

_WECHAT_ACCOUNTS_CACHE: List[str] = []


def _get_wechat_accounts() -> List[str]:
    """懒加载并缓存公众号名称列表，用于确定性地识别检索中的公众号来源。

    多源合并：wemp 客户端 + 本地 WEMP_DB.feeds 表（互相补全，不互覆盖），
    保证来源过滤在任何单一源失败时仍可用。
    """
    global _WECHAT_ACCOUNTS_CACHE
    if _WECHAT_ACCOUNTS_CACHE:
        return _WECHAT_ACCOUNTS_CACHE
    seen: set = set()
    merged: List[str] = []

    def _add(name: str) -> None:
        n = (name or "").strip()
        if n and n not in seen:
            seen.add(n)
            merged.append(n)

    # 1) wemp 客户端（首选，数据最新）
    try:
        from app.integrations.wemp_rss_client import WempRSSClient
        feeds = WempRSSClient().get_mps(limit=300, status=1) or []
        for f in feeds:
            _add(f.get("mp_name") or f.get("name") or "")
    except Exception as e:  # noqa: BLE001
        logger.warning("获取公众号列表(wemp)失败: %s", e)

    # 2) 本地 WEMP_DB.feeds 兜底（与 wemp 合并，互不覆盖；wemp 失败时这里是主来源）
    try:
        import sqlite3
        # 使用绝对路径，避免依赖 cwd（assistant_service.py 位置固定）
        _base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        wemp_db = os.path.join(_base, "we-mp-rss", "data", "db.db")
        if os.path.exists(wemp_db):
            c = sqlite3.connect(f"file:{wemp_db}?mode=ro", uri=True, timeout=5)
            try:
                for (n,) in c.execute(
                    "SELECT mp_name FROM feeds WHERE mp_name IS NOT NULL AND mp_name <> ''"
                ):
                    _add(n)
            finally:
                c.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("获取公众号列表(db)失败: %s", e)

    _WECHAT_ACCOUNTS_CACHE = merged
    if merged:
        logger.info("公众号列表缓存: count=%d, 前5个=%s", len(merged), merged[:5])
    else:
        logger.warning("公众号列表缓存为空，_detect_wechat_account 将无法识别公众号")
    return merged


def _detect_wechat_account(query: str) -> Optional[str]:
    """若提问中包含某公众号名（子串匹配，取最长者），返回该账号名；否则 None。

    确定性匹配，不依赖 LLM，用于把检索来源限定到指定公众号，避免混入其他
    公众号与平台热榜内容。
    """
    if not query:
        return None
    best: Optional[str] = None
    for name in _get_wechat_accounts():
        if not name:
            continue
        if name in query and (best is None or len(name) > len(best)):
            best = name
    return best


_RSS_FEEDS_CACHE: List[str] = []


def _get_rss_feeds() -> List[str]:
    """懒加载并缓存 RSS 订阅源名称（app DB 的 rss_feeds 表，enabled=1）。

    用于确定性地识别 RSS 聚合意图中的具体订阅源，避免误路由到热榜。
    """
    global _RSS_FEEDS_CACHE
    if _RSS_FEEDS_CACHE:
        return _RSS_FEEDS_CACHE
    feeds: List[str] = []
    try:
        from hot_content_bridge.config import BridgeConfig
        import sqlite3
        db_path = BridgeConfig.load().data_dir / "hotspot_platform.db"
        if db_path.exists():
            c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
            for (n,) in c.execute("SELECT name FROM rss_feeds WHERE enabled=1"):
                if n and n.strip():
                    feeds.append(n.strip())
            c.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("获取 RSS 订阅源列表失败: %s", e)
    _RSS_FEEDS_CACHE = feeds
    return feeds


def _detect_rss_source(message: str) -> Optional[str]:
    """返回 RSS 聚合意图对应的源：具体订阅源名 / '__ALL__'(聚合全部) / None(非 RSS)。"""
    if not message:
        return None
    msg_l = message.lower()
    # 1) 命中具体订阅源名（如『少数派』『Hacker News』）
    for name in _get_rss_feeds():
        if name and name.lower() in msg_l:
            return name
    # 2) 明确的 RSS 聚合信号
    rss_signals = ["rss", "订阅源", "订阅号", "rss源", "订阅文章", "我的订阅"]
    if any(s in msg_l for s in rss_signals):
        return "__ALL__"
    return None


def _detect_explicit_source(message: str) -> Optional[Dict[str, Any]]:
    """最高优先级信源检测：明确指定公众号 / 精选文章 / RSS 时返回强制检索决策。

    解决"检索某公众号却偏向热榜(财联社)"问题——一旦识别出明确信源，立即强制
    knowledge_search(带 source) 或 rss_aggregate，绝不被 LLM 误判为 search_hotspots
    而混入热榜。确定性规则，优于 LLM 意图分类。
    """
    # 1) 微信公众号（来自 feeds 列表）
    acc = _detect_wechat_account(message)
    if acc:
        tk = _detect_top_k(message) or 5
        return {
            "tool": "knowledge_search",
            "arguments": {"query": message.strip(), "top_k": tk, "source": acc},
            "intent": "knowledge_search",
        }
    # 2) 精选文章（用户自选导入的单篇，KB 中 source='精选文章'）
    if "精选文章" in message:
        tk = _detect_top_k(message) or 5
        return {
            "tool": "knowledge_search",
            "arguments": {"query": message.strip(), "top_k": tk, "source_type": "featured"},
            "intent": "knowledge_search",
        }
    # 3) RSS 订阅源聚合
    rss = _detect_rss_source(message)
    if rss:
        args: Dict[str, Any] = {"limit": 30}
        if rss != "__ALL__":
            args["feed"] = rss
        return {
            "tool": "rss_aggregate",
            "arguments": args,
            "intent": "rss_aggregate",
        }
    return None


def _relabel_kb_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """AI 分析分块回显为原文标题/来源，避免检索结果展示『AI 分析』。

    分析块在入库时携带 orig_source/orig_title（原文来源），这里把展示用的
    title/source 替换为原文信息。触发条件覆盖两种形态：
    - source 仍为字面『AI 分析』（旧版本入库）
    - is_analysis=True 且 source 已被替换为裸域名（如 www.cls.cn）/ 摘要文本，
      此时同样应回显原文来源与标题，避免"参考来源"显示成内容片段。
    """
    if not item:
        return item
    is_analysis = item.get("is_analysis") or item.get("source") == "AI 分析"
    if is_analysis:
        item = dict(item)
        orig_source = item.get("orig_source") or ""
        src = item.get("source") or ""
        # 仅当 source 为空 / 字面『AI 分析』/ 裸域名时，才用原文来源回显，
        # 否则保留已有（如平台名）。
        if (not src or src == "AI 分析" or "." in src and " " not in src and not src.startswith(("http", "wechat", "rss"))):
            item["source"] = orig_source or src or "文章"
        orig_title = item.get("orig_title") or item.get("title")
        # 分析块的 title 常被存成 AI 摘要截断（"本文报道了……"），若存在更可读
        # 的原文标题 orig_title 则优先回显。
        if orig_title and orig_title != item.get("title"):
            item["title"] = orig_title
    return item


# ---- 知识库 RAG 上下文构造参数 ----
# 相关度阈值：score_combined 低于此值的分块视为噪声，不进入 prompt。
# 取值依据：v3 加法融合下，纯噪声块（vec归一化≈0.2、kw=0、90天前）约 0.15，
# 语义相关块通常在 0.5 以上，故取 0.25 作为保守分界。
KB_MIN_SCORE = float(os.getenv("KB_MIN_SCORE", "0.25"))
# 上下文字符预算（约 1 汉字≈1 token，留足空间给 system prompt 与生成）
KB_CONTEXT_CHAR_BUDGET = int(os.getenv("KB_CONTEXT_CHAR_BUDGET", "4000"))
# 参与上下文的最大分块数上限（预算优先，此为兜底）
KB_MAX_CONTEXT_ITEMS = int(os.getenv("KB_MAX_CONTEXT_ITEMS", "8"))
# 纯低分降级展示条数：检索结果全部低于 KB_MIN_SCORE 且无兜底降级标记时，
# 取相关度最高的前若干条降级展示并如实声明「相关度有限」，替代旧版直接拒答。
# 修复「试试这样问」推荐问题被官方硬拒答的体验矛盾（详见计划
# assistant-quick-action-retrieval-fix）。
KB_LOW_SCORE_FALLBACK_ITEMS = int(os.getenv("KB_LOW_SCORE_FALLBACK_ITEMS", "2"))


def _days_ago(date_str: str, today_str: str) -> Optional[int]:
    """计算 date_str 距 today_str 的天数；无法解析时返回 None。"""
    try:
        d = datetime.strptime((date_str or "").strip()[:10], "%Y-%m-%d")
        t = datetime.strptime(today_str, "%Y-%m-%d")
        return max(0, (t - d).days)
    except Exception:  # noqa: BLE001
        return None


def _dedup_kb_results(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按原文 url 去重 + 近重复文本聚类。

    1. 按 url 去重，同一原文只保留第一条（得分最高）。
    2. 无 url / 不同 url 但文本高度相似的条目做 Jaccard 聚类合并。
    """
    if not results:
        return results
    # URL 去重
    seen = set()
    url_deduped: List[Dict[str, Any]] = []
    for r in results:
        key = r.get("url") or id(r)
        if key in seen:
            continue
        seen.add(key)
        url_deduped.append(r)
    if len(url_deduped) <= 1:
        return url_deduped
    # 近重复文本聚类（Jaccard 3-gram）
    def _shingles(txt: str, n: int = 3) -> set:
        t = (txt or "").lower().strip()
        return {t[i:i + n] for i in range(len(t) - n + 1)} if t else set()
    kept: List[Dict[str, Any]] = []
    for r in url_deduped:
        s1 = _shingles(r.get("text") or r.get("content") or "")
        is_dup = False
        for kr in kept:
            s2 = _shingles(kr.get("text") or kr.get("content") or "")
            union = len(s1 | s2)
            if union == 0:
                continue
            if len(s1 & s2) / union >= 0.82:
                is_dup = True
                break
        if not is_dup:
            kept.append(r)
    return kept


# 中文数字 → 阿拉伯数字，用于解析"十条/三篇"等中文数量词
_CN_NUM = {
    "零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _cn_num_to_int(text: str) -> Optional[int]:
    """将"十条/三篇/两则"中的中文数字解析为 int。

    支持 0-99："十"→10、"十三"→13、"二十"→20、"二十三"→23。
    无法解析返回 None。
    """
    if not text:
        return None
    if text.isdigit():
        return int(text)
    tens = 0
    ones = 0
    for ch in text:
        if ch == "十":
            tens = 1 if (tens == 0 and ones == 0) else tens
            # "十X"→10+X；"X十"→X*10；"X十Y"→X*10+Y；纯"十"→10
            ones += tens * 10
            tens = 0
        elif ch in _CN_NUM:
            val = _CN_NUM[ch]
            if val == 10:  # 显式"十"
                tens = 1
            else:
                ones += val
        else:
            return None
    total = ones + tens * 10
    return total if total > 0 else None


def _detect_top_k(message: str) -> int:
    """从用户消息中解析期望的检索条数。

    - "N条/篇/个" → N（支持阿拉伯数字与中文数字：十条/三篇/两则）
    - "详细/详细一点/多给一些" → 8
    - "简单几条/概要" → 3
    - 默认 → 0 由上层取默认值或 LLM 决定

    Returns: 0 表示未检测到（让上层取默认值或 LLM 决定）
    """
    import re
    m = message.strip()
    # 显式数量：N条 / N篇 / N个 / 中文数字 + 量词
    num_match = re.search(r'(\d+|[零一二两三四五六七八九十]{1,3})\s*(条|篇|个|项|则)', m)
    if num_match:
        n = _cn_num_to_int(num_match.group(1))
        if n:
            return max(1, min(n, 50))
    # 程度词映射
    detail_signals = ["详细", "多给", "多一些", "多来", "尽量", "丰富", "详尽"]
    if any(s in m for s in detail_signals):
        return 8
    brief_signals = ["概要", "简单", "几条", "精简", "简要", "少量"]
    if any(s in m for s in brief_signals):
        return 3
    return 0  # 0 表示交给 LLM 默认值


def _parse_date_filter(message: str) -> tuple:
    """从用户消息中解析日期过滤条件。

    支持：
    - "今天/今日" → (today, today)
    - "昨天/昨日" → (yesterday, yesterday)
    - "前天" → (day_before_yesterday, day_before_yesterday)
    - "最近N天" → (today-N, today)
    - "本周" → (this_monday, today)
    - "YYYY-MM-DD" → (date, date)
    - "YYYY-MM-DD 到 YYYY-MM-DD" → (start, end)
    - 无日期信号 → (None, None)

    Returns:
        (date_start: str|None, date_end: str|None)
    """
    import re
    m = message.strip()
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")

    # 1) 今天/今日
    if re.search(r'(?:今天|今日)(?!\s*早)', m):
        return (today_str, today_str)

    # 2) 昨天/昨日
    if re.search(r'(?:昨天|昨日)', m):
        y = (today - timedelta(days=1)).strftime("%Y-%m-%d")
        return (y, y)

    # 3) 前天
    if re.search(r'前天', m):
        t = (today - timedelta(days=2)).strftime("%Y-%m-%d")
        return (t, t)

    # 4) 最近/近 N 天
    recent_match = re.search(r'(?:最近|近|过去)\s*(\d+)?\s*天', m)
    if recent_match:
        n = int(recent_match.group(1)) if recent_match.group(1) else 7
        start = (today - timedelta(days=n)).strftime("%Y-%m-%d")
        return (start, today_str)

    # 5) 本周
    if re.search(r'本周', m):
        monday = today - timedelta(days=today.weekday())
        return (monday.strftime("%Y-%m-%d"), today_str)

    # 6) 上月/本月
    if re.search(r'本月', m):
        start = today.replace(day=1).strftime("%Y-%m-%d")
        return (start, today_str)

    # 7) 上周
    if re.search(r'上周', m):
        last_monday = today - timedelta(days=today.weekday() + 7)
        last_sunday = last_monday + timedelta(days=6)
        return (last_monday.strftime("%Y-%m-%d"), last_sunday.strftime("%Y-%m-%d"))

    # 8) YYYY-MM-DD 到 YYYY-MM-DD 范围
    range_match = re.search(r'(\d{4}-\d{1,2}-\d{1,2})\s*[至到~\-]\s*(\d{4}-\d{1,2}-\d{1,2})', m)
    if range_match:
        s = range_match.group(1)
        # 归一化到 YYYY-MM-DD
        parts_s = s.split("-")
        s_norm = f"{parts_s[0]}-{int(parts_s[1]):02d}-{int(parts_s[2]):02d}" if len(parts_s) == 3 else s
        e = range_match.group(2)
        parts_e = e.split("-")
        e_norm = f"{parts_e[0]}-{int(parts_e[1]):02d}-{int(parts_e[2]):02d}" if len(parts_e) == 3 else e
        return (s_norm, e_norm)

    # 9) 精确 YYYY-MM-DD
    exact_match = re.search(r'(\d{4}-\d{1,2}-\d{1,2})', m)
    if exact_match:
        d = exact_match.group(1)
        parts = d.split("-")
        d_norm = f"{parts[0]}-{int(parts[1]):02d}-{int(parts[2]):02d}" if len(parts) == 3 else d
        return (d_norm, d_norm)

    return (None, None)


class AssistantService:
    """
    智能助手服务

    提供完整的对话功能，包括上下文管理、工具调用、历史记录等。
    """

    def __init__(self):
        """初始化服务"""
        self._contexts: Dict[str, DialogueContext] = {}
        self._system_prompt = self._load_system_prompt()

    # ========== 公开方法 ==========

    async def chat(
        self,
        message: str,
        session_id: Optional[str] = None,
        allowed_tools: Optional[List[str]] = None,
        owner: Optional[str] = None,
        allow_claim: bool = False,
    ) -> ChatResponse:
        """
        执行对话（非流式）

        Args:
            message: 用户消息
            session_id: 会话ID
            allowed_tools: 允许使用的工具列表

        Returns:
            ChatResponse 响应对象
        """
        # 获取或创建会话
        context = await self._get_or_create_context(
            session_id, owner=owner, allow_claim=allow_claim
        )

        # 保存用户消息
        user_msg = await self._save_message(
            session_id=context.session_id,
            role="user",
            content=message,
        )
        context.messages.append({
            "role": "user",
            "content": message,
            "id": user_msg.id,
        })

        # 构建对话历史
        dialogue_history = self._build_dialogue_history(context)

        # 生成回复（包含工具调用逻辑）
        response = await self._generate_response(
            message=message,
            history=dialogue_history,
            allowed_tools=allowed_tools,
            session_id=context.session_id,
        )

        # 保存助手回复
        assistant_msg = await self._save_message(
            session_id=context.session_id,
            role=response.role,
            content=response.content,
            tool_calls=response.tool_calls,
            metadata=response.metadata,
        )

        response.message_id = assistant_msg.id
        response.session_id = context.session_id

        # 更新上下文
        context.messages.append({
            "role": response.role,
            "content": response.content,
            "id": assistant_msg.id,
            "tool_calls": response.tool_calls,
        })

        # 更新会话时间
        await self._update_session(context.session_id)

        return response

    async def stream_chat(
        self,
        message: str,
        session_id: Optional[str] = None,
        allowed_tools: Optional[List[str]] = None,
        owner: Optional[str] = None,
        allow_claim: bool = False,
    ) -> AsyncGenerator[str, None]:
        """
        流式对话

        使用 SSE (Server-Sent Events) 格式返回。

        Args:
            message: 用户消息
            session_id: 会话ID
            allowed_tools: 允许使用的工具列表

        Yields:
            SSE 格式的字符串
        """
        # 获取或创建会话
        context = await self._get_or_create_context(
            session_id, owner=owner, allow_claim=allow_claim
        )

        # 保存用户消息
        user_msg = await self._save_message(
            session_id=context.session_id,
            role="user",
            content=message,
        )
        context.messages.append({
            "role": "user",
            "content": message,
            "id": user_msg.id,
        })

        # 发送开始事件
        yield self._format_sse_event("start", {
            "session_id": context.session_id,
            "timestamp": datetime.now().isoformat(),
        })

        # 构建对话历史
        dialogue_history = self._build_dialogue_history(context)

        # 在独立任务中执行完整生成。生成期间所有阻塞式 LLM 调用已通过
        # run_in_executor 移出事件循环，因此事件循环空闲、心跳可正常发出，
        # 不会被反向代理的读超时（约 60s）掐断连接。
        async def _run_generate():
            try:
                return await self._generate_response(
                    message=message,
                    history=dialogue_history,
                    allowed_tools=allowed_tools,
                    session_id=context.session_id,
                )
            except Exception as e:  # noqa: BLE001
                logger.error(f"[助手] 对话生成失败: {e}", exc_info=True)
                return None

        gen_task = asyncio.create_task(_run_generate())

        # 心跳保活：每 HEARTBEAT_INTERVAL 秒检查一次生成进度，未完成则发送
        # SSE 注释行（: ping）维持连接；间隔远小于代理 60s 读超时，消除静默。
        HEARTBEAT_INTERVAL = 10
        while True:
            done, _ = await asyncio.wait({gen_task}, timeout=HEARTBEAT_INTERVAL)
            if gen_task in done:
                break
            yield ": ping\n\n"

        response = gen_task.result()

        # 生成成功取内容；失败/异常时给出友好兜底文案，确保流以 done 正常结束
        # （而非让生成器抛出中断流，从而触发前端「处理失败」兜底提示）。
        if response is not None:
            full_content = response.content or ""
            sources = response.sources
        else:
            full_content = "抱歉，我暂时没能处理您的请求，请稍后重试。"
            sources = None

        # 分块流式输出（复用既有分块逻辑，保持前端逐字渲染体验）
        for chunk in self._split_into_chunks(full_content):
            await asyncio.sleep(0.02)
            yield self._format_sse_event("message", {
                "content": chunk,
                "delta": chunk,
            })

        # 保存完整回复（同时把知识库来源 sources 持久化，避免刷新后引用块丢失）
        assistant_msg = await self._save_message(
            session_id=context.session_id,
            role="assistant",
            content=full_content,
            metadata={"sources": sources or []},
        )

        # 更新上下文
        context.messages.append({
            "role": "assistant",
            "content": full_content,
            "id": assistant_msg.id,
        })

        # 更新会话
        await self._update_session(context.session_id)

        # 发送结束事件
        yield self._format_sse_event("done", {
            "message_id": assistant_msg.id,
            "session_id": context.session_id,
            "timestamp": datetime.now().isoformat(),
            "sources": sources,
        })

    async def get_history(
        self,
        session_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        owner: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        获取对话历史（供前端展示）。

        过滤掉 role="tool" 的工具调用结果消息——其 content 是工具返回的原始
        JSON，仅作为后续 LLM 多轮上下文使用，不应展示给用户，否则历史回看
        时会出现大段 JSON 文本（前端 Assistant.jsx 也未对 tool 消息做特殊渲染）。

        LLM 自身的对话上下文走 _build_dialogue_history（基于内存 context），
        不依赖本方法，因此过滤不会影响模型回复质量。
        """
        session_factory = _get_session_factory()
        db = session_factory()

        try:
            # 仅返回用户可见角色；role="tool" 是工具结果，不展示
            query = (
                db.query(ChatMessage)
                .filter(ChatMessage.role != "tool")
                .order_by(ChatMessage.created_at.desc())
            )

            if owner is not None:
                query = query.join(
                    ChatSession, ChatMessage.session_id == ChatSession.id
                ).filter(ChatSession.owner == owner)

            if session_id:
                query = query.filter(ChatMessage.session_id == session_id)

            total = query.count()
            items = query.offset(offset).limit(limit).all()

            return {
                "items": [self._message_to_dict(msg) for msg in reversed(items)],
                "total": total,
                "has_more": (offset + limit) < total,
            }

        finally:
            db.close()

    async def clear_history(
        self,
        session_id: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> int:
        """
        清除对话历史

        Args:
            session_id: 会话ID（不填则清除当前用户全部会话）
            owner: 归属用户（提供时仅允许操作本人会话）

        Returns:
            清除的消息数量
        """
        session_factory = _get_session_factory()
        db = session_factory()

        try:
            if owner is not None:
                if session_id:
                    session = db.query(ChatSession).filter(ChatSession.id == session_id).first()
                    if not session:
                        return 0
                    if session.owner != owner:
                        raise PermissionError("无权操作该会话")
                    count = db.query(ChatMessage).filter(
                        ChatMessage.session_id == session_id
                    ).delete(synchronize_session=False)
                    db.delete(session)
                    owned_ids = [session_id]
                else:
                    owned_ids = [
                        sid for (sid,) in db.query(ChatSession.id)
                        .filter(ChatSession.owner == owner)
                        .all()
                    ]
                    if owned_ids:
                        count = db.query(ChatMessage).filter(
                            ChatMessage.session_id.in_(owned_ids)
                        ).delete(synchronize_session=False)
                    else:
                        count = 0
                    db.query(ChatSession).filter(ChatSession.owner == owner).delete(
                        synchronize_session=False
                    )
                db.commit()
                for sid in owned_ids:
                    self._contexts.pop(sid, None)
                return count

            query = db.query(ChatMessage)

            if session_id:
                query = query.filter(ChatMessage.session_id == session_id)

            count = query.count()
            query.delete()

            # 清除对应的会话
            if session_id:
                db.query(ChatSession).filter(ChatSession.id == session_id).delete()
            else:
                db.query(ChatSession).delete()

            db.commit()

            # 清除内存中的上下文
            if session_id and session_id in self._contexts:
                del self._contexts[session_id]
            elif not session_id:
                self._contexts.clear()

            return count

        finally:
            db.close()

    async def list_sessions(
        self,
        limit: int = 20,
        offset: int = 0,
        owner: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        列出所有会话

        Args:
            limit: 数量限制
            offset: 偏移量

        Returns:
            会话列表
        """
        session_factory = _get_session_factory()
        db = session_factory()

        try:
            query = db.query(ChatSession)
            if owner is not None:
                query = query.filter(ChatSession.owner == owner)
            sessions = (
                query.order_by(ChatSession.updated_at.desc())
                .offset(offset)
                .limit(limit)
                .all()
            )
            total = query.count()

            # 对没有标题的历史会话（旧数据），回退到首条用户提问作为标题，
            # 让侧边栏显示真实问题而非「新对话」。
            def _fallback_title(sid: str) -> str:
                first = (
                    db.query(ChatMessage)
                    .filter(ChatMessage.session_id == sid, ChatMessage.role == "user")
                    .order_by(ChatMessage.created_at.asc())
                    .first()
                )
                if first and first.content:
                    _t = first.content.strip()
                    return _t[:30] + ("…" if len(_t) > 30 else "")
                return "新对话"

            return {
                "items": [
                    {
                        "id": s.id,
                        "title": s.title or _fallback_title(s.id),
                        "created_at": s.created_at.isoformat() if s.created_at else None,
                        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                        "message_count": s.message_count,
                    }
                    for s in sessions
                ],
                "total": total,
                "has_more": (offset + limit) < total,
            }

        finally:
            db.close()

    async def delete_session(self, session_id: str, owner: Optional[str] = None) -> bool:
        """
        删除指定会话

        Args:
            session_id: 会话ID

        Returns:
            是否删除成功
        """
        session_factory = _get_session_factory()
        db = session_factory()

        try:
            session = db.query(ChatSession).filter(ChatSession.id == session_id).first()

            if not session:
                return False
            if owner is not None and session.owner != owner:
                raise PermissionError("无权操作该会话")

            # 删除关联的消息
            db.query(ChatMessage).filter(ChatMessage.session_id == session_id).delete()
            db.delete(session)
            db.commit()

            # 清除内存中的上下文
            if session_id in self._contexts:
                del self._contexts[session_id]

            return True

        finally:
            db.close()

    async def delete_sessions_batch(
        self,
        session_ids: List[str],
        owner: Optional[str] = None,
    ) -> int:
        """
        批量删除会话及其历史记录。

        Args:
            session_ids: 待删除的会话ID列表

        Returns:
            成功删除的会话数量
        """
        if not session_ids:
            return 0

        session_factory = _get_session_factory()
        db = session_factory()

        try:
            deleted = 0
            for sid in session_ids:
                if not sid:
                    continue
                session = db.query(ChatSession).filter(ChatSession.id == sid).first()
                if not session:
                    continue
                if owner is not None and session.owner != owner:
                    continue
                # 删除关联消息与会话
                db.query(ChatMessage).filter(ChatMessage.session_id == sid).delete()
                db.delete(session)
                # 清除内存上下文
                if sid in self._contexts:
                    del self._contexts[sid]
                deleted += 1

            db.commit()
            return deleted

        finally:
            db.close()

    # ========== 内部方法 ==========

    async def ensure_session_access(
        self,
        session_id: Optional[str],
        owner: Optional[str],
        allow_claim: bool = False,
    ) -> None:
        """在开始流式响应前校验会话归属。

        历史无 owner 的会话不再由任意登录用户认领，仅允许超管（allow_claim=True）
        接管访问，避免普通用户凭历史 session_id 读取他人/无主会话内容。
        """
        if not session_id or owner is None:
            return
        context = self._contexts.get(session_id)
        if context is not None and owner is not None:
            if context.owner is not None and context.owner != owner:
                raise PermissionError("无权访问该会话")
            if context.owner is None:
                if not allow_claim:
                    raise PermissionError("无权访问该会话")
                context.owner = owner

        session_factory = _get_session_factory()
        db = session_factory()
        try:
            existing = db.query(ChatSession).filter(ChatSession.id == session_id).first()
            if not existing:
                return
            if existing.owner and existing.owner != owner:
                raise PermissionError("无权访问该会话")
            if not existing.owner:
                if not allow_claim:
                    raise PermissionError("无权访问该会话")
                existing.owner = owner
                db.commit()
                if context is not None:
                    context.owner = owner
        finally:
            db.close()

    async def _get_or_create_context(
        self,
        session_id: Optional[str],
        owner: Optional[str] = None,
        allow_claim: bool = False,
    ) -> DialogueContext:
        """获取或创建对话上下文（按 owner 校验归属，无主历史会话仅超管可认领）。"""
        if session_id and session_id in self._contexts:
            ctx = self._contexts[session_id]
            if owner is not None:
                if ctx.owner is not None and ctx.owner != owner:
                    raise PermissionError("无权访问该会话")
                if ctx.owner is None:
                    if not allow_claim:
                        raise PermissionError("无权访问该会话")
                    ctx.owner = owner
            return ctx

        # 创建新会话
        new_session_id = session_id or str(uuid.uuid4())

        # 确保数据库中存在该会话
        session_factory = _get_session_factory()
        db = session_factory()

        try:
            existing = db.query(ChatSession).filter(ChatSession.id == new_session_id).first()

            if existing:
                if owner is not None:
                    if existing.owner and existing.owner != owner:
                        raise PermissionError("无权访问该会话")
                    if not existing.owner:
                        if not allow_claim:
                            raise PermissionError("无权访问该会话")
                        existing.owner = owner
                        db.commit()
            else:
                new_session = ChatSession(id=new_session_id, owner=owner)
                db.add(new_session)
                db.commit()

            # 加载历史消息到上下文
            messages = (
                db.query(ChatMessage)
                .filter(ChatMessage.session_id == new_session_id)
                .order_by(ChatMessage.created_at.asc())
                .limit(self._get_max_history())
                .all()
            )

            context = DialogueContext(
                session_id=new_session_id,
                messages=[self._message_to_dict(msg) for msg in messages],
                owner=(existing.owner if existing and existing.owner else owner),
            )

            self._contexts[new_session_id] = context

            return context

        finally:
            db.close()

    def _build_dialogue_history(self, context: DialogueContext) -> List[Dict[str, Any]]:
        """构建用于模型输入的对话历史"""
        messages = []

        # 添加系统提示词
        messages.append({
            "role": "system",
            "content": self._system_prompt,
        })

        # 添加历史消息（限制数量）
        recent_messages = context.messages[-self._get_max_history():]

        for msg in recent_messages:
            msg_dict = {
                "role": msg["role"],
                "content": msg.get("content", ""),
            }

            if msg.get("tool_calls"):
                msg_dict["tool_calls"] = msg["tool_calls"]

            if msg.get("tool_call_id"):
                msg_dict["tool_call_id"] = msg["tool_call_id"]

            messages.append(msg_dict)

        return messages

    async def _generate_response(
        self,
        message: str,
        history: List[Dict[str, Any]],
        allowed_tools: Optional[List[str]],
        session_id: str,
    ) -> ChatResponse:
        """
        生成回复（可能包含工具调用）

        实现简化的工具调用逻辑：
        1. 分析用户意图
        2. 决定是否需要调用工具
        3. 如需调用，执行工具并整合结果
        4. 生成最终回复
        """
        from app.services.mcp_tools import registry

        # 分析用户意图，决定是否使用工具
        tool_decision = await self._analyze_intent(message, allowed_tools)
        # 结构化埋点：意图路由可观测（intent / method / confidence / 是否需要归纳）
        logger.info(
            "[INTENT] q=%r intent=%s method=%s confidence=%.2f analyze_vs_list=%s tools=%s",
            message[:60], tool_decision.get("intent"), tool_decision.get("method"),
            tool_decision.get("confidence", 0.0), tool_decision.get("analyze_vs_list", "none"),
            [t.get("name") for t in tool_decision.get("tool_calls", [])],
        )

        # 写稿辅助意图：交由专门的写稿方向生成器处理（自带工具调用，兼容流式）
        if tool_decision.get("intent") == "suggest_writing":
            return await self._generate_writing_direction(message, session_id)

        tool_results = []

        if tool_decision["should_call_tool"]:
            # 执行工具调用
            for tool_call in tool_decision["tool_calls"]:
                tool_name = tool_call["name"]
                arguments = tool_call["arguments"]

                logger.info(f"调用工具: {tool_name}, 参数: {arguments}")

                result = await registry.invoke_tool(
                    name=tool_name,
                    arguments=arguments,
                )

                tool_results.append({
                    "call_id": result["call_id"],
                    "tool_name": tool_name,
                    "success": result["success"],
                    "result": result["result"],
                    "error": result["error"],
                })

                # 保存工具调用结果作为消息
                await self._save_message(
                    session_id=session_id,
                    role="tool",
                    content=json.dumps(result, ensure_ascii=False),
                    tool_call_id=result["call_id"],
                )

        # 提取参考来源（用于前端展示），统一映射为前端期望的 source schema
        # （id/title/source/date/url/score/text）。
        #
        # 修复「热榜吞噬知识库来源」缺陷（原逻辑：命中热榜即完全覆盖知识库来源）：
        # 现改为【多源并列合并】——热榜、RSS、知识库命中结果各自映射后合并展示，
        # 不再互相覆盖。这样知识类问题即使同时命中热榜，也能把语义相关的知识库
        # 来源一并列出，且后续归并分析分支会一并采纳。
        # 合并顺序：知识库（语义最相关，优先置顶）→ RSS → 热榜（实时性补充置于末）。
        sources: List[Dict[str, Any]] = []

        kb_sources = []
        rss_sources = []
        hotspot_sources = []
        for tr in tool_results:
            if not tr.get("success"):
                continue
            name = tr.get("tool_name")
            if name == "knowledge_search":
                kb = tr.get("result") or {}
                kb_results = kb.get("results") or []
                if kb_results:
                    kb_sources = self._map_kb_results_to_sources(kb_results)
            elif name == "rss_aggregate":
                rss = tr.get("result") or {}
                rss_articles = rss.get("articles") or []
                if rss_articles:
                    rss_sources = self._map_rss_results_to_sources(rss_articles)
            elif name == "search_hotspots":
                sh = tr.get("result") or {}
                sh_items = sh.get("items") or []
                if sh_items:
                    sh_q = (sh.get("query") or {})
                    hotspot_sources = self._map_search_hotspots_to_sources(
                        sh_items, query_date=sh_q.get("date")
                    )

        # 合并：知识库优先（语义相关），其次 RSS，热榜作为实时补充；不互相覆盖。
        sources = list(kb_sources) + list(rss_sources) + list(hotspot_sources)

        # ==== 归纳分析分支（真正调用 LLM + 关联知识库）====
        # 当问题要求「分析 / 总结 / 趋势 / 对比」且命中热榜 / 统计结果时，
        # 由 LLM 对检索到的实时数据做综合归纳，并 best-effort 关联知识库资料；
        # 无 LLM key 或调用失败时自动降级为下方「列表 + 建议」。
        analysis_response = await self._maybe_analyze_hotspots(
            message=message,
            tool_results=tool_results,
            session_id=session_id,
            base_sources=sources,
            analyze_vs_list=tool_decision.get("analyze_vs_list", "none"),
        )
        if analysis_response is not None:
            return analysis_response

        # 生成最终回复（含 RAG + LLM 生成；返回 (内容, 模型标识)）
        content, model_tag = await self._generate_final_response(
            original_message=message,
            tool_results=tool_results,
            history=history,
            sources=sources,
        )

        return ChatResponse(
            content=content,
            session_id=session_id,
            tool_calls=tool_results if tool_results else None,
            sources=sources,
            metadata={
                "tool_calls_count": len(tool_results),
                "model": model_tag,
                "generated_at": datetime.now().isoformat(),
            },
        )

    # ========== 热榜 / 统计 归纳分析（真正调用 LLM + 关联知识库） ==========

    def _needs_analysis(self, message: str, analyze_vs_list: str = "none") -> bool:
        """判断问题是否属于「需要 LLM 归纳分析」的意图（分析/总结/趋势/对比等）。

        优先级：
        1) LLM 结构化分类的 analyze_vs_list（"analyze" 触发归纳，"list" 明确不归纳）；
        2) 信号词兜底（兼容未启用 LLM 分类或解析失败的情况）。
        """
        if analyze_vs_list == "analyze":
            return True
        if analyze_vs_list == "list":
            return False
        m = message.lower()
        # 纯列表明细诉求（如「最近1小时最新新闻按时间倒序」）不触发 LLM 归纳
        if any(s in m for s in _LIST_ONLY_SIGNALS):
            return False
        return any(s in m for s in _ANALYSIS_SIGNALS)

    async def _fetch_kb_context(self, message: str) -> Optional[Dict[str, Any]]:
        """best-effort 关联知识库：调用 knowledge_search 检索相关资料。

        返回 {"text": 格式化上下文, "sources": 前端 source 列表}；
        检索失败 / 无结果时返回 None，不影响热榜归纳主流程。
        """
        try:
            from app.services.mcp_tools import registry
        except Exception:  # noqa: BLE001
            return None
        try:
            kb_args: dict = {"query": message.strip()}
            rule_top_k = _detect_top_k(message)
            if rule_top_k:
                kb_args["top_k"] = rule_top_k
            ds, de = _parse_date_filter(message)
            if ds:
                kb_args["date_start"] = ds
            if de:
                kb_args["date_end"] = de
            res = await registry.invoke_tool("knowledge_search", kb_args)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[助手] 知识库关联检索调用失败: {e}")
            return None
        if not res.get("success"):
            return None
        kb = res.get("result") or {}
        raw_results = kb.get("results") or []
        if not raw_results:
            return None
        # 来源展示与喂给 LLM 的上下文必须同源（修复「展示来源与答案不一致」缺陷）：
        # 均使用去重后的同一份结果，避免噪声块列进参考来源却未进入作答上下文。
        deduped = _dedup_kb_results(raw_results)
        blocks = []
        for i, item in enumerate(deduped[:8], 1):
            item = _relabel_kb_item(item)
            title = item.get("title") or item.get("source") or "未知来源"
            snippet = (item.get("content") or item.get("text") or "").strip()
            block = f"【知识库资料 {i}】标题：{title}"
            if snippet:
                block += f"\n内容：{snippet[:500]}"
            blocks.append(block)
        return {
            "text": "\n\n".join(blocks),
            "sources": self._map_kb_results_to_sources(deduped),
        }

    async def _generate_hotspot_analysis(
        self,
        message: str,
        results: List[Dict[str, Any]],
        kb: Optional[Dict[str, Any]],
    ) -> Optional[str]:
        """真正调用 LLM，对热榜 / 统计数据做归纳分析；失败 / 无 key 返回 None。"""
        try:
            from app.core.ai_config import acall_llm
        except Exception:  # noqa: BLE001
            return None

        # 构造实时数据上下文（只取结构化要点，避免超长 token）
        data_blocks = []
        for r in results:
            name = r["tool_name"]
            data = r.get("result") or {}
            if name == "search_hotspots":
                items = data.get("items", []) or []
                lines = [
                    f"数据更新时间：{data.get('latest_crawl') or '未知'}",
                    f"命中条数：{data.get('total')}",
                ]
                for it in items[:20]:
                    trend = it.get("trend") or ""
                    line = (
                        f"- 排名#{it.get('rank')} 平台【{it.get('platform')}】"
                        f"{it.get('title')}（趋势：{trend}）"
                    )
                    # 附带正文摘要，避免归纳分析只能依据标题猜测内容
                    summary = (it.get("summary") or "").strip()
                    if summary:
                        line += f"\n  摘要：{summary}"
                    lines.append(line)
                data_blocks.append("【实时热榜数据】\n" + "\n".join(lines))
            elif name == "get_platform_stats":
                platforms = data.get("platforms", {}) or {}
                top_items = data.get("top_items", []) or []
                lines = [
                    f"总热点数：{data.get('total_items')}",
                    f"覆盖天数：{data.get('total_dates')}",
                    "各平台分布：" + "，".join(
                        f"{k}:{v}" for k, v in list(platforms.items())[:10]
                    ),
                    "当前 Top 热点：" + "；".join(
                        f"{t.get('rank')}.{t.get('title')}[{t.get('platform')}]"
                        for t in top_items[:5]
                    ),
                ]
                data_blocks.append("【平台统计数据】\n" + "\n".join(lines))
        if not data_blocks:
            return None
        data_text = "\n\n".join(data_blocks)

        kb_text = ""
        if kb and kb.get("text"):
            kb_text = f"\n\n【知识库补充资料】\n{kb['text']}"

        system_prompt = (
            "你是广播行业的智能新闻助手。请基于下方「实时热榜 / 统计数据」"
            "（必要时结合「知识库补充资料」），针对用户的问题做出专业、客观、"
            "结构化的归纳分析。要求：\n"
            "1. 先给出要点结论；\n"
            "2. 分点说明关键事件 / 趋势 / 数据变化 / 平台差异；\n"
            "3. 涉及具体热点时用『』标注可引用的标题；\n"
            "4. 引用知识库资料时，直接说出资料要点与对应「平台 / 媒体 / 标题」名称，"
            "严禁在正文里写诸如「（来源：知识库资料 1）」「资料 N」这类对用户无意义"
            "的编号引用——完整来源清单会由系统在回答下方统一展示，无需你在正文编号。\n"
            "5. 语言简洁、客观，适合广电采编参考。\n"
            "严禁编造热榜 / 统计中不存在的数据。"
        )
        user_prompt = (
            f"用户问题：{message}\n\n"
            f"{data_text}{kb_text}\n\n"
            "请直接输出分析内容（使用 Markdown 分点）。"
        )

        try:
            answer = await acall_llm(
                system_prompt, user_prompt, temperature=0.3, max_tokens=1500
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[助手] 热榜归纳 LLM 调用失败: {e}")
            return None
        return answer.strip() if answer else None

    async def _maybe_analyze_hotspots(
        self,
        message: str,
        tool_results: List[Dict[str, Any]],
        session_id: str,
        base_sources: Optional[List[Dict[str, Any]]] = None,
        analyze_vs_list: str = "none",
    ) -> Optional["ChatResponse"]:
        """归纳分析分支：对热榜 / 统计结果真正调用 LLM 做归纳，并关联知识库。

        仅当存在 search_hotspots / get_platform_stats 成功结果，且用户问题属于
        「分析 / 总结 / 趋势 / 对比」等归纳型意图时触发。无 LLM key 或调用失败
        时返回 None，交由 _generate_final_response 降级为列表 + 建议。
        """
        if not self._needs_analysis(message, analyze_vs_list):
            return None

        target_tools = {"search_hotspots", "get_platform_stats"}
        target_results = [
            r for r in tool_results
            if r.get("tool_name") in target_tools and r.get("success")
        ]
        if not target_results:
            return None

        # best-effort 关联知识库：即便检索失败也不影响热榜归纳
        kb = await self._fetch_kb_context(message)

        analysis = await self._generate_hotspot_analysis(message, target_results, kb)
        if not analysis:
            return None

        # 来源：热榜来源（base_sources 已在 chat() 中按"热榜优先"组装）应完整保留，
        # 知识库语义命中的来源作为补充追加到其后。
        # 注意：用户要求"列出所有参考，即使有重复也列出"，因此此处不做 URL 去重，
        # 重复来源（如热榜与知识库命中同一条）也一并展示，确保参考来源数量完整。
        kb_sources = (kb.get("sources") if kb else None) or []
        merged = list(base_sources or [])
        merged.extend(kb_sources)
        final_sources = merged
        return ChatResponse(
            content=analysis,
            session_id=session_id,
            tool_calls=tool_results if tool_results else None,
            sources=final_sources,
            metadata={
                "tool_calls_count": len(tool_results),
                "model": "rag-llm-analysis-v1",
                "generated_at": datetime.now().isoformat(),
                "kb_linked": bool(kb),
            },
        )

    # ========== 写稿辅助（suggest_writing） ==========

    async def _generate_writing_direction(
        self, message: str, session_id: str
    ) -> "ChatResponse":
        """
        写稿辅助：结合实时热榜、热门关键词与（可选）文章正文，
        产出「选题角度 / 内容框架思路 / 热点切入方式 / 参考信源」四段式结构化建议。

        流式兼容：返回 ChatResponse，由上层 stream_chat 统一分块推送，
        done 事件中的 sources 来自 search_hotspots 的返回条目（与知识库检索一致）。
        """
        from app.services.mcp_tools import registry
        logger.warning("[E7DBG] ENTER _generate_writing_direction msg=%r", message[:40])

        # 1) 抽取可选筛选条件（平台 / 领域 / 时间）与文章标识
        search_params = self._extract_search_params(message)
        search_params["limit"] = 10

        # 2) 调用工具：热榜 + 热门关键词；仅当消息含文章标识时才取文章详情
        hotspots_result = await registry.invoke_tool(
            name="search_hotspots", arguments=search_params
        )
        # 若带关键词/平台等过滤后无结果，回退到不带关键词的泛热榜，
        # 保证写稿辅助始终有真实热榜信源与参考列表（避免 LLM 凭空编造）。
        if not (
            hotspots_result
            and hotspots_result.get("success")
            and (hotspots_result.get("result") or {}).get("items")
        ):
            _fallback_params = {k: v for k, v in search_params.items() if k != "keyword"}
            _fallback_params["limit"] = 10
            hotspots_result = await registry.invoke_tool(
                name="search_hotspots", arguments=_fallback_params
            )
        keywords_result = await registry.invoke_tool(
            name="get_trending_keywords", arguments={}
        )

        article_detail: Optional[Dict[str, Any]] = None
        article_id = self._extract_writing_article_id(message)
        if article_id:
            try:
                article_detail = await registry.invoke_tool(
                    name="get_article_detail", arguments={"article_id": article_id}
                )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[写稿] 文章详情获取失败: {e}")
                article_detail = None

        # 3) 组装上下文
        hotspot_items = []
        if hotspots_result and hotspots_result.get("success"):
            hotspot_items = (hotspots_result.get("result") or {}).get("items") or []
        keyword_items = []
        if keywords_result and keywords_result.get("success"):
            keyword_items = (keywords_result.get("result") or {}).get("keywords") or []

        context_blocks = []
        if hotspot_items:
            lines = ["# 相关热榜条目（平台 / 标题）:"]
            for i, it in enumerate(hotspot_items[:10], 1):
                lines.append(f"{i}. [{it.get('platform', '')}] {it.get('title', '')}")
            context_blocks.append("\n".join(lines))
        if keyword_items:
            top = "、".join(k.get("word", "") for k in keyword_items[:15] if k.get("word"))
            if top:
                context_blocks.append(f"# 当前热门关键词: {top}")
        if article_detail and article_detail.get("success"):
            ad = article_detail.get("result") or {}
            body = (ad.get("content") or "")[:2000]
            if body:
                context_blocks.append(
                    f"# 参考文章《{ad.get('title', '')}》正文节选:\n{body}"
                )
        context_text = "\n\n".join(context_blocks)

        # 4) 调用 LLM 产出前三部分（参考信源由系统依据热榜自动补充）
        system_prompt = get_agent_writing_guide()
        user_prompt = (
            f"【用户选题需求】\n{message}\n\n"
            + (f"【检索到的热点 / 资料】\n{context_text}\n\n" if context_text else "")
            + "请基于以上信息，严格使用 Markdown 二级标题，依次输出以下三个部分，"
              "每部分至少 2-3 条要点；参考信源部分由系统自动补充，你无需输出：\n"
              "## 选题角度\n## 内容框架思路\n## 热点切入方式"
        )

        used_fallback = False
        llm_text = await acall_llm(system_prompt, user_prompt, temperature=0.5, max_tokens=1500)
        logger.warning("[E7DBG] raw llm_text=%r", (llm_text or "")[:90])
        # 归一化：确保「选题角度 / 内容框架思路 / 热点切入方式」三段标题齐全且顺序正确。
        # LLM（temp=0.5）偶尔漏掉首段标题，这里仅补标题占位、不改动正文，也不补 prompt 语义。
        # 仅对非空结果归一化，空结果交下面 fallback 处理，避免把空串变成只有标题的串。
        if llm_text:
            llm_text = self._normalize_writing_sections(llm_text)
        logger.warning("[E7DBG] after-normalize=%r has_header=%s", (llm_text or "")[:90], "## 选题角度" in (llm_text or ""))
        if not llm_text:
            llm_text = self._build_writing_fallback(message, hotspot_items)
            used_fallback = True

        # 5) 组装固定四段结构（参考信源来自 search_hotspots 的返回条目）
        sources = self._build_writing_sources(hotspot_items)
        content = (
            f"{llm_text.strip()}\n\n## 参考信源\n"
            f"{self._format_writing_sources(sources)}"
        )
        logger.warning("[E7DBG] FINAL content=%r", content[:90])

        return ChatResponse(
            content=content,
            session_id=session_id,
            tool_calls=None,
            sources=sources,
            metadata={
                "intent": "suggest_writing",
                "model": "writing-fallback-v1" if used_fallback else "writing-llm-v1",
                "generated_at": datetime.now().isoformat(),
            },
        )

    def _extract_writing_article_id(self, message: str) -> Optional[str]:
        """从消息中抽取文章标识：URL 或数字 ID（明确标题片段无法被工具直接检索，故忽略）。"""
        import re

        url_match = re.search(r'https?://[^\s]+', message)
        if url_match:
            return url_match.group(0)

        id_match = re.search(r'(?:文章|ID|id)\s*[:：]?\s*(\d{4,})', message)
        if id_match:
            return id_match.group(1)

        num_match = re.search(r'(?<![\d.])\d{6,}(?![\d.])', message)
        if num_match:
            return num_match.group(1)

        return None

    @staticmethod
    def _build_writing_sources(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """将热榜条目整理为参考信源列表（与前端 sources 渲染兼容）。"""
        sources: List[Dict[str, Any]] = []
        for it in items[:10]:
            title = it.get("title") or it.get("id") or "未知标题"
            platform = it.get("platform") or ""
            url = it.get("url") or ""
            sources.append({
                "title": title,
                "source": platform,
                "platform": platform,
                "url": url,
            })
        return sources

    @staticmethod
    def _format_writing_sources(sources: List[Dict[str, Any]]) -> str:
        """将参考信源格式化为 Markdown 列表。"""
        if not sources:
            return "（暂无可用热榜来源，建议结合平台实时热榜补充取材）"
        lines = []
        for i, s in enumerate(sources, 1):
            meta = [m for m in (s.get("source"), s.get("url")) if m]
            line = f"{i}. {s.get('title', '')}"
            if meta:
                line += f"（{' · '.join(meta)}）"
            lines.append(line)
        return "\n".join(lines)

    @staticmethod
    def _normalize_writing_sections(text: str) -> str:
        """确保写稿方向三段标题齐全且顺序正确：选题角度 → 内容框架思路 → 热点切入方式。

        仅补全缺失的标题占位（内容已在 llm_text 中），不改动正文、不动 prompt 语义。
        """
        result = text or ""
        # 1) 选题角度（首段）：缺失时一律补到开头，确保文本始终以首段标题起始
        #    （不能只插在「内容框架思路」之前，否则首段正文会排在标题前，开头仍无标题）
        if "## 选题角度" not in result:
            result = "## 选题角度\n\n" + result
        # 2) 内容框架思路：缺失时，若已有「热点切入方式」则插其前，否则补到结尾
        if "## 内容框架思路" not in result:
            if "## 热点切入方式" in result:
                result = result.replace("## 热点切入方式", "## 内容框架思路\n\n## 热点切入方式", 1)
            else:
                result = result + "\n\n## 内容框架思路"
        # 3) 热点切入方式：缺失时补到结尾
        if "## 热点切入方式" not in result:
            result = result + "\n\n## 热点切入方式"
        return result

    def _build_writing_fallback(
        self, message: str, items: List[Dict[str, Any]]
    ) -> str:
        """无 LLM key 时的降级结构化建议。"""
        parts = ["## 选题角度", "（未接入 LLM，以下为基于热榜的初步建议）"]
        if items:
            for it in items[:3]:
                parts.append(
                    f"- 围绕「{it.get('title', '')}」（{it.get('platform', '')}）"
                    "展开报道，突出时效性与公共价值。"
                )
        else:
            parts.append("- 暂无可用热榜数据，建议补充关键词或平台后重试。")
        parts.append(
            "\n## 内容框架思路\n"
            "- 导语：一句话点明事件与看点；\n"
            "- 核心事实：以 5W1H 梳理关键信息；\n"
            "- 背景延伸：相关政策 / 历史脉络；\n"
            "- 观点与影响：专家与市民视角；\n"
            "- 结尾：给出后续关注点。"
        )
        parts.append(
            "\n## 热点切入方式\n"
            "- 以最新进展为切入口，配合短视频 / 图文快讯先发；\n"
            "- 用数据或对比增强说服力；\n"
            "- 关联本地 / 民生视角提升贴近性。"
        )
        return "\n".join(parts)

    async def _generate_stream_response(
        self,
        message: str,
        history: List[Dict[str, Any]],
        allowed_tools: Optional[List[str]],
        session_id: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> AsyncGenerator[str, None]:
        """
        生成流式回复

        简化实现：先完成所有处理，然后分块输出。
        extra: 用于把知识库来源 (sources) 回传给调用方（如 stream_chat 的 done 事件）。
        """
        # 先获取完整响应
        response = await self._generate_response(
            message=message,
            history=history,
            allowed_tools=allowed_tools,
            session_id=session_id,
        )

        # 将知识库来源透传给上层，用于 done 事件
        if extra is not None:
            extra["sources"] = response.sources

        # 模拟流式输出：按句子或段落分块
        content = response.content
        chunks = self._split_into_chunks(content)

        for chunk in chunks:
            # 模拟网络延迟
            await asyncio.sleep(0.02)
            yield chunk

    async def _analyze_intent(
        self,
        message: str,
        allowed_tools: Optional[List[str]],
    ) -> Dict[str, Any]:
        """
        分析用户意图，决定是否需要调用工具

        使用规则匹配的方式判断是否应该调用工具。
        后面的规则（更具体的）优先级更高。

        Args:
            message: 用户消息
            allowed_tools: 允许的工具列表

        Returns:
            {
                "should_call_tool": bool,
                "tool_calls": [...],
                "confidence": float,
            }
        """
        import re
        message_lower = message.lower().strip()

        # ==== 0) 纯问候 / 闲聊：直接不调用工具（避免无谓的 LLM 调用）====
        if self._is_greeting(message):
            return {
                "should_call_tool": False,
                "tool_calls": [],
                "confidence": 0.0,
            }

        # ==== 1) 最高优先级：明确信源（公众号 / 精选文章 / RSS）强制精确检索 ====
        # 指定信源的提问必须严格限定到该信源，避免被下方「写稿辅助」规则或 LLM
        # 误判为 search_hotspots 而混入热榜（如财联社）。确定性规则，最优先。
        # 例：『微信公众号「21世纪英文报」最近有哪些关于国际财经的深度报道』——
        #     含「报道」写稿词，但显式指定了公众号，必须按该公众号精确检索。
        explicit_source = _detect_explicit_source(message)
        if explicit_source and (allowed_tools is None
                                or explicit_source["tool"] in allowed_tools):
            return {
                "should_call_tool": True,
                "tool_calls": [{
                    "name": explicit_source["tool"],
                    "arguments": explicit_source["arguments"],
                }],
                "confidence": 0.98,
                "intent": explicit_source["intent"],
                "method": "rule-source",
            }

        # ==== 2) 写稿辅助（广播行业写作辅助 Agent 一等公民）====
        # 当用户含写稿关键词（报道/选题/写稿/脚本...）时走 suggest_writing。
        # 必须放在「显式信源」之后——用户明确指定公众号/精选文章/RSS 时，
        # 即便问「报道」，也应按指定信源精确检索，而非通用写稿（否则会拉热榜素材）。
        writing_keywords = [
            "写稿", "报道", "选题", "写作方向", "怎么写", "稿子",
            "新闻稿", "采访提纲", "短视频脚本", "内容框架", "切入方式", "报道角度",
        ]
        if any(kw in message_lower for kw in writing_keywords):
            if not allowed_tools or "suggest_writing" in allowed_tools:
                return {
                    "should_call_tool": False,
                    "tool_calls": [],
                    "confidence": 0.88,
                    "intent": "suggest_writing",
                    "method": "rule",
                }

        # ==== 2.5) 最热新闻 → 知识库热度排序检索（放在 LLM 分类之前，确保确定性）====
        # 用户明确要「按热度排序的新闻列表」（最热/最热门/热度最高/最火 N 条），
        # 走 knowledge_search(source_type=hotspot, sort_by=heat) 按综合热度分返回，
        # 而非 search_hotspots（按最近快照的 rank）。必须早于下方 LLM 意图分类，
        # 否则会被 LLM 误判为 search_hotspots。写稿类（含"写稿/报道"等）已在上优先级拦截。
        hot_news_keywords = ["最热", "最热门", "热度最高", "热度排行", "最火的", "最火", "热度数"]
        if any(kw in message_lower for kw in hot_news_keywords):
            if not allowed_tools or "search_hotspots" in allowed_tools:
                # 关键修复：此前走 knowledge_search(sort_by=heat)，但知识库 hotspot
                # 分块实际未入库（heat + source_type=hotspot 永远 count=0），且即便不限
                # source_type，general 分块 heat_score 恒为 0，排序退化为语义相关度，
                # 永远拿不到"今日最热十条"。正确做法：直读 trendRadar 按天分库的最新
                # news db —— search_hotspots 底层用 calculate_news_weight 算综合热度分
                # 并按降序返回，确定性强、零嵌入依赖、永远对应当天数据。
                args = self._extract_search_params(message)
                args["query"] = message.strip()
                if not args.get("limit"):
                    args["limit"] = _detect_top_k(message) or 10
                if not args.get("date"):
                    args["date"] = datetime.now().strftime("%Y-%m-%d")
                return {
                    "should_call_tool": True,
                    "tool_calls": [{
                        "name": "search_hotspots",
                        "arguments": args,
                    }],
                    "confidence": 0.95,
                    "intent": "hot_news",
                    "method": "rule-hot-news",
                }

        # ==== 2.6) 实时抓取意图（live_fetch）：用户要「最新/刚刚/实时/现在/刚发生」的内容 ====
        # 放在 LLM 分类之前确保确定性；与"最热"区分：本规则强调"实时新鲜"而非"热度排序"。
        live_keywords = ["最新", "刚刚", "实时", "现在", "刚发生", "目前正在", "当下"]
        has_url = bool(re.search(r"https?://", message))
        if (any(kw in message_lower for kw in live_keywords) or has_url) \
                and (not allowed_tools or "live_fetch" in allowed_tools):
            # 含明确平台/热榜词时仍优先走热榜检索（实时热榜更接近用户诉求），
            # 仅当未命中热榜强信号或带了 URL 时才走 live_fetch。
            _explicit_hotspot = (
                any(p in message_lower for p in (
                    "财联社", "澎湃", "百度", "微博", "知乎", "抖音", "热搜", "热榜", "头条", "榜单"))
            )
            if has_url or not _explicit_hotspot:
                args = {"limit": _detect_top_k(message) or 20}
                if has_url:
                    m = re.search(r"https?://\S+", message)
                    if m:
                        args["url"] = m.group(0)
                return {
                    "should_call_tool": True,
                    "tool_calls": [{"name": "live_fetch", "arguments": args}],
                    "confidence": 0.9,
                    "intent": "live_fetch",
                    "method": "rule-live",
                }

        # ==== 2.7) 领域知识检索（放在 LLM 分类之前，避免"科技热点"类被误判为热榜）====
        # 用户问「最近有什么科技/半导体/AI/新能源/股市/经济…热点（或动态/进展/新闻）」时，
        # 本质是对领域内容的语义检索诉求，应当走 knowledge_search 命中 MaxKB 知识库，
        # 而非 search_hotspots（后者返回的是平台实时热榜快照，与领域深度内容不匹配）。
        # 此前 LLM 分类常把"科技热点"误判为 search_hotspots，导致答非所问。
        domain_keywords = [
            "科技", "半导体", "芯片", "AI", "人工智能", "大模型", "新能源", "电动车",
            "电池", "光伏", "储能", "医药", "生物", "医疗", "基因", "股市", "A股", "港股",
            "美股", "财经", "经济", "金融", "消费", "零售", "汽车", "机器人", "低空经济",
            "商业", "公司", "企业", "产业", "政策", "军工", "卫星", "航天", "互联网",
        ]
        trend_q_words = ["热点", "动态", "进展", "新闻", "消息", "资讯", "有什么", "有哪些", "最近", "近期", "近期"]
        if any(d in message_lower for d in domain_keywords) and any(
            w in message_lower for w in trend_q_words
        ):
            if not allowed_tools or "knowledge_search" in allowed_tools:
                args = {"query": message.strip()}
                rule_top_k = _detect_top_k(message)
                if rule_top_k:
                    args["top_k"] = rule_top_k
                ds, de = _parse_date_filter(message)
                if ds:
                    args["date_start"] = ds
                if de:
                    args["date_end"] = de
                acc = _detect_wechat_account(message)
                if acc:
                    args["source"] = acc
                return {
                    "should_call_tool": True,
                    "tool_calls": [{"name": "knowledge_search", "arguments": args}],
                    "confidence": 0.9,
                    "intent": "knowledge_search",
                    "method": "rule-domain",
                }

        # ==== 2) 优先用「AI 智能配置」中的 LLM 做意图分类（识别率高，能理解各种问法）====
        if allowed_tools is None or any(
            t in (allowed_tools or [])
            for t in ("knowledge_search", "search_hotspots", "suggest_writing")
        ):
            llm_intent = await self._classify_intent_with_llm(message)
            avl = (llm_intent or {}).get("analyze_vs_list", "none")
            if llm_intent:
                tool = llm_intent.get("tool")
                if tool == "suggest_writing" and (allowed_tools is None or tool in allowed_tools):
                    # 写稿辅助意图：不调用工具，交由 _generate_writing_direction 处理
                    return {
                        "should_call_tool": False,
                        "tool_calls": [],
                        "confidence": 0.92,
                        "intent": "suggest_writing",
                        "method": "llm",
                    }
                # 显式规则优先：当 LLM 把问题判为 search_hotspots 时，
                # 若命中更具体的「关键词统计 / 平台统计」意图，则覆盖为对应工具。
                # （避免意图分类器把"热门关键词 / 各平台统计对比"也误判成热榜搜索，
                # 导致返回整页热榜而非关键词/统计结果。）
                if (tool == "search_hotspots"
                        or tool in ("get_trending_keywords", "get_platform_stats")) \
                        and (allowed_tools is None or "search_hotspots" in allowed_tools):
                    overridden = self._override_specific_intent(message, allowed_tools)
                    if overridden:
                        return overridden

                allowed_tool_set = set(allowed_tools or [])
                if tool in (
                    "knowledge_search", "search_hotspots",
                    "get_trending_keywords", "get_platform_stats",
                ) and (allowed_tools is None or tool in allowed_tool_set):
                    if tool == "knowledge_search":
                        # 知识库语义检索对完整自然语言问句最稳：直接用用户原始消息作为 query，
                        # 不依赖 LLM 抽取的 query（不稳定，时而全句时而截断片段），消除非确定性。
                        args = {"query": message.strip()}
                        # 动态 top_k：LLM 意图中若含 top_k 参数则优先，否则规则兜底
                        llm_params = llm_intent.get("params") or {}
                        llm_top_k = llm_params.get("top_k")
                        if llm_top_k and isinstance(llm_top_k, (int, float)):
                            args["top_k"] = max(1, min(int(llm_top_k), 20))
                        else:
                            rule_top_k = _detect_top_k(message)
                            if rule_top_k:
                                args["top_k"] = rule_top_k
                        # 日期过滤
                        ds, de = _parse_date_filter(message)
                        if ds:
                            args["date_start"] = ds
                        if de:
                            args["date_end"] = de
                        # 确定性识别公众号名，注入 source 过滤，避免混入其他公众号/热榜
                        acc = _detect_wechat_account(message)
                        if acc:
                            args["source"] = acc
                        # 领域/话题聚焦：从问句中抽取领域/话题关键词并并入 query，
                        # 让语义检索自然收窄到相关领域，避免答非所问。
                        # （ai_tag_ids 为内部数值标签，无法从自然语言能力稳定映射，
                        # 故采用「关键词并入 query」这一确定性强、无错杀风险的方式。）
                        topic_terms = self._extract_topic_terms(message)
                        if topic_terms:
                            args["query"] = (args.get("query") or message.strip()) + " " + " ".join(topic_terms)
                    elif tool == "get_trending_keywords":
                        args = self._extract_keywords_params(message)
                        args["query"] = message.strip()
                    elif tool == "get_platform_stats":
                        args = self._extract_stats_params(message)
                    else:  # search_hotspots
                        args = {"query": (llm_intent.get("query") or message).strip()}
                        # 本地兜底提取参数，确保 platform / limit / date 准确
                        args.update(self._extract_search_params(message))
                        params = llm_intent.get("params") or {}
                        for k in ("platform", "limit", "date", "platforms"):
                            v = params.get(k)
                            if not v:
                                continue
                            # 校验并规范化 LLM 下发的参数，避免非法值（如 "today"）或
                            # 列表类型污染检索逻辑，造成空结果或异常。
                            if k == "date" and not _INTENT_DATE_RE.match(str(v)):
                                continue
                            if k in ("platform", "platforms") and isinstance(v, list):
                                v = v[0] if v else None
                            if v:
                                args[k] = v
                    return {
                        "should_call_tool": True,
                        "tool_calls": [{"name": tool, "arguments": args}],
                        "confidence": 0.92,
                        "method": "llm",
                        "analyze_vs_list": avl,
                    }

        # ==== 第一优先级：关键词分析（最具体，最先检查）====
        # 注意：仅用强信号词，避免"趋势/话题"等宽泛词把普通热榜提问误判为关键词统计。
        keyword_analysis_keywords = [
            "关键词", "热门词", "热词", "关键词分析", "热点词",
            "热门话题", "话题分析", "热点话题",
        ]
        if any(kw in message_lower for kw in keyword_analysis_keywords):
            if not allowed_tools or "get_trending_keywords" in allowed_tools:
                params = self._extract_keywords_params(message)
                return {
                    "should_call_tool": True,
                    "tool_calls": [{"name": "get_trending_keywords", "arguments": params}],
                    "confidence": 0.9,
                }

        # ==== 第二优先级：平台统计（排除明确的热榜列表信号）====
        platform_stats_keywords = [
            "统计", "各平台", "平台统计", "数据对比", "概览", "汇总", "总体",
        ]
        hotlist_signals = ["热榜", "热搜", "头条", "榜单", "热点排行", "热点榜单"]
        if (any(kw in message_lower for kw in platform_stats_keywords)
                and not any(k in message_lower for k in hotlist_signals)):
            if not allowed_tools or "get_platform_stats" in allowed_tools:
                params = self._extract_stats_params(message)
                return {
                    "should_call_tool": True,
                    "tool_calls": [{"name": "get_platform_stats", "arguments": params}],
                    "confidence": 0.8,
                }

        # ==== 第三优先级：搜索热榜（仅当明确指向热榜/平台/日期时）====
        # 平台名称（中英文）
        platform_keywords = [
            "财联社", "cls", "澎湃新闻", "澎湃", "thepaper",
            "凤凰网", "凤凰", "ifeng", "华尔街见闻", "华尔街", "wallstreetcn",
            "百度热搜", "百度", "baidu", "微博热搜", "微博", "weibo",
            "知乎热搜", "知乎", "zhihu", "抖音热搜", "抖音", "douyin",
            "bilibili", "b站", "B站", "今日头条", "头条", "贴吧",
        ]

        # 数字+条/篇的格式（如 "10 条"、"5 条"、"3 篇"）
        has_number_format = bool(re.search(r'\d+\s*(条|个|项|篇)', message))

        # 明确的"热榜/平台/日期"信号才走 search_hotspots，
        # 避免把事实类 / 知识类提问误判为热榜搜索（例如"最新进展"）。

        has_q_mark = "？" in message or "?" in message
        explicit_hotspot = (
            any(p in message_lower for p in platform_keywords)
            or any(kw in message_lower for kw in ["热搜", "热榜", "热点", "头条", "榜单"])
            or has_number_format
            or bool(re.search(r'今天|昨天|前天|本周|\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2}', message_lower))
        )
        if explicit_hotspot and (not allowed_tools or "search_hotspots" in allowed_tools):
            params = self._extract_search_params(message)
            return {
                "should_call_tool": True,
                "tool_calls": [{"name": "search_hotspots", "arguments": params}],
                "confidence": 0.85 if has_number_format else 0.75,
            }

        # ==== 兜底（默认）：知识库语义检索 ====
        # 项目数据（新闻 / 文章 / 分析）已导入知识库；事实类 / 知识类提问默认走 RAG 检索。
        # 仅当是极短的纯问候（无问号）时才跳过检索。
        if len(message.strip()) < 4 and not has_q_mark:
            return {
                "should_call_tool": False,
                "tool_calls": [],
                "confidence": 0.0,
            }

        if not allowed_tools or "knowledge_search" in allowed_tools:
            arguments = {"query": message.strip()}
            # 动态 top_k
            rule_top_k = _detect_top_k(message)
            if rule_top_k:
                arguments["top_k"] = rule_top_k
            # 日期过滤
            ds, de = _parse_date_filter(message)
            if ds:
                arguments["date_start"] = ds
            if de:
                arguments["date_end"] = de
            # 确定性识别公众号名，注入 source 过滤，避免混入其他公众号/热榜
            acc = _detect_wechat_account(message)
            if acc:
                arguments["source"] = acc
            # 兜底分支用信号词推断 analyze_vs_list（与 _needs_analysis 的兜底逻辑一致）
            _ml = message.lower()
            if any(s in _ml for s in _LIST_ONLY_SIGNALS):
                _avl = "list"
            elif any(s in _ml for s in _ANALYSIS_SIGNALS):
                _avl = "analyze"
            else:
                _avl = "none"
            return {
                "should_call_tool": True,
                "tool_calls": [{
                    "name": "knowledge_search",
                    "arguments": arguments,
                }],
                "confidence": 0.7 if has_q_mark else 0.5,
                "analyze_vs_list": _avl,
            }

        return {
            "should_call_tool": False,
            "tool_calls": [],
            "confidence": 0.0,
        }

    def _override_specific_intent(
        self,
        message: str,
        allowed_tools: Optional[List[str]],
    ) -> Optional[Dict[str, Any]]:
        """当 LLM 把问题判为 search_hotspots 时，若命中更明确的子意图则覆盖。

        解决"热门关键词""各平台统计对比"被误判成热榜搜索、返回整页热榜而非
        关键词/统计结果的问题。规则比 LLM 更确定，仅对强信号生效。
        """
        msg_lower = message.lower()

        # 1) 关键词 / 热门话题统计
        keyword_signals = [
            "关键词", "热门词", "热词", "关键词分析", "热点词",
            "热门话题", "话题分析", "热点话题",
        ]
        if any(k in msg_lower for k in keyword_signals):
            if allowed_tools is None or "get_trending_keywords" in allowed_tools:
                return {
                    "should_call_tool": True,
                    "tool_calls": [{
                        "name": "get_trending_keywords",
                        "arguments": self._extract_keywords_params(message),
                    }],
                    "confidence": 0.9,
                    "intent": "get_trending_keywords",
                    "method": "rule-override",
                }

        # 2) 平台统计 / 跨平台对比（排除明确的热榜列表信号，避免"各平台热榜"被误判）
        stats_signals = [
            "统计", "各平台", "平台统计", "数据对比", "概览", "汇总", "总体",
        ]
        hotlist_signals = ["热榜", "热搜", "头条", "榜单", "热点排行", "热点榜单"]
        if any(k in msg_lower for k in stats_signals) and not any(
            k in msg_lower for k in hotlist_signals
        ):
            if allowed_tools is None or "get_platform_stats" in allowed_tools:
                return {
                    "should_call_tool": True,
                    "tool_calls": [{
                        "name": "get_platform_stats",
                        "arguments": self._extract_stats_params(message),
                    }],
                    "confidence": 0.9,
                    "intent": "get_platform_stats",
                    "method": "rule-override",
                }

        return None

    # ========== 意图分类辅助 ==========

    _GREETINGS = (
        "你好", "您好", "hi", "hello", "在吗", "在么", "嗨", "哈喽",
        "早上好", "下午好", "晚上好", "辛苦了", "谢谢", "感谢",
    )

    def _is_greeting(self, message: str) -> bool:
        """判断是否为纯问候 / 闲聊（避免对"你好"之类也去检索知识库）。"""
        m = message.strip().lower()
        if len(m) > 24:
            return False
        if m in ("?", "？", "。", "好的", "ok", "okay"):
            return True
        return any(g in m for g in self._GREETINGS)

    async def _classify_intent_with_llm(self, message: str) -> Optional[Dict[str, Any]]:
        """
        用项目 LLM 做意图分类，返回 {tool, query, params} 或 None。

        相比纯规则，LLM 能理解各种自然问法，大幅提升"提问识别不了"的问题。
        """
        try:
            from app.core.ai_config import acall_llm
        except Exception:  # noqa: BLE001
            return None

        # 意图分类器提示词来自配置（广电采编场景，工具集含 suggest_writing）
        system_prompt = get_agent_intent_classifier_prompt()
        user_prompt = f"用户问题：{message}"

        text = await acall_llm(system_prompt, user_prompt, temperature=0, max_tokens=300, json_mode=True)
        if not text:
            return None
        return self._parse_llm_intent(text)

    def _parse_llm_intent(self, text: str) -> Optional[Dict[str, Any]]:
        """从 LLM 返回文本中解析出意图 JSON（兼容 ```json 包裹 / 多余字符）。"""
        import re as _re
        t = text.strip()
        m = _re.search(r"\{.*\}", t, _re.S)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
        except Exception:
            return None
        tool = obj.get("tool")
        if tool not in (
            "knowledge_search", "search_hotspots", "suggest_writing",
            "get_trending_keywords", "get_platform_stats", "rss_aggregate", "null",
        ):
            return None
        return {
            "tool": tool,
            "query": obj.get("query") or "",
            "params": obj.get("params") or {},
            "analyze_vs_list": obj.get("analyze_vs_list") or "none",
        }

    def _extract_search_params(self, message: str) -> Dict[str, Any]:
        """提取搜索参数 - 智能识别日期、平台、关键词、数量"""
        import re
        from datetime import timedelta

        params = {}

        # 平台名称映射表（中文名 -> 可能的platform_id 或显示名）
        # 注意：这里存储中文名，后端工具处理器会做更精确的匹配
        platform_keywords = [
            # (关键词正则, 平台名)
            ("财联社", "财联社"),
            ("cls", "财联社"),
            ("澎湃新闻|澎湃", "澎湃新闻"),
            ("thepaper", "澎湃新闻"),
            ("凤凰网|凤凰", "凤凰网"),
            ("ifeng", "凤凰网"),
            ("华尔街见闻|华尔街", "华尔街见闻"),
            ("wallstreetcn", "华尔街见闻"),
            ("百度热搜|百度", "百度热搜"),
            ("baidu", "百度热搜"),
            ("微博热搜|微博", "微博"),
            ("weibo", "微博"),
            ("知乎热搜|知乎", "知乎"),
            ("zhihu", "知乎"),
            ("抖音热搜|抖音", "抖音"),
            ("douyin", "抖音"),
            ("bilibili|b站|B站", "bilibili 热搜"),
            ("今日头条|头条", "今日头条"),
            ("贴吧热搜|贴吧", "贴吧"),
        ]

        msg_lower = message.lower()
        msg_original = message

        # 1. 提取日期 - 全部转为实际日期字符串（YYYY-MM-DD）
        date_value = None
        date_kw = None
        # YYYY-MM-DD 格式
        date_match = re.search(r'(\d{4}-\d{1,2}-\d{1,2})', message)
        if date_match:
            date_value = date_match.group(1)
            date_kw = date_match.group(1)
        # 中文日期词 - 全部转为实际日期
        else:
            for date_phrase in ["今天", "今日", "昨天", "昨日", "前天", "最近", "最新"]:
                if date_phrase in message:
                    if date_phrase in ["今天", "今日", "最近", "最新"]:
                        date_value = datetime.now().strftime("%Y-%m-%d")
                    elif date_phrase in ["昨天", "昨日"]:
                        date_value = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
                    elif date_phrase == "前天":
                        date_value = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
                    date_kw = date_phrase
                    break

        if date_value:
            params["date"] = date_value

        # 2. 提取数量（支持阿拉伯数字与中文数字，如"十条/十/10条"）
        _CN_NUM = {
            "十": 10, "十一": 11, "十二": 12, "十三": 13, "十四": 14, "十五": 15,
            "十六": 16, "十七": 17, "十八": 18, "十九": 19, "二十": 20, "三十": 30,
            "几": 5, "数十": 50,
        }
        num_match = re.search(r'(\d+)\s*(条|个|项|篇)', message)
        if num_match:
            params["limit"] = int(num_match.group(1))
        else:
            _cn_num_match = re.search(r'([一二两三四五六七八九十百]+)\s*(条|个|项|篇)', message)
            if _cn_num_match:
                _cn_word = _cn_num_match.group(1)
                _cn_val = 0
                for _k, _v in sorted(_CN_NUM.items(), key=lambda x: len(x[0]), reverse=True):
                    if _k in _cn_word:
                        _cn_val = _v
                        break
                if not _cn_val and _cn_word == "一":
                    _cn_val = 1
                if _cn_val:
                    params["limit"] = _cn_val

        # 3. 提取平台（优先匹配长关键词）
        platform_found = None
        for pattern, platform_name in sorted(platform_keywords, key=lambda x: len(x[0]), reverse=True):
            if re.search(pattern, msg_lower, re.IGNORECASE):
                platform_found = platform_name
                break

        if platform_found:
            params["platform"] = platform_found

        # 4. 提取关键词（排除已识别参数后剩余的内容）
        # 先移除已识别的部分（含阿拉伯/中文数字数量词，避免"十条"被误当关键词）
        has_count = num_match is not None or params.get("limit") is not None
        remaining = message
        if date_kw:
            remaining = re.sub(re.escape(date_kw), '', remaining)
        if has_count:
            remaining = re.sub(r'(?:\d+|[一二两三四五六七八九十百]+)\s*(?:条|个|项|篇)', '', remaining)
            # 兜底：仅出现单个数字词（如"十条"拆解后残留"十"）也一并移除
            remaining = re.sub(r'[一二两三四五六七八九十百]{1,2}条', '', remaining)
        if platform_found:
            # 移除平台相关关键词
            for pattern, _ in platform_keywords:
                remaining = re.sub(pattern, '', remaining, flags=re.IGNORECASE)

        # 过滤查询修饰词
        stop_phrases = [
            "最热的", "最新的", "热门的", "当前的", "现在的",
            "最热", "最新", "热榜", "热搜", "热点", "热门",
            "新闻", "搜索", "帮我", "给我", "看看", "查查", "找找",
            "有什么", "有哪些", "什么", "哪些", "当前", "现在",
            "话题", "文章", "内容", "详情", "数据", "统计",
            "的", "是", "有", "为", "为什么",
        ]
        stop_phrases_sorted = sorted(stop_phrases, key=len, reverse=True)
        pattern = "|".join(re.escape(p) for p in stop_phrases_sorted)
        remaining = re.sub(pattern, '', remaining)
        remaining = re.sub(r'[，。！？、；：""''（）\[\]【】]', '', remaining)
        remaining = remaining.strip()

        # 仅当剩余片段是一个"聚焦的主题词"时才作为关键词检索；
        # 若剩余片段仍包含指令/疑问类词语（如"请按热度排序""分析主要趋势"），
        # 说明它是自然语言问句的残片，不应当作关键词——否则 search_hotspots 的标题
        # 子串过滤会清空全部结果，导致"未找到符合条件的热榜数据"。
        # 例：用户问"今天最热的10条新闻是什么？请按热度排序…"会残留"请按热度排序"，
        # 必须丢弃，直接返回当日热榜由 LLM 完成归纳。
        _KEYWORD_NOISE = (
            "请", "按", "排序", "说明", "分析", "总结", "推荐", "查看", "了解",
            "如何", "怎么", "为什么", "哪些", "什么", "？", "?", "简要", "核心",
            "对比", "趋势", "变化", "方向", "关注", "值得", "最新", "新闻", "热点",
            "热榜", "热搜", "报道", "梳理", "背景", "解读", "影响", "区别", "展示",
            "表格", "列表", "给我", "帮我", "搜索",
        )
        has_noise = any(n in remaining for n in _KEYWORD_NOISE)
        if remaining and 0 < len(remaining) <= 8 and not has_noise:
            params["keyword"] = remaining

        return params

    def _extract_topic_terms(self, message: str) -> List[str]:
        """抽取「领域/话题」聚焦词，用于并入 knowledge_search 的 query 以收窄语义检索。

        覆盖常见问法：
        - 「科技/财经/AI/体育/娱乐 方面/领域/相关 的新闻」
        - 「关于 XX 的话题/报道」
        - 「XX（领域词） 的最新进展」
        返回聚焦词列表（去重、去停用词），供上层拼入 query。
        """
        import re as _re
        msg = message
        # 1) 领域引导词后提取领域名。第二条正则要求后接具体名词（新闻/报道/资讯/进展…），
        #    避免把「这方面」「哪方面」里的「这/哪」误吞为领域词污染检索。
        lead_patterns = [
            _re.compile(r"(?:关于|有关|涉及)\s*([\u4e00-\u9fa5A-Za-z0-9]{1,10})\s*(?:的|方面|领域|话题|报道|新闻|内容|文章)"),
            _re.compile(r"([\u4e00-\u9fa5A-Za-z0-9]{1,10})\s*(?:方面|领域|相关|方向|板块|行业)\s*(?:的|新闻|报道|内容|文章|资讯|进展)"),
        ]
        # 停用词黑名单：与「这/哪/某/什么」等代词搭配时不应作为领域词
        _STOP = {"这", "那", "哪", "某", "一", "什么", "如何", "怎么", "为什么", "哪些"}
        terms: List[str] = []
        for pat in lead_patterns:
            for m in pat.findall(msg):
                t = (m or "").strip()
                if not t or len(t) > 10 or t in _STOP:
                    continue
                terms.append(t)
        # 2) 常见领域同义词归一
        alias = {
            "人工智能": "AI", "ai": "AI", "科技": "科技", "数码": "科技",
            "财经": "财经", "金融": "财经", "经济": "财经", "股市": "财经",
            "体育": "体育", "娱乐": "娱乐", "影视": "娱乐", "明星": "娱乐",
            "国际": "国际", "军事": "军事", "时政": "时政", "政治": "时政",
            "教育": "教育", "医疗": "医疗", "健康": "医疗", "汽车": "汽车",
            "游戏": "游戏", "房产": "房产", "旅游": "旅游",
        }
        norm = [alias.get(t.lower(), t) for t in terms]
        # 去重保序
        seen = set()
        out = []
        for t in norm:
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out

    def _extract_article_params(self, message: str) -> Dict[str, Any]:
        """提取文章参数"""
        import re

        # 尝试提取文章ID（假设是数字或特定格式）
        id_match = re.search(r'(?:文章|ID|id)\s*[:：]?\s*([a-zA-Z0-9_-]+)', message)
        if id_match:
            return {"article_id": id_match.group(1)}

        # 如果没有明确ID，尝试从URL或其他格式提取
        url_match = re.search(r'https?://[^\s]+', message)
        if url_match:
            return {"article_id": url_match.group(0)}

        return {"article_id": ""}  # 需要用户提供具体ID

    def _extract_keywords_params(self, message: str) -> Dict[str, Any]:
        """提取关键词查询参数"""
        import re

        params = {}

        # 提取日期
        date_match = re.search(r'(\d{4}-\d{2}-\d{2})', message)
        if date_match:
            params["date"] = date_match.group(1)

        # 提取数量
        num_match = re.search(r'(\d+)\s*(条|个|项)', message)
        if num_match:
            params["limit"] = int(num_match.group(1))

        return params

    def _extract_stats_params(self, message: str) -> Dict[str, Any]:
        """提取统计参数"""
        import re

        params = {}

        # 提取日期范围
        date_range_match = re.search(r'(\d{4}-\d{2}-\d{2})\s*[~至到,-]+\s*(\d{4}-\d{2}-\d{2})', message)
        if date_range_match:
            params["date_range"] = f"{date_range_match.group(1)},{date_range_match.group(2)}"

        return params

    async def _generate_final_response(
        self,
        original_message: str,
        tool_results: List[Dict[str, Any]],
        history: List[Dict[str, Any]],
        sources: Optional[List[Dict[str, Any]]] = None,
    ) -> tuple:
        """
        根据工具调用结果生成最终回复。

        - 含知识库(knowledge_search)检索结果时，走 RAG：用检索片段构造上下文，
          调用项目已有的 OpenAI 兼容 LLM 生成基于知识的回答；无 LLM key 时
          降级为检索片段摘要 + 来源列表。
        - 其他工具走原有模板格式化。
        - 无工具调用，生成通用回复。

        Returns:
            (回复内容, 模型标识)
        """
        # ==== RSS 聚合归纳分支 ====
        # 对聚合到的 RSS 文章做 LLM 归纳（热点提取 / 总结 / 问答），无 key 时降级为列表。
        rss_result = next(
            (r for r in tool_results
             if r.get("tool_name") == "rss_aggregate" and r.get("success")
             and (r.get("result") or {}).get("articles")),
            None,
        )
        if rss_result is not None:
            answer = await self._generate_rss_response(original_message, rss_result["result"])
            return answer, "rss-llm-v1"

        # ==== 知识库 RAG 生成分支 ====
        kb_result = next(
            (r for r in tool_results
             if r.get("tool_name") == "knowledge_search"
             and r.get("success")
             and (r.get("result") or {}).get("results")),
            None,
        )
        if kb_result is not None:
            kb_payload = kb_result["result"] or {}
            # 方案B：MaxKB 已直接生成完整答案（maxkb_answer），优先复用，不再二次调 LLM，
            # 避免与 MaxKB 答案不一致 / 重复消耗 token。来源仍由 results 映射展示。
            if kb_payload.get("maxkb_answer"):
                logger.info("[KB] 复用 MaxKB 智能体直接生成的答案，跳过本地 LLM 生成")
                return kb_payload["maxkb_answer"], "maxkb-chat-v1"

            # 收集其它工具（热榜/统计/RSS）的成功结果为补充背景，避免知识库命中时
            # 丢弃实时热榜等信息（修复「热榜被吞噬」的另一侧：RAG 分支孤立 KB 结果）。
            extra_ctx = self._build_extra_context_for_rag(tool_results, kb_result)
            answer = await self._generate_rag_response(
                original_message, kb_payload, extra_context=extra_ctx
            )
            # 区分"LLM 生成"与"无 key 时的检索片段降级"
            model_tag = "rag-snippet-v1" if answer.startswith("以下是从知识库中检索到的") else "rag-llm-v1"
            return answer, model_tag

        # ==== 知识库空结果友好降级（Bug1）：绝不把原始工具 JSON 泄露给用户 ====
        # knowledge_search 调用成功但 results 为空（count:0）时，直接返回友好文案，
        # 不进入下方格式化分支（否则会把 {"results":[],...} 原始 JSON 推给用户）。
        kb_empty = next(
            (r for r in tool_results
             if r.get("tool_name") == "knowledge_search"
             and r.get("success")
             and not (r.get("result") or {}).get("results")),
            None,
        )
        if kb_empty is not None:
            other_success = [
                r for r in tool_results
                if r.get("tool_name") != "knowledge_search" and r.get("success")
            ]
            if not other_success:
                return (
                    "知识库中暂未检索到与您问题直接相关的内容。"
                    "您可以换个表述，或让我帮您检索当前热榜与趋势。",
                    "kb-empty-v1",
                )
            # 存在其它有效工具结果时，忽略空的知识库结果，继续格式化其它结果

        if not tool_results:
            # 无工具调用，生成通用回复
            return self._generate_general_response(original_message), "builtin-rules-v1"

        # 有工具调用结果，格式化输出
        response_parts = []

        for result in tool_results:
            if result["success"]:
                formatted = self._format_tool_result(result)
                response_parts.append(formatted)
            else:
                response_parts.append(f"⚠️ **工具调用失败**: {result['error']}")

        # 组合回复
        main_response = "\n\n".join(response_parts)

        # 添加总结和建议
        summary = self._generate_summary(original_message, tool_results)

        if summary:
            return f"{main_response}\n\n---\n\n{summary}", "builtin-rules-v1"

        return main_response, "builtin-rules-v1"

    # ========== 知识库 RAG 生成 ==========

    @staticmethod
    def _build_extra_context_for_rag(
        tool_results: List[Dict[str, Any]], kb_result: Dict[str, Any]
    ) -> str:
        """收集非知识库工具的成功结果，转成简文本作为 RAG 补充背景。

        仅纳入 search_hotspots / get_platform_stats / rss_aggregate 等实时数据，
        且排除 knowledge_search 本身（已在主上下文）。无可用补充时返回空串。
        """
        parts: List[str] = []
        for tr in tool_results:
            if not tr.get("success") or tr.get("tool_name") == "knowledge_search":
                continue
            name = tr.get("tool_name")
            data = tr.get("result") or {}
            if name == "search_hotspots":
                items = data.get("items") or []
                if items:
                    lines = [f"热榜（{data.get('latest_crawl') or '未知时间'}）："]
                    for it in items[:10]:
                        lines.append(f"- {it.get('platform')} #{it.get('rank')} {it.get('title')}")
                    parts.append("\n".join(lines))
            elif name == "get_platform_stats":
                total = data.get("total_items")
                if total is not None:
                    parts.append(f"平台统计：总热点 {total} 条，覆盖 {data.get('total_dates')} 天")
            elif name == "rss_aggregate":
                arts = data.get("articles") or []
                if arts:
                    lines = ["RSS 订阅最新文章："]
                    for a in arts[:10]:
                        lines.append(f"- {a.get('title')}（{a.get('source') or ''}）")
                    parts.append("\n".join(lines))
        return "\n\n".join(parts)

    async def _generate_rag_response(
        self, question: str, kb_data: Dict[str, Any], extra_context: str = ""
    ) -> str:
        """
        基于知识库检索结果 + LLM 生成回答。

        优先调用项目已有的 OpenAI 兼容 LLM（OPENROUTER/ZHIPU/OPENAI key），
        失败时降级为检索片段摘要 + 来源列表。

        extra_context: 其它工具（热榜/统计/RSS）的结构化结果文本，作为补充背景，
        与知识库资料一同提供给模型，避免「命中知识库就丢弃热榜实时信息」。
        """
        results = kb_data.get("results", [])
        if not results:
            return (
                "未在知识库中找到与您问题相关的内容。"
                "可以换个问法，或告诉我您想了解的具体主题。"
            )

        # 构造上下文：先按原文去重，再将 AI 分析块回显为原文来源
        results = _dedup_kb_results(results)

        # 1) 相关度阈值过滤：丢弃明显不相关的噪声块，避免污染生成。
        #    旧版无条件取前 5 条，即使 score_combined 仅 0.05 的噪声也会进 prompt。
        degraded = bool(kb_data.get("degraded"))
        kept = [
            it for it in results
            if float(it.get("score_combined") or it.get("score") or 0) >= KB_MIN_SCORE
        ]

        # 1a) 全部低于阈值：不再硬拒答（修复「试试这样问推荐问题自己答不上来」
        #     的矛盾）。降级策略按来源分两路，均如实声明而非静默作答：
        #     - 兜底降级（heat/日期/来源回退，degraded=True）：结果本就附带
        #       degrade_reason 声明，直接展示——这正是检索层降级设计的原意图，
        #       旧版却让结果在此处被阈值二次过滤后再拒答，兜底形同虚设；
        #     - 纯低分（无降级标记）：取相关度最高的前 N 条降级展示，
        #       并以「相关度有限」声明约束模型与开头声明，杜绝强行编答案。
        low_score_fallback = False
        if not kept and results:
            if degraded:
                logger.info(
                    "[助手] KB 兜底降级结果 %d 条未达相关度阈值 %.2f，按降级声明直接展示",
                    len(results), KB_MIN_SCORE,
                )
                kept = results
            else:
                kept = sorted(
                    results,
                    key=lambda it: float(it.get("score_combined") or it.get("score") or 0),
                    reverse=True,
                )[: max(1, KB_LOW_SCORE_FALLBACK_ITEMS)]
                low_score_fallback = True
                logger.info(
                    "[助手] KB 检索结果全部低于相关度阈值 %.2f（共 %d 条），"
                    "降级展示 top%d 并声明相关度有限",
                    KB_MIN_SCORE, len(results), len(kept),
                )

        # 2) 降级与时效声明：检索链路发生降级（时间回退/来源替换/热度兜底）
        #    或数据明显滞后时，必须在答案开头如实告知，不得静默用替代数据作答。
        notices: List[str] = []
        if kb_data.get("degraded") and kb_data.get("degrade_reason"):
            notices.append(f"⚠️ {kb_data['degrade_reason']}")
        if kb_data.get("data_stale") and kb_data.get("data_stale_notice"):
            notices.append(f"📅 {kb_data['data_stale_notice']}")
        if low_score_fallback:
            # 纯低分降级：开头声明 + 通过下方「数据情况说明」一并约束模型，
            # 使其明确告知用户资料相关度有限，而非装作直接命中。
            notices.append(
                f"ℹ️ 未检索到与您问题直接相关的资料，以下为相关度有限"
                f"（相似度均低于 {KB_MIN_SCORE:.2f}）的内容，仅供参考"
            )
        notice_text = ("\n".join(notices) + "\n\n---\n\n") if notices else ""

        # 3) token 预算控制：按字符预算动态截断，替代固定 5 条。
        #    避免 5 个长分块撑爆上下文，或 5 个短块导致信息不足。
        today = datetime.now().strftime("%Y-%m-%d")
        context_blocks = []
        used_chars = 0
        used_items = []
        for item in kept[:KB_MAX_CONTEXT_ITEMS]:
            item = _relabel_kb_item(item)
            title = item.get("title") or item.get("source") or "未知来源"
            src = item.get("source") or ""
            date = (item.get("date") or "").strip()
            snippet = (item.get("content") or item.get("text") or "").strip()
            if used_chars + len(snippet) > KB_CONTEXT_CHAR_BUDGET and context_blocks:
                break
            # 超预算的单块做截断而非丢弃
            if len(snippet) > KB_CONTEXT_CHAR_BUDGET:
                snippet = snippet[:KB_CONTEXT_CHAR_BUDGET] + "…"

            i = len(context_blocks) + 1
            block = f"【资料 {i}】标题：{title}"
            if src:
                block += f"；来源：{src}"
            if date:
                # 3) 标注资料新旧，让模型能判断「最近」的含义
                age = _days_ago(date, today)
                if age is None:
                    block += f"；时间：{date}"
                elif age <= 1:
                    block += f"；时间：{date}（今天/昨天）"
                elif age <= 30:
                    block += f"；时间：{date}（{age}天前）"
                else:
                    block += f"；时间：{date}（{age}天前，较旧）"
            if snippet:
                block += f"\n内容：{snippet}"
            context_blocks.append(block)
            used_chars += len(snippet)
            used_items.append(item)
        context = "\n\n".join(context_blocks)

        # 把降级/时效事实一并交给模型，避免正文出现与外层声明矛盾的表述
        if notices:
            context = (
                "【数据情况说明（回答时必须遵守，不得与之矛盾）】\n"
                + "\n".join(f"- {n.lstrip('⚠️📅ℹ️ ')}" for n in notices)
                + "\n\n" + context
            )

        # 补充背景：其它工具（热榜/统计/RSS）的结构化结果，与知识库资料并列提供，
        # 使模型在「知识库命中」时仍能参考实时热榜等信息，避免信息被孤立丢弃。
        if extra_context:
            context = (
                context
                + "\n\n【补充背景（来自实时热榜/统计，仅作参考，不得与知识库资料冲突）】\n"
                + extra_context
            )

        answer = await self._call_kb_llm(question, context)
        if answer:
            return notice_text + answer

        # 降级：直接展示检索片段 + 来源
        lines = [notice_text + "以下是从知识库中检索到的相关内容：\n"]
        for i, item in enumerate(used_items, 1):
            item = _relabel_kb_item(item)
            title = item.get("title") or item.get("source") or "未知来源"
            src = item.get("source") or ""
            date = item.get("date") or ""
            url = item.get("url") or ""
            snippet = (item.get("content") or item.get("text") or "").strip()
            head = f"{i}. **{title}**"
            if src:
                head += f"（{src}）"
            if date:
                head += f" · {date}"
            lines.append(head)
            if snippet:
                lines.append(f"   > {snippet[:200]}")
            if url:
                lines.append(f"   链接：{url}")
            lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _map_kb_results_to_sources(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """将知识库检索结果映射为前端期望的 source schema（与 done 事件渲染一致）。

        参考来源 id 统一规则（修复「来源点击跳不了站内详情页」）：
        - 前端跳转一律依赖 source.id。由于知识库入库时 url 已统一为可解析形态
          （wechat-<aid> / rss-<aid> / 平台 url_norm），这里把 id 直接取 url 字段
          （而非 Qdrant 内部 point UUID，那对前端路由无意义）。
        - 前端 useOpenArticle 已支持 wechat-/rss- 前缀与裸 news id 三种路由，
          因此这些来源点击即可跳 /articles/:id 站内详情页。
        - url 为空（如部分平台文章 url_norm 缺失）时 id 置空，前端不渲染链接，
          避免「参考来源点不开」的断链体验。
        """
        sources: List[Dict[str, Any]] = []
        for item in results:
            item = _relabel_kb_item(item)
            # id 用可解析的 url（wechat-/rss-/平台），而非 Qdrant 内部 UUID
            rid = item.get("url") or item.get("id") or ""
            sources.append({
                "id": rid,
                "title": item.get("title") or item.get("source") or "未知来源",
                "source": item.get("source") or "",
                "date": item.get("date") or "",
                "url": item.get("url") or "",
                "score": item.get("score"),
                "text": (item.get("content") or item.get("text") or "").strip(),
            })
        return sources

    @staticmethod
    def _map_rss_results_to_sources(articles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """将 RSS 聚合文章映射为前端期望的 source schema（与知识库一致）。

        不去重：用户要求"列出所有参考，即使有重复也列出"，因此同一 url 的多条
        （摘要 + 正文分块）也一并保留，确保参考来源数量完整。
        """
        sources: List[Dict[str, Any]] = []
        for idx, a in enumerate(articles):
            url = a.get("url") or ""
            # id 统一用可解析的 url（rss-<aid> 等站内形态），保证点击跳 /articles/:id
            sources.append({
                "id": url or a.get("id") or a.get("title") or str(idx),
                "title": a.get("title") or "未命名",
                "source": a.get("source") or a.get("feed") or "RSS",
                "date": a.get("publish_time") or "",
                "url": url,
                "text": (a.get("summary") or "").strip(),
            })
        return sources

    @staticmethod
    def _map_search_hotspots_to_sources(
        items: List[Dict[str, Any]],
        query_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """将 search_hotspots 返回的热榜 items 映射为前端 source schema。

        用途：用户问"X 最热/最新 N 条"类问题时，若 KB 命中数少（甚至为 0），
        使用按热度排序的热榜条目作为"参考来源"兜底，确保前端"参考来源"区
        至少展示 N 条与用户问题强相关的实时数据。

        date 字段处理：
        - 优先用 query_date（用户检索的日期/当日），保证展示为"2026-08-11"。
        - 否则从 fetched_at 提取完整日期部分。
        - 若 fetched_at 只有 HH-MM（无日期）则回落 query_date，不显示时分避免误导。
        """
        sources: List[Dict[str, Any]] = []
        for idx, it in enumerate(items):
            fa = (it.get("fetched_at") or "").strip()
            date_str = ""
            # 完整日期部分（YYYY-MM-DD）
            if fa and len(fa) >= 10 and fa[4:5] in ("-", "/") and fa[:4].isdigit():
                date_str = fa.split("T", 1)[0].split(" ", 1)[0][:10]
            # 没有完整日期则用查询日期（避免"06-48"这种时分误导）
            if not date_str and query_date:
                date_str = query_date[:10]
            # heat_rank：按热度高低给出的全局序号（1=最热），让前端明确展示排序，
            # 避免用户看到"排名 #1"这种各平台内部的局部排名而产生"未排序"的困惑。
            heat_rank = idx + 1
            sources.append({
                # id 统一用可解析的 url（wechat-/rss-/平台）；纯外链热榜条目无站内
                # news id 时回退为空，前端按「不可点」处理，避免跳到空白详情页。
                "id": it.get("url") or it.get("id") or "",
                "title": it.get("title") or "未命名",
                "source": (it.get("platform") or "").strip() or "热榜",
                "date": date_str,
                "url": it.get("url") or "",
                "score": it.get("rank"),
                "heat_rank": heat_rank,
                "heat_score": it.get("heat_score"),
                "text": "",
            })
        return sources

    async def _generate_rss_response(self, question: str, rss_data: Dict[str, Any]) -> str:
        """基于聚合到的 RSS 文章 + LLM 做归纳（热点提取 / 总结 / 问答）。

        优先调用项目 LLM；失败时降级为文章列表 + 来源展示。
        """
        articles = rss_data.get("articles", []) or []
        feed = rss_data.get("feed")
        if not articles:
            scope = f"订阅源『{feed}』" if feed else "RSS 订阅源"
            return f"暂未从{scope}聚合到文章内容，可能该源近期没有更新。"

        # 构造上下文（最多 8 篇）
        context_blocks = []
        for i, a in enumerate(articles[:8], 1):
            title = a.get("title") or "未命名"
            src = a.get("source") or a.get("feed") or ""
            date = a.get("publish_time") or ""
            snippet = (a.get("summary") or "").strip()
            block = f"【文章 {i}】标题：{title}"
            if src:
                block += f"；来源：{src}"
            if date:
                block += f"；时间：{date}"
            if snippet:
                block += f"\n摘要：{snippet}"
            context_blocks.append(block)
        context = "\n\n".join(context_blocks)

        answer = await self._call_kb_llm(question, context)
        if answer:
            scope = f"（来源：{feed}）" if feed else "（来源：全部 RSS 订阅源）"
            return answer + f"\n\n{scope}"

        # 降级：直接展示文章列表 + 来源
        scope = f"订阅源『{feed}』" if feed else "全部 RSS 订阅源"
        lines = [f"📡 已从{scope}聚合到 {len(articles)} 篇文章：\n"]
        for i, a in enumerate(articles[:15], 1):
            title = a.get("title") or "未命名"
            src = a.get("source") or a.get("feed") or ""
            date = a.get("publish_time") or ""
            url = a.get("url") or ""
            head = f"{i}. **{title}**"
            if src:
                head += f"（{src}）"
            if date:
                head += f" · {date}"
            lines.append(head)
            if url:
                lines.append(f"   链接：{url}")
            lines.append("")
        return "\n".join(lines)

    def _format_rss_result(self, data: Dict[str, Any]) -> str:
        """格式化 RSS 聚合结果（兜底，主流程已通过 _generate_rss_response 归纳）。"""
        articles = data.get("articles", []) or []
        feed = data.get("feed")
        scope = f"订阅源『{feed}』" if feed else "全部 RSS 订阅源"
        if not articles:
            return f"📡 暂未从{scope}聚合到文章内容。"
        lines = [f"📡 已从{scope}聚合到 {len(articles)} 篇文章：\n"]
        for i, a in enumerate(articles[:15], 1):
            title = a.get("title") or "未命名"
            src = a.get("source") or a.get("feed") or ""
            date = a.get("publish_time") or ""
            url = a.get("url") or ""
            head = f"{i}. **{title}**"
            if src:
                head += f"（{src}）"
            if date:
                head += f" · {date}"
            lines.append(head)
            if url:
                lines.append(f"   链接：{url}")
            lines.append("")
        return "\n".join(lines)

    async def _call_kb_llm(self, question: str, context: str) -> Optional[str]:
        """
        基于知识库上下文调用项目 LLM 生成回答。

        优先使用「AI 智能配置」(config.yaml 的 ai 模块) 中配置的 key / base / model；
        成功返回回答字符串，失败 / 无 key 返回 None（调用方降级处理）。
        """
        try:
            from app.core.ai_config import acall_llm
        except Exception:  # noqa: BLE001
            return None

        # 知识库问答提示词来自配置（广电客观新闻语境）
        system_prompt = get_agent_kb_prompt()

        # 注入当前日期与时效性约束：
        # 知识库以新闻为主，模型若不知道"今天"是哪天，就无法判断用户所说的
        # "最近"指什么，容易把数月前的旧闻当作最新进展陈述。
        today = datetime.now().strftime("%Y-%m-%d")
        system_prompt = (
            f"{system_prompt}\n\n"
            f"【时效性要求】\n"
            f"- 今天的日期是 {today}。\n"
            f"- 每条资料都标注了发布时间与距今天数，请据此判断其时效性。\n"
            f"- 若引用超过 30 天的资料，必须在句中明确标注该资料的发布日期，"
            f"不得将其表述为「最新」「近期」。\n"
            f"- 若用户询问「今天/最近」的情况，而资料中最新的一条已明显滞后，"
            f"请先说明知识库数据的实际截止日期，再基于现有资料作答。\n\n"
            f"【回答边界】\n"
            f"- 只依据提供的资料作答，不得补充资料中没有的事实、数字或人名。\n"
            f"- 若资料不足以回答问题，请直接说明「现有资料不足以回答该问题」，"
            f"并指出缺少哪方面信息，不要编造或用不相关内容凑答案。\n"
            f"- 严禁在正文里写诸如「（来源：知识库资料 1）」「资料 N」这类对用户"
            f"无意义的编号引用。引用资料时直接说出其「标题 / 媒体 / 平台」名称；"
            f"完整来源清单会由系统在回答下方统一展示，无需你在正文编号。"
        )

        user_prompt = (
            f"【知识库内容】\n{context}\n\n"
            f"【用户问题】\n{question}\n\n"
            f"（今天是 {today}）请基于上述知识库内容回答："
        )

        try:
            return await acall_llm(system_prompt, user_prompt, temperature=0.3, max_tokens=1024)
        except Exception as e:  # noqa: BLE001
            logger.error(f"[助手] 知识库 RAG LLM 调用失败: {e}")
            return None

    def _format_tool_result(self, result: Dict[str, Any]) -> str:
        """格式化单个工具的结果"""
        tool_name = result["tool_name"]
        data = result["result"]

        formatters = {
            "search_hotspots": self._format_search_result,
            "get_article_detail": self._format_article_result,
            "get_trending_keywords": self._format_keywords_result,
            "get_platform_stats": self._format_stats_result,
            "rss_aggregate": self._format_rss_result,
        }

        formatter = formatters.get(tool_name, self._format_generic_result)
        return formatter(data)

    def _format_search_result(self, data: Dict[str, Any]) -> str:
        """格式化搜索结果"""
        items = data.get("items", [])
        total = data.get("total", 0)
        query = data.get("query", {})
        latest_crawl = data.get("latest_crawl")

        if not items:
            # 严格当天口径：指定日期无数据（底层已标注 empty），如实提示当日暂无热榜，
            # 不复述其他日期，避免用户误以为「今日」有内容。
            if data.get("empty"):
                q_date = query.get("date") or "当日"
                return (
                    f"📭 **{q_date} 暂无热榜数据**\n\n"
                    "今日尚未抓取到热榜快照。您可以稍后再试，或问我「最新热榜」"
                    "（不限定日期）来查看最近一次抓取的结果。"
                )
            return f"🔍 未找到符合条件的熱榜数据。\n\n查询条件: {query}"

        lines = [f"🔍 **找到 {total} 条熱榜数据**"]
        if latest_crawl:
            lines.append(f"📅 数据更新时间: {latest_crawl}")
        # 如果发生了日期回退，提示用户
        if query.get("date_fallback") and query.get("date"):
            resolved_date = query.get("resolved_date") or "最新"
            lines.append(f"⚠️ 未找到 {query['date']} 的数据，已显示 {resolved_date} 的最新数据")
        lines.append("")

        show_count = min(15, total)
        for i, item in enumerate(items[:show_count], 1):
            trend_icon = {
                "up": "📈",
                "down": "📉",
                "same": "➡️",
                "new": "🆕",
            }.get(item.get("trend"), "")

            # 标题作为可点击的链接（跳转到文章详情页）
            title = item.get("title", "无标题")
            url = item.get("url") or ""
            platform = item.get("platform") or ""
            rank = item.get("rank")

            # 标题中替换方括号，避免 Markdown 链接格式出错
            safe_title = title.replace("[", "【").replace("]", "】")
            if url:
                # 对 URL 进行编码，确保能正确路由（与前端 Hotspots.jsx 的 encodeURIComponent 一致）
                from urllib.parse import quote
                encoded_url = quote(url, safe='')
                article_link = f"/articles/{encoded_url}"
                line = f"{i}. {trend_icon} [{safe_title}]({article_link})"
            else:
                line = f"{i}. {trend_icon} **{safe_title}**"

            if platform:
                line += f" · {platform}"
            if rank:
                line += f" · 排名 #{rank}"
            # 热度分：用户明确要求「按热度排序」时，展示排序依据才可自证顺序正确
            heat = item.get("heat_score")
            if heat is not None:
                try:
                    line += f" · 热度 {float(heat):.0f}"
                except (TypeError, ValueError):
                    pass
            # 同一事件的其它上榜平台，体现「多平台同时在榜」这一热度信号
            also_on = item.get("also_on") or []
            if also_on:
                line += f" · 另在 {'/'.join(also_on[:3])} 在榜"
            lines.append(line)

            # 正文摘要：满足「简要说明每条的核心内容」这类要求。
            # 无正文时如实留空，不编造内容。
            summary = (item.get("summary") or "").strip()
            if summary:
                lines.append(f"   > {summary}")

        if total > show_count:
            lines.append(f"\n... 还有 {total - show_count} 条结果")

        return "\n".join(lines)

    def _format_article_result(self, data: Dict[str, Any]) -> str:
        """格式化文章详情"""
        lines = [f"📄 **{data.get('title', '未知标题')}**\n"]

        if data.get("author"):
            lines.append(f"**作者**: {data['author']}")

        if data.get("source"):
            lines.append(f"**来源**: {data['source']}")

        if data.get("publish_time"):
            lines.append(f"**发布时间**: {data['publish_time']}")

        lines.append("\n---\n")

        content = data.get("content", "")
        if content:
            # 截断过长内容
            if len(content) > 2000:
                content = content[:2000] + "\n\n...(内容过长，已截断)"
            lines.append(content)
        else:
            lines.append("*暂无内容*")

        if data.get("url"):
            lines.append(f"\n\n🔗 [查看原文]({data['url']})")

        return "\n".join(lines)

    def _format_keywords_result(self, data: Dict[str, Any]) -> str:
        """格式化关键词结果"""
        keywords = data.get("keywords", [])
        total = data.get("total", 0)

        if not keywords:
            return "🏷️ 当前暂无热门关键词数据。"

        lines = [f"🏷️ **热门关键词 TOP {min(total, len(keywords))}**\n"]

        for i, kw in enumerate(keywords[:20], 1):
            if isinstance(kw, dict):
                word = kw.get("word") or kw.get("keyword") or kw.get("text", "")
                count = kw.get("count") or kw.get("frequency") or kw.get("weight", "")
                line = f"{i}. **{word}**"
                if count:
                    line += f" ({count})"
                lines.append(line)
            elif isinstance(kw, str):
                lines.append(f"{i}. **{kw}**")
            else:
                lines.append(f"{i}. {kw}")

        return "\n".join(lines)

    def _format_stats_result(self, data: Dict[str, Any]) -> str:
        """格式化统计数据"""
        lines = ["📊 **平台统计概览**\n"]

        lines.append(f"- **总热点数**: {data.get('total_items', 0)}")
        lines.append(f"- **覆盖天数**: {data.get('total_dates', 0)}")

        platforms = data.get("platforms", {})
        if platforms:
            lines.append("\n**各平台分布:**")
            for platform, count in list(platforms.items())[:10]:
                lines.append(f"  - {platform}: {count} 条")

        top_items = data.get("top_items", [])
        if top_items:
            lines.append("\n**当前 Top 热点:**")
            for item in top_items[:5]:
                rank = item.get("rank", "-")
                title = item.get("title", "未知")
                platform = item.get("platform", "")
                lines.append(f"  {rank}. {title} [{platform}]")

        return "\n".join(lines)

    def _format_generic_result(self, data: Any) -> str:
        """通用格式化"""
        return json.dumps(data, ensure_ascii=False, indent=2)

    def _generate_general_response(self, message: str) -> str:
        """生成通用回复（无工具调用时）"""
        # 简单的问候和引导
        greetings = ["你好", "您好", "hi", "hello", "嗨"]
        if any(g in message.lower() for g in greetings):
            return get_agent_welcome_message()

        # 其他情况的默认回复
        return f"""我理解你想了解关于 "{message}" 的信息。

目前我可以通过以下方式帮助你：

1. **搜索热榜** - 说"今天的热榜"或"科技热点"
2. **查看文章** - 提供具体的文章ID
3. **关键词分析** - 问"现在的热门话题"
4. **数据统计** - 问"平台整体情况"

请告诉我你更想了解哪个方面的信息？"""

    def _generate_summary(
        self,
        original_message: str,
        tool_results: List[Dict[str, Any]],
    ) -> Optional[str]:
        """生成总结和建议"""
        successful_results = [r for r in tool_results if r["success"]]

        if not successful_results:
            return None

        tools_used = [r["tool_name"] for r in successful_results]

        suggestions = []
        if "search_hotspots" in tools_used:
            suggestions.append("- 💡 你可以点击任意热点查看详细信息")
        if "get_trending_keywords" in tools_used:
            suggestions.append("- 💡 可以根据这些关键词深入搜索相关热榜")
        if "get_platform_stats" in tools_used:
            suggestions.append("- 💡 可以按平台筛选查看更详细的数据")

        if suggestions:
            return "**建议下一步操作:**\n" + "\n".join(suggestions)

        return None

    # ========== 辅助方法 ==========

    async def _save_message(
        self,
        session_id: str,
        role: str,
        content: Optional[str],
        tool_calls: Optional[List[Dict]] = None,
        tool_call_id: Optional[str] = None,
        metadata: Optional[Dict] = None,
    ) -> ChatMessage:
        """保存消息到数据库"""
        session_factory = _get_session_factory()
        db = session_factory()

        try:
            msg = ChatMessage(
                session_id=session_id,
                role=role,
                content=content,
                tool_calls=tool_calls,
                tool_call_id=tool_call_id,
                metadata_=metadata,
            )
            db.add(msg)
            db.commit()
            db.refresh(msg)

            # 更新会话消息计数
            session = db.query(ChatSession).filter(ChatSession.id == session_id).first()
            if session:
                session.message_count = (
                    db.query(ChatMessage)
                    .filter(ChatMessage.session_id == session_id)
                    .count()
                )
                # 会话首次出现用户提问时，用该提问作为标题（截断），
                # 避免侧边栏长期显示「新对话」三个字。
                if role == "user" and not session.title and content:
                    _t = content.strip()
                    session.title = _t[:30] + ("…" if len(_t) > 30 else "")
                db.commit()

            return msg

        finally:
            db.close()

    async def _update_session(self, session_id: str):
        """更新会话的最后更新时间"""
        session_factory = _get_session_factory()
        db = session_factory()

        try:
            session = db.query(ChatSession).filter(ChatSession.id == session_id).first()
            if session:
                session.updated_at = datetime.now(timezone.utc)
                db.commit()

        finally:
            db.close()

    def _message_to_dict(self, msg: ChatMessage) -> Dict[str, Any]:
        """将消息对象转换为字典"""
        return {
            "id": msg.id,
            "session_id": msg.session_id,
            "role": msg.role,
            "content": msg.content,
            "tool_calls": msg.tool_calls,
            "tool_call_id": msg.tool_call_id,
            "metadata": msg.metadata_,
            # 回传知识库来源，使刷新页面后"参考来源·知识库"仍能正常显示
            "sources": (msg.metadata_ or {}).get("sources") or [],
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        }

    @staticmethod
    def _split_into_chunks(text: str, chunk_size: int = 30) -> List[str]:
        """将文本分成块（用于流式输出）"""
        if len(text) <= chunk_size:
            return [text] if text else [""]

        chunks = []
        current_chunk = ""

        for char in text:
            current_chunk += char
            if len(current_chunk) >= chunk_size and char in ['。', '！', '？', '\n', ' ', ',']:
                chunks.append(current_chunk)
                current_chunk = ""

        if current_chunk:
            chunks.append(current_chunk)

        return chunks if chunks else [text]

    @staticmethod
    def _format_sse_event(event_type: str, data: Any) -> str:
        """格式化 SSE 事件

        为了简化前端解析，将 event 字段一并包含到 JSON data 中，
        这样前端只需解析 'data: ' 前缀的一行 JSON 即可获得所有信息。
        同时保留标准的 SSE event 行以兼容标准解析器。
        """
        payload = dict(data) if isinstance(data, dict) else {"content": data}
        payload["event"] = event_type
        return f"data: {json.dumps(payload, ensure_ascii=False)}\nevent: {event_type}\n\n"

    @staticmethod
    def _get_max_history() -> int:
        """获取最大历史消息数"""
        return 20

    @staticmethod
    def _load_system_prompt() -> str:
        """加载系统提示词（广电采编助手，配置化，回退内置默认值）"""
        return get_agent_system_prompt()
