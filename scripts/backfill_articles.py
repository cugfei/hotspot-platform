# coding=utf-8
"""
历史文章正文补爬脚本
对指定日期（或所有历史日期）的数据库中，爬取尚未获取正文的热榜条目。

用法:
    # 补爬指定日期
    uv run python scripts/backfill_articles.py --date 2026-06-15
    uv run python scripts/backfill_articles.py --date 2026-06-16

    # 补爬所有缺少正文的日期
    uv run python scripts/backfill_articles.py --all

    # 查看各日期状态（不执行爬取）
    uv run python scripts/backfill_articles.py --status
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sqlite3
import sys
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

# ── 确保项目根目录和 hot_content_bridge 在 import 路径中 ──
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def get_db_files(data_dir: Path) -> List[Path]:
    """返回所有 news/*.db 文件，按日期升序排列。"""
    news_dir = data_dir / "news"
    if not news_dir.exists():
        return []
    return sorted(news_dir.glob("*.db"))


def count_stats(db_path: Path) -> dict:
    """统计数据库中热榜条目数和已成功爬取的正文数。"""
    try:
        conn = sqlite3.connect(str(db_path))
        tables = [t[0] for t in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()]

        total = 0
        if "news_items" in tables:
            total = conn.execute("SELECT count(*) FROM news_items").fetchone()[0]
        elif "hotspot_items" in tables:
            total = conn.execute("SELECT count(*) FROM hotspot_items").fetchone()[0]

        content_ok = 0
        if "article_contents" in tables:
            content_ok = conn.execute(
                "SELECT count(*) FROM article_contents WHERE status='success'"
            ).fetchone()[0]

        conn.close()
        return {"total": total, "content_ok": content_ok}
    except Exception as e:
        return {"total": 0, "content_ok": 0, "error": str(e)}


def load_pending_for_date(cfg, date_str: str) -> list:
    """从指定日期的数据库加载待爬取的 PendingArticle 列表。"""
    from trendradar.utils.url import normalize_url
    from hot_content_bridge.models import PendingArticle
    from hot_content_bridge.hot_summary import extract_hot_summary

    db_path = cfg.data_dir / "news" / f"{date_str}.db"
    if not db_path.exists():
        logger.warning("DB not found: %s", db_path)
        return []

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        tables = [t[0] for t in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()]

        # 检查是否存在 article_contents 表（已爬取的 url_norm 集合）
        already_crawled = set()
        if "article_contents" in tables:
            rows = conn.execute(
                "SELECT url_norm FROM article_contents WHERE status='success'"
            ).fetchall()
            already_crawled = {r["url_norm"] for r in rows}

        # 从 news_items 表读取热榜条目
        items = []
        table_name = "news_items" if "news_items" in tables else (
            "hotspot_items" if "hotspot_items" in tables else None
        )
        if not table_name:
            logger.warning("No news table found in %s", db_path)
            return []

        # 获取可用列名
        cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table_name})").fetchall()]
        rows = conn.execute(f"SELECT * FROM {table_name}").fetchall()

        seen_url = set()
        pending = []
        for row in rows:
            row_dict = dict(row)
            url = (row_dict.get("url") or "").strip() or (row_dict.get("mobile_url") or "").strip()
            if not url:
                continue

            platform_id = row_dict.get("platform_id", "unknown")
            url_norm = normalize_url(url, platform_id)
            if not url_norm:
                continue

            # 跳过已成功爬取的
            if url_norm in already_crawled:
                continue
            if url_norm in seen_url:
                continue
            seen_url.add(url_norm)

            # 跳过配置中禁止的域名
            host = urlparse(url_norm).netloc.lower()
            skip = False
            for domain in cfg.article_crawl.skip_domains:
                if host == domain.lower() or host.endswith("." + domain.lower()):
                    skip = True
                    break
            if skip:
                continue

            nid = int(row_dict.get("id", 0))
            title = row_dict.get("title", "")
            rank = row_dict.get("rank", 0)
            raw_extra = None
            pending.append(PendingArticle(
                news_item_id=nid,
                url=url,
                url_norm=url_norm,
                platform_id=platform_id,
                title=title,
                rank=rank,
                hot_summary=None,
            ))

        return pending

    finally:
        conn.close()


def crawl_date(cfg, date_str: str, limit: int = 0) -> dict:
    """对指定日期执行正文补爬，返回结果统计。"""
    from hot_content_bridge.storage import ensure_article_tables
    from hot_content_bridge.article_crawler import crawl_pending_batch
    from hot_content_bridge.rate_limit import build_rate_limiter

    logger.info("=" * 60)
    logger.info("开始补爬: %s", date_str)

    # 确保 article_contents 表存在
    ensure_article_tables(cfg, date_str)

    # 加载待爬取条目
    pending = load_pending_for_date(cfg, date_str)
    if not pending:
        logger.info("[%s] 无待爬取条目，跳过", date_str)
        return {"date": date_str, "pending": 0, "crawled": 0}

    # 过滤：load_pending_for_date 已在读取时排除了已成功的条目
    # 直接用 pending 作为 todo（已过滤）
    todo = pending
    skipped = 0

    if limit and limit > 0:
        todo = todo[:limit]

    if not todo:
        logger.info("[%s] 全部 %d 条已有正文（skipped=%d）", date_str, len(pending), skipped)
        return {"date": date_str, "pending": len(pending), "crawled": 0, "skipped": skipped}

    logger.info("[%s] 待爬取 %d 条 (已成功跳过: %d)", date_str, len(todo), skipped)

    # 执行爬取（将 date 传入让结果写入正确的 db）
    rate = build_rate_limiter(cfg)

    # monkey-patch article_crawler 模块中已绑定的 upsert_crawl_result 引用
    # (必须 patch 它所在的模块，而不是 storage 模块)
    import hot_content_bridge.article_crawler as _ac_mod
    import hot_content_bridge.storage as _st_mod

    _orig_upsert = _ac_mod.upsert_crawl_result  # 这才是 crawler 实际调用的引用

    def _upsert_with_date(cfg2, outcome, date=None):
        return _orig_upsert(cfg2, outcome, date=date_str)

    _ac_mod.upsert_crawl_result = _upsert_with_date
    try:
        asyncio.run(crawl_pending_batch(cfg, todo, rate))
    finally:
        _ac_mod.upsert_crawl_result = _orig_upsert

    logger.info("[%s] 补爬完成，共处理 %d 条", date_str, len(todo))
    return {"date": date_str, "pending": len(pending), "crawled": len(todo), "skipped": skipped}


def main():
    parser = argparse.ArgumentParser(
        description="历史文章正文补爬脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--date", help="指定日期 YYYY-MM-DD，可多次指定", action="append", default=[])
    parser.add_argument("--all", action="store_true", help="补爬所有缺少正文的历史日期")
    parser.add_argument("--status", action="store_true", help="仅显示各日期状态，不执行爬取")
    parser.add_argument("--limit", type=int, default=0, help="每个日期最多爬取条数（0=不限制）")
    parser.add_argument(
        "--min-missing", type=int, default=1,
        help="--all 模式下，缺少正文数量 >= N 才爬取（默认 1）"
    )
    args = parser.parse_args()

    # 加载配置
    from hot_content_bridge.config import BridgeConfig
    cfg = BridgeConfig.load()

    db_files = get_db_files(cfg.data_dir)
    if not db_files:
        logger.error("未找到任何数据库文件，data_dir=%s", cfg.data_dir)
        sys.exit(1)

    # 统计状态
    print("\n日期          热榜条目  已有正文  缺少正文")
    print("-" * 46)
    status_list = []
    for db_path in db_files:
        date_str = db_path.stem
        st = count_stats(db_path)
        missing = st["total"] - st["content_ok"]
        flag = "  ← 需要补爬" if missing > 0 else ""
        print(f"  {date_str}   {st['total']:>6}    {st['content_ok']:>6}  {missing:>6}{flag}")
        status_list.append({"date": date_str, "missing": missing, **st})
    print()

    if args.status:
        return

    # 确定要爬取的日期列表
    dates_to_crawl = []
    if args.all:
        dates_to_crawl = [
            s["date"] for s in status_list if s["missing"] >= args.min_missing
        ]
        if not dates_to_crawl:
            logger.info("所有日期正文均已完整，无需补爬")
            return
        logger.info("将补爬 %d 个日期: %s", len(dates_to_crawl), ", ".join(dates_to_crawl))
    elif args.date:
        dates_to_crawl = args.date
    else:
        parser.print_help()
        print("\n提示: 使用 --status 查看各日期状态，--all 补爬所有缺失日期，--date YYYY-MM-DD 补爬指定日期")
        sys.exit(0)

    # 执行补爬
    total_crawled = 0
    results = []
    for date_str in dates_to_crawl:
        result = crawl_date(cfg, date_str, limit=args.limit)
        results.append(result)
        total_crawled += result.get("crawled", 0)

    # 汇总
    print("\n" + "=" * 60)
    print("补爬汇总:")
    for r in results:
        print(f"  {r['date']}: 爬取 {r.get('crawled', 0)} 条 / 待爬 {r.get('pending', 0)} 条")
    print(f"总计爬取: {total_crawled} 条")


if __name__ == "__main__":
    main()
