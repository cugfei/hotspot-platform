# ============================================
# 完整项目部署脚本 - Ubuntu虚拟机部署
# 目标服务器: 192.168.12.71
# 认证: SSH 密钥，或通过环境变量 DEPLOY_SSH_PASSWORD 提供密码
# ============================================

[CmdletBinding()]
param(
    [switch]$ManualMode,
    [switch]$SkipPackage
)

# 配置参数
$SourceDir = "D:\chao-TrendRadar\Cur-test - v3"
$PackageName = "trendradar_full_$(Get-Date -Format 'yyyyMMdd_HHmmss').tar.gz"
$PackagePath = Join-Path $env:TEMP $PackageName
$ServerIP = "192.168.12.71"
$ServerUser = "ceshi"
$ServerPassword = $env:DEPLOY_SSH_PASSWORD
$TargetDir = "/home/ceshi/trendradar_project"
$LogFile = Join-Path $PSScriptRoot "deploy_log_$(Get-Date -Format 'yyyyMMdd_HHmmss').txt"

# 服务端口
$BackendPort = 8080
$FrontendPort = 5173
$ApiPort = 8000

# 全局变量
$ScriptSuccess = $true

# ============================================
# 函数定义
# ============================================

function Write-Log {
    param(
        [string]$Message,
        [ValidateSet("INFO", "WARN", "ERROR", "SUCCESS", "STEP")]
        [string]$Level = "INFO"
    )
    
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $colorMap = @{
        "INFO"    = "White"
        "WARN"    = "Yellow"
        "ERROR"   = "Red"
        "SUCCESS" = "Green"
        "STEP"    = "Cyan"
    }
    
    $logMessage = "[$timestamp] [$Level] $Message"
    Write-Host $logMessage -ForegroundColor $colorMap[$Level]
    
    try {
        $logMessage | Out-File -FilePath $LogFile -Encoding UTF8 -Append -ErrorAction SilentlyContinue
    } catch {}
}

function Test-Prerequisites {
    Write-Log "检查必要条件..." "STEP"
    
    $allPassed = $true
    
    # 检查源目录
    if (-not (Test-Path $SourceDir)) {
        Write-Log "源目录不存在: $SourceDir" "ERROR"
        $allPassed = $false
    } else {
        Write-Log "✓ 源目录存在: $SourceDir" "SUCCESS"
    }
    
    # 检查 tar 命令
    try {
        $null = tar --version 2>&1
        Write-Log "✓ tar 命令可用" "SUCCESS"
    } catch {
        Write-Log "✗ tar 命令不可用，请安装 Git for Windows 或 7-Zip" "ERROR"
        $allPassed = $false
    }
    
    # 检查网络连接
    Write-Log "测试服务器连接..." "INFO"
    $pingResult = Test-Connection -ComputerName $ServerIP -Count 2 -Quiet -ErrorAction SilentlyContinue
    if ($pingResult) {
        Write-Log "✓ 服务器可访问: $ServerIP" "SUCCESS"
    } else {
        Write-Log "✗ 无法访问服务器: $ServerIP" "ERROR"
        $allPassed = $false
    }
    
    return $allPassed
}

function Compress-Project {
    Write-Log "开始打包项目..." "STEP"
    Write-Log "源目录: $SourceDir" "INFO"
    Write-Log "打包文件: $PackagePath" "INFO"
    
    # 计算项目大小
    $projectSize = (Get-ChildItem $SourceDir -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB
    Write-Log "项目大小: $([math]::Round($projectSize, 2)) MB" "INFO"
    Write-Log "预计压缩后大小: ~$([math]::Round($projectSize * 0.6, 2)) MB" "INFO"
    Write-Host ""
    
    # 创建排除列表文件
    $excludeFile = Join-Path $env:TEMP "tar_exclude.txt"
    $excludeList = @(
        ".git",
        "*.log",
        "__pycache__",
        "*.pyc",
        ".pytest_cache",
        ".deploy/*",
        "deploy_log_*",
        ".workbuddy/memory/*"
    )
    $excludeList | Out-File -FilePath $excludeFile -Encoding UTF8
    
    # 执行打包
    Write-Log "正在打包，请稍候..." "INFO"
    Write-Host "进度: " -NoNewline
    
    $tarArgs = @(
        "-czvf",
        "`"$PackagePath`"",
        "--exclude-from=`"$excludeFile`"",
        "-C",
        "`"$SourceDir`"",
        "."
    )
    
    $process = Start-Process -FilePath "tar" -ArgumentList $tarArgs -Wait -PassThru -NoNewWindow -RedirectStandardOutput "$env:TEMP\tar_output.log" -RedirectStandardError "$env:TEMP\tar_error.log"
    
    if ($process.ExitCode -eq 0 -and (Test-Path $PackagePath)) {
        $packageSize = (Get-Item $PackagePath).Length / 1MB
        Write-Log "✓ 打包成功! 压缩包大小: $([math]::Round($packageSize, 2)) MB" "SUCCESS"
        return $true
    } else {
        $errorContent = Get-Content "$env:TEMP\tar_error.log" -Raw -ErrorAction SilentlyContinue
        Write-Log "✗ 打包失败: $errorContent" "ERROR"
        return $false
    }
}

function Upload-Package {
    Write-Log "开始上传项目..." "STEP"
    Write-Log "目标: ${ServerUser}@${ServerIP}:${TargetDir}/../" "INFO"
    
    # 检查压缩包
    if (-not (Test-Path $PackagePath)) {
        Write-Log "压缩包不存在: $PackagePath" "ERROR"
        return $false
    }
    
    $packageSize = (Get-Item $PackagePath).Length / 1MB
    Write-Log "压缩包大小: $([math]::Round($packageSize, 2)) MB" "INFO"
    Write-Host ""
    
    if ($ManualMode) {
        # 手动模式 - 显示命令让用户执行
        Write-Log "手动模式: 请执行以下命令上传文件" "WARN"
        Write-Host ""
        Write-Host "方法1 - 使用 SCP:" -ForegroundColor Yellow
        Write-Host "  scp `"$PackagePath`" ${ServerUser}@${ServerIP}:~/ " -ForegroundColor Cyan
        Write-Host ""
        Write-Host "方法2 - 使用 WinSCP (如果已安装):" -ForegroundColor Yellow
        Write-Host "  1. 打开 WinSCP" -ForegroundColor Cyan
        Write-Host "  2. 连接到 ${ServerIP} (用户: ${ServerUser}，使用 SSH 密钥或 DEPLOY_SSH_PASSWORD)" -ForegroundColor Cyan
        Write-Host "  3. 上传文件: $PackagePath" -ForegroundColor Cyan
        Write-Host "  4. 目标目录: /home/$ServerUser/" -ForegroundColor Cyan
        Write-Host ""
        
        Read-Host "完成上传后按 Enter 继续"
        return $true
    } else {
        # 自动模式 - 尝试使用 scp
        Write-Log "自动模式: 尝试使用 SCP 上传..." "INFO"
        
        $scpArgs = @(
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "`"$PackagePath`"",
            "${ServerUser}@${ServerIP}:~/"
        )
        
        Write-Log "执行命令: scp $($scpArgs -join ' ')" "INFO"
        Write-Host "上传中... (大文件可能需要几分钟)" -ForegroundColor Yellow
        
        $process = Start-Process -FilePath "scp" -ArgumentList $scpArgs -Wait -PassThru -NoNewWindow
        
        if ($process.ExitCode -eq 0) {
            Write-Log "✓ 上传成功!" "SUCCESS"
            return $true
        } else {
            Write-Log "✗ 自动上传失败 (可能需要手动输入密码)" "ERROR"
            Write-Log "请使用手动模式: .\deploy_to_ubuntu.ps1 -ManualMode" "INFO"
            return $false
        }
    }
}

function Deploy-Remote {
    Write-Log "开始远程部署..." "STEP"
    
    $remoteScript = @"
#!/bin/bash
set -e

echo "============================================"
echo "  远程部署 - $(date)"
echo "============================================"
echo ""

# 配置
TARGET_DIR="$TargetDir"
PACKAGE_FILE="$PackageName"

# 创建目标目录
echo "[1/5] 创建目标目录..."
mkdir -p \$TARGET_DIR
if [ \$? -eq 0 ]; then
    echo "  ✓ 目录创建成功: \$TARGET_DIR"
else
    echo "  ✗ 目录创建失败"
    exit 1
fi

# 查找压缩包
echo ""
echo "[2/5] 查找压缩包..."
cd ~/
PACKAGE_FOUND=\$(ls -t \$PACKAGE_FILE 2>/dev/null | head -n 1)
if [ -z "\$PACKAGE_FOUND" ]; then
    echo "  ✗ 未找到压缩包: \$PACKAGE_FILE"
    echo "  当前目录文件:"
    ls -lh ~/ | grep tar.gz
    exit 1
fi
echo "  ✓ 找到压缩包: \$PACKAGE_FOUND"

# 解压
echo ""
echo "[3/5] 解压项目文件..."
echo "  目标目录: \$TARGET_DIR"
cd \$TARGET_DIR
tar -xzvf ~/\$PACKAGE_FILE -C \$TARGET_DIR
if [ \$? -eq 0 ]; then
    echo "  ✓ 解压成功!"
    echo ""
    echo "  文件列表 (前20行):"
    ls -lh \$TARGET_DIR | head -n 20
else
    echo "  ✗ 解压失败"
    exit 1
fi

# 创建必要目录
echo ""
echo "[4/5] 创建必要目录..."
mkdir -p \$TARGET_DIR/logs
mkdir -p \$TARGET_DIR/.pids
mkdir -p \$TARGET_DIR/storage
echo "  ✓ 目录创建完成"

# 检查环境
echo ""
echo "[5/5] 检查运行环境..."
cd \$TARGET_DIR

echo "  检查 Python..."
which python3 || echo "    ⚠ Python3 未找到"
which uv || echo "    ⚠ uv 未找到"

echo "  检查 Node.js..."
which node || echo "    ⚠ Node.js 未找到"
which npm || echo "    ⚠ npm 未找到"

echo ""
echo "============================================"
echo "  解压完成!"
echo "============================================"
echo ""
echo "项目目录: \$TARGET_DIR"
echo "下一步: 运行启动脚本"
echo ""
"@
    
    if ($ManualMode) {
        Write-Log "手动模式: 请SSH连接到服务器并执行以下命令" "WARN"
        Write-Host ""
        Write-Host "连接命令:" -ForegroundColor Yellow
        Write-Host "  ssh $ServerUser@$ServerIP" -ForegroundColor Cyan
        Write-Host ""
        Write-Host "解压命令:" -ForegroundColor Yellow
        Write-Host "  cd ~/" -ForegroundColor Cyan
        Write-Host "  mkdir -p $TargetDir" -ForegroundColor Cyan
        Write-Host "  tar -xzvf $PackageName -C $TargetDir" -ForegroundColor Cyan
        Write-Host ""
        
        Read-Host "完成解压后按 Enter 继续"
        return $true
    } else {
        # 保存远程脚本
        $remoteScriptPath = Join-Path $env:TEMP "remote_deploy.sh"
        $remoteScript | Out-File -FilePath $remoteScriptPath -Encoding UTF8 -NoNewline
        
        Write-Log "执行远程部署脚本..." "INFO"
        Write-Log "脚本路径: $remoteScriptPath" "INFO"
        
        $sshArgs = @(
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "$ServerUser@$ServerIP",
            "bash -s"
        )
        
        # 这里需要用户手动输入密码，或使用 sshpass/plink
        Write-Log "请手动执行以下命令 (使用 SSH 密钥或输入密码):" "WARN"
        Write-Host ""
        Write-Host "方法1 - SSH 执行:" -ForegroundColor Yellow
        Write-Host "  type `"$remoteScriptPath`" | ssh $ServerUser@$ServerIP bash -s" -ForegroundColor Cyan
        Write-Host ""
        Write-Host "方法2 - 手动 SSH 连接后执行:" -ForegroundColor Yellow
        Write-Host "  ssh $ServerUser@$ServerIP" -ForegroundColor Cyan
        Write-Host "  cd ~/" -ForegroundColor Cyan
        Write-Host "  mkdir -p $TargetDir" -ForegroundColor Cyan
        Write-Host "  tar -xzvf $PackageName -C $TargetDir" -ForegroundColor Cyan
        Write-Host ""
        
        Read-Host "完成远程部署后按 Enter 继续"
        return $true
    }
}

function Start-RemoteServices {
    Write-Log "启动远程服务..." "STEP"
    
    $startScript = @"
#!/bin/bash
set -e

TARGET_DIR="$TargetDir"
BACKEND_PORT=$BackendPort
FRONTEND_PORT=$FrontendPort
API_PORT=$ApiPort

echo "============================================"
echo "  启动服务 - $(date)"
echo "============================================"
echo ""

cd \$TARGET_DIR

# 创建日志目录
mkdir -p logs
mkdir -p .pids

# 停止旧进程
echo "[1/4] 停止旧进程..."
pkill -f "start_platform.py" 2>/dev/null || echo "  无旧后端进程"
pkill -f "npm run dev" 2>/dev/null || echo "  无旧前端进程"
pkill -f "uvicorn app.main:app" 2>/dev/null || echo "  无旧API进程"
sleep 2

# 启动后端服务
echo ""
echo "[2/4] 启动后端服务 (端口: \$BACKEND_PORT)..."
nohup uv run python scripts/start_platform.py > logs/backend.log 2>&1 &
BACKEND_PID=\$!
echo "  PID: \$BACKEND_PID"
echo \$BACKEND_PID > .pids/backend.pid

# 启动前端服务
echo ""
echo "[3/4] 启动前端服务 (端口: \$FRONTEND_PORT)..."
cd web
nohup npm run dev > ../logs/frontend.log 2>&1 &
FRONTEND_PID=\$!
echo "  PID: \$FRONTEND_PID"
echo \$FRONTEND_PID > ../.pids/frontend.pid
cd ..

# 等待前端启动
sleep 3

# 启动 API 服务
echo ""
echo "[4/4] 启动 API 服务 (端口: \$API_PORT)..."
nohup uv run uvicorn app.main:app --host 0.0.0.0 --port \$API_PORT --reload > logs/api.log 2>&1 &
API_PID=\$!
echo "  PID: \$API_PID"
echo \$API_PID > .pids/api.pid

echo ""
echo "============================================"
echo "  所有服务已启动!"
echo "============================================"
echo ""
echo "服务信息:"
echo "  ✓ 后端服务  - 端口: \$BACKEND_PORT - PID: \$BACKEND_PID"
echo "  ✓ 前端服务  - 端口: \$FRONTEND_PORT - PID: \$FRONTEND_PID"
echo "  ✓ API 服务  - 端口: \$API_PORT - PID: \$API_PID"
echo ""
echo "访问地址:"
echo "  - 后端: http://$ServerIP:\$BACKEND_PORT"
echo "  - 前端: http://$ServerIP:\$FRONTEND_PORT"
echo "  - API: http://$ServerIP:\$API_PORT"
echo "  - API文档: http://$ServerIP:\$API_PORT/docs"
echo ""
echo "查看日志:"
echo "  - 后端: tail -f \$TARGET_DIR/logs/backend.log"
echo "  - 前端: tail -f \$TARGET_DIR/logs/frontend.log"
echo "  - API: tail -f \$TARGET_DIR/logs/api.log"
echo ""
echo "停止服务:"
echo "  kill \$BACKEND_PID \$FRONTEND_PID \$API_PID"
echo ""
"@
    
    if ($ManualMode) {
        Write-Log "手动模式: 请SSH连接到服务器并启动服务" "WARN"
        Write-Host ""
        Write-Host "连接命令:" -ForegroundColor Yellow
        Write-Host "  ssh $ServerUser@$ServerIP" -ForegroundColor Cyan
        Write-Host ""
        Write-Host "启动命令 (依次执行):" -ForegroundColor Yellow
        Write-Host "  cd $TargetDir" -ForegroundColor Cyan
        Write-Host "  mkdir -p logs .pids" -ForegroundColor Cyan
        Write-Host "  nohup uv run python scripts/start_platform.py > logs/backend.log 2>&1 &" -ForegroundColor Cyan
        Write-Host "  cd web && nohup npm run dev > ../logs/frontend.log 2>&1 &" -ForegroundColor Cyan
        Write-Host "  cd .. && nohup uv run uvicorn app.main:app --host 0.0.0.0 --port $ApiPort --reload > logs/api.log 2>&1 &" -ForegroundColor Cyan
        Write-Host ""
        
        Read-Host "完成服务启动后按 Enter 继续"
    } else {
        # 保存启动脚本到临时文件
        $startScriptPath = Join-Path $env:TEMP "start_services.sh"
        $startScript | Out-File -FilePath $startScriptPath -Encoding UTF8 -NoNewline
        
        # 上传启动脚本
        Write-Log "上传启动脚本..." "INFO"
        Write-Log "请手动执行以下命令:" "WARN"
        Write-Host ""
        Write-Host "上传脚本:" -ForegroundColor Yellow
        Write-Host "  scp `"$startScriptPath`" $ServerUser@$ServerIP`:$TargetDir/start_services.sh" -ForegroundColor Cyan
        Write-Host ""
        Write-Host "执行脚本:" -ForegroundColor Yellow
        Write-Host "  ssh $ServerUser@$ServerIP" -ForegroundColor Cyan
        Write-Host "  cd $TargetDir" -ForegroundColor Cyan
        Write-Host "  chmod +x start_services.sh" -ForegroundColor Cyan
        Write-Host "  ./start_services.sh" -ForegroundColor Cyan
        Write-Host ""
        
        Read-Host "完成服务启动后按 Enter 继续"
    }
    
    return $true
}

function Show-Summary {
    Write-Host ""
    Write-Host "============================================" -ForegroundColor Green
    Write-Host "  部署完成!" -ForegroundColor Green
    Write-Host "============================================" -ForegroundColor Green
    Write-Host ""
    
    Write-Log "部署完成，显示摘要..." "SUCCESS"
    
    Write-Host "项目信息:" -ForegroundColor Cyan
    Write-Host "  源目录: $SourceDir" -ForegroundColor Gray
    Write-Host "  目标服务器: $ServerIP" -ForegroundColor Gray
    Write-Host "  目标目录: $TargetDir" -ForegroundColor Gray
    Write-Host ""
    
    Write-Host "服务端口:" -ForegroundColor Cyan
    Write-Host "  ✓ 后端服务端口: $BackendPort" -ForegroundColor Green
    Write-Host "  ✓ 前端服务端口: $FrontendPort" -ForegroundColor Green
    Write-Host "  ✓ API 服务端口: $ApiPort" -ForegroundColor Green
    Write-Host ""
    
    Write-Host "访问地址:" -ForegroundColor Cyan
    Write-Host "  - 后端: http://$ServerIP`:$BackendPort" -ForegroundColor Yellow
    Write-Host "  - 前端: http://$ServerIP`:$FrontendPort" -ForegroundColor Yellow
    Write-Host "  - API: http://$ServerIP`:$ApiPort" -ForegroundColor Yellow
    Write-Host "  - API 文档: http://$ServerIP`:$ApiPort/docs" -ForegroundColor Yellow
    Write-Host ""
    
    Write-Host "日志文件:" -ForegroundColor Cyan
    Write-Host "  - 部署日志: $LogFile" -ForegroundColor Gray
    Write-Host "  - 后端日志: $TargetDir/logs/backend.log" -ForegroundColor Gray
    Write-Host "  - 前端日志: $TargetDir/logs/frontend.log" -ForegroundColor Gray
    Write-Host "  - API 日志: $TargetDir/logs/api.log" -ForegroundColor Gray
    Write-Host ""
    
    Write-Host "管理命令:" -ForegroundColor Cyan
    Write-Host "  查看进程: ssh $ServerUser@$ServerIP 'ps aux | grep -E \"(start_platform|npm|uvicorn)\"'" -ForegroundColor Gray
    Write-Host "  查看日志: ssh $ServerUser@$ServerIP 'tail -f $TargetDir/logs/*.log'" -ForegroundColor Gray
    Write-Host "  停止服务: ssh $ServerUser@$ServerIP 'pkill -f start_platform; pkill -f \"npm run dev\"; pkill -f uvicorn'" -ForegroundColor Gray
    Write-Host ""
}

# ============================================
# 主程序
# ============================================

# 初始化日志
$null = New-Item -Path $LogFile -ItemType File -Force -ErrorAction SilentlyContinue

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  完整项目部署脚本 - Ubuntu虚拟机部署" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "目标服务器: $ServerIP" -ForegroundColor Yellow
Write-Host "用户名: $ServerUser" -ForegroundColor Yellow
Write-Host "目标目录: $TargetDir" -ForegroundColor Yellow
Write-Host "部署模式: $(if($ManualMode){'手动'}else{'自动'})" -ForegroundColor Yellow
Write-Host ""

Write-Log "========== 部署开始 ==========" "INFO"
Write-Log "部署模式: $(if($ManualMode){'手动'}else{'自动'})" "INFO"

# 步骤 1: 检查必要条件
if (-not (Test-Prerequisites)) {
    Write-Log "必要条件检查失败，部署终止" "ERROR"
    exit 1
}

# 步骤 2: 打包项目
if (-not $SkipPackage) {
    if (-not (Compress-Project)) {
        Write-Log "项目打包失败，部署终止" "ERROR"
        exit 1
    }
} else {
    Write-Log "跳过打包步骤" "WARN"
}

# 步骤 3: 上传项目
if (-not (Upload-Package)) {
    Write-Log "项目上传失败，部署终止" "ERROR"
    exit 1
}

# 步骤 4: 远程部署
if (-not (Deploy-Remote)) {
    Write-Log "远程部署失败，部署终止" "ERROR"
    exit 1
}

# 步骤 5: 启动服务
if (-not (Start-RemoteServices)) {
    Write-Log "服务启动失败" "ERROR"
}

# 显示摘要
Show-Summary

Write-Log "========== 部署完成 ==========" "SUCCESS"

Write-Host "按任意键退出..." -ForegroundColor Gray
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
