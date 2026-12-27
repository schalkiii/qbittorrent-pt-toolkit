@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
python "%~dp0site_free_check.py" %*
set RC=%ERRORLEVEL%
if not "%RC%"=="0" (
    echo.
    echo [ERROR] 站免检测失败，退出码 %RC%
)
echo.
pause
exit /b %RC%
