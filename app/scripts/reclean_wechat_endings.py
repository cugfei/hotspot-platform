# coding=utf-8
"""批量重清洗热点库中微信公众号(wechat)旧正文，去除文末/文首广告与无用文本。

背景：微信文章详情接口已统一为「保留 we-mp-rss 原始 HTML + HTML 级广告清扫」
（见 app/utils/wechat_html.py 的 truncate_wechat_ending）。we-mp-rss 当前共存约
365 篇微信文章（articles 表），点开时 get_wechat_article_detail 会实时拉取其原始
content_html 走清扫，根本不读热点库旧 markdown——因此这 365 篇在展示层已被新逻辑
覆盖，无需本脚本回写。

热点库 article_contents 中 wechat 记录按「入库日」分 51 个日期库累积，行数约 5939，
但其中 url_norm 唯一仅约 350 个（同一篇文章可能被多天管线写入不同日期库，导致行数
虚高）。这 350 个唯一 url 全部存在于 we-mp-rss 现存 365 篇内，即「仅在热点库、we-mp-rss
已不可达」的纯兜底旧文为 0 篇。综上：当前所有微信文章均已实时覆盖，本脚本默认不扫描
5939 行，仅以 we-mp-rss 现存 url 为白名单（--only-wemp，默认开）处理，作为「未来
we-mp-rss 文章被删、退化走热点库兜底」时的保险重清洗工具。

清洗策略（复用 app.utils.wechat_html）：
    clean = sanitize_keep_style(truncate_wechat_ending(raw))

- 优先源 raw：尝试用 we-mp-rss 按 url 重新获取原始 content（保真）；不可达时回退
  热点库现有 markdown 重扫。
- 仅当清洗后内容与原文差异（长度/sha）变化时才 upsert 回写，避免无谓写库、扰动
  updated_at。
- 分批：按日期库(news/{date}.db)逐库处理，每库内逐行读取与回写，不一次性加载全部
  正文，控制内存占用。

用法：
    python app/scripts/reclean_wechat_endings.py --status
    python app/scripts/reclean_wechat_endings.py --limit 10 --dry-run
    python app/scripts/reclean_wechat_endings.py --date 2026-08-27
    python app/scripts/reclean_wechat_endings.py --limit 50
    python app/scripts/reclean_wechat_endings.py --all   # 不限白名单，扫全部热点库 wechat 行
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(project_root))

logging = __import__("logging")
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

PLATFORM = "wechat"


def _load_cleaner():
    """延迟导入清洗函数与配置，避免脚本在无依赖环境下启动即报错。"""
    from app.utils.wechat_html import sanitize_keep_style, truncate_wechat_ending
    from hot_content_bridge.config import BridgeConfig
    from hot_content_bridge.storage import upsert_crawl_result, content_sha256
    from hot_content_bridge.models import CrawlOutcome
    return sanitize_keep_style, truncate_wechat_ending, BridgeConfig, upsert_crawl_result, content_sha256, CrawlOutcome


def iter_news_dbs(cfg) -> list:
    news_dir = Path(cfg.data_dir) / "news"
    return sorted(news_dir.glob("*.db")) if news_dir.exists() else []


def _wemp_urls() -> set:
    """返回 we-mp-rss 当前 articles 表中的所有 url（真实微信文章范围，约 365 篇）。

    直接定位 we-mp-rss 的 sqlite 文件读取，避免加载整个包带来副作用。可用时返回 url
    集合；不可用（如文件缺失）时返回空集合，调用方据此按 only_wemp 决定行为。
    """
    # 直接定位 we-mp-rss 的 sqlite 文件并读取，避免加载整个包
    candidates = [
        project_root / "we-mp-rss" / "data" / "db.db",
    ]
    for p in candidates:
        if p.exists():
            try:
                conn = sqlite3.connect(str(p))
                urls = {r[0] for r in conn.execute("SELECT url FROM articles WHERE url IS NOT NULL")}
                conn.close()
                return urls
            except Exception as e:  # noqa: BLE001
                logger.warning("读取 we-mp-rss %s 失败: %s", p, e)
    return set()


def collect_all(cfg, only_date: str = "", only_wemp: bool = True) -> dict:
    """按日期库收集 wechat 文章的 (url_norm, markdown) 列表。

    only_wemp=True 时，仅保留 url_norm 同时存在于 we-mp-rss 当前 articles 表的文章
    （即用户确认的真实微信文章范围，约 365 篇），避免误扫跨日期库重复计数的 5939 行。
    """
    whitelist = _wemp_urls() if only_wemp else set()
    by_date: dict = {}
    for db in iter_news_dbs(cfg):
        date = db.stem
        if only_date and date != only_date:
            continue
        try:
            conn = sqlite3.connect(str(db))
            rows = conn.execute(
                "SELECT url_norm, markdown, title_snapshot, status FROM article_contents "
                f"WHERE platform_id='{PLATFORM}'"
            ).fetchall()
            conn.close()
        except Exception as e:  # noqa: BLE001
            logger.warning("读取 %s 失败: %s", db, e)
            continue
        for url_norm, markdown, title, status in rows:
            if only_wemp and whitelist and url_norm not in whitelist:
                continue
            by_date.setdefault(date, []).append(
                {"url_norm": url_norm, "markdown": markdown or "", "title": title or "", "status": status}
            )
    return by_date


def _try_fetch_raw_content(url_norm: str):
    """尝试从 we-mp-rss 获取原始 HTML content（保真优先）。

    注意：we-mp-rss 的 get_articles 不支持按 url 过滤、get_article 需 article_id，
    而热点库存的是 url_norm（非 we-mp-rss 的 article_id），无法直接映射。因此本函数
    当前返回 None，重清洗统一基于热点库已有 markdown 重扫（去广告/无用文本）。
    新文章的保真原 HTML 由详情接口实时从 we-mp-rss 拉取（见 wechat.py 统一路径）。

    若后续需要完全保真旧文，可在此扩展：先按 url_norm 在 we-mp-rss 列表里分页匹配
    url 字段，命中后再取 content。
    """
    return None


def run(cfg, limit: int = 0, dry_run: bool = False, only_date: str = "", only_wemp: bool = True) -> tuple:
    sanitize_keep_style, truncate_wechat_ending, _cfg, upsert_crawl_result, content_sha256, CrawlOutcome = _load_cleaner()

    by_date = collect_all(cfg, only_date=only_date, only_wemp=only_wemp)
    total = sum(len(v) for v in by_date.values())
    if total == 0:
        logger.info("没有 %s 文章可重清洗", PLATFORM)
        return 0, 0, 0

    scope = "we-mp-rss现存范围(白名单)" if only_wemp else "热点库全部 wechat 行"
    logger.info("共 %d 篇 %s 文章待重清洗（%s），分布在 %d 个日期库", total, PLATFORM, scope, len(by_date))

    scanned = updated = skipped = 0

    for date, items in by_date.items():
        if limit and scanned >= limit:
            break
        batch = items[: max(0, limit - scanned)] if limit else items
        scanned += len(batch)
        logger.info("== 重清洗日期库 %s: %d 篇 ==", date, len(batch))

        for it in batch:
            url_norm = it["url_norm"]
            # 1) 优先原始 HTML；不可达则回退热点库现有 markdown
            raw = _try_fetch_raw_content(url_norm)
            if not raw or not raw.strip():
                raw = it["markdown"]
            if not raw or not raw.strip():
                skipped += 1
                continue

            try:
                cleaned = sanitize_keep_style(truncate_wechat_ending(raw))
            except Exception as e:  # noqa: BLE001
                logger.warning("    [跳过] %s 清洗异常: %s", url_norm, e)
                skipped += 1
                continue

            old_sha = content_sha256(it["markdown"] or "")
            new_sha = content_sha256(cleaned)
            if new_sha == old_sha:
                # 清洗后无变化（已是干净内容），不写库
                continue

            if dry_run:
                logger.info("    [将更新] %s old=%d new=%d", url_norm[-24:], len(it["markdown"] or ""), len(cleaned))
                updated += 1
                continue

            try:
                outcome = CrawlOutcome(
                    url_norm=url_norm,
                    news_item_id=0,
                    platform_id=PLATFORM,
                    title_snapshot=it["title"],
                    status=it["status"] or "success",
                    http_status=200,
                    markdown=cleaned,
                    extracted_title=it["title"],
                    error="",
                    content_sha256=new_sha,
                )
                upsert_crawl_result(cfg, outcome, date=date)
                updated += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("    [跳过] %s 回写失败: %s", url_norm, e)
                skipped += 1

    return total, updated, skipped


def main():
    parser = argparse.ArgumentParser(description=f"批量重清洗热点库 {PLATFORM} 旧正文（去广告/无用文本）")
    parser.add_argument("--status", action="store_true", help="仅统计各日期库文章数")
    parser.add_argument("--limit", type=int, default=0, help="最多处理篇数（0=全部）")
    parser.add_argument("--dry-run", action="store_true", help="模拟，不写库")
    parser.add_argument("--date", type=str, default="", help="只处理指定日期库")
    parser.add_argument("--all", dest="only_wemp", action="store_false",
                        default=True, help="不限白名单，扫全部热点库 wechat 行（默认仅 we-mp-rss 现存范围）")
    args = parser.parse_args()

    from hot_content_bridge.config import BridgeConfig
    cfg = BridgeConfig.load()

    if args.status:
        by_date = collect_all(cfg, only_date=args.date, only_wemp=args.only_wemp)
        total = sum(len(v) for v in by_date.values())
        print(f"\n日期            {PLATFORM} 文章数")
        print("-" * 36)
        for d, v in sorted(by_date.items()):
            print(f"  {d}   {len(v):>6}")
        print(f"\n合计: {total} 篇")
        return

    total, updated, skipped = run(cfg, limit=args.limit, dry_run=args.dry_run, only_date=args.date, only_wemp=args.only_wemp)
    print(f"\n重清洗完成: 扫描 {total} 篇，更新 {updated} 篇，跳过 {skipped} 篇")


if __name__ == "__main__":
    main()
