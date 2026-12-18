# 09 · 素材库（Materials）— Figma 画板布局

**画板**：1440 × 1200｜ 内容最大宽 1280
**对应 Free News 杂志模板**：图集 / 画廊页（网格缩略 + 详情）
**改造要点**：素材网格如杂志图集，缩略图圆角 `xl`、纸感卡。

### 区块
1. **页头**（y:96）：衬线 H1「素材库」+ 上传按钮（`cta`）+ 搜索。
2. **分类胶囊**（y:160）：栏目胶囊（全部/图片/视频/文案/模板），圆角 `pill`。
3. **素材网格**（y:220, `grid minmax(220,1fr)` gap 16）：缩略卡 `surface` 圆角 `xl` `shadow-card`——封面图(圆角 `xl`)、标题(14)、类型标签、hover 边框 `primary`20%+`shadow-soft`。
4. **详情弹层**（Modal，`surface` 圆角 `lg` `shadow-pop`）：大图 + 元信息 + 引用/下载按钮。
5. **状态变体**：default / 空态(Lucide ImageOff + 文案) / 深色。

### 交互
- 上传拖拽区虚线 `border` 圆角 `lg`；hover 底 `surface-subtle`。
