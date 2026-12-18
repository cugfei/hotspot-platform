#!/usr/bin/env python3
"""一次性脚本：将 feeds 表中存为微信远程 URL 的公众号头像下载到本地 /files/avatars/，
并更新 mp_cover 为本地可访问路径，解决前端裂图问题。

用法：
    cd /home/ceshi/testplatv1/we-mp-rss
    python3 scripts/fix_avatars.py
"""
import os
import sys
import sqlite3
import uuid
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.config import cfg  # noqa: E402

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "db.db")
AVATAR_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "files", "avatars")
os.makedirs(AVATAR_DIR, exist_ok=True)

REMOTE_HOSTS = ("mmbiz.qpic.cn", "qlogo.cn", "wx.qlogo.cn")


def download(url):
    import requests
    try:
        r = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://mp.weixin.qq.com/"},
        )
        r.raise_for_status()
        if not r.headers.get("content-type", "").startswith("image/"):
            return None
        ext = os.path.splitext(urlparse(url).path)[1] or ".png"
        name = f"{uuid.uuid4().hex}{ext}"
        path = os.path.join(AVATAR_DIR, name)
        with open(path, "wb") as f:
            f.write(r.content)
        return "/files/avatars/" + name
    except Exception as e:
        print(f"  下载失败 {url[:60]}... -> {e}")
        return None


def main():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    rows = cur.execute(
        "select id, mp_cover from feeds where mp_cover is not null and mp_cover != ''"
    ).fetchall()
    total = 0
    ok = 0
    skip = 0
    for fid, cover in rows:
        total += 1
        if cover.startswith("/"):
            skip += 1
            continue
        if "mmbiz.qpic.cn" not in cover and "qlogo.cn" not in cover:
            skip += 1
            continue
        local = download(cover)
        if local:
            cur.execute("update feeds set mp_cover = ? where id = ?", (local, fid))
            ok += 1
            print(f"  ok  {fid} -> {local}")
        else:
            # 下载失败则降级为默认头像，避免继续裂图
            cur.execute(
                "update feeds set mp_cover = ? where id = ?",
                ("/static/default-avatar.png", fid),
            )
            print(f"  default {fid}")
    conn.commit()
    conn.close()
    print(f"\n完成：共 {total} 条，本地化 {ok} 条，跳过 {skip} 条")


if __name__ == "__main__":
    main()
