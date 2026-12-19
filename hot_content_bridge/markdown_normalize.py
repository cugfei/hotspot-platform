# coding=utf-8
"""Normalize Markdown structure and remove duplicate paragraphs."""

from __future__ import annotations

import re
from typing import Iterable, List, Optional

from hot_content_bridge.markdown_post import _DECOR_IMG_URL, _is_video_cover, _JUNK_IMG_ALT

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_LIST_BULLET = re.compile(r"^(\s*)([\*\-\+]|\d+\.)\s+")
_IMG = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
_LINK_ONLY = re.compile(r"^\[([^\]]+)\]\(([^)]+)\)\s*$")
# 行内图片 token（用于拆分与正文/署名 glued 在一起的图片）
_IMG_TOKEN = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_SECTION_NUMBER = re.compile(r"^[\d]+|[一二三四五六七八九十百]+|[IVXivx]+$")
_MULTI_BLANK = re.compile(r"\n{3,}")
# 段首加粗引导词（公众号/微信/新闻类原文内联格式）：
# 形如「**丞相：**」「**记者 张三：**」「**冰雨：**」的独立短行，末尾以全/半角冒号收尾。
# 原文里这种引导词与后续引语/观点段属于同一段（加粗 + 正文），爬取/归一化阶段应保留该内联结构。
_BOLD_LEAD_RE = re.compile(r"^\*\*[^*]+?[:：]\*\*\s*$")
# 用于 prev 末尾标点判断的纯文本剥离：去掉加粗/斜体/行内代码/删除线等行内标记字符
# （仅用于标点判断，不影响实际输出，输出仍保留原始 markdown 标记）
_INLINE_MARK_STRIP = re.compile(r"[*_`~]")
# 栏目标签（财联社/华尔街见闻等财经快讯平台）：频道名常被排版工具渲染为普通段落，
# 导致被 proseEnhancer 误加首行缩进。这里把高置信栏目词归一化为 ## 标题。
#
# 防误识别设计：
#   1) 全局仅匹配「高置信栏目词」——均带「新闻 / 市场 / 资讯」等明确频道语义后缀，
#      在正常中文正文里独立成段的概率≈0，可安全对所有平台生效，不会误伤微信/知乎等。
#   2) 「独家 / 头条 / 要闻 / 早报 / 晚报 / 机构观点 …」等通用短词已从全局规则移除：
#      它们在不同平台正文里独立成行的可能性更高，误识别风险大。若确有平台需要，
#      通过 platform_rules/<id>.yaml 的 markdown_post.section_labels 注入（仅该平台生效）。
SECTION_LABEL_HIGH_CONF = (
    "宏观新闻",
    "行业新闻",
    "公司新闻",
    "市场新闻",
    "环球市场",
    "全球市场",
    "美股资讯",
    "港股资讯",
    "A股资讯",
    "期货资讯",
    "外汇资讯",
    "债券资讯",
)
_SECTION_LABEL_RE = re.compile("^(" + "|".join(SECTION_LABEL_HIGH_CONF) + ")$")


def _build_section_label_re(extra: Optional[Iterable[str]]) -> "re.Pattern[str]":
    """组合高置信栏目词与平台级注入词（去重），构造栏目标签正则。

    extra 来自 platform_rules 的 markdown_post.section_labels，仅对特定平台生效，
    避免把易误判的通用短词推广到全站。
    """
    words = list(SECTION_LABEL_HIGH_CONF)
    if extra:
        for w in extra:
            w = (w or "").strip()
            if w and w not in words:
                words.append(w)
    return re.compile("^(" + "|".join(re.escape(w) for w in words) + ")$")


def _norm_compare(text: str) -> str:
    t = re.sub(r"^#{1,6}\s+", "", text.strip())
    t = re.sub(r"[*_`]", "", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip().lower()


def _is_duplicate_block(block: str, seen: List[str], min_len: int = 16) -> bool:
    n = _norm_compare(block)
    if not n or len(n) < min_len:
        return False
    for prev in seen:
        if n == prev:
            return True
        if len(n) >= 40 and len(prev) >= 40:
            if n in prev or prev in n:
                return True
            # 高重叠：前 80 字相同
            if n[:80] == prev[:80]:
                return True
    return False


def _split_blocks_code_aware(text: str) -> List[str]:
    """按空行切分为块，但把围栏代码块（```...```）作为原子块整体保留，
    不因其内部空行而切碎，避免后续去重时开/闭围栏错位。"""
    lines = text.replace("\r\n", "\n").split("\n")
    blocks: List[str] = []
    cur: List[str] = []
    in_code = False
    for line in lines:
        if line.strip().startswith("```"):
            if not in_code:
                if cur:
                    blocks.append("\n".join(cur))
                    cur = []
                in_code = True
                cur = [line]
            else:
                cur.append(line)
                blocks.append("\n".join(cur))
                cur = []
                in_code = False
            continue
        if in_code:
            cur.append(line)
            continue
        if not line.strip():
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            blocks.append("")  # 空行分隔符
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def dedupe_paragraphs(text: str, global_mode: bool = False) -> str:
    """Remove repeated paragraphs/blocks (e.g. nested DOM merged twice).

    代码块（```...```）被视为原子块整体去重，不会被内部空行切碎，
    从而避免开/闭围栏错位导致正文被吞入代码块。

    global_mode: 整篇去重（如某站把同一篇文章正文整体重复渲染多遍）。
      除普通段落级去重外，还把「相同标题(heading)」与更短的文本块也纳入去重，
      以彻底消除整段重复。仅对确有必要站点开启（见平台规则 dedupe_global）。
    """
    if not text or not text.strip():
        return text

    raw_blocks = _split_blocks_code_aware(text)
    seen: List[str] = []
    seen_headings: set = set()
    min_len = 4 if global_mode else 16
    kept: List[str] = []

    for block in raw_blocks:
        if block == "":
            if kept and kept[-1] != "":
                kept.append("")
            continue
        b = block.strip()
        if not b:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        # global 模式下：完全相同标题（如整篇重复出现的文章标题 H1）也去重
        if global_mode:
            hm = _HEADING.match(b)
            if hm:
                hk = _norm_compare(hm.group(2))
                if hk and hk in seen_headings:
                    continue
                if hk:
                    seen_headings.add(hk)
        if _is_duplicate_block(b, seen, min_len=min_len):
            continue
        n = _norm_compare(b)
        if len(n) >= min_len:
            seen.append(n)
        if kept and kept[-1] != "":
            kept.append("")
        kept.append(b)

    text2 = "\n".join(kept).strip()

    # 连续完全相同行（华尔街见闻等）——跳过代码块内部
    lines = text2.split("\n")
    out_lines: List[str] = []
    prev_line_norm = ""
    in_code = False
    for line in lines:
        if line.strip().startswith("```"):
            in_code = not in_code
            out_lines.append(line.rstrip())
            prev_line_norm = ""
            continue
        if in_code:
            out_lines.append(line.rstrip())
            prev_line_norm = ""
            continue
        ln = _norm_compare(line)
        if ln and len(ln) >= 24 and ln == prev_line_norm:
            continue
        out_lines.append(line.rstrip())
        prev_line_norm = ln if len(ln) >= 24 else prev_line_norm

    while out_lines and not out_lines[-1].strip():
        out_lines.pop()

    return "\n".join(out_lines).strip()


def prepend_hot_summary(markdown: str, summary: str, title: str = "") -> str:
    """Prepend hot-list summary as blockquote when not already in body."""
    md = (markdown or "").strip()
    s = (summary or "").strip()
    if not s or len(s) < 6:
        return md
    title_n = re.sub(r"\s+", " ", (title or "").strip())
    if title_n and s == title_n:
        return md
    probe = md[: min(len(md), max(len(s) * 2, 500))]
    if s in probe or (len(s) >= 20 and s[:20] in probe):
        return md
    lead = f"> **摘要**：{s}\n\n---\n\n"
    return lead + md


def _split_glued_images(line: str) -> List[str]:
    """Split a line where images are glued to text/other images into separate blocks.

    e.g. `![a](x)![b](y)南方都市报...` -> ['![a](x)', '![b](y)', '南方都市报...']

    注意：仅去掉行尾空白，保留行首缩进（代码块/列表缩进不能丢）。
    """
    s = line.rstrip()
    if not s:
        return [""]
    segs: List[str] = []
    last = 0
    for m in _IMG_TOKEN.finditer(s):
        pre = s[last : m.start()]
        if pre.strip():
            segs.append(pre)
        segs.append(m.group(0))
        last = m.end()
    tail = s[last:]
    if tail.strip():
        segs.append(tail)
    return segs if segs else [s]


# 常见代码语言标识（用于识别 crawl4ai 错误放到代码首行的语言标签）
_KNOWN_LANGS = {
    "text",
    "plaintext",
    "txt",
    "bash",
    "sh",
    "shell",
    "zsh",
    "powershell",
    "cmd",
    "batch",
    "python",
    "py",
    "python3",
    "ipython",
    "ruby",
    "rb",
    "perl",
    "php",
    "go",
    "rust",
    "rs",
    "javascript",
    "js",
    "typescript",
    "ts",
    "jsx",
    "tsx",
    "node",
    "nodejs",
    "java",
    "kotlin",
    "scala",
    "c",
    "cpp",
    "c++",
    "cc",
    "csharp",
    "cs",
    "objectivec",
    "swift",
    "html",
    "xml",
    "vue",
    "svelte",
    "css",
    "scss",
    "less",
    "json",
    "yaml",
    "yml",
    "toml",
    "ini",
    "cfg",
    "conf",
    "properties",
    "sql",
    "mysql",
    "postgresql",
    "sqlite",
    "mongodb",
    "redis",
    "markdown",
    "md",
    "latex",
    "tex",
    "dockerfile",
    "docker",
    "makefile",
    "cmake",
    "gradle",
    "protobuf",
    "graphql",
    "r",
    "matlab",
    "lua",
    "dart",
    "groovy",
    "vim",
    "diff",
    "patch",
    "git",
    "http",
    "nginx",
    "apache",
    "go-mod",
    "go.sum",
    "env",
}


def _is_code_lang_hint(s: str) -> bool:
    """判断一行是否像代码语言标识（被错误地放在代码块首行）。"""
    if not s or len(s) > 20:
        return False
    if not re.match(r"^[A-Za-z0-9_+#.\-]{1,20}$", s):
        return False
    return s.lower() in _KNOWN_LANGS


# 代码块内偶尔夹带的 UI 文案（来自「复制代码 / 代码解读」等按钮），需剔除
_CODE_UI_NOISE = {
    "代码解读",
    "复制代码",
    "复制",
    "运行代码",
    "展开",
    "收起",
    "run",
    "copy",
    "copy code",
}


def _is_code_ui_noise(s: str) -> bool:
    if not s:
        return False
    t = s.strip().lower()
    return t in _CODE_UI_NOISE


def normalize_markdown(
    text: str,
    title: Optional[str] = None,
    section_labels: Optional[Iterable[str]] = None,
) -> str:
    """
    Standardize headings, paragraph breaks, lists, and images.

    section_labels: 平台级扩展栏目词（来自 platform_rules 的 markdown_post.section_labels），
    仅对该平台生效，与全局高置信栏目词合并后用于识别频道小标题。
    """
    if not text or not text.strip():
        return text

    lines = text.replace("\r\n", "\n").split("\n")
    section_label_re = _build_section_label_re(section_labels)
    out: List[str] = []
    in_code = False
    first_heading_done = False
    code_buf: List[str] = []
    code_fence = "```"

    def _flush_code_buf() -> None:
        nonlocal code_buf, code_fence
        if not code_buf:
            code_fence = "```"
            return
        # 上提代码首行被错误放置的语言标识（如 crawl4ai 把 ```yaml 拆成 ``` + 首行 yaml）
        fence = code_fence
        buf = list(code_buf)
        if fence.rstrip("`").strip() == "":
            for i, l in enumerate(buf):
                if l.strip():
                    if _is_code_lang_hint(l.strip()):
                        fence = "```" + l.strip()
                        buf = buf[i + 1 :]
                    break
        # 过滤代码块内偶发的 UI 文案行（「复制代码 / 代码解读」等）
        body_lines = [l for l in buf if not _is_code_ui_noise(l.strip())]
        body = "\n".join(body_lines)  # 保留原始缩进，不 strip
        code_buf = []
        code_fence = "```"
        if not body.strip():
            return
        if out and out[-1] != "":
            out.append("")
        out.append(fence)
        out.append(body)
        out.append("```")
        out.append("")

    blocks: List[str] = []
    for raw in lines:
        blocks.extend(_split_glued_images(raw.rstrip()))

    for raw in blocks:
        line = raw.rstrip()
        if line.strip().startswith("```"):
            if in_code:
                in_code = False
                _flush_code_buf()
            else:
                if out and out[-1] != "":
                    out.append("")
                in_code = True
                code_fence = line.strip()  # 记录开围栏（含语言，如 ```python）
            continue
        if in_code:
            code_buf.append(line)  # 保留原始缩进
            continue

        stripped = line.strip()
        if not stripped:
            # 段首加粗引导词（`**Xxx：**`）后面不要插空行，让其紧贴下一段，
            # 以便下一段处理时能与引导词续行合并（保留原文内联格式）
            if out and out[-1] != "" and not _BOLD_LEAD_RE.match(out[-1]):
                out.append("")
            continue

        # 栏目标签：财联社等「行业新闻 / 宏观新闻 / 公司新闻…」常被排版工具渲染为
        # 普通段落。归一化阶段把它升级为 ## heading，避免后续被当作正文续行合并，
        # 也使渲染期 remarkSectionLabel 有结构可识别（双保险）。
        sm = section_label_re.match(stripped)
        if sm and len(stripped) <= 12:
            if out and out[-1] != "":
                out.append("")
            out.append("## " + stripped)
            continue

        hm = _HEADING.match(stripped)
        if hm:
            level = len(hm.group(1))
            body = hm.group(2).strip()
            if not first_heading_done and title:
                t_norm = re.sub(r"\s+", " ", title.strip())
                if body == t_norm or t_norm in body:
                    level = 1
                first_heading_done = True
            if level > 4:
                level = 4
            # 合并「纯序号标题」与紧随其后的真实标题（腾讯新闻 ## 1 + ## 标题）
            if out and _HEADING.match(out[-1] or ""):
                prev_body = _HEADING.match(out[-1]).group(2).strip()
                if _SECTION_NUMBER.match(prev_body):
                    out[-1] = "#" * level + " " + prev_body + " " + body
                    continue
            if out and out[-1] != "":
                out.append("")
            out.append("#" * level + " " + body)
            continue

        im = _IMG.match(stripped)
        if im:
            alt, url = im.group(1).strip() or "配图", im.group(2).strip()
            if url.startswith("data:image") or (not _is_video_cover(alt) and _JUNK_IMG_ALT.search(alt)) or (not _is_video_cover(alt) and _DECOR_IMG_URL.search(url)):
                continue
            if out and out[-1] != "":
                out.append("")
            out.append(f"![{alt}]({url})")
            out.append("")
            continue

        lm = _LINK_ONLY.match(stripped)
        if lm and len(lm.group(1)) > 4:
            if out and out[-1] != "":
                out.append("")
            out.append(stripped)
            continue

        if _LIST_BULLET.match(line):
            if out and out[-1] != "" and not _LIST_BULLET.match(out[-1]):
                out.append("")
            out.append(line)
            continue

        # 续行判断：上一行不以句末标点/标题/列表/图片结束，且较短
        # → 视为被硬换行截断的同一段，并入上一段；否则另起一段。
        prev = out[-1] if out else ""
        prev_stripped = prev.strip() if prev else ""
        # 用剥离 markdown 行内标记（* _ ` ~）后的纯文本判断末尾标点，
        # 避免加粗 `**` 标记干扰（如 `**丞相：**` 末字符是 `*` 而非冒号）
        prev_plain = _INLINE_MARK_STRIP.sub("", prev_stripped)
        prev_ends_punct = bool(prev_plain) and bool(re.search(r"[。！？；：.!?…]\s*$", prev_plain))
        # 上一行以栏尾词结尾（关注/赞/收藏等）→ 视为独立行，不与下一行合并
        prev_ends_chrome = prev_plain.endswith(("关注", "赞", "收藏", "分享", "评论", "举报"))
        prev_is_struct = bool(prev_stripped) and (_HEADING.match(prev_stripped) or _LIST_BULLET.match(prev_stripped) or _IMG.match(prev_stripped) or prev_stripped.startswith(">"))
        # 段首加粗引导词（`**Xxx：**`）：公众号/微信/新闻类原文里引导词与引语同段，
        # 强制与下一段合并，保留加粗标记与正文同段（修复原文内联格式）
        prev_is_bold_lead = bool(prev_stripped) and bool(_BOLD_LEAD_RE.match(prev_stripped))
        cur_ends_punct = bool(stripped) and bool(re.search(r"[。！？；：.!?…]\s*$", stripped))
        # 续行判断：
        #  (a) 上一行不以句末标点结束 → 被硬换行截断的同一段，并入；
        #  (b) 上一行虽以标点结束但很短(<60字) 且当前行也不以标点结束
        #      → 硬换行恰好落在句末的续行，仍并入；
        #  (c) 上一行是段首加粗引导词 → 无论下一段是否以标点结束，都并入。
        merge_continuation = (
            prev_stripped
            and (not prev_is_struct or prev_is_bold_lead)
            and not prev_ends_chrome
            and not stripped.startswith(">")
            and len(prev_stripped) < 200
            and (not prev_ends_punct or prev_is_bold_lead or (not cur_ends_punct and len(prev_stripped) < 60))
        )
        if merge_continuation:
            # 段首加粗引导词 `**Xxx：**` 与正文合并：插入全角空格 \u3000 让 closing `**`
            # 与正文中文字符之间有标点/空白边界（GFM flanking delimiter 规则），
            # 否则 markdown 解析器会拒绝识别加粗闭合，渲染成字面 `**...**` 文本
            if prev_is_bold_lead and stripped and not stripped.startswith((" ", "\u3000", "\n", ">")):
                out[-1] = prev_stripped + "\u3000" + stripped
            else:
                out[-1] = prev_stripped + stripped
        else:
            if out and out[-1] != "" and not _LIST_BULLET.match(out[-1] or ""):
                out.append("")
            out.append(stripped)

    if in_code:
        # 异常未闭合的代码块：强制 flush，避免末尾代码丢失
        in_code = False
        _flush_code_buf()

    result = "\n".join(out).strip()
    result = _MULTI_BLANK.sub("\n\n", result)
    return result
