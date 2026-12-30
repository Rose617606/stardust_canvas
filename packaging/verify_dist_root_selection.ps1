<#
  verify_dist_root_selection.ps1 -- P-492「打包输出根路径决策」的正/负/边界控。

  ## 它回答什么问题
  「默认输出根会不会把 FlashVSR 的深路径顶过传统 MAX_PATH？顶过时会不会
    自动改用短根？显式 -DistRoot 太长时会不会在拷贝前就响亮拒绝？」

  ## 怎么验（不跑真出包）
  dot-source build_path_helpers.ps1，用合成目录/合成探针路径直接调用纯函数：
  * 短根候选：盘符根 + 固定短目录名；UNC 退 SystemDrive。
  * 最长相对路径：递归扫描取最长的相对路径（空目录返回空串）。
  * 默认根合格 -> 保持默认（不无谓改根）。
  * 默认根超限 -> 自动改用短根，且理由可读。
  * 边界：预测路径恰好 259 字符通过；260 字符必须不合格。
  * 显式根合格 -> 用显式根；超限 -> throw（不静默改根，点名建议短根）。
  * 默认根与短根都超限 -> throw 并列出两个候选的长度。
  * 显式相对路径 -> throw（本脚本路径契约不读 cwd）。

  用法：powershell -NoProfile -File packaging\verify_dist_root_selection.ps1
  退出码 0 = 全过；非 0 = 有用例失败。
#>
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot "build_path_helpers.ps1")

$script:CheckCount = 0

function Assert-Equal([string]$Expected, [string]$Actual, [string]$What) {
    $script:CheckCount++
    if ($Expected -ne $Actual) {
        throw "断言失败：$What 期望 '$Expected'，实际 '$Actual'"
    }
}

function Assert-True([bool]$Condition, [string]$What) {
    $script:CheckCount++
    if (-not $Condition) {
        throw "断言失败：$What"
    }
}

function Assert-Throws([scriptblock]$Action, [string]$MessagePattern, [string]$What) {
    $script:CheckCount++
    $Threw = $false
    try {
        $null = & $Action
    } catch {
        $Threw = $true
        if ($_.Exception.Message -notmatch $MessagePattern) {
            throw "断言失败：$What 的报错没点名期望内容（正则 $MessagePattern）。实际：$($_.Exception.Message)"
        }
    }
    if (-not $Threw) {
        throw "断言失败：$What 没有 throw"
    }
}

$TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("stardust-dist-root-check-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $TempRoot | Out-Null
try {
    # ------------------------------------------------------------ 1. 短根候选
    Write-Host "[1] 短根候选：盘符根 + 固定短目录名"
    Assert-Equal "D:\stardust-dist" `
        (Get-ShortDistRootCandidate -PackagingDir "D:\repo\stardust-canvas\packaging" -ShortRootDirName "stardust-dist") `
        "D 盘短根候选"
    Assert-Equal "C:\stardust-dist" `
        (Get-ShortDistRootCandidate -PackagingDir "C:\work\repo\packaging" -ShortRootDirName "stardust-dist") `
        "C 盘短根候选"
    # UNC/网络盘没有可用的「盘符根」，退回 SystemDrive，避免把短根又拼成一条长 UNC。
    Assert-Equal ((Join-Path ($env:SystemDrive.TrimEnd('\') + '\') "stardust-dist")) `
        (Get-ShortDistRootCandidate -PackagingDir "\\server\share\repo\packaging" -ShortRootDirName "stardust-dist") `
        "UNC 退 SystemDrive"
    Write-Host "    短根候选 PASS"

    # ------------------------------------------------------------ 2. 最长相对路径
    Write-Host "[2] 最长相对路径扫描（含空目录）"
    $ScanRoot = Join-Path $TempRoot "scan"
    $DeepRelative = "deep\ComfyUI_FlashVSR\FlashVSR\diffsynth\tokenizer_configs\stable_diffusion_xl\tokenizer_2\special_tokens_map.json"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent (Join-Path $ScanRoot $DeepRelative)) | Out-Null
    Set-Content -LiteralPath (Join-Path $ScanRoot $DeepRelative) -Value "{}" -Encoding utf8
    New-Item -ItemType Directory -Force -Path (Join-Path $ScanRoot "short") | Out-Null
    Set-Content -LiteralPath (Join-Path $ScanRoot "short\a.txt") -Value "x" -Encoding utf8
    Assert-Equal $DeepRelative (Get-LongestRelativeFilePath -Root $ScanRoot) "合成树最长相对路径"
    $EmptyRoot = Join-Path $TempRoot "empty"
    New-Item -ItemType Directory -Force -Path $EmptyRoot | Out-Null
    Assert-Equal "" (Get-LongestRelativeFilePath -Root $EmptyRoot) "空目录最长相对路径"
    Write-Host "    最长相对路径 PASS（$($DeepRelative.Length) 字符）"

    # ------------------------------------------------------------ 3. 默认根合格
    Write-Host "[3] 默认根合格 -> 保持默认（不无谓改根）"
    $Decision = Resolve-DistRoot -RequestedDistRoot "" `
        -DefaultDistRoot "C:\repo\packaging\dist" `
        -ShortDistRoot "C:\stardust-dist" `
        -ProbeRelativePath "resources\runtime-bundle\a.json" `
        -MaxPathChars 259
    Assert-Equal "C:\repo\packaging\dist" $Decision.Root "默认根合格时的落点"
    Assert-Equal "default" $Decision.Kind "默认根合格时的决策类型"
    Assert-True ($Decision.ProbeLength -le 259) "默认根合格时预测长度应在上限内"
    Write-Host "    默认根保持 PASS（预测 $($Decision.ProbeLength) 字符）"

    # ------------------------------------------------------------ 4. 默认根超限 -> 自动短根
    Write-Host "[4] 默认根超限 -> 自动改用短根"
    $LongDefault = "C:\" + ("d" * 240)
    $Decision = Resolve-DistRoot -RequestedDistRoot "" `
        -DefaultDistRoot $LongDefault `
        -ShortDistRoot "C:\stardust-dist" `
        -ProbeRelativePath ("p" * 30) `
        -MaxPathChars 259
    Assert-Equal "C:\stardust-dist" $Decision.Root "超限时自动短根落点"
    Assert-Equal "short" $Decision.Kind "超限时决策类型"
    Assert-True ($Decision.Reason -match "自动改用短根") "超限理由必须说明自动改用短根"
    Assert-True ($Decision.Rejected.Count -eq 1) "超限时应记录一个被拒候选"
    Assert-True ($Decision.Rejected[0].ProbeLength -gt 259) "被拒候选应记录超限长度"
    Write-Host "    自动短根 PASS（被拒默认根预测 $($Decision.Rejected[0].ProbeLength) 字符）"

    # ------------------------------------------------------------ 5. 阈值边界 259/260
    Write-Host "[5] 阈值边界：259 通过 / 260 不合格"
    # 默认根 "C:\d..."：让 default + '\' + probe 恰好 259 / 260。
    $Base = "C:\" + ("b" * 40)          # 43 字符
    $BoundaryRel = "x" * (259 - $Base.Length - 1)
    $AtLimit = Resolve-DistRoot -RequestedDistRoot "" `
        -DefaultDistRoot $Base -ShortDistRoot "C:\s" `
        -ProbeRelativePath $BoundaryRel -MaxPathChars 259
    Assert-Equal "default" $AtLimit.Kind "恰好 259 字符应通过默认根"
    Assert-Equal 259 $AtLimit.ProbeLength "边界用例预测长度"
    $OverLimitRel = "x" * (260 - $Base.Length - 1)
    $OverLimit = Resolve-DistRoot -RequestedDistRoot "" `
        -DefaultDistRoot $Base -ShortDistRoot "C:\s" `
        -ProbeRelativePath $OverLimitRel -MaxPathChars 259
    Assert-Equal "short" $OverLimit.Kind "260 字符必须改用短根"
    Assert-Equal 260 $OverLimit.Rejected[0].ProbeLength "越界用例被拒长度"
    Write-Host "    边界 PASS（259 通过 / 260 拒绝）"

    # ------------------------------------------------------------ 6. 显式根
    Write-Host "[6] 显式根：合格就用；超限 throw 并点名短根建议"
    $Decision = Resolve-DistRoot -RequestedDistRoot "D:\b037-dist" `
        -DefaultDistRoot "C:\repo\packaging\dist" `
        -ShortDistRoot "C:\stardust-dist" `
        -ProbeRelativePath "resources\runtime-bundle\a.json" `
        -MaxPathChars 259
    Assert-Equal "D:\b037-dist" $Decision.Root "显式根合格时的落点"
    Assert-Equal "explicit" $Decision.Kind "显式根决策类型"
    Assert-Throws {
        Resolve-DistRoot -RequestedDistRoot $LongDefault `
            -DefaultDistRoot "C:\repo\packaging\dist" `
            -ShortDistRoot "C:\stardust-dist" `
            -ProbeRelativePath ("p" * 30) `
            -MaxPathChars 259
    } "-DistRoot.*259.*C:\\stardust-dist" "显式根超限"
    Assert-Throws {
        Resolve-DistRoot -RequestedDistRoot "relative\dist" `
            -DefaultDistRoot "C:\repo\packaging\dist" `
            -ShortDistRoot "C:\stardust-dist" `
            -ProbeRelativePath "a" `
            -MaxPathChars 259
    } "绝对路径" "显式相对路径"
    Write-Host "    显式根 PASS"

    # ------------------------------------------------------------ 7. 两个候选都超限
    Write-Host "[7] 默认根与短根都超限 -> throw 并列出两个候选"
    Assert-Throws {
        Resolve-DistRoot -RequestedDistRoot "" `
            -DefaultDistRoot $LongDefault `
            -ShortDistRoot ("C:\" + ("s" * 30)) `
            -ProbeRelativePath ("p" * 240) `
            -MaxPathChars 259
    } "默认输出根与短根都太深.*上限 259" "双候选超限"
    Write-Host "    双候选超限 PASS"

    Write-Host "DIST-ROOT-CHECK PASS（$script:CheckCount 项）"
    exit 0
} finally {
    if (Test-Path -LiteralPath $TempRoot) {
        Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
