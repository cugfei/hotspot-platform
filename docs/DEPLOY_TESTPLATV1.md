# testplatv1 部署文档

> **热点发现平台** — 整合 TrendRadar、crawl4ai、we-mp-rss 的全栈热点监控系统

---

## 📋 项目概述

testplatv1 是一个全栈热点发现平台，由以下核心组件构成：

| 组件 | 技术栈 | 说明 |
|------|--------|------|
| **API 服务** | FastAPI + Uvicorn | RESTful API，提供热点数据、用户管理等接口 |
| **前端页面** | React 19 + Vite + Ant Design | 管理后台 SPA，代理 API 请求 |
| **后端守护** | Python (TrendRadar调度) | 定时采集热榜数据、AI分析、推送通知 |
| **数据爬取** | crawl4ai | 文章正文爬取引擎 |

---

## 🔌 服务端口一览

| 服务名称 | 端口号 | 协议 | 说明 |
|----------|--------|------|------|
| **API 服务** | `8000` | HTTP | FastAPI 主服务，提供 REST API |
| **前端页面** | `5173` | HTTP | Vite 开发服务器 (React SPA) |
| **后端守护** | 无独立端口 | — | 后台进程，非 HTTP 服务 |

### 访问地址

```
前端页面 : http://192.168.12.71:5173
API 状态 : http://192.168.12.71:8000/api/status
API 文档 : http://192.168.12.71:8000/docs
API 交互 : http://192.168.12.71:8000/redoc
```

### 前端代理配置

前端 Vite 开发服务器已配置代理：

```
/api  →  http://localhost:8000
```

因此前端页面通过 `/api/*` 路径访问 API 时无需跨域处理。

---

## 🚀 启动命令

### Windows (本地开发)

| 服务 | 工作目录 | 启动命令 |
|------|----------|----------|
| API 服务 | 项目根目录 | `uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload` |
| 前端页面 | `web/frontend/` | `npm run dev` |
| 后端守护 | 项目根目录 | `uv run python scripts/start_platform.py` |

### Ubuntu (生产部署)

所有服务由 `deploy_remote_testplatv1.sh` 统一管理：

```bash
# 启动全部服务
bash /home/ceshi/testplatv1/deploy_remote_testplatv1.sh start

# 停止全部服务
bash /home/ceshi/testplatv1/deploy_remote_testplatv1.sh stop

# 重启全部服务
bash /home/ceshi/testplatv1/deploy_remote_testplatv1.sh restart

# 查看服务状态
bash /home/ceshi/testplatv1/deploy_remote_testplatv1.sh status
```

### 单独启动某个服务

```bash
# API 服务 (端口 8000)
cd /home/ceshi/testplatv1
nohup uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload > logs/api.log 2>&1 &

# 前端页面 (端口 5173)
cd /home/ceshi/testplatv1/web/frontend
nohup npx vite --host 0.0.0.0 --port 5173 > ../../logs/frontend.log 2>&1 &

# 后端守护
cd /home/ceshi/testplatv1
nohup uv run python scripts/start_platform.py > logs/daemon.log 2>&1 &
```

---

## 🛠️ 部署流程

### 一键部署 (推荐)

在 Windows 项目根目录执行：

```powershell
.\deploy_testplatv1.ps1
```

脚本将自动完成：
1. **打包** — 使用 `tar` 将项目打包为 `testplatv1_YYYYMMDD_HHMMSS.tar.gz`
2. **上传** — 通过 paramiko (Python SSH 库) 上传到 `192.168.12.71:/home/ceshi/`
3. **部署** — 远程执行 `deploy_remote_testplatv1.sh`，完成解压、依赖安装、服务启动
4. **验证** — 检查所有服务状态

### 分步执行

```powershell
# 仅测试 SSH 连接
.\deploy_testplatv1.ps1 -OnlyTest

# 仅打包 (不部署)
.\deploy_testplatv1.ps1 -SkipUpload -SkipDeploy

# 仅上传已有包
.\deploy_testplatv1.ps1 -SkipPackage -SkipDeploy

# 仅远程部署 (服务器已有项目)
.\deploy_testplatv1.ps1 -SkipPackage -SkipUpload
```

---

## 📁 文件结构

### 部署脚本

| 文件 | 位置 | 用途 |
|------|------|------|
| `deploy_testplatv1.ps1` | 项目根目录 | **主部署脚本** (Windows PowerShell) |
| `deploy_ssh_helper.py` | 项目根目录 | SSH/SCP 辅助工具 (基于 paramiko) |
| `deploy_remote_testplatv1.sh` | 项目根目录 (同步上传到服务器) | **远程部署脚本** (Ubuntu Bash) |

### 服务器目录结构

```
/home/ceshi/testplatv1/
├── app/                    # FastAPI 应用
│   ├── main.py             # API 入口
│   ├── models.py           # 数据模型
│   ├── api/                # API 路由
│   ├── core/               # 核心配置
│   ├── db/                 # 数据库
│   ├── schemas/            # Pydantic 模型
│   └── services/           # 业务服务
├── web/
│   └── frontend/           # React 前端
│       ├── src/            # 源代码
│       ├── package.json
│       └── vite.config.js
├── hot_content_bridge/     # 热榜采集引擎
├── crawl4ai/               # 文章爬取引擎
├── trendRadar/             # TrendRadar 核心
├── scripts/
│   └── start_platform.py   # 后端守护启动脚本
├── logs/                   # 服务日志
│   ├── api.log
│   ├── frontend.log
│   └── daemon.log
├── .pids/                  # 进程 PID 文件
│   ├── api.pid
│   ├── frontend.pid
│   └── daemon.pid
├── deploy_remote_testplatv1.sh   # 远程管理脚本
└── pyproject.toml          # Python 项目配置
```

---

## 📊 日志查看

```bash
# API 日志 (请求、错误)
tail -f /home/ceshi/testplatv1/logs/api.log

# 前端日志 (Vite 构建信息)
tail -f /home/ceshi/testplatv1/logs/frontend.log

# 守护进程日志 (热榜采集、AI 分析)
tail -f /home/ceshi/testplatv1/logs/daemon.log

# 部署日志 (环境检测、依赖安装)
tail -f /home/ceshi/deploy_testplatv1.log
```

---

## 🔧 故障排查

### 服务未启动

```bash
# 检查进程
ps aux | grep -E "(uvicorn|vite|start_platform)"

# 检查端口占用
ss -tlnp | grep -E "(8000|5173)"

# 查看完整日志
cat /home/ceshi/testplatv1/logs/api.log
```

### 端口被占用

```bash
# 释放端口
fuser -k 8000/tcp
fuser -k 5173/tcp
```

### 依赖问题

```bash
cd /home/ceshi/testplatv1

# 重装 Python 依赖
uv sync --no-cache

# 重装前端依赖
cd web/frontend && rm -rf node_modules && npm install
```

### SSH 连接失败

```powershell
# 测试连接
.\deploy_testplatv1.ps1 -OnlyTest

# 手动测试
ssh ceshi@192.168.12.71
```

---

## ⚙️ 环境要求

### 服务器 (Ubuntu)
- Python 3.12+
- uv (Python 包管理器)
- Node.js 18+
- npm 9+

### Windows 部署端
- Python 3.12+ (用于运行 deploy_ssh_helper.py)
- paramiko 库 (`pip install paramiko`)
- tar 命令 (Git for Windows 自带)
- 能访问 192.168.12.71:22

---

## 📝 注意事项

1. **首次部署**：需要服务器安装 Python3、Node.js、uv，脚本会自动检测并安装
2. **sudo 密码**：服务器端使用 root 密码 `123456` 进行 sudo 操作
3. **打包排除**：自动排除 `.git`、`__pycache__`、`.venv`、`logs`、`cache` 等目录
4. **旧项目备份**：每次部署会备份旧目录到 `testplatv1_backup_YYYYMMDD_HHMMSS`
5. **防火墙**：确保服务器开放 8000、5173 端口

---

> **最后更新**: 2026-06-16 | **版本**: v1.0
