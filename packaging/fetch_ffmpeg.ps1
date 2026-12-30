<#
.SYNOPSIS
    Fetch FFmpeg Windows binaries (ffmpeg.exe, ffprobe.exe) into vendor\ffmpeg.

.DESCRIPTION
    The FFmpeg project itself does NOT publish official Windows binaries.
    Recommended Windows build provider: BtbN FFmpeg-Builds
        https://github.com/BtbN/FFmpeg-Builds/releases
        LGPL variant: ffmpeg-master-latest-win64-lgpl.zip
        GPL  variant: ffmpeg-master-latest-win64-gpl.zip

    Which variant a package ships MUST match the FFmpeg row in
    THIRD_PARTY_NOTICES.md (repo root):
        LGPL variant -> LGPL-2.1-or-later
        GPL  variant -> GPL-2.0-or-later
    License information: https://ffmpeg.org/legal.html

    Integrity: SHA256 must be pinned on the FIRST download from a machine with
    network access, then written back into the EXAMPLE below (replace the
    <64-hex-sha256> placeholder). Never invent a hash.

    Exit codes:
        0  success
        2  -Sha256 is empty or not a 64-character hex string
        3  downloaded file SHA256 does not match -Sha256
        4  destination already contains ffmpeg.exe/ffprobe.exe and -Force was not given
        5  ffmpeg.exe or ffprobe.exe not found inside the downloaded archive

.PARAMETER SourceUrl
    Direct download URL of the FFmpeg Windows zip archive (required).

.PARAMETER Sha256
    Expected SHA256 of the zip archive, 64 hex characters (required).

.PARAMETER DestDir
    Output directory for ffmpeg.exe and ffprobe.exe.
    Default: <this script's parent>\vendor\ffmpeg

.PARAMETER Force
    Required when DestDir already contains ffmpeg.exe or ffprobe.exe.

.EXAMPLE
    .\fetch_ffmpeg.ps1 `
        -SourceUrl "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-lgpl.zip" `
        -Sha256 "<64-hex-sha256>"

    Replace <64-hex-sha256> with the real hash computed on the first download:
        Get-FileHash -Algorithm SHA256 .\ffmpeg-master-latest-win64-lgpl.zip
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$SourceUrl,

    [Parameter(Mandatory = $true)]
    [string]$Sha256,

    [string]$DestDir = (Join-Path $PSScriptRoot '..\vendor\ffmpeg'),

    [switch]$Force
)

$ErrorActionPreference = 'Stop'

if (-not ($Sha256 -match '^[0-9a-fA-F]{64}$')) {
    Write-Host 'ERROR: -Sha256 must be a 64-character hexadecimal string (no "0x", no dashes).'
    exit 2
}

$DestDir = [System.IO.Path]::GetFullPath($DestDir)
$ffmpegPath = Join-Path $DestDir 'ffmpeg.exe'
$ffprobePath = Join-Path $DestDir 'ffprobe.exe'

if (((Test-Path -LiteralPath $ffmpegPath) -or (Test-Path -LiteralPath $ffprobePath)) -and (-not $Force)) {
    Write-Host "ERROR: destination already contains ffmpeg.exe/ffprobe.exe ($DestDir). Re-run with -Force to overwrite."
    exit 4
}

# TLS 1.2 for Windows PowerShell 5.1 on older hosts.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$tmpRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('ffmpeg-fetch-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmpRoot -Force | Out-Null

try {
    $zipPath = Join-Path $tmpRoot 'ffmpeg.zip'
    Write-Host "Downloading: $SourceUrl"
    Invoke-WebRequest -Uri $SourceUrl -OutFile $zipPath -UseBasicParsing

    $actualHash = (Get-FileHash -Path $zipPath -Algorithm SHA256).Hash
    if ($actualHash -ne $Sha256) {
        Write-Host "ERROR: SHA256 mismatch. Expected $($Sha256.ToUpperInvariant()), got $actualHash"
        exit 3
    }
    Write-Host "SHA256 OK: $actualHash"

    $extractDir = Join-Path $tmpRoot 'extract'
    Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force

    $ffmpegSrc = Get-ChildItem -Path $extractDir -Filter 'ffmpeg.exe' -Recurse -File | Select-Object -First 1
    $ffprobeSrc = Get-ChildItem -Path $extractDir -Filter 'ffprobe.exe' -Recurse -File | Select-Object -First 1
    if (($null -eq $ffmpegSrc) -or ($null -eq $ffprobeSrc)) {
        Write-Host 'ERROR: ffmpeg.exe / ffprobe.exe not found in the downloaded archive.'
        exit 5
    }

    New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    Copy-Item -LiteralPath $ffmpegSrc.FullName -Destination $ffmpegPath -Force
    Copy-Item -LiteralPath $ffprobeSrc.FullName -Destination $ffprobePath -Force

    $ffmpegSize = (Get-Item -LiteralPath $ffmpegPath).Length
    $ffprobeSize = (Get-Item -LiteralPath $ffprobePath).Length
    Write-Host ('ffmpeg.exe  : {0:N0} bytes -> {1}' -f $ffmpegSize, $ffmpegPath)
    Write-Host ('ffprobe.exe : {0:N0} bytes -> {1}' -f $ffprobeSize, $ffprobePath)
}
finally {
    Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
}
