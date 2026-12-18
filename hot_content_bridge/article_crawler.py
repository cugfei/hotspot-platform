# coding=utf-8
"""crawl4ai wrapper: single-URL crawl with retries and persistence hooks."""

from __future__ import annotations

import hot_content_bridge._crawl4ai_path  # noqa: F401

import asyncio
import logging
import sys
import time
from typing import List

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
from crawl4ai.async_dispatcher import RateLimiter
from crawl4ai.content_filter_strategy import BM25ContentFilter, PruningContentFilter
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

from hot_content_bridge.config import BridgeConfig
from hot_content_bridge.extraction_defaults import (
    DEFAULT_EXCLUDED_SELECTOR,
    DEFAULT_EXCLUDED_TAGS,
    DEFAULT_TARGET_ELEMENTS,
)
from hot_content_bridge.article_markdown import finalize_article_markdown
from hot_content_bridge.platform_rules_loader import PlatformRule, rule_for_article
from hot_content_bridge.models import CrawlOutcome, PendingArticle
from hot_content_bridge.storage import content_sha256, upsert_crawl_result

logger = logging.getLogger(__name__)

# Lazy-loaded images often carry the real URL in data-original / data-src / srcset
# while `src` points to a 1x1 transparent placeholder (e.g. IT之家 t.png). Swap the
# placeholder for the real image before crawl4ai scrapes, so Markdown keeps working
# image URLs. Guarded: only acts when `src` is empty or a known placeholder, so it is
# harmless on sites that already load images normally.
_LAZY_IMAGE_FIX_JS = """
(async () => {
  document.querySelectorAll('img').forEach(function(img){
    var src = img.getAttribute('src') || '';
    var isPlaceholder = /t\\.png$|blank\\.gif|transparent|1x1|placeholder|data:image|lazyimg|loading\\.gif/i.test(src);
    if (src && !isPlaceholder) return;
    var orig = img.getAttribute('data-original') || img.getAttribute('data-src') || img.getAttribute('data-lazy-src');
    var srcset = img.getAttribute('srcset') || '';
    var full = srcset ? srcset.split(',')[0].trim().split(/\\s+/)[0] : '';
    var url = (full && /\\.(jpg|jpeg|png|webp|gif|avif|bmp)/i.test(full)) ? full : orig;
    if (url) {
      img.setAttribute('src', url);
      if (!img.getAttribute('alt') && img.getAttribute('title')) {
        img.setAttribute('alt', img.getAttribute('title'));
      }
    }
  });
})();
"""

# Runs AFTER the lazy-image fix and any platform-specific scroll/wait, so that
# images have had a chance to load. Two jobs:
#   1) Drop <img> that failed to load (broken / 404 / hotlink-blocked). These
#      would otherwise become dead image links in the Markdown.
#   2) For <video>: keep it only as its cover (poster / first usable frame).
#      If no cover can be found, remove the (unplayable) video entirely so we
#      don't crawl a useless placeholder.
_MEDIA_CLEAN_JS = """
(function(){
  // 0) 视频封面 alt 标准化：腾讯视频以 img(vpic_cover/Thumbplayer) 形式存在，
  //    统一标注为“视频封面”，便于清洗层识别并避免被装饰图过滤误删
  document.querySelectorAll('img').forEach(function(img){
    var s = img.getAttribute('src') || '';
    if (/vpic_cover|thumbplayer|poster|cover/i.test(s)
        || /(poster|cover)/i.test(img.className || '')) {
      img.setAttribute('alt', '视频封面');
    }
  });
  // 1) 视频 <video> → 封面图；无封面则移除（不爬取不可播放视频）
  document.querySelectorAll('video').forEach(function(v){
    var poster = v.getAttribute('poster') || v.getAttribute('data-poster')
              || v.getAttribute('data-cover') || v.getAttribute('data-src') || '';
    if (!poster) {
      var cv = v.querySelector('img[class*="poster" i], img[class*="cover" i]');
      if (cv) { poster = cv.getAttribute('src') || ''; }
    }
    if (poster) {
      var img = document.createElement('img');
      img.setAttribute('src', poster);
      img.setAttribute('alt', '视频封面');
      if (v.parentNode) v.parentNode.replaceChild(img, v);
    } else if (v.parentNode) {
      v.parentNode.removeChild(v);
    }
  });
  // 2) 移除加载失败的图片（破图），仅删该节点本身，保留相邻正文
  document.querySelectorAll('img').forEach(function(img){
    if (img.complete && img.naturalWidth === 0) {
      if (img.parentNode) img.parentNode.removeChild(img);
    }
  });
  // 3) 图片去重：相同 src 仅保留第一张（腾讯视频封面常被加载两次）
  var seenSrc = {};
  document.querySelectorAll('img').forEach(function(img){
    var s = img.getAttribute('src') || '';
    if (seenSrc[s]) {
      if (img.parentNode) img.parentNode.removeChild(img);
    } else {
      seenSrc[s] = 1;
    }
  });
})();
"""

# 微信公众号正文保真钩子（仅在 rule.platform_id == "wechat" 时注入，位于
# 懒加载修复之后、媒体清洗之前）。把微信特有样式/结构转成纯文本哨兵 token，
# 由后端 wechat_body.restore_wechat_sentinels 还原为白名单内联 HTML。
# 占位符：@@PC@@ 保留居中 / @@PS@@ 保留行内样式 / @@KV@@ 保留视频链接 / @@EM@@ 表情尺寸阈值
_WECHAT_BODY_JS_TMPL = """
(function(){
  var PRESERVE_CENTER = @@PC@@;
  var PRESERVE_STYLE = @@PS@@;
  var KEEP_VIDEO = @@KV@@;
  var EMOJI_MAX = @@EM@@;
  function isSaturatedColor(rgb){
    if(!rgb) return false;
    var m = /rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/.exec(rgb);
    if(!m) return false;
    var r=+m[1], g=+m[2], b=+m[3];
    var mx=Math.max(r,g,b), mn=Math.min(r,g,b);
    // 默认正文近黑/深灰，饱和色（红/蓝/绿）有明显色差才捕获
    return (mx - mn) >= 60;
  }
  function rgbToHex(rgb){
    var m=/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/.exec(rgb||'');
    if(!m) return '000000';
    function h(x){return ('0'+((+x)&0xff).toString(16)).slice(-2);}
    return h(m[1])+h(m[2])+h(m[3]);
  }
  var BLOCK = ['P','DIV','SECTION','UL','OL','LI','BLOCKQUOTE','TABLE','H1','H2','H3','H4','H5','H6','FIGURE','PRE','HEADER','FOOTER','NAV'];
  function hasBlockChild(el){
    for(var i=0;i<el.children.length;i++){
      if(BLOCK.indexOf(el.children[i].tagName) >= 0) return true;
    }
    return false;
  }
  function wrap(el, open, close){
    try{
      el.insertBefore(document.createTextNode(open), el.firstChild);
      el.appendChild(document.createTextNode(close));
    }catch(e){}
  }
  var root = document.querySelector('#js_content') || document.querySelector('.rich_media_content') || document.body;
  // 1) 居中：仅对纯内联内容的块加哨兵，避免嵌套居中重复包裹
  if(PRESERVE_CENTER){
    var centerEls = root.querySelectorAll('p,div,section,li,h1,h2,h3,h4,h5,h6,figcaption,blockquote,td');
    centerEls.forEach(function(el){
      if(hasBlockChild(el)) return;
      var cs = getComputedStyle(el);
      if(cs.textAlign === 'center'){
        wrap(el, '⟦wxcenter⟧', '⟦/wxcenter⟧');
      }
    });
  }
  // 2) 彩色行内样式（加粗由 crawl4ai 转 ** 保留，这里只补颜色）。
  // 链接（a）默认蓝色不属于强调色，跳过避免把链接包成彩色哨兵（链接蓝）。
  if(PRESERVE_STYLE){
    var colorEls = Array.prototype.slice.call(root.querySelectorAll('span,font,b,strong,i,em'));
    colorEls.forEach(function(el){
      if(hasBlockChild(el)) return;
      // 若祖先已是彩色哨兵元素，跳过本节点，避免嵌套哨兵
      var p = el.parentNode;
      while(p && p !== root){
        if(colorEls.indexOf(p) >= 0){ return; }
        p = p.parentNode;
      }
      var cs = getComputedStyle(el);
      if(isSaturatedColor(cs.color)){
        wrap(el, '⟦wxcolor:' + rgbToHex(cs.color) + '⟧', '⟦/wxcolor⟧');
      }
    });
  }
  // 3) 表情 vs 图片：微信标记优先，无标记按尺寸兜底。
  // 链接内的小图（如蓝色链接图标）按图片处理，排除表情误判。
  root.querySelectorAll('img').forEach(function(img){
    if(img.closest('a')) return;
    var src = img.getAttribute('src') || img.getAttribute('data-src') || img.getAttribute('data-original') || '';
    if(!src || /^data:/.test(src)) return;
    var isEmoji = img.getAttribute('data-type') === 'emoji'
      || /(^|[-_])emoji|wxemoji|qqemoji|wx_emoji/i.test(img.className || '');
    if(!isEmoji){
      var w = img.naturalWidth || 0, h = img.naturalHeight || 0;
      if(w > 0 && h > 0 && w <= EMOJI_MAX && h <= EMOJI_MAX && Math.abs(w - h) <= EMOJI_MAX * 0.5){
        isEmoji = true;
      }
    }
    if(isEmoji){
      var node = document.createTextNode('⟦wxemoji:' + src + '⟧');
      if(img.parentNode) img.parentNode.replaceChild(node, img);
    }
  });
  // 4) 视频：封面 + 原视频链接（无封面则留给 _MEDIA_CLEAN_JS 处理）
  root.querySelectorAll('video').forEach(function(v){
    var poster = v.getAttribute('poster') || v.getAttribute('data-poster') || v.getAttribute('data-cover') || v.getAttribute('data-src') || '';
    var orig = v.getAttribute('data-src') || v.getAttribute('src') || '';
    if(poster){
      var img = document.createElement('img');
      img.setAttribute('src', poster);
      img.setAttribute('alt', '视频封面');
      var frag = document.createDocumentFragment();
      frag.appendChild(img);
      if(KEEP_VIDEO && orig && !/^data:/.test(orig)){
        frag.appendChild(document.createTextNode('⟦wxvideolink:' + orig + '⟧'));
      }
      if(v.parentNode) v.parentNode.replaceChild(frag, v);
    }
  });
})();
"""


def _WECHAT_BODY_JS(cfg: "BridgeConfig") -> str:
    """按配置构建微信正文保真 JS 钩子。"""
    wb = cfg.wechat_body if cfg else None
    pc = "true" if (wb is None or wb.preserve_center) else "false"
    ps = "true" if (wb is None or wb.preserve_inline_style) else "false"
    kv = "true" if (wb is None or wb.keep_video_link) else "false"
    em = str(wb.emoji_max_size if wb else 64)
    return (
        _WECHAT_BODY_JS_TMPL
        .replace("@@PC@@", pc)
        .replace("@@PS@@", ps)
        .replace("@@KV@@", kv)
        .replace("@@EM@@", em)
    )


class ImageKeepingPruningContentFilter(PruningContentFilter):
    """保留正文图片的 pruning 过滤器。

    crawl4ai 的 ``PruningContentFilter`` 默认把 ``img`` 列入 ``excluded_tags``，
    在 ``filter_content`` 开头就 ``decompose()`` 删除页面所有图片；纯图片块还会在
    ``_prune_tree`` 中因文本密度过低被剪。对中文 RSS 正文而言会丢图。这里移除 img
    的排除并把媒体节点（img/figure/picture）整体保留，不参与文本密度剪枝。
    破图 / ``data:`` 图 / 侧栏装饰图仍由 ``markdown_post`` 清洗逻辑兜底剔除。
    """

    _MEDIA_TAGS = ("img", "figure", "picture")

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.excluded_tags = {t for t in self.excluded_tags if t != "img"}

    def _prune_tree(self, node):
        if not node or not hasattr(node, "name") or node.name is None:
            return
        # 媒体叶子节点（img/figure/picture）直接保留
        if node.name in self._MEDIA_TAGS:
            return
        # 若本节点子树包含媒体元素，则保留本节点，但仍递归处理其子节点，
        # 让无关的纯文本/链接噪音块按原规则剪枝。这样图片所在容器不会被整体
        # decompose()，正文中配图得以保留。
        if node.find(self._MEDIA_TAGS) is not None:
            for child in [c for c in node.children if hasattr(c, "name")]:
                self._prune_tree(child)
            return
        super()._prune_tree(node)


def _content_filter(cfg: BridgeConfig, title: str, rule: PlatformRule):
    ac = cfg.article_crawl
    mode = (rule.content_filter or ac.content_filter or "bm25").strip().lower()
    if mode in ("none", "off", "false", "raw"):
        return None
    if mode == "pruning":
        return ImageKeepingPruningContentFilter(threshold=ac.pruning_threshold)
    q = (title or "").strip()
    return BM25ContentFilter(
        user_query=q or None,
        bm25_threshold=ac.bm25_threshold,
        language=ac.bm25_language,
        use_stemming=ac.bm25_use_stemming,
    )


def _uses_scoped_extraction(rule: PlatformRule, ac) -> bool:
    if rule.primary_target or rule.target_elements:
        return True
    if rule.use_target_elements is True:
        return True
    if rule.use_target_elements is None and ac.use_target_elements:
        return True
    return False


def _run_config(
    cfg: BridgeConfig,
    pending: PendingArticle,
    *,
    rule: PlatformRule | None = None,
    scopeless_fallback: bool = False,
) -> CrawlerRunConfig:
    ac = cfg.article_crawl
    rule = rule or rule_for_article(pending.platform_id, pending.url)
    filt = _content_filter(cfg, pending.title, rule)
    md_opts: dict = {"ignore_images": False}
    if ac.markdown_ignore_links:
        md_opts["ignore_links"] = True
    md_gen = DefaultMarkdownGenerator(
        content_filter=filt,
        options=md_opts,
    )

    excluded_tags = list(ac.excluded_tags) if ac.excluded_tags else list(DEFAULT_EXCLUDED_TAGS)
    excluded_selector = (ac.excluded_selector or "").strip() or DEFAULT_EXCLUDED_SELECTOR
    if rule.excluded_selector_extra:
        excluded_selector = f"{excluded_selector},{rule.excluded_selector_extra}"

    use_te = (
        rule.use_target_elements
        if rule.use_target_elements is not None
        else ac.use_target_elements
    )

    js_code = [_LAZY_IMAGE_FIX_JS]
    if rule.js_code:
        js_code = js_code + list(rule.js_code)
    # 微信正文保真钩子：在懒加载修复之后、媒体清洗之前注入（仅微信平台）
    if rule.platform_id == "wechat":
        js_code = js_code + [_WECHAT_BODY_JS(cfg)]
    # media cleanup last: runs after lazy-image fix + any platform scroll/wait,
    # so broken images / unplayable videos are removed before Markdown is built.
    js_code = js_code + [_MEDIA_CLEAN_JS]

    delay = (
        float(rule.delay_before_return_html)
        if rule.delay_before_return_html is not None
        else ac.delay_before_return_html
    )
    wait_until = rule.wait_until or ac.wait_until

    kwargs = dict(
        cache_mode=CacheMode.BYPASS,
        markdown_generator=md_gen,
        page_timeout=ac.request_timeout_ms,
        wait_until=wait_until,
        delay_before_return_html=delay,
        word_count_threshold=ac.word_count_threshold,
        excluded_tags=excluded_tags,
        excluded_selector=excluded_selector,
        remove_forms=ac.remove_forms,
        exclude_external_links=ac.exclude_external_links,
        exclude_social_media_links=ac.exclude_social_media_links,
        exclude_external_images=ac.exclude_external_images,
        js_code=js_code,
    )
    if not scopeless_fallback:
        if rule.primary_target:
            kwargs["css_selector"] = rule.primary_target
            kwargs["target_elements"] = [rule.primary_target]
        elif rule.css_selector:
            kwargs["css_selector"] = rule.css_selector
        if rule.target_elements and not rule.primary_target:
            kwargs["target_elements"] = list(rule.target_elements)
        elif use_te:
            te = list(ac.target_elements) if ac.target_elements else list(DEFAULT_TARGET_ELEMENTS)
            kwargs["target_elements"] = te

    return CrawlerRunConfig(**kwargs)


def _run_config_fallback(cfg: BridgeConfig, pending: PendingArticle, rule: PlatformRule) -> CrawlerRunConfig:
    """Retry without target_elements when scoped extraction yields empty markdown."""
    return _run_config(cfg, pending, rule=rule, scopeless_fallback=True)


def _markdown_from_result(
    result,
    cfg: BridgeConfig,
    pending: PendingArticle,
    rule: PlatformRule,
) -> str:
    """Prefer fit_markdown or raw per platform rule; then post-process pipeline."""
    m = result.markdown
    if m is None:
        return ""
    fit = (getattr(m, "fit_markdown", None) or "").strip()
    raw = str(m).strip()
    if rule.prefer_raw_markdown and raw:
        base = raw
    elif fit and (
        len(fit) >= 120
        or (len(fit) >= 60 and len(fit) >= 0.12 * max(len(raw), 1))
    ):
        base = fit
    else:
        base = raw
    processed = finalize_article_markdown(
        base,
        platform_id=pending.platform_id,
        hot_summary=pending.hot_summary,
        title=pending.title,
        cfg=cfg,
        rule=rule,
        base_url=pending.url,
    )
    if not processed.strip() and base.strip():
        logger.warning(
            "post-process emptied markdown for %s; using stripped raw",
            pending.url_norm,
        )
        from hot_content_bridge.markdown_post import strip_boilerplate_markdown

        processed = strip_boilerplate_markdown(
            base, platform_id=pending.platform_id, base_url=pending.url, rule=rule, cfg=cfg
        )
    return processed


def _browser_config(cfg: BridgeConfig) -> BrowserConfig:
    ua = (cfg.article_crawl.user_agent or "").strip()
    if ua:
        return BrowserConfig(headless=True, user_agent=ua, verbose=False)
    return BrowserConfig(headless=True, verbose=False)


async def _crawl_one_url(
    crawler: AsyncWebCrawler,
    pending: PendingArticle,
    run_cfg: CrawlerRunConfig,
    rate_limiter: RateLimiter,
    cfg: BridgeConfig,
) -> CrawlOutcome:
    await rate_limiter.wait_if_needed(pending.url)
    try:
        result = await crawler.arun(url=pending.url, config=run_cfg)
    except Exception as exc:  # pragma: no cover - network
        logger.warning("crawl exception %s: %s", pending.url, exc)
        rate_limiter.update_delay(pending.url, 503)
        return CrawlOutcome(
            url_norm=pending.url_norm,
            news_item_id=pending.news_item_id,
            platform_id=pending.platform_id,
            title_snapshot=pending.title,
            status="failed",
            http_status=None,
            markdown="",
            extracted_title="",
            error=str(exc)[:2000],
            content_sha256="",
        )

    code = result.status_code or (200 if result.success else None)
    rule = rule_for_article(pending.platform_id, pending.url)
    md = _markdown_from_result(result, cfg, pending, rule) if result.success else ""

    if result.success and not md and _uses_scoped_extraction(rule, cfg.article_crawl):
        logger.info("empty markdown after scoped extract, retry scopeless: %s", pending.url)
        try:
            fb_cfg = _run_config_fallback(cfg, pending, rule)
            fb_result = await crawler.arun(url=pending.url, config=fb_cfg)
            if fb_result.success:
                result = fb_result
                code = result.status_code or code
                md = _markdown_from_result(result, cfg, pending, rule)
        except Exception as exc:
            logger.warning("scopeless fallback failed %s: %s", pending.url, exc)

    if result.success and md:
        title = ""
        if getattr(result, "metadata", None) and isinstance(result.metadata, dict):
            title = str(result.metadata.get("title", "") or "")
        sha = content_sha256(md)
        rate_limiter.update_delay(pending.url, int(code or 200))
        return CrawlOutcome(
            url_norm=pending.url_norm,
            news_item_id=pending.news_item_id,
            platform_id=pending.platform_id,
            title_snapshot=pending.title,
            status="success",
            http_status=code,
            markdown=md,
            extracted_title=title,
            error="",
            content_sha256=sha,
        )

    raw_hint = ""
    if result.success and getattr(result, "markdown", None):
        raw_hint = str(result.markdown)[:120].replace("\n", " ")
    err = (result.error_message or "empty_markdown")[:2000]
    if raw_hint:
        err = f"{err} | raw_prefix={raw_hint}"
    rate_limiter.update_delay(pending.url, int(code or 599))
    return CrawlOutcome(
        url_norm=pending.url_norm,
        news_item_id=pending.news_item_id,
        platform_id=pending.platform_id,
        title_snapshot=pending.title,
        status="failed",
        http_status=code,
        markdown=str(result.markdown or "")[:50000],
        extracted_title="",
        error=err,
        content_sha256="",
    )


async def _crawl_with_retries(
    crawler: AsyncWebCrawler,
    pending: PendingArticle,
    rate_limiter: RateLimiter,
    cfg: BridgeConfig,
    max_retries: int,
) -> CrawlOutcome:
    last: CrawlOutcome | None = None
    attempts = max(1, max_retries + 1)
    for i in range(attempts):
        run_cfg = _run_config(cfg, pending)
        last = await _crawl_one_url(crawler, pending, run_cfg, rate_limiter, cfg)
        if last.status == "success":
            return last
        if i + 1 < attempts:
            await asyncio.sleep(min(8.0, 1.5 * (2**i)))
    assert last is not None
    return last


async def crawl_pending_batch(
    cfg: BridgeConfig,
    pending: List[PendingArticle],
    rate_limiter: RateLimiter,
) -> List[CrawlOutcome]:
    if not pending:
        return []

    ac = cfg.article_crawl
    # 单批在途任务上限 + 批间冷却，把 CPU 峰值与内存占用从 O(全部) 压到 O(批大小)
    batch_size = max(1, int(ac.crawl_batch_size))
    pause_s = max(0.0, float(ac.crawl_batch_pause_s))

    bcfg = _browser_config(cfg)
    outcomes: List[CrawlOutcome] = []
    sem = asyncio.Semaphore(max(1, ac.concurrency))
    retries = ac.max_retries

    batches = [pending[i : i + batch_size] for i in range(0, len(pending), batch_size)]
    logger.info(
        "分批爬取: 共 %d 篇, 批大小 %d, 分 %d 批, 批间冷却 %.1fs",
        len(pending),
        batch_size,
        len(batches),
        pause_s,
    )

    async with AsyncWebCrawler(config=bcfg, verbose=False) as crawler:

        async def one(p: PendingArticle) -> CrawlOutcome:
            async with sem:
                out = await _crawl_with_retries(crawler, p, rate_limiter, cfg, retries)
                upsert_crawl_result(cfg, out)
                return out

        for idx, batch in enumerate(batches, 1):
            started = time.time()
            tasks = [asyncio.create_task(one(p)) for p in batch]
            for coro in asyncio.as_completed(tasks):
                outcomes.append(await coro)
            logger.info(
                "批次 %d/%d 完成: %d 篇, 耗时 %.1fs",
                idx,
                len(batches),
                len(batch),
                time.time() - started,
            )
            # 批间冷却：主动让出 CPU，避免整轮持续满载导致虚机卡死
            if pause_s and idx < len(batches):
                await asyncio.sleep(pause_s)

    return outcomes
