<#
.SYNOPSIS
    testplatv1 一键部署脚本 (全新方案 v1.0)
.DESCRIPTION
    完整的项目打包 → 上传 → 远程部署自动化脚本。
    不依赖项目原有的任何部署脚本,全新编写。
.PARAMETER ServerIP
    目标服务器 IP (默认: 192.168.12.71)
.PARAMETER User
    SSH 用户名 (默认: ceshi)
.PARAMETER Password
    SSH 密码（缺省读取环境变量 DEPLOY_SSH_PASSWORD；留空则使用 SSH 密钥/agent 认证）
.PARAMETER RootPassword
    root 密码（缺省读取环境变量 DEPLOY_ROOT_PASSWORD）
.PARAMETER RemoteDir
    服务器目标目录 (默认: /home/ceshi/testplatv1)
.PARAMETER PackageName
    压缩包名称 (默认: testplatv1)
.PARAMETER SkipPackage
    跳过打包步骤 (如果已有压缩包)
.PARAMETER SkipUpload
    跳过上传步骤
.PARAMETER SkipDeploy
    跳过远程部署步骤 (仅打包+上传)
.PARAMETER OnlyTest
    仅测试 SSH 连接
.EXAMPLE
    .\deploy_testplatv1.ps1
    执行完整部署流程
.EXAMPLE
    .\deploy_testplatv1.ps1 -OnlyTest
    仅测试 SSH 连接
.EXAMPLE
    .\deploy_testplatv1.ps1 -SkipPackage -SkipUpload
    仅执行远程部署 (需已有项目在服务器)
#>

param(
    [string]$ServerIP      = "192.168.12.71",
    [string]$User          = "ceshi",
    [string]$Password      = $env:DEPLOY_SSH_PASSWORD,
    [string]$RootPassword  = $env:DEPLOY_ROOT_PASSWORD,
    [string]$RemoteDir     = "/home/ceshi/testplatv1",
    [string]$PackageName   = "testplatv1",
    [switch]$SkipPackage,
    [switch]$SkipUpload,
    [switch]$SkipDeploy,
    [switch]$OnlyTest
)

# ============================================================================
# 配置
# ============================================================================
$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$SourceDir   = $ScriptDir  # 项目根目录
$Timestamp   = Get-Date -Format "yyyyMMdd_HHmmss"
$TarFileName = "${PackageName}_${Timestamp}.tar.gz"
$TarFilePath = Join-Path $env:TEMP $TarFileName
$PythonExe   = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $PythonExe) { $PythonExe = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
$SshHelper   = Join-Path $ScriptDir "deploy_ssh_helper.py"
$RemoteScriptName = "deploy_remote_testplatv1.sh"

# 排除列表 (tar --exclude)
$ExcludePatterns = @(
    ".git",
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    ".venv",
    "logs",
    "cache",
    "./storage",
    "deploy_log_*",
    ".workbuddy",
    "*.log",
    "node_modules/.cache",
    "dist",
    ".DS_Store",
    "Thumbs.db",
    "*.tar.gz"
)

# ============================================================================
# 辅助函数
# ============================================================================

function Write-Step {
    param([string]$Title)
    Write-Host ""
    Write-Host ("=" * 65) -ForegroundColor Cyan
    Write-Host "  $Title" -ForegroundColor Cyan
    Write-Host ("=" * 65) -ForegroundColor Cyan
    Write-Host ""
}

function Write-Info {
    param([string]$Msg)
    Write-Host "  [INFO]  $Msg" -ForegroundColor Gray
}

function Write-OK {
    param([string]$Msg)
    Write-Host "  [ OK ]  $Msg" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Msg)
    Write-Host "  [WARN]  $Msg" -ForegroundColor Yellow
}

function Write-Err {
    param([string]$Msg)
    Write-Host "  [FAIL]  $Msg" -ForegroundColor Red
}

function Invoke-SshHelper {
    param(
        [string]$Action,
        [string[]]$Arguments
    )
    $allArgs = @($SshHelper, $Action) + $Arguments + @(
        "--host", $ServerIP,
        "--user", $User
    )
    if ($Password) {
        $allArgs += @("--password", $Password)
    }
    if ($env:DEPLOY_SSH_KEY) {
        $allArgs += @("--key", $env:DEPLOY_SSH_KEY)
    }
    $output = & $PythonExe $allArgs 2>&1
    $exitCode = $LASTEXITCODE
    $output | ForEach-Object { Write-Host "  $_" }
    return $exitCode
}

function Test-SshConnection {
    Write-Info "测试 SSH 连接到 ${User}@${ServerIP}..."
    $exitCode = Invoke-SshHelper -Action "test"
    if ($exitCode -eq 0) {
        Write-OK "SSH 连接成功"
        return $true
    } else {
        Write-Err "SSH 连接失败 (退出码: $exitCode)"
        return $false
    }
}

function Send-RemoteScript {
    param([string]$ScriptPath)
    # 先上传部署脚本到服务器
    $scriptName = Split-Path -Leaf $ScriptPath
    $exitCode = Invoke-SshHelper -Action "upload" -Arguments @($ScriptPath, "/home/$User/")
    if ($exitCode -ne 0) {
        Write-Err "远程部署脚本上传失败!"
        return $false
    }
    Write-OK "远程部署脚本已上传: /home/$User/$scriptName"
    return $true
}

# ============================================================================
# 步骤 1: 打包项目
# ============================================================================
function Step-Package {
    Write-Step "步骤 1/4: 打包项目"

    if ($SkipPackage) {
        Write-Warn "跳过打包 (--SkipPackage)"
        # 查找已有压缩包
        $existing = Get-ChildItem $env:TEMP -Filter "${PackageName}_*.tar.gz" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($existing) {
            $script:TarFilePath = $existing.FullName
            $script:TarFileName = $existing.Name
            Write-Info "使用已有压缩包: $TarFileName"
            return $true
        } else {
            Write-Err "未找到已有压缩包, 无法跳过打包"
            return $false
        }
    }

    # 验证必要工具
    $tarPath = (Get-Command tar -ErrorAction SilentlyContinue).Source
    if (-not $tarPath) {
        Write-Err "未找到 tar 命令! 请安装 Git for Windows 或 MSYS2"
        return $false
    }
    Write-Info "tar 路径: $tarPath"

    # 构建排除参数
    $excludeArgs = @()
    foreach ($pattern in $ExcludePatterns) {
        $excludeArgs += "--exclude=$pattern"
    }

    # 计算打包大小
    Write-Info "计算项目大小..."
    $totalFiles = 0
    Get-ChildItem $SourceDir -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object {
        $relativePath = $_.FullName.Substring($SourceDir.Length).TrimStart('\', '/')
        $excluded = $false
        foreach ($pattern in $ExcludePatterns) {
            if ($pattern.Contains('*')) {
                $regex = [regex]::Escape($pattern).Replace('\*', '.*')
                if ($relativePath -match $regex) { $excluded = $true; break }
            } else {
                if ($relativePath -like "*$pattern*" -or $relativePath.StartsWith($pattern)) { $excluded = $true; break }
            }
        }
        if (-not $excluded) { $totalFiles++ }
    }
    Write-Info "预估打包文件数: $totalFiles"

    # 执行打包
    Write-Info "正在打包, 请耐心等待..."
    Write-Info "压缩包路径: $TarFilePath"
    Write-Host ""

    Push-Location $SourceDir
    try {
        $tarArgs = @("-czf", $TarFilePath) + $excludeArgs + @(".")
        $proc = Start-Process -FilePath $tarPath -ArgumentList $tarArgs -NoNewWindow -Wait -PassThru

        if (($proc.ExitCode -eq 0 -or $proc.ExitCode -eq 1) -and (Test-Path $TarFilePath)) {
            $size = [math]::Round((Get-Item $TarFilePath).Length / 1MB, 2)
            Write-OK "打包成功! 压缩包大小: ${size}MB"
            Write-Info "压缩包位置: $TarFilePath"
            return $true
        } else {
            Write-Err "打包失败 (tar 退出码: $($proc.ExitCode))"
            return $false
        }
    } catch {
        Write-Err "打包异常: $_"
        return $false
    } finally {
        Pop-Location
    }
}

# ============================================================================
# 步骤 2: 上传项目到服务器
# ============================================================================
function Step-Upload {
    Write-Step "步骤 2/4: 上传项目到服务器"

    if ($SkipUpload) {
        Write-Warn "跳过上传 (--SkipUpload)"
        return $true
    }

    if (-not (Test-Path $TarFilePath)) {
        Write-Err "压缩包不存在: $TarFilePath"
        return $false
    }

    $size = [math]::Round((Get-Item $TarFilePath).Length / 1MB, 2)
    Write-Info "压缩包: $TarFileName ($size MB)"
    Write-Info "目标: ${User}@${ServerIP}:/home/${User}/"

    # 先清理服务器旧包
    Write-Info "清理服务器旧压缩包..."
    Invoke-SshHelper -Action "exec" -Arguments @("rm -f /home/$User/testplatv1*.tar.gz")

    # 上传
    $exitCode = Invoke-SshHelper -Action "upload" -Arguments @($TarFilePath, "/home/$User/")

    if ($exitCode -eq 0) {
        Write-OK "项目上传成功!"
        Write-Info "远程文件: /home/$User/$TarFileName"
        return $true
    } else {
        Write-Err "项目上传失败 (退出码: $exitCode)"
        return $false
    }
}

# ============================================================================
# 步骤 3: 远程部署
# ============================================================================
function Step-RemoteDeploy {
    Write-Step "步骤 3/4: 远程部署"

    if ($SkipDeploy) {
        Write-Warn "跳过远程部署 (--SkipDeploy)"
        return $true
    }

    # 先上传远程部署脚本
    $remoteScriptLocal = Join-Path $ScriptDir $RemoteScriptName
    if (-not (Test-Path $remoteScriptLocal)) {
        Write-Err "找不到远程部署脚本: $RemoteScriptName"
        return $false
    }

    Write-Info "上传远程部署脚本..."
    if (-not (Send-RemoteScript -ScriptPath $remoteScriptLocal)) {
        return $false
    }

    # 执行远程部署 (以 root 权限执行, 处理 sudo)
    Write-Info "正在远程执行部署 (这将需要几分钟)..."
    Write-Host ""

    # 构建完整的远程命令: 用 root 权限执行部署脚本
    $remoteCmd = "export PATH=`$HOME/.local/bin:`$PATH; cd /home/$User; chmod +x $RemoteScriptName; bash $RemoteScriptName start 2>&1"

    $exitCode = Invoke-SshHelper -Action "exec" -Arguments @($remoteCmd)

    Write-Host ""
    if ($exitCode -eq 0) {
        Write-OK "远程部署完成!"
        return $true
    } else {
        Write-Err "远程部署失败 (退出码: $exitCode)"
        return $false
    }
}

# ============================================================================
# 步骤 4: 验证服务
# ============================================================================
function Step-Verify {
    Write-Step "步骤 4/4: 验证服务状态"

    Write-Info "检查远程服务状态..."
    Write-Host ""

    $remoteCmd = "export PATH=`$HOME/.local/bin:`$PATH; cd /home/$User; bash $RemoteScriptName status 2>&1"

    $exitCode = Invoke-SshHelper -Action "exec" -Arguments @($remoteCmd)

    if ($exitCode -eq 0) {
        Write-OK "服务状态检查完成"
    } else {
        Write-Warn "服务状态检查返回非零 ($exitCode), 请手动检查"
    }
}

# ============================================================================
# 主流程
# ============================================================================
function Main {
    Clear-Host
    Write-Host ""
    Write-Host "╔══════════════════════════════════════════════════════════════╗" -ForegroundColor Cyan
    Write-Host "║                                                              ║" -ForegroundColor Cyan
    Write-Host "║     testplatv1  热点发现平台 — 一键部署方案 v1.0             ║" -ForegroundColor Cyan
    Write-Host "║                                                              ║" -ForegroundColor Cyan
    Write-Host "╚══════════════════════════════════════════════════════════════╝" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "  目标服务器 : ${ServerIP}" -ForegroundColor Yellow
    Write-Host "  SSH 用户   : ${User}" -ForegroundColor Yellow
    Write-Host "  远程目录   : ${RemoteDir}" -ForegroundColor Yellow
    Write-Host "  压缩包名   : ${PackageName}" -ForegroundColor Yellow
    Write-Host ""

    # ── 仅测试模式 ──
    if ($OnlyTest) {
        Write-Step "SSH 连接测试"
        $ok = Test-SshConnection
        if ($ok) { Write-OK "SSH 测试通过!" } else { Write-Err "SSH 测试失败, 请检查网络和凭据" }
        return
    }

    # ── 验证 pyrhon/paramiko ──
    if (-not $PythonExe) {
        Write-Err "未找到 Python! 请确保 Python 已安装并在 PATH 中"
        return
    }
    Write-Info "Python: $PythonExe"

    # 检查 paramiko
    $paramikoCheck = & $PythonExe -c "import paramiko; print('OK')" 2>&1
    if ($paramikoCheck -ne "OK") {
        Write-Warn "paramiko 未安装, 正在安装..."
        & $PythonExe -m pip install paramiko -q 2>&1
        $paramikoCheck2 = & $PythonExe -c "import paramiko; print('OK')" 2>&1
        if ($paramikoCheck2 -ne "OK") {
            Write-Err "paramiko 安装失败, 请手动安装: pip install paramiko"
            return
        }
        Write-OK "paramiko 安装完成"
    }

    # ── 测试 SSH 连接 ──
    Write-Info "正在测试 SSH 连接..."
    if (-not (Test-SshConnection)) {
        Write-Err "无法连接到服务器, 部署终止"
        return
    }

    # ── 执行部署流程 ──
    $startTime = Get-Date

    # 步骤 1: 打包
    if (-not (Step-Package)) {
        Write-Err ">>> 打包失败, 部署终止 <<<"
        return
    }

    # 步骤 2: 上传
    if (-not (Step-Upload)) {
        Write-Err ">>> 上传失败, 部署终止 <<<"
        return
    }

    # 步骤 3: 远程部署
    if (-not (Step-RemoteDeploy)) {
        Write-Err ">>> 远程部署失败 <<<"
        # 仍然尝试验证
        Step-Verify
        return
    }

    # 步骤 4: 验证
    Step-Verify

    # ── 完成报告 ──
    $elapsed = [math]::Round(((Get-Date) - $startTime).TotalMinutes, 1)
    Write-Host ""
    Write-Host "╔══════════════════════════════════════════════════════════════╗" -ForegroundColor Green
    Write-Host "║                                                              ║" -ForegroundColor Green
    Write-Host "║           部署全部完成! (总耗时: ${elapsed} 分钟)                ║" -ForegroundColor Green
    Write-Host "║                                                              ║" -ForegroundColor Green
    Write-Host "╚══════════════════════════════════════════════════════════════╝" -ForegroundColor Green
    Write-Host ""
    Write-Host "  服务端口:" -ForegroundColor Yellow
    Write-Host "    API 服务 : http://${ServerIP}:8000" -ForegroundColor Cyan
    Write-Host "    API 文档 : http://${ServerIP}:8000/docs" -ForegroundColor Cyan
    Write-Host "    前端页面 : http://${ServerIP}:5173" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "  SSH 连接 : ssh ${User}@${ServerIP}" -ForegroundColor Gray
    Write-Host "  管理命令 : bash ${RemoteDir}/deploy_remote_testplatv1.sh status" -ForegroundColor Gray
    Write-Host ""
}

# ============================================================================
# 入口
# ============================================================================
try {
    Main
} catch {
    Write-Err "脚本执行异常: $_"
    Write-Host $_.ScriptStackTrace -ForegroundColor Red
    exit 1
}

# 暂停以便查看结果
Write-Host "按任意键退出..." -ForegroundColor Gray
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
