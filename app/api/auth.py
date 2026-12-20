# coding=utf-8
"""
独立用户体系 - 认证 API
- POST /api/auth/register    注册
- POST /api/auth/login       本地登录
- POST /api/auth/logout      退出登录
- GET  /api/auth/me          当前用户信息
- GET  /api/auth/permissions 当前权限列表
- GET  /api/profile          个人信息
- PUT  /api/profile          修改个人信息
- POST /api/profile/change-password  修改密码
- GET  /api/profile/login-history   登录历史
"""

import logging
import os
import re
import hashlib
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends, Request, Response, Header, UploadFile, File
from sqlalchemy.orm import Session
from sqlalchemy import func
from sqlalchemy.exc import OperationalError
from pydantic import ValidationError as PydanticValidationError, BaseModel, Field

from app.core.database import get_db
from app.models import Base, User, LoginLog, Role, Permission, RolePermission, UserSession, AvatarHistory
from app.core.security import (
    hash_password, verify_password, validate_password_strength,
    generate_temp_password, validate_username,
)
from app.schemas.auth_schemas import (
    RegisterRequest, RegisterResponse,
    LoginRequest, LoginResponse, LogoutResponse,
    UserInfoResponse, PermissionInfoResponse,
    ProfileUpdateRequest, ChangePasswordRequest,
    LoginHistoryItem, ResetPasswordResponse,
    PreferencesUpdateRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["认证"])

# ========== 常量 ==========

MAX_FAILED_ATTEMPTS = 5       # 最大失败次数
LOCK_DURATION_MINUTES = 15    # 锁定时长（分钟）
SESSION_EXPIRE_DAYS = 7       # 默认会话有效期（天）
REMEMBER_ME_DAYS = 30         # 记住我有效期（天）

# 服务端 DB 持久化会话 Cookie（HttpOnly + SameSite=Lax），用于 <img>/<video> 等
# 无法附加自定义 Header 的同源请求（如 /api/media/proxy）自动携带会话凭证。
SESSION_COOKIE_NAME = "trendradar_session"

# 会话存储：使用 user_sessions 表（DB 持久化），取代易失的内存字典，
# 这样多进程部署 / 服务重启后单点登录、退出其他设备依然有效。
# （如需更高并发，可将该表替换为 Redis，但表结构已满足一致性需求）


# ========== 工具函数 ==========

def get_session_token(username: str, remember_me: bool) -> str:
    """生成 session token（客户端持有原始 token，数据库仅存 sha256 摘要）。"""
    import time
    raw = f"{username}:{secrets.token_hex(32)}:{time.time()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def hash_session_token(token: str) -> str:
    """对会话 token 做 sha256 摘要，用于数据库持久化存储。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def lookup_session_by_token(db: Session, token: str):
    """按原始 token 查找会话：优先匹配 sha256 摘要，兼容历史明文会话并平滑迁移。"""
    if not token:
        return None
    hashed = hash_session_token(token)
    sess = db.query(UserSession).filter(UserSession.token == hashed).first()
    if sess:
        return sess

    # 兼容旧库存量明文 token：命中后迁移为 sha256 摘要，避免存量会话直接失效
    legacy = db.query(UserSession).filter(UserSession.token == token).first()
    if not legacy:
        return None
    existing = db.query(UserSession).filter(UserSession.token == hashed).first()
    if existing:
        try:
            db.delete(legacy)
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        return existing
    try:
        legacy.token = hashed
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    return legacy


def _session_cookie_secure(request: Request) -> bool:
    """HTTPS 直连或反代 X-Forwarded-Proto=https 时启用 Secure Cookie。"""
    try:
        if request.url.scheme == "https":
            return True
        forwarded = request.headers.get("x-forwarded-proto", "")
        return forwarded.split(",")[0].strip().lower() == "https"
    except Exception:  # noqa: BLE001
        return False


def set_session_cookie(response: Response, request: Request, token: str, remember_me: bool = False) -> None:
    """写入服务端会话 Cookie（HttpOnly + SameSite=Lax）。"""
    max_age = (REMEMBER_ME_DAYS if remember_me else SESSION_EXPIRE_DAYS) * 24 * 3600
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age,
        path="/",
        httponly=True,
        secure=_session_cookie_secure(request),
        samesite="lax",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    """清除服务端会话 Cookie。"""
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=_session_cookie_secure(request),
        samesite="lax",
    )


def extract_session_token(request: Request) -> Optional[str]:
    """从 X-Session-Token 请求头或 HttpOnly 会话 Cookie 中提取会话 token。

    仅接受服务端签发并持久化到 user_sessions 的 token，后续仍需 DB 校验。
    """
    header_token = request.headers.get("X-Session-Token")
    if header_token and header_token.strip():
        return header_token.strip()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token and cookie_token.strip():
        return cookie_token.strip()
    return None


def create_session(db: Session, user: User, remember_me: bool, request: Request) -> str:
    """创建用户会话（单点登录：新会话使旧会话失效）"""
    # 使旧会话失效
    invalidate_old_sessions(db, user.username)

    token = get_session_token(user.username, remember_me)
    expire_days = REMEMBER_ME_DAYS if remember_me else SESSION_EXPIRE_DAYS

    db.add(UserSession(
        token=hash_session_token(token),
        username=user.username,
        role=user.role,
        created_at=datetime.utcnow(),
        expires_at=datetime.utcnow() + timedelta(days=expire_days),
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent", ""),
    ))
    db.commit()

    logger.info(f"用户 {user.username} 创建新会话 (记住我={remember_me})")
    return token


def invalidate_old_sessions(db: Session, username: str) -> int:
    """使指定用户的旧会话失效（单点登录），返回失效数量"""
    removed = db.query(UserSession).filter(UserSession.username == username).delete()
    if removed:
        db.commit()
        logger.info(f"用户 {username} 的 {removed} 个旧会话已失效")
    return removed


def invalidate_other_sessions(db: Session, username: str, current_token: str) -> int:
    """使除当前 token 外的同用户会话失效，返回失效数量（兼容明文/摘要 token）。"""
    hashed = hash_session_token(current_token) if current_token else ""
    removed = (
        db.query(UserSession)
        .filter(
            UserSession.username == username,
            UserSession.token != hashed,
            UserSession.token != current_token,
        )
        .delete(synchronize_session=False)
    )
    if removed:
        db.commit()
        logger.info(f"用户 {username} 的 {removed} 个其他会话已失效")
    return removed


def get_current_user_from_token(token: str) -> Optional[User]:
    """只读场景（如权限判断）按 token 取用户，使用独立短生命周期 session。"""
    if not token:
        return None
    db = next(get_db())
    try:
        return _load_user_by_token(db, token)
    finally:
        db.close()


def _load_user_by_token(db: Session, token: str) -> Optional[User]:
    """在指定 session 中校验 token 并返回用户，供 require_auth 与只读场景复用。"""
    if not token:
        return None
    sess = lookup_session_by_token(db, token)
    if not sess:
        return None

    # 检查过期
    if sess.expires_at < datetime.utcnow():
        db.delete(sess)
        db.commit()
        return None

    user = db.query(User).filter(User.username == sess.username).first()
    if not user:
        return None
    # 会话校验时同步复查锁定状态：锁定期间拒绝该用户已有会话
    if user.locked_until and user.locked_until > datetime.utcnow():
        return None
    return user


def require_auth(
    request: Request,
    token: Optional[str] = Header(None, alias="X-Session-Token"),
    db: Session = Depends(get_db),
) -> User:
    """依赖注入：要求已登录。

    支持 X-Session-Token 请求头，或登录成功时下发的 HttpOnly 会话 Cookie
    （浏览器 <img> 等同源子资源请求无法附加自定义 Header）。两者都必须通过
    user_sessions 表服务端校验，绝不信任客户端自报身份。

    与路由共享同一个 db session（FastAPI 依赖缓存），确保路径操作中对
    current_user 的字段修改能随路由自身的 db.commit() 正确持久化。
    """
    resolved_token = (token.strip() if token and token.strip() else None) or extract_session_token(request)
    if not resolved_token:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    user = _load_user_by_token(db, resolved_token)
    if not user:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="账号已被禁用")
    return user


def log_login_attempt(db: Session, username: str, success: bool,
                      ip: str = None, ua: str = None, reason: str = None):
    """记录登录尝试"""
    log = LoginLog(
        username=username,
        ip_address=ip,
        user_agent=ua,
        success=success,
        failure_reason=reason,
    )
    db.add(log)
    db.commit()


def get_role_name(role_id: str) -> str:
    """获取角色显示名称"""
    names = {"super_admin": "超级管理员", "user": "普通用户"}
    return names.get(role_id, role_id)


def get_user_permissions(db: Session, role: str) -> list:
    """获取角色对应的权限列表"""
    perms = (
        db.query(Permission.id)
        .join(RolePermission).filter(RolePermission.role_id == role)
        .all()
    )
    return [p[0] for p in perms]


# ========== 注册 ==========

@router.post("/register", response_model=RegisterResponse, summary="用户注册")
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    """
    注册新用户
    - 用户名：3-20 位字母/数字/下划线，唯一
    - 密码：8位+，必须含大小写+数字+特殊字符
    - 邮箱：选填
    - 注册成功后自动分配「普通用户」角色
    """
    # 1. 校验用户名格式
    valid, err_msg = validate_username(req.username)
    if not valid:
        raise HTTPException(status_code=400, detail=f"用户名无效: {err_msg}")

    # 2. 检查用户名是否已存在
    existing = db.query(User).filter(User.username == req.username).first()
    if existing:
        raise HTTPException(status_code=409, detail="用户名已被注册")

    # 3. 检查邮箱是否已存在（如果提供了邮箱）
    if req.email:
        existing_email = db.query(User).filter(User.email == req.email).first()
        if existing_email:
            raise HTTPException(status_code=409, detail="该邮箱已被使用")

    # 4. 校验密码强度
    valid, err_msg, strength = validate_password_strength(req.password)
    if not valid:
        raise HTTPException(status_code=400, detail=f"密码不符合要求: {err_msg}")

    # 5. 创建用户
    try:
        user = User(
            username=req.username,
            password_hash=hash_password(req.password),
            nickname=req.nickname or req.username,
            email=req.email,
            role="user",  # 默认普通用户
            is_active=True,
        )
        db.add(user)
        db.commit()

        logger.info(f"新用户注册成功: {req.username}")
        return RegisterResponse(
            success=True,
            message="注册成功",
            username=req.username,
        )

    except Exception as e:
        db.rollback()
        logger.error(f"注册失败: {e}")
        raise HTTPException(status_code=500, detail="注册失败，请稍后重试")


# ========== 登录 ==========

@router.post("/login", response_model=LoginResponse, summary="本地登录")
def login(req: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """
    使用本地账号密码登录
    - 单点登录：新登录会使旧会话失效
    - 连续 5 次失败锁定 15 分钟
    - 返回 session token
    """
    ip = request.client.host if request.client else "unknown"
    ua = request.headers.get("user-agent", "")

    # 1. 查找用户
    user = db.query(User).filter(User.username == req.username).first()
    if not user:
        log_login_attempt(db, req.username, False, ip, ua, "用户不存在")
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    # 2. 检查账号状态
    if not user.is_active:
        log_login_attempt(db, req.username, False, ip, ua, "账号已禁用")
        raise HTTPException(status_code=403, detail="账号已被禁用，请联系管理员")

    # 3. 检查锁定状态
    if user.locked_until and user.locked_until > datetime.utcnow():
        remaining = (user.locked_until - datetime.utcnow()).seconds // 60 + 1
        log_login_attempt(db, req.username, False, ip, ua, f"账号锁定中")
        raise HTTPException(
            status_code=423,
            detail=f"账号已锁定，请 {remaining} 分钟后重试"
        )

    # 4. 验证密码
    if not verify_password(req.password, user.password_hash):
        # 失败计数 +1
        user.failed_attempts = (user.failed_attempts or 0) + 1

        if user.failed_attempts >= MAX_FAILED_ATTEMPTS:
            user.locked_until = datetime.utcnow() + timedelta(minutes=LOCK_DURATION_MINUTES)
            db.commit()
            log_login_attempt(db, req.username, False, ip, ua, f"连续{MAX_FAILED_ATTEMPTS}次失败，已锁定")
            raise HTTPException(
                status_code=423,
                detail=f"密码错误次数过多，账号已锁定 {LOCK_DURATION_MINUTES} 分钟"
            )

        db.commit()
        log_login_attempt(db, req.username, False, ip, ua, f"密码错误({user.failed_attempts}/{MAX_FAILED_ATTEMPTS})")
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    # 5. 登录成功
    # 写库可能因后台 daemon 短暂占用 SQLite 写锁而抛 OperationalError
    # (database is locked)。这里做有限重试，避免把瞬时锁竞争暴露成 500 给用户。
    base_login_count = user.login_count or 0
    token = None
    last_err = None
    for _attempt in range(3):
        try:
            # 清除失败计数和锁定
            user.failed_attempts = 0
            user.locked_until = None
            user.login_count = base_login_count + 1
            user.last_login_at = datetime.utcnow()
            user.last_login_ip = ip
            db.commit()

            # 记录登录日志
            log_login_attempt(db, req.username, True, ip, ua)

            # 创建会话
            token = create_session(db, user, req.remember_me, request)
            break
        except OperationalError as e:
            last_err = e
            try:
                db.rollback()
            except Exception:
                pass
            time.sleep(0.2 * (_attempt + 1))
    else:
        logger.error("登录写库重试 3 次仍失败（database is locked）: %s", last_err)
        raise HTTPException(status_code=503, detail="服务器繁忙，请稍后重试")

    # 构建响应
    user_info = {
        "username": user.username,
        "nickname": user.nickname,
        "email": user.email,
        "avatar": user.avatar,
        "role": user.role,
        "role_name": get_role_name(user.role),
        "is_active": user.is_active,
        "force_change_password": user.force_change_password or False,
        "login_count": user.login_count,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }

    # 同时下发 HttpOnly 会话 Cookie，供 <img> 等同源子资源请求携带会话
    set_session_cookie(response, request, token, req.remember_me)

    logger.info(f"用户 {req.username} 登录成功")
    return LoginResponse(
        success=True,
        message="登录成功",
        user=user_info,
        token=token,
    )


# ========== 退出登录 ==========

@router.post("/logout", response_model=LogoutResponse, summary="退出登录")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """退出当前登录，清除服务端会话与 HttpOnly 会话 Cookie"""
    token = extract_session_token(request)
    clear_session_cookie(response, request)
    if token:
        sess = lookup_session_by_token(db, token)
        if sess:
            username = sess.username
            db.delete(sess)
            db.commit()
            logger.info(f"用户 {username} 已退出登录")
            return LogoutResponse(success=True, message="已退出登录")

    return LogoutResponse(success=True, message="未找到会话")


# ========== 当前用户信息 ==========

@router.get("/me", response_model=UserInfoResponse, summary="当前用户信息")
def get_me(
    request: Request,
    response: Response,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """获取当前登录用户的详细信息。

    兼容升级场景：老用户浏览器仅持有 localStorage 中的 X-Session-Token 而缺少
    HttpOnly 会话 Cookie 时，在此顺手补发 Cookie，避免后续 <img>/<iframe> 请求 401。
    """
    header_token = (request.headers.get("X-Session-Token") or "").strip()
    if header_token and not request.cookies.get(SESSION_COOKIE_NAME):
        sess = lookup_session_by_token(db, header_token)
        remember_me = bool(
            sess
            and sess.created_at
            and sess.expires_at
            and (sess.expires_at - sess.created_at) > timedelta(days=SESSION_EXPIRE_DAYS)
        )
        set_session_cookie(response, request, header_token, remember_me=remember_me)
    return UserInfoResponse(
        username=current_user.username,
        nickname=current_user.nickname,
        email=current_user.email,
        avatar=current_user.avatar,
        role=current_user.role,
        role_name=get_role_name(current_user.role),
        is_active=current_user.is_active,
        force_change_password=current_user.force_change_password or False,
        login_count=current_user.login_count or 0,
        last_login_at=current_user.last_login_at.isoformat() if current_user.last_login_at else None,
        created_at=current_user.created_at.isoformat() if current_user.created_at else None,
    )


@router.get("/permissions", response_model=PermissionInfoResponse, summary="当前权限列表")
def get_permissions(current_user: User = Depends(require_auth), db: Session = Depends(get_db)):
    """获取当前用户的角色和权限列表"""
    perms = get_user_permissions(db, current_user.role)
    return PermissionInfoResponse(
        username=current_user.username,
        role=current_user.role,
        role_name=get_role_name(current_user.role),
        permissions=perms,
    )


# ========== 个人中心 ==========

@router.get("/profile", response_model=dict, summary="个人信息")
def get_profile(current_user: User = Depends(require_auth)):
    """获取个人中心信息"""
    return {
        "code": 0,
        "data": {
            "username": current_user.username,
            "nickname": current_user.nickname,
            "email": current_user.email,
            "avatar": current_user.avatar,
            "role": current_user.role,
            "role_name": get_role_name(current_user.role),
            "is_active": current_user.is_active,
            "force_change_password": current_user.force_change_password or False,
            "login_count": current_user.login_count or 0,
            "last_login_at": current_user.last_login_at.isoformat() if current_user.last_login_at else None,
            "created_at": current_user.created_at.isoformat() if current_user.created_at else None,
        }
    }


@router.put("/profile", response_model=dict, summary="修改个人信息")
def update_profile(
    req: ProfileUpdateRequest,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """修改昵称、邮箱、头像"""
    updated_fields = []

    if req.nickname is not None:
        current_user.nickname = req.nickname
        updated_fields.append("昵称")

    if req.email is not None:
        # 检查邮箱唯一性
        existing = db.query(User).filter(
            User.email == req.email,
            User.username != current_user.username,
        ).first()
        if existing:
            raise HTTPException(status_code=409, detail="该邮箱已被其他用户使用")
        current_user.email = req.email
        updated_fields.append("邮箱")

    if req.avatar is not None:
        _push_avatar_history(db, current_user.username, current_user.avatar)
        current_user.avatar = req.avatar
        updated_fields.append("头像")

    if not updated_fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")

    current_user.updated_at = datetime.utcnow()
    db.commit()

    logger.info(f"用户 {current_user.username} 更新了: {', '.join(updated_fields)}")
    return {"code": 0, "message": f"{'、'.join(updated_fields)}更新成功"}


@router.post("/profile/change-password", response_model=dict, summary="修改密码")
def change_password(
    req: ChangePasswordRequest,
    request: Request,
    response: Response,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """修改自己的密码（成功后吊销该用户全部已有会话）"""
    # 1. 验证旧密码
    if not verify_password(req.old_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="旧密码不正确")

    # 2. 新密码不能与旧密码相同
    if verify_password(req.new_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="新密码不能与旧密码相同")

    # 3. 校验新密码强度
    valid, err_msg, _ = validate_password_strength(req.new_password)
    if not valid:
        raise HTTPException(status_code=400, detail=f"新密码不符合要求: {err_msg}")

    # 4. 更新密码并吊销该用户全部已有会话（包括当前会话）
    current_user.password_hash = hash_password(req.new_password)
    current_user.force_change_password = False  # 清除强制改密标记
    current_user.updated_at = datetime.utcnow()
    db.query(UserSession).filter(
        UserSession.username == current_user.username
    ).delete(synchronize_session=False)
    db.commit()
    clear_session_cookie(response, request)

    logger.info(f"用户 {current_user.username} 已修改密码，并吊销全部已有会话")
    return {"code": 0, "message": "密码修改成功"}


@router.get("/profile/login-history", response_model=dict, summary="登录历史")
def get_login_history(
    limit: int = 10,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """获取最近 N 条登录记录"""
    logs = (
        db.query(LoginLog)
        .filter(LoginLog.username == current_user.username)
        .order_by(LoginLog.created_at.desc())
        .limit(limit)
        .all()
    )

    items = [
        {
            "id": log.id,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent[:100] if log.user_agent else None,
            "success": log.success,
            "failure_reason": log.failure_reason,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
        for log in logs
    ]

    return {"code": 0, "data": {"total": len(items), "items": items}}


# ========== 个性化偏好 ==========

@router.get("/preferences", summary="获取个性化偏好")
def get_preferences(current_user: User = Depends(require_auth)):
    """获取当前用户的个性化偏好设置"""
    return {"code": 0, "data": current_user.preferences or {}}


@router.put("/preferences", summary="更新个性化偏好")
def update_preferences(
    req: PreferencesUpdateRequest,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """保存个性化偏好设置（按 key 浅合并写入 JSON，避免覆盖其他端已保存的字段）"""
    existing = current_user.preferences or {}
    if not isinstance(existing, dict):
        existing = {}
    merged = {**existing, **req.preferences}
    current_user.preferences = merged
    current_user.updated_at = datetime.utcnow()
    db.commit()
    return {"code": 0, "message": "偏好已保存"}


# ========== 头像上传 ==========

def detect_image_format(data: bytes) -> Optional[str]:
    """根据文件头部 magic bytes 判定真实图片格式，而非信任 Content-Type。"""
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    # WEBP: RIFF<4字节长度>WEBP
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


# 每个用户最多保留的历史头像条数（超出删除最旧项及其文件）
AVATAR_HISTORY_LIMIT = 30


def _resolve_avatar_file(avatar_url):
    """把 /avatars/xxx 形式的 URL 解析为 storage 下的真实文件路径（含越权防护）。非本地头像返回 None。"""
    from app.api.media import media_service
    if not avatar_url or "/avatars/" not in avatar_url:
        return None
    avatars_dir = media_service.storage_root / "avatars"
    rel = avatar_url.split("/avatars/", 1)[-1]
    path = (avatars_dir / rel).resolve()
    if path.exists() and str(path).startswith(str(avatars_dir.resolve())):
        return path
    return None


def _push_avatar_history(db: Session, username: str, avatar_url: str):
    """将旧头像写入历史（同 URL 去重），并限制历史条数避免文件无限累积。"""
    if not avatar_url or "/avatars/" not in avatar_url:
        return  # 仅保留本地上传的头像文件，外部 URL 不入库
    exists = db.query(AvatarHistory.id).filter(
        AvatarHistory.username == username,
        AvatarHistory.avatar_url == avatar_url,
    ).first()
    if exists:
        return
    db.add(AvatarHistory(username=username, avatar_url=avatar_url))
    count = db.query(func.count(AvatarHistory.id)).filter(
        AvatarHistory.username == username
    ).scalar() or 0
    if count > AVATAR_HISTORY_LIMIT:
        overflow = count - AVATAR_HISTORY_LIMIT
        old_items = db.query(AvatarHistory).filter(
            AvatarHistory.username == username
        ).order_by(AvatarHistory.created_at.asc(), AvatarHistory.id.asc()).limit(overflow).all()
        for it in old_items:
            f = _resolve_avatar_file(it.avatar_url)
            if f:
                try:
                    f.unlink()
                except Exception:  # noqa: BLE001
                    pass
            db.delete(it)


@router.post("/profile/avatar", summary="上传头像")
def upload_avatar(
    file: UploadFile = File(...),
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """上传头像图片，落盘 storage/avatars，返回可访问 URL 并更新 User.avatar。

    - 校验真实文件格式（magic bytes），杜绝伪造 Content-Type
    - 文件名使用随机令牌，避免被按用户名枚举
    - 上传前将旧头像保留到历史，不再删除文件（可在个人中心回看/恢复）
    """
    # 复用媒体服务单例（共享 storage_root 与路径校验）
    from app.api.media import media_service

    MAX_AVATAR = 2 * 1024 * 1024
    data = file.file.read()
    if len(data) > MAX_AVATAR:
        raise HTTPException(status_code=400, detail="头像文件不能超过 2MB")

    # 校验真实图片格式（忽略客户端声明的 Content-Type）
    ext = detect_image_format(data)
    if not ext:
        raise HTTPException(status_code=400, detail="仅支持 jpg / png / webp 格式的图片")

    avatars_dir = media_service.storage_root / "avatars"
    avatars_dir.mkdir(parents=True, exist_ok=True)

    # 保留旧头像到历史（不再删除文件）
    _push_avatar_history(db, current_user.username, current_user.avatar)

    # 随机文件名：避免按用户名枚举，且换格式也不会留下旧扩展名孤儿
    token = secrets.token_hex(16)
    save_path = avatars_dir / f"{token}.{ext}"
    save_path.write_bytes(data)

    url = media_service.get_local_url(f"avatars/{token}.{ext}")
    current_user.avatar = url
    current_user.updated_at = datetime.utcnow()
    db.commit()

    logger.info(f"用户 {current_user.username} 上传头像成功")
    return {"code": 0, "message": "头像上传成功", "data": {"avatar": url}}


@router.get("/profile/avatar/history", summary="头像历史列表")
def get_avatar_history(
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """返回当前用户的历史头像（最新在前），供个人中心回看与恢复。"""
    items = db.query(AvatarHistory).filter(
        AvatarHistory.username == current_user.username
    ).order_by(AvatarHistory.created_at.desc(), AvatarHistory.id.desc()).all()
    return {"code": 0, "data": {"items": [it.to_dict() for it in items]}}


class AvatarRestoreRequest(BaseModel):
    """恢复历史头像请求"""
    id: int = Field(..., description="历史头像记录 ID")


@router.post("/profile/avatar/restore", summary="恢复历史头像")
def restore_avatar(
    req: AvatarRestoreRequest,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """将某条历史头像设为当前头像，原当前头像同时进入历史以免丢失。"""
    item = db.query(AvatarHistory).filter(
        AvatarHistory.username == current_user.username,
        AvatarHistory.id == req.id,
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="历史头像不存在")
    _push_avatar_history(db, current_user.username, current_user.avatar)
    current_user.avatar = item.avatar_url
    current_user.updated_at = datetime.utcnow()
    db.commit()
    return {"code": 0, "message": "已恢复历史头像", "data": {"avatar": item.avatar_url}}


@router.delete("/profile/avatar/history/{item_id}", summary="删除历史头像")
def delete_avatar_history(
    item_id: int,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """删除一条历史头像记录及其磁盘文件（当前正在使用的头像不可删）。"""
    item = db.query(AvatarHistory).filter(
        AvatarHistory.username == current_user.username,
        AvatarHistory.id == item_id,
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="历史头像不存在")
    if item.avatar_url == current_user.avatar:
        raise HTTPException(status_code=400, detail="不能删除当前正在使用的头像")
    f = _resolve_avatar_file(item.avatar_url)
    if f:
        try:
            f.unlink()
        except Exception:  # noqa: BLE001
            pass
    db.delete(item)
    db.commit()
    return {"code": 0, "message": "已删除历史头像"}


# ========== 退出其他设备 ==========

@router.post("/logout-all", summary="退出其他设备")
def logout_all(
    request: Request,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """注销除当前会话外的所有设备/会话（基于 DB 会话表，多进程有效）"""
    token = extract_session_token(request) or ""
    removed = invalidate_other_sessions(db, current_user.username, token)
    return {
        "code": 0,
        "message": f"已退出其他 {removed} 个设备/会话",
        "data": {"removed": removed},
    }


# ========== 我的数据/活动统计 ==========

@router.get("/profile/stats", summary="我的数据/活动统计")
def get_profile_stats(
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """基于登录日志与用户字段聚合统计（SQL 聚合，避免全表拉取到内存）。

    统计项：累计登录次数、不同 IP 数、不同设备(UA)数、近 30 天登录次数。
    """
    username = current_user.username

    total_logins = (
        db.query(func.count(LoginLog.id))
        .filter(LoginLog.username == username)
        .scalar()
        or 0
    )
    distinct_ip_count = (
        db.query(func.count(func.distinct(LoginLog.ip_address)))
        .filter(LoginLog.username == username, LoginLog.ip_address.isnot(None))
        .scalar()
        or 0
    )
    distinct_device_count = (
        db.query(func.count(func.distinct(LoginLog.user_agent)))
        .filter(LoginLog.username == username, LoginLog.user_agent.isnot(None))
        .scalar()
        or 0
    )
    recent_30_login_count = (
        db.query(func.count(LoginLog.id))
        .filter(
            LoginLog.username == username,
            LoginLog.created_at >= datetime.utcnow() - timedelta(days=30),
        )
        .scalar()
        or 0
    )

    base = current_user.created_at or datetime.utcnow()
    account_age_days = max((datetime.utcnow() - base).days, 0)

    return {
        "code": 0,
        "data": {
            "login_count": current_user.login_count or 0,
            "account_age_days": account_age_days,
            "created_at": current_user.created_at.isoformat() if current_user.created_at else None,
            "last_login_at": current_user.last_login_at.isoformat() if current_user.last_login_at else None,
            "last_login_ip": current_user.last_login_ip,
            "distinct_ip_count": distinct_ip_count,
            "distinct_device_count": distinct_device_count,
            "recent_30_login_count": recent_30_login_count,
        },
    }


# ========== 管理员重置密码 ==========

@router.put("/users/{username}/reset-password", response_model=ResetPasswordResponse,
             summary="管理员重置密码")
def reset_user_password(
    username: str,
    current_user: User = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """管理员重置指定用户的密码（需要 super_admin 权限）"""
    # 权限检查
    if current_user.role != 'super_admin':
        raise HTTPException(status_code=403, detail="仅超级管理员可执行此操作")

    # 不能重置自己
    if username == current_user.username:
        raise HTTPException(status_code=400, detail="不能重置自己的密码")

    # 查找目标用户
    target = db.query(User).filter(User.username == username).first()
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")

    # 生成临时密码
    temp_pwd = generate_temp_password(16)
    target.password_hash = hash_password(temp_pwd)
    target.force_change_password = True  # 强制改密标记
    target.updated_at = datetime.utcnow()
    # 重置密码后吊销目标用户全部已有会话
    db.query(UserSession).filter(UserSession.username == username).delete(synchronize_session=False)
    db.commit()

    logger.warning(f"管理员 {current_user.username} 重置了用户 {username} 的密码，并吊销其全部会话")
    return ResetPasswordResponse(
        success=True,
        message=f"已为用户 {username} 重置密码，请将临时密码告知对方",
        temp_password=temp_pwd,
    )


# ========== 初始化种子数据 ==========

def init_seed_users(db: Session):
    """初始化种子管理员（首次运行时）。

    安全策略：
    - 不再创建默认 testuser 测试账号；
    - admin 密码仅从环境变量 INIT_ADMIN_PASSWORD 读取；未配置时随机生成高强度密码，
      并设置 force_change_password=True 强制首次登录改密；
    - 代码中不包含任何硬编码默认密码。
    """
    # 检查是否已有用户
    existing = db.query(User).count()
    if existing > 0:
        logger.info(f"已有 {existing} 个用户，跳过种子初始化")
        return

    env_password = (os.environ.get("INIT_ADMIN_PASSWORD") or "").strip()
    generated_password = None
    if env_password:
        admin_password = env_password
        force_change_password = False
    else:
        admin_password = generate_temp_password(20)
        force_change_password = True
        generated_password = admin_password

    # 创建初始管理员账号
    admin = User(
        username="admin",
        password_hash=hash_password(admin_password),
        nickname="系统管理员",
        email="admin@trendradar.dev",
        role="super_admin",
        is_active=True,
        force_change_password=force_change_password,
        remark="系统初始创建的超级管理员账号",
    )
    db.add(admin)
    db.commit()

    if generated_password:
        logger.warning(
            "未配置 INIT_ADMIN_PASSWORD，已为 admin 生成随机初始密码: %s "
            "（仅本次初始化显示，请立即登录并修改密码）",
            generated_password,
        )
    else:
        logger.info("种子管理员账号初始化完成: admin（密码来自 INIT_ADMIN_PASSWORD）")


def init_auth_tables():
    """确保认证相关表已创建"""
    from app.core.database import get_engine
    from app.models import UserFavorite, CasdoorExchangeCode
    _engine = get_engine()
    Base.metadata.create_all(bind=_engine, tables=[
        User.__table__,
        LoginLog.__table__,
        UserSession.__table__,
        AvatarHistory.__table__,
        UserFavorite.__table__,
        CasdoorExchangeCode.__table__,
    ])
    logger.info("认证表创建/验证完成")
