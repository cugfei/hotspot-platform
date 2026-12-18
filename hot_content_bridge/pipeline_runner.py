# coding=utf-8
"""Single pipeline cycle: hot list fetch then article crawl."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass

from hot_content_bridge.article_crawler import crawl_pending_batch
from hot_content_bridge.config import BridgeConfig
from hot_content_bridge.hotlist_reader import load_pending_from_latest_crawl
from hot_content_bridge.quick_hotlist import fetch_hotlist_only
from hot_content_bridge.rate_limit import build_rate_limiter
from hot_content_bridge.run_lock import run_lock
from hot_content_bridge.storage import ensure_article_tables, filter_pending_for_crawl

logger = logging.getLogger(__name__)


def _elapsed(started: float) -> str:
    return f"{time.time() - started:.1f}s"


def run_analysis_after_crawl(cfg: BridgeConfig) -> None:
    """抓取正文后自动分析当天热榜文章并暖缓存（幂等，命中缓存会自动跳过）。"""
    if not cfg.analysis.enabled:
        logger.info("[文章分析] 配置 analysis.enabled=false，跳过自动分析")
        return
    try:
        from hot_content_bridge.analysis_runner import run_analysis_step

        run_analysis_step(cfg)
    except Exception as exc:  # 分析失败不应影响抓取主流程
        logger.exception("Auto article analysis step failed: %s", exc)


@dataclass
class PipelineRunResult:
    hotlist_ran: bool
    hotlist_error: str | None
    crawl_urls: int
    crawl_skipped: int
    crawl_error: str | None
    analysis_ran: bool = False
    analysis_error: str | None = None


def run_trendradar_full_sync(cfg: BridgeConfig) -> None:
    """Run full ``python -m trendradar`` (respects schedule; may skip collect)."""
    root = cfg.trendradar.root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"trendRadar root not found: {root}")
    env = {**__import__("os").environ, "PYTHONUTF8": "1"}
    cmd = [sys.executable, "-m", "trendradar"]
    logger.info("Running full trendradar: cwd=%s %s", root, " ".join(cmd))
    rc = subprocess.call(cmd, cwd=str(root), env=env)
    if rc != 0:
        raise RuntimeError(f"trendradar exited with code {rc}")


def run_hotlist_step(cfg: BridgeConfig, *, full_sync: bool = False, target_platform: str | None = None) -> None:
    """Fetch today's hot list into SQLite (always collects when using quick path)."""
    if target_platform:
        os.environ["HCB_TARGET_PLATFORM"] = target_platform
    elif "HCB_TARGET_PLATFORM" in os.environ:
        del os.environ["HCB_TARGET_PLATFORM"]

    if full_sync:
        run_trendradar_full_sync(cfg)
    else:
        fetch_hotlist_only(cfg)


def run_crawl_step(cfg: BridgeConfig, *, limit: int = 0, target_platform: str | None = None) -> tuple[int, int]:
    """
    Crawl article bodies for the latest hot-list batch.

    Args:
        cfg: BridgeConfig
        limit: max URLs to crawl
        target_platform: only crawl articles from this platform

    Returns:
        (crawled_count, skipped_already_success)
    """
    ensure_article_tables(cfg)
    pending, _names = load_pending_from_latest_crawl(cfg)
    if not pending:
        logger.info("No pending URLs in latest hot-list batch")
        return 0, 0
    
    if target_platform:
        pending = [p for p in pending if p.platform_id == target_platform]
        logger.info("Filtered to %d URLs for platform %s", len(pending), target_platform)
    
    todo = filter_pending_for_crawl(cfg, pending)
    skipped = len(pending) - len(todo)
    # 双重兜底：显式 limit 优先，未设置时退回 max_urls_per_run，杜绝无界扩张
    cap = limit if (limit and limit > 0) else cfg.article_crawl.max_urls_per_run
    if cap and cap > 0:
        if len(todo) > cap:
            logger.info("本轮待爬 %d 篇，超过上限 %d，截断处理", len(todo), cap)
        todo = todo[:cap]
    if not todo:
        logger.info("All %d URLs already crawled successfully (skipped=%d)", len(pending), skipped)
        return 0, skipped
    logger.info("Crawling %d URLs (pending=%d, skipped=%d)", len(todo), len(pending), skipped)
    rate = build_rate_limiter(cfg)
    asyncio.run(crawl_pending_batch(cfg, todo, rate))
    return len(todo), skipped


def run_pipeline_once(
    cfg: BridgeConfig,
    *,
    skip_hotlist: bool = False,
    full_trendradar_sync: bool = False,
    crawl_after_hotlist: bool = True,
    crawl_limit: int = 0,
    analyze_after_crawl: bool = True,
) -> PipelineRunResult:
    pd = cfg.pipeline_daemon
    # 与 RSS 同步共用同一把全局锁：两者都驱动同一个 Playwright，必须串行化
    with run_lock(pd.run_lock_path, enabled=pd.run_lock_enabled) as acquired:
        if not acquired:
            logger.info("已有爬取任务在运行（锁被占用），跳过本轮 pipeline")
            return PipelineRunResult(
                hotlist_ran=False,
                hotlist_error=None,
                crawl_urls=0,
                crawl_skipped=0,
                crawl_error=None,
            )

        hotlist_ran = False
        hotlist_error: str | None = None
        crawl_urls = 0
        crawl_skipped = 0
        crawl_error: str | None = None
        analysis_ran = False
        analysis_error: str | None = None

        cycle_started = time.time()

        if not skip_hotlist:
            started = time.time()
            try:
                run_hotlist_step(cfg, full_sync=full_trendradar_sync)
                hotlist_ran = True
                logger.info("[阶段] 热榜抓取完成，耗时 %s", _elapsed(started))
            except Exception as exc:
                hotlist_error = str(exc)
                logger.exception("Hot list step failed: %s", exc)

        if crawl_after_hotlist and hotlist_error is None:
            started = time.time()
            try:
                crawl_urls, crawl_skipped = run_crawl_step(cfg, limit=crawl_limit)
                logger.info(
                    "[阶段] 正文爬取完成: 实爬=%d 跳过=%d, 耗时 %s",
                    crawl_urls,
                    crawl_skipped,
                    _elapsed(started),
                )
            except Exception as exc:
                crawl_error = str(exc)
                logger.exception("Article crawl step failed: %s", exc)
        elif crawl_after_hotlist and hotlist_error:
            logger.warning("Skipping article crawl because hot list step failed")

        # 抓取正文后自动对热榜文章做 AI 分析并暖缓存
        if analyze_after_crawl and crawl_after_hotlist and crawl_error is None and hotlist_error is None:
            started = time.time()
            try:
                run_analysis_after_crawl(cfg)
                analysis_ran = True
                logger.info("[阶段] AI 分析完成，耗时 %s", _elapsed(started))
            except Exception as exc:
                analysis_error = str(exc)
                logger.exception("Article analysis step failed: %s", exc)

        logger.info("[阶段] 本轮 pipeline 结束，总耗时 %s", _elapsed(cycle_started))

        return PipelineRunResult(
            hotlist_ran=hotlist_ran,
            hotlist_error=hotlist_error,
            crawl_urls=crawl_urls,
            crawl_skipped=crawl_skipped,
            crawl_error=crawl_error,
        )
