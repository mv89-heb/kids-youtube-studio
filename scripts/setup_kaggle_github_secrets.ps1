# Configure GitHub Actions secrets for Kaggle GPU runs.
# Safe handling: secrets are read locally and sent to GitHub CLI via stdin.
# No secret values are printed or committed.

$ErrorActionPreference = "Stop"
$repo = "mv89-heb/kids-youtube-studio"

function Fail($message) {
    Write-Host "ERROR: $message" -ForegroundColor Red
    exit 1
}

$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
    Fail "GitHub CLI (gh) is not installed. Install it from https://cli.github.com/ and reopen PowerShell."
}

& gh auth status *> $null
if ($LASTEXITCODE -ne 0) {
    Fail "GitHub CLI is not authenticated. Run: gh auth login"
}

# Select the existing Kaggle API token file without printing its contents.
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Title = "Select your Kaggle API token file (kaggle.json)"
$dialog.Filter = "Kaggle JSON (kaggle.json)|kaggle.json|JSON files (*.json)|*.json|All files (*.*)|*.*"
$dialog.FileName = "kaggle.json"
if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
    Fail "No Kaggle JSON file was selected."
}
$kaggleJsonPath = $dialog.FileName

try {
    $kaggle = Get-Content -LiteralPath $kaggleJsonPath -Raw | ConvertFrom-Json
} catch {
    Fail "The selected file is not valid JSON."
}
$username = [string]$kaggle.username
$key = [string]$kaggle.key
if ([string]::IsNullOrWhiteSpace($username) -or [string]::IsNullOrWhiteSpace($key)) {
    Fail "The JSON must contain non-empty 'username' and 'key' fields."
}

# Preserve an existing Gemini secret; only prompt when it is missing.
$existingSecrets = @(& gh secret list --repo $repo --json name --jq '.[].name')
if ($LASTEXITCODE -ne 0) {
    Fail "Could not read the repository secret names."
}
$needsGemini = $existingSecrets -notcontains "GEMINI_API_KEY"
$gemini = $null
$secureGemini = $null
if ($needsGemini) {
    Write-Host ""
    Write-Host "GEMINI_API_KEY is not set yet. Enter it now; typing will be hidden."
    $secureGemini = Read-Host "GEMINI_API_KEY" -AsSecureString
    if ($secureGemini.Length -eq 0) {
        Fail "GEMINI_API_KEY cannot be empty."
    }
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureGemini)
    try {
        $gemini = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
} else {
    Write-Host "Existing GEMINI_API_KEY found; it will be preserved."
}

function Set-GitHubSecret([string]$name, [string]$value) {
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $gh.Source
    $start.Arguments = "secret set $name --repo $repo"
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true

    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $start
    [void]$process.Start()
    $process.StandardInput.Write($value)
    $process.StandardInput.Close()
    $stdout = $process.StandardOutput.ReadToEnd()
    $stderr = $process.StandardError.ReadToEnd()
    $process.WaitForExit()

    if ($process.ExitCode -ne 0) {
        throw "GitHub could not save secret $name. $stderr"
    }
}

try {
    Set-GitHubSecret "KAGGLE_USERNAME" $username
    Write-Host "Saved: KAGGLE_USERNAME" -ForegroundColor Green

    Set-GitHubSecret "KAGGLE_KEY" $key
    Write-Host "Saved: KAGGLE_KEY" -ForegroundColor Green

    if ($needsGemini) {
        Set-GitHubSecret "GEMINI_API_KEY" $gemini
        Write-Host "Saved: GEMINI_API_KEY" -ForegroundColor Green
    }
} catch {
    Fail $_.Exception.Message
} finally {
    $username = $null
    $key = $null
    $gemini = $null
    $kaggle = $null
    if ($secureGemini) { $secureGemini.Dispose() }
}

Write-Host ""
Write-Host "All 3 required GitHub Actions secrets were submitted successfully." -ForegroundColor Green
Write-Host "Repository: $repo"
Write-Host "Next: GitHub -> Actions -> Kaggle Free GPU Animated Episode ($0) -> Run workflow."
Write-Host "Use 3 scenes and keep auto_upload disabled for the first test."
