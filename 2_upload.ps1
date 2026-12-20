# ============================================
# 步骤2: 上传脚本
# 将打包好的文件上传到Ubuntu服务器
# ============================================

param(
    [Parameter(Mandatory=$true)]
    [string]$PackagePath,
    
    [string]$ServerIP = "192.168.12.71",
    [string]$ServerUser = "ceshi",
    [string]$ServerPassword = $env:DEPLOY_SSH_PASSWORD,
    [string]$TargetDir = "/home/ceshi"
)

$LogFile = "upload_log_$(Get-Date -Format 'yyyyMMdd_HHmmss').txt"

# ============================================
# 函数
# ============================================

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $color = if($Level -eq "ERROR"){"Red"}elseif($Level -eq "WARN"){"Yellow"}elseif($Level -eq "SUCCESS"){"Green"}else{"White"}
    Write-Host "[$timestamp] [$Level] $Message" -ForegroundColor $color
    "[$timestamp] [$Level] $Message" | Out-File -FilePath $LogFile -Append -Encoding UTF8
}

function Test-Connection {
    Write-Log "测试服务器连接..." "INFO"
    $result = Test-Connection -ComputerName $ServerIP -Count 2 -Quiet -ErrorAction SilentlyContinue
    if ($result) {
        Write-Log "✓ 服务器可访问: $ServerIP" "SUCCESS"
        return $true
    } else {
        Write-Log "✗ 无法访问服务器: $ServerIP" "ERROR"
        return $false
    }
}

# ============================================
# 主程序
# ============================================

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  步骤2: 上传项目到服务器" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

Write-Log "开始上传"
Write-Log "压缩包: $PackagePath"
Write-Log "目标服务器: $ServerIP"
Write-Log "目标用户: $ServerUser"
Write-Log "目标目录: $TargetDir"

# 检查压缩包
if (-not (Test-Path $PackagePath)) {
    Write-Log "错误: 压缩包不存在: $PackagePath" "ERROR"
    exit 1
}

$packageSize = (Get-Item $PackagePath).Length / 1MB
Write-Log "压缩包大小: $([math]::Round($packageSize, 2)) MB" "INFO"

# 测试连接
if (-not (Test-Connection)) {
    Write-Log "无法连接到服务器，请检查网络连接" "ERROR"
    exit 1
}

Write-Host ""
Write-Host "请选择上传方式:" -ForegroundColor Cyan
Write-Host "  1. 使用 SCP 命令 (需要手动输入密码)" -ForegroundColor Yellow
Write-Host "  2. 显示 WinSCP 命令 (图形界面)" -ForegroundColor Yellow
Write-Host "  3. 使用 PuTTY pscp (如果已安装)" -ForegroundColor Yellow
Write-Host ""

$choice = Read-Host "请选择 (1-3)"

switch ($choice) {
    "1" {
        Write-Host ""
        Write-Log "使用 SCP 上传..." "INFO"
        Write-Host "执行以下命令 (使用 SSH 密钥或手动输入密码):" -ForegroundColor Yellow
        Write-Host ""
        Write-Host "  scp `"$PackagePath`" $ServerUser@${ServerIP}:$TargetDir/" -ForegroundColor Cyan
        Write-Host ""
        Write-Host "提示: 密码请通过环境变量 DEPLOY_SSH_PASSWORD 提供，或提前配置 SSH 密钥" -ForegroundColor Gray
        Write-Host ""
        
        $confirm = Read-Host "是否现在执行? (Y/N)"
        if ($confirm -eq "Y" -or $confirm -eq "y") {
            $process = Start-Process -FilePath "scp" -ArgumentList @(
                "`"$PackagePath`"",
                "$ServerUser@${ServerIP}:$TargetDir/"
            ) -Wait -PassThru -NoNewWindow
            
            if ($process.ExitCode -eq 0) {
                Write-Log "✓ 上传成功!" "SUCCESS"
            } else {
                Write-Log "✗ 上传失败 (退出代码: $($process.ExitCode))" "ERROR"
                exit 1
            }
        } else {
            Write-Log "用户取消上传" "WARN"
            exit 0
        }
    }
    
    "2" {
        Write-Host ""
        Write-Log "使用 WinSCP 上传..." "INFO"
        Write-Host "请按照以下步骤操作:" -ForegroundColor Yellow
        Write-Host "  1. 打开 WinSCP 软件" -ForegroundColor Cyan
        Write-Host "  2. 新建连接:" -ForegroundColor Cyan
        Write-Host "     - 协议: SFTP" -ForegroundColor Gray
        Write-Host "     - 主机名: $ServerIP" -ForegroundColor Gray
        Write-Host "     - 用户名: $ServerUser" -ForegroundColor Gray
        Write-Host "     - 认证: 使用 SSH 密钥，或环境变量 DEPLOY_SSH_PASSWORD" -ForegroundColor Gray
        Write-Host "  3. 连接成功后，上传文件:" -ForegroundColor Cyan
        Write-Host "     - 本地文件: $PackagePath" -ForegroundColor Gray
        Write-Host "     - 远程目录: $TargetDir/" -ForegroundColor Gray
        Write-Host ""
        Write-Host "完成后按 Enter 继续..." -ForegroundColor Yellow
        Read-Host
    }
    
    "3" {
        # 检查 pscp
        $pscpPath = "pscp.exe"
        try {
            $null = & $pscpPath -V 2>&1
        } catch {
            Write-Log "未找到 pscp.exe，请安装 PuTTY" "ERROR"
            Write-Log "下载地址: https://www.chiark.greenend.org.uk/~sgtatham/putty/latest.html" "INFO"
            exit 1
        }
        
        Write-Host ""
        Write-Log "使用 pscp 上传..." "INFO"
        
        $pscpArgs = @()
        if ($ServerPassword) {
            $pscpArgs += @("-pw", $ServerPassword)
        } elseif ($env:DEPLOY_SSH_KEY) {
            $pscpArgs += @("-i", $env:DEPLOY_SSH_KEY)
        }
        $pscpArgs += @(
            "-r",
            "`"$PackagePath`"",
            "$ServerUser@${ServerIP}:$TargetDir/"
        )
        $process = Start-Process -FilePath "pscp.exe" -ArgumentList $pscpArgs -Wait -PassThru -NoNewWindow
        
        if ($process.ExitCode -eq 0) {
            Write-Log "✓ 上传成功!" "SUCCESS"
        } else {
            Write-Log "✗ 上传失败 (退出代码: $($process.ExitCode))" "ERROR"
            exit 1
        }
    }
    
    default {
        Write-Log "无效选择" "ERROR"
        exit 1
    }
}

Write-Host ""
Write-Log "上传完成!" "SUCCESS"
Write-Host ""
Write-Host "下一步:" -ForegroundColor Cyan
Write-Host "  1. SSH 连接到服务器:" -ForegroundColor Yellow
Write-Host "     ssh $ServerUser@$ServerIP" -ForegroundColor Green
Write-Host "  2. 执行远程部署脚本:" -ForegroundColor Yellow
Write-Host "     bash deploy_remote.sh" -ForegroundColor Green
Write-Host ""
Write-Host "或者执行步骤3: 自动远程部署" -ForegroundColor Yellow
Write-Host "  .\3_remote_deploy.ps1" -ForegroundColor Green
Write-Host ""

Write-Host "按任意键退出..." -ForegroundColor Gray
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
