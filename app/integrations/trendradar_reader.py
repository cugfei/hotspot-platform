# coding=utf-8
"""TrendRadar 只读适配器 - 读取 trendRadar 数据库并提供统一的数据访问接口。"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from hot_content_bridge.config import BridgeConfig

logger = logging.getLogger(__name__)

# 正文检索（按 url_norm 跨天分库查找）的性能保护参数。
# 分库按天切分，天数增长会让「全量扫描」越来越慢，导致文章详情接口耗时数十秒。
ARTICLE_LOOKUP_MAX_DBS = 30      # 最多回溯的分库数量（天）
ARTICLE_LOOKUP_TIMEOUT = 3.0     # 单次检索最长耗时（秒），超时则回退
ARTICLE_LOOKUP_TTL = 600.0       # 命中结果缓存时长（秒）
ARTICLE_LOOKUP_MISS_TTL = 60.0   # 未命中结果缓存时长（秒），避免反复全量扫描

# url_norm -> (命中的日期 或 None, 过期时间戳)
_ARTICLE_LOOKUP_CACHE: Dict[str, Tuple[Optional[str], float]] = {}


class TrendRadarReader:
    """TrendRadar 数据库只读适配器。"""

    def __init__(self, cfg: BridgeConfig):
        self.cfg = cfg
        self.data_dir = cfg.data_dir

    def _get_db_path(self, date: Optional[str] = None) -> Path:
        """获取指定日期的数据库路径，如果没有日期则返回最新的数据库。"""
        if date:
            db_path = self.data_dir / "news" / f"{date}.db"
            if db_path.exists():
                return db_path

        # 如果没有指定日期或指定日期不存在，找最新的数据库
        news_dir = self.data_dir / "news"
        if not news_dir.exists():
            raise FileNotFoundError(f"数据目录不存在: {news_dir}")

        db_files = sorted(news_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not db_files:
            raise FileNotFoundError(f"未找到任何数据库文件在: {news_dir}")

        return db_files[0]

    def _connect(self, date: Optional[str] = None) -> sqlite3.Connection:
        """连接到数据库。"""
        db_path = self._get_db_path(date)
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def get_latest_crawl_time(self, date: Optional[str] = None) -> Optional[str]:
        """获取最新的抓取时间。

        注意：部分日期的数据库文件可能尚未完成初始化（仅含 article_contents
        等空表，缺少 crawl_records / news_items），此时直接查询会抛
        sqlite3.OperationalError。这里一并捕获，避免接口因单日数据缺失而 500。
        """
        try:
            conn = self._connect(date)
            try:
                cur = conn.cursor()
                cur.execute("SELECT crawl_time FROM crawl_records ORDER BY crawl_time DESC LIMIT 1")
                row = cur.fetchone()
                return row[0] if row else None
            finally:
                conn.close()
        except (FileNotFoundError, sqlite3.OperationalError):
            return None

    def get_news_items(self, date: Optional[str] = None, crawl_time: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取新闻条目。

        Args:
            date: 日期字符串 (YYYY-MM-DD)，可选
            crawl_time: 抓取时间，可选，如果提供则只返回该批次的数据

        Returns:
            新闻条目列表
        """
        conn = self._connect(date)
        try:
            cur = conn.cursor()

            if crawl_time:
                # 查询指定批次的数据
                cur.execute(
                    """
                    SELECT n.id AS news_id, n.title, n.platform_id,
                           COALESCE(p.name, n.platform_id) AS platform_name,
                           n.rank, n.url, n.mobile_url, n.first_crawl_time,
                           n.last_crawl_time, n.crawl_count, n.raw_extra
                    FROM news_items n
                    LEFT JOIN platforms p ON n.platform_id = p.id
                    WHERE n.last_crawl_time = ?
                    ORDER BY n.platform_id, n.rank
                    """,
                    (crawl_time,),
                )
            else:
                # 查询最新批次的数据（按每个平台各自的最新抓取批次聚合，
                # 避免各平台分多次抓取时只剩拥有全局最大 crawl_time 的单一平台）
                cur.execute(
                    """
                    SELECT n.id AS news_id, n.title, n.platform_id,
                           COALESCE(p.name, n.platform_id) AS platform_name,
                           n.rank, n.url, n.mobile_url, n.first_crawl_time,
                           n.last_crawl_time, n.crawl_count, n.raw_extra
                    FROM news_items n
                    LEFT JOIN platforms p ON n.platform_id = p.id
                    WHERE n.last_crawl_time = (
                        SELECT MAX(n2.last_crawl_time)
                        FROM news_items n2
                        WHERE n2.platform_id = n.platform_id
                    )
                    ORDER BY n.platform_id, n.rank
                    """
                )

            rows = [dict(r) for r in cur.fetchall()]

            # 为每条新闻获取排名历史（用于计算趋势）
            for row in rows:
                row["rank_history"] = self._get_rank_history(row["news_id"], conn)

            return rows
        finally:
            conn.close()

    def _get_rank_history(self, news_id: int, conn: sqlite3.Connection) -> List[Dict[str, Any]]:
        """获取新闻的排名历史。"""
        cur = conn.cursor()
        cur.execute(
            """
            SELECT rank, crawl_time, created_at
            FROM rank_history
            WHERE news_item_id = ?
            ORDER BY crawl_time DESC
            LIMIT 10
            """,
            (news_id,),
        )
        return [dict(r) for r in cur.fetchall()]

    def get_article_content(self, url_norm: str, date: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """获取文章正文内容。如果指定了日期则查对应DB，否则搜索所有DB。"""
        if date:
            return self._get_article_from_db(url_norm, date)

        # 无日期时，按时间倒序遍历 DB（最新的优先）
        import re
        news_dir = self.data_dir / "news"
        if not news_dir.exists():
            return None

        # 命中缓存：未命中结果也缓存，避免每次详情请求都全量扫描所有分库
        cached = _ARTICLE_LOOKUP_CACHE.get(url_norm)
        if cached is not None:
            hit_date, expire_at = cached
            if time.time() < expire_at:
                if hit_date is None:
                    return None
                result = self._get_article_from_db(url_norm, hit_date)
                if result is not None:
                    return result

        date_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2})\.db$")
        db_files = sorted(news_dir.glob("*.db"), reverse=True)[:ARTICLE_LOOKUP_MAX_DBS]
        deadline = time.time() + ARTICLE_LOOKUP_TIMEOUT
        for db_file in db_files:
            if time.time() > deadline:
                logger.warning("正文检索超时，已扫描到 %s 提前结束", db_file.name)
                break
            match = date_pattern.match(db_file.name)
            if not match:
                continue
            source_date = match.group(1)
            result = self._get_article_from_db(url_norm, source_date)
            if result is not None:
                _ARTICLE_LOOKUP_CACHE[url_norm] = (source_date, time.time() + ARTICLE_LOOKUP_TTL)
                return result

        _ARTICLE_LOOKUP_CACHE[url_norm] = (None, time.time() + ARTICLE_LOOKUP_MISS_TTL)
        return None

    def _get_article_from_db(self, url_norm: str, date: str) -> Optional[Dict[str, Any]]:
        """从指定日期的数据库中查询文章内容。"""
        try:
            conn = self._connect(date)
            try:
                cur = conn.cursor()
                # 先尝试 JOIN platforms 表获取 platform_name（与 news_items 查询保持一致）
                try:
                    cur.execute(
                        """
                        SELECT a.id, a.news_item_id, a.url_norm, a.platform_id, a.title_snapshot,
                               a.status, a.http_status, a.markdown, a.extracted_title, a.error,
                               a.content_sha256, a.fetched_at, a.created_at, a.updated_at,
                               COALESCE(p.name, a.platform_id) AS platform_name
                        FROM article_contents a
                        LEFT JOIN platforms p ON a.platform_id = p.id
                        WHERE a.url_norm = ?
                        """,
                        (url_norm,),
                    )
                    row = cur.fetchone()
                    if row is not None:
                        return dict(row)
                except sqlite3.OperationalError:
                    # 部分旧数据库可能没有 platforms 表，退化为原查询
                    pass

                # 回退：不 JOIN platforms 的原查询
                cur.execute(
                    """
                    SELECT id, news_item_id, url_norm, platform_id, title_snapshot,
                           status, http_status, markdown, extracted_title, error,
                           content_sha256, fetched_at, created_at, updated_at
                    FROM article_contents
                    WHERE url_norm = ?
                    """,
                    (url_norm,),
                )
                row = cur.fetchone()
                return dict(row) if row else None
            finally:
                conn.close()
        except (FileNotFoundError, sqlite3.OperationalError):
            return None

    def get_platforms(self, date: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取平台列表。"""
        conn = self._connect(date)
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, name, is_active, updated_at FROM platforms ORDER BY name")
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def get_available_dates(self) -> List[str]:
        """获取所有可用日期列表（从 news/*.db 文件名提取）。

        Returns:
            日期字符串列表，格式为 YYYY-MM-DD，按日期降序排列（最新在前）
        """
        import re

        news_dir = self.data_dir / "news"
        if not news_dir.exists():
            return []

        dates = []
        date_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2})\.db$")

        for db_file in sorted(news_dir.glob("*.db"), reverse=True):
            match = date_pattern.match(db_file.name)
            if match:
                dates.append(match.group(1))

        return dates

    def get_hotspots_with_articles(self, date: Optional[str] = None) -> Tuple[Optional[str], List[Dict[str, Any]]]:
        """获取热榜数据并关联文章状态。

        Returns:
            (latest_crawl_time, hotspots_list)
        """
        latest_crawl = self.get_latest_crawl_time(date)
        if not latest_crawl:
            return None, []

        conn = self._connect(date)
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT n.id AS news_id, n.title, n.platform_id,
                       COALESCE(p.name, n.platform_id) AS platform_name,
                       n.rank, n.url AS url_norm, n.mobile_url,
                       n.first_crawl_time, n.last_crawl_time, n.crawl_count, n.raw_extra,
                       a.status AS article_status, a.fetched_at, a.error,
                       CASE WHEN a.markdown IS NOT NULL AND a.markdown != ''
                            THEN length(a.markdown) ELSE 0 END AS md_chars,
                       -- 取正文前若干字符供助手生成「简要说明每条内容」。
                       -- 只截前 600 字，避免把整篇正文读进内存放大查询开销。
                       substr(a.markdown, 1, 600) AS md_head
                FROM news_items n
                LEFT JOIN platforms p ON n.platform_id = p.id
                LEFT JOIN article_contents a ON a.url_norm = n.url
                WHERE n.last_crawl_time = (
                    SELECT MAX(n2.last_crawl_time)
                    FROM news_items n2
                    WHERE n2.platform_id = n.platform_id
                )
                """,
            )
            rows = [dict(r) for r in cur.fetchall()]

            for row in rows:
                row["rank_history"] = self._get_rank_history(row["news_id"], conn)

            # 计算综合热度分（复用 trendRadar.calculate_news_weight，跨平台可比），
            # 并以热度分为准排序，替代原本 ORDER BY n.platform_id, n.rank 造成的
            # platform_id 最小平台（如财联社）霸榜问题。
            from app.integrations.hotness import (
                calculate_news_weight,
                DEFAULT_WEIGHT_CONFIG,
            )
            for row in rows:
                ranks = [
                    h.get("rank")
                    for h in (row.get("rank_history") or [])
                    if h.get("rank") is not None
                ]
                if not ranks and row.get("rank") is not None:
                    ranks = [row["rank"]]
                title_data = {
                    "ranks": ranks,
                    "count": len(ranks) or row.get("crawl_count") or 1,
                }
                row["heat_score"] = calculate_news_weight(title_data, 10, DEFAULT_WEIGHT_CONFIG)

            # 排序：先按热度分降序；并列时按当前 rank 升序，再按在榜次数降序
            rows.sort(
                key=lambda x: (
                    -(x.get("heat_score") or 0),
                    x.get("rank") if x.get("rank") is not None else 999,
                    -(x.get("crawl_count") or 0),
                )
            )

            return latest_crawl, rows
        finally:
            conn.close()

    def get_all_hotspots_with_articles(self) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        """获取所有可用日期的热榜数据聚合结果。

        遍历 news/ 下所有 .db 文件，合并所有热榜数据。
        每条记录附加 _source_date 字段标识来源日期。

        Returns:
            (all_hotspots_list, date_distribution{date_str: count})
        """
        import re

        all_items: List[Dict[str, Any]] = []
        date_distribution: Dict[str, int] = {}
        date_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2})\.db$")
        news_dir = self.data_dir / "news"

        if not news_dir.exists():
            return [], {}

        # 跨 db 跨日去重：同一 (platform_id, url_norm) 若在多日 db 中重复出现
        # （如某文章连续多日都在热榜），仅保留最早出现的那一条，避免它在后续
        # 日期的热点列表里被重复展示、并显示成错误的日期。
        # 遍历按文件名升序（YYYY-MM-DD），故首次遇到即最早日期。
        seen_keys: set = set()

        for db_file in sorted(news_dir.glob("*.db")):
            match = date_pattern.match(db_file.name)
            if not match:
                continue

            source_date = match.group(1)
            try:
                crawl_time, items = self.get_hotspots_with_articles(source_date)
                if items:
                    added = 0
                    for item in items:
                        url_norm = item.get("url_norm")
                        # 仅对带 URL 的条目做跨日去重；无 URL 的文章保留原样，避免误删
                        if url_norm:
                            dedup_key = (item.get("platform_id"), url_norm)
                            if dedup_key in seen_keys:
                                # 已在更早的日期 db 中出现，跳过以避免跨日重复展示
                                continue
                            seen_keys.add(dedup_key)

                        item["_source_date"] = source_date
                        # 构造完整的日期时间（ISO-8601，T 分隔，便于 dayjs 解析）：
                        # 如果 crawl_time 已经包含日期（如 "2026-06-18 12:30:45"），直接使用；
                        # 如果只是时间部分（如 "12:30" 或 "12-30"），则拼接日期
                        if crawl_time:
                            # 判断是否包含 YYYY-MM-DD 格式的日期前缀
                            if re.match(r"^\d{4}-\d{2}-\d{2}", crawl_time):
                                # 已包含完整日期时间：统一为 T 分隔的 ISO-8601
                                item["_crawl_time_full"] = crawl_time.replace(" ", "T") \
                                    if (" " in crawl_time and "T" not in crawl_time) else crawl_time
                            else:
                                # 只有时间部分：统一将时间分隔符转为冒号以便解析
                                clean_time = crawl_time.replace("-", ":")
                                # 如果只包含 HH:MM，补充默认的 ":00" 秒
                                if re.match(r"^\d{2}:\d{2}$", clean_time):
                                    clean_time = f"{clean_time}:00"
                                item["_crawl_time_full"] = f"{source_date}T{clean_time}"
                        else:
                            item["_crawl_time_full"] = source_date
                        all_items.append(item)
                        added += 1
                    if added:
                        date_distribution[source_date] = added
            except Exception as e:
                print(f"[TrendRadarReader] 跳过 {db_file.name}: {e}")
                continue

        # 全局按综合热度分降序（跨平台、跨日期可比），让总览页真正按热度排序，
        # 而非按 db 遍历顺序（日期）排列。tie-break：当前 rank 升序 → 在榜次数降序。
        all_items.sort(
            key=lambda x: (
                -(x.get("heat_score") or 0),
                x.get("rank") if x.get("rank") is not None else 999,
                -(x.get("crawl_count") or 0),
            )
        )

        return all_items, date_distribution


def count_word_frequency(texts: List[str]) -> List[Tuple[str, int]]:
    """简单的词频统计（用于分组）。"""
    import re
    from collections import Counter

    words = []
    for text in texts:
        # 简单的分词（中文按字符，英文按单词）
        # 这里只是示例，实际应该使用 proper tokenizer
        text = text.lower()
        # 提取英文单词
        eng_words = re.findall(r'[a-zA-Z]{2,}', text)
        words.extend(eng_words)
        # 提取中文字符（简单按单个字）
        chi_chars = re.findall(r'[\u4e00-\u9fff]', text)
        words.extend(chi_chars)

    counter = Counter(words)
    return counter.most_common(100)
