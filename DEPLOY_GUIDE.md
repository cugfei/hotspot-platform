# TrendRadar 项目完整部署指南

## 目标服务器信息
- **服务器地址**: 192.168.12.71
- **用户名**: ceshi
- **密码**: Admin@123
- **root密码**: 123456
- **目标目录**: /home/ceshi/trendradar_project

## 服务端口
- **后端服务**: 8080 (scripts/start_platform.py)
- **前端服务**: 5173 (npm run dev)
- **API服务**: 8000 (uvicorn)

## 部署方式

### 方式一：分步执行（推荐，更可控）

#### 步骤1: 打包项目
在 Windows 上执行：
```powershell
.\1_packaging.ps1
```
这会创建一个完整的 tar.gz 压缩包（包含所有依赖）。

#### 步骤2: 上传到服务器
在 Windows 上执行：
```powershell
.\2_upload.ps1 -PackagePath "C:\Users\YourName\AppData\Local\Temp\trendradar_full_YYYYMMDD_HHMMSS.tar.gz"
```
根据提示选择上传方式（SCP / WinSCP / pscp）。

#### 步骤3: 远程部署
SSH 连接到服务器后执行：
```bash
ssh ceshi@192.168.12.71
# 输入密码: Admin@123

# 上传 deploy_remote.sh 到服务器（如果还没上传）
# 然后执行：
bash deploy_remote.sh
```

---

### 方式二：一键部署（自动模式）

使用主控制脚本：
```powershell
.\deploy_master.ps1
```
这个脚本会自动执行所有步骤（需要安装 sshpass 或手动输入密码）。

---

## 详细操作步骤

### 1. 打包项目 (Windows)

```powershell
cd "D:\chao-TrendRadar\Cur-test - v3"
.\1_packaging.ps1
```

**输出示例**:
```
============================================
  步骤1: 项目打包
============================================

[2026-06-16 09:30:00] [INFO] 开始打包项目
[2026-06-16 09:30:00] [INFO] 项目大小: 2300.45 MB
[2026-06-16 09:30:05] [INFO] 开始打包 (使用 tar)...
[2026-06-16 09:35:00] [SUCCESS] 打包成功! 压缩包大小: 1380.27 MB
[2026-06-16 09:35:00] [INFO] 压缩包位置: C:\Users\...\AppData\Local\Temp\trendradar_full_20260616_093000.tar.gz
```

### 2. 上传到服务器

**方法A: 使用 SCP (命令行)**
```powershell
.\2_upload.ps1 -PackagePath "C:\Users\...\AppData\Local\Temp\trendradar_full_20260616_093000.tar.gz"
# 选择选项 1
# 手动输入密码: Admin@123
```

**方法B: 使用 WinSCP (图形界面)**
1. 打开 WinSCP
2. 新建连接:
   - 协议: SFTP
   - 主机名: 192.168.12.71
   - 用户名: ceshi
   - 密码: Admin@123
3. 上传文件: `trendradar_full_*.tar.gz`
4. 目标目录: `/home/ceshi/`

**方法C: 使用 PSCP (PuTTY)**
```powershell
pscp.exe -pw Admin@123 "C:\path\to\package.tar.gz" ceshi@192.168.12.71:/home/ceshi/
```

### 3. 远程部署 (Ubuntu)

#### 3.1 连接到服务器
```bash
ssh ceshi@192.168.12.71
# 密码: Admin@123
```

#### 3.2 上传部署脚本（如果需要）
```bash
# 在 Windows 上
scp deploy_remote.sh ceshi@192.168.12.71:~/

# 或者在 Ubuntu 上直接创建
nano deploy_remote.sh
# 粘贴脚本内容，保存
chmod +x deploy_remote.sh
```

#### 3.3 执行部署脚本
```bash
bash deploy_remote.sh
```

**输出示例**:
```
============================================
  远程部署脚本 - TrendRadar Project
============================================

[INFO] 开始远程部署
[INFO] 目标目录: /home/ceshi/trendradar_project
[INFO] 步骤 1/6: 查找上传的压缩包...
[SUCCESS] 找到压缩包: trendradar_full_20260616_093000.tar.gz
[INFO] 步骤 2/6: 创建目标目录...
[SUCCESS] 目录创建成功: /home/ceshi/trendradar_project
[INFO] 步骤 3/6: 解压项目文件...
[SUCCESS] 解压成功!
[INFO] 步骤 4/6: 创建必要目录...
[SUCCESS] 目录创建完成
[INFO] 步骤 5/6: 检查运行环境...
[SUCCESS] Python3 已安装: Python 3.10.12
[SUCCESS] uv 已安装: uv 0.1.0
[SUCCESS] Node.js 已安装: v18.19.0
[SUCCESS] npm 已安装: 9.6.7
[INFO] 步骤 6/6: 启动服务...
[SUCCESS] 后端服务已启动 (PID: 12345)
[SUCCESS] 前端服务已启动 (PID: 12346)
[SUCCESS] API 服务已启动 (PID: 12347)

============================================
  部署完成!
============================================

服务信息:
  ✓ 后端服务  - 端口: 8080 - PID: 12345
  ✓ 前端服务  - 端口: 5173 - PID: 12346
  ✓ API 服务  - 端口: 8000 - PID: 12347

访问地址:
  - 后端: http://192.168.12.71:8080
  - 前端: http://192.168.12.71:5173
  - API: http://192.168.12.71:8000
  - API 文档: http://192.168.12.71:8000/docs
```

---

## 服务管理

### 查看服务状态
```bash
# SSH 连接到服务器
ssh ceshi@192.168.12.71

# 查看运行中的进程
ps aux | grep -E "(start_platform|npm run dev|uvicorn)"

# 查看端口占用
netstat -tulpn | grep -E "(8080|5173|8000)"
```

### 查看日志
```bash
# 后端日志
tail -f /home/ceshi/trendradar_project/logs/backend.log

# 前端日志
tail -f /home/ceshi/trendradar_project/logs/frontend.log

# API 日志
tail -f /home/ceshi/trendradar_project/logs/api.log
```

### 停止服务
```bash
# 方法1: 使用 PID
kill $(cat /home/ceshi/trendradar_project/.pids/backend.pid)
kill $(cat /home/ceshi/trendradar_project/.pids/frontend.pid)
kill $(cat /home/ceshi/trendradar_project/.pids/api.pid)

# 方法2: 使用 pkill
pkill -f "start_platform.py"
pkill -f "npm run dev"
pkill -f "uvicorn app.main:app"
```

### 重启服务
```bash
# 停止服务
pkill -f "start_platform.py"
pkill -f "npm run dev"
pkill -f "uvicorn app.main:app"
sleep 2

# 重新启动
cd /home/ceshi/trendradar_project
bash deploy_remote.sh
```

---

## 常见问题

### Q1: 打包时提示 "tar: 无法找到文件"
**解决方法**: 确保路径中没有中文或特殊字符，或者使用英文路径。

### Q2: 上传速度很慢
**解决方法**: 
- 使用有线网络
- 在局域网内传输
- 压缩包大小约 1.4GB，预计需要 10-30 分钟

### Q3: 解压时提示 "磁盘空间不足"
**解决方法**:
```bash
# 检查磁盘空间
df -h

# 清理空间
sudo apt clean
sudo rm -rf ~/.cache/*
```

### Q4: 服务启动失败
**解决方法**:
1. 查看日志: `tail -f logs/*.log`
2. 检查端口占用: `netstat -tulpn | grep 8080`
3. 检查 Python/Node 环境: `which python3`, `which node`
4. 安装缺少的依赖: `uv sync`, `cd web && npm install`

### Q5: 无法访问前端页面
**解决方法**:
1. 检查前端服务是否启动: `ps aux | grep "npm run dev"`
2. 检查防火墙: `sudo ufw status`
3. 开放端口: `sudo ufw allow 5173`

---

## 文件清单

### Windows 脚本
- `1_packaging.ps1` - 打包脚本
- `2_upload.ps1` - 上传脚本
- `deploy_master.ps1` - 主控制脚本（一键部署）
- `deploy_to_ubuntu.ps1` - 完整部署脚本（旧版）

### Ubuntu 脚本
- `deploy_remote.sh` - 远程部署脚本

### 文档
- `DEPLOY_GUIDE.md` - 本文件
- `deploy_log_*.txt` - 部署日志

---

## 注意事项

1. **保留完整依赖**: 打包时包含 `node_modules`、`.venv` 等目录，确保服务器上无需重新安装
2. **大文件传输**: 压缩包约 1.4GB，请确保网络稳定
3. **服务器环境**: Ubuntu 服务器需要预装 Python3、Node.js、npm、uv
4. **权限问题**: 确保 `ceshi` 用户有权限访问目标目录
5. **防火墙**: 确保服务器防火墙开放 8080、5173、8000 端口
6. **日志记录**: 所有部署操作都会记录到日志文件中

---

## 快速参考

### 服务端口
| 服务 | 端口 | 启动命令 |
|------|------|----------|
| 后端 | 8080 | `uv run python scripts/start_platform.py` |
| 前端 | 5173 | `cd web && npm run dev` |
| API | 8000 | `uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload` |

### 访问地址
- 后端: http://192.168.12.71:8080
- 前端: http://192.168.12.71:5173
- API: http://192.168.12.71:8000
- API 文档: http://192.168.12.71:8000/docs

### 日志位置
- 部署日志: `deploy_log_*.txt`
- 后端日志: `/home/ceshi/trendradar_project/logs/backend.log`
- 前端日志: `/home/ceshi/trendradar_project/logs/frontend.log`
- API 日志: `/home/ceshi/trendradar_project/logs/api.log`

---

**最后更新**: 2026-06-16
**维护者**: Senior Developer
