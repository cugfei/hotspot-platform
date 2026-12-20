# coding=utf-8
"""
热榜 HTML 报告 API 路由

提供 TrendRadar 生成的 HTML 热榜报告的访问接口：
- 获取 HTML 报告文件列表（按日期分组）
- 获取单个 HTML 文件的完整内容
"""

import logging
import os
import re
from pathlib import Path
from typing import List, Dict, Any, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.api.auth import require_auth

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_auth)])


# ========== 路径配置 ==========

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_HTML_BASE_DIR = _PROJECT_ROOT / "trendRadar" / "output" / "html"

_DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HTML_FILE_RE = re.compile(r"^(\d{2})-(\d{2})\.html$")


# ========== Pydantic 模型 ==========

class HtmlReportItem(BaseModel):
    """单个 HTML 报告"""
    date: str                      # YYYY-MM-DD
    time: str                      # HH:MM
    path: str                      # "YYYY-MM-DD/HH-MM.html"
    size: int                      # 文件大小（字节）
    modified_at: str               # ISO 时间戳


class HtmlReportDateGroup(BaseModel):
    """按日期分组的 HTML 报告列表"""
    date: str                      # YYYY-MM-DD
    count: int
    items: List[HtmlReportItem]


class HtmlReportListResponse(BaseModel):
    """HTML 报告列表响应"""
    success: bool = True
    data: Dict[str, Any]


# ========== 辅助函数 ==========

def _list_html_reports() -> List[HtmlReportItem]:
    """扫描并返回所有 HTML 报告文件。"""
    if not _HTML_BASE_DIR.exists():
        return []

    reports: List[HtmlReportItem] = []

    for date_dir in sorted(_HTML_BASE_DIR.iterdir(), reverse=True):
        if not date_dir.is_dir():
            continue
        if not _DATE_DIR_RE.match(date_dir.name):
            continue

        for html_file in sorted(date_dir.glob("*.html"), reverse=True):
            if not html_file.is_file():
                continue
            m = _HTML_FILE_RE.match(html_file.name)
            if not m:
                continue

            hour, minute = m.group(1), m.group(2)
            stat = html_file.stat()
            size = int(stat.st_size)
            modified_at = datetime.fromtimestamp(stat.st_mtime).isoformat()

            reports.append(
                HtmlReportItem(
                    date=date_dir.name,
                    time=f"{hour}:{minute}",
                    path=f"{date_dir.name}/{html_file.name}",
                    size=size,
                    modified_at=modified_at,
                )
            )

    return reports


def _group_by_date(
    reports: List[HtmlReportItem],
) -> List[HtmlReportDateGroup]:
    """将报告按日期分组。"""
    groups: Dict[str, List[HtmlReportItem]] = {}
    for r in reports:
        groups.setdefault(r.date, []).append(r)

    result = []
    for date in sorted(groups.keys(), reverse=True):
        items = sorted(groups[date], key=lambda x: x.time, reverse=True)
        result.append(
            HtmlReportDateGroup(date=date, count=len(items), items=items)
        )
    return result


# ========== 路由接口 ==========

@router.get("/ai-analysis/html-reports")
async def list_html_reports(
    limit: int = Query(200, ge=1, le=1000, description="返回的文件数量上限"),
):
    """获取 HTML 热榜报告列表（按日期分组，时间倒序）。

    返回结构：
    {
        "success": true,
        "data": {
            "total": 32,
            "groups": [
                {
                    "date": "2026-06-23",
                    "count": 5,
                    "items": [
                        { "date": "2026-06-23", "time": "09:44", "path": "2026-06-23/09-44.html", "size": 15234, "modified_at": "..." }
                    ]
                }
            ]
        }
    }
    """
    try:
        reports = _list_html_reports()
        reports = reports[:limit]
        groups = _group_by_date(reports)

        return HtmlReportListResponse(
            data={
                "total": len(reports),
                "groups": [g.model_dump() for g in groups],
                "base_dir": str(_HTML_BASE_DIR),
            }
        )
    except Exception:
        logger.exception("读取 HTML 报告列表失败")
        raise HTTPException(status_code=500, detail="读取报告列表失败，请稍后重试")


@router.get("/ai-analysis/html-reports/raw/{path:path}")
async def get_html_report_raw(
    path: str,
):
    """获取单个 HTML 报告的原始内容（供前端 iframe 加载使用）。

    path 格式："YYYY-MM-DD/HH-MM.html"
    """
    return await get_html_report_content(path)


@router.get("/ai-analysis/html-reports/{path:path}")
async def get_html_report_content(
    path: str,
):
    """获取单个 HTML 报告的完整内容（直接返回 HTML 页面）。

    path 格式："YYYY-MM-DD/HH-MM.html"
    """
    try:
        # 安全校验：只允许 date/time 格式，防止路径穿越
        safe_path = path.replace("..", "").strip("/")
        parts = safe_path.split("/")
        if len(parts) != 2:
            raise HTTPException(status_code=400, detail="路径格式错误，应为 YYYY-MM-DD/HH-MM.html")

        date_str, filename = parts[0], parts[1]
        if not _DATE_DIR_RE.match(date_str):
            raise HTTPException(status_code=400, detail="日期格式错误")
        if not _HTML_FILE_RE.match(filename):
            raise HTTPException(status_code=400, detail="文件名格式错误")

        html_file = _HTML_BASE_DIR / date_str / filename
        if not html_file.exists() or not html_file.is_file():
            raise HTTPException(status_code=404, detail=f"报告文件不存在: {path}")

        # 安全校验：确保在 base dir 内
        html_file_resolved = html_file.resolve()
        base_resolved = _HTML_BASE_DIR.resolve()
        if not str(html_file_resolved).startswith(str(base_resolved)):
            raise HTTPException(status_code=400, detail="非法路径")

        html_content = html_file.read_text(encoding="utf-8")
        return HTMLResponse(content=html_content, status_code=200)

    except HTTPException:
        raise
    except Exception:
        logger.exception("读取 HTML 报告失败")
        raise HTTPException(status_code=500, detail="读取报告失败，请稍后重试")
