# coding=utf-8
"""Background scheduler: periodic hot list + article crawl."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time
from datetime import datetime

from hot_content_bridge.config import BridgeConfig, PipelineDaemonSettings
from hot_content_bridge.pipeline_runner import run_pipeline_once
from hot_content_bridge.run_lock import run_lock

logger = logging.getLogger(__name__)

# ===== 知识库自动增量入库配置 =====
# 每次热榜/抓取产出后，把新增数据增量灌入 Qdrant 知识库，避免“只有旧资料”。
# 以子进程方式调用 kb_services/import_to_kb.py（使用 kb_services 自身 venv），
# 解耦与主 app venv 的依赖；用 marker 文件防止上一轮入库未结束时重复触发。
KB_VENV_PYTHON = "/home/ceshi/testplatv1/kb_services/.venv/bin/python3"
KB_IMPORT_SCRIPT = "/home/ceshi/testplatv1/kb_services/import_to_kb.py"
KB_IMPORT_LOG = "/home/ceshi/testplatv1/kb_services/import_to_kb.log"
KB_IMPORT_RUNNING_MARKER = "/home/ceshi/testplatv1/kb_services/.kb_import.running"
# marker 存在超过该时长视为僵死残留（子进程被强杀时不会执行清理），自动清除
KB_IMPORT_MARKER_MAX_AGE_S = 2 * 3600


class PipelineDaemon:
    """Run ``run_pipeline_once`` on startup and on a fixed interval."""

    def __init__(self, cfg: BridgeConfig, settings: PipelineDaemonSettings):
        self.cfg = cfg
        self.settings = settings
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run_once(self) -> None:
        # 外层持锁覆盖「pipeline + KB 入库触发」，保证与 RSS 同步互斥。
        # run_pipeline_once 内部会再次请求同一把锁，run_lock 支持同线程重入，
        # 不会自死锁。
        pd = self.cfg.pipeline_daemon
        with run_lock(pd.run_lock_path, enabled=pd.run_lock_enabled) as acquired:
            if not acquired:
                logger.info("已有爬取任务在运行（锁被占用），跳过本轮 pipeline + KB 入库")
                return

            logger.info(
                "Pipeline cycle start (%s)",
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            result = run_pipeline_once(
                self.cfg,
                skip_hotlist=False,
                full_trendradar_sync=self.settings.full_trendradar_sync,
                crawl_after_hotlist=self.settings.crawl_after_hotlist,
                crawl_limit=self.settings.crawl_limit_per_run,
            )
            if result.hotlist_error:
                logger.error("Hot list: FAILED — %s", result.hotlist_error)
            elif result.hotlist_ran:
                logger.info("Hot list: OK")
            if result.crawl_error:
                logger.error("Article crawl: FAILED — %s", result.crawl_error)
            else:
                logger.info(
                    "Article crawl: crawled=%d skipped=%d",
                    result.crawl_urls,
                    result.crawl_skipped,
                )
            # 抓取产出后增量同步知识库（异常隔离，失败不影响主流程）
            self._maybe_sync_kb()
            logger.info("Pipeline cycle end")

    def _maybe_sync_kb(self) -> None:
        """每轮抓取后把新增数据增量灌入知识库。

        通过子进程调用 kb_services/import_to_kb.py（自身 venv），
        并用 marker 文件防止上一轮入库未结束时重复触发。失败仅记录日志。
        """
        if not (os.path.exists(KB_VENV_PYTHON) and os.path.exists(KB_IMPORT_SCRIPT)):
            logger.warning("KB 入库环境缺失（venv/python 或脚本不存在），跳过本轮同步")
            return
        # 上一轮入库仍在进行则跳过，避免并发写入 Qdrant
        if os.path.exists(KB_IMPORT_RUNNING_MARKER):
            # 僵死残留兜底：子进程被强杀时不会执行 marker 清理，会导致永久跳过
            try:
                age = time.time() - os.path.getmtime(KB_IMPORT_RUNNING_MARKER)
            except OSError:
                age = 0
            if age > KB_IMPORT_MARKER_MAX_AGE_S:
                logger.warning(
                    "KB 入库 marker 已存在 %.0f 分钟，判定为僵死残留，自动清除",
                    age / 60,
                )
                try:
                    os.remove(KB_IMPORT_RUNNING_MARKER)
                except OSError:
                    pass
            else:
                logger.info("KB 入库上一轮仍在进行，跳过本轮同步")
                return
        try:
            open(KB_IMPORT_RUNNING_MARKER, "w").close()
            logger.info("触发知识库增量入库 (import_to_kb) ...")
            with open(KB_IMPORT_LOG, "a") as logf:
                # nice -n 19：向量化是 CPU 大户，降到最低优先级，不与主流程争抢 CPU
                # 子进程结束后（无论成功失败）清理 marker，保证下一轮可再次触发
                cmd = (
                    f"nice -n 19 {KB_VENV_PYTHON} {KB_IMPORT_SCRIPT}"
                    f" ; rm -f {KB_IMPORT_RUNNING_MARKER}"
                )
                subprocess.Popen(
                    ["bash", "-c", cmd],
                    stdout=logf,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            logger.info("知识库增量入库已启动（后台子进程）")
        except Exception as e:  # noqa: BLE001
            logger.error("触发知识库入库失败: %s", e)
            try:
                os.remove(KB_IMPORT_RUNNING_MARKER)
            except OSError:
                pass

    def run_forever(self) -> None:
        """Block until :meth:`stop` or process signal."""
        interval = max(60, self.settings.hotlist_interval_seconds)

        if self.settings.initial_delay_seconds > 0:
            logger.info(
                "Waiting %ds before first cycle…",
                self.settings.initial_delay_seconds,
            )
            if self._stop.wait(self.settings.initial_delay_seconds):
                return

        if self.settings.run_on_startup:
            self.run_once()

        while not self._stop.is_set():
            if self._stop.wait(interval):
                break
            self.run_once()

        logger.info("Pipeline daemon stopped")


def install_signal_handlers(daemon: PipelineDaemon) -> None:
    def _handler(signum, frame):  # noqa: ARG001
        logger.info("Received signal %s, shutting down…", signum)
        daemon.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            pass
