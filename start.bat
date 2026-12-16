@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
".venv\Scripts\python.exe" -B main.py
set "rc=%errorlevel%"
popd
if not "%rc%"=="0" (
    echo Check Python 3.13 and backend requirements. See README.md.
    pause
)
exit /b %rc%
