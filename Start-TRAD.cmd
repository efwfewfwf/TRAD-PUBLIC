@echo off
setlocal
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\python.exe" (
    python -m venv backend\.venv
    if errorlevel 1 goto failed
)
set "PY=backend\.venv\Scripts\python.exe"
"%PY%" -c "import fastapi, uvicorn, numpy, scipy, polars, pydantic" >nul 2>&1
if errorlevel 1 (
    "%PY%" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
if not exist "frontend\dist\index.html" (
    call npm.cmd --prefix frontend ci
    if errorlevel 1 goto failed
    call npm.cmd --prefix frontend run build
    if errorlevel 1 goto failed
)
"%PY%" run.py
if not errorlevel 1 exit /b 0
:failed
echo Unable to launch. See README.md for setup instructions.
pause
exit /b 1
