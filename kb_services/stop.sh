#!/usr/bin/env bash
# 停止 KB 服务
cd "$(dirname "$0")"
pkill -f "python embed_service.py" 2>/dev/null && echo "stopped embed_service" || echo "embed_service not running"
pkill -f "python rag_service.py" 2>/dev/null && echo "stopped rag_service" || echo "rag_service not running"
