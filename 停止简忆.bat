@echo off
setlocal
chcp 65001 >nul

echo ============================================
echo   正在停止 简忆 JianYi（8018 后端 + 5173 前端）
echo ============================================

powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8018,5173 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }" >nul 2>&1

echo.
echo ✅ 已停止 8018 与 5173 端口上的简忆服务进程。
timeout /t 2 /nobreak >nul
endlocal
