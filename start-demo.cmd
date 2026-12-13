@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "demoPython=.venv-demo\Scripts\python.exe"
if exist "%demoPython%" goto dependencies

py -3 -c "import sys, tkinter; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
    py -3 -m venv .venv-demo
    goto checkenv
)
python -c "import sys, tkinter; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.10 or newer for Windows with Tcl/Tk, then run this file again.
    goto failed
)
python -m venv .venv-demo

:checkenv
if errorlevel 1 goto failed

:dependencies
if not exist ".venv-demo\installed-requirements.txt" goto install
fc /b requirements.txt ".venv-demo\installed-requirements.txt" >nul 2>&1
if not errorlevel 1 goto launch

:install
echo Installing the packages for KB Builder. The first run needs an internet connection.
"%demoPython%" -m pip --disable-pip-version-check install -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt ".venv-demo\installed-requirements.txt" >nul
if errorlevel 1 goto failed

:launch
set "mode=--gui-demo"
if /i "%~1"=="--empty" set "mode=--gui"
"%demoPython%" build_kb.py %mode%
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo KB Builder could not start. See the message above.
pause
popd
exit /b 1
