@echo off
setlocal
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    py -3.13 -m venv ".venv"
    if errorlevel 1 (
        echo Install 64-bit Python 3.13 with the Windows Python launcher, then run this file again.
        goto failed
    )
)

if not exist ".venv\.ticketdesk-ready" (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Setup could not install the dependencies. Check your internet connection and try again.
        goto failed
    )
    type nul > ".venv\.ticketdesk-ready"
)

".venv\Scripts\python.exe" launch.py
if errorlevel 1 goto failed
popd
exit /b 0

:failed
pause
popd
exit /b 1
