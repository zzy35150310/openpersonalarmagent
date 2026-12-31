@echo off
chcp 65001 >nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*opa_launcher.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo 已尝试关闭 OPA 后台服务。
timeout /t 2 >nul
