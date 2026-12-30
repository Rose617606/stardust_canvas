/**
 * 层 2 · 控件全量 · 缺口补测 B3 路（语音＋项目＋资产面＋其余，12 行）
 *
 * 工单：控件全量第十批派单（2026-10-18，不入本仓）B3 段；
 * 逐行证据：缺口 109 审计（2026-10-18，不入本仓）C 组。
 *
 * ## 覆盖（12 行 → 12 条测试）
 *
 * | W | 控件 | 测试末跳 |
 * |---|---|---|
 * | W-309 | 语音行复制 `voice-copy` | 真剪贴板逐字＝该行 voice_id；按钮翻「已复制」 |
 * | W-318 | 克隆·降噪 `voice-clone-noise` | POST 体 `need_noise_reduction:true`（另两键 false） |
 * | W-319 | 克隆·音量归一 `voice-clone-volume` | POST 体 `need_volume_normalization:true` |
 * | W-320 | 克隆·水印 `voice-clone-watermark` | POST 体 `aigc_watermark:true` |
 * | W-360 | 项目列表失败重试 | 第二发 `GET /api/projects` 200 ＋ 行上屏 |
 * | W-364 | 项目资产失败重试 | 第二发 `scan-media` 200 ＋ 资产卡上屏 |
 * | W-411 | 资产面 load | `GET /api/assets?path=` 200 ＋ 计数与行上屏 |
 * | W-412 | 资产面 load-folder | `GET /api/assets/{folder}` 200 ＋ 行上屏＋计数 |
 * | W-415 | 元数据应用 | `PATCH /api/assets/{id}/metadata` 200 → SQLite → status |
 * | W-423 | 文本资产生成 | `POST /api/files/text-asset` 201 → 工作区 `.md` 逐字节＋SQLite 行 |
 * | W-216 | ComfyUI 删除框取消 | dialog 卸载＋行仍在＋零 DELETE |
 * | W-295 | 嵌入 replace 口径（P-304 后＝画布卡） | POST 体 `replace:false`（旧「替换原音轨」勾选已撤，缺席断言）＋ 201 ＋ 产物落盘 |
 *
 * 覆盖头（冻结版）：**本路 12 = 已测 12 + 阻塞 0 + 未测 0**。
 *
 * ## 真实环境（不 mock 客户端、不用 `page.route` 造 4xx/5xx 当主证据）
 * - 真服务：`server.entry.main`（不是 `create_app`）起 8962；vite 5302 的
 *   `/canvas-api` 代理把浏览器请求转进真网关；
 * - 真 HTTP：每条 `waitForResponse` 谓词都带**本次请求身份**（本次 RUN_TAG／本次
 *   assetId／本次 workflow id 或请求体里的本次路径）；
 * - 真 SQLite：`<workspace>/.stardust/index.sqlite` 的 `assets` 表（跑测侧另起 node
 *   `node:sqlite` 只读连接）；
 * - 真磁盘：文本资产 `.md`、项目目录与媒体文件、ComfyUI 库文件、ffmpeg 产物；
 * - 真剪贴板：`navigator.clipboard.readText()`（localhost 是安全上下文）。
 *
 * 失败注入只有两处，且都是**真实传输层**（不是 `page.route`/mock 客户端）：
 * W-360/W-364 用 `context.setOffline(true)` 造一次真实网络失败，恢复网络后的重试
 * 请求是**真 HTTP 200**，末跳断的是后者的回执与上屏结果。
 *
 * ## 依赖（runner 侧必须起／必须给）
 * - 网关：`PYTHONPATH=src STARDUST_DATA_DIR=<ROOT>/data STARDUST_LOG_DIR=<ROOT>/logs
 *   STARDUST_PROJECTS_DIR=<ROOT>/projects COMFYUI_WORKFLOW_DIR=<ROOT>/comfyui-workflows
 *   STARDUST_PLUGIN_DATA_DIR=<ROOT>/plugin-data`，`main(Path('<ROOT>/ws/canvas.json'), port=8962)`；
 * - 本地 TTS worker（随包外置的 tts_local 组件；127.0.0.1:7862，Windows SAPI）——
 *   W-309/318/319/320 的依赖；未起时那四条响亮失败并说明缺什么（`E2E_TTS_WORKER_URL` 可覆盖）；
 * - vite：`CANVAS_GATEWAY_URL=http://127.0.0.1:8962 npx vite --port 5302 --strictPort`；
 * - 环境变量：`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`／
 *   `E2E_ISOLATION_ROOT`／`E2E_LOG_FILE`／`E2E_PROJECTS_ROOT`／
 *   `E2E_WORKFLOW_LIBRARY_DIR`（`E2E_TTS_WORKER_URL` 可选）。
 *
 * ## 重跑口径（同一隔离根、不清库）
 * 每条测试的输入带进程唯一 `RUN_TAG`；请求谓词命中本次 token，盘/库断言按本次
 * id 或本次 path 取行，不断言总数、不依赖上一跑留下的文件。
 *
 * ## 刀计划（只交计划；刀由 e1 排窗，本文件不碰生产件）
 * | W | 拆哪个末跳副作用 | 预测红在哪 |
 * |---|---|---|
 * | W-309 | `CopyButton.copy` 里 `clipboard.writeText(value)` 改 no-op | 剪贴板断言 |
 * | W-318 | `cloneVoice` 组体时丢 `need_noise_reduction` 键 | POST 体逐键断言 |
 * | W-319 | 丢 `need_volume_normalization` 键 | POST 体逐键断言 |
 * | W-320 | 丢 `aigc_watermark` 键 | POST 体逐键断言 |
 * | W-360 | `load()` 里 `client.listProjects()` 结果不写 `state` | 重试后行上屏断言 |
 * | W-364 | `reloadAssets` 不 `setReloadToken` | 重试后第二发 scan-media 超时 |
 * | W-411 | `loadList` 不把 `assets` 写进 `rows` | 计数/行上屏断言 |
 * | W-412 | `listAssetsByFolder` 回体不写 `rows` | 行上屏断言 |
 * | W-415 | `update_asset_metadata` 不落 SQLite | DB metadata 断言 |
 * | W-423 | `create_text_asset_file` 不 `enroll_asset` | SQLite 行断言（文件仍在） |
 * | W-216 | 取消钮 `setDeleting(null)` 改 no-op | dialog 卸载断言 |
 * | W-295 | `connectOps.buildEmbedAudioCardBody` 的 `replace` 改成 `true`（或丢键） | POST 体 `replace:false` 断言 |
 *
 * ## 运行命令
 * ```
 * MSYS_NO_PATHCONV=1 E2E_BASE_URL="http://localhost:5302" \
 *   E2E_GATEWAY_URL="http://127.0.0.1:8962" \
 *   E2E_CANVAS_JSON="$ROOT/ws/canvas.json" E2E_ISOLATION_ROOT="$ROOT" \
 *   E2E_LOG_FILE="$ROOT/logs/backend.log" E2E_PROJECTS_ROOT="$ROOT/projects" \
 *   E2E_WORKFLOW_LIBRARY_DIR="$ROOT/comfyui-workflows" \
 *   npx playwright test controls/gap-voice-project-assets.spec.ts --config=./playwright.config.ts
 * ```
 */

import { execFileSync, spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Page, type Request, type Response } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated B3 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const LOG_FILE = requireEnv("E2E_LOG_FILE");
const PROJECTS_ROOT = requireEnv("E2E_PROJECTS_ROOT");
const WORKFLOW_LIBRARY_DIR = requireEnv("E2E_WORKFLOW_LIBRARY_DIR");
const TTS_WORKER_URL = (process.env.E2E_TTS_WORKER_URL ?? "http://127.0.0.1:7862").replace(
  /\/+$/,
  "",
);

const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const VAULT_DB = path.join(WORKSPACE_DIR, ".stardust", "index.sqlite");
const FIXTURE_DIR = path.join(WORKSPACE_DIR, "b3-fixtures");

/** 开发树里的两份 ffmpeg —— 与网关 `vendor/ffmpeg` 兜底**同一份**（`ffmpeg_tools.py`）。 */
const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const FFMPEG = path.resolve(SPEC_DIR, "../../../vendor/ffmpeg/ffmpeg.exe");

/** 本进程唯一标签：输入、请求谓词、盘/库断言都靠它区分两次运行。 */
const RUN_TAG = `${Date.now().toString(36).slice(-6)}${crypto.randomUUID().slice(0, 2)}`;

// 剪贴板复制控件（W-309）要读回剪贴板；localhost 是安全上下文。
test.use({ permissions: ["clipboard-read", "clipboard-write"] });
test.setTimeout(180_000);

// ── 小件 ───────────────────────────────────────────────────────────────

function ui(page: Page, testId: string) {
  return page.locator(`[data-testid="${testId}"]`);
}

function actionUi(page: Page, actionId: string) {
  return page.locator(`[data-action-ui-id="${actionId}"]`);
}

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  return pathname.startsWith("/canvas-api") ? pathname.slice("/canvas-api".length) : pathname;
}

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the B3 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside gap-b3.",
    );
  }
}

function absoluteFromWorkspace(relativePath: string): string {
  return path.join(WORKSPACE_DIR, ...relativePath.split("/"));
}

function relativeToWorkspace(absolutePath: string): string {
  return path.relative(WORKSPACE_DIR, absolutePath).split(path.sep).join("/");
}

// ── 真 SQLite 读（跑测侧另起 node 进程；沿用 canvas-generation-chain 的既有读数手法）──

const DB_QUERY_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]%OPTS%);",
  "const row=db.prepare(process.argv[2]).get(...process.argv.slice(3));",
  "process.stdout.write(JSON.stringify(row ?? null));",
].join("");

function queryDbRow<T>(sql: string, params: (string | number)[]): T | null {
  if (!fs.existsSync(VAULT_DB)) {
    throw new Error(`vault SQLite 不存在：${VAULT_DB}`);
  }
  const run = (options: string): string =>
    execFileSync(
      process.execPath,
      ["-e", DB_QUERY_SCRIPT.replace("%OPTS%", options), VAULT_DB, sql, ...params.map(String)],
      { encoding: "utf8" },
    );
  let raw: string;
  try {
    raw = run(",{readOnly:true}");
  } catch (readOnlyError) {
    try {
      raw = run("");
    } catch (plainError) {
      throw new Error(
        `vault SQLite 连接失败（readOnly 与普通连接都失败，不是"行不存在"）：` +
          `readOnly=${String(readOnlyError)}；plain=${String(plainError)}`,
      );
    }
  }
  return JSON.parse(raw) as T | null;
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function gatewayJson<T>(
  pathname: string,
  init: { method?: string; body?: unknown } = {},
): Promise<{ status: number; body: T }> {
  const response = await fetch(`${GATEWAY_URL}${pathname}`, {
    method: init.method ?? "GET",
    headers: init.body === undefined ? undefined : { "Content-Type": "application/json" },
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  const text = await response.text();
  let body: unknown = undefined;
  try {
    body = text === "" ? undefined : JSON.parse(text);
  } catch {
    body = text;
  }
  return { status: response.status, body: body as T };
}

interface TextAssetResponse {
  ok: boolean;
  assetId: string;
  path: string;
}

/** 真实建一份文本资产（fixture 面；W-411/412/415 的前置行）。 */
async function createTextAssetFixture(content: string): Promise<TextAssetResponse> {
  const created = await gatewayJson<TextAssetResponse>("/api/files/text-asset", {
    method: "POST",
    body: { content },
  });
  expect(created.status, "POST /api/files/text-asset（fixture）").toBe(201);
  expect(typeof created.body.assetId).toBe("string");
  expect(typeof created.body.path).toBe("string");
  return created.body;
}

interface ProjectEntry {
  name: string;
  dir: string;
}

/** 真实建一个项目（W-360/364 的前置行；项目根由 `STARDUST_PROJECTS_DIR` 钉在隔离根）。 */
async function createProjectFixture(name: string): Promise<ProjectEntry> {
  const created = await gatewayJson<{ root: string; project: ProjectEntry }>("/api/projects", {
    method: "POST",
    body: { name },
  });
  expect(created.status, `POST /api/projects -> ${JSON.stringify(created.body)}`).toBe(201);
  expect(typeof created.body.project?.dir).toBe("string");
  assertUnderIsolationRoot(created.body.project.dir, "created project dir");
  return created.body.project;
}

interface AssetRowOnDisk {
  id: string;
  path: string;
  name: string;
  size: number;
  metadata: string | null;
}

function readAssetRow(assetId: string): AssetRowOnDisk | null {
  return queryDbRow<AssetRowOnDisk>(
    "SELECT id,path,name,size,metadata FROM assets WHERE id = ?",
    [assetId],
  );
}

/** 1×1 PNG（scan-media 只认扩展名并 stat；缩略图挂掉会落图标兜底，不影响卡片上屏）。 */
const TINY_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

function writeTinyPng(target: string): void {
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, Buffer.from(TINY_PNG_BASE64, "base64"));
}

// ── ffmpeg 媒体 fixture（W-295；只在隔离根下写）─────────────────────────

function runFfmpeg(args: string[]): void {
  const result = spawnSync(FFMPEG, ["-hide_banner", "-loglevel", "error", ...args], {
    encoding: "utf8",
  });
  if (result.status !== 0) {
    throw new Error(`fixture ffmpeg failed (${result.status}): ${result.stderr}`);
  }
}

interface MediaFixtures {
  /** 320×240、1s、带 AAC 音轨（嵌入的"有原声"支）。 */
  videoWithAudio: string;
  /** 1s 正弦波 wav。 */
  audio: string;
  /** 1s 正弦波 wav（音色克隆的输入）。 */
  cloneInput: string;
}

/** 固定名字的 fixture：缺了才生成（同隔离根连跑两次时第二跑直接复用）。 */
function ensureMediaFixtures(): MediaFixtures {
  fs.mkdirSync(FIXTURE_DIR, { recursive: true });
  const videoWithAudio = path.join(FIXTURE_DIR, "b3-video-audio.mp4");
  const audio = path.join(FIXTURE_DIR, "b3-audio.wav");
  const cloneInput = path.join(FIXTURE_DIR, "b3-clone-input.wav");

  if (!fs.existsSync(videoWithAudio)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "color=c=green:s=320x240:d=1:r=15",
      "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
      "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac", "-shortest",
      "-y", videoWithAudio,
    ]);
  }
  if (!fs.existsSync(audio)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=44100:duration=1",
      "-c:a", "pcm_s16le", "-y", audio,
    ]);
  }
  if (!fs.existsSync(cloneInput)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
      "-c:a", "pcm_s16le", "-y", cloneInput,
    ]);
  }

  for (const file of [videoWithAudio, audio, cloneInput]) {
    assertUnderIsolationRoot(file, `fixture ${path.basename(file)}`);
    if (!fs.existsSync(file) || fs.statSync(file).size === 0) {
      throw new Error(`fixture missing or empty: ${file}`);
    }
  }
  return { videoWithAudio, audio, cloneInput };
}

// ── ComfyUI 库 fixture（W-216）─────────────────────────────────────────

function seedWorkflow(workflowId: string, title: string): void {
  fs.mkdirSync(WORKFLOW_LIBRARY_DIR, { recursive: true });
  fs.writeFileSync(
    path.join(WORKFLOW_LIBRARY_DIR, `${workflowId}.json`),
    JSON.stringify({
      "1": { class_type: "B3Source", inputs: { seed: 42 } },
      "2": { class_type: "B3Sink", inputs: { label: "b3" } },
    }),
    "utf8",
  );
  fs.writeFileSync(
    path.join(WORKFLOW_LIBRARY_DIR, `${workflowId}.manifest.json`),
    JSON.stringify({ title, media_type: "video", params: {} }),
    "utf8",
  );
}

// ── 页面入口 ───────────────────────────────────────────────────────────

function isAssetsListResponse(response: Response): boolean {
  return response.request().method() === "GET" && gatewayPath(response.url()) === "/api/assets";
}

/** 进「素材库」→「项目文件」→「账本维护」弹层，等 AssetSurfacePanel 首次挂载的列表 GET 完成。
 *  ★ 2026-10-30 资产页 v3 后：`assets-tab-surface` 页签退役，账本维护收进 ProjectFilesView
 *  工具栏的 `project-files-maintenance` 弹层。旧锚保留 0 断言防止它悄悄回来。 */
async function bootAssetsSurface(page: Page): Promise<Response> {
  await page.goto(`${BASE_URL}/#/assets`);
  await expect(ui(page, "project-files-view")).toBeVisible({ timeout: 20_000 });
  await expect(actionUi(page, "assets-tab-surface")).toHaveCount(0);
  const initialList = page.waitForResponse(isAssetsListResponse);
  await actionUi(page, "project-files-maintenance").click();
  await expect(ui(page, "asset-surface-panel")).toBeVisible();
  const response = await initialList;
  expect(response.status(), "GET /api/assets（账本维护挂载）").toBe(200);
  return response;
}

interface VoiceRowSummary {
  voice_id: string;
}

/** 进「素材库」→「创作资产」→「音色」类型 chip（2026-10-30 资产页 v3 后音色不再是页签），
 *  等首次音色库 GET 与首行上屏（真本地 TTS worker）。
 *  旧锚 `assets-tab-voices` 已退役，这里保留 0 断言防止它悄悄回来。 */
async function bootVoicePanel(page: Page): Promise<VoiceRowSummary[]> {
  const health = await fetch(`${TTS_WORKER_URL}/health`);
  const healthBody = (await health.json()) as { status?: string; available?: boolean };
  expect(health.status, `GET ${TTS_WORKER_URL}/health`).toBe(200);
  expect(healthBody.status, "TTS worker /health.status").toBe("ok");
  expect(healthBody.available, "TTS worker 引擎可用").toBe(true);

  await page.goto(`${BASE_URL}/#/assets`);
  await expect(actionUi(page, "assets-tab-voices")).toHaveCount(0);
  const voicesResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/speech/voices",
  );
  await actionUi(page, "assets-section-creative").click();
  await actionUi(page, "assets-creative-type-voices").click();
  await expect(ui(page, "assets-creative-voices-layer")).toBeVisible({ timeout: 20_000 });
  await ui(page, "voice-panel").waitFor();
  const response = await voicesResponse;
  expect(response.status(), "GET /api/speech/voices").toBe(200);
  const voices = (await response.json()) as VoiceRowSummary[];
  expect(Array.isArray(voices) && voices.length > 0).toBe(true);
  await expect(ui(page, "voice-row").first()).toBeVisible({ timeout: 30_000 });
  return voices;
}

/**
 * 起「画布」并等卡上屏（P-304 后媒体编辑的宿主）。
 *
 * W-295 原来走成片台面板（已撤）；现在唯一的入口是视频卡的连线加工。本文件只给
 * 这一条测试种一张两节点画布（视频卡＋上游音频卡），不依赖别的用例留下的画布。
 */
async function seedEmbedCanvas(videoRel: string, audioRel: string): Promise<{ mainId: string }> {
  const videoSize = { width: 350, height: 440 };
  const audioSize = { width: 350, height: 260 };
  const canvas = {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "w295-video",
        type: "video",
        position: { x: 460, y: 80 },
        positions: { workflow: { x: 460, y: 80 } },
        size: videoSize,
        sizes: { workflow: videoSize },
        data: { name: "W295主片", path: videoRel },
      },
      {
        id: "w295-audio",
        type: "audio",
        position: { x: 40, y: 80 },
        positions: { workflow: { x: 40, y: 80 } },
        size: audioSize,
        sizes: { workflow: audioSize },
        data: { name: "W295配音", path: audioRel },
      },
    ],
    edges: [
      {
        id: "w295-audio->w295-video",
        source: "w295-audio",
        target: "w295-video",
        type: "default",
        data: {},
      },
    ],
  };
  fs.writeFileSync(CANVAS_JSON, JSON.stringify(canvas, null, 2), "utf8");
  return { mainId: "w295-video" };
}

async function bootCanvas(page: Page): Promise<void> {
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
  await page.goto(`${BASE_URL}/#/workspace`);
  await page.waitForSelector('[data-testid="canvas-media-node"]', { timeout: 30_000 });
}

function canvasCard(page: Page, name: string) {
  return page
    .locator('[data-testid="canvas-media-node"]')
    .filter({ hasText: name })
    .first();
}

async function cardNodeId(card: ReturnType<typeof canvasCard>): Promise<string> {
  const id = await card.evaluate((element) => {
    const wrapper = element.closest("[data-id]");
    return wrapper === null ? null : wrapper.getAttribute("data-id");
  });
  if (typeof id !== "string" || id === "") {
    throw new Error("canvas card has no React Flow data-id");
  }
  return id;
}

/** 起「项目库」页，等首次项目列表 GET。 */
async function bootProjects(page: Page): Promise<Response> {
  const firstList = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/projects",
  );
  await page.goto(`${BASE_URL}/#/projects`);
  await expect(ui(page, "projects-panel")).toBeVisible();
  const response = await firstList;
  expect(response.status(), "GET /api/projects（首屏）").toBe(200);
  return response;
}

/** 起「流程库」页，等首次工作流清单 GET。 */
async function bootWorkflows(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/workspace`);
  await actionUi(page, "global-search.trigger").waitFor();
  const firstList = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/comfyui/workflows",
  );
  await page.locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]').click();
  await expect(ui(page, "comfyui-library-panel")).toBeVisible();
  const response = await firstList;
  expect(response.status(), "GET /api/comfyui/workflows").toBe(200);
}

// ── 套件级准备（只读核对，不写盘）──────────────────────────────────────

test.beforeAll(() => {
  assertUnderIsolationRoot(WORKSPACE_DIR, "workspace dir");
  assertUnderIsolationRoot(VAULT_DB, "vault SQLite");
  assertUnderIsolationRoot(LOG_FILE, "gateway log file");
  assertUnderIsolationRoot(PROJECTS_ROOT, "projects root");
  assertUnderIsolationRoot(WORKFLOW_LIBRARY_DIR, "workflow library dir");
});

// ═════════════════════════════════════════════════════════════════════════
// 样板（写类）：W-423 文本资产生成
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库/资产】W-423 asset-surface-text-create：内容→POST /api/files/text-asset 201→工作区 .md 逐字节＋SQLite 行→状态行", async ({
  page,
}) => {
  // 首行 12 字符（＝服务端 sanitize 上限），两跑互不撞名。
  const content = `w423${RUN_TAG}\nB3 文本资产样板 ${RUN_TAG}\n`;
  const firstName = `w423${RUN_TAG}`;

  // 跳 0：进「素材库」→「资产」页签；首次列表 GET 是面板挂载的同步副作用。
  await bootAssetsSurface(page);

  // 跳 1：内容框 onChange → state（textarea value 逐字）。
  await ui(page, "asset-surface-text-content").fill(content);
  await expect(ui(page, "asset-surface-text-content")).toHaveValue(content);

  // 跳 2：点「创建文本资产」→ POST，体只有 {content}。
  const postResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/text-asset",
  );
  await ui(page, "asset-surface-text-create").click();
  const response = await postResponse;
  expect(response.request().postDataJSON()).toEqual({ content });

  // 跳 3（末跳·接口）：201 三键；path 的首行基名＝本次 token；assetId 非空。
  const text = await response.text();
  expect(response.status(), `POST /api/files/text-asset -> ${text}`).toBe(201);
  const payload = JSON.parse(text) as TextAssetResponse;
  expect(payload.ok).toBe(true);
  expect(payload.path.startsWith(`${firstName}`), `path=${payload.path}`).toBe(true);
  expect(payload.path.endsWith(".md")).toBe(true);
  expect(payload.assetId.length).toBeGreaterThan(0);

  // 跳 4（末跳·盘）：工作区根上的 .md 逐字节等于输入（newline="" 未翻译成 CRLF）。
  const absolutePath = absoluteFromWorkspace(payload.path);
  assertUnderIsolationRoot(absolutePath, "created text asset");
  await expect.poll(() => fs.existsSync(absolutePath), { timeout: 10_000 }).toBe(true);
  const bytes = fs.readFileSync(absolutePath);
  expect(bytes.equals(Buffer.from(content, "utf8"))).toBe(true);
  expect(bytes.toString("utf8")).toBe(content);

  // 跳 5（末跳·SQLite）：assets 行按 assetId 入册，path/name/size 与盘一致。
  await expect.poll(() => readAssetRow(payload.assetId), { timeout: 10_000 }).not.toBeNull();
  const row = readAssetRow(payload.assetId);
  expect(row?.path).toBe(payload.path);
  expect(row?.name).toBe(path.basename(payload.path));
  expect(row?.size).toBe(Buffer.byteLength(content, "utf8"));

  // 跳 6（末跳·UI）：状态行「已创建：<path>」。
  await expect(ui(page, "asset-surface-text-status")).toContainText(`已创建：${payload.path}`);
});

// ═════════════════════════════════════════════════════════════════════════
// W-415 元数据应用
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库/资产】W-415 asset-surface-metadata-apply：选行→拉详情→填 patch→PATCH 200→SQLite metadata→状态行", async ({
  page,
}) => {
  const asset = await createTextAssetFixture(`w415${RUN_TAG}\nW-415 元数据前置\n`);
  const note = `b3-note-${RUN_TAG}`;

  // 跳 0：资产页签挂载；首次列表 GET 里已有本次 fixture 行。
  await bootAssetsSurface(page);

  // 跳 1：点行 → selectRow：本地 detail 先落该行，再发一次带 include=metadata 的单查。
  const detailResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/assets" &&
      new URL(response.url()).searchParams.get("path") === asset.path &&
      new URL(response.url()).searchParams.get("include") === "metadata",
  );
  await page.locator(`[data-testid="asset-surface-row"][data-asset-id="${asset.assetId}"]`).click();
  const detail = await detailResponse;
  expect(detail.status(), "GET /api/assets?path=&include=metadata").toBe(200);
  await expect(ui(page, "asset-surface-metadata-patch")).toBeVisible();

  // 跳 2：填 patch（onChange → state）。
  const patch = { b3_note: note, b3_num: 7 };
  const patchText = JSON.stringify(patch);
  await ui(page, "asset-surface-metadata-patch").fill(patchText);
  await expect(ui(page, "asset-surface-metadata-patch")).toHaveValue(patchText);

  // 跳 3：点「应用」→ PATCH，体 {patch}。
  const patchResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      gatewayPath(response.url()) === `/api/assets/${asset.assetId}/metadata`,
  );
  await ui(page, "asset-surface-metadata-apply").click();
  const response = await patchResponse;
  expect(response.request().postDataJSON()).toEqual({ patch });

  // 跳 4（末跳·接口）：200 {ok, metadata}，写后那一份含两键。
  const body = (await response.json()) as { ok?: boolean; metadata?: Record<string, unknown> };
  expect(response.status(), JSON.stringify(body)).toBe(200);
  expect(body.ok).toBe(true);
  expect(body.metadata).toMatchObject(patch);

  // 跳 5（末跳·SQLite）：assets.metadata 落库（JSON 文本）。
  await expect
    .poll(
      () => {
        const row = readAssetRow(asset.assetId);
        return row === null ? null : (JSON.parse(row.metadata ?? "{}") as Record<string, unknown>);
      },
      { timeout: 10_000 },
    )
    .toMatchObject(patch);

  // 跳 6（末跳·UI）：状态行「已应用：{...}」。
  await expect(ui(page, "asset-surface-metadata-status")).toContainText("已应用：");
  await expect(ui(page, "asset-surface-metadata-status")).toContainText(note);
});

// ═════════════════════════════════════════════════════════════════════════
// W-411 资产面 load
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库/资产】W-411 asset-surface-load：填 path→点「查询」→GET /api/assets?path= 200→计数与行上屏", async ({
  page,
}) => {
  const asset = await createTextAssetFixture(`w411${RUN_TAG}\nW-411 单查前置\n`);
  await bootAssetsSurface(page);

  // 跳 1：填 path（onChange → state）。
  await ui(page, "asset-surface-path-filter").fill(asset.path);
  await expect(ui(page, "asset-surface-path-filter")).toHaveValue(asset.path);

  // 跳 2：点「查询」→ GET /api/assets?path=<本次 path>。
  const queryResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/assets" &&
      new URL(response.url()).searchParams.get("path") === asset.path,
  );
  await ui(page, "asset-surface-load").click();
  const response = await queryResponse;
  const body = (await response.json()) as { assets?: Array<{ id?: string; path?: string }> };
  expect(response.status(), "GET /api/assets?path=").toBe(200);
  expect(Array.isArray(body.assets)).toBe(true);
  expect(body.assets?.some((row) => row.id === asset.assetId)).toBe(true);

  // 跳 3（末跳·UI）：计数「1条」＋ 该行上屏（data-asset-id 精确寻址）。
  await expect(ui(page, "asset-surface-list-status")).toHaveText("1条");
  const rowLocator = page.locator(
    `[data-testid="asset-surface-row"][data-asset-id="${asset.assetId}"]`,
  );
  await expect(rowLocator).toBeVisible();
  await expect(rowLocator).toContainText(asset.path);
});

// ═════════════════════════════════════════════════════════════════════════
// W-412 资产面 load-folder
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库/资产】W-412 asset-surface-load-folder：真盘文件→reconcile 入册→列出目录→GET /api/assets/{folder} 200→行上屏＋计数", async ({
  page,
}) => {
  // fixture：真盘写一张 PNG，再用真 reconcile 把它入册（不是 mock 行）。
  const folder = `output_files/b3-w412-${RUN_TAG}`;
  const fileName = `probe-${RUN_TAG}.png`;
  const folderAbs = path.join(WORKSPACE_DIR, ...folder.split("/"));
  writeTinyPng(path.join(folderAbs, fileName));
  const reconciled = await gatewayJson<{ status?: string }>("/api/assets/reconcile", {
    method: "POST",
  });
  expect(reconciled.status, JSON.stringify(reconciled.body)).toBe(201);
  expect(reconciled.body.status).not.toBe("skipped-locked");
  assertUnderIsolationRoot(path.join(folderAbs, fileName), "folder fixture");

  await bootAssetsSurface(page);

  // 跳 1：填目录（onChange → state）。
  await ui(page, "asset-surface-folder-filter").fill(folder);
  await expect(ui(page, "asset-surface-folder-filter")).toHaveValue(folder);

  // 跳 2：点「列出目录」→ GET /api/assets/<folder>（裸数组）。
  // 客户端对整段 folder 做 `encodeURIComponent`（`/` 会成 `%2F`）⇒ 谓词先解码再等值比。
  const folderResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      decodeURIComponent(gatewayPath(response.url())) === `/api/assets/${folder}`,
  );
  await ui(page, "asset-surface-load-folder").click();
  const response = await folderResponse;
  const rows = (await response.json()) as Array<{ id?: string; path?: string }>;
  expect(response.status(), "GET /api/assets/{folder}").toBe(200);
  expect(Array.isArray(rows)).toBe(true);
  const target = rows.find((row) => row.path === `${folder}/${fileName}`);
  expect(target?.id, `folder body=${JSON.stringify(rows)}`).toBeTruthy();

  // 跳 3（末跳·UI）：行上屏＋计数「1条」。
  const rowLocator = page.locator(
    `[data-testid="asset-surface-row"][data-asset-id="${target?.id}"]`,
  );
  await expect(rowLocator).toBeVisible();
  await expect(rowLocator).toContainText(`${folder}/${fileName}`);
  await expect(ui(page, "asset-surface-list-status")).toHaveText("1条");
});

// ═════════════════════════════════════════════════════════════════════════
// W-309 语音行复制（真剪贴板）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库/音色】W-309 voice-copy：点行上「复制」→ 剪贴板逐字＝该行 voice_id → 按钮翻「已复制」", async ({
  page,
}) => {
  const voices = await bootVoicePanel(page);
  const firstRowId = ui(page, "voice-row-id").first();
  await expect(firstRowId).toBeVisible();
  const voiceId = (await firstRowId.textContent())?.trim() ?? "";
  expect(voiceId.length).toBeGreaterThan(0);
  expect(voices.some((voice) => voice.voice_id === voiceId)).toBe(true);

  // 跳 1：点第一行复制钮 → CopyButton.copy → navigator.clipboard.writeText(voice_id)。
  const firstCopy = ui(page, "voice-copy").first();
  await expect(firstCopy).toHaveText("复制");
  await firstCopy.click();

  // 跳 2（末跳·剪贴板）：读回逐字相等。
  await expect(firstCopy).toHaveText("已复制");
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboard).toBe(voiceId);

  // 末跳·不静默：复制成功不往 notice 行写错误。
  await expect(ui(page, "voice-library-notice")).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// W-318 / W-319 / W-320 声音克隆三个布尔（断请求体三键）
// ═════════════════════════════════════════════════════════════════════════

interface CloneRequestParams {
  audio_path: string;
  need_noise_reduction: boolean;
  need_volume_normalization: boolean;
  aigc_watermark: boolean;
}

/**
 * 克隆三键共用链：勾一个框 → 填真实音频路径 → 点「克隆音色」→ 断 POST 体。
 * 本地轨对声音克隆按设计响亮拒（501 `SPEECH_TRACK_UNSUPPORTED`，R14 已锁）；
 * 本组控件的末跳是**请求体**（派单口径），501 作为真实回执一并记证。
 */
async function runCloneFlagCase(
  page: Page,
  flag: "noise" | "volume" | "watermark",
): Promise<void> {
  const fixtures = ensureMediaFixtures();
  const audioRel = relativeToWorkspace(fixtures.cloneInput);
  const expected: CloneRequestParams = {
    audio_path: audioRel,
    need_noise_reduction: flag === "noise",
    need_volume_normalization: flag === "volume",
    aigc_watermark: flag === "watermark",
  };
  const checkboxId =
    flag === "noise"
      ? "voice-clone-noise"
      : flag === "volume"
        ? "voice-clone-volume"
        : "voice-clone-watermark";

  await bootVoicePanel(page);

  // 跳 1：勾选（onChange → state）。
  const checkbox = ui(page, checkboxId);
  await expect(checkbox).toBeVisible();
  await checkbox.check();
  await expect(checkbox).toBeChecked();

  // 跳 2：填真实声音克隆输入路径（工作区相对）。
  await ui(page, "voice-clone-audio").fill(audioRel);
  await expect(ui(page, "voice-clone-audio")).toHaveValue(audioRel);

  // 跳 3：点「克隆音色」→ POST /api/speech/voice_clone。
  const cloneResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/speech/voice_clone" &&
      (response.request().postData() ?? "").includes(audioRel),
  );
  await ui(page, "voice-clone-run").click();
  const response = await cloneResponse;

  // 跳 4（末跳·请求体）：三个布尔逐键——本次勾的那一维为 true，其余显式 false。
  expect(response.request().postDataJSON()).toEqual(expected);

  // 末跳·真实回执（本地轨）：501 两键信封；不当成功面写。
  const text = await response.text();
  expect(response.status(), `POST /api/speech/voice_clone -> ${text}`).toBe(501);
  const body = JSON.parse(text) as { code?: string; message?: string };
  expect(body.code).toBe("SPEECH_TRACK_UNSUPPORTED");
  expect(typeof body.message).toBe("string");
}

test("【入口·素材库/音色】W-318 voice-clone-noise：勾「降噪」→ POST 体 need_noise_reduction:true（另两键 false）", async ({
  page,
}) => {
  await runCloneFlagCase(page, "noise");
});

test("【入口·素材库/音色】W-319 voice-clone-volume：勾「音量归一」→ POST 体 need_volume_normalization:true（另两键 false）", async ({
  page,
}) => {
  await runCloneFlagCase(page, "volume");
});

test("【入口·素材库/音色】W-320 voice-clone-watermark：勾「AIGC 水印」→ POST 体 aigc_watermark:true（另两键 false）", async ({
  page,
}) => {
  await runCloneFlagCase(page, "watermark");
});

// ═════════════════════════════════════════════════════════════════════════
// W-360 项目列表失败重试
// ═════════════════════════════════════════════════════════════════════════

test("【入口·项目库】W-360 projects-retry：断网刷新→失败态→恢复网络→点「重试」→新 GET 200＋行上屏", async ({
  page,
}) => {
  const project = await createProjectFixture(`b3w360-${RUN_TAG}`);

  // 跳 0：首屏列表真实读出（含本次项目卡）。
  await bootProjects(page);
  const rowName = page
    .locator('[data-testid="projects-row-name"]')
    .filter({ hasText: project.name });
  await expect(rowName).toBeVisible();

  // 跳 1：真实传输层断网 → 点「刷新」→ GET 失败 → 失败态（projects-error＋重试钮）。
  await page.context().setOffline(true);
  const failedRequest = page.waitForEvent(
    "requestfailed",
    (request) =>
      request.method() === "GET" && gatewayPath(request.url()) === "/api/projects",
  );
  await actionUi(page, "projects-refresh").click();
  await failedRequest;
  await expect(ui(page, "projects-error")).toBeVisible();
  await page.context().setOffline(false);

  // 跳 2：点「重试」→ 第二发真 GET 200。
  const retryResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/projects" &&
      response.status() === 200,
  );
  await ui(page, "projects-panel")
    .getByRole("button", { name: "重试", exact: true })
    .click();
  const response = await retryResponse;
  const body = (await response.json()) as { projects?: Array<{ name?: string }> };
  expect(response.status(), "GET /api/projects（重试）").toBe(200);
  expect(body.projects?.some((row) => row.name === project.name)).toBe(true);

  // 末跳·UI：失败态消失、本次项目行上屏。
  await expect(ui(page, "projects-error")).toHaveCount(0);
  await expect(rowName).toBeVisible();
  await expect(ui(page, "projects-list")).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// W-364 项目资产失败重试
// ═════════════════════════════════════════════════════════════════════════

test("【入口·项目详情】W-364 project-assets-retry：断网刷新→资产失败态→恢复网络→重试→第二发 scan-media 200＋资产卡上屏", async ({
  page,
}) => {
  const project = await createProjectFixture(`b3w364-${RUN_TAG}`);
  const mediaName = `b3-media-${RUN_TAG}.png`;
  writeTinyPng(path.join(project.dir, mediaName));

  const isProjectScan = (response: Response): boolean => {
    if (response.request().method() !== "GET") return false;
    if (gatewayPath(response.url()) !== "/api/files/scan-media") return false;
    return new URL(response.url()).searchParams.get("dir") === project.dir;
  };

  // 跳 0：直接进详情页；首屏 listProjects ＋ 首发生 scan-media 都真实 200。
  const firstList = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/projects" &&
      response.status() === 200,
  );
  const firstScan = page.waitForResponse(
    (response) => isProjectScan(response) && response.status() === 200,
  );
  await page.goto(`${BASE_URL}/#/projects/${encodeURIComponent(project.dir)}`);
  await firstList;
  const scan = await firstScan;
  const scanBody = (await scan.json()) as { files?: Array<{ name?: string }> };
  expect(scan.status(), "scan-media（首屏）").toBe(200);
  expect(scanBody.files?.some((file) => file.name === mediaName)).toBe(true);
  await expect(ui(page, "project-assets-card").filter({ hasText: mediaName })).toBeVisible();

  // 跳 1：真实断网 → 点资产区刷新 → scan-media 失败 → 资产失败态（error＋重试）。
  await page.context().setOffline(true);
  const failedScan = page.waitForEvent(
    "requestfailed",
    (request) =>
      request.method() === "GET" &&
      gatewayPath(request.url()) === "/api/files/scan-media" &&
      new URL(request.url()).searchParams.get("dir") === project.dir,
  );
  await actionUi(page, "local-assets.refresh").click();
  await failedScan;
  await expect(ui(page, "project-assets-error")).toBeVisible();
  await page.context().setOffline(false);

  // 跳 2：点失败态「重试」→ 第二发真 scan-media 200。
  const retryScan = page.waitForResponse(
    (response) => isProjectScan(response) && response.status() === 200,
  );
  await ui(page, "project-assets-error")
    .getByRole("button", { name: "重试", exact: true })
    .click();
  const secondScan = await retryScan;
  const secondBody = (await secondScan.json()) as { files?: Array<{ name?: string }> };
  expect(secondScan.status(), "scan-media（重试）").toBe(200);
  expect(secondBody.files?.some((file) => file.name === mediaName)).toBe(true);

  // 末跳·UI：失败态卸载、资产卡回来（href 指向原件）。
  await expect(ui(page, "project-assets-error")).toHaveCount(0);
  const card = ui(page, "project-assets-card").filter({ hasText: mediaName });
  await expect(card).toBeVisible();
  const href = await card.getAttribute("href");
  expect(href).toContain("/api/local-file?path=");
});

// ═════════════════════════════════════════════════════════════════════════
// W-216 ComfyUI 删除框取消
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】W-216 comfyui-library-delete-cancel：点删除→框上屏→点「取消」→框卸载＋卡仍在＋零 DELETE", async ({
  page,
}) => {
  const workflowId = `b3w216-${RUN_TAG}`;
  const title = `B3 删除框取消 ${RUN_TAG}`;
  seedWorkflow(workflowId, title);
  await bootWorkflows(page);
  const card = page.locator(
    `[data-testid="comfyui-library-card"][data-workflow-id="${workflowId}"]`,
  );
  await expect(card).toBeVisible({ timeout: 15_000 });

  // 从点删除开始计数：只数 DELETE（取消不应发任何删除请求）。
  let deleteRequests = 0;
  const onRequest = (request: Request) => {
    if (
      request.method() === "DELETE" &&
      gatewayPath(request.url()).startsWith("/api/comfyui/workflows/")
    ) {
      deleteRequests += 1;
    }
  };
  page.on("request", onRequest);

  // 跳 1：点卡上「删除工作流」→ 确认框上屏。
  // P-305 卡片化后删除钮收进卡上「更多」菜单（`comfyui-library-more-*`）：先展开菜单，
  // 删除钮才挂载（Radix 菜单内容只在展开时进 DOM）。
  await page.locator(`[data-testid="comfyui-library-more-${workflowId}"]`).click();
  await page.locator(`[data-testid="comfyui-library-delete-${workflowId}"]`).click();
  const dialog = ui(page, "comfyui-library-delete-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText(title);

  // 跳 2：点「取消」（框内那颗钮没有 testid；用框内 role+可见名精确寻址）。
  await dialog.getByRole("button", { name: "取消", exact: true }).click();
  await expect(dialog).toHaveCount(0);

  // 末跳·UI：卡片仍在。
  await expect(card).toBeVisible();
  await expect(ui(page, "comfyui-library-notice")).toHaveCount(0);

  // 末跳·零 DELETE：留半秒观察窗（取消是纯本地 state 翻转，不应有任何删除）。
  await page.waitForTimeout(500);
  page.off("request", onRequest);
  expect(deleteRequests, "取消删除框后不许发 DELETE").toBe(0);

  // 末跳·盘：库文件与货单都还在。
  expect(fs.existsSync(path.join(WORKFLOW_LIBRARY_DIR, `${workflowId}.json`))).toBe(true);
  expect(fs.existsSync(path.join(WORKFLOW_LIBRARY_DIR, `${workflowId}.manifest.json`))).toBe(
    true,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// W-295 嵌入「替换」勾选
// ═════════════════════════════════════════════════════════════════════════

test("【入口·画布卡】W-295 嵌入 replace 口径：画布卡固定 replace:false；旧「替换原音轨」勾选已随 P-304 撤", async ({
  page,
}) => {
  const fixtures = ensureMediaFixtures();
  const videoRel = relativeToWorkspace(fixtures.videoWithAudio);
  const audioRel = relativeToWorkspace(fixtures.audio);
  seedEmbedCanvas(videoRel, audioRel);
  await bootCanvas(page);

  // ★ P-304 判词：卡上不做第二套高级开关 ⇒ 旧面板与旧勾选控件都不再存在。
  // 这不是"测不到"：下面仍逐键断言新契约（replace:false），并断言旧控件缺席。
  expect(await page.locator('[data-testid="media-edit-embed-replace"]').count()).toBe(0);
  expect(await page.locator('[data-testid="media-edit-panel"]').count()).toBe(0);

  const target = canvasCard(page, "W295主片");
  const nodeId = await cardNodeId(target);
  // ★ P-304 后：连线加工按钮在卡面「详细编辑」窗的「编辑工具」分区里（卡面不再直接画）。
  await target.locator('[data-testid="media-node-detail-open"]').click();
  const detailDialog = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(detailDialog).toBeVisible({ timeout: 20_000 });
  const embedButton = detailDialog.locator('[data-testid="media-node-edit-embed-audio"]');
  await expect(embedButton).toBeVisible();
  await expect(embedButton).toBeEnabled();

  const responsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/edit/embed-audio",
  );
  await embedButton.click();
  const response = await responsePromise;

  // 跳 4（末跳·请求体）：画布卡 embed 契约＝replace:false（混音是安全侧），
  // filename／source_node_id 由卡派生（旧面板的三格路径/名字输入已撤）。
  expect(response.request().postDataJSON()).toEqual({
    video_path: videoRel,
    audio_path: audioRel,
    filename: `embed-${nodeId}`,
    replace: false,
    source_node_id: nodeId,
  });

  // 跳 5（末跳·接口＋盘）：201 {ok,path}；真 ffmpeg 产物落盘。
  const text = await response.text();
  expect(response.status(), `POST /api/edit/embed-audio -> ${text}`).toBe(201);
  const payload = JSON.parse(text) as { ok?: boolean; path?: string };
  expect(payload.ok).toBe(true);
  expect(typeof payload.path).toBe("string");
  const outputAbsolute = absoluteFromWorkspace(payload.path as string);
  assertUnderIsolationRoot(outputAbsolute, "embed output");
  await expect.poll(() => fs.existsSync(outputAbsolute), { timeout: 15_000 }).toBe(true);
  expect(fs.statSync(outputAbsolute).size).toBeGreaterThan(0);

  // 末跳·UI：卡面回执带完整路径＋「成品回到画布」（旧面板出料行已随宿主撤）。
  const note = ui(page, "media-node-edit-video-note");
  await expect(note).toContainText(payload.path as string);
  await expect(note).toContainText("成品回到画布");
});
