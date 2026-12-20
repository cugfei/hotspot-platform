#!/bin/bash
# ============================================================================
#  testplatv1 远程部署脚本 (Ubuntu 服务器端)
#  功能: 解压项目 → 环境检测 → 安装依赖 → 启动全部服务
#  用法: bash deploy_remote_testplatv1.sh [start|stop|status|restart]
# ============================================================================

set -e

SUDO_PASSWORD="${DEPLOY_SUDO_PASSWORD:-}"
run_sudo() {
    if [ -n "$SUDO_PASSWORD" ]; then
        sudo -S "$@" <<< "$SUDO_PASSWORD"
    else
        sudo -n "$@"
    fi
}

# ── 配置 ──
TARGET_DIR="/home/ceshi/testplatv1"
PACKAGE_PATTERN="testplatv1*.tar.gz"
LOG_DIR="$TARGET_DIR/logs"
PID_DIR="$TARGET_DIR/.pids"

# ── 服务端口 ──
API_PORT=8000
FRONTEND_PORT=5173
# Daemon 没有独立端口, 它是后台调度进程

# ── 颜色 ──
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

# ── 日志记录 ──
DEPLOY_LOG="$HOME/deploy_testplatv1.log"
log_info()  { echo -e "${CYAN}[INFO]${NC}  $1"; echo "[$(date '+%Y-%m-%d %H:%M:%S')] [INFO]  $1" >> "$DEPLOY_LOG"; }
log_ok()    { echo -e "${GREEN}[ OK ]${NC}  $1"; echo "[$(date '+%Y-%m-%d %H:%M:%S')] [ OK ]  $1" >> "$DEPLOY_LOG"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $1"; echo "[$(date '+%Y-%m-%d %H:%M:%S')] [WARN]  $1" >> "$DEPLOY_LOG"; }
log_error() { echo -e "${RED}[FAIL]${NC}  $1"; echo "[$(date '+%Y-%m-%d %H:%M:%S')] [FAIL]  $1" >> "$DEPLOY_LOG"; }

# ── 错误退出处理 ──
die() {
    log_error "$1"
    exit 1
}

# ============================================================================
# 环境检测 & 依赖安装
# ============================================================================
check_environment() {
    log_info ">>> 第1步: 环境检测 <<<"

    # Python3
    if command -v python3 &>/dev/null; then
        log_ok "Python3: $(python3 --version 2>&1)"
    else
        log_warn "Python3 未安装, 正在安装..."
        run_sudo apt-get update -qq 2>/dev/null
        run_sudo apt-get install -y -qq python3 python3-pip python3-venv 2>/dev/null || die "Python3 安装失败"
        log_ok "Python3 安装完成"
    fi

    # uv (Python 包管理器)
    if command -v uv &>/dev/null; then
        log_ok "uv: $(uv --version 2>&1)"
    else
        log_warn "uv 未安装, 正在安装..."
        curl -LsSf https://astral.sh/uv/install.sh | sh 2>/dev/null || {
            # 备用方案: pip 安装
            pip3 install uv -q 2>/dev/null || die "uv 安装失败"
        }
        export PATH="$HOME/.local/bin:$PATH"
        if command -v uv &>/dev/null; then
            log_ok "uv 安装完成: $(uv --version 2>&1)"
        else
            die "uv 安装后仍无法使用, 请手动安装"
        fi
    fi

    # Node.js
    if command -v node &>/dev/null; then
        log_ok "Node.js: $(node --version 2>&1)"
    else
        log_warn "Node.js 未安装, 正在安装..."
        curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -n bash - 2>/dev/null
        run_sudo apt-get install -y -qq nodejs 2>/dev/null || die "Node.js 安装失败"
        log_ok "Node.js 安装完成: $(node --version 2>&1)"
    fi

    # npm
    if command -v npm &>/dev/null; then
        log_ok "npm: $(npm --version 2>&1)"
    else
        die "npm 未安装"
    fi

    # 网络工具 (fuser 用于端口检测)
    if ! command -v fuser &>/dev/null; then
        log_info "安装 psmisc (fuser)..."
        run_sudo apt-get install -y -qq psmisc 2>/dev/null || true
    fi

    log_ok "环境检测全部通过"
}

# ============================================================================
# 解压项目
# ============================================================================
extract_project() {
    log_info ">>> 第2步: 查找并解压项目 <<<"

    cd "$HOME"
    PACKAGE_FILE=$(ls -t $PACKAGE_PATTERN 2>/dev/null | head -n 1)

    if [ -z "$PACKAGE_FILE" ]; then
        die "未找到压缩包 ( $PACKAGE_PATTERN ), 请确认已上传到 $HOME/"
    fi

    PACKAGE_SIZE=$(du -h "$PACKAGE_FILE" | cut -f1)
    log_info "找到压缩包: $PACKAGE_FILE (大小: $PACKAGE_SIZE)"

    # 清理旧目录
    if [ -d "$TARGET_DIR" ]; then
        log_warn "目标目录已存在, 正在备份旧目录..."
        BACKUP_DIR="${TARGET_DIR}_backup_$(date +%Y%m%d_%H%M%S)"
        mv "$TARGET_DIR" "$BACKUP_DIR"
        log_info "旧目录已备份到: $BACKUP_DIR"
    fi

    # 创建目标目录
    mkdir -p "$TARGET_DIR"

    # 解压
    log_info "正在解压 (可能需要几分钟)..."
    if ! tar -xzf "$HOME/$PACKAGE_FILE" -C "$TARGET_DIR"; then
        die "解压失败!"
    fi

    log_ok "解压完成 → $TARGET_DIR"

    # 验证关键文件
    local missing=0
    for f in "pyproject.toml" "app/main.py" "scripts/start_platform.py" "web/frontend/package.json"; do
        if [ ! -f "$TARGET_DIR/$f" ]; then
            log_error "缺少关键文件: $f"
            missing=1
        fi
    done
    if [ $missing -eq 1 ]; then
        die "项目结构不完整, 请检查压缩包"
    fi
    log_ok "项目结构验证通过"
}

# ============================================================================
# 安装项目依赖
# ============================================================================
install_dependencies() {
    log_info ">>> 第3步: 安装项目依赖 <<<"

    export PATH="$HOME/.local/bin:$PATH"
    cd "$TARGET_DIR"

    # Python 依赖
    log_info "安装 Python 依赖 (uv sync)..."
    if ! uv sync 2>&1 | tail -5; then
        log_warn "uv sync 失败, 尝试重试..."
        uv sync --no-cache 2>&1 || die "Python 依赖安装失败"
    fi
    log_ok "Python 依赖安装完成"

    # 修复 litellm 与 unclecode-litellm 冲突
    log_info "修复 litellm 版本冲突..."
    uv pip install --force-reinstall --no-deps litellm==1.82.6 2>&1 | tail -1
    log_ok "litellm 冲突已修复"

    # 前端依赖
    log_info "安装前端依赖 (npm install)..."
    cd "$TARGET_DIR/web/frontend"
    if [ -d "node_modules" ] && [ -f "package-lock.json" ]; then
        log_info "检测到已有 node_modules, 使用 npm ci..."
        npm ci --silent 2>&1 | tail -3 || {
            log_warn "npm ci 失败, 改用 npm install..."
            rm -rf node_modules
            npm install --silent 2>&1 | tail -3 || die "前端依赖安装失败"
        }
    else
        npm install --silent 2>&1 | tail -3 || die "前端依赖安装失败"
    fi
    log_ok "前端依赖安装完成"

    # 构建生产产物（FastAPI 静态托管的 dist 必须是最新构建，否则 index.html 与
    # 哈希 chunk 不一致会导致动态 import 失败）
    log_info "构建前端生产产物 (npm run build)..."
    npm run build 2>&1 | tail -15 || die "前端构建失败"
    log_ok "前端构建完成 → dist"
}

# ============================================================================
# 服务启动
# ============================================================================

kill_port() {
    local port=$1
    if fuser ${port}/tcp &>/dev/null 2>&1; then
        log_info "端口 $port 被占用, 正在释放..."
        fuser -k ${port}/tcp 2>/dev/null || true
        sleep 1
    fi
}

start_api() {
    log_info "启动 API 服务 (FastAPI, 端口 $API_PORT)..."
    kill_port $API_PORT

    cd "$TARGET_DIR"
    nohup uv run uvicorn app.main:app --host 0.0.0.0 --port $API_PORT --reload \
        > "$LOG_DIR/api.log" 2>&1 &
    local pid=$!
    echo $pid > "$PID_DIR/api.pid"

    # 等待启动
    for i in $(seq 1 15); do
        sleep 1
        if curl -s --max-time 2 "http://localhost:$API_PORT/api/status" > /dev/null 2>&1; then
            log_ok "API 服务已启动 (PID: $pid, 端口: $API_PORT)"
            return 0
        fi
    done

    # 检查进程是否存在
    if kill -0 $pid 2>/dev/null; then
        log_warn "API 进程已启动但健康检查超时, PID: $pid"
    else
        log_error "API 服务启动失败, 查看日志: tail -f $LOG_DIR/api.log"
        return 1
    fi
}

start_frontend() {
    log_info "启动前端服务 (Vite, 端口 $FRONTEND_PORT)..."
    kill_port $FRONTEND_PORT

    cd "$TARGET_DIR/web/frontend"
    nohup npx vite --host 0.0.0.0 --port $FRONTEND_PORT \
        > "$LOG_DIR/frontend.log" 2>&1 &
    local pid=$!
    echo $pid > "$PID_DIR/frontend.pid"

    # Vite 启动较快
    for i in $(seq 1 10); do
        sleep 1
        if curl -s --max-time 2 "http://localhost:$FRONTEND_PORT" > /dev/null 2>&1; then
            log_ok "前端服务已启动 (PID: $pid, 端口: $FRONTEND_PORT)"
            return 0
        fi
    done

    if kill -0 $pid 2>/dev/null; then
        log_warn "前端进程已启动但健康检查超时, PID: $pid"
    else
        log_error "前端服务启动失败, 查看日志: tail -f $LOG_DIR/frontend.log"
        return 1
    fi
}

start_daemon() {
    log_info "启动后端守护进程 (TrendRadar 调度)..."
    pkill -f "start_platform.py" 2>/dev/null || true
    sleep 1

    cd "$TARGET_DIR"
    nohup uv run python scripts/start_platform.py \
        > "$LOG_DIR/daemon.log" 2>&1 &
    local pid=$!
    echo $pid > "$PID_DIR/daemon.pid"

    sleep 2
    if kill -0 $pid 2>/dev/null; then
        log_ok "后端守护进程已启动 (PID: $pid)"
    else
        log_error "后端守护进程启动失败, 查看日志: tail -f $LOG_DIR/daemon.log"
        return 1
    fi
}

start_all() {
    echo ""
    echo -e "${BOLD}${CYAN}╔══════════════════════════════════════════╗${NC}"
    echo -e "${BOLD}${CYAN}║   testplatv1  热点发现平台 - 服务部署  ║${NC}"
    echo -e "${BOLD}${CYAN}╚══════════════════════════════════════════╝${NC}"
    echo ""

    # 创建必要目录
    mkdir -p "$LOG_DIR" "$PID_DIR"

    # 记录总耗时
    local t_start=$(date +%s)

    # ── 顺序启动 ──
    check_environment
    echo ""
    extract_project
    echo ""
    install_dependencies
    echo ""

    log_info ">>> 第4步: 启动全部服务 <<<"
    echo ""

    local failures=0

    start_api || ((failures++))
    echo ""

    start_frontend || ((failures++))
    echo ""

    start_daemon || ((failures++))
    echo ""

    # ── 状态报告 ──
    local t_end=$(date +%s)
    local elapsed=$((t_end - t_start))

    echo ""
    echo -e "${BOLD}${GREEN}╔══════════════════════════════════════════╗${NC}"
    echo -e "${BOLD}${GREEN}║        部署完成! (耗时 ${elapsed}s)           ║${NC}"
    echo -e "${BOLD}${GREEN}╚══════════════════════════════════════════╝${NC}"
    echo ""

    show_status
}

# ============================================================================
# 服务停止
# ============================================================================
stop_all() {
    echo -e "${YELLOW}>>> 停止全部服务 <<<${NC}"
    echo ""

    # 优雅停止
    for pid_file in "$PID_DIR"/*.pid; do
        if [ -f "$pid_file" ]; then
            local pid=$(cat "$pid_file")
            local svc=$(basename "$pid_file" .pid)
            if kill -0 "$pid" 2>/dev/null; then
                kill "$pid" 2>/dev/null && log_ok "已停止 $svc (PID: $pid)" || log_warn "停止 $svc 失败"
            else
                log_info "$svc 未运行 (PID: $pid 不存在)"
            fi
            rm -f "$pid_file"
        fi
    done

    # 强制清理残留进程
    pkill -f "uvicorn app.main:app" 2>/dev/null && log_info "清理残留 uvicorn 进程" || true
    pkill -f "node.*vite" 2>/dev/null && log_info "清理残留 vite 进程" || true
    pkill -f "start_platform.py" 2>/dev/null && log_info "清理残留 daemon 进程" || true

    # 释放端口
    fuser -k $API_PORT/tcp 2>/dev/null || true
    fuser -k $FRONTEND_PORT/tcp 2>/dev/null || true

    sleep 1
    echo ""
    log_ok "全部服务已停止"
}

# ============================================================================
# 服务状态
# ============================================================================
show_status() {
    echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${BOLD}  服务状态一览${NC}"
    echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo ""

    # API 服务
    if curl -s --max-time 3 "http://localhost:$API_PORT/api/status" > /dev/null 2>&1; then
        echo -e "  ${GREEN}●${NC} API 服务    端口: ${BOLD}$API_PORT${NC}  →  http://localhost:$API_PORT"
        echo -e "    API 文档:  http://localhost:$API_PORT/docs"
    else
        echo -e "  ${RED}○${NC} API 服务    端口: $API_PORT  —  未响应"
    fi

    # 前端服务
    if curl -s --max-time 3 "http://localhost:$FRONTEND_PORT" > /dev/null 2>&1; then
        echo -e "  ${GREEN}●${NC} 前端服务    端口: ${BOLD}$FRONTEND_PORT${NC}  →  http://localhost:$FRONTEND_PORT"
    else
        echo -e "  ${RED}○${NC} 前端服务    端口: $FRONTEND_PORT  —  未响应"
    fi

    # 守护进程
    if pgrep -f "start_platform.py" > /dev/null 2>&1; then
        local dpid=$(pgrep -f "start_platform.py" | head -1)
        echo -e "  ${GREEN}●${NC} 后端守护    进程: $dpid  →  TrendRadar 定时调度"
    else
        echo -e "  ${RED}○${NC} 后端守护    —  未运行"
    fi

    echo ""
    echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${BOLD}  管理命令${NC}"
    echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo ""
    echo -e "  查看日志:"
    echo -e "    ${CYAN}tail -f $LOG_DIR/api.log${NC}      (API 日志)"
    echo -e "    ${CYAN}tail -f $LOG_DIR/frontend.log${NC}  (前端日志)"
    echo -e "    ${CYAN}tail -f $LOG_DIR/daemon.log${NC}    (守护进程日志)"
    echo ""
    echo -e "  服务管理:"
    echo -e "    ${CYAN}bash $TARGET_DIR/deploy_remote_testplatv1.sh stop${NC}    停止全部"
    echo -e "    ${CYAN}bash $TARGET_DIR/deploy_remote_testplatv1.sh start${NC}   启动全部"
    echo -e "    ${CYAN}bash $TARGET_DIR/deploy_remote_testplatv1.sh restart${NC} 重启全部"
    echo -e "    ${CYAN}bash $TARGET_DIR/deploy_remote_testplatv1.sh status${NC}  查看状态"
    echo ""
    echo -e "  网络访问 (服务器 IP: ${BOLD}192.168.12.71${NC}):"
    echo -e "    前端页面: ${CYAN}http://192.168.12.71:$FRONTEND_PORT${NC}"
    echo -e "    API 文档: ${CYAN}http://192.168.12.71:$API_PORT/docs${NC}"
    echo -e "    API 状态: ${CYAN}http://192.168.12.71:$API_PORT/api/status${NC}"
    echo ""
}

# ============================================================================
# 主入口
# ============================================================================
case "${1:-start}" in
    start)
        start_all
        ;;
    stop)
        stop_all
        ;;
    status)
        show_status
        ;;
    restart)
        stop_all
        echo ""
        sleep 2
        start_all
        ;;
    *)
        echo "用法: bash deploy_remote_testplatv1.sh {start|stop|status|restart}"
        echo ""
        echo "  start   - 完整部署并启动全部服务"
        echo "  stop    - 停止全部服务"
        echo "  status  - 查看服务运行状态"
        echo "  restart - 重启全部服务"
        exit 1
        ;;
esac
