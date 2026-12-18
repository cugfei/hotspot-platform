# 热点发现平台 - 完整部署操作手册

> 版本：1.0.0  
> 适用系统：Ubuntu 20.04 LTS / 22.04 LTS / 24.04 LTS  
> 适用项目：Cur-test - v3

---

## 目录

1. [环境准备要求](#1-环境准备要求)
2. [项目打包步骤](#2-项目打包步骤)
3. [虚拟机环境配置](#3-虚拟机环境配置)
4. [项目传输与部署](#4-项目传输与部署)
5. [运行环境配置](#5-运行环境配置)
6. [项目启动流程](#6-项目启动流程)
7. [验证与测试步骤](#7-验证与测试步骤)
8. [维护与监控建议](#8-维护与监控建议)
9. [常见问题排查 (FAQ)](#9-常见问题排查-faq)

---

## 1. 环境准备要求

### 1.1 硬件要求

| 配置项 | 最低要求 | 推荐配置 |
|--------|---------|---------|
| CPU | 2核 | 4核及以上 |
| 内存 | 4 GB | 8 GB及以上 |
| 磁盘 | 20 GB 可用空间 | 50 GB SSD 及以上 |
| 网络 | 1 Mbps 带宽 | 10 Mbps 带宽 |

### 1.2 软件版本要求

| 组件 | 版本 | 备注 |
|------|------|------|
| 操作系统 | Ubuntu 20.04 LTS / 22.04 LTS / 24.04 LTS | 推荐 22.04 LTS |
| Python | 3.12 | 项目指定版本（见 `.python-version`） |
| Node.js | 20.x / 22.x LTS | 前端构建依赖 |
| npm | 10.x | 随 Node.js 一同安装 |
| uv | 最新版 | Python 包管理器（替代 pip/poetry） |
| SQLite | 3.x | Ubuntu 系统自带 |
| systemd | 245+ | Ubuntu 系统自带 |
| Git | 2.x | 可选（用于版本管理） |
| curl / wget | 最新版 | 文件传输工具 |

### 1.3 网络端口要求

| 端口 | 服务 | 是否必须对外开放 | 用途 |
|------|------|----------------|------|
| 8000 | FastAPI 后端 API | 是（或通过 Nginx 反代） | 热点发现平台后端 |
| 5173 | Vite 前端开发服务器 | 否（生产环境使用构建产物） | 前端开发调试 |
| 8080 | we-mp-rss 微信公众号服务 | 可选（若启用公众号功能） | 微信公众号 RSS 订阅 |
| 22 | SSH | 是（运维管理） | 远程登录 |
| 80 | HTTP | 推荐（Nginx 反代） | Web 访问入口 |
| 443 | HTTPS | 推荐 | 加密 Web 访问 |

### 1.4 外网访问要求

部署过程中需要外网访问以下服务：

- `pypi.org` / `pypi.tuna.tsinghua.edu.cn`：Python 包下载
- `registry.npmjs.org`：Node.js 包下载
- `open.bigmodel.cn`：智谱 AI API（AI 分析功能必需）
- 各个热榜源网站（华尔街见闻、澎湃新闻、财联社等）

---

## 2. 项目打包步骤

### 2.1 项目目录结构说明

```
Cur-test - v3/                        # 项目根目录
├── app/                              # FastAPI 后端应用
│   ├── api/                          # API 路由模块
│   │   ├── auth.py                   # 认证相关 API（登录/注册）
│   │   ├── hotspots.py               # 热榜 API
│   │   ├── articles.py               # 文章 API
│   │   ├── ai_analysis.py            # AI 分析 API
│   │   ├── assistant.py              # AI 助手 API
│   │   ├── config.py                 # 配置管理 API
│   │   ├── media.py                  # 媒体处理 API
│   │   ├── notifications.py          # 通知推送 API
│   │   ├── sources.py                # 数据源 API
│   │   ├── users.py                  # 用户管理 API
│   │   └── wechat.py                 # 微信相关 API
│   ├── core/
│   │   ├── database.py               # SQLite 数据库连接池管理
│   │   ├── permission.py             # 权限管理
│   │   └── security.py               # 安全相关工具
│   ├── integrations/                 # 集成模块
│   ├── services/                     # 业务服务层
│   ├── models.py                     # 数据库模型定义
│   └── main.py                       # FastAPI 应用入口
├── hot_content_bridge/               # 热榜采集 & 正文爬取桥接模块
│   ├── config.yaml                   # 桥接配置（调度间隔、采集设置）
│   ├── daemon.py                     # PipelineDaemon 守护进程
│   ├── pipeline_runner.py            # 流水线执行器
│   ├── article_crawler.py            # 正文爬虫（基于 crawl4ai）
│   └── cli.py                        # 命令行入口
├── trendRadar/                       # TrendRadar 热榜采集引擎
│   ├── config/
│   │   ├── config.yaml               # TrendRadar 主配置（AI模型、平台开关）
│   │   └── timeline.yaml             # 时间线配置（调度时间段）
│   └── [其他运行时文件]
├── crawl4ai/                         # crawl4ai 网页内容提取引擎
│   └── [子项目代码]
├── web/frontend/                      # React + Vite 前端
│   ├── src/                          # 源代码
│   │   ├── pages/                    # 页面组件
│   │   ├── components/               # 通用组件
│   │   ├── services/                 # API 服务封装
│   │   ├── contexts/                 # React Context（状态管理）
│   │   └── theme/                    # 主题配置
│   ├── package.json                  # 前端依赖配置
│   └── vite.config.js                # Vite 构建配置
├── we-mp-rss/                        # 微信公众号 RSS 服务（可选）
│   ├── main.py                       # 主入口
│   ├── web.py                        # FastAPI 应用
│   └── [其他模块]
├── scripts/
│   ├── start_platform.py             # 平台整体启动脚本（推荐）
│   └── [其他运维脚本]
├── pyproject.toml                    # Python 项目元数据 & 依赖声明
├── package.json                      # 根目录 npm 配置（esbuild）
├── .python-version                   # 指定 Python 版本 = 3.12
└── README.md
```

### 2.2 打包前准备（在 Windows 开发机执行）

#### 2.2.1 清理临时文件

在项目根目录下执行以下清理操作，排除不需要打包的文件：

```powershell
# 进入项目根目录
cd "d:\chao-TrendRadar\Cur-test - v3"

# 删除 Python 缓存文件
Get-ChildItem -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Get-ChildItem -Recurse -Directory -Filter "*.egg-info" | Remove-Item -Recurse -Force
Get-ChildItem -Recurse -Directory -Filter ".pytest_cache" | Remove-Item -Recurse -Force
Get-ChildItem -Recurse -Directory -Filter ".mypy_cache" | Remove-Item -Recurse -Force

# 删除前端构建产物（在服务器上重新构建更稳妥）
# 注意：如果前端在服务器上无法安装依赖，也可以在本地先构建好
if (Test-Path "web\frontend\dist") {
    Remove-Item -Recurse -Force "web\frontend\dist"
}

# 删除 node_modules（体积大，在服务器上重新安装）
# 注意：如果服务器网络不通畅，可保留 node_modules 一并打包
if (Test-Path "web\frontend\node_modules") {
    Remove-Item -Recurse -Force "web\frontend\node_modules"
}

# 删除 .git 目录（如存在）
if (Test-Path ".git") {
    Remove-Item -Recurse -Force ".git"
}

# 删除 IDE 配置（可选）
Get-ChildItem -Recurse -Directory -Filter ".idea" | Remove-Item -Recurse -Force
Get-ChildItem -Recurse -Directory -Filter ".vscode" | Remove-Item -Recurse -Force
```

#### 2.2.2 验证关键配置文件

打包前确认以下配置文件存在且内容正确：

| 文件 | 检查项 |
|------|--------|
| `hot_content_bridge/config.yaml` | `hotlist_interval_minutes: 90`、`full_trendradar_sync: true` |
| `trendRadar/config/config.yaml` | `ai_analysis.enabled: true`、API Key 配置正确 |
| `trendRadar/config/timeline.yaml` | 时间段配置合理 |
| `pyproject.toml` | 依赖声明完整 |
| `.python-version` | 内容为 `3.12` |

### 2.3 使用 tar.gz 打包（推荐，跨平台兼容性好）

#### 方案 A：在 PowerShell 中使用 tar 命令（Windows 10+ 自带）

```powershell
cd "d:\chao-TrendRadar"

# 打包整个项目目录
tar -czvf hotspot-platform-v1.0.0.tar.gz "Cur-test - v3"

# 查看文件大小（确认打包成功）
Get-Item hotspot-platform-v1.0.0.tar.gz | Format-List Name, Length
```

**预期输出**：文件大小通常在 **50 MB ~ 200 MB** 之间（取决于是否包含 `node_modules`）。

#### 方案 B：使用 7-Zip 打包（如果 tar 不可用）

```powershell
# 假设已安装 7-Zip 到默认路径
& "C:\Program Files\7-Zip\7z.exe" a -t7z hotspot-platform-v1.0.0.7z "d:\chao-TrendRadar\Cur-test - v3"
```

> **注意**：在 Ubuntu 服务器上解压 `.7z` 需要先安装 `p7zip-full`。推荐使用 `.tar.gz` 格式。

### 2.4 计算文件校验和（可选但推荐）

为确保传输过程中文件未损坏，计算 SHA256 校验和：

```powershell
# 在 Windows PowerShell 中
Get-FileHash -Algorithm SHA256 "d:\chao-TrendRadar\hotspot-platform-v1.0.0.tar.gz"
```

**输出示例**：
```
Algorithm       Hash
---------       ----
SHA256          3A7F8C2D1E9B4A6...（64位十六进制字符串）
```

将此 Hash 值记录下来，在服务器端解压后进行比对验证。

---

## 3. 虚拟机环境配置

### 3.1 基础系统检查

登录到 Ubuntu 虚拟机后，首先检查系统信息：

```bash
# 查看系统版本
lsb_release -a

# 查看 CPU / 内存 / 磁盘
echo "=== CPU 核心数 ===" && nproc
echo "=== 内存信息 ===" && free -h
echo "=== 磁盘使用 ===" && df -h /

# 查看当前内核
uname -r
```

### 3.2 更新系统包索引

```bash
# 更新包索引
sudo apt update

# 升级已安装的包（可选，建议在业务低峰期执行）
sudo apt upgrade -y

# 安装基础工具
sudo apt install -y \
    curl wget vim nano \
    build-essential \
    software-properties-common \
    apt-transport-https \
    ca-certificates \
    gnupg lsb-release \
    git unzip zip \
    net-tools
```

### 3.3 安装 Python 3.12

Ubuntu 22.04 默认仓库中 Python 版本为 3.10，需要添加 PPA 安装 3.12：

```bash
# 添加 deadsnakes PPA（提供多版本 Python）
sudo add-apt-repository -y ppa:deadsnakes/ppa

# 更新包索引
sudo apt update

# 安装 Python 3.12 及开发包
sudo apt install -y \
    python3.12 \
    python3.12-venv \
    python3.12-dev \
    python3-pip

# 验证安装
python3.12 --version
# 预期输出：Python 3.12.x
```

> **关于 Ubuntu 24.04**：该版本默认 Python 已是 3.12，可以直接使用系统自带版本，跳过添加 PPA 步骤。

### 3.4 安装 uv（Python 包管理器）

项目使用 `uv` 替代传统的 `pip` / `poetry`，它速度更快、更稳定：

```bash
# 官方安装脚本（推荐）
curl -LsSf https://astral.sh/uv/install.sh | sh

# 使环境变量生效
source "$HOME/.local/bin/env"

# 或者手动添加到 .bashrc
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc

# 验证安装
uv --version
# 预期输出：uv 0.4.x 或更高版本
```

> **国内镜像加速**（可选）：如果下载速度慢，可设置 uv 使用清华镜像：
> ```bash
> export UV_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"
> echo 'export UV_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"' >> ~/.bashrc
> ```

### 3.5 安装 Node.js 20.x（前端构建依赖）

```bash
# 使用 NodeSource 官方安装脚本
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs

# 验证安装
node --version   # 预期：v20.x.x
npm --version    # 预期：10.x.x
```

> **国内镜像加速**（可选）：
> ```bash
> npm config set registry https://registry.npmmirror.com
> ```

### 3.6 配置系统防火墙（ufw）

```bash
# 检查 ufw 状态
sudo ufw status

# 如果未启用，启用防火墙（谨慎操作，确保 SSH 端口先放行）
sudo ufw allow 22/tcp          # SSH
sudo ufw allow 8000/tcp        # FastAPI 后端
sudo ufw allow 8080/tcp        # we-mp-rss（如使用）
sudo ufw allow 80/tcp          # HTTP（如使用 Nginx）
sudo ufw allow 443/tcp         # HTTPS（如使用 Nginx）

sudo ufw enable
# 提示：Command may disrupt existing ssh connections. Proceed with operation (y|n)?
# 输入 y 回车确认

# 再次确认规则
sudo ufw status verbose
```

### 3.7 创建专用运行用户（推荐）

为了安全起见，不使用 root 直接运行业务进程：

```bash
# 创建名为 hotspot 的系统用户（不创建 home 目录，不可登录 shell）
sudo useradd -r -s /usr/sbin/nologin hotspot

# 创建数据目录（用于存放 SQLite 数据库、日志等）
sudo mkdir -p /opt/hotspot-platform
sudo mkdir -p /var/log/hotspot
sudo mkdir -p /var/lib/hotspot/data

# 设置目录所有权
sudo chown -R hotspot:hotspot /opt/hotspot-platform
sudo chown -R hotspot:hotspot /var/log/hotspot
sudo chown -R hotspot:hotspot /var/lib/hotspot

# 给当前用户临时权限（用于部署操作）
sudo usermod -aG hotspot $USER
newgrp hotspot    # 使组权限立即生效
```

---

## 4. 项目传输与部署

### 4.1 文件传输

有多种传输方式可选，按优先顺序推荐：

#### 方案 A：使用 scp 命令（从本地 Windows 传输到服务器）

在 Windows PowerShell 中执行（需要服务器的 SSH 访问权限）：

```powershell
# 语法：scp 本地文件路径 用户@服务器IP:目标路径
scp "d:\chao-TrendRadar\hotspot-platform-v1.0.0.tar.gz" \
    ubuntu@192.168.1.100:/tmp/

# 如果使用非默认 SSH 端口（如 2222）
# scp -P 2222 "文件路径" ubuntu@192.168.1.100:/tmp/
```

> 提示：将 `ubuntu@192.168.1.100` 替换为实际的用户名和服务器 IP 地址。

#### 方案 B：使用 rsync（支持断点续传，适合大文件）

```bash
# 在服务器端执行（从其他 Linux 机器拉取，或反过来推送）
# 从本地推送到服务器（在本地 Linux/Mac 执行）
rsync -avz --progress /path/to/hotspot-platform-v1.0.0.tar.gz \
    ubuntu@192.168.1.100:/tmp/
```

#### 方案 C：使用 SFTP 客户端（图形界面，例如 FileZilla / WinSCP）

1. 连接到服务器（协议 SFTP，端口 22）
2. 将 `hotspot-platform-v1.0.0.tar.gz` 上传到服务器的 `/tmp/` 目录

### 4.2 服务器端解压

在 Ubuntu 服务器终端执行：

```bash
# 进入传输目录
cd /tmp

# 验证文件完整性（可选，与开发机计算的 SHA256 对比）
sha256sum hotspot-platform-v1.0.0.tar.gz

# 解压到 /opt 目录
sudo tar -xzvf hotspot-platform-v1.0.0.tar.gz -C /opt/

# 查看解压后的目录
ls -la /opt/
# 应该能看到 "Cur-test - v3" 目录

# 重命名为规范的部署目录名（去掉空格和版本号，方便管理）
sudo mv "/opt/Cur-test - v3" /opt/hotspot-platform/current

# 确认目录结构
ls -la /opt/hotspot-platform/current/
```

### 4.3 修正文件权限

```bash
# 修正目录所有者
sudo chown -R hotspot:hotspot /opt/hotspot-platform/current

# 设置可执行权限
sudo chmod +x /opt/hotspot-platform/current/scripts/start_platform.py
sudo chmod +x /opt/hotspot-platform/current/we-mp-rss/main.py

# 创建软链接（方便版本切换和回滚）
# sudo ln -sfn /opt/hotspot-platform/v1.0.0 /opt/hotspot-platform/current
# （如果采用多版本管理，可以使用此模式）
```

---

## 5. 运行环境配置

### 5.1 安装 Python 依赖（使用 uv）

进入项目目录，使用 uv 同步安装依赖：

```bash
# 切换到项目目录
cd /opt/hotspot-platform/current

# 设置使用 Python 3.12
uv python pin 3.12

# 创建虚拟环境并安装依赖（根据 pyproject.toml）
# 这会自动读取 pyproject.toml 中的 [tool.uv.sources] 配置
# 将 trendradar 和 crawl4ai 以可编辑模式安装
uv sync

# 验证虚拟环境和依赖
uv run python --version
# 预期：Python 3.12.x

# 验证关键依赖是否可用
uv run python -c "import fastapi; import sqlalchemy; import yaml; print('Python 依赖检查通过')"
uv run python -c "import trendradar; print('TrendRadar 模块加载成功')"
uv run python -c "import crawl4ai; print('crawl4ai 模块加载成功')"
uv run python -c "from hot_content_bridge.config import BridgeConfig; print('桥接模块加载成功')"
```

> **注意**：首次执行 `uv sync` 会下载并编译依赖，耗时 5~15 分钟，取决于网络速度。

### 5.2 安装前端依赖并构建

```bash
# 进入前端目录
cd /opt/hotspot-platform/current/web/frontend

# 安装依赖（国内镜像已设置的话速度更快）
npm install

# 构建生产环境产物
npm run build

# 确认构建产物
ls -la dist/
# 预期：index.html + assets/ 目录
```

### 5.3 配置文件调整

#### 5.3.1 桥接模块配置（热榜采集调度）

```bash
cd /opt/hotspot-platform/current

# 备份原配置
cp hot_content_bridge/config.yaml hot_content_bridge/config.yaml.bak

# 编辑配置
vim hot_content_bridge/config.yaml
```

确保以下关键配置项正确（生产环境推荐值）：

```yaml
# hot_content_bridge/config.yaml
pipeline_daemon:
  enabled: true
  run_on_startup: true
  hotlist_interval_minutes: 90       # 90分钟周期执行
  initial_delay_seconds: 10
  full_trendradar_sync: true         # 启用完整 TrendRadar（含 AI 分析）
  crawl_after_hotlist: true          # 自动爬取正文
  crawl_limit_per_run: 0             # 0 = 不限制

trendradar:
  root: "trendRadar"
  config_yaml: "config/config.yaml"

article_crawl:
  max_urls_per_run: 0
  concurrency: 2                      # 服务器配置好的话可调大为 4
  per_domain_min_delay_s: 2.0
  per_domain_max_delay_s: 5.0
  request_timeout_ms: 60000
  max_retries: 3
```

#### 5.3.2 TrendRadar 主配置（AI 分析 & 推送）

```bash
cd /opt/hotspot-platform/current/trendRadar/config
cp config.yaml config.yaml.bak
vim config.yaml
```

关键配置项：

```yaml
# trendRadar/config/config.yaml
app:
  timezone: Asia/Shanghai             # 设置为中国时区

schedule:
  enabled: true
  preset: morning_evening             # 早晚各一次（配合 timeline.yaml）

platforms:
  enabled: true
  sources:
    - id: wallstreetcn-hot
      name: 华尔街见闻
      enabled: true
    - id: thepaper
      name: 澎湃新闻
      enabled: true
    - id: cls-hot
      name: 财联社热门
      enabled: true
    # ... 其他平台按需启用

ai:
  # ⚠️ 重要：智谱 AI API Key（生产环境建议通过环境变量注入）
  model: "openai/glm-4-flash"
  api_key: "在此处填入你的智谱AI_API_KEY"
  api_base: "https://open.bigmodel.cn/api/paas/v4"
  timeout: 120
  temperature: 1.0
  max_tokens: 5000
  num_retries: 2

ai_analysis:
  enabled: true                       # 启用 AI 深度分析
  language: Chinese
  max_news_for_analysis: 150
  include_rss: false
  include_standalone: true

notification:
  enabled: true
  channels:
    feishu:
      webhook_url: ""                 # 填入飞书机器人 Webhook（如需推送）
    wework:
      webhook_url: ""
      msg_type: markdown
    # ... 其他推送渠道按需配置
```

> **安全提示**：生产环境中，API Key 等敏感信息建议通过环境变量或 `.env` 文件管理，不要直接写入配置文件中。

#### 5.3.3 时区配置（重要！）

确保服务器时区为 `Asia/Shanghai`，否则调度时间会出错：

```bash
# 检查当前时区
timedatectl

# 如果不是上海时区，设置为上海时区
sudo timedatectl set-timezone Asia/Shanghai

# 验证
date
# 预期：显示中国标准时间（CST/UTC+8）
```

### 5.4 前端 API 地址配置（如后端地址不同）

如果后端 API 服务地址与前端页面不在同一台机器/端口，需要配置前端的 API 基础地址：

```bash
cd /opt/hotspot-platform/current/web/frontend

# 查看 vite.config.js 中的代理配置（开发模式使用）
cat vite.config.js
```

在生产环境部署时，推荐使用 Nginx 做反向代理，将 `/api` 路径转发到后端 `8000` 端口。

---

## 6. 项目启动流程

### 6.1 启动方式概述

项目支持两种启动方式：

| 方式 | 场景 | 命令 |
|------|------|------|
| **A. 一键启动（推荐）** | 同时启动：后端 API + 守护进程（90分钟周期）+ 微信公众号服务 | `uv run python scripts/start_platform.py` |
| **B. 仅启动后端 API** | 仅提供 Web API，后台调度由 FastAPI 内置启动 | `uv run python -m uvicorn app.main:app --host 0.0.0.0 --port 8000` |
| **C. 单轮执行（测试用）** | 手动执行一次完整采集+分析流程 | `uv run python scripts/start_platform.py --once --full` |

### 6.2 方式 A：使用一键启动脚本（推荐）

#### 6.2.1 首次启动测试

```bash
cd /opt/hotspot-platform/current

# 前台启动测试（观察输出，确认无错误后再配置为后台服务）
uv run python scripts/start_platform.py
```

**预期启动日志**：
```
[start] /usr/bin/python3.12 -m hot_content_bridge.cli daemon --full-sync  (cwd=/opt/...)
[start] /usr/bin/python3.12 main.py -job True  (cwd=/opt/.../we-mp-rss)
[start] Services running. Press Ctrl+C to stop all.
[start] 调度由 timeline.yaml 唯一控制:
[start]   daemon 每 5 分钟轮询 → TrendRadar 按 timeline 判断是否执行
[start]   不在时间段内 → 自动跳过（零开销）
```

按 `Ctrl+C` 停止服务，然后配置为 systemd 后台服务。

#### 6.2.2 配置 systemd 后台服务

创建 systemd service 文件：

```bash
sudo vim /etc/systemd/system/hotspot-platform.service
```

写入以下内容（**注意替换路径中的用户名/路径**）：

```ini
[Unit]
Description=Hotspot Discovery Platform
After=network.target

[Service]
Type=simple
User=hotspot
Group=hotspot
WorkingDirectory=/opt/hotspot-platform/current
Environment=PYTHONUTF8=1
Environment=TZ=Asia/Shanghai
# 可选：设置环境变量注入敏感信息
# Environment=AI_API_KEY=你的智谱AI_API_KEY
ExecStart=/home/ubuntu/.local/bin/uv run python scripts/start_platform.py
Restart=on-failure
RestartSec=10
# 资源限制（根据服务器配置调整）
LimitNOFILE=4096
StandardOutput=append:/var/log/hotspot/platform.stdout.log
StandardError=append:/var/log/hotspot/platform.stderr.log

[Install]
WantedBy=multi-user.target
```

> **提示**：`uv` 的实际路径可以通过 `which uv` 或 `command -v uv` 查看确认。如果使用 `hotspot` 用户运行，需要确保该用户可以访问 uv 二进制文件，或者将路径替换为完整路径。

**配置替代方案**：如果 `hotspot` 用户找不到 `uv`，可以将 ExecStart 改为使用完整路径的 Python 解释器，或者为 `hotspot` 用户单独安装 uv：

```bash
# 切换到 hotspot 用户的环境（如果有问题）
sudo su -s /bin/bash hotspot -c 'cd /opt/hotspot-platform/current && uv run python --version'
```

#### 6.2.3 启用并启动服务

```bash
# 重新加载 systemd 配置
sudo systemctl daemon-reload

# 启用开机自启动
sudo systemctl enable hotspot-platform

# 启动服务
sudo systemctl start hotspot-platform

# 查看服务状态
sudo systemctl status hotspot-platform
```

**预期输出（服务正常运行时）**：
```
● hotspot-platform.service - Hotspot Discovery Platform
     Loaded: loaded (/etc/systemd/system/hotspot-platform.service; enabled; vendor preset: enabled)
     Active: active (running) since ...
   Main PID: 1234 (python)
      Tasks: ...
     Memory: ...
        CPU: ...
     CGroup: ...
```

#### 6.2.4 启动前端 Web 服务

有两种方案提供前端访问：

##### 方案 1：使用 Python 内置的静态文件服务（简单但性能一般）

```bash
# 可以直接让 FastAPI 挂载前端构建产物
# 修改 app/main.py（或在部署时配置）
# 简单方式：使用 Python http.server 作为独立静态文件服务

# 创建 systemd 服务
sudo vim /etc/systemd/system/hotspot-frontend.service
```

```ini
[Unit]
Description=Hotspot Platform Frontend
After=network.target

[Service]
Type=simple
User=hotspot
Group=hotspot
WorkingDirectory=/opt/hotspot-platform/current/web/frontend/dist
ExecStart=/usr/bin/python3.12 -m http.server 5173 --bind 0.0.0.0
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable hotspot-frontend
sudo systemctl start hotspot-frontend
sudo systemctl status hotspot-frontend
```

##### 方案 2：使用 Nginx 反向代理（推荐，生产环境）

安装并配置 Nginx：

```bash
# 安装 Nginx
sudo apt install -y nginx

# 创建站点配置
sudo vim /etc/nginx/sites-available/hotspot-platform
```

写入以下配置：

```nginx
server {
    listen 80;
    server_name 192.168.1.100;  # 替换为服务器 IP 或域名

    # 前端静态文件
    location / {
        root /opt/hotspot-platform/current/web/frontend/dist;
        index index.html;
        try_files $uri $uri/ /index.html;  # SPA 路由支持
    }

    # 后端 API 代理
    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # 超时配置
        proxy_connect_timeout 60s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }

    # we-mp-rss 服务代理（如使用）
    location /rss/ {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

启用站点并测试：

```bash
# 禁用默认站点（可选）
sudo unlink /etc/nginx/sites-enabled/default

# 启用我们的站点
sudo ln -s /etc/nginx/sites-available/hotspot-platform /etc/nginx/sites-enabled/

# 测试配置语法
sudo nginx -t
# 预期：nginx: configuration file /etc/nginx/nginx.conf test is successful

# 重新加载 Nginx
sudo systemctl reload nginx

# 确认状态
sudo systemctl status nginx
```

### 6.3 服务启停命令汇总

```bash
# === 查看状态 ===
sudo systemctl status hotspot-platform
sudo systemctl status hotspot-frontend   # （如使用方案1）
sudo systemctl status nginx               # （如使用方案2）

# === 启动 ===
sudo systemctl start hotspot-platform
sudo systemctl start nginx

# === 停止 ===
sudo systemctl stop hotspot-platform
sudo systemctl stop nginx

# === 重启 ===
sudo systemctl restart hotspot-platform
sudo systemctl restart nginx

# === 禁用/启用开机自启 ===
sudo systemctl disable hotspot-platform
sudo systemctl enable hotspot-platform

# === 查看实时日志 ===
sudo journalctl -u hotspot-platform -f
sudo journalctl -u nginx -f
```

---

## 7. 验证与测试步骤

### 7.1 基本连通性测试

#### 7.1.1 检查端口监听

```bash
# 查看所有监听端口
sudo netstat -tlnp | grep -E "8000|5173|8080|80"

# 或使用 ss 命令（更现代）
ss -tlnp | grep -E "8000|5173|8080|:80"
```

**预期输出**（至少应有 8000 端口监听）：
```
LISTEN  0  511  0.0.0.0:8000  0.0.0.0:*  users:(("python",pid=...,fd=...))
LISTEN  0  511  0.0.0.0:80    0.0.0.0:*  users:(("nginx",pid=...,fd=...))
```

#### 7.1.2 API 健康检查

```bash
# 直接访问后端 API
curl -s http://127.0.0.1:8000/ | python3 -m json.tool
# 预期输出：包含 name, version, docs 等字段的 JSON

# 检查状态端点
curl -s http://127.0.0.1:8000/api/status | python3 -m json.tool
```

**预期输出**：
```json
{
    "status": "ok",
    "data_dir": "...",
    "pipeline_daemon": {
        "enabled": true,
        "run_on_startup": true,
        "hotlist_interval_minutes": 90,
        "running": true
    }
}
```

#### 7.1.3 通过 Nginx 测试（如使用 Nginx）

```bash
# 测试 API 转发
curl -s http://服务器IP/api/status | python3 -m json.tool

# 测试前端页面（返回 HTML）
curl -s http://服务器IP/ | head -30
```

### 7.2 浏览器访问验证

在浏览器中依次访问以下地址：

| 地址 | 预期结果 |
|------|---------|
| `http://服务器IP/` | 显示热点发现平台登录界面 |
| `http://服务器IP/api/status` | 返回 JSON 状态信息 |
| `http://服务器IP/docs` | FastAPI 自动生成的 Swagger UI 文档 |
| `http://服务器IP/api/hotspots` | 返回热榜数据（JSON 格式） |

### 7.3 默认账号登录

系统初始化时会自动创建测试账号：

| 账号 | 密码 | 角色 | 用途 |
|------|------|------|------|
| `admin` | `Admin@2026!` | 管理员 | 完整功能访问 |
| `testuser` | `Test@2026!` | 普通用户 | 测试基本功能 |

> **⚠️ 安全警告**：
> 1. 首次登录后，请立即修改默认密码！
> 2. 生产环境建议删除 `testuser` 账号。
> 3. 通过 `app/api/auth.py` 可以查看和修改默认账号初始化逻辑。

### 7.4 功能测试清单

#### 7.4.1 热榜采集功能

```bash
# 手动触发一次采集（通过 API）
curl -X POST http://127.0.0.1:8000/api/crawl/trigger | python3 -m json.tool

# 等待 1-2 分钟后，查看热榜数据
curl -s http://127.0.0.1:8000/api/hotspots | python3 -m json.tool | head -50
```

在浏览器中：
1. 登录后进入"热榜"页面
2. 确认显示有华尔街见闻、澎湃新闻、财联社等平台数据
3. 检查数据更新时间是否合理

#### 7.4.2 AI 分析功能（需配置 API Key）

在浏览器中：
1. 进入"AI 分析"页面
2. 点击"生成分析报告"
3. 等待 AI 生成分析内容（耗时 30~120 秒）
4. 确认生成的报告内容合理

或通过 API 测试：
```bash
# 查看可用的分析模板
curl -s http://127.0.0.1:8000/api/ai-analysis/templates | python3 -m json.tool
```

#### 7.4.3 90分钟定时调度验证

```bash
# 查看 systemd 服务运行时间
sudo systemctl status hotspot-platform | grep "since"

# 查看日志中是否有周期性调度记录
sudo journalctl -u hotspot-platform --since "1 hour ago" | grep -i "pipeline\|crawl\|trendradar"

# 或查看守护进程日志
tail -f /var/log/hotspot/platform.stdout.log
```

确认：
- daemon 每 5 分钟轮询一次（由 start_platform.py 启动）
- 在 timeline.yaml 定义的时间段内执行完整采集+分析
- 不在时间段内自动跳过（零开销）

#### 7.4.4 数据库文件检查

```bash
# 确认 SQLite 数据库文件位置和大小
ls -lh /var/lib/hotspot/data/
# 或者查看桥接配置中的 data_dir 对应的目录
# 数据目录默认在项目根目录下的 data/ 目录

# 查看数据库表（需安装 sqlite3）
sudo apt install -y sqlite3
# sqlite3 数据库文件路径
# .tables
# .quit
```

### 7.5 日志查看方法

#### 7.5.1 systemd 服务日志

```bash
# 实时跟踪平台服务日志
sudo journalctl -u hotspot-platform -f

# 查看最近 100 行
sudo journalctl -u hotspot-platform -n 100 --no-pager

# 查看特定时间范围
sudo journalctl -u hotspot-platform --since "2025-01-01 10:00" --until "2025-01-01 12:00"

# 仅查看错误
sudo journalctl -u hotspot-platform -p err -n 50
```

#### 7.5.2 标准输出/错误日志

```bash
# 查看标准输出日志
tail -f /var/log/hotspot/platform.stdout.log

# 查看错误日志
tail -f /var/log/hotspot/platform.stderr.log

# 统计错误数量
grep -c "ERROR\|Error\|error" /var/log/hotspot/platform.stderr.log
```

#### 7.5.3 Nginx 日志（如使用）

```bash
# 访问日志
tail -f /var/log/nginx/access.log

# 错误日志
tail -f /var/log/nginx/error.log
```

---

## 8. 维护与监控建议

### 8.1 服务自启动确认

每次系统重启后，确认服务自动启动：

```bash
# 查看已启用开机自启的服务列表
systemctl list-unit-files --type=service | grep enabled | grep hotspot

# 或者直接查看服务状态（重启后检查）
sudo systemctl is-enabled hotspot-platform
# 预期输出：enabled
```

### 8.2 资源监控

#### 8.2.1 系统资源监控

```bash
# 安装 htop（比 top 更友好）
sudo apt install -y htop

# 实时监控进程和资源使用
htop

# 按进程名筛选（在 htop 中按 F4 搜索 "python"）

# 检查磁盘空间
df -h / /opt /var

# 检查内存使用
free -h

# 检查 CPU 负载
uptime
# 关注 load average（1分钟/5分钟/15分钟平均值，应小于 CPU 核心数）
```

#### 8.2.2 日志轮转配置

为避免日志文件无限增长，配置 logrotate：

```bash
sudo vim /etc/logrotate.d/hotspot-platform
```

写入：

```
/var/log/hotspot/*.log {
    daily
    rotate 30
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
    maxsize 100M
}
```

测试配置：

```bash
sudo logrotate -d /etc/logrotate.d/hotspot-platform
```

#### 8.2.3 数据库备份策略

```bash
# 创建备份脚本
sudo vim /opt/hotspot-platform/scripts/backup.sh
```

```bash
#!/bin/bash
# 热点发现平台数据库备份脚本

BACKUP_DIR="/var/backups/hotspot"
DATA_DIR="/opt/hotspot-platform/current/data"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
RETENTION_DAYS=7

# 创建备份目录
mkdir -p "$BACKUP_DIR"

# 查找数据库文件并备份
find "$DATA_DIR" -name "*.db" -type f | while read -r dbfile; do
    dbname=$(basename "$dbfile")
    backup_file="${BACKUP_DIR}/${dbname}.${TIMESTAMP}.bak"
    
    # 使用 sqlite3 .backup 命令安全备份（避免热备份损坏）
    sqlite3 "$dbfile" ".backup '${backup_file}'"
    
    # 压缩备份文件
    gzip "$backup_file"
    
    echo "备份完成: ${backup_file}.gz"
done

# 删除过期备份
find "$BACKUP_DIR" -name "*.db.*.bak.gz" -type f -mtime +$RETENTION_DAYS -delete

echo "旧备份清理完成（保留最近 ${RETENTION_DAYS} 天）"
```

设置脚本权限并添加到 crontab：

```bash
sudo chmod +x /opt/hotspot-platform/scripts/backup.sh

# 编辑 crontab
sudo crontab -e
```

添加以下行（每天凌晨 2 点自动备份）：

```
0 2 * * * /opt/hotspot-platform/scripts/backup.sh >> /var/log/hotspot/backup.log 2>&1
```

### 8.3 磁盘空间预警

创建简单的磁盘空间检查脚本：

```bash
sudo vim /opt/hotspot-platform/scripts/check_disk.sh
```

```bash
#!/bin/bash
# 磁盘空间检查脚本
THRESHOLD=80

USAGE=$(df /opt | awk 'NR==2 {print $5}' | sed 's/%//')

if [ "$USAGE" -gt "$THRESHOLD" ]; then
    echo "警告: /opt 目录使用率已达 ${USAGE}%，超过阈值 ${THRESHOLD}%"
    echo "请及时清理磁盘空间"
    # 生产环境可在这里添加邮件/飞书/钉钉通知
fi
```

设置权限并加入 crontab（每 6 小时检查一次）：

```bash
sudo chmod +x /opt/hotspot-platform/scripts/check_disk.sh
sudo crontab -e
# 添加：
# 0 */6 * * * /opt/hotspot-platform/scripts/check_disk.sh
```

### 8.4 配置更新与热加载

项目的配置文件修改后：

1. `hot_content_bridge/config.yaml` 和 `trendRadar/config/config.yaml`：
   - 守护进程模式下会自动检测并重载
   - 如确认配置未生效，可重启服务：`sudo systemctl restart hotspot-platform`

2. 前端代码变更：
   - 需要重新构建：`cd /opt/hotspot-platform/current/web/frontend && npm run build`
   - Nginx 模式下无需重启，直接生效

### 8.5 升级与回滚

#### 版本升级步骤

```bash
# 1. 停止当前服务
sudo systemctl stop hotspot-platform

# 2. 备份当前版本
sudo mv /opt/hotspot-platform/current /opt/hotspot-platform/backup-$(date +%Y%m%d)

# 3. 上传新版本到 /tmp/，解压到 /opt/hotspot-platform/current
#    （按照第 4 章步骤操作）

# 4. 更新依赖（如有变更）
cd /opt/hotspot-platform/current
sudo -u hotspot uv sync

# 5. 重新构建前端
sudo -u hotspot bash -c "cd /opt/hotspot-platform/current/web/frontend && npm install && npm run build"

# 6. 修正权限
sudo chown -R hotspot:hotspot /opt/hotspot-platform/current

# 7. 启动服务
sudo systemctl start hotspot-platform

# 8. 验证功能
#    （按照第 7 章步骤操作）
```

#### 快速回滚

如果新版本出现问题，快速回退到上一版本：

```bash
sudo systemctl stop hotspot-platform
sudo mv /opt/hotspot-platform/current /opt/hotspot-platform/failed-$(date +%Y%m%d)
sudo mv /opt/hotspot-platform/backup-YYYYMMDD /opt/hotspot-platform/current
sudo chown -R hotspot:hotspot /opt/hotspot-platform/current
sudo systemctl start hotspot-platform
```

---

## 9. 常见问题排查 (FAQ)

### Q1: `uv` 命令找不到

**错误信息**：`uv: command not found`

**解决**：
```bash
# 检查是否安装
ls -la ~/.local/bin/uv

# 如果没有，重新安装
curl -LsSf https://astral.sh/uv/install.sh | sh

# 确保 PATH 包含 ~/.local/bin
echo $PATH
export PATH="$HOME/.local/bin:$PATH"
```

### Q2: Python 依赖安装失败（网络问题）

**错误信息**：`ERROR: HTTP error` / `Connection refused`

**解决**：
```bash
# 设置国内镜像
export UV_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"
echo 'export UV_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"' >> ~/.bashrc

# 重新安装依赖
cd /opt/hotspot-platform/current
uv sync
```

### Q3: 前端 npm install 卡住或失败

**解决**：
```bash
# 设置 npm 镜像
npm config set registry https://registry.npmmirror.com

# 清理缓存后重试
cd /opt/hotspot-platform/current/web/frontend
rm -rf node_modules package-lock.json
npm install
```

### Q4: 端口被占用

**错误信息**：`Address already in use` / `Error binding to 0.0.0.0:8000`

**解决**：
```bash
# 查看占用端口的进程
sudo lsof -i :8000
# 或
sudo netstat -tlnp | grep 8000

# 杀掉占用进程（谨慎，确认不是重要进程）
# sudo kill -9 <PID>

# 或修改服务配置使用其他端口
```

### Q5: AI 分析功能不工作

**检查项**：
1. 确认 `trendRadar/config/config.yaml` 中 `api_key` 已正确填写
2. 确认 `ai_analysis.enabled: true`
3. 测试 API Key 是否有效：
   ```bash
   curl -X POST "https://open.bigmodel.cn/api/paas/v4/chat/completions" \
     -H "Authorization: Bearer 你的API_KEY" \
     -H "Content-Type: application/json" \
     -d '{"model":"glm-4-flash","messages":[{"role":"user","content":"ping"}]}'
   ```
4. 检查网络是否能访问 `open.bigmodel.cn`

### Q6: SQLite 数据库文件权限问题

**错误信息**：`sqlite3.OperationalError: unable to open database file`

**解决**：
```bash
# 查找数据库文件位置
cd /opt/hotspot-platform/current
find . -name "*.db" -type f

# 确认运行用户有读写权限
sudo chown -R hotspot:hotspot /opt/hotspot-platform/current
sudo chmod -R u+rw /opt/hotspot-platform/current/data
```

### Q7: 热榜数据为空或不更新

**排查步骤**：
1. 查看服务日志是否有错误
2. 确认能访问热榜源网站（如华尔街见闻）
3. 检查 `hot_content_bridge/config.yaml` 中 `full_trendradar_sync: true`
4. 手动触发一次采集测试：
   ```bash
   curl -X POST http://127.0.0.1:8000/api/crawl/trigger
   ```
5. 查看 `timeline.yaml` 中的时间段配置，当前时间是否在执行窗口内

### Q8: systemd 服务启动失败

**调试方法**：
```bash
# 查看服务状态和错误信息
sudo systemctl status hotspot-platform --no-pager

# 查看详细日志
sudo journalctl -u hotspot-platform -n 50 --no-pager

# 手动在前台运行（确认服务本身能启动）
cd /opt/hotspot-platform/current
sudo -u hotspot uv run python scripts/start_platform.py
```

**常见原因**：
- 运行用户 `hotspot` 不存在 → 创建用户
- uv 路径不正确 → 用 `command -v uv` 确认路径
- 工作目录路径错误 → 确认 WorkingDirectory 存在
- 权限不足 → 修正目录所有权

### Q9: 修改配置后不生效

**解决**：
1. 确认修改了正确的配置文件（不是 .bak 备份文件）
2. 重启服务以确保配置重载：
   ```bash
   sudo systemctl restart hotspot-platform
   ```
3. 验证配置值：
   ```bash
   grep -E "hotlist_interval_minutes|full_trendradar_sync" /opt/hotspot-platform/current/hot_content_bridge/config.yaml
   ```

---

## 附录：完整命令速查表

### 一键部署（从0到运行）

在 Ubuntu 服务器上依次执行（假设文件已上传到 `/tmp/`）：

```bash
# === 1. 系统准备 ===
sudo apt update && sudo apt install -y curl wget vim build-essential software-properties-common git

# === 2. 安装 Python 3.12 ===
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt update
sudo apt install -y python3.12 python3.12-venv python3.12-dev python3-pip

# === 3. 安装 uv ===
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env"

# === 4. 安装 Node.js ===
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs

# === 5. 创建用户和目录 ===
sudo useradd -r -s /usr/sbin/nologin hotspot
sudo mkdir -p /opt/hotspot-platform /var/log/hotspot /var/lib/hotspot/data
sudo chown -R hotspot:hotspot /opt/hotspot-platform /var/log/hotspot /var/lib/hotspot

# === 6. 解压项目 ===
cd /tmp
sudo tar -xzvf hotspot-platform-v1.0.0.tar.gz -C /opt/
sudo mv "/opt/Cur-test - v3" /opt/hotspot-platform/current
sudo chown -R hotspot:hotspot /opt/hotspot-platform/current

# === 7. 安装 Python 依赖 ===
cd /opt/hotspot-platform/current
uv python pin 3.12
uv sync

# === 8. 构建前端 ===
cd /opt/hotspot-platform/current/web/frontend
npm install && npm run build

# === 9. （可选）安装配置 Nginx ===
sudo apt install -y nginx
# ... 按照 6.2.4 节配置 Nginx ...

# === 10. 配置 systemd 服务 ===
# 创建 /etc/systemd/system/hotspot-platform.service（参考 6.2.2 节）
# 创建 /etc/systemd/system/hotspot-frontend.service（或使用 Nginx）

# === 11. 启动服务 ===
sudo systemctl daemon-reload
sudo systemctl enable hotspot-platform
sudo systemctl start hotspot-platform
# 如果使用独立前端服务
sudo systemctl enable hotspot-frontend
sudo systemctl start hotspot-frontend

# === 12. 验证 ===
sleep 5
curl -s http://127.0.0.1:8000/api/status | python3 -m json.tool
sudo systemctl status hotspot-platform
```

---

**文档结束**

> 如遇本手册未覆盖的问题，请检查：
> 1. 各服务日志文件（`/var/log/hotspot/`、`journalctl`）
> 2. 项目 `README.md`
> 3. 各子项目文档（`trendRadar/`、`crawl4ai/`、`we-mp-rss/`）
