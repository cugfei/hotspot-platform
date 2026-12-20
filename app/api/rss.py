# coding=utf-8
"""RSS 订阅管理 API：CRUD + 批量订阅 + 预设清单 + 手动触发 + 状态/文章查询。"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.api.auth import require_auth
from app.core.permission import require_superuser
from app.models import RssArticle, RssFeed
from hot_content_bridge.rss_sync import get_rss_daemon

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rss", tags=["rss"], dependencies=[Depends(require_auth)])

PRESET_PATH = Path(__file__).resolve().parent.parent / "data" / "preset_rss_feeds.json"


# ---------------- Pydantic ----------------
class RssFeedCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    url: str = Field(..., min_length=1, max_length=1024)
    source_type: str = Field("custom_rss", description="custom_rss | trendradar_rss | wechat")
    max_age_days: Optional[int] = None
    crawl_interval_seconds: int = Field(300, ge=30, le=86400)
    enabled: bool = True
    extra: Optional[dict] = None


class RssFeedUpdate(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    source_type: Optional[str] = None
    max_age_days: Optional[int] = None
    crawl_interval_seconds: Optional[int] = Field(None, ge=30, le=86400)
    enabled: Optional[bool] = None
    extra: Optional[dict] = None


class BulkSubscribeRequest(BaseModel):
    feeds: List[RssFeedCreate]


# ---------------- 序列化 ----------------
def _feed_to_dict(feed: RssFeed) -> dict:
    return {
        "id": feed.id,
        "name": feed.name,
        "url": feed.url,
        "source_type": feed.source_type,
        "max_age_days": feed.max_age_days,
        "crawl_interval_seconds": feed.crawl_interval_seconds,
        "enabled": feed.enabled,
        "status": feed.status,
        "error_msg": feed.error_msg,
        "last_fetch_at": feed.last_fetch_at.isoformat() if feed.last_fetch_at else None,
        "created_at": feed.created_at.isoformat() if feed.created_at else None,
        "extra": feed.extra,
    }


def _article_to_dict(a: RssArticle) -> dict:
    return {
        "id": a.id,
        "feed_id": a.feed_id,
        "guid": a.guid,
        "title": a.title,
        "url": a.url,
        "summary": a.summary,
        "author": a.author,
        "publish_time": a.publish_time.isoformat() if a.publish_time else None,
        "crawl_status": a.crawl_status,
        "crawl_error": a.crawl_error,
        "has_content": bool(a.content),
        "content": a.content,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def _load_presets() -> list:
    if not PRESET_PATH.exists():
        return []
    try:
        with open(PRESET_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        logger.exception("读取 RSS 预设清单失败")
        return []


# ---------------- 预设清单 ----------------
@router.get("/presets")
def list_presets() -> dict:
    """返回内置常见 RSS 预设清单（供批量订阅勾选）。"""
    return {"presets": _load_presets()}


# ---------------- 列表 / 查询 ----------------
@router.get("/feeds")
def list_feeds(
    db: Session = Depends(get_db),
    source_type: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
) -> dict:
    q = db.query(RssFeed)
    if source_type:
        q = q.filter(RssFeed.source_type == source_type)
    if enabled is not None:
        q = q.filter(RssFeed.enabled.is_(enabled))
    feeds = q.order_by(RssFeed.created_at.desc()).all()
    return {"feeds": [_feed_to_dict(f) for f in feeds]}


@router.get("/feeds/{feed_id}/articles")
def list_articles(
    feed_id: str,
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=500),
) -> dict:
    feed = db.query(RssFeed).filter(RssFeed.id == feed_id).first()
    if not feed:
        raise HTTPException(status_code=404, detail="订阅源不存在")
    articles = (
        db.query(RssArticle)
        .filter(RssArticle.feed_id == feed_id)
        .order_by(RssArticle.created_at.desc())
        .limit(limit)
        .all()
    )
    return {"feed": _feed_to_dict(feed), "articles": [_article_to_dict(a) for a in articles]}


@router.get("/articles/{article_id}")
def get_article(article_id: int, db: Session = Depends(get_db)) -> dict:
    """按 id 获取单篇 RSS 文章（含爬取正文 content），供平台内阅读器使用。"""
    a = db.query(RssArticle).filter(RssArticle.id == article_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="文章不存在")
    result = _article_to_dict(a)
    # 附带所属订阅源名称，便于前端展示「来源于哪个 RSS」并随收藏一起保存。
    feed = db.query(RssFeed).filter(RssFeed.id == a.feed_id).first() if a.feed_id else None
    result["feed_name"] = feed.name if feed else None
    return {"article": result}


# ---------------- 创建 / 更新 / 删除 ----------------
@router.post("/feeds", dependencies=[Depends(require_superuser())])
def create_feed(payload: RssFeedCreate, db: Session = Depends(get_db)) -> dict:
    exists = db.query(RssFeed).filter(RssFeed.url == payload.url).first()
    if exists:
        raise HTTPException(status_code=409, detail=f"该 RSS 地址已订阅：{payload.url}")
    feed = RssFeed(
        name=payload.name,
        url=payload.url,
        source_type=payload.source_type,
        max_age_days=payload.max_age_days,
        crawl_interval_seconds=payload.crawl_interval_seconds,
        enabled=payload.enabled,
        extra=payload.extra,
        status="idle",
    )
    db.add(feed)
    db.commit()
    db.refresh(feed)
    return {"feed": _feed_to_dict(feed)}


@router.post("/feeds/bulk", dependencies=[Depends(require_superuser())])
def bulk_subscribe(payload: BulkSubscribeRequest, db: Session = Depends(get_db)) -> dict:
    """批量订阅（典型用于勾选预设后提交）。按 url 去重，已存在的跳过。"""
    created, skipped = [], []
    for item in payload.feeds:
        exists = db.query(RssFeed).filter(RssFeed.url == item.url).first()
        if exists:
            skipped.append(item.url)
            continue
        feed = RssFeed(
            name=item.name,
            url=item.url,
            source_type=item.source_type,
            max_age_days=item.max_age_days,
            crawl_interval_seconds=item.crawl_interval_seconds,
            enabled=item.enabled,
            extra=item.extra,
            status="idle",
        )
        db.add(feed)
        created.append(item.url)
    db.commit()
    return {"created": created, "skipped": skipped, "created_count": len(created), "skipped_count": len(skipped)}


@router.put("/feeds/{feed_id}", dependencies=[Depends(require_superuser())])
def update_feed(feed_id: str, payload: RssFeedUpdate, db: Session = Depends(get_db)) -> dict:
    feed = db.query(RssFeed).filter(RssFeed.id == feed_id).first()
    if not feed:
        raise HTTPException(status_code=404, detail="订阅源不存在")
    data = payload.dict(exclude_unset=True)
    # url 唯一性校验
    if "url" in data and data["url"] != feed.url:
        clash = db.query(RssFeed).filter(RssFeed.url == data["url"]).first()
        if clash:
            raise HTTPException(status_code=409, detail=f"该 RSS 地址已被其他源使用：{data['url']}")
    for k, v in data.items():
        setattr(feed, k, v)
    db.commit()
    db.refresh(feed)
    return {"feed": _feed_to_dict(feed)}


@router.delete("/feeds/{feed_id}", dependencies=[Depends(require_superuser())])
def delete_feed(feed_id: str, db: Session = Depends(get_db)) -> dict:
    feed = db.query(RssFeed).filter(RssFeed.id == feed_id).first()
    if not feed:
        raise HTTPException(status_code=404, detail="订阅源不存在")
    db.delete(feed)
    db.commit()
    return {"ok": True, "id": feed_id}


# ---------------- 手动触发 / 状态 ----------------
@router.post("/trigger", dependencies=[Depends(require_superuser())])
def trigger_sync() -> dict:
    """手动触发一轮 RSS 同步（非阻塞）。"""
    daemon = get_rss_daemon()
    if daemon is None:
        raise HTTPException(status_code=503, detail="RSS 同步守护进程未运行")
    daemon.trigger_once()
    return {"ok": True, "triggered": True}


# 最近一次 RSS 自动分析统计（供 /api/rss/analysis-status 读取）
_rss_analysis_last_stats = {"scanned": 0, "analyzed": 0, "already": 0, "skipped": 0, "errors": 0}


def run_rss_auto_analysis(batch: int = 0) -> dict:
    """扫描「已抓取正文但尚无 AI 分析」的 RSS 文章，自动跑分析并落库。

    与微信 run_wechat_auto_analysis 同理：
    - 复用平台 ArticleAnalysisService（以 rss-<id> 作缓存键，命中即跳过）；
    - 幂等、可重复跑、单篇异常隔离；
    - 由 app/main.py 定时调度触发，实现「RSS 文章爬取后自动 AI 分析」；
    - 产生新分析时异步触发 KB 增量导入（带冷却去抖）。
    """
    from app.services.article_analysis_service import get_analysis_service

    stats = {"scanned": 0, "analyzed": 0, "already": 0, "skipped": 0, "errors": 0}
    service = get_analysis_service()

    batch_limit = batch or int(os.getenv("RSS_ANALYSIS_BATCH", "20"))
    analyzed_this_run = 0

    db_gen = get_db()
    db = next(db_gen)
    try:
        q = (
            db.query(RssArticle)
            .filter(RssArticle.crawl_status == "success")
            .filter(RssArticle.content.isnot(None))
            .filter(RssArticle.content != "")
            .order_by(RssArticle.id.desc())
            .limit(500)
        )
        for a in q.all():
            aid = f"rss-{a.id}"
            stats["scanned"] += 1

            try:
                if service.get_analysis(aid):
                    stats["already"] += 1
                    continue
            except Exception as e:
                logger.warning("[RSS分析] 查询已有分析失败 %s: %s", aid, e)

            try:
                res = service.analyze(
                    url_norm=aid,
                    title=a.title or "",
                    content=a.content or "",
                    force=False,
                )
            except Exception as e:
                logger.warning("[RSS分析] 分析异常 %s: %s", aid, e)
                stats["errors"] += 1
                continue

            if res and getattr(res, "success", False):
                stats["analyzed"] += 1
                analyzed_this_run += 1
            else:
                stats["skipped"] += 1

            if analyzed_this_run >= batch_limit:
                logger.info("[RSS分析] 本轮已达批上限 %d，停止扫描", batch_limit)
                break
    finally:
        try:
            db_gen.close()
        except Exception:
            pass

    logger.info(
        "[RSS分析] 本轮完成：扫描=%d 新分析=%d 已分析=%d 跳过=%d 失败=%d",
        stats["scanned"], stats["analyzed"], stats["already"],
        stats["skipped"], stats["errors"],
    )

    global _rss_analysis_last_stats
    _rss_analysis_last_stats = dict(stats)

    if stats.get("analyzed", 0) > 0:
        try:
            from app.services.kb_import import maybe_trigger_kb_import
            maybe_trigger_kb_import()
        except Exception:
            logger.warning("[RSS分析] 触发 KB 增量导入失败", exc_info=True)
        # 近实时入库 MaxKB：新文章分析完成后异步触发增量同步（带冷却防抖）
        try:
            from app.services.kb_import import maybe_trigger_maxkb_import
            maybe_trigger_maxkb_import()
        except Exception:
            logger.warning("[RSS分析] 触发 MaxKB 增量同步失败", exc_info=True)

    return stats


@router.get("/analysis-status")
def rss_analysis_status() -> dict:
    """最近一次 RSS 自动分析统计。"""
    return dict(_rss_analysis_last_stats)


@router.get("/status")
def rss_status(db: Session = Depends(get_db)) -> dict:
    daemon = get_rss_daemon()
    total = db.query(RssFeed).count()
    enabled = db.query(RssFeed).filter(RssFeed.enabled.is_(True)).count()
    articles = db.query(RssArticle).count()
    crawled = db.query(RssArticle).filter(RssArticle.crawl_status == "success").count()
    return {
        "daemon_running": daemon is not None and getattr(daemon, "_running", False),
        "poll_interval_seconds": daemon.settings.rss_poll_interval_seconds if daemon else None,
        "feeds_total": total,
        "feeds_enabled": enabled,
        "articles_total": articles,
        "articles_crawled": crawled,
    }
