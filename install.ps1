# One-time setup on Windows. Usage (PowerShell):  .\install.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Say($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

$py = $null
try { & py -3.12 --version *> $null; if ($LASTEXITCODE -eq 0) { $py = @("py", "-3.12") } } catch {}
if (-not $py) {
    Say "Installing Python 3.12 (winget)"
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
    $py = @("py", "-3.12")
}

if (-not (Get-Command node -ErrorAction SilentlyContinue) -and -not (Get-Command deno -ErrorAction SilentlyContinue)) {
    Say "Installing deno (yt-dlp needs a JavaScript runtime for YouTube)"
    winget install -e --id DenoLand.Deno --accept-source-agreements --accept-package-agreements
}

Say "Creating virtual environment"
& $py[0] $py[1] -m venv .venv
& .\.venv\Scripts\python -m pip install --upgrade pip -q
Say "Installing Python packages (first run downloads a few GB with the NVIDIA libraries)"
& .\.venv\Scripts\python -m pip install -r requirements.txt

Say "Done."
Write-Host @"
Pick clips with ONE of these:
  Claude Code (best picks, uses your Claude subscription):
      irm https://claude.ai/install.ps1 | iex      then run ``claude`` once to sign in
  Ollama (fully local):
      winget install Ollama.Ollama ; ollama pull qwen3:14b

Then start the website:  double-click web.cmd  (or run .\web.cmd)
ffmpeg is bundled; no separate install needed.
"@
