#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
we-rss 微信频率控制(freq control) 自动恢复检查脚本

背景:
    微信对 appmsgpublish(文章列表) 接口存在频率封控(ret=200013)。
    一旦触发，持续请求会导致封控不断续期，因此定时采集任务已被停用。

本脚本行为:
    1. 探测微信登录态(wx.lic)是否仍然有效
    2. 试抓一个公众号，判断 freq control 是否解除
    3. 若已解除 -> 自动将定时采集任务置为启用(status=1) 并重载调度器
    4. 若仍被封 -> 保持停用，不做任何请求放大，等待下次检查

设计原则:
    - 每次运行只发起 1 次试探请求，避免自身成为续期来源
    - 恢复成功后自动退出后续检查(任务已启用，幂等)
"""

import os
import sys
import json
from datetime import datetime

WERSS_DIR = "/home/ceshi/testplatv1/we-mp-rss"
TASK_ID = "64bd2e32-dad1-4036-9c8c-47dc40f766f1"
# 用作探针的公众号(人民日报)
PROBE_FAKER_ID = "MjM5MjAxNDM4MA=="
PROBE_MP_ID = "MP_WXS_2392014380"
PROBE_MP_NAME = "人民日报"

os.chdir(WERSS_DIR)
sys.path.insert(0, WERSS_DIR)


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def get_task_status():
    import sqlite3
    db = sqlite3.connect("data/db.db")
    try:
        row = db.execute(
            "select status, cron_exp from message_tasks where id=?", (TASK_ID,)
        ).fetchone()
        return row
    finally:
        db.close()


def enable_task():
    import sqlite3
    db = sqlite3.connect("data/db.db")
    try:
        db.execute("update message_tasks set status=1 where id=?", (TASK_ID,))
        db.commit()
    finally:
        db.close()


def check_login():
    """返回 (是否有效, 说明)"""
    from driver import token
    tk = token.get("token")
    if not tk:
        return False, "wx.lic 中无 token，需要重新扫码登录"
    expiry = token.get("expiry")
    return True, f"token={tk} expiry={expiry}"


def probe():
    """
    试抓一次。返回 (状态, 详情)
    状态: "ok" 已恢复 / "freq" 仍被频控 / "auth" 登录态失效 / "error" 其他错误
    """
    from core.wx import WxGather
    from jobs.article import UpdateArticle

    wx = WxGather().Model()
    try:
        wx.get_Articles(
            PROBE_FAKER_ID,
            Mps_id=PROBE_MP_ID,
            Mps_title=PROBE_MP_NAME,
            CallBack=UpdateArticle,
            start_page=0,
            MaxPage=1,
        )
    except Exception as e:
        msg = str(e)
        if "frequencey control" in msg or "freq control" in msg:
            return "freq", msg
        if "Invalid Session" in msg or "invalid csrf token" in msg or "200040" in msg:
            return "auth", msg
        return "error", msg

    count = len(getattr(wx, "articles", []) or [])
    if count > 0:
        return "ok", f"成功抓取 {count} 条"
    return "error", "未抛异常但抓到 0 条"


def reload_scheduler():
    """
    让调度生效。

    说明: HTTP 接口 PUT /api/v1/wx/message_tasks/job/fresh 需要鉴权，
    这里改为直接重启 we-rss 服务，服务启动时会按 status==1 重新装载任务，
    效果等价且无需凭据。
    """
    import subprocess
    try:
        p = subprocess.run(
            ["bash", "restart_all.sh", "wemp"],
            cwd="/home/ceshi/testplatv1",
            capture_output=True, text=True, timeout=120,
        )
        if p.returncode == 0:
            return "服务已重启，任务生效"
        return f"重启返回码 {p.returncode}: {p.stderr.strip()[:200]}"
    except Exception as e:
        return f"重启失败({e})，请手动执行: bash restart_all.sh wemp"


def main():
    log("=== we-rss 频控恢复检查开始 ===")

    row = get_task_status()
    if row is None:
        log("未找到定时采集任务，退出")
        return 1
    status, cron = row
    log(f"当前任务状态: status={status} cron={cron}")

    if status == 1:
        log("任务已处于启用状态，无需处理。退出。")
        return 0

    ok, info = check_login()
    log(f"登录态: {info}")
    if not ok:
        log("结论: 登录态失效，需人工扫码。保持任务停用。")
        return 2

    log(f"发起单次试探请求({PROBE_MP_NAME})...")
    state, detail = probe()

    if state == "ok":
        log(f"频控已解除: {detail}")
        enable_task()
        log("已将定时采集任务置为启用(status=1)")
        log(f"重载调度器: {reload_scheduler()}")
        log("结论: 自动恢复完成。")
        return 0

    if state == "freq":
        log("结论: 微信频率控制仍未解除，保持停用，等待下次检查。")
        return 3

    if state == "auth":
        log(f"结论: 登录态已失效({detail})，需人工扫码。保持停用。")
        return 2

    log(f"结论: 试探出现异常({detail})，保持停用。")
    return 4


if __name__ == "__main__":
    sys.exit(main())
