#!/bin/bash
# ========================================
# 热点发现平台 - VM 一键启动/停止/状态
# 用法:
#   bash start_vm.sh          启动全部服务
#   bash start_vm.sh stop     停止全部服务
#   bash start_vm.sh status   查看服务状态
#   bash start_vm.sh restart  重启全部服务
# ========================================

set -e

ROOT=/home/ceshi/hotspot-platform
VENV_PY="$ROOT/.venv/bin/python"
LOG_DIR=/tmp
export PATH=$HOME/.local/bin:$PATH

# ---- 启动 ----
start_backend() {
    echo "[1/3] Starting backend on :8000 (uvicorn --reload)..."
    fuser -k 8000/tcp 2>/dev/null || true
    sleep 1
    cd "$ROOT"
    nohup "$VENV_PY" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload \
        > "$LOG_DIR/backend.log" 2>&1 &
    echo "  Backend PID: $!"
}

start_frontend() {
    echo "[2/3] Starting frontend on :5173 (vite dev)..."
    fuser -k 5173/tcp 2>/dev/null || true
    sleep 1
    cd "$ROOT/web/frontend"
    nohup npx vite --host 0.0.0.0 --port 5173 \
        > "$LOG_DIR/frontend.log" 2>&1 &
    echo "  Frontend PID: $!"
}

start_daemon() {
    echo "[3/3] Starting daemon (start_platform.py)..."
    pkill -f "start_platform.py" 2>/dev/null || true
    sleep 1
    cd "$ROOT"
    nohup "$VENV_PY" scripts/start_platform.py \
        > "$LOG_DIR/daemon.log" 2>&1 &
    echo "  Daemon PID: $!"
}

# ---- 停止 ----
stop_all() {
    echo "Stopping all services..."
    pkill -f "uvicorn app.main" 2>/dev/null && echo "  Backend stopped" || echo "  Backend not running"
    pkill -f "node.*vite" 2>/dev/null && echo "  Frontend stopped" || echo "  Frontend not running"
    pkill -f "start_platform.py" 2>/dev/null && echo "  Daemon stopped" || echo "  Daemon not running"
    fuser -k 8000/tcp 2>/dev/null || true
    fuser -k 5173/tcp 2>/dev/null || true
    fuser -k 8001/tcp 2>/dev/null || true
}

# ---- 状态 ----
status_all() {
    echo "=== 热点发现平台 服务状态 ==="
    echo ""

    if curl -s --max-time 3 http://localhost:8000/api/status > /dev/null 2>&1; then
        echo "✅ 后端 API   http://localhost:8000"
    else
        echo "❌ 后端 API   未响应"
    fi

    if curl -s --max-time 3 http://localhost:5173/ > /dev/null 2>&1; then
        echo "✅ 前端 (Vite) http://localhost:5173"
    else
        echo "❌ 前端 (Vite) 未响应"
    fi

    if pgrep -f "start_platform.py" > /dev/null; then
        echo "✅ 守护进程   (start_platform.py)"
    else
        echo "❌ 守护进程   未运行"
    fi

    if pgrep -f "main.py.*-job" > /dev/null; then
        echo "✅ we-mp-rss  (守护进程子进程)"
    fi

    echo ""
    echo "日志位置:"
    echo "  后端: $LOG_DIR/backend.log"
    echo "  前端: $LOG_DIR/frontend.log"
    echo "  守护: $LOG_DIR/daemon.log"
}

# ---- 主入口 ----
case "${1:-start}" in
    start)
        echo "🔥 热点发现平台 - 一键启动"
        echo "============================"
        start_backend
        start_frontend
        start_daemon
        echo ""
        sleep 5
        status_all
        ;;
    stop)
        stop_all
        ;;
    status)
        status_all
        ;;
    restart)
        stop_all
        sleep 3
        bash "$0" start
        ;;
    *)
        echo "用法: bash start_vm.sh [start|stop|status|restart]"
        exit 1
        ;;
esac
