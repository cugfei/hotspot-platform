"""微信网站应用扫码登录服务（real / mock 双模式）。

设计要点：
- 复用现有独立用户体系的会话（X-Session-Token）与 RBAC（User.role）。
- 默认 mock 模式：无需微信 AppID 即可联调，扫码动作由前端「模拟扫码」按钮触发。
- 真实模式：走微信开放平台 /connect/qrconnect + code2Session 换 openid。
- 权限规则：微信登录默认创建/登录普通用户(user)；仅当后台通过绑定接口显式
  将某 openid 关联到账号并授予 super_admin 时，该微信扫码才是管理员。
"""

import logging
import secrets
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlencode
from urllib.request import urlopen

import yaml

from app.core.security import hash_password
from app.models import User

logger = logging.getLogger(__name__)

# ---- 内存态扫码票据（生产可用 Redis 替代）----
QR_SESSIONS: dict[str, dict] = {}
QR_EXPIRE_SECONDS = 300

CONFIG_PATH = (
    Path(__file__).parent.parent.parent / "trendRadar" / "config" / "config.yaml"
)


def get_wechat_config() -> dict:
    """读取 config.yaml 的 wechat 模块配置。"""
    try:
        if not CONFIG_PATH.exists():
            return {}
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        return cfg.get("wechat", {}) or {}
    except Exception as e:  # noqa: BLE001
        logger.warning("读取微信配置失败: %s", e)
        return {}


def _is_real_mode(cfg: dict) -> bool:
    """判断是否使用真实微信开放平台扫码登录。

    需要：enabled=true、配置了 appid 与 secret、且未显式开启 mock_mode。
    只要配置不完整（缺 appid/secret）即使期望真实模式，也回退 mock 并告警，
    避免「以为开了真实登录实际还是模拟」的误导。
    """
    enabled = bool(cfg.get("enabled"))
    appid = cfg.get("appid")
    secret = cfg.get("secret")
    mock_mode = bool(cfg.get("mock_mode", True))
    real = enabled and bool(appid) and bool(secret) and not mock_mode
    if enabled and not mock_mode and (not appid or not secret):
        logger.warning(
            "微信登录已开启真实模式(real)但缺少 appid/secret，已回退到 mock 模式。"
            "请在 wechat.appid / wechat.secret 中填写微信开放平台「网站应用」的凭证后才会生效。"
        )
    return real


def prepare_qr(
    remember_me: bool,
    base_url: str,
    bind_target: Optional[str] = None,
) -> dict:
    """申请一个扫码票据，返回二维码内容。
    当 bind_target 指定平台用户名时，该票据用于把扫码得到的微信账号「绑定」到该用户，
    而不是创建/登录账号。"""
    ticket = uuid.uuid4().hex
    cfg = get_wechat_config()
    base = base_url.rstrip("/")

    if _is_real_mode(cfg):
        redirect_uri = cfg.get("redirect_uri") or f"{base}/api/wechat-login/qr/callback"
        params = {
            "appid": cfg["appid"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "snsapi_login",
            "state": ticket,
        }
        qr_url = (
            "https://open.weixin.qq.com/connect/qrconnect?"
            + urlencode(params)
            + "#wechat_redirect"
        )
        mode = "wechat"
        qr_content = ""
    else:
        # mock 模式：二维码内容即「模拟扫码」URL（手机扫码或点击按钮触发）
        qr_content = f"{base}/api/wechat-login/qr/mock-scan?ticket={ticket}"
        mode = "mock"
        qr_url = ""

    QR_SESSIONS[ticket] = {
        "status": "pending",
        "openid": None,
        "unionid": None,
        "nickname": None,
        "avatar": None,
        "remember_me": remember_me,
        "created_at": time.time(),
        "bind_target": bind_target,
        "op": "bind" if bind_target else "login",
    }
    _cleanup_expired()
    return {"ticket": ticket, "mode": mode, "qr_url": qr_url, "qr_content": qr_content}


def prepare_bind_qr(username: str, base_url: str) -> dict:
    """为后台「绑定某平台用户的微信」准备扫码票据。绑定目标为该 username。"""
    if not username:
        raise ValueError("缺少绑定目标用户名")
    return prepare_qr(False, base_url, bind_target=username)


def _cleanup_expired() -> None:
    now = time.time()
    expired = [
        t for t, s in QR_SESSIONS.items() if now - s["created_at"] > QR_EXPIRE_SECONDS
    ]
    for t in expired:
        QR_SESSIONS.pop(t, None)


def get_qr_status(ticket: str) -> dict:
    s = QR_SESSIONS.get(ticket)
    if not s:
        return {"status": "expired"}
    if time.time() - s["created_at"] > QR_EXPIRE_SECONDS:
        QR_SESSIONS.pop(ticket, None)
        return {"status": "expired"}
    return {
        "status": s["status"],
        "op": s.get("op"),
        "bind_target": s.get("bind_target"),
        "openid": s.get("openid"),
        "nickname": s.get("nickname"),
    }


def mock_scan(ticket: str) -> dict:
    """开发/演示模式：模拟用户扫码完成授权。真实模式下禁用，避免绕过真实微信授权。"""
    cfg = get_wechat_config()
    if _is_real_mode(cfg):
        return {"ok": False, "reason": "real_mode_disabled"}
    s = QR_SESSIONS.get(ticket)
    if not s:
        return {"ok": False, "reason": "expired"}
    if time.time() - s["created_at"] > QR_EXPIRE_SECONDS:
        QR_SESSIONS.pop(ticket, None)
        return {"ok": False, "reason": "expired"}
    s["status"] = "scanned"
    s["openid"] = "mock_openid_" + uuid.uuid4().hex[:12]
    s["unionid"] = "mock_unionid_" + uuid.uuid4().hex[:12]
    s["nickname"] = "微信测试用户"
    s["status"] = "authorized"
    return {"ok": True, "op": s.get("op"), "bind_target": s.get("bind_target")}


def finalize_bind(session, ticket: str, role: Optional[str] = None) -> User:
    """后台扫码绑定的最终确认：把已授权的微信账号绑定到 bind_target 用户。"""
    s = QR_SESSIONS.get(ticket)
    if not s or s.get("status") != "authorized" or not s.get("openid"):
        raise ValueError("未完成")
    if s.get("op") != "bind" or not s.get("bind_target"):
        raise ValueError("非绑定票据")
    user = admin_bind_wechat(
        session,
        s["bind_target"],
        s["openid"],
        s.get("unionid"),
        s.get("nickname"),
        s.get("avatar"),
        role,
    )
    QR_SESSIONS.pop(ticket, None)
    return user


def exchange_code(code: str, cfg: dict) -> dict:
    """用授权 code 换取 access_token / openid（微信开放平台网站应用）。"""
    url = (
        "https://api.weixin.qq.com/sns/oauth2/access_token?"
        + urlencode(
            {
                "appid": cfg["appid"],
                "secret": cfg["secret"],
                "code": code,
                "grant_type": "authorization_code",
            }
        )
    )
    with urlopen(url, timeout=10) as resp:
        data = yaml.safe_load(resp.read().decode("utf-8")) or {}
    if "errcode" in data:
        raise RuntimeError(f"微信换码失败: {data}")
    return data


def fetch_userinfo(access_token: str, openid: str) -> dict:
    """用网页授权 access_token + openid 拉取微信用户资料（昵称/头像）。

    对应接口：https://api.weixin.qq.com/sns/userinfo
    用于让真实扫码登录创建/绑定的账号携带真实昵称与头像，而不是「微信用户xxxx」。
    """
    url = (
        "https://api.weixin.qq.com/sns/userinfo?"
        + urlencode({"access_token": access_token, "openid": openid, "lang": "zh_CN"})
    )
    try:
        with urlopen(url, timeout=10) as resp:
            data = yaml.safe_load(resp.read().decode("utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取微信用户资料异常: %s", e)
        return {}

    if "errcode" in data:
        logger.warning("拉取微信用户资料失败: %s", data)
        return {}
    return data


def handle_callback(code: str, state: str) -> str:
    """真实模式回跳：换 openid 并标记票据已授权，返回 ticket。"""
    s = QR_SESSIONS.get(state)
    if not s:
        raise ValueError("invalid_state")
    cfg = get_wechat_config()
    token_data = exchange_code(code, cfg)
    s["openid"] = token_data.get("openid")
    s["unionid"] = token_data.get("unionid")

    # 真实模式下拉取微信用户资料（昵称/头像），使登录账号带真实信息
    access_token = token_data.get("access_token")
    if s["openid"] and access_token:
        wx_user = fetch_userinfo(access_token, s["openid"])
        if wx_user:
            s["nickname"] = wx_user.get("nickname")
            s["avatar"] = wx_user.get("headimgurl")
            s["unionid"] = wx_user.get("unionid") or s["unionid"]
            logger.info("已拉取微信用户资料: openid=%s nickname=%s", s["openid"], s["nickname"])

    s["status"] = "authorized"
    return state


def _sanitize_suffix(openid: str) -> str:
    alnum = [c for c in openid if c.isalnum()]
    return "".join(alnum[-8:]) or uuid.uuid4().hex[:8]


def map_openid_to_user(session, openid: str, info: dict) -> User:
    """openid -> 平台账号：不存在则自动建号（默认 user 角色）。"""
    user = session.query(User).filter(User.wechat_openid == openid).first()
    if user:
        if not user.is_active:
            raise PermissionError("该账号已被禁用")
    else:
        base = "wx_" + _sanitize_suffix(openid)
        username = base
        n = 1
        while session.query(User).filter(User.username == username).first():
            username = f"{base}{n}"
            n += 1
        nickname = info.get("nickname") or f"微信用户{_sanitize_suffix(openid)}"
        user = User(
            username=username,
            password_hash=hash_password(secrets.token_hex(16)),
            nickname=nickname,
            avatar=info.get("avatar"),
            role="user",
            is_active=True,
            wechat_openid=openid,
            wechat_unionid=info.get("unionid"),
            wechat_nickname=nickname,
            wechat_avatar=info.get("avatar"),
            wechat_bound=False,
        )
        session.add(user)
        session.commit()
        session.refresh(user)

    user.last_login_at = datetime.now()
    user.login_count = (user.login_count or 0) + 1
    session.commit()
    return user


def admin_bind_wechat(
    session,
    username: str,
    openid: Optional[str],
    unionid: Optional[str] = None,
    nickname: Optional[str] = None,
    avatar: Optional[str] = None,
    role: Optional[str] = None,
) -> User:
    """后台将微信绑定到平台账号（可同时授予 super_admin）。仅超级管理员调用。"""
    user = session.query(User).filter(User.username == username).first()
    if not user:
        raise LookupError("user_not_found")

    if openid:
        conflict = (
            session.query(User)
            .filter(User.wechat_openid == openid, User.username != username)
            .first()
        )
        if conflict:
            raise ValueError("openid_conflict")
        user.wechat_openid = openid
        user.wechat_bound = True
    if unionid:
        user.wechat_unionid = unionid
    if nickname:
        user.wechat_nickname = nickname
    if avatar:
        user.wechat_avatar = avatar
    if role in ("super_admin", "user"):
        user.role = role

    session.commit()
    session.refresh(user)
    return user


def admin_unbind_wechat(session, username: str) -> User:
    """后台解绑微信。"""
    user = session.query(User).filter(User.username == username).first()
    if not user:
        raise LookupError("user_not_found")
    user.wechat_openid = None
    user.wechat_unionid = None
    user.wechat_bound = False
    session.commit()
    session.refresh(user)
    return user
