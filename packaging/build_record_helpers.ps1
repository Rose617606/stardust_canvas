<#
  build_record_helpers.ps1 -- build_desktop.ps1「构建记录读数」的纯函数。

  ## 它回答什么问题
  「releases 目录里，本次版本的 full nupkg 是哪一份？它里面的 sq.version 写了什么？」

  ## 为什么单独成文件
  这两个函数是构建记录读数的唯一实现；verify_build_record_selection.ps1 直接
  dot-source 同一份，不复制第二份逻辑——复制出来的测试只证明副本自洽，不证明脚本对。

  ## 背景（Why 需要精确选包）
  releases 里会同时保留历史 full 包（delta 基线 / 回滚用）。早先的脚本用
  `Select-Object -First 1` 按目录顺序取第一个，0.1.0 基线排在 0.1.2 前面，
  R2.2 的 0.1.2 构建记录因此读到了 0.1.0 的 sq.version（记录错，包本身没错）。
  现在按 `$PackId-$Version-full.nupkg` 精确选；选不到就 throw，绝不退回旧包。
#>

Set-StrictMode -Version Latest

function Get-FullNupkgPathForVersion {
    <#
    .SYNOPSIS
        按 packId + 当前版本精确选出 full nupkg 的绝对路径；选不到/选中多份都 throw。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$ReleasesDir,
        [Parameter(Mandatory = $true)][string]$PackId,
        [Parameter(Mandatory = $true)][string]$Version
    )
    if (-not (Test-Path -LiteralPath $ReleasesDir -PathType Container)) {
        throw "releases 目录不存在：$ReleasesDir"
    }

    $ExpectedName = "$PackId-$Version-full.nupkg"
    $AllNupkgFiles = @(
        Get-ChildItem -LiteralPath $ReleasesDir -File -Recurse |
            Where-Object { $_.Extension -eq ".nupkg" }
    )
    $MatchedFiles = @($AllNupkgFiles | Where-Object { $_.Name -eq $ExpectedName })

    if ($MatchedFiles.Count -eq 1) {
        return $MatchedFiles[0].FullName
    }

    $AvailableText = if ($AllNupkgFiles.Count -eq 0) {
        "(releases 下没有任何 .nupkg)"
    } else {
        ($AllNupkgFiles | Sort-Object Name | ForEach-Object { $_.Name }) -join ", "
    }
    if ($MatchedFiles.Count -eq 0) {
        # Why 响亮报错：记录的核心用途是证明「本次版本装的是哪个包」；退回第一个
        # 会把历史版本读数伪装成本次读数，比没有记录更糟。
        throw ("找不到本次版本的 full 包：$ExpectedName（releases：$ReleasesDir；" +
               "现有 nupkg：$AvailableText）。拒绝退回历史包记账。")
    }
    throw "本次版本的 full 包出现 $($MatchedFiles.Count) 份（$ExpectedName，releases：$ReleasesDir），目录状态不明确，拒绝记账。"
}

function Get-NupkgSqVersionText {
    <#
    .SYNOPSIS
        读出 nupkg 内 lib/app/sq.version 的全文；包或条目缺失都 throw。
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$NupkgPath
    )
    if (-not (Test-Path -LiteralPath $NupkgPath -PathType Leaf)) {
        throw "nupkg 不存在：$NupkgPath"
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $Zip = [System.IO.Compression.ZipFile]::OpenRead($NupkgPath)
    try {
        $Entry = $Zip.GetEntry("lib/app/sq.version")
        if ($null -eq $Entry) {
            throw "nupkg 内找不到 lib/app/sq.version：$NupkgPath"
        }
        $Reader = New-Object System.IO.StreamReader($Entry.Open())
        try {
            return $Reader.ReadToEnd()
        } finally {
            $Reader.Dispose()
        }
    } finally {
        $Zip.Dispose()
    }
}
