# 10 · 通知（Notifications）— Figma 画板布局

**画板**：1440 × 1100｜ 内容最大宽 960
**对应 Free News 杂志模板**：读者来信 / 消息页（时间线列表）
**改造要点**：通知列表如「读者来信时间线」，左时间轴细线 + 卡片。

### 区块
1. **页头**（y:96）：衬线 H1「通知」+ 全部已读（`cta` 文字按钮）+ 筛选胶囊（未读/系统/热点）。
2. **时间线列表**（y:160）：每条——左侧 1px `border` 竖线 + 圆点(未读 `cta`/已读 `border`)；右卡片 `surface` 圆角 `lg` `shadow-card`——图标(Lucide Bell/AlertCircle)、标题(Noto Serif SC 16)、摘要(`text-secondary`)、时间(`text-muted`)。
3. **空态**：Lucide BellOff + 文案。
4. **状态变体**：default / 未读高亮(卡片左 3px `cta`) / 深色。

### 交互
- 点击标记已读（圆点变 `border`，左条消失）150ms；hover 卡片 `shadow-soft`。
