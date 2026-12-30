/**
 * 控件全量测试 · R9 路：素材库 · 附件编辑（15 个控件）
 *
 * ## 本文件覆盖的控件与链路坐标（来源＝素材库族链路勘测（2026-10-17，不入本仓）第 2 节实读行号）
 *
 * | 控件 id | 步数 | 末跳类型 |
 * |---|---|---|
 * | `asset-center-attachment-prompt-save` | 5 | **写库**（attachments.meta_json.prompt）+ UI |
 * | `asset-center-attachment-prompt-toggle` | 1 | UI（提示词输入行展开/收起） |
 * | `asset-center-attachment-prompt` | 1 | UI 本地态（值进 PATCH 体） |
 * | `asset-center-attachment-remove` | 4 | **写库**（附件表整表替换；blob 原地不动） |
 * | `asset-center-attachment-row` | 0 | 纯渲染（行＋文件名＋封面标记） |
 * | `asset-center-attachment-set-cover` | 4 | **写库**（entities.metadata_json.coverBlobPath）＋写盘（删旧封面） |
 * | `asset-center-attachments-append` | 5 | **写盘（blob 拷贝）＋写库（附件 INSERT）** |
 * | `asset-center-attachments-empty` | 0 | 纯渲染（空态文案） |
 * | `asset-center-attachments-upload-input` | 约 6 | **写盘（blob）＋写库（附件表整表替换）** |
 * | `asset-center-attachments-upload` | 1 | 浏览器文件选择器打开（`filechooser` 事件） |
 * | `asset-center-attachments-workspace-path` | 1 | UI 本地态（决定「添加为附件」钮可用） |
 * | `asset-center-attachments` | 0 | 纯渲染（附件区容器） |
 * | `asset-center-toolbar-import-input` | 5 | **写盘（blob）＋写库（实体/附件 INSERT）** |
 * | `asset-center-toolbar-import` | 1 | 浏览器文件选择器打开（`filechooser` 事件） |
 * | `asset-center-materialize-path` | 1 | UI 本地态（决定「加入」钮可用） |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口由跑测命令给。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   每条断言用的 `waitForResponse` 谓词都带**本次请求身份**（实体 id／文件名／附件 id）。
 * - 真库/盘：`E2E_DATA_DIR` 指向隔离数据根；SQLite 实读
 *   `<DATA>/.asset-center/meta/asset-center.sqlite` 的 `entities` / `entity_attachments`；
 *   blob 落 `<DATA>/.asset-center/attachments/**`。
 * - 写路径：测试 fixture（上传文件／工作区源文件／导入 ZIP）一律写在
 *   `E2E_ISOLATION_ROOT`（默认 `%TEMP%/2c-e2e/controls-r9`）之下；本文件拒绝在任何
 *   其他根下跑写类链路。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ★ fixture 说明：实体一律经**真 HTTP** `POST /api/asset-center/entities` 建立（真库写入）；
 *   附件 blob 先写到 `<DATA>/.asset-center/attachments/` 再由真 API 引用（与 `uploadBlob`
 *   落点同形）。导入 ZIP 用网关自己的 `GET entities/:id/export` 生成（同一条真实链路），
 *   再喂给导入控件 —— 不是手搓格式。
 *
 * 运行命令见本轮控件测试记录 r9（不入本仓）。
 */
import { expect, test, type Page, type Request, type Response } from "@playwright/test";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { isRunOwnedEntity } from "../helpers/runScopedCleanup";
import { anyEnvMissing, requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const DATA_ROOT = requireEnvOrSkip("E2E_DATA_DIR", "无法定位真实资产中心 SQLite（拒绝猜测）");
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8870").replace(/\/+$/, "");
const ISOLATION_ROOT = (
  process.env.E2E_ISOLATION_ROOT ?? path.join(os.tmpdir(), "2c-e2e", "controls-r9")
).trim();
const WORKSPACE_ROOT = (() => {
  const canvasJson = (process.env.E2E_CANVAS_JSON ?? "").trim();
  return canvasJson === "" ? path.join(ISOLATION_ROOT, "ws") : path.dirname(canvasJson);
})();

function assertInsideIsolationRoot(target: string, label: string): void {
  const resolvedRoot = path.resolve(ISOLATION_ROOT);
  const resolvedTarget = path.resolve(target);
  if (resolvedTarget !== resolvedRoot && !resolvedTarget.startsWith(`${resolvedRoot}${path.sep}`)) {
    throw new Error(`${label} 不在隔离根下：${resolvedTarget}（隔离根=${resolvedRoot}）`);
  }
}

// 缺 E2E_DATA_DIR 时本文件已判 skip（requireEnvOrSkip）——占位路径当然不在隔离根下，
// 这两条模块顶层断言随之跳过；真给了 env 但越界时仍然响亮失败。
if (!anyEnvMissing(["E2E_DATA_DIR"])) {
  assertInsideIsolationRoot(DATA_ROOT, "E2E_DATA_DIR");
  assertInsideIsolationRoot(WORKSPACE_ROOT, "E2E_CANVAS_JSON 的目录");
}

const ASSET_CENTER_ROOT = path.join(DATA_ROOT, ".asset-center");
const ASSET_CENTER_DB = path.join(ASSET_CENTER_ROOT, "meta", "asset-center.sqlite");
const ARTIFACTS_DIR = path.join(ISOLATION_ROOT, "artifacts");
const ENTITIES_API_URL = `${GATEWAY_BASE}/api/asset-center/entities`;
const RUN_TOKEN = crypto.randomUUID().slice(0, 8);

test.setTimeout(120_000);

// ── 形状 ─────────────────────────────────────────────────────────────────

interface EntityAttachment {
  id: string;
  entityId: string;
  kind: string;
  blobPath: string;
  originalFilename: string;
  byteSize: number;
  ord: number;
  meta?: Record<string, unknown>;
}

interface AssetEntity {
  id: string;
  type: string;
  name: string;
  description: string;
  metadata?: Record<string, unknown>;
  deletedAt?: number | null;
}

interface EntityWithAttachments extends AssetEntity {
  attachments: EntityAttachment[];
}

interface CreateEntityInput {
  type: string;
  name: string;
  description?: string;
  metadata?: Record<string, unknown>;
  attachments?: {
    blobPath: string;
    kind: string;
    originalFilename: string;
    byteSize: number;
    meta?: Record<string, unknown>;
  }[];
}

interface AttachmentFixture {
  blobPath: string;
  byteSize: number;
  absPath: string;
  bytes: Buffer;
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function createEntityViaApi(input: CreateEntityInput): Promise<AssetEntity> {
  const response = await fetch(ENTITIES_API_URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  const text = await response.text();
  expect(response.status, `POST entities 失败：${text}`).toBe(201);
  const payload = JSON.parse(text) as { entity?: AssetEntity };
  const entity = payload.entity;
  if (entity === undefined || entity.id === "") {
    throw new Error(`POST entities 回体缺 entity.id：${text}`);
  }
  return entity;
}

async function getEntityCanvasViaApi(entityId: string): Promise<EntityWithAttachments> {
  const response = await fetch(
    `${ENTITIES_API_URL}/${encodeURIComponent(entityId)}?fields=canvas`,
  );
  const text = await response.text();
  expect(response.status, `GET entities/${entityId}?fields=canvas 失败：${text}`).toBe(200);
  const payload = JSON.parse(text) as { entity?: EntityWithAttachments };
  const entity = payload.entity;
  if (entity === undefined) {
    throw new Error(`GET entities/${entityId}?fields=canvas 回体缺 entity：${text}`);
  }
  return entity;
}

async function listEntitiesViaApi(): Promise<AssetEntity[]> {
  const response = await fetch(ENTITIES_API_URL);
  const text = await response.text();
  expect(response.status, `GET entities 失败：${text}`).toBe(200);
  const payload = JSON.parse(text) as { entities?: AssetEntity[] };
  return payload.entities ?? [];
}

async function deleteEntityViaApi(entityId: string): Promise<void> {
  const response = await fetch(`${ENTITIES_API_URL}/${encodeURIComponent(entityId)}`, {
    method: "DELETE",
  });
  expect(response.status, `DELETE entities/${entityId} 失败`).toBe(200);
}

/**
 * 清理只删「本跑创建的实体」（名/描述含 `RUN_TOKEN`）。
 *
 * Why 不再全删：隔离根若被指到真实/复用目录，全删会清空整库。夹具名都带本跑 token，
 * 按 token 过滤后误删上限＝本跑自己造的实体。
 * Why 循环内 DELETE：网关不提供批量删；实体数＝本文件用例数（≤15），量级固定，不构成
 * 性能瓶颈（工程规范第 8 条针对的是大循环 I/O）。
 */
async function deleteRunOwnedEntities(): Promise<void> {
  for (const entity of await listEntitiesViaApi()) {
    if (!isRunOwnedEntity(entity, RUN_TOKEN)) continue;
    await deleteEntityViaApi(entity.id);
  }
}

/**
 * 纯判据用例不需要真栈，但文件级 `beforeAll`/`afterAll` 对 `-g` 过滤后的用例仍会执行；
 * 网关不可达是此时**预期**的状态。这里只探测可达性：不可达就跳过套件级清理并**出声**；
 * 真栈跑测里网关若真挂了，各用例自己的首跳请求会失败，跳过清理不会掩盖问题。
 */
async function isGatewayReachable(): Promise<boolean> {
  try {
    const response = await fetch(ENTITIES_API_URL, { signal: AbortSignal.timeout(3_000) });
    if (!response.ok) {
      console.warn(`[R9] 网关读列表回 ${response.status}，跳过套件级清理`);
      return false;
    }
    return true;
  } catch (error) {
    console.warn(
      `[R9] 网关不可达，跳过套件级清理（纯判据用例不需要真栈）：${String(error)}`,
    );
    return false;
  }
}

/** 把 blob 字节写进资产中心池（与服务端 `uploadBlob` 同落点），返回建实体要的字段。 */
function writeBlobFixture(originalFilename: string): AttachmentFixture {
  const attachmentId = crypto.randomUUID();
  const extension = path.extname(originalFilename);
  const blobPath = `attachments/${attachmentId}${extension}`;
  const absPath = path.join(ASSET_CENTER_ROOT, ...blobPath.split("/"));
  fs.mkdirSync(path.dirname(absPath), { recursive: true });
  const bytes = Buffer.from(
    `R9-FIXTURE ${RUN_TOKEN} ${attachmentId} ${crypto.randomUUID()}`,
    "utf8",
  );
  fs.writeFileSync(absPath, bytes);
  return { blobPath, byteSize: bytes.length, absPath, bytes };
}

/** 上传文件 fixture：落隔离根 `artifacts/`，文件名唯一，内容可逐字比对。 */
function writeUploadFixture(filename: string): { absPath: string; bytes: Buffer } {
  fs.mkdirSync(ARTIFACTS_DIR, { recursive: true });
  const absPath = path.join(ARTIFACTS_DIR, filename);
  assertInsideIsolationRoot(absPath, "上传 fixture");
  const bytes = Buffer.from(`R9-UPLOAD ${RUN_TOKEN} ${filename} ${crypto.randomUUID()}`, "utf8");
  fs.writeFileSync(absPath, bytes);
  return { absPath, bytes };
}

/** 工作区源文件 fixture：落 `<workspace>/` 下（append 链的 workspaceRelPath 解析根）。 */
function writeWorkspaceFixture(filename: string): { relPath: string; absPath: string; bytes: Buffer } {
  const absPath = path.join(WORKSPACE_ROOT, filename);
  assertInsideIsolationRoot(absPath, "工作区 fixture");
  fs.mkdirSync(path.dirname(absPath), { recursive: true });
  const bytes = Buffer.from(`R9-WORKSPACE ${RUN_TOKEN} ${filename}`, "utf8");
  fs.writeFileSync(absPath, bytes);
  return { relPath: filename, absPath, bytes };
}

function blobAbsPath(relativeBlobPath: string): string {
  return path.join(ASSET_CENTER_ROOT, ...relativeBlobPath.split("/"));
}

// ── 真 SQLite 读（跑测侧另起 node 进程；沿用 R1 的既有读数手法）─────────

const DB_QUERY_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]%OPTS%);",
  "const rows=db.prepare(process.argv[2]).all(...process.argv.slice(3));",
  "process.stdout.write(JSON.stringify(rows));",
].join("");

function runDbQuery(options: string, sql: string, params: readonly string[]): string {
  return execFileSync(
    process.execPath,
    ["-e", DB_QUERY_SCRIPT.replace("%OPTS%", options), ASSET_CENTER_DB, sql, ...params],
    { encoding: "utf8" },
  );
}

/** 读一组行。WAL 库 + readOnly 连接失败是环境问题，不伪装成"行不存在"。 */
function queryRows(sql: string, params: readonly string[] = []): Record<string, unknown>[] {
  if (!fs.existsSync(ASSET_CENTER_DB)) {
    throw new Error(`资产中心 SQLite 不存在：${ASSET_CENTER_DB}`);
  }
  let raw: string;
  try {
    raw = runDbQuery(",{readOnly:true}", sql, params);
  } catch (readOnlyError) {
    try {
      raw = runDbQuery("", sql, params);
    } catch (plainError) {
      throw new Error(
        `资产中心 SQLite 连接失败（readOnly 与普通连接都失败，不是"行不存在"）：` +
          `readOnly=${String(readOnlyError)}；plain=${String(plainError)}`,
      );
    }
  }
  return JSON.parse(raw) as Record<string, unknown>[];
}

function queryEntityRow(entityId: string): Record<string, unknown> | null {
  const rows = queryRows(
    "SELECT id,type,name,description,metadata_json,deleted_at FROM entities WHERE id = ?",
    [entityId],
  );
  return rows[0] ?? null;
}

function queryAttachmentRows(entityId: string): Record<string, unknown>[] {
  return queryRows(
    "SELECT id,entity_id,kind,blob_path,original_filename,byte_size,ord,meta_json\n" +
      "         FROM entity_attachments WHERE entity_id = ? ORDER BY ord ASC, id ASC",
    [entityId],
  );
}

function parseJsonObject(raw: unknown): Record<string, unknown> {
  if (typeof raw !== "string" || raw === "") return {};
  const parsed = JSON.parse(raw) as unknown;
  return typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)
    ? (parsed as Record<string, unknown>)
    : {};
}

// ── 页面 helper ──────────────────────────────────────────────────────────

function isEntitiesGet(response: Response): boolean {
  if (response.request().method() !== "GET") return false;
  return new URL(response.url()).pathname.endsWith("/api/asset-center/entities");
}

function isEntitiesGetRequest(request: Request): boolean {
  if (request.method() !== "GET") return false;
  return new URL(request.url()).pathname.endsWith("/api/asset-center/entities");
}

/** 进素材库「创作资产」分区（2026-10-30 v3 后默认落「项目文件」）：等首次列表 GET 与加载态收梢。 */
async function bootAssets(page: Page): Promise<void> {
  const firstList = page.waitForResponse(isEntitiesGet);
  await page.goto("/#/assets");
  await page.getByTestId("assets-section-creative").click();
  await page.getByTestId("asset-center-panel").waitFor();
  await firstList;
  await expect(page.getByText("主体加载中…", { exact: true })).toHaveCount(0);
}

function entityCard(page: Page, entityId: string) {
  return page.locator(
    `[data-action-ui-id="asset-center-entity-card"][data-entity-id="${entityId}"]`,
  );
}

function attachmentRow(page: Page, attachmentId: string) {
  return page.locator(
    `[data-action-ui-id="asset-center-attachment-row"][data-attachment-id="${attachmentId}"]`,
  );
}

/** 打开实体编辑对话框：等 `GET entities/:id?fields=canvas` 与附件区上屏。 */
async function openEntityEditor(page: Page, entityId: string): Promise<void> {
  const detail = page.waitForResponse((response) => {
    if (response.request().method() !== "GET") return false;
    const url = new URL(response.url());
    return url.pathname.endsWith(`/api/asset-center/entities/${entityId}`);
  });
  await entityCard(page, entityId).click();
  const detailResponse = await detail;
  expect(detailResponse.status()).toBe(200);
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");
  await expect(page.getByTestId("asset-center-attachments")).toBeVisible();
}

/** 编辑框在写成功后会关（onChanged → onDone），列表随后重拉。 */
async function expectEditorClosedAndReloaded(page: Page, entityId: string): Promise<void> {
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveCount(0);
  await expect(entityCard(page, entityId)).toBeVisible();
}

/** 等一次「列表重拉且回体含本实体」的 GET（写在触发动作之前挂）。 */
function waitForEntityListContaining(page: Page, entityId: string) {
  return page.waitForResponse(async (response) => {
    if (!isEntitiesGet(response)) return false;
    const body = (await response.json().catch(() => null)) as {
      entities?: { id?: string }[];
    } | null;
    return Array.isArray(body?.entities) && body.entities.some((item) => item.id === entityId);
  });
}

/** 等一次「列表重拉且回体含本名字」的 GET（导入后新 id 未知，用名字当身份）。 */
function waitForEntityListWithName(page: Page, entityName: string) {
  return page.waitForResponse(async (response) => {
    if (!isEntitiesGet(response)) return false;
    const body = (await response.json().catch(() => null)) as {
      entities?: { name?: string }[];
    } | null;
    return Array.isArray(body?.entities) && body.entities.some((item) => item.name === entityName);
  });
}

/** 读某附件的 `meta.prompt`（没有就是 null）。 */
function attachmentPromptValue(entityId: string, attachmentId: string): string | null {
  const row = queryAttachmentRows(entityId).find((candidate) => candidate.id === attachmentId);
  const meta = parseJsonObject(row?.meta_json);
  return typeof meta.prompt === "string" ? meta.prompt : null;
}

function kindForFixtureFilename(filename: string): string {
  const extension = path.extname(filename).toLowerCase().replace(/^\./, "");
  if (["png", "jpg", "jpeg", "webp", "gif", "heic", "heif"].includes(extension)) return "image";
  if (["mp4", "webm"].includes(extension)) return "video";
  if (["mp3", "wav", "m4a", "ogg"].includes(extension)) return "audio";
  if (["txt", "md", "json", "jsonl", "yaml", "yml", "csv"].includes(extension)) return "text";
  return "document";
}

/** 造一条「真 blob 在盘 + 真 HTTP 建实体引用它」的附件 fixture。 */
function seedAttachment(filename: string): {
  fixture: AttachmentFixture;
  input: NonNullable<CreateEntityInput["attachments"]>[number];
} {
  const fixture = writeBlobFixture(filename);
  return {
    fixture,
    input: {
      blobPath: fixture.blobPath,
      kind: kindForFixtureFilename(filename),
      originalFilename: filename,
      byteSize: fixture.byteSize,
    },
  };
}

// ── 套件级准备/收尾（只在隔离数据根内动）───────────────────────────────

// 语义：清「同 token 的遗留」。RUN_TOKEN 每进程新生成 ⇒ 正常为空操作；
// 仅当同进程重试/上一轮用过同一 token 时才可能有残留，且只删本跑创建的实体。
test.beforeAll(async () => {
  if (!(await isGatewayReachable())) return;
  await deleteRunOwnedEntities();
});

test.afterAll(async () => {
  if (!(await isGatewayReachable())) return;
  await deleteRunOwnedEntities();
});

// ── 清理判据（纯判据用例：不起栈、不用 page fixture）────────────────────

test("【清理判据】isRunOwnedEntity：本跑名/描述命中为真，非本跑名与空 token 为假", () => {
  // 本跑夹具命名（与上方各用例同形）→ 允许清理。
  expect(isRunOwnedEntity({ name: `R9-upload-${RUN_TOKEN}` }, RUN_TOKEN)).toBe(true);
  // 历史跑次的同名夹具（token 不同）→ 一律不删。
  expect(isRunOwnedEntity({ name: "R9-upload-1a2b3c4d" }, RUN_TOKEN)).toBe(false);
  // 空 token 是 `"".includes("")` 恒真值：必须关死，否则等于恢复「全删」。
  expect(isRunOwnedEntity({ name: `R9-upload-${RUN_TOKEN}` }, "")).toBe(false);
  // 描述命中同样算本跑（部分夹具名不带 token、token 只写在描述里）。
  expect(
    isRunOwnedEntity({ name: "无关名", description: `upload fixture ${RUN_TOKEN}` }, RUN_TOKEN),
  ).toBe(true);
  // 边界：空白 token 视同空；非字符串字段不抛、不误判。
  expect(isRunOwnedEntity({ name: "   " }, "   ")).toBe(false);
  expect(isRunOwnedEntity({ name: undefined, description: 42 }, RUN_TOKEN)).toBe(false);
});

// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-attachments-upload-input：选文件上传 → POST /blobs 写盘 → PATCH 整表 → 库行/UI/列表", async ({
  page,
}) => {
  const entityName = `R9-upload-${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "character",
    name: entityName,
    description: "upload-input 链 fixture",
  });
  const uploadName = `r9-upload-${RUN_TOKEN}.png`;
  const upload = writeUploadFixture(uploadName);

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // 入口可见：上传 input 挂在「传文件」label 里（隐藏 input 由 label 打开）。
  const uploadInput = page.getByTestId("asset-center-attachments-upload-input");
  await expect(uploadInput).toHaveCount(1);
  await expect(page.getByTestId("asset-center-attachments-upload")).toBeVisible();

  // 第一跳：input onChange → handleUpload → POST /blobs（multipart）。
  const blobResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/api/asset-center/blobs"),
  );
  // 第二跳：saveAll → PATCH entities/:id（本次实体 id 为请求身份）。
  const patchResponsePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "PATCH") return false;
    return new URL(response.url()).pathname.endsWith(`/api/asset-center/entities/${entity.id}`);
  });
  // 第三跳：reload 的列表 GET（回体含本实体 id）。
  const reloadedListPromise = page.waitForResponse(async (response) => {
    if (!isEntitiesGet(response)) return false;
    const body = (await response.json().catch(() => null)) as {
      entities?: { id?: string }[];
    } | null;
    return Array.isArray(body?.entities) && body.entities.some((item) => item.id === entity.id);
  });

  await uploadInput.setInputFiles(upload.absPath);

  // ── 跳 1 断言：POST /blobs 201 + 回执四格（文件名是本次身份）────────
  const blobResponse = await blobResponsePromise;
  expect(blobResponse.status()).toBe(201);
  const blobBody = (await blobResponse.json()) as {
    blobPath?: string;
    byteSize?: number;
    kind?: string;
    originalFilename?: string;
  };
  expect(blobBody.originalFilename).toBe(uploadName);
  expect(blobBody.kind).toBe("image");
  expect(blobBody.byteSize).toBe(upload.bytes.length);
  expect(blobBody.blobPath).toMatch(/^attachments\/[0-9a-f-]+\.png$/);

  // ── 跳 2 断言：blob 真落盘（字节逐字相同，md5 同）──────────────────
  const uploadedBlobAbs = blobAbsPath(blobBody.blobPath ?? "");
  assertInsideIsolationRoot(uploadedBlobAbs, "上传落点");
  await expect.poll(() => fs.existsSync(uploadedBlobAbs), { timeout: 15_000 }).toBe(true);
  const diskBytes = fs.readFileSync(uploadedBlobAbs);
  expect(diskBytes.equals(upload.bytes)).toBe(true);
  const md5 = crypto.createHash("md5").update(diskBytes).digest("hex");
  expect(md5).toBe(crypto.createHash("md5").update(upload.bytes).digest("hex"));

  // ── 跳 3 断言：PATCH 200，请求体里 attachments 引用了本次 blobPath ──
  const patchResponse = await patchResponsePromise;
  expect(patchResponse.status()).toBe(200);
  const patchRequest = patchResponse.request().postDataJSON() as {
    attachments?: { blobPath?: string; originalFilename?: string; kind?: string; byteSize?: number }[];
  };
  expect(patchRequest.attachments).toHaveLength(1);
  expect(patchRequest.attachments?.[0]?.blobPath).toBe(blobBody.blobPath);
  expect(patchRequest.attachments?.[0]?.originalFilename).toBe(uploadName);
  expect(patchRequest.attachments?.[0]?.kind).toBe("image");
  expect(patchRequest.attachments?.[0]?.byteSize).toBe(upload.bytes.length);
  const patchBody = (await patchResponse.json()) as { entity?: { id?: string } };
  expect(patchBody.entity?.id).toBe(entity.id);

  // ── 跳 4 断言：真库 entity_attachments 行（表名+主键/字段）──────────
  await expect
    .poll(() => queryAttachmentRows(entity.id).length, { timeout: 15_000 })
    .toBe(1);
  const attachmentRows = queryAttachmentRows(entity.id);
  expect(attachmentRows[0]?.blob_path).toBe(blobBody.blobPath);
  expect(attachmentRows[0]?.original_filename).toBe(uploadName);
  expect(attachmentRows[0]?.kind).toBe("image");
  expect(attachmentRows[0]?.byte_size).toBe(upload.bytes.length);
  expect(attachmentRows[0]?.meta_json).toBe("{}");
  const attachmentId = String(attachmentRows[0]?.id ?? "");
  expect(attachmentId).not.toBe("");

  // ── 末跳断言：notice 上屏 + 编辑框关 + 列表重拉 + 重开可见新行 ──────
  await expect(page.getByTestId("asset-center-notice")).toContainText("已挂 1 个附件");
  await expectEditorClosedAndReloaded(page, entity.id);
  await reloadedListPromise;
  await openEntityEditor(page, entity.id);
  await expect(attachmentRow(page, attachmentId)).toBeVisible();
  await expect(attachmentRow(page, attachmentId)).toContainText(uploadName);
});

// ═════════════════════════════════════════════════════════════════════════
// 其余 14 个控件（顺序＝派单表；每个控件一条完整链路）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-attachment-prompt-save：写提示词 → PATCH prompt → 库 meta_json → notice/关框/重拉；非空不覆盖", async ({
  page,
}) => {
  const filename = `r9-prompt-${RUN_TOKEN}.txt`;
  const seeded = seedAttachment(filename);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-prompt-${RUN_TOKEN}`,
    description: "prompt-save 链 fixture",
    attachments: [seeded.input],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  const attachmentId = canvas.attachments[0]?.id ?? "";
  expect(attachmentId).not.toBe("");
  const promptA = `R9 提示词 A ${RUN_TOKEN}`;
  const promptB = `R9 提示词 B ${RUN_TOKEN}`;

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  const row = attachmentRow(page, attachmentId);
  await expect(row).toBeVisible();

  // 入口：展开提示词行（本控件的前置输入行）。
  await row.getByTestId("asset-center-attachment-prompt-toggle").click();
  const promptInput = row.getByTestId("asset-center-attachment-prompt");
  await expect(promptInput).toBeVisible();
  await promptInput.fill(promptA);
  await expect(promptInput).toHaveValue(promptA);
  await expect(row.getByTestId("asset-center-attachment-prompt-save")).toBeEnabled();

  // 第一跳：PATCH attachments/:aid/prompt（本次附件 id 为请求身份）。
  const promptResponsePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "PATCH") return false;
    return new URL(response.url()).pathname.endsWith(
      `/api/asset-center/attachments/${attachmentId}/prompt`,
    );
  });
  const reloadedListPromise = waitForEntityListContaining(page, entity.id);
  await row.getByTestId("asset-center-attachment-prompt-save").click();

  // ── 跳 1/2 断言：请求体逐字 + 回执 200 `{attachment}` 带 prompt ────
  const promptResponse = await promptResponsePromise;
  expect(promptResponse.status()).toBe(200);
  const promptRequest = promptResponse.request().postDataJSON() as { prompt?: string };
  expect(promptRequest.prompt).toBe(promptA);
  const promptBody = (await promptResponse.json()) as {
    attachment?: { id?: string; meta?: { prompt?: string } };
  };
  expect(promptBody.attachment?.id).toBe(attachmentId);
  expect(promptBody.attachment?.meta?.prompt).toBe(promptA);

  // ── 跳 3 断言：真库 entity_attachments.meta_json 写入 prompt ───────
  await expect
    .poll(() => attachmentPromptValue(entity.id, attachmentId), { timeout: 15_000 })
    .toBe(promptA);
  expect(attachmentAttachmentRow(entity.id, attachmentId)?.blob_path).toBe(seeded.fixture.blobPath);

  // ── 末跳断言：notice + 编辑框关 + 列表重拉 ──────────────────────────
  await expect(page.getByTestId("asset-center-notice")).toContainText("提示词已写入");
  await expectEditorClosedAndReloaded(page, entity.id);
  await reloadedListPromise;

  // ── 服务端「只填空、非空不覆盖」：重开再写 B，库仍是 A ─────────────
  await openEntityEditor(page, entity.id);
  const secondRow = attachmentRow(page, attachmentId);
  await secondRow.getByTestId("asset-center-attachment-prompt-toggle").click();
  await secondRow.getByTestId("asset-center-attachment-prompt").fill(promptB);
  const secondResponsePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "PATCH") return false;
    return new URL(response.url()).pathname.endsWith(
      `/api/asset-center/attachments/${attachmentId}/prompt`,
    );
  });
  await secondRow.getByTestId("asset-center-attachment-prompt-save").click();
  const secondResponse = await secondResponsePromise;
  expect(secondResponse.status()).toBe(200);
  const secondBody = (await secondResponse.json()) as {
    attachment?: { meta?: { prompt?: string } };
  };
  expect(secondBody.attachment?.meta?.prompt).toBe(promptA);
  expect(attachmentPromptValue(entity.id, attachmentId)).toBe(promptA);
  await expect(page.getByTestId("asset-center-notice")).toContainText("提示词已写入");
});

/** 从真库取某附件行（跨断言复用）。 */
function attachmentAttachmentRow(
  entityId: string,
  attachmentId: string,
): Record<string, unknown> | null {
  return (
    queryAttachmentRows(entityId).find((candidate) => candidate.id === attachmentId) ?? null
  );
}

test("【入口·素材库】asset-center-attachment-prompt-toggle：附件行提示词行展开 → 收起", async ({
  page,
}) => {
  const seeded = seedAttachment(`r9-toggle-${RUN_TOKEN}.txt`);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-toggle-${RUN_TOKEN}`,
    description: "prompt-toggle 链 fixture",
    attachments: [seeded.input],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  const attachmentId = canvas.attachments[0]?.id ?? "";

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  const row = attachmentRow(page, attachmentId);
  await expect(row).toBeVisible();

  // 第一跳：展开前提示词输入行不在 DOM。
  await expect(row.getByTestId("asset-center-attachment-prompt")).toHaveCount(0);
  await row.getByTestId("asset-center-attachment-prompt-toggle").click();
  await expect(row.getByTestId("asset-center-attachment-prompt")).toBeVisible();
  await expect(row.getByTestId("asset-center-attachment-prompt-save")).toBeDisabled();

  // 末跳：再点一次 → 输入行收起（DOM 卸载），附件行本身不动。
  await row.getByTestId("asset-center-attachment-prompt-toggle").click();
  await expect(row.getByTestId("asset-center-attachment-prompt")).toHaveCount(0);
  await expect(row).toBeVisible();
});

test("【入口·素材库】asset-center-attachment-prompt：输入提示词 → 本地值上屏 + 写钮开合", async ({
  page,
}) => {
  const seeded = seedAttachment(`r9-promptinput-${RUN_TOKEN}.txt`);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-promptinput-${RUN_TOKEN}`,
    description: "prompt-input 链 fixture",
    attachments: [seeded.input],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  const attachmentId = canvas.attachments[0]?.id ?? "";

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  const row = attachmentRow(page, attachmentId);
  await row.getByTestId("asset-center-attachment-prompt-toggle").click();
  const promptInput = row.getByTestId("asset-center-attachment-prompt");
  const save = row.getByTestId("asset-center-attachment-prompt-save");

  // 第一跳：初值空 + 写钮禁用。
  await expect(promptInput).toHaveValue("");
  await expect(save).toBeDisabled();

  // 中间跳：输入即上屏；写钮放行。
  await promptInput.fill(`R9 本地提示词 ${RUN_TOKEN}`);
  await expect(promptInput).toHaveValue(`R9 本地提示词 ${RUN_TOKEN}`);
  await expect(save).toBeEnabled();

  // 末跳：清空 → 值空 + 写钮重新关死（闸吃的是这一格）。
  await promptInput.fill("");
  await expect(promptInput).toHaveValue("");
  await expect(save).toBeDisabled();
});

test("【入口·素材库】asset-center-attachment-remove：移除一条 → PATCH 整表替身 → 库行删/剩余行保留/blob 回收（差集守卫）", async ({
  page,
}) => {
  const filenameA = `r9-remove-a-${RUN_TOKEN}.png`;
  const filenameB = `r9-remove-b-${RUN_TOKEN}.png`;
  const seedA = seedAttachment(filenameA);
  const seedB = seedAttachment(filenameB);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-remove-${RUN_TOKEN}`,
    description: "remove 链 fixture",
    attachments: [seedA.input, seedB.input],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  expect(canvas.attachments).toHaveLength(2);
  const attachmentA = canvas.attachments.find((row) => row.blobPath === seedA.fixture.blobPath);
  const attachmentB = canvas.attachments.find((row) => row.blobPath === seedB.fixture.blobPath);
  expect(attachmentA).toBeDefined();
  expect(attachmentB).toBeDefined();
  const attachmentIdA = attachmentA?.id ?? "";
  const attachmentIdB = attachmentB?.id ?? "";

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  await expect(attachmentRow(page, attachmentIdA)).toBeVisible();
  await expect(attachmentRow(page, attachmentIdB)).toBeVisible();

  // 第一跳：PATCH entities/:id（本次实体 id 为请求身份）。
  const patchResponsePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "PATCH") return false;
    return new URL(response.url()).pathname.endsWith(`/api/asset-center/entities/${entity.id}`);
  });
  const reloadedListPromise = waitForEntityListContaining(page, entity.id);
  await attachmentRow(page, attachmentIdA)
    .getByTestId("asset-center-attachment-remove")
    .click();
  // P-15（2026-10-18）：危险操作先弹活确认，点确认才发 PATCH。
  await page.getByTestId("asset-center-attachment-remove-confirm").click();

  // ── 跳 1/2 断言：请求体的 attachments 只剩 B；回执 200 ─────────────
  const patchResponse = await patchResponsePromise;
  expect(patchResponse.status()).toBe(200);
  const patchRequest = patchResponse.request().postDataJSON() as {
    attachments?: { blobPath?: string; originalFilename?: string; kind?: string }[];
  };
  expect(patchRequest.attachments).toHaveLength(1);
  expect(patchRequest.attachments?.[0]?.blobPath).toBe(seedB.fixture.blobPath);
  expect(patchRequest.attachments?.[0]?.originalFilename).toBe(filenameB);
  expect(patchRequest.attachments?.[0]?.kind).toBe("image");

  // ── 跳 3 断言：真库附件表整表替换后只剩 B（A 行消失）─────────────
  await expect.poll(() => queryAttachmentRows(entity.id).length, { timeout: 15_000 }).toBe(1);
  const remainingRows = queryAttachmentRows(entity.id);
  expect(remainingRows[0]?.id).toBe(attachmentIdB);
  expect(remainingRows[0]?.blob_path).toBe(seedB.fixture.blobPath);
  expect(remainingRows.some((row) => row.id === attachmentIdA)).toBe(false);

  // ── 跳 4 断言：blob 回收（D-03/D-12，`2c031e6f`）——A 不再被引用 ⇒ 回收；
  //    B 仍挂在本实体上 ⇒ 保留（差集守卫）。
  expect(fs.existsSync(seedA.fixture.absPath), "未被引用的 blob 应被回收").toBe(false);
  expect(fs.existsSync(seedB.fixture.absPath), "仍在引用中的 blob 不应被删").toBe(true);

  // ── 末跳断言：notice + 关框 + 重拉 + 重开只剩 B ────────────────────
  await expect(page.getByTestId("asset-center-notice")).toContainText("已移除附件");
  await expectEditorClosedAndReloaded(page, entity.id);
  await reloadedListPromise;
  await openEntityEditor(page, entity.id);
  await expect(attachmentRow(page, attachmentIdB)).toBeVisible();
  await expect(attachmentRow(page, attachmentIdA)).toHaveCount(0);
});

/**
 * 直写隔离库一行附件（**夹具**，不是被测末跳）。
 *
 * Why 需要：正常建卡链的附件 id 由 blob 文件名反解（`insert_attachments`），同一
 * blobPath 无法经公开路由挂到第二个实体（`id` 主键会撞）。而「仍被引用不删」这一格
 * 说的正是**别处还有一行引用同一 blobPath**——与产品单测
 * `test_update_entity_移除的blob仍被其他行引用_不回收` 同一造法：直插一行自定义 id。
 * 只在隔离库上写，断言仍走真 UI＋真磁盘。
 */
function runDbWrite(sql: string, params: readonly string[]): void {
  const script =
    "const {DatabaseSync}=require('node:sqlite');" +
    "const db=new DatabaseSync(process.argv[1]);" +
    "db.prepare(process.argv[2]).run(...process.argv.slice(3));" +
    "db.close();";
  execFileSync(process.execPath, ["-e", script, ASSET_CENTER_DB, sql, ...params], {
    encoding: "utf8",
  });
}

test("【入口·素材库】asset-center-attachment-remove（差集守卫）：同一 blob 被别处引用 → 删一处仍在，最后一处删掉才回收", async ({
  page,
}) => {
  const filename = `r9-shared-${RUN_TOKEN}.png`;
  const shared = writeBlobFixture(filename);
  const attachmentInput = {
    blobPath: shared.blobPath,
    kind: "image",
    originalFilename: filename,
    byteSize: shared.byteSize,
  };
  // A 经公开路由挂这个 blob；B 为空实体，再用直插夹具给 B 挂同一 blobPath。
  const entityA = await createEntityViaApi({
    type: "character",
    name: `R9-shared-A-${RUN_TOKEN}`,
    description: "shared blob 差集守卫",
    attachments: [{ ...attachmentInput }],
  });
  const entityB = await createEntityViaApi({
    type: "scene",
    name: `R9-shared-B-${RUN_TOKEN}`,
    description: "shared blob 差集守卫",
  });
  const sharedRowId = `shared-${RUN_TOKEN}`;
  runDbWrite(
    "INSERT INTO entity_attachments " +
      "(id, entity_id, kind, blob_path, original_filename, byte_size, ord, meta_json) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, '{}')",
    [
      sharedRowId,
      entityB.id,
      attachmentInput.kind,
      attachmentInput.blobPath,
      attachmentInput.originalFilename,
      String(attachmentInput.byteSize),
      "0",
    ],
  );
  const attA = (await getEntityCanvasViaApi(entityA.id)).attachments[0];
  const attB = (await getEntityCanvasViaApi(entityB.id)).attachments[0];
  expect(attA.blobPath).toBe(shared.blobPath);
  expect(attB.id).toBe(sharedRowId);
  expect(attB.blobPath).toBe(shared.blobPath);

  await bootAssets(page);

  // 第一处引用移除：B 那行仍引用同一 blobPath ⇒ blob 必须在。
  await openEntityEditor(page, entityA.id);
  await attachmentRow(page, attA.id).getByTestId("asset-center-attachment-remove").click();
  await page.getByTestId("asset-center-attachment-remove-confirm").click();
  await expect(attachmentRow(page, attA.id)).toHaveCount(0);
  await expectEditorClosedAndReloaded(page, entityA.id);
  await expect
    .poll(() => fs.existsSync(shared.absPath), { timeout: 10_000, message: "仍被引用的 blob 不应被删" })
    .toBe(true);

  // 最后一处引用移除：无引用 ⇒ 回收。
  await openEntityEditor(page, entityB.id);
  await attachmentRow(page, attB.id).getByTestId("asset-center-attachment-remove").click();
  await page.getByTestId("asset-center-attachment-remove-confirm").click();
  await expect(attachmentRow(page, attB.id)).toHaveCount(0);
  await expectEditorClosedAndReloaded(page, entityB.id);
  await expect
    .poll(() => fs.existsSync(shared.absPath), { timeout: 10_000, message: "无引用的 blob 应被回收" })
    .toBe(false);
});

test("【入口·素材库】asset-center-attachment-row：附件行渲染（id/文件名/类型/大小）", async ({
  page,
}) => {
  const filename = `r9-row-${RUN_TOKEN}.png`;
  const seeded = seedAttachment(filename);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-row-${RUN_TOKEN}`,
    description: "attachment-row 渲染 fixture",
    attachments: [seeded.input],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  const attachmentId = canvas.attachments[0]?.id ?? "";
  const expectedKb = Math.max(1, Math.round(seeded.fixture.byteSize / 1024));

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // 第一跳/末跳（0 步纯渲染）：行上屏，且四个可观察字段都来自真库那一行。
  const row = attachmentRow(page, attachmentId);
  await expect(row).toBeVisible();
  await expect(row).toHaveAttribute("data-attachment-id", attachmentId);
  await expect(row).toContainText(filename);
  await expect(row).toContainText("图片");
  await expect(row).toContainText(`${expectedKb} KB`);
  await expect(page.locator('[data-action-ui-id="asset-center-attachment-row"]')).toHaveCount(1);
});

test("【入口·素材库】asset-center-attachment-set-cover：设封面 → PATCH metadata → 库 coverBlobPath → 旧封面删盘", async ({
  page,
}) => {
  const previousCover = writeBlobFixture(`r9-cover-previous-${RUN_TOKEN}.png`);
  const seedA = seedAttachment(`r9-cover-a-${RUN_TOKEN}.png`);
  const seedB = seedAttachment(`r9-cover-b-${RUN_TOKEN}.png`);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-cover-${RUN_TOKEN}`,
    description: "set-cover 链 fixture",
    metadata: { coverBlobPath: previousCover.blobPath },
    attachments: [seedA.input, seedB.input],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  const attachmentA = canvas.attachments.find((row) => row.blobPath === seedA.fixture.blobPath);
  const attachmentB = canvas.attachments.find((row) => row.blobPath === seedB.fixture.blobPath);
  const attachmentIdA = attachmentA?.id ?? "";
  const attachmentIdB = attachmentB?.id ?? "";
  expect(attachmentIdA).not.toBe("");
  expect(attachmentIdB).not.toBe("");
  expect(fs.existsSync(previousCover.absPath)).toBe(true);

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // 第一跳：PATCH entities/:id（本次实体 id 为请求身份）。
  const patchResponsePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "PATCH") return false;
    return new URL(response.url()).pathname.endsWith(`/api/asset-center/entities/${entity.id}`);
  });
  const reloadedListPromise = waitForEntityListContaining(page, entity.id);
  await attachmentRow(page, attachmentIdA)
    .getByTestId("asset-center-attachment-set-cover")
    .click();

  // ── 跳 1/2 断言：请求体 metadata.coverBlobPath=本次 A；回执 200 ────
  const patchResponse = await patchResponsePromise;
  expect(patchResponse.status()).toBe(200);
  const patchRequest = patchResponse.request().postDataJSON() as {
    metadata?: { coverBlobPath?: string };
  };
  expect(patchRequest.metadata?.coverBlobPath).toBe(seedA.fixture.blobPath);
  const patchBody = (await patchResponse.json()) as {
    entity?: { id?: string; metadata?: { coverBlobPath?: string } };
  };
  expect(patchBody.entity?.id).toBe(entity.id);
  expect(patchBody.entity?.metadata?.coverBlobPath).toBe(seedA.fixture.blobPath);

  // ── 跳 3 断言：真库 entities.metadata_json.coverBlobPath=A ─────────
  await expect
    .poll(
      () => parseJsonObject(queryEntityRow(entity.id)?.metadata_json).coverBlobPath,
      { timeout: 15_000 },
    )
    .toBe(seedA.fixture.blobPath);

  // ── 跳 4 断言：旧封面（未被附件引用的独立文件）被删，A 文件仍在 ─────
  await expect.poll(() => fs.existsSync(previousCover.absPath), { timeout: 15_000 }).toBe(false);
  expect(fs.existsSync(seedA.fixture.absPath)).toBe(true);

  // ── 末跳断言：notice + 关框 + 重拉 + 重开 A 显示「（封面）」────────
  await expect(page.getByTestId("asset-center-notice")).toContainText("已设为封面");
  await expectEditorClosedAndReloaded(page, entity.id);
  await reloadedListPromise;
  await openEntityEditor(page, entity.id);
  await expect(attachmentRow(page, attachmentIdA)).toContainText("（封面）");
  await expect(
    attachmentRow(page, attachmentIdA).getByTestId("asset-center-attachment-set-cover"),
  ).toHaveCount(0);
  await expect(
    attachmentRow(page, attachmentIdB).getByTestId("asset-center-attachment-set-cover"),
  ).toBeVisible();
});

test("【入口·素材库】asset-center-attachments-append：贴工作区路径 → POST 挂接 → blob 拷贝+库行 → notice/重开见行", async ({
  page,
}) => {
  const workspaceFile = writeWorkspaceFixture(`r9-append-${RUN_TOKEN}.txt`);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-append-${RUN_TOKEN}`,
    description: "append 链 fixture",
  });

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  const pathInput = page.getByTestId("asset-center-attachments-workspace-path");
  const appendButton = page.getByTestId("asset-center-attachments-append");
  await expect(pathInput).toHaveValue("");
  await expect(appendButton).toBeDisabled();

  // 第一跳：贴路径 → 本地态 + 挂接钮放行。
  await pathInput.fill(workspaceFile.relPath);
  await expect(pathInput).toHaveValue(workspaceFile.relPath);
  await expect(appendButton).toBeEnabled();

  // 第二跳：POST entities/:id/attachments-from-workspace（本次实体 id）。
  const appendResponsePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "POST") return false;
    return new URL(response.url()).pathname.endsWith(
      `/api/asset-center/entities/${entity.id}/attachments-from-workspace`,
    );
  });
  const reloadedListPromise = waitForEntityListContaining(page, entity.id);
  await appendButton.click();

  // ── 跳 2/3 断言：201 + 回执附件四格（文件名是本次身份）─────────────
  const appendResponse = await appendResponsePromise;
  expect(appendResponse.status()).toBe(201);
  const appendRequest = appendResponse.request().postDataJSON() as {
    workspaceRelPath?: string;
  };
  expect(appendRequest.workspaceRelPath).toBe(workspaceFile.relPath);
  const appendBody = (await appendResponse.json()) as {
    attachment?: { id?: string; blobPath?: string; originalFilename?: string; kind?: string; byteSize?: number };
  };
  const appended = appendBody.attachment;
  expect(appended?.originalFilename).toBe(path.basename(workspaceFile.absPath));
  expect(appended?.kind).toBe("text");
  expect(appended?.byteSize).toBe(workspaceFile.bytes.length);
  expect(appended?.blobPath).toMatch(/^attachments\/[0-9a-f-]+\.txt$/);

  // ── 跳 3 断言：blob 真拷贝进池（字节同）＋ 工作区原件仍在（copy 非 move）──
  const appendedAbs = blobAbsPath(appended?.blobPath ?? "");
  await expect.poll(() => fs.existsSync(appendedAbs), { timeout: 15_000 }).toBe(true);
  expect(fs.readFileSync(appendedAbs).equals(workspaceFile.bytes)).toBe(true);
  expect(fs.existsSync(workspaceFile.absPath)).toBe(true);

  // ── 跳 4 断言：真库 entity_attachments 行（INSERT）──────────────────
  await expect.poll(() => queryAttachmentRows(entity.id).length, { timeout: 15_000 }).toBe(1);
  const appendRows = queryAttachmentRows(entity.id);
  expect(appendRows[0]?.id).toBe(appended?.id);
  expect(appendRows[0]?.blob_path).toBe(appended?.blobPath);
  expect(appendRows[0]?.original_filename).toBe(path.basename(workspaceFile.absPath));
  expect(appendRows[0]?.kind).toBe("text");

  // ── 末跳断言：notice + 关框 + 重拉 + 重开见新行 ─────────────────────
  await expect(page.getByTestId("asset-center-notice")).toContainText(
    `已添加为附件「${path.basename(workspaceFile.absPath)}」`,
  );
  await expectEditorClosedAndReloaded(page, entity.id);
  await reloadedListPromise;
  await openEntityEditor(page, entity.id);
  await expect(attachmentRow(page, appended?.id ?? "")).toBeVisible();
  await expect(attachmentRow(page, appended?.id ?? "")).toContainText(
    path.basename(workspaceFile.absPath),
  );
});

test("【入口·素材库】asset-center-attachments-empty：无附件时空态文案上屏", async ({ page }) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-empty-${RUN_TOKEN}`,
    description: "attachments-empty 渲染 fixture",
  });

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // 第一跳/末跳（0 步纯渲染）：空态是"真的渲染出来"而不是"没有行"。
  await expect(page.getByTestId("asset-center-attachments-empty")).toBeVisible();
  await expect(page.getByTestId("asset-center-attachments-empty")).toHaveText(
    "这个主体还没有附件。",
  );
  await expect(page.locator('[data-action-ui-id="asset-center-attachment-row"]')).toHaveCount(0);
});

test("【入口·素材库】asset-center-attachments-upload：点「传文件」→ 浏览器文件选择器打开", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-uploadentry-${RUN_TOKEN}`,
    description: "attachments-upload 入口 fixture",
  });

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // 第一跳/末跳：label 点击 → `<input type=file>` 打开浏览器文件选择器。
  // Playwright 的 `filechooser` 是浏览器层可观察事件（不是 mock）；未 setFiles
  // 即为本链的终点（系统对话框不在 DOM 里，只能到此为止）。
  const chooserPromise = page.waitForEvent("filechooser");
  await page.getByTestId("asset-center-attachments-upload").click();
  const chooser = await chooserPromise;
  expect(chooser.isMultiple()).toBe(true);
  const element = chooser.element();
  expect(await element.getAttribute("data-action-ui-id")).toBe(
    "asset-center-attachments-upload-input",
  );
  expect(await element.getAttribute("accept")).toBeNull();
});

test("【入口·素材库】asset-center-attachments-workspace-path：粘贴路径 → 本地值上屏 + 挂接钮开合", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-wspath-${RUN_TOKEN}`,
    description: "workspace-path 链 fixture",
  });

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  const pathInput = page.getByTestId("asset-center-attachments-workspace-path");
  const appendButton = page.getByTestId("asset-center-attachments-append");

  // 第一跳：初值空 + 挂接钮禁用。
  await expect(pathInput).toHaveValue("");
  await expect(appendButton).toBeDisabled();

  // 中间跳：输入即上屏；闸放行。
  const relPath = `r9-workspace-${RUN_TOKEN}.txt`;
  await pathInput.fill(relPath);
  await expect(pathInput).toHaveValue(relPath);
  await expect(appendButton).toBeEnabled();

  // 末跳：清空 → 值空 + 闸重新关死（trim 后为空也关）。
  await pathInput.fill("   ");
  await expect(pathInput).toHaveValue("   ");
  await expect(appendButton).toBeDisabled();
  await pathInput.fill("");
  await expect(pathInput).toHaveValue("");
  await expect(appendButton).toBeDisabled();
});

test("【入口·素材库】asset-center-attachments：附件区容器渲染（计数 + 行）", async ({ page }) => {
  const seeded = seedAttachment(`r9-container-${RUN_TOKEN}.png`);
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-container-${RUN_TOKEN}`,
    description: "attachments 容器 fixture",
    attachments: [seeded.input],
  });
  const canvas = await getEntityCanvasViaApi(entity.id);
  const attachmentId = canvas.attachments[0]?.id ?? "";

  await bootAssets(page);
  await openEntityEditor(page, entity.id);

  // 第一跳/末跳（0 步纯渲染）：容器在场、计数来自真库、行在容器内。
  const container = page.getByTestId("asset-center-attachments");
  await expect(container).toBeVisible();
  await expect(container).toContainText("附件");
  await expect(container).toContainText("（1）");
  await expect(container.getByTestId("asset-center-attachment-row")).toHaveCount(1);
  await expect(attachmentRow(page, attachmentId)).toBeVisible();
});

test("【入口·素材库】asset-center-toolbar-import-input：选 ZIP 导入 → POST /import → blob 写盘+实体/附件 INSERT → 列表", async ({
  page,
}) => {
  const originalName = `R9-import-${RUN_TOKEN}`;
  const seeded = seedAttachment(`r9-import-${RUN_TOKEN}.png`);
  const source = await createEntityViaApi({
    type: "scene",
    name: originalName,
    description: "import-input 链 fixture",
    attachments: [seeded.input],
  });
  const canvas = await getEntityCanvasViaApi(source.id);
  const sourceAttachment = canvas.attachments[0];
  expect(sourceAttachment).toBeDefined();

  // ZIP fixture：用网关自己的 export 端点生成（真实格式），落隔离根。
  const exportResponse = await fetch(
    `${ENTITIES_API_URL}/${encodeURIComponent(source.id)}/export`,
  );
  expect(exportResponse.status, "GET entities/:id/export 应为 200").toBe(200);
  const zipBytes = Buffer.from(await exportResponse.arrayBuffer());
  expect(zipBytes.subarray(0, 2).toString("latin1")).toBe("PK");
  fs.mkdirSync(ARTIFACTS_DIR, { recursive: true });
  const zipPath = path.join(ARTIFACTS_DIR, `r9-import-${RUN_TOKEN}.zip`);
  assertInsideIsolationRoot(zipPath, "导入 ZIP fixture");
  fs.writeFileSync(zipPath, zipBytes);

  // 清掉源实体：导入走 create-new（同名可用），避免撞名走冲突分支。
  await deleteEntityViaApi(source.id);

  await bootAssets(page);

  // 第一跳：input onChange → POST /api/asset-center/import（multipart）。
  const importResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/api/asset-center/import"),
  );
  const reloadedListPromise = waitForEntityListWithName(page, originalName);
  await page.getByTestId("asset-center-toolbar-import-input").setInputFiles(zipPath);

  // ── 跳 1/2 断言：201 + `{entity,warnings}`；新 id、同名、同类型 ─────
  const importResponse = await importResponsePromise;
  expect(importResponse.status()).toBe(201);
  const importBody = (await importResponse.json()) as {
    entity?: { id?: string; name?: string; type?: string };
    warnings?: unknown[];
  };
  expect(importBody.entity?.name).toBe(originalName);
  expect(importBody.entity?.type).toBe("scene");
  expect(importBody.entity?.id).not.toBe(source.id);
  expect(importBody.warnings).toEqual([]);
  const importedId = importBody.entity?.id ?? "";
  expect(importedId).not.toBe("");

  // ── 跳 3 断言：真库 entities + entity_attachments 行 ───────────────
  await expect
    .poll(() => queryEntityRow(importedId)?.name ?? null, { timeout: 15_000 })
    .toBe(originalName);
  const importedEntityRow = queryEntityRow(importedId);
  expect(importedEntityRow?.type).toBe("scene");
  expect(importedEntityRow?.deleted_at).toBeNull();
  await expect.poll(() => queryAttachmentRows(importedId).length, { timeout: 15_000 }).toBe(1);
  const importedAttachmentRows = queryAttachmentRows(importedId);
  expect(importedAttachmentRows[0]?.original_filename).toBe(
    sourceAttachment?.originalFilename,
  );

  // ── 跳 4 断言：导入的 blob 真落盘（字节与原 fixture 相同）───────────
  const importedBlobAbs = blobAbsPath(String(importedAttachmentRows[0]?.blob_path ?? ""));
  await expect.poll(() => fs.existsSync(importedBlobAbs), { timeout: 15_000 }).toBe(true);
  expect(fs.readFileSync(importedBlobAbs).equals(seeded.fixture.bytes)).toBe(true);

  // ── 末跳断言：notice + 列表重拉 + 新实体卡片上屏 ───────────────────
  await expect(page.getByTestId("asset-center-notice")).toContainText(
    `已导入 "${originalName}"`,
  );
  await reloadedListPromise;
  await expect(entityCard(page, importedId)).toBeVisible();
});

test("【入口·素材库】asset-center-toolbar-import：点「导入」→ 浏览器文件选择器打开", async ({
  page,
}) => {
  await bootAssets(page);

  // 第一跳/末跳：label 点击 → `<input type=file accept=.zip>` 打开浏览器选择器。
  const chooserPromise = page.waitForEvent("filechooser");
  await page.getByTestId("asset-center-toolbar-import").click();
  const chooser = await chooserPromise;
  expect(chooser.isMultiple()).toBe(true);
  const element = chooser.element();
  expect(await element.getAttribute("data-action-ui-id")).toBe(
    "asset-center-toolbar-import-input",
  );
  expect(await element.getAttribute("accept")).toContain(".zip");
});

test("【入口·素材库】asset-center-materialize-path：输入工作区路径 → 本地值上屏 + 加入钮开合", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R9-materialize-path-${RUN_TOKEN}`,
    description: "materialize-path 链 fixture",
  });

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  await page.getByTestId("asset-center-entity-edit-materialize").click();
  const pathInput = page.getByTestId("asset-center-materialize-path");
  const submit = page.getByTestId("asset-center-materialize-submit");
  await expect(pathInput).toBeVisible();

  // 第一跳：初值空 + 加入钮禁用（`trim().length < 2` 闸）。
  await expect(pathInput).toHaveValue("");
  await expect(submit).toBeDisabled();

  // 中间跳：1 个字符仍禁用；≥2 个字符放行。
  await pathInput.fill("a");
  await expect(pathInput).toHaveValue("a");
  await expect(submit).toBeDisabled();
  const workspacePath = path.join(WORKSPACE_ROOT, `r9-materialize-${RUN_TOKEN}`);
  await pathInput.fill(workspacePath);
  await expect(pathInput).toHaveValue(workspacePath);
  await expect(submit).toBeEnabled();

  // 末跳：清空 → 值空 + 闸重新关死。
  await pathInput.fill("");
  await expect(pathInput).toHaveValue("");
  await expect(submit).toBeDisabled();
});
