"""微信网站应用扫码登录路由。

前缀: /api/wechat-login
注意：与已有的 /api/wechat（公众号文章管理）互不影响。
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.responses import Response

from app.api.auth import create_session, get_role_name, log_login_attempt, set_session_cookie
from app.core.database import get_db
from app.core.permission import require_permission
from app.models import User
from app.services import wechat_login_service as svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/wechat-login", tags=["微信扫码登录"])


class PrepareRequest(BaseModel):
    remember_me: bool = False


class BindRequest(BaseModel):
    username: str
    openid: str | None = None
    unionid: str | None = None
    nickname: str | None = None
    avatar: str | None = None
    role: str | None = None  # 仅后台可设置 super_admin


class UnbindRequest(BaseModel):
    username: str


def _user_info(user: User) -> dict:
    return {
        "username": user.username,
        "nickname": user.nickname,
        "email": user.email,
        "avatar": user.avatar,
        "role": user.role,
        "role_name": get_role_name(user.role),
        "is_active": user.is_active,
        "force_change_password": user.force_change_password,
        "login_count": user.login_count,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


@router.post("/qr/prepare")
async def prepare_qr(body: PrepareRequest, request: Request):
    """申请一个扫码二维码（真实模式返回微信扫码URL；mock 模式需显式开启环境变量）。"""
    try:
        data = svc.prepare_qr(body.remember_me, str(request.base_url))
        return {"success": True, "data": data}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("prepare_qr 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/qr/status")
async def qr_status(ticket: str):
    return svc.get_qr_status(ticket)


@router.get("/qr/mock-scan")
async def mock_scan_get(ticket: str, response: Response):
    """模拟扫码（GET，便于二维码被真实扫描/直接访问；仅开发环境显式开启时可用）。"""
    result = svc.mock_scan(ticket)
    if not result.get("ok"):
        if result.get("reason") in ("mock_disabled", "real_mode_disabled"):
            raise HTTPException(status_code=403, detail="mock 扫码模式未开启")
        return HTMLResponse(
            "<html><body style='font-family:sans-serif'>"
            "<h3>二维码已失效，请刷新后重试</h3></body></html>"
        )
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;text-align:center;padding-top:40px'>"
        "<h3>✅ 扫码成功</h3><p>返回登录页即可自动完成登录</p></body></html>"
    )


@router.post("/qr/mock-scan")
async def mock_scan_post(ticket: str):
    result = svc.mock_scan(ticket)
    if not result.get("ok"):
        if result.get("reason") in ("mock_disabled", "real_mode_disabled"):
            raise HTTPException(status_code=403, detail="mock 扫码模式未开启")
        raise HTTPException(status_code=400, detail="二维码已失效")
    return {"success": True}


@router.get("/qr/callback")
async def wechat_callback(code: str, state: str, request: Request):
    """微信开放平台回跳地址：换 openid 并标记票据已授权。

    返回一个极小页面，向父窗口(postMessage)通知登录完成。
    """
    try:
        svc.handle_callback(code, state)
    except ValueError:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif'>"
            "<h3>登录失败：state 无效或已过期</h3></body></html>"
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("wechat callback 失败")
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif'><h3>登录失败：{e}</h3></body></html>"
        )

    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>微信登录</title></head><body style='font-family:sans-serif;text-align:center;padding-top:48px'>"
        "<h3>✅ 微信授权成功，正在登录...</h3>"
        f"<script>window.parent.postMessage({{type:'wechat-login', ticket:'{state}'}}, '*');</script>"
        "</body></html>"
    )
    return HTMLResponse(html)


@router.post("/qr/finalize")
async def finalize_login(ticket: str, request: Request, response: Response, db: Session = Depends(get_db)):
    """票据已授权后，将 openid 映射为平台账号并创建会话，返回 token。"""
    s = svc.QR_SESSIONS.get(ticket)
    if not s or s["status"] != "authorized" or not s.get("openid"):
        raise HTTPException(status_code=400, detail="登录未完成或已过期")
    if s.get("mode") == "mock" and not svc._mock_mode_enabled():
        raise HTTPException(status_code=403, detail="mock 扫码模式未开启")

    ip = request.client.host if request.client else None
    try:
        user = svc.map_openid_to_user(db, s["openid"], s)
    except PermissionError:
        log_login_attempt(db, s.get("openid", "wechat"), ip, False, "账号已禁用")
        raise HTTPException(status_code=403, detail="该账号已被禁用")

    token = create_session(db, user, s.get("remember_me", False), request)
    set_session_cookie(response, request, token, bool(s.get("remember_me", False)))
    # 微信来源登录日志
    try:
        log_login_attempt(db, user.username, ip, True, "微信扫码登录")
    except Exception:  # noqa: BLE001
        pass

    svc.QR_SESSIONS.pop(ticket, None)
    return {
        "success": True,
        "token": token,
        "user": _user_info(user),
    }


class PrepareBindRequest(BaseModel):
    username: str


class FinalizeBindRequest(BaseModel):
    ticket: str
    role: Optional[str] = None


@router.post("/qr/prepare-bind", dependencies=[Depends(require_permission("user:edit"))])
async def prepare_bind(
    body: PrepareBindRequest, request: Request
):
    """后台绑定微信：为指定平台用户生成扫码票据（扫码后由 finalize-bind 确认绑定）。"""
    try:
        data = svc.prepare_bind_qr(body.username, str(request.base_url))
        return {"success": True, "data": data}
    except Exception as e:
        logger.exception("prepare_bind 失败：%s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/qr/finalize-bind")
async def finalize_bind_ep(
    body: FinalizeBindRequest,
    auth: dict = Depends(require_permission("user:edit")),
    db: Session = Depends(get_db),
):
    """后台绑定微信：确认把扫码得到的微信账号绑定到目标平台用户。"""
    try:
        user = svc.finalize_bind(db, body.ticket, body.role)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except LookupError:
        raise HTTPException(status_code=404, detail="用户不存在")
    except Exception as e:
        logger.exception("finalize_bind 失败：%s", e)
        raise HTTPException(status_code=500, detail=str(e))
    return {
        "success": True,
        "data": _user_info(user),
        "operator": auth.get("username"),
    }


@router.post("/admin/bind", dependencies=[Depends(require_permission("user:edit"))])
async def admin_bind(body: BindRequest, db: Session = Depends(get_db)):
    """后台绑定微信到平台账号（可授予 super_admin）。"""
    try:
        user = svc.admin_bind_wechat(
            db,
            body.username,
            body.openid,
            body.unionid,
            body.nickname,
            body.avatar,
            body.role,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="用户不存在")
    except ValueError:
        raise HTTPException(status_code=409, detail="该微信已绑定其他账号")
    return {"success": True, "data": _user_info(user)}


@router.post("/admin/unbind", dependencies=[Depends(require_permission("user:edit"))])
async def admin_unbind(body: UnbindRequest, db: Session = Depends(get_db)):
    """后台解绑微信。"""
    try:
        user = svc.admin_unbind_wechat(db, body.username)
    except LookupError:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"success": True, "data": _user_info(user)}
