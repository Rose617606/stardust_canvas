# Stardust 桌面外壳

打包链第一件：证明「壳能起来、能拉起后端、能打开画布」。R1 已接上 Python 后端
（`canvas-gateway.exe`）；R2 首包（Velopack，**未签名冒烟包**）见
`packaging/README.md` 的「桌面安装包」一节。

**R1 改动面（6 个路径）**：`desktop/README.md`、`desktop/main.js`、`desktop/package.json`、
`desktop/backend.js`、`desktop/test/backend.test.js`、`desktop/test/main.test.js`。

## 目录

```
desktop/
├── package.json               # electron 44.9.0（精确锁定）；npm test = node --test
├── .gitignore                 # 本目录 node_modules
├── main.js                    # 主进程：单实例锁 / 后端生命周期 / BrowserWindow / 错误页 / 退出
├── backend.js                 # 后端协议件：env 白名单 / 端口探测 / 就绪轮询 / 限时停
├── preload.js                 # 最小桥面：只暴露只读版本信息
├── test/
│   ├── backend.test.js        # 后端状态机单测（零依赖）
│   └── main.test.js           # 启动链接线单测（假 electron 注入，零依赖）
├── scripts/
│   └── install-electron.js    # 安装期拉取 Electron 二进制（国内镜像，可用 ELECTRON_MIRROR 覆盖）
└── README.md
```

## 安装与测试

```powershell
cd desktop
npm install
npm test          # node --test（零测试依赖）
```

Electron 44 起二进制改为「首次使用时下载」，`npm install` 本身不再附带二进制。本项目用
`postinstall` 补回安装期下载，默认镜像为 `https://npmmirror.com/mirrors/electron/`（当前网络
直连 GitHub Releases 会失败）。需要换源时设置 `ELECTRON_MIRROR` 环境变量再安装。

## 两种运行模式

| 模式 | 触发条件 | 后端 | 加载目标 |
|---|---|---|---|
| 开发 | 设置了 `ELECTRON_START_URL`（如 `http://127.0.0.1:5173`） | 仍拉起，端口**固定 8001**（Vite 代理写死这个端口） | 该 URL（Vite dev server） |
| 生产 | `ELECTRON_START_URL` 未设置（或传了 `--production`） | 拉起，端口从 8001 起探测空闲端口 | **后端地址** `http://127.0.0.1:<port>/` |

```powershell
# 开发：先起前端 dev server，再起壳
cd ../web; npm run dev
# 另开一个终端
$env:ELECTRON_START_URL = "http://127.0.0.1:5173"
npm start

# 生产：先构建前端 + 后端 exe（见下一节），再起壳
cd ../desktop
npm run start:prod     # 等价于 npm start（未设置 ELECTRON_START_URL 时）
```

生产模式**不再加载 `stardust://` 静态页**——那条协议保留为错误/离线兜底通道。原因：静态
协议不代理 `/canvas-api` 与 `/ws`，装上也用不了（链状态表 §三-3 的最高风险项）。

## 后端 exe 从哪来

按顺序取第一个存在的：

1. `STARDUST_BACKEND_EXE`（**仅本机调试逃生门**，不进入子进程 env 白名单）；
2. 打包态：`<resources>/backend/canvas-gateway.exe`（R2 时把 `launcher.dist` 的内容平铺进
   `resources/backend`）；
3. 开发态：`<repo>/packaging/out/launcher.dist/canvas-gateway.exe`。

开发态构建（Nuitka 4.2.2，预计 10–20 分钟）：

```powershell
cd <repo>
.\packaging\build_backend.ps1
# 产物默认落在 %TEMP%\canvas-packaging\out\launcher.dist\
# 用逃生门指向它做真机 smoke：
$env:STARDUST_BACKEND_EXE = "$env:TEMP\canvas-packaging\out\launcher.dist\canvas-gateway.exe"
cd desktop; npm start
```

## 启动链（R1 验收口径）

1. **单实例锁**：抢不到直接退出——不 spawn、不建窗；第二次启动聚焦已有窗口。
2. **`whenReady` 内、`createMainWindow` 之前 spawn**：端口壳先探后传（`--host 127.0.0.1
   --port <port>`；开发态固定 8001）。
3. **env 白名单五枚，一个不多**：`STARDUST_WEB_DIST_DIR`／`STARDUST_LOG_DIR`／`STARDUST_PROJECTS_DIR`／
   `STARDUST_DATA_DIR`／`GATEWAY_NONCE`。**第一版不设 `NODE_ENV`**。
   - **安全支**：后端在 `NODE_ENV=production` 且缺 `STARDUST_MAIN_BRIDGE_*` 时会**拒绝一切删除**
     （响亮报错）——这是防误删的安全支，不是坑。
   - **已登记的边界（R1 桌面壳）**：`STARDUST_MAIN_BRIDGE_URL`／`STARDUST_MAIN_BRIDGE_TOKEN`
     **不在五枚白名单里** ⇒ 桥接删除走 `fs.rm` **永久删除**（不进回收站）。要恢复回收站语义，
     需把桥接地址/令牌纳入白名单（产品未拍板），或由后端提供带 nonce 的删除端点；
     R1 不改变这条边界。
4. **四头落点显式覆盖**（缺省 `Stardust`／`~/StardustCanvas` 会串位）：
   - 数据/工作区：`文档\StardustCanvas`（`canvas.json` 由后端 launcher 在此创建）
   - 日志：`%APPDATA%\StardustCanvas\logs`
   - 缓存/数据根：`%LOCALAPPDATA%\StardustCanvas\cache`
5. **就绪判据**：`GET /api/health/live` 返回 200 **且** `X-Gateway-Nonce` 等于本次注入值
   （防上一轮残留网关占端口）。轮询 300 ms、单次 2 s、总 60 s。
6. **就绪后**才 `loadURL(http://127.0.0.1:<port>/)`；窗口在 spawn 后立即创建（隐藏到
   `ready-to-show`），超时期间不会「毫无反馈」。
7. **退出**：`before-quit` 限时停后端——先 `child.kill()`，宽限 1 s 未退则
   `taskkill /PID <pid> /T /F` 收进程树；`stop()` 幂等，不留 `canvas-gateway.exe` 孤儿。

### 平台事实与撤法（我方自定）

| 决定 | 依据 / 撤法 |
|---|---|
| Windows 上 `child.kill()` 即硬杀（TerminateProcess，无优雅信号） | Node/libuv 在 Windows 没有 CTRL_BREAK 通道。撤法：后端增加带 nonce 的 shutdown 端点，或加 Windows helper 发 `GenerateConsoleCtrlEvent`。硬杀的代价是后端走不到 clean-exit 标记，下一次启动会被 `crash_watch` 判为「上次崩溃」——这是自愈路径，不丢数据。 |
| 就绪总超时 60 s | 任务口径 60 s；慢机器可调 `READY_TOTAL_TIMEOUT_MS`（`backend.js`）。 |
| 开发态后端固定 8001 | Vite 代理写死 8001；生产态才做端口探测。 |
| `STARDUST_BACKEND_EXE` 逃生门 | 只影响壳找 exe 的路径，不传给子进程；删掉这段候选即可撤回。 |

## 失败时用户看到什么

所有失败都是**中文人话错误页**（不白屏、不加载半死的后端地址），并附日志目录；后端自己
说了话的失败会附 stderr 尾巴（限长 4000 字、**nonce 已隐藏**）：

| 失败 | 判据 | 人话要点 |
|---|---|---|
| 缺 exe | 候选路径都不存在 | 「找不到后端程序」+ 已查找路径 + 重装/构建建议 |
| 端口耗尽 | 从 8001 起 100 个端口都不可用 | 「找不到可用端口」+ 关闭占用程序 |
| spawn 失败 | spawn 同步抛错 / `error` 事件 | 「后端程序启动失败」+ 原因 |
| 工作区被占 | 后端退出码 **3**（`instance_guard.EXIT_CODE_WORKSPACE_BUSY`） | 「工作区已被另一个程序占用」+ 先关另一个窗口 |
| 就绪超时 | 60 s 内 health 未通过 | 「后端启动超时」+ 最后一次探测明细 |
| 就绪后崩溃 | 子进程在 `backendUrl` 就绪后退出 | 「后端意外退出（退出码 N）」+ stderr 尾巴 |

错误页加载失败会熔断（`did-fail-load` 与 `loadURL` 拒绝双触发已去重），不会无限重载。

## 安全默认

- `contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`；preload 只暴露
  `window.stardustDesktop.versions`（electron/chrome/node 版本字符串），不暴露任何 Node API。
- 窗口内 HTTP(S) 外链交给系统浏览器，壳内不开不受控的新窗口。
- `stardust://` 私有协议保留路径穿越拦截（`resolveRequestedFilePath`），只伺服 `web/dist`。
- 后端只绑 `127.0.0.1`（不触发 Windows 防火墙入站提示；标准：`平台规范/防火墙与loopback`）。
- 标准参照：Electron 官方 security 文档（官方文档本地副本）（`contextIsolation` / `sandbox` /
  不加载不可信远程内容）、Electron 官方 distribution-overview 文档（官方文档本地副本）。

## 日志

主进程日志**同时**写 console 与 `%APPDATA%\StardustCanvas\logs\main.log`（UTF-8；每行
`[desktop/main] <ISO 时间> [INFO|WARN|ERROR] 消息`）：运行模式、拉起后端（exec/pid/url）、
就绪地址、`did-finish-load`、加载失败、渲染进程退出、退出前停后端、停止结果。

- **轮转**：单文件 5 MiB；写满后 `main.log → main.log.1 → …`，保留 3 份（磁盘上限约 20 MiB）。
- **脱敏**：`token`／`password`／`api_key`／`Authorization`（含 Basic/Digest/Proxy）等键的值在落盘前替换为「【已隐藏】」。
- **防注入**：消息/堆栈里的真实换行转义为 `\n`，一条日志只占一个物理行（不能伪造 `[ERROR]` 行）。
- **降级**：目录创建失败或写盘失败时只输出到 console，不抛异常；首次错误在 console 报一次。

后端自己的日志走 `%APPDATA%\StardustCanvas\logs\backend.log`（按天轮转、脱敏）。

## R1 真机 smoke 读数

（2026-10-19 实测；证据文件为 R1 恢复取证记录，见交付报告。）

- 单测（R1 交付时）：`npm test` → **44 pass / 0 fail**；R2 加了 2 条 Velopack 接线测试，
  现 **46 pass / 0 fail**。
- 后端 exe：`%TEMP%\canvas-packaging\out\launcher.dist\canvas-gateway.exe`，
  95,614,464 B（91.19 MiB），sha256 `ae460cec…05fc9d`；`--check-deps` 解析到随包 ffmpeg/ffprobe。
- 生产模式（literal `npm start`）：窗口标题「Stardust」，加载
  `http://127.0.0.1:8001/`；`/api/health/live` → 200、`X-Gateway-Nonce` 存在、
  体 `{"status":"ok","info":{},"error":{},"details":{}}`。工作台 UI 正常渲染（非错误边界）。
- 单实例：应用运行中第二次 `npm start` → `已有实例在运行，本次启动直接退出`，不 spawn。
- 退出：`CloseMainWindow()` 后 npm/Electron 退出，`canvas-gateway.exe` 无残留，健康端点拒绝连接。
- 错误路径各跑一次：缺 exe／工作区被占（退出码 3）／健康超时（60 s）都是中文错误页；
  后端的 stderr 尾巴按 GBK 兜底解码，nonce 已隐藏。
- 官方裸包探针（`packaging/probe_bare.py`）：就绪 1.202 s；`health/live`、`health/ready`、
  `/api/canvas`、`/canvas-api/api/canvas`、`/api/asset-center/entities`、`/` 全 200；
  `CTRL_BREAK` 优雅退出 rc=0。

## 当前边界（下一件再做）

- 更新按钮 / preload 更新 IPC / 更新 feed（R2 后续；接线顺序见 `packaging/README.md`）。
- 签名、SmartScreen、压缩归档/fuses、干净机安装验收（R2 后续）。
- 后端崩溃后的自动重启不做（当前给错误页 + 重开应用；`crash_watch` 会在下一次启动自愈）。
- 工作流库/授权服务是否随包，按 R2 产品拍板。
