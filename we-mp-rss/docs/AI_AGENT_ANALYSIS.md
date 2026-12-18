# We-MP-RSS 项目全面分析报告

> 分析对象：`/home/ceshi/testplatv1/we-mp-rss`（微信公众平台 RSS 订阅助手）
> 分析时间：2026-07-16
> 服务状态：✅ 已启动并验证（`0.0.0.0:8001`，HTTP 200，FastAPI + Uvicorn）
> 文档定位：面向"引入 / 增强 AI 与智能体（Agent）能力"的机会挖掘与落地路线

---

## 1. 项目概述

We-MP-RSS（简称 WeRSS）是一个用于**订阅、抓取、管理与分发微信公众号内容**的工具，核心能力是把微信公众号变成可订阅的 RSS 源，并提供网页管理后台、定时采集、多级节点级联、Webhook 消息推送、多格式导出等能力。

**关键事实**
- 技术栈：后端 **Python + FastAPI**（异步 + Playwright 浏览器驱动），前端 **Vue 3 + Vite**，数据层 **SQLite（默认）/ MySQL**。
- 规模：后端 62 个 `.py` 模块（core/apis/jobs/driver/tools/views），前端约 2.8 万文件（构建产物为主），另有 `qtserver`（MQTT 桌面端）。
- 运行方式：`python3 main.py -job True -init True`（初始化 + 队列 + 调度 + 网关/级联 + HTTP 服务）。
- 启动验证：端口 8001 监听正常，`/docs`、`/mps`、`/tags`、`/rss` 均返回 200。
- 当前 AI 集成度：**零**。全仓搜索 `openai/langchain/embeddings/llm/summary/摘要/分类/推荐` 等关键词，**无任何匹配**。所有"智能"仅停留在**规则（正则 / CSS 选择器）** 与 **负载均衡（选最轻节点）** 层面。

> 结论：WeRSS 已具备一条**工程化、高完成度**的"抓取 → 清洗 → 调度 → 分发 → 导出"数据管线，但**内容理解层完全空白**。这正是引入 AI 智能体价值最高、侵入性最低的位置。

---

## 2. 技术架构总览

```
┌─────────────────────────────────────────────────────────────┐
│                      前端 (Vue3 + Vite)                      │
│              web_ui/src → static/ (构建产物)                 │
└───────────────────────────┬─────────────────────────────────┘
                            │ HTTP / WebSocket (/ws 实时队列)
┌───────────────────────────▼─────────────────────────────────┐
│                   FastAPI 网关 (web.py)                      │
│   apis/: article / mps / rss / tags / message_task /         │
│         cascade / filter_rule / export / user / auth / ...   │
└───┬───────────┬──────────────┬──────────────┬────────────────┘
    │           │              │              │
┌───▼───┐ ┌─────▼─────┐ ┌──────▼──────┐ ┌─────▼──────┐
│ Jobs  │ │  Driver   │ │   Core      │ │  Cascade   │
│ 调度  │ │ Playwright│ │ 清洗/队列   │ │ 父子节点   │
│ cron  │ │ 微信抓取  │ │ 缓存/RSS    │ │ 任务分发   │
└───────┘ └───────────┘ └─────────────┘ └────────────┘
    │           │              │
┌───▼───────────▼──────────────▼──────────────────────────────┐
│  数据层：SQLite/MySQL  ·  Redis/内存 队列  ·  文件系统(data/)  │
└─────────────────────────────────────────────────────────────┘
```

**核心子系统与职责**

| 子系统 | 关键路径 | 职责 |
|--------|----------|------|
| 采集驱动 | `driver/wxarticle.py`, `driver/wx.py`, `driver/playwright_driver.py` | Playwright 渲染微信文章页、提取正文与元信息、登录与 cookie 刷新 |
| 抓取编排 | `core/wx/base.py`（`WxGather`）、`core/article_content.py` | 三种抓取模式（app/web/api）路由、分页拉取、正文补抓与降级 |
| 调度 | `core/task.py`（`TaskScheduler`）、`jobs/mps.py`、`jobs/fetch_no_article.py` | 基于 cron 的公众号采集、无正文文章自动补抓 |
| 队列 | `core/queue/queue.py` | `TaskQueue` / `ContentTaskQueue`，Redis 持久化 + 内存降级，最多重试 3 次 |
| 级联 | `core/cascade.py`、`jobs/cascade_*.py` | 父/子节点架构，智能选择最轻节点分配公众号，原子认领互斥 |
| 清洗 | `apis/filter_rule.py`、`core/content_format.py`、`tools/htmltools.py` | 规则式 HTML 过滤（ID/Class/选择器/正则）+ 格式转换（text/markdown） |
| 通知 | `core/notice/`、`jobs/notice.py`、`jobs/webhook.py` | 钉钉/飞书/企微/Bark/自定义 Webhook 多通道推送，Jinja2 模板渲染 |
| 导出 | `apis/export.py`、`doc2pdf/`、`tools/mdtools/` | 文章导出 md/docx/pdf/json |

---

## 3. 核心模块深度分析

### 3.1 数据采集与正文抽取
- **`driver/wxarticle.py::WXArticleFetcher.get_article_content`**：用 Playwright 打开微信文章 → 检测 6 类异常态（环境异常/已删除/审核中/违规等）→ 抽取标题、作者、描述、题图、`#js_content` 正文 HTML、发布时间、`article_type`（图文/视频/音频/贴图）。
- **`Web.clean_article_content`**：`fix_images`（data-src→src）→ `apply_filter_rules`（过滤规则）→ `clean_html`（去噪）。
- **`core/article_content.py::sync_article_content`**：补抓无正文文章，`has_content` 去重标记；`fetch_article_content` 支持 web/api 顺序降级。
- **`core/wx/base.py::WxGather.FillBack`**：把平台返回字段映射为 Article 字典入库。

### 3.2 调度与定时任务
- 全部由 `core/task.py` 的 `TaskScheduler`（cron）驱动，在 `main.py` 统一启动。
- `jobs/mps.py::do_job` 是真正执行体：抓取 → `web_hook` 推送 → 级联上报 → 清除环境异常。
- `jobs/fetch_no_article.py` 定时补抓；`jobs/notice.py` 系统通知；`jobs/taskmsg.py` 消息任务；`jobs/failauth.py` 失效告警。

### 3.3 级联系统（Cascade）—— 现有"最智能"的部分
- **`jobs/cascade_task_dispatcher.py::select_node_for_feed`**：按 quota 配额 → 选 `current_tasks` 最小的在线节点（**负载最轻优先**）。
- 支持 allocation 拆分、原子认领（互斥）、超时回收（30min）、子节点轮询拉取（30s）。
- 结论：当前分配策略是**静态启发式**，无预测、无学习。是引入"强化调度 Agent"的最佳切入点。

### 3.4 内容清洗与格式
- **过滤规则**：`remove_ids / remove_classes / remove_selectors / remove_attributes / remove_regex / remove_normal_tag / priority`，纯规则，无语义识别。
- **格式转换**：`core/content_format.py::format_content` → `text`（去标签）/ `markdown`（markdownify）。
- **模板引擎**：`core/lax/template_parser.py`（66KB，Jinja2 风格），用于 webhook/消息渲染。

### 3.5 标签 / 分类系统（关键空白）
- **`apis/tags.py`**：标签**纯手动** CRUD（`TagsModel`: id/name/cover/intro/mps_id/status）。
- 文章带 `show_type` 但属微信原始字段（图文/视频），**非语义分类**。
- **当前完全没有自动分类、聚类、内容理解逻辑** —— 这是 AI 增强的核心缺口。

### 3.6 队列与任务状态
- `core/queue/queue.py`：主队列 + 内容补抓队列，Redis 持久化、内存降级、重试、历史、`_broadcast_queue_status` 经 WebSocket 实时推送。
- `apis/task_queue.py`：状态查询、历史分页、清空、调度器 jobs、`/ws` 鉴权实时推送。

---

## 4. AI / 智能体能力增强场景（重点）

> 以下 12 个场景均标注**可无侵入挂接的具体代码位置**，并区分「现状 / AI 增强方案 / 智能体能力类型 / 价值」。

### 场景 1：文章智能摘要生成
- **挂接位置**：`core/article_content.py::sync_article_content`（当前 `Web.get_description` 仅取前 200 字纯文本截断）。
- **现状**：摘要 = 正文前 N 字硬截断，无语义。
- **AI 方案**：落库前调用 LLM 生成结构化摘要（要点 / 一句话 / 关键词），存入 `description` 或新增 `summary` 字段。
- **智能体能力**：内容理解（自动摘要）。
- **价值**：RSS/推送内容可读性显著提升；为下游推荐、周报提供原料。

### 场景 2：AI 自动标签 / 语义分类
- **挂接位置**：`jobs/article.py::UpdateArticle` 或 `core/wx/base.py::FillBack` 之后。
- **现状**：`apis/tags.py` 纯手动，无自动分类；`show_type` 非语义。
- **AI 方案**：分类/打标 Agent 基于正文 + 标题 + 公众号画像，自动归类到标签体系（零样本分类 / 自定义 taxonomy），并关联 `mps_id`；对未知类目可自提议新标签（需人工确认闭环）。
- **智能体能力**：内容理解 + 自主决策（是否需要新建标签）+ 规划（批量回溯历史文章打标）。
- **价值**：从"手动维护标签"升级为"自组织知识库"，是个性化推荐与检索的基础。

### 场景 3：正文内容降噪（AI vs 规则）
- **挂接位置**：`driver/wxarticle.py::Web.clean_article_content` + `apis/filter_rule.apply_filter_rules`。
- **现状**：纯靠 CSS 选择器 / 正则，对"诱导关注""二维码""伪装广告"等语义噪声无效。
- **AI 方案**：视觉/语义模型识别非正文块 → 动态生成/优化过滤规则（规则可沉淀为 `FilterRule` 入库）。
- **智能体能力**：内容理解 + 规则自动生成（自我改进闭环）。
- **价值**：清洗质量从"规则维护"升级为"自适应"，降低人工调规则成本。

### 场景 4：抓取失败自愈 Agent
- **挂接位置**：`jobs/mps.py::do_job` 的 `except` 分支；`core/article_content.py` 降级逻辑。
- **现状**：失败仅 `print_error` + 重试，无根因分析。
- **AI 方案**：Agent 分析失败原因（风控 / 删除 / 环境异常 / 网络抖动）→ 自主决策：切换代理、换级联子节点、调整抓取策略、退避重试；并将处置经验写入知识库。
- **智能体能力**：自主决策 + 规划与执行 + 错误自愈。
- **价值**：提升采集成功率与稳定性，减少运维介入。

### 场景 5：级联智能调度（强化分配策略）
- **挂接位置**：`jobs/cascade_task_dispatcher.py::select_node_for_feed`。
- **现状**：只按 quota + 最小负载，无预测。
- **AI 方案**：预测式调度 Agent —— 基于历史抓取耗时、节点成功率、时段风控概率、账号热度，动态分配公众号与配额；可在线 A/B 验证策略收益。
- **智能体能力**：规划与执行 + 优化决策（强化学习式）。
- **价值**：在多变的风控环境下提升整体吞吐与节点利用率。

### 场景 6：公众号 / 文章质量与风控预警 Agent
- **挂接位置**：`apis/env_exception.py` + `core/redis_client.clear_env_exception`（于 `jobs/mps.py::do_job` 采集成功后清除）。
- **现状**：仅记录环境异常计数，无预测。
- **AI 方案**：LLM 分析风控文案模式，预测哪些账号即将被封/降权，提前告警并自动降低其采集频率。
- **智能体能力**：内容理解 + 预测性决策。
- **价值**：降低账号整体失效率，保护采集资产。

### 场景 7：智能消息 / Webhook 内容生成
- **挂接位置**：`jobs/webhook.py::send_message` / `call_webhook` 的 `TemplateParser` 模板。
- **现状**：模板 + 变量占位，内容是原始文章。
- **AI 方案**：Agent 按场景生成"每日精选摘要""行业快报""热点综述"等富内容，再套模板推送；支持多通道差异化文案（飞书长文 / 企微卡片 / 邮件）。
- **智能体能力**：内容生成 + 规划（编排多篇 → 一期推送）。
- **价值**：从"转发原文"升级为"编辑级内容运营"。

### 场景 8：文章语义去重与聚类
- **挂接位置**：`apis/article.py`（去重逻辑）/ `jobs/article.py::UpdateArticle`。
- **现状**：字段级去重（url/标题），同主题多源报道无法合并。
- **AI 方案**：embedding 语义去重 + 事件聚类（同一事件的多篇报道聚为一簇，生成"事件综述"）。
- **智能体能力**：内容理解 + 聚类决策。
- **价值**：减少信息冗余，形成"事件级"而非"文章级"视图。

### 场景 9：个性化推荐 Agent
- **挂接位置**：RSS 生成 `core/rss.py` + `apis/rss.py`（已有 `is_read` / `is_favorite` 行为字段）。
- **现状**：RSS 为全量/按公众号，无个性化；标签体系未利用。
- **AI 方案**：基于阅读/收藏行为 + 语义标签 + 协同信号，生成**个性化 RSS Feed / 每日推荐**，支持"只看某领域""忽略某来源"。
- **智能体能力**：个性化决策 + 规划（用户画像持续演进）。
- **价值**：从"订阅源"升级为"懂我的信息流"，核心体验跃迁。

### 场景 10：自动导出 / 知识库构建（Agent 编排）
- **挂接位置**：`apis/export.py` + `doc2pdf/dpdf.py` + `tools/mdtools/`。
- **现状**：手动选文章导出 md/docx/pdf。
- **AI 方案**：编排 Agent 自动将高价值文章按主题聚合成**周报/期刊**（md→docx→pdf），或写入向量库供 RAG 检索；可定时触发并推送。
- **智能体能力**：规划与执行（多步工具调用）+ 内容生成。
- **价值**：把"采集工具"升级为"自动知识运营"，直接产出可交付物。

### 场景 11：自然语言查询 / 管理 Copilot
- **挂接位置**：`apis/` 全量 REST 接口（天然工具化）。
- **AI 方案**：对话式 Agent，用自然语言完成操作，例如："把某公众号最近 10 篇技术文导出 PDF 并推送到飞书""统计本月 AI 类文章占比"。Agent 将自然语言 → 调用现有 API 工具 → 执行。
- **智能体能力**：规划与执行（工具调用）+ 自然语言交互。
- **价值**：降低后台操作门槛，让非技术用户也能驾驭全套能力。

### 场景 12：抓取策略自适应 Agent（反爬对抗闭环）
- **挂接位置**：`driver/anti_crawler_config.py` + `driver/user_agent.py` + `core/wx/base.py::Wait`（随机等待）。
- **AI 方案**：Agent 监控风控信号（异常态频率、封禁模式）→ 自动调节 UA 池、滚动行为、请求间隔、代理轮换，形成对抗—反馈闭环。
- **智能体能力**：自主决策 + 持续改进的对抗策略。
- **价值**：在微信持续升级反爬时保持采集可用性。

---

## 5. AI 能力分层与落地路线

将 12 个场景按"投入 / 收益 / 依赖"分为三层，建议**由浅入深**推进：

### 第一层：内容理解（最快见效，低风险）
- 场景 1（AI 摘要）、场景 2（自动标签/分类）、场景 3（AI 降噪）、场景 8（语义去重/聚类）。
- 依赖：一个 LLM/embedding 服务（如混元/DeepSeek/OpenAI）+ 文章入库钩子。
- 落地：在 `UpdateArticle` / `sync_article_content` 处插入异步 Agent 调用，结果落库，前端标签/摘要直接展示。

### 第二层：决策与规划（中等投入，高价值）
- 场景 4（自愈）、场景 5（智能调度）、场景 6（风控预警）、场景 7（智能推送）、场景 12（反爬对抗）。
- 依赖：Agent 框架（规划+工具调用+记忆），可复用现有 `TaskQueue` / `cascade` 作为执行基座。
- 落地：以"失败处置""调度策略""预警"为 Agent 的 observability 入口，逐步接管规则逻辑。

### 第三层：自主智能体（长期，体验跃迁）
- 场景 9（个性化推荐）、场景 10（知识库编排）、场景 11（自然语言 Copilot）。
- 依赖：用户行为数据、向量库（RAG）、多步 Agent 编排与权限沙箱。
- 落地：在现有 REST API 之上封装"工具集"，由 Agent 统一编排，形成产品级智能体入口。

### 推荐的统一接入点（Architecture）
建议在 `core/` 下新增 **`core/ai/`** 模块：
- `core/ai/llm.py`：LLM/embedding 客户端抽象（统一接口，可切换模型）。
- `core/ai/agent.py`：Agent 基类（规划/工具注册/记忆）。
- `core/ai/skills/`：把上述能力封装为可注册 Skill（摘要、分类、去重、调度、Copilot…）。
- 通过配置 `config.yaml` 的 `AI.ENABLED`、`AI.PROVIDER`、`AI.API_KEY` 开关，保持无 AI 时仍可运行。

---

## 6. 总体结论

1. **服务已就绪**：we-mp-rss 已成功启动于 `0.0.0.0:8001`，API/前端/RSS 全部可用。
2. **工程基座扎实**：采集（Playwright）、清洗（规则）、调度（cron+Redis 队列）、级联（父子分发）链路完整，是承载 AI 的理想底座。
3. **AI 层为零，机会巨大**：12 个高价值增强点均可在现有清晰接口边界（落库回调、webhook、调度策略、RSS 生成、导出）处**无侵入插入智能体能力**。
4. **建议路径**：先以"内容理解层"（摘要/分类/去重）切入验证 ROI，再以"决策规划层"（自愈/调度/预警）深化，最终演进为"自主智能体"（推荐/Copilot/知识库），并统一收敛到 `core/ai/` 模块化架构。

---

*附录：本报告基于代码静态分析（core/apis/jobs/driver/tools 共 62 个后端模块）与服务运行态验证得出；前端构建产物未逐行审计，AI 能力现状以全仓关键词检索为据。*
