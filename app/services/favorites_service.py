# coding=utf-8
"""用户收藏数据访问层（按 username 隔离）。

所有函数均围绕 user_favorites 表，以 (username, item_type, item_id) 为唯一键，
保证不同用户收藏互不干扰、可跨设备同步。
"""
import logging
from typing import List, Optional, Set

from sqlalchemy.orm import Session

from app.models import UserFavorite

logger = logging.getLogger(__name__)


def get_user_favorites(
    db: Session,
    username: str,
    item_type: Optional[str] = None,
    limit: int = 2000,
    offset: int = 0,
) -> List[UserFavorite]:
    """获取某用户的收藏列表（默认按收藏时间倒序）。"""
    q = db.query(UserFavorite).filter(UserFavorite.username == username)
    if item_type:
        q = q.filter(UserFavorite.item_type == item_type)
    return q.order_by(UserFavorite.created_at.desc()).limit(limit).offset(offset).all()


def get_favorited_ids(db: Session, username: str, item_type: str, ids: List[str]) -> Set[str]:
    """返回给定 id 列表中，当前用户已收藏的子集（用于列表页批量打星）。"""
    if not ids:
        return set()
    rows = (
        db.query(UserFavorite.item_id)
        .filter(
            UserFavorite.username == username,
            UserFavorite.item_type == item_type,
            UserFavorite.item_id.in_(ids),
        )
        .all()
    )
    return {r[0] for r in rows}


def _find(db: Session, username: str, item_type: str, item_id: str) -> Optional[UserFavorite]:
    return (
        db.query(UserFavorite)
        .filter(
            UserFavorite.username == username,
            UserFavorite.item_type == item_type,
            UserFavorite.item_id == item_id,
        )
        .first()
    )


def upsert_favorite(
    db: Session,
    username: str,
    item_type: str,
    item_id: str,
    title: Optional[str] = None,
    url: Optional[str] = None,
    cover: Optional[str] = None,
    tags: Optional[list] = None,
    remark: Optional[str] = None,
    payload: Optional[dict] = None,
) -> UserFavorite:
    """新增或更新收藏（幂等）。已存在时以最新快照更新，但仅覆盖显式传入的字段。"""
    existing = _find(db, username, item_type, item_id)
    if existing:
        if title is not None:
            existing.title = title
        if url is not None:
            existing.url = url
        if cover is not None:
            existing.cover = cover
        if payload is not None:
            existing.payload = payload
        # tags/remark 仅在调用方明确传入时才覆盖（None 表示"不修改"）
        if tags is not None:
            existing.tags = tags
        if remark is not None:
            existing.remark = remark
        db.commit()
        db.refresh(existing)
        return existing

    fav = UserFavorite(
        username=username,
        item_type=item_type,
        item_id=item_id,
        title=title,
        url=url,
        cover=cover,
        tags=tags or [],
        remark=remark,
        payload=payload or {},
    )
    db.add(fav)
    db.commit()
    db.refresh(fav)
    return fav


def batch_upsert(db: Session, username: str, items: List[dict]) -> int:
    """批量写入（供游客 localStorage 迁移使用），按唯一键幂等。返回处理条数。"""
    count = 0
    for it in items:
        upsert_favorite(
            db,
            username=username,
            item_type=it.get("item_type"),
            item_id=str(it.get("item_id")),
            title=it.get("title"),
            url=it.get("url"),
            cover=it.get("cover"),
            tags=it.get("tags") or [],
            remark=it.get("remark"),
            payload=it.get("payload") or {},
        )
        count += 1
    return count


def delete_favorite(db: Session, username: str, item_type: str, item_id: str) -> bool:
    n = (
        db.query(UserFavorite)
        .filter(
            UserFavorite.username == username,
            UserFavorite.item_type == item_type,
            UserFavorite.item_id == item_id,
        )
        .delete()
    )
    db.commit()
    return n > 0


def update_favorite_meta(
    db: Session,
    username: str,
    item_type: str,
    item_id: str,
    remark: Optional[str] = None,
    tags: Optional[list] = None,
) -> bool:
    fav = _find(db, username, item_type, item_id)
    if not fav:
        return False
    if remark is not None:
        fav.remark = remark
    if tags is not None:
        fav.tags = tags
    db.commit()
    return True
