# coding=utf-8
"""Post-process extracted Markdown: drop nav/footer/license noise; keep article images."""

from __future__ import annotations

import re
from typing import List, Optional, Set
from urllib.parse import urljoin, urlparse

from hot_content_bridge.platform_rules_loader import PlatformRule, get_rule, rule_for_article

# 残留 HTML 标签块（理论已被 DEFAULT_EXCLUDED_TAGS 剔除，这里兜底双保险）
_HTML_BLOCK = re.compile(r"<(script|style|noscript|svg|canvas)[^>]*>.*?</\1>", re.I | re.S)

# 泄漏进正文的脚本残行特征（如 `)('`、`!function(`、`<script` 残留等）。
# 仅命中这些「绝不出现在中文正文/正常代码块」的 JS 特征，避免误伤内容。
_SCRIPT_RESIDUE_RE = re.compile(
    r"\)\('|'\)$|^\(\'\)|!function\s*\(|;\(function|window\.__|document\.__"
    r"|<script|</script>|<style|</style>",
    re.I,
)

# Markdown 链接/图片引用：![alt](url) 或 [text](url)
_LINK_OR_IMG = re.compile(r"(!?\[[^\]]*\])\(\s*([^)\s]+)\s*\)")


def _absolutize_one(m: "re.Match", base_url: str) -> str:
    prefix, url = m.group(1), m.group(2).strip()
    if url.startswith(("http://", "https://", "data:", "mailto:", "#")):
        return m.group(0)
    try:
        return f"{prefix}({urljoin(base_url, url)})"
    except Exception:
        return m.group(0)


def absolutize_markdown_urls(text: str, base_url: Optional[str]) -> str:
    """将 Markdown 中相对路径的图片/链接改写为基于文章 URL 的绝对地址。

    修复 crawl4ai 默认不重写相对图址导致的「图片破图 / 位置错位」问题。
    """
    if not text or not base_url:
        return text
    try:
        if not urlparse(base_url).scheme:
            return text
    except Exception:
        return text
    text = _HTML_BLOCK.sub("", text)
    return _LINK_OR_IMG.sub(lambda m: _absolutize_one(m, base_url), text)

# 行内泄漏的裸 <img> 标签（crawl4ai 偶发未转成 markdown 的原图，常为 data: 破图）
_RAW_IMG = re.compile(r"<img\b[^>]*>", re.I)

# 其他裸 HTML 标签（保留标签内纯文本，crawl4ai 偶发把页面标签当正文吐出）
_RAW_TAG = re.compile(
    r"</?(?:a|span|div|p|br|hr|table|tbody|tr|td|th|ul|ol|li|section|article|"
    r"header|footer|nav|figure|figcaption|b|i|em|strong|small|sub|sup|font|center)\b[^>]*>",
    re.I,
)

# 泄漏进正文的 JS 字符串数组字面量：('a','b')  ('a','b')('c','d')  )('a','b')  )('a')('b')
# 来自博客站内搜索 / 多语言切换等内联脚本，被 crawl4ai 当正文抓出。
_JS_STR_ARRAY = re.compile(
    r"(?:\(\s*['\"][^'\"]*['\"]\s*(?:,\s*['\"][^'\"]*['\"]\s*)*\))+"
    r"|\)\(\s*['\"][^'\"]*['\"]\s*(?:,\s*['\"][^'\"]*['\"]\s*)*\)"
)
# 被截断 / 未闭合的 JS 残片：)('xxx  或行首 ('xxx
_STRAY_JS_FRAGMENT = re.compile(r"\)\('[^'\n]*|^\('[^'\n]*", re.M)
# 作为纯文本泄漏的 img 属性（如 `img src="data:image/png;base64,`）
_STRAY_IMG_ATTR = re.compile(r"img\s+src\s*=\s*['\"][^'\"]*['\"]", re.I)
# 其他内联 JS 残迹（应整段删除，避免误伤正文）
_INLINE_JS_TAIL = re.compile(
    r"!function\s*\(|;\s*\(function\s*\(|\(function\s*\(\)\s*\{|"
    r"window\.__[A-Za-z0-9_]+|document\.__[A-Za-z0-9_]+|"
    r"typeof\s+[A-Za-z_$][\w$]*\s*(?:===?|!==?)\s|var\s+_[A-Za-z0-9_]+\s*="
)
# 行内 data: URI 残留（截断的 base64 图，爬出来是垃圾）
_DATA_URI_INLINE = re.compile(
    r"data:(?:image|application)/[a-zA-Z0-9.+-]*(?:;base64)?[;,][^\s)\]]*", re.I
)
# JS 数组被吃掉括号后，残留的「引号串 + 逗号」独占一行的空壳（如 `,'阮一峰的网络日志 » 首页 » 档案',`）
_STRAY_QUOTE_LINE = re.compile(
    r"^\s*,?\s*'[^'\n]*'(?:\s*,\s*'[^'\n]*')*\s*,?\s*$"
)
# 只剩 `',` / `',` 这类纯标点空壳行
_STRAY_COMMA_LINE = re.compile(r"^\s*[',]+\s*$")


def _drop_stray_quote_lines(text: str) -> str:
    """删除仅由 JS 引号串/逗号构成的空壳行（合法正文不会命中）。"""
    out = []
    for line in text.split("\n"):
        if _STRAY_QUOTE_LINE.match(line) or _STRAY_COMMA_LINE.match(line):
            continue
        out.append(line)
    return "\n".join(out)


def _convert_or_drop_img(tag: str) -> str:
    """裸 <img> 标签：若 src 为真实图片地址则转成 markdown 图，否则丢弃（破图/data:）。"""
    m = re.search(r'src\s*=\s*["\']([^"\']+)["\']', tag, re.I)
    if not m:
        return ""
    src = m.group(1).strip()
    if src.lower().startswith("data:"):
        return ""
    if src.startswith(("http://", "https://")) or re.search(
        r"\.(jpg|jpeg|png|webp|gif|avif|bmp|svg)(\?|$|#)", src, re.I
    ):
        am = re.search(r'alt\s*=\s*["\']([^"\']*)["\']', tag, re.I)
        alt = am.group(1) if am else ""
        return f"![{alt}]({src})"
    return ""


def _scrub_inline_residue(text: str) -> str:
    """清除泄漏进正文的内联 JS / 裸 HTML 残迹（保留正常正文与 Markdown 图文）。

    处理 crawl4ai 把内联脚本 / 裸标签当正文抓出的典型产物：
      - `)('阮一峰的网络日志»首页»档案',阮一峰的网络日志 » 首页 » 档案)('SiteSearch ...')`
      - 裸 `<img src="data:image/png;base64,...">`（破图 / 错位根因）
    """
    if not text:
        return text
    text = _RAW_IMG.sub(lambda m: _convert_or_drop_img(m.group(0)), text)
    text = _RAW_TAG.sub("", text)
    text = _JS_STR_ARRAY.sub("", text)
    text = _STRAY_JS_FRAGMENT.sub("", text)
    text = _STRAY_IMG_ATTR.sub("", text)
    text = _INLINE_JS_TAIL.sub("", text)
    text = _DATA_URI_INLINE.sub("", text)
    # 删除 JS 数组被吃掉括号后残留的引号空壳行（如 `,'阮一峰的网络日志 » 首页 » 档案',` / `',`）
    text = _drop_stray_quote_lines(text)
    return text


# Line-level noise (Chinese portals + generic junk)
_BOILERPLATE_LINE = re.compile(
    r"(互联网新闻信息服务许可证|增值电信业务|经营许可证[:：]?|"
    r"报业有限公司|东方报业|"
    r"ICP备|ICP证|京ICP|沪ICP|粤ICP|苏ICP|浙ICP|"
    r"网安备|网信|违法和不良信息|举报邮箱|"
    r"Copyright\s*\(?[cC]|^版权所有\s*$|^免责声明\s*$|^隐私政策\s*$|^用户协议\s*$|"
    r"Cookie\s*政策|扫码关注|微信扫一扫|"
    r"更多精彩|^相关阅读|^推荐阅读|^热评|^评论区|^发表评论|"
    r"^上一篇|^下一篇|^返回首页|^网站地图|^关于我们|^联系我们|"
    r"^订阅\s*$|^推送\s*$|下载客户端|打开APP|"
    r"^\s*分享到\s*$|^\s*点赞\s*[\(（]\d+[\)）]|^\s*收藏\s*$|^反馈\s*$|无障碍|"
    r"责任编辑|图片编辑|澎湃新闻报料|未经授权不得转载|"
    r"我要举报|查看更多|开始答题|评论[\(（]\d+[\)）]|头条世界杯|"
    r"扫码关注|微信公众号|关注公众号|澎湃新闻|"
    r"听全文|字号|发表|^\+\d+$|"
    r"草根战球王|三部门：调整|疑似失窃|"
    r"新评论|回复|举报|\d+天前|用户\d+|interaction/image/|publish/interaction|"
    r"javascript:void|"
    r"thepaper\.cn/user_|/publish/interaction/image/|"
    r"^\d+小时前|^\d+分钟前|^\d+分钟前|^\d+天前|^\d+周前|^\d+月前|^\d+年前|"
    r"评论员|网友|读者留言)",
    re.I | re.M,
)

# Markdown list nav: * _要闻_  /  - _深度_  /  * 直播  /  * [_要闻_](url)
_NAV_BULLET = re.compile(
    r"^\s*[\*\-\+]\s+(\[?_([^_\n\]\(\)]{1,20})_\]?(\([^)]+\))?|([^_\n\*]{1,20}))\s*$"
)

# Standalone short nav labels (no bullet)
_NAV_PLAIN = re.compile(
    r"^(_)?(要闻|深度|直播|视频|时事|更多|首页|财经|体育|科技|思想|生活|问吧|"
    r"澎湃|24小时|World|China|国际|经济|科技|暖闻|澎湃号|智库|法治|上海|长三角|"
    r"一号专案|评论|收藏|分享|点赞|订阅|登录|无障碍)(_)?$"
)

# Image-only line
_IMG_LINE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")

# Decorative / chrome images (drop line only, not inline)
_DECOR_IMG_URL = re.compile(
    r"(wuzhangai|无障碍|logo|icon|avatar|qrcode|qr-code|qrc|二维码|"
    r"sprite|/ads/|/ad/|placeholder|blank\.gif|1x1|spacer|favicon|"
    r"澎湃|扫码|扫一扫|关注公众号|微信公众号|公众号|"
    r"wechat|weixin|ewm|erweima|share|social|follow|subscribe|"
    r"adsmind|newsapp_ls|200200|"
    r"morning|evening|daily|newsletter|早晚报|早报|晚报|晨报|"
    r"news-wrap|news-wrapper|news-container|column-list|column-item|"
    r"qr-image|qr-img|qr-box|qr-container|qrcode-box|qrcode-container|"
    r"qrcode-wrapper|qrcode-image|brand|brand-logo|app-logo|"
    r"defHeadNew|pp_report|logo_kuaixun|logo_rebang|logo_104x44|"
    r"logo_light|static/media/|/clt/img/|_next/static/|/tag/|/list_|/feedback|"
    r"label_sm_|yunaq\.com|certificate|/publish/interaction|interaction/image/|"
    r"feprod|ucms|cmpp|mcp|"
    r"京东|淘宝|天猫|拼多多|抖音|快手|小红书|唯品会|苏宁|国美|"
    r"考拉|网易严选|得物|蘑菇街|聚美优品|京东商城|淘宝特价|"
    r"天猫超市|拼多多百亿|京东自营|天猫国际|淘宝直播|京东直播|"
    r"点进立减|百亿补贴|大牌底价|限时特惠|超值优惠|好物推荐|"
    r"买一送一|满减活动|领券中心|红包|现金券|新人专享|"
    r"会员专享|积分兑换|购物车|我的订单|商品详情|商品列表|"
    r"商品推荐|商品广告|广告推荐|广告弹窗|广告横幅|广告位|"
    r"native_ad|nativeAd|ad_slot|ad_unit|ad_placement|ad_section|"
    r"ad_banner|ad_card|ad_widget|ad_module|ad_box|ad_iframe|"
    r"video|video-cover|video-poster|video-thumb|video-play|"
    r"video-icon|play-icon|play-btn|video-btn)"
    # 财联社静态资源 — 客服/二维码/下载/返回顶部/logo/AI icon 等都是浮窗图
    r"|/cailianWeb/"
    r"|/cailiaWeb/"  # 拼写变体
    r"|/images/site/cailian"
    r"|/20200601/image/(right-arrow|favicon|404|toTop|kefu|appLogo|jubao|jubaologo|xlCode|wxCode|downloadCode|footer-image|back-to-top)"
    r"|/static/media/"
    r"|^https?://www\.thepaper\.cn/_next/static/media/"
    r"|^https?://d\.ifengimg\.com/q100/"
    r"|^https?://x0\.ifengimg\.com/(ucms|feprod)/",
    re.I,
)

# Invalid image URLs that point to article pages instead of actual images
_INVALID_IMG_URL = re.compile(
    r"^https?://www\.thepaper\.cn/newsDetail_forward_\d+$|"
    r"^https?://news\.ifeng\.com/c/\w+$",
    re.I,
)

_JUNK_SHORT = re.compile(r"^[\s\-_|·•◆◇►▶\d\.]{0,12}$")

# © footer lines
_COPYRIGHT_LINE = re.compile(r"^©\s*\d{4}", re.I)

# 视频播放器控件/UI 文本：crawl4ai 会把腾讯视频播放器的无障碍标签与状态文本
# （倍速/多音轨/AirPlay/画中画/视频分辨率/循环播放/缓冲健康度…）当成正文抓取，
# 常粘连在一条超长行里（远超 drop_line_patterns 的 400 字上限），故单独识别。
_MEDIA_PLAYER_UI_STRONG = re.compile(
    r"(视频分辨率|播放流水|播放内核|视频信息|AirPlay|画中画|"
    r"倍速|多音轨|循环播放|清晰度|网页全屏|缓冲健康度|"
    r"m3u8/hls|Kernelm|KernelRes|Flowid|VID[cv]|显示器信息|帧数|"
    r"视频ID|编码Codec|网络活动|txp_console|thumbplayer|"
    r"_mod_thumbplayer|videoPlayer)",
    re.I,
)
_MEDIA_PLAYER_UI_SOFT = (
    "播放下一个", "自动播放", "正在播放", "播放速度", "音量", "进度条",
    "暂停", "重播", "静音", "上一个视频", "下一个视频", "网页全屏", "全屏",
)

# 无用挂件图片（alt 命中即丢弃，避免侧栏/下载横幅/AI 助手图混入正文）
_JUNK_IMG_ALT = re.compile(
    r"(元宝|新闻妹|电脑版|精选视频|热门应用|点击下载|二维码|扫码|"
    r"下载客户端|客户端下载|APP下载|app下载|关注我们|打开腾讯新闻|"
    r"财联社|cls\.cn|logo_kuaixun|logo_rebang|logo_104x44|logo_light|"
    r"上海报业|官方账号|cailianWeb|appLogo|jubaologo|kefu|关注按钮|"
    r"问AI|ai-icon|ai-icon-32|ai-summary|plus-icon)",
    re.I,
)

# 财联社文章头部「作者信息区」/「问AI 总结」整行 — 即便 drop_line_patterns 漏掉，也按形态兜底
# 例: 财联社 2026-07-16 15:10发布于上海 上海报业集团旗下《财联社》官方账号 关注
# 例: 问AI · 保证金门槛拟提高五倍意在抑制何种风险
_CLS_AUTHOR_META = re.compile(
    r"(财联社\s*\d{4}[-年]\d{1,2}[-月]\d{1,2}\s*\d{1,2}:\d{2}\s*发布于|"
    r"上海报业集团旗下|官方账号\s*关注|"
    r"^问AI\s*·|问AI\s*·\s*\S{4,40}$|"
    r"发布于上海|发布于北京|发布于广东|发布于浙江|"
    r"^\+\s*关注\s*$)",
    re.I,
)


def _is_media_player_ui(s: str) -> bool:
    """判断一行是否为视频播放器控件/状态文本（应整体丢弃）。

    注意：图片行（`![alt](url)`）即便是腾讯视频的"Thumbplayer Poster Plugin Image"
    这种**视频封面图本身**也不应被本函数视为 UI — 那是有效的正文配图，应走
    _is_decorative_image 流程判断。因此先排除图片行。
    """
    if not s:
        return False
    # 图片行（含 `![...](...)`）不视为视频 UI 文本，避免误删视频封面
    if _IMG_LINE.match(s):
        return False
    if _MEDIA_PLAYER_UI_STRONG.search(s):
        return True
    hits = sum(1 for k in _MEDIA_PLAYER_UI_SOFT if k in s)
    return hits >= 3


# 腾讯新闻（view.inews.qq.com）末尾视频播放器 UI 尾签：
# 几乎所有正文末尾 ~50 字符都形如 `...XX）刷新\n\n顶部` —— 「刷新」是腾讯视频
# 播放器的"刷新"按钮，「顶部」是"返回顶部"按钮；二者均**不独立成行**，而是粘在前一行
# 末尾。「刷新」一词在新闻正文里高频（刷新纪录/下拉刷新/自动刷新…），无法用简单
# drop_line_patterns 子串匹配。本正则锚定末尾的「...刷新\n\n顶部」组合，整体截断。
_TENCENT_VIDEO_CHROME_TAIL = re.compile(
    r"刷新\s*\n\s*\n\s*顶部\s*$",
    re.M,
)


def _truncate_tencent_video_chrome(text: str) -> str:
    """腾讯新闻末尾的「...刷新\\n\\n顶部」视频播放器 UI 尾签截断。

    仅在末尾 ~120 字符内做匹配，避免误伤正文中间的「刷新」+ 远端「顶部」巧合。
    若末尾并未出现该特征，则原样返回。
    """
    if not text:
        return text
    tail = text[-120:]
    m = _TENCENT_VIDEO_CHROME_TAIL.search(tail)
    if not m:
        return text
    # m.end() 是相对 tail 的偏移；转换为 text 的绝对偏移
    cut_at = len(text) - len(tail) + m.start()
    return text[:cut_at].rstrip()


# 腾讯新闻（view.inews.qq.com）页面 chrome 占位图 CDN 路径模式：
# 这些路径的图片在多篇文章中**重复使用**（视频 V logo / 上报业 logo / 频道头像 / 账号头像），
# 全部属于页面导航/账号/视频组件的占位图，绝非单篇正文配图。
# - newsapp_bt/0/<id>/0：通用视频/栏目占位（如红色 V 视频 logo）
# - newsapp_ls/0/<id>/0：频道/作者图
# - newsapp_ls/0/<id>_<100100|200200>/0：100×100 / 200×200 头像
# - news_ls/..._<100100|200200>/0：200×200 头像
# - om_ls/..._<100100|200200>/0：200×200 账号/频道图
# - om_bt/<hash>/<n>：om 系列缩略图（n 通常 < 1000，是头像/账号缩略图）
# - 任何"alt 仅为『头像』"的图（腾讯页面把账号/作者头像的 alt 统一标记为「头像」）
#
# 注意：以下情形是**合法正文图**，**不**应被本函数删除：
# - om_ls/<hash>/0 或 news_ls/<hash>/0（无 size 后缀，1280×720，是视频封面）
# - news_ls/<hash>_<视频封面比例如 640360>/0（如 16:9 视频封面）
# - om_bt/<hash>/0（无 size 数字或 size >= 1000 的原图）
_TENCENT_PLACEHOLDER_URL = re.compile(
    r"^https?://inews\.gtimg\.com/(?:"
    r"newsapp_bt/0/[\w-]+/0/?$"                          # 视频 V logo 等（数字ID_尺寸ID）
    r"|newsapp_ls/0/[\w-]+/0/?$"                         # 频道/作者图（数字ID / 数字ID_尺寸ID）
    r"|newsapp_ls/0/[\w-]+_(?:100100|200200)/0/?$"        # 100/200 头像
    r"|(?:news_ls|om_ls)/[\w-]+_(?:100100|200200)/0/?$"   # 200×200 账号/频道图
    r"|om_bt/[\w-]+/\d+(?:/0)?/?$"                       # om_bt 任意 size 缩略图（实测全是占位）
    r")",
    re.I,
)
# news_ls / om_ls 无 size 后缀的占位图（账号/作者头像）：alt 通常是「头像」
# 这是无 size 后缀但仍然是占位图的情形（区别于视频封面 om_ls/<hash>/0）
_TENCENT_AVATAR_PLAIN_URL = re.compile(
    r"^https?://inews\.gtimg\.com/(?:news_ls|om_ls)/[^/_]+/0/?$",
    re.I,
)


def _is_tencent_placeholder_image(url: str, alt: str) -> bool:
    """判断一张图是否属于腾讯新闻页面 chrome 占位图（应删除）。

    仅对腾讯平台 inews.gtimg.com CDN 上的图生效；其他域名的图直接返回 False。
    """
    if not url or "inews.gtimg.com" not in url:
        return False
    # 1. alt 仅为「头像」→ 必是账号/作者头像占位（多文共用 alt 模式）
    if alt and alt.strip() == "头像":
        return True
    # 2. URL 路径命中占位图模式（带明确 size 后缀如 200200 / 100100，或纯数字 ID）
    if _TENCENT_PLACEHOLDER_URL.match(url):
        return True
    # 3. news_ls/om_ls 无 size 后缀：仅当 alt 是「头像」时（见上 1）才删
    #    否则（如 alt="视频封面"/"Thumbplayer Poster Plugin Image"）保留
    return False


def _is_cls_author_meta(s: str) -> bool:
    """财联社文章头部「作者信息区」/「问AI 总结」整行（应整体丢弃）。

    例:
      财联社 2026-07-16 15:10发布于上海 上海报业集团旗下《财联社》官方账号 关注
      问AI · 保证金门槛拟提高五倍意在抑制何种风险
      + 关注
    """
    if not s or len(s) > 200:
        return False
    if _CLS_AUTHOR_META.search(s):
        # 进一步限制: 包含「财联社」或「问AI」才算（避免误伤正文里"发布于XX"）
        if "财联社" in s or "问AI" in s or "上海报业" in s or "官方账号" in s:
            return True
    return False

# 财联社/媒体导语、要点 bullets — 勿因含媒体名被 drop_line_patterns 误删
_ARTICLE_LEAD = re.compile(r"讯[（(].*[)）]|^[①②③④⑤⑥⑦⑧⑨⑩]")
_BULLET_PREFIX = re.compile(r"^[①②③④⑤⑥⑦⑧⑨⑩]")


def _nav_label_from_bullet(line: str) -> str:
    m = _NAV_BULLET.match(line.strip())
    if not m:
        return ""
    inner = (m.group(2) or m.group(4) or m.group(3) or "").strip()
    return inner


def _extra_nav_labels(rule: Optional[PlatformRule]) -> Set[str]:
    if not rule:
        return set()
    return set(rule.nav_labels)


def _extra_drop_re(rule: Optional[PlatformRule]):
    if not rule or not rule.drop_line_patterns:
        return None
    from hot_content_bridge.platform_rules_loader import compile_drop_line_pattern

    return compile_drop_line_pattern(rule.drop_line_patterns)


def _is_nav_line(s: str, extra_labels: Optional[Set[str]] = None) -> bool:
    t = s.strip()
    if not t:
        return False
    if extra_labels:
        inner = _nav_label_from_bullet(t)
        bare = t.strip("_")
        if bare in extra_labels or (inner and inner in extra_labels):
            return True
    if _NAV_PLAIN.match(t):
        return True
    label = _nav_label_from_bullet(t)
    if label and len(label) <= 8:
        return True
    
    nav_link_pattern = re.compile(r"^\[([^\]]{1,15})(\s*>)?\]\(https?://www\.thepaper\.cn/(list_|channel_|tag/)\d*\)$")
    if nav_link_pattern.match(t):
        return True
    
    related_news_pattern = re.compile(r"^\[([^\]]{1,60})\]\(https?://www\.thepaper\.cn/newsDetail_forward_\d+\)$")
    if related_news_pattern.match(t):
        return True
    
    tag_link_pattern = re.compile(r"^\[#([^\]]{1,30})\]\(https?://www\.thepaper\.cn/tag/\d+\)$")
    if tag_link_pattern.match(t):
        return True
    
    empty_link_pattern = re.compile(r"^\[\]\(javascript:void\(0\)\)$")
    if empty_link_pattern.match(t):
        return True
    
    logo_image_link_pattern = re.compile(r"^\[\!\[([^\]]*)\]\([^)]+\)\]\(https?://www\.thepaper\.cn/\)$")
    if logo_image_link_pattern.match(t):
        return True
    
    certificate_image_link_pattern = re.compile(r"^\[\!\[([^\]]*)\]\([^)]+\)\]\(https?://v\.yunaq\.com/certificate.*\)$")
    if certificate_image_link_pattern.match(t):
        return True
    
    like_count_pattern = re.compile(r"^\s*\*\s*\+\d+\s*$")
    if like_count_pattern.match(t):
        return True
    
    comment_count_pattern = re.compile(r"^\s*\*\s*\d+\s*$")
    if comment_count_pattern.match(t):
        return True
    
    ifeng_nav_link_pattern = re.compile(r"^\[([^\]]{1,15})(\s*>)?\]\(https?://(news\.)?ifeng\.com/(shanklist|list|channel)/.*\)$")
    if ifeng_nav_link_pattern.match(t):
        return True
    
    ifeng_related_pattern = re.compile(r"^\[([^\]]{1,60})\]\(https?://(news\.)?ifeng\.com/c/[a-zA-Z0-9]+\)$")
    if ifeng_related_pattern.match(t):
        return True
    
    ifeng_media_link_pattern = re.compile(r"^\[\!\[([^\]]*)\]\([^)]+\)\]\(https?://ishare\.ifeng\.com/.*\)$")
    if ifeng_media_link_pattern.match(t):
        return True
    
    ifeng_percent_pattern = re.compile(r"^\s*\*\s*(50%|100%|满屏)\s*$")
    if ifeng_percent_pattern.match(t):
        return True
    
    return False


def _should_drop_line_pattern(line: str, extra_drop: Optional[re.Pattern[str]]) -> bool:
    """Platform drop_line_patterns: only remove footer/chrome, keep article leads."""
    if extra_drop is None:
        return False
    s = line.strip()
    if not s or len(s) > 400:
        return False
    if not extra_drop.search(s):
        return False
    if _ARTICLE_LEAD.search(s) or _BULLET_PREFIX.search(s):
        return False
    if len(s) >= 28 and ("讯（" in s or "讯(" in s):
        return False
    # 长段落多为正文，仅含品牌名不删
    if len(s) > 160:
        return False
    return True


def _is_video_cover(alt: str) -> bool:
    """True for images that are article video covers (kept even if URL looks 'video')."""
    return bool(alt) and ("封面" in alt or "视频封面" in alt)


def _is_decorative_image(url: str, alt: str, hosts: Optional[Set[str]] = None) -> bool:
    if url.startswith("data:image"):
        return True
    if _is_video_cover(alt):
        return False
    if alt and _JUNK_IMG_ALT.search(alt):
        return True
    if _DECOR_IMG_URL.search(url):
        return True
    if alt and _DECOR_IMG_URL.search(alt):
        return True
    if _INVALID_IMG_URL.match(url):
        return True
    # 同站链接伪图：图 URL 指向文章站点自身且非图片文件（如 news.qq.com/rain/a/...）
    if hosts:
        m = re.match(r"https?://([^/]+)/", url)
        if m:
            host = m.group(1).lower()
            base = host[4:] if host.startswith("www.") else host
            for h in hosts:
                hb = h[4:] if h.startswith("www.") else h
                if base == hb or base.endswith("." + hb):
                    if not re.search(
                        r"\.(jpg|jpeg|png|webp|gif|avif|bmp|svg)(\?|$|#)", url, re.I
                    ):
                        return True
                    break
    return False


def _remove_invalid_images(line: str) -> str:
    if not line:
        return line
    return _INVALID_IMG_URL.sub("", line)


# 腾讯新闻占位图行内清理：crawl4ai 偶尔把多个图片引用拼成一行（`![alt](url1)![](url2)`），
# 此时 _IMG_LINE 不匹配（行内含多个 `![]()`），导致整行的占位图漏删。
# 本函数逐个匹配行内 `![alt](url)` 引用，对腾讯占位图做精准删除（保留其他图）。
_TENCENT_IMG_REF = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


def _strip_tencent_placeholder_images_in_line(line: str) -> str:
    """删除一行内的腾讯新闻占位图引用（行内多个图片时也能处理）。"""
    if not line or "inews.gtimg.com" not in line:
        return line

    def _repl(m: "re.Match") -> str:
        alt, url = m.group(1), m.group(2)
        if _is_tencent_placeholder_image(url, alt):
            return ""
        return m.group(0)

    return _TENCENT_IMG_REF.sub(_repl, line)


def strip_boilerplate_markdown(
    text: str,
    platform_id: Optional[str] = None,
    base_url: Optional[str] = None,
    rule: Optional[PlatformRule] = None,
    cfg=None,
) -> str:
    """
    Remove nav bullets, licenses, chrome images, and footer lines.
    Keeps substantive paragraphs and article images.

    platform_id: load extra nav_labels / drop_line_patterns from platform_rules/{id}.yaml
    base_url: 若提供，将相对图片/链接改写为绝对地址（修复破图/错位）
    rule: 已解析的平台规则（优先使用）；为 None 时按 platform_id + base_url 自动解析。
           RSS 聚合源会优先按 base_url 域名匹配站点规则，可为不同站点单独配置规则文件。
    cfg: BridgeConfig，用于微信平台结束语截断（仅 platform_id=="wechat" 生效）。
    """
    if not text or not text.strip():
        return text

    # 微信平台：在清洗前先按结束语截断（来源/编辑等之后内容不入库）
    if rule and rule.platform_id == "wechat":
        from hot_content_bridge.wechat_body import truncate_after_ending
        text = truncate_after_ending(text, cfg)

    # 腾讯新闻（view.inews.qq.com）末尾固定出现腾讯视频播放器 UI 尾签：
    # 形如 `（XX）刷新\n\n顶部` 或 `XX刷新\n\n顶部` —— 「刷新」并不独立成行，
    # 而是黏在署名/正文末尾的最后一个字符后，再跟 `\n\n` + 「顶部」。
    # 普通「刷新」在新闻正文里高频出现（刷新纪录/下拉刷新/自动刷新…），
    # 简单的子串匹配会严重误伤，故只对腾讯平台在末尾 ~80 字符内做精准截断。
    # 此处先按 platform_id 触发（rule 还未解析，参见下文）；
    # 若 rule 解析后平台不一致，函数本身只对末尾特定形态生效，不影响其他平台。
    if platform_id == "tencent-hot":
        text = _truncate_tencent_video_chrome(text)

    # 兜底：剔除可能残留的 <script>/<style> 等标签块（如 fit_markdown 泄漏）
    text = _HTML_BLOCK.sub("", text)

    # 行内 JS / 裸 HTML 残迹清洗（如 `)('a','b')`、<img src="data:..."> 等泄漏）
    text = _scrub_inline_residue(text)

    # 解析规则：RSS 聚合源优先按域名匹配站点规则，其次 platform_id 规则
    if rule is None and platform_id:
        rule = rule_for_article(platform_id, base_url or "")
    extra_nav = _extra_nav_labels(rule)
    extra_drop = _extra_drop_re(rule)
    hosts: Optional[Set[str]] = set(rule.hosts) if rule else None

    lines: List[str] = text.splitlines()
    out: List[str] = []

    comment_start = _detect_comment_section_start(lines)
    if comment_start > 0:
        lines = lines[:comment_start]

    # Drop leading runs of nav bullets (site chrome before article)
    start = 0
    while start < len(lines):
        s = lines[start].strip()
        if not s:
            start += 1
            continue
        if _is_nav_line(s, extra_nav):
            start += 1
            continue
        break

    for line in lines[start:]:
        s = line.strip()
        if not s:
            out.append("")
            continue
        if _is_nav_line(s, extra_nav):
            continue
        # 腾讯新闻：先清理行内多个图片中的占位图（如 `![头像](url1)![](url2)` 中 url2 是 V logo），
        # 这一步对单图片行也会处理（删除占位图后空行由后续流程丢弃）。
        if rule and rule.platform_id == "tencent-hot" and "inews.gtimg.com" in line:
            line = _strip_tencent_placeholder_images_in_line(line)
            s = line.strip()
            if not s:
                out.append("")
                continue
        # 泄漏进正文的脚本残行（如 `)('`、`<script` 残留）：绝不出现在正常正文，
        # 直接丢弃，避免 RSS/博客站把内联 JS 当正文展示。
        if _SCRIPT_RESIDUE_RE.search(s):
            continue
        if _COPYRIGHT_LINE.match(s):
            continue
        if _should_drop_line_pattern(s, extra_drop):
            continue
        if _is_media_player_ui(s):
            continue
        if _is_cls_author_meta(s):
            continue
        if len(s) <= 200 and _BOILERPLATE_LINE.search(s):
            continue
        
        img_m = _IMG_LINE.match(s)
        if img_m:
            alt, url = img_m.group(1), img_m.group(2)
            # 腾讯新闻占位图清洗：先于通用 _is_decorative_image，避免通用规则把
            # 视频封面（1280×720 om_ls/<hash>/0）误判为占位图。
            if rule and rule.platform_id == "tencent-hot" and _is_tencent_placeholder_image(url, alt):
                continue
            if _is_decorative_image(url, alt, hosts):
                continue
            out.append(line)
            continue
        
        if len(s) <= 12 and _JUNK_SHORT.match(s):
            continue
        
        if _is_pure_nav_line(s):
            continue
        
        if _is_comment_line(s):
            continue
        
        cleaned_line = _remove_invalid_images(line)
        cleaned_stripped = cleaned_line.strip()
        if not cleaned_stripped:
            continue
        out.append(cleaned_line)

    collapsed: List[str] = []
    blank_run = 0
    for line in out:
        if not line.strip():
            blank_run += 1
            if blank_run <= 2:
                collapsed.append("")
        else:
            blank_run = 0
            collapsed.append(line)

    result = "\n".join(collapsed).strip()
    if base_url:
        result = absolutize_markdown_urls(result, base_url)
    return result


def _is_pure_nav_line(s: str) -> bool:
    """Check if a line contains only nav elements (links without substantive text)."""
    if not s:
        return False
    
    nav_only_pattern = re.compile(r"^\s*(\[\[?[^\]]*\]\([^)]+\)\s*)+$")
    if nav_only_pattern.match(s):
        return True
    
    nav_path_pattern = re.compile(r"^\s*(\[\[?[^\]]*\]\([^)]+\)\s*>?\s*)+$")
    if nav_path_pattern.match(s):
        return True
    
    nav_path_with_text_pattern = re.compile(r"^\s*(\[\[?[^\]]*\]\([^)]+\)\s*>?\s*)+正文\s*$")
    if nav_path_with_text_pattern.match(s):
        return True
    
    return False


def _is_comment_line(s: str) -> bool:
    """Check if a line appears to be from comment section."""
    if not s:
        return False
    
    t = s.strip()
    
    comment_time_pattern = re.compile(r"^\d+小时前\s*[∙·]\s*[\u4e00-\u9fff]+$")
    if comment_time_pattern.match(t):
        return True
    
    list_comment_time_pattern = re.compile(r"^\*\s*\d+小时前\s*[∙·]\s*[\u4e00-\u9fff]+$")
    if list_comment_time_pattern.match(t):
        return True
    
    user_link_pattern = re.compile(r"^\[\[?[^\]]*\]\(https?://www\.thepaper\.cn/user_\d+\)\s*$")
    if user_link_pattern.match(t):
        return True
    
    avatar_link_pattern = re.compile(r"^\[\!\[.*\]\(.*\)\]\(https?://www\.thepaper\.cn/user_\d+\)$")
    if avatar_link_pattern.match(t):
        return True
    
    reply_pattern = re.compile(r"^\s*回复\s+")
    if reply_pattern.match(t):
        return True
    
    return False


def _detect_comment_section_start(lines: List[str]) -> int:
    """Detect the start of comment section, return -1 if not found."""
    comment_markers = []
    
    for i, line in enumerate(lines):
        t = line.strip()
        
        if re.match(r"^\d+小时前\s*[∙·]\s*[\u4e00-\u9fff]+$", t):
            comment_markers.append(i)
            continue
        
        if re.match(r"^\[\[?[^\]]*\]\(https?://www\.thepaper\.cn/user_\d+\)\s*$", t):
            comment_markers.append(i)
            continue
        
        if re.match(r"^\[\!\[.*\]\(.*\)\]\(https?://www\.thepaper\.cn/user_\d+\)$", t):
            comment_markers.append(i)
            continue
    
    for i in comment_markers:
        if i > len(lines) * 0.3:
            return i
    
    return -1
