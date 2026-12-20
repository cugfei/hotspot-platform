# coding=utf-8
"""Casdoor 统一登录 API（OIDC Authorization Code + PKCE）。

- GET  /api/auth/casdoor/status    查询是否启用
- GET  /api/auth/casdoor/login     跳转 Casdoor 授权页（写入签名 state Cookie 与绑定 Cookie）
- GET  /api/auth/casdoor/callback  Casdoor 回调：换 code -> 校验 id_token/userinfo -> 映射本地用户 -> 颁发一次性短码
- POST /api/auth/casdoor/exchange  前端用一次性短码 + HttpOnly 绑定 Cookie 换取会话 token
- POST /api/auth/casdoor/logout    清除本地会话（可选返回 Casdoor 登出地址）

所有路由均为同步 def，由 FastAPI 放入线程池执行，避免同步 SQLAlchemy / httpx 阻塞事件循环。
一次性短码持久化到 SQLite（casdoor_exchange_codes），支持多 worker 部署与原子单次消费。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.api.auth import (
    clear_session_cookie,
    create_session,
    extract_session_token,
    get_role_name,
    log_login_attempt,
    set_session_cookie,
)
from app.core.database import get_db
from app.models import CasdoorExchangeCode, User, UserSession
from app.services.casdoor_service import (
    STATE_COOKIE_NAME,
    STATE_TTL_SECONDS,
    CasdoorError,
    CasdoorForbidden,
    _pkce_challenge,
    get_casdoor_service,
    map_casdoor_user,
    sanitize_next,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/casdoor", tags=["Casdoor统一登录"])

COOKIE_PATH = "/api/auth/casdoor"
BINDING_COOKIE_NAME = "casdoor_exchange_binding"
BINDING_COOKIE_MAX_AGE = 900
EXCHANGE_CODE_TTL_SECONDS = 120


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _frontend_login_path() -> str:
    return os.environ.get("CASDOOR_FRONTEND_LOGIN_PATH", "/login") or "/login"


def _redirect_error(code: str) -> RedirectResponse:
    return RedirectResponse(
        url=f"{_frontend_login_path()}#casdoor_error={quote(code)}",
        status_code=302,
    )


def _cookie_secure(request: Request, redirect_uri: str | None = None) -> bool:
    """判定 Cookie 是否应带 Secure：兼容反代 X-Forwarded-Proto 与 https redirect_uri。"""
    env_value = os.environ.get("CASDOOR_COOKIE_SECURE", "").strip().lower()
    if env_value in ("1", "true", "yes", "on"):
        return True
    if env_value in ("0", "false", "no", "off"):
        return False
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    if forwarded.split(",")[0].strip().lower() == "https":
        return True
    if redirect_uri is None:
        try:
            redirect_uri = get_casdoor_service().config.redirect_uri
        except Exception:  # noqa: BLE001
            redirect_uri = ""
    return bool(redirect_uri and str(redirect_uri).strip().lower().startswith("https://"))


def _set_state_cookie(response: Response, value: str, request: Request, redirect_uri: str) -> None:
    response.set_cookie(
        key=STATE_COOKIE_NAME,
        value=value,
        max_age=STATE_TTL_SECONDS,
        path=COOKIE_PATH,
        httponly=True,
        secure=_cookie_secure(request, redirect_uri),
        samesite="lax",
    )


def _set_binding_cookie(response: Response, value: str, request: Request, redirect_uri: str) -> None:
    response.set_cookie(
        key=BINDING_COOKIE_NAME,
        value=value,
        max_age=BINDING_COOKIE_MAX_AGE,
        path=COOKIE_PATH,
        httponly=True,
        secure=_cookie_secure(request, redirect_uri),
        samesite="lax",
    )


def _delete_cookie(response: Response, key: str, request: Request, redirect_uri: str) -> None:
    response.delete_cookie(
        key=key,
        path=COOKIE_PATH,
        secure=_cookie_secure(request, redirect_uri),
        httponly=True,
        samesite="lax",
    )


def _hash_binding(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _hash_exchange_code(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _cleanup_expired_exchange_codes(db: Session, now: datetime | None = None) -> int:
    """删除已过期的一次性短码（周期清理，避免表无限增长）。"""
    now = now or _utcnow_naive()
    try:
        deleted = (
            db.query(CasdoorExchangeCode)
            .filter(CasdoorExchangeCode.expires_at < now)
            .delete(synchronize_session=False)
        )
        db.commit()
        return int(deleted or 0)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.warning("清理过期 Casdoor 短码失败", exc_info=True)
        return 0


def _issue_exchange_code(
    db: Session,
    username: str,
    remember_me: bool,
    bind: str,
    next_path: str,
    ip: str | None,
    ua: str,
) -> str:
    code = secrets.token_urlsafe(32)
    now = _utcnow_naive()
    row = CasdoorExchangeCode(
        code_hash=_hash_exchange_code(code),
        username=username,
        remember_me=bool(remember_me),
        bind_hash=_hash_binding(bind),
        next_path=next_path,
        ip=ip,
        user_agent=ua,
        expires_at=now + timedelta(seconds=EXCHANGE_CODE_TTL_SECONDS),
        created_at=now,
    )
    try:
        # 顺带清理过期记录，避免短码表无限增长
        db.query(CasdoorExchangeCode).filter(CasdoorExchangeCode.expires_at < now).delete(
            synchronize_session=False
        )
        db.add(row)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return code


def _consume_exchange_code(db: Session, code: str, bind: str | None) -> dict:
    """原子消费一次性短码：DELETE ... RETURNING 保证多 worker 下仅一个请求成功。"""
    if not code:
        raise CasdoorError("invalid_code")
    if not bind:
        raise CasdoorError("invalid_binding")
    now = _utcnow_naive()
    code_hash = _hash_exchange_code(code)
    bind_hash = _hash_binding(bind)
    stmt = (
        delete(CasdoorExchangeCode)
        .where(
            CasdoorExchangeCode.code_hash == code_hash,
            CasdoorExchangeCode.bind_hash == bind_hash,
            CasdoorExchangeCode.expires_at > now,
        )
        .returning(
            CasdoorExchangeCode.username,
            CasdoorExchangeCode.remember_me,
            CasdoorExchangeCode.next_path,
            CasdoorExchangeCode.ip,
            CasdoorExchangeCode.user_agent,
        )
    )
    try:
        row = db.execute(stmt).first()
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise CasdoorError(f"consume_failed: {exc}") from exc
    if row is None:
        # 短码不存在、绑定不匹配或已过期/已被消费
        raise CasdoorError("invalid_code")
    mapping = row._mapping
    return {
        "username": mapping["username"],
        "remember_me": bool(mapping["remember_me"]),
        "next_path": mapping["next_path"],
        "ip": mapping["ip"],
        "user_agent": mapping["user_agent"],
    }


def _user_payload(user: User) -> dict:
    return {
        "username": user.username,
        "nickname": user.nickname,
        "email": user.email,
        "avatar": user.avatar,
        "role": user.role,
        "role_name": get_role_name(user.role),
        "is_active": user.is_active,
        "force_change_password": user.force_change_password or False,
        "login_count": user.login_count or 0,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


class ExchangeRequest(BaseModel):
    code: str


@router.get("/status", summary="Casdoor 统一登录状态")
def casdoor_status():
    svc = get_casdoor_service()
    cfg = svc.config
    return {
        "enabled": svc.enabled,
        "endpoint": cfg.endpoint,
        "application": cfg.application,
        "organization": cfg.organization,
        "login_url": "/api/auth/casdoor/login",
    }


@router.get("/login", summary="跳转 Casdoor 登录")
def casdoor_login(
    request: Request,
    next: str = Query("/", description="登录后跳转的站内路径"),
    remember_me: bool = Query(False, description="是否记住登录"),
):
    svc = get_casdoor_service()
    if not svc.enabled:
        return _redirect_error("not_configured")
    try:
        cookie_value, payload = svc.create_state_cookie(
            next_path=sanitize_next(next),
            remember_me=remember_me,
        )
        authorize_url = svc.build_authorize_url(
            state=payload["state"],
            code_challenge=_pkce_challenge(payload["code_verifier"]),
            redirect_uri=payload["redirect_uri"],
            nonce=payload["nonce"],
        )
    except CasdoorError as exc:
        logger.error("Casdoor 登录发起失败: %s", exc)
        return _redirect_error("casdoor_unavailable")

    response = RedirectResponse(url=authorize_url, status_code=302)
    _set_state_cookie(response, cookie_value, request, svc.config.redirect_uri)
    _set_binding_cookie(response, payload["bind"], request, svc.config.redirect_uri)
    return response


@router.get("/callback", summary="Casdoor 登录回调")
def casdoor_callback(
    request: Request,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    error_description: str | None = Query(None),
    db: Session = Depends(get_db),
):
    svc = get_casdoor_service()
    if not svc.enabled:
        return _redirect_error("not_configured")
    if error:
        logger.warning("Casdoor 授权返回错误: %s - %s", error, error_description)
        return _redirect_error("casdoor_denied")

    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent", "")

    try:
        payload = svc.verify_state_cookie(request.cookies.get(STATE_COOKIE_NAME))
    except CasdoorError:
        logger.warning("Casdoor 回调 state 校验失败")
        return _redirect_error("state_invalid")

    expected_state = str(payload.get("state") or "")
    if not state or not hmac.compare_digest(str(state).encode("utf-8"), expected_state.encode("utf-8")):
        logger.warning("Casdoor 回调 state 不匹配")
        return _redirect_error("state_invalid")

    binding = request.cookies.get(BINDING_COOKIE_NAME)
    expected_bind = str(payload.get("bind") or "")
    if not binding or not hmac.compare_digest(str(binding).encode("utf-8"), expected_bind.encode("utf-8")):
        logger.warning("Casdoor 回调绑定 Cookie 校验失败")
        return _redirect_error("state_invalid")

    if not code:
        return _redirect_error("missing_code")

    next_path = sanitize_next(payload.get("next"))
    try:
        token_data = svc.exchange_code(
            code=code,
            code_verifier=payload["code_verifier"],
            redirect_uri=payload.get("redirect_uri") or svc.config.redirect_uri,
        )
        claims = svc.validate_id_token(token_data.get("id_token"), nonce=payload.get("nonce"))
        # userinfo 获取失败直接拒绝，不再静默回退 id_token claims
        userinfo = svc.fetch_userinfo(token_data["access_token"])
    except CasdoorError as exc:
        logger.error("Casdoor 回调换取身份失败: %s", exc)
        return _redirect_error("casdoor_failed")

    try:
        user = map_casdoor_user(db, claims, userinfo, svc.config)
    except CasdoorForbidden as exc:
        username_hint = str(userinfo.get("preferred_username") or "casdoor")
        try:
            log_login_attempt(db, username_hint, False, ip, ua, f"Casdoor 登录被拒绝: {exc}")
        except Exception:  # noqa: BLE001
            pass
        err_code = "account_locked" if "锁定" in str(exc) else "account_disabled"
        return _redirect_error(err_code)
    except CasdoorError as exc:
        logger.error("Casdoor 用户映射失败: %s", exc)
        return _redirect_error("casdoor_failed")
    except Exception:  # noqa: BLE001
        logger.exception("Casdoor 用户映射异常")
        return _redirect_error("casdoor_failed")

    try:
        exchange_code = _issue_exchange_code(
            db,
            username=user.username,
            remember_me=bool(payload.get("remember_me")),
            bind=binding,
            next_path=next_path,
            ip=ip,
            ua=ua,
        )
    except Exception:  # noqa: BLE001
        logger.exception("Casdoor 颁发一次性短码失败")
        return _redirect_error("session_failed")

    redirect_url = (
        f"{_frontend_login_path()}#casdoor_code={quote(exchange_code)}&casdoor_next={quote(next_path)}"
    )
    response = RedirectResponse(url=redirect_url, status_code=302)
    _delete_cookie(response, STATE_COOKIE_NAME, request, svc.config.redirect_uri)
    return response


@router.post("/exchange", summary="一次性短码换取会话")
def casdoor_exchange(
    req: ExchangeRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    svc = get_casdoor_service()
    if not svc.enabled:
        raise HTTPException(status_code=400, detail="统一登录未启用")

    binding = request.cookies.get(BINDING_COOKIE_NAME)
    try:
        entry = _consume_exchange_code(db, req.code, binding)
    except CasdoorError:
        raise HTTPException(status_code=400, detail="登录短码无效或已过期，请重新登录")

    user = db.query(User).filter(User.username == entry["username"]).first()
    if not user:
        raise HTTPException(status_code=403, detail="账号不存在")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="账号已被禁用")
    if user.locked_until and user.locked_until > _utcnow_naive():
        raise HTTPException(status_code=423, detail="账号已锁定，请稍后重试")

    ip = request.client.host if request.client else entry.get("ip")
    ua = request.headers.get("user-agent") or entry.get("user_agent") or ""
    try:
        user.last_login_at = _utcnow_naive()
        user.last_login_ip = ip
        user.login_count = (user.login_count or 0) + 1
        db.commit()
        token = create_session(db, user, bool(entry.get("remember_me")), request)
        log_login_attempt(db, user.username, True, ip, ua, "Casdoor统一登录")
    except Exception:  # noqa: BLE001
        logger.exception("Casdoor 登录创建会话失败")
        db.rollback()
        raise HTTPException(status_code=500, detail="创建登录会话失败，请重试")

    _delete_cookie(response, BINDING_COOKIE_NAME, request, svc.config.redirect_uri)
    set_session_cookie(response, request, token, bool(entry.get("remember_me")))
    return {
        "success": True,
        "token": token,
        "remember_me": bool(entry.get("remember_me")),
        "user": _user_payload(user),
    }


@router.post("/logout", summary="Casdoor 登出（清除本地会话）")
def casdoor_logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = extract_session_token(request)
    clear_session_cookie(response, request)
    cleared = False
    if token:
        sess = db.query(UserSession).filter(UserSession.token == token).first()
        if sess:
            db.delete(sess)
            db.commit()
            cleared = True
    svc = get_casdoor_service()
    return {
        "success": True,
        "cleared": cleared,
        "logout_url": svc.build_logout_url(),
    }
