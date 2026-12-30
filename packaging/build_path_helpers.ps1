<#
  build_path_helpers.ps1 -- build_desktop.ps1「输出根路径决策」的纯函数。

  ## 它回答什么问题
  「默认输出根会不会把随包 vendor 的深路径顶过传统 MAX_PATH？顶过时用哪个短根？
    显式 -DistRoot 太长时报什么？」

  ## 为什么单独成文件
  这些函数是路径决策的唯一实现；verify_dist_root_selection.ps1 直接 dot-source
  同一份做正/负/边界控，build_desktop.ps1 也 dot-source 同一份——不复制第二份
  逻辑（复制出来的测试只证明副本自洽）。

  ## 为什么是 259 而不是 260
  Win32 的 MAX_PATH = 260 **含结尾空字符**，所以字符串最多 259 字符。PowerShell 5.1
  的 Copy-Item / .NET Framework 文件 API 默认不带 `\\?\` 前缀（启用长路径要注册表 +
  进程清单双条件，不能假设客户构建机有）。2026-11-10 本机实测：259 字符路径
  Copy-Item -Recurse 成功，260 字符报 DirectoryNotFoundException。P-492 的 0.3.7
  出包正是在 custom_nodes\ComfyUI_FlashVSR 的 special_tokens_map.json 上炸的。
#>

Set-StrictMode -Version Latest

function Get-ShortDistRootCandidate {
    <#
    .SYNOPSIS
        返回「同盘符根 + 固定短目录名」的短输出根候选（如 D:\stardust-dist）。
    .DESCRIPTION
        Why 优先用 packaging 所在盘符：构建输入/仓库就在这个盘上，盘符一定存在，
        且不把 4GB 产物丢到别的盘。UNC/网络盘没有盘符根，退回 SystemDrive——否则
        「短根」会再拼成一条长 UNC，失去意义。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$PackagingDir,
        [Parameter(Mandatory = $true)][string]$ShortRootDirName
    )
    if ([string]::IsNullOrWhiteSpace($ShortRootDirName)) {
        throw "短根目录名不能为空"
    }

    $PathRoot = [System.IO.Path]::GetPathRoot($PackagingDir)
    if ($PathRoot -match '^[A-Za-z]:\\?$') {
        $DriveRoot = $PathRoot.TrimEnd('\') + '\'
        return (Join-Path $DriveRoot $ShortRootDirName)
    }

    $SystemDrive = $env:SystemDrive
    if ([string]::IsNullOrWhiteSpace($SystemDrive)) {
        throw "无法确定短输出根的盘符（packaging 目录：$PackagingDir；SystemDrive 未设置）"
    }
    $SystemDriveRoot = $SystemDrive.TrimEnd('\') + '\'
    return (Join-Path $SystemDriveRoot $ShortRootDirName)
}

function Get-LongestRelativeFilePath {
    <#
    .SYNOPSIS
        递归扫描目录，返回最长相对路径（文件）；空目录返回空串。
    .DESCRIPTION
        Why 按「相对路径」而不是绝对路径比：源目录和输出根的绝对路径各不相同，
        MAX_PATH 咬的是输出根 + 相对路径；决策函数只关心相对部分。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Root
    )
    $NormalizedRoot = [System.IO.Path]::GetFullPath($Root)
    # 保留盘符根 "C:\"（长度 3）的结尾反斜杠；其余去掉，便于统一 TrimStart。
    if ($NormalizedRoot.Length -gt 3 -and $NormalizedRoot.EndsWith('\')) {
        $NormalizedRoot = $NormalizedRoot.TrimEnd('\')
    }
    if (-not (Test-Path -LiteralPath $NormalizedRoot -PathType Container)) {
        throw "扫描最长相对路径的目录不存在：$NormalizedRoot"
    }

    $Longest = ""
    foreach ($File in (Get-ChildItem -LiteralPath $NormalizedRoot -Recurse -File -Force -ErrorAction Stop)) {
        $Relative = $File.FullName.Substring($NormalizedRoot.Length).TrimStart([char[]]@('\', '/'))
        if ($Relative.Length -gt $Longest.Length) {
            $Longest = $Relative
        }
    }
    return $Longest
}

function Join-OutputPath {
    <#
    .SYNOPSIS
        把输出根与相对路径拼成完整路径；相对路径为空时原样返回根。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [string]$RelativePath = ""
    )
    if ([string]::IsNullOrEmpty($RelativePath)) {
        return $Root
    }
    return (Join-Path $Root $RelativePath)
}

function ConvertTo-NormalizedRootPath {
    <#
    .SYNOPSIS
        规范化输出根：拒绝相对/盘符相对路径，去掉末尾多余反斜杠（盘符根除外）。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Root
    )
    $IsDriveRelative = $Root -match '^[A-Za-z]:(?![\\/])'
    if (-not [System.IO.Path]::IsPathRooted($Root) -or $IsDriveRelative) {
        throw "-DistRoot 必须是完整绝对路径：$Root"
    }
    $Normalized = [System.IO.Path]::GetFullPath($Root)
    if ($Normalized.Length -gt 3 -and $Normalized.EndsWith('\')) {
        $Normalized = $Normalized.TrimEnd('\')
    }
    return $Normalized
}

function Resolve-DistRoot {
    <#
    .SYNOPSIS
        在「默认根 → 短根」或「显式根」之间做路径长度决策。
    .OUTPUTS
        PSCustomObject: Root / Kind(default|short|explicit) / ProbePath / ProbeLength /
        MaxPathChars / Reason / Rejected（被拒候选与各自长度）。
    .DESCRIPTION
        * 未显式给 -DistRoot：默认根合格就保持默认（不无谓改根）；超限自动改短根。
        * 显式给 -DistRoot：尊重用户选择；超限直接 throw 并给短根建议，不静默改根
          （静默改根会让用户以为产物在 A、实际在 B）。
        * 两个候选都超限：throw 并列出每个候选的预测长度，别让拷贝到一半才炸。
    #>
    [CmdletBinding()]
    param(
        [string]$RequestedDistRoot = "",
        [Parameter(Mandatory = $true)][string]$DefaultDistRoot,
        [Parameter(Mandatory = $true)][string]$ShortDistRoot,
        [Parameter(Mandatory = $true)][string]$ProbeRelativePath,
        [int]$MaxPathChars = 259
    )
    if ($MaxPathChars -le 0) {
        throw "MaxPathChars 必须为正整数（实际：$MaxPathChars）"
    }

    $IsExplicit = -not [string]::IsNullOrWhiteSpace($RequestedDistRoot)
    if ($IsExplicit) {
        $NormalizedRequested = ConvertTo-NormalizedRootPath -Root $RequestedDistRoot
        $Candidates = @(
            [pscustomobject]@{ Root = $NormalizedRequested; Kind = "explicit" }
        )
    } else {
        $Candidates = @(
            [pscustomobject]@{ Root = (ConvertTo-NormalizedRootPath -Root $DefaultDistRoot); Kind = "default" },
            [pscustomobject]@{ Root = (ConvertTo-NormalizedRootPath -Root $ShortDistRoot); Kind = "short" }
        )
    }

    $Rejected = @()
    foreach ($Candidate in $Candidates) {
        $ProbePath = Join-OutputPath -Root $Candidate.Root -RelativePath $ProbeRelativePath
        $ProbeLength = $ProbePath.Length
        if ($ProbeLength -le $MaxPathChars) {
            $Reason = switch ($Candidate.Kind) {
                "explicit" { "显式 -DistRoot 路径长度合格" }
                "default" { "默认输出根路径长度合格" }
                "short" {
                    $RejectedLength = $Rejected[0].ProbeLength
                    "默认输出根过长（最长预测 $RejectedLength 字符 > 上限 $MaxPathChars），已自动改用短根"
                }
                default { "路径长度合格" }
            }
            return [pscustomobject]@{
                Root = $Candidate.Root
                Kind = $Candidate.Kind
                ProbePath = $ProbePath
                ProbeLength = $ProbeLength
                MaxPathChars = $MaxPathChars
                Reason = $Reason
                Rejected = $Rejected
            }
        }
        $Rejected += [pscustomobject]@{
            Root = $Candidate.Root
            Kind = $Candidate.Kind
            ProbePath = $ProbePath
            ProbeLength = $ProbeLength
        }
    }

    if ($IsExplicit) {
        $Only = $Rejected[0]
        throw ("-DistRoot 太深：最长输出路径 $($Only.ProbePath) 有 $($Only.ProbeLength) 字符，" +
               "超过传统 MAX_PATH 上限 $MaxPathChars 字符（260 含结尾空字符）。" +
               "请改用更短的 -DistRoot（例如 $ShortDistRoot）或缩短仓库路径。")
    }

    $RejectedText = ($Rejected | ForEach-Object { "$($_.Root)（最长 $($_.ProbeLength) 字符）" }) -join "；"
    throw ("默认输出根与短根都太深（上限 $MaxPathChars 字符）：$RejectedText。" +
           "请用 -DistRoot 指定更短根。")
}
