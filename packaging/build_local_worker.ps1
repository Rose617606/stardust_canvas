<#
  build_local_worker.ps1 -- 生成「本地 TTS worker」的随包 staging 目录（P-240 A1）。

  ## 它回答什么问题
  把仓库根 `workers\tts_local\server.py` ＋ `workers\local_worker_paths.py` ＋
  3.12 ABI 的**白名单依赖**装进一个可直接复制的目录：

      <OutDir>\
        local_worker_paths.py
        NOTICE.txt
        site-packages\           ← PYTHONPATH 指这里
          fastapi\ starlette\ ... typing_extensions.py + 各 *.dist-info
        tts_local\
          server.py

  `build_desktop.ps1` 再把这份 staging 复制到 `<resources>\workers\`，Electron 用
  `<resources>\python312\python.exe` 拉起它（固定 127.0.0.1:7862）。

  ## 用法
      powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_local_worker.ps1 `
        -PythonRuntimeDir "E:\R2.3-0.1.3-20261022-fullpy\python312" `
        -SitePackagesDir  "E:\R2.3-0.1.3-20261022-fullpy\venv312\Lib\site-packages"

  也可用环境变量：STARDUST_PYTHON_RUNTIME_DIR / STARDUST_TTS_WORKER_SITE_PACKAGES（参数优先）。

  ## 关键决定（Why）
  * **不从 `.venv`（3.14）复制依赖**：pydantic_core 是 cp312 ABI，版本/ABI 不符会在
    客户机 import 时才炸。依赖版本按 `requirements-3.12.lock` 逐包断言，脏环境拒打。
  * **只复制 base uvicorn**（不带 `[standard]` 的 httptools/watchfiles/websockets）：
    `server.py` 用 `uvicorn.run(app, ...)`，不需要 CLI/热重载；本机实测可起、可合成。
  * **排除 `__pycache__` / `*.pyc`**：字节码里烘着构建机路径，且体积白增。
  * **导入烟测用 `-PythonRuntimeDir` 的 python.exe（不带依赖）＋ PYTHONPATH=staging**：
    能抓住「staging 少包 / ABI 错 / 导入期路径闸失败」。失败 **exit 2**。
#>
[CmdletBinding()]
param(
    # staging 落点。缺省 packaging\local-worker-staging（生成物，可整体重建）。
    [string]$OutDir = "",
    # 完整 CPython 3.12 运行时目录（含 python.exe）——只用于导入烟测。
    [string]$PythonRuntimeDir = "",
    # 3.12 构建环境的 site-packages（依赖来源；不能用 3.14 的 .venv）。
    [string]$SitePackagesDir = ""
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$PythonRuntimeEnvVar = "STARDUST_PYTHON_RUNTIME_DIR"
$SitePackagesEnvVar = "STARDUST_TTS_WORKER_SITE_PACKAGES"
if (-not $PythonRuntimeDir -and $env:STARDUST_PYTHON_RUNTIME_DIR) {
    $PythonRuntimeDir = $env:STARDUST_PYTHON_RUNTIME_DIR.Trim().Trim('"')
}
if (-not $SitePackagesDir -and $env:STARDUST_TTS_WORKER_SITE_PACKAGES) {
    $SitePackagesDir = $env:STARDUST_TTS_WORKER_SITE_PACKAGES.Trim().Trim('"')
}

# ---------------------------------------------------------------- 常量

$PackagingDir = $PSScriptRoot
$ProjectRoot = Split-Path -Parent $PackagingDir
# worker 源目录在仓库根（README 同口径：从仓库根的 worker 目录复制）；现行布局项目根＝仓库根。
# 不要再向父目录回溯——旧 parent-hop 在嵌套 worktree / 主树下都会解析到仓库外的相邻目录。
$WorkersSourceDir = Join-Path $ProjectRoot "workers"
$LockPath = Join-Path $PackagingDir "requirements-3.12.lock"

$WorkerEntryFileName = "server.py"
$WorkerPathsFileName = "local_worker_paths.py"
$WorkerPackageDirName = "tts_local"
$SitePackagesDirName = "site-packages"
$NoticeFileName = "NOTICE.txt"

# 白名单＝worker 运行期真正 import 到的 14 个包（版本以 requirements-3.12.lock 为准）。
# ImportName＝site-packages 下的目录名（或单文件）；DistName＝METADATA 里的分发名；
# License＝NOTICE 用（来源见方案 §4.2，逐 wheel METADATA 实读）。
$WorkerPackages = @(
    [pscustomobject]@{ ImportName = "fastapi"; DistName = "fastapi"; License = "MIT" },
    [pscustomobject]@{ ImportName = "starlette"; DistName = "starlette"; License = "BSD-3-Clause" },
    [pscustomobject]@{ ImportName = "pydantic"; DistName = "pydantic"; License = "MIT" },
    [pscustomobject]@{ ImportName = "pydantic_core"; DistName = "pydantic_core"; License = "MIT" },
    [pscustomobject]@{ ImportName = "anyio"; DistName = "anyio"; License = "MIT" },
    [pscustomobject]@{ ImportName = "h11"; DistName = "h11"; License = "MIT" },
    [pscustomobject]@{ ImportName = "click"; DistName = "click"; License = "BSD-3-Clause" },
    [pscustomobject]@{ ImportName = "uvicorn"; DistName = "uvicorn"; License = "BSD-3-Clause" },
    [pscustomobject]@{ ImportName = "idna"; DistName = "idna"; License = "BSD-3-Clause" },
    [pscustomobject]@{ ImportName = "annotated_doc"; DistName = "annotated-doc"; License = "MIT" },
    [pscustomobject]@{ ImportName = "annotated_types"; DistName = "annotated-types"; License = "MIT" },
    [pscustomobject]@{ ImportName = "typing_inspection"; DistName = "typing-inspection"; License = "MIT" },
    [pscustomobject]@{ ImportName = "opentelemetry"; DistName = "opentelemetry-api"; License = "Apache-2.0" },
    [pscustomobject]@{ ImportName = "typing_extensions.py"; DistName = "typing_extensions"; License = "PSF-2.0" }
)

# ---------------------------------------------------------------- 助手

function Write-Step([string]$Text) { Write-Host "==> $Text" }

function Assert-PathExists([string]$Path, [string]$What) {
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "$What 不存在：$Path"
    }
}

function Assert-AbsolutePath([string]$Path, [string]$ParameterName) {
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "$ParameterName 不能为空"
    }
    # PS 5.1 的 .NET 没有 IsPathFullyQualified：IsPathRooted + 挡盘符相对路径（C:foo）。
    $IsDriveRelative = $Path -match '^[A-Za-z]:(?![\\/])'
    if (-not [System.IO.Path]::IsPathRooted($Path) -or $IsDriveRelative) {
        throw "$ParameterName 必须是完整绝对路径：$Path"
    }
}

# 排除字节码缓存：构建机路径会烘进 .pyc，且体积白增。拷贝后与导入烟测后各清一次
# （烟测会 import，默认会往 site-packages/tts_local 写 __pycache__）。
function Remove-WorkerBytecodeCache([string]$RootDir) {
    $cacheDirs = @(Get-ChildItem -LiteralPath $RootDir -Recurse -Directory -Filter "__pycache__" -Force)
    foreach ($cacheDir in $cacheDirs) {
        Remove-Item -LiteralPath $cacheDir.FullName -Recurse -Force
    }
    $pycFiles = @(Get-ChildItem -LiteralPath $RootDir -Recurse -File -Filter "*.pyc" -Force)
    foreach ($pycFile in $pycFiles) {
        Remove-Item -LiteralPath $pycFile.FullName -Force
    }
    $leftover = @(Get-ChildItem -LiteralPath $RootDir -Recurse -Force |
        Where-Object { $_.Name -eq "__pycache__" -or $_.Extension -eq ".pyc" })
    if ($leftover.Count -gt 0) {
        throw "staging 里仍有 __pycache__/*.pyc（$($leftover.Count) 项）：$RootDir"
    }
}

function ConvertTo-NormalizedPackageName([string]$Name) {
    return $Name.ToLowerInvariant().Replace("_", "-").Replace(".", "-")
}

function Read-LockedVersions([string]$Path) {
    Assert-PathExists $Path "3.12 依赖锁文件（requirements-3.12.lock）"
    $versions = @{}
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        if ($line -match '^\s*([A-Za-z0-9_.-]+)\s*==\s*([^\s#]+)') {
            $versions[(ConvertTo-NormalizedPackageName $Matches[1])] = $Matches[2]
        }
    }
    if ($versions.Count -eq 0) {
        throw "依赖锁文件里没有解析到任何 pin：$Path"
    }
    return $versions
}

function Get-DistInfoDirectory([string]$SitePackagesPath, [string]$DistName) {
    $distPrefix = $DistName.Replace("-", "_")
    $matches = @(Get-ChildItem -LiteralPath $SitePackagesPath -Directory |
        Where-Object { $_.Name -like "$distPrefix-*.dist-info" })
    if ($matches.Count -ne 1) {
        throw ("site-packages 里 $DistName 的 dist-info 不是唯一一份（找到 $($matches.Count) 个）：" +
               "$SitePackagesPath")
    }
    return $matches[0]
}

function Get-DistInfoVersion([string]$DistInfoPath) {
    $metadataPath = Join-Path $DistInfoPath "METADATA"
    Assert-PathExists $metadataPath "依赖元数据（METADATA）"
    $versionLine = Get-Content -LiteralPath $metadataPath -Encoding UTF8 -TotalCount 80 |
        Where-Object { $_ -match '^Version:\s*(.+)$' } | Select-Object -First 1
    if ($null -eq $versionLine) {
        throw "METADATA 里找不到 Version：$metadataPath"
    }
    $null = $versionLine -match '^Version:\s*(.+)$'
    return $Matches[1].Trim()
}

# ---------------------------------------------------------------- 主流程

function Invoke-BuildLocalWorker {
    if ([string]::IsNullOrWhiteSpace($OutDir)) {
        $OutDir = Join-Path $PackagingDir "local-worker-staging"
    }
    $OutDir = [System.IO.Path]::GetFullPath($OutDir)
    Assert-AbsolutePath $PythonRuntimeDir "-PythonRuntimeDir"
    Assert-AbsolutePath $SitePackagesDir "-SitePackagesDir"
    Assert-AbsolutePath $OutDir "-OutDir"

    # 防御：生成目录会被整目录清掉，绝不允许指到仓库根（=项目根）/打包脚本自己的目录。
    # 旧表里的 $RepoRoot（仓库父目录）随「项目根＝仓库根」不再需要：它不是本仓内容，
    # 而仓库根本身由 $ProjectRoot 覆盖，保护语义不放松。
    foreach ($protectedDir in @($ProjectRoot, $PackagingDir)) {
        if ($OutDir.TrimEnd('\', '/') -eq ([System.IO.Path]::GetFullPath($protectedDir)).TrimEnd('\', '/')) {
            throw "拒绝把 -OutDir 指向受保护目录：$OutDir"
        }
    }

    $workersEntrySource = Join-Path $WorkersSourceDir $WorkerPackageDirName
    $serverSource = Join-Path $workersEntrySource $WorkerEntryFileName
    $pathsSource = Join-Path $WorkersSourceDir $WorkerPathsFileName
    Assert-PathExists $WorkersSourceDir "worker 源目录（仓库根 workers）"
    Assert-PathExists $serverSource "TTS worker 源（workers\tts_local\server.py）"
    Assert-PathExists $pathsSource "共享路径边界（workers\local_worker_paths.py）"
    Assert-PathExists $SitePackagesDir "3.12 依赖源目录（-SitePackagesDir）"

    $pythonExe = Join-Path $PythonRuntimeDir "python.exe"
    Assert-PathExists $pythonExe "用于导入烟测的 python.exe（-PythonRuntimeDir）"
    $versionText = (& $pythonExe -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $versionText -notmatch '^3\.12\.\d+$') {
        throw "导入烟测用的解释器必须是 CPython 3.12（读到 '$versionText'）：$pythonExe"
    }

    $lockedVersions = Read-LockedVersions $LockPath

    Write-Step "校验白名单依赖（版本以 requirements-3.12.lock 为准）"
    $resolvedPackages = @()
    foreach ($package in $WorkerPackages) {
        $lockKey = ConvertTo-NormalizedPackageName $package.DistName
        if (-not $lockedVersions.ContainsKey($lockKey)) {
            throw "requirements-3.12.lock 里没有 $($package.DistName) 的 pin（依赖清单漂了）"
        }
        $sourceEntry = Join-Path $SitePackagesDir $package.ImportName
        Assert-PathExists $sourceEntry "依赖 $($package.DistName)（$($package.ImportName)）"
        $distInfo = Get-DistInfoDirectory $SitePackagesDir $package.DistName
        $installedVersion = Get-DistInfoVersion $distInfo.FullName
        $lockedVersion = $lockedVersions[$lockKey]
        if ($installedVersion -ne $lockedVersion) {
            throw ("依赖版本与 requirements-3.12.lock 不符：$($package.DistName) " +
                   "installed=$installedVersion locked=$lockedVersion（$($distInfo.FullName)）")
        }
        $resolvedPackages += [pscustomobject]@{
            Package = $package
            Version = $installedVersion
            DistInfo = $distInfo.FullName
        }
        Write-Host "    $($package.DistName) $installedVersion（$($package.License)）"
    }

    Write-Step "清理并创建 staging：$OutDir"
    if (Test-Path -LiteralPath $OutDir) {
        Remove-Item -LiteralPath $OutDir -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
    $sitePackagesOut = Join-Path $OutDir $SitePackagesDirName
    $ttsLocalOut = Join-Path $OutDir $WorkerPackageDirName
    New-Item -ItemType Directory -Force -Path $sitePackagesOut | Out-Null
    New-Item -ItemType Directory -Force -Path $ttsLocalOut | Out-Null

    Write-Step "复制 worker 源（不改源码）"
    Copy-Item -LiteralPath $pathsSource -Destination (Join-Path $OutDir $WorkerPathsFileName) -Force
    Copy-Item -LiteralPath $serverSource -Destination (Join-Path $ttsLocalOut $WorkerEntryFileName) -Force
    Write-Host "    $WorkerPathsFileName / $WorkerPackageDirName\$WorkerEntryFileName"

    Write-Step "复制 3.12 依赖白名单 -> site-packages"
    foreach ($resolved in $resolvedPackages) {
        $importName = $resolved.Package.ImportName
        $sourceEntry = Join-Path $SitePackagesDir $importName
        $targetEntry = Join-Path $sitePackagesOut $importName
        if (Test-Path -LiteralPath $sourceEntry -PathType Container) {
            Copy-Item -LiteralPath $sourceEntry -Destination $sitePackagesOut -Recurse -Force
        } else {
            Copy-Item -LiteralPath $sourceEntry -Destination $targetEntry -Force
        }
        # dist-info 一并随包：许可证文本是再分发义务件。
        Copy-Item -LiteralPath $resolved.DistInfo -Destination $sitePackagesOut -Recurse -Force
    }

    Write-Step "排除 __pycache__ / *.pyc"
    Remove-WorkerBytecodeCache $OutDir

    # pydantic_core 是唯一带原生扩展的依赖：cp312-win_amd64 不在 = ABI/平台错。
    $nativeExtension = Join-Path (Join-Path $sitePackagesOut "pydantic_core") "_pydantic_core.cp312-win_amd64.pyd"
    Assert-PathExists $nativeExtension "pydantic_core 的 cp312 原生扩展"

    Write-Step "生成 NOTICE.txt（再分发义务）"
    $noticeLines = [System.Collections.Generic.List[string]]::new()
    $noticeLines.Add("Stardust Canvas —— 本地 TTS worker 第三方组件许可说明")
    $noticeLines.Add("生成时间: $((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))")
    $noticeLines.Add("worker 源: 仓库根 workers\tts_local\server.py / workers\local_worker_paths.py（本仓自有）")
    $noticeLines.Add("Python 运行时: CPython $versionText（PSF-2.0；随包 resources\python312\LICENSE.txt）")
    $noticeLines.Add("")
    $noticeLines.Add("依赖（版本以 packaging\requirements-3.12.lock 为准）：")
    foreach ($resolved in $resolvedPackages) {
        $noticeLines.Add("  $($resolved.Package.DistName) $($resolved.Version) — $($resolved.Package.License)")
    }
    $noticeLines.Add("")
    $noticeLines.Add("每个 *.dist-info 目录保留上游 METADATA / LICENSE 原文。")
    $noticeLines.Add("Windows SAPI / System.Speech 是 Windows OS 组件，不随包（不复制任何 DLL/voice）；")
    $noticeLines.Add("生成音频的使用条款按 Windows 许可执行。")
    $noticePath = Join-Path $OutDir $NoticeFileName
    [System.IO.File]::WriteAllText($noticePath, ($noticeLines -join [Environment]::NewLine), [System.Text.UTF8Encoding]::new($false))

    Write-Step "导入烟测（不监听端口；PYTHONPATH=staging）"
    $previousPythonPath = $env:PYTHONPATH
    $previousAllowedRoot = $env:LOCAL_WORKER_ALLOWED_ROOT
    $previousErrorAction = $ErrorActionPreference
    $previousDontWriteBytecode = $env:PYTHONDONTWRITEBYTECODE
    try {
        $env:PYTHONPATH = $sitePackagesOut
        # server.py 在导入期解析允许根；非法会让进程 exit 2，所以给绝对 %TEMP%。
        $env:LOCAL_WORKER_ALLOWED_ROOT = [System.IO.Path]::GetTempPath()
        # 烟测不写字节码（否则 import 会在 staging 里重新生成 __pycache__）。
        $env:PYTHONDONTWRITEBYTECODE = "1"
        # Why 临时放宽 ErrorActionPreference：PS 5.1 会把原生 stderr 包成 ErrorRecord，
        # 全局 Stop 会把 worker 的 INFO 日志当成终止错误（只留下日志、丢掉 stdout）。
        $ErrorActionPreference = 'Continue'
        $smokeCode = "import sys; sys.path.insert(0, sys.argv[1]); import server; print(server.app.title)"
        $smokeOutput = (& $pythonExe -c $smokeCode $ttsLocalOut 2>&1 | Out-String).Trim()
        $smokeExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorAction
        $env:PYTHONPATH = $previousPythonPath
        $env:LOCAL_WORKER_ALLOWED_ROOT = $previousAllowedRoot
        $env:PYTHONDONTWRITEBYTECODE = $previousDontWriteBytecode
    }
    # 双保险：即使环境变量被外部覆盖，烟测后也把缓存清掉再统计/交付。
    Remove-WorkerBytecodeCache $OutDir
    if ($smokeExitCode -ne 0) {
        throw "worker 导入烟测失败（exit $smokeExitCode）：$smokeOutput"
    }
    if ($smokeOutput -notmatch '(?m)^tts-local$') {
        throw "worker 导入烟测输出里没有 tts-local：$smokeOutput"
    }
    Write-Host "    导入成功：tts-local"

    $stagedFiles = @(Get-ChildItem -LiteralPath $OutDir -Recurse -File)
    $stagedBytes = ($stagedFiles | Measure-Object -Property Length -Sum).Sum
    $stagedSizeMib = [math]::Round($stagedBytes / 1MB, 2)
    $sitePackagesFiles = @(Get-ChildItem -LiteralPath $sitePackagesOut -Recurse -File)
    $sitePackagesSizeMib = [math]::Round((($sitePackagesFiles | Measure-Object -Property Length -Sum).Sum / 1MB), 2)
    $serverSha = (Get-FileHash -LiteralPath (Join-Path $ttsLocalOut $WorkerEntryFileName) -Algorithm SHA256).Hash.ToLower()
    $pathsSha = (Get-FileHash -LiteralPath (Join-Path $OutDir $WorkerPathsFileName) -Algorithm SHA256).Hash.ToLower()
    $noticeBytes = (Get-Item -LiteralPath $noticePath).Length

    Write-Host ""
    Write-Host "本地 TTS worker staging 完成：$OutDir"
    Write-Host "  worker: $WorkerPackageDirName\$WorkerEntryFileName sha256=$serverSha；$WorkerPathsFileName sha256=$pathsSha"
    Write-Host "  site-packages: $($sitePackagesFiles.Count) 文件 / $sitePackagesSizeMib MiB"
    Write-Host "  合计: $($stagedFiles.Count) 文件 / $stagedSizeMib MiB；NOTICE.txt $noticeBytes 字节"
}

try {
    Invoke-BuildLocalWorker
    exit 0
}
catch {
    Write-Host "build_local_worker.ps1 失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 2
}
