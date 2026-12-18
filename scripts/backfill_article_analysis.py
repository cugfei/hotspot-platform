# coding=utf-8
"""一次性批量回填：对当前全部热榜文章跑 AI 分析并暖缓存。

使用场景：
- 首次部署后让"打开任意文章秒开"立即生效；
- 调整分析配置后批量刷新缓存。

用法：
    uv run python scripts/backfill_article_analysis.py [--limit N] [--date YYYY-MM-DD] [--config path]
"""

from __future__ import annotations

import argparse
import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("backfill_analysis")


def main() -> None:
    parser = argparse.ArgumentParser(description="批量回填热榜文章 AI 分析缓存")
    parser.add_argument("--limit", type=int, default=0, help="最多分析条数（0=全部）")
    parser.add_argument("--date", type=str, default=None, help="指定日期 YYYY-MM-DD（默认当天）")
    parser.add_argument("--config", type=str, default=None, help="hot_content_bridge/config.yaml 路径")
    args = parser.parse_args()

    from pathlib import Path

    from hot_content_bridge.analysis_runner import run_analysis_step
    from hot_content_bridge.config import BridgeConfig

    cfg_path = Path(args.config) if args.config else None
    cfg = BridgeConfig.load(path=cfg_path)

    logger.info("开始批量回填热榜文章 AI 分析（concurrency=%d）...", cfg.analysis.concurrency)
    newly, hit = run_analysis_step(cfg, limit=args.limit, date=args.date)

    logger.info(
        "回填完成：新分析=%d 命中缓存=%d（命中说明这些文章此前已分析过）",
        newly, hit,
    )


if __name__ == "__main__":
    main()
