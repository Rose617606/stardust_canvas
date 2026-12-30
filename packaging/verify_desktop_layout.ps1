<#
  verify_desktop_layout.ps1 -- 可重复的「组装目录布局」断言。

  ## 它回答什么问题
  vpk 的 --packDir 是「已组装好的应用目录」。这个脚本只回答一件事：
  那份目录**该在的东西是不是都在**。缺一项就 exit 2（不静默放行）。

  ## 用法
      powershell -NoProfile -ExecutionPolicy Bypass -File packaging\verify_desktop_layout.ps1 -PackDir packaging\dist\StardustCanvas-win32-x64

  ## 判据来源
  * `main.js` 的打包态路径契约：`<resources>\backend\canvas-gateway.exe`、
    `<resources>\web`（R1 已提交件，`resolveBackendExeCandidates` / `resolveWebDistDir`）、
    `<resources>\python312\python.exe`（运行时管家建 ComfyUI venv 的基础解释器）。
  * `packaging/README.md`：launcher.dist 的随包件清单（两处 migrations、vendor/ffmpeg）。
  * Velopack 的 `--packDir` 语义：目录内容 = 安装后的 `current\`（准备包 §2）。
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$PackDir,
    # 合成布局用例没有真 CPython；真包/Gate A 必须默认跑烟测。
    [switch]$SkipPythonSmoke,
    # 合成布局用例只有占位依赖文件；真包必须默认跑 worker 导入烟测（P-240）。
    [switch]$SkipWorkerSmoke
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$PackDir = (Resolve-Path -LiteralPath $PackDir).Path
$Problems = [System.Collections.Generic.List[string]]::new()
$Checks = [System.Collections.Generic.List[string]]::new()

function Test-RequiredFile([string]$RelativePath) {
    $fullPath = Join-Path $PackDir $RelativePath
    if (Test-Path -LiteralPath $fullPath -PathType Leaf) {
        $item = Get-Item -LiteralPath $fullPath
        if ($item.Length -gt 0) {
            $Checks.Add("  OK   $RelativePath ($([math]::Round($item.Length / 1MB, 2)) MiB)")
            return
        }
        $Problems.Add("文件是空的: $RelativePath")
        $Checks.Add("  FAIL $RelativePath（空文件）")
        return
    }
    $Problems.Add("缺文件: $RelativePath")
    $Checks.Add("  FAIL $RelativePath（不存在）")
}

function Test-RequiredDirectory([string]$RelativePath) {
    $fullPath = Join-Path $PackDir $RelativePath
    if (Test-Path -LiteralPath $fullPath -PathType Container) {
        $Checks.Add("  OK   $RelativePath\")
        return
    }
    $Problems.Add("缺目录: $RelativePath")
    $Checks.Add("  FAIL $RelativePath\（不存在）")
}

# Why 不能只查文件存在：2026-10-24 P-217b 的随包 Python 目录齐全，
# 但 import hashlib 就 0xC0000005（libcrypto/libssl 只在 DLLs\），
# 首启建 venv/pip 时才炸。这里让解释器自己回答 hashlib 和 venv/pip。
function Test-PythonRuntimeSmoke([string]$RelativePythonExe) {
    $pythonExe = Join-Path $PackDir $RelativePythonExe
    $hashOutput = (& $pythonExe -c "import hashlib, ssl; print(hashlib.sha256(b'x').hexdigest())" 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) {
        $Problems.Add("随包 Python hashlib/ssl 烟测失败（exit $LASTEXITCODE）：$RelativePythonExe；输出：$hashOutput")
        $Checks.Add("  FAIL $RelativePythonExe smoke（hashlib/ssl）")
        return
    }
    $smokeVenv = Join-Path ([System.IO.Path]::GetTempPath()) ("stardust-layout-smoke-" + [guid]::NewGuid().ToString("N"))
    try {
        $venvOutput = (& $pythonExe -m venv $smokeVenv 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) {
            $Problems.Add("随包 Python 建 venv 烟测失败（exit $LASTEXITCODE）：$RelativePythonExe；输出：$venvOutput")
            $Checks.Add("  FAIL $RelativePythonExe smoke（venv）")
            return
        }
        $smokePython = Join-Path (Join-Path $smokeVenv "Scripts") "python.exe"
        $pipOutput = (& $smokePython -m pip --version 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) {
            $Problems.Add("随包 Python 的 venv pip 烟测失败（exit $LASTEXITCODE）：$RelativePythonExe；输出：$pipOutput")
            $Checks.Add("  FAIL $RelativePythonExe smoke（venv pip）")
            return
        }
        $Checks.Add("  OK   $RelativePythonExe smoke（hashlib + venv + pip）")
    }
    finally {
        if (Test-Path -LiteralPath $smokeVenv) {
            Remove-Item -LiteralPath $smokeVenv -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

# 本地 TTS worker（P-240 A1）的导入烟测：用**随包 python312**（自身不带依赖）
# ＋ PYTHONPATH=resources\workers\site-packages；能一次抓住缺依赖/ABI 错/
# 导入期路径闸失败（LOCAL_WORKER_ALLOWED_ROOT 必须是绝对路径）。
# Why 不开端口：烟测只 import server 并读 app.title；监听交给 Electron 拉起时做。
function Test-TtsWorkerSmoke([string]$RelativePythonExe) {
    $pythonExe = Join-Path $PackDir $RelativePythonExe
    if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
        # 缺解释器已由 Test-RequiredFile 点名；这里不再叠一条、也不去执行不存在的命令。
        $Checks.Add("  SKIP resources\workers 导入烟测（缺 $RelativePythonExe）")
        return
    }
    $workerRoot = Join-Path $PackDir "resources\workers"
    $sitePackages = Join-Path $workerRoot "site-packages"
    $workerScriptDir = Join-Path $workerRoot "tts_local"
    $previousPythonPath = $env:PYTHONPATH
    $previousAllowedRoot = $env:LOCAL_WORKER_ALLOWED_ROOT
    $previousDontWriteBytecode = $env:PYTHONDONTWRITEBYTECODE
    $previousErrorAction = $ErrorActionPreference
    try {
        $env:PYTHONPATH = $sitePackages
        $env:LOCAL_WORKER_ALLOWED_ROOT = [System.IO.Path]::GetTempPath()
        # 不写字节码：布局断言是只读检查，不该在安装目录里生成 __pycache__。
        $env:PYTHONDONTWRITEBYTECODE = "1"
        # PS 5.1 会把原生 stderr 包成 ErrorRecord；全局 Stop 会把 worker 的 INFO
        # 日志当终止错误（只留下日志、丢掉 stdout）。
        $ErrorActionPreference = 'Continue'
        $smokeCode = "import sys; sys.path.insert(0, sys.argv[1]); import server; print(server.app.title)"
        $output = (& $pythonExe -c $smokeCode $workerScriptDir 2>&1 | Out-String).Trim()
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorAction
        $env:PYTHONPATH = $previousPythonPath
        $env:LOCAL_WORKER_ALLOWED_ROOT = $previousAllowedRoot
        $env:PYTHONDONTWRITEBYTECODE = $previousDontWriteBytecode
    }
    if ($exitCode -ne 0 -or $output -notmatch '(?m)^tts-local$') {
        $Problems.Add("本地 TTS worker 导入烟测失败（exit $exitCode）：$RelativePythonExe；输出：$output")
        $Checks.Add("  FAIL resources\workers 导入烟测（tts-local）")
        return
    }
    $Checks.Add("  OK   resources\workers 导入烟测（tts-local）")
}

# worker staging 不允许带字节码缓存（构建机路径会烘进 .pyc；也不该往安装目录写东西）。
function Test-NoPythonBytecode([string]$RelativePath) {
    $fullPath = Join-Path $PackDir $RelativePath
    $leftovers = @()
    if (Test-Path -LiteralPath $fullPath -PathType Container) {
        $leftovers = @(Get-ChildItem -LiteralPath $fullPath -Recurse -Force |
            Where-Object { $_.Name -eq "__pycache__" -or $_.Extension -eq ".pyc" })
    }
    if ($leftovers.Count -eq 0) {
        $Checks.Add("  OK   $RelativePath 无 __pycache__/*.pyc")
        return
    }
    $Problems.Add("$RelativePath 含字节码缓存 $($leftovers.Count) 项（构建应排除 __pycache__/*.pyc）")
    $Checks.Add("  FAIL $RelativePath 含 __pycache__/*.pyc（$($leftovers.Count) 项）")
}

# 大文件的判据不是「存在且非空」：半截拷贝在客户机上会变成「spawn 后永远不 healthy」，
# 所以钉一个最小字节数（随箱 opencode 用 1 MB，与 desktop/backend.js 的
# OPENCODE_MIN_BINARY_BYTES 同阈值）。
function Test-MinimumFileSize([string]$RelativePath, [long]$MinimumBytes, [string]$Label) {
    $fullPath = Join-Path $PackDir $RelativePath
    if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
        $Problems.Add("缺文件: $RelativePath")
        $Checks.Add("  FAIL $RelativePath（不存在）")
        return
    }
    $item = Get-Item -LiteralPath $fullPath
    if ($item.Length -ge $MinimumBytes) {
        $Checks.Add("  OK   $RelativePath ($([math]::Round($item.Length / 1MB, 2)) MiB)")
        return
    }
    $Problems.Add("$Label 体积异常: $RelativePath（$($item.Length) 字节，至少 $MinimumBytes）")
    $Checks.Add("  FAIL $RelativePath（$($item.Length) 字节 < $MinimumBytes）")
}

function Test-SqlMigrations([string]$RelativePath, [string]$Label) {
    $fullPath = Join-Path $PackDir $RelativePath
    $count = 0
    if (Test-Path -LiteralPath $fullPath -PathType Container) {
        $count = @(Get-ChildItem -LiteralPath $fullPath -Filter *.sql -File -ErrorAction SilentlyContinue).Count
    }
    if ($count -gt 0) {
        $Checks.Add("  OK   $RelativePath ($count 个 .sql)")
        return
    }
    $Problems.Add("$Label 迁移缺失或为空: $RelativePath")
    $Checks.Add("  FAIL $RelativePath（0 个 .sql）")
}

# JSON 配置件的判据不是「存在」而是「能被运行时解析」：坏 JSON 装进包后
# 只会在客户机上以 manifest-missing/invalid-manifest 炸，打包期必须提前响。
function Test-RequiredJsonFile([string]$RelativePath) {
    $fullPath = Join-Path $PackDir $RelativePath
    if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
        $Problems.Add("缺文件: $RelativePath")
        $Checks.Add("  FAIL $RelativePath（不存在）")
        return
    }
    $item = Get-Item -LiteralPath $fullPath
    if ($item.Length -le 0) {
        $Problems.Add("文件是空的: $RelativePath")
        $Checks.Add("  FAIL $RelativePath（空文件）")
        return
    }
    try {
        $null = Get-Content -LiteralPath $fullPath -Encoding UTF8 -Raw | ConvertFrom-Json
    } catch {
        $Problems.Add("JSON 解析失败: $RelativePath（$($_.Exception.Message)）")
        $Checks.Add("  FAIL $RelativePath（JSON 不可解析）")
        return
    }
    $Checks.Add("  OK   $RelativePath ($($item.Length) 字节，JSON 可解析)")
}

# 产品 agent 配置（P-226）的判据不是「存在」而是「关键键对」：default_agent 必须指向
# primary 的 media-agent、内置 build/plan/explore/general 必须禁用、tools 必须用
# "*": false（opencode 的工具表是**合并**不是替换，少写通配符会漏开）。
# 这些键任意一条错，客户机上的模型身份就会退回内置 agent 或工具失守。
#
# Why 用 PSObject.Properties 取键：本脚本开了 StrictMode，直接访问不存在的属性会抛
# PropertyNotFoundException——坏配置会变成一句看不懂的 PowerShell 错误，而不是我们
# 想给的「哪个键不对」。
function Get-JsonPropertyOrNull($Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Test-OpenCodeAssistantConfig([string]$RelativePath) {
    $fullPath = Join-Path $PackDir $RelativePath
    if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
        $Problems.Add("缺文件: $RelativePath")
        $Checks.Add("  FAIL $RelativePath（不存在）")
        return
    }
    $item = Get-Item -LiteralPath $fullPath
    if ($item.Length -le 0) {
        $Problems.Add("文件是空的: $RelativePath")
        $Checks.Add("  FAIL $RelativePath（空文件）")
        return
    }
    try {
        $config = Get-Content -LiteralPath $fullPath -Encoding UTF8 -Raw | ConvertFrom-Json
    } catch {
        $Problems.Add("JSON 解析失败: $RelativePath（$($_.Exception.Message)）")
        $Checks.Add("  FAIL $RelativePath（JSON 不可解析）")
        return
    }

    $issues = [System.Collections.Generic.List[string]]::new()
    $agentName = [string](Get-JsonPropertyOrNull $config "default_agent")
    if ([string]::IsNullOrWhiteSpace($agentName)) {
        $issues.Add("default_agent 缺失")
    } elseif ($agentName -ne "media-agent") {
        $issues.Add("default_agent 必须是 media-agent（实际 $agentName）")
    }
    $agentTable = Get-JsonPropertyOrNull $config "agent"
    foreach ($builtin in @("build", "plan", "explore", "general")) {
        $entry = Get-JsonPropertyOrNull $agentTable $builtin
        if ($null -eq $entry -or (Get-JsonPropertyOrNull $entry "disable") -ne $true) {
            $issues.Add("$builtin 未禁用")
        }
    }
    $mediaAgent = Get-JsonPropertyOrNull $agentTable "media-agent"
    if ($null -eq $mediaAgent -or [string](Get-JsonPropertyOrNull $mediaAgent "mode") -ne "primary") {
        $issues.Add("media-agent 缺失或不是 primary")
    }
    $tools = Get-JsonPropertyOrNull $mediaAgent "tools"
    if ($null -eq $tools -or (Get-JsonPropertyOrNull $tools "*") -ne $false) {
        $issues.Add("tools['*'] 不是 false（内置工具会漏开）")
    }
    # P-226 Stage 2：静态件**不许**写 mcp。MCP 命令要指向客户机上的 canvas-gateway.exe、
    # 地址要取本次网关端口，由桌面壳运行时派生（<dataDir>\opencode-runtime.json，
    # `main.js::buildOpenCodeRuntimeConfig`）。静态件里出现 mcp 通常意味着打包机的
    # 绝对路径被带进客户机——那台机器起不来，或者连到别人的画布。
    if ($null -ne (Get-JsonPropertyOrNull $config "mcp")) {
        $issues.Add("mcp 不许出现在静态件（由运行时派生，见 main.js::buildOpenCodeRuntimeConfig）")
    }

    if ($issues.Count -gt 0) {
        $Problems.Add("产品 agent 配置关键键不符: $RelativePath（$($issues -join '；')）")
        $Checks.Add("  FAIL $RelativePath（$($issues -join '；')）")
        return
    }
    $Checks.Add("  OK   $RelativePath ($($item.Length) 字节，JSON 可解析，关键键全绿)")
}

# 内部候选：resources\runtime-bundle 里若有 tar，必须与清单的 bundle.file/sizeBytes/sha256
# 对上。没有 tar 的 CDN 路径不增加检查（原 62 项不变）。
function Test-RuntimeBundleLocalArchive {
    $bundleRoot = Join-Path $PackDir "resources\runtime-bundle"
    if (-not (Test-Path -LiteralPath $bundleRoot -PathType Container)) {
        return
    }
    $archives = @(Get-ChildItem -LiteralPath $bundleRoot -Filter *.tar.gz -File -ErrorAction SilentlyContinue)
    if ($archives.Count -eq 0) {
        return
    }
    if ($archives.Count -gt 1) {
        $Problems.Add("resources\runtime-bundle 下有多个 tar，无法判定随包候选：$($archives.Name -join ', ')")
        $Checks.Add("  FAIL resources\runtime-bundle\*.tar.gz（多个 tar）")
        return
    }
    $archive = $archives[0]
    $manifestPath = Join-Path $bundleRoot "backend-bundle.json"
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
        $Problems.Add("有随包 tar 但缺清单: resources\runtime-bundle\backend-bundle.json")
        $Checks.Add("  FAIL resources\runtime-bundle\$($archive.Name)（缺清单）")
        return
    }
    try {
        $manifest = Get-Content -LiteralPath $manifestPath -Encoding UTF8 -Raw | ConvertFrom-Json
    } catch {
        $Problems.Add("随包运行时清单不是合法 JSON：$($_.Exception.Message)")
        $Checks.Add("  FAIL resources\runtime-bundle\$($archive.Name)（清单不可解析）")
        return
    }
    $targetsProperty = $manifest.PSObject.Properties['targets']
    if ($null -eq $targetsProperty -or $null -eq $targetsProperty.Value) {
        $Problems.Add("随包运行时清单缺 targets")
        $Checks.Add("  FAIL resources\runtime-bundle\$($archive.Name)（清单缺 targets）")
        return
    }
    $matchedBundle = $null
    foreach ($targetProperty in $targetsProperty.Value.PSObject.Properties) {
        $bundleProperty = $targetProperty.Value.PSObject.Properties['bundle']
        if ($null -eq $bundleProperty -or $null -eq $bundleProperty.Value) {
            continue
        }
        $fileProperty = $bundleProperty.Value.PSObject.Properties['file']
        if ($null -ne $fileProperty -and [string]$fileProperty.Value -eq $archive.Name) {
            $matchedBundle = $bundleProperty.Value
            break
        }
    }
    if ($null -eq $matchedBundle) {
        $Problems.Add("随包 tar 未被清单引用：$($archive.Name)")
        $Checks.Add("  FAIL resources\runtime-bundle\$($archive.Name)（清单未引用）")
        return
    }
    $sizeProperty = $matchedBundle.PSObject.Properties['sizeBytes']
    $shaProperty = $matchedBundle.PSObject.Properties['sha256']
    if ($null -eq $sizeProperty -or $null -eq $shaProperty) {
        $Problems.Add("随包 tar 的清单条目缺 sizeBytes/sha256：$($archive.Name)")
        $Checks.Add("  FAIL resources\runtime-bundle\$($archive.Name)（清单字段缺失）")
        return
    }
    $actualSize = $archive.Length
    if ([long]$sizeProperty.Value -ne $actualSize) {
        $Problems.Add("随包 tar 字节数与清单不符：$($archive.Name)（清单 $([long]$sizeProperty.Value)，实际 $actualSize）")
        $Checks.Add("  FAIL resources\runtime-bundle\$($archive.Name)（字节数不符）")
        return
    }
    $actualSha = (Get-FileHash -LiteralPath $archive.FullName -Algorithm SHA256).Hash.ToLower()
    if ([string]$shaProperty.Value -ne $actualSha) {
        $Problems.Add("随包 tar sha256 与清单不符：$($archive.Name)（清单 $($shaProperty.Value)，实际 $actualSha）")
        $Checks.Add("  FAIL resources\runtime-bundle\$($archive.Name)（sha256 不符）")
        return
    }
    $Checks.Add("  OK   resources\runtime-bundle\$($archive.Name)（$actualSize 字节，sha256 与清单一致）")
}

Write-Host "==> 布局断言：$PackDir"

# 主 exe（vpk --mainExe 必须与根下这个文件名逐字一致）
Test-RequiredFile "StardustCanvas.exe"

# Electron 运行时（抽查三个能决定「能不能起」的件）
Test-RequiredFile "resources.pak"
Test-RequiredFile "icudtl.dat"
Test-RequiredDirectory "locales"

# 桌面壳代码（vpk 不负责放这些；这是组装步骤的产物）
Test-RequiredFile "resources\app\main.js"
Test-RequiredFile "resources\app\backend.js"
Test-RequiredFile "resources\app\preload.js"
Test-RequiredFile "resources\app\credentialVault.js"
Test-RequiredFile "resources\app\package.json"
# 窗口图标（2026-10-28 logo 换新）：main.js 的 BrowserWindow icon 打包态寻址落点。
Test-RequiredFile "resources\app\icons\stardust.ico"

# 更新链的运行时依赖（压缩归档未开 ⇒ 直接从目录加载；原生模块必须可被 require）
Test-RequiredFile "resources\app\node_modules\velopack\package.json"
Test-RequiredFile "resources\app\node_modules\velopack\lib\index.js"
Test-RequiredFile "resources\app\node_modules\velopack\lib\native\velopack_nodeffi_win_x64_msvc.node"
Test-RequiredFile "resources\app\node_modules\@neon-rs\load\dist\index.js"

# 后端（R1 的打包态契约：<resources>\backend\canvas-gateway.exe）
Test-RequiredFile "resources\backend\canvas-gateway.exe"
Test-SqlMigrations "resources\backend\canvas\vault_store\migrations" "vault_store"
Test-SqlMigrations "resources\backend\canvas\asset_center\migrations" "asset_center"
Test-RequiredFile "resources\backend\vendor\ffmpeg\ffmpeg.exe"
Test-RequiredFile "resources\backend\vendor\ffmpeg\ffprobe.exe"

# 随包 CPython（运行时管家建 ComfyUI venv 的基座；干净机没有系统 Python）
Test-RequiredFile "resources\python312\python.exe"
Test-RequiredDirectory "resources\python312\DLLs"
Test-RequiredDirectory "resources\python312\include"
Test-RequiredDirectory "resources\python312\libs"
Test-RequiredFile "resources\python312\Lib\venv\__init__.py"
Test-RequiredFile "resources\python312\Lib\ensurepip\__init__.py"
Test-RequiredDirectory "resources\python312\Lib\ensurepip\_bundled"
Test-RequiredFile "resources\python312\LICENSE.txt"
# Why 两个 OpenSSL DLL 必须在解释器根：只在 DLLs\ 时 _hashlib.pyd 会 0xC0000005。
Test-RequiredFile "resources\python312\libcrypto-3.dll"
Test-RequiredFile "resources\python312\libssl-3.dll"
if ($SkipPythonSmoke) {
    $Checks.Add("  SKIP resources\python312 Python smoke（-SkipPythonSmoke）")
} else {
    Test-PythonRuntimeSmoke "resources\python312\python.exe"
}

# 前端（R1 的打包态契约：<resources>\web）
Test-RequiredFile "resources\web\index.html"
Test-RequiredDirectory "resources\web\assets"
# favicon（2026-10-28 logo 换新）：index.html 的两条 link 指向这两个文件；它们由
# `Copy-DirectoryContents $WebDistDir` 随前端整体拷入，缺一个就是浏览器 404/旧图标。
Test-RequiredFile "resources\web\favicon.svg"
Test-RequiredFile "resources\web\favicon.ico"

# 随箱 opencode（脑）：desktop\backend.js 的 resolveOpenCodeBinaryCandidates 在打包态
# 找 <resources>\opencode\opencode.exe；rg.exe 与它同目录（PATH 前置，避免运行期下载）；
# NOTICE.txt 是 opencode(MIT)+ripgrep(MIT/Unlicense) 的再分发义务件；
# assistant.json 是产品 agent 配置（P-226：身份/工具边界），由 main.js 以 OPENCODE_CONFIG 指向。
Test-MinimumFileSize "resources\opencode\opencode.exe" 1MB "随箱 opencode 二进制"
Test-RequiredFile "resources\opencode\rg.exe"
Test-RequiredFile "resources\opencode\NOTICE.txt"
# 产品 agent 配置（P-226）：desktop\main.js 打包态以 OPENCODE_CONFIG 指向它；
# 缺失/坏 JSON/关键键不对都必须拒绝出包（否则客户端退回内置 agent）。
Test-OpenCodeAssistantConfig "resources\opencode\assistant.json"

# 本地 TTS worker（P-240 A1）：desktop\backend.js 的 resolveTtsWorkerCandidates 在
# 打包态找 <resources>\workers\tts_local\server.py，PYTHONPATH 指
# <resources>\workers\site-packages，解释器复用 <resources>\python312\python.exe。
# 缺任意一件 ⇒ /api/speech/voices 503（网关连不上 7862）。
Test-RequiredFile "resources\workers\local_worker_paths.py"
Test-RequiredFile "resources\workers\tts_local\server.py"
Test-RequiredFile "resources\workers\NOTICE.txt"
Test-RequiredDirectory "resources\workers\site-packages"
foreach ($WorkerDependencyDir in @(
    "fastapi", "starlette", "pydantic", "pydantic_core", "anyio", "h11",
    "click", "uvicorn", "idna", "annotated_doc", "annotated_types",
    "typing_inspection", "opentelemetry"
)) {
    Test-RequiredDirectory "resources\workers\site-packages\$WorkerDependencyDir"
}
Test-RequiredFile "resources\workers\site-packages\typing_extensions.py"
# 唯一的原生扩展：cp312-win_amd64 不在 = ABI/平台错（装到客户机 import 才炸）。
Test-RequiredFile "resources\workers\site-packages\pydantic_core\_pydantic_core.cp312-win_amd64.pyd"
Test-NoPythonBytecode "resources\workers"
if ($SkipWorkerSmoke) {
    $Checks.Add("  SKIP resources\workers 导入烟测（-SkipWorkerSmoke）")
} else {
    Test-TtsWorkerSmoke "resources\python312\python.exe"
}

# 模型包清单（清单随包、权重不随包）。
# Why 路径是 <resources>\model-packs：后端 exe 在 <resources>\backend，向上两级。
Test-RequiredJsonFile "resources\model-packs\starter.json"

# 运行时清单 + 本地工作流（首启由 desktop\main.js 复制到
# <STARDUST_DATA_DIR>\comfyui\backend-bundle.json 与 <STARDUST_DATA_DIR>\comfyui-workflows\；
# 读侧优先级＝参数 root → env COMFYUI_WORKFLOW_DIR → env STARDUST_DATA_DIR → 默认
# comfyui-workflows，未设 STARDUST_DATA_DIR 时回落 CWD 相对默认）。
# 只钉 653P 验收项（h3_lipsync / qwen_image_edit）；qwen_image_outpaint 随包但非验收。
Test-RequiredJsonFile "resources\runtime-bundle\backend-bundle.json"
# P-474：云工作流统一注册表随包（desktop\main.js 首启复制到
# <STARDUST_DATA_DIR>\comfyui\workflow-registry.seed.json；缺它 ⇒ 打包应用只剩本地轨）。
Test-RequiredJsonFile "resources\runtime-bundle\workflow-registry.json"
Test-RequiredDirectory "resources\runtime-bundle\comfyui-workflows"
Test-RequiredJsonFile "resources\runtime-bundle\comfyui-workflows\h3_lipsync.json"
Test-RequiredJsonFile "resources\runtime-bundle\comfyui-workflows\h3_lipsync.manifest.json"
Test-RequiredJsonFile "resources\runtime-bundle\comfyui-workflows\qwen_image_edit.json"
Test-RequiredJsonFile "resources\runtime-bundle\comfyui-workflows\qwen_image_edit.manifest.json"
# E96：FlashVSR 权重与节点是两类输入；节点代码与 Apache-2.0 许可必须随包。
Test-RequiredFile "resources\runtime-bundle\custom_nodes\ComfyUI_FlashVSR\__init__.py"
Test-RequiredFile "resources\runtime-bundle\custom_nodes\ComfyUI_FlashVSR\FlashVSR_node.py"
Test-RequiredFile "resources\runtime-bundle\custom_nodes\ComfyUI_FlashVSR\LICENSE"
Test-RuntimeBundleLocalArchive

Write-Host ""
$Checks | ForEach-Object { Write-Host $_ }
Write-Host ""
if ($Problems.Count -gt 0) {
    Write-Host "布局断言失败（$($Problems.Count) 项）：" -ForegroundColor Red
    $Problems | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    exit 2
}
Write-Host "布局断言通过（$($Checks.Count) 项检查全绿）" -ForegroundColor Green
exit 0
