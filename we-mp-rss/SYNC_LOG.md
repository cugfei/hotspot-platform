# we-mp-rss 源码同步记录

> 自动/手动从 Gitee 远程仓库同步源码的变更记录。
> 仓库地址: https://gitee.com/rachel_os/we-mp-rss
> 分支: main

## 同步策略

- 仅同步**源码**，排除构建产物与运行时数据（见 `.gitignore`）：
  - `web_ui/` 构建目录（本地 29000+ 文件，远程仅 98 个源码文件）
  - `__pycache__/`、`*.pyc`、`*.pyo`
  - `data/`（数据库 `db.db`、`key.lic` 等运行时数据）
  - `logs/`、`*.db`、`*.cache`
  - 本地配置 `config.yaml`、`config-node.yaml`
  - 诊断/临时文件 `_diag*.log`、`*.network-response`、`nohup.out`
- 使用 `git checkout origin/main -- .` 覆盖源码，保留未跟踪的非源码文件。
- 每次同步提交一个基线快照，便于后续增量对比。

## 同步历史

### 2026-08-20 (首次初始化同步)
- 远程最新提交: `f54aba5` (1.5.3-Fix)
- 同步文件数: 2066 个源码文件（含 apis/、core/、web_ui/ 源码、qtserver/、tools/ 等）
- 本地构建产物保留: web_ui 29203 文件、data/ 数据库完整
- 操作: `git init -b main` → `git remote add origin` → `git fetch` → `git checkout origin/main -- .` → 基线提交 `f118ea40`
- 状态: 已跟踪 origin/main，工作区干净

## 手动同步命令

```bash
cd /home/ceshi/testplatv1/we-mp-rss
./sync_from_gitee.sh            # 执行同步
./sync_from_gitee.sh --dry-run  # 仅检查远程是否有更新
```
