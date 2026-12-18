#!/usr/bin/env bash
# 启动 KB 服务（嵌入 + 检索 + 定时新陈代谢）。
# 前置：kb_services/.venv 已创建且依赖已装，Qdrant 数据目录存在。
#
# 关键：
# - embed_service / rag_service / 定时新陈代谢(scheduler) 均以「崩溃自动拉起」保活循环运行，
#   避免任一进程静默退出后导致智能助手检索链路失效（历史问题：embed_service 退出后
#   rag_service 向量化 Connection refused，/kb/search 全部 500）。
# - 使用 kb_services/.venv 解释器（系统 python3.10 无 fastembed，会启动失败）。
# - 复用 /tmp/fastembed_cache 已下载的 bge-small-zh 模型，避免重复下载。
set -e
cd "$(dirname "$0")"

# 走国内镜像下载模型（HuggingFace 直连不可达）
export HF_ENDPOINT=https://hf-mirror.com
export HF_HUB_DISABLE_PROGRESS_BARS=1
# 复用已下载的嵌入模型缓存（bge-small-zh-v1.5）
export FASTEMBED_CACHE_DIR=/tmp/fastembed_cache
# 离线/内网：直接加载本地已就绪的模型目录，跳过 HuggingFace 下载
# （无外网环境下从 ModelScope 下载的 Qdrant/bge-small-zh-v1.5 已置于此目录）
export EMBED_MODEL_PATH="$(dirname "$0")/models/Qdrant/bge-small-zh-v1.5"

# 使用本目录的 venv（含 fastembed / onnxruntime），而非系统 python
VENV_PY="$(dirname "$0")/.venv/bin/python"
PY="${VENV_PY}"
[ -x "$PY" ] || PY="$(command -v python3)"

EMBED_PORT=8004
RAG_PORT=8005

# 等待某 URL 返回 2xx（最多 wait_max 秒），用于启动顺序校验
wait_for_health() {
  local url="$1"
  local wait_max="$2"
  local waited=0
  while [ "$waited" -lt "$wait_max" ]; do
    if curl -s -m 2 -o /dev/null -w "%{http_code}" "$url" 2>/dev/null | grep -qE '^2'; then
      return 0
    fi
    sleep 2
    waited=$((waited + 2))
  done
  return 1
}

# 带保活的子进程包装：进程退出后 sleep 2 自动重启，永不退出。
# 使用 setsid 完全脱离当前会话/进程组，避免父 shell 退出时收到 SIGHUP 被连带杀死。
keepalive() {
  local name="$1"
  local cmd="$2"
  local logfile="$3"
  echo "启动 $name（保活模式）..."
  # setsid 新建会话，nohup 忽略 SIGHUP，& 后台；主脚本退出后仍能独立存活
  setsid bash -c "
    while true; do
      echo \"[\$(date '+%F %T')] $name 启动\" >> '$logfile'
      $cmd >> '$logfile' 2>&1
      echo \"[\$(date '+%F %T')] $name 退出，2s 后重启\" >> '$logfile'
      sleep 2
    done
  " >/dev/null 2>&1 &
  echo "  pid $!"
}

# 1) 先启动 embed_service（必须先于 rag 就绪，否则 rag 向量化会 Connection refused）
keepalive "embed_service" "$PY embed_service.py" "embed_service.log"

echo "等待 embed_service(127.0.0.1:$EMBED_PORT) 就绪 ..."
if wait_for_health "http://127.0.0.1:$EMBED_PORT/health" 120; then
  echo "  embed_service 已就绪"
else
  echo "  [警告] embed_service 在 120s 内未就绪，仍继续启动 rag（检索将不可用直到 embed 恢复）"
fi

# 2) 再启动 rag_service
keepalive "rag_service" "$PY rag_service.py" "rag_service.log"

echo "等待 rag_service(127.0.0.1:$RAG_PORT) 就绪 ..."
if wait_for_health "http://127.0.0.1:$RAG_PORT/health" 30; then
  echo "  rag_service 已就绪"
else
  echo "  [警告] rag_service 在 30s 内未就绪"
fi

# 3) 启动定时新陈代谢（增量导入 + 过期清理，自动保持知识库新鲜）
#    首次立即跑一次完整新陈代谢，之后进入定时循环（默认每 6 小时导入、每日清理）。
#    日志：kb_maintenance.log
keepalive "kb_maintenance" "$PY import_to_kb.py --schedule" "kb_maintenance.log"

echo "等待 kb_maintenance 首次运行（增量导入，可能耗时）..."
sleep 5
if grep -q "定时新陈代谢已注册" kb_maintenance.log 2>/dev/null; then
  echo "  kb_maintenance 定时循环已注册"
else
  echo "  [警告] kb_maintenance 未正常启动，请查 kb_maintenance.log"
fi

echo "启动完成。embed/rag/kb_maintenance 均以保活模式运行（崩溃自动重启）。"
curl -s http://127.0.0.1:$EMBED_PORT/health && echo
curl -s http://127.0.0.1:$RAG_PORT/health && echo
