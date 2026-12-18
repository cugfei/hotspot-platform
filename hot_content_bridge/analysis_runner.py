# coding=utf-8
"""在正文抓取完成后，自动对当前热榜文章跑 AI 分析并落库（暖缓存）。

- 读取当天最新批次正文（article_contents.status='success'）的 markdown/content_sha256/标题；
- 线程池并发调用 ArticleAnalysisService.analyze()；
- 服务内部已按 url_norm+content_sha256 查缓存，命中即返回 cached=True 不调 LLM，
  因此本步骤幂等、可重复跑、安全回填；
- 单篇异常被隔离，不影响其余文章。
"""

from __future__ import annotations

import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from hot_content_bridge.config import BridgeConfig
from hot_content_bridge.storage import _news_db_path, ensure_article_tables

logger = logging.getLogger(__name__)


def _iter_successful_articles(cfg: BridgeConfig, *, date: Optional[str] = None):
    """Yield (url_norm, title, markdown, content_sha256) for today's crawled articles."""
    db_path = _news_db_path(cfg, date)
    if not db_path.exists():
        ensure_article_tables(cfg, date)
        return
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(
            """
            SELECT url_norm, title_snapshot, extracted_title, markdown, content_sha256
            FROM article_contents
            WHERE status = 'success'
              AND markdown IS NOT NULL
              AND length(markdown) > 0
            """
        )
        for row in cur.fetchall():
            yield (
                row["url_norm"],
                (row["title_snapshot"] or row["extracted_title"] or ""),
                row["markdown"],
                row["content_sha256"],
            )
    finally:
        conn.close()


def run_analysis_step(
    cfg: BridgeConfig,
    *,
    limit: int = 0,
    date: Optional[str] = None,
) -> tuple[int, int]:
    """对已抓取正文的热榜文章跑 AI 分析并落库。

    Args:
        cfg: BridgeConfig
        limit: 最多分析条数（0=全部）
        date: 指定日期（None 取当天）

    Returns:
        (newly_analyzed, cache_hit)
    """
    from app.services.article_analysis_service import get_analysis_service

    articles = list(_iter_successful_articles(cfg, date=date))
    if not articles:
        logger.info("[文章分析] 当日无已抓取正文，跳过分析")
        return 0, 0

    if limit and limit > 0:
        articles = articles[:limit]

    service = get_analysis_service()
    concurrency = max(1, int(cfg.analysis.concurrency))

    def _do_one(item):
        url_norm, title, markdown, sha = item
        return service.analyze(
            url_norm=url_norm,
            title=title,
            content=markdown,
            content_sha256=sha,
        )

    newly = 0
    hit = 0
    errors = 0
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futures = {ex.submit(_do_one, a): a for a in articles}
        for fut in as_completed(futures):
            try:
                res = fut.result()
            except Exception as e:  # 单篇异常隔离
                errors += 1
                url_norm = futures[fut][0]
                logger.warning("[文章分析] 分析失败 url_norm=%s: %s", url_norm[:80], e)
                continue
            if res is None or not res.success:
                errors += 1
                continue
            if res.cached:
                hit += 1
            else:
                newly += 1

    logger.info(
        "[文章分析] 完成：新分析=%d 命中缓存=%d 失败=%d 总计=%d",
        newly, hit, errors, len(articles),
    )
    return newly, hit
