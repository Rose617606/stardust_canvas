/**
 * 层 2 · 控件全量 · P-304 迁移版（画布卡入口）
 *
 * ## 宿主从哪搬到哪（2026-10-28，P-304）
 *
 * 旧宿主：`web/src/shell/pages/OutputsPage.tsx` 下半的 `MediaEditPanel`（15 个控件）。
 * 用户 2026-10-27 手测判词「看任务进度没有问题，但是二次加工，应该在画布中进行」⇒
 * 成片台只留生成观测；二次加工迁回画布：
 * - 抽音/转写＝视频卡按钮（本来就有）；
 * - 拼接/合音/对口型＝视频卡的**连线加工**（`edit/connectOps.ts`）；
 * - **音频⊕音频也是拼接**（e1 2026-10-28 裁定）：音频卡上画「拼接」，产物登记音频卡，
 *   容器扩展名 `.mp4` 不参与判定。
 *
 * ## 15 个旧控件 → 新入口的映射（逐条，不留静默删）
 *
 * | 旧控件 | 新入口／断言 |
 * |---|---|
 * | `media-edit-concat-paths` | 上游边即输入 ⇒ 拼接体 `video_paths` 逐字（本文件①②） |
 * | `media-edit-concat-scale` | 控件已撤（固定 `first`）⇒ 断言体内 `scale_mode:"first"`＋产物首段尺寸 |
 * | `media-edit-concat-filename` | 控件已撤（派生 `concat-<nodeId>`）⇒ 断言体内 filename／落点 |
 * | `media-edit-submit-concat` | 视频卡「拼接」按钮（本文件①）＋ **音频卡「拼接」**（本文件④） |
 * | `media-edit-embed-video/audio/filename/submit` | 上游音频边＋视频卡「合成音视频」（本文件⑤⑥）；filename 派生 `embed-<nodeId>`；`replace` 固定 false |
 * | `media-edit-lipsync-video/audio/filename/submit` | 上游音频边＋视频卡「对口型」对话框（本文件⑦⑧）；P-318 三条逐格 |
 * | `media-edit-asr-audio/language/submit` | 视频卡「字幕生成」（本文件⑨⑩）；卡上走 mediakit/whisper，产物是 **SRT 文件**（不是面板的 text/segments） |
 * | （P-304 增量）输出名 | 卡上「输出名」格（本文件③b）：**已知扩展名剥离**（x.mp4→x）＋逐字进体/落盘（中文/大小写/**空格**）＋同名重跑 `_1`；空/纯空白回落默认；非法字符/纯点号/只写扩展名禁用且零请求 |
 * | （修单 §二.1）口型需云端 | 对话框顶部前置提示（本文件⑨⑩）＋卡上钮 `title`；提交前可见，不靠 500 |
 *
 * ## 真实环境（不 mock、不 `page.route`）
 *
 * - 真 HTTP：Playwright → vite（`E2E_BASE_URL`，端口 5325）`/canvas-api` 代理 →
 *   隔离网关（`E2E_GATEWAY_URL`，端口 8915）；写测试从 `backend.log` 读本次 access 行。
 * - 真磁盘：拼接/嵌入由**真 ffmpeg** 写 `<workspace>/output_files/media_edit/*.mp4`；
 *   断言文件存在、字节数、ffprobe 宽高/时长/音轨。
 * - 真 SQLite：`<workspace>/.stardust/index.sqlite` 的 `assets` / `asset_dependencies`；
 *   **音频⊕音频那条断言 `metadata.__type == "audio"`**（e1 裁定的落点）。
 * - 真画布：产物节点写回 `canvas.json`；音频拼接那条断言节点 `type == "audio"`。
 * - ASR 成功支要求本地 worker 已起（随包外置的 asr_local 组件，缺省 7861）；
 *   worker 的 `LOCAL_WORKER_ALLOWED_ROOT` 与本 spec 的隔离根同源。未起即**响亮失败**。
 *
 * ## 环境变量（runner 侧必须给）
 * - `E2E_BASE_URL=http://localhost:5325`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8915`
 * - `E2E_CANVAS_JSON=<ROOT>/ws-run3/canvas.json`
 * - `E2E_ISOLATION_ROOT=<隔离根>/p304-e2e`（示例）
 *
 * ## 定位器口径
 *
 * 画布卡是 React Flow 节点：卡根 `[data-testid="canvas-media-node"]` 按**卡名**定位；
 * 卡上的操作钮是 `[data-testid="media-node-edit-<op>"]`；节点 id 从 RF 包装盒的
 * `data-id` 读（请求体里的 `source_node_id` 必须与它逐字相同）。
 */

import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Locator, type Page, type Response } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated P-304 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const OUTPUT_DIR = path.join(WORKSPACE_DIR, "output_files", "media_edit");
const FIXTURE_DIR = path.join(WORKSPACE_DIR, "r13-fixtures");
const VAULT_DB = path.join(WORKSPACE_DIR, ".stardust", "index.sqlite");
const BACKEND_LOG = path.join(ISOLATION_ROOT, "logs", "backend.log");

/** 开发树里的两份 ffmpeg —— 与网关 `vendor/ffmpeg` 兜底**同一份**。 */
const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const FFMPEG = path.resolve(SPEC_DIR, "../../../vendor/ffmpeg/ffmpeg.exe");
const FFPROBE = path.resolve(SPEC_DIR, "../../../vendor/ffmpeg/ffprobe.exe");

/** 本进程唯一标签：产物名、fixture 名都用它区分（重跑不撞车）。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

// ── 隔离根断言（写路径越界即红）────────────────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the P-304 isolation root.\n  path: ${resolved}\n  root: ${root}`,
    );
  }
}

// ── 页面小件 ─────────────────────────────────────────────────────────

function ui(page: Page, testId: string) {
  return page.locator(`[data-testid="${testId}"]`);
}

function canvasCard(page: Page, name: string): Locator {
  return page
    .locator('[data-testid="canvas-media-node"]')
    .filter({ hasText: name })
    .first();
}

/** 卡片所在 React Flow 包装盒的节点 id（请求体里的 `source_node_id` 必须是它）。 */
async function nodeIdOf(card: Locator): Promise<string> {
  const id = await card.evaluate((element) => {
    const wrapper = element.closest("[data-id]");
    return wrapper === null ? null : wrapper.getAttribute("data-id");
  });
  if (typeof id !== "string" || id === "") {
    throw new Error("canvas card has no React Flow data-id");
  }
  return id;
}

/** 起画布并等卡上屏（卡数由调用方再断）。 */
async function bootCanvas(page: Page): Promise<void> {
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
  await page.goto(`${BASE_URL}/#/workspace`);
  await page.waitForSelector('[data-testid="canvas-media-node"]', { timeout: 30_000 });
}

/** 2026-10-30 起连线加工/输出名控件迁入详情窗；卡面只留「详细编辑」入口。 */
async function openMediaDetail(page: Page, card: Locator): Promise<Locator> {
  await card.locator('[data-testid="media-node-detail-open"]').click();
  const dialog = ui(page, "media-node-detail-dialog");
  await expect(dialog).toBeVisible();
  return dialog;
}

// ── 画布种子（每个用例一份，写进隔离工作区）────────────────────────────

interface SeedNode {
  id: string;
  type: "video" | "audio";
  name: string;
  path: string;
}

interface SeedEdge {
  source: string;
  target: string;
}

function sizeFor(type: "video" | "audio") {
  // 视频卡高一点，让卡内三排按钮（超分/音频分离/字幕生成 ＋ 连线三条）一次可见；
  // 尺寸是用户的节点属性（可缩放），测试里给足高度只为操作可达。
  return type === "video" ? { width: 350, height: 440 } : { width: 350, height: 260 };
}

function seedCanvas(nodes: SeedNode[], edges: SeedEdge[]): void {
  const doc = {
    version: 1,
    mode: "workflow",
    nodes: nodes.map((node, index) => {
      const size = sizeFor(node.type);
      const position = { x: 80 + (index % 2) * 460, y: 80 + Math.floor(index / 2) * 500 };
      return {
        id: node.id,
        type: node.type,
        position,
        positions: { workflow: position },
        size,
        sizes: { workflow: size },
        data: { name: node.name, path: node.path },
      };
    }),
    edges: edges.map((edge) => ({
      id: `${edge.source}->${edge.target}`,
      source: edge.source,
      target: edge.target,
      type: "default",
      data: {},
    })),
  };
  fs.writeFileSync(CANVAS_JSON, JSON.stringify(doc, null, 2), "utf8");
}

function readCanvas(): {
  nodes: Array<{ id: string; type: string; data?: { path?: string } }>;
  edges: Array<{ source: string; target: string; type?: string }>;
} {
  return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as ReturnType<typeof readCanvas>;
}

async function waitForProductNode(relativePath: string): Promise<void> {
  await expect
    .poll(
      () => {
        try {
          return readCanvas().nodes.some((node) => node.data?.path === relativePath);
        } catch {
          return false;
        }
      },
      { timeout: 15_000 },
    )
    .toBe(true);
}

// ── 本地 ASR worker（成功支的前置；未起即响亮失败）──────────────────────

const ASR_WORKER_URL = (
  process.env.E2E_ASR_WORKER_URL ?? "http://127.0.0.1:7861"
).replace(/\/+$/, "");

async function requireAsrWorker(): Promise<void> {
  let health: { status?: unknown; available?: unknown };
  try {
    const response = await fetch(`${ASR_WORKER_URL}/health`);
    expect(response.status, `GET ${ASR_WORKER_URL}/health`).toBe(200);
    health = (await response.json()) as typeof health;
  } catch (error) {
    throw new Error(
      `本地 ASR worker 未起（${ASR_WORKER_URL}）：先起本地 ASR worker（asr_local 服务），` +
        `并把 LOCAL_WORKER_ALLOWED_ROOT 指到隔离根。原始错误：${String(error)}`,
    );
  }
  expect(health.status, "ASR worker /health.status").toBe("ok");
  expect(health.available, "ASR worker 引擎可用").toBe(true);
}

// ── 媒体 fixture（真 ffmpeg；只在隔离根下写）────────────────────────────

interface MediaProbe {
  durationSeconds: number;
  width: number | null;
  height: number | null;
  audioCodec: string | null;
  videoCodec: string | null;
}

function runFfmpeg(args: string[]): void {
  const result = spawnSync(FFMPEG, ["-hide_banner", "-loglevel", "error", ...args], {
    encoding: "utf8",
  });
  if (result.status !== 0) {
    throw new Error(`fixture ffmpeg failed (${result.status}): ${result.stderr}`);
  }
}

function probeMedia(absolutePath: string): MediaProbe {
  const result = spawnSync(
    FFPROBE,
    [
      "-v", "error", "-print_format", "json", "-show_streams", "-show_format", absolutePath,
    ],
    { encoding: "utf8" },
  );
  if (result.status !== 0) {
    throw new Error(`ffprobe failed (${result.status}): ${result.stderr}`);
  }
  const parsed = JSON.parse(result.stdout) as {
    streams?: Array<{ codec_type?: string; codec_name?: string; width?: number; height?: number }>;
    format?: { duration?: string };
  };
  const video = parsed.streams?.find((stream) => stream.codec_type === "video");
  const audio = parsed.streams?.find((stream) => stream.codec_type === "audio");
  return {
    durationSeconds: Number(parsed.format?.duration ?? 0),
    width: video?.width ?? null,
    height: video?.height ?? null,
    audioCodec: audio?.codec_name ?? null,
    videoCodec: video?.codec_name ?? null,
  };
}

interface Fixtures {
  /** 320×240、1s、无音轨。 */
  smallVideo: string;
  /** 640×360、1s、无音轨（与 small 不同尺寸 ⇒ 拼接走 filter 支）。 */
  largeVideo: string;
  /** 320×240、1s、带 AAC 音轨（嵌入的"有原声"支 ⇒ amix）。 */
  videoWithAudio: string;
  /** 1s 正弦波 wav（ASR 的合成素材）。 */
  audio: string;
  /** zh-CN 语音合成的 16k 单声道 wav（ASR 成功支）。 */
  speechAudio: string;
  /** 1s 正弦波 mp3（音频⊕音频拼接；wav 在 mp4 容器里 copy 不了）。 */
  audioMp3: string;
  /** 语音 mp3（音频⊕音频拼接）。 */
  speechMp3: string;
  /** 320×240、4s、带语音 AAC 音轨（卡片「字幕生成」的成功支）。 */
  speechVideo: string;
}

function relativeToWorkspace(absolutePath: string): string {
  return path.relative(WORKSPACE_DIR, absolutePath).split(path.sep).join("/");
}

function absoluteFromWorkspace(relativePath: string): string {
  return path.join(WORKSPACE_DIR, ...relativePath.split("/"));
}

function synthesizeSpeech(target: string): void {
  const script = [
    "$ErrorActionPreference = 'Stop'",
    "Add-Type -AssemblyName System.Speech",
    "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer",
    "$zh = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'zh-CN' -and $_.Enabled } | Select-Object -First 1",
    "if ($null -eq $zh) { Write-Error 'no zh-CN voice installed'; exit 2 }",
    "$synth.SelectVoice($zh.VoiceInfo.Name)",
    "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, ([System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen), ([System.Speech.AudioFormat.AudioChannel]::Mono))",
    "$synth.SetOutputToWaveFile($env:R13_TTS_OUT, $fmt)",
    "$synth.Speak('大家好，今天天气很好，我们出去散步。')",
    "$synth.Dispose()",
  ].join("\n");
  const result = spawnSync("powershell", ["-NoProfile", "-NonInteractive", "-Command", script], {
    encoding: "utf8",
    env: { ...process.env, R13_TTS_OUT: target },
  });
  if (result.status !== 0) {
    throw new Error(
      `speech fixture 合成失败（exit=${String(result.status)}）：${result.stderr ?? ""}`,
    );
  }
}

function ensureFixtures(): Fixtures {
  fs.mkdirSync(FIXTURE_DIR, { recursive: true });
  const smallVideo = path.join(FIXTURE_DIR, "r13-small.mp4");
  const largeVideo = path.join(FIXTURE_DIR, "r13-large.mp4");
  const videoWithAudio = path.join(FIXTURE_DIR, "r13-video-audio.mp4");
  const audio = path.join(FIXTURE_DIR, "r13-audio.wav");
  const speechAudio = path.join(FIXTURE_DIR, "r13-speech.wav");
  const audioMp3 = path.join(FIXTURE_DIR, "r13-audio.mp3");
  const speechMp3 = path.join(FIXTURE_DIR, "r13-speech.mp3");
  const speechVideo = path.join(FIXTURE_DIR, "r13-speech.mp4");

  if (!fs.existsSync(smallVideo)) {
    runFfmpeg(["-f", "lavfi", "-i", "color=c=red:s=320x240:d=1:r=15", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-y", smallVideo]);
  }
  if (!fs.existsSync(largeVideo)) {
    runFfmpeg(["-f", "lavfi", "-i", "color=c=blue:s=640x360:d=1:r=15", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-y", largeVideo]);
  }
  if (!fs.existsSync(videoWithAudio)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "color=c=green:s=320x240:d=1:r=15",
      "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
      "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac", "-shortest", "-y", videoWithAudio,
    ]);
  }
  if (!fs.existsSync(audio)) {
    runFfmpeg(["-f", "lavfi", "-i", "sine=frequency=880:sample_rate=44100:duration=1", "-c:a", "pcm_s16le", "-y", audio]);
  }
  if (!fs.existsSync(speechAudio)) {
    synthesizeSpeech(speechAudio);
  }
  if (!fs.existsSync(audioMp3)) {
    runFfmpeg(["-i", audio, "-c:a", "libmp3lame", "-b:a", "128k", "-y", audioMp3]);
  }
  if (!fs.existsSync(speechMp3)) {
    runFfmpeg(["-i", speechAudio, "-c:a", "libmp3lame", "-b:a", "128k", "-y", speechMp3]);
  }
  if (!fs.existsSync(speechVideo)) {
    runFfmpeg([
      "-f", "lavfi", "-i", "color=c=purple:s=320x240:d=4:r=15",
      "-i", speechAudio,
      "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac", "-shortest", "-y", speechVideo,
    ]);
  }

  for (const file of [
    smallVideo, largeVideo, videoWithAudio, audio, speechAudio, audioMp3, speechMp3, speechVideo,
  ]) {
    assertUnderIsolationRoot(file, `fixture ${path.basename(file)}`);
    if (!fs.existsSync(file) || fs.statSync(file).size === 0) {
      throw new Error(`fixture missing or empty: ${file}`);
    }
  }
  return {
    smallVideo, largeVideo, videoWithAudio, audio, speechAudio, audioMp3, speechMp3, speechVideo,
  };
}

// ── 真 SQLite 读（跑测侧另起 node 进程）────────────────────────────────

const DB_QUERY_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]%OPTS%);",
  "const row=db.prepare(process.argv[2]).get(...process.argv.slice(3));",
  "process.stdout.write(JSON.stringify(row ?? null));",
].join("");

const DB_ALL_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]%OPTS%);",
  "const rows=db.prepare(process.argv[2]).all(...process.argv.slice(3));",
  "process.stdout.write(JSON.stringify(rows));",
].join("");

function runDbScript(script: string, options: string, sql: string, params: (string | number)[]): string {
  return execFileSync(
    process.execPath,
    ["-e", script.replace("%OPTS%", options), VAULT_DB, sql, ...params.map(String)],
    { encoding: "utf8" },
  );
}

function queryDbRow<T>(sql: string, params: (string | number)[]): T | null {
  if (!fs.existsSync(VAULT_DB)) {
    throw new Error(`vault SQLite 不存在：${VAULT_DB}`);
  }
  try {
    return JSON.parse(runDbScript(DB_QUERY_SCRIPT, ",{readOnly:true}", sql, params)) as T | null;
  } catch {
    return JSON.parse(runDbScript(DB_QUERY_SCRIPT, "", sql, params)) as T | null;
  }
}

function queryDbRows<T>(sql: string, params: (string | number)[]): T[] {
  if (!fs.existsSync(VAULT_DB)) {
    throw new Error(`vault SQLite 不存在：${VAULT_DB}`);
  }
  try {
    return JSON.parse(runDbScript(DB_ALL_SCRIPT, ",{readOnly:true}", sql, params)) as T[];
  } catch {
    return JSON.parse(runDbScript(DB_ALL_SCRIPT, "", sql, params)) as T[];
  }
}

interface AssetRow {
  id: string;
  path: string;
  status: string;
  size: number;
  name: string;
  metadata: string | null;
}

interface DependencyRow {
  child_id: string;
  parent_id: string | null;
  role: string;
  input_index: number | null;
}

function assetRowByPath(relativePath: string): AssetRow | null {
  return queryDbRow<AssetRow>(
    "SELECT id, path, status, size, name, metadata FROM assets WHERE path = ?",
    [relativePath],
  );
}

function assetTypeOf(row: AssetRow): unknown {
  if (row.metadata === null) return null;
  try {
    return (JSON.parse(row.metadata) as Record<string, unknown>).__type ?? null;
  } catch {
    return null;
  }
}

function dependenciesOf(childId: string): DependencyRow[] {
  return queryDbRows<DependencyRow>(
    "SELECT child_id, parent_id, role, input_index FROM asset_dependencies"
      + " WHERE child_id = ? ORDER BY input_index ASC",
    [childId],
  );
}

// ── HTTP 身份（浏览器 URL → 网关真实路径；vite 代理前缀剥离）──────────────

const GATEWAY_PROXY_PREFIX = "/canvas-api";

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  if (pathname.startsWith(GATEWAY_PROXY_PREFIX)) {
    return pathname.slice(GATEWAY_PROXY_PREFIX.length);
  }
  return pathname;
}

function isEditResponse(response: Response, apiPath: string): boolean {
  return response.request().method() === "POST" && gatewayPath(response.url()) === apiPath;
}

// ── backend.log 证据（本次请求的 access 行；按点击前字节偏移截取）──────────

function logOffset(): number {
  try {
    return fs.statSync(BACKEND_LOG).size;
  } catch {
    return 0;
  }
}

function readLogSince(offset: number): string {
  try {
    return fs.readFileSync(BACKEND_LOG).subarray(offset).toString("utf8");
  } catch {
    return "";
  }
}

async function expectAccessLine(offset: number, lineFragment: string, status: number): Promise<void> {
  await expect
    .poll(() => readLogSince(offset).includes(`"${lineFragment} HTTP/1.1" ${status}`), {
      timeout: 10_000,
    })
    .toBe(true);
}

// ── 常量 ────────────────────────────────────────────────────────────

const CONCAT_API = "/api/edit/concatenate-videos";
const EMBED_API = "/api/edit/embed-audio";
const LIPSYNC_API = "/api/edit/lip-sync";
const ASR_MEDIAKIT_API = "/api/edit/asr-mediakit";

const NOTE_CONTAINS = "成品回到画布";
const LIPSYNC_CLOUD_ONLY_MESSAGE = "对口型需要云端版本";

const VIDEO_NOTE_TESTID = "media-node-edit-video-note";
const AUDIO_NOTE_TESTID = "media-node-edit-audio-note";
const VIDEO_BLOCK_TESTID = "media-node-edit-video";
const AUDIO_BLOCK_TESTID = "media-node-edit-audio";

// ── 启动断言 + fixture 准备（每个 worker 一次）──────────────────────────

test.beforeAll(async () => {
  assertUnderIsolationRoot(WORKSPACE_DIR, "workspace dir");
  assertUnderIsolationRoot(OUTPUT_DIR, "media edit output dir");
  assertUnderIsolationRoot(FIXTURE_DIR, "fixture dir");
  assertUnderIsolationRoot(VAULT_DB, "vault SQLite");
  assertUnderIsolationRoot(BACKEND_LOG, "backend log");
  expect(fs.existsSync(FFMPEG), `vendor ffmpeg missing: ${FFMPEG}`).toBe(true);
  expect(fs.existsSync(FFPROBE), `vendor ffprobe missing: ${FFPROBE}`).toBe(true);
  ensureFixtures();
});

// ══════════════════════════════════════════════════════════════════════
// ① 视频卡拼接：上游边即输入（旧 concat-paths/scale/filename/submit 的合并位）
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】拼接：上游视频连线即输入 → 体逐字 → ffmpeg 写盘 → 资产/依赖 → 卡面回执", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  const main = relativeToWorkspace(fixtures.smallVideo);
  const upstream = relativeToWorkspace(fixtures.largeVideo);
  seedCanvas(
    [
      { id: "v-main", type: "video", name: "R13主片", path: main },
      { id: "v-up", type: "video", name: "R13副片", path: upstream },
    ],
    [{ source: "v-up", target: "v-main" }],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);
  const button = detail.locator('[data-testid="media-node-edit-concat"]');
  await expect(button).toBeEnabled();
  const nodeId = await nodeIdOf(target);

  const offset = logOffset();
  const responsePromise = page.waitForResponse((response) => isEditResponse(response, CONCAT_API));
  await button.click();
  const response = await responsePromise;
  expect(response.status(), await response.text()).toBe(201);

  // 体：卡是第一段、上游按连线序；scale 固定 first；filename 派生；source_node_id 是卡 id。
  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body).toEqual({
    video_paths: [main, upstream],
    scale_mode: "first",
    filename: `concat-${nodeId}`,
    source_node_id: nodeId,
  });

  const payload = (await response.json()) as { ok: boolean; path: string };
  expect(payload.ok).toBe(true);
  expect(payload.path).toBe(`output_files/media_edit/concat-${nodeId}.mp4`);

  // 真写盘：首段 320×240（scale=first）＋ 两段时长。
  const outputAbsolute = absoluteFromWorkspace(payload.path);
  assertUnderIsolationRoot(outputAbsolute, "concat output");
  await expect.poll(() => fs.existsSync(outputAbsolute), { timeout: 15_000 }).toBe(true);
  const outputSize = fs.statSync(outputAbsolute).size;
  expect(outputSize).toBeGreaterThan(0);
  const probe = probeMedia(outputAbsolute);
  expect(probe.width).toBe(320);
  expect(probe.height).toBe(240);
  expect(probe.durationSeconds).toBeGreaterThan(1.5);

  // 资产行 + 两条 source 依赖。★ 轮询 size：资产 watcher 可能先扫到写了一半的产物
  // （入册 size=0），下一轮 reconcile 才按最终 size 修正——读一次就断 size 会假红
  // （2026-10-28 真机逮到过：expected 2615，received 0）。
  await expect
    .poll(
      () => {
        const row = assetRowByPath(payload.path);
        return row === null ? null : { status: row.status, size: row.size };
      },
      { timeout: 15_000 },
    )
    .toEqual({ status: "active", size: outputSize });
  const asset = assetRowByPath(payload.path);
  expect(asset, `assets 行缺失：${payload.path}`).not.toBeNull();
  const dependencies = dependenciesOf(asset!.id);
  expect(dependencies.map((row) => row.role)).toEqual(["source", "source"]);
  expect(dependencies.map((row) => row.input_index)).toEqual([0, 1]);

  // 卡面回执：产物路径 + "成品回到画布"；真 HTTP access 行。
  await expect(ui(page, VIDEO_NOTE_TESTID)).toContainText(payload.path);
  await expect(ui(page, VIDEO_NOTE_TESTID)).toContainText(NOTE_CONTAINS);
  await expectAccessLine(offset, "POST /api/edit/concatenate-videos", 201);
});

// ══════════════════════════════════════════════════════════════════════
// ② 多条上游：连线序＝拼接序（旧 concat-paths 的"多行/顺序"位）
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】拼接：多条上游按连线序接在卡后面（三段）", async ({ page }) => {
  const fixtures = ensureFixtures();
  const main = relativeToWorkspace(fixtures.smallVideo);
  const first = relativeToWorkspace(fixtures.largeVideo);
  const second = relativeToWorkspace(fixtures.videoWithAudio);
  seedCanvas(
    [
      { id: "v-main", type: "video", name: "R13主片", path: main },
      { id: "v-a", type: "video", name: "R13上游A", path: first },
      { id: "v-b", type: "video", name: "R13上游B", path: second },
    ],
    [
      { source: "v-a", target: "v-main" },
      { source: "v-b", target: "v-main" },
    ],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);
  const nodeId = await nodeIdOf(target);

  const responsePromise = page.waitForResponse((response) => isEditResponse(response, CONCAT_API));
  await detail.locator('[data-testid="media-node-edit-concat"]').click();
  const response = await responsePromise;
  expect(response.status(), await response.text()).toBe(201);
  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.video_paths).toEqual([main, first, second]);

  const payload = (await response.json()) as { path: string };
  expect(payload.path).toBe(`output_files/media_edit/concat-${nodeId}.mp4`);
  const outputAbsolute = absoluteFromWorkspace(payload.path);
  await expect.poll(() => fs.existsSync(outputAbsolute), { timeout: 15_000 }).toBe(true);
  expect(probeMedia(outputAbsolute).durationSeconds).toBeGreaterThan(2.5);
});

// ══════════════════════════════════════════════════════════════════════
// ③ 禁用：没有上游视频 → 按钮禁用、原因上屏、不发请求
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】拼接：没有上游视频 ⇒ 禁用 ＋ 说清缺什么 ＋ 不发请求", async ({ page }) => {
  const fixtures = ensureFixtures();
  seedCanvas(
    [{ id: "v-main", type: "video", name: "R13主片", path: relativeToWorkspace(fixtures.smallVideo) }],
    [],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);
  const button = detail.locator('[data-testid="media-node-edit-concat"]');
  await expect(button).toBeDisabled();
  await expect(ui(page, VIDEO_BLOCK_TESTID)).toContainText("先把要接的另一段视频卡连线到本卡");

  let concatRequests = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === CONCAT_API) concatRequests += 1;
  });
  await button.click({ force: true, timeout: 1_000 }).catch(() => {});
  expect(concatRequests).toBe(0);
});

// ══════════════════════════════════════════════════════════════════════
// ③b 输出名（P-304 增量验收 §一）：逐字进体/落盘；同名重跑 `_1`
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】输出名：已知扩展名剥离（x.mp4→x）＋中文/大小写/空格保留；同名重跑得 `_1`", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  const main = relativeToWorkspace(fixtures.smallVideo);
  const upstream = relativeToWorkspace(fixtures.largeVideo);
  seedCanvas(
    [
      { id: "v-main", type: "video", name: "R13主片", path: main },
      { id: "v-up", type: "video", name: "R13副片", path: upstream },
    ],
    [{ source: "v-up", target: "v-main" }],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);
  const nodeId = await nodeIdOf(target);
  // 中文＋空格＋大小写混合＋**已知扩展名**（要剥掉，不能出双扩展）；tag 防两跑撞名。
  const outputName = `我的 拼接片 Abc-${RUN_TAG}`;
  const rawName = `${outputName}.mp4`;
  const input = detail.locator('[data-testid="media-node-connect-filename"]');
  await input.fill(rawName);
  await expect(input).toHaveValue(rawName);
  // 输入框保留原样；就近亮「保存名」（不是靠 tooltip 才知道）。
  await expect(ui(page, "media-node-connect-filename-effective")).toContainText(outputName);

  const firstPromise = page.waitForResponse((response) => isEditResponse(response, CONCAT_API));
  await detail.locator('[data-testid="media-node-edit-concat"]').click();
  const first = await firstPromise;
  expect(first.status(), await first.text()).toBe(201);
  const firstBody = first.request().postDataJSON() as Record<string, unknown>;
  expect(firstBody.filename).toBe(outputName); // 扩展名剥离；大小写/中文/空格保留
  const firstPayload = (await first.json()) as { path: string };
  expect(firstPayload.path).toBe(`output_files/media_edit/${outputName}.mp4`); // 单扩展
  const firstAbsolute = absoluteFromWorkspace(firstPayload.path);
  await expect.poll(() => fs.existsSync(firstAbsolute), { timeout: 15_000 }).toBe(true);

  // 同卡同名重跑：后端 `_1` 唯一化，不失败、两个产物都在。
  const secondPromise = page.waitForResponse((response) => isEditResponse(response, CONCAT_API));
  await detail.locator('[data-testid="media-node-edit-concat"]').click();
  const second = await secondPromise;
  expect(second.status(), await second.text()).toBe(201);
  const secondBody = second.request().postDataJSON() as Record<string, unknown>;
  expect(secondBody.filename).toBe(outputName);
  const secondPayload = (await second.json()) as { path: string };
  expect(secondPayload.path).toBe(`output_files/media_edit/${outputName}_1.mp4`);
  const secondAbsolute = absoluteFromWorkspace(secondPayload.path);
  await expect.poll(() => fs.existsSync(secondAbsolute), { timeout: 15_000 }).toBe(true);
  expect(fs.existsSync(firstAbsolute)).toBe(true);
  expect(secondAbsolute).not.toBe(firstAbsolute);
});

test("【画布·视频卡】输出名：非法字符 ⇒ 三条按钮全禁用 ＋ 就近红字 ＋ 零请求", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  seedCanvas(
    [
      { id: "v-main", type: "video", name: "R13主片", path: relativeToWorkspace(fixtures.videoWithAudio) },
      { id: "v-up", type: "video", name: "R13副片", path: relativeToWorkspace(fixtures.smallVideo) },
      { id: "a-up", type: "audio", name: "R13配音", path: relativeToWorkspace(fixtures.audioMp3) },
    ],
    [
      { source: "v-up", target: "v-main" },
      { source: "a-up", target: "v-main" },
    ],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);
  await detail.locator('[data-testid="media-node-connect-filename"]').fill("a/b");

  for (const op of ["concat", "embed-audio", "lip-sync"]) {
    await expect(detail.locator(`[data-testid="media-node-edit-${op}"]`), op).toBeDisabled();
  }
  await expect(ui(page, "media-node-connect-filename-error")).toContainText("文件名不能含");

  let requests = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === CONCAT_API) requests += 1;
  });
  await detail
    .locator('[data-testid="media-node-edit-concat"]')
    .click({ force: true, timeout: 1_000 })
    .catch(() => {});
  expect(requests).toBe(0);
});

// ══════════════════════════════════════════════════════════════════════
// ④ ★ 音频⊕音频 拼接（e1 2026-10-28 裁定：产物登记音频卡，.mp4 不参与判定）
// ══════════════════════════════════════════════════════════════════════

test("【画布·音频卡】拼接：音频⊕音频 → 体两条输入 → 产物登记**音频卡**（不是视频）", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  const first = relativeToWorkspace(fixtures.audioMp3);
  const second = relativeToWorkspace(fixtures.speechMp3);
  seedCanvas(
    [
      { id: "a-main", type: "audio", name: "R13音频一", path: first },
      { id: "a-up", type: "audio", name: "R13音频二", path: second },
    ],
    [{ source: "a-up", target: "a-main" }],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13音频一");
  const detail = await openMediaDetail(page, target);
  const button = detail.locator('[data-testid="media-node-edit-concat"]');
  await expect(button).toBeEnabled();
  const nodeId = await nodeIdOf(target);

  const offset = logOffset();
  const responsePromise = page.waitForResponse((response) => isEditResponse(response, CONCAT_API));
  await button.click();
  const response = await responsePromise;
  expect(response.status(), await response.text()).toBe(201);

  // ★ 请求体：两条输入逐字（键名是后端协议的历史名 `video_paths`，音频也用它）。
  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body).toEqual({
    video_paths: [first, second],
    scale_mode: "first",
    filename: `concat-${nodeId}`,
    source_node_id: nodeId,
  });

  const payload = (await response.json()) as { ok: boolean; path: string };
  expect(payload.ok).toBe(true);
  expect(payload.path).toBe(`output_files/media_edit/concat-${nodeId}.mp4`);
  const outputAbsolute = absoluteFromWorkspace(payload.path);
  await expect.poll(() => fs.existsSync(outputAbsolute), { timeout: 15_000 }).toBe(true);

  // ★ 资产行媒体类型＝audio（库里存 metadata.__type），**扩展名 .mp4 不参与判定**。
  await expect.poll(() => assetRowByPath(payload.path)?.status, { timeout: 10_000 }).toBe("active");
  const asset = assetRowByPath(payload.path);
  expect(asset).not.toBeNull();
  expect(assetTypeOf(asset!)).toBe("audio");
  const dependencies = dependenciesOf(asset!.id);
  expect(dependencies.map((row) => row.role)).toEqual(["source", "source"]);
  expect(dependencies.map((row) => row.input_index)).toEqual([0, 1]);

  // ★ 画布产物节点是**音频卡**，不是视频；挂在卡的 derivation 边上。
  await waitForProductNode(payload.path);
  const canvas = readCanvas();
  const product = canvas.nodes.find((node) => node.data?.path === payload.path);
  expect(product, "产物节点未落画布").not.toBeUndefined();
  expect(product?.type).toBe("audio");
  const edge = canvas.edges.find((item) => item.target === product?.id);
  expect(edge?.source).toBe(nodeId);

  // 卡面回执在**音频块**里；真 HTTP access 行。
  await expect(ui(page, AUDIO_NOTE_TESTID)).toContainText(payload.path);
  await expect(ui(page, AUDIO_NOTE_TESTID)).toContainText(NOTE_CONTAINS);
  await expectAccessLine(offset, "POST /api/edit/concatenate-videos", 201);
});

// ══════════════════════════════════════════════════════════════════════
// ⑤ 合成音视频：上游音频边即输入（旧 embed 四个控件的合并位）
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】合成音视频：上游音频连线 → replace:false → 产物带音轨 → 依赖 source/audio_track", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  const video = relativeToWorkspace(fixtures.videoWithAudio);
  const audio = relativeToWorkspace(fixtures.audioMp3);
  seedCanvas(
    [
      { id: "v-main", type: "video", name: "R13主片", path: video },
      { id: "a-up", type: "audio", name: "R13配音", path: audio },
    ],
    [{ source: "a-up", target: "v-main" }],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);
  const button = detail.locator('[data-testid="media-node-edit-embed-audio"]');
  await expect(button).toBeEnabled();
  const nodeId = await nodeIdOf(target);

  const offset = logOffset();
  const responsePromise = page.waitForResponse((response) => isEditResponse(response, EMBED_API));
  await button.click();
  const response = await responsePromise;
  expect(response.status(), await response.text()).toBe(201);
  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body).toEqual({
    video_path: video,
    audio_path: audio,
    filename: `embed-${nodeId}`,
    replace: false,
    source_node_id: nodeId,
  });

  const payload = (await response.json()) as { ok: boolean; path: string };
  expect(payload.path).toBe(`output_files/media_edit/embed-${nodeId}.mp4`);
  const outputAbsolute = absoluteFromWorkspace(payload.path);
  await expect.poll(() => fs.existsSync(outputAbsolute), { timeout: 15_000 }).toBe(true);
  const outputSize = fs.statSync(outputAbsolute).size;
  const probe = probeMedia(outputAbsolute);
  expect(probe.audioCodec).toBe("aac");
  expect(probe.videoCodec).toBe("h264");
  expect(probe.durationSeconds).toBeGreaterThan(0.5);

  // 同 T1：watcher 可能先入册 size=0，轮询等 reconcile 修正后再断。
  await expect
    .poll(
      () => {
        const row = assetRowByPath(payload.path);
        return row === null ? null : { status: row.status, size: row.size };
      },
      { timeout: 15_000 },
    )
    .toEqual({ status: "active", size: outputSize });
  const asset = assetRowByPath(payload.path);
  const dependencies = dependenciesOf(asset!.id);
  expect(dependencies.map((row) => row.role)).toEqual(["source", "audio_track"]);
  expect(dependencies.map((row) => row.input_index)).toEqual([0, 1]);

  await expect(ui(page, VIDEO_NOTE_TESTID)).toContainText(payload.path);
  await expectAccessLine(offset, "POST /api/edit/embed-audio", 201);
});

// ══════════════════════════════════════════════════════════════════════
// ⑥ 合成音视频：上游音频多于一条 ⇒ 禁用（只收一条，不静默挑）
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】合成音视频：上游两条音频 ⇒ 禁用并说清只收一条", async ({ page }) => {
  const fixtures = ensureFixtures();
  seedCanvas(
    [
      { id: "v-main", type: "video", name: "R13主片", path: relativeToWorkspace(fixtures.videoWithAudio) },
      { id: "a-1", type: "audio", name: "R13配音一", path: relativeToWorkspace(fixtures.audioMp3) },
      { id: "a-2", type: "audio", name: "R13配音二", path: relativeToWorkspace(fixtures.speechMp3) },
    ],
    [
      { source: "a-1", target: "v-main" },
      { source: "a-2", target: "v-main" },
    ],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);
  const button = detail.locator('[data-testid="media-node-edit-embed-audio"]');
  await expect(button).toBeDisabled();
  await expect(ui(page, VIDEO_BLOCK_TESTID)).toContainText("只收一条音频：先把多余的上游音频断开");

  let embedRequests = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === EMBED_API) embedRequests += 1;
  });
  await button.click({ force: true, timeout: 1_000 }).catch(() => {});
  expect(embedRequests).toBe(0);
});

// ══════════════════════════════════════════════════════════════════════
// ⑦ ★ 对口型：节点有 prompt 输入 + 空串不发键（P-318 ①②）
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】对口型：入口禁用（本机必 500）、原因常驻、强制点击零请求", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  const video = relativeToWorkspace(fixtures.videoWithAudio);
  const audio = relativeToWorkspace(fixtures.audioMp3);
  seedCanvas(
    [
      { id: "v-main", type: "video", name: "R13主片", path: video },
      { id: "a-up", type: "audio", name: "R13配音", path: audio },
    ],
    [{ source: "a-up", target: "v-main" }],
  );
  await bootCanvas(page);
  const target = canvasCard(page, "R13主片");
  const detail = await openMediaDetail(page, target);

  // ★ 2026-11-11 用户令「类似参数扫描干净」：本机必 500 的死入口禁用，原因常驻。
  const lip = detail.locator('[data-testid="media-node-edit-lip-sync"]');
  await expect(lip).toBeDisabled();
  await expect(detail.locator('[data-testid="media-node-edit-lip-sync-unavailable"]')).toBeVisible();
  await expect(detail).toContainText(LIPSYNC_CLOUD_ONLY_MESSAGE);

  let requests = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === LIPSYNC_API) requests += 1;
  });
  await lip.click({ force: true, timeout: 1_000 }).catch(() => {});
  await page.waitForTimeout(500);
  expect(requests, "禁用入口不许发出 lip-sync 请求").toBe(0);
  await expect(ui(page, "lipsync-dialog")).toHaveCount(0);
});

// ══════════════════════════════════════════════════════════════════════
// ⑨ 字幕生成（卡上 mediakit 支）：video_path ＋ language=auto → SRT 产物
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】字幕生成：语言缺省 auto → 体 video_path/language → 本地 worker 出 SRT", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  await requireAsrWorker();
  const video = relativeToWorkspace(fixtures.speechVideo);
  seedCanvas([{ id: "v-main", type: "video", name: "R13语音片", path: video }], []);
  await bootCanvas(page);
  const target = canvasCard(page, "R13语音片");
  const nodeId = await nodeIdOf(target);
  await expect(ui(page, "media-node-edit-asr-language")).toHaveValue("auto");

  const offset = logOffset();
  const responsePromise = page.waitForResponse((response) =>
    isEditResponse(response, ASR_MEDIAKIT_API),
  );
  await target.locator('[data-testid="media-node-edit-asr"]').click();
  const response = await responsePromise;
  expect(response.status(), await response.text()).toBe(201);

  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body).toEqual({
    filename: `asr-${nodeId}`,
    source_node_id: nodeId,
    video_path: video,
    language: "auto",
  });

  // 卡上这条路产的是 **SRT 文件**，不是面板的 text/segments。
  const payload = (await response.json()) as { ok: boolean; path: string; duration?: number };
  expect(payload.ok).toBe(true);
  expect(payload.path).toMatch(/^output_files\/media_edit\/asr-.+\.srt$/);
  const outputAbsolute = absoluteFromWorkspace(payload.path);
  await expect.poll(() => fs.existsSync(outputAbsolute), { timeout: 15_000 }).toBe(true);
  expect(fs.statSync(outputAbsolute).size).toBeGreaterThan(0);

  await expect(ui(page, VIDEO_NOTE_TESTID)).toContainText(payload.path);
  await expect(ui(page, VIDEO_NOTE_TESTID)).toContainText(NOTE_CONTAINS);
  await expectAccessLine(offset, "POST /api/edit/asr-mediakit", 201);
});

// ══════════════════════════════════════════════════════════════════════
// ⑩ 字幕生成：语言切 zh → 体 language=zh → 同一线程出 SRT
// ══════════════════════════════════════════════════════════════════════

test("【画布·视频卡】字幕生成：语言切 zh → 体 language=zh → 本地 worker 出 SRT", async ({
  page,
}) => {
  const fixtures = ensureFixtures();
  await requireAsrWorker();
  const video = relativeToWorkspace(fixtures.speechVideo);
  seedCanvas([{ id: "v-main", type: "video", name: "R13语音片", path: video }], []);
  await bootCanvas(page);
  const target = canvasCard(page, "R13语音片");
  await ui(page, "media-node-edit-asr-language").selectOption("zh");
  await expect(ui(page, "media-node-edit-asr-language")).toHaveValue("zh");

  const responsePromise = page.waitForResponse((response) =>
    isEditResponse(response, ASR_MEDIAKIT_API),
  );
  await target.locator('[data-testid="media-node-edit-asr"]').click();
  const response = await responsePromise;
  expect(response.status(), await response.text()).toBe(201);
  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.language).toBe("zh");
  const payload = (await response.json()) as { ok: boolean; path: string };
  expect(payload.ok).toBe(true);
  const outputAbsolute = absoluteFromWorkspace(payload.path);
  await expect.poll(() => fs.existsSync(outputAbsolute), { timeout: 15_000 }).toBe(true);
  expect(fs.statSync(outputAbsolute).size).toBeGreaterThan(0);
});

// ── H13：UX-05 媒体详细窗右栏的横向溢出几何 ─────────────────────────────
// 真机读数（1024）：修前右栏 clientW 542 / scrollW 655；补
// `[&>div]:!block` 后 542/542。这里把那条读数变成可复跑断言。

test("【H13】媒体详细窗右栏在 1024 视口不横向溢出", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 900 });
  const longPath = `media/${"很长的素材文件名".repeat(18)}.mp4`;
  seedCanvas([{ id: "h13-card", type: "video", name: "H13 超长路径", path: longPath }], []);
  await bootCanvas(page);

  const card = canvasCard(page, "H13 超长路径");
  await card.locator('[data-testid="media-node-detail-open"]').click();
  const dialog = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(dialog).toBeVisible();

  const viewport = dialog.locator(
    '[data-testid="media-node-detail-body"] [data-slot="scroll-area-viewport"]',
  );
  await expect(viewport).toBeVisible();
  const measured = await viewport.evaluate((element) => ({
    clientWidth: element.clientWidth,
    scrollWidth: element.scrollWidth,
  }));
  expect(measured.scrollWidth).toBe(measured.clientWidth);
});
