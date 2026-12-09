#!/usr/bin/env bash
# One-time setup on macOS (or Linux). Usage:  ./install.sh
set -euo pipefail
cd "$(dirname "$0")"

say() { printf "\n==> %s\n" "$*"; }

PY=""
if [[ "$(uname)" == "Darwin" ]]; then
  if ! command -v brew >/dev/null 2>&1; then
    echo "Homebrew is required. Install it from https://brew.sh, then run ./install.sh again."
    exit 1
  fi
  # Homebrew's ffmpeg has libass (captions) and VideoToolbox (Apple hardware encoding).
  if ! command -v ffmpeg >/dev/null 2>&1; then say "Installing ffmpeg"; brew install ffmpeg; fi
  if ! command -v node >/dev/null 2>&1 && ! command -v deno >/dev/null 2>&1; then
    say "Installing deno (yt-dlp needs a JavaScript runtime for YouTube)"; brew install deno
  fi
  if ! command -v python3.12 >/dev/null 2>&1; then say "Installing Python 3.12"; brew install python@3.12; fi
  PY="$(command -v python3.12)"
else
  for c in python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1; then PY="$(command -v "$c")"; break; fi
  done
  [[ -z "$PY" ]] && { echo "Python 3.10+ is required."; exit 1; }
  command -v ffmpeg >/dev/null 2>&1 || echo "Tip: install ffmpeg with your package manager for best results."
fi

say "Creating virtual environment with $PY"
"$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip -q
say "Installing Python packages (first run downloads a few hundred MB)"
.venv/bin/python -m pip install -r requirements.txt

say "Done."
cat <<'EOF'
Pick clips with ONE of these:
  Claude Code (best picks, uses your Claude subscription):
      curl -fsSL https://claude.ai/install.sh | bash      then run `claude` once to sign in
  Ollama (fully local):
      brew install ollama && ollama pull qwen3:14b

Then start the website:  ./web.sh
EOF
