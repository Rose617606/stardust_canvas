/**
 * 层 2 · B1 四条**成功支**（2026-10-18，B1-success 补测；e1 缩小清单）
 *
 * 范围（4 条，均为成功链而非失败面）：
 * - W-081 去背景／图片超分：`POST /api/edit/remove-background`、`POST /api/edit/enhance-image`
 * - W-082 图层拆分：`POST /api/edit/layer-decompose`
 * - W-084 擦除：`POST /api/edit/erase`（**只跑擦除**；重绘 2026-10-17 已测 ≥14 次，
 *   用户明令到此为止，本件**不含重绘**）
 * - W-087 视频超分：`POST /api/edit/super-resolution`
 *
 * ★ **W-083 扩图整条不跑**（e1 2026-10-18 裁）：真实照片/大幅面出「毛玻璃」，根因未修，
 *   e1 会立 P 号交开发。本件不写、不跑扩图，避免把已知未修缺陷重复计成成功支。
 *
 * ## 覆盖头（2026-10-18 缩小清单后）
 * `本路 4 = 成功支新写 4 + 成功支待跑 4 + 未测 0；W-083 移出（根因未修，另立 P）`
 * - 失败支（真 500／真 in-band 原话上卡、请求体逐格）已在
 *   `gap-canvas-small.spec.ts` 的 W-081～W-084／W-087 里测过；本件**不重复**失败面，
 *   只补"成功回体 ⇒ 产物落盘 ⇒ 画布新卡 ⇒ 卡面 done"这四格。
 * - 本件与失败支共用同一批入口与定位器（见那件文件头），但**末跳不 mock、不
 *   `page.route`**：所有断言都读真盘（workspace 下的产物文件、`canvas.json`）与
 *   真网关回体。
 *
 * ## 环境（runner 侧必须给；缺一个就响亮失败）
 * - `E2E_BASE_URL=http://localhost:5307`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8967`
 * - `E2E_CANVAS_JSON=<隔离根>/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=<隔离根>`（本线：`C:\Users\<user>\AppData\Local\Temp\e1-verify-P\b1-success`）
 * - `E2E_COMFY_URL=http://127.0.0.1:6008`（**只做前置体检**；真正出网的是网关的
 *   `COMFYUI_BASE_URL`，两者必须指同一台）
 * - 可选 `E2E_DATA_DIR`（仅报告用，不作断言）
 *
 * ## 真实环境口径（e1）
 * - 真 `server.entry.main`（不是 `create_app`）＋ 真 HTTP ＋ 真 SQLite ＋ 真磁盘；
 * - 输入图/视频只写隔离根；每条测试自建本次进程唯一的 fixture（`RUN_TAG`），
 *   同根两跑不依赖上一跑残留、不断言绝对总数；
 * - 前置体检：ComfyUI `/queue` 必须 `running=0 && pending=0`（GPU 被占时不跑，
 *   避免把"排队等待"误判成产品慢）；
 * - 末跳四格：①回体 `ok:true`；②产物文件在隔离根内且字节可解析（ffprobe）；
 *   ③`canvas.json` 出现指向该产物的新节点（W-082 用回体 `node_ids` 精确认）；
 *   ④页面卡片/卡面 `data-edit-status="done"`。
 *
 * ## 反缓存牙（来自"ComfyUI 缓存＝假跑通"的教训）
 * 每次 GPU 操作前先给 `output_files/media_edit/` 里已有文件拍 md5 快照；产物落盘后
 * 断言**新产物字节不在快照里**。输入 fixture 带本次 `RUN_TAG` 的像素差异 ⇒ 真跑
 * 的产物必不同；若 6008 直接回缓存产物，这一格会红（这是刻意的，不许用失败面或
 * 缓存产物冒充成功）。
 *
 * ## 定位器口径
 * - React Flow 节点 wrapper：`data-testid="rf__node-<nodeId>"`；
 * - 卡面控件：`media-node-edit-*`（MediaNode.tsx 的图片/视频两块）；
 * - 模式层：`region-select-*`（擦除的框选层；扩图那层本件不涉及）。
 */

import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type Response as PlaywrightResponse,
} from "@playwright/test";

import { bootWorkspace } from "../helpers/realKit";
import { anyEnvMissing, requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated B1-success 栈（起栈配方见文件头）");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const COMFY_URL = requireEnv("E2E_COMFY_URL").replace(/\/+$/, "");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const MEDIA_EDIT_OUTPUT_DIR = path.join(WORKSPACE_DIR, "output_files", "media_edit");
const FIXTURE_DIR = path.join(ISOLATION_ROOT, "fixtures");

const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const FFMPEG = path.resolve(SPEC_DIR, "../../../vendor/ffmpeg/ffmpeg.exe");
const FFPROBE = path.resolve(SPEC_DIR, "../../../vendor/ffmpeg/ffprobe.exe");

/** 本进程唯一标签：fixture 像素、文件名都用它区分（同根两跑不撞车）。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
/** 由 RUN_TAG 推出的像素扰动种子（保证同根两跑的输入内容不同 ⇒ 反缓存牙成立）。 */
const RUN_SEED = Number.parseInt(crypto.createHash("sha256").update(RUN_TAG).digest("hex").slice(0, 8), 16);

/** 可选：真片来源（测试/评估用）。给出时 `createUniqueVideo` 用真片替代 testsrc2 夹具；
 *  仍会复制到本次隔离根的唯一文件名，反缓存/唯一性不进产品代码。 */
const REAL_VIDEO_SOURCE = (process.env.E2E_W087_VIDEO ?? "").trim();

/** GPU 单发等待：ComfyUI 上 20 步出图／FlashVSR 出片可能到分钟级。 */
const GPU_RESPONSE_TIMEOUT_MS = 25 * 60_000;
const PRODUCT_TIMEOUT_MS = 30_000;
const NODE_TIMEOUT_MS = 30_000;
const NOTE_TIMEOUT_MS = 60_000;
/** 等 6008 /queue 清到 0-0 的证据窗：历史最慢 W-082 32.3s，180s ≈ 5.6 倍余量。 */
const QUEUE_WAIT_TIMEOUT_MS = 180_000;
const QUEUE_POLL_INTERVAL_MS = 5_000;
const QUEUE_REQUEST_TIMEOUT_MS = 30_000;
/** 同根二跑后画布会累积节点；fitView 可能把卡缩得很小，交互前先把它放大到至少这么宽。 */
const MIN_INTERACTIVE_CARD_WIDTH = 260;

test.setTimeout(30 * 60_000);

// ── 隔离根断言（e1 硬边界：写路径越界即红）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the B1-success isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside the test root.",
    );
  }
}

if (!anyEnvMissing(["E2E_CANVAS_JSON", "E2E_ISOLATION_ROOT"])) {
  assertUnderIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");
  assertUnderIsolationRoot(WORKSPACE_DIR, "workspace dir");
  assertUnderIsolationRoot(FIXTURE_DIR, "fixture dir");
  assertUnderIsolationRoot(MEDIA_EDIT_OUTPUT_DIR, "media edit output dir");
}

// ── 前置体检（不跑 GPU 的只读检查）──────────────────────────────────────

async function fetchWithTimeout(url: string, timeoutMs: number): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${what} is not an object: ${JSON.stringify(value)}`);
  }
  return value as Record<string, unknown>;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string" || value === "") {
    throw new Error(`${what} is not a non-empty string: ${JSON.stringify(value)}`);
  }
  return value;
}

function asStringArray(value: unknown, what: string): string[] {
  if (!Array.isArray(value) || !value.every((item): item is string => typeof item === "string")) {
    throw new Error(`${what} is not a string array: ${JSON.stringify(value)}`);
  }
  return value;
}

/** ComfyUI `/queue` 的 `queue_running` / `queue_pending` 必须都是空数组。
 *
 * Why 当硬前置：成功支的耗时判据只有在 GPU 空闲时才成立；把别人的任务排队时间算进
 * "本操作很慢"会把环境噪声写成产品结论。 */
function assertComfyQueueEmpty(body: unknown): void {
  const record = asRecord(body, "ComfyUI /queue body");
  const running = record.queue_running;
  const pending = record.queue_pending;
  if (!Array.isArray(running) || !Array.isArray(pending)) {
    throw new Error(
      `ComfyUI /queue shape mismatch: ${JSON.stringify(body).slice(0, 500)}`,
    );
  }
  if (running.length !== 0 || pending.length !== 0) {
    throw new Error(
      `ComfyUI 6008 is not idle: queue_running=${String(running.length)}, ` +
        `queue_pending=${String(pending.length)}. ` +
        "Refusing to start success-chain tests while the GPU queue is occupied.",
    );
  }
}

/** 每条成功支前等 6008 清到 0-0；窗口按历史最大耗时（W-082 32.3s）留 >5 倍余量。
 *  Why 轮询而不是单发：e1 发现 10s 单发窗口会把排队/云端慢响应写成产品红。 */
async function waitForComfyQueueEmpty(): Promise<void> {
  const deadline = Date.now() + QUEUE_WAIT_TIMEOUT_MS;
  let lastError: unknown = null;
  while (Date.now() < deadline) {
    try {
      const response = await fetchWithTimeout(`${COMFY_URL}/queue`, QUEUE_REQUEST_TIMEOUT_MS);
      if (!response.ok) {
        throw new Error(`ComfyUI ${COMFY_URL}/queue => ${String(response.status)}`);
      }
      assertComfyQueueEmpty(await response.json());
      return;
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, QUEUE_POLL_INTERVAL_MS));
  }
  throw new Error(
    `ComfyUI /queue 在 ${String(QUEUE_WAIT_TIMEOUT_MS)}ms 内未清到 0-0：${String(lastError)}`,
  );
}

test.beforeAll(async () => {
  for (const binary of [FFMPEG, FFPROBE]) {
    if (!fs.existsSync(binary)) {
      throw new Error(`fixture binary missing: ${binary}`);
    }
  }
  fs.mkdirSync(FIXTURE_DIR, { recursive: true });

  // 队列等待放在 each-test 的 beforeEach（测试超时 30min）；beforeAll 只做轻量体检，
  // 避免 180s 队列窗撞上 Playwright hook 的 30s 默认超时。
  const health = await fetchWithTimeout(`${GATEWAY_URL}/api/health/ready`, 10_000);
  if (health.status !== 200) {
    throw new Error(`gateway ${GATEWAY_URL}/api/health/ready => ${String(health.status)}`);
  }
});

// 每条 GPU 用例前再等一次 0-0：上一条留下的云端任务清掉再提交，避免叠卡。
test.beforeEach(async () => {
  await waitForComfyQueueEmpty();
});

// ── fixture（真 ffmpeg；只在隔离根下写；内容带 RUN_TAG 差异）─────────────

let fixtureCounter = 0;

function runFfmpeg(args: string[]): void {
  const result = spawnSync(FFMPEG, ["-hide_banner", "-loglevel", "error", ...args], {
    encoding: "utf8",
  });
  if (result.status !== 0) {
    throw new Error(`fixture ffmpeg failed (${String(result.status)}): ${String(result.stderr)}`);
  }
}

function assertFixtureFile(file: string): string {
  assertUnderIsolationRoot(file, `fixture ${path.basename(file)}`);
  if (!fs.existsSync(file) || fs.statSync(file).size === 0) {
    throw new Error(`fixture missing or empty: ${file}`);
  }
  return file;
}

/** 每张图都带一块位置由 RUN_TAG＋序号决定的白色方块 ⇒ 两次进程跑出的输入字节不同。
 *
 * Why 不复制固定 fixture：ComfyUI 的 LoadImage 按**文件内容**判缓存；内容相同会让第二跑
 * 直接复用第一跑的输出，反缓存牙与"真跑"判据都会失真。 */
function createUniqueImage(suffix: string): string {
  fixtureCounter += 1;
  const target = path.join(FIXTURE_DIR, `b1-${RUN_TAG}-${String(fixtureCounter)}-${suffix}.png`);
  const x = 20 + ((RUN_SEED + fixtureCounter * 53) % 240);
  const y = 20 + ((RUN_SEED * 3 + fixtureCounter * 71) % 160);
  runFfmpeg([
    "-f", "lavfi", "-i", "testsrc2=s=640x480:d=1:r=1",
    "-vf", `drawbox=x=${String(x)}:y=${String(y)}:w=170:h=130:color=white@1:t=fill`,
    "-frames:v", "1", "-y", target,
  ]);
  return assertFixtureFile(target);
}

/** 视频 fixture 同样带位置扰动；带一条真实音轨（FlashVSR 的 GetVideoComponents 要它）。 */
function createUniqueVideo(suffix: string): string {
  fixtureCounter += 1;
  const target = path.join(FIXTURE_DIR, `b1-${RUN_TAG}-${String(fixtureCounter)}-${suffix}.mp4`);
  if (REAL_VIDEO_SOURCE !== "") {
    // 真片模式：只换输入内容，仍走同一条产品 UI 链；复制到隔离根的唯一名，避免同根两跑撞名。
    fs.copyFileSync(REAL_VIDEO_SOURCE, target);
    return assertFixtureFile(target);
  }
  const x = 10 + ((RUN_SEED + fixtureCounter * 47) % 180);
  const y = 10 + ((RUN_SEED * 5 + fixtureCounter * 61) % 120);
  runFfmpeg([
    "-f", "lavfi", "-i", "testsrc2=s=320x240:d=2:r=15",
    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2",
    "-vf", `drawbox=x=${String(x)}:y=${String(y)}:w=90:h=70:color=white@1:t=fill`,
    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "veryfast",
    "-c:a", "aac", "-shortest", "-y", target,
  ]);
  return assertFixtureFile(target);
}

// ── 网关 API（真 HTTP；建卡/导入用，不是被测末跳）────────────────────────

interface JsonResult {
  status: number;
  body: unknown;
}

async function apiJson(
  method: "GET" | "POST",
  apiPath: string,
  payload?: unknown,
): Promise<JsonResult> {
  const response = await fetch(`${GATEWAY_URL}${apiPath}`, {
    method,
    headers: payload === undefined ? {} : { "content-type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text === "" ? null : JSON.parse(text);
  } catch {
    body = text;
  }
  return { status: response.status, body };
}

/** 真 `POST /api/files/import-external`：隔离根下的 fixture → 工作区；返回工作区相对路径。 */
async function importExternal(absolutePath: string): Promise<string> {
  assertUnderIsolationRoot(absolutePath, "import source");
  const result = await apiJson("POST", "/api/files/import-external", { paths: [absolutePath] });
  expect(result.status, `POST /api/files/import-external (${absolutePath})`).toBe(201);
  const body = asRecord(result.body, "import-external body");
  const imported = body.imported;
  if (!Array.isArray(imported) || imported.length !== 1) {
    throw new Error(`import-external imported shape: ${JSON.stringify(imported)}`);
  }
  return asString(asRecord(imported[0], "imported[0]").path, "imported path");
}

/** 真 `POST /api/canvas/media-node`：资产投影成画布卡；返回 nodeId。 */
async function createMediaNode(assetPath: string, x: number, y: number): Promise<string> {
  const result = await apiJson("POST", "/api/canvas/media-node", {
    assetPath,
    position: { x, y },
  });
  expect(result.status, `POST /api/canvas/media-node (${assetPath})`).toBe(201);
  const body = asRecord(result.body, "media-node body");
  expect(body.reused, "本次 fixture 唯一，媒体卡不应复用旧节点").toBe(false);
  return asString(body.nodeId, "nodeId");
}

async function createMediaCardFromFixture(
  fixtureAbsolutePath: string,
  x: number,
  y: number,
): Promise<{ nodeId: string; relativePath: string }> {
  const relativePath = await importExternal(fixtureAbsolutePath);
  const nodeId = await createMediaNode(relativePath, x, y);
  return { nodeId, relativePath };
}

// ── 请求/响应观察（响应身份匹配：绑定同一个 Request 对象）──────────────

interface ObservedCall {
  request: Request;
  response: PlaywrightResponse;
}

function pathnameOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return "";
  }
}

/** 端点匹配：同源代理（`/canvas-api/api/...`）与直连（`/api/...`）两种基址都认。 */
function matchesEndpoint(url: string, endpointPath: string): boolean {
  const pathname = pathnameOf(url);
  return pathname === endpointPath || pathname === `/canvas-api${endpointPath}`;
}

function nextApiCall(
  page: Page,
  method: "GET" | "POST",
  endpointPath: string,
  timeoutMs: number,
): Promise<ObservedCall> {
  return new Promise<ObservedCall>((resolve, reject) => {
    const timeout = setTimeout(() => {
      page.off("request", onRequest);
      reject(
        new Error(`等 ${method} ${endpointPath} 超时：${String(timeoutMs)}ms 内没有完成该请求`),
      );
    }, timeoutMs);

    const onRequest = (request: Request): void => {
      if (request.method() !== method) return;
      if (!matchesEndpoint(request.url(), endpointPath)) return;
      clearTimeout(timeout);
      page.off("request", onRequest);
      page
        .waitForResponse((response) => response.request() === request, { timeout: timeoutMs })
        .then((response) => resolve({ request, response }))
        .catch((error: unknown) => {
          reject(error instanceof Error ? error : new Error(String(error)));
        });
    };

    page.on("request", onRequest);
  });
}

function nextGpuCall(page: Page, endpointPath: string): Promise<ObservedCall> {
  return nextApiCall(page, "POST", endpointPath, GPU_RESPONSE_TIMEOUT_MS);
}

function postDataJson(request: Request): Record<string, unknown> {
  const raw = request.postData();
  if (raw === null || raw === "") throw new Error("request has no post body");
  return asRecord(JSON.parse(raw) as unknown, "request post body");
}

async function responseJson(response: PlaywrightResponse): Promise<Record<string, unknown>> {
  return asRecord((await response.json()) as unknown, "response body");
}

/** 只数请求、不配响应（负向观察用）。 */
function countApiCalls(page: Page, method: "GET" | "POST", endpointPath: string): () => number {
  let count = 0;
  page.on("request", (request) => {
    if (request.method() === method && matchesEndpoint(request.url(), endpointPath)) count += 1;
  });
  return () => count;
}

// ── 盘上 canvas.json（末跳物证）────────────────────────────────────────

interface DiskNode {
  id: string;
  type?: string;
  parentId?: string;
  data?: Record<string, unknown>;
  positions?: Record<string, unknown>;
}

function readCanvasNodesFromDisk(): DiskNode[] {
  const raw = fs.readFileSync(CANVAS_JSON, "utf8");
  const doc = asRecord(JSON.parse(raw) as unknown, "canvas.json");
  const nodes = doc.nodes;
  if (!Array.isArray(nodes)) throw new Error("canvas.json nodes is not an array");
  return nodes as DiskNode[];
}

/** 轮询用：文件可能正被网关原子替换，读坏一拍不该立刻判红。 */
function tryReadCanvasNodesFromDisk(): DiskNode[] | null {
  try {
    return readCanvasNodesFromDisk();
  } catch {
    return null;
  }
}

function readNodeFromDisk(nodeId: string): DiskNode | undefined {
  return tryReadCanvasNodesFromDisk()?.find((node) => node.id === nodeId);
}

function workspaceFile(relativePath: string): string {
  if (relativePath.trim() === "" || relativePath.includes("..")) {
    throw new Error(`unexpected workspace-relative path: ${JSON.stringify(relativePath)}`);
  }
  return path.join(WORKSPACE_DIR, ...relativePath.split("/"));
}

function nodeCard(page: Page, nodeId: string): Locator {
  if (!/^[A-Za-z0-9_-]+$/.test(nodeId)) {
    throw new Error(`unexpected node id: ${JSON.stringify(nodeId)}`);
  }
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

async function bootCanvas(page: Page): Promise<void> {
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
  await bootWorkspace(page);
}

/** 同根二跑后画布节点会累积，fitView 可能把源卡缩到几十像素宽。
 *
 * 交互前把指针压在卡顶边滚轮放大：d3-zoom 以指针为中心缩放，卡会原地长大。
 * 只放大到可交互宽度为止（过度放大会把卡下半截推出视口，按钮反而点不到）。 */
async function ensureCardInteractive(page: Page, card: Locator): Promise<void> {
  await expect(card).toBeVisible({ timeout: 20_000 });
  const viewport = page.viewportSize() ?? { width: 1280, height: 720 };
  for (let step = 0; step < 12; step += 1) {
    const box = await card.boundingBox();
    if (box === null) throw new Error("拿不到源卡包围盒（未渲染或不可见）");
    if (box.width >= MIN_INTERACTIVE_CARD_WIDTH) return;
    // 指针必须落在视口内；卡若被 fitView 摆到边角，仍以视口内最近点做缩放中心。
    const x = Math.min(Math.max(box.x + box.width / 2, 1), viewport.width - 1);
    const y = Math.min(Math.max(box.y + 12, 1), viewport.height - 1);
    await page.mouse.move(x, y);
    await page.mouse.wheel(0, -180);
    await page.waitForTimeout(80);
  }
}

// ── 产物判据（落盘 / 可解析 / 反缓存 / 画布新卡）──────────────────────

interface MediaProbe {
  codecName: string;
  width: number;
  height: number;
  durationSec: number;
}

function probeMediaFile(file: string, label: string): MediaProbe {
  const result = spawnSync(
    FFPROBE,
    ["-v", "quiet", "-print_format", "json", "-show_streams", "-show_format", file],
    { encoding: "utf8", timeout: 30_000 },
  );
  if (result.status !== 0) {
    throw new Error(
      `${label} ffprobe 失败（exit=${String(result.status)}）：${String(result.stderr)}`,
    );
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(result.stdout) as unknown;
  } catch (error) {
    throw new Error(`${label} ffprobe 输出不是 JSON：${String(error)}`);
  }
  const doc = asRecord(parsed, `${label} ffprobe`);
  const streams = doc.streams;
  if (!Array.isArray(streams)) throw new Error(`${label} ffprobe 没有 streams`);
  const video = streams
    .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
    .find((item) => item.codec_type === "video");
  if (video === undefined) throw new Error(`${label} 没有可解码的视频/图像流`);
  const format =
    typeof doc.format === "object" && doc.format !== null
      ? (doc.format as Record<string, unknown>)
      : {};
  const width = typeof video.width === "number" ? video.width : 0;
  const height = typeof video.height === "number" ? video.height : 0;
  const durationRaw = format.duration ?? video.duration;
  const durationSec =
    typeof durationRaw === "string" || typeof durationRaw === "number"
      ? Number.parseFloat(String(durationRaw))
      : 0;
  return {
    codecName: typeof video.codec_name === "string" ? video.codec_name : "",
    width,
    height,
    durationSec: Number.isFinite(durationSec) ? durationSec : 0,
  };
}

function md5OfFile(file: string): string {
  return crypto.createHash("md5").update(fs.readFileSync(file)).digest("hex");
}

/** GPU 操作前拍一张"目录里已有产物字节"的快照（反缓存牙的基线）。 */
function snapshotMediaEditDigests(): Set<string> {
  const digests = new Set<string>();
  if (!fs.existsSync(MEDIA_EDIT_OUTPUT_DIR)) return digests;
  for (const entry of fs.readdirSync(MEDIA_EDIT_OUTPUT_DIR, { withFileTypes: true })) {
    if (!entry.isFile()) continue;
    digests.add(md5OfFile(path.join(MEDIA_EDIT_OUTPUT_DIR, entry.name)));
  }
  return digests;
}

function expectFreshProduct(file: string, before: Set<string>, label: string): void {
  const digest = md5OfFile(file);
  expect(
    before.has(digest),
    `${label} 的字节与既有产物逐字相同——ComfyUI 很可能直接回了一份缓存产物（假跑通）`,
  ).toBe(false);
}

async function waitForProductFile(relativePath: string, label: string): Promise<string> {
  const absolute = workspaceFile(relativePath);
  assertUnderIsolationRoot(absolute, `${label} product`);
  await expect
    .poll(
      () => {
        try {
          return fs.statSync(absolute).size;
        } catch {
          return 0;
        }
      },
      { timeout: PRODUCT_TIMEOUT_MS, message: `${label} 产物没有落盘：${absolute}` },
    )
    .toBeGreaterThan(0);
  return absolute;
}

function expectImageProduct(file: string, label: string): MediaProbe {
  const probe = probeMediaFile(file, label);
  expect(probe.width, `${label} 宽`).toBeGreaterThan(0);
  expect(probe.height, `${label} 高`).toBeGreaterThan(0);
  return probe;
}

function expectVideoProduct(file: string, label: string): MediaProbe {
  const probe = probeMediaFile(file, label);
  expect(probe.width, `${label} 宽`).toBeGreaterThan(0);
  expect(probe.height, `${label} 高`).toBeGreaterThan(0);
  expect(probe.durationSec, `${label} 时长`).toBeGreaterThan(0);
  return probe;
}

/** 图片编辑族／图片超分的成功体：`{ok:true, path, width, height}`（`_image_edit` 的返回）。 */
interface ImageEditSuccess {
  path: string;
  body: Record<string, unknown>;
}

async function expectImageEditSuccess(
  response: PlaywrightResponse,
  label: string,
): Promise<ImageEditSuccess> {
  expect(response.status(), `${label} 应回 201`).toBe(201);
  const body = await responseJson(response);
  expect(body.ok, `${label} ok`).toBe(true);
  const outputPath = asString(body.path, `${label} path`);
  expect(outputPath.startsWith("output_files/media_edit/"), `${label} 落点`).toBe(true);
  expect(typeof body.width, `${label} width 类型`).toBe("number");
  expect(typeof body.height, `${label} height 类型`).toBe("number");

  const file = await waitForProductFile(outputPath, label);
  const probe = expectImageProduct(file, label);
  // 后端 `_probe_output_size` 用的是同一个随包 ffprobe；两处读数应一致。
  expect(probe.width, `${label} 回体宽与盘上宽`).toBe(body.width);
  expect(probe.height, `${label} 回体高与盘上高`).toBe(body.height);

  return { path: outputPath, body };
}

/** 末跳第三格：canvas.json 里出现指向该产物的新节点；返回 node id。 */
async function waitForCanvasNodeByPath(page: Page, relativePath: string, label: string): Promise<string> {
  await expect
    .poll(
      () => {
        const nodes = tryReadCanvasNodesFromDisk();
        if (nodes === null) return null;
        return nodes.find((node) => node.data?.path === relativePath)?.id ?? null;
      },
      { timeout: NODE_TIMEOUT_MS, message: `${label}：canvas.json 没有 data.path=${relativePath} 的新节点` },
    )
    .not.toBeNull();

  const node = tryReadCanvasNodesFromDisk()?.find((item) => item.data?.path === relativePath);
  if (node === undefined) throw new Error(`${label}：canvas.json 新节点读不到`);
  await expect(nodeCard(page, node.id), `${label}：产物节点卡没有上屏`).toBeVisible({
    timeout: NODE_TIMEOUT_MS,
  });
  return node.id;
}

/** 末跳第四格：卡面那句 `「<label>」跑完了…` + `data-edit-status="done"`。 */
async function expectNoteDone(
  card: Locator,
  testId: string,
  label: string,
  extraText: string,
): Promise<void> {
  const note = card.locator(`[data-testid="${testId}"]`);
  await expect(note, `${label} 的卡面提示没有出现`).toBeVisible({ timeout: NOTE_TIMEOUT_MS });
  await expect(note).toHaveAttribute("data-edit-status", "done", { timeout: NOTE_TIMEOUT_MS });
  await expect(note).toContainText(`「${label}」已经跑完`, { timeout: NOTE_TIMEOUT_MS });
  await expect(note).toContainText(extraText, { timeout: NOTE_TIMEOUT_MS });
}

// ── 框选层：拖一个框（同 gap-canvas-small 的探点法）────────────────────

async function dragRegionBox(page: Page): Promise<void> {
  const surface = page.locator('[data-testid="region-select-surface"]').first();
  await expect(surface).toBeVisible({ timeout: 10_000 });
  const surfaceBox = await surface.boundingBox();
  if (surfaceBox === null) throw new Error("条件未造出：拿不到框选图面的包围盒");

  const candidates: ReadonlyArray<readonly [number, number, number, number]> = [
    [0.15, 0.75, 0.65, 0.35],
    [0.2, 0.7, 0.7, 0.3],
    [0.25, 0.85, 0.75, 0.55],
    [0.3, 0.8, 0.8, 0.4],
    [0.5, 0.5, 0.85, 0.85],
  ];
  const hitSurface = (x: number, y: number): Promise<boolean> =>
    page.evaluate(
      ([px, py]) => {
        const element = document.elementFromPoint(px, py);
        return element !== null && element.closest('[data-testid="region-select-surface"]') !== null;
      },
      [x, y] as const,
    );

  for (const [startRatioX, startRatioY, endRatioX, endRatioY] of candidates) {
    const startX = surfaceBox.x + surfaceBox.width * startRatioX;
    const startY = surfaceBox.y + surfaceBox.height * startRatioY;
    const endX = surfaceBox.x + surfaceBox.width * endRatioX;
    const endY = surfaceBox.y + surfaceBox.height * endRatioY;
    if (!(await hitSurface(startX, startY)) || !(await hitSurface(endX, endY))) continue;
    await page.mouse.move(startX, startY);
    await page.mouse.down();
    await page.mouse.move(endX, endY, { steps: 12 });
    await page.mouse.up();
    await expect(page.locator('[data-testid="region-select-box-0"]')).toBeVisible({ timeout: 5_000 });
    return;
  }
  throw new Error("条件未造出：框选表面被面板/浮层遮挡，5 组候选落点都命中不了 surface");
}

// ── W-081：去背景／图片超分成功支 ──────────────────────────────────────
//
// 坐标：`web/src/nodes/MediaNode.tsx` 的 `handleEdit`（remove-bg/sr 走 `resolveCardEdit`）
// ＋ `web/src/edit/cardEdit.ts` 的 `resolveCardEdit` ＋ `mediaEditApi.ts` 的读体。
// 成功体：`_image_edit` → `{ok, path, width, height}`；副作用：`MediaAssetRecorder.record`
// 入册 + 新节点 + derivation 边（`canvas/media_asset_record.py`）。

test.describe("B1-success · 图片卡小件", () => {
  test("W-081 去背景＋超分：两发 201 ⇒ 产物落盘/可解析/非缓存 ＋ 画布新卡 ＋ 卡面 done", async ({
    page,
  }) => {
    test.setTimeout(30 * 60_000);
    const fixture = createUniqueImage("w081");
    const { nodeId, relativePath } = await createMediaCardFromFixture(fixture, 240, 220);
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await ensureCardInteractive(page, card);
    const noteTestId = "media-node-edit-note";

    // ── 去背景 ────────────────────────────────────────────────────────
    const beforeRemove = snapshotMediaEditDigests();
    const removeCall = nextGpuCall(page, "/api/edit/remove-background");
    await card.locator('[data-testid="media-node-edit-remove-bg"]').click();
    const removed = await removeCall;
    expect(postDataJson(removed.request)).toEqual({
      image_path: relativePath,
      source_node_id: nodeId,
      filename: `remove-bg-${nodeId}`,
    });
    const removeSuccess = await expectImageEditSuccess(removed.response, "去背景");
    expect(
      removeSuccess.path.startsWith(`output_files/media_edit/remove-bg-${nodeId}`),
      "去背景产物名应带本卡 nodeId",
    ).toBe(true);
    await expectNoteDone(card, noteTestId, "去背景", removeSuccess.path);
    const removeNodeId = await waitForCanvasNodeByPath(page, removeSuccess.path, "去背景");
    expect(readNodeFromDisk(removeNodeId)?.type, "去背景产物节点类型").toBe("image");
    const removeFile = workspaceFile(removeSuccess.path);
    expectFreshProduct(removeFile, beforeRemove, "去背景");

    // ── 图片超分（enhance-image，tool_version=professional）─────────────
    const beforeEnhance = snapshotMediaEditDigests();
    const enhanceCall = nextGpuCall(page, "/api/edit/enhance-image");
    await card.locator('[data-testid="media-node-edit-sr"]').click();
    const enhanced = await enhanceCall;
    expect(postDataJson(enhanced.request)).toEqual({
      image_path: relativePath,
      source_node_id: nodeId,
      filename: `sr-${nodeId}`,
      tool_version: "professional",
    });
    const enhanceSuccess = await expectImageEditSuccess(enhanced.response, "超分");
    expect(
      enhanceSuccess.path.startsWith(`output_files/media_edit/sr-${nodeId}`),
      "图片超分产物名应带本卡 nodeId",
    ).toBe(true);
    await expectNoteDone(card, noteTestId, "超分", enhanceSuccess.path);
    const enhanceNodeId = await waitForCanvasNodeByPath(page, enhanceSuccess.path, "超分");
    expect(readNodeFromDisk(enhanceNodeId)?.type, "图片超分产物节点类型").toBe("image");
    const enhanceFile = workspaceFile(enhanceSuccess.path);
    expectFreshProduct(enhanceFile, beforeEnhance, "图片超分");
  });

  // ── W-082：图层拆分成功支 ──────────────────────────────────────────
  //
  // 唯一一条「一次请求 N 个产物 + 建组」：回体四键 `{ok, asset_ids, node_ids, group_id}`；
  // 产物落 `output_files/media_edit/<ComfyUI 自己的文件名>`，画布上是 `node_ids` 那批节点
  // 加一个 `type:"group"` 的组节点（子节点 `parentId=group_id`）。
  test("W-082 图层拆分：201 四键 ⇒ N 份产物落盘 ＋ node_ids 全部上画布 ＋ 组节点/卡面 done", async ({
    page,
  }) => {
    test.setTimeout(30 * 60_000);
    const fixture = createUniqueImage("w082");
    const { nodeId, relativePath } = await createMediaCardFromFixture(fixture, 240, 520);
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await ensureCardInteractive(page, card);

    const beforeLayers = snapshotMediaEditDigests();
    const layerCall = nextGpuCall(page, "/api/edit/layer-decompose");
    await card.locator('[data-testid="media-node-edit-layer-decompose"]').click();
    const layered = await layerCall;

    expect(layered.response.status(), "图层拆分应回 201").toBe(201);
    const body = await responseJson(layered.response);
    expect(body.ok).toBe(true);
    const assetIds = asStringArray(body.asset_ids, "asset_ids");
    const nodeIds = asStringArray(body.node_ids, "node_ids");
    // 前端的 `readLayerDecomposeResult` 要求 `group_id` 是字符串；一个节点时后端会回
    // null——那种结果在卡面上会被判成形状破裂。这里按用户可见语义要求"真的拆开了"。
    expect(assetIds.length, "图层数").toBeGreaterThanOrEqual(2);
    expect(nodeIds.length, "node_ids 数").toBe(assetIds.length);
    const groupId = asString(body.group_id, "group_id");

    expect(postDataJson(layered.request)).toEqual({
      image_path: relativePath,
      prompt: "",
      source_node_id: nodeId,
      filename: `layer-decompose-${nodeId}`,
    });

    await expectNoteDone(card, "media-node-edit-note", "图层拆分", `分离出 ${String(assetIds.length)} 个图层`);

    // 每一个 node_id 都要在盘上、指向一份真落盘的图。
    for (const productNodeId of nodeIds) {
      await expect
        .poll(() => readNodeFromDisk(productNodeId)?.id ?? null, {
          timeout: NODE_TIMEOUT_MS,
          message: `canvas.json 缺少 node_ids 里的 ${productNodeId}`,
        })
        .not.toBeNull();
      const node = readNodeFromDisk(productNodeId);
      if (node === undefined) throw new Error(`图层节点读不到：${productNodeId}`);
      expect(node.type, `图层节点 ${productNodeId} 类型`).toBe("image");
      expect(node.parentId, `图层节点 ${productNodeId} 应挂在组 ${groupId} 下`).toBe(groupId);
      const productPath = asString(node.data?.path, `图层节点 ${productNodeId} data.path`);
      expect(productPath.startsWith("output_files/media_edit/"), "图层产物落点").toBe(true);
      const file = await waitForProductFile(productPath, `图层产物 ${productNodeId}`);
      expectImageProduct(file, `图层产物 ${productNodeId}`);
      expectFreshProduct(file, beforeLayers, `图层产物 ${productNodeId}`);
      await expect(nodeCard(page, productNodeId), `图层卡片 ${productNodeId} 没有上屏`).toBeVisible({
        timeout: NODE_TIMEOUT_MS,
      });
    }

    // 组节点本身也要在画布上（子节点已断言 parentId）。
    await expect
      .poll(() => readNodeFromDisk(groupId)?.type ?? null, {
        timeout: NODE_TIMEOUT_MS,
        message: `canvas.json 缺少 group_id=${groupId} 的组节点`,
      })
      .toBe("group");
  });

  // ── W-084：擦除成功支（重绘不跑）───────────────────────────────────
  //
  // ★ 2026-10-18 e1 缩小清单：**只保留擦除**。重绘 2026-10-17 已测 ≥14 次，用户明令
  //   到此为止；本件不写重绘、不发 `/api/edit/redraw`。
  test("W-084 擦除：框选确认 ⇒ 201 ⇒ 产物落盘/可解析/非缓存 ＋ 画布新卡 ＋ 卡面 done", async ({
    page,
  }) => {
    test.setTimeout(30 * 60_000);
    const fixture = createUniqueImage("w084");
    const { nodeId } = await createMediaCardFromFixture(fixture, 240, 1120);
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await ensureCardInteractive(page, card);

    // ── 擦除 ──────────────────────────────────────────────────────────
    await card.locator('[data-testid="media-node-edit-erase"]').click();
    const eraseOverlay = page.locator('[data-testid="region-select-overlay"]');
    await expect(eraseOverlay).toBeVisible({ timeout: 10_000 });
    await expect(eraseOverlay).toHaveAttribute("data-region-select-kind", "erase");
    await dragRegionBox(page);

    const beforeErase = snapshotMediaEditDigests();
    const eraseCall = nextGpuCall(page, "/api/edit/erase");
    await page.locator('[data-testid="region-select-confirm"]').click();
    const erased = await eraseCall;
    const eraseBody = postDataJson(erased.request);
    expect(asString(eraseBody.image_data_uri, "erase image_data_uri").startsWith("data:image/png")).toBe(
      true,
    );
    expect(Array.isArray(eraseBody.bboxes)).toBe(true);
    expect((eraseBody.bboxes as unknown[]).length).toBeGreaterThanOrEqual(1);
    expect(eraseBody.source_node_id).toBe(nodeId);
    expect(eraseBody.filename).toBe(`erase-${nodeId}`);

    const eraseSuccess = await expectImageEditSuccess(erased.response, "擦除");
    expect(eraseSuccess.path.startsWith(`output_files/media_edit/erase-${nodeId}`), "擦除产物名").toBe(
      true,
    );
    await expectNoteDone(card, "media-node-edit-note", "擦除", eraseSuccess.path);
    const eraseNodeId = await waitForCanvasNodeByPath(page, eraseSuccess.path, "擦除");
    expect(readNodeFromDisk(eraseNodeId)?.type, "擦除产物节点类型").toBe("image");
    expectFreshProduct(workspaceFile(eraseSuccess.path), beforeErase, "擦除");
  });
});

// ── W-087：视频超分成功支 ──────────────────────────────────────────────
//
// 坐标：`MediaNode.tsx` 的 `submitSuperResolution`（开浮层 → 生成 → 按选轨发）＋
// `mediaEditOps.buildSuperResolutionCardBody`（本地轨四格）＋ `media_edit.py` 的
// `super_resolution`（201 in-band `{ok:true,path}`；产物经 `MediaAssetRecorder.record`
// 回画布）。本地轨工作流＝`flashvsr_upscale`，出网靠网关的 `COMFYUI_BASE_URL`。

test.describe("B1-success · 视频卡超分", () => {
  test("W-087 视频超分：开层/取消零 POST → 生成 ⇒ 201 {ok,path} ⇒ 视频产物落盘/可解析 ＋ 画布新卡 ＋ 卡面 done", async ({
    page,
  }) => {
    test.setTimeout(40 * 60_000);
    const fixture = createUniqueVideo("w087");
    const { nodeId, relativePath } = await createMediaCardFromFixture(fixture, 240, 220);
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await ensureCardInteractive(page, card);

    const note = card.locator('[data-testid="media-node-edit-video-note"]');
    const popover = card.locator('[data-testid="media-node-edit-super-resolution-popover"]');
    const openButton = card.locator('[data-testid="media-node-edit-super-resolution"]');

    // 跳 1：点「超分」⇒ 开层（本地轨默认 1080p＋本地轨徽标），不发请求。
    const postsBefore = countApiCalls(page, "POST", "/api/edit/super-resolution");
    await openButton.click();
    await expect(popover).toBeVisible();
    await expect(card.locator('[data-testid="media-node-edit-super-resolution-resolution"]')).toHaveText(
      "1080p",
    );
    await expect(popover).toContainText("本地轨（FlashVSR）");

    // 跳 2：取消 ⇒ 关层（abandon），零 POST。
    await card.locator('[data-testid="media-node-edit-super-resolution-cancel"]').click();
    await expect(popover).toHaveCount(0);
    expect(postsBefore()).toBe(0);

    // 跳 3：再开层 → 生成 ⇒ 真 POST（本地轨四格体）⇒ 201 成功体。
    await openButton.click();
    await expect(popover).toBeVisible();
    const beforeSr = snapshotMediaEditDigests();
    const submitCall = nextGpuCall(page, "/api/edit/super-resolution");
    await card.locator('[data-testid="media-node-edit-super-resolution-submit"]').click();
    const submitted = await submitCall;

    expect(submitted.response.status(), "视频超分应回 201").toBe(201);
    const body = await responseJson(submitted.response);
    expect(body.ok, "视频超分 ok").toBe(true);
    const outputPath = asString(body.path, "super-resolution path");
    expect(outputPath.startsWith("output_files/media_edit/sr-"), "视频超分落点").toBe(true);
    expect(outputPath.startsWith(`output_files/media_edit/sr-${nodeId}`), "产物名带本卡 nodeId").toBe(
      true,
    );
    expect(outputPath.endsWith(".mp4"), "视频超分产物应为 .mp4").toBe(true);

    expect(postDataJson(submitted.request)).toEqual({
      video_path: relativePath,
      resolution: "1080p",
      source_node_id: nodeId,
      filename: `sr-${nodeId}`,
    });

    // 末跳：浮层关、卡面 done、视频文件可解析、画布新视频卡。
    await expect(popover).toHaveCount(0);
    await expect(note).toHaveAttribute("data-edit-status", "done", { timeout: NOTE_TIMEOUT_MS });
    await expect(note).toContainText("「超分」已经跑完", { timeout: NOTE_TIMEOUT_MS });
    await expect(note).toContainText(outputPath, { timeout: NOTE_TIMEOUT_MS });

    const productFile = await waitForProductFile(outputPath, "视频超分");
    expectVideoProduct(productFile, "视频超分");
    expectFreshProduct(productFile, beforeSr, "视频超分");

    const productNodeId = await waitForCanvasNodeByPath(page, outputPath, "视频超分");
    expect(readNodeFromDisk(productNodeId)?.type, "视频超分产物节点类型").toBe("video");
  });
});
