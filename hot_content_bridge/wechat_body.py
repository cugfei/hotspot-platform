# coding=utf-8
"""微信公众号正文保真：哨兵 token 还原为内联 HTML。

仅对 mp.weixin.qq.com（platform_id == "wechat"）调用，与 we-mp-rss 解耦。

设计：浏览器钩子（article_crawler._WECHAT_BODY_JS）在 crawl4ai 生成 Markdown 之前，
把微信特有样式/结构转成「可穿越整条管线且不被清洗掉」的纯文本哨兵 token；这里在后端
归一化之后把这些 token 还原为白名单内的联 HTML（<span style> / <div class> / <img class>）。

对于已直接拿到原始 HTML 的来源（如 we-mp-rss 经 wechat_seed 写入热点库），则原文即正文，
由 build_wechat_detail_body 仅做安全净化、完整保留格式，不再转换/截断。
"""

from __future__ import annotations

import re
from typing import List, Optional

from hot_content_bridge.config import BridgeConfig

# 哨兵 token（纯文本，穿越爬取/清洗/存储全流程，最后统一还原为内联 HTML）：
#   ⟦wxcenter⟧…⟦/wxcenter⟧       居中块
#   ⟦wxcolor:RRGGBB⟧…⟦/wxcolor⟧  彩色行内样式
#   ⟦wxemoji:URL⟧                表情（内联小图）
#   ⟦wxvideolink:URL⟧            视频原链接（与封面同处）

# 内置结束语词表（命中即从该段起截断后续内容）
BUILTIN_ENDING_KEYWORDS = [
    "责任编辑", "图片编辑", "微信编辑", "本期编辑", "责编",
    "编辑：", "编辑:",
    "本文来源", "文章来源", "内容来源", "来源：", "来源:",
    "转载请注明", "转载声明",
    "版权声明", "免责声明", "特别声明",
    "声明：", "声明:",
    "撰文", "供稿", "监制", "出品", "题图", "头图",
    "扫码关注", "关注我们", "长按识别", "识别二维码",
    "觉得好看", "好看，请点这里", "请点这里",
    "注：", "注:", "值班编辑",
]

# 强结束语词：命中即截断，不受位置/行长度限制（几乎只出现在文末）
STRONG_ENDING = {
    "责任编辑", "图片编辑", "微信编辑", "本期编辑", "版权声明", "免责声明",
    "特别声明", "转载请注明", "转载声明", "扫码关注", "关注我们", "长按识别",
    "识别二维码", "值班编辑", "觉得好看", "好看，请点这里", "请点这里",
}

_TOKEN_RE = re.compile(r"⟦|⟧")

# 兜底：还原后若仍残留未配对的哨兵 token（理论上不会发生，防 JS 嵌套异常），
# 直接删除，避免把 ⟦…⟧ 泄露到前端。同时覆盖「闭合 token」（⟦/wxcolor⟧ 等无 HEX 后缀）。
_RESIDUAL_SENTINEL_RE = re.compile(
    r"⟦(?:/wxcenter|/wxcolor|wxcenter|wxcolor:[0-9a-fA-F]{6}"
    r"|wxemoji:[^⟧]+|wxvideolink:[^⟧]+)⟧"
)


def build_ending_keywords(cfg: Optional[BridgeConfig]) -> List[str]:
    """合并内置词表与配置词表（append / override）。"""
    builtins = list(BUILTIN_ENDING_KEYWORDS)
    if cfg is None:
        return builtins
    wb = cfg.wechat_body
    extra = [k for k in (wb.ending_keywords or []) if k and k.strip()]
    if wb.ending_keywords_mode == "override":
        return extra or builtins
    out = list(builtins)
    for k in extra:
        if k not in out:
            out.append(k)
    return out


def _is_ending_line(s: str, keywords: List[str], idx: int, total: int) -> bool:
    for kw in keywords:
        if kw not in s:
            continue
        if kw in STRONG_ENDING:
            return True
        # 普通词：仅当「行以关键词开头」，或落在文章后 60% 且很短（≤30 字）时
        # 才判定为结束语，避免误伤正文中引用的「来源：」「编辑：」等短语。
        if s.startswith(kw):
            return True
        if idx >= total * 0.6 and len(s) <= 30:
            return True
    return False


def truncate_after_ending(text: str, cfg: Optional[BridgeConfig] = None) -> str:
    """从第一个结束语段落起截断后续内容（仅微信平台调用）。"""
    if not text or not text.strip():
        return text
    keywords = build_ending_keywords(cfg)
    if not keywords:
        return text
    lines = text.split("\n")
    total = len(lines)
    cut = -1
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if _is_ending_line(s, keywords, i, total):
            cut = i
            break
    if cut < 0:
        return text
    return "\n".join(lines[:cut]).rstrip()


def _attr_escape(v: str) -> str:
    return v.replace('"', "'").replace("<", "&lt;").replace(">", "&gt;")


def _inline_md_to_html(s: str) -> str:
    """把小段 Markdown（居中/彩色块内部）转成安全的内联 HTML。

    先转义纯文本（防注入），再恢复图片/链接/加粗/斜体。文章正文属不可信内容，
    必须转义后再套标签。
    """
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # 图片（须在链接之前）
    s = re.sub(
        r"!\[([^\]]\*?)\]\(([^)\s\"'>]+)\)",
        lambda m: f'<img src="{_attr_escape(m.group(2))}" alt="{_attr_escape(m.group(1))}" />',
        s,
    )
    # 链接
    s = re.sub(
        r"\[([^\]]\*?)\]\(([^)\s\"'>]+)\)",
        lambda m: f'<a href="{_attr_escape(m.group(2))}">{_attr_escape(m.group(1))}</a>',
        s,
    )
    # 加粗
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    # 斜体
    s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", s)
    # 换行 -> <br>
    s = s.replace("\n", "<br/>\n")
    return s


def restore_wechat_sentinels(text: str) -> str:
    """把微信哨兵 token 还原为白名单内联 HTML（仅微信平台调用）。"""
    if not text or not _TOKEN_RE.search(text):
        return text
    # 1) 表情：⟦wxemoji:url⟧ -> 内联表情图（前端 CSS 限高 1em）
    text = re.sub(
        r"⟦wxemoji:([^⟧]+)⟧",
        lambda m: f'<img class="wx-emoji" src="{_attr_escape(m.group(1))}" alt="" />',
        text,
    )
    # 2) 视频链接：⟦wxvideolink:url⟧ -> Markdown 链接「查看视频」
    text = re.sub(
        r"⟦wxvideolink:([^⟧]+)⟧",
        lambda m: f'\n\n[查看视频]({_attr_escape(m.group(1))})\n',
        text,
    )
    # 3) 居中：⟦wxcenter⟧...⟦/wxcenter⟧ -> <div class="wx-center">（内部转 HTML）
    text = re.sub(
        r"⟦wxcenter⟧(.*?)⟦/wxcenter⟧",
        lambda m: f'<div class="wx-center">{_inline_md_to_html(m.group(1))}</div>',
        text,
        flags=re.S,
    )
    # 4) 彩色：⟦wxcolor:HEX⟧...⟦/wxcolor⟧ -> <span style="color:#HEX">（内部转 HTML）
    text = re.sub(
        r"⟦wxcolor:([0-9a-fA-F]{6})⟧(.*?)⟦/wxcolor⟧",
        lambda m: f'<span style="color:#{m.group(1).lower()}">{_inline_md_to_html(m.group(2))}</span>',
        text,
        flags=re.S,
    )
    # 兜底：清除任何未配对的残留哨兵 token
    text = _RESIDUAL_SENTINEL_RE.sub("", text)
    return text


def restore_wechat_sentinels_html(text: str) -> str:
    """同 ``restore_wechat_sentinels``，但哨兵 inner 作为 HTML 片段直接嵌入。

    用于 ``html_to_wechat_sentinels`` 反向转换的微信正文：其哨兵 inner 本身已是
    HTML 片段（含 <strong>/<p> 等标签），不能经 ``_inline_md_to_html`` 转义，
    否则会破坏结构。安全性由调用方（``build_wechat_detail_body``）后续的
    ``sanitize_keep_style`` 净化兜底。
    """
    if not text or not _TOKEN_RE.search(text):
        return text
    text = re.sub(
        r"⟦wxemoji:([^⟧]+)⟧",
        lambda m: f'<img class="wx-emoji" src="{_attr_escape(m.group(1))}" alt="" />',
        text,
    )
    text = re.sub(
        r"⟦wxvideolink:([^⟧]+)⟧",
        lambda m: f'\n\n[查看视频]({_attr_escape(m.group(1))})\n',
        text,
    )
    text = re.sub(
        r"⟦wxcenter⟧(.*?)⟦/wxcenter⟧",
        lambda m: f'<div class="wx-center">{m.group(1)}</div>',
        text,
        flags=re.S,
    )
    text = re.sub(
        r"⟦wxcolor:([0-9a-fA-F]{6})⟧(.*?)⟦/wxcolor⟧",
        lambda m: f'<span style="color:#{m.group(1).lower()}">{m.group(2)}</span>',
        text,
        flags=re.S,
    )
    text = _RESIDUAL_SENTINEL_RE.sub("", text)
    return text


def apply_wechat_body(text: str, cfg: Optional[BridgeConfig] = None) -> str:
    """组合：哨兵还原（供 finalize 调用，已在外层按 platform 判断）。

    微信公众号文章**完整保留原始格式**，不再截断文末（与 build_wechat_detail_body
    的「原文即正文」策略保持一致）。
    """
    if not text:
        return text
    return restore_wechat_sentinels(text)
