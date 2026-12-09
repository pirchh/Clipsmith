# Usage: .\clip.ps1 <file-or-url> [options]   (see README for options)
& "$PSScriptRoot\.venv\Scripts\python.exe" -m clipper @args
exit $LASTEXITCODE
