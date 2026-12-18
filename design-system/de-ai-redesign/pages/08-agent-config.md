# 08 · Agent 配置（AgentConfig）— Figma 画板布局

**画板**：1440 × 1100｜ 内容最大宽 1000
**对应 Free News 杂志模板**：栏目策划 / 编辑分工页（卡片列表 + 详情抽屉）
**改造要点**：将「智能体」隐喻转为「编辑岗位/栏目」隐喻，卡片化配置。

### 区块
1. **页头**（y:96）：衬线 H1「Agent 配置」+ 新建（`cta`）。
2. **Agent 卡片网格**（y:160, 3 列 gap 16）：每卡 `surface` 圆角 `lg` `shadow-card`——图标(Lucide 线性,非机器人)、名称(Noto Serif SC 18)、描述(`text-secondary`)、启用 Switch、编辑按钮。
3. **详情抽屉**（右侧 Drawer，`surface` 圆角 `lg` 左 `shadow-pop`）：字段表单（名称/提示词/工具开关）。
4. **状态变体**：default / hover(边框 primary20%+`shadow-soft`) / 启用态(Switch `primary`) / 深色。

### 交互
- 卡片点击开抽屉（淡入 200ms）；禁用机器人图标，用 Lucide Bot 改为 Lucide PenTool/Newspaper。
