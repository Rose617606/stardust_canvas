<#
  build_desktop.ps1 -- 组装 Electron 应用目录（vpk 的 --packDir 输入）并调用 vpk pack。

  ## 它回答什么问题
  「把壳、Electron 运行时、后端 exe、前端 dist 装进一个目录，交给 Velopack 打安装包。」
  本脚本只做**确定性的拷贝与断言**；不碰源码、不跑测试、不安装。

  ## 用法
      powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_desktop.ps1
      powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_desktop.ps1 -SkipVpk   # 只组装 + 断言

  ## 产物
      packaging\dist\StardustCanvas-win32-x64\  ← vpk --packDir（安装后 current\ 的内容）
      packaging\dist\build-desktop-record.txt  ← 本次组装的读数（大小/sha/版本）
      packaging\releases\                      ← vpk pack 的产物（feed 根）

  ★ P-492 输出根：默认仍是 packaging\dist；若它拼上随包最深相对路径会超过传统
    MAX_PATH（260 含结尾空字符），组装前自动改用 <盘符>:\stardust-dist，并把**实际
    输出根**写进 build-desktop-record.txt。显式 -DistRoot 太长则拒打并给短根建议。

  ## 关键决定（Why）
  * **手工组装，不引 @electron/packager**：vpk 的输入就是「已组装目录」；R1 已把
    打包态路径契约（<resources>\backend、<resources>\web）钉死，手工拷贝的确定性最高，
    也避免新增打包依赖（准备包 §2.4）。
  * **resources\app 用目录、不用压缩归档**：velopack 的 `.node` 原生模块从压缩归档内加载
    需要 unpack 规则；首包选目录形态，少一条会静默失败的规则（准备包 §6.2-6）。
  * **版本单一源头 = desktop\package.json**：三处（desktop / web / pyproject）必须同值，
    不同值就拒打（准备包 §1）。
  * **web\dist 新鲜度**：dist 早于最新非测试前端源就拒打（与 build_backend.ps1 同口径），
    防止把几小时前的旧界面打进安装包。

  ★ 本脚本只读仓库源码；产物在「实际输出根」（默认 packaging\dist，超 MAX_PATH
    时自动改用 <盘符>:\stardust-dist，见构建记录）与 packaging\releases。
  ★ 不签名（证书未定）：产物是未签名冒烟包，对外发布前必须签。
#>
[CmdletBinding()]
param(
    # 组装目录与 feed 根的落点（相对本文件，不读 cwd）。
    # ★ 缺省值在 param 块之后补（见「路径解析」）：Windows PowerShell 5.1 在
    #   [CmdletBinding()] 下，param 默认表达式里的 `$PSScriptRoot` 为空（2026-10-22 实测），
    #   写在这里会直接参数绑定失败，脚本连第一行都跑不到。
    [string]$DistRoot = "",
    [string]$ReleasesDir = "",
    # 后端构建产物（build_backend.ps1 的缺省落点）。
    [string]$BackendDistDir = "$env:TEMP\canvas-packaging\out\launcher.dist",
    # 随包完整 CPython 3.12 目录（含 Lib\venv、Lib\ensurepip、DLLs、include、libs）。
    # Why 必须显式：干净机没有系统 Python，运行时管家建 ComfyUI venv 只能靠这份；
    # 不硬编码开发机路径。也可用环境变量 STARDUST_PYTHON_RUNTIME_DIR 给（参数优先）。
    [string]$PythonRuntimeDir = "",
    # 运行时清单（backend-bundle.json）＋本地工作流（comfyui-workflows）的源目录。
    # Why 外置：653P 内测清单指向公开 CDN、明写「不随安装包分发」，不进仓；
    # Gate A/内测构建显式传 E:\H3云端卡备份\测试产物-20261022\653P-data-pack。
    # 缺省 packaging\runtime-bundle 留给将来自有正式 bundle。
    [string]$RuntimeBundleDir = "",
    # 可选：内部候选运行时 tar（如 P-217b cu126）。给了就随包进 resources\runtime-bundle，
    # 首启由 desktop/main.js 把清单 URL 改写成该 tar 的 file:// 绝对路径。
    [string]$RuntimeBundleArchive = "",
    # 可选：加速件 requirements 文件；给了就必须在随包 tar 的
    # comfyui-backend/wheels/acceleration-requirements.txt 里逐字节相同（C7a 就位校验）。
    [string]$AccelerationRequirements = "",
    # 本地 TTS worker 的 staging 目录（build_local_worker.ps1 的产物）。
    # Why 外置：依赖必须从 **3.12 构建环境**的 site-packages 白名单复制；
    # 缺省 packaging\local-worker-staging，显式传可指向其他构建产物。
    [string]$LocalWorkerDir = "",
    # 只组装 + 布局断言，不调用 vpk（vpk 未装时也能跑前半段）。
    [switch]$SkipVpk,
    # 打包前清空 releases（首包/复现同版时用；日常发版**不要**清——delta 要上一版做基线）。
    [switch]$CleanReleases
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# 参数未给时读环境变量（参数优先；两条都为空会在下面显式拒打）。
$PythonRuntimeEnvVar = "STARDUST_PYTHON_RUNTIME_DIR"
if (-not $PythonRuntimeDir -and $env:STARDUST_PYTHON_RUNTIME_DIR) {
    $PythonRuntimeDir = $env:STARDUST_PYTHON_RUNTIME_DIR.Trim().Trim('"')
}

# ---------------------------------------------------------------- 常量（打包身份）
# ★ 升级身份三件（PackId/MainExeName/PackDirName）＝ stardust 口径（0.4 重写统一代号）；
#   用户可见的 PackTitle/PackAuthors 仍是品牌定稿值（安装器/快捷方式/Apps & Features 显示名）。
$PackId = "com.stardust.desktop"
$PackTitle = "Stardust Canvas"
$PackAuthors = "Stardust"
$Channel = "win"
$MainExeName = "StardustCanvas.exe"
# 窗口图标文件名（2026-10-28 logo 换新）：与 desktop\main.js 的
# WINDOW_ICON_FILE_NAME / WINDOW_ICON_DIR_NAME 同值（两处同值，改一处必须同改）。
$WindowIconFileName = "stardust.ico"
$WindowIconDirName = "icons"
$PackDirName = "StardustCanvas-win32-x64"
$AppDirName = "app"
$BackendDirName = "backend"
$WebDirName = "web"
$ElectronRuntimeDirName = "electron"
# 随箱脑（opencode）：源在 packaging\opencode\（二进制不入库，来源见其 README.md），
# 目标 <resources>\opencode\。两个文件名与 desktop\backend.js 的
# `OPENCODE_BINARY_NAME` / 随包 rg 口径同值；NOTICE.txt 是再分发义务件。
$OpenCodeDirName = "opencode"
$OpenCodeBinaryName = "opencode.exe"
$OpenCodeRipgrepName = "rg.exe"
$OpenCodeNoticeName = "NOTICE.txt"
# 产品 agent 配置（P-226）：opencode 的 default_agent / system prompt / 工具表。
# Why 源不在 packaging\opencode\：那个目录是**二进制**源（不入库），配置随源码走；
# 落点仍与 exe 同目录，`desktop\main.js` 打包态只认 <resources>\opencode\assistant.json。
$OpenCodeConfigName = "assistant.json"
$OpenCodeConfigSourceRelativeDir = "opencode"
# 随包 CPython 的稳定落点（`desktop/main.js` 的 `PACKAGED_PYTHON_DIR_NAME` 同值）。
$PythonRuntimeResourceDirName = "python312"
# 本地 TTS worker（P-240 A1）：`build_local_worker.ps1` 的 staging 原样复制到
# <resources>\workers\。文件名/目录名与 `desktop/backend.js` 的
# resolveTtsWorkerCandidates 同值；site-packages 是 PYTHONPATH 的落点。
$WorkersResourceDirName = "workers"
$WorkerPathsFileName = "local_worker_paths.py"
$WorkerPackageDirName = "tts_local"
$WorkerEntryFileName = "server.py"
$WorkerSitePackagesDirName = "site-packages"
$WorkerNoticeFileName = "NOTICE.txt"
$WorkerDependencyDirNames = @(
    "fastapi", "starlette", "pydantic", "pydantic_core", "anyio", "h11",
    "click", "uvicorn", "idna", "annotated_doc", "annotated_types",
    "typing_inspection", "opentelemetry"
)
# 模型包清单的相对落点（源在 packaging\ 下，目标在 <resources>\ 下同构）。
# Why 与运行时同构：`model_pack.py::default_manifest_path` 的打包态候选是
# `<resources>\model-packs\starter.json`（exe 在 resources\backend\，向上两级）。
$ModelPackManifestRelativePath = "model-packs\starter.json"
# 随包技能（P-357）：源在项目根的 bundled-skills\，目标 <resources>\skills。
# 与 `desktop\backend.js` 的 `PACKAGED_SKILLS_DIR_NAME` 同值（打包态 STARDUST_SKILLS_DIR
# 的缺省值）；用户显式设置 STARDUST_SKILLS_DIR 时后端仍以用户目录优先。
$BundledSkillsSourceDirName = "bundled-skills"
$BundledSkillsResourceDirName = "skills"
$BundledSkillNames = @("video-ffmpeg", "comfyui-local", "subtitle-timing")
# 运行时清单与本地工作流的随包落点（首启由 desktop\main.js 复制到网关读取位置）。
# `main.js` 的 RUNTIME_BUNDLE_DIR_NAME / COMFYUI_WORKFLOWS_DIR_NAME 同值。
$RuntimeBundleResourceDirName = "runtime-bundle"
$RuntimeBundleManifestName = "backend-bundle.json"
$RuntimeWorkflowsDirName = "comfyui-workflows"
$RuntimeCustomNodesDirName = "custom_nodes"
$FlashVsrNodeDirName = "ComfyUI_FlashVSR"
# P-474 统一注册表：构建期由 packaging\generate_workflow_registry.py 现生成到
# **组装产物**的 runtime-bundle 下（不写 -RuntimeBundleDir 源目录——那可能是用户的
# build-input）。★ 不能放进 comfyui-workflows/：WorkflowLibrary 会把每个 *.json
# 当工作流 load()，放进去整张清单抛错。
$WorkflowRegistryFileName = "workflow-registry.json"
$WorkflowRegistryGeneratorName = "generate_workflow_registry.py"
# B1：随包运行时 tar 的八闸校验器（build 期必须真调用；不只在仓里存在）。
$RuntimeBundleVerifierName = "verify_runtime_bundle.py"
# B3：H3 24G 内存补丁的包内验收脚本（build 期 ⑦d 必须真调用；忘跑 patch 不许出包）。
$H3MemoryPatchName = "patch_comfyui_h3_memory.py"
$CloudWorkflowRegistryExpectedRows = 19
# H3 四条是 P-474 的验收夹具（3 视频 ＋ 1 音频）。
$CloudWorkflowRegistryAcceptanceIds = @(
    "MiniMax-H3", "MiniMax-H3-Max", "MiniMax-H3-Max-Turbo", "MiniMax-H3 Audio"
)
# NVIDIA 运行时分档键（与 src\comfyui_backend\manifest.py::select_target 同值）：
# Blackwell（算力 ≥12.0，如 5090）选 cuda13，其余 NVIDIA 选 cuda12。
$NvidiaCuda12TargetName = "win32-x64-nvidia-cuda12"
$NvidiaCuda13TargetName = "win32-x64-nvidia-cuda13"
# 653P 验收项（布局断言与构建记录以它为准）；qwen_image_outpaint 随包但非验收项。
$RuntimeWorkflowAcceptanceIds = @("h3_lipsync", "qwen_image_edit")
$RuntimeWorkflowNonAcceptanceIds = @("qwen_image_outpaint")
# P-492：传统 MAX_PATH = 260 字符（含结尾空字符），可用路径最多 259 字符。
# Why 不用 260：Win32 API 把结尾 NUL 算在 260 里；PowerShell 5.1 的 Copy-Item 走
# .NET Framework 文件 API，默认不带 `\\?\` 前缀（长路径要注册表 + 进程清单双条件，
# 不能假设构建机已开）。2026-11-10 本机实测：259 字符可复制、260 字符
# DirectoryNotFoundException。0.3.7 出包就在 FlashVSR 的 special_tokens_map.json 上炸。
$TraditionalMaxPathChars = 259
# 默认根超限时改用的短根目录名（落在 packaging 所在盘符根，如 D:\stardust-dist）。
$ShortDistRootDirName = "stardust-dist"

# ---------------------------------------------------------------- 路径解析
# 全部从 $PSScriptRoot 反推（站错目录静默答错的先例在仓里）。
$PackagingDir = $PSScriptRoot
# 补 param 缺省值（PS 5.1 + CmdletBinding 下不能在 param 默认表达式里读 $PSScriptRoot）。
# ★ P-492：$DistRoot 的缺省落点**不在这里定**——要先扫随包源的最深相对路径，
#   才能判断 packaging\dist 会不会顶过 MAX_PATH。这里只记住「用户是否显式给了」。
$DistRootWasExplicit = -not [string]::IsNullOrWhiteSpace($DistRoot)
if ([string]::IsNullOrWhiteSpace($ReleasesDir)) { $ReleasesDir = Join-Path $PackagingDir "releases" }
if ([string]::IsNullOrWhiteSpace($RuntimeBundleDir)) { $RuntimeBundleDir = Join-Path $PackagingDir "runtime-bundle" }
if ([string]::IsNullOrWhiteSpace($LocalWorkerDir)) { $LocalWorkerDir = Join-Path $PackagingDir "local-worker-staging" }
# Why 拒绝相对路径：本脚本的路径契约是「不读 cwd」，相对路径会随调用位置静默指向别处。
$IsDriveRelative = $RuntimeBundleDir -match '^[A-Za-z]:(?![\\/])'
if (-not [System.IO.Path]::IsPathRooted($RuntimeBundleDir) -or $IsDriveRelative) {
    throw "-RuntimeBundleDir 必须是完整绝对路径：$RuntimeBundleDir"
}
if (-not [string]::IsNullOrWhiteSpace($RuntimeBundleArchive)) {
    $ArchiveDriveRelative = $RuntimeBundleArchive -match '^[A-Za-z]:(?![\\/])'
    if (-not [System.IO.Path]::IsPathRooted($RuntimeBundleArchive) -or $ArchiveDriveRelative) {
        throw "-RuntimeBundleArchive 必须是完整绝对路径：$RuntimeBundleArchive"
    }
    $RuntimeBundleArchive = [System.IO.Path]::GetFullPath($RuntimeBundleArchive)
    if (-not (Test-Path -LiteralPath $RuntimeBundleArchive -PathType Leaf)) {
        throw "随包运行时 tar 不存在：$RuntimeBundleArchive"
    }
}
if (-not [string]::IsNullOrWhiteSpace($AccelerationRequirements)) {
    $AccelerationDriveRelative = $AccelerationRequirements -match '^[A-Za-z]:(?![\\/])'
    if (-not [System.IO.Path]::IsPathRooted($AccelerationRequirements) -or $AccelerationDriveRelative) {
        throw "-AccelerationRequirements 必须是完整绝对路径：$AccelerationRequirements"
    }
    $AccelerationRequirements = [System.IO.Path]::GetFullPath($AccelerationRequirements)
    if (-not (Test-Path -LiteralPath $AccelerationRequirements -PathType Leaf)) {
        throw "加速件 requirements 不存在：$AccelerationRequirements"
    }
}
$AccelerationRequirementsSha = $null
$IsWorkerDriveRelative = $LocalWorkerDir -match '^[A-Za-z]:(?![\\/])'
if (-not [System.IO.Path]::IsPathRooted($LocalWorkerDir) -or $IsWorkerDriveRelative) {
    throw "-LocalWorkerDir 必须是完整绝对路径：$LocalWorkerDir"
}
$ProjectRoot = Split-Path -Parent $PackagingDir
$DesktopDir = Join-Path $ProjectRoot "desktop"
$WebDir = Join-Path $ProjectRoot "web"
$WebDistDir = Join-Path $WebDir "dist"
$PyProjectPath = Join-Path $ProjectRoot "pyproject.toml"

# 构建记录读数的纯函数（按版本选 full 包 + 读 nupkg 内 sq.version）。
# Why 单独成文件：这是「记录读数」的唯一实现，verify_build_record_selection.ps1
# dot-source 同一份做正/负控，不复制第二份逻辑（复制出来的测试只证明副本自洽）。
. (Join-Path $PackagingDir "build_record_helpers.ps1")
# 输出根路径决策的纯函数（P-492）：默认根/短根/显式根 + MAX_PATH 检测。
# Why 同样单独成文件：verify_dist_root_selection.ps1 与 build_desktop.ps1 共用
# 同一份实现，259/260 边界只在 helper 里定义一次。
. (Join-Path $PackagingDir "build_path_helpers.ps1")

function Write-Step([string]$Text) { Write-Host "==> $Text" }

function Assert-PathExists([string]$Path, [string]$What) {
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "$What 不存在：$Path"
    }
}

# StrictMode 下访问不存在的属性会直接抛 PropertyNotFoundException；产品配置的关键键
# 校验要先「取不到就返回 null」，才能给出「哪个键不对」而不是一句 PowerShell 错误。
function Get-JsonPropertyOrNull($Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Copy-DirectoryContents([string]$Source, [string]$Destination) {
    if (-not (Test-Path -LiteralPath $Source -PathType Container)) {
        throw "源目录不存在：$Source"
    }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    # Why 用 `$Source\*` 而不是 `$Source`：后者会把源目录本身套进目标（多一层）。
    Copy-Item -Path (Join-Path $Source "*") -Destination $Destination -Recurse -Force
}

# 桌面壳的本地 require 闭包：从 Electron 入口 main.js 与 preload.js 出发，递归解析
# require("./x")。Why 不再手写四件：P-244 实测漏了一个本地模块，StardustCanvas.exe
# 直接 Cannot find module；闭包从源码长出来，未来新增本地模块不会漂移。
function Get-DesktopAppModuleClosure([string]$DesktopDir) {
    $queue = [System.Collections.Generic.Queue[string]]::new()
    foreach ($entry in @("main.js", "preload.js")) {
        $queue.Enqueue($entry)
    }
    $seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $result = [System.Collections.Generic.List[string]]::new()
    while ($queue.Count -gt 0) {
        $relative = $queue.Dequeue()
        if (-not $seen.Add($relative)) {
            continue
        }
        $full = Join-Path $DesktopDir $relative
        if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
            throw "桌面壳本地模块缺失（require 闭包）：$full"
        }
        $result.Add($relative)
        $text = Get-Content -LiteralPath $full -Encoding UTF8 -Raw
        foreach ($match in [regex]::Matches($text, "require\(\s*['""](\./[^'""]+)['""]\s*\)")) {
            $candidate = $match.Groups[1].Value.Substring(2)
            if ([string]::IsNullOrWhiteSpace([System.IO.Path]::GetExtension($candidate))) {
                $candidate = "$candidate.js"
            }
            $queue.Enqueue($candidate)
        }
    }
    return $result
}

# 随包 CPython 的验收：不是「目录存在」就算数，必须是能建 venv 的完整 3.12。
# Why 跑真探针而不是只看文件：目录齐全但 ensurepip 的 pip wheel 被裁掉时，
# 首启会在客户机上才炸；打包期必须用解释器自己回答「我能不能建环境」。
function Resolve-BundledPythonRuntime([string]$RuntimeDir) {
    if ([string]::IsNullOrWhiteSpace($RuntimeDir)) {
        throw ("缺少随包 Python 运行时：请给 -PythonRuntimeDir <完整 CPython 3.12 目录>，" +
               "或设置环境变量 $PythonRuntimeEnvVar。干净机没有系统 Python，缺这份就打不出" +
               "「首启装运行时」的包。")
    }
    # Why 拒绝相对路径：本脚本的路径契约是「不读 cwd」，相对路径会随调用位置
    # 静默指向别处（仓里已有同类先例）；要求完整绝对路径。
    # ★ PS 5.1 的 .NET 没有 IsPathFullyQualified，只能 IsPathRooted + 挡盘符相对路径（C:foo）。
    $IsDriveRelative = $RuntimeDir -match '^[A-Za-z]:(?![\\/])'
    if (-not [System.IO.Path]::IsPathRooted($RuntimeDir) -or $IsDriveRelative) {
        throw "随包 Python 运行时目录必须是完整绝对路径：$RuntimeDir"
    }
    $FullRuntimeDir = [System.IO.Path]::GetFullPath($RuntimeDir)
    Assert-PathExists $FullRuntimeDir "随包 CPython 运行时目录"
    if (-not (Test-Path -LiteralPath $FullRuntimeDir -PathType Container)) {
        throw "随包 CPython 运行时不是目录：$FullRuntimeDir"
    }

    $PythonExe = Join-Path $FullRuntimeDir "python.exe"
    Assert-PathExists $PythonExe "随包 python.exe"
    # 完整 CPython 的承重件：venv/ensurepip 建环境，DLLs/include/libs 供 wheel 与构建。
    # embeddable 发行版恰好缺这些（标准库压进 python312.zip）。
    $RequiredPaths = @(
        @{ Relative = "Lib\venv\__init__.py"; What = "venv 模块" },
        @{ Relative = "Lib\ensurepip\__init__.py"; What = "ensurepip 模块" },
        @{ Relative = "Lib\ensurepip\_bundled"; What = "ensurepip 内置 pip" },
        @{ Relative = "DLLs"; What = "标准库扩展 DLLs" },
        @{ Relative = "include"; What = "C 头文件" },
        @{ Relative = "libs"; What = "导入库" },
        @{ Relative = "LICENSE.txt"; What = "Python 许可证" }
    )
    foreach ($Required in $RequiredPaths) {
        $RequiredPath = Join-Path $FullRuntimeDir $Required.Relative
        if (-not (Test-Path -LiteralPath $RequiredPath)) {
            throw "随包 CPython 不完整：缺 $($Required.What)（$RequiredPath）。不能用 embeddable 发行版。"
        }
    }
    # Why 单查 OpenSSL DLL 是否可取得：python.org 的完整 3.12 把 libcrypto/libssl
    # 放在解释器根；若打包拷贝只留下 DLLs\ 副本，_hashlib.pyd 会按 DLL 搜索路径
    # 找到系统里的其它 OpenSSL 并 0xC0000005 崩（2026-10-24 P-217b 实测）。
    # 目标根有就跳过；只有 DLLs\ 有就让步骤 ⑤ 复制到根；两处都没有才拒绝。
    foreach ($CryptoDllName in @("libcrypto-3.dll", "libssl-3.dll")) {
        $CryptoRootPath = Join-Path $FullRuntimeDir $CryptoDllName
        $CryptoDllsPath = Join-Path (Join-Path $FullRuntimeDir "DLLs") $CryptoDllName
        if (-not (Test-Path -LiteralPath $CryptoRootPath -PathType Leaf) -and
            -not (Test-Path -LiteralPath $CryptoDllsPath -PathType Leaf)) {
            throw "随包 CPython 缺 OpenSSL DLL：$CryptoRootPath（DLLs\ 也没有；hashlib/pip/venv 会崩）"
        }
    }
    foreach ($Marker in @("python312._pth", "python312.zip")) {
        $MarkerPath = Join-Path $FullRuntimeDir $Marker
        if (Test-Path -LiteralPath $MarkerPath) {
            throw "拒绝 embeddable CPython（发现 $MarkerPath）：它不带完整 Lib\venv\ensurepip，无法建 ComfyUI venv。"
        }
    }

    $VersionText = (& $PythonExe -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $VersionText -notmatch '^3\.12\.\d+$') {
        throw ("随包 Python 必须是可运行的 CPython 3.12（ComfyUI wheels 的 ABI 目标），" +
               "当前读到 '$VersionText'（$PythonExe）")
    }
    & $PythonExe -c "import venv, ensurepip; import ensurepip._bundled" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "随包 Python 的 venv/ensurepip 不可用（import 探针 exit $LASTEXITCODE）：$PythonExe"
    }
    & $PythonExe -m ensurepip --version 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "随包 Python 的 ensurepip 找不到内置 pip（--version exit $LASTEXITCODE）：$PythonExe"
    }
    return [pscustomobject]@{
        Root = $FullRuntimeDir
        Exe = $PythonExe
        Version = $VersionText
    }
}

# 组装目标里的 OpenSSL DLL 必须落在解释器根：_hashlib.pyd 的依赖搜索不保证
# 看 DLLs\（2026-10-24 P-217b 实测：只在 DLLs\ 时 import hashlib 0xC0000005）。
function Install-PythonRuntimeCryptoDlls([string]$RuntimeDir) {
    $PythonExe = Join-Path $RuntimeDir "python.exe"
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
        throw "随包 Python 目标目录里没有 python.exe：$RuntimeDir"
    }
    foreach ($CryptoDllName in @("libcrypto-3.dll", "libssl-3.dll")) {
        $Target = Join-Path $RuntimeDir $CryptoDllName
        if (Test-Path -LiteralPath $Target -PathType Leaf) {
            continue
        }
        $Source = Join-Path (Join-Path $RuntimeDir "DLLs") $CryptoDllName
        if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) {
            throw "随包 Python 目标缺 OpenSSL DLL（根和 DLLs\ 都没有）：$Target"
        }
        Copy-Item -LiteralPath $Source -Destination $Target -Force
    }
}

# Why 真跑 venv+pip 而不是只看 ensurepip --version：2026-10-24 P-217b 的
# 随包 Python 在 import hashlib 就 0xC0000005；ensurepip --version 不会触发，
# 但 pip 子进程会。打包期必须让解释器自己回答「hashlib 能不能用、venv 里的
# pip 能不能跑」，否则首启装运行时才炸。
function Test-PythonRuntimeSmoke([string]$PythonExe) {
    $HashOutput = (& $PythonExe -c "import hashlib, ssl; print(hashlib.sha256(b'x').hexdigest())" 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) {
        throw "随包 Python 的 hashlib/ssl 烟测失败（exit $LASTEXITCODE）：$PythonExe；输出：$HashOutput"
    }
    $SmokeVenv = Join-Path ([System.IO.Path]::GetTempPath()) ("stardust-python-smoke-" + [guid]::NewGuid().ToString("N"))
    try {
        $VenvOutput = (& $PythonExe -m venv $SmokeVenv 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) {
            throw "随包 Python 建 venv 烟测失败（exit $LASTEXITCODE）：$PythonExe；输出：$VenvOutput"
        }
        $SmokePython = Join-Path (Join-Path $SmokeVenv "Scripts") "python.exe"
        $PipOutput = (& $SmokePython -m pip --version 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) {
            throw "随包 Python 的 venv pip 烟测失败（exit $LASTEXITCODE）：$SmokePython；输出：$PipOutput"
        }
    }
    finally {
        if (Test-Path -LiteralPath $SmokeVenv) {
            Remove-Item -LiteralPath $SmokeVenv -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

# ---------------------------------------------------------------- 版本断言（单一源头）
Write-Step "版本断言（desktop / web / pyproject 三处同值）"
Assert-PathExists (Join-Path $DesktopDir "package.json") "desktop\package.json"
Assert-PathExists (Join-Path $WebDir "package.json") "web\package.json"
Assert-PathExists $PyProjectPath "pyproject.toml"

$DesktopPackage = Get-Content -LiteralPath (Join-Path $DesktopDir "package.json") -Encoding UTF8 -Raw | ConvertFrom-Json
$WebPackage = Get-Content -LiteralPath (Join-Path $WebDir "package.json") -Encoding UTF8 -Raw | ConvertFrom-Json
$PyProjectText = Get-Content -LiteralPath $PyProjectPath -Encoding UTF8 -Raw
$PyProjectVersionMatch = [regex]::Match(
    $PyProjectText,
    '(?ms)^\[project\].*?^version\s*=\s*"([^"]+)"'
)
if (-not $PyProjectVersionMatch.Success) { throw "pyproject.toml 里找不到 [project] 的 version" }

$Version = [string]$DesktopPackage.version
$WebVersion = [string]$WebPackage.version
$PyProjectVersion = $PyProjectVersionMatch.Groups[1].Value
if ($WebVersion -ne $Version -or $PyProjectVersion -ne $Version) {
    throw ("版本三处不一致，拒打：desktop/package.json=$Version，web/package.json=$WebVersion，" +
           "pyproject.toml=$PyProjectVersion。请三处同改后再打。")
}
# Why 第四方：`ARCHIVE_APP_VERSION` 是版本在 Python 侧的第四份副本（导出 manifest 的
# appVersion 用它）。构建点必须与三处同值——否则下个版本点在这里漂走，只有测试才发现。
# 取不到字面量也拒打（fail-closed）：正则失配多半是常量被改名/改类型，不静默放行。
$ProjectArchiveRouterPath = Join-Path $ProjectRoot "src\server\routers\project_archive.py"
Assert-PathExists $ProjectArchiveRouterPath "src\server\routers\project_archive.py"
$ProjectArchiveRouterText = Get-Content -LiteralPath $ProjectArchiveRouterPath -Encoding UTF8 -Raw
$ArchiveAppVersionMatch = [regex]::Match(
    $ProjectArchiveRouterText,
    'ARCHIVE_APP_VERSION\s*:\s*Final\s*=\s*"([^"]+)"'
)
if (-not $ArchiveAppVersionMatch.Success) {
    throw ("project_archive.py 里取不到 ARCHIVE_APP_VERSION 字面量（fail-closed，拒打）：" +
           $ProjectArchiveRouterPath)
}
$ArchiveAppVersion = $ArchiveAppVersionMatch.Groups[1].Value
if ($ArchiveAppVersion -ne $Version) {
    throw ("版本第四处不一致，拒打：pyproject/desktop/web=$Version，project_archive.py=$ArchiveAppVersion。" +
           "请把 ARCHIVE_APP_VERSION 与三处同改后再打。")
}
# Velopack 只收 SemVer2 三段（允许 tag/metadata）：1.0.0 / 1.0.0-build.1 / 1.0.0+meta。
if ($Version -notmatch '^\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?$') {
    throw "版本 '$Version' 不是 Velopack 支持的 3 段 SemVer2"
}
Write-Host "    版本：$Version（desktop / web / pyproject 同值）"

# ---------------------------------------------------------------- 随包 Python 运行时
# 放在 Electron/后端前置检查之前：没有它就没有「干净机首启装运行时」，
# 先失败在最能说明问题的一项上（不让别的缺失先把报错盖住）。
Write-Step "随包 Python 运行时校验（完整 CPython 3.12 + venv/ensurepip）"
$PythonRuntime = Resolve-BundledPythonRuntime $PythonRuntimeDir
Write-Host "    CPython $($PythonRuntime.Version) @ $($PythonRuntime.Root)"

# ---------------------------------------------------------------- 前置检查
Write-Step "前置检查"
$ElectronDistDir = Join-Path $DesktopDir "node_modules\electron\dist"
$VelopackPackageDir = Join-Path $DesktopDir "node_modules\velopack"
$NeonLoadPackageDir = Join-Path $DesktopDir "node_modules\@neon-rs\load"
$BackendExe = Join-Path $BackendDistDir "canvas-gateway.exe"

Assert-PathExists (Join-Path $ElectronDistDir "electron.exe") "Electron 运行时（先在 desktop 跑 npm install）"
Assert-PathExists (Join-Path $VelopackPackageDir "package.json") "velopack npm 包（先在 desktop 跑 npm install）"
Assert-PathExists (Join-Path $NeonLoadPackageDir "package.json") "@neon-rs/load（velopack 的运行时依赖）"
Assert-PathExists (Join-Path $WebDistDir "index.html") "web\dist\index.html（先在 web 跑 npm run build）"
Assert-PathExists $BackendExe "后端 exe（先跑 packaging\build_backend.ps1）"
# 随箱 opencode 的源：缺了要在拷几百 MB 之前就响（步骤⑧才炸会白等）。
$OpenCodeSourceDir = Join-Path $PackagingDir $OpenCodeDirName
Assert-PathExists $OpenCodeSourceDir "随箱 opencode 源目录（packaging\opencode）"
Assert-PathExists (Join-Path $OpenCodeSourceDir $OpenCodeBinaryName) "随箱 opencode 二进制（$OpenCodeBinaryName，来源见 packaging\opencode\README.md）"
Assert-PathExists (Join-Path $OpenCodeSourceDir $OpenCodeRipgrepName) "随箱 opencode 的 ripgrep（$OpenCodeRipgrepName）"
Assert-PathExists (Join-Path $OpenCodeSourceDir $OpenCodeNoticeName) "随箱 opencode 许可证/来源说明（$OpenCodeNoticeName）"
# 产品 agent 配置的源（P-226）：随源码走，落点与 exe 同目录。
$OpenCodeConfigSource = Join-Path (Join-Path $ProjectRoot $OpenCodeConfigSourceRelativeDir) $OpenCodeConfigName
Assert-PathExists $OpenCodeConfigSource "随箱 opencode 产品 agent 配置（$OpenCodeConfigSourceRelativeDir\$OpenCodeConfigName）"
Assert-PathExists (Join-Path $BackendDistDir "vendor\ffmpeg\ffmpeg.exe") "随包 ffmpeg.exe"
Assert-PathExists (Join-Path $BackendDistDir "vendor\ffmpeg\ffprobe.exe") "随包 ffprobe.exe"
# 运行时清单/工作流的源在组装前就要在：缺了等到步骤⑦才炸，会白拷几百 MB。
Assert-PathExists $RuntimeBundleDir "运行时清单与工作流源目录（-RuntimeBundleDir）"
Assert-PathExists (Join-Path $RuntimeBundleDir $RuntimeBundleManifestName) "运行时清单（$RuntimeBundleManifestName）"
Assert-PathExists (Join-Path $RuntimeBundleDir $RuntimeWorkflowsDirName) "本地工作流目录（$RuntimeWorkflowsDirName）"
# 本地 TTS worker staging（P-240 A1）：缺了要在组装前就响。
# Why 显式点名 build_local_worker.ps1：staging 是生成物，不是仓库里本来就有的目录。
Assert-PathExists $LocalWorkerDir ("本地 TTS worker staging（-LocalWorkerDir；缺省 packaging\local-worker-staging，" +
    "先跑 packaging\build_local_worker.ps1 -PythonRuntimeDir <3.12> -SitePackagesDir <3.12 site-packages>）")
Assert-PathExists (Join-Path $LocalWorkerDir $WorkerPathsFileName) "worker 共享路径边界（$WorkerPathsFileName）"
Assert-PathExists (Join-Path $LocalWorkerDir "$WorkerPackageDirName\$WorkerEntryFileName") "worker 入口（$WorkerPackageDirName\$WorkerEntryFileName）"
Assert-PathExists (Join-Path $LocalWorkerDir $WorkerNoticeFileName) "worker 许可证/来源说明（$WorkerNoticeFileName）"
$WorkerSitePackagesSource = Join-Path $LocalWorkerDir $WorkerSitePackagesDirName
Assert-PathExists $WorkerSitePackagesSource "worker 依赖目录（$WorkerSitePackagesDirName）"
foreach ($WorkerDependencyDir in $WorkerDependencyDirNames) {
    Assert-PathExists (Join-Path $WorkerSitePackagesSource $WorkerDependencyDir) "worker 依赖 $WorkerDependencyDir"
}
Assert-PathExists (Join-Path $WorkerSitePackagesSource "typing_extensions.py") "worker 依赖 typing_extensions.py"
Assert-PathExists (Join-Path $WorkerSitePackagesSource "pydantic_core\_pydantic_core.cp312-win_amd64.pyd") "pydantic_core cp312 原生扩展"
$WorkerStagingCache = @(Get-ChildItem -LiteralPath $LocalWorkerDir -Recurse -Force |
    Where-Object { $_.Name -eq "__pycache__" -or $_.Extension -eq ".pyc" })
if ($WorkerStagingCache.Count -gt 0) {
    throw "worker staging 含 __pycache__/*.pyc（$($WorkerStagingCache.Count) 项）——build_local_worker.ps1 应已排除：$LocalWorkerDir"
}

# 界面新鲜度判据（与 build_backend.ps1 同口径）：dist 不许早于最新非测试前端源。
# Why 排除 *.test.* / *.spec.*：它们不进 bundle，改了不该让打包闸变红。
$WebSrcDir = Join-Path $WebDir "src"
Assert-PathExists $WebSrcDir "前端源码 web\src"
$WebDistIndex = Get-Item -LiteralPath (Join-Path $WebDistDir "index.html")
$NewestWebSource = Get-ChildItem -LiteralPath $WebSrcDir -Recurse -File |
    Where-Object { $_.Name -notmatch '\.(test|spec)\.' } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($null -ne $NewestWebSource -and $NewestWebSource.LastWriteTime -gt $WebDistIndex.LastWriteTime) {
    throw ("web\dist 比前端源码旧，不许把它打进包 —— dist\index.html 构建于 " +
           "$($WebDistIndex.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))，最新源码是 " +
           "$($NewestWebSource.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')) $($NewestWebSource.FullName)。" +
           "先在 web\ 里跑 npm run build。")
}
$NewestWebSourceText = if ($null -eq $NewestWebSource) { "(未扫到)" }
    else { "$($NewestWebSource.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')) $($NewestWebSource.Name)" }
Write-Host "    界面新鲜度：OK（index.html $($WebDistIndex.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))；最新源 $NewestWebSourceText）"

# ---------------------------------------------------------------- 输出根决策（P-492）
# Why 在组装前定根：FlashVSR 的 vendor 树有 122 字符的相对深路径（P-492 实测
# custom_nodes\ComfyUI_FlashVSR\...\special_tokens_map.json）。默认根落在深仓库
# 下时，输出根 + 相对路径会超过传统 MAX_PATH，直到步骤⑦拷 custom_nodes 才炸，
# 那时已经白拷了几 GB。先扫所有递归拷贝源的最长相对路径，再决定默认根/短根，
# 让失败发生在「清理旧目录」之前；实际根同时写进构建记录。
Write-Step "输出根路径决策（传统 MAX_PATH 检测）"
$LongestSourceRelativePath = ""
foreach ($SourceRoot in @(
    $RuntimeBundleDir,
    $PythonRuntime.Root,
    $LocalWorkerDir,
    $BackendDistDir,
    $WebDistDir,
    $ElectronDistDir,
    $OpenCodeSourceDir
)) {
    if (-not (Test-Path -LiteralPath $SourceRoot -PathType Container)) {
        continue
    }
    $SourceLongestRelativePath = Get-LongestRelativeFilePath -Root $SourceRoot
    if ($SourceLongestRelativePath.Length -gt $LongestSourceRelativePath.Length) {
        $LongestSourceRelativePath = $SourceLongestRelativePath
    }
}
# 用最长的 destination 前缀（resources\runtime-bundle）配最长的源相对路径：
# 对其它源（backend/web/python）是保守高估，宁可提前改短根，不在拷贝中炸。
$DistRootProbeRelativePath = Join-Path (Join-Path $PackDirName "resources") (Join-Path $RuntimeBundleResourceDirName $LongestSourceRelativePath)
$DefaultDistRoot = Join-Path $PackagingDir "dist"
$ShortDistRoot = Get-ShortDistRootCandidate -PackagingDir $PackagingDir -ShortRootDirName $ShortDistRootDirName
$RequestedDistRoot = if ($DistRootWasExplicit) { $DistRoot } else { "" }
$DistRootDecision = Resolve-DistRoot `
    -RequestedDistRoot $RequestedDistRoot `
    -DefaultDistRoot $DefaultDistRoot `
    -ShortDistRoot $ShortDistRoot `
    -ProbeRelativePath $DistRootProbeRelativePath `
    -MaxPathChars $TraditionalMaxPathChars
$DistRoot = $DistRootDecision.Root
$PackDir = Join-Path $DistRoot $PackDirName
$ResourcesDir = Join-Path $PackDir "resources"
$RecordPath = Join-Path $DistRoot "build-desktop-record.txt"
$DistRootDecisionLabel = switch ($DistRootDecision.Kind) {
    "explicit" { "显式" }
    "default" { "默认" }
    "short" { "自动改用短根" }
    default { $DistRootDecision.Kind }
}
Write-Host ("    输出根：$DistRoot（$DistRootDecisionLabel；$($DistRootDecision.Reason)；" +
            "最长输出路径 $($DistRootDecision.ProbeLength) 字符，上限 $TraditionalMaxPathChars）")
if ($DistRootDecision.Kind -eq "short") {
    $RejectedDefault = $DistRootDecision.Rejected[0]
    Write-Host ("    ★ 默认根 $($RejectedDefault.Root) 会到 $($RejectedDefault.ProbeLength) 字符，" +
                "已自动改用短根 $ShortDistRoot")
}

# ---------------------------------------------------------------- 清理 + 组装
Write-Step "清理旧组装目录"
if (Test-Path -LiteralPath $PackDir) {
    Remove-Item -LiteralPath $PackDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $PackDir | Out-Null

Write-Step "① Electron 运行时 -> 根目录，electron.exe 改名 $MainExeName"
Copy-DirectoryContents $ElectronDistDir $PackDir
Rename-Item -LiteralPath (Join-Path $PackDir "electron.exe") -NewName $MainExeName
# electron 包自带的 version 文件留着没意义（vpk 会写自己的 sq.version）；删掉减少歧义。
$ElectronVersionFile = Join-Path $PackDir "version"
if (Test-Path -LiteralPath $ElectronVersionFile -PathType Leaf) {
    Remove-Item -LiteralPath $ElectronVersionFile -Force
}

Write-Step "② 桌面壳代码 -> resources\$AppDirName"
$AppDir = Join-Path $ResourcesDir $AppDirName
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
# Why 闭包而不是手写白名单：P-244 漏了一个本地模块导致 StardustCanvas.exe 起不来。
$AppModuleFiles = @(Get-DesktopAppModuleClosure $DesktopDir)
foreach ($relative in $AppModuleFiles) {
    $destination = Join-Path $AppDir $relative
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
    Copy-Item -LiteralPath (Join-Path $DesktopDir $relative) -Destination $destination -Force
    Assert-PathExists $destination "桌面壳模块（$relative）"
}
Copy-Item -LiteralPath (Join-Path $DesktopDir "package.json") -Destination (Join-Path $AppDir "package.json") -Force
Assert-PathExists (Join-Path $AppDir "package.json") "桌面壳 package.json"
Write-Host "    模块闭包：$($AppModuleFiles -join ', ')"
# 窗口图标（2026-10-28 logo 换新）：desktop\main.js 的 BrowserWindow icon 按
# __dirname\icons\stardust.ico 寻址——require 闭包收不进 .ico，必须显式拷。
$WindowIconSource = Join-Path $DesktopDir "$WindowIconDirName\$WindowIconFileName"
Assert-PathExists $WindowIconSource "桌面壳窗口图标（$WindowIconDirName\$WindowIconFileName）"
New-Item -ItemType Directory -Force -Path (Join-Path $AppDir $WindowIconDirName) | Out-Null
Copy-Item -LiteralPath $WindowIconSource -Destination (Join-Path $AppDir "$WindowIconDirName\$WindowIconFileName") -Force
Assert-PathExists (Join-Path $AppDir "$WindowIconDirName\$WindowIconFileName") "打包态窗口图标"
# E96：vpk --icon 不改主 exe；快捷方式读 StardustCanvas.exe 自己的资源段。
$MainIconScript = Join-Path $DesktopDir "scripts\set-main-icon.js"
Assert-PathExists $MainIconScript "StardustCanvas.exe 内嵌图标写入脚本"
Write-Host "    StardustCanvas.exe 内嵌图标：$WindowIconSource"
& node $MainIconScript (Join-Path $PackDir $MainExeName) $WindowIconSource
if ($LASTEXITCODE -ne 0) {
    throw "StardustCanvas.exe 内嵌图标写入失败（exit $LASTEXITCODE）"
}
# 更新链的运行时依赖：velopack + 它的 loader（@neon-rs/load）。
# Why 只拷这两个：其余 desktop/node_modules 都是打包工具（electron 由根目录运行时提供）。
$AppNodeModulesDir = Join-Path $AppDir "node_modules"
Copy-DirectoryContents $VelopackPackageDir (Join-Path $AppNodeModulesDir "velopack")
Copy-DirectoryContents $NeonLoadPackageDir (Join-Path $AppNodeModulesDir "@neon-rs\load")

Write-Step "③ 后端 launcher.dist -> resources\$BackendDirName（平铺）"
Copy-DirectoryContents $BackendDistDir (Join-Path $ResourcesDir $BackendDirName)

Write-Step "④ 前端 web\dist -> resources\$WebDirName"
Copy-DirectoryContents $WebDistDir (Join-Path $ResourcesDir $WebDirName)

Write-Step "④b 随包技能 -> resources\$BundledSkillsResourceDirName"
# Why 随包：干净机没有用户技能目录，产品自带的原创技能必须落在 <resources>\skills
# 才能被技能页与 agent 扫描到；用户设了 STARDUST_SKILLS_DIR 时后端仍以用户目录优先。
$BundledSkillsSource = Join-Path $ProjectRoot $BundledSkillsSourceDirName
Assert-PathExists $BundledSkillsSource "随包技能源目录（$BundledSkillsSourceDirName）"
$BundledSkillsTarget = Join-Path $ResourcesDir $BundledSkillsResourceDirName
Copy-DirectoryContents $BundledSkillsSource $BundledSkillsTarget
Assert-PathExists $BundledSkillsTarget "随包技能目标目录（resources\$BundledSkillsResourceDirName）"
# 三件技能逐件点名：缺任何一件都拒打，不能让客户机扫到半套技能。
foreach ($BundledSkillName in $BundledSkillNames) {
    Assert-PathExists (Join-Path $BundledSkillsTarget "$BundledSkillName\SKILL.md") "随包技能 $BundledSkillName 的 SKILL.md"
    Assert-PathExists (Join-Path $BundledSkillsTarget "$BundledSkillName\meta.yaml") "随包技能 $BundledSkillName 的 meta.yaml"
}
# 确定性拷贝的验收：逐文件比长度（Copy-Item 不报半截拷贝），并拒绝缓存文件随包。
# Why 逐个比对而不是只数个数：截断/旧文件混入都数得对，只有字节数能当场咬住。
$BundledSkillsSourceFiles = @(Get-ChildItem -LiteralPath $BundledSkillsSource -Recurse -File -Force)
foreach ($BundledSkillsFile in $BundledSkillsSourceFiles) {
    if ($BundledSkillsFile.Extension -eq ".pyc" -or $BundledSkillsFile.FullName -match '\\__pycache__\\') {
        throw "随包技能源含缓存文件，拒打：$($BundledSkillsFile.FullName)"
    }
    $BundledSkillsRelative = $BundledSkillsFile.FullName.Substring($BundledSkillsSource.Length).TrimStart('\')
    $BundledSkillsTargetFile = Join-Path $BundledSkillsTarget $BundledSkillsRelative
    Assert-PathExists $BundledSkillsTargetFile "随包技能文件（$BundledSkillsRelative）"
    $BundledSkillsTargetLength = (Get-Item -LiteralPath $BundledSkillsTargetFile).Length
    if ($BundledSkillsTargetLength -ne $BundledSkillsFile.Length) {
        throw ("随包技能文件字节数不符：$BundledSkillsRelative 源 $($BundledSkillsFile.Length) 字节，" +
               "目标 $BundledSkillsTargetLength 字节（$BundledSkillsTargetFile）")
    }
}
Write-Host "    已随包 $($BundledSkillsSourceFiles.Count) 个文件（$($BundledSkillNames -join '、')）"

Write-Step "⑤ 完整 CPython 运行时 -> resources\$PythonRuntimeResourceDirName"
$PythonRuntimeTarget = Join-Path $ResourcesDir $PythonRuntimeResourceDirName
Copy-DirectoryContents $PythonRuntime.Root $PythonRuntimeTarget
# 许可证是再分发义务：整目录拷贝已带上，这里再点名断言，防未来改成白名单拷贝时静默漏掉。
Assert-PathExists (Join-Path $PythonRuntimeTarget "LICENSE.txt") "随包 Python 许可证（LICENSE.txt）"
# Why 在目标上补 OpenSSL DLL：源运行时可能只在 DLLs\ 留副本；目标根没有它时
# _hashlib.pyd 会加载到错误 OpenSSL 并 0xC0000005（P-217b 实测）。
Install-PythonRuntimeCryptoDlls $PythonRuntimeTarget
Test-PythonRuntimeSmoke (Join-Path $PythonRuntimeTarget "python.exe")
Write-Host "    OpenSSL DLL 已落到解释器根；hashlib + venv/pip 烟测通过"

Write-Step "⑥ 模型包清单 -> resources\$ModelPackManifestRelativePath"
# Why 只随包清单、不随包权重：清单是「缺什么、去哪下」的几 KB 事实源；权重合计
# 约 86.5 GB，由首启按清单下载到模型根。缺清单会让状态口直接 500（manifest-missing），
# 与「权重还没下」不是一类事——安装包里必须有清单。
$ModelPackManifestSource = Join-Path $PackagingDir $ModelPackManifestRelativePath
Assert-PathExists $ModelPackManifestSource "模型包清单（packaging\$ModelPackManifestRelativePath）"
$ModelPackManifestTarget = Join-Path $ResourcesDir $ModelPackManifestRelativePath
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $ModelPackManifestTarget) | Out-Null
Copy-Item -LiteralPath $ModelPackManifestSource -Destination $ModelPackManifestTarget -Force
Assert-PathExists $ModelPackManifestTarget "随包模型包清单（resources\$ModelPackManifestRelativePath）"
# 复制后当场验两件：字节数一致（防半截拷贝）＋ JSON 可解析（防把坏文件带进包）。
# 后端只在运行期读它，打包期不验就会变成「装到客户机才 500」。
$ModelPackManifestSourceBytes = (Get-Item -LiteralPath $ModelPackManifestSource).Length
$ModelPackManifestBytes = (Get-Item -LiteralPath $ModelPackManifestTarget).Length
if ($ModelPackManifestBytes -ne $ModelPackManifestSourceBytes) {
    throw ("随包模型包清单字节数不符：源 $ModelPackManifestSourceBytes 字节，" +
           "目标 $ModelPackManifestBytes 字节（$ModelPackManifestTarget）")
}
try {
    $null = Get-Content -LiteralPath $ModelPackManifestTarget -Encoding UTF8 -Raw | ConvertFrom-Json
} catch {
    throw "随包模型包清单不是合法 JSON（$ModelPackManifestTarget）：$($_.Exception.Message)"
}
Write-Host "    清单：$ModelPackManifestBytes 字节（JSON 可解析）"

Write-Step "⑦ 运行时清单 + 本地工作流 -> resources\$RuntimeBundleResourceDirName"
# Why 只随包清单与工作流、不随包权重：清单几 KB、工作流几十 KB；权重由首启按模型
# 清单下载。网关读工作流的位置是「<STARDUST_DATA_DIR>\comfyui-workflows」（未设时回落
# CWD 相对默认）；读侧优先级＝参数 root → env COMFYUI_WORKFLOW_DIR → env STARDUST_DATA_DIR
# → 默认 comfyui-workflows。桌面壳 spawn 时注入 STARDUST_DATA_DIR=<dataDir>，首启复制
# 也落到同一个 dataDir（不依赖进程 CWD）。
Assert-PathExists $RuntimeBundleDir "运行时清单与工作流源目录（-RuntimeBundleDir）"
$RuntimeBundleManifestSource = Join-Path $RuntimeBundleDir $RuntimeBundleManifestName
Assert-PathExists $RuntimeBundleManifestSource "运行时清单（$RuntimeBundleManifestName）"
$RuntimeBundleManifestText = Get-Content -LiteralPath $RuntimeBundleManifestSource -Encoding UTF8 -Raw
# Why 拒 FILL：packaging\comfyui-backend\backend-bundle.json 是未回填骨架，
# loader 会在客户机上拒绝；打包期必须提前响。
if ($RuntimeBundleManifestText -match 'FILL') {
    throw "运行时清单含 FILL 占位符，拒打：$RuntimeBundleManifestSource（骨架不能当随包清单）"
}
try {
    $RuntimeBundleManifestJson = $RuntimeBundleManifestText | ConvertFrom-Json
} catch {
    throw "运行时清单不是合法 JSON（$RuntimeBundleManifestSource）：$($_.Exception.Message)"
}
$TargetsProperty = $RuntimeBundleManifestJson.PSObject.Properties['targets']
if ($null -eq $TargetsProperty -or $null -eq $TargetsProperty.Value) {
    throw "运行时清单缺 targets（$RuntimeBundleManifestSource）"
}
# Why 拒「只有 cuda12、没有 cuda13」：5090（Blackwell，算力 ≥12.0）在运行期由
# src\comfyui_backend\manifest.py::select_target() 映射到 win32-x64-nvidia-cuda13；
# 清单缺这一档时 resolve_bundle() 直接报 missing-target——用户装不上运行时。
# 0.3.6 出厂清单只带 cuda12 一档，5090 用户正是撞在这里；打包期必须提前响，
# 不能等客户机首启才失败。
$RuntimeTargetNames = @($TargetsProperty.Value.PSObject.Properties | ForEach-Object { $_.Name })
if (($RuntimeTargetNames -contains $NvidiaCuda12TargetName) -and
    ($RuntimeTargetNames -notcontains $NvidiaCuda13TargetName)) {
    throw ("运行时清单缺 Blackwell 档 $NvidiaCuda13TargetName（现有：$($RuntimeTargetNames -join ', ')）：" +
           "NVIDIA 算力 ≥12.0（如 5090）会选 $NvidiaCuda13TargetName，缺档用户装不上运行时" +
           "（$RuntimeBundleManifestSource）")
}
# Why 只在这份清单确实带内测标记时写声明：未来换自有正式 bundle 后，记录不能继续
# 声称「指向内测 CDN」。
$RuntimeBundleIsInternal = $RuntimeBundleManifestText -match '内测|不随安装包分发'

$RuntimeWorkflowsSource = Join-Path $RuntimeBundleDir $RuntimeWorkflowsDirName
Assert-PathExists $RuntimeWorkflowsSource "本地工作流目录（$RuntimeWorkflowsDirName）"
# 一对工作流＝<id>.json ＋ <id>.manifest.json；这里只数本体。
$RuntimeWorkflowBodies = @(Get-ChildItem -LiteralPath $RuntimeWorkflowsSource -Filter *.json -File |
    Where-Object { $_.Name -notlike "*.manifest.json" })
$RuntimeWorkflowIds = @($RuntimeWorkflowBodies | ForEach-Object { $_.BaseName } | Sort-Object)
foreach ($RequiredWorkflowId in $RuntimeWorkflowAcceptanceIds) {
    if ($RuntimeWorkflowIds -notcontains $RequiredWorkflowId) {
        throw ("运行时工作流缺验收项 '$RequiredWorkflowId'（源 $RuntimeWorkflowsSource；" +
               "现有：$($RuntimeWorkflowIds -join ', ')）")
    }
}
foreach ($WorkflowId in $RuntimeWorkflowIds) {
    Assert-PathExists (Join-Path $RuntimeWorkflowsSource "$WorkflowId.manifest.json") "工作流货单（$WorkflowId.manifest.json）"
}
$NonAcceptancePresent = @($RuntimeWorkflowIds | Where-Object { $RuntimeWorkflowNonAcceptanceIds -contains $_ })

# E96：FlashVSR 只补权重不会得到节点。随包必须带策展源码与 Apache-2.0 许可，
# 缺件在组装前就失败，不能等客户机提交工作流时才报 node not found。
$FlashVsrNodeSource = Join-Path (Join-Path $RuntimeBundleDir $RuntimeCustomNodesDirName) $FlashVsrNodeDirName
foreach ($RequiredNodeFile in @("__init__.py", "FlashVSR_node.py", "LICENSE")) {
    Assert-PathExists (Join-Path $FlashVsrNodeSource $RequiredNodeFile) "FlashVSR 策展节点文件（$RequiredNodeFile）"
}

$RuntimeBundleTarget = Join-Path $ResourcesDir $RuntimeBundleResourceDirName
$RuntimeManifestTarget = Join-Path $RuntimeBundleTarget $RuntimeBundleManifestName
$RuntimeWorkflowsTarget = Join-Path $RuntimeBundleTarget $RuntimeWorkflowsDirName
$RuntimeCustomNodesTarget = Join-Path $RuntimeBundleTarget $RuntimeCustomNodesDirName
New-Item -ItemType Directory -Force -Path $RuntimeBundleTarget | Out-Null
Copy-Item -LiteralPath $RuntimeBundleManifestSource -Destination $RuntimeManifestTarget -Force
Copy-DirectoryContents $RuntimeWorkflowsSource $RuntimeWorkflowsTarget
Copy-DirectoryContents (Join-Path $RuntimeBundleDir $RuntimeCustomNodesDirName) $RuntimeCustomNodesTarget

# ── ⑦a P-449：仓库工作流 ↔ 运行时源逐文件 sha256 闸 ────────────────────
# Why：-RuntimeBundleDir 常指向冻结副本/build-input（如
# E:\R3.1-0.3.4-20261030\build-input）。主树修好的工作流若没同步进去，打出的
# 安装包会带着旧工作流（P-399 同类：runtime-bundle 的冻结副本盖掉主树修复）。
# 以**仓库** comfyui-workflows 为基准：仓库里每个文件（递归，含 .manifest.json）
# 都必须在运行时源里存在且 SHA256 一致；运行时源多出的**非 JSON** vendor-only
# 文件允许，只打一行 warn；多出的 **.json** 拒绝（WorkflowLibrary 会把每个
# `<id>.json` 当工作流 load()，坏文件让清单 500——要随包先同步进仓库）。
# ★ 只读比对：绝不写 -RuntimeBundleDir（那可能是用户的 build-input）。
$RepoWorkflowsDir = Join-Path $ProjectRoot $RuntimeWorkflowsDirName
Assert-PathExists $RepoWorkflowsDir "仓库工作流目录（$RuntimeWorkflowsDirName）"
$RepoWorkflowFiles = @(Get-ChildItem -LiteralPath $RepoWorkflowsDir -Recurse -File)
$RepoWorkflowRelativePaths = [System.Collections.Generic.HashSet[string]]::new(
    [System.StringComparer]::OrdinalIgnoreCase
)
foreach ($RepoWorkflowFile in $RepoWorkflowFiles) {
    $RepoWorkflowRelativePath = $RepoWorkflowFile.FullName.Substring(
        $RepoWorkflowsDir.Length).TrimStart([char[]]@('\', '/'))
    $null = $RepoWorkflowRelativePaths.Add($RepoWorkflowRelativePath)
    $RuntimeWorkflowSourceFile = Join-Path $RuntimeWorkflowsSource $RepoWorkflowRelativePath
    $RepoWorkflowSha = (Get-FileHash -LiteralPath $RepoWorkflowFile.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    if (-not (Test-Path -LiteralPath $RuntimeWorkflowSourceFile -PathType Leaf)) {
        throw ("运行时源缺仓库工作流 '$RepoWorkflowRelativePath'：" +
               "仓库 sha256=$RepoWorkflowSha；运行时源缺失（$RuntimeWorkflowsSource）")
    }
    $RuntimeWorkflowSha = (Get-FileHash -LiteralPath $RuntimeWorkflowSourceFile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($RepoWorkflowSha -ne $RuntimeWorkflowSha) {
        throw ("仓库工作流与运行时源不一致 '$RepoWorkflowRelativePath'：" +
               "仓库 sha256=$RepoWorkflowSha；运行时源 sha256=$RuntimeWorkflowSha（$RuntimeWorkflowSourceFile）")
    }
}
$RuntimeWorkflowExtraFiles = @(
    Get-ChildItem -LiteralPath $RuntimeWorkflowsSource -Recurse -File | Where-Object {
        $ExtraRelativePath = $_.FullName.Substring($RuntimeWorkflowsSource.Length).TrimStart([char[]]@('\', '/'))
        -not $RepoWorkflowRelativePaths.Contains($ExtraRelativePath)
    }
)
# Why 多出的 *.json 必须拒：`WorkflowLibrary.list_workflows` 会把运行时源里每个
# `<id>.json` 都 `load()`（`.manifest.json` 除外）；仓库没登记过的 JSON 即使
# 内容合法也会成为"幽灵工作流"，坏 JSON 更会让清单口直接 500。要随包就先进仓库。
$RuntimeWorkflowExtraJsonFiles = @(
    $RuntimeWorkflowExtraFiles | Where-Object { $_.Extension -ieq ".json" }
)
if ($RuntimeWorkflowExtraJsonFiles.Count -gt 0) {
    $ExtraJsonRelativePaths = @($RuntimeWorkflowExtraJsonFiles | ForEach-Object {
        $_.FullName.Substring($RuntimeWorkflowsSource.Length).TrimStart([char[]]@('\', '/'))
    })
    throw ("运行时源多出仓库没有的 JSON 工作流文件：$($ExtraJsonRelativePaths -join ', ')；" +
           "WorkflowLibrary 会把每个 *.json 当工作流 load()（坏文件让清单 500）。" +
           "请把它们同步进仓库 $RuntimeWorkflowsDirName\\（并过本闸），或从运行时源移除。")
}
$RuntimeWorkflowExtraOtherFiles = @(
    $RuntimeWorkflowExtraFiles | Where-Object { $_.Extension -ine ".json" }
)
if ($RuntimeWorkflowExtraOtherFiles.Count -gt 0) {
    $ExtraOtherRelativePaths = @($RuntimeWorkflowExtraOtherFiles | ForEach-Object {
        $_.FullName.Substring($RuntimeWorkflowsSource.Length).TrimStart([char[]]@('\', '/'))
    })
    Write-Warning ("运行时源多出 $($RuntimeWorkflowExtraOtherFiles.Count) 个仓库没有的非 JSON 文件" +
                   "（vendor-only，允许随包）：$($ExtraOtherRelativePaths -join ', ')")
}
Write-Host "    工作流闸：$($RepoWorkflowFiles.Count) 个仓库文件与运行时源逐文件 sha256 一致"

Assert-PathExists $RuntimeManifestTarget "随包运行时清单"
# 复制后当场验三件：清单字节一致、JSON 可解析、工作流文件数一致（防半截拷贝）。
$RuntimeBundleManifestSourceBytes = (Get-Item -LiteralPath $RuntimeBundleManifestSource).Length
$RuntimeBundleManifestBytes = (Get-Item -LiteralPath $RuntimeManifestTarget).Length
if ($RuntimeBundleManifestBytes -ne $RuntimeBundleManifestSourceBytes) {
    throw ("随包运行时清单字节数不符：源 $RuntimeBundleManifestSourceBytes 字节，" +
           "目标 $RuntimeBundleManifestBytes 字节（$RuntimeManifestTarget）")
}
try {
    $null = Get-Content -LiteralPath $RuntimeManifestTarget -Encoding UTF8 -Raw | ConvertFrom-Json
} catch {
    throw "随包运行时清单不是合法 JSON（$RuntimeManifestTarget）：$($_.Exception.Message)"
}
$RuntimeBundleManifestSha = (Get-FileHash -LiteralPath $RuntimeManifestTarget -Algorithm SHA256).Hash.ToLower()
$RuntimeWorkflowSourceFiles = @(Get-ChildItem -LiteralPath $RuntimeWorkflowsSource -Recurse -File)
$RuntimeWorkflowTargetFiles = @(Get-ChildItem -LiteralPath $RuntimeWorkflowsTarget -Recurse -File)
if ($RuntimeWorkflowTargetFiles.Count -ne $RuntimeWorkflowSourceFiles.Count) {
    throw ("随包工作流文件数不符：源 $($RuntimeWorkflowSourceFiles.Count) 个，" +
           "目标 $($RuntimeWorkflowTargetFiles.Count) 个（$RuntimeWorkflowsTarget）")
}
$RuntimeCustomNodeSourceFiles = @(Get-ChildItem -LiteralPath (Join-Path $RuntimeBundleDir $RuntimeCustomNodesDirName) -Recurse -File)
$RuntimeCustomNodeTargetFiles = @(Get-ChildItem -LiteralPath $RuntimeCustomNodesTarget -Recurse -File)
if ($RuntimeCustomNodeTargetFiles.Count -ne $RuntimeCustomNodeSourceFiles.Count) {
    throw ("随包策展节点文件数不符：源 $($RuntimeCustomNodeSourceFiles.Count) 个，" +
           "目标 $($RuntimeCustomNodeTargetFiles.Count) 个（$RuntimeCustomNodesTarget）")
}

# ── ⑦b P-474：构建期生成云工作流注册表 ────────────────────────────────
# 写**组装产物**（$RuntimeBundleTarget），不写 -RuntimeBundleDir 源目录：那可能是
# 用户的 build-input（如 E:\R3.1-...\build-input），构建过程不该往里落字节。
# 生成器在写盘前会拒绝把 --output 指向 comfyui-workflows/（扫描坑，见其模块头）。
Write-Step "⑦b 云工作流注册表 -> resources\$RuntimeBundleResourceDirName\$WorkflowRegistryFileName"
$WorkflowRegistryGenerator = Join-Path $PackagingDir $WorkflowRegistryGeneratorName
Assert-PathExists $WorkflowRegistryGenerator "工作流注册表生成器（$WorkflowRegistryGeneratorName）"
$WorkflowRegistryTarget = Join-Path $RuntimeBundleTarget $WorkflowRegistryFileName
& $PythonRuntime.Exe $WorkflowRegistryGenerator --output $WorkflowRegistryTarget
if ($LASTEXITCODE -ne 0) {
    throw "云工作流注册表生成失败（exit $LASTEXITCODE）：$WorkflowRegistryGenerator"
}
Assert-PathExists $WorkflowRegistryTarget "随包云工作流注册表"
try {
    $WorkflowRegistryJson = Get-Content -LiteralPath $WorkflowRegistryTarget -Encoding UTF8 -Raw |
        ConvertFrom-Json
} catch {
    throw "随包云工作流注册表不是合法 JSON（$WorkflowRegistryTarget）：$($_.Exception.Message)"
}
$WorkflowRegistryRows = @($WorkflowRegistryJson.workflows)
if ($WorkflowRegistryRows.Count -ne $CloudWorkflowRegistryExpectedRows) {
    throw ("云工作流注册表条数不符：期望 $CloudWorkflowRegistryExpectedRows，实际 " +
           "$($WorkflowRegistryRows.Count)（$WorkflowRegistryTarget）")
}
$WorkflowRegistryIds = @($WorkflowRegistryRows | ForEach-Object { [string]$_.id })
foreach ($AcceptanceId in $CloudWorkflowRegistryAcceptanceIds) {
    if ($WorkflowRegistryIds -notcontains $AcceptanceId) {
        throw ("云工作流注册表缺验收夹具 '$AcceptanceId'（现有：$($WorkflowRegistryIds -join ', ')；" +
               "$WorkflowRegistryTarget）")
    }
}
if (Test-Path -LiteralPath (Join-Path $RuntimeWorkflowsTarget $WorkflowRegistryFileName)) {
    throw ("云工作流注册表落进了工作流目录（$RuntimeWorkflowsTarget）——扫描坑：" +
           "WorkflowLibrary.list_workflows 会把它当工作流 load()")
}
$RuntimeBundleArchiveTarget = $null
$RuntimeBundleArchiveBytes = 0
if (-not [string]::IsNullOrWhiteSpace($RuntimeBundleArchive)) {
    $RuntimeBundleArchiveName = Split-Path -Leaf $RuntimeBundleArchive
    $MatchedBundleEntry = $null
    foreach ($TargetProperty in $RuntimeBundleManifestJson.targets.PSObject.Properties) {
        $BundleProperty = $TargetProperty.Value.PSObject.Properties['bundle']
        if ($null -eq $BundleProperty -or $null -eq $BundleProperty.Value) {
            continue
        }
        $FileProperty = $BundleProperty.Value.PSObject.Properties['file']
        if ($null -ne $FileProperty -and [string]$FileProperty.Value -eq $RuntimeBundleArchiveName) {
            $MatchedBundleEntry = $BundleProperty.Value
            break
        }
    }
    if ($null -eq $MatchedBundleEntry) {
        throw ("随包运行时 tar 未被清单引用：$RuntimeBundleArchiveName（清单 $RuntimeBundleManifestSource）")
    }
    $RuntimeBundleArchiveSourceBytes = (Get-Item -LiteralPath $RuntimeBundleArchive).Length
    $SizeProperty = $MatchedBundleEntry.PSObject.Properties['sizeBytes']
    if ($null -eq $SizeProperty) {
        throw "随包运行时 tar 的清单条目缺 sizeBytes：$RuntimeBundleManifestSource"
    }
    if ([long]$SizeProperty.Value -ne $RuntimeBundleArchiveSourceBytes) {
        throw ("随包运行时 tar 字节数与清单不符：清单 $([long]$SizeProperty.Value) 字节，" +
               "实际 $RuntimeBundleArchiveSourceBytes 字节（$RuntimeBundleArchive）")
    }
    $RuntimeBundleArchiveTarget = Join-Path $RuntimeBundleTarget $RuntimeBundleArchiveName
    Copy-Item -LiteralPath $RuntimeBundleArchive -Destination $RuntimeBundleArchiveTarget -Force
    $RuntimeBundleArchiveBytes = (Get-Item -LiteralPath $RuntimeBundleArchiveTarget).Length
    if ($RuntimeBundleArchiveBytes -ne $RuntimeBundleArchiveSourceBytes) {
        throw ("随包运行时 tar 拷贝字节数不符：源 $RuntimeBundleArchiveSourceBytes 字节，" +
               "目标 $RuntimeBundleArchiveBytes 字节（$RuntimeBundleArchiveTarget）")
    }
    $RuntimeBundleIsInternal = $true
    Write-Host ("    随包 tar：$RuntimeBundleArchiveName（$RuntimeBundleArchiveBytes 字节；" +
                "内部候选，含 ComfyUI GPL 代码；公开售卖须换自有 CDN 或法务放行）")
} elseif ($RuntimeBundleManifestText -match '"file://') {
    throw ("运行时清单含 file:// 本地 URL，但未给 -RuntimeBundleArchive：" +
           "$RuntimeBundleManifestSource（会 seed 出指向空气的清单）")
}

# ── ⑦c 运行时八闸（B1，2026-11-14 c1：verifier 必须真接线，不许只活在仓里）──
# Why 放在 tar 拷贝之后、组装后硬闸之前：有 -RuntimeBundleArchive 时对**随包副本**
# 复算 wheels/lock sha；无 tar（CDN 清单）时仍跑 manifest 闸 ④⑥⑦ 并打印 SKIP，
# 不许静默放过。非零退出直接中止，错误行带 verifier 的逐条 FAIL。
Write-Step "⑦c 运行时八闸 -> $RuntimeBundleVerifierName"
$RuntimeBundleVerifier = Join-Path $PackagingDir $RuntimeBundleVerifierName
Assert-PathExists $RuntimeBundleVerifier "运行时八闸校验器（$RuntimeBundleVerifierName）"
$RuntimeVerifyArgs = @("--manifest", $RuntimeManifestTarget)
if ($null -ne $RuntimeBundleArchiveTarget) {
    $RuntimeVerifyArgs += @("--archive", $RuntimeBundleArchiveTarget)
}
# Why 临时 Continue：脚本全局是 Stop。Python 把错误写 stderr 时，PS 5.1 的
# `2>&1` 会把它包成 NativeCommandError；Stop 下会在赋值处直接终止，绕过下面的
# `$LASTEXITCODE` 判定与可读 throw。Continue 只覆盖本次原生调用，随后原样恢复。
$RuntimeVerifyPreviousEap = $ErrorActionPreference
try {
    $ErrorActionPreference = "Continue"
    $RuntimeVerifyOutput = (& $PythonRuntime.Exe $RuntimeBundleVerifier @RuntimeVerifyArgs 2>&1 | Out-String)
    $RuntimeVerifyExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $RuntimeVerifyPreviousEap
}
Write-Host $RuntimeVerifyOutput.TrimEnd()
if ($RuntimeVerifyExit -ne 0) {
    throw ("运行时八闸失败（$RuntimeBundleVerifierName exit $RuntimeVerifyExit）：`n" +
           $RuntimeVerifyOutput.TrimEnd())
}
# verifier 成功行带 lock sha256；有 tar 时进构建记录（无 tar 时 Match 不成功）。
$RuntimeLockShaMatch = [regex]::Match($RuntimeVerifyOutput, 'lock sha256=([0-9a-fA-F]{64})')

# ── ⑦d H3 内存补丁闸（B3，2026-11-14 c1：忘跑 patch 也能出包的同型缺口）──
# Why 对**随包 tar** 再验一次：patch 打在构建输入源上，但「源打了、压包时换了树」
# 只有包内 member 能证明。有 tar 时流式读 comfyui-backend/ComfyUI/comfy/supported_models.py，
# 断言 class MiniMaxH3.memory_usage_factor = 1.0；0.114／缺 member 等原句进错误并中止。
# 无 tar（CDN 清单）时打 SKIP：H3 补丁只能由构建输入保证，本机没有包可验，不许静默。
Write-Step "⑦d H3 内存补丁闸 -> $H3MemoryPatchName"
$H3MemoryPatch = Join-Path $PackagingDir $H3MemoryPatchName
Assert-PathExists $H3MemoryPatch "H3 内存补丁脚本（$H3MemoryPatchName）"
if ($null -ne $RuntimeBundleArchiveTarget) {
    # 同 ⑦c：patch 的失败写 stderr（PatchError），Stop 下会被 NativeCommandError
    # 提前终止；临时 Continue 保住 `$LASTEXITCODE` 与可读 throw。
    $H3PatchPreviousEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        # Why 不用 Out-String 收 stderr：PS 5.1 把原生 stderr 包成 ErrorRecord 后，
        # 渲染会按宿主宽度折行；折点若落在 `实际值=0.114` 中间，下游
        # 「点名实际因子」的断言会假红（实测 -Width 60 断成 "0.11"/"4"；
        # 是否触发取决于行长是否压到折点）。逐项取「$_」再 -join：不折行、宽度无关。
        $H3PatchOutput = (& $PythonRuntime.Exe $H3MemoryPatch --archive $RuntimeBundleArchiveTarget 2>&1 | ForEach-Object { "$_" }) -join "`n"
        $H3PatchExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $H3PatchPreviousEap
    }
    Write-Host $H3PatchOutput.TrimEnd()
    if ($H3PatchExit -ne 0) {
        throw ("H3 内存补丁闸失败（$H3MemoryPatchName --archive exit $H3PatchExit）：`n" +
               $H3PatchOutput.TrimEnd())
    }
} else {
    Write-Host ("    SKIP ⑦d：无随包 tar（CDN 清单），H3 memory_usage_factor 补丁只能" +
                "由构建输入保证；未验包内 supported_models.py（不静默跳过）")
}

# ── ⑦e 加速件 requirements 就位（C7a，2026-11-17）──
# Why 必须在 build_desktop 再验一次：builder 的 --acceleration-requirements 只是
# 输入参数；真 tar 里有没有这个 member、是不是同一份字节，只有随包副本能证明。
Write-Step "⑦e 加速件 requirements 就位"
if ([string]::IsNullOrWhiteSpace($AccelerationRequirements)) {
    Write-Host "    SKIP ⑦e：未传 -AccelerationRequirements（C7 按未就位处理）"
} elseif ($null -eq $RuntimeBundleArchiveTarget) {
    Write-Host "    SKIP ⑦e：无随包 tar（-RuntimeBundleArchive）"
} else {
    $AccelerationRequirementsSha = (Get-FileHash -LiteralPath $AccelerationRequirements -Algorithm SHA256).Hash.ToLower()
    $AccelerationProbeCode = @'
import hashlib, sys, tarfile
archive_path, requirements_path = sys.argv[1], sys.argv[2]
with tarfile.open(archive_path, 'r:gz') as archive:
    member = archive.getmember('comfyui-backend/wheels/acceleration-requirements.txt')
    actual = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
expected = hashlib.sha256(open(requirements_path, 'rb').read()).hexdigest()
print(actual)
raise SystemExit(0 if actual == expected else 3)
'@
    $AccelerationProbePreviousEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $AccelerationProbeOutput = (& $PythonRuntime.Exe -c $AccelerationProbeCode $RuntimeBundleArchiveTarget $AccelerationRequirements 2>&1 | Out-String)
        $AccelerationProbeExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $AccelerationProbePreviousEap
    }
    Write-Host $AccelerationProbeOutput.TrimEnd()
    if ($AccelerationProbeExit -ne 0) {
        throw ("加速件 requirements 就位校验失败（exit $AccelerationProbeExit）：`n" +
               $AccelerationProbeOutput.TrimEnd())
    }
}

# ★ 组装后硬闸（2026-10-28，e1 拍）：runtime-bundle 必须带清单声明的 tar.gz，
# 且字节数与清单 sizeBytes 一致。Why：只给 -RuntimeBundleDir 不给
# -RuntimeBundleArchive 时，若清单 URLs 不是 file://，旧逻辑会静默产出只有
# 清单/工作流的 8KB 目录，真机首启才发现没有 ComfyUI 后端——这闸必须放在出包前。
$DeclaredBundleArchives = @()
foreach ($TargetProperty in $RuntimeBundleManifestJson.targets.PSObject.Properties) {
    $BundleProperty = $TargetProperty.Value.PSObject.Properties['bundle']
    if ($null -eq $BundleProperty -or $null -eq $BundleProperty.Value) { continue }
    $FileProperty = $BundleProperty.Value.PSObject.Properties['file']
    $SizeProperty = $BundleProperty.Value.PSObject.Properties['sizeBytes']
    if ($null -eq $FileProperty -or $null -eq $SizeProperty) { continue }
    $DeclaredBundleArchives += [pscustomobject]@{
        File = [string]$FileProperty.Value
        Size = [long]$SizeProperty.Value
    }
}
if ($DeclaredBundleArchives.Count -eq 0) {
    throw "运行时清单未声明任何 bundle.file+sizeBytes，无法证明随包 tar 完整性：$RuntimeBundleManifestSource"
}
foreach ($DeclaredArchive in $DeclaredBundleArchives) {
    $DeclaredArchivePath = Join-Path $RuntimeBundleTarget $DeclaredArchive.File
    if (-not (Test-Path -LiteralPath $DeclaredArchivePath -PathType Leaf)) {
        throw ("随包运行时 tar 缺失：$DeclaredArchivePath" +
               "（清单声明 $($DeclaredArchive.Size) 字节；是否漏传 -RuntimeBundleArchive？）")
    }
    $DeclaredArchiveBytes = (Get-Item -LiteralPath $DeclaredArchivePath).Length
    if ($DeclaredArchiveBytes -ne $DeclaredArchive.Size) {
        throw ("随包运行时 tar 字节数与清单不符：$DeclaredArchivePath 实际 $DeclaredArchiveBytes 字节，" +
               "清单 $($DeclaredArchive.Size) 字节")
    }
}
$RuntimeBundleTarCount = @(Get-ChildItem -LiteralPath $RuntimeBundleTarget -Filter *.tar.gz -File).Count
if ($RuntimeBundleTarCount -eq 0) {
    throw "packDir runtime-bundle 下没有任何 *.tar.gz：$RuntimeBundleTarget（拒出包）"
}

Write-Host "    清单：$RuntimeBundleManifestBytes 字节（JSON 可解析，无 FILL）"
Write-Host "    工作流：$($RuntimeWorkflowIds.Count) 对（$($RuntimeWorkflowIds -join ', ')）"
if ($NonAcceptancePresent.Count -gt 0) {
    Write-Host "    ★ 非验收项随包：$($NonAcceptancePresent -join ', ')（653P 不验收）"
}
if ($RuntimeBundleIsInternal) {
    Write-Host "    ★ 内测清单：指向公开 CDN、仅内测用；对外发布必须换自有 bundle"
}

Write-Step "⑧ 随箱 opencode -> resources\$OpenCodeDirName"
# Why 只拷固定白名单（不做整目录拷贝）：packaging\opencode\ 里还有 README.md
# （构建说明），它不该出现在客户机 resources 里；白名单也顺带防误拷其他杂物。
$OpenCodeTargetDir = Join-Path $ResourcesDir $OpenCodeDirName
New-Item -ItemType Directory -Force -Path $OpenCodeTargetDir | Out-Null
$OpenCodeFiles = @($OpenCodeBinaryName, $OpenCodeRipgrepName, $OpenCodeNoticeName)
foreach ($fileName in $OpenCodeFiles) {
    $sourcePath = Join-Path $OpenCodeSourceDir $fileName
    $targetPath = Join-Path $OpenCodeTargetDir $fileName
    Copy-Item -LiteralPath $sourcePath -Destination $targetPath -Force
    # 字节数一致 = 没被半截拷贝/杀毒软件截断；opencode 二进制 170 MB，静默截断
    # 会在客户机上变成「spawn 后 health 永远不 healthy」，打包期必须提前响。
    $sourceBytes = (Get-Item -LiteralPath $sourcePath).Length
    $targetBytes = (Get-Item -LiteralPath $targetPath).Length
    if ($targetBytes -ne $sourceBytes) {
        throw ("随箱 opencode 文件字节数不符：$fileName 源 $sourceBytes 字节，" +
               "目标 $targetBytes 字节（$targetPath）")
    }
}
# 产品 agent 配置：源在仓库 opencode\，目标与 exe 同目录。拷后当场验三件
# （字节一致 / JSON 可解析 / 关键键），坏配置装进包 = 客户机上聊天 fail-closed 或
# 回落到内置 agent——两种都比打包期报错贵。
$OpenCodeConfigTarget = Join-Path $OpenCodeTargetDir $OpenCodeConfigName
Copy-Item -LiteralPath $OpenCodeConfigSource -Destination $OpenCodeConfigTarget -Force
$OpenCodeConfigSourceBytes = (Get-Item -LiteralPath $OpenCodeConfigSource).Length
$OpenCodeConfigTargetBytes = (Get-Item -LiteralPath $OpenCodeConfigTarget).Length
if ($OpenCodeConfigTargetBytes -ne $OpenCodeConfigSourceBytes) {
    throw ("随箱 opencode 配置字节数不符：源 $OpenCodeConfigSourceBytes 字节，" +
           "目标 $OpenCodeConfigTargetBytes 字节（$OpenCodeConfigTarget）")
}
try {
    $OpenCodeConfig = Get-Content -LiteralPath $OpenCodeConfigTarget -Encoding UTF8 -Raw | ConvertFrom-Json
} catch {
    throw "随箱 opencode 配置不是合法 JSON（$OpenCodeConfigTarget）：$($_.Exception.Message)"
}
$OpenCodeConfigAgentName = [string](Get-JsonPropertyOrNull $OpenCodeConfig "default_agent")
$OpenCodeConfigAgentTable = Get-JsonPropertyOrNull $OpenCodeConfig "agent"
$OpenCodeConfigMediaAgent = Get-JsonPropertyOrNull $OpenCodeConfigAgentTable "media-agent"
if ([string]::IsNullOrWhiteSpace($OpenCodeConfigAgentName)) {
    throw "随箱 opencode 配置缺 default_agent（$OpenCodeConfigTarget）"
}
if ($OpenCodeConfigAgentName -ne "media-agent") {
    throw "随箱 opencode 配置的 default_agent 必须是 media-agent（实际：$OpenCodeConfigAgentName）"
}
if ($null -eq $OpenCodeConfigMediaAgent -or
    [string](Get-JsonPropertyOrNull $OpenCodeConfigMediaAgent "mode") -ne "primary") {
    throw "随箱 opencode 配置的 media-agent 不是 primary（$OpenCodeConfigTarget）"
}
$OpenCodeConfigTools = Get-JsonPropertyOrNull $OpenCodeConfigMediaAgent "tools"
if ($null -eq $OpenCodeConfigTools -or (Get-JsonPropertyOrNull $OpenCodeConfigTools "*") -ne $false) {
    throw "随箱 opencode 配置的 tools['*'] 必须为 false（$OpenCodeConfigTarget）"
}
$OpenCodeConfigSha = (Get-FileHash -LiteralPath $OpenCodeConfigTarget -Algorithm SHA256).Hash.ToLower()
$OpenCodeExeTarget = Join-Path $OpenCodeTargetDir $OpenCodeBinaryName
$OpenCodeExeBytes = (Get-Item -LiteralPath $OpenCodeExeTarget).Length
if ($OpenCodeExeBytes -lt 1MB) {
    # 与 desktop\backend.js 的 OPENCODE_MIN_BINARY_BYTES（1e6）同阈值：
    # 占位文件/半截下载不能当脑。
    throw "随箱 opencode 二进制体积异常（$OpenCodeExeBytes 字节，至少 1 MB）：$OpenCodeExeTarget"
}
$OpenCodeExeSha = (Get-FileHash -LiteralPath $OpenCodeExeTarget -Algorithm SHA256).Hash.ToLower()
$OpenCodeRipgrepSha = (Get-FileHash -LiteralPath (Join-Path $OpenCodeTargetDir $OpenCodeRipgrepName) -Algorithm SHA256).Hash.ToLower()
$OpenCodeNoticeBytes = (Get-Item -LiteralPath (Join-Path $OpenCodeTargetDir $OpenCodeNoticeName)).Length
Write-Host "    $OpenCodeBinaryName：$OpenCodeExeBytes 字节 sha256=$OpenCodeExeSha"
Write-Host "    $OpenCodeRipgrepName：sha256=$OpenCodeRipgrepSha；$OpenCodeNoticeName：$OpenCodeNoticeBytes 字节"
Write-Host "    $OpenCodeConfigName：$OpenCodeConfigTargetBytes 字节（JSON 可解析，default_agent=$OpenCodeConfigAgentName）sha256=$OpenCodeConfigSha"

Write-Step "⑨ 本地 TTS worker -> resources\$WorkersResourceDirName"
# Why 整目录复制 staging：staging 由 build_local_worker.ps1 唯一生成（白名单依赖＋
# NOTICE），这里不做第二次筛选——两处各筛一次就会出现「构建期对、运行期缺」。
$WorkersTargetDir = Join-Path $ResourcesDir $WorkersResourceDirName
Copy-DirectoryContents $LocalWorkerDir $WorkersTargetDir
# 复制后当场验：源文件字节一致 ＋ 文件数一致（防半截拷贝）。
$WorkerSourceFiles = @(
    @{ Relative = $WorkerPathsFileName; Target = (Join-Path $WorkersTargetDir $WorkerPathsFileName) },
    @{ Relative = "$WorkerPackageDirName\$WorkerEntryFileName"; Target = (Join-Path $WorkersTargetDir "$WorkerPackageDirName\$WorkerEntryFileName") },
    @{ Relative = $WorkerNoticeFileName; Target = (Join-Path $WorkersTargetDir $WorkerNoticeFileName) }
)
foreach ($WorkerFile in $WorkerSourceFiles) {
    $sourcePath = Join-Path $LocalWorkerDir $WorkerFile.Relative
    $sourceBytes = (Get-Item -LiteralPath $sourcePath).Length
    $targetBytes = (Get-Item -LiteralPath $WorkerFile.Target).Length
    if ($targetBytes -ne $sourceBytes) {
        throw ("本地 TTS worker 文件字节数不符：$($WorkerFile.Relative) 源 $sourceBytes 字节，" +
               "目标 $targetBytes 字节（$($WorkerFile.Target)）")
    }
}
$WorkerStagingFiles = @(Get-ChildItem -LiteralPath $LocalWorkerDir -Recurse -File -Force)
$WorkerTargetFiles = @(Get-ChildItem -LiteralPath $WorkersTargetDir -Recurse -File -Force)
if ($WorkerTargetFiles.Count -ne $WorkerStagingFiles.Count) {
    throw ("本地 TTS worker 文件数不符：staging $($WorkerStagingFiles.Count) 个，" +
           "目标 $($WorkerTargetFiles.Count) 个（$WorkersTargetDir）")
}
$WorkerTargetSitePackages = Join-Path $WorkersTargetDir $WorkerSitePackagesDirName
$WorkerSitePackagesFiles = @(Get-ChildItem -LiteralPath $WorkerTargetSitePackages -Recurse -File -Force)
$WorkerSitePackagesSizeMib = [math]::Round((($WorkerSitePackagesFiles | Measure-Object -Property Length -Sum).Sum / 1MB), 2)
$WorkerServerTarget = Join-Path $WorkersTargetDir "$WorkerPackageDirName\$WorkerEntryFileName"
$WorkerServerBytes = (Get-Item -LiteralPath $WorkerServerTarget).Length
$WorkerServerSha = (Get-FileHash -LiteralPath $WorkerServerTarget -Algorithm SHA256).Hash.ToLower()
$WorkerPathsSha = (Get-FileHash -LiteralPath (Join-Path $WorkersTargetDir $WorkerPathsFileName) -Algorithm SHA256).Hash.ToLower()
$WorkerNoticeBytes = (Get-Item -LiteralPath (Join-Path $WorkersTargetDir $WorkerNoticeFileName)).Length
Write-Host "    $WorkerPackageDirName\$WorkerEntryFileName：$WorkerServerBytes 字节 sha256=$WorkerServerSha"
Write-Host "    site-packages：$($WorkerSitePackagesFiles.Count) 文件 / $WorkerSitePackagesSizeMib MiB；$WorkerNoticeFileName：$WorkerNoticeBytes 字节"

# ---------------------------------------------------------------- 布局断言
Write-Step "布局断言"
& (Join-Path $PackagingDir "verify_desktop_layout.ps1") -PackDir $PackDir
if ($LASTEXITCODE -ne 0) {
    throw "布局断言失败（exit $LASTEXITCODE）——不许把不完整的目录交给 vpk"
}

# ---------------------------------------------------------------- 读数
Write-Step "记录读数"
$PackFiles = @(Get-ChildItem -LiteralPath $PackDir -Recurse -File -Force)
$PackSizeMib = [math]::Round((($PackFiles | Measure-Object -Property Length -Sum).Sum / 1MB), 2)
$MainExeSha = (Get-FileHash -LiteralPath (Join-Path $PackDir $MainExeName) -Algorithm SHA256).Hash.ToLower()
$BackendExeSha = (Get-FileHash -LiteralPath $BackendExe -Algorithm SHA256).Hash.ToLower()
$WebIndexSha = (Get-FileHash -LiteralPath (Join-Path $WebDistDir "index.html") -Algorithm SHA256).Hash.ToLower()
$PythonRuntimeFiles = @(Get-ChildItem -LiteralPath $PythonRuntimeTarget -Recurse -File -Force)
$PythonRuntimeSizeMib = [math]::Round((($PythonRuntimeFiles | Measure-Object -Property Length -Sum).Sum / 1MB), 2)
$PythonLicenseSha = (Get-FileHash -LiteralPath (Join-Path $PythonRuntimeTarget "LICENSE.txt") -Algorithm SHA256).Hash.ToLower()
$PythonCryptoDllText = (@("libcrypto-3.dll", "libssl-3.dll") | ForEach-Object {
    $CryptoPath = Join-Path $PythonRuntimeTarget $_
    "$_ $((Get-Item -LiteralPath $CryptoPath).Length)B sha256:$((Get-FileHash -LiteralPath $CryptoPath -Algorithm SHA256).Hash.ToLower())"
}) -join "；"
$VelopackVersion = [string](Get-Content -LiteralPath (Join-Path $VelopackPackageDir "package.json") -Encoding UTF8 -Raw | ConvertFrom-Json).version
$ModelPackManifestSha = (Get-FileHash -LiteralPath $ModelPackManifestTarget -Algorithm SHA256).Hash.ToLower()

$RuntimeBundleTargetVersions = @()
foreach ($TargetProperty in $RuntimeBundleManifestJson.targets.PSObject.Properties) {
    $BundleProperty = $TargetProperty.Value.PSObject.Properties['bundle']
    if ($null -eq $BundleProperty -or $null -eq $BundleProperty.Value) {
        continue
    }
    $VersionProperty = $BundleProperty.Value.PSObject.Properties['version']
    $BuildIdProperty = $BundleProperty.Value.PSObject.Properties['buildId']
    $VersionText = if ($null -ne $VersionProperty) { [string]$VersionProperty.Value } else { "?" }
    $BuildIdText = if ($null -ne $BuildIdProperty) { [string]$BuildIdProperty.Value } else { "?" }
    $RuntimeBundleTargetVersions += "$($TargetProperty.Name)=$VersionText/$BuildIdText"
}
$RuntimeBundleTargetVersionText = $RuntimeBundleTargetVersions -join "；"

$Record = [System.Collections.Generic.List[string]]::new()
$Record.Add("StardustCanvas 桌面组装记录（vpk --packDir）")
$Record.Add("组装时刻: $((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))")
$Record.Add("输出根: $DistRoot")
$Record.Add("输出根决策: $DistRootDecisionLabel（$($DistRootDecision.Reason)；最长输出路径 $($DistRootDecision.ProbeLength) 字符，上限 $TraditionalMaxPathChars；默认根 $DefaultDistRoot；短根候选 $ShortDistRoot）")
$Record.Add("packDir: $PackDir")
$Record.Add("packDir 规模: $($PackFiles.Count) 文件 / $PackSizeMib MiB")
$Record.Add("版本: $Version")
$Record.Add("packId: $PackId  |  packTitle: $PackTitle  |  mainExe: $MainExeName  |  channel: $Channel")
$Record.Add("velopack npm: $VelopackVersion")
$Record.Add("$MainExeName sha256: $MainExeSha")
$Record.Add("canvas-gateway.exe sha256: $BackendExeSha")
$Record.Add("web/dist/index.html sha256: $WebIndexSha")
$Record.Add("随包 Python: CPython $($PythonRuntime.Version) @ $($PythonRuntime.Root) -> resources\$PythonRuntimeResourceDirName（$($PythonRuntimeFiles.Count) 文件 / $PythonRuntimeSizeMib MiB）")
$Record.Add("随包 Python 许可证: resources\$PythonRuntimeResourceDirName\LICENSE.txt sha256: $PythonLicenseSha")
$Record.Add("随包 Python OpenSSL 根 DLL: $PythonCryptoDllText")
$Record.Add("模型包清单: resources\$ModelPackManifestRelativePath（源 packaging\$ModelPackManifestRelativePath，$ModelPackManifestBytes 字节）sha256: $ModelPackManifestSha")
$Record.Add("随箱 opencode: resources\$OpenCodeDirName（源 packaging\$OpenCodeDirName；$OpenCodeBinaryName $OpenCodeExeBytes 字节 sha256: $OpenCodeExeSha；$OpenCodeRipgrepName sha256: $OpenCodeRipgrepSha；$OpenCodeNoticeName $OpenCodeNoticeBytes 字节；$OpenCodeConfigName $OpenCodeConfigTargetBytes 字节 sha256: $OpenCodeConfigSha）")
$Record.Add("本地 TTS worker: resources\$WorkersResourceDirName（源 $LocalWorkerDir；$WorkerPackageDirName\$WorkerEntryFileName $WorkerServerBytes 字节 sha256: $WorkerServerSha；$WorkerPathsFileName sha256: $WorkerPathsSha；site-packages $($WorkerSitePackagesFiles.Count) 文件 / $WorkerSitePackagesSizeMib MiB；$WorkerNoticeFileName $WorkerNoticeBytes 字节）")
$Record.Add("运行时清单: resources\$RuntimeBundleResourceDirName\$RuntimeBundleManifestName（源 $RuntimeBundleManifestSource，$RuntimeBundleManifestBytes 字节）sha256: $RuntimeBundleManifestSha")
$Record.Add("运行时清单版本: version=$([string]$RuntimeBundleManifestJson.version)；targets=$RuntimeBundleTargetVersionText")
if ($RuntimeLockShaMatch.Success) {
    $Record.Add("随包 tar 内 environment.lock.json sha256: $($RuntimeLockShaMatch.Groups[1].Value.ToLower())")
}
if ($null -ne $AccelerationRequirementsSha) {
    $Record.Add("加速件 requirements: $AccelerationRequirements sha256: $AccelerationRequirementsSha")
}
if ($null -ne $RuntimeBundleArchiveTarget) {
    $Record.Add("随包运行时 tar: resources\$RuntimeBundleResourceDirName\$RuntimeBundleArchiveName（$RuntimeBundleArchiveBytes 字节；sha256 见清单，布局断言核对；内部候选，含 ComfyUI GPL 代码，公开售卖须换自有 CDN 或法务放行）")
}
$RuntimeBundleSourceDeclaration = if ($null -ne $RuntimeBundleArchiveTarget) {
    "P-217b 内部候选：version=$([string]$RuntimeBundleManifestJson.version)；随包 tar，首启改写为 file://；含 ComfyUI GPL 代码，仅内部候选，公开售卖须换自有 CDN/法务"
} elseif ($RuntimeBundleIsInternal) {
    "653P 内测清单：指向公开 CDN、仅内测用；对外发布必须替换为自有 backend bundle"
} else {
    "非内测清单（CDN）"
}
$Record.Add("运行时清单来源声明: $RuntimeBundleSourceDeclaration")
$NonAcceptanceRecordText = if ($NonAcceptancePresent.Count -gt 0) { "；非验收项随包：$($NonAcceptancePresent -join ', ')" } else { "" }
$Record.Add("本地工作流: resources\$RuntimeBundleResourceDirName\$RuntimeWorkflowsDirName（$($RuntimeWorkflowIds.Count) 对：$($RuntimeWorkflowIds -join ', ')；验收项 $($RuntimeWorkflowAcceptanceIds -join '/')$NonAcceptanceRecordText）")
$Record.Add("界面新鲜度: index.html $($WebDistIndex.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))；最新非测试源 $NewestWebSourceText")
Set-Content -LiteralPath $RecordPath -Value ($Record -join [Environment]::NewLine) -Encoding utf8
$Record | ForEach-Object { Write-Host $_ }
Write-Host "读数已写入：$RecordPath"

if ($SkipVpk) {
    Write-Step "完成（-SkipVpk：未调用 vpk pack）"
    exit 0
}

# ---------------------------------------------------------------- vpk pack
Write-Step "vpk 版本校验（CLI 与 npm 包必须同版）"
# ★ 2026-10-19 回源实测：vpk 1.2.161 **没有** `--version` 子选项（会报
#   "Unrecognized command or argument '--version'"）；版本号印在 `vpk --help`
#   首行「Velopack CLI 1.2.161, ...」。这里以 help 首行为准，取不到再退回 exe 的
#   ProductVersion（FileVersion 带构建号、ProductVersion 带 commit 后缀）。
$VpkCommand = Get-Command vpk -ErrorAction SilentlyContinue
if ($null -eq $VpkCommand) {
    throw ("找不到 vpk。装法：dotnet tool install --global vpk --version $VelopackVersion；" +
           "并把 %USERPROFILE%\.dotnet\tools 加进 PATH（标准：troubleshooting-faq）。")
}
$VpkHelpText = ((& vpk --help) 2>&1 | Out-String)
$VpkVersionMatch = [regex]::Match($VpkHelpText, 'Velopack CLI (\d+\.\d+\.\d+)')
if ($VpkVersionMatch.Success) {
    $VpkVersionCore = $VpkVersionMatch.Groups[1].Value
} else {
    $VpkVersionCore = ((Get-Item -LiteralPath $VpkCommand.Source).VersionInfo.ProductVersion -split '[+\s]')[0]
}
if ($VpkVersionCore -ne $VelopackVersion) {
    throw "vpk 版本（$VpkVersionCore）与 velopack npm（$VelopackVersion）不一致，拒打（版本必须配对）"
}
Write-Host "    vpk $VpkVersionCore / velopack npm $VelopackVersion"

Write-Step "vpk pack（未签名冒烟包）"
if ($CleanReleases -and (Test-Path -LiteralPath $ReleasesDir)) {
    Write-Host "    -CleanReleases：清空 $ReleasesDir"
    Remove-Item -LiteralPath $ReleasesDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $ReleasesDir | Out-Null
# 参数逐条来自 `vpk pack -H`（2026-10-19 回源）：
#   --packId/--packVersion/--packDir 必填；--mainExe 是「文件名，不是路径」；
#   --delta 缺省就是 BestSpeed（显式写出来让命令可读）；
#   --runtime win-x64：★ 实测不给它时 vpk 会警告 "defaulting to x86"，
#     且 nupkg 内 `lib/app/sq.version` 的 `<rid>` 落成 `win`（不是 `win-x64`）——
#     这是「装上了但元数据错」的一类静默偏差，必须显式给。
#   --noPortable：首包只出安装器 + nupkg，不出 Portable ZIP（产品方向不以 ZIP 为主形态；
#   需要排障包时去掉这个开关即可）。
#   --icon（2026-10-28 logo 换新增）：Setup.exe／Update.exe／安装对话框的图标。
#   依据＝Velopack 官方打包文档 packaging-installer.mdx:14（官方文档本地副本）
#   「sets the .ico on Update.exe and Setup.exe (and also the icon of any dialogs shown)」。
#   ★ 它**不**改主 exe 内嵌图标：StardustCanvas.exe 已在步骤②由 `scripts/set-main-icon.js`
#   写入同一份 stardust.ico；桌面/开始菜单快捷方式读的就是那份资源。
#   构建点首跑时若 vpk 报未知参数，按 `vpk pack -H` 现查订正。
$VpkArgs = @(
    "pack",
    "--packId", $PackId,
    "--packVersion", $Version,
    "--packDir", $PackDir,
    "--mainExe", $MainExeName,
    "--packTitle", $PackTitle,
    "--packAuthors", $PackAuthors,
    "--icon", (Join-Path $DesktopDir "$WindowIconDirName\$WindowIconFileName"),
    "--channel", $Channel,
    "--runtime", "win-x64",
    "--outputDir", $ReleasesDir,
    "--delta", "BestSpeed",
    "--noPortable"
)
Write-Host ("    vpk " + ($VpkArgs -join " "))
& vpk @VpkArgs
if ($LASTEXITCODE -ne 0) {
    throw "vpk pack 失败（exit $LASTEXITCODE）"
}

# ---------------------------------------------------------------- 产物静态检查
Write-Step "产物静态检查"
# 手动 delta 更新必须走 patch→full→备份→apply→验收/回滚；把安全脚本一并放进 releases。
# Why：直接把 delta 交给 `Update.exe apply` 会展开未打补丁的内容（E96-Ⅰ-1）。
Copy-Item -LiteralPath (Join-Path $PackagingDir "apply_delta_update.ps1") -Destination (Join-Path $ReleasesDir "apply_delta_update.ps1") -Force
$ReleaseFiles = @(Get-ChildItem -LiteralPath $ReleasesDir -File -Recurse)
if ($ReleaseFiles.Count -eq 0) { throw "vpk pack 成功但 releases 目录为空" }
if (-not (Test-Path -LiteralPath (Join-Path $ReleasesDir "apply_delta_update.ps1") -PathType Leaf)) {
    throw "releases 下缺 apply_delta_update.ps1（delta 安全更新入口）"
}

# vpk 的命名是 `<packId>-<channel>-Setup.exe`（不是裸 Setup.exe；2026-10-19 实测）。
$SetupExe = $ReleaseFiles | Where-Object { $_.Name -like "*-Setup.exe" } | Select-Object -First 1
if ($null -eq $SetupExe) { throw "releases 下缺 *-Setup.exe" }

# ★ 按当前版本精确选 full 包，不再 `Select-Object -First 1`：
# Why：releases 会保留历史 full 包（delta 基线/回滚用），按目录顺序取第一个会静默
# 命中旧包——R2.2 的 0.1.2 构建记录因此读成了 0.1.0（记录错，包本身没错）。
# 选择逻辑在 build_record_helpers.ps1；找不到当前版本就 throw，绝不退回旧包。
$FullNupkgPath = Get-FullNupkgPathForVersion -ReleasesDir $ReleasesDir -PackId $PackId -Version $Version
Write-Host "    full nupkg：$(Split-Path -Leaf $FullNupkgPath)"

# sq.version 是**安装后 current\ 里的「已应用版本」凭证**，vpk 不把它放在 releases 根，
# 而是打进 nupkg 的 lib/app/sq.version。这里直接从包里读出来记账 + 断言 RID。
# Why 断言 RID：不给 --runtime 时 vpk 会静默把 `<rid>` 落成 `win`（实测），
# 包能装但元数据不是 win-x64——这类偏差不会让打包失败，只能靠断言响。
$SqVersionText = Get-NupkgSqVersionText -NupkgPath $FullNupkgPath
$RidMatch = [regex]::Match($SqVersionText, '<rid>([^<]+)</rid>')
if (-not $RidMatch.Success -or $RidMatch.Groups[1].Value -ne "win-x64") {
    $actualRid = if ($RidMatch.Success) { $RidMatch.Groups[1].Value } else { "(无 rid 字段)" }
    throw "sq.version 的 rid 不是 win-x64（实际：$actualRid）——检查 vpk 是否带了 --runtime win-x64"
}

$ReleaseLines = [System.Collections.Generic.List[string]]::new()
$ReleaseLines.Add("")
$ReleaseLines.Add("vpk pack 产物（未签名）：")
foreach ($file in ($ReleaseFiles | Sort-Object FullName)) {
    $relative = $file.FullName.Substring($ReleasesDir.Length).TrimStart('\')
    $ReleaseLines.Add("  $relative  $([math]::Round($file.Length / 1MB, 2)) MiB")
}
$ReleaseLines.Add("sq.version 内容（nupkg 内 lib/app/sq.version）：")
$ReleaseLines.Add($SqVersionText.TrimEnd())
$ReleaseLines.Add("★ 未签名冒烟包：对外发布前必须签名（证书/HSM 路线待拍）。")
$ReleaseLines | ForEach-Object { Write-Host $_ }
Add-Content -LiteralPath $RecordPath -Value ($ReleaseLines -join [Environment]::NewLine) -Encoding utf8

Write-Step "完成"
exit 0
