@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || (
    echo Cannot open the backend folder. Extract the full ZIP to a writable folder.
    pause
    exit /b 1
)

if not exist "main.py" goto missing_files
if not exist "server.py" goto missing_files
if not exist "storage.py" goto missing_files
if not exist "requirements.txt" goto missing_files
set "venv_python=.venv\Scripts\python.exe"
if exist "%venv_python%" goto check_venv

set "python313=py -3.13"
%python313% -I -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>&1
if not errorlevel 1 goto create_venv
set "python313=python"
%python313% -I -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>&1
if errorlevel 1 goto missing_python

:create_venv
echo Creating .venv with Python 3.13...
%python313% -I -m venv .venv
if errorlevel 1 goto create_failed

:check_venv
"%venv_python%" -I -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>&1
if errorlevel 1 goto invalid_venv
"%venv_python%" -I -c "import tkinter" >nul 2>&1
if errorlevel 1 goto missing_tk
"%venv_python%" -B -c "import main" >nul 2>&1
if not errorlevel 1 goto launch

echo Installing backend dependencies from requirements.txt...
"%venv_python%" -I -m pip --version >nul 2>&1
if errorlevel 1 (
    "%venv_python%" -I -m ensurepip --upgrade
    if errorlevel 1 goto install_failed
)
"%venv_python%" -I -m pip install -r requirements.txt
if errorlevel 1 goto install_failed
"%venv_python%" -B -c "import main"
if errorlevel 1 goto install_failed

:launch
"%venv_python%" -B main.py
set "rc=%errorlevel%"
if "%rc%"=="0" goto finish
echo The backend exited with code %rc%. See the error above.
goto pause_and_finish

:missing_files
echo Backend files are missing. Extract the full ZIP and run start.bat from that folder.
goto fail

:missing_python
echo Python 3.13 was not found. Install Python 3.13 with Tcl/Tk and pip, then run start.bat again.
echo Enable the Python launcher or add Python 3.13 to PATH during installation.
goto fail

:create_failed
echo Could not create .venv. Check the Python installation and write access to this folder.
goto fail

:invalid_venv
echo The existing .venv cannot run Python 3.13. Rename .venv and run start.bat again to rebuild it.
goto fail

:missing_tk
echo Tkinter is missing. Add Tcl/Tk support to your Python 3.13 installation, then retry.
goto fail

:install_failed
echo Backend dependencies could not be installed or loaded. Check the error above and retry.

:fail
set "rc=1"

:pause_and_finish
pause

:finish
popd
exit /b %rc%
