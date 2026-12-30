# 真机 e2e 跑法（P-426 收口）

> 缺 env 的 spec **整文件跳过**，不再让模块顶层 `throw` 拖垮收集。
> 无 env 时 `npx playwright test --list` 应列出全套用例（P-426 后实测 **585 tests / 89 files**）；
> 每个被跳过的文件带 `skip` annotation，原因写明缺哪枚 env（JSON reporter 的
> `tests[].annotations[]` 可读）。
>
> **提交前哨兵**：`node e2e/helpers/check-toplevel-throws.mjs`（模块顶层 `throw` ⇒
> 非零退出并点名 `文件:行`；缺 env 请改用 `test.skip(true, "缺 <NAME>：…")`）。

---

## 1. 两套栈（A / B）

spec 里**不写死端口**——端口由起栈的人定，跑测时用 env 指过去。下面是本仓当前在用的两套参考配方：

| 栈 | 组成 | 参考端口 | 用途 |
|---|---|---|---|
| **A · 常规真栈** | Vite dev ＋ `server.entry.main`（真网关） | 网关 `9142`／vite `5642` | 绝大多数页面/控件/接缝 spec |
| **B · 假 Comfy 栈** | A ＋ 仓内假 ComfyUI（`e2e/support/fake-comfy/`） | 网关 `9152`／vite `5652`／假 Comfy `8870` | 画布生成链、组跑、P-284 等需要“云端”回话的 spec |

起 B 栈时，网关进程的 `COMFYUI_BASE_URL` 指向假服务（`http://127.0.0.1:<FAKE_PORT>`），
spec 侧的 `E2E_COMFY_URL` 指同一处。假服务启动与失败触发见
[`support/fake-comfy/README.md`](support/fake-comfy/README.md)。

示例（A 栈；隔离根按自己的临时目录改）：

```bash
# 终端 1：网关
STARDUST_DATA_DIR=<root>/data COMFYUI_WORKSPACE_DIR=<root>/ws \
  python -m server.entry.main <root>/ws/canvas.json --port 9142
# 终端 2：vite（项目自己的 serve 脚本或 vite dev，/canvas-api 代理到网关）

# 终端 3：跑单个 spec
E2E_BASE_URL=http://localhost:5642 \
E2E_GATEWAY_URL=http://127.0.0.1:9142 \
E2E_CANVAS_JSON=<root>/ws/canvas.json \
E2E_ISOLATION_ROOT=<root> \
  npx playwright test e2e/controls/tag-paste-probe.spec.ts
```

---

## 2. env 清单

### 2.1 基础三件（大多数 spec）

| 变量 | 含义 | 缺省/备注 |
|---|---|---|
| `E2E_BASE_URL` | 浏览器侧入口（vite） | Playwright 配置缺省 `http://localhost:5173`；spec 自己的闸要求显式给 |
| `E2E_GATEWAY_URL` | 网关 HTTP 基址 | `helpers/realKit.ts` 缺省 `http://127.0.0.1:8821` |
| `E2E_CANVAS_JSON` | 测试读的 `canvas.json`（**必须与网关实际写的那份同一处**） | `%TEMP%/2c-e2e/ws-a11y/canvas.json` |

### 2.2 隔离与数据根

| 变量 | 谁要 | 含义 |
|---|---|---|
| `E2E_ISOLATION_ROOT` | 资产/画布/组跑/seam 等 | 写路径硬判根；越界即红 |
| `E2E_ISOLATE_ROOT` | `projects-*`、`topbar-menus-gap` | **同义但拼写不同**（历史命名，两枚都认；按 spec 读的那枚给） |
| `E2E_DATA_DIR` | 资产中心、记忆、画布参数 | 网关的 `STARDUST_DATA_DIR`（资产中心 SQLite 在其下） |
| `E2E_WORKFLOW_LIBRARY_DIR` | 工作流库/文件面板/组跑 | 网关实际读的工作流库目录（不是包内缺省库） |
| `E2E_WORKFLOW_DIR` | `gap-tail` | 同上，另一枚历史命名 |
| `E2E_COMFY_WORKSPACE_DIR` | `files-comfyui-*` | 网关的 ComfyUI 工作区（`.stardust/object_info.json` 所在） |
| `E2E_PLUGIN_DATA_DIR` | `files-comfyui-a` | 插件数据根（`comfyui/agent-workflow-access.json` 等） |
| `E2E_PROJECTS_ROOT` | `gap-voice-project-assets` | 项目根 |
| `E2E_QUEUE_ROOT` | 生成队列/LUT/归档 | 队列表根（`STARDUST_DATA_DIR`） |
| `E2E_LOG_FILE` / `E2E_LOG_PATH` / `E2E_GATEWAY_LOG` | 日志断言类 | 网关日志文件路径 |
| `E2E_SKILLS_DIR` | `library-skills-data-states`、`ops-skills` | 技能库目录 |
| `E2E_PERMISSIONS_FILE` | `ops-skills` | 权限文件（只读） |

### 2.3 生成 / 外部服务

| 变量 | 谁要 | 含义 |
|---|---|---|
| `E2E_COMFY_URL` | 组跑/B1/ComfyUI 运行台 | 外部 ComfyUI（真卡 `6006` 或 B 栈假服务 `8870`） |
| `E2E_FAKE_COMFY_PORT` | `canvas-group-run` | 假 ComfyUI 端口（spec 自己起/校验） |
| `E2E_TTS_WORKER_URL` | `voice-panel`、`gap-voice-project-assets` | 本地 TTS worker（如 `7864`） |
| `E2E_ASR_WORKER_URL` | `media-edit` | 本地 ASR worker |
| `E2E_OPENCODE_STUB_URL` | `chat-stop` | OpenCode 打桩服务 |
| `E2E_SUPPORT_CONTACT_MODE` | `references-help-archive-lut-media` | `configured` / `unconfigured`（两态构建） |
| `E2E_SUPPORT_CONTACT_VALUE` | 同上（可选） | configured 模式下要逐字断言的联系方式 |
| `E2E_WORKSPACE_INSTANCE` / `E2E_WORKSPACE_GENERATION` | seam-x-stardust-headers、writer-fence | 写者栅栏身份/代号 |

### 2.4 测试私有开关（可选）

`E2E_EVIDENCE_PATH`（截图落点）、`E2E_GATEWAY_PID`（断连枪杀网关）、
`E2E_GATEWAY_PYTHON`／`E2E_PYTHON`／`E2E_LICENSE_PYTHON`（指定解释器）、
`E2E_MOVE_OBJECT_READY`／`E2E_MOVE_OBJECT_FIXTURE`、`E2E_W087_VIDEO`（真片源）、
`E2E_EXPECT_FENCE`、`E2E_GENERATION_QUEUE_JSON`（P0 种子队列文件，缺省按隔离栈推导）。

---

## 3. 每 spec → 所需栈/env 矩阵（目录级 ＋ 特例）

基础三件（`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`）对绝大多数文件都算必需，下表只列**额外**项。

### 3.1 目录级

| 目录 | 栈 | 额外 env（按目录并集） | 说明 |
|---|---|---|---|
| `e2e/*.spec.ts`（根，canvas/seam/workflows/视觉/a11y） | A | `E2E_ISOLATION_ROOT`（seam/写路径类）、`E2E_LOG_PATH`、`E2E_COMFY_URL`、`E2E_PYTHON`、`E2E_QUEUE_ROOT`、`E2E_EVIDENCE_PATH`、`E2E_WORKSPACE_INSTANCE`／`E2E_WORKSPACE_GENERATION` | 画布/接缝/工作流整页 |
| `e2e/controls/*.spec.ts`（主控件面） | A（少数要 B） | `E2E_ISOLATION_ROOT`、`E2E_DATA_DIR`、`E2E_WORKFLOW_LIBRARY_DIR`、`E2E_LOG_FILE`、`E2E_TTS_WORKER_URL`、`E2E_*_PORT`、`E2E_ISOLATE_ROOT`（projects-*/topbar） | 见下方特例 |

### 3.2 特例（与目录默认不同，逐件点名）

| spec | 额外/特别要求 |
|---|---|
| `canvas-group-run.spec.ts` | **B 栈**；`E2E_FAKE_COMFY_PORT`、`E2E_ISOLATION_ROOT` |
| `canvas-generation-chain.spec.ts` | `E2E_COMFY_URL`、`E2E_QUEUE_ROOT`、`E2E_PYTHON` |
| `canvas-writer-fence-env.spec.ts` | `E2E_WORKSPACE_INSTANCE`、`E2E_WORKSPACE_GENERATION`、`E2E_EXPECT_FENCE` |
| `seam-x-stardust-headers.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_WORKSPACE_INSTANCE`、`E2E_WORKSPACE_GENERATION` |
| `seam-409-structured-fields.spec.ts`／`seam-canvas-updated-preempts-commit.spec.ts`／`seam-ws-order-idempotency.spec.ts` | `E2E_ISOLATION_ROOT` |
| `controls/canvas-gaps-1027.spec.ts` | `E2E_WORKFLOW_LIBRARY_DIR`；断连枪另要 `E2E_GATEWAY_PID`（会杀网关，必须放最后） |
| `controls/canvas-p0-placeholder-actions.spec.ts` | 可选 `E2E_GENERATION_QUEUE_JSON`（缺省按 `<ws>/../data` 推导；必须显式给 `E2E_CANVAS_JSON`） |
| `controls/canvas-p284-p277-p283.spec.ts` | **B 栈**；`E2E_COMFY_URL` 指假服务 |
| `controls/canvas-p318-edit-prompts.spec.ts` | 可选 `E2E_EVIDENCE_PATH`（截图） |
| `controls/canvas-params-versions.spec.ts` | `E2E_DATA_DIR`、`E2E_ISOLATION_ROOT`、`E2E_LOG_FILE` |
| `controls/canvas-toolbar.spec.ts` | `E2E_LOG_FILE`、`E2E_QUEUE_ROOT` |
| `controls/chat-stop.spec.ts` | `E2E_OPENCODE_STUB_URL` |
| `controls/comfyui-run-console.spec.ts`／`controls/comfyui-run-save-submit.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_CANVAS_JSON`、`E2E_WORKFLOW_LIBRARY_DIR`、`E2E_DATA_DIR`、`E2E_COMFY_URL` |
| `controls/files-comfyui-a.spec.ts` | 另加 `E2E_PLUGIN_DATA_DIR`、`E2E_COMFY_WORKSPACE_DIR` |
| `controls/files-comfyui-rest.spec.ts` | 另加 `E2E_COMFY_WORKSPACE_DIR` |
| `controls/files-panel.spec.ts` | `E2E_ISOLATION_ROOT` |
| `controls/gap-b1-success.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_COMFY_URL`、`E2E_DATA_DIR`；可选 `E2E_W087_VIDEO` |
| `controls/gap-canvas-small.spec.ts` | `E2E_ISOLATION_ROOT` |
| `controls/gap-regressions-p37-p40.spec.ts`／`gap-tags-files.spec.ts`／`global-search.spec.ts`／`tags-search.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_GATEWAY_PORT`、`E2E_VITE_PORT` |
| `controls/gap-tail.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_LOG_FILE`、`E2E_WORKFLOW_DIR`、`E2E_GATEWAY_PYTHON` |
| `controls/gap-voice-project-assets.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_LOG_FILE`、`E2E_PROJECTS_ROOT`、`E2E_TTS_WORKER_URL`、`E2E_WORKFLOW_LIBRARY_DIR` |
| `controls/license-pages.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_LICENSE_DB`、`E2E_LICENSE_PYTHON`、`E2E_GATEWAY_LOG` |
| `controls/media-edit.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_ASR_WORKER_URL` |
| `controls/memory-canvas-assets-rest.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_DATA_DIR`、`E2E_WORKFLOW_LIBRARY_DIR` |
| `controls/models-preferences-misc.spec.ts`／`p15-confirm-dialogs.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_DATA_DIR` |
| `controls/move-object.spec.ts` | `E2E_ISOLATION_ROOT`；`E2E_MOVE_OBJECT_READY` **仅在开回全链时设置**（默认路径跑灰度禁用断言）；`E2E_MOVE_OBJECT_FIXTURE`（可选） |
| `controls/ops-skills.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_SKILLS_DIR`、`E2E_QUEUE_ROOT`、`E2E_PERMISSIONS_FILE` |
| `controls/p161-filechooser.spec.ts` | `E2E_ISOLATION_ROOT` |
| `controls/project-assets-real.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_LOG_FILE` |
| `controls/projects-home-topbar.spec.ts`／`projects-rest.spec.ts`／`projects-topbar-rest.spec.ts`／`topbar-menus-gap.spec.ts` | `E2E_ISOLATE_ROOT`（**拼写不同**；`topbar-menus-gap` 还要 `E2E_CANVAS_JSON`） |
| `controls/references-help-archive-lut-media.spec.ts` | `E2E_QUEUE_ROOT`、`E2E_SUPPORT_CONTACT_MODE`（可选 `E2E_SUPPORT_CONTACT_VALUE`） |
| `controls/voice-panel.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_LOG_FILE`、`E2E_TTS_WORKER_URL` |
| `controls/library-skills-data-states.spec.ts` | `E2E_ISOLATION_ROOT`、`E2E_WORKFLOW_LIBRARY_DIR`、`E2E_SKILLS_DIR` |
| `license-refresh-race.spec.ts` | `E2E_EVIDENCE_PATH`（可选） |
| `oldtests-writepath.spec.ts` | `E2E_ISOLATION_ROOT` |
| `workflows-import-roundtrip.spec.ts` | `E2E_WORKFLOW_LIBRARY_DIR` |

其余文件只需基础三件。

---

## 3.5 P-429 批次 C 的环境前提（这几格不是产品红）

| 用例 | 前提 | 跑法 |
|---|---|---|
| `projects-home-topbar` · `home-hero-first`（首启态） | **项目根为空/不存在**，且网关当前工作区**不在项目根内** | 用例自己临时改名隔离根下的项目根（`finally` 改回）；Windows 句柄占用时**跳过并写明**。跑前网关新起（当前＝`<root>/ws`） |
| `data-state-matrix` · 素材库 loading（回后**空库**） | **空资产库** | 空 `STARDUST_DATA_DIR` 的干净栈；非空栈上跳过并写明 |
| `focus-keyboard-matrix` · TopbarSupport 联系方式 | vite 构建期 `VITE_SUPPORT_CONTACT` 已配置（未配置时该菜单行 `aria-disabled=true`） | 未配置栈上跳过并写明 |
| `archive-lut-voice-rest`（16 条，serial） | 网关当前工作区**与 `E2E_CANVAS_JSON` 同一处**＋TTS worker 可达 | 跑前新起网关（任何项目 switch 都会把当前工作区搬进项目根）；worker 端口须等于网关的 `TTS_LOCAL_BASE_URL`（缺省 7864，本机 worker 固定 7862 时用 TCP 转发） |

---

## 4. 缺 env 时的行为（P-426）

- 每个 spec 用 `helpers/envGate.ts` 的 `requireEnvOrSkip` / `skipIfAnyEnvMissing` /
  `anyEnvMissing` 在**模块顶层**登记缺 env：
  - 缺 ⇒ `test.skip(true, "缺 <NAME>：<人话原因>（见 web/e2e/README.md）")`，**整文件跳过**；
  - 返回安全占位（URL/端口/路径），文件其余顶层代码照常跑完以完成收集；
  - 有 env 时行为不变。
- 因此：**一个文件缺 env 不再拖垮整轮**。无 env 时 `--list` 仍有全套用例清单；
  带 `--reporter=json` 可看到每个跳过文件的 `skip` annotation 与原因。
- 复验命令（本仓 P-426 实测）：

```bash
# 无 env：清单可列（585 tests / 89 files；比 P-430 前少 1 件＝按 e1 决定退役的
#   tag-create-exit-probe，非收集丢失）
npx playwright test --list

# 两文件最小验证：一个缺 E2E_DATA_DIR（skip）、一个不依赖它（照跑）
E2E_BASE_URL=http://localhost:5642 E2E_GATEWAY_URL=http://127.0.0.1:9142 \
  npx playwright test e2e/controls/assets-attachments.spec.ts e2e/controls/tag-paste-probe.spec.ts
# 期望：17 skipped / 1 passed
```

---

## 5. 批次 13：一键起栈跑控件（`run-controls.mjs`）

> 在 **`web/`** 目录下执行（脚本按自身位置推仓库根，不写死绝对路径）。

```bash
# A 栈：临时隔离根 → 真网关 → Vite → 跑本单 13 条 → 透传退出码
# 缺省 `--grep "@b13"`：13 条统一 tag，不多收也不漏收
node e2e/run-controls.mjs --stack A

# 两次连跑（验收口径）
node e2e/run-controls.mjs --stack A --runs 2

# 显式放开 grep（跑整文件；会含历史预期红，仅排障用）
node e2e/run-controls.mjs --stack A --grep ""

# B 栈（先起仓内假 ComfyUI）
node e2e/run-controls.mjs --stack B
```

★ `global-search.spec.ts` 里 P-25 两条是**预期红**（正确行为断言、保持红）；
`canvas-params-versions.spec.ts` 也有历史预期红。发布门固定用缺省的 `@b13` 收窄。

- 端口缺省 `8897/5247/8870`（网关/Vite/假 Comfy），可用
  `--gateway-port/--vite-port/--fake-comfy-port` 或同名 `E2E_*` 覆盖；
- 日志与临时隔离根留在 `%TEMP%/b13-controls-*`（脚本收尾时打印路径）；
- 脚本只杀自己起的进程树（Windows `taskkill /T`），不碰用户已有栈；
- 解释器优先 `E2E_PYTHON`，其次仓内 `.venv312/.venv`，最后 PATH 的 `python`。
