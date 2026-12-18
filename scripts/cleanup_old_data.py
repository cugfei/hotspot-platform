# coding=utf-8
"""
清理超过7天的数据，并重新爬取近三天的热榜文章。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytz

REPO_ROOT = Path(__file__).resolve().parent.parent


def parse_date_from_name(name: str) -> datetime | None:
    """从文件名或目录名解析日期 (ISO 格式: YYYY-MM-DD)"""
    name = name.replace('.db', '')
    try:
        date_match = re.match(r'(\d{4})-(\d{2})-(\d{2})', name)
        if date_match:
            return datetime(
                int(date_match.group(1)),
                int(date_match.group(2)),
                int(date_match.group(3)),
                tzinfo=pytz.timezone("Asia/Shanghai")
            )
    except Exception:
        pass
    return None


def cleanup_output_dirs(retention_days: int):
    """清理 output 目录中的过期数据"""
    output_dir = REPO_ROOT / "trendRadar" / "output"
    if not output_dir.exists():
        print(f"[清理] 输出目录不存在: {output_dir}")
        return 0

    cutoff_date = datetime.now(pytz.timezone("Asia/Shanghai")) - timedelta(days=retention_days)
    print(f"[清理] 清理截止日期: {cutoff_date.strftime('%Y-%m-%d')}")

    deleted_count = 0

    # 清理 news/ 目录中的 .db 文件
    news_dir = output_dir / "news"
    if news_dir.exists():
        for db_file in news_dir.glob("*.db"):
            file_date = parse_date_from_name(db_file.name)
            if file_date and file_date < cutoff_date:
                db_file.unlink()
                deleted_count += 1
                print(f"[清理] 删除新闻数据库: {db_file.name}")

    # 清理 rss/ 目录中的 .db 文件
    rss_dir = output_dir / "rss"
    if rss_dir.exists():
        for db_file in rss_dir.glob("*.db"):
            file_date = parse_date_from_name(db_file.name)
            if file_date and file_date < cutoff_date:
                db_file.unlink()
                deleted_count += 1
                print(f"[清理] 删除RSS数据库: {db_file.name}")

    # 清理 html/ 目录中的日期文件夹
    html_dir = output_dir / "html"
    if html_dir.exists():
        for date_folder in html_dir.iterdir():
            if not date_folder.is_dir() or date_folder.name.startswith('.'):
                continue
            folder_date = parse_date_from_name(date_folder.name)
            if folder_date and folder_date < cutoff_date:
                shutil.rmtree(date_folder)
                deleted_count += 1
                print(f"[清理] 删除HTML报告目录: {date_folder.name}")

    # 清理 txt/ 目录中的日期文件夹
    txt_dir = output_dir / "txt"
    if txt_dir.exists():
        for date_folder in txt_dir.iterdir():
            if not date_folder.is_dir() or date_folder.name.startswith('.'):
                continue
            folder_date = parse_date_from_name(date_folder.name)
            if folder_date and folder_date < cutoff_date:
                shutil.rmtree(date_folder)
                deleted_count += 1
                print(f"[清理] 删除TXT快照目录: {date_folder.name}")

    print(f"[清理] 共清理 {deleted_count} 个过期文件/目录")
    return deleted_count


def cleanup_database_tables(retention_days: int):
    """清理数据库中的过期记录"""
    import sqlite3
    output_dir = REPO_ROOT / "trendRadar" / "output"
    
    cutoff_date = datetime.now(pytz.timezone("Asia/Shanghai")) - timedelta(days=retention_days)
    cutoff_str = cutoff_date.strftime('%Y-%m-%d')
    
    deleted_total = 0

    # 清理 hotspot_platform.db
    hotspot_db = output_dir / "hotspot_platform.db"
    if hotspot_db.exists():
        try:
            conn = sqlite3.connect(str(hotspot_db))
            cursor = conn.cursor()
            
            # 获取所有表
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = [row[0] for row in cursor.fetchall()]
            
            for table in tables:
                # 检查是否有日期相关字段
                cursor.execute(f"PRAGMA table_info({table})")
                columns = [col[1] for col in cursor.fetchall()]
                
                date_cols = [c for c in columns if any(keyword in c.lower() for keyword in ['date', 'time', 'created', 'updated'])]
                if date_cols:
                    date_col = date_cols[0]
                    try:
                        cursor.execute(f"DELETE FROM {table} WHERE {date_col} < ?", (cutoff_str,))
                        deleted = cursor.rowcount
                        if deleted > 0:
                            deleted_total += deleted
                            print(f"[清理] hotspot_platform.db.{table}: 删除 {deleted} 条记录")
                    except Exception as e:
                        pass
            
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[清理] 清理 hotspot_platform.db 失败: {e}")

    # 清理 article_analysis.db
    analysis_db = output_dir / "article_analysis.db"
    if analysis_db.exists():
        try:
            conn = sqlite3.connect(str(analysis_db))
            cursor = conn.cursor()
            
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = [row[0] for row in cursor.fetchall()]
            
            for table in tables:
                cursor.execute(f"PRAGMA table_info({table})")
                columns = [col[1] for col in cursor.fetchall()]
                
                date_cols = [c for c in columns if any(keyword in c.lower() for keyword in ['date', 'time', 'created', 'updated', 'analyzed_at'])]
                if date_cols:
                    date_col = date_cols[0]
                    try:
                        cursor.execute(f"DELETE FROM {table} WHERE {date_col} < ?", (cutoff_str,))
                        deleted = cursor.rowcount
                        if deleted > 0:
                            deleted_total += deleted
                            print(f"[清理] article_analysis.db.{table}: 删除 {deleted} 条记录")
                    except Exception as e:
                        pass
            
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[清理] 清理 article_analysis.db 失败: {e}")

    print(f"[清理] 数据库共删除 {deleted_total} 条过期记录")
    return deleted_total


def run_backfill(days: int):
    """重新爬取最近N天的热榜文章"""
    import subprocess
    
    print(f"\n[回填] 开始重新爬取最近 {days} 天的热榜文章...")
    
    # 执行完整的热榜同步（包含AI分析、推送、报告生成）
    cmd = [
        sys.executable,
        "-m", "hot_content_bridge.cli",
        "run-pipeline"
    ]
    
    print(f"[回填] 执行命令: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True)
    
    if result.returncode == 0:
        print(f"[回填] 成功完成")
        if result.stdout:
            print(result.stdout[-2000:] if len(result.stdout) > 2000 else result.stdout)
    else:
        print(f"[回填] 失败 (返回码: {result.returncode})")
        if result.stdout:
            print(f"[回填] 标准输出: {result.stdout[-1000:] if len(result.stdout) > 1000 else result.stdout}")
        if result.stderr:
            print(f"[回填] 错误输出: {result.stderr[-1000:] if len(result.stderr) > 1000 else result.stderr}")
    
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description="清理过期数据并重新爬取")
    parser.add_argument("--retention", type=int, default=7, help="保留天数")
    parser.add_argument("--backfill-days", type=int, default=3, help="重新爬取天数")
    parser.add_argument("--skip-backfill", action="store_true", help="跳过重新爬取")
    args = parser.parse_args()

    print("=" * 60)
    print("数据清理与重新爬取脚本")
    print("=" * 60)
    print(f"保留天数: {args.retention} 天")
    print(f"重新爬取: {args.backfill_days} 天{' (跳过)' if args.skip_backfill else ''}")
    print("=" * 60)

    # 停止现有进程
    print("\n[步骤1] 停止现有服务进程...")
    try:
        import subprocess
        subprocess.run(["pkill", "-f", "start_platform.py"], capture_output=True)
        subprocess.run(["pkill", "-f", "hot_content_bridge"], capture_output=True)
        print("[步骤1] 进程已停止")
    except Exception as e:
        print(f"[步骤1] 停止进程时发生错误: {e}")

    # 清理文件系统数据
    print("\n[步骤2] 清理文件系统过期数据...")
    cleanup_output_dirs(args.retention)

    # 清理数据库表数据
    print("\n[步骤3] 清理数据库过期记录...")
    cleanup_database_tables(args.retention)

    # 重新爬取
    if not args.skip_backfill:
        print("\n[步骤4] 重新爬取最近数据...")
        run_backfill(args.backfill_days)

    print("\n" + "=" * 60)
    print("清理完成")
    print("=" * 60)


if __name__ == "__main__":
    main()
