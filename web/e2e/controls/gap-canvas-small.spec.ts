/**
 * 层 2 · 控件全量补测 · B1 路（第十批派单，2026-10-18）
 *
 * 范围（14 行）：
 * - 画布·媒体小件：W-081 去背景/超分、W-082 图层拆分、W-083 扩图、W-084 擦除/重绘、
 *   W-085 音频分离/字幕生成、W-086 ASR 语言下拉、W-087 超分＋浮层确认；
 * - 画布·保存失败横幅：W-126「重新加载」、W-127「稍后处理」（P-440 新文案）；
 * - 画布·资产行/媒体屏：W-135 资产行、W-138 选择文件上传（旧导入入口 P-162 已撤下）；
 * - 画布·卡片参数：W-160 参数 chip、W-161 参数下拉、W-162 参数数字框。
 *
 * ## 覆盖头（2026-10-18 两跑实测后冻结）
 * `本路 14 = 已测 8 + 部分 1 + 阻塞 5 + 未测 0`（2026-10-22：W-138 转已测）
 * - 已测 8：W-085／W-086／W-126／W-127／W-160／W-161／W-162／W-138；
 * - 部分 1（产品红，末跳第三格）：W-135 资产行 —— 媒体卡已上屏、canvas.json 已写，
 *   但菜单不关并显示假警报「媒体卡已经建好…但拉回来的画布里没有它」。根因（实测）：
 *   `/ws` 的 `canvas_updated` 重取先把服务端建好的节点套上，随后
 *   `refreshIfChanged` 的 GET 与手里那份结构指纹相等 ⇒ 回 false ⇒ 调用方误判。
 *   同时伴随一发 `POST /api/canvas` 409（DESTRUCTIVE：页面旧文档缺少服务端新节点）。
 *   断言保持**正确行为**（菜单关），不迁就现状。
 * - ★ P-162（2026-10-22）：W-138 改走「选择文件」后**整条绿**（upload 201 →
 *   media-node 201 → 卡上屏＋canvas.json 已写＋菜单关，2026-10-22 真栈实测）。
 * - 阻塞 5：W-081／W-082／W-083／W-084／W-087 —— 会话/请求体/真失败原话已测
 *   （本地轨打 `COMFYUI_BASE_URL=http://127.0.0.1:6006`，无服务 ⇒ 真 500
 *   「All connection attempts failed」；W-087 是 201 in-band `ok:false`），
 *   **产物落盘那一格**依赖 ComfyUI/GPU（新 5090 留给 R18，本路不碰）⇒ 阻塞。
 *
 * ## 真实环境（e1 口径）
 * - 真 `server.entry.main`（不是 `create_app`）＋ 真 HTTP ＋ 真 SQLite ＋ 真磁盘；
 * - 末跳**不 mock client、不用 `page.route` 造 4xx/5xx 当主证据**；
 * - 写路径全部落在 `E2E_ISOLATION_ROOT` 之下；每条测试自建本次进程唯一的卡/文件
 *   （`RUN_TAG`），同根重跑不依赖上一跑残留，不断言绝对总数。
 *
 * ## 环境变量（runner 侧必须给）
 * - `E2E_BASE_URL=http://localhost:5300`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8960`
 * - `E2E_CANVAS_JSON=%TEMP%/2c-e2e/gap-b1/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=%TEMP%/2c-e2e/gap-b1`
 *
 * ## 定位器口径
 * - React Flow 节点 wrapper：`data-testid="rf__node-<nodeId>"`；
 * - 控件锚：项目自己的 `data-testid`（卡片参数/媒体小件/保存横幅）与
 *   `data-action-ui-id`（加节点菜单、导入入口）。不按文本猜结构。
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  expect,
  test,
  type Browser,
  type Locator,
  type Page,
  type Request,
  type Response,
} from "@playwright/test";

import { bootWorkspace } from "../helpers/realKit";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated B1 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);

/** 本进程唯一标签：卡片 prompt、导入文件名都用它区分（重跑不撞车、不断言绝对总数）。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

test.setTimeout(180_000);

// ── 隔离根断言（e1 硬边界：写路径越界即红）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the B1 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside gap-b1.",
    );
  }
}

assertUnderIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");

// ── 媒体 fixture（真 ffmpeg；只在隔离根下写）────────────────────────────

const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const FFMPEG = path.resolve(SPEC_DIR, "../../../vendor/ffmpeg/ffmpeg.exe");
const FIXTURE_DIR = path.join(ISOLATION_ROOT, "fixtures");
assertUnderIsolationRoot(FIXTURE_DIR, "fixture dir");

function runFfmpeg(args: string[]): void {
  const result = spawnSync(FFMPEG, ["-hide_banner", "-loglevel", "error", ...args], {
    encoding: "utf8",
  });
  if (result.status !== 0) {
    throw new Error(`fixture ffmpeg failed (${String(result.status)}): ${result.stderr}`);
  }
}

/** 用 Windows 自带 zh-CN 语音合成一段真实语音 wav（SAPI 真能识别出非空文本）。 */
function synthesizeSpeech(target: string): void {
  const script = [
    "$ErrorActionPreference = 'Stop'",
    "Add-Type -AssemblyName System.Speech",
    "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer",
    "$zh = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'zh-CN' -and $_.Enabled } | Select-Object -First 1",
    "if ($null -eq $zh) { Write-Error 'no zh-CN voice installed'; exit 2 }",
    "$synth.SelectVoice($zh.VoiceInfo.Name)",
    "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, ([System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen), ([System.Speech.AudioFormat.AudioChannel]::Mono))",
    "$synth.SetOutputToWaveFile($env:B1_TTS_OUT, $fmt)",
    "$synth.Speak('大家好，今天天气很好，我们出去散步。')",
    "$synth.Dispose()",
  ].join("\n");
  const result = spawnSync("powershell", ["-NoProfile", "-NonInteractive", "-Command", script], {
    encoding: "utf8",
    env: { ...process.env, B1_TTS_OUT: target },
  });
  if (result.status !== 0) {
    throw new Error(
      `speech fixture 合成失败（exit=${String(result.status)}）：${result.stderr ?? ""}`,
    );
  }
}

/** 基础 fixture：固定名字，缺了才生成（同隔离根连跑两次时第二跑直接复用）。 */
function ensureBaseFixtures(): { image: string; video: string; speechVideo: string } {
  fs.mkdirSync(FIXTURE_DIR, { recursive: true });
  const image = path.join(FIXTURE_DIR, "b1-image-large.png");
  const video = path.join(FIXTURE_DIR, "b1-video.mp4");
  const speechWav = path.join(FIXTURE_DIR, "b1-speech.wav");
  const speechVideo = path.join(FIXTURE_DIR, "b1-speech-video.mp4");

  if (!fs.existsSync(image)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "testsrc2=s=640x480:d=1:r=1",
      "-frames:v", "1", "-y", image,
    ]);
  }
  if (!fs.existsSync(video)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=2:r=15",
      "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2",
      "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac", "-shortest", "-y", video,
    ]);
  }
  if (!fs.existsSync(speechWav)) synthesizeSpeech(speechWav);
  if (!fs.existsSync(speechVideo)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "color=c=green:s=320x240:d=4:r=15",
      "-i", speechWav,
      "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac", "-shortest", "-y", speechVideo,
    ]);
  }
  for (const file of [image, video, speechVideo]) {
    assertUnderIsolationRoot(file, `fixture ${path.basename(file)}`);
    if (!fs.existsSync(file) || fs.statSync(file).size === 0) {
      throw new Error(`fixture missing or empty: ${file}`);
    }
  }
  return { image, video, speechVideo };
}

let baseFixtures: { image: string; video: string; speechVideo: string };
let fixtureCounter = 0;

test.beforeAll(() => {
  baseFixtures = ensureBaseFixtures();
});

/** 每次导入都用本次进程唯一的文件名（重跑不撞、不依赖上一跑残留）。 */
function uniqueFixtureCopy(source: string, suffix: string): string {
  fixtureCounter += 1;
  const extension = path.extname(source);
  const target = path.join(
    FIXTURE_DIR,
    `b1-${RUN_TAG}-${String(fixtureCounter)}-${suffix}${extension}`,
  );
  assertUnderIsolationRoot(target, "unique fixture copy");
  fs.copyFileSync(source, target);
  return target;
}

function workspaceFile(relativePath: string): string {
  return path.join(WORKSPACE_DIR, ...relativePath.split("/"));
}

// ── 网关 API（真 HTTP；fixture 建卡/导入用，不是被测末跳）─────────────────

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

/** 造一张生成任务卡（真 `POST /api/canvas/generation-task`），返回 nodeId。 */
async function createGenerationTaskCard(options: {
  nodeType: "image" | "video";
  modelId: string;
  x: number;
  y: number;
}): Promise<string> {
  const result = await apiJson("POST", "/api/canvas/generation-task", {
    nodeType: options.nodeType,
    modelId: options.modelId,
    position: { x: options.x, y: options.y },
    prompt: `b1-${RUN_TAG}`,
  });
  expect(result.status, `POST /api/canvas/generation-task (${options.modelId})`).toBe(201);
  return asString(asRecord(result.body, "generation-task body").nodeId, "nodeId");
}

/** 媒体资产行（`GET /api/assets`，按路径精确匹配）。 */
interface AssetRow {
  id: string;
  path: string;
  type: string;
}

async function findAssetByPath(assetPath: string): Promise<AssetRow> {
  const result = await apiJson("GET", "/api/assets");
  expect(result.status, "GET /api/assets").toBe(200);
  const rows = asRecord(result.body, "assets body").assets;
  if (!Array.isArray(rows)) throw new Error("assets body.assets is not an array");
  for (const row of rows) {
    if (typeof row !== "object" || row === null) continue;
    const record = row as Record<string, unknown>;
    if (record.path === assetPath) {
      return {
        id: asString(record.id, "asset.id"),
        path: assetPath,
        type: asString(record.type, "asset.type"),
      };
    }
  }
  throw new Error(`asset not found: ${assetPath}`);
}

/** 把一个已入 vault 的资产投影成画布卡（真 `POST /api/canvas/media-node`）。 */
async function createMediaNode(assetPath: string, x: number, y: number): Promise<string> {
  const result = await apiJson("POST", "/api/canvas/media-node", {
    assetPath,
    position: { x, y },
  });
  expect(result.status, `POST /api/canvas/media-node (${assetPath})`).toBe(201);
  return asString(asRecord(result.body, "media-node body").nodeId, "nodeId");
}

/** 通过真 `POST /api/files/import-external` 把隔离根下的文件带进工作区；返回工作区相对路径。 */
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

/** 导入一份本次唯一的 fixture 并建成媒体卡。 */
async function createMediaCardFromFixture(
  source: string,
  suffix: string,
  x: number,
  y: number,
): Promise<{ nodeId: string; relativePath: string }> {
  const sourcePath = uniqueFixtureCopy(source, suffix);
  const relativePath = await importExternal(sourcePath);
  const nodeId = await createMediaNode(relativePath, x, y);
  return { nodeId, relativePath };
}

// ── 请求/响应观察（响应身份匹配：绑定同一个 Request 对象）──────────────

interface ObservedCall {
  request: Request;
  response: Response;
}

const CALL_TIMEOUT_MS = 60_000;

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
): Promise<ObservedCall> {
  return new Promise<ObservedCall>((resolve, reject) => {
    const timeout = setTimeout(() => {
      page.off("request", onRequest);
      reject(
        new Error(`等 ${method} ${endpointPath} 超时：${String(CALL_TIMEOUT_MS)}ms 内没有发出该请求`),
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

function postDataJson(request: Request): Record<string, unknown> {
  const raw = request.postData();
  if (raw === null || raw === "") throw new Error("request has no post body");
  return asRecord(JSON.parse(raw) as unknown, "request post body");
}

async function responseJson(response: Response): Promise<Record<string, unknown>> {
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

function readNodeFromDisk(nodeId: string): DiskNode | undefined {
  return readCanvasNodesFromDisk().find((node) => node.id === nodeId);
}

// ── 页面小件 ─────────────────────────────────────────────────────────

function nodeCard(page: Page, nodeId: string) {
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

/** 2026-10-30 起参数/编辑/提示词控件迁入详情窗；卡面只留入口。 */
async function openMediaDetail(page: Page, card: Locator): Promise<Locator> {
  await card.locator('[data-testid="media-node-detail-open"]').click();
  const dialog = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(dialog).toBeVisible();
  return dialog;
}

/** 点空白处开「加节点」菜单（先找不与任何已有卡相交的空点；同 realKit 的探点法）。 */
async function openAddNodeMenu(page: Page): Promise<void> {
  const boxes: { x: number; y: number; width: number; height: number }[] = [];
  for (const card of await page.locator('[data-testid^="rf__node-"]').all()) {
    const box = await card.boundingBox();
    if (box !== null) boxes.push(box);
  }
  const overlaps = (x: number, y: number): boolean =>
    boxes.some(
      (b) => x >= b.x - 30 && x <= b.x + b.width + 30 && y >= b.y - 30 && y <= b.y + b.height + 30,
    );
  let spot = { x: 500, y: 450 };
  outer: for (let y = 160; y <= 680; y += 90) {
    for (let x = 260; x <= 1180; x += 90) {
      if (!overlaps(x, y)) {
        spot = { x, y };
        break outer;
      }
    }
  }
  await page.mouse.dblclick(spot.x, spot.y);
  await page.locator('[data-action-ui-id="canvas.add-node-menu"]').waitFor();
}

// ── W-160 / W-161：卡片参数 chip ＋ 下拉 ────────────────────────────────
//
// 坐标：`web/src/canvas/CardParamsControl.tsx`（chip :157-168／下拉 :199-214）。
// 判据：`cardParams.ts` 的 `resolveCardParams`；写回 `nodeDataWrite` → 80ms 防抖
// → `POST /api/canvas` → 盘上 canvas.json 的 `data.params`。

test.describe("B1 · 卡片参数", () => {
  test("W-160 参数区：详情窗开 ⇒ canvas-card-params 可见；关 ⇒ 卸下；再开 ⇒ 再出现", async ({ page }) => {
    // 夹具：h3_t2v 视频任务卡（参数区只画在参数表里有、且卡类型匹配的任务卡上）。
    const nodeId = await createGenerationTaskCard({
      nodeType: "video",
      modelId: "h3_t2v",
      x: 240,
      y: 220,
    });
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });

    // 卡面不再挂参数区（2026-10-30 起宿主是详情窗）。
    await expect(card.locator('[data-testid="canvas-card-params"]')).toHaveCount(0);

    // 跳 1：开详情窗 ⇒ 参数平铺区可见（现锚没有 -chip）。
    const detail = await openMediaDetail(page, card);
    const params = detail.locator('[data-testid="canvas-card-params"]');
    await expect(params).toBeVisible();
    await expect(detail.locator('[data-testid="canvas-card-params-aspect-ratio"]')).toBeVisible();

    // 跳 2：关窗 ⇒ 参数区随宿主卸下，卡面仍没有。
    await detail.locator('[data-testid="media-node-detail-close"]').click();
    await expect(page.locator('[data-testid="media-node-detail-dialog"]')).toHaveCount(0);
    await expect(card.locator('[data-testid="canvas-card-params"]')).toHaveCount(0);

    // 跳 3：再开 ⇒ 参数区再出现（入口仍可用）。
    const reopened = await openMediaDetail(page, card);
    await expect(reopened.locator('[data-testid="canvas-card-params"]')).toBeVisible();
  });

  test("W-161 参数下拉：改成 9:16 ⇒ data.params 写 manifest 名 ＋ canvas.json 已写", async ({
    page,
  }) => {
    const nodeId = await createGenerationTaskCard({
      nodeType: "video",
      modelId: "h3_t2v",
      x: 240,
      y: 520,
    });
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });

    // 2026-10-30 起参数区在详情窗内，且枚举是分段按钮（不是旧 `<select>`）。
    const detail = await openMediaDetail(page, card);
    await expect(detail.locator('[data-testid="canvas-card-params"]')).toBeVisible();
    const aspect = detail.locator('[data-testid="canvas-card-params-aspect-ratio"]');
    await expect(aspect).toBeVisible();
    await expect(aspect.locator('[aria-pressed="true"]')).toHaveAttribute(
      "data-param-value",
      "16:9 (Widescreen)",
    );

    // 跳 1：点 9:16 ⇒ 组件把 manifest 名写回节点 data（`aspect_ratio`）。
    await aspect.locator('[data-param-value="9:16 (Portrait Widescreen)"]').click();
    await expect(aspect.locator('[aria-pressed="true"]')).toHaveAttribute(
      "data-param-value",
      "9:16 (Portrait Widescreen)",
    );
    await expect(aspect.locator('[data-param-value="16:9 (Widescreen)"]')).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    // 末跳：80ms 防抖保存之后，盘上 canvas.json 里出现 `data.params.aspect_ratio`
    // （整串，不是卡面标签），旧键约定 `115.aspect_ratio` 被清掉。
    await expect
      .poll(
        () => {
          const node = readNodeFromDisk(nodeId);
          const params = node?.data?.params;
          if (typeof params !== "object" || params === null) return null;
          return (params as Record<string, unknown>).aspect_ratio ?? null;
        },
        { timeout: 15_000, message: "canvas.json data.params.aspect_ratio 未落盘" },
      )
      .toBe("9:16 (Portrait Widescreen)");

    const node = readNodeFromDisk(nodeId);
    const params = asRecord(node?.data?.params, "data.params");
    expect(params.aspect_ratio).toBe("9:16 (Portrait Widescreen)");
    expect(Object.prototype.hasOwnProperty.call(params, "115.aspect_ratio")).toBe(false);
  });

  test("W-162 参数数字框：合法值落盘 / 空串删键 / 越界不写（草稿失焦回退）", async ({
    page,
  }) => {
    const nodeId = await createGenerationTaskCard({
      nodeType: "image",
      modelId: "qwen_image_layered",
      x: 240,
      y: 820,
    });
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    await expect(detail.locator('[data-testid="canvas-card-params"]')).toBeVisible();

    const input = detail.locator('[data-testid="canvas-card-params-layers"]');
    await expect(input).toBeVisible();
    await expect(input).toHaveValue("2");

    const diskLayers = (): unknown => {
      const node = readNodeFromDisk(nodeId);
      const params = node?.data?.params;
      if (typeof params !== "object" || params === null) return undefined;
      return (params as Record<string, unknown>).layers;
    };

    // 跳 1：合法值 5 ⇒ 写回并落盘。
    await input.fill("5");
    await expect.poll(diskLayers, { timeout: 15_000 }).toBe("5");

    // 跳 2：空串 ⇒ 删键（不是注入 ""）。
    await input.fill("");
    await expect.poll(() => diskLayers(), { timeout: 15_000 }).toBeUndefined();

    // 跳 3：越界值（> max 16384）⇒ 不写；草稿失焦回到最近一次真正写下的值（缺省 2）。
    const before = readCanvasNodesFromDisk().length;
    await input.fill("99999");
    await input.blur();
    await expect(input).toHaveValue("2");
    // 盘上仍是"键已删"的那一份（越界值一路没写回）。
    await expect.poll(() => diskLayers(), { timeout: 5_000 }).toBeUndefined();
    expect(readCanvasNodesFromDisk().length).toBe(before);
  });
});

// ── W-135 / W-138：资产行与媒体屏入口 ─────────────────────────────────────
//
// 坐标：`web/src/upload/MediaAssetPicker.tsx` 的资产行（`onPick`）与
// 「选择文件」按钮（`asset-picker.upload.pick`）＋ `web/src/canvas/AddNodeMenu.tsx`。
// ★ P-162（2026-10-22）：两块导入入口（`media-import-external` / `media-import-url`）
// 已从渲染树撤下；W-138 改走「选择文件」。
// 末跳：媒体卡上屏 ＋ canvas.json 已写 ＋ 菜单关。

test.describe("B1 · 资产行与媒体屏入口", () => {
  test("W-135 资产行：点清单一行 ⇒ POST media-node 201 ⇒ 卡上屏＋canvas.json 已写＋菜单关", async ({
    page,
  }) => {
    // 夹具：先经真 import-external 把一个本次唯一的图片带进工作区（资产行才有东西可列）。
    const sourcePath = uniqueFixtureCopy(baseFixtures.image, "asset-row");
    const relativePath = await importExternal(sourcePath);
    await bootCanvas(page);

    await openAddNodeMenu(page);
    const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
    await expect(menu).toBeVisible();

    // 跳 1：点「图片」⇒ 菜单切到媒体清单，真 GET /api/assets 把行列出来。
    const assetsCall = nextApiCall(page, "GET", "/api/assets");
    await page.locator('[data-action-ui-id="canvas.menu-add-image"]').click();
    const assetsResponse = await assetsCall;
    expect(assetsResponse.response.status()).toBe(200);
    const assetsBody = await responseJson(assetsResponse.response);
    expect(Array.isArray(assetsBody.assets)).toBe(true);

    // 跳 2：点本次唯一那一行（行内容就是资产名＋工作区相对路径）。
    const row = menu.getByRole("button").filter({ hasText: relativePath }).first();
    await expect(row).toBeVisible({ timeout: 15_000 });

    const createCall = nextApiCall(page, "POST", "/api/canvas/media-node");
    await row.click();
    const created = await createCall;
    expect(created.response.status()).toBe(201);
    const createdBody = await responseJson(created.response);
    const nodeId = asString(createdBody.nodeId, "media-node nodeId");
    expect(createdBody.reused).toBe(false);
    expect(createdBody.assetType).toBe("image");

    // 请求体身份：这一发点的正是这一行（不是别的资产）。
    expect(postDataJson(created.request)).toEqual({
      assetPath: relativePath,
      position: expect.any(Object),
    });

    // 末跳（前两格）：卡上屏、盘上 canvas.json 已写。
    await expect(nodeCard(page, nodeId)).toBeVisible({ timeout: 20_000 });
    await expect
      .poll(
        () => {
          const node = readNodeFromDisk(nodeId);
          return typeof node?.data?.path === "string" ? node.data.path : null;
        },
        { timeout: 15_000, message: "canvas.json 没有这张媒体卡的 data.path" },
      )
      .toBe(relativePath);

    // 末跳（第三格）：菜单关。★ 2026-10-18 实测产品红：媒体卡已在盘上、也上屏了，
    // 但 `/ws` 的 `canvas_updated` 重取先把新节点套上，随后 `refreshIfChanged`
    // 的 GET 与手里那份结构指纹相等 ⇒ 回 false ⇒ 调用方误判"拉回来的画布里没有它"，
    // 菜单停在 `creating` 并显示假警报。断言保持正确行为（不迁就现状）。
    await expect(menu).toHaveCount(0, { timeout: 20_000 });
  });

  test("W-138 媒体屏只留「选择文件」：旧导入入口撤下；选文件 ⇒ upload 201 ⇒ media-node 201 ⇒ 卡成卡＋canvas.json 已写", async ({
    page,
  }) => {
    const sourcePath = uniqueFixtureCopy(baseFixtures.image, "upload-only");
    await bootCanvas(page);

    await openAddNodeMenu(page);
    const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
    await page.locator('[data-action-ui-id="canvas.menu-add-image"]').click();
    await expect(menu).toBeVisible();

    // ★ P-162：两块旧导入入口与导入表单不在（不是禁用）；剩下的入口是「选择文件」。
    await expect(page.locator('[data-action-ui-id="media-import-external"]')).toHaveCount(0);
    await expect(page.locator('[data-action-ui-id="media-import-url"]')).toHaveCount(0);
    await expect(menu.locator("textarea")).toHaveCount(0);
    const pickButton = page.locator('[data-action-ui-id="asset-picker.upload.pick"]');
    await expect(pickButton).toBeVisible();

    // 跳 1：选一个本地文件 ⇒ 真 POST /api/upload（201）。
    const uploadCall = nextApiCall(page, "POST", "/api/upload");
    const createCall = nextApiCall(page, "POST", "/api/canvas/media-node");
    const chooserPromise = page.waitForEvent("filechooser");
    await pickButton.click();
    const chooser = await chooserPromise;
    await chooser.setFiles(sourcePath);
    const uploaded = await uploadCall;
    expect(uploaded.response.status()).toBe(201);
    const uploadedBody = await responseJson(uploaded.response);
    const relativePath = asString(uploadedBody.relative, "upload relative");

    // 跳 2：以落盘相对路径建媒体卡（201），请求体身份就是这一份文件。
    const created = await createCall;
    expect(created.response.status()).toBe(201);
    const createdBody = await responseJson(created.response);
    const nodeId = asString(createdBody.nodeId, "media-node nodeId");
    expect(postDataJson(created.request)).toEqual({
      assetPath: relativePath,
      position: expect.any(Object),
    });

    // 末跳（前两格）：文件真落工作区、卡上屏、canvas.json 已写。
    const landing = workspaceFile(relativePath);
    expect(fs.existsSync(landing), `上传后的文件落盘：${landing}`).toBe(true);
    expect(fs.statSync(landing).size).toBeGreaterThan(0);
    await expect(nodeCard(page, nodeId)).toBeVisible({ timeout: 20_000 });
    await expect
      .poll(
        () => {
          const node = readNodeFromDisk(nodeId);
          return typeof node?.data?.path === "string" ? node.data.path : null;
        },
        { timeout: 15_000, message: "canvas.json 没有这张媒体卡的 data.path" },
      )
      .toBe(relativePath);

    // 末跳（第三格）：菜单关。断言保持正确行为。
    await expect(menu).toHaveCount(0, { timeout: 20_000 });
  });
});

// ── W-126 / W-127：保存失败横幅 ─────────────────────────────────────────
//
// 坐标：`web/src/canvas/CanvasView.tsx` 的 `canvas-save-error` 横幅（P-440：
// 冲突文案「服务器上有新的修改…」；收起钮「稍后处理」）。
// 冲突是**真冲突**：两个独立浏览器 context 持同一张版本凭证，A 先保存换版 ⇒ B 的
// 整份保存被服务端真拒 409 `CANVAS_STALE_VERSION_REJECTED`（不用 `page.route`）。

async function createTextNode(content: string, position: { x: number; y: number }): Promise<string> {
  // 写侧只收 JS 整数（`app.py` 的 `_is_js_integer`）：拖过的位置是浮点，这里取整再发。
  const rounded = { x: Math.round(position.x), y: Math.round(position.y) };
  const result = await apiJson("POST", "/api/canvas/text-node", { content, position: rounded });
  expect(result.status, "POST /api/canvas/text-node").toBe(201);
  return asString(asRecord(result.body, "text-node body").nodeId, "nodeId");
}

function nodePositionOnDisk(nodeId: string): { x: number; y: number } | null {
  const node = readNodeFromDisk(nodeId);
  const positions = node?.positions;
  if (typeof positions !== "object" || positions === null) return null;
  const workflow = (positions as Record<string, unknown>).workflow;
  if (typeof workflow !== "object" || workflow === null) return null;
  const point = workflow as Record<string, unknown>;
  if (typeof point.x !== "number" || typeof point.y !== "number") return null;
  return { x: point.x, y: point.y };
}

async function requireBox(page: Page, nodeId: string): Promise<{ x: number; y: number; width: number; height: number }> {
  const box = await nodeCard(page, nodeId).boundingBox();
  if (box === null) throw new Error(`拿不到节点 ${nodeId} 的包围盒（未渲染或不可见）`);
  return box;
}

/** 从卡中心按下，位移 (60,40) 屏幕像素后松手（同 canvas-two-writers 的探针结论）。 */
async function dragNode(page: Page, nodeId: string): Promise<void> {
  const node = nodeCard(page, nodeId);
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
    throw new Error(`拖卡前置失败：节点 ${nodeId} 的中心 (${String(startX)}, ${String(startY)}) 不在视口内`);
  }
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + 60, startY + 40, { steps: 12 });
  await page.mouse.up();
}

async function openContext(browser: Browser): Promise<{ context: Awaited<ReturnType<Browser["newContext"]>>; page: Page }> {
  const context = await browser.newContext({
    baseURL: BASE_URL,
    viewport: { width: 1280, height: 720 },
  });
  const page = await context.newPage();
  await bootCanvas(page);
  return { context, page };
}

interface ConflictSetup {
  contextA: Awaited<ReturnType<Browser["newContext"]>>;
  contextB: Awaited<ReturnType<Browser["newContext"]>>;
  pageA: Page;
  pageB: Page;
  nodeA: string;
  nodeB: string;
  versionAfterA: string;
  boxBBaseline: { x: number; y: number; width: number; height: number };
  positionBBaseline: { x: number; y: number } | null;
  banner: Locator;
}

/** 造一次**真** 409 冲突：两 context 同版载入 → A 拖卡保存 201 → B 拖卡被拒 409。 */
async function setupStaleConflict(browser: Browser): Promise<ConflictSetup> {
  const maxX = readCanvasNodesFromDisk().reduce((max, node) => {
    const point = nodePositionOnDisk(node.id);
    return point === null ? max : Math.max(max, point.x);
  }, 0);
  const nodeA = await createTextNode(`b1-${RUN_TAG}-A`, { x: maxX + 1600, y: 200 });
  const nodeB = await createTextNode(`b1-${RUN_TAG}-B`, { x: maxX + 1600, y: 800 });

  const a = await openContext(browser);
  const b = await openContext(browser);
  await expect(nodeCard(a.page, nodeA)).toBeVisible({ timeout: 20_000 });
  await expect(nodeCard(b.page, nodeB)).toBeVisible({ timeout: 20_000 });

  const boxBBaseline = await requireBox(b.page, nodeB);
  const positionBBaseline = nodePositionOnDisk(nodeB);

  // A 的写：真 UI → 真网关 ⇒ 201，服务端换发新版本凭证。
  const saveA = nextApiCall(a.page, "POST", "/api/canvas");
  await dragNode(a.page, nodeA);
  const savedA = await saveA;
  expect(savedA.response.status()).toBe(201);
  const versionAfterA = savedA.response.headers()["x-stardust-canvas-version"] ?? "";
  expect(versionAfterA).not.toBe("");

  // B 仍持旧凭证：同样真 UI → 真网关 ⇒ 409。
  const saveB = nextApiCall(b.page, "POST", "/api/canvas");
  await dragNode(b.page, nodeB);
  const savedB = await saveB;
  expect(savedB.response.status()).toBe(409);
  const staleBody = await responseJson(savedB.response);
  expect(staleBody.code).toBe("CANVAS_STALE_VERSION_REJECTED");

  const banner = b.page.locator('[data-testid="canvas-save-error"]');
  await expect(banner).toBeVisible({ timeout: 10_000 });
  await expect(banner).toContainText("服务器上有新的修改");

  return {
    contextA: a.context,
    contextB: b.context,
    pageA: a.page,
    pageB: b.page,
    nodeA,
    nodeB,
    versionAfterA,
    boxBBaseline,
    positionBBaseline,
    banner,
  };
}

test.describe("B1 · 保存失败横幅", () => {
  test("W-126「重新加载」：真 409 ⇒ 点钮 ⇒ 真 GET 200 换新凭证、横幅消失、本地未存改动丢失", async ({
    browser,
  }) => {
    const setup = await setupStaleConflict(browser);
    try {
      const reloadButton = setup.banner.getByRole("button", { name: "重新加载" });
      await expect(reloadButton).toBeVisible();
      // 重载前 B 卡在屏幕上的位置＝本地未存改动那一份（重载后应当丢掉它）。
      const boxBAfterDrag = await requireBox(setup.pageB, setup.nodeB);

      const reloadCall = nextApiCall(setup.pageB, "GET", "/api/canvas");
      await reloadButton.click();
      const reloaded = await reloadCall;
      expect(reloaded.response.status()).toBe(200);
      // 重对齐到 A 保存后换发的那张凭证（不是旧那张）。
      expect(reloaded.response.headers()["x-stardust-canvas-version"]).toBe(setup.versionAfterA);
      await expect(setup.banner).toHaveCount(0);

      // 本地未存改动丢失：B 窗里那张卡回到盘上（A 保存后）的位置。
      // 容差 30px：重载会按新节点集重跑 fitView，屏幕坐标整体可能挪十几像素；
      // 判据是"明显更接近基线、明显远离拖动后的位置"（拖动位移 60px）。
      await expect
        .poll(
          async () => {
            const box = await nodeCard(setup.pageB, setup.nodeB).boundingBox();
            if (box === null) return Number.NaN;
            return Math.abs(box.x - setup.boxBBaseline.x) + Math.abs(box.y - setup.boxBBaseline.y);
          },
          { timeout: 10_000, message: "重新加载后 B 的本地改动没有回退到盘上位置" },
        )
        .toBeLessThan(30);
      const boxAfterReload = await requireBox(setup.pageB, setup.nodeB);
      const distanceToBaseline =
        Math.abs(boxAfterReload.x - setup.boxBBaseline.x) +
        Math.abs(boxAfterReload.y - setup.boxBBaseline.y);
      const distanceToDragged =
        Math.abs(boxAfterReload.x - boxBAfterDrag.x) +
        Math.abs(boxAfterReload.y - boxBAfterDrag.y);
      expect(distanceToDragged).toBeGreaterThan(distanceToBaseline * 2);
      expect(nodePositionOnDisk(setup.nodeB)).toEqual(setup.positionBBaseline);
    } finally {
      await setup.contextA.close();
      await setup.contextB.close();
    }
  });

  test("W-127「稍后处理」：横幅收起＋未保存标记常驻；不重试不重载；队列封存零 POST", async ({
    browser,
  }) => {
    const setup = await setupStaleConflict(browser);
    try {
      const dismissButton = setup.banner.getByRole("button", { name: "稍后处理" });
      await expect(dismissButton).toBeVisible();

      // 记下 B 拖动后的屏幕位置（本地未存改动）。
      const draggedBox = await requireBox(setup.pageB, setup.nodeB);
      const getCount = countApiCalls(setup.pageB, "GET", "/api/canvas");
      const postCount = countApiCalls(setup.pageB, "POST", "/api/canvas");

      await dismissButton.click();
      await expect(setup.banner).toHaveCount(0);
      // P-440：收起横幅不等于冲突解决——常驻「未保存」标记必须还在。
      await expect(setup.pageB.locator('[data-testid="canvas-unsaved-indicator"]')).toBeVisible();

      // 负向观察窗：点「稍后处理」不应触发任何重试/重载。
      await setup.pageB.waitForTimeout(1_200);
      expect(getCount(), "「稍后处理」触发了 GET /api/canvas（重载）").toBe(0);
      expect(postCount(), "「稍后处理」触发了 POST /api/canvas（重试）").toBe(0);

      // 本地改动仍在屏上（不是被重载盖掉）。
      const boxAfter = await requireBox(setup.pageB, setup.nodeB);
      expect(Math.abs(boxAfter.x - draggedBox.x) + Math.abs(boxAfter.y - draggedBox.y)).toBeLessThan(2);

      // P-440：冲突后队列封存——再拖一次也不许把旧文档自动发出去（零 POST）；
      // 未保存标记仍在，用户唯一出口仍是「重新加载」。
      await dragNode(setup.pageB, setup.nodeB);
      await setup.pageB.waitForTimeout(1_200);
      expect(postCount(), "封存期间再拖仍触发了 POST /api/canvas").toBe(0);
      await expect(setup.banner).toHaveCount(0);
      await expect(setup.pageB.locator('[data-testid="canvas-unsaved-indicator"]')).toBeVisible();
    } finally {
      await setup.contextA.close();
      await setup.contextB.close();
    }
  });
});

// ── 媒体小件公共件 ─────────────────────────────────────────────────────

const MEDIA_EDIT_OUTPUT_DIR = path.join(WORKSPACE_DIR, "output_files", "media_edit");

/** 框选层上拖一个框（探落点 → 命中 surface 才拖；同 redraw-seam 的验证树结论）。 */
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

// ── W-085 / W-086 / W-087：视频卡媒体小件 ───────────────────────────────
//
// 坐标：`web/src/nodes/MediaNode.tsx`（视频块 :1341-1410；ASR 语言 :1365-1380；
// 超分浮层 :1346-1364/1400-1408）＋ `web/src/edit/mediaEditOps.ts`。
// 成功支依赖本地 ASR worker（随包外置的 asr_local 组件）＋ 本地 ffmpeg（音频分离）。
// 超分的产物支依赖 ComfyUI/云（本路不碰新 5090）⇒ 只测到真实失败面并记阻塞。

test.describe("B1 · 视频卡媒体小件", () => {
  test("W-085 音频分离／字幕生成：真 ffmpeg 产 mp3 ＋ 本地 ASR 产 SRT（落盘）", async ({
    page,
  }) => {
    const { nodeId, relativePath } = await createMediaCardFromFixture(
      baseFixtures.speechVideo,
      "w085-video",
      240,
      220,
    );
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    const note = detail.locator('[data-testid="media-node-edit-video-note"]');

    // ── 跳 1：音频分离 ⇒ POST /api/edit/extract-audio ⇒ 201 ok:true ─────
    const extractCall = nextApiCall(page, "POST", "/api/edit/extract-audio");
    await detail.locator('[data-testid="media-node-edit-extract-audio"]').click();
    const extracted = await extractCall;
    expect(extracted.response.status()).toBe(201);
    const extractBody = await responseJson(extracted.response);
    expect(extractBody.ok).toBe(true);
    const audioPath = asString(extractBody.path, "extract-audio path");
    expect(audioPath.startsWith("output_files/media_edit/")).toBe(true);
    expect(postDataJson(extracted.request)).toMatchObject({
      video_path: relativePath,
      source_node_id: nodeId,
      filename: `${path.basename(relativePath, path.extname(relativePath))}-audio`,
    });
    const audioFile = workspaceFile(audioPath);
    expect(fs.existsSync(audioFile), `音频产物落盘：${audioFile}`).toBe(true);
    expect(fs.statSync(audioFile).size).toBeGreaterThan(0);
    await expect(note).toHaveAttribute("data-edit-status", "done");
    await expect(note).toContainText(audioPath);

    // ── 跳 2：字幕生成（中文 ⇒ mediakit 支）⇒ 201 ok:true ⇒ SRT 落盘 ──
    await detail.locator('[data-testid="media-node-edit-asr-language"]').selectOption("zh");
    const asrCall = nextApiCall(page, "POST", "/api/edit/asr-mediakit");
    await detail.locator('[data-testid="media-node-edit-asr"]').click();
    const asr = await asrCall;
    expect(asr.response.status()).toBe(201);
    const asrBody = await responseJson(asr.response);
    expect(asrBody.ok).toBe(true);
    const srtPath = asString(asrBody.path, "asr path");
    expect(postDataJson(asr.request)).toMatchObject({
      video_path: relativePath,
      source_node_id: nodeId,
      filename: `asr-${nodeId}`,
      language: "zh",
    });
    const srtFile = workspaceFile(srtPath);
    expect(fs.existsSync(srtFile), `字幕产物落盘：${srtFile}`).toBe(true);
    const srtText = fs.readFileSync(srtFile, "utf8");
    expect(srtText.length).toBeGreaterThan(0);
    expect(srtText).toContain("-->");
    await expect(note).toHaveAttribute("data-edit-status", "done");
    await expect(note).toContainText(srtPath);
  });

  test("W-086 ASR 语言下拉：选「其他」⇒ 下一发走 whisper（体无 language）；选「中文」⇒ mediakit language=zh", async ({
    page,
  }) => {
    const { nodeId, relativePath } = await createMediaCardFromFixture(
      baseFixtures.speechVideo,
      "w086-video",
      240,
      520,
    );
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    const languageSelect = detail.locator('[data-testid="media-node-edit-asr-language"]');
    // 依据：P-51 `8f3646c7` 把本地轨 ASR 缺省改为跟随 `ASR_SAPI_CULTURE`；
    // `mediaEditOps.ts` 的 `DEFAULT_ASR_LANGUAGE` 明写 UI 缺省随之为 `auto`。
    await expect(languageSelect).toHaveValue("auto");

    // 跳 1：语言选「其他」⇒ 字幕生成这一发打 whisper（体里没有 language 键）。
    await languageSelect.selectOption("other");
    const whisperCall = nextApiCall(page, "POST", "/api/edit/asr-whisper");
    await detail.locator('[data-testid="media-node-edit-asr"]').click();
    const whisper = await whisperCall;
    expect(whisper.response.status()).toBe(201);
    const whisperBody = postDataJson(whisper.request);
    expect(whisperBody).toMatchObject({
      video_path: relativePath,
      source_node_id: nodeId,
      filename: `asr-${nodeId}`,
    });
    expect(Object.prototype.hasOwnProperty.call(whisperBody, "language")).toBe(false);

    // 跳 2：语言选「中文」⇒ 下一发打 mediakit，language=zh（组件态带进请求体）。
    await languageSelect.selectOption("zh");
    const mediakitCall = nextApiCall(page, "POST", "/api/edit/asr-mediakit");
    await detail.locator('[data-testid="media-node-edit-asr"]').click();
    const mediakit = await mediakitCall;
    expect(mediakit.response.status()).toBe(201);
    expect(postDataJson(mediakit.request)).toMatchObject({
      video_path: relativePath,
      filename: `asr-${nodeId}`,
      language: "zh",
    });
  });

  test("W-087 超分＋浮层确认：开层/取消 → 确认 ⇒ 真 POST（本地轨）⇒ 失败原话上卡；产物阻塞", async ({
    page,
  }) => {
    const { nodeId, relativePath } = await createMediaCardFromFixture(
      baseFixtures.speechVideo,
      "w087-video",
      240,
      820,
    );
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    const note = detail.locator('[data-testid="media-node-edit-video-note"]');
    const popover = detail.locator('[data-testid="media-node-edit-super-resolution-popover"]');
    const openButton = detail.locator('[data-testid="media-node-edit-super-resolution"]');

    // 跳 1：点「超分」⇒ 开层（分辨率 2K＋本地轨徽标），不发请求。
    const postsBefore = countApiCalls(page, "POST", "/api/edit/super-resolution");
    await openButton.click();
    await expect(popover).toBeVisible();
    // 依据：P-87b `566f4b51`（用户补令「超分甜点＝1080p」）；
    // `mediaEditOps.ts` 的 `defaultSuperResolutionResolution` 按轨给默认：本地 1080p、云轨 2K。
    // 本用例走本地轨（下一行断言本地轨徽标），故默认档为 1080p。
    await expect(detail.locator('[data-testid="media-node-edit-super-resolution-resolution"]')).toHaveValue("1080p");
    await expect(popover).toContainText("本地轨（FlashVSR）");

    // 跳 2：取消 ⇒ 关层（abandon），零 POST。
    await detail.locator('[data-testid="media-node-edit-super-resolution-cancel"]').click();
    await expect(popover).toHaveCount(0);
    expect(postsBefore()).toBe(0);

    // 跳 3：再开层 → 生成 ⇒ 真 POST /api/edit/super-resolution（四格体）⇒ 201 in-band 失败。
    await openButton.click();
    await expect(popover).toBeVisible();
    const submitCall = nextApiCall(page, "POST", "/api/edit/super-resolution");
    await detail.locator('[data-testid="media-node-edit-super-resolution-submit"]').click();
    const submitted = await submitCall;
    expect(submitted.response.status()).toBe(201);
    const body = await responseJson(submitted.response);
    expect(body.ok).toBe(false);
    expect(asString(body.error, "super-resolution error")).toContain("All connection attempts failed");
    expect(postDataJson(submitted.request)).toEqual({
      video_path: relativePath,
      // 本地轨默认档同 P-87b `566f4b51`：`defaultSuperResolutionResolution("local") === "1080p"`。
      resolution: "1080p",
      source_node_id: nodeId,
      filename: `sr-${nodeId}`,
    });
    await expect(popover).toHaveCount(0);
    await expect(note).toHaveAttribute("data-edit-status", "failed");
    await expect(note).toContainText("Super resolution failed");

    // 失败支没有产物：产物目录里不存在 `sr-<nodeId>` 开头的文件。
    const leftovers = fs
      .readdirSync(MEDIA_EDIT_OUTPUT_DIR)
      .filter((name) => name.startsWith(`sr-${nodeId}`));
    expect(leftovers).toEqual([]);
  });
});

// ── W-081 / W-082 / W-083 / W-084：图片卡媒体小件 ───────────────────────
//
// 坐标：`web/src/nodes/MediaNode.tsx`（图片块 :1293-1337）＋ `web/src/edit/cardEdit.ts`
// ＋ `web/src/edit/mediaEditOps.ts` ＋ 两个模式层（RegionSelect/Outpaint）。
// 成功支依赖 ComfyUI（本地轨）或云凭据（云轨未接）；本路**不碰新 5090** ⇒
// 这些用例走到"真请求 ＋ 真失败原话上卡"为止，产物落盘记阻塞（证据见报告）。

test.describe("B1 · 图片卡媒体小件（成功支阻塞：不碰新 5090）", () => {
  test("W-081 去背景／超分：两发真 POST（体逐格）⇒ 真失败原话上卡；产物阻塞", async ({
    page,
  }) => {
    const { nodeId, relativePath } = await createMediaCardFromFixture(
      baseFixtures.image,
      "w081-image",
      240,
      220,
    );
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    const note = detail.locator('[data-testid="media-node-edit-note"]');

    // 跳 1：去背景 ⇒ POST /api/edit/remove-background（体三格）。
    const removeCall = nextApiCall(page, "POST", "/api/edit/remove-background");
    await detail.locator('[data-testid="media-node-edit-remove-bg"]').click();
    const removed = await removeCall;
    expect(postDataJson(removed.request)).toEqual({
      image_path: relativePath,
      source_node_id: nodeId,
      filename: `remove-bg-${nodeId}`,
    });
    expect(removed.response.status()).toBe(500);
    const removeBody = await responseJson(removed.response);
    // P-43（`96dd6a7f`）起失败体是 `{ok:false,error,user_message}` 三键，
    // 没有旧的 `message` 键；`user_message` 就是上游原话。
    expect(removeBody.ok, "remove-background 失败体 ok").toBe(false);
    expect(asString(removeBody.user_message, "remove-background user_message")).toContain(
      "All connection attempts failed",
    );
    await expect(note).toHaveAttribute("data-edit-status", "failed");
    await expect(note).toContainText("All connection attempts failed");

    // 跳 2：超分 ⇒ POST /api/edit/enhance-image（tool_version=professional）。
    const enhanceCall = nextApiCall(page, "POST", "/api/edit/enhance-image");
    await detail.locator('[data-testid="media-node-edit-sr"]').click();
    const enhanced = await enhanceCall;
    expect(postDataJson(enhanced.request)).toEqual({
      image_path: relativePath,
      source_node_id: nodeId,
      filename: `sr-${nodeId}`,
      tool_version: "professional",
    });
    expect(enhanced.response.status()).toBe(500);
    await expect(note).toHaveAttribute("data-edit-status", "failed");
    await expect(note).toContainText("All connection attempts failed");
  });

  test("W-082 图层拆分：真 POST（四格体）⇒ 真失败原话上卡；建组/产物阻塞", async ({ page }) => {
    const { nodeId, relativePath } = await createMediaCardFromFixture(
      baseFixtures.image,
      "w082-image",
      240,
      520,
    );
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    const note = detail.locator('[data-testid="media-node-edit-note"]');

    // 现流程：详情窗点「图层拆分」⇒ 拆分窗 ⇒ 填拆分描述 ⇒ 开始拆分。
    await detail.locator('[data-testid="media-node-edit-layer-decompose"]').click();
    const layerDialog = page.locator('[data-testid="layer-decompose-dialog"]');
    await expect(layerDialog).toBeVisible();
    const layerPrompt = `图层拆分 ${RUN_TAG}`;
    await layerDialog.locator('[data-testid="layer-decompose-prompt-preview"]').fill(layerPrompt);

    const layerCall = nextApiCall(page, "POST", "/api/edit/layer-decompose");
    await layerDialog.locator('[data-testid="layer-decompose-submit"]').click();
    const layered = await layerCall;
    // 默认档与 mediaEditOps 的 LAYER_DECOMPOSE_*_DEFAULT 对齐（见 src/edit/mediaEditOps.ts）。
    const expectedLargestSize = 640;
    const expectedLayers = 2;
    expect(postDataJson(layered.request)).toEqual({
      image_path: relativePath,
      prompt: layerPrompt,
      largest_size: expectedLargestSize,
      layers: expectedLayers,
      source_node_id: nodeId,
      filename: `layer-decompose-${nodeId}`,
    });
    expect(layered.response.status()).toBe(500);
    const body = await responseJson(layered.response);
    expect(asString(body.message, "layer-decompose message")).toContain(
      "All connection attempts failed",
    );
    await expect(note).toHaveAttribute("data-edit-status", "failed");
    await expect(note).toContainText("All connection attempts failed");
  });

  test("W-083 扩图：开层 → 生成 ⇒ 合成后真 POST（五格体）⇒ 真失败原话上卡；产物阻塞", async ({
    page,
  }) => {
    const { nodeId } = await createMediaCardFromFixture(baseFixtures.image, "w083-image", 240, 820);
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    const note = detail.locator('[data-testid="media-node-edit-note"]');

    // 跳 1：点「扩图」⇒ 开模式层（不在这里发请求）。
    await detail.locator('[data-testid="media-node-edit-outpaint"]').click();
    const overlay = page.locator('[data-testid="outpaint-mode-overlay"]');
    await expect(overlay).toBeVisible({ timeout: 10_000 });
    const confirm = page.locator('[data-testid="outpaint-mode-confirm"]');
    await expect(confirm).toBeVisible();
    await expect(confirm).toBeEnabled({ timeout: 20_000 });

    // 跳 2：生成 ⇒ 合成画布 → 真 POST /api/edit/outpaint。
    const outpaintCall = nextApiCall(page, "POST", "/api/edit/outpaint");
    await confirm.click();
    const outpainting = await outpaintCall;
    const body = postDataJson(outpainting.request);
    expect(asString(body.image_data_uri, "outpaint image_data_uri").startsWith("data:image/png")).toBe(
      true,
    );
    expect(typeof body.aspect_ratio).toBe("number");
    expect(body.source_node_id).toBe(nodeId);
    expect(body.filename).toBe(`outpaint-${nodeId}`);
    expect(["1K", "2K", "4K"]).toContain(body.resolution);
    expect(outpainting.response.status()).toBe(500);
    await expect(note).toHaveAttribute("data-edit-status", "failed");
    await expect(note).toContainText("All connection attempts failed");
  });

  test("W-084 擦除／重绘：框选层出框 → 真 POST（bbox 体）⇒ 真失败原话上卡；产物阻塞", async ({
    page,
  }) => {
    const { nodeId } = await createMediaCardFromFixture(baseFixtures.image, "w084-image", 240, 1120);
    await bootCanvas(page);
    const card = nodeCard(page, nodeId);
    await expect(card).toBeVisible({ timeout: 20_000 });
    const detail = await openMediaDetail(page, card);
    const note = detail.locator('[data-testid="media-node-edit-note"]');

    // ── 擦除：开层 → 拖框 → 确认 ⇒ POST /api/edit/erase ───────────
    await detail.locator('[data-testid="media-node-edit-erase"]').click();
    const eraseOverlay = page.locator('[data-testid="region-select-overlay"]');
    await expect(eraseOverlay).toBeVisible({ timeout: 10_000 });
    await expect(eraseOverlay).toHaveAttribute("data-region-select-kind", "erase");
    await dragRegionBox(page);
    const eraseCall = nextApiCall(page, "POST", "/api/edit/erase");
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
    expect(erased.response.status()).toBe(500);
    await expect(note).toHaveAttribute("data-edit-status", "failed");
    await expect(note).toContainText("All connection attempts failed");

    // ── 重绘：开层 → 拖框 → 填提示词 → 确认 ⇒ POST /api/edit/redraw ─
    await detail.locator('[data-testid="media-node-edit-redraw"]').click();
    const redrawOverlay = page.locator('[data-testid="region-select-overlay"]');
    await expect(redrawOverlay).toBeVisible({ timeout: 10_000 });
    await expect(redrawOverlay).toHaveAttribute("data-region-select-kind", "redraw");
    await dragRegionBox(page);
    await page.locator('[data-testid="region-select-prompt"]').fill("把框里的东西换成一盏复古台灯");
    const redrawCall = nextApiCall(page, "POST", "/api/edit/redraw");
    await page.locator('[data-testid="region-select-confirm"]').click();
    const redrawn = await redrawCall;
    const redrawBody = postDataJson(redrawn.request);
    expect(redrawBody.model).toBe("seedream_5_pro");
    expect(asString(redrawBody.prompt, "redraw prompt")).toMatch(
      /<bbox>\s*\d+\s+\d+\s+\d+\s+\d+\s*<\/bbox>/,
    );
    expect(typeof redrawBody.bbox).toBe("object");
    expect(redrawBody.source_node_id).toBe(nodeId);
    expect(redrawBody.filename).toBe(`redraw-${nodeId}`);
    expect(redrawn.response.status()).toBe(500);
    await expect(note).toHaveAttribute("data-edit-status", "failed");
    await expect(note).toContainText("All connection attempts failed");
  });
});


