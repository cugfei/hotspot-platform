# -*- coding: utf-8 -*-
"""修复存量 MP_WXS_* 文章 url/id 中被微信读书误编码的 '~'（应为 '_'）。

背景
----
微信读书把文章真实 token 中的 '_' 编码为 '~'（'_' 是其 reviewId 分隔符）。
旧版链接构建逻辑未正确剥离 reviewId 前缀，导致入库的原文链接与文章主键含 '~'，
点击/抓取时微信返回「参数错误」或错误内容。

本脚本将 MP_WXS_* 文章中 url 或 id 里的 '~' 还原为 '_'，且与新增抓取使用的
``build_mp_link_from_review_id`` 保持同一套归一化规则，避免重复文章。

用法
----
    python scripts/fix_weread_tilde_urls.py            # dry-run，仅打印待修复清单
    python scripts/fix_weread_tilde_urls.py --apply    # 执行修复并提交
    python scripts/fix_weread_tilde_urls.py --apply --verify  # 修复前对候选 url 做 HTTP 校验

注意：本脚本仅处理「下划线被替换成波浪号」的方向（~ -> _），与已废弃的
``fix_weread_mp_urls.py``（方向相反）无关，请勿再执行旧脚本。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from core.db import DB
from core.models.article import Article
from core.wx.model.weread_mp import build_mp_link_from_review_id


def _review_id_from_stored_id(stored_id: str, mp_id: str) -> str:
    """从入库主键反推微信读书 reviewId。

    入库主键规则（core/db.py::add_article）：``f"{mp_id}-{review_id}".replace("MP_WXS_", "")``
    """
    mp_prefix = mp_id.replace("MP_WXS_", "")
    if stored_id.startswith(f"{mp_prefix}-"):
        return stored_id[len(mp_prefix) + 1:]
    return stored_id


def _new_identity(stored_id: str, mp_id: str):
    """返回 (new_id, review_id_norm)。"""
    mp_prefix = mp_id.replace("MP_WXS_", "")
    review_id = _review_id_from_stored_id(stored_id, mp_id)
    review_id_norm = review_id.replace("~", "_")
    if stored_id.startswith(f"{mp_prefix}-"):
        new_id = f"{mp_prefix}-{review_id_norm}"
    else:
        new_id = stored_id.replace("~", "_")
    return new_id, review_id_norm


def _verify_url(url: str) -> str:
    """可选：对候选 url 发起请求，返回可读性校验结果。"""
    try:
        import requests

        resp = requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0 Safari/537.36 MicroMessenger/7.0.20.1781"
            },
            timeout=15,
            allow_redirects=False,
        )
        if resp.status_code == 302:
            loc = resp.headers.get("Location", "")
            from urllib.parse import urlparse

            loc_token = urlparse(loc).path.rstrip("/").split("/")[-1].split("?")[0]
            cur_token = urlparse(url).path.rstrip("/").split("/")[-1].split("?")[0]
            if loc_token and loc_token != cur_token:
                return f"HTTP 302 -> {loc}（token 不一致，请人工确认）"
            return "HTTP 302（同 token 风控跳转，可接受）"
        return f"HTTP {resp.status_code}"
    except Exception as exc:  # noqa: BLE001
        return f"校验失败: {exc}"


def main():
    parser = argparse.ArgumentParser(description="修复 MP_WXS_* 文章链接的 ~ -> _ 误编码")
    parser.add_argument("--apply", action="store_true", help="执行修复并提交（默认仅 dry-run）")
    parser.add_argument("--verify", action="store_true", help="修复前对候选 url 做 HTTP 校验（需要网络）")
    args = parser.parse_args()

    session = DB.get_session()
    try:
        rows = (
            session.query(Article)
            .filter(Article.mp_id.like("MP_WXS_%"))
            .filter((Article.url.like("%~%")) | (Article.id.like("%~%")))
            .all()
        )
    finally:
        pass

    print(f"扫描到 {len(rows)} 条待检查记录")
    fixed = 0
    for art in rows:
        stored_id = art.id or ""
        mp_id = art.mp_id or ""
        old_url = art.url or ""

        new_id, review_id_norm = _new_identity(stored_id, mp_id)
        new_url = build_mp_link_from_review_id(review_id_norm, mp_id)
        if not new_url:
            new_url = old_url.replace("~", "_")

        url_changed = old_url != new_url
        id_changed = stored_id != new_id
        if not url_changed and not id_changed:
            continue

        fixed += 1
        verify_msg = ""
        if args.verify and url_changed:
            verify_msg = f"  校验: {_verify_url(new_url)}\n"

        if args.apply:
            if id_changed:
                exists = session.query(Article.id).filter(Article.id == new_id).first()
                if exists:
                    print(f"[跳过-冲突] {stored_id} -> {new_id} 已存在")
                    continue
                art.id = new_id
            if url_changed:
                art.url = new_url
            session.add(art)

        print(f"[{'修复' if args.apply else '待修复'}] {stored_id}")
        if url_changed:
            print(f"  url: {old_url[:90]} -> {new_url[:90]}")
        if id_changed:
            print(f"  id : {stored_id} -> {new_id}")
        if verify_msg:
            print(verify_msg, end="")

    if args.apply:
        session.commit()
        print(f"\n已修复 {fixed} 条")
    else:
        print(f"\n将修复 {fixed} 条（dry-run，未提交；加 --apply 执行）")
    session.close()


if __name__ == "__main__":
    main()
