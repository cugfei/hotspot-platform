# coding=utf-8
"""微信公众号相关 API 路由（代理 we-mp-rss）。
支持优雅降级：当 we-mp-rss 服务不可用时，自动返回 Mock 数据。
"""

import logging
import time
import re
import os
import httpx
from typing import Any, Dict, List, Optional
from datetime import datetime
from urllib.parse import quote, unquote, urlparse
from fastapi import APIRouter, HTTPException, Query, Response, Body, Request, Header, Depends, status
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.outbound import OutboundResponseTooLarge, OutboundURLBlocked, safe_get_limited
from app.integrations import get_wemp_client, is_wemp_running, get_wemp_base_url
from app.services.article_analysis_service import get_analysis_service
from app.utils.wechat_html import build_wechat_detail_body
from bs4 import BeautifulSoup

router = APIRouter()
logger = logging.getLogger(__name__)

# "抓取正文" 相关常量
FETCH_POLL_INTERVAL = 3  # 轮询间隔（秒）
FETCH_MAX_WAIT = 120  # 最大等待时间（秒）


def _mock_fallback_enabled() -> bool:
    """是否允许在 we-mp-rss 不可用时返回演示(Mock)数据。

    默认关闭：避免把伪造的 3 个演示号当成真实公众号展示，造成「热点平台显示的
    公众号与 we平台 不匹配（只显示3个号、还是假数据）」的困惑。
    需要离线演示时显式设置环境变量 WEMP_MOCK_FALLBACK=1 开启。
    """
    return os.getenv("WEMP_MOCK_FALLBACK", "0") == "1"


def html_to_markdown(html_content: str) -> str:
    """将微信文章 HTML 正文转换为 Markdown 文本"""
    if not html_content or not html_content.strip():
        return ""
    try:
        soup = BeautifulSoup(html_content, "html.parser")
        # 移除无用标签
        for tag in soup(["style", "script", "meta", "link", "noscript"]):
            tag.decompose()
        # 处理图片：转为 Markdown 图片语法
        for img in soup.find_all("img"):
            alt = img.get("alt", "") or img.get("title", "") or ""
            src = img.get("data-src", "") or img.get("src", "")
            if src and not src.startswith("data:"):
                img.replace_with(f"\n![{alt}]({src})\n")
            else:
                img.replace_with(alt or "")
        # 处理链接
        for a in soup.find_all("a"):
            text = a.get_text(strip=True)
            href = a.get("href", "")
            if text and href and href != "#" and not href.startswith("javascript"):
                a.replace_with(f"[{text}]({href})")
            elif text:
                a.replace_with(text)
        # 处理标题
        for h in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
            level = int(h.name[1])
            text = h.get_text(strip=True)
            h.replace_with(f"\n{'#' * level} {text}\n")
        # 处理段落和换行
        for br in soup.find_all("br"):
            br.replace_with("\n")
        for p in soup.find_all("p"):
            p.append("\n\n")
        # 处理列表
        for li in soup.find_all("li"):
            li_text = li.get_text(strip=True)
            li.replace_with(f"- {li_text}\n")
        # 提取纯文本
        text = str(soup)
        text = re.sub(r"<[^>]+>", "", text)
        # 解码 HTML 实体
        text = text.replace("&nbsp;", " ").replace("&amp;", "&")
        text = text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        # 规范化空白
        text = re.sub(r"\n[ \t]+\n", "\n\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[ \t]+", " ", text)
        return text.strip()
    except Exception as e:
        logger.error(f"HTML 转 Markdown 失败: {e}")
        # 降级：纯文本提取
        try:
            soup = BeautifulSoup(html_content, "html.parser")
            return soup.get_text(separator="\n", strip=True)
        except Exception:
            return html_content


# ===================== 字段映射（we-mp-rss 原始字段 → 前端友好字段） =====================
def _to_iso(val):
    """将 we-mp-rss 的时间（秒级时间戳 / 毫秒 / ISO 字符串）统一转为 ISO 字符串。"""
    if not val:
        return None
    if isinstance(val, (int, float)):
        # we-mp-rss 文章时间多为秒级时间戳
        if val > 1e12:  # 毫秒级
            val = val / 1000
        try:
            return datetime.utcfromtimestamp(val).isoformat()
        except Exception:
            return None
    if isinstance(val, str):
        return val
    return None


def _abs_wemp_url(path: Optional[str]) -> str:
    """将 we-mp-rss 返回的相对资源路径（如 /files/avatars/xx.jpg）补全为绝对地址。

    we-mp-rss 把头像存为本地相对路径（/files/avatars/xxx），这些资源属于 :8001 服务。
    若直接把 http://127.0.0.1:8001/... 透传给热点平台前端，浏览器在热点平台域名下
    访问 127.0.0.1:8001 会失败（跨主机/端口）→ 裂图。
    因此统一改写为热点平台同源的 /api/wechat/files/... 代理路径（见本模块下方的路由），
    由 8000 转发到 8001，彻底消除跨域裂图。
    已是 http(s) 的外链（如微信 wx.qlogo.cn）原样返回，由前端的 proxy-image 绕过防盗链。
    """
    if not path:
        return ""
    path = str(path).strip()
    if not path:
        return ""
    if path.startswith(("http://", "https://", "data:")):
        return path
    # 本地相对路径（/files/avatars/xxx）：统一走热点平台 /api/wechat/files/... 同源代理。
    # 该端点属于 /api 命名空间，在「仅反代 /api 到后端」的部署下也一定可用，
    # 避免 /wemp 前缀未被反代导致裂图。
    clean = path.lstrip("/")
    if clean.startswith("files/"):
        return f"/api/wechat/{clean}"
    return f"/api/wechat/files/{clean}"


def _map_mp(mp: Dict) -> Dict:
    """将 we-mp-rss 的公众号字段映射为前端 WeChat 页面所需字段。"""
    return {
        "id": mp.get("id"),
        "name": mp.get("mp_name", ""),
        "avatar": _abs_wemp_url(mp.get("mp_cover")),
        "description": mp.get("mp_intro", ""),
        # we-mp-rss 无独立 account 字段，用 id 占位
        "account": mp.get("id", ""),
        # article_count 可能不存在，给 None 由前端自行处理
        "article_count": mp.get("article_count"),
        "status": mp.get("status", 1),
        "updated_at": mp.get("created_at") or mp.get("updated_at"),
    }


def _map_article(a: Dict) -> Dict:
    """将 we-mp-rss 的文章字段映射为前端 WeChat 页面所需字段。"""
    return {
        "id": a.get("id"),
        "title": a.get("title", ""),
        "summary": a.get("description", ""),
        "url": a.get("url", ""),
        "cover": a.get("pic_url", ""),
        "published_at": _to_iso(a.get("publish_time") or a.get("created_at")),
        "mp_name": a.get("mp_name", ""),
        "mp_id": a.get("mp_id", ""),
        "has_content": bool(a.get("has_content", 0)),
        # is_read / is_favorite 在 we-mp-rss 中为 int(0/1)，转为布尔
        "is_read": bool(a.get("is_read", 0)),
        "is_favorite": bool(a.get("is_favorite", 0)),
        "read_count": a.get("read_count"),
        "like_count": a.get("like_count"),
        "status": a.get("status", "success"),
    }


# Mock 数据：用于 we-mp-rss 服务不可用时的降级展示
MOCK_MPS = [
    {
        "id": "demo-001",
        "name": "36氪",
        "avatar": "https://via.placeholder.com/100?text=36kr",
        "description": "科技创业新闻平台",
        "status": 1,
        "article_count": 156,
        "last_updated": "2026-06-02T10:00:00",
    },
    {
        "id": "demo-002",
        "name": "机器之心",
        "avatar": "https://via.placeholder.com/100?text=JQZX",
        "description": "专业的人工智能媒体",
        "status": 1,
        "article_count": 89,
        "last_updated": "2026-06-02T09:30:00",
    },
    {
        "id": "demo-003",
        "name": "量子位",
        "avatar": "https://via.placeholder.com/100?text=LZW",
        "description": "追踪AI技术和产品动态",
        "status": 1,
        "article_count": 234,
        "last_updated": "2026-06-02T08:15:00",
    },
]

MOCK_ARTICLES = [
    {
        "id": "article-001",
        "mp_id": "demo-001",
        "title": "【演示】OpenAI发布GPT-5：多模态能力大幅提升",
        "summary": "这是演示数据，实际使用请启动 we-mp-rss 服务...",
        "publish_time": "2026-06-02T08:00:00",
        "url": "#",
        "cover": "",
        "status": "success",
        "is_read": False,
        "is_favorite": False,
        "has_content": True,
    },
    {
        "id": "article-002",
        "mp_id": "demo-002",
        "title": "【演示】谷歌DeepMind新突破：AlphaFold3预测蛋白质相互作用",
        "summary": "这是演示数据，实际使用请启动 we-mp-rss 服务...",
        "publish_time": "2026-06-01T20:30:00",
        "url": "#",
        "cover": "",
        "status": "success",
        "is_read": False,
        "is_favorite": False,
        "has_content": True,
    },
]


def check_wemp_service() -> bool:
    """
    检查 we-mp-rss 服务是否可用。

    Returns:
        bool: 服务是否可用（True=可用，False=不可用）

    注意：
        不再抛出异常，而是返回布尔值，让调用方决定如何处理降级逻辑。
    """
    available = is_wemp_running()
    if not available:
        logger.warning("⚠️ we-mp-rss 服务未启动，当前使用 Mock 数据模式")
    return available


def create_mock_response(data: Any, **extra) -> Dict:
    """
    创建包含 Mock 标识的响应数据。

    Args:
        data: 响应数据内容
        **extra: 额外的响应字段

    Returns:
        Dict: 包含 mock=True 标识的响应字典
    """
    response = {
        "success": True,
        "data": data,
        "mock": True,  # 标识这是 Mock 数据
        **extra,
    }
    return response


@router.get("/wechat/status")
async def get_wechat_status():
    """
    获取 we-mp-rss 服务状态。

    增强版状态检查：返回详细的服务信息和启动指引。
    """
    available = is_wemp_running()
    return {
        "success": True,
        "data": {
            "available": available,
            "service_url": get_wemp_base_url() if available else None,
            "message": "服务正常运行" if available else "we-mp-rss 服务未启动，当前显示演示数据。启动方法：cd we-mp-rss && uv run python main.py -job True",
        },
        "mock": not available,  # 标识是否处于 Mock 模式
    }


@router.get("/wechat/mps")
async def get_wechat_mps(
    limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0), kw: str = Query(""), status: Optional[int] = Query(None, description="状态筛选: 1=启用, 0=停用, 不传=全部")
):
    """
    获取微信公众号订阅列表。

    降级策略：
    - we-mp-rss 可用：正常返回真实公众号数据。
    - we-mp-rss 不可用且显式开启 WEMP_MOCK_FALLBACK=1：返回演示数据。
    - 否则：返回空列表 + 明确「服务不可用」提示，避免把伪造的演示号当成真实
      公众号展示（之前会固定返回 3 个演示号，与 we平台 不匹配）。
    """
    # 检查服务状态
    if not check_wemp_service():
        if _mock_fallback_enabled():
            logger.info("使用 Mock 数据返回公众号列表")
            return create_mock_response(data=MOCK_MPS, total=len(MOCK_MPS), page={"limit": limit, "offset": offset})
        # 默认不返回假数据，给前端明确的服务不可用提示
        return {
            "success": True,
            "data": [],
            "total": 0,
            "page": {"limit": limit, "offset": offset},
            "message": "we-mp-rss 服务暂不可用，无法加载公众号列表（请确认 we-mp-rss 已启动）",
        }

    # 服务可用：正常调用
    client = get_wemp_client()
    result = client.get_mps(limit=limit, offset=offset, kw=kw, status=status)
    mapped = [_map_mp(mp) for mp in result.get("list", [])]
    return {"success": True, "data": mapped, "total": result.get("total", 0), "page": {"limit": limit, "offset": offset}}


@router.get("/wechat/mps/{mp_id}/stats")
async def get_wechat_mp_stats(mp_id: str):
    """获取公众号文章统计：总数 / 有正文数 / 无正文数 / 基本信息。"""
    if not check_wemp_service():
        return create_mock_response(
            data={
                "id": mp_id,
                "name": "",
                "article_count": 0,
                "has_content_count": 0,
                "no_content_count": 0,
            }
        )
    client = get_wemp_client()
    mp = client.get_mp(mp_id) or {}
    stats = client.get_mp_stats(mp_id) or {
        "article_count": 0,
        "has_content_count": 0,
        "no_content_count": 0,
    }
    stats["id"] = mp_id
    stats["name"] = mp.get("mp_name", "")
    stats["account"] = mp.get("account", "")
    stats["avatar"] = _abs_wemp_url(mp.get("mp_cover") or mp.get("avatar"))
    stats["description"] = mp.get("mp_intro") or mp.get("description")
    stats["updated_at"] = mp.get("created_at") or mp.get("updated_at")
    stats["gather_content"] = mp.get("gather_content")
    return {"success": True, "data": stats}


@router.post("/wechat/mps/{mp_id}/sync-content")
async def sync_wechat_mp_content(mp_id: str):
    """触发指定公众号的正文补抓任务（代理 we-mp-rss 的 /mps/{id}/sync-content）。"""
    if not check_wemp_service():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": 50301, "message": "we-mp-rss 服务未启动"},
        )
    client = get_wemp_client()
    result = client.sync_mp_content(mp_id)
    if not result:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": 50201, "message": "调用 we-mp-rss 失败"},
        )
    return {"success": True, "data": result, "message": "已加入正文补抓队列"}


@router.get("/wechat/mps/search/{kw}")
async def search_wechat_mps(kw: str, limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    """
    搜索微信公众号。

    降级策略：当 we-mp-rss 不可用时，在 Mock 数据中搜索。
    """
    # 检查服务状态
    if not check_wemp_service():
        # 服务不可用：在 Mock 数据中搜索
        logger.info(f"使用 Mock 数据搜索公众号: {kw}")
        filtered = [mp for mp in MOCK_MPS if kw.lower() in (mp.get("name") or "").lower()]
        return create_mock_response(data=filtered[:limit], total=len(filtered), page={"limit": limit, "offset": offset})

    # 服务可用：正常调用
    client = get_wemp_client()
    result = client.search_mps(kw, limit=limit, offset=offset)
    return {"success": True, "data": result.get("list", []), "total": result.get("total", 0), "page": {"limit": limit, "offset": offset}}


@router.get("/wechat/mps/{mp_id}")
async def get_wechat_mp(mp_id: str):
    """
    获取微信公众号详情。

    降级策略：当 we-mp-rss 不可用时，从 Mock 数据中查找。
    """
    # 检查服务状态
    if not check_wemp_service():
        # 服务不可用：在 Mock 数据中查找
        logger.info(f"使用 Mock 数据获取公众号详情: {mp_id}")
        mp = next((m for m in MOCK_MPS if m["id"] == mp_id), None)
        if not mp:
            raise HTTPException(status_code=404, detail="公众号不存在（Mock 数据中未找到）")
        return create_mock_response(data=mp)

    # 服务可用：正常调用
    client = get_wemp_client()
    mp = client.get_mp(mp_id)
    if not mp:
        raise HTTPException(status_code=404, detail="公众号不存在")
    return {"success": True, "data": mp}


@router.get("/wechat/articles")
async def get_wechat_articles(
    mp_id: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    only_favorite: bool = Query(False),
    has_content: Optional[bool] = Query(None),
    token: Optional[str] = Header(None, alias="X-Session-Token"),
    db: Session = Depends(get_db),
):
    """
    获取微信公众号文章列表。

    降级策略：
    - we-mp-rss 可用：正常返回真实文章数据。
    - we-mp-rss 不可用且显式开启 WEMP_MOCK_FALLBACK=1：返回演示数据。
    - 否则：返回空列表 + 明确「服务不可用」提示，避免展示伪造的演示文章。
    """
    # 检查服务状态
    if not check_wemp_service():
        if _mock_fallback_enabled():
            # 服务不可用：返回 Mock 数据
            logger.info("使用 Mock 数据返回文章列表")
            # 根据 mp_id 过滤（如果指定了）
            articles = MOCK_ARTICLES
            if mp_id:
                articles = [a for a in articles if a["mp_id"] == mp_id]
            return create_mock_response(data=articles, total=len(articles), page={"limit": limit, "offset": offset})
        return {
            "success": True,
            "data": [],
            "total": 0,
            "page": {"limit": limit, "offset": offset},
            "message": "we-mp-rss 服务暂不可用，无法加载公众号文章（请确认 we-mp-rss 已启动）",
        }

    # 服务可用：正常调用
    client = get_wemp_client()
    result = client.get_articles(offset=offset, limit=limit, status=status, search=search, mp_id=mp_id, only_favorite=only_favorite, has_content=has_content)
    mapped = [_map_article(a) for a in result.get("list", [])]

    # 已登录用户：按用户隔离回填 is_favorite（覆盖 we-mp 全局标记），保证各用户收藏独立
    if token:
        try:
            from app.api.auth import get_current_user_from_token
            from app.services.favorites_service import get_favorited_ids

            u = get_current_user_from_token(token)
            if u:
                fav_ids = get_favorited_ids(db, u.username, "wechat", [a["id"] for a in mapped])
                for a in mapped:
                    a["is_favorite"] = a["id"] in fav_ids
                if only_favorite:
                    mapped = [a for a in mapped if a["id"] in fav_ids]
        except Exception:
            logger.exception("按用户回填微信收藏态失败，沿用 we-mp 全局标记")

    return {"success": True, "data": mapped, "total": len(mapped) if (token and only_favorite) else result.get("total", 0), "page": {"limit": limit, "offset": offset}}


@router.get("/wechat/articles/{article_id}")
async def get_wechat_article(article_id: str, include_content: bool = Query(False)):
    """
    获取微信公众号文章详情。

    降级策略：当 we-mp-rss 不可用时，从 Mock 数据中查找。
    """
    # 检查服务状态
    if not check_wemp_service():
        # 服务不可用：在 Mock 数据中查找
        logger.info(f"使用 Mock 数据获取文章详情: {article_id}")
        article = next((a for a in MOCK_ARTICLES if a["id"] == article_id), None)
        if not article:
            raise HTTPException(status_code=404, detail="文章不存在（Mock 数据中未找到）")

        # 如果需要内容，添加 Mock 内容
        if include_content:
            article_with_content = {**article, "content": "<p>这是演示内容。实际内容请启动 we-mp-rss 服务后查看。</p>"}
            return create_mock_response(data=article_with_content)

        return create_mock_response(data=article)

    # 服务可用：正常调用
    client = get_wemp_client()
    article = client.get_article(article_id, include_content=include_content)
    if not article:
        raise HTTPException(status_code=404, detail="文章不存在")
    return {"success": True, "data": article}


def _read_wechat_from_hotdb(url_norm: str) -> str:
    """从热点平台库 article_contents(wechat) 读取已落地保真正文。

    返回还原哨兵后的 HTML 字符串（与 build_wechat_detail_body 的 keep_ending=False
    路径一致）；未命中或异常时返回空串。此路径不依赖 we-mp-rss 在线，使热点平台
    可独立展示已抓取的微信正文。
    """
    if not url_norm:
        return ""
    try:
        from app.integrations.trendradar_reader import TrendRadarReader
        from hot_content_bridge.config import BridgeConfig

        cfg = BridgeConfig.load()
        res = TrendRadarReader(cfg).get_article_content(url_norm)
        md = (res or {}).get("markdown") if res else None
        if md and md.strip():
            return build_wechat_detail_body(url_norm, "", keep_ending=False, _prefilled_html=md)
    except Exception as exc:  # pragma: no cover - 热点库读取异常时静默回退
        logger.warning("热点库读取微信正文失败，回退 we-mp-rss: %s", exc)
    return ""


@router.get("/wechat/articles/{article_id}/detail")
async def get_wechat_article_detail(article_id: str):
    """
    获取微信公众号文章详情（热点平台文章详情页专用）。

    数据来源策略（保证「we 平台抓到正文后，热点平台可独立展示」）：
    1. 优先「热点平台库 article_contents(wechat)」—— 由 hot_content_bridge 已落地
       的保真正文（完整保留样式/居中/表情）。**该路径不依赖 we-mp-rss 在线**，
       即使 we-mp-rss 未启动，已抓取的微信正文仍可在热点平台正常展示。
    2. 其次 we-mp-rss 实时拉取——在线时补充最新正文 / 元信息（标题、公众号名、封面等）；
       若热点库未命中但 we-mp-rss 有正文，则以其实时正文净化展示。
    3. 两者皆无 → 空内容占位（has_content=False），由前端引导「立即抓取」。

    返回与热点平台 ArticleDetail 页面兼容的数据结构（title_snapshot / url_norm /
    platform_id / content_html 等）。
    """
    wemp_online = check_wemp_service()
    article = None
    if wemp_online:
        try:
            client = get_wemp_client()
            article = client.get_article(article_id, include_content=True)
        except Exception as exc:
            logger.warning("we-mp-rss 拉取文章 %s 失败: %s", article_id, exc)
            article = None

    if not article:
        # we-mp-rss 离线 / 无此文章：尝试直接用热点库按 url_norm 之外的文章已落地数据。
        # 此时没有 url_norm，无法从库定位；返回空占位（前端显示「未抓取」引导）。
        return {
            "success": True,
            "data": {
                "id": article_id,
                "title_snapshot": "",
                "title": "",
                "content_html": "",
                "markdown": "",
                "url_norm": "",
                "platform_id": "wechat",
                "status": "pending",
                "has_content": False,
                "fetched_at": None,
                "mp_name": "",
                "pic_url": "",
                "publish_time": None,
                "is_favorite": False,
                "is_read": False,
            },
        }

    url_norm = article.get("url", "") or ""
    title = article.get("title", "")

    # 统一路线：所有微信公众号文章优先保留 we-mp-rss 原始 HTML，仅做 HTML 级
    # 广告/无用文本清扫（keep_ending=False），最大程度还原公众号原样、避免 Markdown
    # 重排导致的顺序错乱。热点平台库仅作 we-mp-rss 不可达时的兜底，且同样走清扫。
    raw_content = article.get("content") or article.get("content_html") or ""
    if raw_content and raw_content.strip():
        content_html = build_wechat_detail_body(url_norm, raw_content, keep_ending=False)
    else:
        # we-mp-rss 未返回正文（异常/空）：回退热点平台库已落地正文，同样清扫
        content_html = _read_wechat_from_hotdb(url_norm)

    has_content = bool(content_html and content_html.strip())
    # markdown 仅在需要文本摘要时提供（来自原始 HTML 转换）
    raw_content = article.get("content") or article.get("content_html") or ""
    markdown = html_to_markdown(raw_content) if raw_content.strip() else ""

    return {
        "success": True,
        "data": {
            "id": article_id,
            "title_snapshot": title,
            "title": title,
            "content_html": content_html,
            "markdown": markdown,
            "url_norm": url_norm,
            "platform_id": "wechat",
            "status": "success" if has_content else "pending",
            "has_content": has_content,
            "fetched_at": _to_iso(article.get("updated_at") or article.get("publish_time")),
            "mp_name": article.get("mp_name", ""),
            "pic_url": article.get("pic_url", ""),
            "publish_time": _to_iso(article.get("publish_time")),
            "is_favorite": bool(article.get("is_favorite", 0)),
            "is_read": bool(article.get("is_read", 0)),
        },
    }


# ===================== 微信文章 AI 分析（复用平台分析服务） =====================
def _fetch_wechat_markdown(article_id: str):
    """拉取微信文章正文并转为 Markdown；服务不可用时返回 (None, False)。"""
    if not check_wemp_service():
        return None, False
    client = get_wemp_client()
    article = client.get_article(article_id, include_content=True)
    if not article:
        return None, True
    raw = article.get("content") or article.get("content_html") or ""
    if not raw or not raw.strip():
        return None, True
    markdown = html_to_markdown(raw)
    title = article.get("title", "") or ""
    return {"markdown": markdown, "title": title}, True


@router.get("/wechat/articles/{article_id}/analysis")
async def get_wechat_article_analysis(article_id: str):
    """
    获取微信公众号文章的 AI 分析结果（若存在缓存）。

    直接复用平台 ArticleAnalysisService（以微信文章 id 作为 url_norm 缓存键）。
    """
    service = get_analysis_service()
    analysis = service.get_analysis(article_id, None)
    return {
        "success": True,
        "data": analysis,
    }


@router.post("/wechat/articles/{article_id}/analysis")
async def analyze_wechat_article(
    article_id: str,
    body: Dict[str, Any] = None,
):
    """
    触发（或重新生成）微信公众号文章的 AI 分析。

    从 we-mp-rss 拉取正文 → 调用平台分析服务生成结构化分析 → 持久化。
    """
    body = body or {}
    force = bool(body.get("force", False))
    payload, available = _fetch_wechat_markdown(article_id)
    if not available:
        return {
            "success": False,
            "data": None,
            "message": "we-mp-rss 服务不可用（演示模式无法分析）",
        }
    if not payload:
        return {
            "success": False,
            "data": None,
            "message": "未获取到文章正文，无法分析（请先抓取正文）",
        }

    service = get_analysis_service()
    result = service.analyze(
        url_norm=article_id,
        title=payload["title"],
        content=payload["markdown"],
        force=force,
    )
    if not result.success:
        return {
            "success": False,
            "error": result.error,
        }

    return {
        "success": True,
        "data": {
            "summary": result.summary,
            "key_points": result.key_points,
            "arguments": result.arguments,
            "conclusion": result.conclusion,
            "model_used": result.model_used,
            "tokens": result.tokens,
            "analysis_mode": result.analysis_mode,
            "cached": result.cached,
            "url_norm": article_id,
        },
    }


# ===================== 微信公众号文章「自动 AI 分析」扫描 =====================
_WECHAT_ANALYSIS_STATUS_FILE = "/home/ceshi/testplatv1/kb_services/last_wechat_analysis.json"


def _write_wechat_analysis_status(stats: Dict[str, int]) -> None:
    """将自动分析轮次结果落盘，供状态查询端点读取。"""
    import json
    from datetime import datetime as _dt

    payload = dict(stats)
    payload["timestamp"] = _dt.now().isoformat(timespec="seconds")
    try:
        with open(_WECHAT_ANALYSIS_STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except OSError as e:
        logger.warning("写入微信自动分析状态文件失败: %s", e)


def run_wechat_auto_analysis(batch: int = 0) -> Dict[str, int]:
    """扫描「有正文但尚无 AI 分析」的微信公众号文章，自动跑分析并落库。

    与热榜 run_analysis_step 同理：
    - 复用平台 ArticleAnalysisService（以 article_id 作缓存键，命中即跳过）；
    - 幂等、可重复跑、单篇异常隔离；
    - 由 app/main.py 的定时调度触发，实现「新文章自动触发 AI 内容分析」。

    每轮只扫描最近的若干页（新文章在顶部），并限制本轮分析条数（batch），
    以控制 LLM 调用量与网络开销；存量未分析文章会在多轮中逐步补齐。
    """
    from app.services.article_analysis_service import get_analysis_service

    stats = {"scanned": 0, "analyzed": 0, "already": 0, "skipped": 0, "errors": 0}

    if not check_wemp_service():
        logger.info("[微信分析] we-mp-rss 不可用，跳过本轮自动分析")
        return stats

    service = get_analysis_service()
    client = get_wemp_client()

    page_size = 50
    max_pages = int(os.getenv("WECHAT_ANALYSIS_MAX_PAGES", "10"))  # 每轮最多扫描 ~500 篇
    batch_limit = batch or int(os.getenv("WECHAT_ANALYSIS_BATCH", "20"))
    analyzed_this_run = 0

    for page in range(max_pages):
        try:
            result = client.get_articles(offset=page * page_size, limit=page_size, has_content=True)
        except Exception as e:
            logger.warning("[微信分析] 拉取文章列表失败: %s", e)
            break
        items = result.get("list", []) if isinstance(result, dict) else []
        if not items:
            break  # 已到末页

        for a in items:
            aid = a.get("id")
            if not aid:
                continue
            stats["scanned"] += 1

            # 已有分析则跳过（快速 DB 查，幂等）
            try:
                if service.get_analysis(aid):
                    stats["already"] += 1
                    continue
            except Exception as e:
                logger.warning("[微信分析] 查询已有分析失败 %s: %s", aid, e)

            # 拉取正文（Markdown）并分析
            try:
                payload, available = _fetch_wechat_markdown(aid)
            except Exception as e:
                logger.warning("[微信分析] 拉取正文失败 %s: %s", aid, e)
                stats["errors"] += 1
                continue
            if not available or not payload:
                stats["skipped"] += 1
                continue
            try:
                res = service.analyze(
                    url_norm=aid,
                    title=payload.get("title", ""),
                    content=payload.get("markdown", ""),
                    force=False,
                )
            except Exception as e:
                logger.warning("[微信分析] 分析异常 %s: %s", aid, e)
                stats["errors"] += 1
                continue

            if res and res.success:
                stats["analyzed"] += 1
                analyzed_this_run += 1
            else:
                # 正文过短 / 无内容等无法分析：记 skipped，下一轮仍会轻量重试
                stats["skipped"] += 1

            if analyzed_this_run >= batch_limit:
                logger.info("[微信分析] 本轮已达批上限 %d，停止扫描", batch_limit)
                break

        if analyzed_this_run >= batch_limit:
            break

    logger.info(
        "[微信分析] 本轮完成：扫描=%d 新分析=%d 已分析=%d 跳过=%d 失败=%d",
        stats["scanned"],
        stats["analyzed"],
        stats["already"],
        stats["skipped"],
        stats["errors"],
    )

    # 状态落盘，便于运维观测（GET /api/kb/wechat-analysis-status 读取）
    try:
        _write_wechat_analysis_status(stats)
    except Exception:
        logger.warning("[微信分析] 状态落盘失败", exc_info=True)

    # 近实时入库：本轮产生新分析时，异步触发一次 KB 增量导入
    # （带冷却去抖 + 并发锁，安全；冷却期内的触发会被跳过）。
    if stats.get("analyzed", 0) > 0:
        try:
            from app.services.kb_import import maybe_trigger_kb_import

            maybe_trigger_kb_import()
        except Exception:
            logger.warning("[微信分析] 触发 KB 增量导入失败", exc_info=True)
        # 近实时入库 MaxKB：新文章分析完成后异步触发增量同步（带冷却防抖）
        try:
            from app.services.kb_import import maybe_trigger_maxkb_import

            maybe_trigger_maxkb_import()
        except Exception:
            logger.warning("[微信分析] 触发 MaxKB 增量同步失败", exc_info=True)

    return stats


@router.put("/wechat/articles/{article_id}/read")
async def mark_wechat_article_read(article_id: str, is_read: bool = Query(True)):
    """
    标记文章阅读状态。

    降级策略：当 we-mp-rss 不可用时，返回 Mock 模式下的友好提示。
    """
    # 检查服务状态
    if not check_wemp_service():
        # 服务不可用：返回 Mock 模式提示
        logger.warning(f"Mock 模式下无法标记文章阅读状态: {article_id}")
        return create_mock_response(data={"success": False, "message": "当前为演示模式，无法修改数据。请启动 we-mp-rss 服务后重试。", "article_id": article_id, "is_read": is_read})

    # 服务可用：正常调用
    client = get_wemp_client()
    result = client.mark_article_read(article_id, is_read=is_read)
    return {"success": True, "data": result}


@router.put("/wechat/articles/{article_id}/favorite")
async def mark_wechat_article_favorite(
    article_id: str,
    is_favorite: bool = Query(True),
    token: Optional[str] = Header(None, alias="X-Session-Token"),
    db: Session = Depends(get_db),
):
    """
    标记文章收藏状态。

    已登录：写入当前用户的 user_favorites（item_type=wechat），实现按用户隔离；
    游客：回退到 we-mp 全局标记（兼容旧行为，不参与用户隔离）。
    """
    # 已登录：按用户隔离写入 user_favorites
    if token:
        try:
            from app.api.auth import get_current_user_from_token
            from app.services.favorites_service import upsert_favorite, delete_favorite

            user = get_current_user_from_token(token)
            if user:
                if is_favorite:
                    # 尽量补全标题/封面等快照，便于素材中心展示
                    title = url = cover = None
                    art = {}
                    try:
                        client = get_wemp_client()
                        art = client.get_article(article_id, include_content=False) or {}
                        title = art.get("title")
                        url = art.get("url")
                        cover = art.get("pic_url")
                    except Exception:
                        logger.warning("获取微信文章快照失败，仅记录 id: %s", article_id)
                    upsert_favorite(
                        db,
                        user.username,
                        "wechat",
                        article_id,
                        title=title,
                        url=url,
                        cover=cover,
                        payload={
                            "id": article_id,
                            "type": "wechat",
                            "title": title,
                            "url": url,
                            "cover": cover,
                            "platform": "微信公众号",
                            "platform_name": art.get("mp_name") if isinstance(art, dict) else None,
                            "addedAt": datetime.now().isoformat(),
                        },
                    )
                else:
                    delete_favorite(db, user.username, "wechat", article_id)
                return {
                    "success": True,
                    "data": {"article_id": article_id, "is_favorite": is_favorite},
                }
        except Exception as e:
            logger.exception("按用户写入微信收藏失败: %s", article_id)
            raise HTTPException(status_code=500, detail=f"收藏失败: {e}")

    # 游客：回退到 we-mp 全局标记（兼容旧行为）
    if not check_wemp_service():
        logger.warning(f"Mock 模式下无法标记文章收藏状态: {article_id}")
        return create_mock_response(data={"success": False, "message": "当前为演示模式，无法修改数据。请启动 we-mp-rss 服务后重试。", "article_id": article_id, "is_favorite": is_favorite})

    client = get_wemp_client()
    result = client.mark_article_favorite(article_id, is_favorite=is_favorite)
    return {"success": True, "data": result}


@router.post("/wechat/articles/{article_id}/refresh")
async def refresh_wechat_article(article_id: str):
    """
    刷新单篇文章。

    降级策略：当 we-mp-rss 不可用时，返回 Mock 模式下的友好提示。
    """
    # 检查服务状态
    if not check_wemp_service():
        # 服务不可用：返回 Mock 模式提示
        logger.warning(f"Mock 模式下无法刷新文章: {article_id}")
        return create_mock_response(data={"success": False, "message": "当前为演示模式，无法刷新文章。请启动 we-mp-rss 服务后重试。", "article_id": article_id})

    # 服务可用：正常调用
    client = get_wemp_client()
    result = client.refresh_article(article_id)
    return {"success": True, "data": result}


@router.get("/wechat/articles/refresh/tasks/{task_id}")
async def get_wechat_refresh_task(task_id: str):
    """
    查询文章刷新任务状态。

    降级策略：当 we-mp-rss 不可用时，返回 Mock 模式下的友好提示。
    """
    # 检查服务状态
    if not check_wemp_service():
        # 服务不可用：返回 Mock 模式提示
        logger.warning(f"Mock 模式下无法查询刷新任务: {task_id}")
        return create_mock_response(data={"task_id": task_id, "status": "failed", "message": "当前为演示模式，无刷新任务。请启动 we-mp-rss 服务后重试。"})

    # 服务可用：正常调用
    client = get_wemp_client()
    result = client.get_refresh_task_status(task_id)
    return {"success": True, "data": result}


@router.post("/wechat/articles/{article_id}/fetch-content")
async def fetch_wechat_article_content(article_id: str):
    """
    抓取微信文章正文并返回 Markdown。

    完整链路：
    1. 调 we-mp-rss /refresh 触发 WXArticleFetcher 爬去原文链接正文
    2. 轮询 task status 直到完成（最长等待 120 秒）
    3. 读取 article.content
    4. 将 HTML 正文转换为 Markdown
    5. 返回 Markdown + 文章元信息

    降级策略：当 we-mp-rss 不可用时，返回 Mock 模式下的友好提示。
    """
    if not check_wemp_service():
        return create_mock_response(
            data={
                "article_id": article_id,
                "markdown": "当前为演示模式，无法抓取正文。请启动 we-mp-rss 服务后重试。\n\n启动方法：cd we-mp-rss && uv run python main.py -job True",
                "has_content": False,
                "error": "we-mp-rss 服务未启动",
            }
        )

    client = get_wemp_client()

    # 步骤 1：触发刷新
    refresh_result = client.refresh_article(article_id)
    if not refresh_result:
        return {"success": False, "data": {"article_id": article_id, "error": "调用 we-mp-rss refresh 失败（可能缺少鉴权，请配置 WEMP_AUTH_TOKEN 环境变量）"}}

    task_id = refresh_result.get("task_id")
    if not task_id:
        # 可能已经有运行中的任务
        if refresh_result.get("status") in ("pending", "running"):
            logger.info(f"文章 {article_id} 已有刷新任务在执行，等待完成")
        else:
            return {"success": True, "data": {"article_id": article_id, **refresh_result}}

    # 步骤 2：轮询任务完成
    deadline = time.time() + FETCH_MAX_WAIT
    while time.time() < deadline:
        if task_id:
            task_status = client.get_refresh_task_status(task_id)
        else:
            task_status = refresh_result

        if task_status:
            status_val = task_status.get("status", "")
            if status_val == "success":
                logger.info(f"文章 {article_id} 刷新成功")
                break
            elif status_val in ("failed", "error"):
                error_msg = task_status.get("message", "未知错误")
                logger.warning(f"文章 {article_id} 刷新失败: {error_msg}")
                return {"success": False, "data": {"article_id": article_id, "has_content": False, "error": error_msg}}

        time.sleep(FETCH_POLL_INTERVAL)
    else:
        logger.warning(f"文章 {article_id} 刷新超时（{FETCH_MAX_WAIT}秒）")
        return {"success": False, "data": {"article_id": article_id, "has_content": False, "error": f"刷新超时（{FETCH_MAX_WAIT}秒），请稍后重试或查看 we-mp-rss 日志"}}

    # 步骤 3+4：读取正文并转 Markdown
    article = client.get_article(article_id, include_content=True)
    if not article:
        return {"success": False, "data": {"article_id": article_id, "has_content": False, "error": "文章不存在"}}

    raw_content = article.get("content") or ""
    has_content = bool(raw_content.strip()) if raw_content else False
    markdown = html_to_markdown(raw_content) if has_content else ""

    return {
        "success": True,
        "data": {
            "article_id": article_id,
            "title": article.get("title", ""),
            "url": article.get("url", ""),
            "publish_time": article.get("publish_time", ""),
            "markdown": markdown,
            "has_content": has_content,
            "content_len": len(raw_content),
        },
    }


# ===================== 精选文章（手动导入单篇文章） =====================
# we-mp-rss 后端用 mp_id = "MP_WXS_FEATURED_ARTICLES" 把所有手工导入的公众号单篇
# 文章归类到"精选文章"这一系统公众号下。下列端点仅做代理 + 任务状态查询。
FEATURED_MP_ID = "MP_WXS_FEATURED_ARTICLES"
FEATURED_MP_NAME = "精选文章"


@router.post("/wechat/featured/article")
async def add_wechat_featured_article(payload: Dict[str, Any] = Body(..., description='请求体: {"url": "公众号文章链接"}')):
    """
    手动添加一篇精选公众号文章（不订阅整个公众号）。

    - 服务端会启动异步任务抓取 + 入库 mp_id=FEATURED_MP_ID
    - 返回 task_id，前端可轮询 /wechat/featured/article/tasks/{task_id} 获取结果
    """
    url = (payload or {}).get("url", "").strip() if isinstance(payload, dict) else ""
    if not url:
        raise HTTPException(
            status_code=400,
            detail={"code": 40001, "message": "请输入文章链接"},
        )
    if "mp.weixin.qq.com/s/" not in url:
        raise HTTPException(
            status_code=400,
            detail={"code": 40002, "message": "请输入有效的公众号文章链接 (mp.weixin.qq.com/s/...)"},
        )
    if not check_wemp_service():
        raise HTTPException(
            status_code=503,
            detail={"code": 50301, "message": "we-mp-rss 服务未启动，无法添加精选文章"},
        )
    client = get_wemp_client()
    result = client.add_featured_article(url)
    if not result:
        raise HTTPException(
            status_code=502,
            detail={"code": 50201, "message": "调用 we-mp-rss 失败，请检查 WEMP_AUTH_TOKEN 配置"},
        )
    return {
        "success": True,
        "data": result,
        "message": "已开始添加/抓取，请稍后查询任务状态",
    }


@router.get("/wechat/featured/article/tasks/{task_id}")
async def get_wechat_featured_article_task(task_id: str):
    """查询精选文章添加任务状态。"""
    if not check_wemp_service():
        raise HTTPException(
            status_code=503,
            detail={"code": 50301, "message": "we-mp-rss 服务未启动"},
        )
    client = get_wemp_client()
    result = client.get_featured_article_task_status(task_id)
    if not result:
        raise HTTPException(
            status_code=404,
            detail={"code": 40404, "message": "任务不存在或已过期"},
        )
    return {"success": True, "data": result}


# ===================== we-mp-rss 本地文件代理 =====================
# 头像等静态资源存在 we-mp-rss(8001) 的 /files/... 下。早期直接返回
# http://127.0.0.1:8001/... 会跨域裂图；改为 /wemp/files/... 同源代理后，
# 在「仅反代 /api 到后端」的部署下 /wemp 前缀不会被转发 → 仍裂图。
# 因此这里提供 /api/wechat/files/... 端点（属于 /api 命名空间，反代必覆盖），
# 由后端转发到 8001 的 /files/...，彻底规避反代路径差异与跨域问题。


def _wemp_files_base() -> str:
    """返回 we-mp-rss 的 /files 根地址（如 http://127.0.0.1:8001）。

    每次调用动态读取 get_wemp_base_url()，避免模块级缓存锁定启动时的配置，
    便于通过环境变量 WEMP_RSS_BASE_URL 调整后无需重启即可生效。
    """
    base = (get_wemp_base_url() or "http://127.0.0.1:8001").rstrip("/")
    return base


# 允许代理的 we-mp-rss 本地静态目录（白名单）
# we-mp-rss 的 /files 静态根下实际存在头像（avatars）、封面上传（covers）、
# 标签图片（tags）等目录，见 we-mp-rss/apis/user.py 的 avatar/upload 接口。
_ALLOWED_WEMP_FILE_DIRS = (
    "avatars",
    "covers",
    "images",
    "tags",
    "icons",
    "uploads",
    "thumbs",
    "banners",
)

# 代理图片严格 MIME 白名单（禁止 text/html、image/svg+xml 等可执行脚本类型）
_ALLOWED_PROXY_IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/bmp",
    "image/avif",
}


def _validate_wemp_file_path(path: str) -> str:
    """规范化并校验 we-mp-rss 静态文件相对路径，防止路径穿越。"""
    import posixpath

    raw = unquote(path or "")
    if not raw or "\x00" in raw or "\\" in raw:
        raise ValueError("非法的文件路径")
    # 拒绝 URL 查询/片段分隔符与控制字符，防止注入上游请求目标
    if "?" in raw or "#" in raw:
        raise ValueError("非法的文件路径")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("非法的文件路径")
    if raw.startswith("/"):
        raise ValueError("禁止绝对路径")

    # 拒绝任何 .. / . 路径段（含 URL 编码解码后的形式）
    raw_parts = raw.split("/")
    if any(part in (".", "..") for part in raw_parts):
        raise ValueError("禁止路径穿越")

    parts = [part for part in raw_parts if part != ""]
    if not parts:
        raise ValueError("非法的文件路径")
    if parts[0] not in _ALLOWED_WEMP_FILE_DIRS:
        raise ValueError("不允许访问该目录")

    normalized = "/".join(parts)
    norm = posixpath.normpath(normalized)
    if norm != normalized or norm.startswith("../") or norm.startswith("/"):
        raise ValueError("非法的文件路径")
    return normalized


@router.get("/wechat/files/{path:path}")
async def proxy_wemp_files(path: str, request: Request):
    """同源代理 we-mp-rss 的本地静态文件（头像 / 封面等）。"""
    try:
        safe_path = _validate_wemp_file_path(path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    target = f"{_wemp_files_base()}/files/{quote(safe_path, safe='/')}"
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            upstream = await client.get(
                target,
                headers={"host": _wemp_files_base().split("://")[-1]},
            )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"获取资源失败: {e}")
    body = upstream.content
    return Response(
        content=body,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/octet-stream"),
        headers={
            "Content-Length": str(len(body)),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


# ===================== 微信图片代理 =====================
# 仅允许微信官方图片域名，防止被当作开放代理（SSRF）
_ALLOWED_IMG_HOSTS = (
    "mmbiz.qpic.cn",
    "mmbiz.qlogo.cn",
    "wx.qlogo.cn",
    "mp.weixin.qq.com",
    "weixin.qq.com",
)


@router.get("/wechat/proxy-image")
async def proxy_wechat_image(url: str = Query(..., description="原始图片 URL")):
    """代理微信文章图片，绕过 referer 防盗链。

    仅放行微信官方图片域名，避免成为开放代理（SSRF）。
    """
    try:
        parsed = urlparse(url)
    except Exception:
        raise HTTPException(status_code=400, detail="无效的图片 URL")

    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(status_code=400, detail="仅支持 http/https 图片")
    if not any(host == h or host.endswith("." + h) for h in _ALLOWED_IMG_HOSTS):
        raise HTTPException(status_code=400, detail="不支持的图片源")

    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
        "Referer": "https://mp.weixin.qq.com/",
        "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
    }
    try:
        async with httpx.AsyncClient(follow_redirects=False) as client:
            status_code, resp_headers, body = await safe_get_limited(
                client,
                url,
                headers=headers,
                timeout=20.0,
                max_bytes=10 * 1024 * 1024,
            )
        if status_code != 200:
            raise HTTPException(status_code=502, detail=f"图片源返回 {status_code}")
        ctype = (resp_headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype not in _ALLOWED_PROXY_IMAGE_MIME_TYPES:
            raise HTTPException(status_code=415, detail="不支持的图片类型")
        return Response(
            content=body,
            media_type=ctype,
            headers={
                "Content-Length": str(len(body)),
                "Cache-Control": "public, max-age=86400",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox",
            },
        )
    except HTTPException:
        raise
    except OutboundResponseTooLarge as e:
        raise HTTPException(status_code=413, detail=f"图片过大: {e}")
    except OutboundURLBlocked as e:
        raise HTTPException(status_code=400, detail=f"非法的图片 URL: {e}")
    except Exception as e:
        logger.warning(f"代理微信图片失败: {e}")
        raise HTTPException(status_code=502, detail="图片代理失败")
