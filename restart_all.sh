#!/bin/bash
# ============================================================================
#  热点平台 + we-rss 平台 统一启动/重启脚本
#  用途: 一条命令同时拉起两大平台，或按功能模块单独重启便于调试。
#
#  用法:
#    bash restart_all.sh all        # 全量重启（热点平台三组件 + we-mp-rss）
#    bash restart_all.sh hot        # 仅重启热点平台三组件 (api + frontend + bridge)
#    bash restart_all.sh api        # 仅重启主应用 API (端口 8000)
#    bash restart_all.sh frontend   # 仅重启前端 vite（清理 5173/5174 后拉 5173）
#    bash restart_all.sh bridge     # 仅重启 bridge daemon（热榜采集调度）
#    bash restart_all.sh wemp       # 仅重启 we-mp-rss (端口 8001)
#
#  组件拓扑（外部 openresty 代理 hotplat.isxrtv.cn，无需本脚本管理）:
#    we-mp-rss 为独立平台，由浏览器直连 :8001 访问（热点平台仅保留跳转入口）
#    其余     -> 前端 vite (5173) -> 代理 /api,/rss -> API (8000)
#    API(8000) 通过 /api/wechat/* 内部调用 we-mp-rss(8001) 抽取数据，不承载其 UI
#    bridge daemon 独立调度热榜采集
# ============================================================================
set -u

TARGET_DIR="/home/ceshi/testplatv1"
WEMP_DIR="$TARGET_DIR/we-mp-rss"
FRONTEND_DIR="$TARGET_DIR/web/frontend"
PY="$TARGET_DIR/.venv/bin/python"
API_PORT=8000
WEMP_PORT=8001
FRONTEND_PORT=5173
DUP_PORT=5174
LOG_DIR="$TARGET_DIR/logs"
PID_DIR="$TARGET_DIR/.pids"

mkdir -p "$LOG_DIR" "$PID_DIR"

log()   { echo -e "\033[0;36m[$(date '+%H:%M:%S')]\033[0m $1"; }
ok()    { echo -e "\033[0;32m[$(date '+%H:%M:%S')]\033[0m $1"; }
warn()  { echo -e "\033[0;33m[$(date '+%H:%M:%S')]\033[0m $1"; }

# 按端口杀进程（优先 fuser，回退 lsof）
kill_port() {
  local port=$1
  if command -v fuser >/dev/null 2>&1; then
    fuser -k "${port}/tcp" 2>/dev/null || true
  else
    local pid
    pid=$(lsof -ti:"${port}" 2>/dev/null)
    [ -n "$pid" ] && kill -9 "$pid" 2>/dev/null || true
  fi
  sleep 1
}

# 探活：轮询 HTTP 状态码，命中数组内任一枚举值即视为就绪
wait_http() {
  local port=$1 path=$2; shift 2
  local want=("$@") code i
  for i in $(seq 1 60); do
    sleep 1
    code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 2 "http://localhost:${port}${path}" 2>/dev/null)
    for w in "${want[@]}"; do
      [ "$code" = "$w" ] && return 0
    done
  done
  return 1
}

restart_api() {
  log "▶ 重启主应用 API (端口 $API_PORT)..."
  kill_port "$API_PORT"
  cd "$TARGET_DIR" || return 1
  nohup "$PY" -m uvicorn app.main:app \
    --host 0.0.0.0 --port "$API_PORT" --reload \
    > "$LOG_DIR/api.log" 2>&1 &
  echo $! > "$PID_DIR/api.pid"
  if wait_http "$API_PORT" "/api/status" "200"; then
    ok "✓ 主应用 API 已启动 (端口 $API_PORT)  PID $(cat "$PID_DIR/api.pid")"
  else
    warn "⚠ 主应用 API 健康检查超时，请查 $LOG_DIR/api.log"
  fi
}

restart_frontend() {
  log "▶ 重启前端 vite（清理 $FRONTEND_PORT/$DUP_PORT 后拉 $FRONTEND_PORT）..."
  # 清理所有 vite 实例，避免重复端口（如 5174）导致代理混乱
  kill_port "$FRONTEND_PORT"
  kill_port "$DUP_PORT"
  # 兜底：按命令行精确杀 vite dev（排除本脚本自身）
  pkill -f "web/frontend/node_modules/.bin/vite" 2>/dev/null || true
  pkill -f "bin/vite" 2>/dev/null || true
  sleep 1
  cd "$FRONTEND_DIR" || return 1
  nohup npm run dev > "$LOG_DIR/frontend.log" 2>&1 &
  echo $! > "$PID_DIR/frontend.pid"
  if wait_http "$FRONTEND_PORT" "/" "200"; then
    ok "✓ 前端 vite 已启动 (端口 $FRONTEND_PORT)  PID $(cat "$PID_DIR/frontend.pid")"
  else
    warn "⚠ 前端 vite 健康检查超时，请查 $LOG_DIR/frontend.log"
  fi
}

restart_bridge() {
  log "▶ 重启 bridge daemon（热榜采集调度）..."
  # 杀掉旧 bridge 进程
  pkill -f "hot_content_bridge.cli daemon" 2>/dev/null || true
  sleep 1
  cd "$TARGET_DIR" || return 1
  nohup "$PY" -m hot_content_bridge.cli daemon --full-sync \
    > "$LOG_DIR/daemon.log" 2>&1 &
  echo $! > "$PID_DIR/bridge.pid"
  sleep 2
  if kill -0 "$(cat "$PID_DIR/bridge.pid")" 2>/dev/null; then
    ok "✓ bridge daemon 已启动  PID $(cat "$PID_DIR/bridge.pid")"
  else
    warn "⚠ bridge daemon 未存活，请查 $LOG_DIR/daemon.log"
  fi
}

restart_wemp() {
  log "▶ 重启 we-mp-rss (端口 $WEMP_PORT)..."
  kill_port "$WEMP_PORT"
  cd "$WEMP_DIR" || return 1
  nohup python3 main.py -job True -init True \
    > "$LOG_DIR/wemp.log" 2>&1 &
  echo $! > "$PID_DIR/wemp.pid"
  # 200=带鉴权列表成功; 401=需鉴权但服务已就绪
  if wait_http "$WEMP_PORT" "/api/v1/wx/mps" "200" "401"; then
    ok "✓ we-mp-rss 已启动 (端口 $WEMP_PORT)  PID $(cat "$PID_DIR/wemp.pid")"
  else
    warn "⚠ we-mp-rss 健康检查超时，请查 $LOG_DIR/wemp.log"
  fi
}

# KB 服务（智能助手检索链路）：embed + rag + 定时新陈代谢，统一保活
restart_kb() {
  log "▶ 重启 KB 服务（embed + rag + 定时新陈代谢）..."
  # 清理旧进程（含 setsid 脱离的保活 bash 循环与 python 主体）。
  # 用宽泛 pattern 匹配，避免相对路径/绝对路径差异导致残留。
  pkill -f "embed_service.py" 2>/dev/null || true
  pkill -f "rag_service.py" 2>/dev/null || true
  pkill -f "import_to_kb.py" 2>/dev/null || true
  sleep 3
  cd "$TARGET_DIR/kb_services" || return 1
  nohup bash start.sh > "$LOG_DIR/kb_start.log" 2>&1 &
  echo $! > "$PID_DIR/kb.pid"
  # 等待保活循环拉起服务（embed 就绪约 10-30s，rag 依赖 embed）
  local up=0
  for i in $(seq 1 40); do
    if curl -s -m 2 -o /dev/null -w "%{http_code}" "http://127.0.0.1:8005/health" 2>/dev/null | grep -qE '^2'; then
      up=1; break
    fi
    sleep 2
  done
  if [ "$up" -eq 1 ]; then
    ok "✓ KB 服务已启动（rag 8005 / embed 8004 / 定时新陈代谢）"
  else
    warn "⚠ KB 服务健康检查超时，请查 $LOG_DIR/kb_start.log"
  fi
}

case "${1:-all}" in
  all)
    restart_api;      echo
    restart_frontend; echo
    restart_bridge;   echo
    restart_wemp;     echo
    restart_kb
    ;;
  hot)
    restart_api;      echo
    restart_frontend; echo
    restart_bridge
    ;;
  api)      restart_api ;;
  frontend) restart_frontend ;;
  bridge)   restart_bridge ;;
  wemp)     restart_wemp ;;
  kb)       restart_kb ;;
  *)
    echo "用法: bash $0 [all|hot|api|frontend|bridge|wemp|kb]"
    exit 1
    ;;
esac
