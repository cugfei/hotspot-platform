"""重新抓取微信读书(MP_WXS_*)来源、当前无正文的文章正文。

背景：
- 这些文章最初用被微信读书误编码的 '~' 原文链接抓取，正文获取失败，
  导致 has_content=0 且 fix_fail_count 累加至 >=3，自动补抓任务会跳过它们。
- 经修复后存储的 url 已是正确 '_' 形式（见 core/db.py 与 weread_mp.py），
  此处重置失败计数并强制重新抓取正文。

用法：
    python3 scripts/recrawl_weread_content.py            # 重新抓取全部 MP_WXS 无正文文章
    python3 scripts/recrawl_weread_content.py --dry-run  # 仅预览，不抓取
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import or_

import core.db as db
from core.models.article import Article, DATA_STATUS
from core.config import cfg
from core.print import print_info, print_success, print_error, print_warning
from core.article_content import sync_article_content

DB = db.Db(tag="微信读书正文补抓")


def collect_targets(session):
    return (
        session.query(Article)
        .filter(
            Article.mp_id.like("MP_WXS_%"),
            or_(Article.has_content == 0, Article.has_content.is_(None)),
        )
        .all()
    )


def reset_article(article, session):
    """把文章重置为可重新抓取的状态。"""
    article.fix_fail_count = 0
    article.has_content = 0
    article.status = DATA_STATUS.ACTIVE
    if hasattr(article, "fetch_started_at"):
        article.fetch_started_at = None
    session.commit()


def main():
    parser = argparse.ArgumentParser(description="重新抓取微信读书无正文文章")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅预览目标文章，不执行抓取",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="单篇抓取超时时间（秒），默认取 gather.content_fetch_timeout",
    )
    args = parser.parse_args()

    if args.timeout is not None:
        # 直接修改内存中的嵌套配置（不落盘，避免污染配置文件）
        try:
            cfg.config.setdefault("gather", {})["content_fetch_timeout"] = args.timeout
        except Exception as exc:
            print_warning(f"无法设置抓取超时: {exc}")

    session = DB.get_session()
    try:
        targets = collect_targets(session)
        print_info(f"共找到 {len(targets)} 篇 MP_WXS 无正文文章")
        for art in targets:
            print(f"  - {art.id}  url={art.url}")

        if args.dry_run:
            print_warning("dry-run 模式，未执行抓取")
            return

        success = 0
        failed = 0
        for art in targets:
            # 每次重新从库中取最新对象，避免缓存态影响
            article = session.query(Article).filter(Article.id == art.id).first()
            if article is None:
                continue
            reset_article(article, session)
            print_info(f"开始抓取: {article.title}  ({article.id})")
            try:
                updated, mode = sync_article_content(
                    session=session,
                    article=article,
                    preferred_mode=cfg.get("gather.content_mode", "web"),
                    force=True,
                )
            except Exception as exc:  # 抓取异常不应中断整批
                print_error(f"抓取异常 {article.id}: {exc}")
                updated, mode = False, "exception"
                # 保持可重试状态，交给平台调度器后续补抓
                reset_article(article, session)

            if updated and article.status != DATA_STATUS.DELETED:
                success += 1
                print_success(f"成功: {article.title}  mode={mode}")
            else:
                failed += 1
                print_error(f"失败: {article.title}  mode={mode}")
                # 维持可重试状态，不让失败计数再次封顶
                reset_article(article, session)

        print_success(f"完成：成功 {success} 篇，失败/跳过 {failed} 篇")
        if failed:
            print_warning("失败文章已重置为可重试状态，平台调度器会继续补抓")
    finally:
        session.close()


if __name__ == "__main__":
    main()
