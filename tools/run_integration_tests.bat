@echo off
setlocal
where uv >nul 2>nul
if %ERRORLEVEL% neq 0 (
    echo ERROR: uv is not installed or not in PATH
    exit /b 1
)
uv run pytest tests/integration/ -m integration -v
set "TEST_EXIT_CODE=%ERRORLEVEL%"
exit /b %TEST_EXIT_CODE%
