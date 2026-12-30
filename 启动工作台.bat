@echo off
chcp 936 >nul 2>&1
title 画布工作台 · Stardust
setlocal EnableExtensions

REM ============================================================================
REM  ★ 本文件正文用 GBK（代码页 936）保存，不是 UTF-8 ——
REM    这是实测踩出来的坑：cmd 解析批处理时按"当前控制台代码页"解码，
REM    双击打开的窗口用的是系统默认代码页（本机 936）。文件存成 UTF-8 而
REM    窗口在 936 下解码，中文那几行的字节偏移会错位，cmd 会把注释从中间
REM    当成命令执行（实测：会把 REM 注释的尾巴当成命令，报一串"不是内部
REM    或外部命令"，然后误报"找不到 npm"）。改成同码页（936 存 + 936 解）
REM    就完全正常。上面那行 chcp 936 与文件编码配套，别单独改。
REM    要把本文件改存成 UTF-8 的话，必须同时把上面那行改成 chcp 65001。
REM    这一段注释也是同样的道理：内容在文件里是 GBK 字节。
REM
REM  画布工作台 · 一键启动
REM  —— 双击本文件即可，不需要任何命令行知识。
REM
REM  双击后它做四件事：
REM    1. 用本仓的 venv 起后端服务（优先 .venv312，回退 .venv）。
REM       Why 必须本仓的 venv：系统 python 读不到本仓模块（会报
REM       No module named 'server'）。入口 = src\server\entry.py 的 main()
REM       （生产装配点：建 app -> 起监听 -> 启动钩子 -> uvicorn）。
REM    2. 用 vite 起前端界面：web（/canvas-api 代理 -> 后端端口）。
REM       Why 要起前端：后端只出 JSON 接口、没有任何页面；构建产物 web\dist
REM       里没有代理那一层 -> 界面只能由 dev server 提供。
REM    3. 等两个服务真能应答（轮询 HTTP，不是"睡固定秒数"）。
REM    4. 打开浏览器到界面地址，然后把这个窗口留成状态窗。
REM
REM  ★ 关掉这个窗口 = 停止工作台。两个服务都是本窗口的子进程，跟着一起停；
REM    要停就关窗口（或在本窗口里按 Ctrl+C），没有别的步骤。
REM
REM  端口（Why 不占 8001）：
REM    8001 = 本仓后端的历史默认值（也做过旧网关的 preferredPort）-> 不占。
REM    -> 默认：后端 8600、前端 8601（可用环境变量 BACKEND_PORT / FRONTEND_PORT 覆盖）。
REM
REM  工作区（数据放哪）：默认 %USERPROFILE%\Documents\流坊
REM    依据 = 与桌面壳同一个数据目录（不进仓库、与代码分开）。
REM    可用环境变量 CANVAS_WORKSPACE_DIR 覆盖。
REM    目录不存在时本脚本会建出来（只建这一个目录）。
REM
REM  ★ FFMPEG_PATH / FFPROBE_PATH = 仓库内随包的 vendor\ffmpeg
REM    媒体四条（缩略图 / 视频流 / 播放 / 波形）要 ffmpeg。这里把 PATH 前置到
REM    %~dp0vendor\ffmpeg，并把两个变量默认指到那里的 ffmpeg.exe / ffprobe.exe。
REM    要换成本机别处的 ffmpeg，设 FFMPEG_PATH / FFPROBE_PATH 两个环境变量即可。
REM
REM  完整日志（本窗口只显示状态与错误）：
REM    %TEMP%\canvas-workbench\backend.log  /  frontend.log
REM ============================================================================

set "ROOT=%~dp0"
set "WEB=%ROOT%web"

REM venv 两档：发版 .venv312（Python 3.12）优先；日常 .venv 回退。
set "PY=%ROOT%.venv312\Scripts\python.exe"
if not exist "%PY%" set "PY=%ROOT%.venv\Scripts\python.exe"

if not defined BACKEND_PORT  set "BACKEND_PORT=8600"
if not defined FRONTEND_PORT set "FRONTEND_PORT=8601"
if not defined CANVAS_WORKSPACE_DIR set "CANVAS_WORKSPACE_DIR=%USERPROFILE%\Documents\流坊"
set "WS=%CANVAS_WORKSPACE_DIR%"

REM 随包 ffmpeg：PATH 前置 + 显式默认（显式变量优先于 PATH）。
set "FFMPEG_DIR=%ROOT%vendor\ffmpeg"
if not defined FFMPEG_PATH  set "FFMPEG_PATH=%FFMPEG_DIR%\ffmpeg.exe"
if not defined FFPROBE_PATH set "FFPROBE_PATH=%FFMPEG_DIR%\ffprobe.exe"
set "PATH=%FFMPEG_DIR%;%PATH%"

REM 子进程日志强制 UTF-8：中文 Windows 的默认编码是 GBK，日志里带中文路径时
REM 会变成乱码甚至抛 UnicodeEncodeError。只影响标准输出的编码，不影响任何业务行为。
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
REM 后端子进程从本仓 src 导入（即便 venv 的 editable 安装指向了别处，也落对本仓）。
set "PYTHONPATH=%ROOT%src"
REM 前端 dev server 的代理目标（vite.config.ts 读的就是这个变量）
set "CANVAS_GATEWAY_URL=http://127.0.0.1:%BACKEND_PORT%"

set "LOG_DIR=%TEMP%\canvas-workbench"
set "LOG_BACKEND=%LOG_DIR%\backend.log"
set "LOG_FRONTEND=%LOG_DIR%\frontend.log"

cls
echo.
echo ============================================================
echo   画布工作台 · 一键启动
echo ============================================================
echo   界面地址 : http://127.0.0.1:%FRONTEND_PORT%/
echo   后端端口 : %BACKEND_PORT%
echo   数据目录 : %WS%
echo ============================================================
echo.

REM ---------------------------- 前置检查 ----------------------------

if not exist "%PY%" (
  echo [错误] 找不到本仓的 Python 运行环境：
  echo        %PY%
  echo        这一步只需要做一次：在本仓库目录里建好 venv 并装好依赖。
  echo        （发版口径 .venv312；日常口径 .venv。）
  echo        注意：不能用系统的 python，它读不到本仓的模块。
  goto :die
)

where npm >nul 2>&1
if errorlevel 1 (
  echo [错误] 找不到 npm（Node.js）。
  echo        界面那一半要用它来起。请先装好 Node.js，或者找维护的人处理。
  goto :die
)

if not exist "%WEB%\node_modules" (
  echo [错误] 前端依赖还没有装：
  echo        %WEB%\node_modules 不存在
  echo        这一步只需要做一次：在 web 目录里跑一次 npm install。
  goto :die
)

if not exist "%WS%" mkdir "%WS%" >nul 2>&1
if not exist "%WS%" (
  echo [错误] 建不出数据目录：
  echo        %WS%
  echo        请确认这个盘存在、并且你有写权限；也可以用环境变量
  echo        CANVAS_WORKSPACE_DIR 指到别的目录。
  goto :die
)

call :port_in_use %BACKEND_PORT%
if not errorlevel 1 goto :busy_backend
call :port_in_use %FRONTEND_PORT%
if not errorlevel 1 goto :busy_frontend

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1
type nul >"%LOG_BACKEND%"
type nul >"%LOG_FRONTEND%"

REM ---------------------------- 起两个服务 ----------------------------

echo [1/3] 启动后端服务 · venv python · 端口 %BACKEND_PORT% ...
cd /d "%ROOT%"
start "stardust-backend" /b "%PY%" -c "from pathlib import Path; from server.entry import main; main(Path(r'%WS%\canvas.json'), host='127.0.0.1', port=%BACKEND_PORT%)" >"%LOG_BACKEND%" 2>&1

echo [2/3] 启动前端界面 · vite · 端口 %FRONTEND_PORT% ...
cd /d "%WEB%"
start "stardust-frontend" /b cmd /c "npm run dev -- --host 127.0.0.1 --port %FRONTEND_PORT% --strictPort" >"%LOG_FRONTEND%" 2>&1

echo [3/3] 等两个服务就绪 · 轮询 HTTP 应答 · 最长 60 / 90 秒 ...
call :wait_ready "http://127.0.0.1:%BACKEND_PORT%/api/health/ready" 60
if errorlevel 1 goto :fail_backend
echo       后端就绪 · http://127.0.0.1:%BACKEND_PORT%/
call :wait_ready "http://127.0.0.1:%FRONTEND_PORT%/" 90
if errorlevel 1 goto :fail_frontend
echo       前端就绪 · http://127.0.0.1:%FRONTEND_PORT%/

REM ---------------------------- 开浏览器 ----------------------------

start "" "http://127.0.0.1:%FRONTEND_PORT%/"

echo.
echo ============================================================
echo   工作台已经起来了 —— 浏览器应该自己打开了
echo.
echo     界面地址 : http://127.0.0.1:%FRONTEND_PORT%/
echo     数据目录 : %WS%
echo.
echo   ★ 关掉这个窗口 = 停止工作台（两个服务一起停）。
echo   ★ 浏览器没自动开的话，把上面那个地址复制到浏览器地址栏即可。
echo   ★ 出错时看这两个文件：
echo       %LOG_BACKEND%
echo       %LOG_FRONTEND%
echo ============================================================
echo.
echo   下面每 30 秒打一行"运行中"，说明工作台还活着。

set /a tick=0

:watch
ping -n 6 127.0.0.1 >nul
call :port_in_use %BACKEND_PORT%
if errorlevel 1 goto :died_backend
call :port_in_use %FRONTEND_PORT%
if errorlevel 1 goto :died_frontend
set /a tick+=1
if %tick% LSS 6 goto :watch
set /a tick=0
echo   [%TIME%] 运行中 · 界面 http://127.0.0.1:%FRONTEND_PORT%/
goto :watch

REM ---------------------------- 出错出口 ----------------------------

:busy_backend
echo [错误] 端口 %BACKEND_PORT% 已经被别的程序占用了，后端起不来。
echo.
echo        最可能的情况：工作台已经在跑了。那就直接打开界面：
echo            http://127.0.0.1:%FRONTEND_PORT%/
echo        如果界面打不开，就是这个端口被别的程序占着 ——
echo        请关掉那个程序，或者让维护的人把本文件里的 BACKEND_PORT 改成别的号。
goto :die

:busy_frontend
echo [错误] 端口 %FRONTEND_PORT% 已经被别的程序占用了，界面起不来。
echo.
echo        最可能的情况：工作台已经在跑了。那就直接打开界面：
echo            http://127.0.0.1:%FRONTEND_PORT%/
echo        如果界面打不开，就是这个端口被别的程序占着 ——
echo        请关掉那个程序，或者让维护的人把本文件里的 FRONTEND_PORT 改成别的号。
goto :die

:fail_backend
echo.
echo [错误] 后端服务没能在 60 秒内就绪。
echo        常见原因：端口被占、venv 坏了、工作区不可写。
echo        下面是它的日志末尾，完整日志：%LOG_BACKEND%
echo ------------------------------------------------------------
call :tail_log "%LOG_BACKEND%"
echo ------------------------------------------------------------
goto :end

:fail_frontend
echo.
echo [错误] 前端界面没能在 90 秒内就绪。
echo        常见原因：端口被占、npm 依赖损坏。
echo        下面是它的日志末尾，完整日志：%LOG_FRONTEND%
echo ------------------------------------------------------------
call :tail_log "%LOG_FRONTEND%"
echo ------------------------------------------------------------
goto :end

:died_backend
echo.
echo [错误] 后端服务已经停了（端口 %BACKEND_PORT% 不再应答），界面现在用不了。
echo        下面是它的日志末尾，完整日志：%LOG_BACKEND%
echo ------------------------------------------------------------
call :tail_log "%LOG_BACKEND%"
echo ------------------------------------------------------------
goto :end

:died_frontend
echo.
echo [错误] 前端界面已经停了（端口 %FRONTEND_PORT% 不再应答），界面现在打不开。
echo        下面是它的日志末尾，完整日志：%LOG_FRONTEND%
echo ------------------------------------------------------------
call :tail_log "%LOG_FRONTEND%"
echo ------------------------------------------------------------
goto :end

:end
echo.
echo   修好之后：关掉本窗口，再双击一次本文件即可。
echo.
pause
goto :eof

:die
echo.
echo   上面这个问题修好之前，工作台起不来。修好后再双击一次本文件。
echo.
pause
goto :eof

REM ---------------------------- 子过程 ----------------------------

REM %~1 = 端口号。返回码 0 = 有人在这个端口上 LISTENING，1 = 没人。
:port_in_use
netstat -ano -p TCP | findstr /C:"LISTENING" | findstr /C:":%~1 " >nul 2>&1
if errorlevel 1 exit /b 1
exit /b 0

REM %~1 = 探测的 URL，%~2 = 最长等多少秒。
REM 返回码 0 = 就绪（拿到了 HTTP 应答，任何状态码都算"服务活着"），1 = 超时。
REM Why 看 HTTP 应答而不是只看端口：端口开了不等于能服务；拿到应答才是真的能应答。
:wait_ready
powershell -NoProfile -ExecutionPolicy Bypass -Command "$deadline=(Get-Date).AddSeconds(%~2); while((Get-Date) -lt $deadline){ try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri '%~1' | Out-Null; exit 0 } catch { if($_.Exception.Response){ exit 0 } }; Start-Sleep -Milliseconds 400 }; exit 1"
exit /b %errorlevel%

REM %~1 = 日志文件路径。打印末尾若干行（UTF-8 读，免得中文变乱码）。
:tail_log
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p='%~1'; if(Test-Path -LiteralPath $p){ Get-Content -LiteralPath $p -Tail 25 -Encoding UTF8 } else { Write-Output '日志文件还没生成' }"
exit /b 0
