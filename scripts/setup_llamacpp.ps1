<#
.SYNOPSIS
    Install the pinned llama.cpp Windows CUDA build into $JARVIS_DATA_DIR\bin\llama.cpp\<tag>.

.DESCRIPTION
    CUDA 12.4 build: supports the RTX 2060 (Turing, sm_75) and runs on driver 591+.
    Downloads are verified against pinned SHA-256 digests (taken from the GitHub release).
    Re-running is safe: an existing install with llama-server.exe is left untouched.

.EXAMPLE
    .\scripts\setup_llamacpp.ps1
    .\scripts\setup_llamacpp.ps1 -DataDir E:\jarvis-data
#>
[CmdletBinding()]
param(
    [string]$DataDir = $(if ($env:JARVIS_DATA_DIR) { $env:JARVIS_DATA_DIR } else { 'D:\jarvis-data' })
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Tag = 'b12843'
$Base = "https://github.com/ggml-org/llama.cpp/releases/download/$Tag"
$Assets = @(
    @{ Name = "llama-$Tag-bin-win-cuda-12.4-x64.zip"
       Sha256 = '6acae41f998f7a30f173a8c4dbe2a5bbd2341af04474106090754cfc703df43c' },
    @{ Name = 'cudart-llama-bin-win-cuda-12.4-x64.zip'
       Sha256 = '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6' }
)

$Cache = Join-Path $DataDir 'cache\llama.cpp'
$Dest = Join-Path $DataDir "bin\llama.cpp\$Tag"

if (Test-Path (Join-Path $Dest 'llama-server.exe')) {
    Write-Host "llama.cpp $Tag already installed at $Dest"
    exit 0
}

New-Item -ItemType Directory -Force -Path $Cache, $Dest | Out-Null

foreach ($a in $Assets) {
    $zip = Join-Path $Cache $a.Name
    if (-not (Test-Path $zip)) {
        Write-Host "Downloading $($a.Name)"
        Invoke-WebRequest -Uri "$Base/$($a.Name)" -OutFile $zip
    }
    $hash = (Get-FileHash -Algorithm SHA256 $zip).Hash.ToLower()
    if ($hash -ne $a.Sha256) {
        Remove-Item $zip
        throw "SHA-256 mismatch for $($a.Name): got $hash, expected $($a.Sha256). File deleted."
    }
    Write-Host "Verified $($a.Name)"
    Expand-Archive -Path $zip -DestinationPath $Dest -Force
}

$server = Join-Path $Dest 'llama-server.exe'
if (-not (Test-Path $server)) { throw "llama-server.exe not found in $Dest after extraction" }
# llama-server prints its version to stderr; PowerShell 5.1 would treat that as an error.
$ErrorActionPreference = 'Continue'
$version = (& cmd /c "`"$server`" --version 2>&1") -join ' '
if ($LASTEXITCODE -ne 0) { throw "llama-server --version failed: $version" }
Write-Host $version
Write-Host "Installed llama.cpp $Tag to $Dest"
