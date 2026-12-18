# coding=utf-8
"""用户收藏 API - 所有操作均基于当前登录用户身份（按 username 隔离）。

数据统一落 user_favorites 表，前端 FavoritesContext 为该接口的薄客户端；
微信文章收藏亦复用此表（item_type=wechat），与素材中心数据打通。
"""
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Body
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.api.auth import require_auth
from app.models import User, UserFavorite
from app.services.favorites_service import (
    get_user_favorites,
    get_favorited_ids,
    upsert_favorite,
    batch_upsert,
    delete_favorite,
    update_favorite_meta,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/favorites", tags=["favorites"])


class FavoriteCreate(BaseModel):
    item_type: str = Field(..., description="hotspot/rss/article/wechat/clip")
    item_id: str
    title: Optional[str] = None
    url: Optional[str] = None
    cover: Optional[str] = None
    tags: list = []
    remark: Optional[str] = None
    payload: dict = {}


class FavoriteBatchItem(BaseModel):
    item_type: str
    item_id: str
    title: Optional[str] = None
    url: Optional[str] = None
    cover: Optional[str] = None
    tags: list = []
    remark: Optional[str] = None
    payload: dict = {}


class FavoriteBatch(BaseModel):
    items: List[FavoriteBatchItem]


class FavoriteMetaUpdate(BaseModel):
    remark: Optional[str] = None
    tags: Optional[list] = None


def _dump(model):
    """兼容 pydantic v1/v2 的字段导出。"""
    return model.model_dump() if hasattr(model, "model_dump") else model.dict()


def _to_item(fav: UserFavorite) -> dict:
    """以 payload 为主（保持前端原有字段形状），补齐服务端字段。

    addedAt（收藏时间）优先取 payload 中的原始值：
    历史 localStorage 数据迁移入库时，created_at 是"迁移写入时刻"而非用户
    真实收藏时刻，若直接用 created_at 会把所有素材时间显示成迁移当天。
    """
    item = dict(fav.payload or {})
    item["id"] = fav.item_id
    item["type"] = fav.item_type

    original_added_at = item.get("addedAt")
    item["addedAt"] = original_added_at or (
        fav.created_at.isoformat() if fav.created_at else None
    )

    # tags/remark 以数据库列为权威（payload 是收藏时快照，可能滞后于后续编辑）
    item["tags"] = list(fav.tags or [])
    item["remark"] = fav.remark or ""

    # 标题/链接/封面：payload 缺失时用列值兜底
    if not item.get("title") and fav.title:
        item["title"] = fav.title
    if not item.get("url") and fav.url:
        item["url"] = fav.url
    if not item.get("cover") and fav.cover:
        item["cover"] = fav.cover
    return item


@router.get("")
def list_favorites(
    item_type: Optional[str] = Query(None, description="按类型过滤: hotspot/rss/article/wechat/clip"),
    limit: int = Query(2000, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    rows = get_user_favorites(db, current_user.username, item_type, limit, offset)
    items = [_to_item(r) for r in rows]
    # 按真实收藏时间倒序：历史迁移数据的 created_at 相同，只能靠 addedAt 排序
    items.sort(key=lambda x: (x.get("addedAt") or ""), reverse=True)
    return {"success": True, "data": items, "total": len(items)}


@router.post("")
def create_favorite(
    body: FavoriteCreate,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    fav = upsert_favorite(
        db,
        username=current_user.username,
        item_type=body.item_type,
        item_id=str(body.item_id),
        title=body.title,
        url=body.url,
        cover=body.cover,
        tags=body.tags,
        remark=body.remark,
        payload=body.payload,
    )
    return {"success": True, "data": _to_item(fav)}


@router.post("/batch")
def batch_create(
    body: FavoriteBatch,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    n = batch_upsert(db, current_user.username, [_dump(it) for it in body.items])
    return {"success": True, "migrated": n}


@router.get("/status")
def favorite_status(
    item_type: str = Query(..., description="hotspot/rss/article/wechat/clip"),
    ids: str = Query("", description="逗号分隔的 item_id 列表"),
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    id_list = [x for x in ids.split(",") if x]
    fav_set = get_favorited_ids(db, current_user.username, item_type, id_list)
    return {"success": True, "favorited_ids": list(fav_set)}


@router.put("/{item_type}/{item_id}")
def update_meta(
    item_type: str,
    item_id: str,
    body: FavoriteMetaUpdate,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    ok = update_favorite_meta(
        db, current_user.username, item_type, item_id,
        remark=body.remark, tags=body.tags,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="收藏记录不存在")
    return {"success": True}


@router.delete("/{item_type}/{item_id}")
def remove_favorite(
    item_type: str,
    item_id: str,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    delete_favorite(db, current_user.username, item_type, item_id)
    return {"success": True}
