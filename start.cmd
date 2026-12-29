@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, python_multipart, PIL" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
if not exist "frontend\dist\index.html" (
    pushd frontend
    if not exist "node_modules\.bin\vite.cmd" (
        call npm.cmd ci
        if errorlevel 1 goto frontend_failed
    )
    call npm.cmd run build
    if errorlevel 1 goto frontend_failed
    popd
)
".venv\Scripts\python.exe" -m archive --browser
if errorlevel 1 goto failed
popd
exit /b 0

:frontend_failed
popd
:failed
echo Startup failed. Check the messages above and the setup instructions in README.md.
popd
pause
exit /b 1

