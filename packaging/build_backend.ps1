<#
  build_backend.ps1 -- 后端网关（canvas-core）的 Nuitka 打包脚本。

  ## 它回答什么问题
  「这个应用能不能装到一台没有我们开发环境的机器上，起得来？」——本脚本只负责
  **产出可搬走的编译产物**；「搬走之后起不起得来」由 probe_bare.py 记录证据。

  ## 用法
      powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_backend.ps1
      本地日常：用项目根 `.venv\Scripts\python.exe`（当前 3.14）。
      powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_backend.ps1 -Release -SentinelString "<标记>"
      发版：优先项目根 `.venv312\Scripts\python.exe`（固定 3.12），版本不符 exit 2；
            并且必须通过 `packaging\requirements-3.12.lock` 的锁校验（P-153b），
            锁缺失/格式不对/包数或正文 SHA256 不符/环境与锁不一致，一律 exit 2。
      `-PythonExe <path>` 可显式覆盖（最高优先级，测试/特殊环境用）。
  产物落：<OutputRoot>\out\launcher.dist\canvas-gateway.exe（缺省 OutputRoot 见下）
  构建记录（命令、耗时、sha256）：<OutputRoot>\build-record.txt

  ## 参数两条活出处（为什么是这些值）
  * Nuitka 4.2.2 + `--python-flag=no_docstrings`：账 119 实测的两条结论
    （docstring 泄漏率 0.0%、exe 反小 3MB；产品化检查清单「打包」行判据②）。
  * `--include-data-dir` 两条迁移目录：账 119 坑清单第 2 条的**治本**做法
    （试验当时只有 asset_center 一处 .sql；现在 vault_store 侧有 13 个迁移，
    两处都要随包，缺任一处 = 那块路由 503）。
  * web/dist 一并随包：后端 `install_web_serving` 会把它挂成静态面
    （缺失时只挂 API、界面打不开）；随包位置与 `STARDUST_WEB_DIST_DIR` 的对应关系
    写在 README「产物布局」一节。
  * `vendor/ffmpeg`（ffmpeg.exe + ffprobe.exe，约 158 MiB）一并随包：2026-10-17
    用户定案——卖出去的机器上没有可借用的安装目录，媒体功能必须靠包内这份；程序侧
    解析顺序 env > 包内 > PATH（`canvas/ffmpeg_tools.py` 的 `configured_path`）。
    ★ 用 `--include-raw-dir`（data-dir 会静默跳过 `.exe`）。自检逐 exe 点名，
    缺了就 `exit 2`。
  * 发版依赖锁（P-153b）：`packaging\requirements-3.12.lock` 是发版构建依赖的唯一
    事实来源。-Release 先校验锁文件身份（存在/格式/50 包/正文与全文件 SHA256），
    再用 `pip freeze --exclude-editable` 校验当前解释器环境与锁逐包一致；任一不符
    exit 2。开发路径（非 -Release）不读锁、不改开发者环境。

  ★ 本脚本不碰仓库源码：只在 <OutputRoot>（缺省 %TEMP%）下建东西、只读仓库。
#>
[CmdletBinding()]
param(
    # 产物与中间盘的落点。Why 缺省放 %TEMP% 不放仓库：中间盘 ~500MB，仓库盘不该背它。
    [string]$OutputRoot = "$env:TEMP\canvas-packaging",
    [string]$NuitkaVersion = "4.2.2",
    # 显式覆盖 Python 解释器路径（最高优先级；测试/特殊环境用）。
    [string]$PythonExe = "",
    # 跳过一次性的 Nuitka 安装（已装过、离线重编时用）。
    [switch]$SkipNuitkaInstall,
    # 明知随包界面是旧构建的放行开关（**默认不许**把旧界面打进包）——理由见下面「新鲜度判据」。
    [switch]$AllowStaleWebDist,
    # 构建后哨兵：exe 里必须命中的字符串（只在当前源树存在的标记，如新路由/新常量）。
    # Why：venv 的 editable `.pth` 指向它安装时的树；在 worktree 里构建时若 PYTHONPATH
    # 不带 `$SrcDir`，Nuitka 会**静默编译冻结树**（P-130，2026-10-20 实测：exe 与旧包
    # 同规模、新路由 0 命中、POST 405）。不给就跳过；发版构建必须给。
    [string]$SentinelString = "",
    # 发版闸（P-130）：强制「干净提交＋哨兵必给且必命中」，任一不满足 exit 2。
    # 日常构建不加它；发版命令一律带 -Release。
    [switch]$Release
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# ---------------------------------------------------------------- 路径解析
# 全部从 $PSScriptRoot 反推，不读 cwd（#54：站错目录静默答错的先例）。
$PackagingDir = $PSScriptRoot
$ProjectRoot = Split-Path -Parent $PackagingDir          # 仓库根
# Python 解释器解析（优先级从高到低）：
#   1) -PythonExe 显式覆盖；
#   2) -Release 且项目根下 .venv312 存在 → 发版固定 3.12；
#   3) 其余 → .venv（本地日常，当前 3.14）。
# Why：发版产物只认 3.12 工具链（本地 3.14 只服务开发），两条链分开、互不覆盖。
$DefaultPythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$ReleasePythonExe = Join-Path $ProjectRoot ".venv312\Scripts\python.exe"
if ($PythonExe) {
    $ResolvedPython = $PythonExe
} elseif ($Release -and (Test-Path -LiteralPath $ReleasePythonExe)) {
    $ResolvedPython = $ReleasePythonExe
} else {
    $ResolvedPython = $DefaultPythonExe
}
$SrcDir = Join-Path $ProjectRoot "src"
$Launcher = Join-Path $PackagingDir "launcher.py"
$WebDist = Join-Path $ProjectRoot "web\dist"
# 随包媒体工具（2026-10-17 用户定案：FFMPEG 随包，约 158 MiB，体积用户已拍板）。
# 落点与 `web/dist` 同一条规矩：源码树里的相对位置 = 产物里的相对位置 ⇒ `vendor/ffmpeg`。
$VendorFfmpeg = Join-Path $ProjectRoot "vendor\ffmpeg"
$OutDir = Join-Path $OutputRoot "out"
$NuitkaLibs = Join-Path $OutputRoot "nuitka-libs"
$RecordPath = Join-Path $OutputRoot "build-record.txt"

# ---------------------------------------------------------------- 依赖锁（P-153b）
# 发版构建依赖的唯一事实来源＝packaging\requirements-3.12.lock（P-153 锁）。
# Why 只读锁、不内嵌 50 个包：锁是唯一事实来源；脚本里再抄一份清单，两份一漂就
# 不知道信谁。下面的期望 SHA/包数是「锁的身份」，不是锁正文的第二份副本。
$LockPath = Join-Path $PackagingDir "requirements-3.12.lock"
$LockExpectedPackageCount = 50
# 正文口径与 P-153 账本一致：锁头/空行去掉后，50 个包行按 LF 连接、末尾带一个 LF。
$LockExpectedBodySha256 = "A862C0F7DBD4B0996A77CFD67A706AD7173F1C29FF542F71F29DAD5ECC4B6C1F"
# 全文件口径：CRLF 归一成 LF 后的完整 57 行（7 锁头＋50 包）。
$LockExpectedFileSha256 = "848BB311E4793698FA4346604181A05ED6B2A52EC19CE928918F87E2088868CA"
# 环境对账不一致时最多逐条打印的差异数（只影响诊断输出，不影响判据）。
$LockDiffPreviewLimit = 10

function Write-Step([string]$Text) { Write-Host "==> $Text" }

function Assert-PathExists([string]$Path, [string]$What) {
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "$What 不存在：$Path"
    }
}

# 发版硬闸（P-160）：拒绝 embeddable CPython。
# Why：embeddable 发行版不带完整标准库目录（Lib/）、头文件（include/）、导入库（libs/）和
# venv 模块——标准库大半压在 python312.zip 里。Nuitka 4.2.2 在这种解释器上会“编译成功”，
# 但按 sys.path 收集不到 zip 里的 stdlib，产物运行即缺模块（0.1.3 Gate A 的 A4/A9：
# json.decoder 没进包，bare probe 起不来）。
# 判据（任一命中即拒，exit 2）：
#   ① 解释器目录 / sys.prefix / sys.base_prefix 下存在 python312._pth（embeddable 的路径重定向文件）；
#   ② 同上位置存在 python312.zip（embeddable 的标准库压缩包）；
#   ③ `import venv` 失败（官方完整 CPython 必带 venv；embeddable 不带）。
# Why 同时看 interpreter 目录与 base_prefix：-Release 的 .venv312\Scripts\python.exe 可能是
# virtualenv 从 embeddable 基础解释器派生的——它会把 python312.zip 复制进 Scripts\、并把
# base_prefix 指到 Scripts\；只看 venv 根目录会漏（canvas-core 的 .venv312 实测就是这种形状，
# 且 venv 模块被 virtualenv 补齐了，只查 `import venv` 也会漏）。
function Assert-FullCpythonForRelease([string]$PythonPath, [string]$VersionText) {
    $Reasons = [System.Collections.Generic.List[string]]::new()

    # 解释器自报 prefix/base_prefix（embeddable 也能执行到 sys）；这一步失败不提前退出：
    # 仍要按解释器目录查标记，并让 venv 探针给出结论。
    $PrefixLines = @(& $PythonPath -c "import sys; print(sys.prefix); print(sys.base_prefix)" 2>$null)
    $PrefixExit = $LASTEXITCODE
    $PythonDir = Split-Path -Parent ([System.IO.Path]::GetFullPath($PythonPath))
    $SearchDirs = [System.Collections.Generic.List[string]]::new()
    $SearchDirs.Add($PythonDir)
    if ($PrefixExit -eq 0) {
        foreach ($PrefixLine in $PrefixLines) {
            $PrefixText = ([string]$PrefixLine).Trim()
            if ($PrefixText -and (Test-Path -LiteralPath $PrefixText -PathType Container)) { $SearchDirs.Add($PrefixText) }
        }
    }

    $EmbeddableMarkers = @('python312._pth', 'python312.zip')
    $SeenDirs = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($SearchDir in $SearchDirs) {
        $FullDir = [System.IO.Path]::GetFullPath($SearchDir)
        if (-not $SeenDirs.Add($FullDir)) { continue }
        foreach ($Marker in $EmbeddableMarkers) {
            $MarkerPath = Join-Path $FullDir $Marker
            if (Test-Path -LiteralPath $MarkerPath -PathType Leaf) {
                $Reasons.Add("发现 embeddable 标记：$MarkerPath")
            }
        }
    }

    # venv 探针：Python 侧吞掉异常并以退出码回报，避免 PowerShell 5.1 把 traceback 转成
    # NativeCommandError（$ErrorActionPreference='Stop' 下会中断成非 2 的报错）。
    $VenvProbe = @(
        'import sys'
        'try:'
        '    import venv'
        'except Exception:'
        '    sys.exit(3)'
        'sys.exit(0)'
    ) -join "`n"
    & $PythonPath -c $VenvProbe 2>$null
    if ($LASTEXITCODE -ne 0) {
        $Reasons.Add("import venv 失败（exit $LASTEXITCODE）")
    }

    if ($Reasons.Count -gt 0) {
        [Console]::Error.WriteLine("embeddable CPython 不支持（P-160）：$VersionText @ $PythonPath")
        foreach ($Reason in $Reasons) { [Console]::Error.WriteLine("  - $Reason") }
        [Console]::Error.WriteLine("embeddable 发行版不带完整标准库（Lib/DLLs）、头文件（include）、导入库（libs）和 venv；")
        [Console]::Error.WriteLine("Nuitka 会「编译成功但运行缺 stdlib」（0.1.3 Gate A：json.decoder 缺失）。")
        [Console]::Error.WriteLine("请用官方完整 CPython 3.12.9（含 Lib/DLLs/include/libs/venv）重建 venv 后重试。")
        exit 2
    }
}

# 把锁文件按「CRLF → LF」归一后返回字节。
# Why：仓库 core.autocrlf=true，干净检出可能按 CRLF 落盘；P-153 账本的两枚 SHA
# 都是对 LF 内容算的。不归一会把一份正确的锁判成坏锁（假红）。
function Get-LockNormalizedBytes([string]$Path) {
    $Raw = [System.IO.File]::ReadAllBytes($Path)
    $Normalized = [System.Collections.Generic.List[byte]]::new($Raw.Length)
    for ($Index = 0; $Index -lt $Raw.Length; $Index++) {
        if ($Raw[$Index] -eq 13 -and ($Index + 1) -lt $Raw.Length -and $Raw[$Index + 1] -eq 10) {
            continue
        }
        $Normalized.Add($Raw[$Index])
    }
    # 逗号防止 PowerShell 把 byte[] 拆成逐字节的管道输出。
    return ,$Normalized.ToArray()
}

function Get-Sha256Hex([byte[]]$Bytes) {
    $Hasher = [System.Security.Cryptography.SHA256]::Create()
    try {
        return [System.BitConverter]::ToString($Hasher.ComputeHash($Bytes)).Replace('-', '')
    } finally {
        $Hasher.Dispose()
    }
}

# 发版锁文件硬闸（P-153b）：存在、格式、包数、正文 SHA256、全文件 SHA256。
# 任一不符 exit 2（中文错误），不回退到开发者当前环境。返回正文包行供环境对账。
function Assert-ReleaseLockFile {
    if (-not (Test-Path -LiteralPath $LockPath -PathType Leaf)) {
        [Console]::Error.WriteLine("发版构建缺少依赖锁：$LockPath")
        [Console]::Error.WriteLine("发版构建必须按 P-153 锁校验构建环境（P-153b）；锁缺失时拒绝构建，不回退到开发者当前环境。")
        exit 2
    }

    try {
        $NormalizedBytes = Get-LockNormalizedBytes -Path $LockPath
    } catch {
        [Console]::Error.WriteLine("依赖锁读取失败：$LockPath（$($_.Exception.Message)）")
        [Console]::Error.WriteLine("发版构建必须能读出锁文件；拒绝在无法校验的锁上继续（P-153b）。")
        exit 2
    }
    $Lines = [System.Text.Encoding]::UTF8.GetString($NormalizedBytes).Split("`n")
    $BodyLines = [System.Collections.Generic.List[string]]::new()
    $SeenNames = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)

    for ($LineIndex = 0; $LineIndex -lt $Lines.Length; $LineIndex++) {
        $Line = $Lines[$LineIndex]
        if ($Line -eq "" -or $Line.StartsWith("#")) { continue }
        # 只认 pip freeze 的「名称==精确版本」；范围、URL、-e、安装选项一律判坏锁。
        if ($Line -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9._+!-]*$') {
            [Console]::Error.WriteLine("依赖锁格式不对：第 $($LineIndex + 1) 行不是「名称==版本」：$Line")
            [Console]::Error.WriteLine("锁必须是 pip freeze --exclude-editable 的精确版本清单；拒绝范围、URL 与安装选项行。")
            exit 2
        }
        $PackageName = $Line.Split('==')[0]
        $NormalizedName = $PackageName.ToLowerInvariant() -replace '[-_.]+', '-'
        if (-not $SeenNames.Add($NormalizedName)) {
            [Console]::Error.WriteLine("依赖锁有重复包：$PackageName（第 $($LineIndex + 1) 行）")
            exit 2
        }
        $BodyLines.Add($Line)
    }

    if ($BodyLines.Count -ne $LockExpectedPackageCount) {
        [Console]::Error.WriteLine("依赖锁包数不对：期望 $LockExpectedPackageCount 包，实际 $($BodyLines.Count) 包（$LockPath）")
        exit 2
    }

    $BodySha = Get-Sha256Hex -Bytes ([System.Text.Encoding]::UTF8.GetBytes(($BodyLines -join "`n") + "`n"))
    if ($BodySha -ne $LockExpectedBodySha256) {
        [Console]::Error.WriteLine("依赖锁正文 SHA256 不匹配（$($BodyLines.Count) 个包行）：")
        [Console]::Error.WriteLine("  期望 $LockExpectedBodySha256")
        [Console]::Error.WriteLine("  实际 $BodySha")
        [Console]::Error.WriteLine("锁文件被改动或来源不明；发版构建拒绝继续（P-153b）。")
        exit 2
    }

    $FileSha = Get-Sha256Hex -Bytes $NormalizedBytes
    if ($FileSha -ne $LockExpectedFileSha256) {
        [Console]::Error.WriteLine("依赖锁全文件 SHA256 不匹配（锁头被改动？）：")
        [Console]::Error.WriteLine("  期望 $LockExpectedFileSha256")
        [Console]::Error.WriteLine("  实际 $FileSha")
        exit 2
    }

    Write-Host "锁校验通过：$($BodyLines.Count) 包；正文 SHA256 $($BodySha.Substring(0, 8))…；全文件 SHA256 $($FileSha.Substring(0, 8))…"
    return ,$BodyLines.ToArray()
}

# 发版环境硬闸（P-153b）：当前解释器的 pip freeze 必须与锁正文逐包一致。
# Why 只校验、不重建：不强行改开发者环境；不一致就拒绝构建，并打印怎么按锁重建。
function Assert-ReleaseEnvironmentMatchesLock([string]$PythonPath, [string[]]$LockBodyLines) {
    $FreezeOutput = @(& $PythonPath -m pip freeze --exclude-editable 2>$null)
    if ($LASTEXITCODE -ne 0) {
        [Console]::Error.WriteLine("发版构建环境校验失败：pip freeze --exclude-editable 退出码 $LASTEXITCODE（$PythonPath）")
        [Console]::Error.WriteLine("发版构建必须能读出环境的精确包集合；拒绝在无法校验的环境上构建（P-153b）。")
        exit 2
    }

    $FreezeLines = [System.Collections.Generic.List[string]]::new()
    foreach ($FreezeLineRaw in $FreezeOutput) {
        $FreezeLine = ([string]$FreezeLineRaw).Trim()
        if ($FreezeLine -eq "" -or $FreezeLine.StartsWith("#")) { continue }
        $FreezeLines.Add($FreezeLine)
    }

    $FreezeBodySha = Get-Sha256Hex -Bytes ([System.Text.Encoding]::UTF8.GetBytes(($FreezeLines -join "`n") + "`n"))
    if ($FreezeBodySha -eq $LockExpectedBodySha256) {
        Write-Host "构建环境与锁一致：$($FreezeLines.Count) 包（$PythonPath）"
        return
    }

    [Console]::Error.WriteLine("发版构建环境与 P-153 锁不一致：$PythonPath")
    [Console]::Error.WriteLine("  期望正文 SHA256 $LockExpectedBodySha256（$LockExpectedPackageCount 包）")
    [Console]::Error.WriteLine("  实际正文 SHA256 $FreezeBodySha（$($FreezeLines.Count) 包）")
    $Diff = @(Compare-Object -ReferenceObject $LockBodyLines -DifferenceObject $FreezeLines.ToArray())
    $PreviewCount = [Math]::Min($Diff.Count, $LockDiffPreviewLimit)
    [Console]::Error.WriteLine("  差异（<= 锁有、环境无；=> 环境有、锁无；共 $($Diff.Count) 条，列出前 $PreviewCount 条）：")
    for ($DiffIndex = 0; $DiffIndex -lt $PreviewCount; $DiffIndex++) {
        $Side = if ($Diff[$DiffIndex].SideIndicator -eq '<=') { '锁有环境无' } else { '环境有锁无' }
        [Console]::Error.WriteLine("    $Side $($Diff[$DiffIndex].InputObject)")
    }
    [Console]::Error.WriteLine("先按锁重建发版环境：python -m venv .venv312；.venv312\Scripts\python.exe -m pip install -r $LockPath；再重跑发版构建。")
    exit 2
}

# ---------------------------------------------------------------- 前置检查
Write-Step "前置检查"
Assert-PathExists $ResolvedPython "Python 解释器（-PythonExe 优先；-Release 用 .venv312；本地用 .venv）"
# 发版硬闸：-Release 必须用 Python 3.12.*（放在任何 Python 调用/Nuitka 之前，版本不符立刻 exit 2）。
# 本地非 Release 不做版本硬闸：3.14 日常开发照常可用。
$PythonVersionText = (& $ResolvedPython --version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) {
    throw "Python 解释器不可用：$ResolvedPython（--version 退出码 $LASTEXITCODE）"
}
if ($Release -and $PythonVersionText -notmatch '^Python 3\.12\.') {
    [Console]::Error.WriteLine("发版构建需要 Python 3.12，当前 $PythonVersionText（$ResolvedPython）")
    exit 2
}
# 发版硬闸（P-160）：3.12 版本对还不够——embeddable 3.12 同样会产出缺 stdlib 的包。
# 放在版本闸之后、任何 Nuitka 安装/调用之前（本闸之后的第一处 Python 调用是源树断言）。
if ($Release) {
    Assert-FullCpythonForRelease -PythonPath $ResolvedPython -VersionText $PythonVersionText
}
# 发版依赖锁（P-153b）：锁文件身份 + 当前解释器环境，两道都过才许继续。
# Why 只走 -Release：开发路径保持现有行为，不拿锁去管开发者本机环境（3.14 日常照常）。
if ($Release) {
    Write-Step "依赖锁校验（P-153b）"
    $LockBodyLines = Assert-ReleaseLockFile
    Assert-ReleaseEnvironmentMatchesLock -PythonPath $ResolvedPython -LockBodyLines $LockBodyLines
}
Assert-PathExists $Launcher "打包入口 launcher.py"

Assert-PathExists $SrcDir "src 目录"

# ---------------------------------------------------------------- 源树断言（P-130）
# Why：Nuitka 静态解析 import 时走 sys.path；venv 的 editable `.pth` 指向**安装时那棵树**。
# 不把 `$SrcDir` 放到最前，worktree 构建会静默把冻结树打进 exe（在 canvas-core 树内看不见）。
Write-Step "源树断言"
$env:PYTHONPATH = $SrcDir
$ResolvedServerAppRaw = & $ResolvedPython -c "import server.app; print(server.app.__file__)"
$ResolveExit = $LASTEXITCODE
if ($ResolveExit -ne 0) { throw "源树断言失败：import server.app 退出码 $ResolveExit" }
$ResolvedServerApp = [System.IO.Path]::GetFullPath(([string](@($ResolvedServerAppRaw)[-1])).Trim())
# 目录边界判据：比较到 `server\` 这一级，避免 `server_evil\app.py` 这种前缀巧合。
$ExpectedServerPrefix = [System.IO.Path]::GetFullPath((Join-Path $SrcDir "server")).TrimEnd('\', '/') + '\'
if (-not $ResolvedServerApp.StartsWith($ExpectedServerPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "源树断言失败：server.app 解析到 $ResolvedServerApp（当前树 $SrcDir）。venv editable 指向别的树，拒绝构建（P-130）"
}
Write-Host "server.app -> $ResolvedServerApp"

# ---------------------------------------------------------------- MCP 预检（P-226 Stage 2）
# Why 预检而不是等 Nuitka：`--include-package=mcp` 找不到包时的英文报错不区分
# 「没装 mcp extra」与「解释器指错树」。mcp 是可选 extra（pyproject `[mcp]`），
# 漏装时网关模式一切正常、只有客户机上的画布工具面不可用——正是要避免的假绿。
# `mcp_server.server` 会把 stdio 服务器整条 import 链（含 mcp SDK）走一遍。
# 不重定向 stderr：PS 5.1 的 `2>&1` 会把原生 stderr 包成 NativeCommandError，
# 在 `$ErrorActionPreference='Stop'` 下直接终止脚本（判据就变成"哪句英文先到"）。
$McpProbeOutput = & $ResolvedPython -c "import mcp_server.server; import mcp.server; print('mcp-ok')"
if ($LASTEXITCODE -ne 0) {
    throw ("MCP 预检失败：当前解释器不能 import mcp_server / mcp SDK（$ResolvedPython）。" +
           "发版路径由 requirements-3.12.lock 的 mcp==2.3.0 提供；本地路径先装 " +
           "`.venv\Scripts\python.exe -m pip install -e .[mcp]` 再重跑（原始报错见上方 stderr）。")
}
if ([string]::Join('', @($McpProbeOutput)).Trim() -ne "mcp-ok") {
    throw "MCP 预检输出异常：期望 mcp-ok，实际 $McpProbeOutput"
}
Write-Host "mcp_server / mcp SDK -> mcp-ok"

# ---------------------------------------------------------------- 发版闸（P-130）
# 发版只认「干净提交＋哨兵必给」：脏树打出来的包无法用 build-record 的 HEAD 复现。
if ($Release) {
    Write-Step "发版闸"
    if (-not $SentinelString) {
        [Console]::Error.WriteLine("发版构建必须给 -SentinelString（exe 里必须命中的当前树标记）；拒绝构建（P-130）")
        exit 2
    }
    try {
        $TrackedStatus = @(& git -C $ProjectRoot status --porcelain --untracked-files=no)
    } catch {
        [Console]::Error.WriteLine("发版构建需要 git 且必须在仓库内（P-130）")
        exit 2
    }
    if ($TrackedStatus.Count -gt 0) {
        [Console]::Error.WriteLine("发版构建要求干净提交：仍有 $($TrackedStatus.Count) 件已跟踪改动；先提交再打（P-130）")
        exit 2
    }
}
# 前端构建产物是随包件之一；缺了要先在前端仓跑 `npm run build`（本脚本不代跑：
# 前端构建是另一条链的活，脚本越界代跑会把"谁的产物"搅浑）。
Assert-PathExists (Join-Path $WebDist "index.html") "前端构建产物 web\dist\index.html（先跑 npm run build）"
# 媒体工具是随包件：缺了**不许编**——否则产出的包在客户机上第一次点缩略图就
# `FFMPEG_UNAVAILABLE`（发布前清单第 8b 行③）。两个都查，ffprobe 单缺也要拒。
Assert-PathExists (Join-Path $VendorFfmpeg "ffmpeg.exe") "随包 ffmpeg.exe"
Assert-PathExists (Join-Path $VendorFfmpeg "ffprobe.exe") "随包 ffprobe.exe"

# ★ 界面新鲜度判据（2026-10-16 独立复核挖到才补的）：`web/dist` 是 vite 的构建残件、
# 被 `web/.gitignore` 忽略（版本控制看不见它），而"只查 index.html 存在"会把**几小时前的
# 旧界面**打进包——实测那一版是 14:16:44 构建，而 `web/src/canvas/*` 在 23:12–23:42 又改过。
# 判据＝**dist 的构建时刻不许早于最新的非测试前端源**；不满足就**不许编**（fail-fast，
# 与"半配就拒启动"同一口径：宁可编不出来，也不要静默打进旧界面）。
# 排除 `*.test.*` / `*.spec.*`：它们不进 bundle，改了不该让判据变红（判据只说得出"内容是否含当前源"）。
$WebSrcDir = Join-Path $ProjectRoot "web\src"
Assert-PathExists $WebSrcDir "前端源码 web\src"
$WebDistIndex = Get-Item -LiteralPath (Join-Path $WebDist "index.html")
$NewestWebSource = Get-ChildItem -LiteralPath $WebSrcDir -Recurse -File |
    Where-Object { $_.Name -notmatch '\.(test|spec)\.' } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
$WebDistIsStale = $null -ne $NewestWebSource -and $NewestWebSource.LastWriteTime -gt $WebDistIndex.LastWriteTime
if ($WebDistIsStale -and -not $AllowStaleWebDist) {
    throw ("web\dist 比前端源码旧，不许把它打进包 —— " +
           "dist\index.html 构建于 $($WebDistIndex.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))，" +
           "而最新源码是 $($NewestWebSource.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')) $($NewestWebSource.FullName)。" +
           "先在 web\ 里跑 npm run build；确要打旧界面时显式加 -AllowStaleWebDist。")
}
if ($WebDistIsStale) { Write-Warning "web\dist 是旧界面（已按 -AllowStaleWebDist 显式放行）" }

$Migrations = @(
    @{ Source = Join-Path $SrcDir "canvas\vault_store\migrations"; Target = "canvas/vault_store/migrations" },
    @{ Source = Join-Path $SrcDir "canvas\asset_center\migrations"; Target = "canvas/asset_center/migrations" }
)
foreach ($m in $Migrations) { Assert-PathExists $m.Source ("迁移目录 " + $m.Source) }

New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null

# ---------------------------------------------------------------- Nuitka 安装
# 装到 <OutputRoot>\nuitka-libs（--target），**不装进仓库 venv**：账 119 同款做法，
# 好处是仓库环境零污染、删 OutputRoot 即撤干净。
if (-not $SkipNuitkaInstall) {
    Write-Step "安装 Nuitka $NuitkaVersion -> $NuitkaLibs"
    & $ResolvedPython -m pip install --target=$NuitkaLibs "nuitka==$NuitkaVersion" --quiet
    if ($LASTEXITCODE -ne 0) { throw "Nuitka 安装失败（exit $LASTEXITCODE）" }
}

# ---------------------------------------------------------------- 组命令
# 参数表逐条与账 119 的"原样可复现"命令一致（那几个 --nofollow-import-to 是
# 试验里实跑的），新增只有三处：no_docstrings、两条迁移目录、web/dist。
$NuitkaArgs = @(
    "-m", "nuitka",
    "--standalone",
    "--assume-yes-for-downloads",
    "--msvc=latest",
    "--output-dir=$OutDir",
    "--output-filename=canvas-gateway.exe",
    "--windows-console-mode=force",
    # 用户令④（2026-10-10）：docstring 不进产物。账 119 实测 0% 泄漏、exe 反小 3MB。
    "--python-flag=no_docstrings",
    "--nofollow-import-to=pytest",
    "--noinclude-pytest-mode=nofollow",
    "--nofollow-import-to=tkinter",
    # P-226：同一 exe 的 `--mcp` 模式要跑 stdio MCP 服务器。显式 include 两包，
    # 避免 Nuitka 把函数内 import 当成不可达而漏编；漏编的症状是 `--mcp` 启动即
    # ModuleNotFoundError，而网关模式照常工作（假绿）。
    "--include-package=mcp_server",
    "--include-package=mcp",
    "--include-data-dir=$($Migrations[0].Source)=$($Migrations[0].Target)",
    "--include-data-dir=$($Migrations[1].Source)=$($Migrations[1].Target)",
    # 前后端共享的写盘裁剪键表（P-283/P-286）：`canvas/constants.py` 在 import 期读它。
    # 漏这一条 ⇒ 打包后的 gateway 启动即 RuntimeError（宁可起不来，也不许静默用旧表）。
    "--include-data-files=$SrcDir\canvas\asset_projected_data_keys.json=canvas/asset_projected_data_keys.json",
    "--include-data-dir=$WebDist=web/dist",
    # 2026-10-17：ffmpeg/ffprobe 随包，落在 exe 旁的 `vendor/ffmpeg`。
    # ★ 必须用 `--include-raw-dir`（不是 `--include-data-dir`）：Nuitka 4.2.2 的
    #   data-dir 默认忽略 `.exe/.dll/.pyd/...`（`default_ignored_suffixes`），实测
    #   打出来的原话是 `WARNING: No data files in directory '...\vendor\ffmpeg'`
    #   ——包会"成功"但不带 ffmpeg。raw-dir 才逐文件原样拷贝。
    "--include-raw-dir=$VendorFfmpeg=vendor/ffmpeg",
    $Launcher
)

$CommandLine = "`$env:PYTHONPATH=`"$SrcDir;$NuitkaLibs`"; `"$ResolvedPython`" " + ($NuitkaArgs -join " ")

# ---------------------------------------------------------------- 构建
Write-Step "开始 Nuitka 编译（预计 10-20 分钟）"
$StartedAt = Get-Date
# ★ P-130：`$SrcDir` 必须在最前——venv 的 editable `.pth` 指向安装时那棵树，
# 只给 `$NuitkaLibs` 时 `server` 会落到冻结树（P-130 实测）。
$env:PYTHONPATH = "$SrcDir;$NuitkaLibs"
& $ResolvedPython @NuitkaArgs
$BuildExit = $LASTEXITCODE
$FinishedAt = Get-Date
$Duration = $FinishedAt - $StartedAt

if ($BuildExit -ne 0) {
    # 如实带出：原话在控制台，记录里写退出码与耗时（"卡在哪一步"就是这一条）。
    $FailRecord = @(
        "构建失败",
        "命令: $CommandLine",
        "退出码: $BuildExit",
        "开始: $($StartedAt.ToString('yyyy-MM-dd HH:mm:ss'))  结束: $($FinishedAt.ToString('yyyy-MM-dd HH:mm:ss'))  耗时: $($Duration.ToString('hh\:mm\:ss'))"
    ) -join [Environment]::NewLine
    Set-Content -LiteralPath $RecordPath -Value $FailRecord -Encoding utf8
    throw "Nuitka 编译失败（exit $BuildExit）；记录见 $RecordPath"
}

# ---------------------------------------------------------------- 产物自检
$DistDir = Join-Path $OutDir "launcher.dist"
$ExePath = Join-Path $DistDir "canvas-gateway.exe"
Write-Step "产物自检"
Assert-PathExists $ExePath "产物 exe"

$Checks = [System.Collections.Generic.List[string]]::new()
$Problems = [System.Collections.Generic.List[string]]::new()

foreach ($m in $Migrations) {
    $packed = Join-Path $DistDir ($m.Target -replace '/', '\')
    $count = @(Get-ChildItem -LiteralPath $packed -Filter *.sql -ErrorAction SilentlyContinue).Count
    $verdict = if ($count -gt 0) { "OK ($count 个 .sql)" } else { "缺！" }
    if ($count -eq 0) { $Problems.Add("迁移目录未随包: $($m.Target)") }
    $Checks.Add("  $($m.Target): $verdict")
}
$packedWeb = Join-Path $DistDir "web\dist\index.html"
$verdict = if (Test-Path -LiteralPath $packedWeb) { "OK" } else { "缺！" }
if (-not (Test-Path -LiteralPath $packedWeb)) { $Problems.Add("web/dist 未随包") }
$Checks.Add("  web/dist/index.html: $verdict")

# 随包媒体工具自检（两个 exe 都在、且非空）。这一格是"卖出去能不能做媒体"的判据：
# 少了它，探针会绿、缩略图/转码/波形在客户机上全 500。
foreach ($toolFile in @("ffmpeg.exe", "ffprobe.exe")) {
    $packedTool = Join-Path $DistDir "vendor\ffmpeg\$toolFile"
    if (Test-Path -LiteralPath $packedTool) {
        $toolMib = [math]::Round((Get-Item -LiteralPath $packedTool).Length / 1MB, 2)
        $Checks.Add("  vendor/ffmpeg/${toolFile}: OK ($toolMib MiB)")
        if ((Get-Item -LiteralPath $packedTool).Length -eq 0) {
            $Problems.Add("随包媒体工具是空文件: vendor\ffmpeg\$toolFile")
        }
    } else {
        $Checks.Add("  vendor/ffmpeg/${toolFile}: 缺！")
        $Problems.Add("随包媒体工具未随包: vendor\ffmpeg\$toolFile")
    }
}

$ExeItem = Get-Item -LiteralPath $ExePath
$ExeSha = (Get-FileHash -LiteralPath $ExePath -Algorithm SHA256).Hash.ToLower()

# 构建哨兵（P-130）：exe 里必须命中只在当前树存在的标记；缺了就是打错了树，不许静默产出。
# Why 用 Latin-1 读字节：它把每个字节映射成一个字符（1:1），ASCII 哨兵不会因编码丢字。
$SentinelVerdict = "未给（跳过）"
if ($SentinelString) {
    $latin1 = [System.Text.Encoding]::GetEncoding(28591)
    $ExeText = $latin1.GetString([System.IO.File]::ReadAllBytes($ExePath))
    if ($ExeText.Contains($SentinelString)) {
        $SentinelVerdict = "命中：$SentinelString"
    } else {
        $SentinelVerdict = "缺：$SentinelString"
        $Problems.Add("构建哨兵未命中：$SentinelString（产物可能来自别的源树）")
    }
}
$DistFiles = @(Get-ChildItem -LiteralPath $DistDir -Recurse -File)
# 口径：PowerShell 的 1MB = 1,048,576 B = **MiB**（不是十进制 MB）——标签照实写 MiB。
$DistSizeMib = [math]::Round((($DistFiles | Measure-Object -Property Length -Sum).Sum / 1MB), 2)
# 判据句要能对付"扫不到源"（web/src 空）——那按未判处理，不假装它是新的（StrictMode 下也别裸取属性）。
$FreshnessVerdict = if ($null -eq $NewestWebSource) { "未判（web\src 下没扫到非测试源）" }
    elseif ($WebDistIsStale) { "旧（已按 -AllowStaleWebDist 放行）" }
    else { "新（dist 不早于最新非测试源）" }
$NewestWebSourceText = if ($null -eq $NewestWebSource) { "(未扫到)" }
    else { "$($NewestWebSource.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')) $($NewestWebSource.Name)" }

# ---------------------------------------------------------------- 构建记录
$Record = [System.Collections.Generic.List[string]]::new()
$Record.Add("canvas-core Nuitka 构建记录")
$Record.Add("构建时刻: $($StartedAt.ToString('yyyy-MM-dd HH:mm:ss')) -> $($FinishedAt.ToString('yyyy-MM-dd HH:mm:ss'))")
$Record.Add("耗时: $($Duration.ToString('hh\:mm\:ss'))（调用方等得起的口径：总墙上时间）")
$Record.Add("源树: $SrcDir")
$HeadCommit = "（拿不到）"
$StatusLines = @()
try {
    $HeadCommit = (& git -C $ProjectRoot rev-parse --short HEAD)
    $StatusLines = @(& git -C $ProjectRoot status --porcelain --untracked-files=all)
} catch { }
$TrackedChangeCount = @($StatusLines | Where-Object { -not $_.StartsWith('??') }).Count
$UntrackedCount = $StatusLines.Count - $TrackedChangeCount
$Record.Add("HEAD: $HeadCommit")
$Record.Add("工作区: 已跟踪改动 $TrackedChangeCount 件；未跟踪 $UntrackedCount 件（发版要求已跟踪改动为 0）")
$Record.Add("命令: $CommandLine")
$Record.Add("python: $PythonVersionText @ $ResolvedPython  |  Nuitka: $NuitkaVersion")
$Record.Add("产物: $ExePath")
$Record.Add("exe 大小: $([math]::Round($ExeItem.Length / 1MB, 2)) MiB")
$Record.Add("dist 规模: $($DistFiles.Count) 文件 / $DistSizeMib MiB")
$Record.Add("exe sha256: $ExeSha")
$Record.Add("构建哨兵: $SentinelVerdict")
$Record.Add("随包界面新鲜度: index.html 构建于 $($WebDistIndex.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))；最新非测试源 $NewestWebSourceText；判定 $FreshnessVerdict")
$Record.Add("web/dist/index.html sha256: $((Get-FileHash -LiteralPath (Join-Path $WebDist 'index.html') -Algorithm SHA256).Hash.ToLower())")
$Record.Add("自检:")
$Record.AddRange($Checks)
if ($Problems.Count -gt 0) { $Record.Add("自检问题: " + ($Problems -join '; ')) }
Set-Content -LiteralPath $RecordPath -Value ($Record -join [Environment]::NewLine) -Encoding utf8

Write-Step "完成"
$Record | ForEach-Object { Write-Host $_ }
if ($Problems.Count -gt 0) { exit 2 }   # 产物有洞：构建"成功"但不许当它完整（判据在自检）
exit 0
