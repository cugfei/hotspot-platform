# coding=utf-8
"""
RBAC 权限校验中间件

提供 FastAPI 依赖注入，用于接口级别的权限控制：
- require_permission("user:list")   → 校验用户是否拥有指定权限
- require_superuser()               → 仅允许超级管理员访问
- get_current_user()                → 获取当前登录用户信息（含角色）
"""

import logging
from typing import Optional, List, Dict, Any
from fastapi import Depends, HTTPException, Request, Header
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# 安全方案：支持从 Header 获取用户名（与前端 localStorage 配合）
security = HTTPBearer(auto_error=False)


def _extract_username_from_request(request: Request) -> Optional[str]:
    """
    从请求中提取用户名。

    仅接受服务端 Session Token（X-Session-Token 请求头，或登录时下发的
    HttpOnly 会话 Cookie）并校验其对应的 UserSession；彻底移除可伪造的
    X-Username 请求头与未签名的 trendradar_user Cookie 回退。

    Returns:
        用户名或 None
    """
    try:
        from app.api.auth import extract_session_token, get_current_user_from_token
        session_token = extract_session_token(request)
        if not session_token:
            return None
        user = get_current_user_from_token(session_token)
        if user and getattr(user, "is_active", False):
            return user.username
    except Exception:
        pass
    return None


async def get_current_user(
    request: Request,
) -> Dict[str, Any]:
    """
    获取当前登录用户的基本信息（不含权限校验）

    用于需要知道"谁在操作"但不限制权限的场景。
    优先从独立用户体系 User 表获取，回退到 SSO 服务。

    Raises:
        HTTPException(401): 未提供身份信息或 Token 已过期

    Returns:
        {"username": str, "role": str}
    """
    from app.services.sso_service import get_sso_service, DEFAULT_ROLE
    from app.models import User, get_db

    username = _extract_username_from_request(request)
    if not username:
        raise HTTPException(
            status_code=401,
            detail="未登录：请先登录后再访问",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 优先从独立用户体系 User 表查询
    db = next(get_db())
    try:
        local_user = db.query(User).filter_by(username=username).first()
        if local_user:
            if not local_user.is_active:
                raise HTTPException(
                    status_code=401,
                    detail="账号已被禁用或登录已过期",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return {
                "username": username,
                "role": local_user.role,
            }
    finally:
        db.close()

    # 回退到 SSO 服务（Token 已在 _extract_username_from_request 中完成服务端校验）
    sso = get_sso_service()
    user_info = sso.get_current_user_info(username)

    if not user_info:
        raise HTTPException(
            status_code=401,
            detail="登录已过期，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return {
        "username": username,
        "role": user_info.get("role", DEFAULT_ROLE),
    }


async def get_current_user_role(
    request: Request,
) -> str:
    """
    获取当前用户的角色标识

    用于前端判断菜单/按钮显隐等轻量场景。

    Returns:
        角色标识: "super_admin" | "user"
    """
    from app.services.sso_service import get_sso_service, DEFAULT_ROLE
    from app.models import User, get_db

    username = _extract_username_from_request(request)
    if not username:
        return None  # 未登录时返回 None，由调用方决定处理方式

    # 优先以本地 User 表的角色为准
    db = next(get_db())
    try:
        local_user = db.query(User).filter_by(username=username).first()
        if local_user:
            if not local_user.is_active:
                return None
            return local_user.role
    finally:
        db.close()

    sso = get_sso_service()
    return sso.get_current_user_role(username)


def _get_role_permissions(role_id: str) -> List[str]:
    """
    查询指定角色的所有权限标识列表

    Args:
        role_id: 角色标识 ("super_admin" | "user")

    Returns:
        权限标识列表，如 ["user:list", "hotspot:view", ...]
    """
    try:
        from app.models import get_session_factory, RolePermission
        session_factory = get_session_factory()
        db = session_factory()
        try:
            perms = (
                db.query(RolePermission.permission_id)
                .filter_by(role_id=role_id)
                .all()
            )
            return [p.permission_id for p in perms]
        finally:
            db.close()
    except Exception as e:
        logger.error(f"查询角色 {role_id} 的权限失败: {e}")
        return []


def get_user_permissions(username: str) -> List[str]:
    """
    获取指定用户的所有权限标识

    流程：查用户角色 → 查角色权限 → 返回权限列表

    Args:
        username: 用户名

    Returns:
        权限标识列表
    """
    from app.services.sso_service import get_sso_service

    sso = get_sso_service()
    role = sso.get_current_user_role(username)

    if not role:
        return []

    return _get_role_permissions(role)


def require_permission(permission_id: str):
    """
    权限校验依赖工厂函数

    用法示例：
        @router.get("/users", dependencies=[Depends(require_permission("user:list"))])
        async def list_users(): ...

        @router.put("/users/{username}", dependencies=[Depends(require_permission("user:edit"))])
        async def update_user(...): ...

    Args:
        permission_id: 需要校验的权限标识，如 "user:list"

    Returns:
        FastAPI 可调用依赖

    Raises:
        HTTPException(401): 未登录
        HTTPException(403): 无该权限
    """

    async def _check_permission(
        request: Request,
    ) -> Dict[str, Any]:
        """内部校验逻辑"""
        from app.services.sso_service import get_sso_service, DEFAULT_ROLE
        from app.models import User, get_db

        # 1. 提取用户名（仅接受服务端 Session Token）
        username = _extract_username_from_request(request)
        if not username:
            raise HTTPException(
                status_code=401,
                detail="未登录：请先登录",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # 2. 验证登录状态（优先从独立用户体系 User 表查询）
        db = next(get_db())
        try:
            local_user = db.query(User).filter_by(username=username).first()
            if local_user and not local_user.is_active:
                raise HTTPException(
                    status_code=401,
                    detail="账号已被禁用或登录已过期",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if local_user and local_user.is_active:
                role = local_user.role
                # 超级管理员放行所有请求
                if role == "super_admin":
                    logger.debug(f"[RBAC] 超级管理员 {username} 放行: {permission_id}")
                    return {
                        "username": username,
                        "role": role,
                        "permission_id": permission_id,
                    }
                # 普通用户：检查权限
                user_perms = _get_role_permissions(role)
                if permission_id in user_perms:
                    logger.debug(f"[RBAC] 用户 {username}({role}) 拥有权限: {permission_id}")
                    return {
                        "username": username,
                        "role": role,
                        "permission_id": permission_id,
                    }
                # 无权限
                raise HTTPException(
                    status_code=403,
                    detail=f"权限不足: 需要 [{permission_id}]",
                )
        finally:
            db.close()

        # 回退到 SSO 服务验证
        sso = get_sso_service()
        user_info = sso.get_current_user_info(username)
        if not user_info:
            raise HTTPException(
                status_code=401,
                detail="登录已过期，请重新登录",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # SSO 用户：超级管理员放行
        role = user_info.get("role", DEFAULT_ROLE)
        if role == "super_admin":
            logger.debug(f"[RBAC] 超级管理员 {username} 放行: {permission_id}")
            return {
                "username": username,
                "role": role,
                "permission_id": permission_id,
            }

        # SSO 普通用户：检查权限
        user_perms = _get_role_permissions(role)
        if permission_id in user_perms:
            logger.debug(f"[RBAC] 用户 {username}({role}) 拥有权限: {permission_id}")
            return {
                "username": username,
                "role": role,
                "permission_id": permission_id,
            }

        # 无权限 → 403
        logger.warning(
            f"[RBAC] 权限拒绝: 用户={username}, 角色={role}, "
            f"所需权限={permission_id}, 拥有权限={user_perms}"
        )
        raise HTTPException(
            status_code=403,
            detail=f"权限不足：需要 [{permission_id}] 权限",
        )

    return _check_permission


def require_superuser():
    """
    仅超级管理员可访问的依赖

    比 require_permission 更严格，不检查具体权限，
    只要求角色为 super_admin。

    Returns:
        FastAPI 可调用依赖
    """

    async def _check_superadmin(request: Request) -> Dict[str, Any]:
        from app.services.sso_service import get_sso_service
        from app.models import User, get_db

        username = _extract_username_from_request(request)
        if not username:
            raise HTTPException(status_code=401, detail="未登录")

        role = None
        db = next(get_db())
        try:
            local_user = db.query(User).filter_by(username=username).first()
            if local_user:
                if not local_user.is_active:
                    raise HTTPException(status_code=401, detail="账号已被禁用或登录已过期")
                role = local_user.role
        finally:
            db.close()

        if role is None:
            sso = get_sso_service()
            role = sso.get_current_user_role(username)

        if not role or role != "super_admin":
            logger.warning(f"[RBAC] 非管理员拒绝: 用户={username}, 角色={role}")
            raise HTTPException(
                status_code=403,
                detail="此功能仅限超级管理员使用",
            )

        return {"username": username, "role": role}

    return _check_superadmin


# ========== 辅助工具函数 ==========

def check_has_permission(username: str, permission_id: str) -> bool:
    """
    同步检查用户是否拥有某权限（用于非 FastAPI 场景，如业务逻辑中）

    Args:
        username: 用户名
        permission_id: 权限标识

    Returns:
        是否拥有权限
    """
    from app.services.sso_service import get_sso_service, DEFAULT_ROLE

    sso = get_sso_service()
    role = sso.get_current_user_role(username)

    if role == "super_admin":
        return True

    perms = _get_role_permissions(role)
    return permission_id in perms


def invalidate_user_cache(username: str) -> None:
    """
    清除用户的缓存信息（角色变更后调用）

    当管理员的修改了某用户的角色后，应调用此方法清除缓存，
    使其下次请求时重新查询数据库。

    Args:
        username: 要清除缓存的用户名
    """
    from app.services.sso_service import get_sso_service

    sso = get_sso_service()
    # 清除 Token 缓存，强制下次重新登录或刷新
    if hasattr(sso, '_token_cache') and username in sso._token_cache:
        del sso._token_cache[username]
        logger.info(f"[RBAC] 已清除用户 {username} 的缓存")
