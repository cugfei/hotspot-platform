# coding=utf-8
"""
回填 IT之家仍含 t.png 占位图的文章正文。

这些文章是「懒加载图片修复」上线前抓取的残留：正文图片被写成
`https://img.ithome.com/images/v2/t.png` 的 1px 占位图，即使图片代理修复后
也只会显示灰块。本脚本对它们重新抓取，用真实图片 URL 覆盖旧 markdown。

仅当重新抓取成功、且新 markdown 不再含 t.png 时才写回，避免把正文覆盖成更差的版本。

用法:
    # 仅统计受影响文章数（不抓取）
    uv run python scripts/backfill_ithome_tpng.py --status

    # 试抓前 2 篇（按日期顺序）验证效果
    uv run python scripts/backfill_ithome_tpng.py --limit 2

    # 全部回填
    uv run python scripts/backfill_ithome_tpng.py
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import logging
import re
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Tuple

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

IMG_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def iter_news_dbs(cfg) -> List[Path]:
    news_dir = Path(cfg.data_dir) / "news"
    if not news_dir.exists():
        return []
    return sorted(news_dir.glob("*.db"))


def find_tpng_articles(cfg) -> Dict[str, List[str]]:
    """返回 {date: [url_norm, ...]}，仅包含 ithome 且 markdown 仍含 t.png 的文章。"""
    by_date: Dict[str, List[str]] = {}
    for db in iter_news_dbs(cfg):
        date = db.stem
        try:
            conn = sqlite3.connect(str(db))
            rows = conn.execute(
                "SELECT url_norm, markdown FROM article_contents "
                "WHERE platform_id='ithome' AND status='success'"
            ).fetchall()
            conn.close()
        except Exception as e:
            logger.warning("读取 %s 失败: %s", db, e)
            continue
        for url_norm, md in rows:
            if not md:
                continue
            imgs = IMG_RE.findall(md)
            if any("t.png" in im for im in imgs):
                by_date.setdefault(date, []).append(url_norm)
    return by_date


def count_tpng(cfg) -> int:
    return sum(len(v) for v in find_tpng_articles(cfg).values())


async def run_backfill(cfg, limit: int = 0) -> Tuple[int, int]:
    from hot_content_bridge.config import BridgeConfig
    from hot_content_bridge.models import PendingArticle
    from hot_content_bridge.article_crawler import crawl_pending_batch
    from hot_content_bridge.article_crawler import upsert_crawl_result as _orig
    from hot_content_bridge import article_crawler as _ac
    from hot_content_bridge.rate_limit import build_rate_limiter

    by_date = find_tpng_articles(cfg)
    total = sum(len(v) for v in by_date.values())
    if total == 0:
        logger.info("没有需要回填的 IT之家文章")
        return 0, 0

    logger.info("共 %d 篇 IT之家文章含 t.png，分布在 %d 个日期", total, len(by_date))

    rate = build_rate_limiter(cfg)
    fixed = 0
    scanned = 0

    for date, urls in by_date.items():
        if limit and scanned >= limit:
            break
        batch = urls[: max(0, limit - scanned)] if limit else urls
        scanned += len(batch)

        pending = [
            PendingArticle(
                news_item_id=0,
                url=u,
                url_norm=u,
                platform_id="ithome",
                title="",
                rank=0,
                hot_summary=None,
            )
            for u in batch
        ]

        # 仅当重新抓取成功且不再含 t.png 时才写回该日期的 DB
        def _guarded_upsert(cfg2, outcome, _date=date, _orig=_orig):
            nonlocal fixed
            if outcome.status != "success":
                logger.warning("  [跳过] %s 抓取失败 status=%s", outcome.url_norm, outcome.status)
                return
            if "t.png" in (outcome.markdown or ""):
                logger.warning("  [跳过] %s 重新抓取后仍含 t.png", outcome.url_norm)
                return
            logger.info("  [更新] %s 已替换为真实图片", outcome.url_norm)
            fixed += 1
            return _orig(cfg2, outcome, date=_date)

        _ac.upsert_crawl_result = _guarded_upsert
        try:
            logger.info("== 回填日期 %s: %d 篇 ==", date, len(batch))
            await crawl_pending_batch(cfg, pending, rate)
        finally:
            _ac.upsert_crawl_result = _orig

    return total, fixed


def main():
    parser = argparse.ArgumentParser(description="回填 IT之家 t.png 占位图文章")
    parser.add_argument("--status", action="store_true", help="仅统计，不抓取")
    parser.add_argument("--limit", type=int, default=0, help="最多回填条数（0=全部）")
    args = parser.parse_args()

    from hot_content_bridge.config import BridgeConfig

    cfg = BridgeConfig.load()

    if args.status:
        by_date = find_tpng_articles(cfg)
        total = sum(len(v) for v in by_date.values())
        print("\n日期            含 t.png 的 IT之家文章数")
        print("-" * 40)
        for date, urls in sorted(by_date.items()):
            print(f"  {date}   {len(urls):>6}")
        print(f"\n合计: {total} 篇")
        return

    total, fixed = asyncio.run(run_backfill(cfg, limit=args.limit))
    print(f"\n回填完成: 扫描 {total} 篇，成功替换 {fixed} 篇")


if __name__ == "__main__":
    main()
