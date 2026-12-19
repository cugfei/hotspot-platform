# coding=utf-8
"""Casdoor 统一身份认证服务（OIDC Authorization Code + PKCE）。

配置全部来自环境变量（启动时自动加载项目根目录 .env，已存在的环境变量优先）：
    CASDOOR_ENABLED / CASDOOR_ENDPOINT / CASDOOR_CLIENT_ID / CASDOOR_CLIENT_SECRET
    CASDOOR_ORGANIZATION / CASDOOR_APPLICATION / CASDOOR_REDIRECT_URI
    CASDOOR_SCOPES / CASDOOR_STATE_SECRET / CASDOOR_SUPER_ADMIN_USERS

说明：
- 不保存 Casdoor 用户密码，只交换 code / 校验 id_token / 读取 userinfo。
- 本地用户只按 casdoor_sub 关联；首次登录自动建号，不按用户名接管已有本地账号。
- 仅当用户属于 CASDOOR_ORGANIZATION、Casdoor isAdmin=true 且用户名在
  CASDOOR_SUPER_ADMIN_USERS 白名单内时，才映射为 super_admin。
- state + code_verifier + 绑定令牌放在 HMAC 签名的 HttpOnly Cookie 中，跨进程/重启有效。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import httpx

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
STATE_COOKIE_NAME = "casdoor_oauth_state"
STATE_TTL_SECONDS = 600
DISCOVERY_TTL_SECONDS = 3600
JWKS_TTL_SECONDS = 3600
DEFAULT_ENDPOINT = "https://sso.yizhidao858.com"
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_一-鿿]{2,20}$")


class CasdoorError(Exception):
    """Casdoor 配置/协议/校验错误。"""


class CasdoorForbidden(CasdoorError):
    """Casdoor 用户被禁用或本地账号被禁用。"""


def _parse_super_admin_users(raw: Optional[str]) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip() for item in raw.split(",") if item.strip())


@dataclass
class CasdoorConfig:
    enabled: bool
    endpoint: str
    client_id: str
    client_secret: str
    organization: str
    application: str
    redirect_uri: str
    scopes: str
    state_secret: str
    super_admin_users: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls) -> "CasdoorConfig":
        endpoint = (os.environ.get("CASDOOR_ENDPOINT") or DEFAULT_ENDPOINT).rstrip("/")
        client_id = (os.environ.get("CASDOOR_CLIENT_ID") or "").strip()
        client_secret = (os.environ.get("CASDOOR_CLIENT_SECRET") or "").strip()
        raw_enabled = (os.environ.get("CASDOOR_ENABLED") or "").strip().lower()
        enabled_flag = raw_enabled in ("1", "true", "yes", "on")
        raw_state_secret = (os.environ.get("CASDOOR_STATE_SECRET") or "").strip()
        if not raw_state_secret:
            _warn_missing_state_secret_once()
        return cls(
            enabled=bool(enabled_flag and client_id and client_secret),
            endpoint=endpoint,
            client_id=client_id,
            client_secret=client_secret,
            organization=(os.environ.get("CASDOOR_ORGANIZATION") or "built-in").strip(),
            application=(os.environ.get("CASDOOR_APPLICATION") or "hotspot-platform").strip(),
            redirect_uri=(
                os.environ.get("CASDOOR_REDIRECT_URI")
                or "http://localhost:8000/api/auth/casdoor/callback"
            ).strip(),
            scopes=(os.environ.get("CASDOOR_SCOPES") or "openid profile email").strip(),
            state_secret=(raw_state_secret or client_secret or "casdoor-state-fallback").strip(),
            super_admin_users=_parse_super_admin_users(os.environ.get("CASDOOR_SUPER_ADMIN_USERS")),
        )


_env_loaded = False
_env_lock = threading.Lock()
_state_secret_warning_emitted = False


def _warn_missing_state_secret_once() -> None:
    """CASDOOR_STATE_SECRET 缺失时仅告警一次，避免每次请求刷屏。"""
    global _state_secret_warning_emitted
    if _state_secret_warning_emitted:
        return
    _state_secret_warning_emitted = True
    logger.warning(
        "CASDOOR_STATE_SECRET 未配置，将回退使用 client_secret 作为 state Cookie 签名密钥；"
        "生产环境建议配置独立的随机密钥"
    )


def load_env() -> None:
    """加载项目根目录 .env（仅一次，不覆盖已有环境变量）。"""
    global _env_loaded
    if _env_loaded:
        return
    with _env_lock:
        if _env_loaded:
            return
        try:
            from dotenv import load_dotenv

            load_dotenv(ROOT / ".env", override=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug("加载 .env 跳过: %s", exc)
        _env_loaded = True


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return _b64url_encode(digest)


def _url_origin(url: Any) -> Optional[tuple[str, str, int]]:
    try:
        parts = urlsplit(str(url))
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            return None
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        return (parts.scheme.lower(), parts.hostname.lower(), port)
    except Exception:  # noqa: BLE001
        return None


def _validate_discovery_endpoints(data: dict, endpoint: str) -> None:
    base_origin = _url_origin(endpoint)
    if base_origin is None:
        raise CasdoorError("CASDOOR_ENDPOINT 必须是合法的 http(s) URL")
    for key in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri"):
        value = data.get(key)
        origin = _url_origin(value)
        if origin is None:
            raise CasdoorError(f"Casdoor OIDC 端点 {key} 不是合法的 http(s) URL")
        if origin != base_origin:
            raise CasdoorError(f"Casdoor OIDC 端点 {key} 与 CASDOOR_ENDPOINT 不同源")
    for key in ("issuer", "end_session_endpoint"):
        value = data.get(key)
        if value:
            origin = _url_origin(value)
            if origin is None or origin != base_origin:
                raise CasdoorError(f"Casdoor OIDC 字段 {key} 与 CASDOOR_ENDPOINT 不同源")


def sanitize_next(next_path: Optional[str]) -> str:
    """只允许站内相对路径，防止开放重定向。"""
    if not next_path:
        return "/"
    value = next_path.strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if any(ord(ch) < 32 for ch in value):
        return "/"
    return value


class CasdoorService:
    def __init__(self, config: Optional[CasdoorConfig] = None):
        load_env()
        self.config = config or CasdoorConfig.from_env()
        self._lock = threading.Lock()
        self._discovery_cache: dict[str, tuple[float, dict]] = {}
        self._jwks_cache: dict[str, tuple[float, dict]] = {}

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise CasdoorError("Casdoor 统一登录未启用或未配置完整")

    # ---------- OIDC 元数据 ----------

    def get_discovery(self, force: bool = False) -> dict:
        self._require_enabled()
        url = f"{self.config.endpoint}/.well-known/openid-configuration"
        now = time.time()
        with self._lock:
            cached = self._discovery_cache.get(url)
            if cached and not force and cached[0] > now:
                return cached[1]
        try:
            resp = httpx.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise CasdoorError(f"获取 Casdoor OIDC 配置失败: {exc}") from exc
        for key in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri", "issuer"):
            if not data.get(key):
                raise CasdoorError(f"Casdoor OIDC 配置缺少字段: {key}")
        _validate_discovery_endpoints(data, self.config.endpoint)
        with self._lock:
            self._discovery_cache[url] = (now + DISCOVERY_TTL_SECONDS, data)
        return data

    def get_jwks(self, force: bool = False) -> dict:
        self._require_enabled()
        discovery = self.get_discovery()
        url = discovery["jwks_uri"]
        now = time.time()
        with self._lock:
            cached = self._jwks_cache.get(url)
            if cached and not force and cached[0] > now:
                return cached[1]
        try:
            resp = httpx.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise CasdoorError(f"获取 Casdoor JWKS 失败: {exc}") from exc
        if not isinstance(data, dict) or not data.get("keys"):
            raise CasdoorError("Casdoor JWKS 响应无效")
        with self._lock:
            self._jwks_cache[url] = (now + JWKS_TTL_SECONDS, data)
        return data

    # ---------- state cookie ----------

    def _sign(self, payload_b64: str) -> str:
        sig = hmac.new(
            self.config.state_secret.encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).digest()
        return _b64url_encode(sig)

    def create_state_cookie(
        self,
        next_path: str = "/",
        remember_me: bool = False,
        redirect_uri: Optional[str] = None,
    ) -> tuple[str, dict[str, Any]]:
        self._require_enabled()
        state = secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(64)
        payload = {
            "state": state,
            "code_verifier": code_verifier,
            "next": sanitize_next(next_path),
            "remember_me": bool(remember_me),
            "redirect_uri": redirect_uri or self.config.redirect_uri,
            "nonce": secrets.token_urlsafe(16),
            "bind": secrets.token_urlsafe(24),
            "ts": int(time.time()),
        }
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        payload_b64 = _b64url_encode(raw)
        cookie_value = f"{payload_b64}.{self._sign(payload_b64)}"
        return cookie_value, payload

    def verify_state_cookie(self, cookie_value: Optional[str]) -> dict[str, Any]:
        self._require_enabled()
        if not cookie_value or "." not in cookie_value:
            raise CasdoorError("state_invalid")
        payload_b64, sig = cookie_value.rsplit(".", 1)
        expected = self._sign(payload_b64)
        if not hmac.compare_digest(sig, expected):
            raise CasdoorError("state_invalid")
        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise CasdoorError("state_invalid") from exc
        ts = int(payload.get("ts") or 0)
        if not ts or abs(int(time.time()) - ts) > STATE_TTL_SECONDS:
            raise CasdoorError("state_invalid")
        if (
            not payload.get("state")
            or not payload.get("code_verifier")
            or not payload.get("bind")
            or not payload.get("nonce")
        ):
            raise CasdoorError("state_invalid")
        return payload

    # ---------- 授权 / 换取 token / 校验 ----------

    def build_authorize_url(
        self,
        state: str,
        code_challenge: str,
        redirect_uri: Optional[str] = None,
        nonce: Optional[str] = None,
    ) -> str:
        self._require_enabled()
        discovery = self.get_discovery()
        params = {
            "client_id": self.config.client_id,
            "redirect_uri": redirect_uri or self.config.redirect_uri,
            "response_type": "code",
            "scope": self.config.scopes,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if nonce:
            params["nonce"] = nonce
        sep = "&" if "?" in discovery["authorization_endpoint"] else "?"
        return f"{discovery['authorization_endpoint']}{sep}{urlencode(params)}"

    def exchange_code(self, code: str, code_verifier: str, redirect_uri: str) -> dict:
        self._require_enabled()
        if not code:
            raise CasdoorError("missing_code")
        discovery = self.get_discovery()
        form = {
            "grant_type": "authorization_code",
            "client_id": self.config.client_id,
            "client_secret": self.config.client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        try:
            resp = httpx.post(
                discovery["token_endpoint"],
                data=form,
                headers={"Accept": "application/json"},
                timeout=20,
            )
        except Exception as exc:  # noqa: BLE001
            raise CasdoorError(f"Casdoor token 请求失败: {exc}") from exc
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise CasdoorError(f"Casdoor token 响应无效: HTTP {resp.status_code}") from exc
        if resp.status_code >= 400 or data.get("error"):
            msg = data.get("error_description") or data.get("error") or f"HTTP {resp.status_code}"
            raise CasdoorError(f"Casdoor 换取 token 失败: {msg}")
        if not data.get("access_token"):
            raise CasdoorError("Casdoor token 响应缺少 access_token")
        return data

    def validate_id_token(self, id_token: Optional[str], nonce: Optional[str] = None) -> dict:
        self._require_enabled()
        if not id_token:
            raise CasdoorError("Casdoor 未返回 id_token")
        discovery = self.get_discovery()

        claims: Optional[dict] = None
        last_exc: Optional[Exception] = None
        for attempt in (0, 1):
            try:
                current_jwks = self.get_jwks(force=(attempt == 1))
            except CasdoorError as exc:
                last_exc = exc
                if attempt == 0:
                    continue
                raise
            try:
                from joserfc import jwt
                from joserfc.jwk import KeySet

                key_set = KeySet.import_key_set(current_jwks)
                token = jwt.decode(
                    id_token,
                    key_set,
                    algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512"],
                )
                claims = dict(token.claims)
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt == 0:
                    logger.info("id_token 解签失败，强制刷新 JWKS 后重试一次: %s", exc)
                    continue
                raise CasdoorError(f"id_token 校验失败: {exc}") from exc
        if claims is None:
            raise CasdoorError(f"id_token 校验失败: {last_exc}")

        now = int(time.time())
        leeway = 60
        exp = claims.get("exp")
        nbf = claims.get("nbf")
        iat = claims.get("iat")
        if not isinstance(exp, (int, float)) or now - leeway >= exp:
            raise CasdoorError("id_token 已过期")
        if isinstance(nbf, (int, float)) and nbf > now + leeway:
            raise CasdoorError("id_token 尚未生效")
        if isinstance(iat, (int, float)) and iat > now + leeway:
            raise CasdoorError("id_token 签发时间异常")

        issuer = discovery.get("issuer", "").rstrip("/")
        token_iss = str(claims.get("iss") or "").rstrip("/")
        if issuer and token_iss != issuer:
            raise CasdoorError("id_token iss 不匹配")

        aud = claims.get("aud")
        if isinstance(aud, list):
            aud_list = [str(a) for a in aud if a is not None]
        elif aud is not None:
            aud_list = [str(aud)]
        else:
            aud_list = []
        if self.config.client_id not in aud_list:
            raise CasdoorError("id_token aud 不匹配")
        if len(aud_list) > 1:
            azp = claims.get("azp")
            if not azp or not hmac.compare_digest(str(azp), self.config.client_id):
                raise CasdoorError("id_token azp 不匹配")

        if nonce:
            token_nonce = claims.get("nonce")
            if not token_nonce or not hmac.compare_digest(str(token_nonce), str(nonce)):
                raise CasdoorError("id_token nonce 不匹配")
        return claims

    def fetch_userinfo(self, access_token: str) -> dict:
        self._require_enabled()
        discovery = self.get_discovery()
        try:
            resp = httpx.get(
                discovery["userinfo_endpoint"],
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                timeout=20,
            )
        except Exception as exc:  # noqa: BLE001
            raise CasdoorError(f"Casdoor userinfo 请求失败: {exc}") from exc
        if resp.status_code >= 400:
            raise CasdoorError(f"Casdoor userinfo 失败: HTTP {resp.status_code}")
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise CasdoorError("Casdoor userinfo 响应无效") from exc
        if not isinstance(data, dict):
            raise CasdoorError("Casdoor userinfo 响应格式错误")
        if data.get("error"):
            raise CasdoorError(f"Casdoor userinfo 错误: {data.get('error')}")
        return data

    def build_logout_url(self, redirect_uri: Optional[str] = None) -> Optional[str]:
        if not self.enabled:
            return None
        try:
            discovery = self.get_discovery()
        except CasdoorError:
            return None
        endpoint = discovery.get("end_session_endpoint")
        if not endpoint:
            return None
        if redirect_uri:
            return f"{endpoint}?{urlencode({'redirect_uri': redirect_uri})}"
        return endpoint


# ---------- 本地用户映射 ----------

EMAIL_RE = re.compile(r"^[^@]+@[^@]+\.[^@]+$")


def _sanitize_email(value: Any) -> Optional[str]:
    if not value:
        return None
    text = str(value).strip()
    if not text or len(text) > 255 or not EMAIL_RE.match(text):
        return None
    return text


def _sanitize_avatar(value: Any) -> Optional[str]:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
    except Exception:  # noqa: BLE001
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return text


def _sanitize_username(raw: str, sub: str) -> str:
    base = (raw or "").strip()
    base = re.sub(r"[^a-zA-Z0-9_一-鿿]", "_", base)
    if len(base) < 2:
        base = "cd_" + re.sub(r"[^a-zA-Z0-9]", "", sub or "")[:8]
    if len(base) < 2:
        base = "cd_" + secrets.token_hex(4)
    if len(base) > 20:
        base = base[:20]
    if not USERNAME_RE.match(base):
        base = "cd_" + secrets.token_hex(4)
    return base


def _unique_username(db, base: str) -> str:
    from app.models import User

    candidate = base
    n = 1
    while db.query(User).filter(User.username == candidate).first():
        suffix = str(n)
        candidate = f"{base[:20 - len(suffix)]}{suffix}"
        n += 1
    return candidate


def _safe_compare(a: Any, b: Any) -> bool:
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def map_casdoor_user(db, claims: dict, userinfo: dict, config: Optional[CasdoorConfig] = None):
    """将 Casdoor 身份映射/同步为本地 User。

    - 只按 casdoor_sub 查找本地账号；绝不按用户名自动接管未绑定账号；
    - 严格校验 id_token 与 userinfo 的 sub 一致、组织/owner 等于配置组织；
    - 仅组织匹配 + isAdmin=true + 用户名在 CASDOOR_SUPER_ADMIN_USERS 白名单内才授予 super_admin；
    - isForbidden / 本地 is_active=False / locked_until 未到期 -> CasdoorForbidden。
    """
    from sqlalchemy.exc import IntegrityError

    from app.core.security import hash_password
    from app.models import User

    if config is None:
        config = CasdoorConfig.from_env()

    claim_sub = str(claims.get("sub") or "").strip()
    userinfo_sub = str(userinfo.get("sub") or "").strip()
    if not claim_sub or not userinfo_sub:
        raise CasdoorError("Casdoor 用户缺少 sub")
    if not _safe_compare(claim_sub, userinfo_sub):
        raise CasdoorError("userinfo sub 与 id_token sub 不一致")
    sub = claim_sub

    # 严格校验组织/owner，防止跨组织账号混入
    token_owner = str(claims.get("owner") or claims.get("organization") or "").strip()
    if token_owner != config.organization:
        raise CasdoorError("Casdoor 用户组织不匹配")
    userinfo_owner = str(userinfo.get("owner") or userinfo.get("organization") or "").strip()
    if userinfo_owner and userinfo_owner != config.organization:
        raise CasdoorError("Casdoor 用户组织不匹配")

    # 用户名只认 preferred_username，不拿显示名 name 去匹配用户名
    raw_username = userinfo.get("preferred_username") or claims.get("preferred_username") or ""
    casdoor_username = str(raw_username).strip()
    if not casdoor_username:
        raise CasdoorError("Casdoor 用户缺少 preferred_username")

    is_forbidden = bool(claims.get("isForbidden") or userinfo.get("isForbidden"))
    if is_forbidden:
        raise CasdoorForbidden("Casdoor 账号已被禁用")

    is_admin = (
        bool(claims.get("isAdmin") or userinfo.get("isAdmin"))
        and casdoor_username in config.super_admin_users
    )

    display_name = str(
        claims.get("displayName")
        or userinfo.get("displayName")
        or userinfo.get("name")
        or casdoor_username
        or "Casdoor用户"
    ).strip()
    email = _sanitize_email(userinfo.get("email") or claims.get("email"))
    avatar = _sanitize_avatar(
        claims.get("avatar")
        or claims.get("permanentAvatar")
        or userinfo.get("picture")
        or userinfo.get("avatar")
    )

    user = db.query(User).filter(User.casdoor_sub == sub).first()
    if user:
        if not user.is_active:
            raise CasdoorForbidden("本地账号已被禁用")
        if user.locked_until and user.locked_until > _utcnow_naive():
            raise CasdoorForbidden("本地账号已被锁定")
        user.casdoor_username = casdoor_username
        if is_admin:
            user.role = "super_admin"
        # 非白名单老用户保留现有本地角色，避免覆盖管理员手动提升的权限
        if display_name and display_name != user.nickname:
            user.nickname = display_name
        if email and email != user.email:
            conflict = db.query(User).filter(User.email == email, User.username != user.username).first()
            if not conflict:
                user.email = email
        if avatar:
            user.avatar = avatar
    else:
        base = _sanitize_username(casdoor_username, sub)
        username = _unique_username(db, base)
        if email:
            conflict = db.query(User).filter(User.email == email).first()
            if conflict:
                email = None
        user = User(
            username=username,
            password_hash=hash_password(secrets.token_hex(32)),
            nickname=display_name or username,
            email=email,
            avatar=avatar,
            role="super_admin" if is_admin else "user",
            is_active=True,
            casdoor_sub=sub,
            casdoor_username=casdoor_username,
            remark="Casdoor 统一登录自动创建",
        )
        db.add(user)
    try:
        db.commit()
        db.refresh(user)
    except IntegrityError:
        db.rollback()
        existing = db.query(User).filter(User.casdoor_sub == sub).first()
        if existing is None:
            raise
        user = existing
    logger.info(
        "Casdoor 用户映射成功: sub=%s username=%s casdoor_username=%s role=%s",
        sub,
        user.username,
        casdoor_username,
        user.role,
    )
    return user


_service_lock = threading.Lock()
_service_cache: dict[str, CasdoorService] = {}


def get_casdoor_service() -> CasdoorService:
    """按当前环境配置返回服务实例（配置变化时自动重建，便于测试）。"""
    load_env()
    cfg = CasdoorConfig.from_env()
    key = "|".join(
        [
            str(cfg.enabled),
            cfg.endpoint,
            cfg.client_id,
            hashlib.sha256(cfg.client_secret.encode("utf-8")).hexdigest(),
            cfg.organization,
            cfg.application,
            cfg.redirect_uri,
            cfg.scopes,
            hashlib.sha256(cfg.state_secret.encode("utf-8")).hexdigest(),
            ",".join(sorted(cfg.super_admin_users)),
        ]
    )
    with _service_lock:
        svc = _service_cache.get(key)
        if svc is None:
            svc = CasdoorService(cfg)
            _service_cache.clear()
            _service_cache[key] = svc
        return svc
