# 本地启动（PowerShell）
#
# 默认只监听 127.0.0.1，避免未经授权把工作台暴露到局域网/公网。
# 需要同一 WiFi 下的组员访问时：
#   .\scripts\start_frontend.ps1 -Lan
param(
    [switch]$Lan
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONIOENCODING = "utf-8"

# 注意：$Host 是 PowerShell 自动变量，这里必须用别的名字。
$BindHost = if ($Lan) { "0.0.0.0" } else { "127.0.0.1" }

Write-Host ""
Write-Host "========================================"
Write-Host "  ChinaStory Agent 国际传播工作台"
Write-Host "========================================"
Write-Host ""
Write-Host "[本机访问]  http://127.0.0.1:8000/"
Write-Host ""

if ($Lan) {
    Write-Host "[注意] 已启用局域网监听（-Lan）。仅在可信网络中使用。"
    $ips = Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object {
            $_.IPAddress -notlike "127.*" -and
            $_.IPAddress -notlike "169.254.*" -and
            $_.InterfaceAlias -notmatch "Loopback"
        } |
        Select-Object -ExpandProperty IPAddress

    if ($ips) {
        foreach ($ip in $ips) {
            Write-Host "[组员访问]  http://${ip}:8000/  （同一 WiFi / 局域网）"
        }
    } else {
        Write-Host "[组员访问]  未检测到局域网 IP，请运行 ipconfig 查看 IPv4"
    }
    Write-Host "组员不能使用 127.0.0.1；防火墙拦 8000 时请在 Windows 防火墙中允许 Python。"
} else {
    Write-Host "[组员访问]  未开启。需要局域网共享时运行：.\scripts\start_frontend.ps1 -Lan"
    Write-Host "            远程演示请另开窗口运行 scripts\start_frontend_ngrok.bat"
}

Write-Host ""
Write-Host "按 Ctrl+C 停止服务。"
Write-Host ""

python -m uvicorn api.main:app --host $BindHost --port 8000 --reload
