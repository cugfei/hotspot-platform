#!/bin/bash
# ============================================
# 步骤3: 远程部署脚本 (在Ubuntu服务器上执行)
# 解压项目并启动所有服务
# ============================================

set -e

# 配置
TARGET_DIR="/home/ceshi/trendradar_project"
PACKAGE_FILE=""  # 会自动查找

# 端口配置
BACKEND_PORT=8080
FRONTEND_PORT=5173
API_PORT=8000

# 颜色
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

# ============================================
# 函数
# ============================================

log_info() {
    echo -e "${CYAN}[INFO]${NC} $1"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [INFO] $1" >> deploy_remote.log
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [SUCCESS] $1" >> deploy_remote.log
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [WARN] $1" >> deploy_remote.log
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [ERROR] $1" >> deploy_remote.log
}

# ============================================
# 主程序
# ============================================

clear
echo "============================================"
echo "  远程部署脚本 - TrendRadar Project"
echo "============================================"
echo ""

log_info "开始远程部署"
log_info "目标目录: $TARGET_DIR"

# 步骤 1: 查找压缩包
log_info "步骤 1/6: 查找上传的压缩包..."
cd ~/
PACKAGE_FILE=$(ls -t trendradar_full_*.tar.gz 2>/dev/null | head -n 1)

if [ -z "$PACKAGE_FILE" ]; then
    log_error "未找到压缩包 (trendradar_full_*.tar.gz)"
    log_info "当前目录文件列表:"
    ls -lh ~/*.tar.gz 2>/dev/null || echo "  未找到任何 tar.gz 文件"
    exit 1
fi

log_success "找到压缩包: $PACKAGE_FILE"
PACKAGE_SIZE=$(du -h ~/$PACKAGE_FILE | cut -f1)
log_info "压缩包大小: $PACKAGE_SIZE"

# 步骤 2: 创建目标目录
log_info "步骤 2/6: 创建目标目录..."
mkdir -p $TARGET_DIR
if [ $? -eq 0 ]; then
    log_success "目录创建成功: $TARGET_DIR"
else
    log_error "目录创建失败"
    exit 1
fi

# 步骤 3: 解压项目
log_info "步骤 3/6: 解压项目文件..."
log_info "这可能需要几分钟..."

cd $TARGET_DIR
tar -xzvf ~/$PACKAGE_FILE -C $TARGET_DIR

if [ $? -eq 0 ]; then
    log_success "解压成功!"
    log_info "文件列表 (前15行):"
    ls -lh $TARGET_DIR | head -n 15
else
    log_error "解压失败"
    exit 1
fi

# 步骤 4: 创建必要目录
log_info "步骤 4/6: 创建必要目录..."
cd $TARGET_DIR
mkdir -p logs
mkdir -p .pids
mkdir -p storage
mkdir -p cache
log_success "目录创建完成"

# 步骤 5: 检查环境
log_info "步骤 5/6: 检查运行环境..."

echo "  检查 Python..."
if command -v python3 &> /dev/null; then
    PYTHON_VERSION=$(python3 --version)
    log_success "  Python3 已安装: $PYTHON_VERSION"
else
    log_warn "  Python3 未安装"
fi

echo "  检查 uv..."
if command -v uv &> /dev/null; then
    UV_VERSION=$(uv --version)
    log_success "  uv 已安装: $UV_VERSION"
else
    log_warn "  uv 未安装 (将尝试安装)"
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "  检查 Node.js..."
if command -v node &> /dev/null; then
    NODE_VERSION=$(node --version)
    log_success "  Node.js 已安装: $NODE_VERSION"
else
    log_warn "  Node.js 未安装"
fi

echo "  检查 npm..."
if command -v npm &> /dev/null; then
    NPM_VERSION=$(npm --version)
    log_success "  npm 已安装: $NPM_VERSION"
else
    log_warn "  npm 未安装"
fi

# 步骤 6: 启动服务
log_info "步骤 6/6: 启动服务..."

# 停止旧进程
log_info "停止旧进程..."
pkill -f "start_platform.py" 2>/dev/null && log_info "  停止旧后端服务" || log_info "  无旧后端服务"
pkill -f "npm run dev" 2>/dev/null && log_info "  停止旧前端服务" || log_info "  无旧前端服务"
pkill -f "uvicorn app.main:app" 2>/dev/null && log_info "  停止旧API服务" || log_info "  无旧API服务"
sleep 2

# 启动后端服务
log_info "启动后端服务 (端口: $BACKEND_PORT)..."
cd $TARGET_DIR
nohup uv run python scripts/start_platform.py > logs/backend.log 2>&1 &
BACKEND_PID=$!
echo $BACKEND_PID > .pids/backend.pid
log_success "  后端服务已启动 (PID: $BACKEND_PID)"

# 等待后端启动
sleep 3

# 启动前端服务
log_info "启动前端服务 (端口: $FRONTEND_PORT)..."
cd $TARGET_DIR/web
nohup npm run dev > ../logs/frontend.log 2>&1 &
FRONTEND_PID=$!
echo $FRONTEND_PID > ../.pids/frontend.pid
log_success "  前端服务已启动 (PID: $FRONTEND_PID)"

# 等待前端启动
sleep 3

# 启动 API 服务
log_info "启动 API 服务 (端口: $API_PORT)..."
cd $TARGET_DIR
nohup uv run uvicorn app.main:app --host 0.0.0.0 --port $API_PORT --reload > logs/api.log 2>&1 &
API_PID=$!
echo $API_PID > .pids/api.pid
log_success "  API 服务已启动 (PID: $API_PID)"

# 等待服务启动
sleep 5

# 验证服务
log_info "验证服务状态..."
echo ""
ps aux | grep -E "(start_platform|npm run dev|uvicorn)" | grep -v grep

echo ""
echo "============================================"
echo "  部署完成!"
echo "============================================"
echo ""
log_success "所有服务已启动"
echo ""
echo "服务信息:"
echo "  ✓ 后端服务  - 端口: $BACKEND_PORT - PID: $BACKEND_PID"
echo "  ✓ 前端服务  - 端口: $FRONTEND_PORT - PID: $FRONTEND_PID"
echo "  ✓ API 服务  - 端口: $API_PORT - PID: $API_PID"
echo ""
echo "访问地址:"
echo "  - 后端: http://$(hostname -I | awk '{print $1}'):$BACKEND_PORT"
echo "  - 前端: http://$(hostname -I | awk '{print $1}'):$FRONTEND_PORT"
echo "  - API: http://$(hostname -I | awk '{print $1}'):$API_PORT"
echo "  - API 文档: http://$(hostname -I | awk '{print $1}'):$API_PORT/docs"
echo ""
echo "日志文件:"
echo "  - 后端: tail -f $TARGET_DIR/logs/backend.log"
echo "  - 前端: tail -f $TARGET_DIR/logs/frontend.log"
echo "  - API: tail -f $TARGET_DIR/logs/api.log"
echo ""
echo "管理命令:"
echo "  查看进程: ps aux | grep -E '(start_platform|npm|uvicorn)'"
echo "  停止服务: kill $BACKEND_PID $FRONTEND_PID $API_PID"
echo "  重启服务: bash deploy_remote.sh"
echo ""
log_info "部署日志已保存到: $TARGET_DIR/deploy_remote.log"
echo ""
