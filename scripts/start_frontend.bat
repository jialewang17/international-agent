@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set "BIND_HOST=127.0.0.1"

rem 默认只监听本机回环地址，避免未经授权把工作台暴露到局域网/公网。
rem 需要同一 WiFi 下的组员访问时，显式加参数：scripts\start_frontend.bat --lan
if /i "%~1"=="--lan" set "BIND_HOST=0.0.0.0"

echo.
echo ========================================
echo   ChinaStory Agent 国际传播工作台
echo ========================================
echo.
echo [本机访问]  http://127.0.0.1:8000/
echo.

if "%BIND_HOST%"=="0.0.0.0" (
  echo [注意] 已启用局域网监听（--lan）。仅在可信网络中使用。
  powershell -NoProfile -Command ^
    "$ips = Get-NetIPAddress -AddressFamily IPv4 ^| Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.InterfaceAlias -notmatch 'Loopback' } ^| Select-Object -ExpandProperty IPAddress; if ($ips) { $ips ^| ForEach-Object { Write-Host ('[组员访问]  http://{0}:8000/  （同一 WiFi / 局域网）' -f $_) } } else { Write-Host '[组员访问]  未检测到局域网 IP，请在本机运行 ipconfig 查看 IPv4 地址' }"
  echo 若组员仍进不去：检查 Windows 防火墙是否允许 Python 入站。
) else (
  echo [组员访问]  未开启。需要局域网共享时运行：scripts\start_frontend.bat --lan
  echo              远程演示请另开窗口运行 scripts\start_frontend_ngrok.bat
)

echo.
echo 按 Ctrl+C 可停止服务。
echo.

python -m uvicorn api.main:app --host %BIND_HOST% --port 8000 --reload

pause
