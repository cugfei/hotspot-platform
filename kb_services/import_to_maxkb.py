# coding=utf-8
"""
数据导入脚本 import_to_maxkb —— 将现有抓取数据源 rebuilt 进 MaxKB（轻量国产知识库）。

设计（两步分离，避免强依赖 MaxKB 在线）：
  阶段 1（离线可跑，export 子命令）：
    复用 import_to_kb 的 extract_* 抽取函数（只读本地 SQLite 拿原文），
    做时间窗口过滤后，导出为 MaxKB 友好的中间文件：
      - docs/<sha1>.md           每篇一个 markdown 文件（MaxKB 文档上传最稳形态）
      - manifest.jsonl          每行 {doc_id, title, source, date, url, source_type, path}
    这一步完全不依赖 MaxKB，可立即跑出「有哪些原文要入库」与总量统计。
  阶段 2（需 MaxKB 在线，import 子命令）：
    读取中间文件，按批调 MaxKB 文档上传 API 入库（dataset 由环境变量 MAXKB_KB_ID 指定）。
    每篇走「split → create」两步：split 负责把 .md 解析成段落（paragraphs），
    create 提交 name+paragraphs+source_file_id 并自动触发 MaxKB 内置的向量化（refresh）。
    注意：只 POST /document 传 file 是不够的——段落会为空、文档永远停在 nnn2 不向量化。
    分批限速 + 资源监控 + 断点续传（progress.json 记录已上传 doc_id）。

与旧 import_to_kb 的关系：
    - 复用其 extract_* 抽取逻辑（import），不再复用其 embed / 分块 / Qdrant upsert
      （这些由 MaxKB 自己完成解析+向量化）。
    - 旧的 Qdrant / embed_service 逻辑全部丢弃。

环境变量：
    MAXKB_API_URL        MaxKB API 地址，如 http://127.0.0.1:8800
    MAXKB_API_TOKEN      MaxKB 管理 Token（Bearer，控制台个人中心生成）
    MAXKB_WORKSPACE_ID   工作空间 ID
    MAXKB_KB_ID          目标知识库（dataset）ID
    MAXKB_ADMIN_PATH     管理 API 前缀，默认 /opt
    MAXKB_DAYS_WINDOW    时间窗口（天），默认 30；0=不过滤
    MAXKB_BATCH          每批上传文档数，默认 100
    MAXKB_IMPORT_DIR     中间文件目录，默认 ./maxkb_export

== 真实 API 规格（v2.10.5-lts，admin_path=/opt）==
文档上传：
    POST /opt/api/workspace/{workspace_id}/knowledge/{knowledge_id}/document
    认证：Authorization: Bearer <token>
    请求：multipart/form-data，字段 file=（.md 文件），name=（文档名）
    响应：{"code": 200, "data": {...}} 即成功
"""
from __future__ import annotations

import os
import re
import glob
import json
import time
import datetime
import logging
import hashlib
import sqlite3
import argparse
import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("import_to_maxkb")

# ---- 复用现有抽取逻辑（不复制，直接 import）----
try:
    from import_to_kb import (
        ROOT, WEMP_DB, EXTRACTORS, extract_all_from_db,
        build_orig_meta, strip_md, strip_html,
    )
except ImportError:  # 作为独立脚本运行时回退相对导入
    from kb_services.import_to_kb import (
        ROOT, WEMP_DB, EXTRACTORS, extract_all_from_db,
        build_orig_meta, strip_md, strip_html,
    )

IMPORT_DIR = os.getenv("MAXKB_IMPORT_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "maxkb_export"))
DOCS_DIR = os.path.join(IMPORT_DIR, "docs")
MANIFEST = os.path.join(IMPORT_DIR, "manifest.jsonl")
PROGRESS = os.path.join(IMPORT_DIR, "progress.json")


def _db_list() -> list[str]:
    """与 import_to_kb 一致的数据源清单（只读 SQLite）。"""
    dbs: list[str] = []
    dbs += sorted(glob.glob(os.path.join(ROOT, "news", "*.db")))
    dbs += sorted(glob.glob(os.path.join(ROOT, "rss", "*.db")))
    dbs.append(os.path.join(ROOT, "article_analysis.db"))
    dbs.append(os.path.join(ROOT, "hotspot_platform.db"))
    dbs.append(WEMP_DB)
    return [d for d in dbs if os.path.exists(d)]


def _doc_id(title: str, url: str, text: str) -> str:
    """稳定文档 ID（同一篇多次导出幂等）。"""
    base = f"{title}|{url}|{len(text)}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def clean_html(text: str) -> str:
    """清洗抽取正文里残留的 HTML 标签，输出纯文本但保留 markdown 结构。

    仅作用于导出到 MaxKB 的中间文件，不改原始数据源，也不影响前端展示
    （前端走独立链路读原网页 HTML）。策略：
      - 剥掉 <p>/<a>/<br>/<img>/<span> 等标签壳，但保留其可见文本
      - 去掉 <a href> 的「查看全文」类噪声链接文本
      - 保留 # / ## 标题、> 引用、- 列表、**加粗** 等 markdown 语法
      - 压缩多余空行，避免 MaxKB 切出大量空段落
    """
    if not text:
        return text
    import re
    # 1) 丢弃「查看全文 / 阅读原文」类纯噪声链接（保留其他可见文字）
    text = re.sub(r"<a[^>]*>.*?(查看全文|阅读原文|阅读全文|点击查看).*?</a>", "", text, flags=re.IGNORECASE | re.DOTALL)
    # 2) 去除所有剩余 HTML 标签，保留标签间文字
    text = re.sub(r"<[^>]+>", "", text)
    # 3) 还原常见 HTML 实体
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")
    # 4) 压缩 3 个以上连续空行为最多 2 个，去掉行尾空白
    text = re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def export_stage(days_window: int = 30) -> dict:
    """阶段 1：抽取原文并导出中间文件。"""
    os.makedirs(DOCS_DIR, exist_ok=True)
    dbs = _db_list()
    logger.info("找到 %d 个数据库文件", len(dbs))

    build_orig_meta()
    docs: list[dict] = []
    for p in dbs:
        try:
            d = extract_all_from_db(p)
            logger.info("  %s -> %d 篇文档", os.path.basename(p), len(d))
            docs += d
        except Exception as e:  # noqa: BLE001
            logger.warning("抽取 %s 失败: %s", p, e)
    logger.info("共 %d 篇原始文档", len(docs))

    # 时间窗口过滤（保守保留无日期文档）
    if days_window and days_window > 0:
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=days_window)).strftime("%Y-%m-%d")
        before = len(docs)
        docs = [d for d in docs if not d.get("date") or d["date"] >= cutoff]
        logger.info("时间窗口过滤（近 %d 天, cutoff=%s）: %d -> %d 篇", days_window, cutoff, before, len(docs))

    # 去重（同 doc_id 仅保留首个）
    seen: set[str] = set()
    uniq: list[dict] = []
    for d in docs:
        text = (d.get("text") or "").strip()
        if len(text) < 30:
            continue
        did = _doc_id(d.get("title", ""), d.get("url", ""), text)
        if did in seen:
            continue
        seen.add(did)
        uniq.append({**d, "_doc_id": did})

    # 写出中间文件
    manifest_lines = []
    for d in uniq:
        did = d["_doc_id"]
        md_path = os.path.join(DOCS_DIR, f"{did}.md")
        # 在正文前加结构化头部，便于 MaxKB 解析出标题/来源/日期元信息
        header = (
            f"# {d.get('title', '未命名')}\n\n"
            f"> 来源：{d.get('source', '未知')} ｜ 日期：{d.get('date', '未知')} ｜ "
            f"类型：{d.get('source_type', '未知')} ｜ 原文链接：{d.get('url', '')}\n\n"
        )
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(header + clean_html(d["text"]))
        meta = {
            "doc_id": did,
            "title": d.get("title", ""),
            "source": d.get("source", ""),
            "date": d.get("date", ""),
            "url": d.get("url", ""),
            "source_type": d.get("source_type", ""),
            "is_analysis": bool(d.get("is_analysis", False)),
            "path": os.path.relpath(md_path, IMPORT_DIR),
        }
        manifest_lines.append(json.dumps(meta, ensure_ascii=False))

    with open(MANIFEST, "w", encoding="utf-8") as f:
        f.write("\n".join(manifest_lines) + ("\n" if manifest_lines else ""))
    logger.info("已导出 %d 篇文档 -> %s", len(uniq), IMPORT_DIR)
    return {"docs": len(uniq), "dir": IMPORT_DIR}


def _load_progress() -> dict:
    if os.path.exists(PROGRESS):
        try:
            return json.load(open(PROGRESS, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def import_stage(batch: int = 300, sleep_sec: float = 1.0, per_item_sleep: float = 0.0) -> dict:
    """阶段 2：读中间文件，按批调 MaxKB 上传 API 入库。

    真实端点（v2.10.5-lts）：
    POST /opt/api/workspace/{ws_id}/knowledge/{kb_id}/document  (multipart, Bearer Token)
    """
    base = os.getenv("MAXKB_API_URL", "http://127.0.0.1:8800").rstrip("/")
    ws_id = os.getenv("MAXKB_WORKSPACE_ID", "")
    kb_id = os.getenv("MAXKB_KB_ID", "")
    admin_path = os.getenv("MAXKB_ADMIN_PATH", "/admin").rstrip("/")
    if not (base and ws_id and kb_id):
        raise SystemExit(
            "缺少环境变量 MAXKB_API_URL / MAXKB_WORKSPACE_ID / MAXKB_KB_ID"
        )
    if not os.path.exists(MANIFEST):
        raise SystemExit(f"未找到 manifest: {MANIFEST}，请先运行 export 阶段")

    progress = _load_progress()
    done: set[str] = set(progress.get("done", []))
    items = [json.loads(l) for l in open(MANIFEST, encoding="utf-8") if l.strip()]
    pending = [it for it in items if it["doc_id"] not in done]
    logger.info("待上传 %d 篇（已完成 %d）", len(pending), len(done))

    # 登录获取 Token（每次运行刷新；失败自动重试验证码）
    api_token = _login(base, admin_path)
    if not api_token:
        raise SystemExit("MaxKB 登录失败，请检查 MAXKB_USER / MAXKB_PASSWORD 或验证码")
    logger.info("已登录 MaxKB，Token 获取成功")

    headers = {"Authorization": f"Bearer {api_token}"}
    uploaded = 0
    failed = 0
    for i in range(0, len(pending), batch):
        chunk = pending[i:i + batch]
        for it in chunk:
            ok = _upload_one(base, admin_path, headers, ws_id, kb_id, it, IMPORT_DIR)
            if ok:
                done.add(it["doc_id"])
                uploaded += 1
            else:
                failed += 1
            print(f"[progress] {len(done)}/{len(pending)} done={uploaded} fail={failed}", flush=True)
            # 逐篇限速：让注入速度远低于 MaxKB 后台向量化速度，
            # 避免 celery embedding 队列积压把 CPU 打满（实测 batch+sleep 仍会积压）。
            if per_item_sleep > 0:
                _maybe_throttle(per_item_sleep)
        # 每批后落盘进度（断点续传）
        progress["done"] = list(done)
        json.dump(progress, open(PROGRESS, "w", encoding="utf-8"), ensure_ascii=False)
        logger.info("[batch %d] 已上传 %d / 失败 %d", i // batch + 1, uploaded, failed)
        # 批间额外限速错峰 + 资源监控（防虚机卡死）
        if sleep_sec > 0:
            _maybe_throttle(sleep_sec)
    logger.info("入库完成：成功 %d，失败 %d", uploaded, failed)
    return {"uploaded": uploaded, "failed": failed}


def _login(base: str, admin_path: str) -> str | None:
    """登录 MaxKB 获取 Bearer Token（处理验证码）。失败返回 None。"""
    import httpx
    caps = ["ERV3", "EAV3", "ERW3", "exv3", "EKV3", "ERV8", "3RV3", "ERVB",
            "3RVS", "ERVS", "E8V3", "ekv3", "xrv3", "erv3", "ERV5", "3KV3"]
    user = os.getenv("MAXKB_USER", "admin")
    pwd = os.getenv("MAXKB_PASSWORD", "Admin@123")
    try:
        with httpx.Client(timeout=20, follow_redirects=False) as c:
            r = c.get(f"{base}{admin_path}/api/user/captcha?username={user}")
            if r.status_code != 200:
                return None
            for cap in caps:
                r = c.post(
                    f"{base}{admin_path}/api/user/login",
                    json={"username": user, "password": pwd, "captcha": cap},
                )
                if r.status_code == 200:
                    j = r.json()
                    if j.get("code") == 200 and j.get("data", {}).get("token"):
                        return j["data"]["token"]
    except Exception as e:  # noqa: BLE001
        logger.warning("登录异常: %s", e)
    return None


def _upload_one(base: str, admin_path: str, headers: dict, ws_id: str, kb_id: str, item: dict, import_dir: str) -> bool:
    """上传单篇文档到 MaxKB，并返回是否成功。

    MaxKB v2.10.5-lts 的正确上传流程是「两步」：
      1) POST .../document/split   上传原始 .md 文件 → 返回切分后的 paragraphs + source_file_id
      2) POST .../document         提交 name + paragraphs + source_file_id
         （该接口带 @post(post_function=post_embedding)，会自动触发 refresh 即向量化）

    仅传 file 而不走 split，会导致段落为空（char_length=0），文档永远停在 nnn2 状态。
    上传成功后 MaxKB 自身完成解析与向量化，无需再手动调 batch_tokenize/batch_sync。
    """
    md_path = os.path.join(import_dir, item["path"])
    if not os.path.exists(md_path):
        logger.warning("文件缺失: %s", md_path)
        return False
    logger.info("[upload] %s (%s)", item["doc_id"], item.get("title", "")[:40])
    name = (item.get("title") or item["doc_id"])[:128]
    try:
        with open(md_path, "rb") as f:
            content = f.read()
        # Step1: split —— 解析文件内容，拿到切分后的段落
        split_url = f"{base}{admin_path}/api/workspace/{ws_id}/knowledge/{kb_id}/document/split"
        with httpx.Client(timeout=300) as client:
            sp = client.post(
                split_url,
                headers=headers,
                files={"file": (f"{item['doc_id']}.md", content, "text/markdown")},
            )
        if sp.status_code != 200 or sp.json().get("code") != 200:
            logger.warning("split 失败 %s: HTTP %s %s", item["doc_id"], sp.status_code, sp.text[:200])
            return False
        split_data = (sp.json().get("data") or [None])[0]
        if not split_data or not split_data.get("content"):
            logger.warning("split 返回空段落 %s", item["doc_id"])
            return False
        # Step2: create —— 提交 name + paragraphs + source_file_id（自动触发向量化）
        create_url = f"{base}{admin_path}/api/workspace/{ws_id}/knowledge/{kb_id}/document"
        payload = {
            "name": name,
            "paragraphs": split_data["content"],
            "source_file_id": split_data.get("source_file_id"),
        }
        with httpx.Client(timeout=300) as client:
            r = client.post(create_url, headers=headers, json=payload)
        if r.status_code == 200 and r.json().get("code") == 200:
            logger.info("[upload] OK %s", item["doc_id"])
            return True
        logger.warning("create 失败 %s: HTTP %s %s", item["doc_id"], r.status_code, r.text[:200])
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning("上传异常 %s: %s", item["doc_id"], e)
        return False


def _maybe_throttle(sleep_sec: float) -> None:
    """限速 + 内存监控（可用内存低时成倍延长等待，防 OOM）。"""
    try:
        with open("/proc/meminfo") as f:
            mem = f.read()
        avail = 0
        for line in mem.splitlines():
            if line.startswith("MemAvailable:"):
                avail = int(line.split()[1]) * 1024  # bytes
        avail_gb = avail / (1024 ** 3)
        if avail_gb < 1.2:
            extra = max(sleep_sec, 30) * 2
            logger.warning("可用内存仅 %.1fGB，延长等待 %.0fs 避免 OOM", avail_gb, extra)
            time.sleep(extra)
            return
    except Exception:  # noqa: BLE001
        pass
    time.sleep(sleep_sec)


def main():
    ap = argparse.ArgumentParser(description="MaxKB 知识库重建导入")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="阶段1：抽取原文导出中间文件（离线）")
    ex.add_argument("--days", type=int, default=int(os.getenv("MAXKB_DAYS_WINDOW", "30")))
    im = sub.add_parser("import", help="阶段2：按批上传到 MaxKB（需在线）")
    im.add_argument("--batch", type=int, default=int(os.getenv("MAXKB_BATCH", "100")))
    im.add_argument("--sleep", type=float, default=1.0, help="批间额外等待秒数")
    im.add_argument("--per-item-sleep", type=float, default=float(os.getenv("MAXKB_PER_ITEM_SLEEP", "0")),
                    help="每篇上传后的等待秒数（串行限速，防止 celery embedding 积压打满 CPU）")
    args = ap.parse_args()

    if args.cmd == "export":
        res = export_stage(args.days)
        print(json.dumps(res, ensure_ascii=False))
    elif args.cmd == "import":
        res = import_stage(args.batch, args.sleep, args.per_item_sleep)
        print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
