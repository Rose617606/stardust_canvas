/**
 * 控件全量测试 · R1 路：素材库 · `EntityLibraryPanel` 工具栏/筛选/排序/视图/新建（15 个控件）
 *
 * ## 本文件覆盖的控件与链路坐标（来源＝素材库族链路勘测（2026-10-17，不入本仓）第 2 节实读行号）
 *
 * | 控件 id | 步数 | 末跳类型 |
 * |---|---|---|
 * | `asset-center-add-entity-description` | 1 | UI 本地态（style_pack 时参与 canSubmit 闸） |
 * | `asset-center-add-entity-name` | 1 | UI 本地态 + canSubmit 闸 |
 * | `asset-center-add-entity-submit` | 5 | **写库**（entities INSERT）+ UI（关框/notice/重拉） |
 * | `asset-center-add-entity-type` | 1 | UI 本地态（描述必填提示 + canSubmit 闸） |
 * | `asset-center-add-entity` | 1 | UI（新建对话框上屏） |
 * | `asset-center-filter-${chip}` | 4 | UI 状态（真 GET → 真 SQLite → 列表按类型刷新） |
 * | `asset-center-sort-${mode}` | 1 | UI 状态（本地重排，不发请求） |
 * | `asset-center-sort` | 1 | UI（排序菜单上屏） |
 * | `asset-center-search` | 4 | UI 状态（真 GET?q= → 真 SQLite → 列表刷新） |
 * | `asset-center-toolbar-view-grid` | 1 | UI（网格视图） |
 * | `asset-center-toolbar-view-list` | 1 | UI（列表视图） |
 * | `asset-center-empty-create` | 1 | UI（新建对话框上屏） |
 * | `asset-center-batch-clear` | 1 | UI（清空选中，批量条消失） |
 * | `asset-center-batch-delete` | 约 4×N | **写库（软删）+ 写盘（blob 删除）** + UI |
 * | `asset-center-batch-export` | 4 | 浏览器下载（服务端组 ZIP；盘上工件可回读） |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口由跑测命令给。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   每条断言用的 `waitForResponse`/`waitForRequest` 谓词都带**本次请求身份**（类型/检索词/实体 id）。
 * - 真库/盘：`E2E_DATA_DIR` 指向隔离数据根；SQLite 实读
 *   `<DATA>/.asset-center/meta/asset-center.sqlite` 的 `entities` 行；blob 落
 *   `<DATA>/.asset-center/attachments/**`，删除后断言文件消失。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ★ 测试数据准备（fixture）说明：
 *   - 实体一律经**真 HTTP** `POST /api/asset-center/entities` 建立（真库写入）。
 *   - 需要 `use_count` 的排序用例，用**直连同一份真 SQLite 的 UPDATE**做 fixture
 *     （链路口径里「使用次数」是 materialize 的计数器，本路不测 materialize；
 *     这里只造数据，被测控件本身仍是页面上的本地重排）。
 *   - 附件用例把 blob 字节先写到 `<DATA>/.asset-center/attachments/`，再经真 API
 *     建实体引用它（与服务端 `uploadBlob` 的落点同形）。
 *
 * 运行命令见本轮控件测试记录 r1（不入本仓）。
 */
import { expect, test, type Page, type Request, type Response } from "@playwright/test";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { isRunOwnedEntity } from "../helpers/runScopedCleanup";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const DATA_ROOT = requireEnvOrSkip("E2E_DATA_DIR", "无法定位真实资产中心 SQLite（拒绝猜测）");
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8841").replace(/\/+$/, "");
const ASSET_CENTER_ROOT = path.join(DATA_ROOT, ".asset-center");
const ASSET_CENTER_DB = path.join(ASSET_CENTER_ROOT, "meta", "asset-center.sqlite");
const ENTITIES_API_URL = `${GATEWAY_BASE}/api/asset-center/entities`;
const RUN_TOKEN = crypto.randomUUID().slice(0, 8);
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
}

interface AttachmentFixture {
  blobPath: string;
  byteSize: number;
  absPath: string;
}

interface EntityDbRow {
  id: string;
  type: string;
  name: string;
  description: string;
  use_count: number;
  deleted_at: number | null;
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

/**
 * 清理只删「本跑创建的实体」（名/描述含 `RUN_TOKEN`）。
 *
 * Why 不再全删：隔离根若被指到真实/复用目录，全删会清空整库。本文件夹具名一律带
 * `RUN_TOKEN`（如 `R1-add-${RUN_TOKEN}`），按 token 过滤后误删上限＝本跑自己造的实体。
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
      console.warn(`[R1] 网关读列表回 ${response.status}，跳过套件级清理`);
      return false;
    }
    return true;
  } catch (error) {
    console.warn(
      `[R1] 网关不可达，跳过套件级清理（纯判据用例不需要真栈）：${String(error)}`,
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
    `R1-FIXTURE ${RUN_TOKEN} ${attachmentId} ${"x".repeat(32)}`,
    "utf8",
  );
  fs.writeFileSync(absPath, bytes);
  return { blobPath, byteSize: bytes.length, absPath };
}

// ── 真 SQLite 读/写（跑测侧另起 node 进程；沿用 canvas-generation-chain 的既有读数手法）──

const DB_QUERY_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]%OPTS%);",
  "const row=db.prepare(process.argv[2]).get(...process.argv.slice(3));",
  "process.stdout.write(JSON.stringify(row ?? null));",
].join("");

const ENTITY_ROW_SQL =
  "SELECT id,type,name,description,use_count,deleted_at FROM entities WHERE id = ?";

function runDbQuery(options: string, entityId: string): string {
  return execFileSync(
    process.execPath,
    ["-e", DB_QUERY_SCRIPT.replace("%OPTS%", options), ASSET_CENTER_DB, ENTITY_ROW_SQL, entityId],
    { encoding: "utf8" },
  );
}

/** 读 `entities` 表的一行。WAL 库 + readOnly 连接失败是环境问题，不伪装成"行不存在"。 */
function queryEntityRow(entityId: string): EntityDbRow | null {
  if (!fs.existsSync(ASSET_CENTER_DB)) {
    throw new Error(`资产中心 SQLite 不存在：${ASSET_CENTER_DB}`);
  }
  let raw: string;
  try {
    raw = runDbQuery(",{readOnly:true}", entityId);
  } catch (readOnlyError) {
    try {
      raw = runDbQuery("", entityId);
    } catch (plainError) {
      throw new Error(
        `资产中心 SQLite 连接失败（readOnly 与普通连接都失败，不是"行不存在"）：` +
          `readOnly=${String(readOnlyError)}；plain=${String(plainError)}`,
      );
    }
  }
  return JSON.parse(raw) as EntityDbRow | null;
}

const DB_WRITE_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]);",
  "db.prepare(process.argv[2]).run(...process.argv.slice(3));",
  "db.close();",
].join("");

/** 排序用例的 fixture：只改 `use_count`（被测控件仍走页面本地重排）。 */
function setUseCountFixture(entityId: string, useCount: number): void {
  execFileSync(
    process.execPath,
    [
      "-e",
      DB_WRITE_SCRIPT,
      ASSET_CENTER_DB,
      "UPDATE entities SET use_count = ? WHERE id = ?",
      String(useCount),
      entityId,
    ],
    { encoding: "utf8" },
  );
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

function entityListRow(page: Page, entityId: string) {
  return page.locator(
    `[data-action-ui-id="asset-center-entity-list-row"][data-entity-id="${entityId}"]`,
  );
}

async function visibleCardIds(page: Page): Promise<string[]> {
  return page
    .locator('[data-action-ui-id="asset-center-entity-card"]')
    .evaluateAll((elements) =>
      elements.map((element) => element.getAttribute("data-entity-id") ?? ""),
    );
}

async function visibleRowIds(page: Page): Promise<string[]> {
  return page
    .locator('[data-action-ui-id="asset-center-entity-list-row"]')
    .evaluateAll((elements) =>
      elements.map((element) => element.getAttribute("data-entity-id") ?? ""),
    );
}

async function toggleCardSelection(page: Page, entityId: string): Promise<void> {
  await entityCard(page, entityId)
    .locator('[data-action-ui-id="asset-center-entity-card.select"]')
    .click();
}

async function openAddDialog(page: Page): Promise<void> {
  await page.getByTestId("asset-center-add-entity").click();
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("新建主体");
  await expect(page.getByTestId("asset-center-add-entity-name")).toBeVisible();
}

/** 读 ZIP 中央目录条目名（服务端用 Python zipfile 写，UTF-8 文件名）。 */
function readZipEntryNames(buffer: Buffer): string[] {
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
  const names: string[] = [];
  for (let index = 0; index < totalEntries; index += 1) {
    if (buffer.readUInt32LE(offset) !== 0x02014b50) {
      throw new Error(`ZIP 中央目录签名不对（offset=${offset}）`);
    }
    const nameLength = buffer.readUInt16LE(offset + 28);
    const extraLength = buffer.readUInt16LE(offset + 30);
    const commentLength = buffer.readUInt16LE(offset + 32);
    names.push(buffer.subarray(offset + 46, offset + 46 + nameLength).toString("utf8"));
    offset += 46 + nameLength + extraLength + commentLength;
  }
  return names;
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

test("【清理判据】isRunOwnedEntity：本跑名命中为真，非本跑名与空 token 为假", () => {
  // 本跑夹具命名（与下方各用例同形）→ 允许清理。
  expect(isRunOwnedEntity({ name: `R1-add-${RUN_TOKEN}` }, RUN_TOKEN)).toBe(true);
  // 历史跑次的同形夹具（token 不同）→ 一律不删。
  expect(isRunOwnedEntity({ name: "R1-add-1a2b3c4d" }, RUN_TOKEN)).toBe(false);
  // 空 token 是 `"".includes("")` 恒真值：必须关死，否则等于恢复「全删」。
  expect(isRunOwnedEntity({ name: `R1-add-${RUN_TOKEN}` }, "")).toBe(false);
  // 空白 token 视同空；描述命中同样算本跑。
  expect(isRunOwnedEntity({ name: `R1-add-${RUN_TOKEN}` }, "   ")).toBe(false);
  expect(
    isRunOwnedEntity({ name: "无关名", description: `R1 fixture ${RUN_TOKEN}` }, RUN_TOKEN),
  ).toBe(true);
});

// ═════════════════════════════════════════════════════════════════════════
// 15 个控件 —— 每个 test 一个控件（顺序＝派单表顺序；empty-create 放首位）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-empty-create：空库空态 → 去创建 → 新建对话框上屏", async ({
  page,
}) => {
  // 本用例要「库空」前提，不依赖文件内顺序。只清本跑实体：若清完仍有非本跑实体，
  // 说明隔离根被污染（`E2E_DATA_DIR` 指错/根被复用），响亮失败——绝不为凑前提删别人的数据。
  await deleteRunOwnedEntities();
  const remainingEntities = await listEntitiesViaApi();
  const foreignEntities = remainingEntities.filter(
    (entity) => !isRunOwnedEntity(entity, RUN_TOKEN),
  );
  expect(
    foreignEntities,
    `隔离根被污染：清理本跑实体后仍剩 ${foreignEntities.length} 条非本跑实体` +
      `（如「${foreignEntities[0]?.name ?? ""}」），空库前提不成立；` +
      "拒绝删除非本跑数据——请把 E2E_DATA_DIR 指到干净的隔离根",
  ).toHaveLength(0);
  expect(remainingEntities, "清理本跑实体后库仍非空（本跑实体未被删净）").toHaveLength(0);
  await bootAssets(page);

  // 第一跳：空态可观察（不是"没渲染出来"）——空态标题 + 去创建钮同时在场。
  await expect(page.getByText("还没有主体", { exact: true })).toBeVisible();
  const emptyCreate = page.getByTestId("asset-center-empty-create");
  await expect(emptyCreate).toBeVisible();

  // 末跳：点「去创建」→ 新建对话框上屏（`setAddOpen(true)` 的同一条 UI 后果）。
  await emptyCreate.click();
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("新建主体");
  await expect(page.getByTestId("asset-center-add-entity-name")).toBeVisible();
  await expect(page.getByTestId("asset-center-add-entity-submit")).toBeDisabled();
});

test("【入口·素材库】asset-center-add-entity：创建主体钮 → 新建对话框上屏", async ({ page }) => {
  await createEntityViaApi({
    type: "character",
    name: `R1-add-${RUN_TOKEN}`,
    description: "add-entity 入口 fixture",
  });
  await bootAssets(page);

  // 第一跳/末跳：工具栏钮可点，点后对话框标题与三个表单项都在。
  const addButton = page.getByTestId("asset-center-add-entity");
  await expect(addButton).toBeVisible();
  await addButton.click();
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("新建主体");
  await expect(page.getByTestId("asset-center-add-entity-type")).toBeVisible();
  await expect(page.getByTestId("asset-center-add-entity-name")).toBeVisible();
  await expect(page.getByTestId("asset-center-add-entity-description")).toBeVisible();
});

test("【入口·素材库】asset-center-add-entity-type：类型切换 → 描述必填提示 + canSubmit 闸", async ({
  page,
}) => {
  await bootAssets(page);
  await openAddDialog(page);
  const typeSelect = page.getByTestId("asset-center-add-entity-type");
  const nameInput = page.getByTestId("asset-center-add-entity-name");
  const submit = page.getByTestId("asset-center-add-entity-submit");

  // 默认 character：没有"描述必填"提示。
  await expect(typeSelect).toHaveValue("character");
  await expect(page.getByText("风格包必须填写描述", { exact: true })).toHaveCount(0);

  // 第一跳：切 scene → 值变化，仍无描述必填提示；填名后闸放行。
  await typeSelect.selectOption("scene");
  await expect(typeSelect).toHaveValue("scene");
  await expect(page.getByText("风格包必须填写描述", { exact: true })).toHaveCount(0);
  await nameInput.fill(`R1-type-${RUN_TOKEN}`);
  await expect(submit).toBeEnabled();

  // 末跳：切 style_pack → 提示上屏；同名空描述下闸再次关死（UI 可观察）。
  await typeSelect.selectOption("style_pack");
  await expect(typeSelect).toHaveValue("style_pack");
  await expect(page.getByText("风格包必须填写描述", { exact: true })).toBeVisible();
  await expect(submit).toBeDisabled();
});

test("【入口·素材库】asset-center-add-entity-name：名称输入 → 值上屏 + canSubmit 闸开合", async ({
  page,
}) => {
  await bootAssets(page);
  await openAddDialog(page);
  const nameInput = page.getByTestId("asset-center-add-entity-name");
  const submit = page.getByTestId("asset-center-add-entity-submit");

  // 第一跳：初值空 + 提交钮禁用。
  await expect(nameInput).toHaveValue("");
  await expect(submit).toBeDisabled();

  // 中间跳：输入即上屏；闸放行。
  await nameInput.fill(`R1-name-${RUN_TOKEN}`);
  await expect(nameInput).toHaveValue(`R1-name-${RUN_TOKEN}`);
  await expect(submit).toBeEnabled();

  // 末跳：清空 → 闸重新关死（证明闸吃的是这一格的值，不是别的状态）。
  await nameInput.fill("");
  await expect(nameInput).toHaveValue("");
  await expect(submit).toBeDisabled();
});

test("【入口·素材库】asset-center-add-entity-description：描述输入 → 值上屏 + style_pack 必填闸", async ({
  page,
}) => {
  await bootAssets(page);
  await openAddDialog(page);
  const typeSelect = page.getByTestId("asset-center-add-entity-type");
  const nameInput = page.getByTestId("asset-center-add-entity-name");
  const description = page.getByTestId("asset-center-add-entity-description");
  const submit = page.getByTestId("asset-center-add-entity-submit");

  // 前置：style_pack + 名称已填、描述空 ⇒ 闸关。
  await typeSelect.selectOption("style_pack");
  await nameInput.fill(`R1-desc-${RUN_TOKEN}`);
  await expect(description).toHaveValue("");
  await expect(submit).toBeDisabled();

  // 第一跳/末跳：描述输入上屏，闸放行（这一格参与 `canSubmitEntityForm`）。
  const descriptionText = `R1 描述 ${RUN_TOKEN}：用于风格包必填闸`;
  await description.fill(descriptionText);
  await expect(description).toHaveValue(descriptionText);
  await expect(submit).toBeEnabled();
});

test("【入口·素材库】asset-center-add-entity-submit：填表提交 → POST 201 → 写库 → 关框/notice → 列表重拉", async ({
  page,
}) => {
  const entityName = `R1-submit-${RUN_TOKEN}`;
  const descriptionText = `R1 提交链 ${RUN_TOKEN}`;
  await bootAssets(page);
  await openAddDialog(page);

  // 第一跳：类型/名称/描述三格都从 **UI** 填（不是塞 API）。
  await page.getByTestId("asset-center-add-entity-type").selectOption("scene");
  await page.getByTestId("asset-center-add-entity-name").fill(entityName);
  await page.getByTestId("asset-center-add-entity-description").fill(descriptionText);
  await expect(page.getByTestId("asset-center-add-entity-submit")).toBeEnabled();

  // 请求身份匹配：POST 体与「重拉列表且回体含本次新名」两件事分别等。
  const postResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/api/asset-center/entities"),
  );
  const reloadedListPromise = page.waitForResponse(async (response) => {
    if (!isEntitiesGet(response)) return false;
    const body = (await response.json().catch(() => null)) as {
      entities?: { name?: string }[];
    } | null;
    return Array.isArray(body?.entities) && body.entities.some((item) => item.name === entityName);
  });

  await page.getByTestId("asset-center-add-entity-submit").click();

  // 第二跳：请求体逐字。
  const postResponse = await postResponsePromise;
  expect(postResponse.status()).toBe(201);
  const postBody = (await postResponse.json()) as { entity?: CreatedEntity };
  expect(postBody.entity?.type).toBe("scene");
  expect(postBody.entity?.name).toBe(entityName);
  expect(postBody.entity?.description).toBe(descriptionText);
  const entityId = postBody.entity?.id ?? "";
  expect(entityId).not.toBe("");

  // 第三跳：真 SQLite 里这一行（entities 主键）。
  await expect
    .poll(() => queryEntityRow(entityId)?.name ?? null, { timeout: 15_000 })
    .toBe(entityName);
  const dbRow = queryEntityRow(entityId);
  expect(dbRow?.type).toBe("scene");
  expect(dbRow?.description).toBe(descriptionText);
  expect(dbRow?.deleted_at).toBeNull();

  // 第四跳：对话框关 + notice 上屏（UI 稳定态）。
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-notice")).toContainText(`主体「${entityName}」创建成功`);

  // 末跳：reload() 的 GET 回体含新实体 ⇒ 卡片按 id 上屏。
  await reloadedListPromise;
  await expect(entityCard(page, entityId)).toBeVisible();
});

test("【入口·素材库】assets-creative-type-${chip}：点创作类型 chip → GET?type= → 真库 → 列表按类型刷新", async ({
  page,
}) => {
  const character = await createEntityViaApi({
    type: "character",
    name: `R1-filter-char-${RUN_TOKEN}`,
    description: "filter fixture",
  });
  const scene = await createEntityViaApi({
    type: "scene",
    name: `R1-filter-scene-${RUN_TOKEN}`,
    description: "filter fixture",
  });
  await bootAssets(page);
  await expect(entityCard(page, character.id)).toBeVisible();
  await expect(entityCard(page, scene.id)).toBeVisible();

  // 第一跳：点 chip 前先挂响应等待（谓词带 type=scene 本次身份）。
  const filteredResponse = page.waitForResponse(
    (response) =>
      isEntitiesGet(response) &&
      new URL(response.url()).searchParams.get("type") === "scene",
  );
  // ★ 2026-10-30 v3：类型筛选从面板内部行搬到「创作资产」顶部 chip。
  await page.getByTestId("assets-creative-type-scene").click();

  // 第二跳：回执体只含 scene 类，且含库里的 scene 行。
  const filtered = await filteredResponse;
  expect(filtered.status()).toBe(200);
  const filteredBody = (await filtered.json()) as { entities?: { id: string; type: string }[] };
  expect(filteredBody.entities?.every((item) => item.type === "scene")).toBe(true);
  expect(filteredBody.entities?.some((item) => item.id === scene.id)).toBe(true);
  expect(filteredBody.entities?.some((item) => item.id === character.id)).toBe(false);

  // 第三跳：UI 按类型刷新（scene 卡在、character 卡不在）。
  await expect(entityCard(page, scene.id)).toBeVisible();
  await expect(entityCard(page, character.id)).toHaveCount(0);
  await expect(page.getByTestId("assets-creative-type-scene")).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  // 末跳：回「所有类型」→ 真库重拉后两张卡都在（证明前一跳不是把列表清空）。
  const allResponse = page.waitForResponse(
    (response) =>
      isEntitiesGet(response) && new URL(response.url()).searchParams.get("type") === null,
  );
  await page.getByTestId("assets-creative-type-all").click();
  await allResponse;
  await expect(entityCard(page, character.id)).toBeVisible();
  await expect(entityCard(page, scene.id)).toBeVisible();
});

test("【入口·素材库】asset-center-search：输入检索词 → GET?q= → 真库 → 列表按词刷新", async ({
  page,
}) => {
  const alphaToken = `R1SRCH${RUN_TOKEN}A`;
  const betaToken = `R1SRCH${RUN_TOKEN}B`;
  const alpha = await createEntityViaApi({
    type: "character",
    name: `alpha-${alphaToken}`,
    description: "search fixture alpha",
  });
  const beta = await createEntityViaApi({
    type: "scene",
    name: `beta-${betaToken}`,
    description: "search fixture beta",
  });
  await bootAssets(page);
  await expect(entityCard(page, alpha.id)).toBeVisible();
  await expect(entityCard(page, beta.id)).toBeVisible();

  // 第一跳：输入 alpha 的 token（等响应，谓词带本次 q）。
  const searchResponse = page.waitForResponse(
    (response) =>
      isEntitiesGet(response) &&
      new URL(response.url()).searchParams.get("q") === alphaToken,
  );
  await page.getByTestId("asset-center-search").fill(alphaToken);

  // 第二跳：回执体只含 alpha（真库 LIKE）。
  const searched = await searchResponse;
  expect(searched.status()).toBe(200);
  const searchedBody = (await searched.json()) as { entities?: { id: string }[] };
  expect(searchedBody.entities?.some((item) => item.id === alpha.id)).toBe(true);
  expect(searchedBody.entities?.some((item) => item.id === beta.id)).toBe(false);

  // 第三跳：UI 列表刷新。
  await expect(entityCard(page, alpha.id)).toBeVisible();
  await expect(entityCard(page, beta.id)).toHaveCount(0);
  await expect(page.getByTestId("asset-center-search")).toHaveValue(alphaToken);

  // 末跳：清空检索词 → 真库重拉，两张卡都回来。
  const clearedResponse = page.waitForResponse(
    (response) =>
      isEntitiesGet(response) && new URL(response.url()).searchParams.get("q") === null,
  );
  await page.getByTestId("asset-center-search").fill("");
  await clearedResponse;
  await expect(entityCard(page, alpha.id)).toBeVisible();
  await expect(entityCard(page, beta.id)).toBeVisible();
});

test("【入口·素材库】asset-center-sort：排序触发器 → 菜单上屏（两档都在）", async ({ page }) => {
  await createEntityViaApi({
    type: "character",
    name: `R1-sort-trigger-${RUN_TOKEN}`,
    description: "sort trigger fixture",
  });
  await bootAssets(page);

  // 第一跳：触发器可点（可访问名带当前档）。
  const trigger = page.getByTestId("asset-center-sort");
  await expect(trigger).toBeVisible();
  await expect(trigger).toHaveAttribute("aria-label", /排序依据/);

  // 末跳：菜单展开，两档菜单项都在（UI 稳定态）。
  await trigger.click();
  await expect(page.getByTestId("asset-center-sort-updated_at")).toBeVisible();
  await expect(page.getByTestId("asset-center-sort-use_count")).toBeVisible();
  await expect(page.getByTestId("asset-center-sort-updated_at")).toContainText("最近更新");
  await expect(page.getByTestId("asset-center-sort-use_count")).toContainText("使用次数");
});

test("【入口·素材库】asset-center-sort-${mode}：切「使用次数」→ 本地重排（不发请求）→ 切回原序", async ({
  page,
}) => {
  // fixture：A 使用次数 5、B 使用次数 0；A 先建（updated_at 更旧）⇒ 服务端默认序 B 在前。
  const entityA = await createEntityViaApi({
    type: "character",
    name: `R1-sortmode-A-${RUN_TOKEN}`,
    description: "sort fixture A",
  });
  const entityB = await createEntityViaApi({
    type: "character",
    name: `R1-sortmode-B-${RUN_TOKEN}`,
    description: "sort fixture B",
  });
  setUseCountFixture(entityA.id, 5);
  setUseCountFixture(entityB.id, 0);

  let entitiesGetCount = 0;
  page.on("request", (request) => {
    if (isEntitiesGetRequest(request)) entitiesGetCount += 1;
  });
  await bootAssets(page);

  const orderOf = (ids: string[]): number[] => [
    ids.indexOf(entityA.id),
    ids.indexOf(entityB.id),
  ];
  // 第一跳：默认「最近更新」＝服务端次序（B 比 A 新 ⇒ B 在前）。
  await expect.poll(async () => orderOf(await visibleCardIds(page))).toEqual([1, 0]);
  const requestsBeforeSort = entitiesGetCount;

  // 第二跳：切「使用次数」→ 触发器可见文本翻档。
  await page.getByTestId("asset-center-sort").click();
  await page.getByTestId("asset-center-sort-use_count").click();
  await expect(page.getByTestId("asset-center-sort")).toContainText("使用次数");
  // 等收起动画结束（Content 有 data-[state=closed]:animate-out；关闭中的浮层会
  // 吞掉下一次触发器点击——首跑实测 120s 卡在下一行 click）。等的是 DOM 卸载，不是 sleep。
  await expect(page.getByTestId("asset-center-sort-use_count")).toHaveCount(0);

  // 第三跳：本地重排生效（A use_count=5 在前）。
  await expect.poll(async () => orderOf(await visibleCardIds(page))).toEqual([0, 1]);

  // 末跳：切回「最近更新」→ 回服务端次序；且两次切换**一次列表 GET 都没发**。
  await page.getByTestId("asset-center-sort").click();
  await expect(page.getByTestId("asset-center-sort-updated_at")).toBeVisible();
  await page.getByTestId("asset-center-sort-updated_at").click();
  await expect(page.getByTestId("asset-center-sort")).toContainText("最近更新");
  await expect.poll(async () => orderOf(await visibleCardIds(page))).toEqual([1, 0]);
  expect(entitiesGetCount).toBe(requestsBeforeSort);
});

test("【入口·素材库】asset-center-toolbar-view-list：切列表视图 → 列表容器上屏（网格消失）", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R1-view-list-${RUN_TOKEN}`,
    description: "view fixture",
  });
  await bootAssets(page);

  // 第一跳：默认网格；列表按钮 aria-pressed=false。
  await expect(page.getByTestId("asset-center-grid")).toBeVisible();
  await expect(page.getByTestId("asset-center-toolbar-view-list")).toHaveAttribute(
    "aria-pressed",
    "false",
  );

  // 末跳：点列表 → 列表容器在、网格不在、按钮选中；行里是同一批数据的本实体。
  await page.getByTestId("asset-center-toolbar-view-list").click();
  await expect(page.getByTestId("asset-center-list")).toBeVisible();
  await expect(page.getByTestId("asset-center-grid")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-toolbar-view-list")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(entityListRow(page, entity.id)).toBeVisible();
  expect(await visibleRowIds(page)).toContain(entity.id);
});

test("【入口·素材库】asset-center-toolbar-view-grid：从列表切回网格（互斥上屏）", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R1-view-grid-${RUN_TOKEN}`,
    description: "view fixture",
  });
  await bootAssets(page);

  // 前置：先切到列表，确保这一跳不是"默认就绿"。
  await page.getByTestId("asset-center-toolbar-view-list").click();
  await expect(page.getByTestId("asset-center-list")).toBeVisible();

  // 第一跳/末跳：点网格 → 网格容器在、列表不在、按钮选中、卡片是本实体。
  await page.getByTestId("asset-center-toolbar-view-grid").click();
  await expect(page.getByTestId("asset-center-grid")).toBeVisible();
  await expect(page.getByTestId("asset-center-list")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-toolbar-view-grid")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(entityCard(page, entity.id)).toBeVisible();
});

test("【入口·素材库】asset-center-batch-clear：勾选两卡 → 批量条上屏 → 取消选择 → 清空", async ({
  page,
}) => {
  const first = await createEntityViaApi({
    type: "character",
    name: `R1-clearbatch-A-${RUN_TOKEN}`,
    description: "batch clear fixture",
  });
  const second = await createEntityViaApi({
    type: "character",
    name: `R1-clearbatch-B-${RUN_TOKEN}`,
    description: "batch clear fixture",
  });
  await bootAssets(page);

  // 第一跳：两卡勾选 → 选中态 + 批量条（已选 2 项）。
  await toggleCardSelection(page, first.id);
  await toggleCardSelection(page, second.id);
  await expect(page.getByTestId("asset-center-batch-action-bar")).toBeVisible();
  await expect(page.getByTestId("asset-center-batch-action-bar")).toContainText("已选择 2 项");
  await expect(
    entityCard(page, first.id).locator('[data-action-ui-id="asset-center-entity-card.select"]'),
  ).toHaveAttribute("aria-checked", "true");

  // 末跳：点「取消选择」→ 批量条消失、两卡回未选（UI 稳定态）。
  await page.getByTestId("asset-center-batch-clear").click();
  await expect(page.getByTestId("asset-center-batch-action-bar")).toHaveCount(0);
  await expect(
    entityCard(page, first.id).locator('[data-action-ui-id="asset-center-entity-card.select"]'),
  ).toHaveAttribute("aria-checked", "false");
  await expect(
    entityCard(page, second.id).locator('[data-action-ui-id="asset-center-entity-card.select"]'),
  ).toHaveAttribute("aria-checked", "false");
});

test("【入口·素材库】asset-center-batch-delete：勾选两条 → 串行 DELETE → 软删写库 + blob 删除 + 列表重拉", async ({
  page,
}) => {
  // fixture：两条带真实 blob 的实体（让末跳同时可观察"写库"与"删盘"）。
  const blobA = writeBlobFixture(`r1-batch-delete-${RUN_TOKEN}-a.png`);
  const blobB = writeBlobFixture(`r1-batch-delete-${RUN_TOKEN}-b.png`);
  const first = await createEntityViaApi({
    type: "character",
    name: `R1-batchdel-A-${RUN_TOKEN}`,
    description: "batch delete fixture",
    attachments: [
      {
        blobPath: blobA.blobPath,
        kind: "image",
        originalFilename: path.basename(blobA.absPath),
        byteSize: blobA.byteSize,
      },
    ],
  });
  const second = await createEntityViaApi({
    type: "scene",
    name: `R1-batchdel-B-${RUN_TOKEN}`,
    description: "batch delete fixture",
    attachments: [
      {
        blobPath: blobB.blobPath,
        kind: "image",
        originalFilename: path.basename(blobB.absPath),
        byteSize: blobB.byteSize,
      },
    ],
  });
  await bootAssets(page);
  await toggleCardSelection(page, first.id);
  await toggleCardSelection(page, second.id);
  await expect(page.getByTestId("asset-center-batch-action-bar")).toContainText("已选择 2 项");

  // 第一/二跳：逐条串行 DELETE（谓词带本次实体 id；顺序＝勾选顺序）。
  const firstDelete = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      response.url().includes(encodeURIComponent(first.id)),
  );
  const secondDelete = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      response.url().includes(encodeURIComponent(second.id)),
  );
  await page.getByTestId("asset-center-batch-delete").click();
  await expect(page.getByText(/删了就不能恢复/)).toBeVisible();
  // P-15（2026-10-18）：批量删除先弹活确认，点确认才逐条 DELETE。
  await page.getByTestId("asset-center-batch-delete-confirm").click();

  // 第三跳：两条回执都是 200，且 blob 各删一条（trashedBlobs=1）。
  const firstDeleteResponse = await firstDelete;
  const secondDeleteResponse = await secondDelete;
  expect(firstDeleteResponse.status()).toBe(200);
  expect(secondDeleteResponse.status()).toBe(200);
  const firstDeleteBody = (await firstDeleteResponse.json()) as { trashedBlobs?: number };
  const secondDeleteBody = (await secondDeleteResponse.json()) as { trashedBlobs?: number };
  expect(firstDeleteBody.trashedBlobs).toBe(1);
  expect(secondDeleteBody.trashedBlobs).toBe(1);

  // 第四跳：真 SQLite 两行 deleted_at 非空（软删）。
  await expect
    .poll(() => queryEntityRow(first.id)?.deleted_at ?? null, { timeout: 15_000 })
    .not.toBeNull();
  await expect
    .poll(() => queryEntityRow(second.id)?.deleted_at ?? null, { timeout: 15_000 })
    .not.toBeNull();

  // 第五跳：真磁盘两个 blob 文件消失；列表重拉后批量条消失、两卡不在。
  await expect.poll(() => fs.existsSync(blobA.absPath), { timeout: 15_000 }).toBe(false);
  await expect.poll(() => fs.existsSync(blobB.absPath), { timeout: 15_000 }).toBe(false);
  await expect(page.getByTestId("asset-center-batch-action-bar")).toHaveCount(0);
  await expect(entityCard(page, first.id)).toHaveCount(0);
  await expect(entityCard(page, second.id)).toHaveCount(0);
});

test("【入口·素材库】asset-center-batch-export：勾选两条 → GET ids= → 服务端组 ZIP → 盘上工件可回读", async ({
  page,
}) => {
  // fixture：两条带真实 blob 的实体（导出要求"有可导出附件"）。
  const blobA = writeBlobFixture(`r1-batch-export-${RUN_TOKEN}-a.png`);
  const blobB = writeBlobFixture(`r1-batch-export-${RUN_TOKEN}-b.png`);
  const nameA = `R1-batchexport-A-${RUN_TOKEN}`;
  const nameB = `R1-batchexport-B-${RUN_TOKEN}`;
  const first = await createEntityViaApi({
    type: "character",
    name: nameA,
    description: "batch export fixture",
    attachments: [
      {
        blobPath: blobA.blobPath,
        kind: "image",
        originalFilename: path.basename(blobA.absPath),
        byteSize: blobA.byteSize,
      },
    ],
  });
  const second = await createEntityViaApi({
    type: "scene",
    name: nameB,
    description: "batch export fixture",
    attachments: [
      {
        blobPath: blobB.blobPath,
        kind: "image",
        originalFilename: path.basename(blobB.absPath),
        byteSize: blobB.byteSize,
      },
    ],
  });
  await bootAssets(page);
  await toggleCardSelection(page, first.id);
  await toggleCardSelection(page, second.id);
  await expect(page.getByTestId("asset-center-batch-action-bar")).toContainText("已选择 2 项");

  // 第一跳：下载请求（一次 GET，ids 为勾选顺序的逗号串）。
  const exportRequestPromise = page.waitForRequest(
    (request) =>
      request.method() === "GET" &&
      new URL(request.url()).pathname.endsWith("/api/asset-center/entities-export"),
  );
  const downloadPromise = page.waitForEvent("download");
  await page.getByTestId("asset-center-batch-export").click();

  const exportRequest = await exportRequestPromise;
  expect(new URL(exportRequest.url()).searchParams.get("ids")).toBe(`${first.id},${second.id}`);

  // 第二跳：浏览器收到下载（建议文件名来自服务端 Content-Disposition）。
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("asset-export-2.zip");

  // 末跳：ZIP 工件落盘可回读；中央目录逐字含两个实体内层包。
  const artifactDir = makeArtifactDir("r1-batch-export-");
  const artifactPath = path.join(artifactDir, download.suggestedFilename());
  await download.saveAs(artifactPath);
  const bytes = fs.readFileSync(artifactPath);
  expect(bytes.length).toBeGreaterThan(0);
  expect(bytes.subarray(0, 2).toString("latin1")).toBe("PK");
  expect(readZipEntryNames(bytes).sort()).toEqual(
    [`${nameA}-v1.zip`, `${nameB}-v1.zip`].sort(),
  );

  // 收梢：UI 稳定（不弹错误 notice，选中态保留——导出只读不改选择）。
  await expect(page.getByTestId("asset-center-notice")).toHaveCount(0);
  await expect(page.getByTestId("asset-center-batch-action-bar")).toContainText("已选择 2 项");

  console.log(`[R1 evidence] batch-export artifact: ${artifactPath} (${bytes.length} B)`);
});
