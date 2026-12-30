/**
 * 控件全量测试 · R10 路：素材库 · 卡片/编辑/删除/导入冲突（15 个控件）
 *
 * ## 本文件覆盖的控件与链路坐标（来源＝素材库族链路勘测（2026-10-17，不入本仓）第 2 节实读行号）
 *
 * | 控件 id | 步数 | 末跳类型 |
 * |---|---|---|
 * | `asset-center-entity-card` | 4 | UI 状态（GET 详情 → 真库 → 编辑框填充） |
 * | `asset-center-entity-card.select` | 1 | UI 状态（选中态＋批量条） |
 * | `asset-center-entity-card-drop` | 4 | **写盘**（canvas.json 节点＋vault 资产）＋UI |
 * | `asset-center-entity-card-export` | 4 | 浏览器下载（服务端组 ZIP；盘上工件可回读） |
 * | `asset-center-entity-delete-confirm` | 4 | **写库（软删）＋写盘（blob 进废纸篓）**＋UI |
 * | `asset-center-entity-edit-delete` | 1 | UI（编辑框关、删除确认框开） |
 * | `asset-center-entity-edit-description` | 1 | UI 本地态（并接到 PATCH 落库） |
 * | `asset-center-entity-edit-error` | 0 | 纯渲染（由真 404 触发错误行） |
 * | `asset-center-entity-edit-materialize` | 1 | UI（加入创作页子对话框上屏） |
 * | `asset-center-entity-edit-name` | 1 | UI 本地态（并接到 PATCH 落库） |
 * | `asset-center-entity-edit-save` | 5 | **写库**（entities UPDATE）＋UI（关框/notice/重拉） |
 * | `asset-center-entity-list-row` | 4 | UI 状态（GET 详情 → 真库 → 编辑框填充） |
 * | `asset-center-import-conflict-copy` | 4 | **写盘（blob）＋写库（新实体/附件）** |
 * | `asset-center-import-conflict-overwrite` | 4 | **写盘（覆盖 blob）＋写库（覆盖实体/附件）** |
 * | `asset-center-materialize-submit` | 5 | **写盘（工作区物化链接）＋写库（refs/use_count）** |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口由跑测命令给。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   每条断言用的 `waitForResponse`/`waitForRequest` 谓词都带**本次请求身份**（实体 id/文件名）。
 * - 真库/盘：`E2E_DATA_DIR` 指向隔离数据根；SQLite 实读
 *   `<DATA>/.asset-center/meta/asset-center.sqlite` 的 `entities` / `entity_attachments` /
 *   `workspace_entity_refs` 行；blob 落 `<DATA>/.asset-center/attachments/**`；
 *   画布落 `E2E_CANVAS_JSON`；物化落 `dirname(E2E_CANVAS_JSON)/.stardust/materialized-entities/<eid>/`。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ★ 测试数据准备（fixture）说明：
 *   - 实体一律经**真 HTTP** `POST /api/asset-center/entities` 建立（真库写入）。
 *   - 附件 blob 字节先落到 `<DATA>/.asset-center/attachments/`，再经真 API 建实体引用它
 *     （与服务端 `uploadBlob` 的落点同形）。
 *   - 导入冲突用例先用真导出接口拿到 ZIP 工件，再把同一份工件经页面导入 input 喂回去
 *     ——冲突是服务端按 manifest.id 真判出来的，不是前端造出来的。
 *
 * 运行命令见本轮控件测试记录 r10（不入本仓）。
 */
import { expect, test, type Page, type Request, type Response } from "@playwright/test";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const DATA_ROOT = requireEnvOrSkip("E2E_DATA_DIR", "无法定位真实资产中心 SQLite（拒绝猜测）");
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8871").replace(/\/+$/, "");
const CANVAS_JSON = requireEnvOrSkip("E2E_CANVAS_JSON", "无法定位落画布/物化用例的真实画布文件");
const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const ASSET_CENTER_ROOT = path.join(DATA_ROOT, ".asset-center");
const ASSET_CENTER_DB = path.join(ASSET_CENTER_ROOT, "meta", "asset-center.sqlite");
const ENTITIES_API_URL = `${GATEWAY_BASE}/api/asset-center/entities`;
const RUN_TOKEN = crypto.randomUUID().slice(0, 8);
/** 本路所有 fixture 名字都以此开头；afterAll 只清理自己这一族（不碰别的路的数据）。 */
const FIXTURE_NAME_PREFIX = "R10-";
/** 下载工件必须落在隔离根内；未设 E2E_ISOLATION_ROOT 时回落到隔离数据根，绝不落系统 tmp。 */
const ARTIFACT_ROOT = (process.env.E2E_ISOLATION_ROOT ?? DATA_ROOT).trim();

function makeArtifactDir(prefix: string): string {
  fs.mkdirSync(ARTIFACT_ROOT, { recursive: true });
  return fs.mkdtempSync(path.join(ARTIFACT_ROOT, prefix));
}

test.setTimeout(120_000);

// ── 形状 ─────────────────────────────────────────────────────────────────

interface CreatedEntity {
  id: string;
  type: string;
  name: string;
  description: string;
}

interface EntitySummary {
  id: string;
  type: string;
  name: string;
  description: string;
}

interface AttachmentFixture {
  blobPath: string;
  originalFilename: string;
  byteSize: number;
  absPath: string;
  bytes: Buffer;
}

interface EntityDbRow {
  id: string;
  type: string;
  name: string;
  description: string;
  use_count: number;
  deleted_at: number | null;
  updated_at: number;
  metadata_json: string;
}

interface AttachmentDbRow {
  id: string;
  entity_id: string;
  kind: string;
  blob_path: string;
  original_filename: string;
  byte_size: number;
  ord: number;
}

interface WorkspaceRefDbRow {
  workspace_path: string;
  entity_id: string;
  materialize_path: string;
  materialized_at: number;
}

interface CanvasNode {
  id: string;
  type?: string;
  assetId?: string;
  data?: { name?: string; path?: string };
  positions?: { workflow?: { x?: number; y?: number } };
}

interface CanvasFile {
  version?: number;
  mode?: string;
  nodes?: CanvasNode[];
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function createEntityViaApi(input: {
  type: string;
  name: string;
  description?: string;
  attachments?: {
    blobPath: string;
    kind: string;
    originalFilename: string;
    byteSize: number;
    meta?: Record<string, unknown>;
  }[];
}): Promise<CreatedEntity> {
  const response = await fetch(ENTITIES_API_URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  const text = await response.text();
  expect(response.status, `POST entities 失败：${text}`).toBe(201);
  const payload = JSON.parse(text) as { entity?: CreatedEntity };
  const entity = payload.entity;
  if (entity === undefined || entity.id === "") {
    throw new Error(`POST entities 回体缺 entity.id：${text}`);
  }
  return entity;
}

async function listEntitiesViaApi(): Promise<EntitySummary[]> {
  const response = await fetch(ENTITIES_API_URL);
  const text = await response.text();
  expect(response.status, `GET entities 失败：${text}`).toBe(200);
  const payload = JSON.parse(text) as { entities?: EntitySummary[] };
  return payload.entities ?? [];
}

async function deleteEntityViaApi(entityId: string): Promise<void> {
  const response = await fetch(`${ENTITIES_API_URL}/${encodeURIComponent(entityId)}`, {
    method: "DELETE",
  });
  expect(response.status, `DELETE entities/${entityId} 失败`).toBe(200);
}

/** 清理只清本路 fixture（名字前缀），不碰同数据根下别的路的行。 */
async function deleteFixtureEntities(): Promise<void> {
  for (const entity of await listEntitiesViaApi()) {
    if (entity.name.startsWith(FIXTURE_NAME_PREFIX)) {
      await deleteEntityViaApi(entity.id);
    }
  }
}

/** 把 blob 字节写进资产中心池（与服务端 `uploadBlob` 同落点），返回建实体要的字段。 */
function writeBlobFixture(label: string, extension = ".png"): AttachmentFixture {
  const attachmentId = crypto.randomUUID();
  const originalFilename = `r10-${label}-${RUN_TOKEN}${extension}`;
  const blobPath = `attachments/${attachmentId}${extension}`;
  const absPath = path.join(ASSET_CENTER_ROOT, ...blobPath.split("/"));
  fs.mkdirSync(path.dirname(absPath), { recursive: true });
  const bytes = Buffer.from(
    `R10-FIXTURE ${RUN_TOKEN} ${label} ${attachmentId} ${"x".repeat(48)}`,
    "utf8",
  );
  fs.writeFileSync(absPath, bytes);
  return { blobPath, originalFilename, byteSize: bytes.length, absPath, bytes };
}

function attachmentInput(fixture: AttachmentFixture, kind = "image") {
  return {
    blobPath: fixture.blobPath,
    kind,
    originalFilename: fixture.originalFilename,
    byteSize: fixture.byteSize,
  };
}

// ── 真 SQLite 读（跑测侧另起 node 进程；沿用 canvas-generation-chain 的既有读数手法）──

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
    ["-e", script.replace("%OPTS%", options), ASSET_CENTER_DB, sql, ...params.map(String)],
    { encoding: "utf8" },
  );
}

/** 读一行。WAL 库 + readOnly 连接失败是环境问题，不伪装成"行不存在"。 */
function queryDbRow<T>(sql: string, params: (string | number)[]): T | null {
  if (!fs.existsSync(ASSET_CENTER_DB)) {
    throw new Error(`资产中心 SQLite 不存在：${ASSET_CENTER_DB}`);
  }
  let raw: string;
  try {
    raw = runDbScript(DB_QUERY_SCRIPT, ",{readOnly:true}", sql, params);
  } catch (readOnlyError) {
    try {
      raw = runDbScript(DB_QUERY_SCRIPT, "", sql, params);
    } catch (plainError) {
      throw new Error(
        `资产中心 SQLite 连接失败（readOnly 与普通连接都失败，不是"行不存在"）：` +
          `readOnly=${String(readOnlyError)}；plain=${String(plainError)}`,
      );
    }
  }
  return JSON.parse(raw) as T | null;
}

function queryDbRows<T>(sql: string, params: (string | number)[]): T[] {
  let raw: string;
  try {
    raw = runDbScript(DB_ALL_SCRIPT, ",{readOnly:true}", sql, params);
  } catch (readOnlyError) {
    try {
      raw = runDbScript(DB_ALL_SCRIPT, "", sql, params);
    } catch (plainError) {
      throw new Error(
        `资产中心 SQLite 连接失败（readOnly 与普通连接都失败，不是"行不存在"）：` +
          `readOnly=${String(readOnlyError)}；plain=${String(plainError)}`,
      );
    }
  }
  return JSON.parse(raw) as T[];
}

const ENTITY_ROW_SQL =
  "SELECT id,type,name,description,use_count,deleted_at,updated_at,metadata_json FROM entities WHERE id = ?";
const ATTACHMENT_ROWS_SQL =
  "SELECT id,entity_id,kind,blob_path,original_filename,byte_size,ord FROM entity_attachments WHERE entity_id = ? ORDER BY ord ASC, id ASC";
const WORKSPACE_REF_SQL =
  "SELECT workspace_path,entity_id,materialize_path,materialized_at FROM workspace_entity_refs WHERE workspace_path = ? AND entity_id = ?";

function queryEntityRow(entityId: string): EntityDbRow | null {
  return queryDbRow<EntityDbRow>(ENTITY_ROW_SQL, [entityId]);
}

function queryAttachmentRows(entityId: string): AttachmentDbRow[] {
  return queryDbRows<AttachmentDbRow>(ATTACHMENT_ROWS_SQL, [entityId]);
}

function queryWorkspaceRef(workspacePath: string, entityId: string): WorkspaceRefDbRow | null {
  return queryDbRow<WorkspaceRefDbRow>(WORKSPACE_REF_SQL, [workspacePath, entityId]);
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

function isEntityDetailGet(response: Response, entityId: string): boolean {
  if (response.request().method() !== "GET") return false;
  const url = new URL(response.url());
  return (
    url.pathname.endsWith(`/api/asset-center/entities/${encodeURIComponent(entityId)}`) &&
    url.searchParams.get("fields") === "canvas"
  );
}

function isEntityPatch(response: Response, entityId: string): boolean {
  if (response.request().method() !== "PATCH") return false;
  return new URL(response.url()).pathname.endsWith(
    `/api/asset-center/entities/${encodeURIComponent(entityId)}`,
  );
}

function isEntityDelete(response: Response, entityId: string): boolean {
  if (response.request().method() !== "DELETE") return false;
  return new URL(response.url()).pathname.endsWith(
    `/api/asset-center/entities/${encodeURIComponent(entityId)}`,
  );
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

function entityListRow(page: Page, entityId: string) {
  return page.locator(
    `[data-action-ui-id="asset-center-entity-list-row"][data-entity-id="${entityId}"]`,
  );
}

function cardButton(page: Page, entityId: string, uiId: string) {
  return entityCard(page, entityId).locator(`[data-action-ui-id="${uiId}"]`);
}

/** 等待一次「回体含指定名字」的列表 GET（用于断 reload 真的重拉到了本次新值）。 */
function waitForListWithName(page: Page, entityName: string) {
  return page.waitForResponse(async (response) => {
    if (!isEntitiesGet(response)) return false;
    const body = (await response.json().catch(() => null)) as {
      entities?: { name?: string }[];
    } | null;
    return (
      Array.isArray(body?.entities) &&
      body.entities.some((item) => item.name === entityName)
    );
  });
}

async function openEditDialog(page: Page, entityId: string): Promise<Response> {
  const detailResponse = page.waitForResponse((response) =>
    isEntityDetailGet(response, entityId),
  );
  await entityCard(page, entityId).click();
  const response = await detailResponse;
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");
  return response;
}

function readCanvasFile(): CanvasFile {
  if (!fs.existsSync(CANVAS_JSON)) {
    return { version: 0, mode: "workflow", nodes: [] };
  }
  return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as CanvasFile;
}

/** 解 ZIP 中央目录并读出每个条目（服务端用 Python zipfile 写；deflate/store 两支都收）。 */
function readZipEntries(buffer: Buffer): { name: string; data: Buffer }[] {
  let eocd = -1;
  for (let offset = buffer.length - 22; offset >= 0; offset -= 1) {
    if (buffer.readUInt32LE(offset) === 0x06054b50) {
      eocd = offset;
      break;
    }
  }
  if (eocd < 0) throw new Error("不是 ZIP：找不到 EOCD（0x06054b50）");
  const totalEntries = buffer.readUInt16LE(eocd + 10);
  let offset = buffer.readUInt32LE(eocd + 16);
  const entries: { name: string; data: Buffer }[] = [];
  for (let index = 0; index < totalEntries; index += 1) {
    if (buffer.readUInt32LE(offset) !== 0x02014b50) {
      throw new Error(`ZIP 中央目录签名不对（offset=${offset}）`);
    }
    const compressionMethod = buffer.readUInt16LE(offset + 10);
    const compressedSize = buffer.readUInt32LE(offset + 20);
    const nameLength = buffer.readUInt16LE(offset + 28);
    const extraLength = buffer.readUInt16LE(offset + 30);
    const commentLength = buffer.readUInt16LE(offset + 32);
    const localOffset = buffer.readUInt32LE(offset + 42);
    const name = buffer.subarray(offset + 46, offset + 46 + nameLength).toString("utf8");
    const localNameLength = buffer.readUInt16LE(localOffset + 26);
    const localExtraLength = buffer.readUInt16LE(localOffset + 28);
    const dataStart = localOffset + 30 + localNameLength + localExtraLength;
    const compressed = buffer.subarray(dataStart, dataStart + compressedSize);
    const data =
      compressionMethod === 0 ? Buffer.from(compressed) : zlib.inflateRawSync(compressed);
    entries.push({ name, data });
    offset += 46 + nameLength + extraLength + commentLength;
  }
  return entries;
}

function isImportPost(response: Response, mode?: string): boolean {
  if (response.request().method() !== "POST") return false;
  const url = new URL(response.url());
  if (!url.pathname.endsWith("/api/asset-center/import")) return false;
  if (mode === undefined) return url.searchParams.get("mode") === null;
  return url.searchParams.get("mode") === mode;
}

interface ExportArtifact {
  filePath: string;
  bytes: Buffer;
  entries: { name: string; data: Buffer }[];
}

/** 直打真网关的导出接口，把 ZIP 工件落到临时目录（给导入冲突用例当"用户手里的包"）。 */
async function exportEntityViaApi(entityId: string, label: string): Promise<ExportArtifact> {
  const response = await fetch(
    `${ENTITIES_API_URL}/${encodeURIComponent(entityId)}/export`,
  );
  const bytes = Buffer.from(await response.arrayBuffer());
  expect(response.status, `GET entities/${entityId}/export 失败`).toBe(200);
  const dir = makeArtifactDir(`r10-${label}-`);
  const filePath = path.join(dir, `${label}-${RUN_TOKEN}.zip`);
  fs.writeFileSync(filePath, bytes);
  return { filePath, bytes, entries: readZipEntries(bytes) };
}

async function patchEntityViaApi(
  entityId: string,
  patch: { name?: string; description?: string },
): Promise<CreatedEntity> {
  const response = await fetch(`${ENTITIES_API_URL}/${encodeURIComponent(entityId)}`, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(patch),
  });
  const text = await response.text();
  expect(response.status, `PATCH entities/${entityId} 失败：${text}`).toBe(200);
  return (JSON.parse(text) as { entity: CreatedEntity }).entity;
}

// ── 套件级准备/收尾（只在隔离数据根内动）───────────────────────────────

test.beforeAll(async () => {
  // 不清库：第二次跑要能在第一次留下的数据上照样绿（fixture 名字按进程唯一）。
});

test.afterAll(async () => {
  await deleteFixtureEntities();
});

// ═════════════════════════════════════════════════════════════════════════
// 样板：asset-center-entity-edit-save（写入类，完整链到真 SQLite）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-entity-edit-save：卡片进入编辑 → 改名称/描述 → PATCH 200 → entities UPDATE → 关框/notice → 列表重拉", async ({
  page,
}) => {
  const originalName = `R10-edit-save-${RUN_TOKEN}`;
  const editedName = `${originalName}-edited`;
  const originalDescription = `R10 保存前 ${RUN_TOKEN}`;
  const editedDescription = `R10 保存后 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "character",
    name: originalName,
    description: originalDescription,
  });
  const beforeRow = queryEntityRow(entity.id);
  expect(beforeRow?.name).toBe(originalName);
  const beforeUpdatedAt = beforeRow?.updated_at ?? 0;

  await bootAssets(page);
  await expect(entityCard(page, entity.id)).toBeVisible();

  // 第一跳：点卡片 → GET /entities/:id?fields=canvas → 编辑框按真库填充。
  const detailResponse = await openEditDialog(page, entity.id);
  expect(detailResponse.status()).toBe(200);
  const detailBody = (await detailResponse.json()) as { entity?: CreatedEntity };
  expect(detailBody.entity?.id).toBe(entity.id);
  expect(detailBody.entity?.name).toBe(originalName);
  expect(detailBody.entity?.description).toBe(originalDescription);
  await expect(page.getByTestId("asset-center-entity-edit-name")).toHaveValue(originalName);
  await expect(page.getByTestId("asset-center-entity-edit-description")).toHaveValue(
    originalDescription,
  );

  // 第二跳：改两格 → 本地态上屏；保存钮闸开。
  await page.getByTestId("asset-center-entity-edit-name").fill(editedName);
  await page.getByTestId("asset-center-entity-edit-description").fill(editedDescription);
  await expect(page.getByTestId("asset-center-entity-edit-name")).toHaveValue(editedName);
  await expect(page.getByTestId("asset-center-entity-edit-description")).toHaveValue(
    editedDescription,
  );
  const saveButton = page.getByTestId("asset-center-entity-edit-save");
  await expect(saveButton).toBeEnabled();

  // 第三跳：点保存 → PATCH；请求体逐字、回执体逐字。
  const patchPromise = page.waitForResponse((response) => isEntityPatch(response, entity.id));
  const reloadPromise = waitForListWithName(page, editedName);
  await saveButton.click();
  const patchResponse = await patchPromise;
  expect(patchResponse.status()).toBe(200);
  expect(patchResponse.request().postDataJSON()).toEqual({
    name: editedName,
    description: editedDescription,
  });
  const patchBody = (await patchResponse.json()) as { entity?: CreatedEntity };
  expect(patchBody.entity?.id).toBe(entity.id);
  expect(patchBody.entity?.name).toBe(editedName);
  expect(patchBody.entity?.description).toBe(editedDescription);

  // 第四跳：真 SQLite 的 entities 行被 UPDATE（名称/描述/updated_at 三格）。
  await expect
    .poll(() => queryEntityRow(entity.id)?.name ?? null, { timeout: 15_000 })
    .toBe(editedName);
  const afterRow = queryEntityRow(entity.id);
  expect(afterRow?.description).toBe(editedDescription);
  expect(afterRow?.deleted_at).toBeNull();
  expect(afterRow?.updated_at ?? 0).toBeGreaterThan(beforeUpdatedAt);

  // 第五跳：对话框关 + notice 上屏（UI 稳定态）。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-notice")).toContainText(`「${editedName}」的修改已经保存`);

  // 末跳：reload() 的 GET 回体含新名 ⇒ 卡片按同一 id 上屏新名称/新描述。
  await reloadPromise;
  await expect(entityCard(page, entity.id)).toContainText(editedName);
  await expect(entityCard(page, entity.id)).toContainText(editedDescription);
  console.log(
    `[R10 evidence] edit-save entity=${entity.id} before_updated_at=${beforeUpdatedAt} after_row=${JSON.stringify(afterRow)}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 卡片四件
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-entity-card：点卡片 → GET 详情 → 真库 → 编辑框填充（附件表同屏）", async ({
  page,
}) => {
  const blob = writeBlobFixture("card");
  const name = `R10-card-${RUN_TOKEN}`;
  const description = `R10 卡片详情 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "scene",
    name,
    description,
    attachments: [attachmentInput(blob)],
  });
  const dbRow = queryEntityRow(entity.id);
  const dbAttachments = queryAttachmentRows(entity.id);
  expect(dbRow?.name).toBe(name);
  expect(dbAttachments.length).toBe(1);
  expect(dbAttachments[0]?.blob_path).toBe(blob.blobPath);

  await bootAssets(page);
  const card = entityCard(page, entity.id);
  await expect(card).toBeVisible();
  await expect(card).toContainText(name);

  // 第一跳：点卡片 → GET /entities/:id?fields=canvas。
  const detailWait = page.waitForResponse((response) =>
    isEntityDetailGet(response, entity.id),
  );
  await card.click();
  const detailResponse = await detailWait;

  // 第二跳：回执体逐字来自真库（含附件表）。
  expect(detailResponse.status()).toBe(200);
  const detailBody = (await detailResponse.json()) as {
    entity?: CreatedEntity & { attachments?: { id: string; blobPath: string }[] };
  };
  expect(detailBody.entity?.id).toBe(entity.id);
  expect(detailBody.entity?.name).toBe(dbRow?.name);
  expect(detailBody.entity?.description).toBe(dbRow?.description);
  expect(detailBody.entity?.attachments?.map((item) => item.id)).toEqual(
    dbAttachments.map((item) => item.id),
  );

  // 末跳：编辑框按回执填充；附件编辑器同屏（`loaded !== null` 才渲染）。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");
  await expect(page.getByTestId("asset-center-entity-edit-name")).toHaveValue(name);
  await expect(page.getByTestId("asset-center-entity-edit-description")).toHaveValue(
    description,
  );
  await expect(page.getByTestId("asset-center-attachments")).toBeVisible();
  await expect(page.getByTestId("asset-center-attachment-row")).toHaveCount(1);
  console.log(
    `[R10 evidence] card entity=${entity.id} db_row=${JSON.stringify(dbRow)} attachments=${JSON.stringify(dbAttachments)}`,
  );
});

test("【入口·素材库】asset-center-entity-card.select：勾选框 → 选中态＋批量条 → 再点取消（零请求）", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R10-select-${RUN_TOKEN}`,
    description: "select fixture",
  });
  let listGetCount = 0;
  page.on("request", (request) => {
    if (isEntitiesGetRequest(request)) listGetCount += 1;
  });

  await bootAssets(page);
  const selectBox = cardButton(page, entity.id, "asset-center-entity-card.select");
  await expect(selectBox).toHaveAttribute("aria-checked", "false");
  const requestsBefore = listGetCount;

  // 第一跳/末跳：点勾选框 → 选中态 + 批量条（已选 1 项）。
  await selectBox.click();
  await expect(selectBox).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("asset-center-batch-action-bar")).toContainText("已选择 1 项");

  // 反跳：再点一次 → 取消选中、批量条消失；全程零列表请求（纯本地态）。
  await selectBox.click();
  await expect(selectBox).toHaveAttribute("aria-checked", "false");
  await expect(page.getByTestId("asset-center-batch-action-bar")).toHaveCount(0);
  expect(listGetCount).toBe(requestsBefore);
});

test("【入口·素材库】asset-center-entity-card-drop：落画布 → POST 201 → canvas.json 新节点＋vault 文件 → notice/重拉", async ({
  page,
}) => {
  const blob = writeBlobFixture("drop");
  const entity = await createEntityViaApi({
    type: "character",
    name: `R10-drop-${RUN_TOKEN}`,
    description: "drop fixture",
    attachments: [attachmentInput(blob)],
  });
  const beforeCanvas = readCanvasFile();
  const beforeNodeIds = new Set((beforeCanvas.nodes ?? []).map((node) => node.id));

  await bootAssets(page);
  await expect(entityCard(page, entity.id)).toBeVisible();

  // 第一跳：点「落画布」→ POST /entities/:id/drop-to-canvas（体为 `{}`）。
  const dropWait = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(
        `/api/asset-center/entities/${encodeURIComponent(entity.id)}/drop-to-canvas`,
      ),
  );
  const reloadWait = page.waitForResponse(isEntitiesGet);
  await cardButton(page, entity.id, "asset-center-entity-card-drop").click();
  const dropResponse = await dropWait;

  // 第二跳：回执 201 + 本次新节点 id。
  expect(dropResponse.status()).toBe(201);
  const dropBody = (await dropResponse.json()) as {
    ok?: boolean;
    groupId?: string | null;
    nodeIds?: string[];
  };
  expect(dropBody.ok).toBe(true);
  expect(dropBody.groupId).toBeNull();
  expect(dropBody.nodeIds?.length).toBe(1);
  const nodeId = dropBody.nodeIds?.[0] ?? "";
  expect(nodeId).not.toBe("");
  expect(beforeNodeIds.has(nodeId)).toBe(false);

  // 第三跳：末落点一——canvas.json 新增该节点，assetId 指向 vault 资产。
  await expect
    .poll(() => readCanvasFile().nodes?.some((node) => node.id === nodeId) ?? false, {
      timeout: 15_000,
    })
    .toBe(true);
  const newNode = (readCanvasFile().nodes ?? []).find((node) => node.id === nodeId);
  expect(newNode?.assetId).toBeTruthy();
  expect(newNode?.data?.name).toBe(blob.originalFilename);
  expect(newNode?.positions?.workflow).toBeTruthy();

  // 第四跳：末落点二——blob 字节真进了工作区 vault（逐字节相等）。
  const vaultPath = path.join(WORKSPACE_DIR, blob.originalFilename);
  await expect.poll(() => fs.existsSync(vaultPath), { timeout: 15_000 }).toBe(true);
  expect(fs.readFileSync(vaultPath).equals(blob.bytes)).toBe(true);

  // 末跳：notice（含节点数）＋列表重拉。
  await expect(page.getByTestId("asset-center-notice")).toContainText(
    `「${entity.name}」对应的 1 个节点已经放进画布`,
  );
  await reloadWait;
  console.log(
    `[R10 evidence] drop entity=${entity.id} node=${nodeId} assetId=${newNode?.assetId} vault=${vaultPath}`,
  );
});

test("【入口·素材库】asset-center-entity-card-export：导出 → GET 回执 ZIP → 浏览器下载 → 盘上工件逐条可回读", async ({
  page,
}) => {
  const blob = writeBlobFixture("card-export");
  const name = `R10-card-export-${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "prop",
    name,
    description: `R10 导出 ${RUN_TOKEN}`,
    attachments: [attachmentInput(blob)],
  });

  await bootAssets(page);
  await expect(entityCard(page, entity.id)).toBeVisible();

  // 第一跳：点「导出」→ GET /entities/:id/export（浏览器导航型下载）。
  const exportRequestWait = page.waitForRequest(
    (request) =>
      request.method() === "GET" &&
      new URL(request.url()).pathname.endsWith(
        `/api/asset-center/entities/${encodeURIComponent(entity.id)}/export`,
      ),
  );
  const downloadWait = page.waitForEvent("download");
  await cardButton(page, entity.id, "asset-center-entity-card-export").click();
  const exportRequest = await exportRequestWait;
  expect(new URL(exportRequest.url()).pathname).toMatch(
    new RegExp(`/api/asset-center/entities/${entity.id}/export$`),
  );

  // 第二跳：浏览器下载文件名来自服务端（`<sanitized name>-v1.zip`）。
  const download = await downloadWait;
  expect(download.suggestedFilename()).toBe(`${name}-v1.zip`);

  // 末跳：ZIP 工件落盘可回读；manifest 与附件字节与服务端真数据一致。
  const artifactDir = makeArtifactDir("r10-card-export-");
  const artifactPath = path.join(artifactDir, download.suggestedFilename());
  await download.saveAs(artifactPath);
  const bytes = fs.readFileSync(artifactPath);
  expect(bytes.subarray(0, 2).toString("latin1")).toBe("PK");
  const entries = readZipEntries(bytes);
  const entryNames = entries.map((entry) => entry.name).sort();
  expect(entryNames).toEqual(
    [`${name}/manifest.json`, `${name}/attachments/0_${blob.originalFilename}`].sort(),
  );
  const manifestEntry = entries.find((entry) => entry.name.endsWith("/manifest.json"));
  expect(manifestEntry).toBeTruthy();
  const manifest = JSON.parse(manifestEntry!.data.toString("utf8")) as {
    id?: string;
    name?: string;
    type?: string;
    description?: string;
    attachments?: { path?: string; originalFilename?: string; byteSize?: number }[];
  };
  expect(manifest.id).toBe(entity.id);
  expect(manifest.name).toBe(name);
  expect(manifest.type).toBe("prop");
  expect(manifest.description).toBe(`R10 导出 ${RUN_TOKEN}`);
  expect(manifest.attachments?.[0]?.originalFilename).toBe(blob.originalFilename);
  expect(manifest.attachments?.[0]?.byteSize).toBe(blob.byteSize);
  const attachmentEntry = entries.find((entry) =>
    entry.name.endsWith(`/attachments/0_${blob.originalFilename}`),
  );
  expect(attachmentEntry).toBeTruthy();
  expect(attachmentEntry!.data.equals(blob.bytes)).toBe(true);

  // 收梢：导出只读，不弹编辑框、不弹错误 notice。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-notice")).toHaveCount(0);
  console.log(`[R10 evidence] card-export artifact: ${artifactPath} (${bytes.length} B)`);
});

// ═════════════════════════════════════════════════════════════════════════
// 删除两件（编辑框内入口 → 确认框 → 真删）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-entity-delete-confirm：确认删除 → DELETE 200 → entities 软删＋blob 进废纸篓 → notice/重拉", async ({
  page,
}) => {
  const blob = writeBlobFixture("delete");
  const name = `R10-delete-${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "character",
    name,
    description: "delete fixture",
    attachments: [attachmentInput(blob)],
  });
  await bootAssets(page);
  await openEditDialog(page, entity.id);

  // 前置跳：编辑框内的「删除」入口 → 编辑框关、删除确认框开（真名进文案）。
  await page.getByTestId("asset-center-entity-edit-delete").click();
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("确定永久删除主体？");
  await expect(page.getByTestId("asset-center-entity-edit-name")).toHaveCount(0);
  await expect(
    page.getByText(`「${name}」会被永久删除，创作页中的相关引用将一并清理。`, { exact: false }),
  ).toBeVisible();
  const confirmButton = page.getByTestId("asset-center-entity-delete-confirm");
  await expect(confirmButton).toBeVisible();

  // 第一跳：点确认 → DELETE /entities/:id。
  const deleteWait = page.waitForResponse((response) => isEntityDelete(response, entity.id));
  const reloadWait = page.waitForResponse(isEntitiesGet);
  await confirmButton.click();
  const deleteResponse = await deleteWait;

  // 第二跳：回执体三格计数（本次一条附件 ⇒ trashedBlobs=1）。
  expect(deleteResponse.status()).toBe(200);
  const deleteBody = (await deleteResponse.json()) as {
    trashedBlobs?: number;
    trashFailed?: number;
    cleanedWorkspaces?: number;
  };
  expect(deleteBody.trashedBlobs).toBe(1);
  expect(deleteBody.trashFailed).toBe(0);
  expect(deleteBody.cleanedWorkspaces).toBe(0);

  // 第三跳：真 SQLite 的 entities 行被软删（deleted_at 非空）。
  await expect
    .poll(() => queryEntityRow(entity.id)?.deleted_at ?? null, { timeout: 15_000 })
    .not.toBeNull();

  // 第四跳：真磁盘 blob 消失（rename 进废纸篓后删除，原 UUID 路径不存在）。
  await expect.poll(() => fs.existsSync(blob.absPath), { timeout: 15_000 }).toBe(false);

  // 末跳：确认框关 + notice + reload 后卡片消失。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-notice")).toContainText(`「${name}」这个主体已经删掉了`);
  await reloadWait;
  await expect(entityCard(page, entity.id)).toHaveCount(0);
  expect((await listEntitiesViaApi()).some((item) => item.id === entity.id)).toBe(false);
  console.log(
    `[R10 evidence] delete entity=${entity.id} blob=${blob.blobPath} deleted_at=${queryEntityRow(entity.id)?.deleted_at} blob_exists=${fs.existsSync(blob.absPath)}`,
  );
});

test("【入口·素材库】asset-center-entity-edit-delete：编辑框「删除」→ 编辑框关＋确认框开（零 DELETE）", async ({
  page,
}) => {
  const blob = writeBlobFixture("edit-delete");
  const name = `R10-edit-delete-${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "character",
    name,
    description: "edit delete fixture",
    attachments: [attachmentInput(blob)],
  });
  let deleteCount = 0;
  page.on("request", (request) => {
    if (
      request.method() === "DELETE" &&
      new URL(request.url()).pathname.endsWith(
        `/api/asset-center/entities/${encodeURIComponent(entity.id)}`,
      )
    ) {
      deleteCount += 1;
    }
  });

  await bootAssets(page);
  await openEditDialog(page, entity.id);
  await expect(page.getByTestId("asset-center-entity-edit-name")).toBeVisible();

  // 第一跳/末跳：点编辑框内「删除」→ `onRequestDelete`：编辑框关、确认框开（同名文案）。
  await page.getByTestId("asset-center-entity-edit-delete").click();
  await expect(page.getByTestId("asset-center-entity-edit-name")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("确定永久删除主体？");
  await expect(page.getByTestId("asset-center-entity-delete-confirm")).toBeVisible();
  await expect(
    page.getByText(`「${name}」会被永久删除，创作页中的相关引用将一并清理。`, { exact: false }),
  ).toBeVisible();

  // 负证据：这一跳只是开框，没有 DELETE；盘上 blob 仍在。
  expect(deleteCount).toBe(0);
  expect(fs.existsSync(blob.absPath)).toBe(true);
  expect(queryEntityRow(entity.id)?.deleted_at).toBeNull();
});

// ═════════════════════════════════════════════════════════════════════════
// 编辑框：名称/描述/错误/加入创作页
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-entity-edit-name：名称输入 → 值上屏 → 保存 → PATCH 体逐字 → entities 落库", async ({
  page,
}) => {
  const originalName = `R10-edit-name-${RUN_TOKEN}`;
  const editedName = `${originalName}-renamed`;
  const description = `R10 名称链 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "character",
    name: originalName,
    description,
  });
  await bootAssets(page);
  await openEditDialog(page, entity.id);
  const nameInput = page.getByTestId("asset-center-entity-edit-name");
  await expect(nameInput).toHaveValue(originalName);

  // 第一跳：输入即上屏（本地态）＋保存闸开。
  await nameInput.fill(editedName);
  await expect(nameInput).toHaveValue(editedName);
  await expect(page.getByTestId("asset-center-entity-edit-save")).toBeEnabled();

  // 中间跳：保存 → PATCH 体逐字（名称用新值、描述保持原值）。
  const patchWait = page.waitForResponse((response) => isEntityPatch(response, entity.id));
  const reloadWait = waitForListWithName(page, editedName);
  await page.getByTestId("asset-center-entity-edit-save").click();
  const patchResponse = await patchWait;
  expect(patchResponse.status()).toBe(200);
  expect(patchResponse.request().postDataJSON()).toEqual({
    name: editedName,
    description,
  });

  // 末跳：真 SQLite 落库；notice/关框/重拉后卡片显示新名。
  await expect
    .poll(() => queryEntityRow(entity.id)?.name ?? null, { timeout: 15_000 })
    .toBe(editedName);
  await expect(page.getByTestId("asset-center-notice")).toContainText(`「${editedName}」的修改已经保存`);
  await reloadWait;
  await expect(entityCard(page, entity.id)).toContainText(editedName);
  console.log(
    `[R10 evidence] edit-name entity=${entity.id} row=${JSON.stringify(queryEntityRow(entity.id))}`,
  );
});

test("【入口·素材库】asset-center-entity-edit-description：描述输入 → 值上屏 → 保存 → PATCH 体逐字 → entities 落库", async ({
  page,
}) => {
  const name = `R10-edit-desc-${RUN_TOKEN}`;
  const originalDescription = `R10 描述前 ${RUN_TOKEN}`;
  const editedDescription = `R10 描述后 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "scene",
    name,
    description: originalDescription,
  });
  await bootAssets(page);
  await openEditDialog(page, entity.id);
  const descriptionInput = page.getByTestId("asset-center-entity-edit-description");
  await expect(descriptionInput).toHaveValue(originalDescription);

  // 第一跳：输入即上屏（本地态）＋保存闸开。
  await descriptionInput.fill(editedDescription);
  await expect(descriptionInput).toHaveValue(editedDescription);
  await expect(page.getByTestId("asset-center-entity-edit-save")).toBeEnabled();

  // 中间跳：保存 → PATCH 体逐字（描述用新值、名称保持原值）。
  const patchWait = page.waitForResponse((response) => isEntityPatch(response, entity.id));
  const reloadWait = page.waitForResponse(isEntitiesGet);
  await page.getByTestId("asset-center-entity-edit-save").click();
  const patchResponse = await patchWait;
  expect(patchResponse.status()).toBe(200);
  expect(patchResponse.request().postDataJSON()).toEqual({
    name,
    description: editedDescription,
  });

  // 末跳：真 SQLite 落库；notice/关框/重拉后卡片显示新描述。
  await expect
    .poll(() => queryEntityRow(entity.id)?.description ?? null, { timeout: 15_000 })
    .toBe(editedDescription);
  await expect(page.getByTestId("asset-center-notice")).toContainText(`「${name}」的修改已经保存`);
  await reloadWait;
  await expect(entityCard(page, entity.id)).toContainText(editedDescription);
  console.log(
    `[R10 evidence] edit-description entity=${entity.id} row=${JSON.stringify(queryEntityRow(entity.id))}`,
  );
});

test("【入口·素材库】asset-center-entity-edit-error：卡片指向已删实体 → 详情 404 → 错误行上屏", async ({
  page,
}) => {
  const name = `R10-edit-error-${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "custom",
    name,
    description: "edit error fixture",
  });
  await bootAssets(page);
  await expect(entityCard(page, entity.id)).toBeVisible();

  // 前置：用真 API 删掉实体（页面手里仍是旧列表 ⇒ 卡片还在，点进去才会碰 404）。
  await deleteEntityViaApi(entity.id);

  // 第一跳：点卡片 → GET /entities/:id?fields=canvas → 真 404（不是路由替身）。
  const detailWait = page.waitForResponse((response) => isEntityDetailGet(response, entity.id));
  await entityCard(page, entity.id).click();
  const detailResponse = await detailWait;
  expect(detailResponse.status()).toBe(404);
  const detailBody = (await detailResponse.json()) as { code?: string; message?: string };
  expect(detailBody.code).toBe("entity_not_found");
  expect(detailBody.message).toContain(`实体 ${entity.id} 不存在`);

  // 末跳：错误行上屏（`loadError` 分支），文案来自码表。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");
  await expect(page.getByTestId("asset-center-entity-edit-error")).toBeVisible();
  await expect(page.getByTestId("asset-center-entity-edit-error")).toHaveText(
    "加载主体失败: 主体不存在",
  );
  // 错误分支下仍可关框（不把人困死）：取消钮在场；保存钮因名称为空而禁用（非错误分支独有）。
  await expect(page.getByRole("button", { name: "取消" })).toBeVisible();
  await expect(page.getByTestId("asset-center-entity-edit-save")).toBeDisabled();
});

test("【入口·素材库】asset-center-entity-edit-materialize：点「加入创作页」→ 子对话框上屏（零 POST）", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R10-edit-materialize-${RUN_TOKEN}`,
    description: "edit materialize fixture",
  });
  let materializePostCount = 0;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      new URL(request.url()).pathname.endsWith(
        `/api/asset-center/entities/${encodeURIComponent(entity.id)}/materialize`,
      )
    ) {
      materializePostCount += 1;
    }
  });

  await bootAssets(page);
  await openEditDialog(page, entity.id);
  const materializeButton = page.getByTestId("asset-center-entity-edit-materialize");
  await expect(materializeButton).toBeEnabled();

  // 第一跳/末跳：开子对话框（`asset-center-materialize`）＋路径输入/加入钮在场。
  await materializeButton.click();
  await expect(page.getByTestId("asset-center-materialize")).toBeVisible();
  await expect(page.getByTestId("asset-center-materialize-path")).toBeVisible();
  await expect(page.getByTestId("asset-center-materialize-submit")).toBeVisible();
  await expect(page.getByTestId("asset-center-materialize-submit")).toBeDisabled();

  // 负证据：开框不发 POST；编辑框仍开着。
  expect(materializePostCount).toBe(0);
  await expect(page.getByTestId("asset-center-entity-edit-name")).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 列表行入口
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-entity-list-row：列表行点击 → GET 详情 → 真库 → 编辑框填充", async ({
  page,
}) => {
  const name = `R10-list-row-${RUN_TOKEN}`;
  const description = `R10 列表行 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "style_pack",
    name,
    description,
  });
  const dbRow = queryEntityRow(entity.id);
  expect(dbRow?.name).toBe(name);

  await bootAssets(page);
  // 前置：切列表视图（行入口只在列表容器里）。
  await page.getByTestId("asset-center-toolbar-view-list").click();
  await expect(page.getByTestId("asset-center-list")).toBeVisible();
  const row = entityListRow(page, entity.id);
  await expect(row).toBeVisible();
  await expect(row).toContainText(name);

  // 第一跳：点行 → GET /entities/:id?fields=canvas。
  const detailWait = page.waitForResponse((response) => isEntityDetailGet(response, entity.id));
  await row.click();
  const detailResponse = await detailWait;
  expect(detailResponse.status()).toBe(200);
  const detailBody = (await detailResponse.json()) as {
    entity?: CreatedEntity;
  };
  expect(detailBody.entity?.id).toBe(entity.id);
  expect(detailBody.entity?.name).toBe(dbRow?.name);
  expect(detailBody.entity?.description).toBe(dbRow?.description);

  // 末跳：编辑框按真库填充。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");
  await expect(page.getByTestId("asset-center-entity-edit-name")).toHaveValue(name);
  await expect(page.getByTestId("asset-center-entity-edit-description")).toHaveValue(
    description,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 导入冲突：409 真冲突 → 存为副本 / 覆盖现有
// ═════════════════════════════════════════════════════════════════════════

const IMPORT_INPUT_SELECTOR = '[data-action-ui-id="asset-center-toolbar-import-input"]';

test("【入口·素材库】asset-center-import-conflict-copy：导入同 ID 包 → 409 冲突框 → 存为副本 → 新实体/新 blob 落库落盘", async ({
  page,
}) => {
  const blob = writeBlobFixture("import-copy");
  const name = `R10-import-copy-${RUN_TOKEN}`;
  const description = `R10 导入副本 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "character",
    name,
    description,
    attachments: [attachmentInput(blob)],
  });
  const artifact = await exportEntityViaApi(entity.id, "import-copy");
  const copyName = `${name}_2`;

  await bootAssets(page);
  await expect(entityCard(page, entity.id)).toBeVisible();

  // 第一跳：把导出的同 ID 包喂回导入 input → POST /import（无 mode）→ 真 409。
  const conflictWait = page.waitForResponse(
    (response) => isImportPost(response) && response.status() === 409,
  );
  await page.locator(IMPORT_INPUT_SELECTOR).setInputFiles(artifact.filePath);
  const conflictResponse = await conflictWait;
  expect(conflictResponse.status()).toBe(409);
  const conflictBody = (await conflictResponse.json()) as {
    code?: string;
    existingEntity?: { id?: string; name?: string };
    importedManifest?: { id?: string; name?: string };
  };
  expect(conflictBody.code).toBe("import_entity_conflict");
  expect(conflictBody.existingEntity?.id).toBe(entity.id);
  expect(conflictBody.existingEntity?.name).toBe(name);
  expect(conflictBody.importedManifest?.id).toBe(entity.id);

  // 第二跳：冲突框上屏（两档选择都在）。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("导入存在冲突");
  await expect(page.getByTestId("asset-center-import-conflict-copy")).toBeVisible();
  await expect(page.getByTestId("asset-center-import-conflict-overwrite")).toBeVisible();

  // 第三跳：选「存为副本」→ POST /import?mode=copy → 201 新实体（同名自动 `_2`）。
  const copyWait = page.waitForResponse(
    (response) => isImportPost(response, "copy") && response.status() === 201,
  );
  const reloadWait = waitForListWithName(page, copyName);
  await page.getByTestId("asset-center-import-conflict-copy").click();
  const copyResponse = await copyWait;
  expect(copyResponse.status()).toBe(201);
  const copyBody = (await copyResponse.json()) as {
    entity?: CreatedEntity;
    warnings?: { code?: string; params?: { name?: string } }[];
  };
  const copied = copyBody.entity;
  expect(copied?.id).toBeTruthy();
  expect(copied?.id).not.toBe(entity.id);
  expect(copied?.name).toBe(copyName);
  expect(copied?.type).toBe("character");
  expect(copied?.description).toBe(description);
  expect(copyBody.warnings).toEqual([{ code: "entity_renamed", params: { name: copyName } }]);

  // 第四跳：真 SQLite 两条行（原行 + 副本行），副本附件指向新 blob 文件。
  await expect
    .poll(() => queryEntityRow(copied!.id)?.name ?? null, { timeout: 15_000 })
    .toBe(copyName);
  const copyRow = queryEntityRow(copied!.id);
  expect(copyRow?.description).toBe(description);
  expect(copyRow?.deleted_at).toBeNull();
  expect(queryEntityRow(entity.id)?.name).toBe(name);
  const copyAttachments = queryAttachmentRows(copied!.id);
  expect(copyAttachments.length).toBe(1);
  expect(copyAttachments[0]?.blob_path).not.toBe(blob.blobPath);
  const copiedBlobAbs = path.join(
    ASSET_CENTER_ROOT,
    ...(copyAttachments[0]?.blob_path ?? "").split("/"),
  );
  expect(fs.existsSync(copiedBlobAbs)).toBe(true);
  expect(fs.readFileSync(copiedBlobAbs).equals(blob.bytes)).toBe(true);
  // 副本不动原件：原 blob 仍在。
  expect(fs.existsSync(blob.absPath)).toBe(true);

  // 末跳：notice + 冲突框关 + reload 后两张卡都在。
  await expect(page.getByTestId("asset-center-notice")).toContainText(`已导入 "${copyName}"`);
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveCount(0);
  await reloadWait;
  await expect(entityCard(page, entity.id)).toContainText(name);
  await expect(entityCard(page, copied!.id)).toContainText(copyName);
  console.log(
    `[R10 evidence] import-copy original=${entity.id} copy=${copied!.id} copy_row=${JSON.stringify(queryEntityRow(copied!.id))} copy_blob=${copyAttachments[0]?.blob_path} copy_blob_abs=${copiedBlobAbs}`,
  );
});

test("【入口·素材库】asset-center-import-conflict-overwrite：导入同 ID 包 → 409 冲突框 → 覆盖现有 → 实体/附件行覆盖＋旧 blob 删除", async ({
  page,
}) => {
  const blob = writeBlobFixture("import-overwrite");
  const name = `R10-import-overwrite-${RUN_TOKEN}`;
  const exportedDescription = `R10 导出时描述 ${RUN_TOKEN}`;
  const changedDescription = `R10 导出后改过 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "scene",
    name,
    description: exportedDescription,
    attachments: [attachmentInput(blob)],
  });
  const oldAttachment = queryAttachmentRows(entity.id)[0];
  expect(oldAttachment?.blob_path).toBe(blob.blobPath);
  const artifact = await exportEntityViaApi(entity.id, "import-overwrite");

  // 导出后改描述：覆盖时 manifest（导出快照）会把描述改回去 —— 这是"真覆盖"的观察面。
  const patched = await patchEntityViaApi(entity.id, { description: changedDescription });
  expect(patched.description).toBe(changedDescription);
  expect(queryEntityRow(entity.id)?.description).toBe(changedDescription);

  await bootAssets(page);
  await expect(entityCard(page, entity.id)).toBeVisible();

  // 第一跳：同 ID 包导入 → 409（冲突框）。
  const conflictWait = page.waitForResponse(
    (response) => isImportPost(response) && response.status() === 409,
  );
  await page.locator(IMPORT_INPUT_SELECTOR).setInputFiles(artifact.filePath);
  const conflictResponse = await conflictWait;
  expect(conflictResponse.status()).toBe(409);
  const conflictBody = (await conflictResponse.json()) as { code?: string };
  expect(conflictBody.code).toBe("import_entity_conflict");
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("导入存在冲突");

  // 第二跳：选「覆盖现有」→ POST /import?mode=overwrite → 201 同 id、描述回退到快照值。
  const overwriteWait = page.waitForResponse(
    (response) => isImportPost(response, "overwrite") && response.status() === 201,
  );
  const reloadWait = waitForListWithName(page, name);
  await page.getByTestId("asset-center-import-conflict-overwrite").click();
  const overwriteResponse = await overwriteWait;
  expect(overwriteResponse.status()).toBe(201);
  const overwriteBody = (await overwriteResponse.json()) as {
    entity?: CreatedEntity;
    warnings?: unknown[];
  };
  expect(overwriteBody.warnings).toEqual([]);
  const overwritten = overwriteBody.entity;
  expect(overwritten?.id).toBe(entity.id);
  expect(overwritten?.name).toBe(name);
  expect(overwritten?.description).toBe(exportedDescription);

  // 第三跳：真 SQLite 的实体行被 UPDATE（描述回退）。
  await expect
    .poll(() => queryEntityRow(entity.id)?.description ?? null, { timeout: 15_000 })
    .toBe(exportedDescription);

  // 第四跳：附件行整组替换（旧行删、新行插）＋旧 blob 删除、新 blob 落盘且字节一致。
  await expect
    .poll(() => queryAttachmentRows(entity.id).length, { timeout: 15_000 })
    .toBe(1);
  const newAttachment = queryAttachmentRows(entity.id)[0];
  expect(newAttachment?.id).not.toBe(oldAttachment?.id);
  expect(newAttachment?.blob_path).not.toBe(blob.blobPath);
  expect(newAttachment?.original_filename).toBe(blob.originalFilename);
  const newBlobAbs = path.join(ASSET_CENTER_ROOT, ...(newAttachment?.blob_path ?? "").split("/"));
  expect(fs.existsSync(newBlobAbs)).toBe(true);
  expect(fs.readFileSync(newBlobAbs).equals(blob.bytes)).toBe(true);
  await expect.poll(() => fs.existsSync(blob.absPath), { timeout: 15_000 }).toBe(false);

  // 末跳：notice + 冲突框关 + reload 后同一张卡按原 id 还在（描述已是快照值）。
  await expect(page.getByTestId("asset-center-notice")).toContainText(`已导入 "${name}"`);
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveCount(0);
  await reloadWait;
  await expect(entityCard(page, entity.id)).toContainText(name);
  await expect(entityCard(page, entity.id)).toContainText(exportedDescription);
  console.log(
    `[R10 evidence] import-overwrite entity=${entity.id} old_attachment=${oldAttachment?.id} old_blob=${blob.blobPath} new_attachment=${newAttachment?.id} new_blob=${newAttachment?.blob_path} new_blob_abs=${newBlobAbs} old_blob_exists=${fs.existsSync(blob.absPath)}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 加入创作页（物化：写盘链接 + 写库 refs/use_count）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-materialize-submit：填工作区路径 → POST 201 → 物化链接落盘＋refs/use_count 落库 → 关框/notice/重拉", async ({
  page,
}) => {
  const blob = writeBlobFixture("materialize");
  const name = `R10-materialize-${RUN_TOKEN}`;
  const description = `R10 物化 ${RUN_TOKEN}`;
  const entity = await createEntityViaApi({
    type: "character",
    name,
    description,
    attachments: [attachmentInput(blob)],
  });
  const beforeRow = queryEntityRow(entity.id);
  expect(beforeRow?.use_count).toBe(0);
  const expectedMaterializePath = path.win32.join(
    WORKSPACE_DIR,
    ".stardust",
    "materialized-entities",
    entity.id,
  );

  await bootAssets(page);
  await openEditDialog(page, entity.id);
  const materializeButton = page.getByTestId("asset-center-entity-edit-materialize");
  await expect(materializeButton).toBeEnabled();
  await materializeButton.click();
  const pathInput = page.getByTestId("asset-center-materialize-path");
  const submitButton = page.getByTestId("asset-center-materialize-submit");
  await expect(pathInput).toBeVisible();
  await expect(submitButton).toBeDisabled();

  // 第一跳：填工作区绝对路径 → 本地态；加入钮放行。
  await pathInput.fill(WORKSPACE_DIR);
  await expect(pathInput).toHaveValue(WORKSPACE_DIR);
  await expect(submitButton).toBeEnabled();

  // 第二跳：点加入 → POST /entities/:id/materialize（请求体逐字）。
  const postWait = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(
        `/api/asset-center/entities/${encodeURIComponent(entity.id)}/materialize`,
      ),
  );
  const reloadWait = waitForListWithName(page, name);
  await submitButton.click();
  const materializeResponse = await postWait;
  expect(materializeResponse.status()).toBe(201);
  expect(materializeResponse.request().postDataJSON()).toEqual({
    workspacePath: WORKSPACE_DIR,
  });

  // 第三跳：回执体——物化路径与 agentPayload 逐字。
  const materializeBody = (await materializeResponse.json()) as {
    workspacePath?: string;
    agentPayload?: {
      id?: string;
      name?: string;
      type?: string;
      attachments?: {
        id?: string;
        filename?: string;
        path?: string;
        kind?: string;
        byteSize?: number;
      }[];
    };
  };
  expect(materializeBody.workspacePath).toBe(expectedMaterializePath);
  expect(materializeBody.agentPayload?.id).toBe(entity.id);
  expect(materializeBody.agentPayload?.name).toBe(name);
  expect(materializeBody.agentPayload?.type).toBe("character");
  expect(materializeBody.agentPayload?.attachments?.length).toBe(1);
  expect(materializeBody.agentPayload?.attachments?.[0]?.filename).toBe(blob.originalFilename);
  expect(materializeBody.agentPayload?.attachments?.[0]?.path).toBe(
    path.win32.join(expectedMaterializePath, blob.originalFilename),
  );
  expect(materializeBody.agentPayload?.attachments?.[0]?.kind).toBe("image");
  expect(materializeBody.agentPayload?.attachments?.[0]?.byteSize).toBe(blob.byteSize);

  // 第四跳：真 SQLite —— workspace_entity_refs 行 + use_count +1。
  await expect
    .poll(() => queryWorkspaceRef(WORKSPACE_DIR, entity.id)?.materialize_path ?? null, {
      timeout: 15_000,
    })
    .toBe(expectedMaterializePath);
  const refRow = queryWorkspaceRef(WORKSPACE_DIR, entity.id);
  expect(refRow?.materialized_at ?? 0).toBeGreaterThan(0);
  await expect
    .poll(() => queryEntityRow(entity.id)?.use_count ?? -1, { timeout: 15_000 })
    .toBe(1);

  // 第五跳：真磁盘 —— 派生目录 + 工作区物化目录里有同字节文件。
  const entityDir = path.join(ASSET_CENTER_ROOT, "entities", entity.id);
  expect(fs.existsSync(entityDir)).toBe(true);
  expect(fs.existsSync(path.join(entityDir, blob.originalFilename))).toBe(true);
  await expect
    .poll(() => fs.existsSync(expectedMaterializePath), { timeout: 15_000 })
    .toBe(true);
  const materializedFile = path.join(expectedMaterializePath, blob.originalFilename);
  await expect.poll(() => fs.existsSync(materializedFile), { timeout: 15_000 }).toBe(true);
  expect(fs.readFileSync(materializedFile).equals(blob.bytes)).toBe(true);

  // 末跳：子对话框关、编辑框关、notice 带服务端物化路径、列表重拉。
  await expect(page.getByTestId("asset-center-materialize")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-entity-edit-name")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-notice")).toContainText(
    `已加入创作页：${expectedMaterializePath}`,
  );
  await reloadWait;
  await expect(entityCard(page, entity.id)).toContainText(name);
  console.log(
    `[R10 evidence] materialize entity=${entity.id} materialize_path=${expectedMaterializePath} ref=${JSON.stringify(queryWorkspaceRef(WORKSPACE_DIR, entity.id))} use_count=${queryEntityRow(entity.id)?.use_count} file=${materializedFile}`,
  );
});
