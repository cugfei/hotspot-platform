# coding=utf-8
"""
知识库增量导入触发模块。

在「正确的虚拟环境」(kb_services/.venv，含 qdrant_client) 中执行
kb_services/import_to_kb.py，将趋势文章 / RSS / 公众号正文增量同步进
Qdrant 知识库。

之所以用子进程而非直接 import，是因为主应用 venv 未安装 qdrant_client，
而 import_to_kb 依赖它。import_to_kb.run_import 本身已是「稳定 UUID +
已有分块跳过」的幂等增量实现，重复运行安全。
"""
import os
import asyncio
import json
import subprocess
import threading
import datetime
import logging

logger = logging.getLogger(__name__)

# KB 自动导入总开关（默认开启）。关闭后：检索永不被导入持写锁阻塞，
# 但知识库不会随爬取/分析自动更新；需要刷新时改用 POST /api/kb/import 手动导入。
# 背景：嵌入式 Qdrant 同一目录只允许一个 client，导入(写)与检索(读)无法并发，
# 自动导入频繁持锁会把检索打成 500（“暂未检索到”）。生产环境应改用 Qdrant server 模式。
KB_AUTO_IMPORT_ENABLED = os.getenv("KB_AUTO_IMPORT_ENABLED", "true").lower() in (
    "1", "true", "yes", "on"
)

# kb_services 的专用 venv（含 qdrant_client / httpx）
KB_PYTHON = "/home/ceshi/testplatv1/kb_services/.venv/bin/python"
KB_IMPORT_SCRIPT = "/home/ceshi/testplatv1/kb_services/import_to_kb.py"
# 每次导入的结果状态落盘，便于运维观测（GET /api/kb/status 读取）
KB_STATUS_FILE = "/home/ceshi/testplatv1/kb_services/last_import.json"

# 防止并发导入（subprocess 期间锁住全局变量）
_import_lock = threading.Lock()


def _write_status(status: dict):
    """将导入结果写入状态文件（best-effort）。"""
    try:
        import json
        status = dict(status)
        status["timestamp"] = datetime.datetime.now().isoformat(timespec="seconds")
        with open(KB_STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump(status, f, ensure_ascii=False, indent=2)
    except Exception:
        logger.warning("写入知识库导入状态文件失败", exc_info=True)


def run_kb_import(timeout: int = 1800) -> dict:
    """执行一次知识库增量导入，返回状态字典。

    Returns:
        {
            "success": bool,
            "status": "done" | "running" | "missing_env" | "timeout" | "error",
            "message": str,
        }
    """
    if not _import_lock.acquire(blocking=False):
        logger.info("知识库增量导入正在进行，跳过本次请求")
        result = {"success": False, "status": "running", "message": "知识库导入正在进行中，请稍后再试"}
        _write_status(result)
        return result

    try:
        if not (os.path.exists(KB_PYTHON) and os.path.exists(KB_IMPORT_SCRIPT)):
            logger.warning("知识库导入环境缺失：%s / %s", KB_PYTHON, KB_IMPORT_SCRIPT)
            result = {
                "success": False,
                "status": "missing_env",
                "message": "知识库导入环境缺失（kb_services venv 或脚本未找到）",
            }
            _write_status(result)
            return result

        logger.info("开始知识库增量导入（子进程）...")
        proc = subprocess.run(
            [KB_PYTHON, KB_IMPORT_SCRIPT],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0:
            # 从脚本输出中解析导入统计（scanned/embedded_new/upserted/skipped）
            stats = _parse_import_stats(proc.stdout)
            logger.info("知识库增量导入完成: %s", stats)
            result = {"success": True, "status": "done", "message": "知识库增量导入完成", "stats": stats}
            _write_status(result)
            # 导入成功后异步刷新 AI 筛选通用模板分类缓存（覆盖当天增量，使首页 AI 筛选常热）
            try:
                threading.Thread(target=_background_precompute, daemon=True).start()
            except Exception:  # noqa: BLE001
                pass
            return result
        tail = (proc.stderr or proc.stdout or "")[-2000:]
        logger.error("知识库增量导入失败 rc=%s:\n%s", proc.returncode, tail)
        result = {"success": False, "status": "error", "message": tail}
        _write_status(result)
        return result
    except subprocess.TimeoutExpired:
        logger.error("知识库增量导入超时（>%ds）", timeout)
        result = {"success": False, "status": "timeout", "message": f"导入超时（>{timeout}s）"}
        _write_status(result)
        return result
    except Exception:
        logger.exception("知识库增量导入异常")
        result = {"success": False, "status": "exception", "message": "导入过程发生异常，请查看服务端日志"}
        _write_status(result)
        return result
    finally:
        _import_lock.release()


def _parse_import_stats(stdout: str) -> dict:
    """从 import_to_kb.py 的标准输出中解析 '导入统计: {...}' 行。"""
    import json
    import re
    try:
        for line in (stdout or "").splitlines():
            if "导入统计:" in line:
                m = re.search(r"\{.*\}", line)
                if m:
                    return json.loads(m.group(0))
    except Exception:
        pass
    return {}


# 近实时触发冷却 marker：控制「自动分析产生新内容 -> 触发 KB 导入」的最小间隔，
# 避免 90s 一轮的自动分析频繁拉起耗时数分钟的导入子进程。
KB_TRIGGER_MARKER_FILE = "/home/ceshi/testplatv1/kb_services/last_kb_trigger.marker"
DEFAULT_TRIGGER_COOLDOWN_MINUTES = int(
    os.getenv("KB_TRIGGER_COOLDOWN_MINUTES", "5")
)


def _trigger_cooldown_passed(cooldown_minutes: int) -> bool:
    """读取冷却 marker；超过冷却期或 marker 缺失则返回 True（允许触发）。"""
    try:
        if not os.path.exists(KB_TRIGGER_MARKER_FILE):
            return True
        with open(KB_TRIGGER_MARKER_FILE, "r", encoding="utf-8") as f:
            ts = datetime.datetime.fromisoformat(f.read().strip())
        return (datetime.datetime.now() - ts).total_seconds() >= cooldown_minutes * 60
    except Exception:
        return True


def _update_trigger_marker():
    """写入本次触发时间戳，控制冷却窗口。"""
    try:
        with open(KB_TRIGGER_MARKER_FILE, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().isoformat(timespec="seconds"))
    except Exception:
        logger.warning("写入 KB 触发冷却 marker 失败", exc_info=True)


def _background_import():
    """后台线程中执行导入，避免阻塞调用方（如自动分析调度线程）。"""
    try:
        run_kb_import()
    except Exception:
        logger.exception("后台 KB 增量导入异常")


def _background_precompute():
    """导入成功后后台刷新 AI 筛选通用模板分类缓存（scope=today）。

    使热榜首页 AI 筛选默认命中缓存秒回，覆盖当天增量热榜；
    best-effort，失败不影响导入主流程。调用本机 8000 的内部 /precompute 端点。
    """
    import json as _json
    import urllib.request
    import urllib.error

    url = os.getenv("AI_PRECOMPUTE_URL", "http://127.0.0.1:8000/api/ai-filter/precompute")
    try:
        headers = {"Content-Type": "application/json"}
        internal_token = os.getenv("AI_PRECOMPUTE_TOKEN")
        if internal_token:
            headers["X-Internal-Token"] = internal_token
        req = urllib.request.Request(
            url,
            data=_json.dumps({"scope": "today"}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=200) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        logger.info("AI 筛选预计算刷新: %s", (data or {}).get("message"))
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 筛选预计算刷新失败（已忽略）: %s", e)


def maybe_trigger_kb_import(cooldown_minutes: int = DEFAULT_TRIGGER_COOLDOWN_MINUTES) -> dict:
    """带冷却的 KB 增量导入触发（用于「自动分析产生新内容 -> 近实时入库」）。

    设计要点：
    - 不在调用方线程同步等待导入（KB 导入可能耗时数分钟，且自动分析每 90s 一轮），
      而是在 daemon 线程中异步执行 run_kb_import；
    - 冷却去抖：距上次触发未超过 cooldown_minutes 时直接跳过，避免 90s 周期内
      高频重复触发导入（run_kb_import 自带并发锁，重复触发也会安全返回 running）；
    - 冷却 marker 落盘，进程重启后仍有效。
    """
    if not KB_AUTO_IMPORT_ENABLED:
        logger.info("KB 自动导入已禁用(KB_AUTO_IMPORT_ENABLED=false)，跳过自动触发")
        return {"success": True, "status": "disabled", "message": "KB 自动导入已禁用，使用 POST /api/kb/import 手动导入"}
    if not _trigger_cooldown_passed(cooldown_minutes):
        logger.info("KB 触发冷却期内，跳过本次自动触发（冷却 %d 分钟）", cooldown_minutes)
        return {"success": True, "status": "cooldown", "message": "处于冷却期，跳过触发"}
    _update_trigger_marker()
    t = threading.Thread(target=_background_import, daemon=True)
    t.start()
    logger.info("已异步触发 KB 增量导入（冷却 %d 分钟）", cooldown_minutes)
    return {"success": True, "status": "triggered", "message": "已异步触发知识库增量导入"}


# ===================== MaxKB（独立知识库）增量同步 =====================
# 与 Qdrant 自有知识库(run_kb_import)解耦：MaxKB 是另一套知识库，
# 由 kb_services/import_to_maxkb.py 负责上传（两阶段 export+import，幂等去重+断点续传）。
# 此处仅做「子进程调用 + 并发锁 + 超时 + 状态落盘 + 防抖冷却触发」，不改其导入逻辑。
MAXKB_PYTHON = "/home/ceshi/testplatv1/kb_services/.venv/bin/python"
MAXKB_DIR = "/home/ceshi/testplatv1/kb_services"
MAXKB_IMPORT_SCRIPT = "/home/ceshi/testplatv1/kb_services/import_to_maxkb.py"
MAXKB_ENV_FILE = "/home/ceshi/testplatv1/kb_services/maxkb.env"
MAXKB_STATUS_FILE = "/home/ceshi/testplatv1/kb_services/last_maxkb_import.json"
MAXKB_TRIGGER_MARKER_FILE = "/home/ceshi/testplatv1/kb_services/last_maxkb_trigger.marker"
MAXKB_AUTO_IMPORT_ENABLED = os.getenv("MAXKB_AUTO_IMPORT_ENABLED", "true").lower() in (
    "1", "true", "yes", "on"
)
DEFAULT_MAXKB_COOLDOWN_MINUTES = int(os.getenv("MAXKB_TRIGGER_COOLDOWN_MINUTES", "10"))
MAXKB_IMPORT_TIMEOUT = int(os.getenv("MAXKB_IMPORT_TIMEOUT", "1800"))
MAXKB_SYNC_DAYS_WINDOW = int(os.getenv("MAXKB_SYNC_DAYS_WINDOW", "2"))

_maxkb_import_lock = threading.Lock()


def _load_maxkb_env() -> dict:
    """读取 maxkb.env（KEY=VALUE，忽略 # 注释与空行），合并进当前进程环境返回。

    保留 PATH 等系统变量，否则 .venv/python 可能找不到动态库。
    """
    env = os.environ.copy()
    try:
        with open(MAXKB_ENV_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except FileNotFoundError:
        logger.warning("maxkb.env 不存在: %s，MaxKB 同步将缺少凭证", MAXKB_ENV_FILE)
    except Exception:
        logger.warning("读取 maxkb.env 失败", exc_info=True)
    return env


def _parse_maxkb_stats(stdout: str) -> dict:
    """从 import_to_maxkb.py 输出解析最后一条 JSON 状态行（export/import 均 json.dumps 输出）。"""
    import re
    for line in reversed((stdout or "").splitlines()):
        m = re.search(r"\{.*\}", line)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {}


def _write_maxkb_status(status: dict):
    try:
        status = dict(status)
        status["timestamp"] = datetime.datetime.now().isoformat(timespec="seconds")
        with open(MAXKB_STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump(status, f, ensure_ascii=False, indent=2)
    except Exception:
        logger.warning("写入 MaxKB 同步状态文件失败", exc_info=True)


def run_maxkb_import(timeout: int = MAXKB_IMPORT_TIMEOUT) -> dict:
    """执行一次 MaxKB 增量同步：export 近 N 天文章 -> import 上传新文章。

    幂等：import_to_maxkb.py 靠 doc_id 去重 + progress.json 断点续传，重复运行安全。
    """
    if not _maxkb_import_lock.acquire(blocking=False):
        logger.info("MaxKB 同步正在进行，跳过本次请求")
        result = {"success": False, "status": "running", "message": "MaxKB 同步正在进行中，请稍后再试"}
        _write_maxkb_status(result)
        return result
    try:
        if not (os.path.exists(MAXKB_PYTHON) and os.path.exists(MAXKB_IMPORT_SCRIPT)):
            result = {
                "success": False, "status": "missing_env",
                "message": "MaxKB 导入环境缺失（kb_services venv 或 import_to_maxkb.py 未找到）",
            }
            _write_maxkb_status(result)
            return result

        env = _load_maxkb_env()
        ws = env.get("MAXKB_WORKSPACE_ID", "")
        kb = env.get("MAXKB_KB_ID", "")
        if not ws or not kb or ws.startswith("__FILL") or kb.startswith("__FILL"):
            result = {
                "success": False, "status": "missing_config",
                "message": "maxkb.env 未配置 MAXKB_WORKSPACE_ID / MAXKB_KB_ID，请填写后重试",
            }
            _write_maxkb_status(result)
            return result

        days = int(env.get("MAXKB_SYNC_DAYS_WINDOW", os.getenv("MAXKB_SYNC_DAYS_WINDOW", "2")))
        logger.info("开始 MaxKB 增量同步（export --days %d -> import）...", days)

        # 阶段1：export 抽取近 N 天原文
        ex = subprocess.run(
            [MAXKB_PYTHON, MAXKB_IMPORT_SCRIPT, "export", "--days", str(days)],
            cwd=MAXKB_DIR, capture_output=True, text=True, timeout=timeout, env=env,
        )
        if ex.returncode != 0:
            tail = (ex.stderr or ex.stdout or "")[-2000:]
            logger.error("MaxKB export 失败 rc=%s:\n%s", ex.returncode, tail)
            result = {"success": False, "status": "export_error", "message": tail}
            _write_maxkb_status(result)
            return result
        export_stats = _parse_maxkb_stats(ex.stdout)
        logger.info("MaxKB export 完成: %s", export_stats)

        # 阶段2：import 上传新文章（脚本内部按 doc_id 去重）
        im = subprocess.run(
            [MAXKB_PYTHON, MAXKB_IMPORT_SCRIPT, "import"],
            cwd=MAXKB_DIR, capture_output=True, text=True, timeout=timeout, env=env,
        )
        import_stats = _parse_maxkb_stats(im.stdout)
        if im.returncode == 0:
            logger.info("MaxKB 增量同步完成: %s", import_stats)
            result = {
                "success": True, "status": "done", "message": "MaxKB 增量同步完成",
                "export": export_stats, "import": import_stats,
            }
            _write_maxkb_status(result)
            return result
        tail = (im.stderr or im.stdout or "")[-2000:]
        logger.error("MaxKB import 失败 rc=%s:\n%s", im.returncode, tail)
        result = {"success": False, "status": "import_error", "message": tail, "export": export_stats}
        _write_maxkb_status(result)
        return result
    except subprocess.TimeoutExpired:
        logger.error("MaxKB 同步超时（>%ds）", timeout)
        result = {"success": False, "status": "timeout", "message": f"MaxKB 同步超时（>{timeout}s）"}
        _write_maxkb_status(result)
        return result
    except Exception:
        logger.exception("MaxKB 同步异常")
        result = {"success": False, "status": "exception", "message": "MaxKB 同步过程发生异常，请查看服务端日志"}
        _write_maxkb_status(result)
        return result
    finally:
        _maxkb_import_lock.release()


def _maxkb_trigger_cooldown_passed(cooldown_minutes: int) -> bool:
    try:
        if not os.path.exists(MAXKB_TRIGGER_MARKER_FILE):
            return True
        with open(MAXKB_TRIGGER_MARKER_FILE, "r", encoding="utf-8") as f:
            ts = datetime.datetime.fromisoformat(f.read().strip())
        return (datetime.datetime.now() - ts).total_seconds() >= cooldown_minutes * 60
    except Exception:
        return True


def _update_maxkb_trigger_marker():
    try:
        with open(MAXKB_TRIGGER_MARKER_FILE, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().isoformat(timespec="seconds"))
    except Exception:
        logger.warning("写入 MaxKB 触发冷却 marker 失败", exc_info=True)


def _maxkb_background_import():
    try:
        run_maxkb_import()
    except Exception:
        logger.exception("后台 MaxKB 同步异常")


def maybe_trigger_maxkb_import(cooldown_minutes: int = DEFAULT_MAXKB_COOLDOWN_MINUTES) -> dict:
    """带冷却的 MaxKB 增量同步触发（用于「自动分析产生新内容 -> 近实时入库」）。

    设计同 maybe_trigger_kb_import：不在调用方线程同步等待（导入可能耗时数分钟），
    而是 daemon 线程异步执行 run_maxkb_import；冷却去抖避免高频重复触发打满 MaxKB。
    """
    if not MAXKB_AUTO_IMPORT_ENABLED:
        return {"success": True, "status": "disabled", "message": "MaxKB 自动同步已禁用(MAXKB_AUTO_IMPORT_ENABLED=false)"}
    if not _maxkb_trigger_cooldown_passed(cooldown_minutes):
        logger.info("MaxKB 触发冷却期内，跳过本次自动触发（冷却 %d 分钟）", cooldown_minutes)
        return {"success": True, "status": "cooldown", "message": "处于冷却期，跳过触发"}
    _update_maxkb_trigger_marker()
    t = threading.Thread(target=_maxkb_background_import, daemon=True)
    t.start()
    logger.info("已异步触发 MaxKB 增量同步（冷却 %d 分钟）", cooldown_minutes)
    return {"success": True, "status": "triggered", "message": "已异步触发 MaxKB 增量同步"}


# ===================== 异步封装（供 async 路由/任务使用，避免阻塞事件循环） =====================
async def arun_kb_import(timeout: int = 1800) -> dict:
    """在线程池中执行 run_kb_import，避免在 async 调用方阻塞事件循环。"""
    return await asyncio.to_thread(run_kb_import, timeout)


async def arun_maxkb_import(timeout: int = MAXKB_IMPORT_TIMEOUT) -> dict:
    """在线程池中执行 run_maxkb_import，避免在 async 调用方阻塞事件循环。"""
    return await asyncio.to_thread(run_maxkb_import, timeout)
