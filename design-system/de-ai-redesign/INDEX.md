# 去 AI 化重设计 · 交付总索引（De-AI Redesign · Deliverables）

基于 **Free News — Magazine Figma Template**（杂志编辑式排版）改造的「热点发现平台」19 页设计规范。

## 交付物清单

| 文件 | 说明 |
|---|---|
| [`DESIGN_SPEC.md`](./DESIGN_SPEC.md) | 主设计规范：设计哲学、色彩 / 字体 / 间距 / 圆角 / 阴影 / 组件 / 交互 / 无障碍，与 token 一一对应 |
| [`figma-tokens.json`](./figma-tokens.json) | 可导入 Figma 的 Design Tokens（Tokens Studio / Variables 兼容），字段对齐 `src/theme/tokens.js` |
| [`pages/*.md`](./pages) | 逐页 Figma 画板布局（1440×N，标注「对应杂志模板区块 → 改造点」+ 状态变体） |
| `INDEX.md`（本文件） | 总索引与落地指引 |

## 19 页映射（按产品逻辑顺序）

| # | 页面 | 文件 | 对应杂志模板区块 | 核心保留功能 |
|---|---|---|---|---|
| 1 | 登录 Login | [`01-login.md`](./pages/01-login.md) | 封面 Cover | 账号密码 / 记住我 / 错误态 |
| 2 | 概览 Overview | [`02-overview.md`](./pages/02-overview.md) | 首页 Featured | 首页聚合统计与入口 |
| 3 | 热榜总览 Hotspots | [`03-hotspots.md`](./pages/03-hotspots.md) | 首页多栏网格 | 统计/筛选/视图/分页/收藏 |
| 4 | 内容详情 ArticleDetail | [`04-article-detail.md`](./pages/04-article-detail.md) | 文章正文页 | hero 图 / byline / 正文 / 相关推荐 |
| 5 | 智能助理 Assistant | [`05-assistant.md`](./pages/05-assistant.md) | 专栏对话手记 | 编辑式对话气泡（去机器感） |
| 6 | AI 分析 AIAnalysis | [`06-ai-analysis.md`](./pages/06-ai-analysis.md) | 数据专栏 / 图表页 | 趋势图 / 结论卡片 |
| 7 | AI 配置 AIConfig | [`07-ai-config.md`](./pages/07-ai-config.md) | 设置段落 | 模型 / 密钥 / 参数 |
| 8 | 智能体配置 AgentConfig | [`08-agent-config.md`](./pages/08-agent-config.md) | 设置段落 | 智能体编排 |
| 9 | 关键词 Keywords | [`17-keywords.md`](./pages/17-keywords.md) | 栏目 / 标签管理 | 分组卡 / 词标签流 / 增删 |
| 10 | 素材库 Materials | [`09-materials.md`](./pages/09-materials.md) | 图集 / 画廊 | 素材网格 / 上传 |
| 11 | 通知 Notifications | [`10-notifications.md`](./pages/10-notifications.md) | 信箱 / 列表 | 通知列表 / 已读 |
| 12 | 通知存储 NotifyStorage | [`11-notify-storage.md`](./pages/11-notify-storage.md) | 归档列表 | 归档查询 |
| 13 | 公众号 WeChat | [`12-wechat.md`](./pages/12-wechat.md) | 栏目列表 | 公众号采集管理 |
| 14 | 数据源 Sources | [`13-sources.md`](./pages/13-sources.md) | 订阅源列表 | 数据源增删 / 状态 |
| 15 | 内容策略 ContentPolicy | [`14-content-policy.md`](./pages/14-content-policy.md) | 规范 / 条例页 | 策略规则表 |
| 16 | 设置 Settings | [`15-settings.md`](./pages/15-settings.md) | 设置 / 关于 | 外观 / 通用 / 通知 |
| 17 | 个人资料 ProfilePage | [`16-profile.md`](./pages/16-profile.md) | 作者 / 关于 | 头像 / 简介 / 偏好 |
| 18 | 系统配置 SystemConfig | [`18-system-config.md`](./pages/18-system-config.md) | 设置 + 数据表 | 全局开关 / 高级参数 |
| 19 | 用户管理 UserManagement | [`19-user-management.md`](./pages/19-user-management.md) | 撰稿人列表 | 角色 / 状态 / 邀请 |

> 注：页码按创建顺序编号，`17-keywords` 在逻辑上属于第 9 项（关键词管理），功能完整无遗漏。

## 在 Figma 中落地（3 步）

1. **导入配色与字体**：Figma 打开 Free News 模板 → 安装 **Tokens Studio for Figma** → 导入 `figma-tokens.json` → 应用为 Variables（森绿/赤陶橙/纸感米白 + Noto Serif SC 即刻生效）。
2. **按画板改造**：依次打开 `pages/*.md`，按「对应杂志模板区块 → 改造点」在模板对应页面套用新组件与间距。
3. **校验**：对照 `DESIGN_SPEC.md` 第 7–9 节（图标 / 交互 / 无障碍）走查；深色模式切换 Variables 模式即可预览。

## 设计系统同步（可选落地代码）

`figma-tokens.json` 字段已对齐 `web/frontend/src/theme/tokens.js`。如需落地前端，可将取值同步进 `tokens.js` / `index.css` / `antdTheme.js`（仅改取值，保留字段名，避免破坏页面引用）。
