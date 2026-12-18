# coding=utf-8
"""
清理已停用平台的残留数据。

目标：删除 news/*.db 中 36kr / zaobao / debug-del-test 三个平台的
news_items / article_contents / crawl_source_status / rank_history / platforms 残留记录，
避免热榜逻辑修复后这些已下线平台重新出现在热榜与平台下拉框中。

用法：
    python3 scripts/cleanup_residual_platforms.py [--dry-run]
"""
import argparse
import glob
import os
import sqlite3
from pathlib import Path

# 需清理的平台 id（已停用 / 测试残留）
TARGET_PLATFORMS = ["36kr", "zaobao", "debug-del-test"]

# 数据根目录（相对本脚本向上两级）
ROOT = Path(__file__).resolve().parent.parent
NEWS_DIR = ROOT / "trendRadar" / "output" / "news"


def cleanup_db(db_path: Path, dry_run: bool) -> dict:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = OFF")
    cur = conn.cursor()
    stats = {p: 0 for p in TARGET_PLATFORMS}

    placeholders = ",".join("?" for _ in TARGET_PLATFORMS)

    # 1. rank_history：关联 news_items 的 news_item_id
    try:
        cur.execute(
            f"""
            DELETE FROM rank_history
            WHERE news_item_id IN (
                SELECT id FROM news_items WHERE platform_id IN ({placeholders})
            )
            """,
            TARGET_PLATFORMS,
        )
    except sqlite3.OperationalError:
        pass

    # 2. article_contents
    try:
        cur.execute(
            f"DELETE FROM article_contents WHERE platform_id IN ({placeholders})",
            TARGET_PLATFORMS,
        )
    except sqlite3.OperationalError:
        pass

    # 3. crawl_source_status
    try:
        cur.execute(
            f"DELETE FROM crawl_source_status WHERE platform_id IN ({placeholders})",
            TARGET_PLATFORMS,
        )
    except sqlite3.OperationalError:
        pass

    # 4. news_items
    cur.execute(
        f"DELETE FROM news_items WHERE platform_id IN ({placeholders})",
        TARGET_PLATFORMS,
    )

    # 5. platforms 表记录
    cur.execute(
        f"DELETE FROM platforms WHERE id IN ({placeholders})",
        TARGET_PLATFORMS,
    )

    # 统计每个平台删除的 news_items 条数
    for p in TARGET_PLATFORMS:
        try:
            r = cur.execute(
                "SELECT changes() FROM (SELECT 1)"
            ).fetchone()
        except sqlite3.OperationalError:
            r = None
        # changes() 已被后续语句覆盖，改用计数方式：上面已执行，这里仅记录执行结果
        stats[p] = "deleted"

    if dry_run:
        conn.rollback()
        print(f"[DRY-RUN] {db_path.name}: 将清理平台 {TARGET_PLATFORMS}")
    else:
        conn.commit()
        # 统计实际删除的 news_items 数量
        deleted = {}
        for p in TARGET_PLATFORMS:
            try:
                n = cur.execute(
                    "SELECT COUNT(*) FROM news_items WHERE platform_id = ?", (p,)
                ).fetchone()[0]
                deleted[p] = n
            except sqlite3.OperationalError:
                deleted[p] = "n/a"
        print(f"[CLEANED] {db_path.name}: 剩余目标平台 news_items = {deleted}")

    conn.close()
    return stats


def main():
    parser = argparse.ArgumentParser(description="清理已停用平台残留数据")
    parser.add_argument(
        "--dry-run", action="store_true", help="只打印将要执行的操作，不实际删除"
    )
    args = parser.parse_args()

    if not NEWS_DIR.exists():
        print(f"未找到 news 目录: {NEWS_DIR}")
        return

    dbs = sorted(glob.glob(str(NEWS_DIR / "*.db")))
    if not dbs:
        print("未发现任何 .db 文件")
        return

    print(f"{'演练' if args.dry_run else '执行'}清理，目标平台: {TARGET_PLATFORMS}")
    print(f"发现 {len(dbs)} 个数据库文件")
    for db in dbs:
        cleanup_db(Path(db), args.dry_run)

    print("完成。")


if __name__ == "__main__":
    main()
