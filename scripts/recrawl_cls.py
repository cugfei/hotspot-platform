# coding=utf-8
"""
全量重抓财联社 (cls-hot) 文章并覆盖旧记录。

修复背景：cls-hot.yaml 旧配置用 `primary_target: ".detail-content, ..."` 逗号串，
被 article_crawler._run_config 变成 target_elements=[逗号串]，crawl4ai 把它当「一个
组合选择器」命中包住整页（正文 + 评论区 + 相关文章 + 关联话题）的外层容器，导致正文被
评论墙/相关推荐污染（"我要评论/反馈意见/关联话题/有声早报/评论" 等噪声）。
已改为 nowcoder 同款写法：target_elements 用真正的 YAML 列表，只精准抓正文容器。

用法:
    uv run python scripts/recrawl_cls.py --status
    uv run python scripts/recrawl_cls.py --limit 2
    uv run python scripts/recrawl_cls.py --date 2026-07-17
    uv run python scripts/recrawl_cls.py --date 2026-07-17 --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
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

PLATFORM = "cls-hot"
HEADING_RE = re.compile(r"(^|\n)\s*#{1,6}\s+\S")
# 财联社正文噪声标记（整页退化时才会出现）
NOISE_MARKERS = ("我要评论", "反馈意见", "关联话题", "有声早报", "都撤退了吧", "阅36")
RETRIES = 3


def looks_clean(md: str) -> Tuple[bool, str]:
    if not md or len(md.strip()) < 50:
        return False, f"too short/empty ({len(md or '')})"
    hits = [m for m in NOISE_MARKERS if m in md]
    if hits:
        return False, f"noise markers: {hits}"
    return True, "ok"


def iter_news_dbs(cfg) -> List[Path]:
    news_dir = Path(cfg.data_dir) / "news"
    return sorted(news_dir.glob("*.db")) if news_dir.exists() else []


def collect_all(cfg, only_date: str = "") -> Dict[str, List[str]]:
    by_date: Dict[str, List[str]] = {}
    for db in iter_news_dbs(cfg):
        date = db.stem
        if only_date and date != only_date:
            continue
        try:
            conn = sqlite3.connect(str(db))
            rows = conn.execute(
                "SELECT url_norm FROM article_contents "
                f"WHERE platform_id='{PLATFORM}' AND status='success'"
            ).fetchall()
            conn.close()
        except Exception as e:
            logger.warning("读取 %s 失败: %s", db, e)
            continue
        for (u,) in rows:
            by_date.setdefault(date, []).append(u)
    return by_date


async def run(cfg, limit: int = 0, dry_run: bool = False, only_date: str = "") -> Tuple[int, int, int]:
    from hot_content_bridge.models import PendingArticle
    from hot_content_bridge.article_crawler import crawl_pending_batch, upsert_crawl_result as _orig
    from hot_content_bridge import article_crawler as _ac
    from hot_content_bridge.rate_limit import build_rate_limiter

    by_date = collect_all(cfg, only_date=only_date)
    total = sum(len(v) for v in by_date.values())
    if total == 0:
        logger.info("没有 %s 文章可重抓", PLATFORM)
        return 0, 0, 0

    logger.info("共 %d 篇 %s 文章待重抓，分布在 %d 个日期", total, PLATFORM, len(by_date))
    rate = build_rate_limiter(cfg)

    scanned = updated = skipped = 0
    captured: Dict[str, object] = {}

    for date, urls in by_date.items():
        if limit and scanned >= limit:
            break
        batch = urls[: max(0, limit - scanned)] if limit else urls
        scanned += len(batch)
        logger.info("== 重抓日期 %s: %d 篇 ==", date, len(batch))

        def _hook(cfg2, outcome, _date=date, _orig=_orig):
            captured['status'] = outcome.status
            captured['md'] = outcome.markdown or ''
            captured['url'] = outcome.url_norm
            if not dry_run:
                return _orig(cfg2, outcome, date=_date)
            return None

        for u in batch:
            pend = PendingArticle(
                news_item_id=0, url=u, url_norm=u, platform_id=PLATFORM,
                title="", rank=0, hot_summary=None,
            )
            ok_md = None
            last_reason = ""
            for attempt in range(1, RETRIES + 1):
                captured.clear()
                _ac.upsert_crawl_result = _hook
                try:
                    await crawl_pending_batch(cfg, [pend], rate)
                finally:
                    _ac.upsert_crawl_result = _orig
                md = captured.get('md', '')
                status = captured.get('status')
                if status == "success":
                    ok, reason = looks_clean(md)
                    if ok:
                        ok_md = md
                        break
                    last_reason = reason
                else:
                    last_reason = f"status={status}"
                logger.info("    [重试 %d/%d] %s -> %s", attempt, RETRIES, u.split('/')[-1], last_reason)

            if ok_md is not None:
                if dry_run:
                    logger.info("    [将更新] %s len=%d", u.split('/')[-1], len(ok_md))
                else:
                    logger.info("    [更新] %s len=%d", u.split('/')[-1], len(ok_md))
                updated += 1
            else:
                logger.warning("    [跳过] %s 全部重试失败: %s", u.split('/')[-1], last_reason)
                skipped += 1

    return total, updated, skipped


def main():
    parser = argparse.ArgumentParser(description=f"全量重抓 {PLATFORM} 并覆盖旧记录")
    parser.add_argument("--status", action="store_true", help="仅统计")
    parser.add_argument("--limit", type=int, default=0, help="最多重抓篇数（0=全部）")
    parser.add_argument("--dry-run", action="store_true", help="模拟，不写库")
    parser.add_argument("--date", type=str, default="", help="只重抓指定日期库")
    args = parser.parse_args()

    from hot_content_bridge.config import BridgeConfig
    cfg = BridgeConfig.load()

    if args.status:
        by_date = collect_all(cfg, only_date=args.date)
        total = sum(len(v) for v in by_date.values())
        print(f"\n日期            {PLATFORM} 文章数")
        print("-" * 36)
        for d, v in sorted(by_date.items()):
            print(f"  {d}   {len(v):>6}")
        print(f"\n合计: {total} 篇")
        return

    total, updated, skipped = asyncio.run(run(cfg, limit=args.limit, dry_run=args.dry_run, only_date=args.date))
    print(f"\n重抓完成: 扫描 {total} 篇，成功覆盖 {updated} 篇，跳过 {skipped} 篇")


if __name__ == "__main__":
    main()
