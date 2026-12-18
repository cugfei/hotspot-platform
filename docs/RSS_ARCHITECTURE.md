# 热点平台 RSS 订阅架构与使用说明

本文档梳理热点平台（整合 TrendRadar + crawl4ai + we-mp-rss）中「RSS 订阅」相关的四类机制、调用链与能力边界，并说明新增的「统一 RSS 订阅 + 定时/近实时爬取正文」能力。

## 一、现有四类 RSS 相关机制

### 1. TrendRadar RSS（配置驱动，已能爬全文，无管理 API）
- **订阅入口**：修改 `trendRadar/config/config.yaml` 的 `rss.feeds` 列表（`id`/`name`/`url`/`max_age_days`）。
- **抓取**：`trendRadar/trendradar/crawler/rss/fetcher.py` 的 `RSSFetcher`（基于 `feedparser`）按 `request_interval` 抖动抓取。
- **爬正文**：`hot_content_bridge` 的 `PipelineDaemon` 调 `run_pipeline_once()` → 抓热榜后用 `crawl_pending_batch()`（crawl4ai）爬条目 URL 全文 → 存入 `hot_content` 表 → AI 分析 → 增量灌 Qdrant。
- **边界**：只能手改 yaml 增删源，没有「订阅管理」API；走重型全量 collect，频率受 `hotlist_interval_seconds` 约束。

### 2. 微信公众号 RSS（已实现、已爬全文）
- **代理客户端**：`app/integrations/wemp_rss_client.py` 代理到独立 `we-mp-rss` 服务（默认 8001）。
- **调度/存储**：`WeChatFeed.crawl_interval`（默认 3600s）定时抓、`WeChatArticle` 存正文；再经 `run_wechat_auto_analysis` 调度 AI 分析 + KB 导入。
- **API**：`app/api/wechat.py`（add/delete/list、fetch、analysis、articles）。
- **边界**：针对公众号场景，非通用 RSS。

### 3. 通用网站 RSS（`WebsiteSource.source_type='rss'`，仅 CRUD，无爬虫）
- **入口**：`app/api/sources.py` 提供网站源 CRUD（`source_type='rss'|'custom'|'api'`、`url`、`css_selector`、`max_age_days`）。
- **边界**：全仓无 worker 消费它去拉取 RSS 并爬正文 —— 这是本次计划要落地的空白（已统一并入 `RssFeed` 模型处理）。

### 4. 输出型 RSS（`Subscription.type='rss'`，平台对外发布）
- **实现**：`app/services/notification_service.py` 把平台热点内容生成 RSS/Atom 供**外部订阅者**拉取（「别人订阅本平台」），非「本平台订阅 RSS」。

## 二、新增：统一 RSS 订阅管理（RSSSyncDaemon）

为覆盖上述 1/3 类（以及将公众号收口），新增：

- **数据模型**（`app/models.py`）：`RssFeed`（订阅源，含 `source_type` = `custom_rss`/`trendradar_rss`/`wechat`）、`RssArticle`（条目 + 正文）。
- **守护进程**（`hot_content_bridge/rss_sync.py`）：`RSSSyncDaemon` 在独立线程按 `rss_poll_interval_seconds`（默认 300s，可配到 60s）轻量轮询。
  - 条件 GET：`If-None-Match`(ETag) / `If-Modified-Since`，命中 304 直接跳过解析，省带宽/CPU。
  - `feedparser` 解析 RSS/Atom；按 `(feed_id, guid)` 去重（DB 唯一约束 + 内存集合）。
  - 仅**新条目**进 crawl4ai（`crawl_pending_batch` + `build_rate_limiter` 限流）爬正文，落 `RssArticle.content`。
  - 每轮 best-effort 触发 `maybe_trigger_kb_import()` 增量灌 Qdrant（复用既有冷却机制防并发）。
  - `source_type='wechat'` 时改为调用 `WempRSSClient.sync_mp_content()` 复用既有公众号爬取链路。
- **API**（`app/api/rss.py`）：订阅 CRUD、批量订阅（`POST /api/rss/feeds/bulk`）、预设清单（`GET /api/rss/presets`）、手动触发（`POST /api/rss/trigger`）、状态与文章查询。
- **调度启动**：`app/main.py` 的 `startup_event` 中并行启动 `RSSSyncDaemon`，`shutdown_event` 停止。

## 三、如何订阅 RSS

### 批量订阅常见源
1. `GET /api/rss/presets` 获取内置常见源清单（阮一峰、少数派、V2EX、酷壳、美团技术团队、Hacker News、36氪、月光博客等）。
2. 勾选后 `POST /api/rss/feeds/bulk`（传所选 id 列表）批量写入，按 `url` 去重。

### 手动订阅特定源
`POST /api/rss/feeds`，字段示例（订阅阮一峰的网络日志）：

| 字段 | 含义 | 示例 |
|---|---|---|
| name | 展示名 | `阮一峰的网络日志` |
| source_type | 源类型 | `custom_rss` |
| url | RSS/Atom 地址 | `https://www.ruanyifeng.com/blog/atom.xml` |
| crawl_interval_seconds | 轮询间隔 | `3600`（想近实时可降到 `300`） |
| max_age_days | 最大保留天数 | `7` |
| enabled | 是否启用 | `true` |
| extra.browser_profile_id | 浏览器/代理（反爬站点用） | 留空 |
| extra.filter_rules | 关键词过滤 | 留空 |

提交后 `RSSSyncDaemon` 即会条件 GET 拉取该 Atom，按 GUID 去重，新文章用 crawl4ai 爬正文入库，并随 KB 调度增量进入知识库。

## 四、性能与权衡
- RSS 无服务端推送，近实时只能通过高频轮询实现；条件 GET + 按 GUID 去重确保每轮只抓变化、只爬新正文，廉价轮询与昂贵全文本爬取解耦。
- 独立调度与重型 `PipelineDaemon` 解耦，互不影响；原热榜/公众号链路完全不动。
