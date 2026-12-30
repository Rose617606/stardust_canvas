# packaging/ —— 打包探路（不是发布流程）

> **这一页只回答一个问题**：「这个应用，能不能装到一台没有我们开发环境的机器上，起得来？」
> 它给的是**证据与障碍清单**，**不是**「能发布」的结论——发布要过的关在
> 《发布前检查清单》（内部文档，2026-10-15）（第 4／8b 行是本页两处先读）。

## 这里面是什么

| 文件 | 干什么 |
|---|---|
| `launcher.py` | Nuitka 的**顶层入口**。`src/server/entry.py` 没有 `if __name__ == "__main__"`（它靠 `python -c "from server.entry import main; ..."` 内联调起）⇒ 直接编 `entry.py` 出来的 exe **什么都不做**（账 119 坑清单第 1 条，实测原话）。本件就是那 3 行的正规落点。 |
| `build_backend.ps1` | 可复跑的构建脚本（Nuitka 路线）＝账 119 实跑命令 ＋ 用户令④ `--python-flag=no_docstrings` ＋ 两条迁移目录 ＋ `web/dist`。 |
| `build_desktop.ps1` | **桌面安装包组装**：Electron 运行时 + 壳代码 + 后端 + 前端 → `dist\StardustCanvas-win32-x64`（vpk `--packDir`），再调 `vpk pack` 出未签名冒烟包到 `releases\`。 |
| `build_local_worker.ps1` | **本地 TTS worker staging**（P-240）：从仓库根 `workers\` 复制 worker 源，按 `requirements-3.12.lock` 白名单复制 3.12 依赖＋NOTICE 到 `local-worker-staging\`；导入烟测失败 `exit 2`。 |
| `build_vendor_bundle.py` | **随包 ComfyUI 运行时 tar 组装**（B1）：`ComfyUI/` ＋ `wheels/` ＋ `bundle.json` ＋ `environment.lock.json`。target/版本/buildId/torch/kitchen/文件名全部必填，**没有旧 cu 变体默认值**。 |
| `verify_runtime_bundle.py` | **运行时 tar 的七闸**（B1）：cu126 残留／torch 三件唯一且 cu130／bundle.json 与 wheel 实读一致／manifest 四名一致／lock 与文件逐项 sha+size／无 `wheelOverrides`／launchArgs 含 24G 两固定 flag；另核 lock 存在及 build record 里的 lock sha256。 |
| `verify_desktop_layout.ps1` | **组装目录的布局断言**：`StardustCanvas.exe` / `resources\app\main.js` / `resources\backend\canvas-gateway.exe` / `resources\web\index.html` 等逐项检查，缺一项 `exit 2`（含本地 TTS worker 的文件/依赖/导入烟测）。 |
| `probe_bare.py` | 裸包探针：把产物拷到**仓库外**的干净目录、清掉开发机 env 起一次，记录命令／输出／耗时／sha256。 |
| `model-packs/starter.json` | **随包模型清单**（schemaVersion 1；image/video 两包共 9 个文件）。只写「缺什么、去哪下」，**不带权重**。 |
| `probe-records/` | 每次探针的证据（`probe-record.md` ＋ `probe-record.json`），按时间戳分目录。 |

## 怎么跑（两步）

前置：仓库 venv 在（**发版 `.venv312`＝Python 3.12.9；日常 `.venv`＝Python 3.14**）、前端 dist 已构建
（`web\dist\index.html` 在；不在就先在 `web/` 跑 `npm run build`——本脚本**不代跑**前端构建，那是另一条链的活）。

```powershell
# ① 构建后端（约 10-20 分钟；产物与中间盘都落 %TEMP%\canvas-packaging，仓库零写入）
# ★ 发版构建（要出包/要交差的一律走这条）：必须带 -Release，用 .venv312（Python 3.12.9）。
#   -Release 硬闸（任一不满足即 exit 2，不许退回开发者环境）：
#   解释器不是 3.12 / 依赖锁（requirements-3.12.lock）对不上 / 已跟踪改动不为 0 / 缺 -SentinelString。
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_backend.ps1 -Release -SentinelString "<当前树独有的字面串>"

# 日常构建（只给开发自测；产物不可用于发版）：不带 -Release，用 .venv（Python 3.14）。
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_backend.ps1

# ② 裸包探针（约 1 分钟）
.venv\Scripts\python.exe packaging\probe_bare.py --dist-dir "$env:TEMP\canvas-packaging\out\launcher.dist"
```

两个脚本都从 `$PSScriptRoot` / `__file__` 反推路径，**不读 cwd**（站错目录静默答错的先例在仓里）。

## 产物在哪、长什么样

```
%TEMP%\canvas-packaging\
  out\launcher.dist\canvas-gateway.exe     ← 主产物（单 exe；旁边是依赖 DLL 与随包数据）
  out\launcher.dist\canvas\vault_store\migrations\*.sql     ← 随包数据（初始迁移；1 个 .sql）
  out\launcher.dist\canvas\asset_center\migrations\*.sql    ← 随包数据（1 个迁移）
  out\launcher.dist\web\dist\              ← 前端静态面（★ 只在显式 STARDUST_WEB_DIST_DIR 指向它时才被读，见限制 6）
  out\launcher.dist\vendor\ffmpeg\         ← 随包 ffmpeg.exe + ffprobe.exe（约 158 MiB，2026-10-17 起）
  nuitka-libs\                             ← 一次性的 Nuitka 安装（--target，**不进仓库 venv**）
  build-record.txt                         ← 命令 / 耗时 / exe sha256 / 自检结果
```

**跑法**（exe 直接吃工作站参，与 `启动工作台.bat` 同一口径——给目录就追加 `canvas.json`）：

```powershell
$env:STARDUST_WEB_DIST_DIR = "$env:TEMP\canvas-packaging\out\launcher.dist\web\dist"  # 界面那半
launcher.dist\canvas-gateway.exe D:\某个工作区目录 --port 8611

# 只查媒体依赖（不启动服务）：人工排障/裸包探针都走这条。
launcher.dist\canvas-gateway.exe --check-deps
# 输出一行 [canvas-gateway][deps] {JSON}；ffmpeg/ffprobe 都能跑 → 0，否则 2。
```

## 本次实测结果（2026-10-16 23:08–23:27，worktree `canvas-core`，本机 Windows 11 + Python 3.14 + MSVC 14.3）

一趟构建（14 分 01 秒，`exe` sha256 `b533cff0059a8da300d08885ac5146dab78e3a689e07bf4f18e6b4d656bbcf8f`，
**62.77 MiB**；dist 97 文件 / **126.98 MiB**）＋ 五次探针（记录在 `probe-records/`，逐条带命令与原始输出）：

| 探针 | 条件 | 结果 |
|---|---|---|
| 主探针（`232348`） | 干净目录＋清 env＋`STARDUST_WEB_DIST_DIR` 给定 | **全绿**：就绪 2.19 s；`health/live`、`health/ready`、`/api/canvas`、`/canvas-api/api/canvas`（前缀剥离）、`/api/asset-center/entities`、`/`（HTML）**全 200**；首启自建工作区（空目录进去：目录由 launcher 建、索引库 200 KiB 由应用建；★ `canvas.json` **本次未见应用自动生成**，原话记录见 `probe-records/`）；`CTRL_BREAK` 优雅退出 **rc=0** 且 `run-state.json` 落了 `endedAt`（"干净退出"标记） |
| 对照组A（`232629`） | 不给 `STARDUST_WEB_DIST_DIR` | API 全 200，**`/` 404**——静态面不自己找 `<dist>\web\dist` |
| 对照组B（`232633`） | 不给 env ＋ 把 `web/dist` 摆到 **dist 的上一级** | **全绿**（`/` 200 HTML）⇒ 布局规则见下 |
| 变异①（`232441`） | 删掉 dist 里的 `canvas/asset_center/migrations` | 全绿——**这条 200 不构成"数据文件随包"的判据**（那个路由是懒开库，没走到迁移；如实登记，别当已验） |
| 变异②（`232505`） | 删掉 dist 里的 `canvas/vault_store/migrations` | **起不来**（就绪 60 s 超时、连接被拒）。原话见下 |

**布局规则（对照组 B 实测；解释文字已按独立复核订正）**：编译产物里 `__file__` 是 **Nuitka runtime 模式记的
"虚拟路径"**——按**源码树层级拼出来的字符串**（变异②的 traceback 里逐字可见 `…\product\LAUNCH~1.DIS\server\entry.py`），
★ **dist 里并没有 `server\` 这个目录**（97 文件清单里没有任何 `server.*`；`canvas\` 是 `--include-data-dir`
塞的迁移 `.sql`），**编译码本体在 exe 里**。于是 `install_web_serving` 的兜底
`Path(__file__).resolve().parents[2] / "web" / "dist"` 按这个虚拟层级往上数两级 ⇒ 落在 **dist 的上一级**。
⇒ 要么给 `STARDUST_WEB_DIST_DIR`、要么按 `<产品目录>\launcher.dist\` ＋ `<产品目录>\web\dist\` 摆。
★ 独立复核用**同目录双诱饵**证明了"读的确实是上一级那一份"（dist 内那份在场也没人读，见限制 6）。

★ **2026-10-17 21:03 重编（随包 ffmpeg 定案）**：exe sha256 `6f4784e4510e243a835347affa29a5167ffc0e69429d6c7f97f69f95693a2a6f`，
dist **105 文件 / 288.03 MiB**（比旧包多 158 MiB＝两个 exe）；探针
`probe-records/20261017-210400/` 在**真空 env**（摘掉 `FFMPEG_PATH`/`FFPROBE_PATH`
与 PATH 上的 `D:\software\FFmpeg\...`）下读到 `ffmpeg_bundled`/`ffprobe_bundled`/
`ffmpeg_runs`/`ffprobe_runs` **全 true**，其余判据全绿、`CTRL_BREAK` 退出 rc=0。

**变异②的原话（"卡在哪一步"的证据）**：

```
FileNotFoundError: [WinError 3] 系统找不到指定的路径。: 'C:\\…\\product\\launcher.dist\\canvas\\vault_store\\migrations'
  …canvas\vault_store\store.py → canvas\asset_center\migrations.py:114 discover_migrations → pathlib iterdir
```

⇒ **vault 侧迁移是启动承重件**（删了就起不来、不是"少个功能"）；**这条探针的阴性面真的会响**（不是假绿）。
另：全 dist 扫 `Ai_video_workflow` / 项目目录名 **零命中**（无开发机绝对路径烘进产物）；
`python314.dll` / `_sqlite3.pyd` / `sqlite3.dll` 随包（standalone 运行时在包里）。

## 桌面安装包（R2 首包：未签名冒烟包）

前置：`desktop` 已 `npm install`（含 `velopack` 1.2.161）、`web` 已 `npm run build`、
后端 `launcher.dist` 已存在（没有就先跑 `build_backend.ps1`），并准备一份完整
CPython 3.12 目录（含 `Lib\venv`、`Lib\ensurepip`、`DLLs`、`include`、`libs`、`LICENSE.txt`）。
脚本会把它复制到 `resources\python312\python.exe`，供运行时管家在干净机上建 ComfyUI venv；
目录缺失/不是完整 CPython/venv 或 ensurepip 不可用都会**拒打**，不会静默回退。

★ **随包 Python 运行时从哪拿（2026-10-30 起）**：下一次构建用
`-PythonRuntimeDir "E:\R3.1-0.3.4-20261030\build-input\python312"`、
`-LocalWorkerDir "E:\R3.1-0.3.4-20261030\build-input\workers"`。
**`packaging\dist` 是构建输出**（`build_desktop.ps1` 每次先清空重建成 packDir），
其中的 `resources\python312` / `resources\workers` **不能当来源**——拿它当来源＝把上一次的产物再喂给下一次。
两个目录的实测口径（2026-10-30 工作区实读）：`python312` **2133 文件 / 57.42 MiB**，
`LICENSE.txt` sha256 `e502c6b880ff58d614901495a9009c136539cd0b1e2a2abb8fc00b934c203419`；
`workers` **494 文件 / 10.77 MiB**，`tts_local\server.py` sha256
`c16b48236b3e9d2ae199fc58744683ea0afc75284b147deff60d1ea7343571c0`、
`local_worker_paths.py` sha256 `691ee7b2aac1cea1af78863d40badd53cd3463e19ea06875c3fa226c5b63bb3f`。

★ **本地 TTS worker（P-240 A1）先 staging**：随包 worker 的依赖必须来自 **3.12 构建环境**
（不能从 `.venv` 3.14 复制；pydantic_core 是 cp312 ABI）。缺省落点
`packaging\local-worker-staging`，`build_desktop.ps1` 的步骤⑨原样复制到
`resources\workers\`：

```powershell
# 依赖源＝3.12 构建环境的 site-packages（不是仓库里 3.14 的 .venv）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_local_worker.ps1 `
  -PythonRuntimeDir "D:\path\to\python312" `
  -SitePackagesDir "<repo>\.venv312\Lib\site-packages"
# 产出：local-worker-staging\{local_worker_paths.py,NOTICE.txt,site-packages\,tts_local\server.py}
# 依赖版本按 requirements-3.12.lock 逐包断言；导入烟测失败 → exit 2。
```

```powershell
# ① 只组装 + 布局断言（不需要 vpk）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_desktop.ps1 -SkipVpk -PythonRuntimeDir "D:\path\to\python312" -RuntimeBundleDir "E:\H3云端卡备份\测试产物-20261022\653P-data-pack"

# ② 组装 + vpk pack（需要 .NET 8 SDK；vpk 版本必须与 velopack npm 同版）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_desktop.ps1 -PythonRuntimeDir "D:\path\to\python312" -RuntimeBundleDir "E:\H3云端卡备份\测试产物-20261022\653P-data-pack"

# 也可用环境变量（参数优先）：$env:STARDUST_PYTHON_RUNTIME_DIR = "D:\path\to\python312"
# 首包/复现同版时加 -CleanReleases；日常发版不要清（delta 要上一版做基线）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_desktop.ps1 -PythonRuntimeDir "D:\path\to\python312" -RuntimeBundleDir "E:\H3云端卡备份\测试产物-20261022\653P-data-pack" -CleanReleases
```

★ **`--runtime win-x64` 必须显式给**（脚本已内置）：vpk 1.2.161 不给时会警告
`defaulting to x86`，并把 nupkg 内 `lib/app/sq.version` 的 `<rid>` 落成 `win`
（不是 `win-x64`）——包能装但元数据错，脚本会在产物检查里断言 `<rid>win-x64</rid>`。
★ **vpk 没有 `--version` 子选项**（1.2.161 实测）：版本号读 `vpk --help` 首行
（`Velopack CLI 1.2.161, ...`）；脚本按这条回源结果做版本配对。

产物：

- `packaging\dist\StardustCanvas-win32-x64\` — vpk `--packDir`（安装后 `current\` 的内容）
- `packaging\dist\build-desktop-record.txt` — 大小 / sha256 / 版本读数（含 `resources\model-packs\starter.json` 与 `resources\runtime-bundle\backend-bundle.json` 的路径／字节／sha256）
- `packaging\releases\` — `Setup.exe`、`*.nupkg`、feed 清单（vpk 的产物），以及 `apply_delta_update.ps1`（delta 安全更新入口）

## delta 增量更新：禁止直接 `Update.exe apply`

**不要执行 `Update.exe apply -p <delta.nupkg>`。** delta 必须先和已安装版本的 full 基线
通过 `Update.exe patch` 合成为新的 full 包；直接 apply delta 会展开尚未打补丁的暂存内容，
可能删除主程序却打印成功（E96-Ⅰ-1，0.3.3→0.3.4 真机实测）。

`packaging\apply_delta_update.ps1` 把正确流程固定为：

1. 校验 full 基线与 delta 的 id、channel、版本和包结构；
2. `patch` 合成 full，并检查 full 的主程序与版本；
3. 应用前独立备份 `current`；
4. `apply` 合成后的 full；
5. 校验版本和关键文件，失败则用独立备份回滚并复核。

**先只合成与校验，不碰安装**（路径必须全部用绝对路径）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\apply_delta_update.ps1 `
  -UpdateExe "C:\path\to\Update.exe" `
  -BaseNupkg "C:\path\to\packages\com.stardust.desktop-0.3.3-full.nupkg" `
  -DeltaNupkg "D:\downloads\com.stardust.desktop-0.3.4-delta.nupkg" `
  -WorkDir "D:\delta-update" `
  -CheckOnly
```

确认后再真正应用（先关闭 StardustCanvas）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\apply_delta_update.ps1 `
  -UpdateExe "C:\path\to\Update.exe" `
  -BaseNupkg "C:\path\to\packages\com.stardust.desktop-0.3.3-full.nupkg" `
  -DeltaNupkg "D:\downloads\com.stardust.desktop-0.3.4-delta.nupkg" `
  -CurrentDir "C:\path\to\com.stardust.desktop\current" `
  -WorkDir "D:\delta-update"
```

工作目录会保存 `patch.log`、`apply.log` 和 `current-backup`；成功也保留备份，便于首启异常时恢复。
`current` 已经缺主程序时不要用 delta 抢救，直接走 full Setup。应用内自动更新由 Velopack 自己
完成同样的 `patch→full→apply`，不要与手动 apply delta 混为一谈。

布局契约（打包态；R1 `main.js` 已按这些路径读）：

```
StardustCanvas.exe
resources\app\{main.js,backend.js,preload.js,package.json,node_modules\velopack}
resources\backend\canvas-gateway.exe + migrations + vendor\ffmpeg
resources\python312\python.exe + Lib\venv + Lib\ensurepip + DLLs + include + libs + LICENSE.txt
resources\workers\{local_worker_paths.py,NOTICE.txt,tts_local\server.py,site-packages\}
resources\web\index.html
resources\model-packs\starter.json
resources\runtime-bundle\backend-bundle.json
resources\runtime-bundle\comfyui-workflows\{h3_lipsync,qwen_image_edit,qwen_image_outpaint}.json + .manifest.json
resources\runtime-bundle\<candidate>.tar.gz（可选；-RuntimeBundleArchive 内部候选，含 ComfyUI GPL 代码）
```

★ **模型清单随包、权重不随包**：`build_desktop.ps1` 把 `packaging\model-packs\starter.json`
复制到 `resources\model-packs\starter.json`（复制前断言源文件在、复制后断言字节数与 JSON 可解析），
`verify_desktop_layout.ps1` 再独立断言一次（存在、非空、JSON 可解析）。清单是后端
`src/comfyui_backend/model_pack.py` 的 `default_manifest_path` 在打包态的候选
（`<resources>\model-packs\starter.json`，由 `sys.executable` 向上两级推出）；
12 个权重合计约 **86.5 GB**，首启按清单下载到模型根，**绝不进安装包**。
清单缺失/坏 JSON 会让模型状态口直接报 `manifest-missing`/`invalid-manifest`——那是
「安装包坏了」，不是「权重还没下」。

★ **运行时清单与本地工作流随包、权重不随包**：`-RuntimeBundleDir <目录>`（缺省
`packaging\runtime-bundle`）只拷 `backend-bundle.json` ＋ `comfyui-workflows\` 到
`resources\runtime-bundle\`（不拷 README/SHA256SUMS/example_mask）。Gate A/内测构建显式传
`E:\H3云端卡备份\测试产物-20261022\653P-data-pack`；该 653P 清单指向公开 CDN、
**仅内测用，对外发布必须换自有 backend bundle**（build record 记源路径与这条声明）。
首启由 `desktop\main.js` 复制到 `<STARDUST_DATA_DIR>\comfyui\backend-bundle.json` 与
`<STARDUST_DATA_DIR>\comfyui-workflows\`（未设时回落 CWD 相对默认）：逐文件「存在即跳过」
（不覆盖用户文件）、每次启动补缺（幂等）、失败只记日志不阻断启动。网关读工作流的
优先级＝参数 root → env `COMFYUI_WORKFLOW_DIR` → env `STARDUST_DATA_DIR`
（派生 `<STARDUST_DATA_DIR>\comfyui-workflows`）→ 默认 `comfyui-workflows`（相对当前
工作目录）。653P 验收项＝`h3_lipsync`/`qwen_image_edit`；`qwen_image_outpaint`
随包但非验收项。

★ **运行时环境定死一套（B1，2026-11-14 会签 A）**：所有 NVIDIA 统一单 target
`win32-x64-nvidia-cuda13`（驱动 >= 580.0；低于门槛由 `select_target` 人话拒绝，不再有
cuda12 退路）；随包 wheels 的 `torch`/`torchvision`/`torchaudio` 全部 `+cu130`，
ComfyUI 0.42.1 ＋ comfy_kitchen 0.2.39；清单**不再带 `wheelOverrides`**
（P-439「随包旧 wheel ＋ 现下新 wheel」双份的源头）。
`packaging\build_vendor_bundle.py` 在 tar 根写 `comfyui-backend\environment.lock.json`
（schemaVersion/generator/comfyuiVersion/comfyKitchenVersion/torchVersion ＋ **全部** wheels 的
file/package/version/variant/sizeBytes/sha256，按文件名稳定排序），build record 记该文件 sha256；
生成的 manifest 每个 target 的 `launchArgs` 固定含 `--disable-pinned-memory` 与
`--fp16-intermediates`（0.3.8 两 target 为空、24G 卡没吃到开关的问题由闸 ⑦ 堵住；
`--extra-launch-arg` 只能追加）。
出包前用 `python packaging\verify_runtime_bundle.py --archive <tar> --manifest <backend-bundle.json> --build-record <记录>`
过七闸（失败非零退出并逐条点名）。
`build_desktop.ps1` 在 vpk 前（步骤 **⑦c**）对此**随包副本**显式调用该脚本：有
`-RuntimeBundleArchive` 时带 `--archive/--manifest` 跑七闸；无 tar（CDN 清单）时只跑
manifest 闸 ④⑥⑦ 并打印 SKIP 行（**不静默跳过**）；非零即中止。构建记录同时写 tar 内
`environment.lock.json` 的 sha256。

★ **示例骨架不进入构建路径**：`packaging\comfyui-backend\backend-bundle.json` 是未回填的
示例（`launchArgs` 为空、sha/URL 是 FILL），**不要拿它当随包清单**；0.3.9 只认
`build_vendor_bundle.py` 的产物。若误用骨架，build 期 verifier 闸 ⑦ 会因
`launchArgs=[]` 直接红（不是靠人记得）。

★ **内部候选运行时（P-217b，默认关闭）**：`-RuntimeBundleArchive <tar 绝对路径>` 时，
`build_desktop.ps1` 把该 tar 连同清单复制到 `resources\runtime-bundle\`；清单必须有一条
`bundle.file` 等于 tar 文件名且 `sizeBytes` 匹配，否则拒打。布局断言再核一次
`resources\runtime-bundle\<tar>` 的存在、字节数与 sha256（与清单一致）。首启
`desktop\main.js` 检测到随包 tar 后，把清单的 `urls.domestic/overseas` 改写成
**目标机** `pathToFileURL(<resourcesPath>\runtime-bundle\<tar>)` 再写
`<STARDUST_DATA_DIR>\comfyui\backend-bundle.json`（不残留构建机 `E:\...` 路径；路径含空格/中文
同样成立）；没有 tar 时清单原样复制、CDN URL 不变（公开 0.4.0 走 CDN，代码开关保留）。
**升级路径**：目标 dataDir 已有旧清单时，有随包 tar 则比较对应 target 的
`bundle.version/buildId/sha256`——不一致就替换为本地 `file://` 清单（0.3.0→0.3.1
不会继续跑旧 0.34.1），全同才 skip；无 tar 时维持原「存在即跳过」。
★ **许可边界**：随包 tar 含 **ComfyUI GPL 代码**，只作**内部候选**；公开售卖必须换自有
CDN/自有 backend bundle，或先经法务放行——不要把这条当公开方案。

```powershell
# P-217b 内部候选（-SkipVpk；不生成 Setup/nupkg）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_desktop.ps1 -SkipVpk `
  -PythonRuntimeDir "E:\R3.1-0.3.4-20261030\build-input\python312" `
  -BackendDistDir "$env:TEMP\canvas-packaging\out\launcher.dist" `
  -LocalWorkerDir "<local-worker-staging>" `
  -RuntimeBundleDir "<含 backend-bundle.json + comfyui-workflows 的目录>" `
  -RuntimeBundleArchive "<0.3.9 构建输入根>\vendor-bundle-cu130\comfyui-backend-0.3.9-win32-x64-nvidia-cuda13.tar.gz"
```

★ **本地 TTS worker 随包（P-240 A1）**：`resources\workers\` 的源是仓库根
`workers\tts_local\server.py` ＋ `workers\local_worker_paths.py`（git 跟踪，**不改源码**），
依赖是从 3.12 构建环境白名单复制的 13 个包 ＋ `typing_extensions.py`
（`fastapi`/`starlette`/`pydantic`/`pydantic_core`/`anyio`/`h11`/`click`/`uvicorn`/
`idna`/`annotated_doc`/`annotated_types`/`typing_inspection`/`opentelemetry`），
落点 `resources\workers\site-packages` 由 Electron 以 `PYTHONPATH` 注入。
**为什么不用包内 python312 自带的 site-packages**：那会污染 ComfyUI venv 的基座解释器；
独立目录可整体替换/删除。**为什么只复制 base uvicorn**：`server.py` 用
`uvicorn.run(app, ...)`，不需要 `[standard]` 的 httptools/watchfiles/websockets。
**运行时**：`desktop/main.js` 在 backend spawn 前并行拉起
`<resources>\python312\python.exe <resources>\workers\tts_local\server.py`（固定
`127.0.0.1:7862`），`LOCAL_WORKER_ALLOWED_ROOT=%TEMP%`；worker 失败只让
`GET /api/speech/voices` 降级为 503 JSON，**不阻断界面、不弹后端失败页**。
退出顺序＝opencode → TTS worker → backend（`taskkill /PID /T /F`，无孤儿）。
**许可**：`resources\workers\NOTICE.txt` 列依赖包名/版本/许可（MIT/BSD/Apache-2.0/PSF-2.0），
各 `*.dist-info` 保留上游许可证全文；Windows SAPI/`System.Speech` 是 OS 组件，
**不随包**，生成音频的商用条款按 Windows 许可另行确认。
**验收**：`verify_desktop_layout.ps1` 断言 worker 源/依赖/NOTICE、无 `__pycache__`，
并用随包 `python312` 做一次 `import server` 烟测（输出 `tts-local`）。
★ **计数漂移（P-244 实测）**：运行时 TTS worker 当前未设 `PYTHONDONTWRITEBYTECODE=1`，
启动后会在 `resources\workers` 生成 `__pycache__/*.pyc`（本机一次启动 +252 文件），
所以「构建记录文件数」与「运行后 packDir 文件数」会差一截；布局断言只在构建期拒绝
pyc。计数/交付前先清理；根因属 P-240，是否加该 env 待 P-240 拍板。

★ **未签名**：首包只做冒烟。对外发布前必须签（证书/HSM 路线待拍）。
★ **本机不装 Setup.exe**：安装/卸载会改系统；干净机验收见 R2 准备记录（2026-10-19，不入本仓）§5。

### 接线现状（R2 首包）

- **`VelopackApp.build().run()` 是主进程第一件跑的事**（`main.js` 顶部，`requestSingleInstanceLock`
  与 `whenReady` 之前）。用 `process.versions.electron` 守门——`node --test` 也加载 `main.js`，
  测试进程不许把启动钩子带进来。依据：Velopack 官方 getting-started-javascript 文档（官方文档本地副本）
  （VelopackApp 必须最先前运行）。
- **`velopack` npm 包锁定 `1.2.161`**（精确版本，进 `dependencies`）：与 `vpk` CLI 同版
  （标准建议同版配对）；1.2.x 与安装现场已装的 1.2.0 同族，避开 npm `latest` 上的
  `1.3.39-g*` 预构建标签。原生模块 `lib/native/velopack_nodeffi_win_x64_msvc.node`
  （N-API）在系统 Node 24 下可 `require`；Electron 44（Node 24.22）真机加载待干净机验收。
- **`resources\app\` 是目录形态、不用压缩归档**：避免原生 `.node` 的 unpack 规则静默失败；
  目录里放 main/backend/preload/package.json ＋ `node_modules\velopack` ＋ `@neon-rs\load`。
- **版本单一源头**：`desktop/package.json` 的 `version`；打包脚本断言
  `web/package.json` 与 `pyproject.toml` 同值，否则拒打。

### 未接线（下一笔，必须照这个顺序）

本笔**没有**更新按钮 / preload 更新 IPC——`preload.js` 仍只暴露 `versions`。接线时：

1. 主进程保存「待安装更新」，渲染层只传「开始下载 / 开始安装」两个动作
   （不信任渲染进程回传的 `updateInfo`；官方示例透传的写法在我们这里收紧）。
2. apply 顺序：`checkForUpdatesAsync → downloadUpdateAsync → await backend.stop()
   → waitExitThenApplyUpdate(updateInfo) → app.quit()`。
   **Why 必须先停后端**：更新会整目录替换 `current\`；运行中的
   `current\resources\backend\canvas-gateway.exe` 被 Windows 文件锁占住。
3. 开发构建（`npm start`）点更新会抛 `NotInstalledException`（标准：troubleshooting-faq）；
   入口要显示「开发构建不支持检查更新」，不许反复弹异常。
4. 更新 feed 仍是 HTTPS 外部阻塞（服务器未定，见发布前检查清单）。

### 首包边界

- **未签名**：证书/HSM 路线未拍；SmartScreen/Defender 会拦。对外发布前必须签。
- **没做干净机安装验收**：按任务口径，本机只做组装 + `vpk pack` + 产物静态检查，
  **不安装 Setup.exe**（安装/卸载会改系统）。A/B/C/D/E/F 验收清单见
  R2 准备记录（2026-10-19，不入本仓）§5。
- **没做压缩归档 / fuses**：首包为目录形态；fuses 是打包期翻转、必须在签名前做。

## 已知限制（每条都带"为什么今天长这样"；★ 都还没到"发布件"那一步）

1. **本文档产出的安装包是未签名冒烟包**（`build_desktop.ps1` → `releases\`）：它证明「装得上」这条链路，
   **不证明「能卖」**——签名、SmartScreen、干净机验收仍未过（发布前检查清单第 4／5／6 行）。
2. **探针≠干净机**：`probe_bare.py` 只能清 env 与 PATH 里的 Python/ffmpeg 项；
   **本机装着 Python 3.14**，"没有 Python 的机器能不能跑"这一格仍是**批注**
   （账 119 已登记同一局限）。
3. **FFMPEG 已随包（2026-10-17 用户定案）**：`vendor/ffmpeg`（ffmpeg.exe 82.8 MB ＋
   ffprobe.exe 82.7 MB，合计约 158 MiB，体积用户已拍板）经 `--include-raw-dir` 落到
   `<dist>\vendor\ffmpeg\`。★ 必须 raw-dir：`--include-data-dir` 在 Nuitka 4.2.2 里
   默认跳过 `.exe`（实测只打 `No data files in directory` 警告，构建照样"成功"）。
   程序侧解析顺序＝**用户显式 env（`FFMPEG_PATH`/`FFPROBE_PATH`）> 包内（exe 旁的
   `vendor/ffmpeg`）> 系统 PATH > 人话报错**；`启动工作台.bat` 里写死固定安装目录的那两条已删。裸包探针新增 `--check-deps` 一跳：在摘掉
   `FFMPEG_PATH`/`FFPROBE_PATH` 与 PATH 上 ffmpeg 项的真空 env 里，记录**程序自己**
   解析到的路径，并判 `ffmpeg_bundled`/`ffprobe_bundled`/`*_runs`。
   ★ 2026-10-17 之前的探针记录没有这一跳，不能拿来证明随包生效。
4. **`STARDUST_WEB_DIST_DIR` 要显式给**，或者按上一节「布局规则」摆 —— 两条路都有实测记录
   （`probe-records/` 的对照组 A/B）。不给 env 又摆错位置时：API 全通、**界面 404**，
   不报错、不提示（这一类"半起"最容易被当成"起得来"）。
5. ★ **删东西是"永久删除"（不进回收站），且每次启动固定一行告警**：裸包每次启动 stderr 首行逐字是
   `STARDUST_MAIN_BRIDGE_URL not set -- delete uses fs.rm (permanent). Expected only in dev mode or unit tests.`
   ——`src/canvas/undo.py` 的 `Trash` 在"没配 main bridge"且 `NODE_ENV` 不是 `production` 时，
   **降级成 `fs.rm(recursive, force)` 永久删**（那两个 env 由 Electron 主进程给；**打包形态下永远没有宿主进程**，
   所以这才是**正常路径**、不是异常）。★ 另一支要一并知道：`NODE_ENV=production` 却没配桥 ⇒ 那一支是
   **拒绝删除**（响亮报错，不是静默）。⇒ **发布形态要不要设这个 env（＝要不要有回收站）＝产品决策，本包只登记**。
6. **随包 `web/dist`（dist 内那份）只在"给了 env"或"按布局摆到上一级"时才被读**：它 **33 文件 / 2.10 MiB**，
   不给 `STARDUST_WEB_DIST_DIR` 时**一次都没人读**（独立复核用同目录双诱饵证明：读的是上一级那份）——
   ★ 它躺在 dist 里只是**随包件**，不是**生效件**；别照目录树推"摆着就自动生效"。
7. **随包界面可能不是最新**（判据已补进构建脚本）：`web/dist` 是 vite 构建残件、被 `web/.gitignore` 忽略、
   版本控制看不见 ⇒ 只查"index.html 存在"会把几小时前的旧界面打进包（实测：随包那份是 **14:16:44** 构建，
   而 `web/src/canvas/*` 在那之后仍被改）。★ 现加**新鲜度判据**：dist 早于"最新非测试前端源"即**拒绝编**
   （`-AllowStaleWebDist` 才放行），两个时刻与判定写进 `build-record.txt`。**本次已交付的那个产物
   （sha `b533cff0…`）早于这条判据**——它随包的界面就是 14:16:44 那一版（探针证明的是"静态面管线通"，
   **不是**"当前界面在包里"）。
8. **杀软误报 / 代码签名 / 杀进程都未验**：那是发布前检查清单第 5／6 行的事，本包不碰。
9. **商业授权面不在本包**：授权服务是独立组件、**不在 `src/` 下**（`pyproject.toml` 的包发现
   只收 `src/`），而 Nuitka 只跟随 launcher 那一条 import 链——本包实测的是**无授权面**的默认路径。
10. **构建期间源码树被别的链改过**：本次 exe 编于 2026-10-16 23:08–23:22，而 `src/server/app.py`
   在 23:20:41 被"链3·授权接线"改过——**探针证据只对记录里那个 sha256 的产物成立**；
   要复核请在干净树上重编、对 sha256。（★ 独立复核把这条钉得更细：`module.server.app.c` 生成于 23:10:02，
   且 exe 里扫不到 `STARDUST_LICENSE_MOUNT`／`install_license_surface` 任何一处 ⇒ **包里是"授权接线之前"的源码快照**，
   五条记录站在同一个自洽的源码态上。）
11. **源码迁移痕迹未剥离**：本包是开发树直编，产物里带什么字符串**尚未扫**——那是检查清单
   「交付物剥离」追加行的事（docstring 已按用户令④清零，但**字符串常量与事件名不受
   `no_docstrings` 影响**）。
12. **另两条实物事实**（独立复核挖到、本链登记）：⒜ 每次开机的 `run-state.json` 里 `appVersion: null`
   ⇒ **包里没有版本号落点**（"多版本共存／升级"那一格是空的）；⒝ 体积裁剪的头两刀不是 "小件"——
   `libx265-217-*.dll` **21.62 MiB**、`PIL/_avif.pyd` **7.52 MiB**（Pillow 的 HEIF/HEVC 链拉进来的）
   ⇒ "FFMPEG 不带"≠"包内没有媒体库"。

## 与账 119 试验的关系（先读它，再看这里）

2026-09-25 那次试验（《未闭合清单》（内部文档，2026-09-23）账 119 条目）已实测：能编能跑、
真 standalone 搬到别处仍 200、`no_docstrings` 后 docstring 泄漏 0.0%。**本目录是把它落成
可复跑脚本**（试验当时三条提议第①条："把命令固化成脚本"），并补两件事：**两条迁移目录**
（试验当时只有一处 .sql；现在 `vault_store` 与 `asset_center` 各随包 1 个初始迁移）与**探针记录**。

> 改这里的脚本前先读账 119 那条：坑清单三条（launcher／数据文件／动态导入）与参数原句都在那。

## 撤法（回零；两半分开算）

- **仓库侧**：删本目录 `packaging/` 即回到零——仓库里没有别处依赖它。
- **`%TEMP%` 侧**（不在仓库里，删不删都不影响仓库；按实物体量列全）：
  `canvas-packaging\`（**816 MiB**：`nuitka-libs\` ＋ `out\` ＋ Nuitka 中间盘）、
  `bare-probe-20261016-*\`（**8 份**，各 128–130 MiB ≈ **1.0 GiB**；其中三份见 `probe-records/README.md` 的"未入册"一节）、
  `mutation-no-{asset,vault}-sql\`（2 份，各 ~128 MiB）。

## B3：H3 24G 命门（随包 ComfyUI 的 `memory_usage_factor`；0.3.9 构建前必过）

ComfyUI 0.42.1 的 `comfy/supported_models.py` 里 `class MiniMaxH3` 官方给
`memory_usage_factor = 0.114`；24G 卡跑 H3 时这个低估的显存系数会把任务带进
进程级崩溃（P-499／E100 知识单 §五），真机命门是 **1.0**。它是发行版自带的源文件、
不在依赖清单里，**重装/升级 ComfyUI 会丢**——所以只能打在构建输入源上，出包后手改
既不可复现，也会在下次重打时丢失（B3 方案预锁见开发班表 2026-11-15，不入本仓）。

### 构建顺序（0.3.9）

1. `python packaging\patch_comfyui_h3_memory.py --comfyui-dir "<R3.1-0.3.9-*>\build-input\ComfyUI"`
   —— 按 `class MiniMaxH3` 类段定位，只把段内 `memory_usage_factor` 改成 `1.0`；
   已是 `1.0` 则幂等（不写文件，字节与 mtime 不变）。
2. `python packaging\build_vendor_bundle.py ... --acceleration-requirements "<build-input>/acceleration-requirements.txt"` —— B1 参数不变（target/版本/buildId/
   torch/kitchen/文件名全必填，无旧 cu 默认值），源树就是上一步补过的那棵；加速件清单只注入 tar 的 `wheels/`，不进 lock/wheel 集合。
3. `python packaging\verify_runtime_bundle.py --archive <tar> --manifest <backend-bundle.json> --build-record <记录>`
   —— 八闸（B1 的七条＋B2 闸⑧：加速件 win_amd64/cp312 tag＋tar 无 ELF；有 `acceleration-requirements.txt` 但无加速 wheel 也红）。
4. `build_desktop.ps1 -AccelerationRequirements "<build-input>/acceleration-requirements.txt"`：**⑦e** 断言随包 tar 内有 `comfyui-backend/wheels/acceleration-requirements.txt` 且 sha256 与传入文件一致（无 tar 时显式 SKIP）；漏传按未就位。**⑦d** 在 vpk 前自动对**随包 tar** 跑
   `patch_comfyui_h3_memory.py --archive <packDir tar>`：非零直接中止并把原句
   （0.114／缺 member 等）带进错误；无随包 tar（CDN 清单）时打印 `SKIP ⑦d`（不静默）。
   这样「忘跑 patch」在出包线上是硬的，不靠人记。

★ **24G 配套还含一个环境变量（0.3.9 验收项）**：`src\comfyui_backend\launcher.py` 的
`build_launch_plan` 在 `PYTHONIOENCODING` 之后强制写
`PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`——覆盖 `base_env` 里的旧值
（如 `expandable_segments:False`）、只落在返回的 env 副本上（不污染调用方字典）；
它与 manifest 的 `--disable-pinned-memory`／`--fp16-intermediates` 同属 24G 配套。

### 0.3.9 验收（两条都必须过）

- **打包前**：`patch_comfyui_h3_memory.py --check --comfyui-dir <上面那棵树>` 必须
  `exit 0`；非 `1.0`／缺类／缺字段／类段内多处／多处同名类一律 `exit 2` 并点名。
- **出包后**：自动门＝`build_desktop.ps1` 的 **⑦d**（随包 tar 非 1.0／缺 member 即拒出包）；
  手工 `patch_comfyui_h3_memory.py --archive <tar>` 复核是双保险。该命令必须 `exit 0`——用
  `tarfile.open(..., "r|gz")` 流式按 member 读
  `comfyui-backend/ComfyUI/comfy/supported_models.py`（不解整包、不落盘），
  `class MiniMaxH3` 的因子必须是 `1.0`；member 缺失或非 1.0 → `exit 2`。
  可与 `--check` 组合。人工复核口径同一条：包内该文件 `grep` 到的字面量是
  `memory_usage_factor = 1.0`（`1`／`1.00` 不算）。

### 输入边界与保留项

- **路径守卫**：只允许 `R3.1-0.3.9-*\build-input`（路径须同时含 `R3.1-0.3.9-` 与
  `build-input`）；旧 0.3.8 等 `R3.1-0.x.y-*` 输入、`packaging/dist` 一律拒绝，
  且拒绝发生在读文件之前（零写入）——不回头改已验收的旧构建输入。
- **换行与注释**：只替换数值 token，缩进、`=` 两侧空白、行尾注释、CRLF/LF 与 BOM
  原样保留；失败统一 `exit 2`，错误体带「文件／类／字段／实际值／原因」，
  **禁止部分修改**。


### B2 加速件（0.3.9 Gate A／Gate B）

- **来源**：随包 FlashVSR 节点源在 `-RuntimeBundleDir\custom_nodes\ComfyUI_FlashVSR`（0.3.9 独立 build-input）；`packaging/dist` 只是每次重建清空的产物，不作来源。
- **闭包**：`wheels/acceleration-requirements.txt` 由构建期 `pip download` 解析完整传递闭包（排除 torch 家族、禁 cu126），逐件进 `environment.lock.json`；installer 用 `--no-index --find-links wheels/ -r` 同一次离线安装。
- **安装后自检**：`src/comfyui_backend/acceleration_check.py` 的 `run_self_check` 在目标 venv 真 import／小探针；**能力布尔 false 不算安装失败**（Sage 是 opt-in、Triton 默认关），安装继续并把 false 也写进 `<STARDUST_DATA_DIR>/comfyui/backend/acceleration-status.json`；只有自检进程超时/非零/输出坏形状才 `acceleration-selfcheck-failed`、回滚 venv、不写 `.ready`。状态文件在 `commit_install`→指针→`.ready` 全成功后落盘，失败安装不覆盖旧状态。
- **超分前置**：`media_editor.py` 的 `acceleration-missing` 在 `LocalMediaEditor.run` 超分提交前抛 503；不是启动期全局拦截。
- **Gate B（出包）**：C5 回填 Triton Windows fork 的 URL/sha/license＋BSA/Sage/Triton 三件验收或用户书面豁免，否则 0.3.9 不出包；SDPA 兜底只是运行期回退，不改变 B2 完成判定。
