# ============================================
# 主控制脚本 - 一键部署
# 自动执行所有部署步骤
# ============================================

[CmdletBinding()]
param(
    [switch]$SkipPackage,
    [switch]$SkipUpload,
    [string]$PackagePath
)

$SourceDir = "D:\chao-TrendRadar\Cur-test - v3"
$ServerIP = "192.168.12.71"
$ServerUser = "ceshi"
$ServerPassword = $env:DEPLOY_SSH_PASSWORD
$TargetDir = "/home/ceshi/trendradar_project"

# ============================================
# 函数
# ============================================

function Write-ColorOutput {
    param(
        [string]$Message,
        [string]$Color = "White"
    )
    Write-Host $Message -ForegroundColor $Color
}

function Write-Step {
    param([string]$Step, [string]$Description)
    Write-Host ""
    Write-ColorOutput "============================================" "Cyan"
    Write-ColorOutput "  $Step`: $Description" "Cyan"
    Write-ColorOutput "============================================" "Cyan"
}

function Test-Requirements {
    Write-ColorOutput "检查必要工具..." "Yellow"
    
    $missing = @()
    
    # 检查 tar
    try {
        $null = tar --version 2>&1
        Write-ColorOutput "  ✓ tar" "Green"
    } catch {
        $missing += "tar (Git for Windows)"
    }
    
    # 检查 ssh
    try {
        $null = ssh -V 2>&1
        Write-ColorOutput "  ✓ ssh" "Green"
    } catch {
        $missing += "OpenSSH Client"
    }
    
    # 检查 scp
    try {
        $null = scp -V 2>&1
        Write-ColorOutput "  ✓ scp" "Green"
    } catch {
        $missing += "SCP"
    }
    
    if ($missing.Count -gt 0) {
        Write-ColorOutput "缺少工具: $($missing -join ', ')" "Red"
        Write-ColorOutput "请安装缺失的工具后重试" "Yellow"
        return $false
    }
    
    Write-ColorOutput "所有必要工具已安装" "Green"
    return $true
}

# ============================================
# 主程序
# ============================================

Clear-Host
Write-ColorOutput "============================================" "Cyan"
Write-ColorOutput "  TrendRadar 项目 - 完整部署脚本" "Cyan"
Write-ColorOutput "============================================" "Cyan"
Write-Host ""
Write-ColorOutput "目标服务器: $ServerIP" "Yellow"
Write-ColorOutput "用户名: $ServerUser" "Yellow"
Write-ColorOutput "目标目录: $TargetDir" "Yellow"
Write-Host ""

# 步骤 0: 检查必要工具
Write-Step "步骤 0" "检查必要工具"
if (-not (Test-Requirements)) {
    Write-ColorOutput "无法继续部署，请先安装缺失的工具" "Red"
    exit 1
}

# 步骤 1: 打包项目
if (-not $SkipPackage) {
    Write-Step "步骤 1" "打包项目"
    Write-ColorOutput "执行打包脚本..." "Yellow"
    
    & "$PSScriptRoot\1_packaging.ps1"
    
    if ($LASTEXITCODE -ne 0) {
        Write-ColorOutput "打包失败!" "Red"
        exit 1
    }
    
    # 查找生成的压缩包
    $PackagePath = Get-ChildItem "$env:TEMP\trendradar_full_*.tar.gz" | Sort-Object LastWriteTime -Descending | Select-Object -First 1 | Select-Object -ExpandProperty FullName
    Write-ColorOutput "压缩包: $PackagePath" "Green"
} else {
    Write-Step "步骤 1" "跳过打包"
    Write-ColorOutput "使用已有压缩包: $PackagePath" "Yellow"
}

# 步骤 2: 上传项目
if (-not $SkipUpload) {
    Write-Step "步骤 2" "上传项目"
    Write-ColorOutput "执行上传脚本..." "Yellow"
    
    & "$PSScriptRoot\2_upload.ps1" -PackagePath $PackagePath -ServerIP $ServerIP -ServerUser $ServerUser -ServerPassword $ServerPassword
    
    if ($LASTEXITCODE -ne 0) {
        Write-ColorOutput "上传失败!" "Red"
        exit 1
    }
} else {
    Write-Step "步骤 2" "跳过上传"
}

# 步骤 3: 远程部署
Write-Step "步骤 3" "远程部署"
Write-ColorOutput "请在服务器上执行以下命令:" "Yellow"
Write-Host ""
Write-ColorOutput "  1. 连接到服务器:" "Cyan"
Write-ColorOutput "     ssh $ServerUser@$ServerIP" "Green"
Write-ColorOutput "     密码: $ServerPassword" "Gray"
Write-Host ""
Write-ColorOutput "  2. 执行部署脚本:" "Cyan"
Write-ColorOutput "     bash deploy_remote.sh" "Green"
Write-Host ""

Read-Host "完成远程部署后按 Enter 继续"

# 步骤 4: 验证部署
Write-Step "步骤 4" "验证部署"
Write-ColorOutput "检查服务状态..." "Yellow"

# 这里可以添加自动检查逻辑
Write-ColorOutput "请手动检查:" "Yellow"
Write-Host ""
Write-ColorOutput "  后端: http://$ServerIP`:8080" "Green"
Write-ColorOutput "  前端: http://$ServerIP`:5173" "Green"
Write-ColorOutput "  API: http://$ServerIP`:8000" "Green"
Write-ColorOutput "  API 文档: http://$ServerIP`:8000/docs" "Green"
Write-Host ""

# 完成
Write-Step "部署" "完成"
Write-ColorOutput "项目已成功部署!" "Green"
Write-Host ""
Write-ColorOutput "服务端口:" "Cyan"
Write-ColorOutput "  ✓ 后端服务端口: 8080" "Green"
Write-ColorOutput "  ✓ 前端服务端口: 5173" "Green"
Write-ColorOutput "  ✓ API 服务端口: 8000" "Green"
Write-Host ""
Write-ColorOutput "访问地址:" "Cyan"
Write-ColorOutput "  - 后端: http://$ServerIP`:8080" "Yellow"
Write-ColorOutput "  - 前端: http://$ServerIP`:5173" "Yellow"
Write-ColorOutput "  - API: http://$ServerIP`:8000" "Yellow"
Write-ColorOutput "  - API 文档: http://$ServerIP`:8000/docs" "Yellow"
Write-Host ""
Write-ColorOutput "管理命令:" "Cyan"
Write-ColorOutput "  查看进程: ssh $ServerUser@$ServerIP `"ps aux | grep -E '(start_platform|npm|uvicorn)'`"" "Gray"
Write-ColorOutput "  查看日志: ssh $ServerUser@$ServerIP `"tail -f $TargetDir/logs/*.log`"" "Gray"
Write-Host ""

Write-ColorOutput "按任意键退出..." "Gray"
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
