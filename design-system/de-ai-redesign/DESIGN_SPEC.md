# 热点发现平台 · 去 AI 化设计规范（De-AI Redesign Spec）

> 设计系统单一事实源。本规范与 `figma-tokens.json` 一一对应，可 1:1 导入 Figma（Tokens Studio / Variables）并回写 `web/frontend/src/theme`。
> 基础骨架取自 Figma 社区模板 **Free News — Magazine Figma Template**（杂志编辑式排版），在其上做去 AI 化视觉改造。

---

## 1. 设计哲学（基于杂志模板改造）

原平台为「数据密集 Dashboard + 科技蓝 + Fira Code」的组合，带有明显 AI/科技观感。本次改造保留**全部功能与信息架构**，仅重构视觉调性：

- **骨架 = 杂志编辑式排版**：大号衬线标题、多栏网格、主视觉大图（hero）、署名行（byline）、栏目胶囊标签、细分隔线、宽松留白。这天然具备人文温度与专业排版感，是最有效的「去 AI 化」路径。
- **调性 = 融合人文自然**：低饱和森绿 / 赤陶橙 / 纸感米白的大地色系，有机大圆角，柔和低反差阴影（纸感而非玻璃/发光），线性一致图标取代机器人/芯片图标。
- **克制**：无渐变紫蓝、无霓虹发光、无冷硬几何线条、无持续动画（仅加载指示器）、无 emoji 图标。

> 「AI 相关页」（智能助理 / AI 分析 / AI 配置等）不做机器感视觉，改为「编辑式专栏 / 对话手记」版式，弱化「智能体」隐喻。

---

## 2. 色彩系统（Color）

### 2.1 浅色模式（默认）

| 角色 Token | 取值 | 说明 |
|---|---|---|
| `primary` | `#2E5A47` | 主色 · 深森绿（沉稳、自然、专业） |
| `primary-hover` | `#244A3A` | 主色按下/悬停 |
| `secondary` | `#3E7A63` | 辅助绿（次级操作、链接、图表第二色） |
| `cta` | `#C2683F` | 强调 / 行动召唤 · 赤陶橙（暖色点缀，替代原琥珀） |
| `cta-hover` | `#A9572F` | 强调悬停 |
| `background` | `#FAF7F2` | 页面背景 · 纸感米白 |
| `surface` | `#FFFFFF` | 卡片 / 浮层表面 |
| `surface-subtle` | `#F2EDE4` | 次级表面（表头、输入底、分区底） |
| `text` | `#1E2A24` | 正文主文字 · 近墨绿黑 |
| `text-secondary` | `#5A665E` | 次级文字 |
| `text-muted` | `#8A938B` | 弱化文字 / 占位 |
| `border` | `#E4DDD0` | 边框 / 分隔线（暖米灰，浅色可见） |
| `success` | `#4F8A6B` | 成功 / 上升 |
| `warning` | `#D9A441` | 警告 / 注意 |
| `error` | `#B5483A` | 错误 / 下降（砖红，非刺眼纯红） |
| `info` | `#3E7A63` | 信息（复用 secondary 绿） |

### 2.2 深色模式

| 角色 Token | 取值 | 说明 |
|---|---|---|
| `background` | `#16201B` | 深墨绿底 |
| `surface` | `#1F2A24` | 表面 |
| `surface-subtle` | `#26332B` | 次级表面 |
| `text` | `#F1EDE4` | 主文字（暖白） |
| `text-secondary` | `#C2C9C2` | 次级文字 |
| `text-muted` | `#8A938B` | 弱化文字 |
| `border` | `#33423A` | 边框（深底可见） |
| `primary` | `#5E9B82` | 深色下提亮的森绿 |
| `cta` | `#D98A5E` | 提亮的赤陶橙 |

### 2.3 平台色（沿用，降饱和处理以贴合大地色）

| 平台 | 文字色 | 标签底 |
|---|---|---|
| 微博 | `#C0392B` | `rgba(192,57,43,0.10)` |
| 知乎 | `#1F6FB2` | `rgba(31,111,178,0.10)` |
| 头条 | `#B23A2E` | `rgba(178,58,46,0.10)` |
| 抖音 | `#2E5A47` | `rgba(46,90,71,0.08)` |
| B站 | `#C25C82` | `rgba(194,92,130,0.10)` |

### 2.4 热度梯度（替原红/橙/蓝三色，改为自然梯度）

`heat-low #4F8A6B` → `heat-mid #D9A441` → `heat-high #B5483A`（低=绿，中=赭黄，高=砖红），避免纯蓝。

---

## 3. 字体系统（Typography）

去代码感：标题由 Fira Code 改为人文衬线，**正文**改为清晰的人文无衬线。

| 角色 | 字体 | 字重 | 字号阶梯 |
|---|---|---|---|
| 标题 Heading | **Noto Serif SC**（思源宋体） | 600/700 | H1 28 / H2 22 / H3 18 |
| 副标题 Subheading | Noto Serif SC | 500 | 18 / 16 |
| 正文 Body | **Source Han Sans SC / Inter** | 400 | 14（基准） |
| 小字 Caption | Source Han Sans SC / Inter | 400 | 12 |
| 代码 Code | 仅限代码块，降权：`"JetBrains Mono", "Fira Code", monospace` | 400 | 13 |

- 正文行高 **1.7**（杂志阅读感）；标题行高 **1.25**。
- 字间距：中文标题 `letter-spacing: 0.02em`（疏朗）；西文正文 `-0.01em`。
- 字体加载：`Google Fonts` Noto Serif SC + Inter；中文回退 `"PingFang SC","Microsoft YaHei"`。

---

## 4. 间距 / 栅格（Spacing & Grid）

- **8pt 基线**：间距 token = `4 / 8 / 12 / 16 / 24 / 32 / 48 / 64`。
- 内容最大宽 `1280px`（桌面画板 `1440`）；左栏导航 `260px`（收起 `56px`）；顶栏高 `64px`。
- 卡片内边距 `20–24px`；区段间距 `32px`；栏目间以 `1px` 暖灰分隔线（非粗线/发光线）。
- 响应式断点：`375 / 768 / 1024 / 1440`；移动端单列、无横向滚动。

---

## 5. 圆角 / 阴影（Radius & Shadow）

- **圆角**（有机、柔和）：`sm 8 / md 12 / lg 16 / xl 20 / pill 999`。卡片/输入/按钮默认 `md(12)`～`lg(16)`，大图/主视觉 `xl(20)`。
- **阴影**（低反差、大扩散柔光，非发光）：
  - `shadow-soft`：`0 4px 16px rgba(46,90,71,0.08)`
  - `shadow-card`：`0 2px 8px rgba(46,90,71,0.06)`
  - `shadow-pop`：`0 8px 28px rgba(46,90,71,0.12)`（弹层）
  - 深色模式阴影降透明度，改用 `0 2px 12px rgba(0,0,0,0.35)`。
- 禁用发光（`box-shadow` 带高饱和彩色的 blur 光晕）、禁用渐变描边。

---

## 6. 组件样式库（Components）

> 沿用 Ant Design 组件语义，重定义 token 与示例。所有状态：default / hover / focus / disabled / dark。

### 6.1 Button
- 主按钮：底 `primary`、白字、圆角 `md`、高 `40`；hover 底 `primary-hover` + `shadow-soft`；**focus 显式环 `outline: 2px solid rgba(46,90,71,0.35); outline-offset:2px`**。
- 次按钮：透底 + `border` + `text`；hover 底 `surface-subtle`。
- CTA 按钮：底 `cta`、白字（用于「采集/生成/发布」等主行动）。
- 文字按钮：`text` 色 + hover 下划线（非背景块）。
- **禁用**：底 `#E4DDD0`、字 `#8A938B`、无阴影。

### 6.2 Card（热点卡 / 统计卡 / 栏目卡）
- 白底 `surface`、圆角 `lg`、边框 `1px border`、`shadow-card`；hover **仅**边框转 `primary` 20% + `shadow-soft`，**不做缩放**（防布局偏移）。
- 卡片标题：Noto Serif SC 18/600；正文 14、`text-secondary`。
- 杂志式「featured」大卡：左图右文或上图下文，图圆角 `xl`、配 byline（来源 · 时间）。

### 6.3 Tag / 栏目胶囊（Category Pill）
- 圆角 `pill`；平台/栏目标签：底 `platformColor.bg`、字 `platformColor.text`；选中态底 `primary` 12% + 字 `primary`。
- 状态标签：成功绿 / 警告赭 / 错误砖红，均为低饱和。

### 6.4 Input / Select / DatePicker
- 白底、圆角 `md`、边框 `border`；focus 边框 `primary` + 细环；placeholder `text-muted`。
- 搜索框可内嵌 Lucide 线性搜索图标（色 `text-muted`）。

### 6.5 Tabs（栏目切换）
- 下划线式（非粗胶囊堆叠）；激活下划线 `2px primary`；文字 `text-secondary`→`text`（激活）。
- 卡片式 Tabs 仅用于分组筛选，圆角 `md`、选中底 `surface-subtle`。

### 6.6 Table / List（数据列表）
- 表头底 `surface-subtle`、字 `text-secondary`、字号 12、字距 0.04em（栏目感）；行高宽松；行 hover 底 `surface-subtle`。
- 列表项：排名 `#` + 趋势图标（Lucide ArrowUp/Down/Minus，色 success/error/muted）+ 标题 + 热度条 + 平台胶囊。

### 6.7 Menu（左栏导航）
- 分组「栏目」式：组标题小字大写 `text-muted`；项圆角 `md`、选中底 `primary` 12% + 字 `primary` + 左侧 `3px primary` 指示条（非发光）。

### 6.8 Badge / Status（采集状态）
- `采集中`：绿点 + 字 `success`；`数据异常`：砖红点 + 字 `error`。圆点用实色，非发光。

### 6.9 Modal / Drawer / Toast
- 浮层白底、圆角 `lg`、`shadow-pop`、遮罩 `rgba(30,42,36,0.32)`；Toast 左上/下角，圆角 `md`、带状态色左边条。

### 6.10 HeatScoreBar（热度条）
- 细条（高 6px、圆角 `pill`）；色随值：`heat-low→mid→high` 自然梯度；不以纯蓝呈现。

---

## 7. 图标规范（Iconography）

- **统一库：Lucide（线性、1.75 描边、圆角端点）**，或 Heroicons outline；全站一致，禁止混用。
- 禁止 emoji 作图标；禁止机器人/芯片/神经网络等机器感图标。
- 导航/操作图标色 `text-secondary`，激活 `primary`；尺寸 18–20。
- 趋势箭头用 `ArrowUpRight / ArrowDownRight / Minus`；收藏用 `Bookmark`（描边，选中填充 `cta`）。

---

## 8. 交互反馈（Interaction）

- **过渡**：`150–200ms cubic-bezier(0.4,0,0.2,1)`；仅颜色/透明度/阴影，禁止引起布局偏移的 `scale` 缩放。
- **Hover**：底色/边框/阴影微变；列表行高亮 `surface-subtle`。
- **Focus（键盘可见）**：统一 `outline: 2px solid rgba(46,90,71,0.40); outline-offset:2px`（森绿/赤陶，非霓虹）。
- **Loading**：旋转指示器（仅此处可用持续动画）+ 骨架屏占位；其余禁用持续动画。
- **空态**：Lucide 线性插图 + `text-muted` 文案 + 主操作按钮。
- **prefers-reduced-motion**：关闭所有过渡与动画（`transition: none`）。
- **Toast / 状态**：温和淡入上移 `fadeIn 200ms` 后即静止。

---

## 9. 深浅色 & 无障碍

- 两套模式均保证：文字/背景对比度 ≥ 4.5:1；边框在两种模式均可见。
- 颜色**不是**唯一信息载体（趋势/状态辅以箭头图标与文字）。
- 所有图片 `alt`；表单含 `<label>`；聚焦态可见；响应式 375/768/1024/1440 无横向滚动。

---

## 10. 与 Free News 杂志模板的改造对照

| 杂志模板元素 | 改造为热点平台 |
|---|---|
| 封面大标题（serif hero） | 页头衬线标题 + 采集状态徽章 |
| Featured 主视觉大图 | 头条热点 featured 卡（图 + byline） |
| 多栏文章网格 | 热点卡片网格（排名/趋势/热度/平台） |
| 栏目胶囊 / Category pill | 平台 / 关键词分组筛选胶囊 |
| 署名行 byline | 来源 · 发布时间 · 平台 |
| 文章正文多栏 | 内容详情正文 + 相关推荐侧栏 |
| 分隔细线 / rule | 栏目与区段分隔（1px 暖灰） |
| 页脚 | 平台信息 + 深色模式切换 |

> 详见 `pages/01-login.md … 19-*.md` 逐页画板布局（含模板源区块与改造点标注）。
