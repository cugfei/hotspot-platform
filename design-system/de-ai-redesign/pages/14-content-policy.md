# 14 · 内容策略（ContentPolicy）— Figma 画板布局

**画板**：1440 × 1100｜ 内容最大宽 960
**对应 Free News 杂志模板**：编辑规范 / 须知页（章节 + 开关）
**改造要点**：策略如「编辑手册章节」，分组 + 开关。

### 区块
1. **页头**（y:96）：衬线 H1「内容策略」+ 保存（`primary`）。
2. **策略分组**（y:160 卡片 `surface` 圆角 `lg` `shadow-card` padding 32）：
   - 分组标题(Noto Serif SC 18/600) + 分隔线。
   - 每条：左文案(标题+描述`text-secondary`)，右 Switch(开启 `primary`)；敏感词库 Input + 管理按钮。
3. **状态变体**：default / 修改未保存(页头显示「● 未保存」`warning`) / 深色。

### 交互
- Switch 过渡 150ms；保存成功 Toast(左条 `success`)。
