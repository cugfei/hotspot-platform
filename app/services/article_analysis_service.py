# coding=utf-8
"""
文章 AI 分析服务

核心功能：
- 从正文中提取关键信息，生成结构化分析结果（摘要 / 核心观点 / 论据 / 结论）
- 分析结果持久化到 SQLite，避免重复分析
- 支持手动触发重新生成
- 使用 glm-4-flash 作为默认分析模型，无 API key 时降级为规则分析
"""

import asyncio
import logging
import json
import hashlib
import os
import re
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, asdict
from datetime import datetime

from sqlalchemy import (
    Column, Integer, String, Text, DateTime, JSON,
    create_engine, Index, event,
)
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import DeclarativeBase, sessionmaker

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "openai/glm-4-flash"
SUMMARY_RATIO_MIN = 0.15
SUMMARY_RATIO_MAX = 0.20


# ========== 字段归一化（兼容 LLM 把 list/dict 返回到 TEXT 列的场景） ==========

def _coerce_text(v: Any) -> str:
    """将分析字段归一为字符串，便于写入 TEXT 列。"""
    if v is None:
        return ""
    if isinstance(v, list):
        return "\n".join(str(x) for x in v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _coerce_list(v: Any) -> List[str]:
    """将分析字段归一为字符串列表，便于写入 JSON 列。"""
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x) for x in v]
    if isinstance(v, str):
        return [v]
    return [str(v)]


# ========== 数据库模型 ==========

class Base(DeclarativeBase):
    pass


class ArticleAnalysis(Base):
    __tablename__ = "article_analysis"

    id = Column(Integer, primary_key=True, autoincrement=True)
    url_norm = Column(String(1024), nullable=False, index=True)
    content_sha256 = Column(String(64), nullable=True, index=True)
    summary = Column(Text, nullable=True)
    key_points = Column(JSON, nullable=True)
    arguments = Column(JSON, nullable=True)
    conclusion = Column(Text, nullable=True)
    model_used = Column(String(128), nullable=True)
    tokens = Column(Integer, nullable=True)
    analysis_mode = Column(String(32), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index("idx_article_analysis_url_norm", "url_norm"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "url_norm": self.url_norm,
            "content_sha256": self.content_sha256,
            "summary": self.summary,
            "key_points": self.key_points or [],
            "arguments": self.arguments or [],
            "conclusion": self.conclusion,
            "model_used": self.model_used,
            "tokens": self.tokens,
            "analysis_mode": self.analysis_mode,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


# ========== 数据库管理 ==========

_db_path = None
_engine = None
_session_factory = None


def _get_database_path():
    global _db_path
    if _db_path is None:
        from hot_content_bridge.config import BridgeConfig
        cfg = BridgeConfig.load()
        _db_path = cfg.data_dir / "article_analysis.db"
    return _db_path


def _get_engine():
    global _engine
    if _engine is None:
        db_path = _get_database_path()
        _engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
            poolclass=NullPool,
            echo=False,
        )
        # 允许多进程（API 服务 + hot_content_bridge daemon）并发访问同一库：
        # WAL 模式让读写可并发，busy_timeout 避免 "database is locked"。
        @event.listens_for(_engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            try:
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=5000")
            finally:
                cur.close()

        Base.metadata.create_all(_engine)
    return _engine


def _get_session():
    global _session_factory
    if _session_factory is None:
        engine = _get_engine()
        _session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    return _session_factory()


# ========== 服务类 ==========

@dataclass
class AnalysisResult:
    success: bool
    summary: Optional[str] = None
    key_points: Optional[List[str]] = None
    arguments: Optional[List[str]] = None
    conclusion: Optional[str] = None
    model_used: Optional[str] = None
    tokens: Optional[int] = None
    analysis_mode: Optional[str] = None
    error: Optional[str] = None
    cached: bool = False


class ArticleAnalysisService:
    """文章 AI 分析服务"""

    def __init__(self):
        self._default_model = os.environ.get("ARTICLE_ANALYSIS_MODEL", DEFAULT_MODEL)

    # ---------- 对外 API ----------

    def get_analysis(self, url_norm: str, content_sha256: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """获取文章分析结果（从缓存）。

        返回 None 表示尚未分析。
        """
        session = _get_session()
        try:
            record = (
                session.query(ArticleAnalysis)
                .filter(ArticleAnalysis.url_norm == url_norm)
                .order_by(ArticleAnalysis.updated_at.desc())
                .first()
            )
            if record is None:
                return None
            # 若内容哈希变化，则说明原文已更新，需重新分析
            if content_sha256 and record.content_sha256 != content_sha256:
                return None
            return record.to_dict()
        finally:
            session.close()

    def analyze(
        self,
        url_norm: str,
        title: str,
        content: str,
        content_sha256: Optional[str] = None,
        force: bool = False,
    ) -> AnalysisResult:
        """执行文章分析。

        Args:
            url_norm: 规范化的 URL
            title: 文章标题
            content: Markdown / 纯文本正文
            content_sha256: 内容哈希，用于缓存判断
            force: 强制重新生成

        Returns:
            AnalysisResult
        """
        if not content or not content.strip():
            return AnalysisResult(success=False, error="无正文内容，无法分析")

        # 清洗正文：去除过长的图片链接等
        clean_content = self._strip_noise(content)
        if len(clean_content) < 80:
            return AnalysisResult(
                success=False,
                error="正文过短，暂不支持 AI 分析（少于 80 字符）",
            )

        # 计算内容哈希
        if not content_sha256:
            content_sha256 = hashlib.sha256(
                clean_content.encode("utf-8")
            ).hexdigest()

        # 命中缓存则直接返回
        if not force:
            session = _get_session()
            try:
                record = (
                    session.query(ArticleAnalysis)
                    .filter(
                        ArticleAnalysis.url_norm == url_norm,
                        ArticleAnalysis.content_sha256 == content_sha256,
                    )
                    .order_by(ArticleAnalysis.updated_at.desc())
                    .first()
                )
                if record:
                    return AnalysisResult(
                        success=True,
                        summary=record.summary,
                        key_points=record.key_points,
                        arguments=record.arguments,
                        conclusion=record.conclusion,
                        model_used=record.model_used,
                        tokens=record.tokens,
                        analysis_mode=record.analysis_mode,
                        cached=True,
                    )
            finally:
                session.close()

        # 调用 AI 生成分析
        result = self._generate_analysis(title, clean_content)
        if not result.success:
            return result

        # 持久化
        session = _get_session()
        try:
            # 删除同 url_norm 的旧记录（最多保留 1 条）
            session.query(ArticleAnalysis).filter(
                ArticleAnalysis.url_norm == url_norm
            ).delete()
            record = ArticleAnalysis(
                url_norm=url_norm,
                content_sha256=content_sha256,
                summary=_coerce_text(result.summary),
                key_points=_coerce_list(result.key_points),
                arguments=_coerce_list(result.arguments),
                conclusion=_coerce_text(result.conclusion),
                model_used=result.model_used,
                tokens=result.tokens,
                analysis_mode=result.analysis_mode,
            )
            session.add(record)
            session.commit()
            logger.info(
                f"[文章分析] 完成分析: url_norm={url_norm[:80]}, "
                f"mode={result.analysis_mode}, model={result.model_used}"
            )
            return result
        except Exception:
            logger.exception("[文章分析] 保存分析结果失败")
            session.rollback()
            return AnalysisResult(success=False, error="保存失败，请稍后重试")
        finally:
            session.close()

    # ---------- 内部：AI 生成 ----------

    async def aget_analysis(self, url_norm: str, content_sha256: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """异步封装：线程池读取分析结果，避免阻塞事件循环。"""
        return await asyncio.to_thread(self.get_analysis, url_norm, content_sha256)

    async def aanalyze(self, *args, **kwargs) -> AnalysisResult:
        """异步封装：线程池执行同步 LLM/DB 分析，避免阻塞事件循环。"""
        return await asyncio.to_thread(self.analyze, *args, **kwargs)

    def _generate_analysis(self, title: str, content: str) -> AnalysisResult:
        """调用 AI 模型生成结构化分析。

        优先调用真实 AI API，失败或不可用时降级到规则分析。
        """
        # 1. 先尝试调用真实 AI 模型（使用「AI 智能配置」中的 key / base / model）
        ai_result = None
        try:
            from app.core.ai_config import resolve_llm
        except Exception:
            resolve_llm = lambda: None  # type: ignore

        if resolve_llm():
            try:
                ai_result = self._call_llm_api(title, content)
                if ai_result and ai_result.success:
                    return ai_result
            except Exception as e:
                logger.warning(f"[文章分析] LLM 调用失败，降级为规则分析: {e}")

        # 2. 规则降级分析
        rule_result = self._rule_based_analysis(title, content)
        if ai_result and ai_result.error:
            rule_result.error = f"LLM 不可用，已使用规则分析；LLM 错误: {ai_result.error}"
        else:
            rule_result.error = "（规则降级分析：无 LLM API key）"
        return rule_result

    # ---------- 内部：LLM 调用 ----------

    def _call_llm_api(self, title: str, content: str) -> AnalysisResult:
        """调用 LLM API 生成分析结果。

        优先使用 OpenRouter/openai 风格的兼容 API。
        返回结构化 JSON。
        """
        import aiohttp
        import asyncio

        # 裁剪过长正文，防止 token 爆炸
        max_chars = 12000
        truncated = len(content) > max_chars
        working_content = content[:max_chars] if truncated else content

        prompt = (
            "你是一位严谨的中文内容分析助手。请阅读以下文章，并按以下 JSON 结构输出分析结果。"
            "注意："
            "1. summary 必须概括原文主旨，长度为原文的 15%-20%（中文汉字）；"
            "2. key_points 为 3-7 条核心观点，每条不超过 80 字；"
            "3. arguments 为 3-7 条支持论点的依据 / 证据 / 数据；"
            "4. conclusion 为 1-3 句作者结论 / 立场 / 价值主张；"
            "5. 全部使用中文，不要输出 JSON 之外的任何字符，不要使用 Markdown 代码块包裹；"
            "6. 若原文内容过短或信息不足，在相关字段返回空字符串或空数组。\n\n"
            "输出必须是严格的 JSON 对象，字段为：summary, key_points, arguments, conclusion。\n\n"
            "---\n"
            f"标题：{title}\n"
            f"{'（正文已截断，仅分析前 12000 字）' if truncated else ''}\n"
            "正文：\n"
            f"{working_content}\n"
            "---\n"
        )

        from app.core.ai_config import resolve_llm
        cfg = resolve_llm()
        if not cfg:
            return AnalysisResult(
                success=False,
                error="未配置 LLM API key（请在「AI 智能配置」中填写 api_key）",
            )

        request_payload = {
            "model": cfg["model"],
            "messages": [
                {"role": "system", "content": "你是一个严谨的中文内容分析助手，只输出严格的 JSON。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 2048,
        }
        endpoint = cfg["endpoint"]
        headers = {
            "Authorization": f"Bearer {cfg['api_key']}",
            "Content-Type": "application/json",
        }

        logger.info(f"[文章分析] 调用 LLM: {request_payload['model']}, "
                    f"内容长度: {len(working_content)} 字")

        # 同步执行
        try:
            import urllib.request
            import json as _json
            req = urllib.request.Request(
                endpoint,
                data=_json.dumps(request_payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8")
                resp_data = json.loads(raw)

            assistant_text = resp_data["choices"][0]["message"]["content"].strip()
            usage = resp_data.get("usage", {})
            tokens = usage.get("total_tokens")

            # 解析 JSON
            parsed = self._parse_json_output(assistant_text)
            if not parsed:
                return AnalysisResult(
                    success=False,
                    error="LLM 返回格式无法解析",
                )

            return AnalysisResult(
                success=True,
                summary=parsed.get("summary", ""),
                key_points=parsed.get("key_points", []),
                arguments=parsed.get("arguments", []),
                conclusion=parsed.get("conclusion", ""),
                model_used=request_payload["model"],
                tokens=tokens,
                analysis_mode="llm",
            )
        except Exception:
            logger.exception("[文章分析] LLM 调用异常")
            return AnalysisResult(success=False, error="AI 分析调用失败，请稍后重试")

    @staticmethod
    def _parse_json_output(text: str) -> Optional[Dict[str, Any]]:
        """从 LLM 输出中提取 JSON 对象"""
        if not text:
            return None
        # 去除 Markdown 代码块
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        # 尝试直接解析
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        # 提取首尾 {}
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(cleaned[start:end + 1])
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
        return None

    # ---------- 内部：规则降级分析 ----------

    def _rule_based_analysis(self, title: str, content: str) -> AnalysisResult:
        """基于规则的分析（无 LLM 时的降级）。

        - 摘要：取前 N 个段落，并裁剪到原文 15-20% 长度
        - 核心观点：提取含关键词的段落首句
        - 论据：提取含数字 / 百分比 / 引号的句子
        - 结论：取最后 2-3 个段落
        """
        paragraphs = [
            p.strip()
            for p in re.split(r"\n\s*\n|\n{2,}", content)
            if p.strip() and not re.match(r"^(#{1,6}\s|\s*>\s|\s*[-*]\s)", p)
        ]
        # 去除过短段落
        paragraphs = [p for p in paragraphs if len(p) >= 30]

        if not paragraphs:
            # 退化为按行切分
            lines = [l.strip() for l in content.split("\n") if len(l.strip()) >= 30]
            paragraphs = lines[:20]

        if not paragraphs:
            return AnalysisResult(
                success=False,
                error="正文内容过少，无法进行规则分析",
            )

        # 摘要：15%-20% 原文长度，从开头取段落
        total_len = sum(len(p) for p in paragraphs)
        target_min = int(total_len * SUMMARY_RATIO_MIN)
        target_max = int(total_len * SUMMARY_RATIO_MAX)
        summary_parts: List[str] = []
        current_sum = 0
        for p in paragraphs:
            summary_parts.append(p)
            current_sum += len(p)
            if current_sum >= target_max:
                break
        if current_sum < target_min and len(paragraphs) > 0:
            # 太短就全取
            summary_parts = paragraphs[:5]
        summary = "\n".join(summary_parts).strip()
        # 避免 summary 过短
        if len(summary) < 100 and len(paragraphs) >= 1:
            summary = paragraphs[0]

        # 核心观点：含关键词的段落首句或前 1-2 句
        viewpoint_keywords = [
            "认为", "指出", "强调", "表示", "主张", "提出", "发现",
            "结论", "因此", "所以", "可见", "本质", "关键", "核心",
            "重要", "主要", "问题", "挑战", "机遇", "趋势",
        ]
        key_points = []
        for p in paragraphs[:15]:
            sentences = re.split(r"[。！？!?]", p)
            for s in sentences:
                if any(kw in s for kw in viewpoint_keywords) and 15 <= len(s) <= 80:
                    key_points.append(s.strip() + "。")
                    break
            if len(key_points) >= 5:
                break
        # 如果没找到，用段落首句
        if not key_points:
            for p in paragraphs[:5]:
                first = p.split("。")[0].strip()
                if 10 <= len(first) <= 80:
                    key_points.append(first + "。")

        # 论据：含数字 / 百分比 / 引号的句子
        argument_points = []
        for p in paragraphs[:15]:
            sentences = re.split(r"[。！？!?]", p)
            for s in sentences:
                if 20 <= len(s) <= 120 and (
                    re.search(r"\d{2,}", s)
                    or "%" in s
                    or "％" in s
                    or '"' in s
                    or "“" in s
                    or "”" in s
                ):
                    argument_points.append(s.strip() + "。")
                    break
            if len(argument_points) >= 5:
                break

        # 结论：取最后 2 个段落（去除过长的引用段落）
        tail = [p for p in paragraphs[-3:] if len(p) < 500]
        if tail:
            conclusion = "\n".join(tail).strip()
        else:
            conclusion = paragraphs[-1] if paragraphs else ""

        # 字段长度兜底
        if len(conclusion) > 400:
            # 过长结论取前几句
            sents = re.split(r"(?<=[。！？!?])", conclusion)
            conclusion = "".join(sents[:2]).strip()

        return AnalysisResult(
            success=True,
            summary=summary,
            key_points=key_points[:7],
            arguments=argument_points[:7],
            conclusion=conclusion,
            model_used="rule-based-v1",
            tokens=total_len,
            analysis_mode="rule",
        )

    # ---------- 工具方法 ----------

    @staticmethod
    def _strip_noise(content: str) -> str:
        """清洗正文：去除图片/链接等干扰项，保留文本。"""
        if not content:
            return ""
        # 移除 Markdown 图片语法
        cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", content)
        # 移除纯 URL
        cleaned = re.sub(r"https?://\S+", " ", cleaned)
        # 合并空白
        cleaned = re.sub(r"\s{3,}", "\n\n", cleaned)
        return cleaned.strip()


# ========== 全局实例 ==========

_analysis_service: Optional[ArticleAnalysisService] = None


def get_analysis_service() -> ArticleAnalysisService:
    global _analysis_service
    if _analysis_service is None:
        _analysis_service = ArticleAnalysisService()
    return _analysis_service
