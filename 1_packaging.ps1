# ============================================
# 步骤1: 项目打包脚本
# 将完整项目打包为 tar.gz 文件
# ============================================

$SourceDir = "D:\chao-TrendRadar\Cur-test - v3"
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$PackageName = "trendradar_full_$Timestamp.tar.gz"
$PackagePath = Join-Path $env:TEMP $PackageName
$LogFile = "packaging_log_$Timestamp.txt"

# 排除列表 (不打包的文件)
$ExcludePatterns = @(
    ".git",
    "*.log",
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    "deploy_log_*",
    ".workbuddy/memory/*"
)

# ============================================
# 函数
# ============================================

function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $color = if($Level -eq "ERROR"){"Red"}elseif($Level -eq "WARN"){"Yellow"}elseif($Level -eq "SUCCESS"){"Green"}else{"White"}
    Write-Host "[$timestamp] [$Level] $Message" -ForegroundColor $color
    "$[$timestamp] [$Level] $Message" | Out-File -FilePath $LogFile -Append -Encoding UTF8
}

# ============================================
# 主程序
# ============================================

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  步骤1: 项目打包" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

Write-Log "开始打包项目"
Write-Log "源目录: $SourceDir"
Write-Log "输出文件: $PackagePath"

# 检查源目录
if (-not (Test-Path $SourceDir)) {
    Write-Log "错误: 源目录不存在" "ERROR"
    exit 1
}

# 计算项目大小
Write-Log "计算项目大小..." "INFO"
$totalSize = (Get-ChildItem $SourceDir -Recurse -File | Where-Object {
    $file = $_.FullName
    $exclude = $false
    foreach ($pattern in $ExcludePatterns) {
        if ($file -like "*$pattern*") {
            $exclude = $true
            break
        }
    }
    -not $exclude
} | Measure-Object -Property Length -Sum).Sum

$totalSizeMB = [math]::Round($totalSize / 1MB, 2)
Write-Log "项目大小: $totalSizeMB MB" "INFO"
Write-Host ""

# 创建 tar 排除参数
$excludeArgs = ""
foreach ($pattern in $ExcludePatterns) {
    $excludeArgs += " --exclude='$pattern'"
}

# 执行打包
Write-Log "开始打包 (使用 tar)..." "INFO"
Write-Host "这可能需要几分钟，请耐心等待..." -ForegroundColor Yellow
Write-Host ""

$currentDir = Get-Location
Set-Location $SourceDir

try {
    # 使用 tar 打包
    $tarCommand = "tar -czvf `"$PackagePath`" $excludeArgs ."
    Write-Log "执行命令: $tarCommand" "INFO"
    
    $process = Start-Process -FilePath "tar" -ArgumentList @(
        "-czvf",
        "`"$PackagePath`"",
        "--exclude=.git",
        "--exclude=*.log",
        "--exclude=__pycache__",
        "--exclude=*.pyc",
        "--exclude=.pytest_cache",
        "--exclude=deploy_log_*",
        ".",
        "--warning=no-file-changed"
    ) -Wait -PassThru -NoNewWindow -RedirectStandardOutput "$env:TEMP\tar_out.log" -RedirectStandardError "$env:TEMP\tar_err.log"
    
    if ($process.ExitCode -eq 0 -or $process.ExitCode -eq 1) {
        # tar 返回1可能是因为某些文件在打包过程中被修改，但仍然成功
        if (Test-Path $PackagePath) {
            $packageSize = (Get-Item $PackagePath).Length / 1MB
            Write-Log "✓ 打包成功! 压缩包大小: $([math]::Round($packageSize, 2)) MB" "SUCCESS"
            Write-Log "压缩包位置: $PackagePath" "INFO"
            
            Write-Host ""
            Write-Host "下一步:" -ForegroundColor Cyan
            Write-Host "  1. 压缩包已保存到: $PackagePath" -ForegroundColor Yellow
            Write-Host "  2. 请执行步骤2: 上传到服务器" -ForegroundColor Yellow
            Write-Host "     .\2_upload.ps1 -PackagePath `"$PackagePath`"" -ForegroundColor Green
            Write-Host ""
        } else {
            Write-Log "错误: 压缩包未生成" "ERROR"
            exit 1
        }
    } else {
        $errorMsg = Get-Content "$env:TEMP\tar_err.log" -Raw -ErrorAction SilentlyContinue
        Write-Log "打包失败 (退出代码: $($process.ExitCode))" "ERROR"
        Write-Log "错误信息: $errorMsg" "ERROR"
        exit 1
    }
} catch {
    Write-Log "打包过程出错: $_" "ERROR"
    exit 1
} finally {
    Set-Location $currentDir
}

Write-Host ""
Write-Host "打包完成! 日志文件: $LogFile" -ForegroundColor Green
Write-Host ""
Write-Host "按任意键退出..." -ForegroundColor Gray
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
