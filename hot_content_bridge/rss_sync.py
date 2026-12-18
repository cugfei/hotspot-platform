# coding=utf-8
"""RSS 同步守护进程：轻量轮询 + 条件 GET + 增量去重 + crawl4ai 爬正文入库。

设计要点：
- RSS 无服务端推送，近实时只能靠高频轮询；本守护进程独立短间隔轮询（默认 300s，
  可配到 60s），与重型 PipelineDaemon 解耦。
- 条件 GET：携带 If-None-Match(ETag) / If-Modified-Since，服务端返回 304 时直接跳过解析，
  将每轮带宽/CPU 降到最低。
- 按 (feed_id, guid) 去重（DB 唯一约束 + 内存集合），仅「新条目」进入 crawl4ai 队列爬正文，
  昂贵爬取与廉价轮询分离。
- source_type='wechat' 时复用既有 we-mp-rss 链路（WempRSSClient.sync_mp_content）。
- 每轮 best-effort 触发 maybe_trigger_kb_import() 增量灌 Qdrant（复用既有冷却防并发）。
"""
from __future__ import annotations

import asyncio
import logging
import threading
from datetime import date, datetime
from typing import Dict, List, Optional

import requests
from feedparser import parse as feedparser_parse

from hot_content_bridge.article_crawler import PendingArticle, crawl_pending_batch
from hot_content_bridge.config import BridgeConfig, RssSyncDaemonSettings
from hot_content_bridge.rate_limit import build_rate_limiter
from hot_content_bridge.run_lock import run_lock

from app.core.database import get_session_factory
from app.models import RssArticle, RssFeed
from app.services.kb_import import maybe_trigger_kb_import

logger = logging.getLogger(__name__)

_INSTANCE: Optional["RSSSyncDaemon"] = None


def set_rss_daemon(d: "RSSSyncDaemon") -> None:
    global _INSTANCE
    _INSTANCE = d


def get_rss_daemon() -> Optional["RSSSyncDaemon"]:
    return _INSTANCE


def _to_datetime(value) -> Optional[datetime]:
    """将 feedparser 的多种时间表示统一为 datetime。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime(value.year, value.month, value.day)
    # time.struct_time (feedparser 的 published_parsed / updated_parsed)
    if hasattr(value, "tm_year"):
        try:
            return datetime(*value[:6])
        except Exception:
            return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


class RSSSyncDaemon:
    """独立线程运行的 RSS 同步守护进程。"""

    def __init__(self, cfg: BridgeConfig, settings: RssSyncDaemonSettings):
        self.cfg = cfg
        self.settings = settings
        self._stop = threading.Event()
        self._trigger = threading.Event()
        self._running = False

    # ---------------- 生命周期 ----------------
    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, name="RSSSyncDaemon", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()
        self._trigger.set()

    def trigger_once(self) -> None:
        """外部手动触发一轮（非阻塞）。"""
        self._trigger.set()

    def run_forever(self) -> None:
        self._running = True
        if self.settings.initial_delay_seconds > 0:
            self._stop.wait(self.settings.initial_delay_seconds)
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception:
                logger.exception("RSS 同步一轮执行异常")
            # 清空手动触发标记，按间隔等待；期间可被手动触发或停止唤醒
            self._trigger.clear()
            self._stop.wait(self.settings.rss_poll_interval_seconds)
        self._running = False
        logger.info("RSSSyncDaemon 已停止")

    # ---------------- 核心 ----------------
    def poll_once(self) -> int:
        """执行一轮同步，返回本轮新增文章数。"""
        session_factory = get_session_factory()
        db = session_factory()
        try:
            feeds = db.query(RssFeed).filter(RssFeed.enabled.is_(True)).all()
            if not feeds:
                logger.debug("RSSSyncDaemon: 无启用源")
            else:
                new_total = 0
                rate = build_rate_limiter(self.cfg)
                for feed in feeds:
                    try:
                        new_total += self._sync_feed(db, feed, rate)
                    except Exception:
                        logger.exception("RSS 同步源失败: %s", feed.url)
                        feed.status = "error"
                        feed.error_msg = "同步失败（详见服务端日志）"
                    # 每个源处理完立即提交并释放写锁：_sync_http 内的阻塞网络请求
                    # （requests.get timeout=30）耗时较长，若此时会话仍持有未提交写，
                    # 会长时间占用 SQLite 写锁，导致登录等用户请求 UPDATE users 时
                    # 报 "database is locked"。逐源提交可避免跨网络请求持有事务。
                    db.commit()
                if new_total > 0:
                    logger.info("RSS 同步本轮新增 %d 条文章", new_total)
                    try:
                        maybe_trigger_kb_import()
                    except Exception:
                        logger.warning("RSS 同步后触发 KB 导入失败（可忽略，定时调度会兜底）", exc_info=True)

            # 微信热路径：直接扫 we-mp-rss 文章库，把有正文的微信文章全量灌入热点平台库
            # （platform_id=wechat）。不依赖 app 侧 RssFeed(source_type='wechat') 列表
            # （该列表为空，微信走独立的 wechat_feeds 表），确保 29 号之后新抓的微信文章
            # 也能走 build_wechat_detail_body 的「热点平台优先」保真渲染路径。
            # 注意：必须放在「feeds 为空则跳过」判断之外，否则纯微信用户（无任何 HTTP RSS
            # 源）场景下 seed 永远不执行，故障原样复现。
            self._sync_wechat_seed_all()
            return new_total if feeds else 0
        finally:
            db.close()

    def _sync_feed(self, db, feed: RssFeed, rate) -> int:
        if feed.source_type == "wechat":
            return self._sync_wechat(db, feed)
        return self._sync_http(db, feed, rate)

    def _sync_wechat(self, db, feed: RssFeed) -> int:
        """复用既有 we-mp-rss 链路（url 字段存放 we-mp-rss 的 feed id）。"""
        from app.integrations.wemp_rss_client import WempRSSClient

        client = WempRSSClient()
        client.sync_mp_content(mp_id=feed.url)
        feed.last_fetch_at = datetime.utcnow()
        feed.status = "ok"
        feed.error_msg = None
        # 公众号正文由 WeChatArticle 覆盖，不重复写入 RssArticle
        return 0

    def _sync_wechat_seed_all(self) -> None:
        """增量把 we-mp-rss 中有正文的微信文章灌入热点平台库（platform_id=wechat）。

        对齐 7-28 成功路径：直接扫 we-mp-rss 的 articles 表，不依赖 app 侧
        RssFeed(source_type='wechat') 列表（该列表为空，微信走独立的 wechat_feeds
        表，导致旧的 _sync_wechat 分支从不触发 seed）。seed 按 url_norm UPSERT，幂等，
        可重复执行。失败记 error 而非静默 warning，便于运维发现。

        增量同步（修复原全量跳过 bug）：
        - 原逻辑用 already_crawled_url_norms() 查询「所有平台」的成功记录，
          导致只要当天有任何 RSS 抓取成功就跳过 wechat 全量 seed，当天新抓的
          微信文章一整天不同步。
        - 修复后改用 already_crawled_wechat_url_norms() 仅查询 wechat 平台
          已有记录，并传入 seed 函数做增量去重：仅补齐热点库中缺失的 url_norm，
          当天新文章也能同步进去。
        """
        from hot_content_bridge.storage import already_crawled_wechat_url_norms
        from hot_content_bridge.wechat_seed import seed_wechat_from_rss

        # 仅查询 wechat 平台已有记录，避免被 rss/juejin 等其他平台成功记录误跳过
        existing_wechat_norms = already_crawled_wechat_url_norms(self.cfg)
        try:
            seeded = seed_wechat_from_rss(cfg=self.cfg, exclude_url_norms=existing_wechat_norms)
            if seeded:
                logger.info("热路径(wechat)增量写入热点平台库 %d 篇（已存在 %d 篇跳过）", seeded, len(existing_wechat_norms))
        except Exception:  # pragma: no cover - 热路径写入失败应可见
            logger.exception("热路径(wechat)增量写入热点平台库失败")

    def _sync_http(self, db, feed: RssFeed, rate) -> int:
        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; HotspotRSSBot/1.0)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        }
        if feed.last_etag:
            headers["If-None-Match"] = feed.last_etag
        if feed.last_modified:
            headers["If-Modified-Since"] = feed.last_modified

        resp = requests.get(feed.url, headers=headers, timeout=30)
        if resp.status_code == 304:
            logger.debug("RSS 304 未变更，跳过: %s", feed.url)
            feed.last_fetch_at = datetime.utcnow()
            feed.status = "ok"
            feed.error_msg = None
            return 0
        resp.raise_for_status()

        feed.last_etag = resp.headers.get("ETag")
        feed.last_modified = resp.headers.get("Last-Modified")
        feed.last_fetch_at = datetime.utcnow()
        feed.status = "ok"
        feed.error_msg = None

        parsed = feedparser_parse(resp.content)
        entries = parsed.entries or []
        now = datetime.utcnow()
        max_age = feed.max_age_days

        existing = {
            r.guid
            for r in db.query(RssArticle.guid).filter(RssArticle.feed_id == feed.id).all()
        }
        seen = set(existing)

        pending_articles: List[RssArticle] = []
        for entry in entries:
            guid = entry.get("id") or entry.get("guid") or entry.get("link") or entry.get("title")
            if not guid or guid in seen:
                continue
            link = entry.get("link", "") or ""
            if not link:
                continue
            seen.add(guid)
            title = (entry.get("title", "") or "").strip()
            summary = entry.get("summary", "") or ""
            published = _to_datetime(
                entry.get("published_parsed")
                or entry.get("updated_parsed")
                or entry.get("published")
                or entry.get("updated")
            )
            author = entry.get("author", "") or ""
            if max_age and published:
                try:
                    if (now - published).days > max_age:
                        continue
                except Exception:
                    pass
            pending_articles.append(
                RssArticle(
                    feed_id=feed.id,
                    guid=guid,
                    title=title[:500],
                    url=link,
                    summary=summary,
                    author=author[:200] if author else None,
                    publish_time=published,
                    crawl_status="pending",
                )
            )
            if len(pending_articles) >= self.settings.crawl_limit_per_run:
                break

        if not pending_articles:
            return 0

        db.add_all(pending_articles)
        db.commit()

        if self.settings.crawl_after_poll:
            self._crawl_new_articles(db, pending_articles, rate)
        return len(pending_articles)

    def _crawl_new_articles(self, db, articles: List[RssArticle], rate) -> None:
        """用 crawl4ai 爬取新条目的正文并回填。"""
        crawl_list: List[PendingArticle] = []
        id_map: Dict[int, RssArticle] = {}
        for art in articles:
            nid = abs(hash(art.guid)) % (10 ** 15)
            id_map[nid] = art
            crawl_list.append(
                PendingArticle(
                    news_item_id=nid,
                    url=art.url,
                    url_norm=art.url,
                    platform_id="rss",
                    title=art.title,
                    rank=0,
                    hot_summary=art.summary or "",
                )
            )
        # 与热榜管道共用同一把全局锁：避免 RSS(5分钟) 与 pipeline(6小时)
        # 同时驱动 Playwright 导致 CPU 叠加打满。抢不到锁直接跳过，条目保持
        # pending 等待下一轮，不排队堆积。
        pd = self.cfg.pipeline_daemon
        with run_lock(pd.run_lock_path, enabled=pd.run_lock_enabled) as acquired:
            if not acquired:
                logger.info("已有爬取任务在运行（锁被占用），本轮 RSS 跳过正文爬取")
                return
            try:
                outcomes = asyncio.run(crawl_pending_batch(self.cfg, crawl_list, rate))
            except Exception:
                logger.exception("RSS crawl4ai 爬取失败")
                for art in articles:
                    art.crawl_status = "failed"
                    art.crawl_error = "crawl4ai 爬取异常"
                db.commit()
                return

        by_id = {o.news_item_id: o for o in outcomes}
        for nid, art in id_map.items():
            out = by_id.get(nid)
            if out and out.status == "success":
                art.content = out.markdown
                art.crawl_status = "success"
            else:
                art.crawl_status = "failed"
                art.crawl_error = (out.error if out else "no outcome")[:2000]
        db.commit()
