/**
 * 控件全量测试 · R11 路：素材库 · 建议 / 资产面 / 项目资产锚定（15 个控件）
 *
 * ## 本文件覆盖的控件与链路坐标（来源两族报告实读行号）
 *
 * | 控件 id | 步数 | 末跳类型 | 坐标来源 |
 * |---|---|---|---|
 * | `asset-center-suggestion-approve` | 4 | **写库**（entities INSERT ＋ suggestion approved）＋UI 重拉 | 素材库族链路勘测（2026-10-17，不入本仓）§2 |
 * | `asset-center-suggestion-reject` | 4 | **写库**（suggestions.status rejected）＋UI 重拉 | 同上 |
 * | `asset-center-suggestion-row` | 0 | 渲染件（建议行：名称/类型/描述） | 同上 |
 * | `asset-center-suggestions-error` | 0 | 渲染件（失败档才出现） | 同上 |
 * | `asset-center-suggestions-toggle` | 1 | UI（展开/收起） | 同上 |
 * | `asset-center-suggestions` | 0 | 渲染件（建议面板容器） | 同上 |
 * | `asset-mention-list.search` | 4 | UI 状态（真 GET → 真扫 `.stardust/project-assets` → 候选上屏） | 同上 |
 * | `asset-mention-list` | 0 | 渲染件（候选列表容器） | 同上 |
 * | `asset-mention-row-${index}` | 0 | 渲染件（候选行） | 同上 |
 * | `asset-surface.panel` | 0 | 渲染件（资产面根） | 模型偏好杂项族链路勘测（2026-10-17，不入本仓）§3 |
 * | `missing-locate` | 5/6 | **写库**（assets 行改绑；区外另写盘） | 两族报告同上 |
 * | `missing-merge` | 4/6 | **写库**（missing 行接管候选身份、候选行删除） | 同上 |
 * | `missing-remove` | 4/6 | **写库**（assets 行硬删） | 同上 |
 * | `asset-center-materialize` | 0 | 渲染件（「加入创作页」子对话框容器） | 素材库族链路勘测（2026-10-17，不入本仓）§2 |
 * | `asset-surface-reconcile` | 6 | **写库**（库内行变更）＋结果对象上屏 | 模型偏好杂项族链路勘测（2026-10-17，不入本仓）§3 |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口由跑测命令给。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   `waitForResponse` 谓词一律带**本次请求身份**（新 id／查询词／路径）。
 * - 真库/盘：资产中心 SQLite 实读 `<DATA>/.asset-center/meta/asset-center.sqlite`；
 *   工作区索引库实读 `<WS>/.stardust/index.sqlite`；`<WS>/fixtures/r11/**` 与
 *   `<WS>/.stardust/project-assets/**` 是真盘文件。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ★ 缺件 fixture 的造法（真数据，不 mock 服务）：
 *   资产面的缺件三件只有在行 `status === "missing"`（或挂着 candidate）时可达。watcher 对
 *   **监听启动后**的删除会在 5.5s 宽限后硬删行，直接"删盘等对账"会与这个定时器赛跑。因此
 *   本文件用**产品自己的对账**把行翻成 missing：
 *   1. 往 `<WS>/fixtures/r11/` 写一个真文件（watcher 真入册，或对账 phase3 入册）；
 *   2. 向真 SQLite 播一条"早先索引过、但盘上已不存在"的 active 行（NULL dev/inode ⇒
 *      phase2 不会把它当改名重绑）；
 *   3. 调 `POST /api/assets/reconcile` —— **phase4 真把行标 missing**，并按
 *      `quick_hash + size` 给候选（merge 用例）／不给候选（locate/remove 用例）。
 *   这中间每一跳都是产品代码，夹具只提供"库里本来有这行"的初始状态。
 *   ※ 对账的比率闸（missing/active > 0.5 整轮中止）要求 active 行至少是 missing 的两倍：
 *   每个 no-candidate 用例都先建 2 条真文件做压舱行（真 watcher 入册）。
 *
 * 运行命令见本轮控件测试记录 r11（不入本仓）。
 */
import { expect, test, type Page, type Response } from "@playwright/test";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { isRunOwnedEntity } from "../helpers/runScopedCleanup";
import { anyEnvMissing, requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "R11 拒绝猜测路径（会读到用户真实工作区）");
}

const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const DATA_ROOT = requireEnv("E2E_DATA_DIR");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8872").replace(/\/+$/, "");

const ASSET_CENTER_DB = path.join(DATA_ROOT, ".asset-center", "meta", "asset-center.sqlite");
const VAULT_DB = path.join(WORKSPACE_DIR, ".stardust", "index.sqlite");
const FIXTURE_DIR = path.join(WORKSPACE_DIR, "fixtures", "r11");
const IGNORED_FIXTURE_DIR = path.join(WORKSPACE_DIR, "build", "r11");
const MENTION_DIR = path.join(WORKSPACE_DIR, ".stardust", "project-assets");
const EXTERNAL_SOURCE_DIR = path.join(ISOLATION_ROOT, "ext-src");

const SUGGESTIONS_API_URL = `${GATEWAY_BASE}/api/asset-center/suggestions`;
const ENTITIES_API_URL = `${GATEWAY_BASE}/api/asset-center/entities`;
const RECONCILE_API_URL = `${GATEWAY_BASE}/api/assets/reconcile`;

const RUN_TOKEN = crypto.randomUUID().replace(/-/g, "").slice(0, 8);
const MENTION_TOKEN = `r11mention${RUN_TOKEN}`;
const MENTION_FILE_A = `a-${MENTION_TOKEN}.md`;
const MENTION_FILE_B = `b-${MENTION_TOKEN}.md`;

test.setTimeout(120_000);

/** 隔离硬判据：任一真实数据根越界 ⇒ 当场抛（不写用户真实工作区）。 */
function assertUnderIsolationRoot(label: string, target: string): void {
  const relative = path.relative(path.resolve(ISOLATION_ROOT), path.resolve(target));
  if (relative.startsWith("..") || path.isAbsolute(relative)) {
    throw new Error(
      `${label} 不在隔离根下（拒绝运行）：target=${target} isolationRoot=${ISOLATION_ROOT}`,
    );
  }
}
if (!anyEnvMissing(["E2E_DATA_DIR", "E2E_CANVAS_JSON", "E2E_ISOLATION_ROOT"])) {
  assertUnderIsolationRoot("E2E_DATA_DIR", DATA_ROOT);
  assertUnderIsolationRoot("E2E_CANVAS_JSON", CANVAS_JSON);
  assertUnderIsolationRoot("workspace", WORKSPACE_DIR);
}

// ── 形状 ─────────────────────────────────────────────────────────────────

interface SuggestionRow {
  id: string;
  suggested: Record<string, unknown>;
  source: string;
  status?: string;
  createdAt?: number;
  resolvedAt?: number | null;
  resolvedEntityId?: string | null;
}

interface ApproveResult {
  entity: { id: string; type: string; name: string; description: string };
  suggestion: SuggestionRow;
}

interface SuggestionDbRow {
  id: string;
  suggested_json: string;
  source: string;
  status: string;
  resolved_at: number | null;
  resolved_entity_id: string | null;
}

interface EntityDbRow {
  id: string;
  type: string;
  name: string;
  description: string;
  deleted_at: number | null;
}

interface VaultRow {
  id: string;
  path: string;
  status: string;
  size: number;
  quick_hash: string | null;
  name: string;
  candidate_asset_id: string | null;
  candidate_path: string | null;
}

interface AssetInfoRow {
  id: string;
  path: string;
  name?: string;
  fileSize?: number | null;
  status?: string;
  candidate?: { asset_id: string; path: string };
}

interface MentionItem {
  name: string;
  path: string;
  kind: string;
  score?: number;
  mtimeMs?: number;
}

// ── 真 SQLite 读/写（跑测侧另起 node 进程；沿用 R1/R5 的既有读数手法）──

function runNodeSqlite(script: string, args: string[]): string {
  return execFileSync(process.execPath, ["-e", script, ...args], {
    encoding: "utf8",
    maxBuffer: 32 * 1024 * 1024,
  });
}

const DB_QUERY_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]);",
  "db.exec('PRAGMA busy_timeout=5000');",
  "const args=process.argv.slice(3).map((v)=>v==='__R11_SQL_NULL__'?null:v);",
  "const rows=db.prepare(process.argv[2]).all(...args);",
  "process.stdout.write(JSON.stringify(rows));",
  "db.close();",
].join("");

const DB_RUN_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]);",
  "db.exec('PRAGMA busy_timeout=5000');",
  "const args=process.argv.slice(3).map((v)=>v==='__R11_SQL_NULL__'?null:v);",
  "db.prepare(process.argv[2]).run(...args);",
  "db.close();",
].join("");

/** argv 传不了真正的 NULL：用哨兵串在 node 侧翻回 null（否则 `""` 会撞 FK/NOT NULL）。 */
const SQL_NULL = "__R11_SQL_NULL__";

function toSqlArgs(params: readonly (string | number | null)[]): string[] {
  return params.map((value) => (value === null ? SQL_NULL : String(value)));
}

function queryDb<T>(
  dbPath: string,
  statement: string,
  params: readonly (string | number | null)[] = [],
): T[] {
  if (!fs.existsSync(dbPath)) {
    throw new Error(`SQLite 不存在：${dbPath}`);
  }
  const raw = runNodeSqlite(DB_QUERY_SCRIPT, [dbPath, statement, ...toSqlArgs(params)]);
  return JSON.parse(raw) as T[];
}

function runDb(
  dbPath: string,
  statement: string,
  params: readonly (string | number | null)[] = [],
): void {
  runNodeSqlite(DB_RUN_SCRIPT, [dbPath, statement, ...toSqlArgs(params)]);
}

function querySuggestionRow(suggestionId: string): SuggestionDbRow | null {
  const rows = queryDb<SuggestionDbRow>(
    ASSET_CENTER_DB,
    "SELECT id,suggested_json,source,status,resolved_at,resolved_entity_id FROM entity_suggestions WHERE id = ?",
    [suggestionId],
  );
  return rows[0] ?? null;
}

function queryEntityRow(entityId: string): EntityDbRow | null {
  const rows = queryDb<EntityDbRow>(
    ASSET_CENTER_DB,
    "SELECT id,type,name,description,deleted_at FROM entities WHERE id = ?",
    [entityId],
  );
  return rows[0] ?? null;
}

function queryVaultRowById(assetId: string): VaultRow | null {
  const rows = queryDb<VaultRow>(
    VAULT_DB,
    "SELECT id,path,status,size,quick_hash,name,candidate_asset_id,candidate_path FROM assets WHERE id = ?",
    [assetId],
  );
  return rows[0] ?? null;
}

function queryVaultRowByPath(relPath: string): VaultRow | null {
  const rows = queryDb<VaultRow>(
    VAULT_DB,
    "SELECT id,path,status,size,quick_hash,name,candidate_asset_id,candidate_path FROM assets WHERE path = ?",
    [relPath],
  );
  return rows[0] ?? null;
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function createSuggestionViaApi(input: {
  suggested: Record<string, unknown>;
  source?: "chat" | "batch_ai_onboarding";
}): Promise<SuggestionRow> {
  const response = await fetch(SUGGESTIONS_API_URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ source: "chat", ...input }),
  });
  const text = await response.text();
  expect(response.status, `POST suggestions 失败：${text}`).toBe(201);
  const payload = JSON.parse(text) as { suggestion?: SuggestionRow };
  if (payload.suggestion === undefined || payload.suggestion.id === "") {
    throw new Error(`POST suggestions 回体缺 suggestion.id：${text}`);
  }
  return payload.suggestion;
}

async function listPendingSuggestionsViaApi(): Promise<SuggestionRow[]> {
  const response = await fetch(SUGGESTIONS_API_URL);
  const text = await response.text();
  expect(response.status, `GET suggestions 失败：${text}`).toBe(200);
  const payload = JSON.parse(text) as { suggestions?: SuggestionRow[] };
  return payload.suggestions ?? [];
}

async function listEntitiesViaApi(): Promise<
  { id: string; name: string; description?: string }[]
> {
  const response = await fetch(ENTITIES_API_URL);
  const text = await response.text();
  expect(response.status, `GET entities 失败：${text}`).toBe(200);
  const payload = JSON.parse(text) as {
    entities?: { id: string; name: string; description?: string }[];
  };
  return payload.entities ?? [];
}

async function createEntityViaApi(input: {
  type: string;
  name: string;
  description?: string;
}): Promise<{ id: string; name: string }> {
  const response = await fetch(ENTITIES_API_URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  const text = await response.text();
  expect(response.status, `POST entities 失败：${text}`).toBe(201);
  return (JSON.parse(text) as { entity: { id: string; name: string } }).entity;
}

/**
 * 清理只删「本跑创建的实体」（名/描述含 `RUN_TOKEN`）。
 *
 * Why 不再全删：隔离根若被指到真实/复用目录，全删会清空整库。本文件夹具名一律是
 * `R11 ${RUN_TOKEN} ...`，按 token 过滤后误删上限＝本跑自己造的实体。
 * Why 循环内 DELETE：网关无批量删口；实体数＝本文件用例数（≤15），量级固定。
 */
async function deleteRunOwnedEntitiesViaApi(): Promise<void> {
  for (const entity of await listEntitiesViaApi()) {
    if (!isRunOwnedEntity(entity, RUN_TOKEN)) continue;
    await fetch(`${ENTITIES_API_URL}/${encodeURIComponent(entity.id)}`, { method: "DELETE" });
  }
}

/** 首次写口建库（读口 require_write=false 不会建库）：建一条再删掉。 */
async function ensureAssetCenterDb(): Promise<void> {
  if (fs.existsSync(ASSET_CENTER_DB)) return;
  const bootstrap = await createEntityViaApi({
    type: "custom",
    name: `R11 ${RUN_TOKEN} bootstrap`,
    description: "R11 fixture bootstrap",
  });
  await fetch(`${ENTITIES_API_URL}/${encodeURIComponent(bootstrap.id)}`, { method: "DELETE" });
}

/**
 * 清掉本文件造过的建议（真 SQLite 直删；本隔离根内只服务测试夹具）。
 * 建议没有删除 API（产品语义：agent 建、用户采纳/忽略），夹具清理只能直连库。
 */
function clearSuggestionFixtures(): void {
  runDb(ASSET_CENTER_DB, "DELETE FROM entity_suggestions", []);
}

/** 清掉 fixtures/r11 与 build/r11 下的工作区行（watcher 不感知 DB 删除；文件留着供对账入册）。 */
function clearVaultFixtures(): void {
  runDb(
    VAULT_DB,
    "DELETE FROM assets WHERE path LIKE ? OR path LIKE ? OR id LIKE ?",
    ["fixtures/r11/%", "build/r11/%", "r11-%"],
  );
}

function writeWorkspaceFile(absolutePath: string, content: string): void {
  fs.mkdirSync(path.dirname(absolutePath), { recursive: true });
  fs.writeFileSync(absolutePath, content, "utf8");
}

function workspaceAbs(relPath: string): string {
  return path.join(WORKSPACE_DIR, ...relPath.split("/"));
}

async function reconcileViaApi(): Promise<Record<string, unknown>> {
  // 启动时网关会跑一轮后台对账（boot_reconcile_async）；撞锁时下一轮重试而不是当失败。
  for (let attempt = 0; attempt < 40; attempt += 1) {
    const response = await fetch(RECONCILE_API_URL, { method: "POST" });
    const text = await response.text();
    expect(response.status, `POST reconcile 失败：${text}`).toBe(201);
    const payload = JSON.parse(text) as Record<string, unknown>;
    if (payload.status !== "skipped-locked") return payload;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("reconcile 连续 40 次 skipped-locked：后台对账锁未释放");
}

/** 播一条"早先索引过、盘上已不存在"的 active 行（NULL dev/inode ⇒ 对账不会当改名重绑）。 */
function seedActiveVaultRow(input: {
  id: string;
  relPath: string;
  size: number;
  quickHash: string | null;
}): void {
  const now = Date.now();
  runDb(
    VAULT_DB,
    "INSERT INTO assets (id,path,status,size,mtime_ms,dev_id,inode,birthtime_ms,quick_hash,full_hash,name,metadata,created_at,updated_at,candidate_asset_id,candidate_path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
    [
      input.id,
      input.relPath,
      "active",
      input.size,
      now,
      null,
      null,
      null,
      input.quickHash,
      null,
      path.posix.basename(input.relPath),
      "{}",
      now,
      now,
      null,
      null,
    ],
  );
}

/** 写一个真文件并等 watcher（或对账）把它入册；回真库那一行。
 *
 * ★ 文件名带随机后缀：同一 RUN_TOKEN 下多次建同名文件只会得到 `modified` 事件，而
 * `beforeEach` 已把上一轮的行删掉 ⇒ `handle_change` 查不到行、静默不入册（实测踩过）。
 * 每次都是**新路径**才保证 watcher 走 `added` 分支。
 */
async function createEnrolledFile(slug: string, content: string): Promise<VaultRow> {
  const unique = crypto.randomUUID().replace(/-/g, "").slice(0, 8);
  const relPath = `fixtures/r11/${slug}-${RUN_TOKEN}-${unique}.txt`;
  writeWorkspaceFile(workspaceAbs(relPath), content);
  await expect
    .poll(() => queryVaultRowByPath(relPath), { timeout: 15_000 })
    .not.toBeNull();
  const row = queryVaultRowByPath(relPath);
  if (row === null) throw new Error(`文件已写但库行未出现：${relPath}`);
  return row;
}

/** 压舱行：对账比率闸要求 active ≥ 2×missing（missing/active > 0.5 会整轮中止）。 */
async function createBallast(count: number): Promise<VaultRow[]> {
  const rows: VaultRow[] = [];
  for (let index = 0; index < count; index += 1) {
    rows.push(
      await createEnrolledFile(`ballast-${index}`, `R11 ballast ${RUN_TOKEN} ${index}\n`),
    );
  }
  return rows;
}

/**
 * 造一条 missing 行：
 * - `withCandidate`：先造一个同内容的真文件（真 active 行），再用它的 quick_hash/size 播
 *   missing 行 → 对账 phase4 给出候选；
 * - 否则：播 NULL hash 的 active 行（差异内容已由压舱行保证比率）→ 对账只标 missing。
 */
async function seedMissingRow(
  slug: string,
  options: { withCandidate: boolean },
): Promise<{ missingId: string; missingPath: string; candidate: VaultRow | null }> {
  const missingPath = `fixtures/r11/${slug}-gone-${RUN_TOKEN}.txt`;
  const missingId = `r11-${RUN_TOKEN}-${slug}`;
  let candidate: VaultRow | null = null;
  let size = 64;
  let quickHash: string | null = null;
  if (options.withCandidate) {
    candidate = await createEnrolledFile(`${slug}-cand`, `R11 ${slug} candidate ${RUN_TOKEN}\n`);
    size = candidate.size;
    quickHash = candidate.quick_hash;
  }
  seedActiveVaultRow({ id: missingId, relPath: missingPath, size, quickHash });
  const result = await reconcileViaApi();
  await expect
    .poll(() => queryVaultRowById(missingId)?.status ?? null, { timeout: 15_000 })
    .toBe("missing");
  if (options.withCandidate) {
    const row = queryVaultRowById(missingId);
    expect(row?.candidate_asset_id, `对账未给候选；result=${JSON.stringify(result)}`).toBe(
      candidate!.id,
    );
  }
  return { missingId, missingPath, candidate };
}

// ── 页面 helper ──────────────────────────────────────────────────────────

function isPath(response: Response, method: string, suffix: string): boolean {
  return response.request().method() === method && new URL(response.url()).pathname.endsWith(suffix);
}

/**
 * `data-testid` 专用件的定位器。
 *
 * Why 不能 `getByTestId`：本仓 Playwright 配置把 `testIdAttribute` 指向
 * `data-action-ui-id`（项目埋点契约）；资产面内部若干件只挂了 `data-testid`。
 */
function byDataTestId(page: Page, testId: string) {
  return page.locator(`[data-testid="${testId}"]`);
}

interface BootResponses {
  entities: Response;
  suggestions: Response;
}

/** 进素材库「创作资产」分区（2026-10-30 v3 后默认落「项目文件」）：等首次实体列表 GET 与建议列表 GET。 */
async function bootAssets(page: Page): Promise<BootResponses> {
  const firstEntities = page.waitForResponse((response) =>
    isPath(response, "GET", "/api/asset-center/entities"),
  );
  const firstSuggestions = page.waitForResponse((response) =>
    isPath(response, "GET", "/api/asset-center/suggestions"),
  );
  await page.goto("/#/assets");
  await page.getByTestId("assets-section-creative").click();
  await page.getByTestId("asset-center-panel").waitFor();
  const entities = await firstEntities;
  const suggestions = await firstSuggestions;
  await expect(page.getByText("主体加载中…", { exact: true })).toHaveCount(0);
  return { entities, suggestions };
}

/** 打开「项目文件 → 账本维护」弹层（原「资产」页签已随 2026-10-30 v3 退役）：等首次 GET /api/assets。 */
async function openSurfaceTab(page: Page): Promise<Response> {
  await page.getByTestId("assets-section-project").click();
  const firstList = page.waitForResponse((response) => isPath(response, "GET", "/api/assets"));
  await page.getByTestId("project-files-maintenance").click();
  const response = await firstList;
  await expect(page.getByTestId("asset-surface.panel")).toBeVisible();
  return response;
}

async function openProjectAssetsTab(page: Page): Promise<void> {
  await page.getByTestId("assets-section-project").click();
  await page.getByTestId("project-files-anchor").click();
  await expect(page.getByTestId("asset-mention-list.search")).toBeVisible();
}

function suggestionRowLocator(page: Page, suggestionId: string) {
  return page.locator(
    `[data-action-ui-id="asset-center-suggestion-row"][data-suggestion-id="${suggestionId}"]`,
  );
}

async function openSuggestionsPanel(page: Page): Promise<void> {
  const toggle = page.getByTestId("asset-center-suggestions-toggle");
  await expect(toggle).toBeVisible();
  await toggle.click();
  await expect(toggle).toContainText("收起");
}

function surfaceRowLocator(page: Page, assetId: string) {
  return page.locator(`[data-testid="asset-surface-row"][data-asset-id="${assetId}"]`);
}

/** 选一行资产：等 `?path=` 单查（带 metadata）回应；缺件区的显隐由调用方断。 */
async function selectSurfaceRow(page: Page, assetId: string, relPath: string): Promise<Response> {
  const detailResponse = page.waitForResponse((response) => {
    if (!isPath(response, "GET", "/api/assets")) return false;
    const url = new URL(response.url());
    return url.searchParams.get("path") === relPath && url.searchParams.get("include") === "metadata";
  });
  await surfaceRowLocator(page, assetId).click();
  return detailResponse;
}

function surfaceAssetInfo(response: Response): Promise<AssetInfoRow | undefined> {
  return response.json().then((body: { assets?: AssetInfoRow[] }) => body.assets?.[0]);
}

// ── 套件级准备/收尾（只在隔离根内动）───────────────────────────────────

test.beforeAll(async () => {
  fs.mkdirSync(FIXTURE_DIR, { recursive: true });
  fs.mkdirSync(IGNORED_FIXTURE_DIR, { recursive: true });
  fs.mkdirSync(MENTION_DIR, { recursive: true });
  fs.mkdirSync(EXTERNAL_SOURCE_DIR, { recursive: true });
  await ensureAssetCenterDb();
  if (!fs.existsSync(ASSET_CENTER_DB)) {
    throw new Error(`资产中心 SQLite 未建立（首次写口后才有）：${ASSET_CENTER_DB}`);
  }
  if (!fs.existsSync(VAULT_DB)) {
    throw new Error(`工作区索引 SQLite 未建立（网关起后才有）：${VAULT_DB}`);
  }
  // 项目资产提及面的三块用例共用同一批真文件（提及搜索有 30s 扫描缓存；
  // 文件先落到盘上，三条用例都看同一份目录内容，避免缓存把后建的文件挡掉）。
  writeWorkspaceFile(path.join(MENTION_DIR, MENTION_FILE_A), `R11 mention A ${RUN_TOKEN}\n`);
  writeWorkspaceFile(path.join(MENTION_DIR, MENTION_FILE_B), `R11 mention B ${RUN_TOKEN}\n`);
  // 语义：清「同 token 的遗留」。RUN_TOKEN 每进程新生成 ⇒ 正常为空操作；
  // 仅当同进程重试/上一轮用过同一 token 时才可能有残留，且只删本跑创建的实体。
  await deleteRunOwnedEntitiesViaApi();
  clearSuggestionFixtures();
  clearVaultFixtures();
});

test.beforeEach(() => {
  clearSuggestionFixtures();
  clearVaultFixtures();
});

test.afterAll(async () => {
  clearSuggestionFixtures();
  clearVaultFixtures();
  await deleteRunOwnedEntitiesViaApi();
  for (const file of [MENTION_FILE_A, MENTION_FILE_B]) {
    try {
      fs.rmSync(path.join(MENTION_DIR, file), { force: true });
    } catch {
      // 清理失败不改变用例结论（隔离根内文件，下次 beforeAll 会重建）。
    }
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 一、建议面（6 个控件）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-suggestions：有待处理建议 → 面板容器上屏（折叠态无行）", async ({
  page,
}) => {
  const entityName = `R11 ${RUN_TOKEN} suggestions`;
  const suggestion = await createSuggestionViaApi({
    suggested: { type: "character", name: entityName, description: "容器渲染夹具" },
  });
  const { suggestions } = await bootAssets(page);

  // 第一跳：挂载读回体含本建议（1 条 pending）。
  expect(suggestions.status()).toBe(200);
  const listed = (await suggestions.json()) as { suggestions?: SuggestionRow[] };
  expect(listed.suggestions?.some((item) => item.id === suggestion.id)).toBe(true);

  // 末跳：面板容器上屏；折叠态下建议行不渲染。
  const panel = page.getByTestId("asset-center-suggestions");
  await expect(panel).toBeVisible();
  await expect(page.getByTestId("asset-center-suggestions-toggle")).toContainText(
    "agent 推荐了 1 个",
  );
  await expect(page.getByTestId("asset-center-suggestion-row")).toHaveCount(0);
  console.log(`[R11 evidence] suggestions container suggestion=${suggestion.id}`);
});

test("【入口·素材库】asset-center-suggestions-toggle：展开 → 行上屏 → 收起 → 行卸载", async ({
  page,
}) => {
  const entityName = `R11 ${RUN_TOKEN} toggle`;
  const suggestion = await createSuggestionViaApi({
    suggested: { type: "character", name: entityName, description: "展开收起夹具" },
  });
  await bootAssets(page);
  const toggle = page.getByTestId("asset-center-suggestions-toggle");
  await expect(toggle).toBeVisible();
  await expect(page.getByTestId("asset-center-suggestion-row")).toHaveCount(0);

  // 第一跳：展开 —— 行上屏、触发器文案翻「收起」。
  await openSuggestionsPanel(page);
  await expect(page.getByTestId("asset-center-suggestion-row")).toHaveCount(1);
  await expect(suggestionRowLocator(page, suggestion.id)).toContainText(entityName);

  // 末跳：收起 —— 行 DOM 卸载、文案回「展开」。
  await toggle.click();
  await expect(page.getByTestId("asset-center-suggestion-row")).toHaveCount(0);
  await expect(toggle).toContainText("展开");
});

test("【入口·素材库】asset-center-suggestion-row：展开后行内名称/类型/描述/两个动作钮齐全", async ({
  page,
}) => {
  const entityName = `R11 ${RUN_TOKEN} row`;
  const description = `建议行描述 ${RUN_TOKEN}`;
  const suggestion = await createSuggestionViaApi({
    suggested: { type: "scene", name: entityName, description },
  });
  await bootAssets(page);
  await openSuggestionsPanel(page);

  // 第一跳/末跳：行按 data-suggestion-id 定位，四格内容逐条可读。
  const row = suggestionRowLocator(page, suggestion.id);
  await expect(row).toBeVisible();
  await expect(row).toContainText(entityName);
  await expect(row).toContainText("场景");
  await expect(row).toContainText(description);
  await expect(row.getByTestId("asset-center-suggestion-approve")).toBeVisible();
  await expect(row.getByTestId("asset-center-suggestion-reject")).toBeVisible();
});

test("【入口·素材库】asset-center-suggestion-approve：点采纳 → POST 201 → entities INSERT＋suggestion approved → 行消失", async ({
  page,
}) => {
  const entityName = `R11 ${RUN_TOKEN} approve`;
  const description = `R11 approve fixture ${RUN_TOKEN}`;
  const suggestion = await createSuggestionViaApi({
    suggested: { type: "character", name: entityName, description },
  });

  await bootAssets(page);

  // 第一跳：面板与条目上屏（约定行数＝1：夹具已清过本轮建议）。
  await expect(page.getByTestId("asset-center-suggestions")).toBeVisible();
  await expect(page.getByTestId("asset-center-suggestions-toggle")).toContainText(
    `agent 推荐了 1 个`,
  );
  await openSuggestionsPanel(page);
  const row = suggestionRowLocator(page, suggestion.id);
  await expect(row).toBeVisible();
  await expect(row).toContainText(entityName);
  await expect(row).toContainText("角色");

  // 第二跳：点采纳 —— 等 POST（谓词带本次 suggestion id）与重拉 GET（回体不再含本 id）。
  const approveResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(
        `/api/asset-center/suggestions/${suggestion.id}/approve`,
      ),
  );
  const reloadedSuggestionsPromise = page.waitForResponse(async (response) => {
    if (!isPath(response, "GET", "/api/asset-center/suggestions")) return false;
    const body = (await response.json().catch(() => null)) as { suggestions?: SuggestionRow[] } | null;
    return Array.isArray(body?.suggestions) && body.suggestions.every((item) => item.id !== suggestion.id);
  });
  await row.getByTestId("asset-center-suggestion-approve").click();

  // 第三跳：POST 回执（201；entity 新身份 ＋ suggestion 已 resolved）。
  const approveResponse = await approveResponsePromise;
  expect(approveResponse.status()).toBe(201);
  const approved = (await approveResponse.json()) as ApproveResult;
  expect(approved.entity.type).toBe("character");
  expect(approved.entity.name).toBe(entityName);
  expect(approved.entity.description).toBe(description);
  expect(approved.entity.id).not.toBe("");
  expect(approved.suggestion.status).toBe("approved");
  expect(approved.suggestion.resolvedEntityId).toBe(approved.entity.id);

  // 第四跳：真 SQLite —— 新实体行（entities 主键）＋ 建议行状态/解析实体。
  await expect
    .poll(() => queryEntityRow(approved.entity.id)?.name ?? null, { timeout: 15_000 })
    .toBe(entityName);
  const entityRow = queryEntityRow(approved.entity.id);
  expect(entityRow?.type).toBe("character");
  expect(entityRow?.description).toBe(description);
  expect(entityRow?.deleted_at).toBeNull();
  await expect
    .poll(() => querySuggestionRow(suggestion.id)?.status ?? null, { timeout: 15_000 })
    .toBe("approved");
  const suggestionRow = querySuggestionRow(suggestion.id);
  expect(suggestionRow?.resolved_entity_id).toBe(approved.entity.id);
  expect(suggestionRow?.resolved_at).not.toBeNull();

  // 末跳：reload 的 GET 回体不再含本建议 ⇒ 行卸载、面板整块卸载（无 pending）。
  await reloadedSuggestionsPromise;
  await expect(row).toHaveCount(0);
  await expect(page.getByTestId("asset-center-suggestions")).toHaveCount(0);
  expect(await listPendingSuggestionsViaApi()).toEqual([]);

  console.log(
    `[R11 evidence] approve suggestion=${suggestion.id} entity=${approved.entity.id} ` +
      `db=(${suggestionRow?.status},${suggestionRow?.resolved_entity_id})`,
  );
});

test("【入口·素材库】asset-center-suggestion-reject：点忽略 → POST 201 → suggestions.status rejected → 行消失", async ({
  page,
}) => {
  const entityName = `R11 ${RUN_TOKEN} reject`;
  const suggestion = await createSuggestionViaApi({
    suggested: { type: "prop", name: entityName, description: "忽略夹具" },
  });
  await bootAssets(page);
  await openSuggestionsPanel(page);
  const row = suggestionRowLocator(page, suggestion.id);
  await expect(row).toBeVisible();

  const rejectResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(
        `/api/asset-center/suggestions/${suggestion.id}/reject`,
      ),
  );
  const reloadedSuggestionsPromise = page.waitForResponse(async (response) => {
    if (!isPath(response, "GET", "/api/asset-center/suggestions")) return false;
    const body = (await response.json().catch(() => null)) as { suggestions?: SuggestionRow[] } | null;
    return Array.isArray(body?.suggestions) && body.suggestions.every((item) => item.id !== suggestion.id);
  });
  await row.getByTestId("asset-center-suggestion-reject").click();

  // 第二跳：201 回执体（status=rejected、无 resolvedEntityId）。
  const rejectResponse = await rejectResponsePromise;
  expect(rejectResponse.status()).toBe(201);
  const rejected = (await rejectResponse.json()) as { suggestion: SuggestionRow };
  expect(rejected.suggestion.status).toBe("rejected");
  expect(rejected.suggestion.resolvedEntityId ?? null).toBeNull();

  // 第三跳：真 SQLite —— 建议行 rejected，没有新实体。
  await expect
    .poll(() => querySuggestionRow(suggestion.id)?.status ?? null, { timeout: 15_000 })
    .toBe("rejected");
  const suggestionRow = querySuggestionRow(suggestion.id);
  expect(suggestionRow?.resolved_entity_id).toBeNull();
  expect(suggestionRow?.resolved_at).not.toBeNull();
  const entityNames = (await listEntitiesViaApi()).map((entity) => entity.name);
  expect(entityNames).not.toContain(entityName);

  // 末跳：重拉后行卸载、面板卸载。
  await reloadedSuggestionsPromise;
  await expect(row).toHaveCount(0);
  await expect(page.getByTestId("asset-center-suggestions")).toHaveCount(0);
  console.log(
    `[R11 evidence] reject suggestion=${suggestion.id} db=(${suggestionRow?.status},${suggestionRow?.resolved_entity_id})`,
  );
});

test("【入口·素材库】asset-center-suggestions-error：列表读失败（500）→ 错误行上屏", async ({
  page,
}) => {
  // 夹具：播一条读时校验不过的建议行（产品自身登记的失败态：suggested_json 缺 name）。
  const corruptId = `r11-corrupt-${RUN_TOKEN}`;
  runDb(
    ASSET_CENTER_DB,
    "INSERT INTO entity_suggestions (id, suggested_json, source, status, created_at) VALUES (?,?,?,?,?)",
    [corruptId, JSON.stringify({ type: "character" }), "chat", "pending", Date.now()],
  );
  try {
    // 第一跳：真网关 GET 回 500（不是 page.route 造的）。
    const { suggestions } = await bootAssets(page);
    expect(suggestions.status()).toBe(500);
    const body = (await suggestions.json()) as { code?: string; message?: string };
    expect(typeof body.code).toBe("string");
    expect(typeof body.message).toBe("string");

    // 末跳：面板把失败上屏到 `-suggestions-error` 行（不静默）。
    const errorRow = page.getByTestId("asset-center-suggestions-error");
    await expect(errorRow).toBeVisible();
    await expect(errorRow).toContainText("加载推荐失败");
    await expect(page.getByTestId("asset-center-suggestions")).toBeVisible();
    console.log(
      `[R11 evidence] suggestions-error status=${suggestions.status()} code=${body.code}`,
    );
  } finally {
    runDb(ASSET_CENTER_DB, "DELETE FROM entity_suggestions WHERE id = ?", [corruptId]);
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 二、项目资产提及面（3 个控件；共用 beforeAll 落的两个真文件）
// ═════════════════════════════════════════════════════════════════════════

function mentionSearchResponse(page: Page, query: string) {
  return page.waitForResponse(
    (response) =>
      isPath(response, "GET", "/api/files/project-asset-mention-search") &&
      new URL(response.url()).searchParams.get("q") === query,
  );
}

async function runMentionSearch(page: Page): Promise<void> {
  const input = page.getByTestId("asset-mention-list.search");
  await input.fill(MENTION_TOKEN);
  const responsePromise = mentionSearchResponse(page, MENTION_TOKEN);
  await input.press("Enter");
  const response = await responsePromise;
  expect(response.status()).toBe(200);
}

test("【入口·素材库】asset-mention-list.search：填词回车 → GET 200 → 真扫目录 → 候选上屏", async ({
  page,
}) => {
  await bootAssets(page);
  await openProjectAssetsTab(page);
  const input = page.getByTestId("asset-mention-list.search");
  await input.fill(MENTION_TOKEN);
  const responsePromise = mentionSearchResponse(page, MENTION_TOKEN);
  await input.press("Enter");

  // 第一/二跳：GET 200 回体逐字（两条真文件、真路径、kind）。
  const response = await responsePromise;
  expect(response.status()).toBe(200);
  const body = (await response.json()) as { items: MentionItem[]; truncated: boolean };
  expect(body.truncated).toBe(false);
  expect(body.items.map((item) => item.name)).toEqual([MENTION_FILE_A, MENTION_FILE_B]);
  expect(body.items.map((item) => item.path)).toEqual([
    `.stardust/project-assets/${MENTION_FILE_A}`,
    `.stardust/project-assets/${MENTION_FILE_B}`,
  ]);
  expect(body.items.every((item) => item.kind === "text")).toBe(true);
  expect(body.items.every((item) => typeof item.mtimeMs === "number")).toBe(true);

  // 末跳：候选容器与两行上屏。
  await expect(page.getByTestId("asset-mention-list")).toBeVisible();
  await expect(page.getByTestId("asset-mention-row-0")).toContainText(MENTION_FILE_A);
  await expect(page.getByTestId("asset-mention-row-1")).toContainText(MENTION_FILE_B);
  await expect(page.getByTestId("asset-mention-list.search")).toHaveValue(MENTION_TOKEN);
  console.log(
    `[R11 evidence] mention-search q=${MENTION_TOKEN} items=${body.items.length}`,
  );
});

test("【入口·素材库】asset-mention-list：检索后列表容器渲染出两条候选行", async ({ page }) => {
  await bootAssets(page);
  await openProjectAssetsTab(page);
  await runMentionSearch(page);

  // 第一跳/末跳：容器在、行数＝2（容器只在 items.length>0 时渲染）。
  const list = page.getByTestId("asset-mention-list");
  await expect(list).toBeVisible();
  await expect(list.locator('[data-action-ui-id^="asset-mention-row-"]')).toHaveCount(2);
});

test("【入口·素材库】asset-mention-row-${index}：第 0/1 行逐格上屏（名称/kind/路径）", async ({
  page,
}) => {
  await bootAssets(page);
  await openProjectAssetsTab(page);
  await runMentionSearch(page);

  // 末跳：索引与排序一致；行内三格（名称、kind、路径）逐条可读，且没有第 3 行。
  const row0 = page.getByTestId("asset-mention-row-0");
  const row1 = page.getByTestId("asset-mention-row-1");
  await expect(row0).toContainText(MENTION_FILE_A);
  await expect(row0).toContainText("text");
  await expect(row0).toContainText(`.stardust/project-assets/${MENTION_FILE_A}`);
  await expect(row1).toContainText(MENTION_FILE_B);
  await expect(row1).toContainText("text");
  await expect(row1).toContainText(`.stardust/project-assets/${MENTION_FILE_B}`);
  await expect(page.getByTestId("asset-mention-row-2")).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 三、资产面（面板 / 对账 / 缺件三件）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface.panel：切「资产」页签 → 面板根上屏 → 挂载读真库", async ({
  page,
}) => {
  await createBallast(1);
  await bootAssets(page);

  // 第一跳：挂载 effect 打 GET /api/assets（真库），回体带 assets 数组。
  const listResponse = await openSurfaceTab(page);
  expect(listResponse.status()).toBe(200);
  const listBody = (await listResponse.json()) as { assets?: AssetInfoRow[] };
  expect(Array.isArray(listBody.assets)).toBe(true);

  // 末跳：面板根与五个分区上屏；条数行与本轮回体一致。
  // 「文件账本」＝P-303 v3 改名（2026-10-28，面板标题原「资产面」；分区字未动）。
  const panel = page.getByTestId("asset-surface.panel");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("文件账本");
  await expect(panel).toContainText("资产表");
  await expect(panel).toContainText("元数据");
  await expect(panel).toContainText("资源标签");
  await expect(panel).toContainText("对账");
  await expect(panel).toContainText("新建文本资产");
  await expect(byDataTestId(page, "asset-surface-list-status")).toContainText(
    `${listBody.assets?.length ?? 0}条`,
  );
  console.log(
    `[R11 evidence] surface panel assets=${listBody.assets?.length ?? 0}`,
  );
});

test("【入口·素材库】asset-surface-reconcile：点按钮 → POST 201 → phase4 标 missing → 结果对象上屏", async ({
  page,
}) => {
  await createBallast(2);
  const missingId = `r11-${RUN_TOKEN}-reconcile`;
  const missingPath = `fixtures/r11/reconcile-gone-${RUN_TOKEN}.txt`;
  seedActiveVaultRow({ id: missingId, relPath: missingPath, size: 71, quickHash: null });
  await bootAssets(page);
  await openSurfaceTab(page);
  await expect(surfaceRowLocator(page, missingId)).toContainText("reconcile-gone");

  // 第一跳：点击 → 真 POST（谓词带路径）。回体是那一轮结果对象原样（201）。
  const reconcileResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/api/assets/reconcile"),
  );
  await byDataTestId(page, "asset-surface-reconcile").click();
  const reconcileResponse = await reconcileResponsePromise;
  expect(reconcileResponse.status()).toBe(201);
  const result = (await reconcileResponse.json()) as Record<string, unknown>;
  expect(result.status).toBe("completed");
  expect(Number(result.marked_missing)).toBeGreaterThanOrEqual(1);
  expect(Number(result.walked)).toBeGreaterThanOrEqual(0);

  // 第二跳：真 SQLite —— 播的 active 行被 phase4 翻成 missing。
  await expect
    .poll(() => queryVaultRowById(missingId)?.status ?? null, { timeout: 15_000 })
    .toBe("missing");

  // 末跳：结果对象上屏（状态中文 + 原始 JSON 含 marked_missing）。
  const resultArea = byDataTestId(page, "asset-surface-reconcile-result");
  await expect(resultArea).toBeVisible();
  await expect(resultArea).toContainText("对账完成");
  await expect(resultArea).toContainText("marked_missing");
  console.log(
    `[R11 evidence] reconcile status=${String(result.status)} marked_missing=${String(
      result.marked_missing,
    )} row=${missingId}`,
  );
});

test("【入口·素材库】missing-merge：合并候选 → POST 201 → missing 行接管候选身份＋候选行删除", async ({
  page,
}) => {
  await createBallast(1);
  const { missingId, missingPath, candidate } = await seedMissingRow("merge", {
    withCandidate: true,
  });
  const candidateRow = candidate!;

  await bootAssets(page);
  await openSurfaceTab(page);

  // 第一跳：missing 行在列表里带「资源丢失」徽章。
  const row = surfaceRowLocator(page, missingId);
  await expect(row).toBeVisible();
  await expect(row).toContainText("资源丢失");

  // 第二跳：选行 → GET ?path=&include=metadata 回体 status=missing + candidate。
  const detailResponse = await selectSurfaceRow(page, missingId, missingPath);
  await expect(byDataTestId(page, "asset-surface-missing")).toBeVisible();
  expect(detailResponse.status()).toBe(200);
  const detail = await surfaceAssetInfo(detailResponse);
  expect(detail?.status).toBe("missing");
  expect(detail?.candidate?.asset_id).toBe(candidateRow.id);
  expect(detail?.candidate?.path).toBe(candidateRow.path);

  // 第三跳：缺件区显示候选提示 + 合并钮（无候选时才显示定位输入框）。
  const missingSection = byDataTestId(page, "asset-surface-missing");
  await expect(missingSection).toContainText(`已找到候选: ${candidateRow.path}`);
  const mergeButton = page.getByTestId("missing-merge");
  await expect(mergeButton).toBeVisible();
  await expect(byDataTestId(page, "asset-surface-missing-new-path")).toHaveCount(0);

  // 第四跳：点合并 —— POST 201 + 列表重拉。
  const mergeResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(`/api/assets/${missingId}/merge-candidate`),
  );
  const reloadResponsePromise = page.waitForResponse((response) =>
    isPath(response, "GET", "/api/assets"),
  );
  await mergeButton.click();
  const mergeResponse = await mergeResponsePromise;
  expect(mergeResponse.status()).toBe(201);
  expect(await mergeResponse.json()).toEqual({ ok: true });

  // 第五跳：真 SQLite —— 幸存行是 missing 行（id 不变）接管候选 path/name/fingerprint；
  // 候选行被删；候选指针被清。
  await expect
    .poll(() => queryVaultRowById(missingId)?.status ?? null, { timeout: 15_000 })
    .toBe("active");
  const merged = queryVaultRowById(missingId);
  expect(merged?.path).toBe(candidateRow.path);
  expect(merged?.name).toBe(candidateRow.name);
  expect(merged?.candidate_asset_id).toBeNull();
  expect(merged?.candidate_path).toBeNull();
  await expect
    .poll(() => queryVaultRowById(candidateRow.id), { timeout: 15_000 })
    .toBeNull();

  // 末跳：列表重拉后本行（同 id）改显候选路径、无缺失徽章；重选后缺件区消失。
  await reloadResponsePromise;
  await expect(row).toContainText(candidateRow.path);
  await expect(row).not.toContainText("资源丢失");
  const reselectResponse = await selectSurfaceRow(page, missingId, candidateRow.path);
  const reselected = await surfaceAssetInfo(reselectResponse);
  expect(reselected?.status).toBe("active");
  expect(reselected?.candidate).toBeUndefined();
  await expect(byDataTestId(page, "asset-surface-missing")).toHaveCount(0);
  console.log(
    `[R11 evidence] merge missing=${missingId} candidate=${candidateRow.id} finalPath=${merged?.path}`,
  );
});

test("【入口·素材库】missing-locate（区内）：填工作区新路径 → POST 201 → 行改绑 active（只写库）", async ({
  page,
}) => {
  await createBallast(2);
  const { missingId, missingPath } = await seedMissingRow("locate-in", {
    withCandidate: false,
  });
  // 目标放在被 watcher/对账忽略的 build/ 下：真文件存在、但没有库行 ⇒ 走区内改绑那一支。
  const targetName = `locate-target-${RUN_TOKEN}.txt`;
  const targetRelPath = `build/r11/${targetName}`;
  const targetAbsPath = workspaceAbs(targetRelPath);
  const targetContent = `R11 locate internal target ${RUN_TOKEN}\n`;
  writeWorkspaceFile(targetAbsPath, targetContent);
  expect(queryVaultRowByPath(targetRelPath)).toBeNull();

  await bootAssets(page);
  await openSurfaceTab(page);
  const row = surfaceRowLocator(page, missingId);
  await expect(row).toContainText("资源丢失");
  const detailResponse = await selectSurfaceRow(page, missingId, missingPath);
  await expect(byDataTestId(page, "asset-surface-missing")).toBeVisible();
  const detail = await surfaceAssetInfo(detailResponse);
  expect(detail?.status).toBe("missing");
  expect(detail?.candidate).toBeUndefined();

  // 第一跳：无候选 ⇒ 缺件区出「新路径」输入框与手动定位钮。
  const newPathInput = byDataTestId(page, "asset-surface-missing-new-path");
  await expect(newPathInput).toBeVisible();
  await expect(page.getByTestId("missing-merge")).toHaveCount(0);
  await newPathInput.fill(targetAbsPath);

  // 第二跳：点定位 —— POST 201。
  const locateResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(`/api/assets/${missingId}/locate`),
  );
  const reloadResponsePromise = page.waitForResponse((response) =>
    isPath(response, "GET", "/api/assets"),
  );
  await page.getByTestId("missing-locate").click();
  const locateResponse = await locateResponsePromise;
  expect(locateResponse.status()).toBe(201);
  expect(await locateResponse.json()).toEqual({ ok: true });

  // 第三跳：真 SQLite —— 同一行 id 改绑到新相对路径、翻 active、指纹刷新。
  await expect
    .poll(() => queryVaultRowById(missingId)?.path ?? null, { timeout: 15_000 })
    .toBe(targetRelPath);
  const located = queryVaultRowById(missingId);
  expect(located?.status).toBe("active");
  expect(located?.name).toBe(targetName);
  expect(located?.size).toBe(Buffer.byteLength(targetContent));
  expect(located?.quick_hash).not.toBeNull();

  // 末跳：列表重拉后本行无缺失徽章、显示新路径；重选后缺件区消失。
  await reloadResponsePromise;
  await expect(row).toContainText(targetRelPath);
  await expect(row).not.toContainText("资源丢失");
  const reselectResponse = await selectSurfaceRow(page, missingId, targetRelPath);
  const reselected = await surfaceAssetInfo(reselectResponse);
  expect(reselected?.status).toBe("active");
  await expect(byDataTestId(page, "asset-surface-missing")).toHaveCount(0);
  console.log(
    `[R11 evidence] locate-internal row=${missingId} path=${located?.path} hash=${located?.quick_hash}`,
  );
});

test("【入口·素材库】missing-locate（区外）：填工作区外路径 → POST 201 → 拷文件进工作区＋行改绑", async ({
  page,
}) => {
  await createBallast(2);
  const { missingId, missingPath } = await seedMissingRow("locate-ext", {
    withCandidate: false,
  });
  const sourceName = `locate-source-${RUN_TOKEN}.txt`;
  const sourceAbsPath = path.join(EXTERNAL_SOURCE_DIR, sourceName);
  const sourceContent = `R11 locate external source ${RUN_TOKEN}\n`;
  writeWorkspaceFile(sourceAbsPath, sourceContent);
  const expectedDestRel = `fixtures/r11/${sourceName}`;
  const expectedDestAbs = workspaceAbs(expectedDestRel);
  expect(fs.existsSync(expectedDestAbs)).toBe(false);

  await bootAssets(page);
  await openSurfaceTab(page);
  const row = surfaceRowLocator(page, missingId);
  await expect(row).toContainText("资源丢失");
  const detailResponse = await selectSurfaceRow(page, missingId, missingPath);
  await expect(byDataTestId(page, "asset-surface-missing")).toBeVisible();
  expect((await surfaceAssetInfo(detailResponse))?.candidate).toBeUndefined();

  const newPathInput = byDataTestId(page, "asset-surface-missing-new-path");
  await expect(newPathInput).toBeVisible();
  await newPathInput.fill(sourceAbsPath);

  const locateResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(`/api/assets/${missingId}/locate`),
  );
  const reloadResponsePromise = page.waitForResponse((response) =>
    isPath(response, "GET", "/api/assets"),
  );
  await page.getByTestId("missing-locate").click();
  const locateResponse = await locateResponsePromise;
  expect(locateResponse.status()).toBe(201);
  expect(await locateResponse.json()).toEqual({ ok: true });

  // 第三跳（写盘）：外部原件原样保留；工作区内出现同名副本、字节一致。
  await expect.poll(() => fs.existsSync(expectedDestAbs), { timeout: 15_000 }).toBe(true);
  expect(fs.readFileSync(expectedDestAbs)).toEqual(fs.readFileSync(sourceAbsPath));
  const sourceMd5 = crypto.createHash("md5").update(fs.readFileSync(sourceAbsPath)).digest("hex");
  const destMd5 = crypto.createHash("md5").update(fs.readFileSync(expectedDestAbs)).digest("hex");
  expect(destMd5).toBe(sourceMd5);

  // 第四跳（写库）：同一行 id 改绑到拷入路径、翻 active。
  await expect
    .poll(() => queryVaultRowById(missingId)?.path ?? null, { timeout: 15_000 })
    .toBe(expectedDestRel);
  const located = queryVaultRowById(missingId);
  expect(located?.status).toBe("active");
  expect(located?.name).toBe(sourceName);
  expect(located?.size).toBe(Buffer.byteLength(sourceContent));

  // 末跳：列表重拉后无缺失徽章。
  await reloadResponsePromise;
  await expect(row).toContainText(expectedDestRel);
  await expect(row).not.toContainText("资源丢失");
  console.log(
    `[R11 evidence] locate-external row=${missingId} dest=${expectedDestRel} md5=${destMd5}`,
  );
});

test("【入口·素材库】missing-remove：点移除记录 → POST 201 → assets 行硬删 → 列表行消失", async ({
  page,
}) => {
  await createBallast(2);
  const { missingId, missingPath } = await seedMissingRow("remove", {
    withCandidate: false,
  });
  await bootAssets(page);
  await openSurfaceTab(page);
  const row = surfaceRowLocator(page, missingId);
  await expect(row).toContainText("资源丢失");
  const detailResponse = await selectSurfaceRow(page, missingId, missingPath);
  await expect(byDataTestId(page, "asset-surface-missing")).toBeVisible();
  expect((await surfaceAssetInfo(detailResponse))?.status).toBe("missing");

  const removeButton = page.getByTestId("missing-remove");
  await expect(removeButton).toBeVisible();
  const removeResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith(`/api/assets/${missingId}/remove-missing`),
  );
  const reloadResponsePromise = page.waitForResponse((response) =>
    isPath(response, "GET", "/api/assets"),
  );
  await removeButton.click();
  const removeResponse = await removeResponsePromise;
  expect(removeResponse.status()).toBe(201);
  expect(await removeResponse.json()).toEqual({ ok: true });

  // 第三跳：真 SQLite —— 行按 id 硬删（不是软删）。
  await expect
    .poll(() => queryVaultRowById(missingId), { timeout: 15_000 })
    .toBeNull();

  // 末跳：缺件区就地出 ok；列表重拉后该行整行消失。
  await expect(byDataTestId(page, "asset-surface-missing-status")).toContainText("ok");
  await reloadResponsePromise;
  await expect(row).toHaveCount(0);
  console.log(`[R11 evidence] remove row=${missingId} db=null`);
});

// ═════════════════════════════════════════════════════════════════════════
// 四、主体库 · 加入创作页容器（0 步渲染件）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-center-materialize：编辑框点「加入创作页」→ 子对话框容器上屏（含路径框/加入钮）", async ({
  page,
}) => {
  const entity = await createEntityViaApi({
    type: "character",
    name: `R11 ${RUN_TOKEN} materialize-container`,
    description: "加入创作页容器夹具",
  });
  await bootAssets(page);

  // 第一跳：点实体卡 → 详情 GET（fields=canvas）→ 编辑框。
  const detailResponsePromise = page.waitForResponse(
    (response) =>
      isPath(response, "GET", `/api/asset-center/entities/${entity.id}`) &&
      new URL(response.url()).searchParams.get("fields") === "canvas",
  );
  await page
    .locator(`[data-action-ui-id="asset-center-entity-card"][data-entity-id="${entity.id}"]`)
    .click();
  expect((await detailResponsePromise).status()).toBe(200);
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");

  // 末跳：点「加入创作页」→ 容器 `asset-center-materialize` 上屏，内含路径输入与加入钮。
  await page.getByTestId("asset-center-entity-edit-materialize").click();
  const container = page.getByTestId("asset-center-materialize");
  await expect(container).toBeVisible();
  await expect(container).toContainText("加入哪个创作页");
  await expect(page.getByTestId("asset-center-materialize-path")).toBeVisible();
  await expect(page.getByTestId("asset-center-materialize-submit")).toBeDisabled();

  // 容器收起同理走同一渲染条件（0 步件：只有显隐可观察）。
  await container.getByRole("button", { name: "收起" }).click();
  await expect(container).toHaveCount(0);
  console.log(`[R11 evidence] materialize container entity=${entity.id}`);
});
