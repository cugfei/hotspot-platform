# 07 · AI 配置（AIConfig）— Figma 画板布局

**画板**：1440 × 1000｜ 内容最大宽 820（表单居中）
**对应 Free News 杂志模板**：投稿 / 设置表单页（分组段落 + 纸质表单感）
**改造要点**：表单分组如「杂志投稿须知」段落，去配置面板的工业感。

### 区块
1. **页头**（y:96）：衬线 H1「AI 配置」+ 副标「模型与密钥管理」。
2. **表单卡片**（y:160, `surface` 圆角 `lg` `shadow-card` padding 32）：
   - 分组标题（Noto Serif SC 18/600）+ 分隔线 `1px border`。
   - 模型选择 Select（圆角 md）；API Key Input（type=password，右侧 Lucide Key 图标）；启用 Switch（开启 `primary`）。
   - 提示文本 `text-muted` 12。
3. **操作条**：取消（次按钮）+ 保存（`primary` 主按钮）。
4. **状态变体**：default / 校验错误(边框 `error`+文案) / 保存中(按钮旋转) / 深色。

### 交互
- 输入 focus 森绿细环；Switch 过渡 150ms；保存成功 Toast（左上，左条 `success`）。
