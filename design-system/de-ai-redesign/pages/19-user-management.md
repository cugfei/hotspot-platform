# 19 · 用户管理（UserManagement）— Figma 画板布局

**画板**：1440 × 1200｜ 内容最大宽 1280
**对应 Free News 杂志模板**：撰稿人 / 通讯录列表页（Contributors list，表格 + 头像署名）
**改造要点**：用户表以「编辑部成员」版式呈现——头像 + 署名 + 角色标签 + 状态点，保留增删改、角色分配与搜索。

### 区块（内容区）
1. **页头**（y:96）：衬线 H1「用户管理」+ 副标「编辑部成员与权限」。
2. **工具条**（y:160）：搜索框 + 角色筛选胶囊（全部/管理员/编辑/访客）+「邀请用户」按钮（`cta`）。
3. **用户表**（y:240，`Table` 组件）：
   - 列：头像（圆形 `xl`）+ 姓名（衬线小标）/ 邮箱（byline 式小字）｜ 角色标签（圆角 `pill`，管理员 `primary`12% / 编辑 `secondary`12% / 访客 `text-muted`）｜ 状态（绿点`正常` / 砖红点`禁用`）｜ 最后登录（`text-muted`）｜ 操作（Lucide 更多菜单：编辑角色 / 禁用 / 删除）。
   - 行 hover 底 `surface-subtle`；表头字 `text-secondary` 12 字距 0.04em。
4. **分页**（y:1140）：居中，底 `surface-subtle` 圆角 md。
5. **邀请 Modal**（`shadow-pop`）：邮箱 Input + 角色 Select + 发送（`cta`）。
6. **状态变体**：default / 行 hover / 菜单展开浮层 / 禁用确认 Modal / 深色。

### 交互
- 头像 hover 仅边框微变；更多菜单浮层 `shadow-pop` + 遮罩；角色变更即时 Toast。
