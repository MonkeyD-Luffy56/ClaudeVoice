# Claude Voice installer for a new Windows PC.
# Right-click this file > "Run with PowerShell" (or: powershell -ExecutionPolicy Bypass -File install.ps1).
# Installs what's missing (uv, ffmpeg, Claude Code), sets up Python, adds the natural voice on PCs
# with an NVIDIA graphics card, and makes Claude Voice start with Windows. Safe to run again.
# Slower PCs get light mode by themselves: a smaller download and less work for the PC.
# To choose: install.ps1 -Light  or  install.ps1 -Full

param([switch]$Light, [switch]$Full)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User") + ";$env:USERPROFILE\.local\bin"
}
function Have($name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }

Step "Checking tools"
Refresh-Path
if (-not (Have "uv")) {
    Write-Host "Installing uv (Python manager)..."
    powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
    Refresh-Path
}
if (-not (Have "ffmpeg")) {
    Write-Host "Installing ffmpeg..."
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    Refresh-Path
}
if (-not (Have "claude")) {
    Write-Host "Installing Claude Code..."
    powershell -ExecutionPolicy Bypass -c "irm https://claude.ai/install.ps1 | iex"
    Refresh-Path
}
foreach ($t in "uv", "ffmpeg", "claude") {
    if (-not (Have $t)) { throw "$t is still missing. Close this window, open a new one and run the installer again." }
}

Step "Setting up Python and packages (a few minutes the first time)"
if ($Light -or $Full) {  # remember the choice
    $settings = if (Test-Path "settings.json") { Get-Content "settings.json" -Raw -Encoding UTF8 | ConvertFrom-Json } else { New-Object PSObject }
    $settings | Add-Member -Force performance $(if ($Light) { "light" } else { "full" })
    [IO.File]::WriteAllText("$root\settings.json", ($settings | ConvertTo-Json -Depth 9))
}
$gpu = Have "nvidia-smi"
uv sync --inexact
if ($LASTEXITCODE) { throw "uv sync failed" }
$mode = & .venv\Scripts\python.exe -m claude_voice.perf
if ($LASTEXITCODE) { throw "Claude Voice could not start its setup check" }
$light = $mode -eq "light"
if ($gpu -and -not $light) {
    uv sync --extra gpu
    if ($LASTEXITCODE) { throw "uv sync failed" }
}

if ($light) {
    Write-Host "`nLight mode: using the online voice and a smaller speech model." -ForegroundColor Yellow
} elseif ($gpu) {
    Step "NVIDIA graphics card found: installing the natural voice (about 3 GB)"
    if (-not (Test-Path ".tts-venv")) { uv venv --python 3.11 .tts-venv }
    uv pip install --python .tts-venv\Scripts\python.exe torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
    uv pip install --python .tts-venv\Scripts\python.exe chatterbox-tts "setuptools<81" pyworld
    if ($LASTEXITCODE) { Write-Warning "Natural voice install failed; Claude Voice will use the standard voice." }
} else {
    Write-Host "`nNo NVIDIA graphics card: using the standard voice and the CPU speech model." -ForegroundColor Yellow
}

if (-not $light) {
Step "Installing the blended voices (Kokoro, about 350 MB, runs on the CPU)"
if (-not (Test-Path ".kokoro-venv")) { uv venv --python 3.12 .kokoro-venv }
uv pip install --python .kokoro-venv\Scripts\python.exe "kokoro-onnx==0.6.1" pyworld pyloudnorm scipy "setuptools<81"
if ($LASTEXITCODE) { Write-Warning "Kokoro install failed; Claude Voice will use another voice." }
New-Item -ItemType Directory -Force "models\kokoro" | Out-Null
foreach ($f in "kokoro-v1.0.onnx", "voices-v1.0.bin") {
    if (-not (Test-Path "models\kokoro\$f")) {
        curl.exe -fL --retry 3 -o "models\kokoro\$f.part" "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$f"
        if ($LASTEXITCODE) { Write-Warning "Could not download $f; Claude Voice will use another voice." }
        else { Move-Item -Force "models\kokoro\$f.part" "models\kokoro\$f" }
    }
}
}

Step "Adding JuniperAI to Startup and the Start menu"
$shell = New-Object -ComObject WScript.Shell
$programs = [Environment]::GetFolderPath("Programs")
# the old names (from before the rename) would start her twice
Remove-Item "$programs\Startup\Claude Voice.lnk", "$programs\Claude Voice.lnk" -ErrorAction SilentlyContinue
foreach ($lnk in "$programs\Startup\JuniperAI.lnk", "$programs\JuniperAI.lnk") {
    $s = $shell.CreateShortcut($lnk)
    $s.TargetPath = "$root\.venv\Scripts\pythonw.exe"
    $s.Arguments = "-m claude_voice.app"
    $s.WorkingDirectory = $root
    $s.IconLocation = "$root\assets\claude_voice.ico,0"
    $s.Save()
}

Step "Claude Code sign-in"
Write-Host "Claude Voice uses Claude Code as its brain, so it must be signed in on this PC."
Write-Host "If it isn't yet: a Claude window opens next. Sign in, then type /exit to close it."
$answer = Read-Host "Open Claude Code to sign in now? (y/n)"
if ($answer -match "^y") { claude }

Step "Starting JuniperAI"
Start-Process "$programs\Startup\JuniperAI.lnk"
Write-Host "`nDone. The mascot appears in a few seconds (the first start downloads the speech model, so allow a minute or two)." -ForegroundColor Green
Write-Host "It starts by itself whenever you log in to Windows."
Read-Host "Press Enter to close"
