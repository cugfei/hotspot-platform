# coding=utf-8
"""知识库管理相关接口（手动触发增量导入、查询状态等）。"""
import json
import os
import threading
from fastapi import APIRouter, Depends

from app.api.auth import require_auth
from app.core.permission import require_superuser

from app.services.kb_import import (
    run_kb_import, KB_STATUS_FILE, KB_PYTHON, KB_IMPORT_SCRIPT,
    run_maxkb_import, MAXKB_STATUS_FILE, MAXKB_PYTHON, MAXKB_IMPORT_SCRIPT,
    MAXKB_AUTO_IMPORT_ENABLED, DEFAULT_MAXKB_COOLDOWN_MINUTES, MAXKB_SYNC_DAYS_WINDOW,
)

router = APIRouter(prefix="/kb", tags=["kb"], dependencies=[Depends(require_auth)])


@router.post("/import", dependencies=[Depends(require_superuser())])
async def trigger_kb_import():
    """手动触发一次知识库增量导入（异步执行，立即返回「已触发」）。

    实际导入在后台线程通过 kb_services venv 运行 import_to_kb.py，
    进度与结果见服务端日志及 GET /api/kb/status。
    """
    threading.Thread(target=run_kb_import, daemon=True).start()
    return {"success": True, "message": "已触发知识库增量导入，请稍后通过 GET /api/kb/status 确认结果"}


@router.post("/maxkb-import", dependencies=[Depends(require_superuser())])
async def trigger_maxkb_import():
    """手动触发一次 MaxKB 知识库增量同步（异步执行，立即返回「已触发」）。

    后台线程经 kb_services venv 运行 import_to_maxkb.py（export 近 N 天 + import 上传），
    凭证来自 kb_services/maxkb.env。进度与结果见 GET /api/kb/maxkb-status。
    """
    threading.Thread(target=run_maxkb_import, daemon=True).start()
    return {"success": True, "message": "已触发 MaxKB 增量同步，请稍后通过 GET /api/kb/maxkb-status 确认结果"}


@router.get("/maxkb-status")
async def maxkb_status():
    """返回 MaxKB 增量同步环境信息与最近一次同步结果。"""
    last = None
    if os.path.exists(MAXKB_STATUS_FILE):
        try:
            with open(MAXKB_STATUS_FILE, "r", encoding="utf-8") as f:
                last = json.load(f)
        except Exception:
            last = None
    return {
        "env_ready": os.path.exists(MAXKB_PYTHON) and os.path.exists(MAXKB_IMPORT_SCRIPT),
        "auto_import_enabled": MAXKB_AUTO_IMPORT_ENABLED,
        "trigger_cooldown_minutes": DEFAULT_MAXKB_COOLDOWN_MINUTES,
        "sync_days_window": MAXKB_SYNC_DAYS_WINDOW,
        "python": MAXKB_PYTHON,
        "script": MAXKB_IMPORT_SCRIPT,
        "last_sync": last,
    }


@router.get("/status")
async def kb_status():
    """返回知识库增量导入环境信息与最近一次导入结果。"""
    last = None
    if os.path.exists(KB_STATUS_FILE):
        try:
            with open(KB_STATUS_FILE, "r", encoding="utf-8") as f:
                last = json.load(f)
        except Exception:
            last = None
    return {
        "env_ready": os.path.exists(KB_PYTHON) and os.path.exists(KB_IMPORT_SCRIPT),
        "python": KB_PYTHON,
        "script": KB_IMPORT_SCRIPT,
        "last_import": last,
        # 定时调度由 app 启动时注册的 APScheduler 负责（默认每 30 分钟一次）
        "scheduler": "apscheduler interval (KB_IMPORT_INTERVAL_MINUTES, 默认 30)",
    }


_WECHAT_ANALYSIS_STATUS_FILE = (
    "/home/ceshi/testplatv1/kb_services/last_wechat_analysis.json"
)


@router.get("/wechat-analysis-status")
async def wechat_analysis_status():
    """返回微信公众号自动 AI 分析的轮次结果与最近一次触发时间。

    由 app/main.py 的定时调度（run_wechat_auto_analysis，默认每 90 秒）周期性
    写入；新分析产生时会异步触发知识库增量导入，实现近实时入库。
    """
    last = None
    if os.path.exists(_WECHAT_ANALYSIS_STATUS_FILE):
        try:
            with open(_WECHAT_ANALYSIS_STATUS_FILE, "r", encoding="utf-8") as f:
                last = json.load(f)
        except Exception:
            last = None
    return {
        "enabled": os.getenv("WECHAT_AUTO_ANALYSIS", "true").lower()
        in ("1", "true", "yes", "on"),
        "interval_seconds": int(os.getenv("WECHAT_ANALYSIS_INTERVAL_SECONDS", "90")),
        "last_run": last,
    }
