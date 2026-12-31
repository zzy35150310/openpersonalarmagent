@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "python\pythonw.exe" (
  echo OPA 便携版缺少 python\pythonw.exe，请重新解压完整压缩包。
  pause
  exit /b 1
)
start "" "python\pythonw.exe" "app\opa_launcher.py"
