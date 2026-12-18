#!/bin/bash
# ============================================================================
#  we-mp-rss + 主应用 API 重启脚本
#  用途: 修改 wechat.py / wemp_rss_client.py 后重启以加载新端点；
#        或 we-mp-rss 升级后需要热重启。
#  用法:
#    bash restart_wemp_stack.sh          # 重启全部 (api + wemp)
#    bash restart_wemp_stack.sh api      # 仅重启主应用 API (端口 8000)
#    bash restart_wemp_stack.sh wemp     # 仅重启 we-mp-rss (端口 8001)
# ============================================================================
set -u

TARGET_DIR="/home/ceshi/testplatv1"
WEMP_DIR="$TARGET_DIR/we-mp-rss"
API_PORT=8000
WEMP_PORT=8001
LOG_DIR="$TARGET_DIR/logs"
PID_DIR="$TARGET_DIR/.pids"

mkdir -p "$LOG_DIR" "$PID_DIR"

log() { echo -e "\033[0;36m[$(date '+%H:%M:%S')]\033[0m $1"; }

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

restart_api() {
  log "▶ 重启主应用 API (端口 $API_PORT)..."
  kill_port "$API_PORT"
  cd "$TARGET_DIR" || return 1
  # 复用当前运行方式；加 --reload 以便将来改代码自动热加载
  nohup .venv/bin/python -m uvicorn app.main:app \
    --host 0.0.0.0 --port "$API_PORT" --reload \
    > "$LOG_DIR/api.log" 2>&1 &
  echo $! > "$PID_DIR/api.pid"
  for i in $(seq 1 30); do
    sleep 1
    if curl -s --max-time 2 "http://localhost:$API_PORT/api/status" >/dev/null 2>&1; then
      log "✓ 主应用 API 已启动 (端口 $API_PORT)"
      return 0
    fi
  done
  log "⚠ 主应用 API 健康检查超时，请查 $LOG_DIR/api.log"
}

restart_wemp() {
  log "▶ 重启 we-mp-rss (端口 $WEMP_PORT)..."
  kill_port "$WEMP_PORT"
  cd "$WEMP_DIR" || return 1
  nohup python3 main.py -job True -init True \
    > "$LOG_DIR/wemp.log" 2>&1 &
  echo $! > "$PID_DIR/wemp.pid"
  for i in $(seq 1 60); do
    sleep 1
    local code
    code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 2 "http://localhost:$WEMP_PORT/api/v1/wx/mps")
    # 200=带鉴权列表成功; 401=需鉴权但服务已就绪
    if [ "$code" = "200" ] || [ "$code" = "401" ]; then
      log "✓ we-mp-rss 已启动 (端口 $WEMP_PORT)"
      return 0
    fi
  done
  log "⚠ we-mp-rss 健康检查超时，请查 $LOG_DIR/wemp.log"
}

case "${1:-all}" in
  api)  restart_api ;;
  wemp) restart_wemp ;;
  all)  restart_api; echo; restart_wemp ;;
  *)    echo "用法: bash $0 [api|wemp|all]"; exit 1 ;;
esac
