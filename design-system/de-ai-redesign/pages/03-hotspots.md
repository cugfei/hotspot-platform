# 03 · 热榜总览（Hotspots）— Figma 画板布局

**画板**：1440 × 1280｜ 内容最大宽 1280（沿用全局壳层）
**对应 Free News 杂志模板**：杂志首页 / 封面（Featured 大图 + 多栏文章网格 + 栏目胶囊）
**改造要点**：保留全部筛选/统计/分页功能，将「数据列表」替换为杂志式编辑排版——栏目胶囊、featured 头条卡、多栏热点网格、byline。

### 区块（内容区）
1. **页头**（y:96）：衬线 H1「热榜总览」+ 状态徽章「采集中/数据异常」（绿/砖红点 + 字）。
2. **数据统计条**（y:160, `surface` 圆角 `lg` `shadow-card` padding 20）：热点总数(Statistic) + 选中日期 + RangePicker + 快速日期胶囊（CheckableTag，圆角 `pill`，选中底 `primary`12%+字`primary`）。
3. **工具栏**（y:240）：视图切换 card/list（Lucide LayoutGrid/List）、筛选模式 keyword/ai、搜索框、趋势筛选、平台多选（平台胶囊）。
4. **栏目 Tabs**（y:300）：下划线式，激活 2px `primary`；分组「全部匹配 / 未匹配 / 关键词组」。
5. **热点网格**（y:360）：`grid auto-fill minmax(300,1fr)` gap 16。
   - **Featured 头条卡**（首格，跨 2 列）：上图下文，图圆角 `xl`，byline「微博 · 2小时前」，衬线标题 18/600，热度条 `heat` 梯度。
   - **常规卡**：排名 `#` + 趋势图标(Lucide ArrowUp/Down/Minus, 色 success/error/muted) + 标题 + HeatScoreBar + 平台胶囊；hover 边框 `primary`20% + `shadow-soft`（无缩放）。
   - **列表模式**：行项（排名/趋势/标题/热度条/平台），行 hover 底 `surface-subtle`。
6. **分页**（y:1200）：居中，底 `surface-subtle` 圆角 md；显示「共 N 条 · 第 x-y 条」。
7. **空态**：Lucide 线性插图 + 文案 + 主操作。
8. **状态变体**：default / hover / focus(搜索框森绿环) / 加载(旋转+骨架屏) / 深色。

### 交互
- 切换视图/筛选 150–200ms 过渡；「/」快捷键聚焦搜索（保留原功能）；返回详情页状态保持（仅逻辑，视觉不变）。
