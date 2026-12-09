# Start the Clipsmith website (Windows):  .\web.ps1
& "$PSScriptRoot\.venv\Scripts\python.exe" -m clipper.web @args
exit $LASTEXITCODE
