/**
 * 控件全量测试 · R24 路：画布 / 素材库 尾数（11 实控件 ＋ 1 派单幻影）
 *
 * 派单：控件全量第五批派单（2026-10-17，不入本仓）（R24 段）
 * 链路坐标：记忆媒体语音族、画布族（2026-10-17，不入本仓）各链路勘测、
 * 素材库族链路勘测（2026-10-17，不入本仓）
 *
 * ★ 2026-10-28（P-309）：原三条 `memory-editor-*` 用例**随偏好页记忆节撤除而删除**
 * （记忆归 agent 自治；MCP 工具 `memory` 与后端五条路由仍在，见下方认库探针）。
 * 14 实控件 ⇒ **11**（已测 13 ⇒ 10，阻塞仍 1，未测 0）。
 *
 * ## 覆盖口径（e1 2026-10-17 重裁；P-309 后重计）
 *
 * `11 实控件 = 已测 10（含 P-35 两件） + 阻塞 1（P-36） + 未测 0`
 * | 控件 id | 链路口径 |
 * |---|---|
 * | `voice-search` | onChange → 客户端筛行（真目录 + DOM） |
 * | `voice-filter-language` | onChange → 客户端等值筛（真目录 + DOM） |
 * | `voice-filter-accent` | **已测（P-35）**：无数据 ⇒ 控件隐藏＋说明行；有数据 ⇒ 选项/等值筛 |
 * | `voice-filter-age` | **已测（P-35）**：同上（真本地目录无 age 字段 ⇒ 隐藏） |
 * | `voice-play-sample` | **阻塞（P-36）**：本地目录无 `sample_audio` ⇒ 试听钮不渲染；云轨需凭据 |
 * | `canvas.params.duration-min` | 生成任务卡渲染 → 静态灰字 `4s`（不可点） |
 * | `canvas.params.duration-max` | 同排 → 静态灰字 `15s`（不可点） |
 * | `canvas-text-close` | 关闭浮层 → flush 草稿 → POST text-node → `.md` 落盘（写盘） |
 * | `asset-center-attachment-row` | 真库附件行 → 编辑框内渲染（文件名/类型/大小） |
 * | `asset-center-attachments-empty` | 无附件实体 → 编辑框内空态文案 |
 * | `asset-center-materialize` | 编辑框点「加入创作页」→ 子对话框容器上屏 |
 * | **T-08 派单错误** | `canvas-text-pane-menu`：源码/台账均无此 id（幻影）；不计入 14 实控件 |
 *
 * ## 真实环境（不 mock 客户端、不 `page.route`）
 * - 网关 `server.entry.main`（**不是** `create_app`），端口 8893；vite 5243 代理 `/canvas-api`。
 * - 真 HTTP、真 SQLite、真磁盘：记忆 REST 仍写 `<workspace>/.stardust/memory`（**agent 工具面**；
 *   人肉 UI 已撤），素材库写 `<STARDUST_DATA_DIR>/.asset-center/meta/asset-center.sqlite`，
 *   画布写 `<workspace>/canvas.json`。
 * - 音色库来自**真本地 TTS worker**（`GET /api/speech/voices`，本路专用 127.0.0.1:7863）。
 * - ★ ComfyUI 工作流库依赖：`COMFYUI_WORKFLOW_DIR` 必须指向隔离根；从 `src` 目录起网关时
 *   默认库路径会 500（本路按隔离根硬指）。`beforeAll` 把仓内 `h3_t2v.json`／
 *   `h3_t2v.manifest.json` 复制进该库（P-423 ⑥），duration 两条不再依赖手工播种。
 *
 * ## 隔离根（写路径硬判）
 * `E2E_ISOLATION_ROOT` 下的 `{ws,data,logs}`。`beforeAll` 对 workspace / DATA /
 * 记忆目录 / 资产中心库逐条断言，越界立即红；记忆另做一次真 HTTP 认库探针。
 *
 * ## 环境变量（runner 必给）
 * `E2E_BASE_URL` / `E2E_GATEWAY_URL` / `E2E_CANVAS_JSON` / `E2E_DATA_DIR` /
 * `E2E_ISOLATION_ROOT`
 * 可选：`E2E_WORKFLOW_LIBRARY_DIR`（缺省取 `COMFYUI_WORKFLOW_DIR`，再缺省
 * `<E2E_DATA_DIR>/comfyui-workflows`；必须与网关实际读的库同一个目录）。
 *
 * ## 定位器口径
 * 音色面板埋的是 `data-testid`（`VoicePanel.tsx` 全文无 `data-action-ui-id`，只有
 * `voice.panel` 根有）；画布/素材库用 `data-action-ui-id`。
 * 本文件按控件实际埋点取，不按文本猜结构。
 */

import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type Response,
} from "@playwright/test";

import { bootWorkspace, doubleClickBlankSpot, nodeCards } from "../helpers/realKit";
import { isRunOwnedEntity } from "../helpers/runScopedCleanup";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated R24 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = path.resolve(requireEnv("E2E_CANVAS_JSON"));
const DATA_ROOT = path.resolve(requireEnv("E2E_DATA_DIR"));
const ISOLATION_ROOT = path.resolve(requireEnv("E2E_ISOLATION_ROOT"));

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const PROJECT_MEMORY_DIR = path.join(WORKSPACE_DIR, ".stardust", "memory");
const ASSET_CENTER_ROOT = path.join(DATA_ROOT, ".asset-center");
const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT_DIR = path.resolve(SPEC_DIR, "../../..");
/** 工作流库：优先 runner 明给的两枚 env；缺省按产品派生规则落 `<data>/comfyui-workflows`。 */
const WORKFLOW_LIBRARY_DIR = path.resolve(
  process.env.E2E_WORKFLOW_LIBRARY_DIR ??
    process.env.COMFYUI_WORKFLOW_DIR ??
    path.join(DATA_ROOT, "comfyui-workflows"),
);
const ASSET_CENTER_DB = path.join(ASSET_CENTER_ROOT, "meta", "asset-center.sqlite");

/** 本进程唯一标签：名字、文件名、请求身份都靠它区分两次运行。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
const RUN_TOKEN = `r24${RUN_TAG}`;

function uniqueName(prefix: string): string {
  return `${prefix}-${RUN_TAG}`;
}

// ── 隔离断言 ─────────────────────────────────────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = ISOLATION_ROOT.toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the R24 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside controls-r24.",
    );
  }
}

// ── 小工具 ───────────────────────────────────────────────────────────────

function parseJsonBody(request: { postData(): string | null }): Record<string, unknown> | null {
  const raw = request.postData();
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

function sha256Hex(data: Buffer): string {
  return crypto.createHash("sha256").update(data).digest("hex");
}

function readTextFile(absPath: string): string {
  try {
    return fs.readFileSync(absPath, "utf8");
  } catch {
    return "";
  }
}

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

/** vite 代理前缀剥离：浏览器侧 `/canvas-api/...` ↔ 网关 `/api/...`。 */
const GATEWAY_PROXY_PREFIX = "/canvas-api";

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  if (pathname.startsWith(GATEWAY_PROXY_PREFIX)) {
    return pathname.slice(GATEWAY_PROXY_PREFIX.length);
  }
  return pathname;
}

// ── 记忆 REST（`src/server/routers/memory.py`）—— agent 工具面；人肉 UI 随 P-309 撤 ──

const MEMORY_API_PATH = "/api/memory";

const TYPE_FILENAME_PREFIX: Readonly<Record<string, string>> = {
  user: "user",
  feedback: "feedback",
  project: "project",
  reference: "reference",
  "media-style": "media_style",
  "asset-pin": "asset_pin",
};

function memoryDirectory(scope: string): string {
  if (scope === "user") {
    throw new Error("R24 only writes project-scope memory; user scope has no isolated env");
  }
  return PROJECT_MEMORY_DIR;
}

function memoryFile(scope: string, memoryType: string, name: string): string {
  const prefix = TYPE_FILENAME_PREFIX[memoryType];
  if (prefix === undefined) throw new Error(`unknown memory type: ${memoryType}`);
  return path.join(memoryDirectory(scope), `${prefix}_${name}.md`);
}

function ui(page: Page, testId: string): Locator {
  return page.locator(`[data-testid="${testId}"]`);
}

interface MemoryWriteReceipt {
  path: string;
  created: boolean;
}

// ── 音色（`web/src/voice/VoicePanel.tsx`）──────────────────────────────

const VOICES_PATH = "/api/speech/voices";

function isVoicesResponse(response: Response): boolean {
  return response.request().method() === "GET" && gatewayPath(response.url()) === VOICES_PATH;
}

/**
 * 起「素材库」→「创作资产」→「音色」（类型 chip）并等真实音色行上屏。
 *
 * ★ 2026-10-30 资产页 v3 后：音色不再是独立页签，改为「创作资产」区的类型 chip
 * `assets-creative-type-voices`；面板落在 `assets-creative-voices-layer`。
 * 旧锚 `assets-tab-voices` 已退役，这里保留 0 断言防止它悄悄回来。
 *
 * ★ 为什么不靠单次 `waitForResponse` 取数据：本地 worker 的 `/voices` 每次都现拉
 * Windows SAPI（PowerShell，1–8 秒），而 React 严格模式会把挂载 effect 跑两遍 ⇒
 * 同一 URL 会并发两次、先到的那次被 cleanup 丢弃；面板只在**后到**的那次落地。
 * 本函数因此：① 监听并记录最后一次真回体；② 以「行真的上屏」为唯一通过判据（60s 上限）。
 */
async function bootVoicePanel(page: Page): Promise<Array<Record<string, unknown>>> {
  const captured: { latest: Array<Record<string, unknown>> | null } = { latest: null };
  page.on("response", (response) => {
    if (!isVoicesResponse(response)) return;
    void response
      .json()
      .then((body: unknown) => {
        if (Array.isArray(body)) captured.latest = body as Array<Record<string, unknown>>;
      })
      .catch(() => undefined);
  });
  await page.goto(`${BASE_URL}/#/assets`);
  await expect(page.locator('[data-action-ui-id="assets-tab-voices"]')).toHaveCount(0);
  await page.locator('[data-action-ui-id="assets-section-creative"]').click();
  await page.locator('[data-action-ui-id="assets-creative-type-voices"]').click();
  await expect(ui(page, "assets-creative-voices-layer")).toBeVisible({ timeout: 20_000 });
  await ui(page, "voice-panel").waitFor();
  await expect(ui(page, "voice-row").first()).toBeVisible({ timeout: 60_000 });
  await expect
    .poll(() => (captured.latest === null ? -1 : captured.latest.length), { timeout: 10_000 })
    .toBeGreaterThan(0);
  const voices = captured.latest ?? [];
  expect(voices.length, "real local TTS worker has at least one voice").toBeGreaterThan(0);
  return voices;
}

// ── 画布（`web/src/canvas/*`、`web/src/editor/*`）────────────────────────

interface CreateTextNodeReceipt {
  nodeId?: string;
  path?: string;
}

interface CreatedTextCard {
  nodeId: string;
  relativePath: string;
  absPath: string;
  card: Locator;
}

/** 入口链：双击空白 → 菜单「文本」→ 真 201 建卡。 */
async function createTextCardViaUi(page: Page): Promise<CreatedTextCard> {
  const before = await nodeCards(page).count();
  const createPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node"),
    { timeout: 20_000 },
  );
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-text"]').click();
  const createResponse = await createPromise;
  expect(createResponse.status()).toBe(201);
  const receipt = (await createResponse.json()) as CreateTextNodeReceipt;
  const nodeId = receipt.nodeId ?? "";
  const relativePath = receipt.path ?? "";
  expect(nodeId).not.toBe("");
  expect(relativePath).toMatch(/\.md$/);
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();
  await expect(nodeCards(page)).toHaveCount(before + 1);
  return { nodeId, relativePath, absPath: path.join(WORKSPACE_DIR, relativePath), card };
}

async function openFullscreenEditor(page: Page, card: Locator): Promise<void> {
  const dialog = page.locator('[role="dialog"][aria-label="文本编辑"]');
  const body = card.locator('[data-testid="canvas-text-node-body"]');
  await expect(body).toBeVisible();
  for (let attempt = 0; attempt < 5; attempt += 1) {
    await body.dblclick();
    const opened = await dialog
      .waitFor({ state: "visible", timeout: 800 })
      .then(() => true)
      .catch(() => false);
    if (opened) return;
  }
  await expect(dialog).toBeVisible({ timeout: 5_000 });
}

async function typeIntoEditor(page: Page, text: string): Promise<void> {
  const content = page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
  await expect(content).toBeVisible();
  await content.click();
  await page.keyboard.type(text);
}

function waitForDraftPost(page: Page, nodeId: string, marker: string): Promise<Response> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas/text-node")) return false;
      const body = parseJsonBody(response.request());
      return (
        body?.nodeId === nodeId &&
        typeof body.content === "string" &&
        body.content.includes(marker)
      );
    },
    { timeout: 20_000 },
  );
}

interface CanvasFileOnDisk {
  nodes?: Array<{
    id?: string;
    data?: { model_id?: unknown; params?: Record<string, unknown> };
  }>;
}

function readCanvasFileOnDisk(): CanvasFileOnDisk | null {
  try {
    return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as CanvasFileOnDisk;
  } catch {
    return null;
  }
}

interface CreatedGenerationTask {
  nodeId: string;
  card: Locator;
}

/** 打开卡的「详细编辑」窗（2026-10-30 起生成参数/时长控件都在这里，卡面只留入口）。 */
async function openCardDetail(page: Page, card: Locator): Promise<Locator> {
  await card.locator('[data-testid="media-node-detail-open"]').click();
  const dialog = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  return dialog;
}

/** 入口链：双击空白 → 「生成任务」→ 选工作流 → 真 201 建任务卡。 */
async function createGenerationTaskCardViaUi(
  page: Page,
  workflowId: string,
): Promise<CreatedGenerationTask> {
  const workflowsPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      pathnameOf(response.url()).endsWith("/api/canvas/workflows"),
    { timeout: 20_000 },
  );
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();
  const workflowsResponse = await workflowsPromise;
  expect(workflowsResponse.status()).toBe(200);
  const workflowsBody = (await workflowsResponse.json()) as {
    workflows?: Array<{ workflowId?: string }>;
  };
  expect(
    (workflowsBody.workflows ?? []).some((row) => row.workflowId === workflowId),
    `workflow ${workflowId} must exist in GET /api/canvas/workflows`,
  ).toBe(true);

  const row = page
    .locator(".add-node-menu-list button")
    .filter({ hasText: workflowId })
    .first();
  await expect(row).toBeVisible();
  const createPromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas/generation-task")) return false;
      const body = parseJsonBody(response.request());
      return body?.modelId === workflowId;
    },
    { timeout: 20_000 },
  );
  await row.click();
  const createResponse = await createPromise;
  expect(createResponse.status()).toBe(201);
  const createBody = (await createResponse.json()) as { nodeId?: string };
  const nodeId = createBody.nodeId ?? "";
  expect(nodeId).not.toBe("");
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();
  return { nodeId, card };
}

// ── 素材库（`web/src/assetCenter/*`）──────────────────────────────────

const ENTITIES_API_URL = `${GATEWAY_URL}/api/asset-center/entities`;

interface AssetEntity {
  id: string;
  type: string;
  name: string;
  description: string;
}

interface EntityAttachment {
  id: string;
  kind: string;
  blobPath: string;
  originalFilename: string;
  byteSize: number;
}

interface EntityWithAttachments extends AssetEntity {
  attachments: EntityAttachment[];
}

interface CreateEntityInput {
  type: string;
  name: string;
  description?: string;
  attachments?: Array<{
    blobPath: string;
    kind: string;
    originalFilename: string;
    byteSize: number;
  }>;
}

async function createEntityViaApi(input: CreateEntityInput): Promise<AssetEntity> {
  const response = await fetch(ENTITIES_API_URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  const text = await response.text();
  expect(response.status, `POST entities -> ${text}`).toBe(201);
  const payload = JSON.parse(text) as { entity?: AssetEntity };
  const entity = payload.entity;
  if (entity === undefined || entity.id === "") {
    throw new Error(`POST entities missing entity.id: ${text}`);
  }
  return entity;
}

async function getEntityCanvasViaApi(entityId: string): Promise<EntityWithAttachments> {
  const response = await fetch(
    `${ENTITIES_API_URL}/${encodeURIComponent(entityId)}?fields=canvas`,
  );
  const text = await response.text();
  expect(response.status, `GET entities/${entityId}?fields=canvas -> ${text}`).toBe(200);
  const payload = JSON.parse(text) as { entity?: EntityWithAttachments };
  if (payload.entity === undefined) {
    throw new Error(`GET entities/${entityId} missing entity: ${text}`);
  }
  return payload.entity;
}

async function listEntitiesViaApi(): Promise<AssetEntity[]> {
  const response = await fetch(ENTITIES_API_URL);
  expect(response.status).toBe(200);
  const payload = (await response.json()) as { entities?: AssetEntity[] };
  return payload.entities ?? [];
}

async function deleteEntityViaApi(entityId: string): Promise<void> {
  const response = await fetch(`${ENTITIES_API_URL}/${encodeURIComponent(entityId)}`, {
    method: "DELETE",
  });
  expect(response.status, `DELETE entities/${entityId}`).toBe(200);
}

/**
 * 清理只删「本跑创建的实体」。
 *
 * Why 按 `RUN_TAG` 而不是 `RUN_TOKEN`：本文件的素材库夹具名**只含 `RUN_TAG`**
 * （`R24-row-${RUN_TAG}` / `R24-empty-${RUN_TAG}` / `R24-materialize-${RUN_TAG}`），
 * `RUN_TOKEN = r24${RUN_TAG}` 反而不在名字里。
 * Why 不再全删：隔离根若被指到真实/复用目录，全删会清空整库。按 TAG 过滤后误删上限
 * ＝本跑自己造的实体。Why 循环内 DELETE：网关无批量删口；实体数＝本文件用例数（3 条）。
 */
async function deleteRunOwnedEntities(): Promise<void> {
  for (const entity of await listEntitiesViaApi()) {
    if (!isRunOwnedEntity(entity, RUN_TAG)) continue;
    await deleteEntityViaApi(entity.id);
  }
}

/**
 * 纯判据用例不需要真栈，但文件级 `beforeAll`/`afterAll` 对 `-g` 过滤后的用例仍会执行；
 * 网关不可达是此时**预期**的状态。不可达就跳过套件级清理与认库探针并**出声**；
 * 真栈跑测里网关若真挂了，各用例自己的首跳请求会失败，跳过不会掩盖问题。
 */
async function isGatewayReachable(): Promise<boolean> {
  try {
    const response = await fetch(`${GATEWAY_URL}/api/asset-center/entities`, {
      signal: AbortSignal.timeout(3_000),
    });
    if (!response.ok) {
      console.warn(`[r24] 网关读实体列表回 ${response.status}，跳过套件级清理与认库探针`);
      return false;
    }
    return true;
  } catch (error) {
    console.warn(
      `[r24] 网关不可达，跳过套件级清理与认库探针（纯判据用例不需要真栈）：${String(error)}`,
    );
    return false;
  }
}

interface BlobFixture {
  blobPath: string;
  byteSize: number;
  absPath: string;
  bytes: Buffer;
}

/** 把 blob 字节写进资产中心池（与服务端 `uploadBlob` 同落点）。 */
function writeBlobFixture(originalFilename: string): BlobFixture {
  const attachmentId = crypto.randomUUID();
  const extension = path.extname(originalFilename);
  const blobPath = `attachments/${attachmentId}${extension}`;
  const absPath = path.join(ASSET_CENTER_ROOT, ...blobPath.split("/"));
  assertUnderIsolationRoot(absPath, "asset blob fixture");
  fs.mkdirSync(path.dirname(absPath), { recursive: true });
  const bytes = Buffer.from(`R24-FIXTURE ${RUN_TOKEN} ${attachmentId}`, "utf8");
  fs.writeFileSync(absPath, bytes);
  return { blobPath, byteSize: bytes.length, absPath, bytes };
}

async function bootAssets(page: Page): Promise<void> {
  const firstList = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      pathnameOf(response.url()).endsWith("/api/asset-center/entities"),
  );
  await page.goto(`${BASE_URL}/#/assets`);
  // ★ 2026-10-30 资产页 v3 后默认落「项目文件」；主体库在「创作资产」分区。
  await page.locator('[data-action-ui-id="assets-section-creative"]').click();
  await page.getByTestId("asset-center-panel").waitFor();
  const response = await firstList;
  expect(response.status()).toBe(200);
  await expect(page.getByText("主体加载中…", { exact: true })).toHaveCount(0);
}

function entityCard(page: Page, entityId: string): Locator {
  return page.locator(
    `[data-action-ui-id="asset-center-entity-card"][data-entity-id="${entityId}"]`,
  );
}

function attachmentRow(page: Page, attachmentId: string): Locator {
  return page.locator(
    `[data-action-ui-id="asset-center-attachment-row"][data-attachment-id="${attachmentId}"]`,
  );
}

async function openEntityEditor(page: Page, entityId: string): Promise<void> {
  const detail = page.waitForResponse((response) => {
    if (response.request().method() !== "GET") return false;
    return pathnameOf(response.url()).endsWith(`/api/asset-center/entities/${entityId}`);
  });
  await entityCard(page, entityId).click();
  const detailResponse = await detail;
  expect(detailResponse.status()).toBe(200);
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");
  await expect(page.getByTestId("asset-center-attachments")).toBeVisible();
}

// ── 真 SQLite 只读（跑测侧另起 node 进程；沿用 R1/R9 的读数手法）─────────

const DB_QUERY_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]%OPTS%);",
  "const rows=db.prepare(process.argv[2]).all(...process.argv.slice(3));",
  "process.stdout.write(JSON.stringify(rows));",
].join("");

function queryRows(sql: string, params: readonly string[] = []): Record<string, unknown>[] {
  if (!fs.existsSync(ASSET_CENTER_DB)) {
    throw new Error(`asset center SQLite missing: ${ASSET_CENTER_DB}`);
  }
  const raw = execFileSync(
    process.execPath,
    [
      "-e",
      DB_QUERY_SCRIPT.replace("%OPTS%", ",{readOnly:true}"),
      ASSET_CENTER_DB,
      sql,
      ...params,
    ],
    { encoding: "utf8" },
  );
  return JSON.parse(raw) as Record<string, unknown>[];
}

// ── 套件级准备/收尾 ──────────────────────────────────────────────────────

test.describe.configure({ mode: "serial" });
test.setTimeout(180_000);

test.beforeAll(async () => {
  assertUnderIsolationRoot(WORKSPACE_DIR, "workspace dir");
  assertUnderIsolationRoot(PROJECT_MEMORY_DIR, "project memory dir");
  assertUnderIsolationRoot(DATA_ROOT, "STARDUST_DATA_DIR");
  assertUnderIsolationRoot(ASSET_CENTER_ROOT, "asset center root");
  assertUnderIsolationRoot(WORKFLOW_LIBRARY_DIR, "workflow library dir");

  // P-423 ⑥：duration 两条用例要 `h3_t2v` 出现在 GET /api/canvas/workflows；
  // 原先依赖 runner 手工播种。这里从仓内真货单复制一份，幂等可重跑。
  fs.mkdirSync(WORKFLOW_LIBRARY_DIR, { recursive: true });
  for (const name of ["h3_t2v.json", "h3_t2v.manifest.json"]) {
    fs.copyFileSync(
      path.join(REPO_ROOT_DIR, "comfyui-workflows", name),
      path.join(WORKFLOW_LIBRARY_DIR, name),
    );
  }

  // 纯判据用例（-g 过滤）不需要真栈：网关不可达时跳过清理/健康/认库探针并出声。
  if (!(await isGatewayReachable())) return;

  // 素材库隔离：上一轮本跑遗留实体先清掉（只动本跑创建的，绝不删别人的数据）。
  await deleteRunOwnedEntities();

  const healthy = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(healthy.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);

  // 认库探针：真写一条 project 记忆，回执 path 必须落在隔离根内的工作区记忆目录。
  const canaryName = uniqueName("r24-canary");
  const createResponse = await fetch(`${GATEWAY_URL}${MEMORY_API_PATH}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      scope: "project",
      name: canaryName,
      type: "project",
      description: `R24 isolation canary ${RUN_TOKEN}`,
      body: "canary",
    }),
  });
  const createText = await createResponse.text();
  expect(createResponse.status, `canary POST /api/memory -> ${createText}`).toBe(200);
  const receipt = JSON.parse(createText) as MemoryWriteReceipt;
  expect(path.resolve(receipt.path)).toBe(
    path.resolve(memoryFile("project", "project", canaryName)),
  );
  assertUnderIsolationRoot(receipt.path, "canary memory path");
  expect(fs.existsSync(receipt.path)).toBe(true);

  const deleteResponse = await fetch(
    `${GATEWAY_URL}${MEMORY_API_PATH}/project/${encodeURIComponent(canaryName)}`,
    { method: "DELETE" },
  );
  expect(deleteResponse.status).toBe(200);
  expect(fs.existsSync(receipt.path)).toBe(false);

  console.log(`[r24][isolation] root=${ISOLATION_ROOT}`);
  console.log(`[r24][isolation] workspace=${WORKSPACE_DIR}`);
  console.log(`[r24][isolation] project_memory=${PROJECT_MEMORY_DIR}`);
  console.log(`[r24][isolation] data=${DATA_ROOT}`);
  console.log(`[r24][isolation] asset_center_db=${ASSET_CENTER_DB}`);
});

test.afterAll(async () => {
  if (!(await isGatewayReachable())) return;
  await deleteRunOwnedEntities();
});

// ── 清理判据（纯判据用例：不起栈、不用 page fixture）────────────────────

test("【清理判据】isRunOwnedEntity 按 RUN_TAG 过滤：本跑名命中为真，非本跑名与空 token 为假", () => {
  // 本文件素材库夹具命名（与下方各用例同形）→ 允许清理。
  expect(isRunOwnedEntity({ name: `R24-row-${RUN_TAG}` }, RUN_TAG)).toBe(true);
  expect(isRunOwnedEntity({ name: `R24-empty-${RUN_TAG}` }, RUN_TAG)).toBe(true);
  expect(isRunOwnedEntity({ name: `R24-materialize-${RUN_TAG}` }, RUN_TAG)).toBe(true);
  // 历史跑次的同形夹具（TAG 不同）→ 一律不删。
  expect(isRunOwnedEntity({ name: "R24-row-1a2b3c4d" }, RUN_TAG)).toBe(false);
  // 空 token 是 `"".includes("")` 恒真值：必须关死，否则等于恢复「全删」。
  expect(isRunOwnedEntity({ name: `R24-row-${RUN_TAG}` }, "")).toBe(false);
  // 空白 token 视同空；描述命中同样算本跑。
  expect(isRunOwnedEntity({ name: `R24-row-${RUN_TAG}` }, "   ")).toBe(false);
  expect(
    isRunOwnedEntity({ name: "无关名", description: `R24 fixture ${RUN_TAG}` }, RUN_TAG),
  ).toBe(true);
});

// ═════════════════════════════════════════════════════════════════════════
// 语音：搜索 / 语言 / 口音 / 年龄 / 试听
// ═════════════════════════════════════════════════════════════════════════

interface VoiceRow {
  voice_id: string;
  name: string;
  language?: string;
  accent?: string;
  age?: string;
  gender?: string;
  sample_audio?: string;
}

/** 外部输入（TTS worker 回体）逐格清洗：只收字符串，缺格保持 undefined。 */
function toVoiceRows(raw: Array<Record<string, unknown>>): VoiceRow[] {
  const rows: VoiceRow[] = [];
  for (const entry of raw) {
    const voiceId = typeof entry.voice_id === "string" ? entry.voice_id : "";
    const name = typeof entry.name === "string" ? entry.name : "";
    if (voiceId === "" || name === "") continue;
    rows.push({
      voice_id: voiceId,
      name,
      language: typeof entry.language === "string" ? entry.language : undefined,
      accent: typeof entry.accent === "string" ? entry.accent : undefined,
      age: typeof entry.age === "string" ? entry.age : undefined,
      gender: typeof entry.gender === "string" ? entry.gender : undefined,
      sample_audio: typeof entry.sample_audio === "string" ? entry.sample_audio : undefined,
    });
  }
  return rows;
}

function collectValues(rows: VoiceRow[], key: "language" | "accent" | "age"): string[] {
  const seen = new Set<string>();
  for (const row of rows) {
    const value = row[key];
    if (typeof value === "string" && value !== "") seen.add(value);
  }
  return [...seen].sort();
}

function expectedSearchNames(rows: VoiceRow[], query: string): string[] {
  const lowered = query.trim().toLowerCase();
  return rows
    .filter(
      (row) =>
        row.name.toLowerCase().includes(lowered) ||
        row.voice_id.toLowerCase().includes(lowered),
    )
    .map((row) => row.name);
}

function rowNames(page: Page): Promise<string[]> {
  return ui(page, "voice-row-name").allTextContents();
}

/** 选一个筛选档后，等行数落到预期（客户端筛，无请求）。 */
async function expectVisibleVoiceNames(page: Page, expected: string[]): Promise<void> {
  await expect.poll(async () => rowNames(page), { timeout: 5_000 }).toEqual(expected);
}

function countVoicesRequests(page: Page): () => number {
  let count = 0;
  page.on("request", (request) => {
    if (request.method() === "GET" && gatewayPath(request.url()) === VOICES_PATH) count += 1;
  });
  return () => count;
}

test("【入口·素材库/音色】voice-search：输入名字/voice_id → 客户端筛选 → 行集合逐字匹配；清空复原", async ({
  page,
}) => {
  const requests = countVoicesRequests(page);
  const voices = await bootVoicePanel(page);
  const rows = toVoiceRows(voices);
  const requestsAfterBoot = requests();
  expect(requestsAfterBoot).toBeGreaterThan(0);

  // hop 1：按 name 搜（大小写不敏感）。
  const first = rows[0];
  await ui(page, "voice-search").fill(first.name);
  await expect(ui(page, "voice-search")).toHaveValue(first.name);
  // hop 2：filteredVoices 客户端筛 → DOM 行集合。
  await expectVisibleVoiceNames(page, expectedSearchNames(rows, first.name));

  // hop 3：按 voice_id 搜（第二把嗓音；没有第二把则复用第一把）。
  const second = rows[1] ?? rows[0];
  await ui(page, "voice-search").fill(second.voice_id);
  await expect(ui(page, "voice-search")).toHaveValue(second.voice_id);
  await expectVisibleVoiceNames(page, expectedSearchNames(rows, second.voice_id));

  // 末跳：未命中 → 行清空、自定义行出现（目录精确匹配失败的产品现场）。
  const miss = `r24-no-such-voice-${RUN_TAG}`;
  await ui(page, "voice-search").fill(miss);
  await expect(ui(page, "voice-row")).toHaveCount(0);
  await expect(ui(page, "voice-custom-row")).toBeVisible();
  await expect(ui(page, "voice-custom-row")).toContainText(miss);

  // 清空 → 全量行复原。
  await ui(page, "voice-search").fill("");
  await expectVisibleVoiceNames(page, rows.map((row) => row.name));

  // 末跳证据：搜索是纯客户端筛，期间 GET /api/speech/voices 计数不变。
  expect(requests()).toBe(requestsAfterBoot);

  console.log(`[r24][voice-search] voices=${rows.map((row) => row.name).join(",")}`);
  console.log(`[r24][voice-search] voices_get_count=${requests()}`);
});

test("【入口·素材库/音色】voice-filter-language：选真实语言档 → 客户端等值筛 → 行集合按语言收敛", async ({
  page,
}) => {
  const requests = countVoicesRequests(page);
  const voices = await bootVoicePanel(page);
  const rows = toVoiceRows(voices);
  const requestsAfterBoot = requests();
  expect(requestsAfterBoot).toBeGreaterThan(0);
  const select = ui(page, "voice-filter-language");
  const languages = collectValues(rows, "language");

  // hop 1：选项按数据派生（全部 + 去重排序的语言）。
  expect(await select.locator("option").allTextContents()).toEqual(["全部", ...languages]);
  expect(languages.length, "real local TTS catalog must expose at least one language").toBeGreaterThan(0);

  // hop 2：逐档 selection → setFilters.language → 等值筛。
  for (const language of languages) {
    await select.selectOption(language);
    await expect(select).toHaveValue(language);
    const expected = rows.filter((row) => row.language === language).map((row) => row.name);
    await expectVisibleVoiceNames(page, expected);
  }

  // 末跳：回「全部」→ 全量行复原。
  await select.selectOption("");
  await expect(select).toHaveValue("");
  await expectVisibleVoiceNames(page, rows.map((row) => row.name));

  // 客户端筛：不发新的音色库请求。
  expect(requests()).toBe(requestsAfterBoot);

  console.log(`[r24][voice-filter-language] options=${JSON.stringify(["全部", ...languages])}`);
  console.log(`[r24][voice-filter-language] voices_get_count=${requests()}`);
});

test("【入口·素材库/音色】voice-filter-accent：无 accent 数据 ⇒ 控件隐藏；说明行按实际缺失项生成", async ({
  page,
}) => {
  const requests = countVoicesRequests(page);
  const voices = await bootVoicePanel(page);
  const rows = toVoiceRows(voices);
  const requestsAfterBoot = requests();
  expect(requestsAfterBoot).toBeGreaterThan(0);
  const accents = collectValues(rows, "accent");
  const ages = collectValues(rows, "age");
  const hiddenLabels = [
    ...(accents.length === 0 ? ["口音"] : []),
    ...(ages.length === 0 ? ["年龄"] : []),
  ];
  const select = ui(page, "voice-filter-accent");

  // hop 1：有数据 ⇒ 选项＝全部 + 数据里的 accent 去重排序；无数据 ⇒ 控件收掉（P-35）。
  if (accents.length === 0) {
    await expect(select).toHaveCount(0);
    // 收掉筛选不影响音色行本身（行全量仍在）。
    await expect(ui(page, "voice-row")).toHaveCount(rows.length);
    console.log("[r24][voice-filter-accent] no accent data; filter hidden");
  } else {
    await expect(select).toBeVisible();
    expect(await select.locator("option").allTextContents()).toEqual(["全部", ...accents]);

    // hop 2：逐档 selection → setFilters.accent → 等值筛。
    for (const accent of accents) {
      await select.selectOption(accent);
      await expect(select).toHaveValue(accent);
      const expected = rows.filter((row) => row.accent === accent).map((row) => row.name);
      await expectVisibleVoiceNames(page, expected);
    }
    await select.selectOption("");
    await expect(select).toHaveValue("");
    await expectVisibleVoiceNames(page, rows.map((row) => row.name));
  }

  // 说明行逐字＝**实际**缺失项：缺谁点谁，有数据的那个不许被说成缺失。
  const notice = ui(page, "voice-filter-unavailable");
  if (hiddenLabels.length === 0) {
    await expect(notice).toHaveCount(0);
  } else {
    await expect(notice).toHaveText(`当前语音源不提供${hiddenLabels.join("、")}筛选`);
    for (const [label, values] of [["口音", accents], ["年龄", ages]] as const) {
      if (values.length > 0) await expect(notice).not.toContainText(label);
    }
  }

  expect(requests()).toBe(requestsAfterBoot);

  console.log(`[r24][voice-filter-accent] hidden=${JSON.stringify(hiddenLabels)}`);
  console.log(`[r24][voice-filter-accent] voices_get_count=${requests()}`);
});

test("【入口·素材库/音色】voice-filter-age：无 age 数据 ⇒ 控件隐藏；说明行按实际缺失项生成", async ({
  page,
}) => {
  const requests = countVoicesRequests(page);
  const voices = await bootVoicePanel(page);
  const rows = toVoiceRows(voices);
  const requestsAfterBoot = requests();
  expect(requestsAfterBoot).toBeGreaterThan(0);
  const accents = collectValues(rows, "accent");
  const ages = collectValues(rows, "age");
  const hiddenLabels = [
    ...(accents.length === 0 ? ["口音"] : []),
    ...(ages.length === 0 ? ["年龄"] : []),
  ];
  const select = ui(page, "voice-filter-age");

  if (ages.length === 0) {
    await expect(select).toHaveCount(0);
    await expect(ui(page, "voice-row")).toHaveCount(rows.length);
    console.log("[r24][voice-filter-age] no age data; filter hidden");
  } else {
    await expect(select).toBeVisible();
    expect(await select.locator("option").allTextContents()).toEqual(["全部", ...ages]);
    for (const age of ages) {
      await select.selectOption(age);
      await expect(select).toHaveValue(age);
      const expected = rows.filter((row) => row.age === age).map((row) => row.name);
      await expectVisibleVoiceNames(page, expected);
    }
    await select.selectOption("");
    await expect(select).toHaveValue("");
    await expectVisibleVoiceNames(page, rows.map((row) => row.name));
  }

  const notice = ui(page, "voice-filter-unavailable");
  if (hiddenLabels.length === 0) {
    await expect(notice).toHaveCount(0);
  } else {
    await expect(notice).toHaveText(`当前语音源不提供${hiddenLabels.join("、")}筛选`);
    for (const [label, values] of [["口音", accents], ["年龄", ages]] as const) {
      if (values.length > 0) await expect(notice).not.toContainText(label);
    }
  }

  expect(requests()).toBe(requestsAfterBoot);

  console.log(`[r24][voice-filter-age] hidden=${JSON.stringify(hiddenLabels)}`);
  console.log(`[r24][voice-filter-age] voices_get_count=${requests()}`);
});

test("【阻塞证据·素材库/音色】voice-play-sample：真实本地目录缺 sample_audio ⇒ 试听 audio 不渲染（云轨待凭据）", async ({
  page,
}) => {
  const voices = await bootVoicePanel(page);
  const rows = toVoiceRows(voices);

  // 阻塞证据 1：上游真回体没有任何一条带 sample_audio。
  const withSample = rows.filter(
    (row) => typeof row.sample_audio === "string" && row.sample_audio !== "",
  );
  expect(withSample.length, "local TTS catalog must not expose sample_audio").toBe(0);

  // 阻塞证据 2：行照常渲染，但试听 audio 元素一个都没有。
  await expect(ui(page, "voice-row")).toHaveCount(rows.length);
  await expect(ui(page, "voice-play-sample")).toHaveCount(0);
  expect(await page.locator('[data-testid="voice-panel"] audio').count()).toBe(0);

  console.log(`[r24][voice-play-sample] voices=${rows.length} sample_audio=0 audio_elements=0`);
});

// ═════════════════════════════════════════════════════════════════════════
// 画布：时长两端 / 面板菜单 / 文本浮层关闭
// ═════════════════════════════════════════════════════════════════════════

async function findBlankViewportSpot(page: Page): Promise<{ x: number; y: number }> {
  const boxes: { x: number; y: number; width: number; height: number }[] = [];
  for (const card of await nodeCards(page).all()) {
    const box = await card.boundingBox();
    if (box !== null) boxes.push(box);
  }
  for (const selector of [".react-flow__minimap", '[data-canvas-corner="bottom-right"]']) {
    const locator = page.locator(selector);
    if ((await locator.count()) > 0) {
      const box = await locator.first().boundingBox();
      if (box !== null) boxes.push(box);
    }
  }
  const overlaps = (x: number, y: number): boolean =>
    boxes.some(
      (b) =>
        x >= b.x - 24 && x <= b.x + b.width + 24 && y >= b.y - 24 && y <= b.y + b.height + 24,
    );
  for (let y = 220; y <= 640; y += 70) {
    for (let x = 260; x <= 1120; x += 70) {
      if (!overlaps(x, y)) return { x, y };
    }
  }
  throw new Error("no blank canvas spot found");
}

async function openPaneMenu(page: Page): Promise<Locator> {
  const spot = await findBlankViewportSpot(page);
  await page.mouse.click(spot.x, spot.y, { button: "right" });
  const menu = page.locator('[data-action-ui-id="canvas.pane-context-menu"]');
  await expect(menu).toBeVisible();
  return menu;
}

test("【画布·参数】canvas.params.duration-min：时长卡渲染 → 左端静态灰字 4s（不可点、aria-hidden）", async ({
  page,
}) => {
  await bootWorkspace(page);
  const created = await createGenerationTaskCardViaUi(page, "h3_t2v");

  // hop 1：节点落盘（时长控件的判据来自该节点的 data.model_id）。
  const file = readCanvasFileOnDisk();
  const diskNode = (file?.nodes ?? []).find((node) => node.id === created.nodeId);
  expect(diskNode?.data?.model_id).toBe("h3_t2v");

  // 2026-10-30 起参数在「详细编辑」窗；卡面不再直接画滑杆。
  const detail = await openCardDetail(page, created.card);

  // hop 2：滑杆的范围（两端静态标签就是从这一组档位派生的）。
  const thumb = detail.locator('[data-action-ui-id="canvas.params.duration-slider"]');
  await expect(thumb).toHaveAttribute("aria-valuemin", "4");
  await expect(thumb).toHaveAttribute("aria-valuemax", "15");

  // 末跳：左端标签。
  const min = detail.locator('[data-action-ui-id="canvas.params.duration-min"]');
  await expect(min).toBeVisible();
  await expect(min).toHaveText("4s");
  await expect(min).toHaveAttribute("aria-hidden", "true");
  expect(await min.evaluate((element) => element.tagName)).toBe("SPAN");
  expect(await min.getAttribute("role")).toBeNull();
  expect(await min.getAttribute("tabindex")).toBeNull();

  // 不可点：点击后文案不变、不另开对话框（当前详情节本身就占 1 个 dialog）。
  const box = await min.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.click(box!.x + box!.width / 2, box!.y + box!.height / 2);
  await expect(min).toHaveText("4s");
  await expect(page.locator('[role="dialog"]')).toHaveCount(1);

  console.log(`[r24][duration-min] node_id=${created.nodeId} min=4s`);
});

test("【画布·参数】canvas.params.duration-max：时长卡渲染 → 右端静态灰字 15s（不可点、aria-hidden）", async ({
  page,
}) => {
  await bootWorkspace(page);
  const created = await createGenerationTaskCardViaUi(page, "h3_t2v");

  const file = readCanvasFileOnDisk();
  const diskNode = (file?.nodes ?? []).find((node) => node.id === created.nodeId);
  expect(diskNode?.data?.model_id).toBe("h3_t2v");

  const detail = await openCardDetail(page, created.card);
  const thumb = detail.locator('[data-action-ui-id="canvas.params.duration-slider"]');
  await expect(thumb).toHaveAttribute("aria-valuemin", "4");
  await expect(thumb).toHaveAttribute("aria-valuemax", "15");

  const max = detail.locator('[data-action-ui-id="canvas.params.duration-max"]');
  await expect(max).toBeVisible();
  await expect(max).toHaveText("15s");
  await expect(max).toHaveAttribute("aria-hidden", "true");
  expect(await max.evaluate((element) => element.tagName)).toBe("SPAN");
  expect(await max.getAttribute("role")).toBeNull();
  expect(await max.getAttribute("tabindex")).toBeNull();

  const box = await max.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.click(box!.x + box!.width / 2, box!.y + box!.height / 2);
  await expect(max).toHaveText("15s");
  await expect(page.locator('[role="dialog"]')).toHaveCount(1);

  console.log(`[r24][duration-max] node_id=${created.nodeId} max=15s`);
});

test("【画布·面板菜单】canvas.pane-context-menu（派单记作 canvas-text-pane-menu）：右键空白 → 撤销/重做菜单上屏 → Esc 收起", async ({
  page,
}) => {
  await bootWorkspace(page);
  await createTextCardViaUi(page);

  // hop 1：右键空白 → handlePaneContextMenu 记坐标。
  const menu = await openPaneMenu(page);
  await expect(menu).toHaveAttribute("data-action-ui-id", "canvas.pane-context-menu");

  // hop 2：两条目挂载（撤销/重做各一颗）。
  const undoItem = page.locator('[data-action-ui-id="canvas.pane-menu-undo"]');
  const redoItem = page.locator('[data-action-ui-id="canvas.pane-menu-redo"]');
  await expect(undoItem).toBeVisible();
  await expect(redoItem).toBeVisible();
  await expect(undoItem).toContainText("撤销");
  await expect(redoItem).toContainText("重做");

  // 末跳：Esc 收起（菜单卸载）。
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);

  console.log("[r24][pane-context-menu] undo+redo visible; escape closed");
});

test("【编辑器·文本】canvas-text-close：关前冲出未落盘正文 → POST text-node(201) → .md 落盘；没动笔则不写", async ({
  page,
}) => {
  await bootWorkspace(page);
  const created = await createTextCardViaUi(page);
  await openFullscreenEditor(page, created.card);
  const dialog = page.locator('[role="dialog"][aria-label="文本编辑"]');
  await expect(dialog).toBeVisible();

  const marker = `r24close-${RUN_TAG}`;
  const flushPromise = waitForDraftPost(page, created.nodeId, marker);
  await typeIntoEditor(page, marker);
  await page.waitForTimeout(100);

  // hop 1：800ms 防抖还没到——盘上此刻不该有这一笔（证明下面写的是"关前冲出"）。
  expect(readTextFile(created.absPath)).not.toContain(marker);

  // hop 2：点 ✕ → decideFullscreenCloseAction → flushDraftSave → persistMarkdownDraft → POST。
  await page.locator('[data-action-ui-id="canvas-text-close"]').click();
  const flushResponse = await flushPromise;
  expect(flushResponse.status()).toBe(201);
  const flushBody = parseJsonBody(flushResponse.request());
  expect(flushBody?.nodeId).toBe(created.nodeId);
  expect(flushBody?.mode).toBe("replace");
  expect(String(flushBody?.content ?? "")).toContain(marker);

  // 末跳 1：浮层关闭。
  await expect(dialog).toBeHidden();
  // 末跳 2：盘上 .md 真含 marker。
  await expect.poll(() => readTextFile(created.absPath), { timeout: 10_000 }).toContain(marker);

  // 附加分支：没动笔直接关 ⇒ 不发 text-node 写请求。
  const untouched = await createTextCardViaUi(page);
  await openFullscreenEditor(page, untouched.card);
  await expect(dialog).toBeVisible();
  let writesForUntouched = 0;
  const listener = (request: Request): void => {
    if (request.method() !== "POST") return;
    if (!pathnameOf(request.url()).endsWith("/api/canvas/text-node")) return;
    const body = parseJsonBody(request);
    if (body?.nodeId === untouched.nodeId) writesForUntouched += 1;
  };
  page.on("request", listener);
  await page.locator('[data-action-ui-id="canvas-text-close"]').click();
  await expect(dialog).toBeHidden();
  await page.waitForTimeout(1_000);
  page.off("request", listener);
  expect(writesForUntouched).toBe(0);

  console.log(`[r24][text-close] node_id=${created.nodeId} path=${created.absPath}`);
  console.log(`[r24][text-close] md_sha256=${sha256Hex(fs.readFileSync(created.absPath))}`);
  console.log(`[r24][text-close] untouched_node=${untouched.nodeId} writes=0`);
});

// ═════════════════════════════════════════════════════════════════════════
// 素材库：附件行 / 空态 / 加入创作页容器
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-attachment-row：真库附件行 → 编辑框渲染 id/文件名/类型/大小", async ({
  page,
}) => {
  const filename = `r24-row-${RUN_TAG}.png`;
  const blob = writeBlobFixture(filename);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R24-row-${RUN_TAG}`,
    description: "R24 attachment-row fixture",
    attachments: [
      {
        blobPath: blob.blobPath,
        kind: "image",
        originalFilename: filename,
        byteSize: blob.byteSize,
      },
    ],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  const attachment = canvas.attachments[0];
  expect(attachment).toBeDefined();
  const attachmentId = attachment?.id ?? "";
  expect(attachmentId).not.toBe("");
  const expectedKb = Math.max(1, Math.round(blob.byteSize / 1024));

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // hop 1：行挂载到编辑框（data-attachment-id 来自真库那一行）。
  const row = attachmentRow(page, attachmentId);
  await expect(row).toBeVisible();
  await expect(row).toHaveAttribute("data-attachment-id", attachmentId);

  // 末跳：四个可观察字段逐字（文件名/类型/大小/唯一条数）。
  await expect(row).toContainText(filename);
  await expect(row).toContainText("图片");
  await expect(row).toContainText(`${expectedKb} KB`);
  await expect(page.locator('[data-action-ui-id="asset-center-attachment-row"]')).toHaveCount(1);

  // 真库对账：UI 那一行就是 SQLite 的这一行。
  const dbRows = queryRows(
    "SELECT id,kind,blob_path,original_filename,byte_size FROM entity_attachments WHERE entity_id = ?",
    [entity.id],
  );
  expect(dbRows.length).toBe(1);
  expect(dbRows[0]?.id).toBe(attachmentId);
  expect(dbRows[0]?.original_filename).toBe(filename);
  expect(dbRows[0]?.byte_size).toBe(blob.byteSize);

  console.log(`[r24][attachment-row] entity=${entity.id} attachment=${attachmentId}`);
  console.log(`[r24][attachment-row] blob=${blob.absPath} md5=${crypto.createHash("md5").update(blob.bytes).digest("hex")}`);
});

test("【入口·素材库】asset-center-attachments-empty：无附件实体 → 编辑框空态文案逐字上屏", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R24-empty-${RUN_TAG}`,
    description: "R24 attachments-empty fixture",
  });

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // hop 1 / 末跳：空态是"真的渲染出来"，不是"没有行"。
  const empty = page.locator('[data-action-ui-id="asset-center-attachments-empty"]');
  await expect(empty).toBeVisible();
  await expect(empty).toHaveText("这个主体还没有附件。");
  await expect(page.locator('[data-action-ui-id="asset-center-attachment-row"]')).toHaveCount(0);

  console.log(`[r24][attachments-empty] entity=${entity.id} empty_text=这个主体还没有附件。`);
});

test("【入口·素材库】asset-center-materialize：编辑框点「加入创作页」→ 子对话框容器上屏（路径框/加入钮）→ 收起卸载", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R24-materialize-${RUN_TAG}`,
    description: "R24 materialize container fixture",
  });

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  const container = page.locator('[data-action-ui-id="asset-center-materialize"]');
  // hop 0：初始未渲染（`materializeOpen` 闸）。
  await expect(container).toHaveCount(0);

  // hop 1：点「加入创作页」→ setMaterializeOpen(true)。
  await page.locator('[data-action-ui-id="asset-center-entity-edit-materialize"]').click();
  await expect(container).toBeVisible();

  // hop 2 / 末跳：容器内容（文案/路径输入/加入钮禁用）逐项上屏。
  await expect(container).toContainText("加入哪个创作页（工作区绝对路径）");
  const pathInput = page.locator('[data-action-ui-id="asset-center-materialize-path"]');
  const submit = page.locator('[data-action-ui-id="asset-center-materialize-submit"]');
  await expect(pathInput).toBeVisible();
  await expect(pathInput).toHaveValue("");
  await expect(submit).toBeDisabled();

  await pathInput.fill(path.join(os.tmpdir(), "2c-e2e", "controls-r24", "ws", RUN_TAG));
  await expect(submit).toBeEnabled();

  // hop 3：收起 → 容器卸载。
  await container.getByRole("button", { name: "收起" }).click();
  await expect(container).toHaveCount(0);

  console.log(`[r24][materialize] entity=${entity.id} container shown and unloaded`);
});
