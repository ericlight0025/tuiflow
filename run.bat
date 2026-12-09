@echo off
REM 桌面捷徑指向這個檔。建議在 Windows Terminal 裡開。
cd /d %~dp0
chcp 65001 >nul
if exist config\services.company.yaml set TUIFLOW_SERVICES=services.company.yaml
.venv\Scripts\python -m tuiflow %*
