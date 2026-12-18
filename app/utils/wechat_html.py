# coding=utf-8
"""微信正文处理工具（热点平台管线适配）。

提供：
- ``ENDING_MARKERS``：结束语触发词表（全纳入）。
- ``truncate_wechat_ending``：按结束语截断正文尾部（仅短块且段首/整段命中）。
- ``sanitize_keep_style``：安全净化 HTML，保留 color/text-align/font-weight 等内联样式。
- ``build_wechat_detail_body``：详情接口统一入口——优先读取热点平台（hot_content_bridge）
  抓取的保真正文，对热点平台尚未抓取的存量文章回退到 we-mp-rss 原始 content。

设计原则：不改动 we-mp-rss 爬虫；微信正文抓取/处理由热点平台负责。
"""
from __future__ import annotations

import logging
import re
from typing import List, Tuple

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# 结束语触发词（全纳入：署名/来源、推荐/延伸、互动/关注、易漏尾部）
# 强结束语：段首/整段命中即截断（这类词几乎只出现在文末，不受位置限制）。
STRONG_ENDING_MARKERS: Tuple[str, ...] = (
    # 推荐 / 延伸类
    "推荐视频", "推荐阅读", "往期回顾", "相关阅读", "阅读原文", "延伸阅读",
    # 互动 / 关注类
    "点赞", "在看", "分享", "收藏", "二维码", "扫码关注", "关注我们",
    # 微信文末点赞引导（固定结尾，几乎只出现在文末）
    "觉得好看", "好看，请点这里", "请点这里", "点击这里", "点击此处",
    # 易漏尾部 / 声明类
    "长按识别", "原标题", "刊载", "免责声明", "责任编辑", "特别声明", "版权声明",
    "转载请注明", "转载声明", "识别二维码", "值班编辑", "图片编辑", "微信编辑", "本期编辑",
    # 综合来源：几乎只出现在文末的「综合来源：xxx」长行，归为强标记，
    # 这样即便其后夹着广告块（非标记）也能借「锚点到文末」一并移除。
    "综合来源",
)
# 弱结束语：可能出现在正文中（如"来源：本文综合""编辑：张三"），需落在文末后段才截断。
WEAK_ENDING_MARKERS: Tuple[str, ...] = (
    "来源", "编辑", "责编", "校对", "作者", "出品", "声明",
    "撰文", "供稿", "监制", "题图", "头图",
)
# 全量词表（供测试/前端对齐参考）
ENDING_MARKERS: Tuple[str, ...] = STRONG_ENDING_MARKERS + WEAK_ENDING_MARKERS

# 块级标签：用于定位结束语所在块
_BLOCK_TAGS = (
    "p", "div", "section", "blockquote", "li", "h1", "h2", "h3",
    "h4", "h5", "h6", "article", "header", "footer", "aside", "main",
)

# 文末候选块最大长度：覆盖「综合来源：…」等长文末行（约 50 字），同时排除长正文段，避免误伤。
FOOTER_MAX_LEN = 80
# 兼容旧调用签名
DEFAULT_MAX_TAIL_LEN = FOOTER_MAX_LEN
WEAK_MAX_TAIL_LEN = 20  # 保留常量，新逻辑统一用 FOOTER_MAX_LEN

# 记者署名/签名：XX记者：XXX（带冒号，几乎只出现在文末，是最稳的"记者"结束锚点）
# 限定 0-20 字前缀（出版号/栏目）+「记者」+ 全/半角冒号 + 2-10 字姓名（如 2-4 字中文名）。
# 该正则必须相对严格，避免正文里"记者发现""记者获悉"等被误判。
_REPORTER_SIGNATURE_RE = re.compile(
    r"^[^\n]{0,20}记者\s*[：:]\s*[一-龥·\s]{2,10}\s*$"
)


def _is_ending_text(text: str) -> bool:
    """结束语句判定（严格度 A，用于文末连续块扫描）。

    - 强结束语（推荐阅读/综合来源/免责声明等几乎只出现在文末）：不受长度限制，
      整段等于或段首开头命中即视为文末块；
    - 弱结束语（来源/编辑等正文也可能出现者）：限制短块（长度<=FOOTER_MAX_LEN），
      避免正文中长段落以这些词开头被误判。
    """
    text = (text or "").strip()
    if not text:
        return False
    for marker in STRONG_ENDING_MARKERS:
        if text == marker or text.startswith(marker):
            return True
    if len(text) > FOOTER_MAX_LEN:
        return False
    for marker in WEAK_ENDING_MARKERS:
        if text == marker or text.startswith(marker):
            return True
    return False


def _is_weak_ending_text(text: str) -> bool:
    """仅命中弱结束语（来源/编辑等易在正文出现者）的判定，用于位置守卫。"""
    text = (text or "").strip()
    if not text or len(text) > FOOTER_MAX_LEN:
        return False
    for marker in WEAK_ENDING_MARKERS:
        if text == marker or text.startswith(marker):
            return True
    return False


def _strip_signature_footer(body) -> bool:
    """按"记者签名"模式清理文末嵌套结构中的 banner/引导。

    背景：微信正文常以「半月谈记者：杨思琪」等署名收尾，签名文本与后续 banner
    （订阅二维码/广告）**共处于同一个外层 <section> 之中**——签名是一个 <span>，
    banner 是同层紧跟的另一个 <section>。现有 leaf-block 算法看不到这个外层容器，
    而 banner 并不是独立叶子块，因此签名后的整段促销内容留到了正文里。

    策略：
    - 反向遍历 body 的所有块，只在文档后段（位置守卫）考虑签名模式；
    - 命中后，在该块**直接子节点**中找最后一个匹配签名的子节点；
    - 移除该子节点之后的所有同级内容（banner/嵌套 section），并移除该块在 DOM
      中的同级后续兄弟块（兜底处理可能挂在签名块后面的额外空 section）。
    """
    blocks = body.find_all(_BLOCK_TAGS)
    n = len(blocks)
    if n <= 0:
        return False
    # 反向找「最后」一个匹配签名的块来作为签名 wrapper：从末端向前遍历，
    # 命中后即处理并返回；正文中的"XX记者：XXX"若非末位，也会因位置在 wrapper 之前被自动跳过。
    for i in range(n - 1, -1, -1):
        block = blocks[i]
        text = block.get_text(strip=True)
        if not text or not _REPORTER_SIGNATURE_RE.search(text):
            continue
        children = list(block.children)
        sig_child_idx = -1
        for j in range(len(children) - 1, -1, -1):
            child = children[j]
            if not hasattr(child, "get_text"):
                continue
            child_text = child.get_text(strip=True)
            if child_text and _REPORTER_SIGNATURE_RE.search(child_text):
                sig_child_idx = j
                break
        if sig_child_idx < 0:
            continue
        # 1) 移除签名子节点之后的所有同级内容（banner / 嵌套 section / 提示行）
        subsequent = children[sig_child_idx + 1:]
        removed = False
        for child in subsequent:
            if hasattr(child, "decompose"):
                child.decompose()
                removed = True
        if not removed:
            # 命中块没有真正可移除的元素（只有空白文本），不再向后回溯
            # ——wrapper 命中后整段空说明该块不是签名 wrapper（签名应紧跟 banner）
            return False
        # 2) 兜底：移除该块在 DOM 中同级后续兄弟块（避免签名块后面还挂空 section）
        parent = block.parent
        if parent is not None:
            try:
                idx = list(parent.children).index(block)
            except ValueError:
                idx = -1
            if idx >= 0:
                for sibling in list(parent.children)[idx + 1:]:
                    if hasattr(sibling, "decompose"):
                        sibling.decompose()
        return True
    return False


def _is_block_image_only(block) -> bool:
    """判断块是否「仅含图片/视频等媒体、无实质文字」（用于识别文末广告 banner）。

    容错：块内若有任何非空白文字（>1 字符，排除纯标点/空白）则不算纯图片块，
    避免把「图说/配图说明」误判为广告而保留下来。
    """
    if block is None:
        return False
    # 含文字（去掉空白后还有内容）则不是纯图片块
    text = block.get_text(strip=True)
    if text:
        return False
    # 必须至少含一个 img/figure/video，否则视为空块（由调用方另行处理）
    return bool(block.find(["img", "figure", "video"]))


def _is_trailing_removable(block) -> bool:
    """文末清扫判据：纯图片广告块，或空块（无文字无图片，如 `<p><span><br/></span></p>`
    这类尾部占位结构）。两者都属于应随文末一并清掉的垃圾尾部。

    空块必须也纳入移除，否则尾部以空块结尾时，从文末向前清扫会在第一个空块处
    提前 break，导致其前真正的图片广告 banner 漏清。
    """
    if block is None:
        return False
    if block.get_text(strip=True):
        return False
    return True  # 空块或仅图片块均视为可移除的尾部垃圾


def _strip_trailing_image_banners(body, from_index: int = None) -> bool:
    """从文末向前移除「仅含图片、无文字」的尾部广告块（以及空占位块），直到遇到含文字正文块。

    策略：
    - 仅取叶子块（不含其它块级标签），与 truncate_wechat_ending 一致；
    - 从最后一个块向前扫描：若块是「纯图片块或空块」则移除，遇到第一个含文字块即停止；
    - 这样仅清掉文末连续的图片广告 banner，文中插图（前后均有正文）不会被扫到尾部。
    - from_index：仅当提供时，尾部清扫被限制在 [from_index, 末尾] 范围内（含 from_index 自身），
      不再越过 from_index 向前误删其前的正文图（如锚点前紧贴的表格图）。用于 truncate 6b 步
      只清结束语锚点之后的尾部广告，保护锚点之前的正文配图。
    返回是否发生了移除。
    """
    if body is None:
        return False
    all_blocks = body.find_all(_BLOCK_TAGS)
    blocks = [b for b in all_blocks if not b.find(_BLOCK_TAGS)]
    n = len(blocks)
    if from_index is not None:
        start = max(0, min(from_index, n - 1))
    else:
        start = 0
    removed = False
    # 从尾部向前：连续纯图片块/空块才移除；越界到 start 之前即停止
    for i in range(n - 1, start - 1, -1):
        if _is_trailing_removable(blocks[i]):
            blocks[i].decompose()
            removed = True
        else:
            # 遇到含文字块即停止（其前的纯图片块属于正文配图上下文，保留）
            break
    return removed


def _strip_leading_image_banners(body) -> bool:
    """移除文档开头的连续纯图片广告块/空占位块，遇到第一个含文字块即停止。

    仅清「文章最开头」的广告图（如公众号头图广告），避免误删文中插图
    （插图前后均有正文，不会落在文档开头连续区）。
    """
    if body is None:
        return False
    all_blocks = body.find_all(_BLOCK_TAGS)
    blocks = [b for b in all_blocks if not b.find(_BLOCK_TAGS)]
    n = len(blocks)
    removed = False
    for i in range(n):
        if _is_trailing_removable(blocks[i]):
            blocks[i].decompose()
            removed = True
        else:
            break
    return removed


def _strip_trailing_bare_imgs(body) -> bool:
    """移除紧贴文末、未被块级标签包裹的裸露 <img>（广告图常直接挂在容器下）。

    从最内层内容末尾向前：反复检查「容器最后一个子节点」是否为裸露 img（或仅含
    空白），是则移除，直到遇到含文字的块/节点为止，避免误删正文。兼容无 <body>
    包裹、内容直接位于外层 <div> 的情形（递归到最深的末尾 img）。
    """
    if body is None:
        return False
    removed = False
    while True:
        kids = [c for c in body.children]
        if not kids:
            break
        last = kids[-1]
        if getattr(last, "name", None) == "img":
            last.decompose()
            removed = True
        elif isinstance(last, str):
            if last.strip():
                break
            # 纯空白文本节点，移除后继续向前看
            last.extract()
        else:
            # 非 img 标签：向下递归到其最内层末尾（处理外层 div 包裹裸露 img 的情形），
            # 无论该标签是否含文字，都向其最后一个子节点深入，直到命中裸露 img/空白或末端块。
            inner = [c for c in last.children]
            if inner:
                body = last
                continue
            break
    return removed


def _strip_images_between_ending_and_body(blocks, m: int) -> bool:
    """移除锚点 m（结束语块）之后、下一个含文字正文块之前的所有图片块。

    用于异常布局守卫：结束语与正文之间夹着的广告图（如「点击这里」引导后、
    「要闻」前的品牌 banner）。从 m+1 向后扫描，遇到含文字块即停止，其间
    的纯图片块（块级或裸露 img 直接子）全部移除；不含文字的空块一并移除。
    """
    if m < 0 or m + 1 >= len(blocks):
        return False
    removed = False
    for i in range(m + 1, len(blocks)):
        blk = blocks[i]
        if blk.get_text(strip=True):
            # 遇到下一个正文块，停止
            break
        # 纯图片块或空块：移除
        if blk.find(["img", "figure", "video"]) or not blk.get_text(strip=True):
            blk.decompose()
            removed = True
    return removed


def truncate_wechat_ending(html: str, max_tail_len: int = DEFAULT_MAX_TAIL_LEN) -> str:
    """按结束语词表截断微信正文尾部，完整保留此前全部格式与结构。

    策略（严格度 A 改进版）：
    - 取 body 内所有块级元素，从文末向前找「最近的结束语标记块」M 作为锚点
      （兼容文末块文本嵌套在 <span> 内，用 get_text 取全文本）；
    - **位置守卫**：若 M 仅命中*弱*结束语（来源/编辑等正文也可能出现者），
      仅当 M 落在文档后段（索引 >= 块数/2）才截断，避免正文中部以这些词开头的
      段落被误删；强结束语（推荐阅读/综合来源/二维码等）几乎只出现在文末，不受限制；
    - 以 M 为锚点向前（朝文首）扩展，吸收其前的连续文末块（综合来源/编辑等）；
    - 移除从锚点（含）到文末的全部块（覆盖 M 之后的广告/引导等尾部），正文结构/样式
      完全保留；多次迭代以处理跨父级的级联尾部。
    """
    if not html or not html.strip():
        return html
    soup = BeautifulSoup(html, "html.parser")
    for _ in range(5):
        body = soup.body or soup
        # 仅取「叶子块」（不再包含其它块级标签），既排除外层 <div>/<section> 容器
        # 对索引的干扰，又能兼容文末文本嵌套在 <span> 内的真实结构。
        all_blocks = body.find_all(_BLOCK_TAGS)
        blocks = [b for b in all_blocks if not b.find(_BLOCK_TAGS)]
        n = len(blocks)
        # 1) 从文末向前找最近的结束语标记块 M（锚点）
        m = None
        for i in range(n - 1, -1, -1):
            if _is_ending_text(blocks[i].get_text(strip=True)):
                m = i
                break
        if m is None:
            # 1b) 兜底：处理"记者签名"嵌套结构（签名 span 与 banner 共享同一外层 section）
            if _strip_signature_footer(body):
                continue
            # 1c) 无结束语锚点时，仍尝试清理纯图片广告 banner（前导/尾部），
            #     使无署名/无来源行的文章也能去掉首尾品牌图广告。
            changed = _strip_trailing_image_banners(body)
            changed = _strip_trailing_bare_imgs(body) or changed
            changed = _strip_leading_image_banners(body) or changed
            if not changed:
                break
            continue
        # 2) 锚点之后的实质正文块数（用于位置守卫与异常布局守卫判定）
        tail_text_blocks = sum(
            1 for i in range(m + 1, n) if blocks[i].get_text(strip=True)
        )
        # 3) 位置守卫：弱结束语锚点若落在文章靠前段、且其后仍存在实质正文，
        #    视为正文内引用（如「来源：本文综合…」开头/中段段落），不截断；
        #    仅当锚点偏前且其后无正文（只有图片广告）时才仍截断。
        if (
            _is_weak_ending_text(blocks[m].get_text(strip=True))
            and m < n / 2
            and tail_text_blocks >= 1
        ):
            break
        # 4) 异常布局守卫：结束语锚点之后仍存在大量含文字正文块（如新闻早班车
        #    「要闻」段落排在广告/banner 之后），说明结束语并非真正的文末，硬截断
        #    会误删有用正文。此时放弃行截断，仅清扫广告图片 banner：
        #    a) 锚点 m 之后、下一个含文字正文块之前的所有图片块（夹在结束语与正文间的广告）；
        #    b) 文末连续纯图片块（尾部 banner）；c) 前导纯图片块。
        if tail_text_blocks >= 3:
            changed = _strip_images_between_ending_and_body(blocks, m)
            changed = _strip_trailing_image_banners(body) or changed
            changed = _strip_trailing_bare_imgs(body) or changed
            changed = _strip_leading_image_banners(body) or changed
            if not changed:
                break
            continue
        # 5) 以 M 为锚点向前扩展，吸收其前的连续文末块（综合来源/编辑等）
        #    媒体守卫：只吞「无文字且无图片/图表/视频」的真空格块，遇到含媒体内容
        #    （如正文表格图）的块立即停止，避免误删正文图片。
        cut = m
        for i in range(m - 1, -1, -1):
            t = blocks[i].get_text(strip=True)
            has_media = bool(blocks[i].find(["img", "figure", "video", "iframe", "embed"]))
            if _is_ending_text(t) or (not t and not has_media):
                cut = i
            else:
                break
        # 6) 锚点 m 之后可能残留「纯图片广告 banner」（无文字结束语，如品牌图），
        #     先在 decompose 前以 from_index=m+1 限定只清 m 之后的尾部广告，绝不越过
        #     m 向前误删其前的正文配图（如紧贴标题的表格图）。同理清理 m 之后裸露 img。
        _strip_trailing_image_banners(body, from_index=m + 1)
        _strip_trailing_bare_imgs(body)
        # 6b) 逆序分解 cut..末尾，避免父块先于子块移除导致引用失效
        for b in blocks[cut:][::-1]:
            b.decompose()
        # 6c) 锚点之前若紧跟连续纯图片广告块（广告在正文前场景），一并上溯移除。
        _strip_leading_image_banners(body)
        # 截断已完成（已移除 cut..末尾，父级容器随之消失），跳出循环。
        # 否则二次迭代会找不到结束语锚点而走兜底无界尾部扫，把锚点前紧邻的正文
        # 配图（如表格图）误判为尾部广告删掉。
        break
    return str(soup)


_UNSAFE_TAGS = ("script", "iframe", "link", "meta", "svg", "math")
_EVENT_ATTR_RE = re.compile(r"^on", re.IGNORECASE)
_UNSAFE_URI_RE = re.compile(r"^\s*(javascript|vbscript|data:text/html)",
                             re.IGNORECASE)


def sanitize_keep_style(html: str) -> str:
    """安全净化 HTML，保留内联样式（color/text-align/font-weight 等）。

    移除：script/style/iframe/link/meta/svg/math 块、on* 事件属性、危险协议链接
    （javascript:/vbscript:/data:text/html）、style 中的 display:none/position/外部
    url() 引用。保留 span/div/font/section/center 及 color 等安全样式。
    微信表情图常用 data-src，补偿到 src 以保证渲染。
    """
    if not html or not html.strip():
        return html
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup.find_all(_UNSAFE_TAGS):
        tag.decompose()

    for tag in soup.find_all(True):
        # 移除事件属性
        for attr in [k for k in tag.attrs if _EVENT_ATTR_RE.match(k)]:
            del tag.attrs[attr]
        # 移除危险协议链接
        for attr in ("href", "src"):
            val = tag.attrs.get(attr)
            if isinstance(val, str) and _UNSAFE_URI_RE.match(val):
                del tag.attrs[attr]
        # 微信表情/图片常用 data-src，补偿到 src；并加 no-referrer 以绕过微信 referer 防盗链
        if tag.name == "img":
            src = tag.attrs.get("src")
            data_src = tag.attrs.get("data-src") or tag.attrs.get("data-srcset")
            if not src and data_src:
                tag.attrs["src"] = data_src
            # 补偿完成后统一清理微信懒加载占位属性，避免冗余/被前端白名单丢弃
            tag.attrs.pop("data-src", None)
            tag.attrs.pop("data-srcset", None)
            # 无 src 且无 data-src 的空图（微信占位/裂图）直接移除，避免浏览器显示破图
            if not tag.attrs.get("src"):
                tag.decompose()
                continue
            tag.attrs["referrerpolicy"] = "no-referrer"
        # 清理 style 中的隐藏/危险声明
        style = tag.attrs.get("style")
        if isinstance(style, str):
            cleaned = _clean_style(style)
            if cleaned:
                tag.attrs["style"] = cleaned
            else:
                del tag.attrs["style"]
    # 保留 <style> 样式块（承载 class 布局），仅剥离危险声明
    for style_tag in soup.find_all("style"):
        css = style_tag.get_text()
        cleaned = _clean_css(css)
        style_tag.clear()
        if cleaned:
            style_tag.append(cleaned)
    return str(soup)


def _clean_style(style: str) -> str:
    """保留安全布局/排版声明，删除 display:none、position 与外部 url() 引用。

    微信公众号正文大量使用 width/height/margin/padding/border/float 等布局属性，
    为「完整保留原本格式」一并保留；仅剔除对渲染无益或危险的声明。
    """
    allowed_prefixes = (
        "color", "text-align", "font-weight", "font-size", "font-style",
        "line-height", "background", "background-color", "text-decoration",
        "letter-spacing", "white-space", "width", "height", "max-width",
        "min-width", "margin", "padding", "border", "float", "vertical-align",
        "display", "box-sizing", "overflow", "text-indent", "word-spacing",
        "font-family",
    )
    keep = []
    for decl in style.split(";"):
        decl = decl.strip()
        if not decl:
            continue
        low = decl.lower()
        if low.startswith("display") and "none" in low:
            continue
        if low.startswith("position"):
            continue
        # 形如 url( / url ( / URL( 均拦截外部资源引用
        if re.search(r"url\s*\(", low):
            continue
        if any(low.startswith(p) for p in allowed_prefixes):
            keep.append(decl)
    return "; ".join(keep)


def _clean_css(css: str) -> str:
    """清理 <style> 块内容：移除 @import / expression() / javascript: / 外部 url() 引用。"""
    if not css:
        return ""
    css = re.sub(r"@import[^;]+;?", "", css, flags=re.I)
    css = re.sub(r"expression\s*\([^)]*\)", "", css, flags=re.I)
    css = re.sub(r"javascript\s*:", "", css, flags=re.I)
    css = re.sub(r"url\s*\([^)]*\)", "", css, flags=re.I)
    return css


def build_wechat_detail_body(
    url_norm: str,
    fallback_html: str,
    max_tail_len: int = DEFAULT_MAX_TAIL_LEN,
    keep_ending: bool = False,
    _prefilled_html: str = "",
) -> str:
    """构造微信公众号详情页的「保留原始格式、净化后的 HTML」。

    策略：对微信公众号文章**完整保留其原始 HTML 格式**（结构、内联样式、布局），
    仅做安全净化（去除 script/iframe/on* 事件/危险协议，并保留 style 样式块与
    class 布局、保留图片与微信表情）。

    截断开关：
    - ``keep_ending=False``（默认）：维持历史行为——按结束语词表过滤文末
      （综合来源/编辑/推荐视频等尾部块），保留正文结构。优先从热点平台
      （hot_content_bridge）按 url_norm 读取抓取的微信正文；未命中时回退
      we-mp-rss 原始 content。
    - ``keep_ending=True``：使用 we 平台（we-mp-rss）自身爬取的正文能力，直接以
      ``fallback_html``（we-mp-rss 原始 content）为唯一数据源做安全净化，**不截断
      文末**。热点平台展示时即走此路径，避免 ``truncate_wechat_ending`` 误砍正文
      （如正文文字块命中"来源/编辑/声明"等词导致只剩图片的现象）。

    ``_prefilled_html``：调用方已从热点库读取到的原始正文 HTML（还原哨兵前）。
    传入后跳过库二次查询，直接净化 + 文末截断，便于 ``keep_ending=False`` 热路径
    在 we-mp-rss 离线时复用热点库已落地正文。

    Args:
        url_norm: 文章归一化 URL（keep_ending=False 时用于热点库优先读取）。
        fallback_html: we-mp-rss 爬取到的原始正文 HTML（we 平台自身爬取能力来源）。
        max_tail_len: 文末尾部长度阈值（仅 keep_ending=False 生效）。
        keep_ending: True 时跳过文末截断，直接用 we 平台爬取的正文净化展示。
        _prefilled_html: 已取出的热点库原始正文 HTML（避免重复查询）。
    """
    # we 平台自身爬取正文能力：直接用 we-mp-rss 原始 content 做安全净化展示，
    # 不再经过热点库二次截断，保证热点平台展示的就是 we 平台爬到的完整原文。
    if keep_ending:
        src = _prefilled_html or fallback_html
        if not src or not src.strip():
            return ""
        return sanitize_keep_style(src)

    # 「原 HTML 优先」路线：调用方传入了 we-mp-rss 抓取的**原始 HTML** 时，直接以它为
    # 展示主源做 HTML 级广告清扫 + 净化，最大程度还原公众号原样。热点库 markdown 是
    # crawl4ai 重排产物（会打乱原始顺序），仅作为 we-mp-rss 无正文时的兜底，不再优先。
    if fallback_html and fallback_html.strip():
        return sanitize_keep_style(truncate_wechat_ending(fallback_html))

    if _prefilled_html and _prefilled_html.strip():
        # 调用方已提供热点库正文（含哨兵 token），直接还原 + 净化 + 过滤文末
        from hot_content_bridge.wechat_body import restore_wechat_sentinels_html

        return sanitize_keep_style(
            truncate_wechat_ending(restore_wechat_sentinels_html(_prefilled_html))
        )

    if url_norm:
        try:
            from hot_content_bridge.config import BridgeConfig
            from hot_content_bridge.wechat_body import restore_wechat_sentinels_html
            from app.integrations.trendradar_reader import TrendRadarReader

            cfg = BridgeConfig.load()
            reader = TrendRadarReader(cfg)
            res = reader.get_article_content(url_norm)
            md = res.get("markdown") if res else None
            if md and md.strip():
                # 还原哨兵 token → 安全净化 → 过滤文末，三位一体保真 + 去尾
                return sanitize_keep_style(
                    truncate_wechat_ending(restore_wechat_sentinels_html(md))
                )
        except Exception as exc:  # pragma: no cover - 网络/DB 异常时回退
            logger.warning("热点平台正文读取失败，回退 we-mp-rss: %s", exc)

    if not fallback_html or not fallback_html.strip():
        return ""
    # 回退：直接使用 we-mp-rss 原始正文，安全净化 + 过滤文末，完整保留格式
    return sanitize_keep_style(truncate_wechat_ending(fallback_html))
