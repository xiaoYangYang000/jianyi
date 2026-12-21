@echo off
setlocal
chcp 65001 >nul
set "ROOT_DIR=%~dp0"

echo ========================================================
echo   简忆 JianYi v2.0 · AI 导演副驾驶与多轨视频剪辑工作台
echo ========================================================
echo.

:: 1. 检查运行环境
where python >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.9+ 并加入系统 PATH。
    pause
    exit /b 1
)

where npm.cmd >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到 Node.js / npm，请先安装 Node.js 18+。
    pause
    exit /b 1
)

:: 2. 首次启动或迁移环境时自动补装前端依赖
if not exist "%ROOT_DIR%frontend\node_modules" (
    echo [提示] 检测到前端依赖尚未安装，正在自动执行 npm install ...
    pushd "%ROOT_DIR%frontend"
    call npm.cmd install
    popd
)

:: 3. 清理旧进程占用（避免 8018 冲突或前端漂移到 5174 端口）
echo [1/4] 正在清理 8018 / 5173 端口旧进程...
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8018,5173 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }" >nul 2>&1
timeout /t 1 /nobreak >nul

:: 4. 启动 FastAPI 后端（四层 AI Copilot 内核 + 增量渲染引擎）
echo [2/4] 正在启动 FastAPI 后端服务 (http://127.0.0.1:8018) ...
start "简忆后端 FastAPI (8018)" /D "%ROOT_DIR%" cmd /k "python -m uvicorn backend.main:app --host 127.0.0.1 --port 8018"

:: 5. 启动 React Vite 前端工作台（固定 5173 端口）
echo [3/4] 正在启动 React 全屏剪辑工作台 (http://localhost:5173) ...
start "简忆前端工作台 React (5173)" /D "%ROOT_DIR%frontend" cmd /k "npm.cmd run dev -- --host localhost --port 5173 --strictPort"

:: 6. 智能探测端口就绪后自动打开浏览器
echo [4/4] 正在等待前后端服务就绪...
powershell -NoProfile -Command "$deadline=(Get-Date).AddSeconds(25); while((Get-Date) -lt $deadline){ $b=Get-NetTCPConnection -LocalPort 8018 -State Listen -ErrorAction SilentlyContinue; $f=Get-NetTCPConnection -LocalPort 5173 -State Listen -ErrorAction SilentlyContinue; if($b -and $f){ exit 0 }; Start-Sleep -Milliseconds 400 }"

echo.
echo ✅ 服务已就绪！正在打开浏览器：http://localhost:5173
echo    - 后端接口文档：http://127.0.0.1:8018/docs
echo    - 如需一键关闭前后端，请双击同目录下的「停止简忆.bat」
echo.
start "" "http://localhost:5173"
endlocal
