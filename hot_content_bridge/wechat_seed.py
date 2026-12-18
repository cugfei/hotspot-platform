# coding=utf-8
"""把 we-mp-rss 已抓取的微信正文（原始 HTML）写入 ``article_contents``
（platform_id=wechat），从而真正打通 ``build_wechat_detail_body`` 的
「热点平台优先」热路径。

设计：微信公众号文章**完整保留其原始 HTML 格式**，不再转平台 markdown、
不再截断文末。热点库以 ``markdown`` 字段承载原始正文 HTML，
``build_wechat_detail_body`` 渲染时仅做安全净化（保留结构与样式）。

正常情况下由 ``hot_content_bridge.article_crawler`` 抓取并写入
（platform_id=wechat）；本模块在抓取尚未部署 / 失败回退时，把 we-mp-rss
的原文直接写入热点库，保证热路径始终有保真数据。
"""
from __future__ import annotations

import os
import sqlite3
from typing import Iterable, Optional

from hot_content_bridge.config import BridgeConfig
from hot_content_bridge.models import CrawlOutcome
from hot_content_bridge.storage import content_sha256, upsert_crawl_result

_RSS_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "we-mp-rss",
    "data",
    "db.db",
)


def _iter_rss_articles(conn: sqlite3.Connection, mp_id: Optional[str], limit: Optional[int],
                       require_content: bool = True, exclude_url_norms: set | None = None):
    """从 we-mp-rss 读取文章。

    Args:
        conn: SQLite 连接
        mp_id: 公众号 ID 过滤
        limit: 限制条数
        require_content: 是否只返回有正文的文章
        exclude_url_norms: 已存在于热点库的 url_norm 集合，匹配的条目跳过（增量同步）
    """
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    if mp_id:
        # 容错：feed.url 可能是纯数字 id 或带 MP_WXS_ 前缀，we-mp-rss 内部统一加前缀存储
        if require_content:
            cur.execute(
                "SELECT id, title, url, content FROM articles "
                "WHERE (mp_id=? OR mp_id LIKE ?) AND content IS NOT NULL AND content!='' "
                "ORDER BY id",
                (mp_id, f"%{mp_id}%"),
            )
        else:
            # 补抓模式：也包含无正文的文章
            cur.execute(
                "SELECT id, title, url, COALESCE(content,'') as content FROM articles "
                "WHERE (mp_id=? OR mp_id LIKE ?) ORDER BY id",
                (mp_id, f"%{mp_id}%"),
            )
    else:
        if require_content:
            cur.execute(
                "SELECT id, title, url, content FROM articles "
                "WHERE content IS NOT NULL AND content!='' ORDER BY id"
            )
        else:
            cur.execute(
                "SELECT id, title, url, COALESCE(content,'') as content FROM articles ORDER BY id"
            )
    rows = cur.fetchall()
    if limit is not None:
        rows = rows[:limit]
    excluded = exclude_url_norms or set()
    # 增量去重：已存在的跳过
    if excluded:
        rows = [r for r in rows if r["url"] and r["url"] not in excluded]
    return rows


def seed_wechat_from_rss(
    cfg: Optional[BridgeConfig] = None,
    mp_id: Optional[str] = None,
    limit: Optional[int] = None,
    rss_db_path: str = _RSS_DB_PATH,
    exclude_url_norms: set | None = None,
) -> int:
    """将 we-mp-rss 中的微信文章转写为哨兵 markdown 并写入热点平台库。

    返回成功写入的文章数量（幂等：相同 url_norm 走 UPSERT 更新）。

    Args:
        cfg: 桥接配置
        mp_id: 仅同步指定公众号
        limit: 限制写入条数
        rss_db_path: we-mp-rss 库路径
        exclude_url_norms: 已存在于热点库的 url_norm 集合，用于增量去重
    """
    if not os.path.exists(rss_db_path):
        raise FileNotFoundError(f"we-mp-rss 库不存在: {rss_db_path}")
    cfg = cfg or BridgeConfig.load()
    conn = sqlite3.connect(rss_db_path)
    try:
        rows = _iter_rss_articles(conn, mp_id, limit, require_content=True,
                                  exclude_url_norms=exclude_url_norms)
    finally:
        conn.close()

    written = 0
    for r in rows:
        url = r["url"]
        content = r["content"]
        if not url or not content:
            continue
        # 微信公众号文章：完整保留原始 HTML（热点库 markdown 字段直接存放正文 HTML）；
        # 渲染时仅做安全净化，不再转 markdown / 截断文末。
        body_html = content
        outcome = CrawlOutcome(
            url_norm=url,
            news_item_id=0,
            platform_id="wechat",
            title_snapshot=r["title"] or "",
            status="success",
            http_status=200,
            markdown=body_html,
            extracted_title=r["title"] or "",
            error="",
            content_sha256=content_sha256(body_html),
        )
        upsert_crawl_result(cfg, outcome)
        written += 1
    return written


def seed_wechat_missing_content(
    cfg: Optional[BridgeConfig] = None,
    rss_db_path: str = _RSS_DB_PATH,
) -> int:
    """补抓 we-mp-rss 中无正文（content 为空）的文章到热点库。

    对每篇无正文文章尝试用 crawl4ai 抓取正文；成功则写入热点库，
    失败则记 error 状态但不阻塞其他文章。用于修复历史积压的无正文文章。
    """
    import asyncio
    from hot_content_bridge.article_crawler import PendingArticle, crawl_pending_batch
    from hot_content_bridge.rate_limit import build_rate_limiter

    if not os.path.exists(rss_db_path):
        raise FileNotFoundError(f"we-mp-rss 库不存在: {rss_db_path}")
    cfg = cfg or BridgeConfig.load()

    # 收集所有无正文文章
    conn = sqlite3.connect(rss_db_path)
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT id, title, url, COALESCE(content,'') as content FROM articles "
            "WHERE content IS NULL OR content = '' ORDER BY id"
        )
        missing_rows = cur.fetchall()
    finally:
        conn.close()

    if not missing_rows:
        logger.info("we-mp-rss 无需补抓的无正文文章")
        return 0

    logger.info("we-mp-rss 发现 %d 篇无正文文章，开始补抓...", len(missing_rows))

    # 构造待爬取列表
    crawl_list: list[PendingArticle] = []
    for r in missing_rows:
        url = r["url"]
        if not url:
            continue
        crawl_list.append(
            PendingArticle(
                news_item_id=abs(hash(url)) % (10**15),
                url=url,
                url_norm=url,
                platform_id="wechat",
                title=r["title"] or "",
                rank=0,
                hot_summary="",
            )
        )

    if not crawl_list:
        return 0

    rate = build_rate_limiter(cfg)
    try:
        outcomes = asyncio.run(crawl_pending_batch(cfg, crawl_list, rate))
    except Exception:
        logger.exception("补抓无正文文章批量爬取失败")
        return 0

    by_url_norm = {o.url_norm: o for o in outcomes}
    count = 0
    for r in missing_rows:
        url = r["url"]
        if not url:
            continue
        out = by_url_norm.get(url)
        if out and out.status == "success":
            # 用爬到的正文写入热点库
            body_html = out.markdown
            outcome = CrawlOutcome(
                url_norm=url,
                news_item_id=0,
                platform_id="wechat",
                title_snapshot=r["title"] or "",
                status="success",
                http_status=200,
                markdown=body_html,
                extracted_title=r["title"] or "",
                error="",
                content_sha256=content_sha256(body_html),
            )
            try:
                upsert_crawl_result(cfg, outcome)
                count += 1
            except Exception:
                logger.warning("补抓结果写入热点库失败(id=%s): ", r["id"], exc_info=True)
        else:
            # 失败的也写入热点库（status=error），便于前端展示和后续重试
            err_msg = (out.error if out else "no outcome")[:2000]
            try:
                outcome = CrawlOutcome(
                    url_norm=url,
                    news_item_id=abs(hash(url)) % (10**15),
                    platform_id="wechat",
                    title_snapshot=r["title"] or "",
                    status="error",
                    http_status=None,
                    markdown="",
                    extracted_title=r["title"] or "",
                    error=err_msg,
                    content_sha256="",
                )
                upsert_crawl_result(cfg, outcome)
            except Exception:
                pass

    logger.info("补抓完成：共 %d 篇无正文文章，成功 %d 篇", len(missing_rows), count)
    return count


def main(argv: Optional[Iterable[str]] = None) -> int:
    import argparse

    p = argparse.ArgumentParser(description="将 we-mp-rss 微信正文写入热点平台库（热路径落地）")
    p.add_argument("--mp-id", help="仅同步指定公众号 mp_id")
    p.add_argument("--limit", type=int, help="限制写入条数（调试用）")
    p.add_argument("--rss-db", default=_RSS_DB_PATH, help="we-mp-rss 库路径")
    p.add_argument("--recatch", action="store_true", help="补抓无正文文章（has_content=0）到热点库")
    args = p.parse_args(list(argv) if argv is not None else None)

    if args.recatch:
        n = seed_wechat_missing_content(rss_db_path=args.rss_db)
        print(f"补抓无正文文章完成，成功 {n} 篇")
    else:
        n = seed_wechat_from_rss(mp_id=args.mp_id, limit=args.limit, rss_db_path=args.rss_db)
        print(f"已写入热点平台库（platform_id=wechat）文章数: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
