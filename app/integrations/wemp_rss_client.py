#!/usr/bin/env python3
# coding=utf-8
"""
we-mp-rss API 集成客户端
用于在主应用中代理调用 we-mp-rss 服务。

鉴权说明（与 we-mp-rss 实际实现对齐）：
  we-mp-rss 使用「用户名 / 密码登录 → 返回 Bearer JWT」的方式鉴权，
  而不是早期假设的 AK-SK header。本客户端会自动登录并缓存 token，
  token 临近过期时自动续期。

响应结构（与 we-mp-rss 实际实现对齐）：
  {"code": 0, "message": "success", "data": {"list": [...], "total": N}}
  列表数据在 data.list 中，单条数据在 data 中。
"""

import sys
import os
import time
import threading
from pathlib import Path
from typing import Optional, Dict, Any, List
from urllib.parse import urljoin
import httpx
import logging

logger = logging.getLogger(__name__)

# 加载项目根目录 .env（用于读取 WEMP_AUTH_TOKEN / WEMP_USERNAME / WEMP_PASSWORD 等配置）
try:
    from dotenv import load_dotenv
    _PROJECT_ROOT = Path(__file__).resolve().parents[2]
    load_dotenv(_PROJECT_ROOT / ".env")
except Exception:
    # dotenv 不可用时静默跳过，仍可用系统环境变量
    pass

# we-mp-rss 默认端口
DEFAULT_WEMP_PORT = 8001
API_PREFIX = "/api/v1/wx"

# 默认登录凭据（we-mp-rss 初始管理员），可通过环境变量覆盖
WEMP_DEFAULT_USERNAME = os.getenv("WEMP_USERNAME", "admin")
WEMP_DEFAULT_PASSWORD = os.getenv("WEMP_PASSWORD", "admin@123")

# 模块级 token 缓存（按 base_url 区分，带过期时间），避免每次请求都登录
_token_cache: Dict[str, Dict[str, Any]] = {}
_token_lock = threading.Lock()


def get_wemp_base_url() -> str:
    """获取 we-mp-rss 服务的基础 URL"""
    env_url = os.getenv("WEMP_RSS_BASE_URL", f"http://127.0.0.1:{DEFAULT_WEMP_PORT}")
    return env_url.rstrip('/')


def _get_cached_token(base_url: str):
    with _token_lock:
        entry = _token_cache.get(base_url)
        if entry and entry.get("token") and time.time() < entry.get("expire_at", 0):
            return entry["token"], entry["expire_at"]
    return None, 0


def _set_cached_token(base_url: str, token: str, expire_at: float):
    with _token_lock:
        _token_cache[base_url] = {"token": token, "expire_at": expire_at}


def _login(base_url: str):
    """用用户名 / 密码登录 we-mp-rss，返回 (token, expire_at)。失败返回 (None, 0)。"""
    username = os.getenv("WEMP_USERNAME", WEMP_DEFAULT_USERNAME)
    password = os.getenv("WEMP_PASSWORD", WEMP_DEFAULT_PASSWORD)
    try:
        with httpx.Client(timeout=10) as client:
            r = client.post(
                f"{base_url}/api/v1/wx/auth/login",
                data={"username": username, "password": password},
            )
            if r.status_code == 200:
                j = r.json()
                data = j.get("data") or {}
                token = data.get("access_token")
                if token:
                    expires_in = data.get("expires_in", 259200)
                    return token, time.time() + expires_in - 60
                logger.error("we-mp-rss 登录成功但未返回 access_token: %s", j)
            else:
                logger.error("we-mp-rss 登录失败: HTTP %s %s", r.status_code, r.text[:200])
    except Exception as e:
        logger.error("we-mp-rss 登录异常: %s", e)
    return None, 0


def _extract_list(result: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从 we-mp-rss 标准响应中提取 {"list": [...], "total": N}。"""
    if not result:
        return {"list": [], "total": 0}
    data = result.get("data")
    if isinstance(data, dict):
        return {
            "list": data.get("list", []) or [],
            "total": data.get("total", 0),
        }
    if isinstance(data, list):
        return {"list": data, "total": len(data)}
    return {"list": [], "total": 0}


def is_wemp_available() -> bool:
    """检查 we-mp-rss 服务是否可连接（不要求鉴权成功）"""
    try:
        base_url = get_wemp_base_url()
        with httpx.Client(timeout=5) as client:
            client.get(f"{base_url}/")
            return True
    except Exception:
        return False


class WempRSSClient:
    """we-mp-rss API 客户端（自动登录 + token 缓存续期）"""

    def __init__(self, base_url: Optional[str] = None, auth_token: Optional[str] = None):
        self.base_url = base_url or get_wemp_base_url()
        # 支持直接用 WEMP_AUTH_TOKEN 作为 Bearer token
        env_token = os.getenv("WEMP_AUTH_TOKEN")
        self._token, self._token_expire = _get_cached_token(self.base_url)
        if auth_token:
            self._token, self._token_expire = auth_token, time.time() + 86400
        elif env_token:
            self._token, self._token_expire = env_token, time.time() + 86400
        self.client = httpx.Client(timeout=30)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.client.close()

    def _ensure_token(self):
        if self._token and time.time() < self._token_expire:
            return
        token, expire_at = _login(self.base_url)
        if token:
            self._token = token
            self._token_expire = expire_at
            _set_cached_token(self.base_url, token, expire_at)

    def _request(self, method: str, endpoint: str, **kwargs) -> Optional[Dict[str, Any]]:
        """统一的请求方法（自动附带 Bearer token）"""
        self._ensure_token()
        try:
            url = urljoin(self.base_url, endpoint)
            headers = kwargs.pop("headers", {})
            if self._token:
                headers["Authorization"] = f"Bearer {self._token}"
            kwargs["headers"] = headers
            response = self.client.request(method, url, **kwargs)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"请求 we-mp-rss API 失败: {method} {endpoint}, 错误: {e}")
            return None

    def _url(self, path: str) -> str:
        """拼接完整 API 路径（含 API 前缀）"""
        return f"{API_PREFIX}{path}"

    # 公众号相关接口
    def get_mps(self, limit: int = 10, offset: int = 0, kw: str = "", status: Optional[int] = None) -> Dict[str, Any]:
        """获取公众号列表"""
        params: Dict[str, Any] = {"limit": limit, "offset": offset}
        if kw:
            params["kw"] = kw
        if status is not None:
            params["status"] = status
        result = self._request("GET", self._url("/mps"), params=params)
        return _extract_list(result)

    def get_mp(self, mp_id: str) -> Optional[Dict[str, Any]]:
        """获取公众号详情"""
        result = self._request("GET", self._url(f"/mps/{mp_id}"))
        return result.get("data") if result else None

    def search_mps(self, kw: str, limit: int = 10, offset: int = 0) -> Dict[str, Any]:
        """搜索公众号"""
        result = self._request("GET", self._url(f"/mps/search/{kw}"), params={"limit": limit, "offset": offset})
        return _extract_list(result)

    # 文章相关接口
    def get_articles(
        self,
        offset: int = 0,
        limit: int = 20,
        status: Optional[str] = None,
        search: Optional[str] = None,
        mp_id: Optional[str] = None,
        only_favorite: bool = False,
        has_content: Optional[bool] = None
    ) -> Dict[str, Any]:
        """获取文章列表"""
        params: Dict[str, Any] = {"offset": offset, "limit": limit, "only_favorite": only_favorite}
        if status:
            params["status"] = status
        if search:
            params["search"] = search
        if mp_id:
            params["mp_id"] = mp_id
        # we-mp-rss 的 /articles 接口仅当 has_content == "1"（字符串）时才过滤，
        # 传布尔 True 会被 httpx 序列化为 "True" 而失效，导致统计恒为全部文章数。
        if has_content is not None:
            params["has_content"] = "1" if has_content else "0"

        result = self._request("GET", self._url("/articles"), params=params)
        return _extract_list(result)

    def get_article(self, article_id: str, include_content: bool = False) -> Optional[Dict[str, Any]]:
        """获取文章详情（含正文）。返回 data 内的文章对象。"""
        params = {"content": "true" if include_content else "false"}
        result = self._request("GET", self._url(f"/articles/{article_id}"), params=params)
        return result.get("data") if result else None

    def mark_article_read(self, article_id: str, is_read: bool = True) -> Optional[Dict[str, Any]]:
        """标记文章阅读状态"""
        result = self._request("PUT", self._url(f"/articles/{article_id}/read"), params={"is_read": is_read})
        return result.get("data") if result else None

    def mark_article_favorite(self, article_id: str, is_favorite: bool = True) -> Optional[Dict[str, Any]]:
        """标记文章收藏状态"""
        result = self._request("PUT", self._url(f"/articles/{article_id}/favorite"), params={"is_favorite": is_favorite})
        return result.get("data") if result else None

    def refresh_article(self, article_id: str) -> Optional[Dict[str, Any]]:
        """刷新单篇文章（触发 WXArticleFetcher 从原文链接爬取正文）"""
        result = self._request("POST", self._url(f"/articles/{article_id}/refresh"))
        return result.get("data") if result else None

    def get_refresh_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """查询刷新任务状态"""
        result = self._request("GET", self._url(f"/articles/refresh/tasks/{task_id}"))
        return result.get("data") if result else None

    # 精选文章（手动导入单篇文章，不订阅整个公众号）
    def add_featured_article(self, url: str) -> Optional[Dict[str, Any]]:
        """添加精选文章（异步任务，返回 task_id 等初始信息）。"""
        result = self._request("POST", self._url("/mps/featured/article"), json={"url": url})
        return result.get("data") if result else None

    def get_featured_article_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """查询精选文章添加任务状态。"""
        result = self._request(
            "GET", self._url(f"/mps/featured/article/tasks/{task_id}")
        )
        return result.get("data") if result else None

    # 公众号内容补抓 / 统计
    def sync_mp_content(self, mp_id: str) -> Optional[Dict[str, Any]]:
        """触发指定公众号的正文补抓任务（we-mp-rss 新增端点 /mps/{id}/sync-content）。"""
        result = self._request("POST", self._url(f"/mps/{mp_id}/sync-content"))
        return result.get("data") if result else None

    def get_mp_stats(self, mp_id: str) -> Optional[Dict[str, Any]]:
        """获取公众号文章统计：总数 / 有正文数 / 无正文数 / 最近发布时间。

        通过两次轻量列表查询（total 计数）聚合，避免拉取全量正文。
        """
        try:
            total_res = self.get_articles(mp_id=mp_id, limit=1, offset=0)
            total = (total_res or {}).get("total", 0)
            hc_res = self.get_articles(mp_id=mp_id, limit=1, offset=0, has_content=True)
            has_content = (hc_res or {}).get("total", 0)
        except Exception as e:
            logger.warning("获取公众号 %s 统计失败: %s", mp_id, e)
            total, has_content = 0, 0
        return {
            "article_count": total,
            "has_content_count": has_content,
            "no_content_count": max(total - has_content, 0),
        }


def get_wemp_client() -> WempRSSClient:
    """获取 we-mp-rss 客户端实例"""
    return WempRSSClient()


def is_wemp_running() -> bool:
    """检查 we-mp-rss 服务是否正在运行"""
    return is_wemp_available()
