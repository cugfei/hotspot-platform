# coding=utf-8
"""FastAPI 主应用入口。"""

import os
import re
import logging
import threading
from datetime import datetime, timedelta

from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.api import hotspots, articles, wechat, sources, media, keywords, config, assistant, ai_analysis, notifications, sso, users, auth, casdoor, kb, rss, wechat_login, ai_filter, favorites
from app.services.kb_import import run_kb_import
from app.core.permission import require_superuser
from app.core.request_guard import get_cors_allowed_origins, should_block_cookie_write
from hot_content_bridge.config import BridgeConfig
from hot_content_bridge.daemon import PipelineDaemon, install_signal_handlers
from hot_content_bridge.rss_sync import RSSSyncDaemon, set_rss_daemon

logger = logging.getLogger(__name__)

# 全局 daemon 引用（用于 shutdown 停止）
_daemon: PipelineDaemon | None = None
_daemon_thread: threading.Thread | None = None

_rss_daemon: RSSSyncDaemon | None = None
_rss_daemon_thread: threading.Thread | None = None

# 手动触发爬取的并发保护（防止重复触发导致任务堆积）
_crawl_trigger_lock = threading.Lock()


def _start_pipeline_daemon():
    """启动后台爬取守护进程（非阻塞，在独立线程中运行）。"""
    global _daemon, _daemon_thread
    try:
        cfg = BridgeConfig.load()
        settings = cfg.pipeline_daemon
        if not settings.enabled:
            logger.info("管道调度已禁用 (pipeline_daemon.enabled=false)，跳过启动")
            return

        _daemon = PipelineDaemon(cfg, settings)
        _daemon_thread = threading.Thread(target=_daemon.run_forever, name="PipelineDaemon", daemon=True)
        _daemon_thread.start()
        logger.info(
            "管道调度已启动: startup=%s, interval=%dmin, delay=%ds",
            settings.run_on_startup,
            settings.hotlist_interval_minutes,
            settings.initial_delay_seconds,
        )
    except Exception as e:
        logger.error("管道调度启动失败: %s", exc_info=True)


def _stop_pipeline_daemon():
    """停止后台爬取守护进程。"""
    global _daemon
    if _daemon:
        _daemon.stop()
        logger.info("管道调度已发送停止信号")


# ========== RSS 同步守护进程 ==========
def _start_rss_daemon():
    """启动 RSS 同步守护进程（非阻塞，独立线程）。"""
    global _rss_daemon, _rss_daemon_thread
    try:
        cfg = BridgeConfig.load()
        settings = cfg.rss_sync
        if not settings.enabled:
            logger.info("RSS 同步已禁用 (rss_sync.enabled=false)，跳过启动")
            return
        _rss_daemon = RSSSyncDaemon(cfg, settings)
        set_rss_daemon(_rss_daemon)
        _rss_daemon_thread = threading.Thread(target=_rss_daemon.run_forever, name="RSSSyncDaemon", daemon=True)
        _rss_daemon_thread.start()
        logger.info(
            "RSS 同步已启动: startup=%s, interval=%ds",
            settings.run_on_startup,
            settings.rss_poll_interval_seconds,
        )
    except Exception:
        logger.error("RSS 同步启动失败", exc_info=True)


def _stop_rss_daemon():
    """停止 RSS 同步守护进程。"""
    global _rss_daemon
    if _rss_daemon:
        _rss_daemon.stop()
        logger.info("RSS 同步已发送停止信号")


# ========== 知识库定时增量导入调度 ==========
# import_to_kb 依赖 qdrant_client（仅 kb_services/.venv 具备），故通过子进程执行。
_KB_SCHEDULER: BackgroundScheduler | None = None
KB_IMPORT_INTERVAL_MINUTES = int(os.getenv("KB_IMPORT_INTERVAL_MINUTES", "30"))


def _start_kb_scheduler():
    """启动知识库定时增量导入调度（每 KB_IMPORT_INTERVAL_MINUTES 分钟一次）。"""
    global _KB_SCHEDULER
    if os.getenv("KB_AUTO_IMPORT_ENABLED", "true").lower() not in ("1", "true", "yes", "on"):
        logger.info("KB 自动导入已禁用(KB_AUTO_IMPORT_ENABLED=false)，跳过定时调度启动")
        return
    try:
        # 环境缺失时静默跳过（例如尚未安装 kb_services venv）
        if not (os.path.exists("/home/ceshi/testplatv1/kb_services/.venv/bin/python") and os.path.exists("/home/ceshi/testplatv1/kb_services/import_to_kb.py")):
            logger.warning("知识库导入环境缺失，跳过定时增量导入调度")
            return
        _KB_SCHEDULER = BackgroundScheduler()
        _KB_SCHEDULER.add_job(
            run_kb_import,
            "interval",
            minutes=KB_IMPORT_INTERVAL_MINUTES,
            id="kb_incremental_import",
            # 启动后约 1 分钟执行首次导入，尽快把已抓取的公众号正文纳入知识库
            next_run_time=datetime.now() + timedelta(minutes=1),
            max_instances=1,
            coalesce=True,
        )
        _KB_SCHEDULER.start()
        logger.info("知识库定时增量导入调度已启动，间隔 %d 分钟", KB_IMPORT_INTERVAL_MINUTES)
    except Exception:
        logger.error("知识库定时增量导入调度启动失败", exc_info=True)


def _stop_kb_scheduler():
    """停止知识库定时增量导入调度。"""
    global _KB_SCHEDULER
    if _KB_SCHEDULER:
        try:
            _KB_SCHEDULER.shutdown(wait=False)
        except Exception:
            pass
        logger.info("知识库定时增量导入调度已停止")


# ========== MaxKB 每日兜底增量同步调度 ==========
# 近实时的事件触发（RSS/微信自动分析后）已覆盖绝大多数新文章；
# 此处为兜底 cron，兜住「未经 RSS/微信分析直写」的遗漏文章（如趋势新闻库直写）。
_MAXKB_SCHEDULER: BackgroundScheduler | None = None
MAXKB_SYNC_HOUR = int(os.getenv("MAXKB_SYNC_HOUR", "4"))
MAXKB_SYNC_MINUTE = int(os.getenv("MAXKB_SYNC_MINUTE", "0"))


def _start_maxkb_scheduler():
    """启动 MaxKB 每日兜底增量同步调度（默认每日 04:00）。"""
    global _MAXKB_SCHEDULER
    if os.getenv("MAXKB_AUTO_IMPORT_ENABLED", "true").lower() not in ("1", "true", "yes", "on"):
        logger.info("MaxKB 自动同步已禁用(MAXKB_AUTO_IMPORT_ENABLED=false)，跳过定时调度启动")
        return
    try:
        if not (os.path.exists("/home/ceshi/testplatv1/kb_services/.venv/bin/python") and os.path.exists("/home/ceshi/testplatv1/kb_services/import_to_maxkb.py")):
            logger.warning("MaxKB 导入环境缺失，跳过定时兜底同步调度")
            return
        from app.services.kb_import import run_maxkb_import

        _MAXKB_SCHEDULER = BackgroundScheduler()
        _MAXKB_SCHEDULER.add_job(
            run_maxkb_import,
            CronTrigger(hour=MAXKB_SYNC_HOUR, minute=MAXKB_SYNC_MINUTE),
            id="maxkb_daily_sync",
            max_instances=1,
            coalesce=True,
        )
        _MAXKB_SCHEDULER.start()
        logger.info("MaxKB 每日兜底同步调度已启动，每日 %02d:%02d", MAXKB_SYNC_HOUR, MAXKB_SYNC_MINUTE)
    except Exception:
        logger.error("MaxKB 每日兜底同步调度启动失败", exc_info=True)


def _stop_maxkb_scheduler():
    """停止 MaxKB 每日兜底增量同步调度。"""
    global _MAXKB_SCHEDULER
    if _MAXKB_SCHEDULER:
        try:
            _MAXKB_SCHEDULER.shutdown(wait=False)
        except Exception:
            pass
        logger.info("MaxKB 每日兜底同步调度已停止")


# ========== 微信公众号文章自动 AI 分析调度 ==========
# 与热榜 run_analysis_step 同理：周期性扫描「有正文但无分析」的微信文章并自动分析。
_WECHAT_ANALYSIS_SCHEDULER: BackgroundScheduler | None = None
WECHAT_AUTO_ANALYSIS_ENABLED = os.getenv("WECHAT_AUTO_ANALYSIS", "true").lower() in ("1", "true", "yes", "on")
WECHAT_ANALYSIS_INTERVAL_SECONDS = int(os.getenv("WECHAT_ANALYSIS_INTERVAL_SECONDS", "90"))


def _start_wechat_analysis_scheduler():
    """启动微信公众号文章自动 AI 分析调度（默认开启，可由 WECHAT_AUTO_ANALYSIS=false 关闭）。"""
    global _WECHAT_ANALYSIS_SCHEDULER
    if not WECHAT_AUTO_ANALYSIS_ENABLED:
        logger.info("微信公众号自动分析已禁用 (WECHAT_AUTO_ANALYSIS=false)")
        return
    try:
        from app.api.wechat import run_wechat_auto_analysis

        _WECHAT_ANALYSIS_SCHEDULER = BackgroundScheduler()
        _WECHAT_ANALYSIS_SCHEDULER.add_job(
            run_wechat_auto_analysis,
            "interval",
            seconds=WECHAT_ANALYSIS_INTERVAL_SECONDS,
            id="wechat_auto_analysis",
            # 启动后约 30 秒执行首次，尽快为已抓取正文的新文章补分析
            next_run_time=datetime.now() + timedelta(seconds=30),
            max_instances=1,
            coalesce=True,
        )
        _WECHAT_ANALYSIS_SCHEDULER.start()
        logger.info(
            "微信公众号自动分析调度已启动，间隔 %d 秒",
            WECHAT_ANALYSIS_INTERVAL_SECONDS,
        )
    except Exception:
        logger.error("微信公众号自动分析调度启动失败", exc_info=True)


def _stop_wechat_analysis_scheduler():
    """停止微信公众号文章自动 AI 分析调度。"""
    global _WECHAT_ANALYSIS_SCHEDULER
    if _WECHAT_ANALYSIS_SCHEDULER:
        try:
            _WECHAT_ANALYSIS_SCHEDULER.shutdown(wait=False)
        except Exception:
            pass
        logger.info("微信公众号自动分析调度已停止")


# ========== RSS 文章自动 AI 分析调度 ==========
# 周期性扫描「已抓取正文但无分析」的 RSS 文章并自动分析，
# 产生新分析时联动触发 KB 增量导入（实现「爬取后自动 AI 分析 + 自动入知识库」）。
_RSS_ANALYSIS_SCHEDULER: BackgroundScheduler | None = None
RSS_AUTO_ANALYSIS_ENABLED = os.getenv("RSS_AUTO_ANALYSIS", "true").lower() in ("1", "true", "yes", "on")
RSS_ANALYSIS_INTERVAL_SECONDS = int(os.getenv("RSS_ANALYSIS_INTERVAL_SECONDS", "120"))


def _start_rss_analysis_scheduler():
    """启动 RSS 文章自动 AI 分析调度（默认开启，可由 RSS_AUTO_ANALYSIS=false 关闭）。"""
    global _RSS_ANALYSIS_SCHEDULER
    if not RSS_AUTO_ANALYSIS_ENABLED:
        logger.info("RSS 自动分析已禁用 (RSS_AUTO_ANALYSIS=false)")
        return
    try:
        from app.api.rss import run_rss_auto_analysis

        _RSS_ANALYSIS_SCHEDULER = BackgroundScheduler()
        _RSS_ANALYSIS_SCHEDULER.add_job(
            run_rss_auto_analysis,
            "interval",
            seconds=RSS_ANALYSIS_INTERVAL_SECONDS,
            id="rss_auto_analysis",
            next_run_time=datetime.now() + timedelta(seconds=45),
            max_instances=1,
            coalesce=True,
        )
        _RSS_ANALYSIS_SCHEDULER.start()
        logger.info("RSS 自动分析调度已启动，间隔 %d 秒", RSS_ANALYSIS_INTERVAL_SECONDS)
    except Exception:
        logger.error("RSS 自动分析调度启动失败", exc_info=True)


def _stop_rss_analysis_scheduler():
    """停止 RSS 文章自动 AI 分析调度。"""
    global _RSS_ANALYSIS_SCHEDULER
    if _RSS_ANALYSIS_SCHEDULER:
        try:
            _RSS_ANALYSIS_SCHEDULER.shutdown(wait=False)
        except Exception:
            pass
        logger.info("RSS 自动分析调度已停止")


app = FastAPI(
    title="热点发现平台 API",
    description="整合 TrendRadar、crawl4ai、we-mp-rss 的热点发现平台",
    version="1.0.0",
)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []
    for error in exc.errors():
        field = ".".join(str(loc) for loc in error.get("loc", []))
        msg = error.get("msg", "")
        errors.append(f"{field}: {msg}")
    return JSONResponse(
        status_code=422,
        content={"detail": "请求参数验证失败", "errors": errors},
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"未处理的异常: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "服务器内部错误，请稍后重试"},
    )


# Cookie 写请求 CSRF 防护：仅凭 trendradar_session Cookie 鉴权的写请求必须同源
# 或携带 X-Session-Token 请求头（CORS 在其后注册以成为最外层中间件）。
@app.middleware("http")
async def csrf_protect_cookie_writes(request: Request, call_next):
    if should_block_cookie_write(request):
        return JSONResponse(
            status_code=403,
            content={"detail": "跨站写请求被拒绝：请使用同源页面或携带 X-Session-Token"},
        )
    return await call_next(request)


# CORS 配置：白名单来自环境变量 CORS_ALLOWED_ORIGINS，禁止 "*" + credentials
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Session-Token", "X-Internal-Token", "X-Requested-With"],
)

# 注册路由
app.include_router(hotspots.router, prefix="/api", tags=["hotspots"])
app.include_router(articles.router, prefix="/api", tags=["articles"])
app.include_router(wechat.router, prefix="/api", tags=["wechat"])
app.include_router(sources.router, prefix="/api/sources", tags=["sources"])
app.include_router(media.router, prefix="/api", tags=["media"])

app.include_router(keywords.router, prefix="/api", tags=["keywords"])
app.include_router(config.router, prefix="/api", tags=["config"])
app.include_router(assistant.router, prefix="/api", tags=["assistant"])
app.include_router(ai_analysis.router, prefix="/api", tags=["ai-analysis"])
app.include_router(notifications.router, prefix="/api/notifications", tags=["notifications"])
app.include_router(sso.router, prefix="/api", tags=["sso"])
app.include_router(users.router, prefix="/api", tags=["users"])
app.include_router(auth.router, prefix="/api", tags=["auth"])
app.include_router(casdoor.router, prefix="/api", tags=["casdoor"])
app.include_router(wechat_login.router, prefix="/api", tags=["wechat-login"])
app.include_router(kb.router, prefix="/api", tags=["kb"])
app.include_router(rss.router, prefix="/api", tags=["rss"])
app.include_router(ai_filter.router, prefix="/api", tags=["ai-filter"])
app.include_router(favorites.router, prefix="/api", tags=["favorites"])


# ========== RSS 独立控制台（前端构建产物托管于 /rss）==========
_RSS_ADMIN_DIST = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "web",
    "rss-admin",
    "dist",
)
if os.path.isdir(_RSS_ADMIN_DIST):

    @app.get("/rss")
    async def _rss_console_redirect():
        # 保证带结尾斜杠，静态文件根才能命中 index.html
        return RedirectResponse(url="/rss/")

    app.mount("/rss", StaticFiles(directory=_RSS_ADMIN_DIST, html=True), name="rss-admin")
    logger.info("RSS 控制台已挂载: /rss -> %s", _RSS_ADMIN_DIST)
else:
    logger.warning("RSS 控制台构建目录不存在，跳过挂载: %s", _RSS_ADMIN_DIST)


@app.get("/")
async def root():
    """根路径 - API 信息。"""
    return {
        "name": "热点发现平台 API",
        "version": "1.0.0",
        "docs": "/docs",
        "redoc": "/redoc",
    }


@app.get("/api/status")
async def get_status():
    """获取系统状态（公开健康检查）。"""
    cfg = BridgeConfig.load()
    return {
        "status": "ok",
        "data_dir": str(cfg.data_dir),
        "pipeline_daemon": {
            "enabled": cfg.pipeline_daemon.enabled,
            "run_on_startup": cfg.pipeline_daemon.run_on_startup,
            "hotlist_interval_minutes": cfg.pipeline_daemon.hotlist_interval_minutes,
            "running": _daemon is not None and _daemon_thread is not None,
        },
        "rss_sync": {
            "enabled": cfg.rss_sync.enabled,
            "running": _rss_daemon is not None and _rss_daemon_thread is not None,
            "poll_interval_seconds": cfg.rss_sync.rss_poll_interval_seconds,
        },
    }


# ========== SPA 回退（支持前端 history 路由刷新）==========
# 前端使用 createBrowserRouter（history 模式），刷新 /rss-content 等子路由时浏览器
# 会向服务端请求该路径。对无扩展名的非 API 路径回退到前端 index.html，避免 404。
_FRONTEND_DIST = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "web",
    "frontend",
    "dist",
)
_SPA_ASSET_EXT = {
    ".js",
    ".css",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".ico",
    ".json",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".map",
    ".webp",
    ".webmanifest",
    ".txt",
}

# index.html（壳层）完全不缓存（no-store），避免部署后浏览器长期持有引用旧 chunk 的 HTML。
_HTML_NO_CACHE = {"Cache-Control": "no-store"}
# 哈希化构建产物（内容指纹稳定）长期缓存且不可变，提升命中率与加载性能。
_ASSET_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
# 匹配 Vite 产物哈希文件名：name-[A-Za-z0-9_-]{6,}.ext（如 ArticleDetail-BqUZIu54.js）
_HASHED_ASSET_RE = re.compile(r"-[\w-]{6,}\.[A-Za-z0-9]+$")


@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    # 未知 API / RSS 控制台路径保持真实 404（JSON），不回退为前端 HTML
    if full_path.startswith("api/") or full_path.startswith("rss/"):
        raise HTTPException(status_code=404, detail="Not Found")

    # 若请求对应构建产物中的真实静态文件（/assets/*、/favicon.svg 等），直接返回，
    # 避免 history 模式下静态资源请求落到后端时返回 404 导致页面空白。
    if full_path and not full_path.endswith("/"):
        candidate = os.path.normpath(os.path.join(_FRONTEND_DIST, full_path))
        # 路径穿越防护：仅在 dist 目录内才返回文件
        in_dist = os.path.commonpath([candidate, _FRONTEND_DIST]) == _FRONTEND_DIST if hasattr(os.path, "commonpath") else candidate.startswith(_FRONTEND_DIST + os.sep)
        if in_dist and os.path.isfile(candidate):
            # 哈希化产物（/assets/*）可长期缓存；非哈希资源（favicon.svg 等）不缓存
            filename = os.path.basename(candidate)
            headers = _ASSET_IMMUTABLE if _HASHED_ASSET_RE.search(filename) else _HTML_NO_CACHE
            return FileResponse(candidate, headers=headers)
        # 关键修复：带有静态资源扩展名但磁盘上不存在的文件（典型场景：新构建后
        # 被删除的旧哈希分块，如 RssContent-tbEh0WiF.js），必须返回 404。否则会错误
        # 兜底返回 index.html（HTML），浏览器将其当作 JS 模块解析，报
        # “Failed to fetch dynamically imported module”。仅无扩展名的前端 history
        # 路由路径（如 /rss-content）才应回退到 index.html。
        if os.path.splitext(full_path)[1].lower() in _SPA_ASSET_EXT:
            raise HTTPException(status_code=404, detail="Not Found")

    # 其余无扩展名路径（前端 history 路由子路由，如 /rss-content）回退到 index.html
    index_html = os.path.join(_FRONTEND_DIST, "index.html")
    if os.path.isfile(index_html):
        return FileResponse(index_html, headers=_HTML_NO_CACHE)
    raise HTTPException(status_code=404, detail="Not Found")


# ========== 启动/关闭事件 ==========
@app.on_event("startup")
async def startup_event():
    """应用启动时自动爬取当日热榜数据。"""
    _start_pipeline_daemon()
    _start_rss_daemon()

    # 初始化 MCP 工具
    try:
        from app.services.mcp_tools import register_builtin_tools

        register_builtin_tools()
        logger.info("MCP 工具初始化完成")
    except Exception as e:
        logger.error("MCP 工具初始化失败: %s", exc_info=True)

    # 初始化 AI 分析模板
    try:
        from app.models import get_session_factory, init_default_analysis_templates

        session_factory = get_session_factory()
        db = session_factory()
        try:
            init_default_analysis_templates(db)
            logger.info("AI分析模板初始化完成")
        finally:
            db.close()
    except Exception as e:
        logger.error("AI分析模板初始化失败: %s", exc_info=True)

    # 初始化 RBAC 权限数据（角色 + 权限 + 映射）
    try:
        from app.models import get_session_factory, init_rbac_data

        session_factory = get_session_factory()
        db = session_factory()
        try:
            init_rbac_data(db)
            logger.info("RBAC权限数据初始化完成")
        finally:
            db.close()
    except Exception as e:
        logger.error("RBAC权限数据初始化失败: %s", exc_info=True)

    # 初始化独立用户体系（认证表 + 种子用户）
    try:
        from app.api.auth import init_auth_tables, init_seed_users
        from app.models import get_session_factory

        # 确保认证相关表已创建
        init_auth_tables()

        session_factory = get_session_factory()
        db = session_factory()
        try:
            init_seed_users(db)
            logger.info("独立用户体系初始化完成")
        finally:
            db.close()

        # 增量迁移：为 users 表补充微信登录字段
        try:
            from app.core.database import get_engine
            from app.models import migrate_user_wechat_columns

            migrate_user_wechat_columns(get_engine())
        except Exception as e:  # noqa: BLE001
            logger.error("微信字段迁移失败: %s", exc_info=True)
    except Exception as e:
        logger.error("独立用户体系初始化失败: %s", exc_info=True)

    # 启动知识库定时增量导入调度（含微信公众号正文）
    _start_kb_scheduler()

    # 启动 MaxKB 每日兜底同步调度（近实时事件触发之外的补充）
    _start_maxkb_scheduler()

    # 启动微信公众号文章自动 AI 分析调度
    _start_wechat_analysis_scheduler()

    # 启动 RSS 文章自动 AI 分析调度（爬取后自动分析并联动入知识库）
    _start_rss_analysis_scheduler()

    # 启动 AI 筛选结果缓存预热：取今日热榜 + 通用兴趣后台计算并写缓存，
    # 使首个用户点击 AI 筛选时命中缓存、避免冷计算导致的长时间转圈。
    try:
        from app.api.ai_filter import trigger_startup_warmup

        trigger_startup_warmup()
        logger.info("AI 筛选启动预热任务已注册")
    except Exception as e:  # noqa: BLE001
        logger.error("AI 筛选启动预热注册失败: %s", exc_info=True)


@app.on_event("shutdown")
async def shutdown_event():
    """应用关闭时停止后台爬取进程。"""
    _stop_pipeline_daemon()
    _stop_rss_daemon()
    _stop_kb_scheduler()
    _stop_maxkb_scheduler()
    _stop_wechat_analysis_scheduler()
    _stop_rss_analysis_scheduler()


@app.post("/api/crawl/trigger", dependencies=[Depends(require_superuser())])
def trigger_crawl():
    """手动触发一次热榜数据爬取（仅超级管理员，非阻塞后台执行，带并发锁）。"""
    global _daemon
    if _daemon is None:
        return {"success": False, "message": "管道调度未运行，请检查 pipeline_daemon.enabled 配置"}

    if not _crawl_trigger_lock.acquire(blocking=False):
        return {"success": False, "message": "已有爬取任务正在执行，请稍后再试"}

    daemon = _daemon

    def _run_in_background():
        try:
            daemon.run_once()
            logger.info("手动触发的爬取任务已完成")
        except Exception:
            logger.exception("手动触发的爬取任务失败")
        finally:
            _crawl_trigger_lock.release()

    try:
        t = threading.Thread(target=_run_in_background, name="ManualCrawl", daemon=True)
        t.start()
    except Exception:
        _crawl_trigger_lock.release()
        logger.exception("启动手动爬取线程失败")
        return {"success": False, "message": "启动爬取任务失败，请稍后重试"}
    return {"success": True, "message": "爬取任务已在后台启动"}


if __name__ == "__main__":
    import uvicorn

    # pi-lens-ignore: no-server-bind-wildcard
    uvicorn.run(app, host="0.0.0.0", port=8000)
