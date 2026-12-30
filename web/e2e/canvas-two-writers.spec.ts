import { test, expect, type Locator, type Page, type Request, type Response } from "@playwright/test";
import fs from "node:fs";
import {
  CANVAS_JSON,
  GATEWAY_BASE,
  bootWorkspace,
  canvasJsonMtimeMs,
} from "./helpers/realKit";

/**
 * 层2 · 真 UI 打真网关（两个真浏览器 context / 两个真窗口；同源、同一工作区、同一 canvas.json）
 *
 * ## 这一格补的是什么（与既有哨兵的分界）
 * `canvas-multi-window.spec.ts` 头注自报**不覆盖面**：「多窗**同时编辑**的冲突（保存失败档另立 ⑥）」。
 * 本件补的正是那一格：**两个独立渲染实例各自持版本凭证**，A 先落盘 ⇒ B 手里那张作废 ⇒
 * B 的整份保存被服务端拒绝，且 UI 给出冲突出口；盘上不丢 A、不带 B 的旧写；B 重载重做后两处都在。
 * 它**不重复** `canvas-multi-window.spec.ts` 的「服务端写 ⇒ 两窗对齐」（那条走广播；
 * 本件的 A 保存是 **renderer 写**，服务端**不发**广播——见下"依据"）。
 *
 * ## 依据（源码＋符号；行号只作附注，名字才是主键）
 * - **两窗各自持凭证**：`web/src/api/canvasClient.ts` 的 `CanvasClient`——`getCanvas()` 用
 *   `adoptCanvasVersion` 领 `x-stardust-canvas-version`；`saveCanvas()` 把它作为
 *   `x-stardust-canvas-base-version` 带回。凭证是**实例字段**（不是 localStorage/全局）⇒ 两个
 *   浏览器 context 各有一份，互不感知。本件把**两窗各自载入时那张 GET 的响应头**都读下来，
 *   断言同值，再拿 A 保存后换发的版本与 B 下一发请求头比——"不同步"是实测出来的，不是假设。
 * - **服务端钉死哪一个拒绝码**：`src/canvas/service.py` 的 `_persist_pipeline`——
 *   ⑦ 是 `decide_destructive_write`（删除/大删闸），**⑦′** 才是版本凭证：
 *   `base_version != current_version` 且内容不等价 ⇒ `CanvasStaleVersionRejectedError`。
 *   `src/server/app.py` 的 `map_error_to_http` 把它映射成
 *   **409 `CANVAS_STALE_VERSION_REJECTED`**（`tests/server/test_app.py` 的
 *   `test_陈旧凭证_映射到_409`／`test_陈旧页整份写回_已删卡不复活` 钉住）。
 *   ⇒ **本件钉的是 409，不是 428**：428 `CANVAS_WRITER_FENCE_REQUIRED` 只在
 *   `_parse_canvas_writer_fence` 发现"栅栏在场（`STARDUST_WORKSPACE_INSTANCE_ID` 与
 *   `STARDUST_WORKSPACE_GENERATION` 都配）而请求缺身份头"时抛；本件起栈**不配**这两个 env
 *   ⇒ 栅栏整体关闭（`_parse_canvas_writer_fence` 早退返回 None），写序号头不单独生效。
 *   ⇒ **也不是 409 `CANVAS_DESTRUCTIVE_SAVE_REJECTED`**：⑦ 在 ⑦′ **之前**，若 B 的旧文档
 *   比盘上**少节点**（A 建卡而 B 没重载），先命中的会是删除闸。本件两处改动都是
 *   **同节点集上的位置移动**（拖卡），不增删节点 ⇒ ⑦ 放行、⑦′ 命中。这条**次序**
 *   本身是判据的一部分（见刀2）。
 * - **A 的保存为什么不惊动 B**：`src/canvas/service.py` 的 `_notify_canvas_changed`
 *   对 `RENDERER_WRITE_SOURCE` 早退（不广播）；`src/server/agent_gateway.py` 的
 *   `CANVAS_UPDATED_ORIGIN_SOURCES` 也只收 `("internal", "mcp")`（注释逐字：
 *   `"renderer" 永不出现——那条路根本不发`）。⇒ 本件不需要断网/拦帧就能造出"B 持旧凭证"。
 * - **UI 分档**：`web/src/canvas/saveQueue.ts` 的 `CANVAS_STALE_VERSION_REJECTED_CODE` /
 *   `isCanvasSaveConflictCode`；`web/src/canvas/useCanvasDocument.ts` 的 `handleQueueError`
 *   （有未保存本地改动 ⇒ 弹横幅，不自动重取）与 `reloadAfterConflict`；
 *   `web/src/canvas/CanvasView.tsx` 的 `data-testid="canvas-save-error"` 横幅、
 *   `isSaveConflict` 与「重新加载」按钮。
 * - **真机工具**：`web/e2e/helpers/realKit.ts` 的 `bootWorkspace` / `CANVAS_JSON` /
 *   `canvasJsonMtimeMs` / `GATEWAY_BASE`。夹具建卡与 `serverWriteTextNode` 同一条路
 *   （`POST /api/canvas/text-node`），只是本件要拿回 `nodeId`（那条 helper 只回状态码）。
 *
 * ## 覆盖面
 * 1. **两个独立 browser context**（各自 localStorage；同源、同一工作区、同一 `canvas.json`）
 *    载入**同一张**版本凭证（两窗的载入 GET 响应头都断言，见 `[①a]`）；
 * 2. A 改一处（拖 A 卡）⇒ 真 UI → 真网关 ⇒ **201** ＋ 响应换发新版本凭证 ＋ 盘上位置生效；
 * 3. B（仍持载入时那张旧凭证）改另一处（拖 B 卡）⇒ 真网关回 **409
 *    `CANVAS_STALE_VERSION_REJECTED`**（message 为 `stale_version` 那支）＋ UI 冲突横幅
 *    ＋「重新加载」出口；
 * 4. 被拒之后盘上**一字不动**：A 的写仍在、B 的旧写不在（位置、节点集、`data`、mtime 四路比）；
 * 5. B 点「重新加载」⇒ 真 GET 换到 A 那张凭证 ⇒ 重做 B 的改动 ⇒ 201 ⇒ **两处都在**。
 *
 * ## 不覆盖面
 * - **同窗并发**（同一页面里的多次保存／乱序）：那是 `PersistSaveQueue` 的合并/去重语义，
 *   归 `saveQueue.test.ts` 与 `canvas-loop.spec.ts`，本件不算覆盖。
 * - **同一 context 下的多标签页**：标签页共享 localStorage 与缓存，不是"两个独立窗口"；
 *   本件刻意用两个 context（更严）。多标签页的 SharedWorker/BroadcastChannel 类同步也不在本件。
 * - **Electron 多窗口的宿主链**：真 Electron 多窗共享主进程、窗口创建走宿主 IPC；本件是
 *   浏览器层的两渲染实例，**不是 Electron 直测**。可迁移的判据只有"凭证住在渲染端实例里"
 *   这一条（`CanvasClient` 的私有字段），宿主链路（`主进程打包产物`）另立。
 * - **428 写者栅栏**：本件（栅栏关闭）不覆盖；UI 面对 428 的分档归
 *   `canvas-save-failure.spec.ts`，服务端真发 428 的契约归 `tests/server/test_app.py`
 *   与 `tests/contract/test_canvas_save_failure_contract.py`。
 * - **`CANVAS_DESTRUCTIVE_SAVE_REJECTED`（删除闸）**：本件不增删节点，走不到 ⑦。
 * - **无本地改动时的自动重取档**：本件 B 有未保存改动 ⇒ 走横幅档；自动重取档归
 *   `useCanvasDocument.conflict.test.tsx` 与 `server-write-realign.spec.ts`。
 * - **网关进程重启／工作区切换**：不覆盖。
 *
 * ## 刀的预测（本笔只写不跑；每条都写"改什么 ⇒ 哪句红 ⇒ 红成什么形状"）
 * 记号：`[①a]`…`[⑤]` 是下方代码里的断言组注释。
 *
 * - **刀1（强｜改服务端回执）**：把 `src/canvas/service.py` 的 `_persist_pipeline` 里 ⑦′
 *   整段停用（`if require_base_version or base_version is not None:` 改成 `if False:`），
 *   重启网关。
 *   ⇒ `[③]` `expect(savedB.response.status()).toBe(409)` 红：
 *   `Expected: 409 / Received: 201`；UI 那句 `expect(bannerB).toBeVisible()` 超时
 *   （`locator('[data-testid="canvas-save-error"]')` 找不到）；若只把状态码期望放宽到 201
 *   继续跑，`[③]` 的 `expect(staleBody.code).toBe("CANVAS_STALE_VERSION_REJECTED")` 红：
 *   `Expected: "CANVAS_STALE_VERSION_REJECTED" / Received: undefined`（成功体只有 `ok`），
 *   `[④]` 的 `expect(afterReject.mtimeMs).toBe(afterA.mtimeMs)` 红：
 *   `Expected: <A 保存后的 mtime> / Received: <更晚的 mtime>`，`[④]` 的 B 位置断言红：
 *   `Expected: {x:<基线>, y:<基线>} / Received: {x:<B 拖后的位置>, y:…}`。
 * - **刀2（强｜改闸序）**：在 A 保存**之前**用 `POST /api/canvas/text-node` 多播一张卡，
 *   且不让 B 重载——即 B 的旧文档比盘上少一个节点。
 *   ⇒ `[③]` 的码断言红：
 *   `Expected: "CANVAS_STALE_VERSION_REJECTED" / Received: "CANVAS_DESTRUCTIVE_SAVE_REJECTED"`，
 *   状态码仍是 409（`[③]` 的 status 断言**不会**红）。这条专证本件钉的是 ⑦′，不是 ⑦。
 * - **刀3（强｜改写入量）**：把 `dragNode` 的位移改成 0（`DRAG_DELTA_X/Y = 0`）。
 *   ⇒ `[②]` 的 `expect(versionAfterA).not.toBe(loadVersionA)` 红：
 *   `Expected: not "<V0>" / Received: "<V0>"`（内容未变 ⇒ `_persistence.write` 走 `skipped`，
 *   凭证不换发）；随后 B 的保存拿到 201 ⇒ `[③]` 的 status 断言红：
 *   `Expected: 409 / Received: 201`；`[④]` 的 mtime/位置断言可能连带红。
 * - **刀4（中｜改输入/替身）**：在 A 保存之后、B 拖卡之前执行 `await pageB.reload()` 并等壳就绪
 *   （B 会重新领到 V1）。⇒ `[①c]` 的 `expect(baseVersionB).toBe(loadVersionA)` 先红：
 *   `Expected: "<V0>" / Received: "<V1>"`。若改用 `page.route` 把 B 的那发 POST 替身成
 *   201（测试侧），则 `[③]` status 红 `Expected: 409 / Received: 201`、横幅超时。
 *   级别中：证明的是"判据读的是真实回执/真实陈旧头"，不是测试自己编的码。
 * - **刀5（强｜改 UI 恢复出口）**：把 `CanvasView.tsx` 里「重新加载」按钮的
 *   `onClick={() => { void controller.reloadAfterConflict(); }}` 改成 `controller.dismissSaveError`
 *   （只关横幅、不重取）。
 *   ⇒ `[⑤]` 的 `nextCanvasApiCall(pageB, "GET", …)` 在 25s 后红：
 *   `等 GET /api/canvas 超时：25000ms 内没有发出该请求`；即便跳过这一句，随后 B 的重做仍是
 *   旧凭证 ⇒ `[⑤]` 的 `expect(savedB2.response.status()).toBe(201)` 红：
 *   `Expected: 201 / Received: 409`；`[⑤]` 的 `posB_final.not.toEqual(posBBaseline)` 红：
 *   `Expected: not {x:<基线>, y:<基线>} / Received: {x:<基线>, y:<基线>}`（重做没落盘）。
 * - **结构刀（弱｜改测试构造）**：把两个 `browser.newContext()` 改成一个 context 开两页。
 *   ⇒ 结构前提断言 `expect(storageSeenInB).toBeNull()` 红：
 *   `Expected: null / Received: "A"`（同一 context 的两页共享 localStorage）。
 *
 * ★ 以上全为**预测**：本笔**未运行**、未演练；首跑后再按实测回填"已演练"与证据文件名。
 *
 * ## 环境口径（验证树）
 * - `E2E_BASE_URL=http://localhost:5174`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8822`
 * - `E2E_CANVAS_JSON=<workspace>/canvas.json`（**必须与网关写的那份逐字同值**：
 *   网关 `STARDUST_DATA_DIR=<数据根>` ＋ 入口 `Path('<workspace>/canvas.json')`）
 * - 起栈（逐字取自四份 spec 跑步说明（不入本仓），**不设**两个身份 env = 栅栏关闭）：
 *   ```bash
 *   cd <verify>/<repo>
 *   env -u STARDUST_WORKSPACE_INSTANCE_ID -u STARDUST_WORKSPACE_GENERATION \
 *     MSYS_NO_PATHCONV=1 PYTHONPATH=<verify>/<repo>/src \
 *     STARDUST_DATA_DIR=<数据根> STARDUST_LICENSE_BASE_PATH=/api \
 *     <dev>/<repo>/.venv/Scripts/python.exe -c \
 *     "from pathlib import Path; from server.entry import main; main(Path('<workspace>/canvas.json'), port=8822)"
 *
 *   cd <verify>/<repo>/web
 *   CANVAS_GATEWAY_URL=http://127.0.0.1:8822 npx vite --port 5174 --strictPort
 *   ```
 *   ⚠️ 两个 `STARDUST_WORKSPACE_*` 身份变量必须**不存在**（不是空串——空串会让网关按
 *   "半配"拒绝启动，`WorkspaceIdentityPartiallyConfiguredError`）。若栅栏在场而前端没配
 *   对应的 `VITE_CANVAS_WORKSPACE_INSTANCE` / `VITE_CANVAS_WORKSPACE_GENERATION`，
 *   期望码会变成 **428**（本件会红在 `[③]`，那是环境没配成"栅栏关闭"，不是产品 bug）。
 * - **不要设** `VITE_CANVAS_GATEWAY_URL`：本件走同源 `/canvas-api` 代理（`vite.config.ts`
 *   的 `server.proxy` + `CANVAS_GATEWAY_URL`）。设成直连会让浏览器跨域、版本凭证响应头
 *   读不到（网关没有 CORS），断言会在 `[①a]` 就红成空字符串。
 * - 夹具：起页前用网关建卡接口播两张文本卡（`POST /api/canvas/text-node`，
 *   与 `serverWriteTextNode` 同一条路）——它们只是"两处可拖的落点"，**不是被测行为**；
 *   被测的两次写都是真 UI 拖卡。本件会**写工作区**（两张卡 ＋ 两个 `.md`、两次拖卡保存），
 *   必须指一个可写的 scratch 工作区；残留用相对量容忍（本件不断言绝对节点数）。
 * - 失败件：`test-results/`（`playwright.config.ts` 的 `trace: retain-on-failure`）整目录拷到
 *   `E:/H3云端卡备份/测试产物-20261017/`（本线既有证据目录），文件名带 `真机-双写-` 前缀；
 *   跑步说明里写红在哪一句、Expected/Received 与当时的 `E2E_CANVAS_JSON` 绝对路径。
 * - 运行命令：
 *   ```bash
 *   cd <verify>/<repo>/web
 *   MSYS_NO_PATHCONV=1 E2E_BASE_URL=http://localhost:5174 \
 *     E2E_GATEWAY_URL=http://127.0.0.1:8822 \
 *     E2E_CANVAS_JSON='<workspace>/canvas.json' \
 *     npx playwright test e2e/canvas-two-writers.spec.ts
 *   ```
 * ★ **本件尚未运行**（只写不跑，等主控串行起栈）——未跑就是未跑。
 *   首次跑先 `--list` ＋ 一枪，别直接整套。
 * ★ 环境：**栅栏关**（`STARDUST_WORKSPACE_INSTANCE_ID`／`STARDUST_WORKSPACE_GENERATION` 都不存在）。
 */
test.setTimeout(120_000);

// ── 常量 ────────────────────────────────────────────────────────────────
// 路径/头名与 `web/src/canvas/constants.ts` 同值；Why 不直接 import：那个模块顶层会执行
// `import.meta.env`（Vite 注入），Playwright 的 Node 侧没有它。
const GATEWAY_PROXY_PREFIX = "/canvas-api";
const CANVAS_API_PATH = "/api/canvas";
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const CANVAS_VERSION_HEADER = "x-stardust-canvas-version";
const CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version";

// 服务端钉死的两格：`src/server/app.py` 的 `map_error_to_http` 与两条路由的默认 201。
const SAVE_CREATED_STATUS = 201; // `@app.post("/api/canvas", status_code=201)`
const CREATE_NODE_CREATED_STATUS = 201; // `@app.post("/api/canvas/text-node", status_code=201)`
const STALE_VERSION_STATUS = 409; // `CanvasStaleVersionRejectedError` → 409
const STALE_VERSION_CODE = "CANVAS_STALE_VERSION_REJECTED";
// `src/canvas/errors.py` 的 `_STALE_VERSION_MESSAGE["stale_version"]` 逐字片段。
// Why 断言它：它把"带了旧凭证"与"完全没带凭证"（同为 409 同码）分开。
const STALE_VERSION_MESSAGE_FRAGMENT = "基础版本已过期";

// 单次请求/响应的等待上限（毫秒）。保存队列自己的超时是 30s，本值须小于 test 超时。
const CALL_TIMEOUT_MS = 25_000;
// 拖卡位移（**屏幕像素**；落盘的是 flow 坐标，两者差一个 zoom——本件只比"变了没有"）。
const DRAG_DELTA_X = 60;
const DRAG_DELTA_Y = 40;
const DRAG_STEPS = 12;
// 夹具卡的位置：放在现有节点最右端之外，避免与残留卡（含组的孩子）重叠；两卡 y 相距 600。
// Why 1600 而不是刚好贴着 maxX：`positions` 对组的孩子可能是相对父的坐标，留足一个组框
// 量级的余量，宁可让 fitView 多缩一点，也不要让拖卡落点压到别的卡上。
const SEED_X_MARGIN = 1600;
const SEED_A_Y = 200;
const SEED_B_Y = 800;
// localStorage 隔离探针：只证"两个 context 各自一份存储"（结构前提，不是产品行为）。
const STORAGE_PROBE_KEY = "e2e.canvas-two-writers.local-storage-probe";
const STORAGE_PROBE_A = "A";
const STORAGE_PROBE_B = "B";

// ── 类型与防御 ──────────────────────────────────────────────────────────
interface Point {
  x: number;
  y: number;
}

interface DiskNodeSnapshot {
  type: string;
  position: Point;
  data: unknown;
}

interface DiskSnapshot {
  mtimeMs: number;
  mode: string;
  nodeIds: string[];
  nodesById: Map<string, DiskNodeSnapshot>;
}

interface ObservedCall {
  request: Request;
  response: Response;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (!isRecord(value)) throw new Error(`${what} 不是对象`);
  return value;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw new Error(`${what} 不是非空字符串（实际 ${JSON.stringify(value)}）`);
  }
  return value;
}

/** 请求 URL 的 pathname；解析失败回空串（不会误命中任何端点）。 */
function pathnameOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return "";
  }
}

/** 端点匹配：同源代理（`/canvas-api/api/canvas`）与直连（`/api/canvas`）两种基址都认。 */
function matchesEndpoint(url: string, endpointPath: string): boolean {
  const pathname = pathnameOf(url);
  return pathname === endpointPath || pathname === `${GATEWAY_PROXY_PREFIX}${endpointPath}`;
}

/** 等这一页发出的**下一发**指定端点请求，并把**同一个 Request 对象**的响应配回来。
 *
 * ★ 这是本仓的「响应身份匹配」（见 `realKit.ts` 头注）：谓词是
 * `response.request() === request`（对象身份），不是"URL 前缀 + 先到先得"。
 * `waitForResponse` 在 request 事件回调里注册 ⇒ 一定早于 response 事件。 */
function nextCanvasApiCall(
  page: Page,
  method: "GET" | "POST",
  endpointPath: string,
): Promise<ObservedCall> {
  return new Promise<ObservedCall>((resolve, reject) => {
    const timeout = setTimeout(() => {
      page.off("request", onRequest);
      reject(
        new Error(`等 ${method} ${endpointPath} 超时：${CALL_TIMEOUT_MS}ms 内没有发出该请求`),
      );
    }, CALL_TIMEOUT_MS);

    const onRequest = (request: Request): void => {
      if (request.method() !== method) return;
      if (!matchesEndpoint(request.url(), endpointPath)) return;
      clearTimeout(timeout);
      page.off("request", onRequest);
      page
        .waitForResponse((response) => response.request() === request, {
          timeout: CALL_TIMEOUT_MS,
        })
        .then((response) => resolve({ request, response }))
        .catch((error: unknown) => {
          reject(error instanceof Error ? error : new Error(String(error)));
        });
    };

    page.on("request", onRequest);
  });
}

function headerOf(source: Request | Response, name: string): string {
  // Playwright 的 `headers()` 键一律小写；上面的常量也是小写。
  return source.headers()[name] ?? "";
}

async function readJsonObject(response: Response): Promise<Record<string, unknown>> {
  const parsed: unknown = await response.json();
  return asRecord(parsed, `${response.url()} 的响应体`);
}

/** 节点卡选择器。React Flow v12 的节点 wrapper 带 `data-testid="rf__node-<id>"`。 */
function nodeLocator(page: Page, nodeId: string): Locator {
  if (!/^[A-Za-z0-9_-]+$/.test(nodeId)) {
    throw new Error(`节点 id 含不可预期字符，拒绝拼进选择器：${JSON.stringify(nodeId)}`);
  }
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

async function requireBox(
  page: Page,
  nodeId: string,
): Promise<Point & { width: number; height: number }> {
  const box = await nodeLocator(page, nodeId).boundingBox();
  if (box === null) throw new Error(`拿不到节点 ${nodeId} 的包围盒（未渲染或不可见）`);
  return box;
}

/** 拖这张卡：从**卡中心**按下，位移 (60,40) 屏幕像素后松手。
 *
 * ★ 从中心起拖是 `server-write-realign.spec.ts` 首跑归因后的结论：工作区积累后 fitView
 *   会把 zoom 压到 ~0.19，按固定像素偏移（如 +16）会落到卡外；中心在任何缩放下都在卡内。
 * ★ 不放大：放大可能把目标卡推出视口（`canvas-save-failure.spec.ts` 的探针结论）。 */
async function dragNode(page: Page, nodeId: string): Promise<void> {
  const node = nodeLocator(page, nodeId);
  await node.waitFor({ state: "visible" });
  const box = await node.boundingBox();
  if (box === null) throw new Error(`拖卡前置失败：拿不到节点 ${nodeId} 的包围盒`);

  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  const viewport = page.viewportSize();
  if (
    viewport !== null &&
    (startX < 0 || startY < 0 || startX >= viewport.width || startY >= viewport.height)
  ) {
    throw new Error(`拖卡前置失败：节点 ${nodeId} 的中心 (${startX}, ${startY}) 不在视口内`);
  }

  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + DRAG_DELTA_X, startY + DRAG_DELTA_Y, { steps: DRAG_STEPS });
  await page.mouse.up();
}

/** 读盘上那份 canvas.json：mtime ＋ 每个节点的 `positions[mode]` ＋ `data`。
 *
 * ★ `E2E_CANVAS_JSON` 只决定"测试读哪一份"；网关写哪一份由网关的数据根决定
 *   （`realKit.ts` 的 `CANVAS_JSON` 头注）。两者必须配成同一处，否则读的是两个世界。 */
function readCanvasSnapshot(): DiskSnapshot {
  const mtimeMs = canvasJsonMtimeMs();
  const raw = fs.readFileSync(CANVAS_JSON, "utf8");
  const parsed: unknown = JSON.parse(raw);
  const file = asRecord(parsed, "canvas.json");
  const mode = asString(file.mode, "canvas.json.mode");
  if (!Array.isArray(file.nodes)) {
    throw new Error(`canvas.json.nodes 不是数组（实际 ${typeof file.nodes}）`);
  }

  const nodesById = new Map<string, DiskNodeSnapshot>();
  const nodeIds: string[] = [];
  for (const nodeRaw of file.nodes) {
    const node = asRecord(nodeRaw, "canvas.json.nodes[]");
    const id = asString(node.id, "canvas.json.nodes[].id");
    const type = typeof node.type === "string" ? node.type : "";
    const positions = asRecord(node.positions, `canvas.json 节点 ${id} 的 positions`);
    const positionRaw = asRecord(positions[mode], `canvas.json 节点 ${id} 的 positions[${mode}]`);
    const { x, y } = positionRaw;
    if (typeof x !== "number" || typeof y !== "number") {
      throw new Error(`canvas.json 节点 ${id} 的 positions[${mode}] 不是 {x:number, y:number}`);
    }
    nodesById.set(id, { type, position: { x, y }, data: node.data ?? null });
    nodeIds.push(id);
  }
  return { mtimeMs, mode, nodeIds, nodesById };
}

function positionOf(snapshot: DiskSnapshot, nodeId: string): Point {
  const node = snapshot.nodesById.get(nodeId);
  if (node === undefined) throw new Error(`canvas.json 里没有节点 ${nodeId}`);
  return node.position;
}

function dataOf(snapshot: DiskSnapshot, nodeId: string): unknown {
  const node = snapshot.nodesById.get(nodeId);
  if (node === undefined) throw new Error(`canvas.json 里没有节点 ${nodeId}`);
  return node.data;
}

/** 夹具：runner 直打网关建一张文本卡，返回 nodeId。
 *
 * 与 `realKit.serverWriteTextNode` 同一条路（`POST /api/canvas/text-node`）；不复用它只是
 * 因为那条只回状态码，而本件需要节点 id 来精确拖卡。**这不是被测行为**——被测的两次写
 * 都在页面里由拖卡触发。 */
async function seedTextNode(content: string, position: Point): Promise<string> {
  const response = await fetch(`${GATEWAY_BASE}${TEXT_NODE_API_PATH}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content, position }),
  });
  if (response.status !== CREATE_NODE_CREATED_STATUS) {
    const detail = await response.text();
    throw new Error(`夹具建卡失败：POST ${TEXT_NODE_API_PATH} 回 ${response.status}：${detail}`);
  }
  const parsed: unknown = await response.json();
  const body = asRecord(parsed, "建卡响应体");
  return asString(body.nodeId, "建卡响应体的 nodeId");
}

/** 现有节点的 flow 位置（只用于给夹具卡挑一块不与残留卡重叠的区域）。 */
function readExistingPositions(): Point[] {
  if (!fs.existsSync(CANVAS_JSON)) return [];
  const snapshot = readCanvasSnapshot();
  return [...snapshot.nodesById.values()].map((node) => node.position);
}

// ── 测试 ────────────────────────────────────────────────────────────────
test("层2 · 双写同一 canvas.json：A 先落盘 ⇒ B 持旧凭证被 409 拒 ⇒ 重载重做两处都在", async ({
  browser,
}) => {
  // ── 夹具：起页前播两张文本卡（同一工作区、同一 canvas.json）─────────────
  const existingPositions = readExistingPositions();
  const maxExistingX = existingPositions.reduce((max, point) => Math.max(max, point.x), 0);
  const seedX = Math.round(maxExistingX + SEED_X_MARGIN);
  const nodeIdA = await seedTextNode("two-writers-A", { x: seedX, y: SEED_A_Y });
  const nodeIdB = await seedTextNode("two-writers-B", { x: seedX, y: SEED_B_Y });

  // 两个**独立 context**：各自 localStorage / cookie / 缓存；同源（同一个 baseURL）。
  const contextA = await browser.newContext();
  const contextB = await browser.newContext();
  const pageA = await contextA.newPage();
  const pageB = await contextB.newPage();

  try {
    // ── [①a] 两窗各自载入同一画布、领到同一张版本凭证 ─────────────────────
    // 观测必须挂在 `goto` 之前；响应身份由 `nextCanvasApiCall` 的对象身份匹配保证。
    const loadCallA = nextCanvasApiCall(pageA, "GET", CANVAS_API_PATH);
    await bootWorkspace(pageA);
    const loadedA = await loadCallA;
    expect(loadedA.response.status()).toBe(200);
    const loadVersionA = headerOf(loadedA.response, CANVAS_VERSION_HEADER);
    expect(loadVersionA).toBeTruthy();

    const loadCallB = nextCanvasApiCall(pageB, "GET", CANVAS_API_PATH);
    await bootWorkspace(pageB);
    const loadedB = await loadCallB;
    expect(loadedB.response.status()).toBe(200);
    const loadVersionB = headerOf(loadedB.response, CANVAS_VERSION_HEADER);

    expect(loadVersionB).toBeTruthy();
    expect(loadVersionB).toBe(loadVersionA); // 同一份盘面 ⇒ 同一张凭证
    // 两窗都渲染了同一份文档（两张夹具卡各自在**对面窗**里也可见）。
    await expect(nodeLocator(pageB, nodeIdA)).toBeVisible();
    await expect(nodeLocator(pageA, nodeIdB)).toBeVisible();

    // ── 结构前提：两窗各自 localStorage（同源但不相通）────────────────────
    // Why 包成一个对象传：回调在**浏览器侧**执行，Node 侧的常量不在它的作用域里；
    //   而 Playwright 的 `page.evaluate` 只收**一个**参数（多传会报 "Too many arguments"）。
    await pageA.evaluate(
      ({ key, value }: { key: string; value: string }) => {
        localStorage.setItem(key, value);
      },
      { key: STORAGE_PROBE_KEY, value: STORAGE_PROBE_A },
    );
    const storageSeenInB = await pageB.evaluate(
      (key: string) => localStorage.getItem(key),
      STORAGE_PROBE_KEY,
    );
    expect(storageSeenInB).toBeNull();
    await pageB.evaluate(
      ({ key, value }: { key: string; value: string }) => {
        localStorage.setItem(key, value);
      },
      { key: STORAGE_PROBE_KEY, value: STORAGE_PROBE_B },
    );
    const storageSeenInA = await pageA.evaluate(
      (key: string) => localStorage.getItem(key),
      STORAGE_PROBE_KEY,
    );
    expect(storageSeenInA).toBe(STORAGE_PROBE_A);

    // ── 基线（盘上）＋ B 窗里 A 卡的屏幕位置（用来证"A 保存不惊动 B 窗"）──
    const baseline = readCanvasSnapshot();
    expect(baseline.nodesById.has(nodeIdA)).toBe(true);
    expect(baseline.nodesById.has(nodeIdB)).toBe(true);
    const posABaseline = positionOf(baseline, nodeIdA);
    const posBBaseline = positionOf(baseline, nodeIdB);
    const aCardBoxInB = await requireBox(pageB, nodeIdA);

    // ── [②] A 改一处并保存：真 UI → 真网关 ⇒ 201 + 盘上生效 ─────────────
    const saveCallA = nextCanvasApiCall(pageA, "POST", CANVAS_API_PATH);
    await dragNode(pageA, nodeIdA);
    const savedA = await saveCallA;

    const baseVersionA = headerOf(savedA.request, CANVAS_BASE_VERSION_HEADER);
    const versionAfterA = headerOf(savedA.response, CANVAS_VERSION_HEADER);
    expect(savedA.response.status()).toBe(SAVE_CREATED_STATUS);
    expect(baseVersionA).toBe(loadVersionA); // 保存带回的正是载入时领的那张
    expect(versionAfterA).toBeTruthy();
    // 被受理的写必须换发新凭证（`tests/server/test_app.py` 的
    // `test_凭证相符的保存_201_且响应换发新凭证`）。
    expect(versionAfterA).not.toBe(loadVersionA);

    const afterA = readCanvasSnapshot();
    expect(afterA.mtimeMs).not.toBe(baseline.mtimeMs);
    expect(positionOf(afterA, nodeIdA)).not.toEqual(posABaseline);
    expect(positionOf(afterA, nodeIdB)).toEqual(posBBaseline); // A 没动 B 那张

    // A 的保存是 renderer 写 ⇒ 服务端**不广播**（依据见头注）⇒ B 窗不该动。
    // 这是**一次正向观测**（读当前态），不是"等一个不会来的东西"。
    const aCardBoxInBAfterSaveA = await requireBox(pageB, nodeIdA);
    expect(Math.abs(aCardBoxInBAfterSaveA.x - aCardBoxInB.x)).toBeLessThan(1);
    expect(Math.abs(aCardBoxInBAfterSaveA.y - aCardBoxInB.y)).toBeLessThan(1);

    // ── [①c] B 用**旧凭证**保存 ⇒ 服务端拒绝 ────────────────────────────
    const saveCallB = nextCanvasApiCall(pageB, "POST", CANVAS_API_PATH);
    await dragNode(pageB, nodeIdB);
    const savedB = await saveCallB;

    const baseVersionB = headerOf(savedB.request, CANVAS_BASE_VERSION_HEADER);
    // 两窗载入的是同一版（所以 B 手里那张等于 A 保存前那张）……
    expect(baseVersionB).toBe(loadVersionA);
    // ……而 A 保存后服务端已换版 ⇒ B 手里那张是旧的（两窗不同步的直接物证）。
    expect(baseVersionB).not.toBe(versionAfterA);

    // ── [③] 409 STALE + UI 冲突档 ───────────────────────────────────────
    expect(savedB.response.status()).toBe(STALE_VERSION_STATUS);
    const staleBody = await readJsonObject(savedB.response);
    expect(staleBody.code).toBe(STALE_VERSION_CODE);
    // 区分 `stale_version` 与 `missing_version`（同为 409 同码；后者是"没带凭证"）。
    expect(asString(staleBody.message, "409 响应体的 message")).toContain(
      STALE_VERSION_MESSAGE_FRAGMENT,
    );

    const bannerB = pageB.locator('[data-testid="canvas-save-error"]');
    await expect(bannerB).toBeVisible({ timeout: 10_000 });
    await expect(bannerB).toContainText("画布已被其他写入者");
    await expect(bannerB).not.toContainText("画布保存失败"); // 不是通用失败句
    const reloadButton = bannerB.getByRole("button", { name: "重新加载" });
    await expect(reloadButton).toBeVisible();

    // ── [④] 被拒之后盘上**一字不动**：A 在、B 的旧写不在 ────────────────
    const afterReject = readCanvasSnapshot();
    expect(afterReject.mtimeMs).toBe(afterA.mtimeMs); // 文件没被重写
    expect(positionOf(afterReject, nodeIdA)).toEqual(positionOf(afterA, nodeIdA));
    expect(positionOf(afterReject, nodeIdB)).toEqual(posBBaseline);
    expect([...afterReject.nodeIds].sort()).toEqual([...afterA.nodeIds].sort());
    expect(dataOf(afterReject, nodeIdB)).toEqual(dataOf(afterA, nodeIdB));
    expect(dataOf(afterReject, nodeIdA)).toEqual(dataOf(afterA, nodeIdA));

    // ── [⑤] 恢复档：B 点「重新加载」→ 重做 → 两处都在 ─────────────────────
    const reloadCall = nextCanvasApiCall(pageB, "GET", CANVAS_API_PATH);
    await reloadButton.click();
    const reloaded = await reloadCall;
    expect(reloaded.response.status()).toBe(200);
    // 重载领到的正是 A 保存后换发的那张凭证（B 已对齐到 A 的写）。
    expect(headerOf(reloaded.response, CANVAS_VERSION_HEADER)).toBe(versionAfterA);
    await expect(bannerB).toHaveCount(0);

    // 重载把 A 的写套上屏：B 窗里 A 卡的屏幕位置必须变（正向等待，不是读一次就判）。
    await expect
      .poll(
        async () => {
          const box = await nodeLocator(pageB, nodeIdA).boundingBox();
          if (box === null) return Number.NaN;
          return Math.abs(box.x - aCardBoxInB.x) + Math.abs(box.y - aCardBoxInB.y);
        },
        { timeout: 10_000 },
      )
      .toBeGreaterThan(1);

    // 重做 B 的改动：此时手里是重载领到的新凭证 ⇒ 应当被受理。
    const saveCallB2 = nextCanvasApiCall(pageB, "POST", CANVAS_API_PATH);
    await dragNode(pageB, nodeIdB);
    const savedB2 = await saveCallB2;

    expect(headerOf(savedB2.request, CANVAS_BASE_VERSION_HEADER)).toBe(versionAfterA);
    expect(savedB2.response.status()).toBe(SAVE_CREATED_STATUS);
    const versionAfterB2 = headerOf(savedB2.response, CANVAS_VERSION_HEADER);
    expect(versionAfterB2).toBeTruthy();
    expect(versionAfterB2).not.toBe(versionAfterA);

    const final = readCanvasSnapshot();
    expect(final.mtimeMs).not.toBe(afterA.mtimeMs); // 这一发真落盘了
    // A 的写没丢；B 的重做落了盘；节点集没多没少（两处都在）。
    expect(positionOf(final, nodeIdA)).toEqual(positionOf(afterA, nodeIdA));
    expect(positionOf(final, nodeIdB)).not.toEqual(posBBaseline);
    expect([...final.nodeIds].sort()).toEqual([...afterA.nodeIds].sort());
  } finally {
    await contextA.close();
    await contextB.close();
  }
});
