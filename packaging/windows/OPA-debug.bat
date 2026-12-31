@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在以调试模式启动 OPA，关闭此窗口即可停止服务。
"python\python.exe" "app\opa_launcher.py"
pause
