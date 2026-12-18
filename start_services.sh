#!/bin/bash
# Quick service starter for testplatv1
set -e

PROJ=/home/ceshi/testplatv1
cd $PROJ

# Ensure dirs exist
mkdir -p logs .pids

echo "=== Stopping old services ==="
fuser -k 8000/tcp 2>/dev/null || true
fuser -k 5173/tcp 2>/dev/null || true
pkill -f start_platform.py 2>/dev/null || true
sleep 2

echo "=== Starting API (port 8000) ==="
cd $PROJ
nohup uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload > logs/api.log 2>&1 &
echo $! > .pids/api.pid
for i in 1 2 3 4 5 6 7 8 9 10; do
    sleep 1
    if curl -s http://localhost:8000/api/status > /dev/null 2>&1; then
        echo "API OK (PID: $(cat .pids/api.pid))"
        break
    fi
    if [ $i -eq 10 ]; then
        echo "API FAILED - check logs:"
        tail -20 logs/api.log
    fi
done

echo "=== Starting Frontend (port 5173) ==="
cd $PROJ/web/frontend
nohup npx vite --host 0.0.0.0 --port 5173 > ../../logs/frontend.log 2>&1 &
echo $! > ../../.pids/frontend.pid
for i in 1 2 3 4 5 6 7 8; do
    sleep 1
    if curl -s -o /dev/null -w '%{http_code}' http://localhost:5173 | grep -q 200; then
        echo "Frontend OK (PID: $(cat ../../.pids/frontend.pid))"
        break
    fi
    if [ $i -eq 8 ]; then
        echo "Frontend may need more time, PID: $(cat ../../.pids/frontend.pid)"
    fi
done

echo "=== Starting Daemon ==="
cd $PROJ
nohup uv run python scripts/start_platform.py > logs/daemon.log 2>&1 &
echo $! > .pids/daemon.pid
sleep 2
if kill -0 $(cat .pids/daemon.pid) 2>/dev/null; then
    echo "Daemon OK (PID: $(cat .pids/daemon.pid))"
else
    echo "Daemon FAILED - check logs:"
    tail -20 logs/daemon.log
fi

echo ""
echo "=== ALL SERVICES STARTED ==="
echo "API:      http://192.168.12.71:8000"
echo "API Docs: http://192.168.12.71:8000/docs"
echo "Frontend: http://192.168.12.71:5173"
echo ""
