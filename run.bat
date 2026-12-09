@echo off
REM 桌面捷徑指向這個檔。
REM   run.bat          開專用 Windows Terminal 視窗（置中、長寬 1/3、字體大小看 settings.yaml 的 window）
REM   run.bat run      在目前視窗執行
REM   run.bat check / login / export
cd /d %~dp0
chcp 65001 >nul
if exist config\services.company.yaml set TUIFLOW_SERVICES=services.company.yaml
if "%~1"=="" (
  .venv\Scripts\python -m tuiflow window
) else (
  .venv\Scripts\python -m tuiflow %*
)
