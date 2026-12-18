# coding=utf-8
"""app.utils.wechat_html 单元测试：结束语截断 + 样式保留净化 + 兜底入口。"""
from app.utils.wechat_html import (
    ENDING_MARKERS,
    build_wechat_detail_body,
    sanitize_keep_style,
    truncate_wechat_ending,
)


def test_ending_markers_covered():
    expected = {
        "来源", "编辑", "责编", "校对", "作者", "出品", "声明", "免责声明", "责任编辑",
        "推荐视频", "推荐阅读", "往期回顾", "相关阅读", "阅读原文", "延伸阅读",
        "点赞", "在看", "分享", "收藏", "二维码", "扫码关注", "关注我们",
        "长按识别", "原标题", "刊载",
    }
    assert expected.issubset(set(ENDING_MARKERS))


def test_truncate_exact_block():
    html = "<div><p>正文内容</p><p>来源：新华社</p><p>推荐阅读</p></div>"
    out = truncate_wechat_ending(html)
    assert "正文内容" in out
    assert "来源：新华社" not in out
    assert "推荐阅读" not in out


def test_truncate_nested_block():
    html = "<div><p>正文</p><section><p>编辑：张三</p><p>延伸阅读</p></section></div>"
    out = truncate_wechat_ending(html)
    assert "正文" in out
    assert "编辑：张三" not in out
    assert "延伸阅读" not in out


def test_no_truncate_long_paragraph_starting_with_marker():
    long_text = "来源" + ("这是一段用于测试超过四十个字符时不会被误判为结束语的长正文。" * 3)
    html = f"<div><p>正文</p><p>{long_text}</p></div>"
    out = truncate_wechat_ending(html)
    assert "正文" in out
    assert long_text in out


def test_no_false_positive_in_body():
    html = "<div><p>该数据来源于国家统计局的公开报告。</p><p>结论如上。</p></div>"
    out = truncate_wechat_ending(html)
    assert "该数据来源于" in out


def test_nested_container_keeps_sibling_content():
    # 嵌套结束语不应误删外层容器中的其余合法内容（footer 在末尾，符合真实结构）
    html = (
        "<div>"
        "<section><p>第一部分正文</p></section>"
        "<section><p>第二部分正文</p></section>"
        "<section><p>编辑：李四</p><p>往期回顾</p></section>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "第一部分正文" in out
    assert "第二部分正文" in out
    assert "编辑：李四" not in out
    assert "往期回顾" not in out


def test_sanitize_removes_script_and_events():
    html = (
        '<div><p style="color:#e74c3c;text-align:center;font-weight:bold">标题</p>'
        '<script>alert(1)</script>'
        '<a href="javascript:alert(2)" onclick="x()">链接</a></div>'
    )
    out = sanitize_keep_style(html)
    assert "<script" not in out
    assert "onclick" not in out
    assert "javascript:" not in out
    assert "color:#e74c3c" in out
    assert "text-align:center" in out
    assert "font-weight:bold" in out


def test_sanitize_removes_display_none_and_url_bg():
    html = '<div style="display:none">隐藏</div><p style="background:url(http://x.com/a.png) #fff;color:#000">可见</p>'
    out = sanitize_keep_style(html)
    assert "display:none" not in out
    assert "url(" not in out
    assert "color:#000" in out


def test_sanitize_keeps_emoji_img():
    html = '<p><img class="wx-emoji" src="http://mmbiz.qpic.cn/x.png" alt=""></p>'
    out = sanitize_keep_style(html)
    assert "wx-emoji" in out
    assert "mmbiz.qpic.cn" in out


def test_build_fallback_no_url():
    # 微信公众号文章：保留原始格式，但文末过滤生效（来源/编辑等尾部块被移除）
    html = "<div><p>正文</p><p>来源：测试</p></div>"
    out = build_wechat_detail_body("", html)
    assert "来源：测试" not in out
    assert "正文" in out


def test_build_fallback_empty():
    assert build_wechat_detail_body("", "") == ""
    assert build_wechat_detail_body(None, None) == ""


def test_build_keep_ending_uses_wemp_rss_content():
    # 热点平台展示时直接使用 we 平台(we-mp-rss)爬取的正文，不再经热点库二次截断，
    # 文末的"来源/编辑/声明"等块应完整保留，避免正文被误砍只剩图片。
    html = "<section><p>真实的中国，何以圈粉全球游客</p><p>来源：文旅部</p><p>编辑：小张</p></section>"
    out = build_wechat_detail_body("http://mp.weixin.qq.com/s/abc", html, keep_ending=True)
    assert "真实的中国，何以圈粉全球游客" in out
    assert "来源：文旅部" in out
    assert "编辑：小张" in out


def test_weak_ending_long_block_not_truncated():
    # 弱结束语（来源）出现在较长段落时不截断，避免正文误伤
    long_text = "来源：本文综合自多家网络媒体报道，仅供读者参考与学习使用，不代表本号立场。"
    html = f"<div><p>正文第一段</p><p>{long_text}</p><p>正文第二段</p></div>"
    out = truncate_wechat_ending(html)
    assert long_text in out
    assert "正文第一段" in out
    assert "正文第二段" in out


def test_weak_ending_short_block_truncated():
    # 弱结束语短块仍截断（文末来源行）
    html = "<div><p>正文</p><p>来源：新华社</p></div>"
    out = truncate_wechat_ending(html)
    assert "来源：新华社" not in out
    assert "正文" in out


def test_long_footer_line_truncated():
    # 长文末行（如"综合来源：…"，约 35 字但 <=80）也应被截断，覆盖旧版"没起作用"
    long_footer = "综合来源：" + "央视新闻、".join([""] * 6)
    html = f"<div><p>正文第一段</p><p>{long_footer}</p><p>编辑：张三</p></div>"
    out = truncate_wechat_ending(html)
    assert "正文第一段" in out
    assert long_footer not in out
    assert "编辑：张三" not in out


def test_footer_with_trailing_ad_removed():
    # 文末标记块之后若夹着长广告块（非标记），也应一并移除（锚点+到文末）
    html = (
        "<div>"
        "<p>正文内容</p>"
        "<p>综合来源：新华社</p>"
        "<p>商城君给你安利预订报纸：报纸对标教育部课标，内容紧贴课堂教学，孩子读得进去。</p>"
        "<p>本文为广告</p>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "正文内容" in out
    assert "综合来源：新华社" not in out
    assert "商城君给你安利" not in out
    assert "本文为广告" not in out


def test_sanitize_img_data_src_compensated():
    html = '<p><img class="wx-emoji" data-src="http://mmbiz.qpic.cn/x.png" alt=""></p>'
    out = sanitize_keep_style(html)
    assert 'src="http://mmbiz.qpic.cn/x.png"' in out
    assert "data-src" not in out
    assert "wx-emoji" in out


def test_sanitize_blocks_dangerous_uri():
    html = '<a href="data:text/html,<script>alert(1)</script>">x</a>'
    out = sanitize_keep_style(html)
    assert "data:text/html" not in out


def test_strong_ending_long_block_truncated():
    # 强结束语（免责声明/综合来源等）不受长度限制：超长文末声明块也应被截断
    long_decl = ("免责声明：" + ("本公众号尊重原创，若涉及版权问题请联系我们处理，" * 6))
    html = f"<div><p>正文内容</p><p>{long_decl}</p></div>"
    out = truncate_wechat_ending(html)
    assert "正文内容" in out
    assert long_decl not in out


def test_weak_ending_long_block_not_truncated_still():
    # 弱结束语长块（>FOOTER_MAX_LEN）即便段首命中也不截断，避免正文长段误伤
    long_text = "来源" + ("这是一段用于测试超过四十个字符时不会被误判为结束语的长正文。" * 3)
    html = f"<div><p>正文</p><p>{long_text}</p></div>"
    out = truncate_wechat_ending(html)
    assert "正文" in out
    assert long_text in out


def _build_reporter_signature_fixture():
    """构造一个 51 块、签名排在后半段的真实结构文章 fixture。

    还原「半月谈记者：杨思琪」这类问题：签名 <span> 与 banner <section>
    共处同一外层 <section>，外层位于 body 的中后段（索引约 26/51）。
    """
    body = []
    # 25 个普通正文段落（占住前 1/2 之前的索引）
    for i in range(25):
        body.append(f"<p>正文段落{i}的内容：" + ("文本" * 30) + "</p>")
    # 末尾：签名外层 section（位于 body 后半段）
    body.append(
        '<section style="text-align: right; line-height: 1.6em">'
        '<span style="color: rgb(136, 136, 136)">'
        '<span>半月谈记者：杨思琪</span>'
        '</span>'
        '<section style="margin-bottom: 0em">'
        '<section><section><p style="text-align: center">'
        '<a href="https://www.banyuetanapp.com/details">'
        '<span><img src="https://mmbiz.qpic.cn/banner.png" style="width: 664px"/></span>'
        '</a></p></section></section>'
        '</section>'
        '</section>'
    )
    # 后部可能挂的空 section
    body.append('<p style="display: none;"></p>')
    return "<div>" + "".join(body) + "</div>"


def test_reporter_signature_strips_cohabiting_banner():
    """记者签名 span 与 banner section 共处同一外层 section 时，banner 段应被移除。"""
    html = _build_reporter_signature_fixture()
    out = truncate_wechat_ending(html)
    # 签名保留
    assert "半月谈记者：杨思琪" in out
    # banner 图片移除
    assert "banner.png" not in out
    # 链接移除
    assert "banyuetanapp.com" not in out
    # 签名外的 wrapper 仍在（保留排版）
    assert "rgb(136, 136, 136)" in out


def test_reporter_signature_pattern_does_not_match_body_text():
    """正文中"记者发现/记者获悉"等不应被识别为签名模式。"""
    html = (
        "<div><p>正文段落1</p><p>正文段落2</p>"
        "<p>记者发现，事件正在进一步调查中</p>"
        "<p>记者获悉最新进展</p>"
        "<p>正文段落3</p></div>"
    )
    out = truncate_wechat_ending(html)
    assert "记者发现" in out
    assert "记者获悉" in out
    assert "正文段落3" in out


def test_reporter_signature_short_name_no_colon_keeps_safe():
    """'记者采访发现'（无冒号、无姓名）不匹配签名正则，避免误伤。"""
    html = (
        "<div><p>正文段落1</p><p>正文段落2</p>"
        "<p>记者采访发现，事件正在进一步调查中</p>"
        "<p>正文段落3</p></div>"
    )
    out = truncate_wechat_ending(html)
    assert "记者采访发现" in out
    assert "正文段落3" in out


def test_reporter_signature_only_strips_after_signature():
    """签名后的所有内容（无论嵌套多深）都应被移除。"""
    html = (
        '<div><p>正文</p>'
        '<section><span><span>新华社记者：张三</span></span>'
        '<section><p><a href="u"><img src="b.png"/></a></p>'
        '<section><p><a href="u2"><img src="b2.png"/></a></p></section>'
        '</section></section>'
        '<p>后置空 section</p>'
        '</div>'
    )
    out = truncate_wechat_ending(html)
    assert "新华社记者：张三" in out
    assert "b.png" not in out
    assert "b2.png" not in out


def test_trailing_image_banner_after_source_removed():
    # 「来源：xxx」结束语之后的纯图片广告 banner（无文字）应被移除
    html = (
        "<div>"
        "<p>正文第一段</p>"
        "<p>正文第二段</p>"
        "<p>来源：央视新闻微信公众号</p>"
        "<section><img src='http://mmbiz.qpic.cn/ad1.png' alt='半月谈'/></section>"
        "<p><img src='http://mmbiz.qpic.cn/ad2.png' alt='订阅'/></p>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "正文第一段" in out
    assert "正文第二段" in out
    assert "来源：央视新闻微信公众号" not in out
    assert "ad1.png" not in out
    assert "ad2.png" not in out


def test_trailing_image_banner_after_empty_block_removed():
    # 回归：尾部以「空占位块」（无文字无图片，如 <p><span><br/></span></p>）结尾时，
    # 其前真正的图片广告 banner 也应被清掉。此前清扫在第一个空块处提前 break，漏清广告。
    html = (
        "<div>"
        "<p>正文第一段</p>"
        "<p>来源：半月谈微信公众号</p>"
        "<section><img src='http://mmbiz.qpic.cn/sub.png' alt='订阅图'/></section>"
        "<p><img src='http://mmbiz.qpic.cn/banner.png' alt='品牌图'/></p>"
        "<p><span><br/></span></p>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "正文第一段" in out
    assert "来源：半月谈微信公众号" not in out
    assert "sub.png" not in out
    assert "banner.png" not in out


def test_in_article_image_preserved_when_surrounded_by_text():
    # 文中插图（前后均有正文）不应被尾部图片清扫误删
    html = (
        "<div>"
        "<p>开头正文</p>"
        "<p><img src='http://mmbiz.qpic.cn/fig.png' alt='配图'/></p>"
        "<p>结尾正文</p>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "fig.png" in out
    assert "开头正文" in out
    assert "结尾正文" in out


def test_leading_image_banner_before_body_removed():
    # 广告在正文最开头（文章直接以品牌 banner 起头，正式正文在后）应被前导清扫移除
    html = (
        "<div>"
        "<section><img src='http://mmbiz.qpic.cn/lead1.png' alt='banner'/></section>"
        "<p><img src='http://mmbiz.qpic.cn/lead2.png' alt='banner2'/></p>"
        "<p>正式正文第一段</p>"
        "<p>正式正文第二段</p>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "正式正文第一段" in out
    assert "正式正文第二段" in out
    assert "lead1.png" not in out
    assert "lead2.png" not in out


def test_ending_then_body_after_is_preserved():
    # 异常布局守卫：结束语后仍有大量正文（如新闻早班车「要闻」排在 banner 后），
    # 不硬截断，保留全部正文；尾部纯图片广告 banner（在要闻之后）被清掉
    html = (
        "<div>"
        "<p>第一段</p>"
        "<p>点击这里，查看更多精彩内容</p>"
        "<p>要闻一</p>"
        "<p>要闻二</p>"
        "<p>要闻三</p>"
        "<img src='http://mmbiz.qpic.cn/adonly.png' alt='广告'/>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    # 正文与要闻全部保留
    assert "第一段" in out
    assert "要闻一" in out
    assert "要闻二" in out
    assert "要闻三" in out
    # 尾部纯图片广告 banner 被清掉
    assert "adonly.png" not in out


def test_ending_then_ad_before_body_is_preserved():
    # 结束语与正文之间的广告图（夹在 banner 与要闻之间）也应清掉，正文保留
    html = (
        "<div>"
        "<p>第一段</p>"
        "<p>点击这里，查看更多精彩内容</p>"
        "<section><img src='http://mmbiz.qpic.cn/midad.png' alt='广告'/></section>"
        "<p>要闻一</p>"
        "<p>要闻二</p>"
        "<p>要闻三</p>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "第一段" in out
    assert "要闻一" in out
    assert "要闻二" in out
    assert "要闻三" in out
    assert "midad.png" not in out


def test_table_image_before_ending_kept():
    # 回归：锚点（来源行）之前紧贴的「标题 + 表格图」正文配图不得被截断误删。
    # 结构：正文标题 -> 空占位 -> 表格图(img) -> 空占位 -> 来源行 -> 尾部广告图
    html = (
        "<div>"
        "<p>正文段落</p>"
        "<section><span>7种根茎类蔬菜的养生吃法</span></section>"
        "<p></p>"
        "<section><img src='https://mmbiz.qpic.cn/mmbiz_png/TABLE_IMG/640?wx_fmt=png' alt='表格'/></section>"
        "<p></p>"
        "<p></p>"
        "<p>来源：新华社微信公众号综合</p>"
        "<section><img src='https://mmbiz.qpic.cn/midad.png' alt='广告'/></section>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    # 正文与标题保留
    assert "正文段落" in out
    assert "7种根茎类蔬菜的养生吃法" in out
    # 锚点前的表格正文图保留（媒体守卫 + 截断后跳出循环，不误删）
    assert "TABLE_IMG" in out
    # 文末来源行与尾部广告图清除
    assert "来源：新华社" not in out
    assert "midad.png" not in out


def test_ending_anchor_blocks_trailing_image_scan():
    # 回归：截断成功后不得二次迭代走兜底无界尾部扫，否则会把锚点前紧邻的
    # 纯图片正文配图（其前恰为文字标题）误判为尾部广告删掉。
    html = (
        "<div>"
        "<p>正文 A</p>"
        "<section><span>小标题</span></section>"
        "<section><img src='https://mmbiz.qpic.cn/mmbiz_png/BODY_IMG/640' alt='配图'/></section>"
        "<p>来源：某公众号</p>"
        "</div>"
    )
    out = truncate_wechat_ending(html)
    assert "正文 A" in out
    assert "小标题" in out
    assert "BODY_IMG" in out          # 锚点前的正文配图保留
    assert "来源：某公众号" not in out  # 文末结束语清除


def test_build_keeps_center_style():
    # 回归：build_wechat_detail_body 出口应保留公众号原始 text-align:center 等排版样式，
    # 不依赖前端白名单（前端 wxSanitizeSchema 已同源补 style，此处校验后端不丢）。
    html = (
        "<div>"
        "<section style='text-align: center; line-height: 2em;'>"
        "<span style='color: rgb(0,122,170);'>7种根茎类蔬菜的养生吃法</span>"
        "</section>"
        "<p>来源：新华社</p>"
        "</div>"
    )
    out = build_wechat_detail_body(url_norm="", fallback_html=html)
    assert "text-align: center" in out
    assert "7种根茎类蔬菜的养生吃法" in out
    assert "来源：新华社" not in out
