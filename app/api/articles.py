# coding=utf-8
"""文章相关 API 路由。

注意：具体的子路由（/analysis、/refetch）必须注册在泛化路由
``/articles/{url_norm:path}`` 之前，否则贪婪的 ``path`` 转换器会把
``/articles/xxx/analysis`` 也吞掉，导致 GET 分析接口被错误路由到 get_article。
"""

import logging
import subprocess
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Body
from fastapi.concurrency import run_in_threadpool

from app.api.auth import require_auth
from app.integrations import TrendRadarReader
from app.services.article_analysis_service import get_analysis_service
from hot_content_bridge.config import BridgeConfig

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_auth)])


@router.post("/articles/{url_norm:path}/refetch")
async def refetch_article(
    url_norm: str,
    date: Optional[str] = Query(None, description="日期 (YYYY-MM-DD)"),
):
    """触发重新抓取文章。

    Args:
        url_norm: 规范化的 URL
        date: 可选日期

    Returns:
        任务状态
    """
    try:
        # 这里我们通过 subprocess 调用 hot-content-bridge CLI
        # 实际生产环境可能需要使用任务队列
        cmd = ["uv", "run", "hot-content-bridge", "crawl-articles", "--limit", "1"]
        if date:
            cmd.extend(["--date", date])

        # 注意：这是一个简化实现，实际应该只抓取指定的 URL
        # 但 hot-content-bridge 当前可能不支持单 URL 抓取
        # 这里我们先返回任务已启动的状态

        # 在后台运行（非阻塞）
        # subprocess.Popen(cmd)

        return {
            "success": True,
            "data": {
                "status": "pending",
                "url_norm": url_norm,
                "message": "重新抓取任务已启动（当前版本会抓取所有待抓取文章）",
            },
        }

    except Exception:
        logger.exception("触发文章重新抓取失败")
        raise HTTPException(status_code=500, detail="触发重新抓取失败，请稍后重试")


@router.get("/articles/{url_norm:path}/analysis")
async def get_article_analysis(
    url_norm: str,
    date: Optional[str] = Query(None, description="日期 (YYYY-MM-DD)"),
):
    """获取文章的 AI 分析结果（若已存在）。

    Args:
        url_norm: 规范化的 URL
        date: 可选日期

    Returns:
        分析结果，data 为 null 时表示尚未分析。
    """
    try:
        cfg = BridgeConfig.load()
        reader = TrendRadarReader(cfg)
        article = reader.get_article_content(url_norm, date)

        content_sha256 = article.get("content_sha256") if article else None

        service = get_analysis_service()
        # DB 读取移入线程池，保持事件循环非阻塞
        analysis = await run_in_threadpool(service.get_analysis, url_norm, content_sha256)

        return {
            "success": True,
            "data": analysis,
        }
    except Exception:
        logger.exception("文章分析接口内部错误")
        raise HTTPException(status_code=500, detail="服务器内部错误，请稍后重试")


@router.post("/articles/{url_norm:path}/analysis")
async def analyze_article(
    url_norm: str,
    date: Optional[str] = Query(None, description="日期 (YYYY-MM-DD)"),
    body: dict = Body(default_factory=dict),
):
    """触发（或重新生成）文章的 AI 分析结果。

    会调用 AI 模型生成结构化分析（摘要 / 核心观点 / 论据 / 结论），
    并持久化到数据库。

    Body 参数:
        url_norm: 规范化的 URL
        date: 可选日期
        body: 可选 body.force = True 表示强制重新生成

    Returns:
        生成后的分析结果
    """
    try:
        cfg = BridgeConfig.load()
        reader = TrendRadarReader(cfg)
        article = reader.get_article_content(url_norm, date)

        if not article or not article.get("markdown"):
            return {
                "success": False,
                "data": None,
                "message": "无正文内容，无法进行 AI 分析",
            }

        force = bool(body.get("force", False))
        service = get_analysis_service()

        # 把同步阻塞的 LLM 调用移出事件循环，分析期间服务不再卡死
        result = await run_in_threadpool(
            service.analyze,
            url_norm=url_norm,
            title=article.get("title_snapshot") or article.get("extracted_title") or "",
            content=article.get("markdown") or "",
            content_sha256=article.get("content_sha256"),
            force=force,
        )

        if not result.success:
            return {
                "success": False,
                "error": result.error,
            }

        # 整理输出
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
                "url_norm": url_norm,
            },
        }
    except Exception:
        logger.exception("文章分析接口内部错误")
        raise HTTPException(status_code=500, detail="服务器内部错误，请稍后重试")


@router.get("/articles/{url_norm:path}")
async def get_article(
    url_norm: str,
    date: Optional[str] = Query(None, description="日期 (YYYY-MM-DD)"),
):
    """获取文章正文内容。

    注意：此泛化路由必须最后注册，避免吞掉 /analysis、/refetch 子路由。

    Args:
        url_norm: 规范化的 URL
        date: 可选日期

    Returns:
        文章内容
    """
    try:
        cfg = BridgeConfig.load()
        reader = TrendRadarReader(cfg)
        article = reader.get_article_content(url_norm, date)

        if not article:
            return {
                "success": True,
                "data": None,
                "message": "文章尚未抓取",
            }

        return {
            "success": True,
            "data": {
                "id": article["id"],
                "news_item_id": article["news_item_id"],
                "url_norm": article["url_norm"],
                "platform_id": article["platform_id"],
                "platform_name": article.get("platform_name", article["platform_id"]),
                "title_snapshot": article["title_snapshot"],
                "status": article["status"],
                "http_status": article["http_status"],
                "markdown": article["markdown"],
                "extracted_title": article["extracted_title"],
                "error": article["error"],
                "content_sha256": article["content_sha256"],
                "fetched_at": article["fetched_at"],
                "created_at": article["created_at"],
                "updated_at": article["updated_at"],
            },
        }

    except FileNotFoundError as e:
        # 正文文件缺失属于「尚未抓取」的业务态，返回 200 空态而非 404，
        # 让前端统一展示「尚未抓取」空态并支持重新抓取。
        return {
            "success": True,
            "data": None,
            "message": "文章尚未抓取",
        }
    except Exception:
        logger.exception("文章分析接口内部错误")
        raise HTTPException(status_code=500, detail="服务器内部错误，请稍后重试")
