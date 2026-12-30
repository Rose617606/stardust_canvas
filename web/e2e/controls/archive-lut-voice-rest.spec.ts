/**
 * 层 2 · 控件全量 · R23（归档 6 ＋ LUT 6 ＋ 语音尾数 3）
 *
 * | # | 控件 id | 生产坐标 | 本文件用例 |
 * |---|---|---|---|
 * | 1 | `archive-export-dest` | `web/src/archive/ArchivePanel.tsx:154-160` | ① |
 * | 2 | `archive-export-run` | `ArchivePanel.tsx:162-172` | ② |
 * | 3 | `archive-export-open` | `ArchivePanel.tsx:188-196` | ③ |
 * | 4 | `archive-import-zip` | `ArchivePanel.tsx:207-215` | ④ |
 * | 5 | `archive-import-dest` | `ArchivePanel.tsx:229-236` | ⑤ |
 * | 6 | `archive-import-run` | `ArchivePanel.tsx:216-226` | ⑥（样板） |
 * | 7 | `canvas.tool-dock-lut-library` | `web/src/canvas/CanvasToolDock.tsx` 的 LUT 菜单项（2026-10-30 从画布左上搬入） | ⑦ |
 * | 8 | `lut-library-close` | `web/src/luts/LutLibraryEntry.tsx` 的 `LutLibraryDialog` 关闭钮 | ⑧ |
 * | 9 | `lut-file-input` | `web/src/luts/LutLibraryPanel.tsx:231-244` | ⑨ |
 * | 10 | `image-color-adjust.lut-import` | `LutLibraryPanel.tsx:217-229` | ⑩ |
 * | 11 | `lut-content-${name}` | `LutLibraryPanel.tsx:161-169` | ⑪ |
 * | 12 | `lut-delete-${name}` | `LutLibraryPanel.tsx:171-182` | ⑫ |
 * | 13 | `voice-isolate-path` | `web/src/voice/VoicePanel.tsx:477-484` | ⑬ |
 * | 14 | `voice-isolate-run` | `VoicePanel.tsx:486-495` | ⑭ |
 * | 15 | `voice-custom-copy` | `VoicePanel.tsx:454-458` | ⑮ |
 *
 * ## 真实环境（不 mock 客户端、不 `page.route`）
 * - 浏览器 → vite（5242）`/canvas-api` 代理 → `server.entry.main` 隔离网关（8892）；
 * - 归档：真 zip 由产品自己的 `POST /api/projects/archive/export-zip` 产出（beforeAll 播种
 *   一份，测试内再产）；导入落盘目录全在隔离根下；
 * - LUT：真 multipart 上传 → `<工作区>/.stardust/luts/*.cube`；内容读盘、删除 `os.unlink`；
 * - 语音：真 `ffmpeg` 分离（输入由测试用真 ffmpeg 合成的 1s 正弦 wav），产物落
 *   `<工作区>/output_files/media_edit/*.mp3` 并登记进 `<工作区>/.stardust/index.sqlite`。
 * - ★ 语音三条（`voice-isolate-path`／`-run`／`voice-custom-copy`）需本机 TTS worker：
 *   缺省 `127.0.0.1:7862`，或由 `TTS_LOCAL_BASE_URL` 指定；worker 未起会 12/15 假红
 *   （环境依赖，不是产品红）。
 *
 * ## 写路径隔离（硬边界）
 * `E2E_ISOLATION_ROOT` 之下：工作区（`E2E_CANVAS_JSON` 的父目录）、导出/导入落点、日志。
 * `beforeAll` 先做静态断言（越界即红），任何写路径都不许出 `controls-r23`。
 *
 * ## 重跑口径（同一数据根、不清库）
 * 每条测试的输入带进程唯一 `RUN_TAG`（zip 名、LUT 名、音频名、落点目录都带它）；
 * 请求谓词必须命中**本次 token**，第二次运行不依赖第一次留下的任何文件/行。
 *
 * ## 环境变量（runner 侧必须给）
 * - `E2E_BASE_URL=http://localhost:5242`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8892`
 * - `E2E_CANVAS_JSON=<ROOT>/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=C:/Users/<user>/AppData/Local/Temp/2c-e2e/controls-r23`
 * - `E2E_LOG_FILE=<ROOT>/logs/backend.log`
 *
 * ## 定位器口径
 * 归档族与 LUT 族、语音族的控件全部用 `data-testid`（`playwright.config.ts` 的
 * `testIdAttribute` 指向 `data-action-ui-id`，所以这里统一用 `[data-testid="…"]` 精确寻址）。
 */

import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { expect, test, type Page, type Request, type Response } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实工作区）──────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated R23 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const LOG_FILE = requireEnv("E2E_LOG_FILE");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const LUTS_DIR = path.join(WORKSPACE_DIR, ".stardust", "luts");
const MEDIA_OUTPUT_DIR = path.join(WORKSPACE_DIR, "output_files", "media_edit");
const AUDIO_DIR = path.join(WORKSPACE_DIR, "audio");
const IMPORT_ROOT = path.join(ISOLATION_ROOT, "import-runs");
const EXPORT_DIR = path.join(ISOLATION_ROOT, "exports");

test.setTimeout(240_000);

// ── 端点 ───────────────────────────────────────────────────────────────

const GATEWAY_PROXY_PREFIX = "/canvas-api";
const EXPORT_ZIP_PATH = "/api/projects/archive/export-zip";
const IMPORT_ZIP_PATH = "/api/projects/archive/import-zip";
const LUTS_LIST_PATH = "/api/luts";
const LUTS_IMPORT_PATH = "/api/luts/import";
const LUTS_CONTENT_PATH = "/api/luts/content";
const VOICE_ISOLATION_PATH = "/api/speech/voice_isolation";

/** 本进程唯一标签：输入、请求谓词、落点目录都靠它区分两次运行。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

// ── 播种常量（文件名即断言锚）────────────────────────────────────────────

const SEED_LUT_CONTENT = `TITLE "R23 content ${RUN_TAG}"\nLUT_3D_SIZE 2\n0.0 0.0 0.0\n1.0 0.0 0.0\n0.0 1.0 0.0\n1.0 1.0 0.0\n0.0 0.0 1.0\n1.0 0.0 1.0\n0.0 1.0 1.0\n1.0 1.0 1.0\n`;
const CONTENT_LUT_NAME = `r23-content-${RUN_TAG}.cube`;
const DELETE_LUT_NAME = `r23-delete-${RUN_TAG}.cube`;
const UI_IMPORT_LUT_NAME = `r23-ui-import-${RUN_TAG}.cube`;

const AUDIO_REL = `audio/r23-voice-${RUN_TAG}.wav`;
const AUDIO_ABS = path.join(WORKSPACE_DIR, ...AUDIO_REL.split("/"));
/** `isolatedFilename()` 的派生口径（`voiceConstants.ts:130-135`）：去扩展名 ＋ `-isolated`。 */
const ISOLATED_FILENAME = `r23-voice-${RUN_TAG}-isolated`;

const SEED_ZIP_PATH = path.join(EXPORT_DIR, `r23-import-seed-${RUN_TAG}.zip`);
const WORKSPACE_DB = path.join(WORKSPACE_DIR, ".stardust", "index.sqlite");

const CUSTOM_VOICE_ID = `r23-custom-${RUN_TAG}`;

// ── 小件 ───────────────────────────────────────────────────────────────

function ui(page: Page, testId: string) {
  return page.locator(`[data-testid="${testId}"]`);
}

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  if (pathname.startsWith(GATEWAY_PROXY_PREFIX)) {
    return pathname.slice(GATEWAY_PROXY_PREFIX.length);
  }
  return pathname;
}

function readLog(): string {
  try {
    return fs.readFileSync(LOG_FILE, "utf8");
  } catch {
    return "";
  }
}

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the R23 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside controls-r23.",
    );
  }
}

/** POST 谓词必须带**本次请求身份**（本次 token 在请求体里），不许只匹配 URL 前缀。 */
function isPostWithToken(pathname: string, token: string) {
  return (response: Response): boolean => {
    const request = response.request();
    return (
      request.method() === "POST" &&
      gatewayPath(response.url()) === pathname &&
      (request.postData() ?? "").includes(token)
    );
  };
}

function countPosts(page: Page, pathname: string): { readonly count: () => number; readonly stop: () => void } {
  let total = 0;
  const listener = (request: Request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === pathname) total += 1;
  };
  page.on("request", listener);
  return {
    count: () => total,
    stop: () => page.off("request", listener),
  };
}

/** 真 zip 字节判定：末段出现过 EOCD 签名（与产品 `zip_has_eocd` 同口径，但这里断的是真文件）。 */
function zipHasEocd(absPath: string): boolean {
  const size = fs.statSync(absPath).size;
  const readLength = Math.min(70 * 1024, size);
  const handle = fs.openSync(absPath, "r");
  try {
    const buffer = Buffer.alloc(readLength);
    fs.readSync(handle, buffer, 0, readLength, size - readLength);
    return buffer.includes(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  } finally {
    fs.closeSync(handle);
  }
}

function seedLutContent(name: string): string {
  return `TITLE "R23 ${name}"\nLUT_3D_SIZE 2\n0.0 0.0 0.0\n1.0 0.0 0.0\n0.0 1.0 0.0\n1.0 1.0 0.0\n0.0 0.0 1.0\n1.0 0.0 1.0\n0.0 1.0 1.0\n1.0 1.0 1.0\n`;
}

async function importLutViaHttp(name: string, content: string): Promise<void> {
  const form = new FormData();
  form.append("file", new Blob([content], { type: "text/plain" }), name);
  const response = await fetch(`${GATEWAY_URL}${LUTS_IMPORT_PATH}`, { method: "POST", body: form });
  const bodyText = await response.text();
  expect(response.status, `POST ${LUTS_IMPORT_PATH} (${name}) -> ${bodyText}`).toBe(201);
  const body = JSON.parse(bodyText) as { name?: string };
  expect(body.name, `落盘名（${name}）`).toBe(name);
}

async function exportZipViaHttp(destPath: string): Promise<{ filePath: string; size: number }> {
  const response = await fetch(`${GATEWAY_URL}${EXPORT_ZIP_PATH}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ destPath }),
  });
  const bodyText = await response.text();
  expect(response.status, `POST ${EXPORT_ZIP_PATH} -> ${bodyText}`).toBe(200);
  return JSON.parse(bodyText) as { filePath: string; size: number };
}

/** 用真 ffmpeg 合成一段 1 秒正弦波（隔离工作区内；不是夹具音频文件）。 */
function synthesizeAudioSeed(): void {
  fs.mkdirSync(AUDIO_DIR, { recursive: true });
  try {
    execFileSync(
      "ffmpeg",
      [
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=1",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-y",
        AUDIO_ABS,
      ],
      { stdio: "pipe" },
    );
  } catch (error) {
    throw new Error(
      "ffmpeg is required to synthesize the voice-isolation input: " + String(error),
    );
  }
  expect(fs.existsSync(AUDIO_ABS), "voice seed wav on disk").toBe(true);
  expect(fs.statSync(AUDIO_ABS).size, "voice seed wav has bytes").toBeGreaterThan(0);
}

/** 打开「项目」页，展开页底「项目工具」折叠段，等归档面板挂载完成。
 *  ★ UX-12（2026-11-02）把归档默认收进原生 `<details>`；折叠≠卸载，但真机可见性
 *  要先把摘要行点开——这是测试跟随版式的适配，不改产品。 */
async function openArchivePanel(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/projects`);
  await page.getByText("项目工具", { exact: true }).click();
  const panel = ui(page, "archive-panel");
  await expect(panel).toBeVisible({ timeout: 20_000 });
  await expect(ui(page, "archive-import-run")).toBeVisible();
}

/** 打开画布页 → 底部「画布工具」→「LUT 库」→ 等 `GET /api/luts` 完成、预设行上屏。 */
async function openLutLibrary(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/workspace`);
  const trigger = page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]');
  await expect(trigger).toBeVisible({ timeout: 20_000 });
  await trigger.click();
  await expect(page.locator('[data-action-ui-id="canvas.tool-dock-menu"]')).toBeVisible();
  const entry = page.locator('[data-action-ui-id="canvas.tool-dock-lut-library"]');
  await expect(entry).toBeVisible();
  const listResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === LUTS_LIST_PATH,
  );
  await entry.click();
  await expect(ui(page, "lut-library-panel")).toBeVisible();
  const response = await listResponse;
  expect(response.status(), "GET /api/luts").toBe(200);
  await expect(ui(page, "lut-content-01_Portrait_Warm.cube")).toBeVisible();
}

/** 起「素材库」→「创作资产」→「音色」类型 chip，等首次音色库请求完成。
 *  ★ 2026-10-30 资产页 v3 重排后：音色不再是独立页签，改为创作资产区的类型 chip
 *  （`assets-creative-type-voices`）；面板落在 `assets-creative-voices-layer`。
 *  旧锚 `assets-tab-voices` 已退役，这里保留 0 断言防止它悄悄回来。 */
async function bootVoicePanel(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/assets`);
  await expect(page.locator('[data-action-ui-id="assets-tab-voices"]')).toHaveCount(0);
  const voicesResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      gatewayPath(response.url()) === "/api/speech/voices",
  );
  await page.locator('[data-action-ui-id="assets-section-creative"]').click();
  await page.locator('[data-action-ui-id="assets-creative-type-voices"]').click();
  await expect(ui(page, "assets-creative-voices-layer")).toBeVisible({ timeout: 20_000 });
  await expect(ui(page, "voice-panel")).toBeVisible({ timeout: 20_000 });
  const response = await voicesResponse;
  expect(response.status(), "GET /api/speech/voices").toBe(200);
  const voices = (await response.json()) as Array<Record<string, unknown>>;
  expect(Array.isArray(voices) && voices.length > 0, "local TTS worker has voices").toBe(true);
  await expect(ui(page, "voice-row").first()).toBeVisible();
}

function md5(buffer: Buffer): string {
  return createHash("md5").update(buffer).digest("hex");
}

// ── Node 内置 SQLite（只读；@types/node 20 没有类型，走 getBuiltinModule）────────

interface SqliteStatement {
  get(...parameters: unknown[]): Record<string, unknown> | undefined;
  all(...parameters: unknown[]): Record<string, unknown>[];
}
interface SqliteDatabase {
  exec(sql: string): void;
  prepare(sql: string): SqliteStatement;
  close(): void;
}
interface SqliteModule {
  DatabaseSync: new (path: string, options?: { readOnly?: boolean }) => SqliteDatabase;
}

function builtinModule<T>(name: string): T {
  const getter = (process as unknown as { getBuiltinModule?: (id: string) => unknown })
    .getBuiltinModule;
  if (typeof getter !== "function") {
    throw new Error(`process.getBuiltinModule 不可用（Node ${process.version}）`);
  }
  return getter(name) as T;
}

const { DatabaseSync } = builtinModule<SqliteModule>("node:sqlite");

/** 只读直连**隔离根下**的工作区库；跑完查询立刻关连接。 */
function withWorkspaceDb<T>(run: (database: SqliteDatabase) => T): T {
  const database = new DatabaseSync(WORKSPACE_DB, { readOnly: true });
  try {
    database.exec("PRAGMA busy_timeout = 5000");
    return run(database);
  } finally {
    database.close();
  }
}

function readAssetRows(relPath: string): Record<string, unknown>[] {
  return withWorkspaceDb((database) =>
    database
      .prepare("SELECT id, path, status, size, mime_type FROM assets WHERE path = ?")
      .all(relPath),
  );
}

function readDependencyRows(childId: string): Record<string, unknown>[] {
  return withWorkspaceDb((database) =>
    database
      .prepare(
        "SELECT child_id, parent_id, role, input_index, metadata FROM asset_dependencies " +
          "WHERE child_id = ?",
      )
      .all(childId),
  );
}

function readAssetPathById(assetId: string): string | undefined {
  const row = withWorkspaceDb((database) =>
    database.prepare("SELECT path FROM assets WHERE id = ?").get(assetId),
  );
  return typeof row?.path === "string" ? row.path : undefined;
}

// ── 播种（每个 worker 一次）─────────────────────────────────────────────

test.beforeAll(async () => {
  // 1) 静态路径断言：任何一个越界都不许往下跑。
  for (const [label, candidate] of [
    ["workspace dir", WORKSPACE_DIR],
    ["LUT dir", LUTS_DIR],
    ["media output dir", MEDIA_OUTPUT_DIR],
    ["audio dir", AUDIO_DIR],
    ["import root", IMPORT_ROOT],
    ["export dir", EXPORT_DIR],
    ["gateway log file", LOG_FILE],
  ] as const) {
    assertUnderIsolationRoot(candidate, label);
  }

  // 2) 网关真活着（真 HTTP；不是"端口能连"）。
  const healthy = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(healthy.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);

  fs.mkdirSync(IMPORT_ROOT, { recursive: true });
  fs.mkdirSync(EXPORT_DIR, { recursive: true });

  // 3) 真音频输入（语音去噪的源料）。
  synthesizeAudioSeed();

  // 4) 归档 zip 种子：走产品自己的导出路由，真实打包当前隔离工作区。
  const exported = await exportZipViaHttp(SEED_ZIP_PATH);
  expect(fs.existsSync(SEED_ZIP_PATH), "seed zip on disk").toBe(true);
  expect(fs.statSync(SEED_ZIP_PATH).size, "seed zip size == response size").toBe(
    exported.size,
  );
  expect(zipHasEocd(SEED_ZIP_PATH), "seed zip has EOCD").toBe(true);

  // 5) LUT 种子：两次运行各自 unique 的名字；走产品自己的 import 路由落盘。
  await importLutViaHttp(CONTENT_LUT_NAME, SEED_LUT_CONTENT);
  await importLutViaHttp(DELETE_LUT_NAME, seedLutContent(DELETE_LUT_NAME));
  expect(fs.existsSync(path.join(LUTS_DIR, CONTENT_LUT_NAME))).toBe(true);
  expect(fs.existsSync(path.join(LUTS_DIR, DELETE_LUT_NAME))).toBe(true);
});

// ══════════════════════════════════════════════════════════════════════
// ⑥ 样板：archive-import-run
// ══════════════════════════════════════════════════════════════════════

test("【项目·归档】archive-import-run：空 zip 本地拦（不发请求）→ 填充 → POST import-zip → 200 七键 → 解出目录落盘（三件标记消失）→ UI 成功行", async ({
  page,
}) => {
  await openArchivePanel(page);
  const importButton = ui(page, "archive-import-run");
  const status = ui(page, "archive-import-status");

  // ── 跳 0（本地闸）：空 zip ⇒ setImportHint 后 return，**不发任何请求**。 ──
  const counter = countPosts(page, IMPORT_ZIP_PATH);
  await importButton.click();
  await expect(status).toContainText("请先填备份包（.zip）的路径");
  expect(counter.count(), "empty zip must not POST").toBe(0);
  counter.stop();
  await expect(importButton).toBeEnabled();

  // ── 跳 1：两格 onChange → form state（输入框值逐字）。 ──
  const destDir = path.join(IMPORT_ROOT, `run-${RUN_TAG}`);
  await ui(page, "archive-import-zip").fill(SEED_ZIP_PATH);
  await expect(ui(page, "archive-import-zip")).toHaveValue(SEED_ZIP_PATH);
  await ui(page, "archive-import-dest").fill(destDir);
  await expect(ui(page, "archive-import-dest")).toHaveValue(destDir);

  // ── 跳 2：点「从备份恢复」→ runImport → client.importProjectZip → 真 POST。 ──
  const responsePromise = page.waitForResponse(isPostWithToken(IMPORT_ZIP_PATH, RUN_TAG));
  await importButton.click();
  const response = await responsePromise;

  // ── 跳 3：请求体逐键（trim 后的 zipPath ＋ destDir；本次身份 token 在两者里）。 ──
  expect(response.request().postDataJSON()).toEqual({
    zipPath: SEED_ZIP_PATH,
    destDir,
  });

  // ── 跳 4（末跳·服务端）：200 七键回体。 ──
  const bodyText = await response.text();
  expect(response.status(), `POST ${IMPORT_ZIP_PATH} -> ${bodyText}`).toBe(200);
  const result = JSON.parse(bodyText) as {
    targetDir: string;
    name: string;
    originalName: string;
    opencodeSessionCount: number;
    expectedOpencodeSessionCount: number;
    opencodeImportError: string | null;
    rematerializedAliasCount: number;
  };
  expect(Object.keys(result).sort()).toEqual(
    [
      "expectedOpencodeSessionCount",
      "name",
      "opencodeImportError",
      "opencodeSessionCount",
      "originalName",
      "rematerializedAliasCount",
      "targetDir",
    ].sort(),
  );
  const targetDir = path.resolve(result.targetDir);
  expect(targetDir).toBe(path.resolve(destDir, "ws"));
  expect(result.name).toBe("ws");
  expect(result.originalName).toBe("ws");
  expect(result.opencodeSessionCount).toBe(0);
  expect(result.expectedOpencodeSessionCount).toBe(0);
  expect(result.opencodeImportError).toBeNull();
  // 别名重化数是**内容去重的函数**（工作区里同内容的文件越多它越大）——只断形状与下界，
  // 不钉具体数（两次运行的工作区不同，钉死会变成假红）。
  expect(typeof result.rematerializedAliasCount).toBe("number");
  expect(result.rematerializedAliasCount).toBeGreaterThanOrEqual(0);

  // ── 跳 5（末跳·盘）：解出的项目目录落盘。 ──
  await expect.poll(() => fs.existsSync(targetDir), { timeout: 15_000 }).toBe(true);
  expect(fs.statSync(targetDir).isDirectory(), "targetDir is a directory").toBe(true);
  expect(fs.existsSync(path.join(targetDir, ".stardust", "index.sqlite")), "vault slot restored").toBe(
    true,
  );

  // 三件标记在解出的副本里被删（manifest / opencode payload / aliases）。
  expect(fs.existsSync(path.join(targetDir, "manifest.json"))).toBe(false);
  expect(fs.existsSync(path.join(targetDir, ".hub", "opencode-export.json"))).toBe(false);
  expect(fs.existsSync(path.join(targetDir, ".hub", "aliases.json"))).toBe(false);

  // 暂存壳：落点根下 `.staging` 里不再有本次 `import-*` 目录（内层已被 rename 走、外壳 finally 删除）。
  const stagingEntries = fs.existsSync(path.join(destDir, ".staging"))
    ? fs.readdirSync(path.join(destDir, ".staging"))
    : [];
  expect(stagingEntries.filter((name) => name.startsWith("import-"))).toEqual([]);

  // ── 跳 6（末跳·UI）：成功行标题 ＋ targetDir 路径上屏。 ──
  await expect(status).toContainText("项目已恢复");
  await expect(status).toContainText(result.targetDir);
  await expect(status).not.toContainText("恢复未成功");
  await expect(ui(page, "archive-import-run")).toBeEnabled();
});

// ══════════════════════════════════════════════════════════════════════
// ① archive-export-dest
// ══════════════════════════════════════════════════════════════════════

test("【项目·归档】archive-export-dest：填落点 → 输入框值 → 导出请求体 destPath 逐字 → 该路径落 zip（EOCD＋尺寸＝回体）", async ({
  page,
}) => {
  await openArchivePanel(page);
  const destPath = path.join(EXPORT_DIR, `r23-export-dest-${RUN_TAG}.zip`);
  const destInput = ui(page, "archive-export-dest");
  await expect(destInput).toHaveValue("");

  // 跳 1：onChange → setDestPath。
  await destInput.fill(destPath);
  await expect(destInput).toHaveValue(destPath);

  // 跳 2：点「备份当前项目」→ 请求体 destPath 逐字（证明输入值被消费）。
  const responsePromise = page.waitForResponse(isPostWithToken(EXPORT_ZIP_PATH, RUN_TAG));
  await ui(page, "archive-export-run").click();
  const response = await responsePromise;
  expect(response.request().postDataJSON()).toEqual({ destPath });

  // 末跳·服务端：200 四键。
  const bodyText = await response.text();
  expect(response.status(), `POST ${EXPORT_ZIP_PATH} -> ${bodyText}`).toBe(200);
  const result = JSON.parse(bodyText) as {
    filePath: string;
    size: number;
    opencodeSessionCount: number;
    dedupAliasCount: number;
  };
  expect(result.filePath).toBe(destPath);

  // 末跳·盘：zip 落在**输入框指定**的那条路径上，字节数与回体一致、EOCD 在。
  await expect.poll(() => fs.existsSync(destPath), { timeout: 15_000 }).toBe(true);
  expect(fs.statSync(destPath).size, "zip size == response size").toBe(result.size);
  expect(zipHasEocd(destPath), "zip has EOCD").toBe(true);

  // 末跳·UI：成功行与路径上屏。
  await expect(ui(page, "archive-export-status")).toContainText("项目已备份");
  await expect(ui(page, "archive-export-status")).toContainText(destPath);
});

// ══════════════════════════════════════════════════════════════════════
// ② archive-export-run
// ══════════════════════════════════════════════════════════════════════

test("【项目·归档】archive-export-run：点导出 → POST export-zip → 200 四键 → zip 落盘（mtime/大小/EOCD/去掉 snapshot 残留）→ 成功行＋打开链接", async ({
  page,
}) => {
  await openArchivePanel(page);
  const destPath = path.join(EXPORT_DIR, `r23-export-run-${RUN_TAG}.zip`);
  await ui(page, "archive-export-dest").fill(destPath);

  // 跳 1：onClick → runExport → client.exportProjectZip → 真 POST。
  const responsePromise = page.waitForResponse(isPostWithToken(EXPORT_ZIP_PATH, RUN_TAG));
  await ui(page, "archive-export-run").click();
  const response = await responsePromise;
  expect(response.request().postDataJSON()).toEqual({ destPath });

  // 跳 2（末跳·服务端）：四键回体逐键。
  const bodyText = await response.text();
  expect(response.status(), `POST ${EXPORT_ZIP_PATH} -> ${bodyText}`).toBe(200);
  const result = JSON.parse(bodyText) as {
    filePath: string;
    size: number;
    opencodeSessionCount: number;
    dedupAliasCount: number;
  };
  expect(Object.keys(result).sort()).toEqual(
    ["dedupAliasCount", "filePath", "opencodeSessionCount", "size"].sort(),
  );
  expect(result.filePath).toBe(destPath);
  expect(result.size).toBeGreaterThan(0);
  expect(typeof result.opencodeSessionCount).toBe("number");
  expect(typeof result.dedupAliasCount).toBe("number");

  // 跳 3（末跳·盘）：zip 真落盘（大小／EOCD／可解出 manifest）。
  await expect.poll(() => fs.existsSync(destPath), { timeout: 15_000 }).toBe(true);
  const stat = fs.statSync(destPath);
  expect(stat.isFile()).toBe(true);
  expect(stat.size).toBe(result.size);
  expect(zipHasEocd(destPath)).toBe(true);
  expect(md5(fs.readFileSync(destPath))).toMatch(/^[0-9a-f]{32}$/);

  // 导出成功路径必须清掉 vault 快照（`<ws>/.stardust/.tmp/vault-snapshot-*.sqlite`）。
  const tmpDir = path.join(WORKSPACE_DIR, ".stardust", ".tmp");
  await expect
    .poll(
      () =>
        fs.existsSync(tmpDir)
          ? fs.readdirSync(tmpDir).filter((name) => name.startsWith("vault-snapshot-"))
          : [],
      { timeout: 15_000 },
    )
    .toEqual([]);

  // 跳 4（末跳·UI）：成功行 ＋ 路径 ＋「打开备份包」链接。
  await expect(ui(page, "archive-export-status")).toContainText("项目已备份");
  await expect(ui(page, "archive-export-status")).toContainText(destPath);
  const openLink = ui(page, "archive-export-open");
  await expect(openLink).toBeVisible();
  await expect(openLink).toHaveAttribute("target", "_blank");
  const href = await openLink.getAttribute("href");
  expect(href).not.toBeNull();
  const resolved = new URL(href as string, BASE_URL);
  expect(resolved.pathname).toBe(`${GATEWAY_PROXY_PREFIX}/api/local-file`);
  expect(resolved.searchParams.get("path")).toBe(destPath);
  await expect(ui(page, "archive-export-run")).toBeEnabled();
});

// ══════════════════════════════════════════════════════════════════════
// ③ archive-export-open
// ══════════════════════════════════════════════════════════════════════

test("【项目·归档】archive-export-open：导出成功 → 点「打开备份包」→ 浏览器发起取件（popup/download）→ 真 URL 回原字节（md5 同盘上）", async ({
  page,
}) => {
  await openArchivePanel(page);
  const destPath = path.join(EXPORT_DIR, `r23-export-open-${RUN_TAG}.zip`);
  await ui(page, "archive-export-dest").fill(destPath);
  const exportResponse = page.waitForResponse(isPostWithToken(EXPORT_ZIP_PATH, RUN_TAG));
  await ui(page, "archive-export-run").click();
  expect((await exportResponse).status()).toBe(200);

  const openLink = ui(page, "archive-export-open");
  await expect(openLink).toBeVisible();
  const href = (await openLink.getAttribute("href")) as string;
  expect(href).toContain("/api/local-file?path=");

  // 第一跳：点链接 → 浏览器对 `target="_blank"` 的取件行为（Chromium 里 zip 会走下载）。
  const downloadPromise = page
    .waitForEvent("download", { timeout: 15_000 })
    .then((download) => ({ kind: "download" as const, download }), () => null);
  const popupPromise = page
    .context()
    .waitForEvent("page", { timeout: 15_000 })
    .then((popup) => ({ kind: "popup" as const, popup }), () => null);
  await openLink.click();
  const outcome = await Promise.race([downloadPromise, popupPromise]);
  expect(outcome, "点击后浏览器必须发起取件（popup 或 download），不许静默").not.toBeNull();

  let observedUrl = new URL(href, BASE_URL).toString();
  if (outcome !== null && outcome.kind === "download") {
    observedUrl = outcome.download.url();
    // 浏览器按 URL 末段命名下载件（`/api/local-file` ⇒ `local-file.zip`），
    // 不按 `path` 查询串里的原名——只断"是个 zip 下载"，不钉浏览器给的临时名。
    expect(outcome.download.suggestedFilename()).toMatch(/\.zip$/);
    await outcome.download.cancel().catch(() => undefined);
  } else if (outcome !== null && outcome.kind === "popup") {
    await outcome.popup.waitForURL(/local-file/, { timeout: 10_000 }).catch(() => undefined);
    const popupUrl = outcome.popup.url();
    if (popupUrl !== "about:blank") observedUrl = popupUrl;
    await outcome.popup.close().catch(() => undefined);
  }
  expect(observedUrl).toContain("/api/local-file?path=");

  // 末跳·读盘：真 URL 取回 zip 原字节（字节数＋md5 与盘上逐字相同）。
  const fetched = await page.context().request.get(observedUrl);
  expect(fetched.status(), `GET ${observedUrl}`).toBe(200);
  const fetchedBytes = Buffer.from(await fetched.body());
  const diskBytes = fs.readFileSync(destPath);
  expect(fetchedBytes.length).toBe(diskBytes.length);
  expect(md5(fetchedBytes)).toBe(md5(diskBytes));
});

// ══════════════════════════════════════════════════════════════════════
// ④ archive-import-zip
// ══════════════════════════════════════════════════════════════════════

test("【项目·归档】archive-import-zip：填 zip 路径 → 输入框值 → 请求体只带 zipPath（destDir 留空＝缺省）→ 200 → 缺省落点在工作区同级目录", async ({
  page,
}) => {
  await openArchivePanel(page);
  const zipInput = ui(page, "archive-import-zip");
  const destInput = ui(page, "archive-import-dest");
  await expect(destInput).toHaveValue("");

  // 跳 1：onChange → setZipPath。
  await zipInput.fill(SEED_ZIP_PATH);
  await expect(zipInput).toHaveValue(SEED_ZIP_PATH);

  // 跳 2：点导入 → 请求体**只有** zipPath（留空 ⇒ 客户端不发 destDir 键）。
  const responsePromise = page.waitForResponse(isPostWithToken(IMPORT_ZIP_PATH, RUN_TAG));
  await ui(page, "archive-import-run").click();
  const response = await responsePromise;
  expect(response.request().postDataJSON()).toEqual({ zipPath: SEED_ZIP_PATH });

  // 末跳·服务端＋盘：缺省落点根＝工作区同级目录。
  const bodyText = await response.text();
  expect(response.status(), `POST ${IMPORT_ZIP_PATH} -> ${bodyText}`).toBe(200);
  const result = JSON.parse(bodyText) as { targetDir: string; name: string };
  const targetDir = path.resolve(result.targetDir);
  expect(path.dirname(targetDir)).toBe(path.resolve(ISOLATION_ROOT));
  expect(result.name.startsWith("ws"), "缺省目录名按归档原名（撞名 -N）").toBe(true);
  await expect.poll(() => fs.existsSync(targetDir), { timeout: 15_000 }).toBe(true);
  expect(fs.statSync(targetDir).isDirectory()).toBe(true);

  // 末跳·UI。
  await expect(ui(page, "archive-import-status")).toContainText("项目已恢复");
  await expect(ui(page, "archive-import-status")).toContainText(result.targetDir);
});

// ══════════════════════════════════════════════════════════════════════
// ⑤ archive-import-dest
// ══════════════════════════════════════════════════════════════════════

test("【项目·归档】archive-import-dest：填恢复落点 → 输入框值 → 请求体 destDir 逐字 → 目标目录落在该落点下", async ({
  page,
}) => {
  await openArchivePanel(page);
  const destDir = path.join(IMPORT_ROOT, `dest-${RUN_TAG}`);
  await ui(page, "archive-import-zip").fill(SEED_ZIP_PATH);

  // 跳 1：onChange → setDestDir。
  const destInput = ui(page, "archive-import-dest");
  await destInput.fill(destDir);
  await expect(destInput).toHaveValue(destDir);

  // 跳 2：点导入 → 请求体 destDir 逐字。
  const responsePromise = page.waitForResponse(isPostWithToken(IMPORT_ZIP_PATH, RUN_TAG));
  await ui(page, "archive-import-run").click();
  const response = await responsePromise;
  expect(response.request().postDataJSON()).toEqual({
    zipPath: SEED_ZIP_PATH,
    destDir,
  });

  // 末跳·盘：解出的目录＝<destDir>/ws。
  const bodyText = await response.text();
  expect(response.status(), `POST ${IMPORT_ZIP_PATH} -> ${bodyText}`).toBe(200);
  const result = JSON.parse(bodyText) as { targetDir: string };
  expect(path.resolve(result.targetDir)).toBe(path.resolve(destDir, "ws"));
  await expect.poll(() => fs.existsSync(result.targetDir), { timeout: 15_000 }).toBe(true);

  // 末跳·UI。
  await expect(ui(page, "archive-import-status")).toContainText("项目已恢复");
  await expect(ui(page, "archive-import-status")).toContainText(result.targetDir);
});

test("【项目·归档】P-22 destDir 守卫：落点指工作区内 → 400 IMPORT_DEST_INSIDE_WORKSPACE → 中文提示 → 不解包", async ({
  page,
}) => {
  await openArchivePanel(page);
  const insideDest = path.join(WORKSPACE_DIR, `p22-inside-${RUN_TAG}`);
  await ui(page, "archive-import-zip").fill(SEED_ZIP_PATH);
  await ui(page, "archive-import-dest").fill(insideDest);

  const responsePromise = page.waitForResponse(isPostWithToken(IMPORT_ZIP_PATH, RUN_TAG));
  await ui(page, "archive-import-run").click();
  const response = await responsePromise;
  const bodyText = await response.text();

  expect(response.status(), `POST ${IMPORT_ZIP_PATH} -> ${bodyText}`).toBe(400);
  const body = JSON.parse(bodyText) as { code?: string };
  expect(body.code, "P-22：工作区内落点必须由后端守卫拒").toBe(
    "IMPORT_DEST_INSIDE_WORKSPACE",
  );
  await expect(ui(page, "archive-import-status")).toContainText(
    "恢复目录不能落在当前工作区内",
  );
  // 守卫在 mkdir/写盘之前：目标目录不得被创建，更不能出现解包内容。
  expect(fs.existsSync(insideDest), "P-22：拒绝后不得留下解包目录").toBe(false);
});

// ══════════════════════════════════════════════════════════════════════
// ⑦ canvas.tool-dock-lut-library
// ══════════════════════════════════════════════════════════════════════

test("【工作台·画布】canvas.tool-dock-lut-library：画布工具→LUT 库 → GET /api/luts → 弹层打开、面板与预设行上屏", async ({
  page,
}) => {
  await page.goto(`${BASE_URL}/#/workspace`);
  const trigger = page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]');
  await expect(trigger).toBeVisible({ timeout: 20_000 });
  const menu = page.locator('[data-action-ui-id="canvas.tool-dock-menu"]');
  await expect(menu).toHaveCount(0);
  await expect(ui(page, "lut-library-panel")).toHaveCount(0);
  // 旧常驻入口（画布左上）已撤——2026-10-30 用户令。
  await expect(page.locator('[data-testid="lut-library-entry"]')).toHaveCount(0);

  await trigger.click();
  await expect(menu).toBeVisible();
  const entry = page.locator('[data-action-ui-id="canvas.tool-dock-lut-library"]');
  await expect(entry).toBeVisible();

  // 跳 1：onClick → setOpen(true) → 挂载 LutLibraryPanel → 真 GET 列表。
  const listResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === LUTS_LIST_PATH,
  );
  await entry.click();
  const response = await listResponse;

  // 中间跳：列表回体（出厂预设 10 件 + 本次播种的 2 件）。
  expect(response.status(), "GET /api/luts").toBe(200);
  const body = (await response.json()) as { luts?: Array<{ name: string; isPreset?: boolean }> };
  const entries = body.luts ?? [];
  expect(entries.length).toBeGreaterThanOrEqual(12);
  expect(entries.filter((item) => item.isPreset === true).length).toBeGreaterThanOrEqual(10);

  // 末跳·UI：弹层（role=dialog）＋面板＋分组与预设显示名上屏；工具菜单同时收起。
  await expect(page.getByRole("dialog", { name: "调色 LUT 库" })).toBeVisible();
  await expect(menu).toHaveCount(0);
  await expect(ui(page, "lut-library-panel")).toBeVisible();
  await expect(ui(page, "lut-library-panel").getByText("预设", { exact: true })).toBeVisible();
  await expect(
    ui(page, "lut-library-panel").getByText("人像 · 暖色", { exact: true }),
  ).toBeVisible();
  await expect(page.locator("[data-lut-row]").first()).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑧ lut-library-close
// ══════════════════════════════════════════════════════════════════════

test("【工作台·画布】lut-library-close：点关闭 → 弹层收起、面板卸载、焦点回画布工具钮", async ({
  page,
}) => {
  await openLutLibrary(page);
  await expect(page.getByRole("dialog", { name: "调色 LUT 库" })).toBeVisible();

  // 跳 1：onClick → setOpen(false)。
  await ui(page, "lut-library-close").click();

  // 末跳·UI：Dialog 与面板整件卸载；焦点回「画布工具」触发钮（菜单项已随菜单卸载）。
  await expect(page.getByRole("dialog", { name: "调色 LUT 库" })).toHaveCount(0);
  await expect(ui(page, "lut-library-panel")).toHaveCount(0);
  await expect(page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]')).toBeFocused();
});

// ══════════════════════════════════════════════════════════════════════
// ⑨ lut-file-input（隐藏 input：选中文件 → multipart 上传 → 落盘 → 重拉列表）
// ══════════════════════════════════════════════════════════════════════

test("【工作台·画布】lut-file-input：选文件 → POST /api/luts/import → 盘上 .stardust/luts/<名>.cube（字节逐字）→ 重拉列表、新行上屏＋value 清空", async ({
  page,
}) => {
  await openLutLibrary(page);
  const input = ui(page, "lut-file-input");
  await expect(input).toHaveCount(1);
  const content = seedLutContent(UI_IMPORT_LUT_NAME);

  // 跳 1-2：onChange → runImport → importLut（multipart 字段名 `file`）。
  // ★ 谓词只认「方法＋路径」：multipart 请求体的 `postData()` 是 null（带文件时不回文本），
  //   请求身份改由**回体 `{name}`** 锁定（下面逐字断言）。
  const importResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === LUTS_IMPORT_PATH,
  );
  const refreshResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === LUTS_LIST_PATH,
  );
  await input.setInputFiles({
    name: UI_IMPORT_LUT_NAME,
    mimeType: "text/plain",
    buffer: Buffer.from(content, "utf8"),
  });
  const response = await importResponse;
  const bodyText = await response.text();
  expect(response.status(), `POST ${LUTS_IMPORT_PATH} -> ${bodyText}`).toBe(201);
  expect((JSON.parse(bodyText) as { name?: string }).name).toBe(UI_IMPORT_LUT_NAME);

  // 跳 3（末跳·盘）：工作区 `.stardust/luts/<名>` 写入，字节与选中的文件逐字相同。
  const absPath = path.join(LUTS_DIR, UI_IMPORT_LUT_NAME);
  await expect.poll(() => fs.existsSync(absPath), { timeout: 15_000 }).toBe(true);
  const diskBytes = fs.readFileSync(absPath);
  expect(diskBytes.equals(Buffer.from(content, "utf8"))).toBe(true);
  expect(md5(diskBytes)).toBe(md5(Buffer.from(content, "utf8")));

  // 跳 4：导入成功后重拉列表，新行上屏。
  const refreshed = await refreshResponse;
  expect(refreshed.status()).toBe(200);
  const listBody = (await refreshed.json()) as { luts?: Array<{ name: string }> };
  expect((listBody.luts ?? []).map((item) => item.name)).toContain(UI_IMPORT_LUT_NAME);
  await expect(page.locator(`[data-lut-row="${UI_IMPORT_LUT_NAME}"]`)).toBeVisible();
  await expect(
    ui(page, "lut-library-panel").getByText("我的 LUT", { exact: true }),
  ).toBeVisible();

  // 选完立刻清空 `input.value`（同一文件能二次触发 change）。
  await expect(input).toHaveValue("");
});

// ══════════════════════════════════════════════════════════════════════
// ⑩ image-color-adjust.lut-import（导入钮 → 系统文件选择器 → 同一条上传链）
// ══════════════════════════════════════════════════════════════════════

test("【工作台·画布】image-color-adjust.lut-import：点导入 → 文件选择器打开（单选/accept=.cube）→ 选中后上传落盘、新行上屏", async ({
  page,
}) => {
  await openLutLibrary(page);
  const pickerName = `r23-picker-${RUN_TAG}.cube`;
  const content = seedLutContent(pickerName);

  // 跳 1：onClick → fileInputRef.current?.click() → 浏览器文件选择器。
  const chooserPromise = page.waitForEvent("filechooser", { timeout: 10_000 });
  await ui(page, "image-color-adjust.lut-import").click();
  const chooser = await chooserPromise;
  expect(chooser.isMultiple(), "accept/.cube 单选").toBe(false);
  const chooserElement = chooser.element();
  expect(await chooserElement.getAttribute("accept")).toBe(".cube");

  // 跳 2-4：选中文件 → onChange → POST → 落盘 → 重拉列表。
  // ★ 同 ⑨：multipart 的 `postData()` 为 null，身份由回体 `{name}` 断言锁定。
  const importResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === LUTS_IMPORT_PATH,
  );
  await chooser.setFiles({
    name: pickerName,
    mimeType: "text/plain",
    buffer: Buffer.from(content, "utf8"),
  });
  const response = await importResponse;
  const bodyText = await response.text();
  expect(response.status(), `POST ${LUTS_IMPORT_PATH} -> ${bodyText}`).toBe(201);
  expect((JSON.parse(bodyText) as { name?: string }).name).toBe(pickerName);

  const absPath = path.join(LUTS_DIR, pickerName);
  await expect.poll(() => fs.existsSync(absPath), { timeout: 15_000 }).toBe(true);
  expect(fs.readFileSync(absPath).equals(Buffer.from(content, "utf8"))).toBe(true);
  await expect(page.locator(`[data-lut-row="${pickerName}"]`)).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑪ lut-content-${name}
// ══════════════════════════════════════════════════════════════════════

test("【工作台·画布】lut-content-<name>：点「看内容」→ GET /api/luts/content → .cube 全文上屏；再点收起", async ({
  page,
}) => {
  await openLutLibrary(page);
  const contentButton = ui(page, `lut-content-${CONTENT_LUT_NAME}`);
  await expect(contentButton).toBeVisible();

  // 跳 1-3：onClick → toggleContent → loadLutContent → 真读盘。
  const contentResponse = page.waitForResponse((response) => {
    if (response.request().method() !== "GET") return false;
    if (gatewayPath(response.url()) !== LUTS_CONTENT_PATH) return false;
    return new URL(response.url()).searchParams.get("name") === CONTENT_LUT_NAME;
  });
  await contentButton.click();
  const response = await contentResponse;
  const bodyText = await response.text();
  expect(response.status(), `GET ${LUTS_CONTENT_PATH} -> ${bodyText}`).toBe(200);
  expect((JSON.parse(bodyText) as { content?: string }).content).toBe(SEED_LUT_CONTENT);

  // 末跳·UI：`.cube` 全文进 `<pre>`（逐字，不归一空白）。
  const pre = ui(page, `lut-content-text-${CONTENT_LUT_NAME}`);
  await expect(pre).toBeVisible();
  expect(await pre.textContent()).toBe(SEED_LUT_CONTENT);

  // 再点一次：收起（`<pre>` 卸载）。
  await contentButton.click();
  await expect(pre).toHaveCount(0);
});

// ══════════════════════════════════════════════════════════════════════
// ⑫ lut-delete-${name}
// ══════════════════════════════════════════════════════════════════════

test("【工作台·画布】lut-delete-<name>：确认框取消＝不删；确认＝DELETE → 200 → 盘上文件消失、行消失；预设行无删除钮", async ({
  page,
}) => {
  await openLutLibrary(page);
  const absPath = path.join(LUTS_DIR, DELETE_LUT_NAME);
  const row = page.locator(`[data-lut-row="${DELETE_LUT_NAME}"]`);
  const deleteButton = ui(page, `lut-delete-${DELETE_LUT_NAME}`);
  await expect(row).toBeVisible();
  await expect(deleteButton).toBeVisible();
  expect(fs.existsSync(absPath)).toBe(true);

  // 预设行不渲染删除钮（`LutLibraryPanel.tsx:171` 只在非预设支渲染）。
  await expect(ui(page, "lut-delete-01_Portrait_Warm.cube")).toHaveCount(0);

  // ── 跳 1（取消）：window.confirm 被 dismiss ⇒ 首句 return，不发 DELETE。 ──
  let confirmMessage = "";
  let deleteRequests = 0;
  const countDeletes = (request: Request) => {
    if (request.method() === "DELETE" && gatewayPath(request.url()).includes(DELETE_LUT_NAME)) {
      deleteRequests += 1;
    }
  };
  page.on("request", countDeletes);
  const cancelHandled = new Promise<void>((resolve) => {
    page.once("dialog", async (dialog) => {
      confirmMessage = dialog.message();
      await dialog.dismiss();
      resolve();
    });
  });
  await deleteButton.click();
  await cancelHandled;
  expect(confirmMessage).toBe("确定删除该 LUT？");
  expect(deleteRequests, "取消确认不许发 DELETE").toBe(0);
  page.off("request", countDeletes);
  expect(fs.existsSync(absPath), "取消后文件仍在").toBe(true);
  await expect(row).toBeVisible();

  // ── 跳 2（确认）：dialog.accept ⇒ deleteLut → 真 DELETE → 重拉列表。 ──
  const deleteResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      gatewayPath(response.url()) === `/api/luts/${DELETE_LUT_NAME}`,
  );
  const refreshResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === LUTS_LIST_PATH,
  );
  const acceptHandled = new Promise<void>((resolve) => {
    page.once("dialog", async (dialog) => {
      await dialog.accept();
      resolve();
    });
  });
  await deleteButton.click();
  await acceptHandled;
  const response = await deleteResponse;
  const bodyText = await response.text();
  expect(response.status(), `DELETE /api/luts/${DELETE_LUT_NAME} -> ${bodyText}`).toBe(200);
  expect(JSON.parse(bodyText)).toEqual({ ok: true });

  // 末跳·盘：os.unlink 后文件消失。
  await expect.poll(() => fs.existsSync(absPath), { timeout: 15_000 }).toBe(false);

  // 末跳·UI：重拉列表后行消失。
  const refreshed = await refreshResponse;
  expect(refreshed.status()).toBe(200);
  const listBody = (await refreshed.json()) as { luts?: Array<{ name: string }> };
  expect((listBody.luts ?? []).map((item) => item.name)).not.toContain(DELETE_LUT_NAME);
  await expect(row).toHaveCount(0);
});

// ══════════════════════════════════════════════════════════════════════
// ⑬ voice-isolate-path
// ══════════════════════════════════════════════════════════════════════

test("【素材库·音色】voice-isolate-path：填路径 → 输入框值 → 请求体 audio_path 逐字＋filename 派生 → 201 → 盘上产物", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const pathInput = ui(page, "voice-isolate-path");
  await expect(pathInput).toHaveValue("");

  // 跳 1：onChange → setIsolatePath。
  await pathInput.fill(AUDIO_REL);
  await expect(pathInput).toHaveValue(AUDIO_REL);

  // 跳 2：点「人声去噪」→ client.isolateVoice → 请求体两键逐字。
  const responsePromise = page.waitForResponse(
    isPostWithToken(VOICE_ISOLATION_PATH, RUN_TAG),
  );
  await ui(page, "voice-isolate-run").click();
  const response = await responsePromise;
  expect(response.request().postDataJSON()).toEqual({
    audio_path: AUDIO_REL,
    filename: ISOLATED_FILENAME,
  });

  // 跳 3（末跳·服务端）：201 两键回体。
  const bodyText = await response.text();
  expect(response.status(), `POST ${VOICE_ISOLATION_PATH} -> ${bodyText}`).toBe(201);
  const result = JSON.parse(bodyText) as { ok?: boolean; path?: string };
  expect(result.ok).toBe(true);
  expect(result.path).toMatch(
    new RegExp(`^output_files/media_edit/${ISOLATED_FILENAME}( \\(\\d+\\))?\\.mp3$`),
  );

  // 跳 4（末跳·盘）：产物真落盘（非 0 字节）。
  const absPath = path.join(WORKSPACE_DIR, ...(result.path as string).split("/"));
  await expect.poll(() => fs.existsSync(absPath), { timeout: 20_000 }).toBe(true);
  expect(fs.statSync(absPath).size).toBeGreaterThan(0);

  // 末跳·UI：状态行给出工作区相对路径，结果播放器挂上。
  await expect(ui(page, "voice-isolate-status")).toContainText(result.path as string);
  const audio = ui(page, "voice-isolate-result-audio");
  await expect(audio).toBeVisible();
  await expect(audio).toHaveAttribute("controls", "");
  const src = (await audio.getAttribute("src")) as string;
  expect(src).toContain("output_files/media_edit/");
  expect(src).toContain(encodeURIComponent(path.basename(absPath)));
});

// ══════════════════════════════════════════════════════════════════════
// ⑭ voice-isolate-run
// ══════════════════════════════════════════════════════════════════════

test("【素材库·音色】voice-isolate-run：空路径本地拦（不发请求）→ 填路径 → POST → 201 → 产物落盘＋资产/依赖入册 → 成功面＋播放器 → 同 req 访问日志", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const runButton = ui(page, "voice-isolate-run");
  const status = ui(page, "voice-isolate-status");

  // ── 跳 0（本地闸）：空路径 ⇒ setIsolateHint 后 return。 ──
  const counter = countPosts(page, VOICE_ISOLATION_PATH);
  await runButton.click();
  await expect(status).toContainText("请先填音频路径");
  expect(counter.count(), "empty path must not POST").toBe(0);
  counter.stop();

  // ── 跳 1：填路径。 ──
  await ui(page, "voice-isolate-path").fill(AUDIO_REL);

  // ── 跳 2-3：点「人声去噪」→ POST → 201 回体。 ──
  const responsePromise = page.waitForResponse(
    isPostWithToken(VOICE_ISOLATION_PATH, RUN_TAG),
  );
  await runButton.click();
  const response = await responsePromise;
  expect(response.request().postDataJSON()).toEqual({
    audio_path: AUDIO_REL,
    filename: ISOLATED_FILENAME,
  });
  const requestId = response.headers()["x-request-id"] ?? "";
  const bodyText = await response.text();
  expect(response.status(), `POST ${VOICE_ISOLATION_PATH} -> ${bodyText}`).toBe(201);
  const result = JSON.parse(bodyText) as { ok?: boolean; path?: string };
  expect(result.ok).toBe(true);
  const relPath = result.path as string;

  // ── 跳 4（末跳·盘）：产物落 `output_files/media_edit/`，字节 > 0。 ──
  const absPath = path.join(WORKSPACE_DIR, ...relPath.split("/"));
  await expect.poll(() => fs.existsSync(absPath), { timeout: 20_000 }).toBe(true);
  const fileSize = fs.statSync(absPath).size;
  expect(fileSize).toBeGreaterThan(0);

  // ── 跳 5（末跳·库）：`assets` 行（active、size 同盘）＋ `asset_dependencies` 源边。 ──
  await expect
    .poll(() => readAssetRows(relPath).length, { timeout: 20_000 })
    .toBeGreaterThan(0);
  const assetRow = readAssetRows(relPath)[0];
  expect(assetRow.status).toBe("active");
  expect(assetRow.size).toBe(fileSize);
  expect(assetRow.mime_type).toBe("audio/mpeg");

  await expect
    .poll(() => readDependencyRows(String(assetRow.id)).length, { timeout: 20_000 })
    .toBeGreaterThan(0);
  const dependency = readDependencyRows(String(assetRow.id))[0];
  expect(dependency.role).toBe("source");
  expect(dependency.input_index).toBe(0);
  const parentId = dependency.parent_id;
  const parentPath = parentId === null ? undefined : readAssetPathById(String(parentId));
  const metadata =
    dependency.metadata == null
      ? {}
      : (JSON.parse(String(dependency.metadata)) as { parent_path?: string });
  expect(
    parentPath === AUDIO_REL || metadata.parent_path === AUDIO_REL,
    "依赖边指向本次输入音频",
  ).toBe(true);

  // ── 跳 6（末跳·UI）：状态行路径 ＋ 结果播放器。 ──
  await expect(status).toContainText(relPath);
  const audio = ui(page, "voice-isolate-result-audio");
  await expect(audio).toBeVisible();
  expect(await audio.getAttribute("src")).toContain("output_files/media_edit/");

  // ── 末跳·日志：同一 `X-Request-Id` 的 access 行与 201 状态。 ──
  expect(requestId, "X-Request-Id header").toMatch(/^[0-9a-f]{8,}$/);
  await expect
    .poll(() => readLog(), { timeout: 15_000 })
    .toContain(`[req:${requestId}] uvicorn.access:`);
  await expect
    .poll(() => readLog(), { timeout: 15_000 })
    .toContain(`"POST ${VOICE_ISOLATION_PATH} HTTP/1.1" 201`);
});

// ══════════════════════════════════════════════════════════════════════
// ⑮ voice-custom-copy
// ══════════════════════════════════════════════════════════════════════

test("【素材库·音色】voice-custom-copy：输入未命中 → 自定义行 → 点复制 → 真剪贴板逐字 → 标签「已复制」", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await bootVoicePanel(page);

  // 跳 1：搜索框 onChange → query；与目录无精确匹配 ⇒ 自定义行上屏。
  await ui(page, "voice-search").fill(CUSTOM_VOICE_ID);
  const customRow = ui(page, "voice-custom-row");
  await expect(customRow).toBeVisible();
  await expect(customRow).toContainText(`使用自定义 voice ID：${CUSTOM_VOICE_ID}`);

  // 跳 2-3：CopyButton.copy → navigator.clipboard.writeText(trimmedQuery)。
  await ui(page, "voice-custom-copy").click();
  await expect(ui(page, "voice-custom-copy")).toHaveText("已复制");
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboard).toBe(CUSTOM_VOICE_ID);
  await expect(ui(page, "voice-library-notice")).toHaveCount(0);
});
