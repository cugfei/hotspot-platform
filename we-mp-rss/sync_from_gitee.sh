#!/usr/bin/env bash
# -*- coding: utf-8 -*-
#
# we-mp-rss 源码自动同步脚本
# 从 Gitee 远程仓库 (origin/main) 拉取源码更新，排除构建产物与运行时数据。
#
# 用法:
#   ./sync_from_gitee.sh            # 执行同步
#   ./sync_from_gitee.sh --dry-run  # 仅检查远程是否有更新，不拉取
#
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

LOG_FILE="$REPO_DIR/logs/sync_gitee.log"
mkdir -p "$REPO_DIR/logs"

log() {
    local ts
    ts="$(date '+%Y-%m-%d %H:%M:%S')"
    echo "[$ts] $*" | tee -a "$LOG_FILE"
}

log "===== 开始同步 we-mp-rss 源码 ====="

# 1. 检查仓库状态
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    log "❌ 当前目录不是 git 仓库，无法同步"
    exit 1
fi

# 2. 拉取远程最新引用
log "📡 获取远程更新 (git fetch origin main) ..."
git fetch origin main >>"$LOG_FILE" 2>&1

# 3. 比较本地与远程
LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse origin/main)
if [[ "$LOCAL" == "$REMOTE" ]]; then
    log "✅ 已是最新 ($(git log --oneline -1 origin/main))，无需同步"
    exit 0
fi

BEHIND=$(git rev-list --count HEAD..origin/main)
log "📥 远程有 $BEHIND 个新提交，最新: $(git log --oneline -1 origin/main)"

if [[ $DRY_RUN -eq 1 ]]; then
    log "🔍 dry-run 模式，跳过实际拉取"
    exit 0
fi

# 4. 仅用远程源码树覆盖本地（保留未跟踪的构建产物/运行时数据）
#    使用 checkout 而非 merge，避免本地历史与远程 994 提交历史冲突
log "🔄 应用源码更新 (git checkout origin/main -- .) ..."
git checkout origin/main -- . >>"$LOG_FILE" 2>&1

# 5. 提交为新的基线快照，便于下次增量对比
TS=$(date '+%Y%m%d%H%M%S')
git -c user.email="sync@local" -c user.name="sync-bot" \
    commit -a -m "chore: 同步 Gitee origin/main 源码 ($(git rev-parse --short origin/main)) @ $TS" \
    >>"$LOG_FILE" 2>&1 || log "ℹ️ 无内容变更，跳过提交"

# 6. 验证构建产物未被破坏
UI_FILES=$(find web_ui -type f 2>/dev/null | wc -l || echo 0)
log "✅ 同步完成. 当前基线: $(git log --oneline -1), web_ui 文件数: $UI_FILES"
