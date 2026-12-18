# coding=utf-8
"""Load bridge YAML config with defaults."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class TrendRadarPaths:
    """Paths to trendRadar installation and its config."""

    root: Path = field(default_factory=lambda: Path("trendRadar"))
    # Relative to `root` (trendRadar project directory)
    config_yaml: Path = field(default_factory=lambda: Path("config/config.yaml"))


@dataclass
class PipelineDaemonSettings:
    """Background hot list + article crawl scheduler."""

    enabled: bool = True
    run_on_startup: bool = True
    hotlist_interval_minutes: int = 30
    initial_delay_seconds: int = 5
    # False = fetch-hotlist-only (always collects); True = full trendradar (may skip per schedule)
    full_trendradar_sync: bool = False
    crawl_after_hotlist: bool = True
    # 每轮正文爬取上限（0 = 不限制）。与 max_urls_per_run 共同构成硬上限
    crawl_limit_per_run: int = 60

    # --- 跨 daemon 全局互斥 ---
    # 热榜管道与 RSS 同步最终都驱动同一个 Playwright，必须串行化
    run_lock_enabled: bool = True
    run_lock_path: str = "/tmp/hot_content_bridge.pipeline.lock"

    @property
    def hotlist_interval_seconds(self) -> int:
        return int(self.hotlist_interval_minutes) * 60


@dataclass
class ArticleCrawlSettings:
    # 单轮最多处理的 URL 数（0 = 不截断）。Playwright 渲染开销大，建议设上限
    max_urls_per_run: int = 60
    # 同时执行的爬取数。每篇都要拉起无头浏览器渲染，4 核虚机建议 1
    concurrency: int = 1
    per_domain_min_delay_s: float = 1.5
    per_domain_max_delay_s: float = 3.5
    request_timeout_ms: int = 60000
    max_retries: int = 2
    top_rank_only: int = 0  # 0 = no filter; else only rank <= N
    skip_domains: List[str] = field(default_factory=list)
    user_agent: str = ""
    crawl_config_hash: str = "v2-main-content"
    # true = 每轮重爬已成功文章（用于强制刷新正文，代价极高，默认关闭）
    recrawl_success: bool = False

    # --- 分批削峰 ---
    # 单批在途任务上限：避免一次性为数百篇创建 task 导致内存/句柄与 CPU 同时峰值
    crawl_batch_size: int = 8
    # 批间冷却秒数：主动让出 CPU，压低峰值负载
    crawl_batch_pause_s: float = 2.0

    # --- Main content extraction (crawl4ai) ---
    # content_filter: "bm25" = relevance to hot-list title (recommended), "pruning" = density tree prune
    content_filter: str = "bm25"
    bm25_threshold: float = 0.48
    bm25_use_stemming: bool = False
    bm25_language: str = "english"
    pruning_threshold: float = 0.52

    word_count_threshold: int = 12
    delay_before_return_html: float = 0.35
    wait_until: str = "domcontentloaded"

    remove_forms: bool = True
    exclude_external_links: bool = True
    exclude_social_media_links: bool = True
    exclude_external_images: bool = False  # keep article body images in markdown

    markdown_ignore_links: bool = True
    post_strip_boilerplate: bool = True

    use_target_elements: bool = False

    excluded_tags: Optional[List[str]] = None
    excluded_selector: Optional[str] = None
    target_elements: Optional[List[str]] = None


@dataclass
class WeChatBodySettings:
    """微信公众号正文保真与清洗（仅对 mp.weixin.qq.com 生效）。"""

    enabled: bool = True
    # 保留居中格式（公众号大量句子居中）
    preserve_center: bool = True
    # 保留加粗/红色等行内样式（内联 HTML）
    preserve_inline_style: bool = True
    # 视频：保留封面 + 原视频链接（默认仅封面）
    keep_video_link: bool = True
    # 表情识别尺寸兜底阈值（px）：naturalWidth/Height 同时 <= 该值且接近正方形视为表情
    emoji_max_size: int = 64
    # 结束语词表合并方式：append=在内置词表上追加；override=完全替换
    ending_keywords_mode: str = "append"
    # 可配置结束语词（与内置词表按 mode 合并）
    ending_keywords: List[str] = field(default_factory=list)


@dataclass
class ArticleAnalysisSettings:
    """抓取后自动对热榜文章跑 AI 分析并暖缓存。"""
    enabled: bool = True          # 抓取完成后是否自动分析
    concurrency: int = 2          # 并发分析线程数（受 LLM 速率限制约束）


@dataclass
class RssSyncDaemonSettings:
    """RSS 同步守护进程配置（轻量轮询 + 条件 GET）。"""

    enabled: bool = True
    run_on_startup: bool = True
    initial_delay_seconds: int = 15
    # 默认 5 分钟轮询；想接近实时可降到 60s（配合条件 GET 仍低成本）
    rss_poll_interval_seconds: int = 300
    crawl_after_poll: bool = True
    # 每轮每个源最多爬取的新条目数，避免突发洪峰
    crawl_limit_per_run: int = 50
    max_concurrent: int = 3


@dataclass
class BridgeConfig:
    trendradar: TrendRadarPaths = field(default_factory=TrendRadarPaths)
    article_crawl: ArticleCrawlSettings = field(default_factory=ArticleCrawlSettings)
    pipeline_daemon: PipelineDaemonSettings = field(default_factory=PipelineDaemonSettings)
    rss_sync: RssSyncDaemonSettings = field(default_factory=RssSyncDaemonSettings)
    analysis: ArticleAnalysisSettings = field(default_factory=ArticleAnalysisSettings)
    wechat_body: WeChatBodySettings = field(default_factory=WeChatBodySettings)

    @property
    def data_dir(self) -> Path:
        """Resolve trendRadar storage data_dir (local.output)."""
        cfg = self._raw_tr_config.get("storage", {}) or {}
        local = cfg.get("local", {}) or {}
        rel = local.get("data_dir", "output")
        root = self.trendradar.root.resolve()
        return (root / rel).resolve()

    _raw_tr_config: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def load(
        cls,
        path: Optional[Path] = None,
        trendradar_config: Optional[Path] = None,
    ) -> "BridgeConfig":
        p = path or Path(__file__).resolve().parent / "config.yaml"
        data: Dict[str, Any] = {}
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}

        tr = data.get("trendradar", {}) or {}
        root = Path(tr.get("root", "trendRadar"))
        cfg_yaml = Path(tr.get("config_yaml", "config/config.yaml"))
        if trendradar_config:
            cfg_yaml = Path(trendradar_config)

        raw_tr: Dict[str, Any] = {}
        cfg_abs = cfg_yaml if cfg_yaml.is_absolute() else (root / cfg_yaml).resolve()
        if cfg_abs.exists():
            with open(cfg_abs, "r", encoding="utf-8") as f:
                raw_tr = yaml.safe_load(f) or {}

        ac = data.get("article_crawl", {}) or {}
        cf_raw = (ac.get("content_filter") or "").strip().lower()
        if cf_raw in ("bm25", "pruning"):
            content_filter = cf_raw
        elif ac.get("use_pruning_filter") is True:
            content_filter = "pruning"
        elif ac.get("use_pruning_filter") is False:
            content_filter = "bm25"
        else:
            content_filter = "bm25"

        article = ArticleCrawlSettings(
            max_urls_per_run=int(ac.get("max_urls_per_run", 60)),
            concurrency=int(ac.get("concurrency", 1)),
            per_domain_min_delay_s=float(ac.get("per_domain_min_delay_s", 1.5)),
            per_domain_max_delay_s=float(ac.get("per_domain_max_delay_s", 3.5)),
            request_timeout_ms=int(ac.get("request_timeout_ms", 60000)),
            max_retries=int(ac.get("max_retries", 2)),
            top_rank_only=int(ac.get("top_rank_only", 0)),
            skip_domains=list(ac.get("skip_domains", []) or []),
            user_agent=str(ac.get("user_agent", "") or ""),
            crawl_config_hash=str(ac.get("crawl_config_hash", "v2-main-content")),
            recrawl_success=bool(ac.get("recrawl_success", False)),
            crawl_batch_size=int(ac.get("crawl_batch_size", 8)),
            crawl_batch_pause_s=float(ac.get("crawl_batch_pause_s", 2.0)),
            content_filter=content_filter,
            bm25_threshold=float(ac.get("bm25_threshold", 0.48)),
            bm25_use_stemming=bool(ac.get("bm25_use_stemming", False)),
            bm25_language=str(ac.get("bm25_language", "english")),
            pruning_threshold=float(ac.get("pruning_threshold", 0.52)),
            word_count_threshold=int(ac.get("word_count_threshold", 12)),
            delay_before_return_html=float(ac.get("delay_before_return_html", 0.35)),
            wait_until=str(ac.get("wait_until", "domcontentloaded")),
            remove_forms=bool(ac.get("remove_forms", True)),
            exclude_external_links=bool(ac.get("exclude_external_links", True)),
            exclude_social_media_links=bool(ac.get("exclude_social_media_links", True)),
            exclude_external_images=bool(ac.get("exclude_external_images", False)),
            markdown_ignore_links=bool(ac.get("markdown_ignore_links", True)),
            post_strip_boilerplate=bool(ac.get("post_strip_boilerplate", True)),
            use_target_elements=bool(ac.get("use_target_elements", False)),
            excluded_tags=ac.get("excluded_tags"),
            excluded_selector=ac.get("excluded_selector"),
            target_elements=ac.get("target_elements"),
        )

        pd = data.get("pipeline_daemon", {}) or {}
        pipeline_daemon = PipelineDaemonSettings(
            enabled=bool(pd.get("enabled", True)),
            run_on_startup=bool(pd.get("run_on_startup", True)),
            hotlist_interval_minutes=int(pd.get("hotlist_interval_minutes", 30)),
            initial_delay_seconds=int(pd.get("initial_delay_seconds", 5)),
            full_trendradar_sync=bool(pd.get("full_trendradar_sync", False)),
            crawl_after_hotlist=bool(pd.get("crawl_after_hotlist", True)),
            crawl_limit_per_run=int(pd.get("crawl_limit_per_run", 60)),
            run_lock_enabled=bool(pd.get("run_lock_enabled", True)),
            run_lock_path=str(pd.get("run_lock_path", "/tmp/hot_content_bridge.pipeline.lock")),
        )

        an = data.get("analysis", {}) or {}
        analysis = ArticleAnalysisSettings(
            enabled=bool(an.get("enabled", True)),
            concurrency=int(an.get("concurrency", 2)),
        )

        rs = data.get("rss_sync", {}) or {}
        rss_sync = RssSyncDaemonSettings(
            enabled=bool(rs.get("enabled", True)),
            run_on_startup=bool(rs.get("run_on_startup", True)),
            initial_delay_seconds=int(rs.get("initial_delay_seconds", 15)),
            rss_poll_interval_seconds=int(rs.get("rss_poll_interval_seconds", 300)),
            crawl_after_poll=bool(rs.get("crawl_after_poll", True)),
            crawl_limit_per_run=int(rs.get("crawl_limit_per_run", 50)),
            max_concurrent=int(rs.get("max_concurrent", 3)),
        )

        wb = data.get("wechat_body", {}) or {}
        wechat_body = WeChatBodySettings(
            enabled=bool(wb.get("enabled", True)),
            preserve_center=bool(wb.get("preserve_center", True)),
            preserve_inline_style=bool(wb.get("preserve_inline_style", True)),
            keep_video_link=bool(wb.get("keep_video_link", True)),
            emoji_max_size=int(wb.get("emoji_max_size", 64)),
            ending_keywords_mode=str(wb.get("ending_keywords_mode", "append")).strip().lower() or "append",
            ending_keywords=list(wb.get("ending_keywords", []) or []),
        )

        return cls(
            trendradar=TrendRadarPaths(root=root, config_yaml=cfg_abs),
            article_crawl=article,
            pipeline_daemon=pipeline_daemon,
            rss_sync=rss_sync,
            analysis=analysis,
            wechat_body=wechat_body,
            _raw_tr_config=raw_tr,
        )
