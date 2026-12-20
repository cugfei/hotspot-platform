#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH/SCP 辅助脚本 —— 基于 paramiko 实现 SSH 操作
认证方式（不再接受硬编码密码）:
  - SSH 密钥 / ssh-agent（默认，或通过 --key / DEPLOY_SSH_KEY 指定私钥）
  - 密码：通过 --password 或环境变量 DEPLOY_SSH_PASSWORD 提供
用法:
  python deploy_ssh_helper.py upload <local_file> <remote_path> --host <ip> --user <user> [--password <pwd> | --key <keyfile>] [--port 22]
  python deploy_ssh_helper.py exec <command>              --host <ip> --user <user> [--password <pwd> | --key <keyfile>] [--port 22]
  python deploy_ssh_helper.py test                       --host <ip> --user <user> [--password <pwd> | --key <keyfile>] [--port 22]
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

try:
    import paramiko
except ImportError:
    print("[ERROR] paramiko 未安装。请执行: pip install paramiko 或 uv pip install paramiko")
    sys.exit(10)


# ──────────────────────────────────────────────
# 工具函数
# ──────────────────────────────────────────────

def _create_ssh_client(
    host: str,
    user: str,
    password: str = None,
    port: int = 22,
    timeout: int = 30,
    key_filename: str = None,
) -> paramiko.SSHClient:
    """创建并连接 SSH 客户端（支持密码或 SSH 密钥认证，不硬编码凭据）"""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    connect_kwargs = dict(
        hostname=host,
        port=port,
        username=user,
        timeout=timeout,
    )
    if password:
        connect_kwargs.update(password=password, look_for_keys=False, allow_agent=False)
    elif key_filename:
        connect_kwargs.update(key_filename=key_filename, look_for_keys=False, allow_agent=False)
    else:
        # 未提供密码时使用 SSH 密钥 / ssh-agent 认证
        connect_kwargs.update(look_for_keys=True, allow_agent=True)
    try:
        client.connect(**connect_kwargs)
        print(f"[SSH] Connected {user}@{host}:{port}")
    except paramiko.AuthenticationException:
        print(f"[ERROR] SSH 认证失败 — 请检查 SSH 密钥或 DEPLOY_SSH_PASSWORD 环境变量 ({user}@{host})")
        sys.exit(11)
    except Exception as e:
        print(f"[ERROR] SSH 连接失败: {e}")
        sys.exit(12)
    return client


def _progress_callback(transferred: int, total: int) -> None:
    """SCP 上传进度回调"""
    if total == 0:
        return
    pct = transferred / total * 100
    bar_len = 40
    filled = int(bar_len * transferred // total)
    bar = "█" * filled + "░" * (bar_len - filled)
    print(f"\r[SCP] [{bar}] {pct:.1f}% ({_fmt_size(transferred)}/{_fmt_size(total)})", end="", flush=True)
    if transferred >= total:
        print()


def _fmt_size(size_bytes: int) -> str:
    """格式化文件大小"""
    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


# ──────────────────────────────────────────────
# 操作函数
# ──────────────────────────────────────────────

def cmd_upload(args: argparse.Namespace) -> int:
    """上传文件到远程服务器"""
    local_file = Path(args.local_file)
    if not local_file.exists():
        print(f"[ERROR] 本地文件不存在: {local_file}")
        return 1

    file_size = local_file.stat().st_size
    print(f"[UPLOAD] 本地文件: {local_file}")
    print(f"[UPLOAD] 文件大小: {_fmt_size(file_size)}")
    print(f"[UPLOAD] 目标路径: {args.remote_path}")
    print()

    client = _create_ssh_client(args.host, args.user, args.password, args.port, key_filename=args.key)

    try:
        sftp = client.open_sftp()
        remote_file = os.path.basename(local_file)
        remote_full = f"{args.remote_path.rstrip('/')}/{remote_file}"

        print(f"[SCP] 正在上传 {remote_file} → {args.host}:{remote_full}")
        t0 = time.time()
        sftp.put(str(local_file), remote_full, callback=_progress_callback)
        elapsed = time.time() - t0

        speed = file_size / elapsed if elapsed > 0 else 0
        print(f"[SCP] [OK] 上传完成! 耗时 {elapsed:.0f}s, 平均速度 {_fmt_size(int(speed))}/s")
    except Exception as e:
        print(f"[ERROR] 上传失败: {e}")
        return 2
    finally:
        sftp.close()
        client.close()

    return 0


def cmd_exec(args: argparse.Namespace) -> int:
    """在远程服务器上执行命令（实时输出）"""
    print(f"[EXEC] 远程命令: {args.command}")
    print()

    client = _create_ssh_client(args.host, args.user, args.password, args.port, key_filename=args.key)

    try:
        stdin, stdout, stderr = client.exec_command(args.command, get_pty=True)

        # 实时读取输出
        while True:
            line = stdout.readline()
            if not line:
                break
            print(f"  {line.rstrip()}")

        exit_code = stdout.channel.recv_exit_status()
        if exit_code != 0:
            stderr_text = stderr.read().decode("utf-8", errors="replace")
            if stderr_text.strip():
                print(f"[STDERR]\n{stderr_text}")
            print(f"[EXEC] 命令退出码: {exit_code}")
            return exit_code
        else:
            print(f"[EXEC] [OK] 命令执行成功")
    except Exception as e:
        print(f"[ERROR] 远程命令执行失败: {e}")
        return 3
    finally:
        client.close()

    return 0


def cmd_test(args: argparse.Namespace) -> int:
    """测试 SSH 连接"""
    print("[TEST] 测试 SSH 连接...")
    try:
        client = _create_ssh_client(args.host, args.user, args.password, args.port, key_filename=args.key)

        # 获取系统信息
        stdin, stdout, stderr = client.exec_command("uname -a && echo '---' && cat /etc/os-release | head -3 && echo '---' && df -h / | tail -1 && echo '---' && free -h | head -2")
        output = stdout.read().decode("utf-8", errors="replace")
        print(f"[TEST] [OK] 连接成功!\n")
        print(output)

        client.close()
    except SystemExit:
        raise
    except Exception as e:
        print(f"[ERROR] 测试失败: {e}")
        return 4

    return 0


# ──────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(description="SSH/SCP 辅助工具 (paramiko)")
    parser.add_argument("--host", default="192.168.12.71", help="目标主机 IP (默认: 192.168.12.71)")
    parser.add_argument("--port", type=int, default=22, help="SSH 端口 (默认: 22)")
    parser.add_argument("--user", default="ceshi", help="SSH 用户名 (默认: ceshi)")
    parser.add_argument("--password", default=None, help="SSH 密码（建议使用环境变量 DEPLOY_SSH_PASSWORD）")
    parser.add_argument("--key", default=None, help="SSH 私钥文件路径（建议使用环境变量 DEPLOY_SSH_KEY）")

    subparsers = parser.add_subparsers(dest="action", help="操作类型")

    # upload 子命令
    up = subparsers.add_parser("upload", help="上传文件")
    up.add_argument("local_file", help="本地文件路径")
    up.add_argument("remote_path", help="远程目标路径 (目录)")

    # exec 子命令
    ex = subparsers.add_parser("exec", help="执行远程命令")
    ex.add_argument("command", help="要执行的命令")

    # test 子命令
    subparsers.add_parser("test", help="测试 SSH 连接")

    args = parser.parse_args()

    # 凭据仅来自显式参数或环境变量 / SSH 密钥，绝不回退硬编码密码
    args.password = args.password or os.environ.get("DEPLOY_SSH_PASSWORD") or None
    args.key = args.key or os.environ.get("DEPLOY_SSH_KEY") or None

    if args.action == "upload":
        return cmd_upload(args)
    elif args.action == "exec":
        return cmd_exec(args)
    elif args.action == "test":
        return cmd_test(args)
    else:
        parser.print_help()
        return 0


if __name__ == "__main__":
    sys.exit(main())
