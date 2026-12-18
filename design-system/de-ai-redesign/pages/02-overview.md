# 02 · 平台概览 / 工作台（Overview）— Figma 画板布局

**画板**：1440 × 1080｜ 内容最大宽 1280 居中
**对应 Free News 杂志模板**：杂志首页 / 目录（Contents）页——刊头 + 多区块网格
**改造要点**：作为登录后落地页，沿用杂志「刊头 + 精选栏目」结构：衬线刊头、KPI 卡排、近期热点精选、待办。

### 全局壳层（本页起所有内页共用）
- **顶部导航栏**（y:0, h:64, `surface`，下边框 `1px border`，固定）：左字标「热点发现」(Noto Serif SC 20/700) + 主导航；中搜索框（圆角 md, Lucide Search）；右采集状态徽章 + 深色切换 + 用户头像菜单。
- **左侧栏目菜单**（x:0, w:260, `surface`，右边框）：分组「发现/创作/触达/智能/系统」，项圆角 md，选中左 3px `primary` 指示条。

### 区块（内容区 x:280, w:1160, padding 32）
1. **刊头**（y:96）：衬线 H1「平台概览」+ 副标「今日热点态势一览」+ 日期 RangePicker。
2. **KPI 卡排**（y:168, 4 列栅格 gap 24）：统计卡（`surface` 圆角 `lg` `shadow-card`）——热点总数 / 今日新增 / 待处理通知 / 采集源数；卡内大数 Noto Serif SC 28、`text`，标签 12 `text-muted`。
3. **近期热点精选**（y:320）：杂志 featured 大卡（左图右文，图圆角 `xl`，byline「来源·时间」）+ 右侧 3 条列表（排名#+趋势+标题+热度条）。
4. **待办 / 异常**（y:640）：列表卡，状态标签（绿/赭/砖红）。
5. **状态变体**：default / hover（卡片边框转 primary 20% + `shadow-soft`，无缩放）/ 空态（Lucide 线性插图 + `text-muted`）/ 深色。

### 交互
- 卡片 hover 仅边框+阴影；KPI 数字 `fadeIn 200ms` 后静止；尊重 `prefers-reduced-motion`。
