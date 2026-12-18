# 17 · 关键词管理（Keywords）— Figma 画板布局

**画板**：1440 × 1200｜ 内容最大宽 1280
**对应 Free News 杂志模板**：栏目 / 标签管理列表页（Category / Tag list，分组卡片 + 标签条）
**改造要点**：将「关键词分组」呈现为杂志「栏目管理」——分组卡（栏目式）+ 组内关键词标签条，保留增删改与匹配统计。

### 区块（内容区）
1. **页头**（y:96）：衬线 H1「关键词管理」+ 副标「维护热点匹配词库与分组」。
2. **分组工具条**（y:160）：搜索框（Lucide Search）+「新建分组」按钮（`cta`）+ 分组排序胶囊（按热度/字母）。
3. **分组卡片网格**（y:240，`grid auto-fill minmax(360,1fr)` gap 16）：
   - 每张卡（`surface` 圆角 `lg` `shadow-card` padding 24）：卡头衬线 H3 组名 + 匹配数徽章（绿底 `success` 12%）；
   - 关键词标签流（圆角 `pill`，底 `surface-subtle`、字 `text`，hover 边框 `primary` 20%），右侧 `×`（Lucide X，移除）；
   - 卡脚「+ 添加词」文字按钮（`cta`）+「编辑/删除」次按钮（Lucide Pencil / Trash2）。
4. **空态**：未建分组时 Lucide 线性插图 + 文案 + 新建主操作。
5. **状态变体**：default / hover 卡 / 添加词内联输入（森绿环）/ 删除确认 Modal（`shadow-pop`）/ 深色。

### 交互
- 标签 hover 仅边框微变；内联添加 150ms 展开；删除走确认 Modal 而非即时消失。
