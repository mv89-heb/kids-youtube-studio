#requires -Version 5.1
<#
Run the Kaggle GPU episode pipeline from Windows PowerShell 5.1.
This bypasses GitHub-hosted runner allocation; Kaggle still performs GPU inference.
No GitHub Actions minutes are consumed by this local launcher.
#>
[CmdletBinding()]
param(
    [ValidateSet(3, 6, 18, 24)]
    [int]$SceneCount = 3,
    [ValidateSet("hybrid", "ltx", "cogvideox")]
    [string]$VideoEngine = "hybrid",
    [string]$Storyboard = "assets/episodes/moonlit_meadow_3_scene_smoke_test.json",
    [string]$OutputDirectory = "output"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Read-SecretText([string]$Prompt) {
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
}

function Resolve-Python {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        & py -3.11 --version *> $null
        if ($LASTEXITCODE -eq 0) { return @("py", "-3.11") }
    }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        & python --version
        if ($LASTEXITCODE -eq 0) { return @("python") }
    }
    throw "Python 3.11 was not found. Install Python 3.11 and reopen PowerShell."
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot

if (-not (Test-Path (Join-Path $repoRoot $Storyboard) -PathType Leaf)) {
    throw "Storyboard file not found: $Storyboard"
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    throw "FFmpeg is missing. Install FFmpeg and ensure ffmpeg.exe is on PATH, then reopen PowerShell."
}

$pythonCommand = Resolve-Python
$pythonExe = $pythonCommand[0]
$pythonArgs = @()
if ($pythonCommand.Count -gt 1) { $pythonArgs = $pythonCommand[1..($pythonCommand.Count - 1)] }

Write-Host ""
Write-Host "Kaggle GPU free-quota check" -ForegroundColor Cyan
Write-Host "Open your Kaggle account's current accelerator quota page and verify that GPU hours remain."
Write-Host "Do not continue if the remaining quota is zero, unclear, or could incur a charge."
$verified = Read-Host "Have you personally verified positive Kaggle GPU quota and zero cost? (Y/N)"
if ($verified -notin @("Y", "y", "YES", "yes")) {
    throw "Stopped before installing or uploading anything: free Kaggle GPU quota was not confirmed."
}

$remainingText = Read-Host "Remaining Kaggle GPU quota (positive number of hours, as displayed)"
$remaining = 0.0
if (-not [double]::TryParse(
    $remainingText,
    [Globalization.NumberStyles]::Float,
    [Globalization.CultureInfo]::InvariantCulture,
    [ref]$remaining
) -or $remaining -le 0) {
    throw "A positive numeric remaining-quota value is required."
}

$checkedAt = (Get-Date).ToUniversalTime().ToString("o")
$evidence = @{
    KAGGLE_GPU = @{
        verified = $true
        remaining_units = $remaining
        cost_usd = 0
        checked_at = $checkedAt
        source = "https://www.kaggle.com/settings"
        models = @("kaggle-free-gpu")
    }
} | ConvertTo-Json -Depth 6 -Compress
$env:MEDIA_FREE_QUOTA_EVIDENCE_JSON = $evidence

try {
    $env:KAGGLE_USERNAME = Read-Host "Kaggle username"
    $env:KAGGLE_KEY = Read-SecretText "Kaggle API key (input is hidden)"
    if ([string]::IsNullOrWhiteSpace($env:KAGGLE_USERNAME) -or [string]::IsNullOrWhiteSpace($env:KAGGLE_KEY)) {
        throw "Kaggle credentials cannot be empty."
    }

    $env:KAGGLE_TTS_PROVIDER = "piper-he-noa"
    $env:KAGGLE_IMAGE_PROVIDER = "local_reuse"
    $env:AUTO_PUBLISH_ENABLED = "false"
    $env:PYTHONUNBUFFERED = "1"
    Write-Host ""
    Write-Host "Checking exact Kaggle quota attestation..." -ForegroundColor Cyan
    & $pythonExe @pythonArgs scripts/check_free_quota.py --prefix KAGGLE_GPU --model kaggle-free-gpu
    if ($LASTEXITCODE -ne 0) { throw "Kaggle quota preflight failed. No dataset or GPU kernel was launched." }

    Write-Host ""
    Write-Host "Installing project dependencies..." -ForegroundColor Cyan
    & $pythonExe @pythonArgs -m pip install -r requirements.txt "kaggle>=1.6" "piper-tts>=1.6.0,<2"
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }

    Write-Host ""
    Write-Host "Starting private Kaggle GPU smoke test ($SceneCount scenes)..." -ForegroundColor Cyan
    $runnerArgs = @(
        "scripts/run_kaggle_episode.py",
        "--scene-count", "$SceneCount",
        "--video-engine", $VideoEngine,
        "--storyboard-json", $Storyboard,
        "--voice", "Noa",
        "--privacy-status", "private",
        "--output-dir", $OutputDirectory
    )
    & $pythonExe @pythonArgs @runnerArgs
    if ($LASTEXITCODE -ne 0) { throw "Kaggle episode pipeline failed. Review the error above." }

    $videos = Get-ChildItem -Path $OutputDirectory -Filter "*.mp4" -File -ErrorAction SilentlyContinue
    if (-not $videos) { throw "Pipeline returned without an MP4 file. No success is claimed." }

    Write-Host ""
    Write-Host "MP4 files produced:" -ForegroundColor Green
    $videos | Select-Object FullName, Length, LastWriteTime | Format-Table -AutoSize
}
finally {
    Remove-Item Env:\KAGGLE_KEY -ErrorAction SilentlyContinue
    Remove-Item Env:\KAGGLE_USERNAME -ErrorAction SilentlyContinue
    Remove-Item Env:\MEDIA_FREE_QUOTA_EVIDENCE_JSON -ErrorAction SilentlyContinue
    Remove-Item Env:\KAGGLE_TTS_PROVIDER -ErrorAction SilentlyContinue
    Remove-Item Env:\KAGGLE_IMAGE_PROVIDER -ErrorAction SilentlyContinue
    Remove-Item Env:\AUTO_PUBLISH_ENABLED -ErrorAction SilentlyContinue
    Remove-Item Env:\PYTHONUNBUFFERED -ErrorAction SilentlyContinue
}
