<#
  verify_build_record_selection.ps1 -- build_desktop.ps1「构建记录选包」的正/负控验证。

  ## 它回答什么问题
  「releases 里同时有历史 full 包时，记录读数会不会再读错版本？」

  ## 怎么验（不依赖真打包）
  构造临时 releases 目录 + 假 nupkg（真实 zip，内含 lib/app/sq.version），
  dot-source build_record_helpers.ps1 —— 与 build_desktop.ps1 用的是同一份实现。

  * 正控：0.1.0-full + 0.1.2-full 共存，当前版本 0.1.2 -> 必须选 0.1.2，读数为 0.1.2。
  * 负控：只有 0.1.0-full（另有 0.1.2-delta 陪衬），当前版本 0.1.2 -> 必须 throw。
  * 歧义控：同一版本 full 包出现两份 -> 必须 throw（不猜哪份对）。

  用法：powershell -NoProfile -ExecutionPolicy Bypass -File packaging\verify_build_record_selection.ps1
  退出码 0 = 全过；非 0 = 有用例失败。
#>
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot "build_record_helpers.ps1")

$PackId = "com.stardust.desktop"
$CurrentVersion = "0.1.2"

function New-FakeFullNupkg([string]$Path, [string]$InnerVersion) {
    # 假包只带记录读数需要的条目；选择逻辑只看文件名，读取逻辑只看 sq.version。
    $SqVersionXml = @"
<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://schemas.microsoft.com/packaging/2010/07/nuspec.xsd">
<metadata>
<id>$PackId</id>
<version>$InnerVersion</version>
<channel>win</channel>
<rid>win-x64</rid>
</metadata>
</package>
"@
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $Archive = [System.IO.Compression.ZipFile]::Open($Path, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        $Entry = $Archive.CreateEntry("lib/app/sq.version")
        $Writer = New-Object System.IO.StreamWriter($Entry.Open())
        try { $Writer.Write($SqVersionXml) } finally { $Writer.Dispose() }
    } finally {
        $Archive.Dispose()
    }
}

function Assert-Equal([string]$Expected, [string]$Actual, [string]$What) {
    if ($Expected -ne $Actual) {
        throw "断言失败：$What 期望 '$Expected'，实际 '$Actual'"
    }
}

$TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("stardust-build-record-check-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $TempRoot | Out-Null
try {
    # ---------------------------------------------------------------- 正控
    Write-Host "[正控] 0.1.0-full 与 0.1.2-full 共存，当前版本 $CurrentVersion"
    $PositiveDir = Join-Path $TempRoot "positive"
    New-Item -ItemType Directory -Force -Path $PositiveDir | Out-Null
    New-FakeFullNupkg -Path (Join-Path $PositiveDir "$PackId-0.1.0-full.nupkg") -InnerVersion "0.1.0"
    New-FakeFullNupkg -Path (Join-Path $PositiveDir "$PackId-$CurrentVersion-full.nupkg") -InnerVersion $CurrentVersion

    $SelectedPath = Get-FullNupkgPathForVersion -ReleasesDir $PositiveDir -PackId $PackId -Version $CurrentVersion
    $SelectedName = Split-Path -Leaf $SelectedPath
    Assert-Equal "$PackId-$CurrentVersion-full.nupkg" $SelectedName "正控选中的包"
    Write-Host "    选中：$SelectedName"

    $SqVersionText = Get-NupkgSqVersionText -NupkgPath $SelectedPath
    $RecordedVersion = [regex]::Match($SqVersionText, '<version>([^<]+)</version>').Groups[1].Value
    $RecordedRid = [regex]::Match($SqVersionText, '<rid>([^<]+)</rid>').Groups[1].Value
    Assert-Equal $CurrentVersion $RecordedVersion "正控记录读数 version"
    Assert-Equal "win-x64" $RecordedRid "正控记录读数 rid"
    Write-Host "    记录读数：version=$RecordedVersion rid=$RecordedRid"
    Write-Host "    正控 PASS"

    # ---------------------------------------------------------------- 负控
    Write-Host "[负控] 只有 0.1.0-full（外加 0.1.2-delta 陪衬），当前版本 $CurrentVersion"
    $NegativeDir = Join-Path $TempRoot "negative"
    New-Item -ItemType Directory -Force -Path $NegativeDir | Out-Null
    New-FakeFullNupkg -Path (Join-Path $NegativeDir "$PackId-0.1.0-full.nupkg") -InnerVersion "0.1.0"
    New-FakeFullNupkg -Path (Join-Path $NegativeDir "$PackId-$CurrentVersion-delta.nupkg") -InnerVersion $CurrentVersion

    $NegativeThrew = $false
    try {
        $null = Get-FullNupkgPathForVersion -ReleasesDir $NegativeDir -PackId $PackId -Version $CurrentVersion
    } catch {
        $NegativeThrew = $true
        $NegativeMessage = $_.Exception.Message
        Write-Host "    按预期 throw：$NegativeMessage"
        # 报错必须点名期望的包和目录里有的包，否则现场无法判断缺了什么。
        if ($NegativeMessage -notlike "*$PackId-$CurrentVersion-full.nupkg*") {
            throw "断言失败：负控报错没点名期望的 full 包。实际：$NegativeMessage"
        }
        if ($NegativeMessage -notlike "*$PackId-0.1.0-full.nupkg*") {
            throw "断言失败：负控报错没列出目录里现有的包。实际：$NegativeMessage"
        }
    }
    if (-not $NegativeThrew) {
        throw "断言失败：负控没有 throw —— 脚本会静默退回历史 0.1.0 包记账。"
    }
    Write-Host "    负控 PASS（未静默退回 0.1.0）"

    # ---------------------------------------------------------------- 歧义控
    Write-Host "[歧义控] 同名 0.1.2-full 出现两份（根目录 + 子目录）"
    $AmbiguousDir = Join-Path $TempRoot "ambiguous"
    $AmbiguousNestedDir = Join-Path $AmbiguousDir "nested"
    New-Item -ItemType Directory -Force -Path $AmbiguousNestedDir | Out-Null
    New-FakeFullNupkg -Path (Join-Path $AmbiguousDir "$PackId-$CurrentVersion-full.nupkg") -InnerVersion $CurrentVersion
    New-FakeFullNupkg -Path (Join-Path $AmbiguousNestedDir "$PackId-$CurrentVersion-full.nupkg") -InnerVersion $CurrentVersion

    $AmbiguousThrew = $false
    try {
        $null = Get-FullNupkgPathForVersion -ReleasesDir $AmbiguousDir -PackId $PackId -Version $CurrentVersion
    } catch {
        $AmbiguousThrew = $true
        Write-Host "    按预期 throw：$($_.Exception.Message)"
    }
    if (-not $AmbiguousThrew) {
        throw "断言失败：同版本 full 包重复时没有 throw，记录会指向不确定的包。"
    }
    Write-Host "    歧义控 PASS"

    Write-Host "全部通过（正控 / 负控 / 歧义控）"
    exit 0
} finally {
    if (Test-Path -LiteralPath $TempRoot) {
        Remove-Item -LiteralPath $TempRoot -Recurse -Force
    }
}
