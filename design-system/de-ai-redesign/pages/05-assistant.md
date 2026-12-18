# 05 · 智能助理（Assistant）— Figma 画板布局

**画板**：1440 × 1100｜ 内容最大宽 960 居中
**对应 Free News 杂志模板**：专栏 / 读者来信（Editor's Letter）版式——对话如「编者手记」，去聊天机器人观感
**改造要点**：去掉机器感头像/霓虹气泡，改为「编辑式对话手记」：人文衬线小标题、自然纸感气泡、明确聚焦与温和过渡。

### 区块
1. **页头**（y:96）：衬线 H1「智能助理」+ 副标「你的热点编辑助手」+ 新建对话按钮（`cta`）。
2. **对话区**（y:160, 卡片 `surface` 圆角 `lg` `shadow-card` padding 24，高自适应）：
   - 用户气泡：右对齐，底 `surface-subtle` 圆角 `lg`，字 `text`；
   - 助理气泡：左对齐，底 `primary` 8% 圆角 `lg`，左侧 3px `primary` 指示；内含结构化结果（列表/卡片）。
   - 气泡 hover 仅 `shadow-soft`，无缩放；过渡 150ms。
3. **输入条**（y:980, 固定底部）：圆角 `md` 输入框 + 发送按钮（Lucide Send，`primary`）；placeholder `text-muted`；focus 森绿细环。
4. **建议提问**：胶囊式（圆角 `pill`，底 `surface-subtle`）「总结今日微博热点」「对比两平台情绪」。
5. **状态变体**：default / 等待输入(禁用发送) / 生成中(气泡内三点脉冲，仅此处可用微动) / 深色。

### 交互
- 发送后气泡 `fadeIn 200ms` 上移即静止；禁用机器人/芯片图标，用 Lucide MessageSquare/PenLine。
