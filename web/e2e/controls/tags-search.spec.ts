/**
 * 控件全量测试 · R6 路：标签＋搜索（11 个控件，全部实写）
 *
 * 来源：控件全量第二批派单（2026-10-17，不入本仓）的 R6 ids ＋
 *       标签搜索族链路勘测（2026-10-17，不入本仓）的逐控件链路/坐标。
 *
 * | # | 控件 id | 链路步数 | 末跳类型 | 本文件用例 |
 * |---|---|---:|---|---|
 * | 1 | `canvas.node-tag-trigger` | 3 | UI 状态（面板开/合） | 正常支（无 assetId 死点已退役） |
 * | 2 | `canvas.node-tag-remove` | 10 | 写库（必有）＋写盘（条件） | 全链 |
 * | 3 | `canvas.tag-filter-clear` | 1 | UI 状态（结果区收起） | 全链 |
 * | 4 | `canvas.tag-manager-create-input` | 5 | 写库（`canvas_tags`）＋UI | 成功支＋空/重名短路支 |
 * | 5 | `canvas.tag-manager-drag` | 9 | 写库（`canvas_tags` 顺序＋`orderMode:"custom"`） | 全链（真指针拖拽） |
 * | 6 | `canvas.tag-manager-keyword-indicator` | 9 | 写库（两处同事务）＋写盘（条件） | 全链 |
 * | 7 | `canvas.tag-manager-scroll` | 1 | UI 状态（列表滚动） | 全链（真滚动） |
 * | 8 | `canvas.tag-picker-close` | 2 | UI 状态（面板关闭） | 全链 |
 * | 9 | `canvas.tag-picker-item` | **10** | 写库（必有）＋写盘（条件） | 全链（样板） |
 * | 10 | `NodeTagLabels.tsx:137-140`（无 id，按坐标） | 失败支 | 控制台唯一出口（界面零提示） | 真 404 失败支 |
 * | 11 | `NodeTagLabels.tsx:293-296`（无 id，按坐标） | 失败支 | 控制台唯一出口（界面零提示） | 真 404 失败支 |
 *
 * 说明：本路标签族之外的搜索族控件不在 R6 ids 里（R6 ids 即上表 11 条），不越界补测。
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口缺省
 *   **8851/5201**，可由 `E2E_GATEWAY_PORT` / `E2E_VITE_PORT` 覆盖（独立复跑用）。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关。
 * - 真库：`<workspace>/.stardust/index.sqlite`（`vault_store/store.py` 的
 *   `resolve_workspace_asset_index_path`）；跑测侧用 `node:sqlite` **另起进程**读
 *   `assets.metadata` 与 `workspace_meta`（名册键 `canvas_tag_registry.v2`）。
 * - 真盘：`<workspace>/canvas.json`（网关 `POST /api/canvas` 的落点）。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 * - ★ 隔离硬边界（e1 2026-10-17）：`E2E_CANVAS_JSON` 必须显式给出，且工作区/DB 必须落在
 *   `E2E_ISOLATION_ROOT`（缺省 `%TEMP%/2c-e2e/controls-r6`）内；端口必须与
 *   `E2E_GATEWAY_PORT` / `E2E_VITE_PORT`（缺省 8851/5201）一致。`beforeAll` 先断言，不过即红。
 *
 * ## fixture 口径（全部真 HTTP；两次跑不依赖前一次的残留）
 *
 * - 每次跑都经 `POST /api/canvas/text-node` 建**新**文本节点/资产（真 `.md`、真 vault 行）。
 * - 节点的 `data.tagIds` 同步副本经真 `GET /api/canvas` ＋ `POST /api/canvas`（带
 *   `x-stardust-canvas-base-version`）写入——`assetTagSync.applyAssetTagUpdatesToNodes` 只动
 *   **本来就带** `data.tagIds` 的节点（`assetTagSync.ts:111`）。
 * - 标签名册读写全部走真路由（`GET /api/canvas/tag-registry`、`POST /api/canvas/tags`、
 *   `PATCH /api/assets/tags/mutations/batch`）。
 * - 失败支用**真失败**：资产行不存在（PATCH 回真 404 `ASSET_NOT_FOUND`），不使用
 *   `page.route` 造假码。`NodeTagLabels.tsx:137-140` 那一格的「资产消失」由隔离库里的
 *   `DELETE FROM assets` 制造（只写隔离根；网关 `Vault.get` 每次查库，能读到）。
 *
 * ## 刀计划（每控件一条；只交计划，刀由 2c 下）
 *
 * 见本轮控件测试记录 r6（不入本仓）的「刀计划」表。本文件只写测试，不碰生产件。
 *
 * 运行命令见本轮控件测试记录 r6（不入本仓）。
 */

import { expect, test, type Locator, type Page, type Request, type Response } from "@playwright/test";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

test.setTimeout(120_000);

// ── 隔离根与端口（硬边界；缺一即停，不猜）──────────────────────────────

/**
 * 本路隔离根。缺省 `%TEMP%/2c-e2e/controls-r6`；e1 独立复跑可用
 * `E2E_ISOLATION_ROOT` 指到自己的根（路径闸仍会拒绝隔离根之外的路径）。
 */
const DEFAULT_ISOLATION_ROOT = path.join(os.tmpdir(), "2c-e2e", "controls-r6");
const ISOLATION_ROOT =
  (process.env.E2E_ISOLATION_ROOT ?? "").trim() === ""
    ? DEFAULT_ISOLATION_ROOT
    : (process.env.E2E_ISOLATION_ROOT ?? "").trim();

/**
 * 本路端口缺省 8851/5201；e1 独立复跑可用 `E2E_GATEWAY_PORT` / `E2E_VITE_PORT`
 * 覆盖（`E2E_GATEWAY_URL` / `E2E_BASE_URL` 仍须带同一个端口——不一致就红）。
 */
const DEFAULT_GATEWAY_PORT = "8851";
const DEFAULT_VITE_PORT = "5201";
const EXPECTED_GATEWAY_PORT =
  (process.env.E2E_GATEWAY_PORT ?? "").trim() === ""
    ? DEFAULT_GATEWAY_PORT
    : (process.env.E2E_GATEWAY_PORT ?? "").trim();
const EXPECTED_VITE_PORT =
  (process.env.E2E_VITE_PORT ?? "").trim() === ""
    ? DEFAULT_VITE_PORT
    : (process.env.E2E_VITE_PORT ?? "").trim();

const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "").trim().replace(/\/+$/, "");
const BASE_URL = (process.env.E2E_BASE_URL ?? "").trim();

/** 画布保存的两根版本头（`server/app.py:172-173` 与 `web/src/canvas/constants.ts:16-17`）。 */
const CANVAS_VERSION_HEADER = "x-stardust-canvas-version";
const CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version";

/** 预置色标签（`canvas/tag_registry.py` 的 `PRESET_COLOR_TAG_IDS`）。 */
const COLOR_RED = "color:red";
const COLOR_BLUE = "color:blue";

/** 名册在 `workspace_meta` 的键（`vault_store/repo.py` 的 `TAG_REGISTRY_META_KEY`）。 */
const TAG_REGISTRY_META_KEY = "canvas_tag_registry.v2";

/** 本进程的唯一串：名字/内容都带它，避免与历史残留撞名。 */
const RUN_TOKEN = crypto.randomUUID().slice(0, 8);

/** fixture 摆放格游标（每建一个节点 +1；跨跑重置，旧的落在同一格但新节点在最上层）。 */
let fixturePositionIndex = 0;

// ── 形状 ─────────────────────────────────────────────────────────────────

interface CanvasNodeLike {
  id?: string;
  type?: string;
  assetId?: string;
  data?: Record<string, unknown>;
  [key: string]: unknown;
}

interface CanvasDocLike {
  version?: number;
  mode?: string;
  nodes: CanvasNodeLike[];
  edges: unknown[];
  [key: string]: unknown;
}

interface TagLike {
  id: string;
  kind?: string;
  name?: string;
  color?: string;
  legacyNameKey?: string;
}

interface TagRegistryLike {
  version?: number;
  revision: number;
  orderMode?: string;
  tags: TagLike[];
}

interface NodeFixture {
  nodeId: string;
  assetId: string;
  path: string;
}

interface IsolatedPaths {
  workspaceRoot: string;
  canvasJson: string;
  workspaceDb: string;
}

// ── 路径闸（beforeAll 必过；显式拒绝包内缺省库与用户真实工作区）──────────

function assertInsideIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT);
  const resolved = path.resolve(candidate);
  const relative = path.relative(root, resolved);
  const inside =
    relative !== "" &&
    !relative.startsWith(`..${path.sep}`) &&
    relative !== ".." &&
    !path.isAbsolute(relative);
  if (!inside) {
    throw new Error(
      `${label} 不在本路隔离根下：${resolved}（要求落在 ${root} 内）。` +
        "拒绝用包内缺省库/用户真实工作区跑控件测试（e1 2026-10-17 硬边界）。",
    );
  }
}

function resolveIsolatedPaths(): IsolatedPaths {
  const canvasJsonEnv = (process.env.E2E_CANVAS_JSON ?? "").trim();
  if (canvasJsonEnv === "") {
    throw new Error(
      "E2E_CANVAS_JSON 未设置：本路只允许在 E2E_ISOLATION_ROOT（缺省 " +
        `%TEMP%/2c-e2e/controls-r6）下的 ws 里跑，` +
        "拒绝猜一个缺省工作区（会读到/写到真实数据）。",
    );
  }
  const canvasJson = path.resolve(canvasJsonEnv);
  const workspaceRoot = path.dirname(canvasJson);
  const workspaceDb = path.join(workspaceRoot, ".stardust", "index.sqlite");
  assertInsideIsolationRoot(workspaceRoot, "workspaceRoot");
  assertInsideIsolationRoot(workspaceDb, "workspaceDb");
  return { workspaceRoot, canvasJson, workspaceDb };
}

function assertPorts(): void {
  if (GATEWAY_BASE === "") {
    throw new Error(
      `E2E_GATEWAY_URL 未设置：不猜网关端口（本路应为 ${EXPECTED_GATEWAY_PORT}）。`,
    );
  }
  if (!GATEWAY_BASE.endsWith(`:${EXPECTED_GATEWAY_PORT}`)) {
    throw new Error(
      `E2E_GATEWAY_URL=${GATEWAY_BASE} 不是本路分配的 :${EXPECTED_GATEWAY_PORT}；` +
        "拒绝打别的栈（可能撞上 e1 独立复跑或真实服务）。",
    );
  }
  if (BASE_URL === "") {
    throw new Error(
      `E2E_BASE_URL 未设置：不猜 vite 端口（本路应为 ${EXPECTED_VITE_PORT}）。`,
    );
  }
  let basePort = "";
  try {
    basePort = new URL(BASE_URL).port;
  } catch {
    throw new Error(`E2E_BASE_URL=${BASE_URL} 不是合法 URL。`);
  }
  if (basePort !== EXPECTED_VITE_PORT) {
    throw new Error(
      `E2E_BASE_URL=${BASE_URL} 不是本路分配的 :${EXPECTED_VITE_PORT}；拒绝跑错栈。`,
    );
  }
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function gatewayJson(
  pathname: string,
  init: RequestInit = { method: "GET" },
): Promise<{ response: globalThis.Response; text: string; json: unknown }> {
  const response = await fetch(`${GATEWAY_BASE}${pathname}`, init);
  const text = await response.text();
  let json: unknown = null;
  try {
    json = text === "" ? null : JSON.parse(text);
  } catch {
    json = null;
  }
  return { response, text, json };
}

/**
 * fixture 节点的摆放格（3 列 × 3 行，左上起；列距 520、行距 240，均为**画布流坐标**）。
 *
 * Why 要摆：服务端落位会随画布上已有节点漂；节点一多，新节点会落到右下角 MiniMap
 * 下面，节点浮出的「标签」钮被 MiniMap 拦截（`subtree intercepts pointer events`）。
 * 摆到左上网格既避开 MiniMap（右下）与画布浮钮（底部中央），又让快选面板（向右开）
 * 不出屏。
 *
 * ★ Why 列距必须 ≥ 520（C 组复核退回的硬伤）：挑选面板从节点右缘向右开
 * （`left: calc(100% + 52px)` + 168px 宽 ≈ 220 流坐标），旧的 240 列距会让**前一个
 * fixture 的面板/浮层盖到下一个 fixture 的节点上**；选中节点提升层级后互相拦截，
 * `canvas.node-tag-trigger` 主链会红。520 列距 ＋ 行距 240 后，任一 fixture 的
 * 面板都落在本格右侧的空地里，碰不到相邻格。
 *
 * ★★ Why 第 9 个 fixture 起一律放**第 4 行第 1 列（左下）**（e1 2026-10-17 空根重验）：
 * 3×3 的右下格（1080,520）在**空隔离根首跑**的 fitView 下正好落到画布右下、压在
 * MiniMap 上——节点胶囊的 hover（`canvas.node-tag-label`）会被 MiniMap SVG 拦截，
 * 多出一条非 P-27 的红。右下格整格弃用；额外 fixture 放左下（远离右下 MiniMap 与
 * 底部中央浮钮）。跨测试复用同一格是安全的：新节点在数组末尾（最上层），且各测试
 * 串行、不共用页面。
 */
const FIXTURE_GRID_COLUMNS = 3;
const FIXTURE_GRID_ROW_GAP = 240;
const FIXTURE_EXTRA_ROW = 3;

function nextFixturePosition(): { x: number; y: number } {
  const index = fixturePositionIndex;
  fixturePositionIndex += 1;
  // 3×3 的最后一格（index 8 = 第 9 个 fixture，右下 1080,520）整格弃用；
  // 从它起一律放左下（第 4 行第 1 列）。
  if (index >= FIXTURE_GRID_COLUMNS * FIXTURE_EXTRA_ROW - 1) {
    return { x: 40, y: 40 + FIXTURE_EXTRA_ROW * FIXTURE_GRID_ROW_GAP };
  }
  return {
    x: 40 + (index % FIXTURE_GRID_COLUMNS) * 520,
    y: 40 + Math.floor(index / FIXTURE_GRID_COLUMNS) * FIXTURE_GRID_ROW_GAP,
  };
}

/** 建一个真文本节点（真 `.md` 落工作区根 + 真 vault 行 + 真画布节点）。 */
async function createTextNodeFixture(label: string): Promise<NodeFixture> {
  const content = `r6 ${label} ${RUN_TOKEN} ${Date.now()}`;
  const { response, text, json } = await gatewayJson("/api/canvas/text-node", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content, name: `r6-${label}-${RUN_TOKEN}` }),
  });
  expect(response.status, `POST /api/canvas/text-node 失败：${text}`).toBe(201);
  const payload = json as { nodeId?: unknown; assetId?: unknown; path?: unknown } | null;
  if (
    payload === null ||
    typeof payload.nodeId !== "string" ||
    payload.nodeId === "" ||
    typeof payload.assetId !== "string" ||
    payload.assetId === "" ||
    typeof payload.path !== "string" ||
    payload.path === ""
  ) {
    throw new Error(`text-node 回体缺 nodeId/assetId/path：${text}`);
  }
  // 摆到左上网格（见 `nextFixturePosition` 的 Why）。
  const position = nextFixturePosition();
  await mutateCanvasFixture((canvas) => {
    const node = canvas.nodes.find((candidate) => candidate.id === payload.nodeId);
    if (node === undefined) throw new Error(`画布上找不到刚建的节点 ${payload.nodeId}`);
    node.positions = { ...(node.positions ?? {}), workflow: position };
  });
  return { nodeId: payload.nodeId, assetId: payload.assetId, path: payload.path };
}

async function getTagRegistryViaApi(): Promise<TagRegistryLike> {
  const { response, text, json } = await gatewayJson("/api/canvas/tag-registry");
  expect(response.status, `GET /api/canvas/tag-registry 失败：${text}`).toBe(200);
  const registry = (json as { registry?: TagRegistryLike } | null)?.registry;
  if (!registry || !Array.isArray(registry.tags)) {
    throw new Error(`tag-registry 回体缺 registry.tags：${text}`);
  }
  return registry;
}

/** 建一个**关键字**标签（真 POST；返回新 id 与回包名册）。 */
async function createKeywordTagViaApi(
  name: string,
): Promise<{ tagId: string; registry: TagRegistryLike }> {
  const current = await getTagRegistryViaApi();
  const { response, text, json } = await gatewayJson("/api/canvas/tags", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ name, kind: "keyword", revision: current.revision }),
  });
  expect(response.status, `POST /api/canvas/tags 失败：${text}`).toBe(201);
  const payload = json as { tag?: { id?: unknown }; registry?: TagRegistryLike } | null;
  const tagId = payload?.tag?.id;
  if (typeof tagId !== "string" || tagId === "" || !payload?.registry) {
    throw new Error(`create tag 回体缺 tag.id/registry：${text}`);
  }
  return { tagId, registry: payload.registry };
}

/** 给一条资产贴/摘一个标签（真 PATCH；返回回执 `updatedAssets`）。 */
async function mutateAssetTagViaApi(
  assetId: string,
  tagId: string,
  operation: "assign" | "remove",
): Promise<{ id: string; tagIds: string[] }[]> {
  const { response, text, json } = await gatewayJson("/api/assets/tags/mutations/batch", {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ assetIds: [assetId], tagId, operation }),
  });
  expect(response.status, `PATCH assets/tags/mutations/batch 失败：${text}`).toBe(200);
  const updated = (json as { updatedAssets?: { id: string; tagIds: string[] }[] } | null)
    ?.updatedAssets;
  if (!Array.isArray(updated)) {
    throw new Error(`mutations 回体缺 updatedAssets：${text}`);
  }
  return updated;
}

async function readCanvasWithVersion(): Promise<{ canvas: CanvasDocLike; version: string }> {
  const response = await fetch(`${GATEWAY_BASE}/api/canvas`);
  const text = await response.text();
  expect(response.status, `GET /api/canvas 失败：${text}`).toBe(200);
  const version = response.headers.get(CANVAS_VERSION_HEADER) ?? "";
  expect(version, "GET /api/canvas 缺版本凭证头——后续保存会 409").not.toBe("");
  const canvas = JSON.parse(text) as CanvasDocLike;
  expect(Array.isArray(canvas.nodes), "GET /api/canvas 回体缺 nodes 数组").toBe(true);
  return { canvas, version };
}

/** 用真画布保存口改一次 fixture（带 base-version），并回读确认。 */
async function mutateCanvasFixture(mutate: (canvas: CanvasDocLike) => void): Promise<void> {
  const { canvas, version } = await readCanvasWithVersion();
  mutate(canvas);
  const response = await fetch(`${GATEWAY_BASE}/api/canvas`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      [CANVAS_BASE_VERSION_HEADER]: version,
    },
    body: JSON.stringify(canvas),
  });
  const text = await response.text();
  expect(response.status, `POST /api/canvas（fixture）失败：${text}`).toBe(201);
}

/**
 * 给节点写 `data.tagIds` 同步副本（真画布保存口）。
 *
 * 为什么必须先造这个键：`applyAssetTagUpdatesToNodes` 只动**本来就带** `data.tagIds`
 * 的节点（`assetTagSync.ts:111`）；不带上它，第 10 跳结构上不可达。
 */
async function seedNodeTagIds(nodeId: string, tagIds: readonly string[]): Promise<void> {
  await mutateCanvasFixture((canvas) => {
    const node = canvas.nodes.find((candidate) => candidate.id === nodeId);
    if (!node) throw new Error(`画布上找不到刚建的节点 ${nodeId}`);
    node.data = { ...(node.data ?? {}), tagIds: [...tagIds] };
  });
  const after = await readCanvasWithVersion();
  const saved = after.canvas.nodes.find((node) => node.id === nodeId);
  expect(saved?.data?.tagIds, "写回的 data.tagIds 没有被服务端保留").toEqual([...tagIds]);
}

/** 去掉/改写节点根上的 `assetId`（仅用于 pick 失败支；trigger 死点支已退役）。 */
async function rewriteNodeAssetId(
  nodeId: string,
  assetId: string | null,
): Promise<void> {
  await mutateCanvasFixture((canvas) => {
    const node = canvas.nodes.find((candidate) => candidate.id === nodeId);
    if (!node) throw new Error(`画布上找不到刚建的节点 ${nodeId}`);
    if (assetId === null) {
      delete node.assetId;
      if (node.data) delete node.data.assetId;
    } else {
      node.assetId = assetId;
    }
  });
}

// ── 真 SQLite 读/写（跑测侧另起 node 进程；WAL 库需要 readOnly→普通两级）────

const DB_QUERY_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]%OPTS%);",
  "const row=db.prepare(process.argv[2]).get(...process.argv.slice(3));",
  "db.close();",
  "process.stdout.write(JSON.stringify(row ?? null));",
].join("");

const DB_WRITE_SCRIPT = [
  "const {DatabaseSync}=require('node:sqlite');",
  "const db=new DatabaseSync(process.argv[1]);",
  "db.exec('PRAGMA busy_timeout=5000');",
  "db.prepare(process.argv[2]).run(...process.argv.slice(3));",
  "db.close();",
].join("");

function runDbQuery(
  paths: IsolatedPaths,
  sql: string,
  params: readonly string[] = [],
): Record<string, unknown> | null {
  if (!fs.existsSync(paths.workspaceDb)) {
    throw new Error(`工作区索引库不存在：${paths.workspaceDb}`);
  }
  const run = (options: string): string =>
    execFileSync(
      process.execPath,
      ["-e", DB_QUERY_SCRIPT.replace("%OPTS%", options), paths.workspaceDb, sql, ...params],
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
        `工作区索引库连接失败（readOnly 与普通连接都失败，不是“行不存在”）：` +
          `readOnly=${String(readOnlyError)}；plain=${String(plainError)}`,
      );
    }
  }
  return JSON.parse(raw) as Record<string, unknown> | null;
}

function runDbWrite(paths: IsolatedPaths, sql: string, params: readonly string[] = []): void {
  assertInsideIsolationRoot(paths.workspaceDb, "workspaceDb(fixture write)");
  execFileSync(process.execPath, ["-e", DB_WRITE_SCRIPT, paths.workspaceDb, sql, ...params], {
    encoding: "utf8",
  });
}

/** 读资产的 `metadata.tagIds`；行不在回 `null`（与“空数组”分开）。 */
function readAssetTagIds(paths: IsolatedPaths, assetId: string): string[] | null {
  const row = runDbQuery(paths, "SELECT metadata FROM assets WHERE id = ?", [assetId]);
  if (row === null) return null;
  const raw = row.metadata;
  if (typeof raw !== "string") return [];
  const metadata = JSON.parse(raw) as Record<string, unknown>;
  const tagIds = metadata.tagIds;
  return Array.isArray(tagIds) ? (tagIds.filter((value) => typeof value === "string") as string[]) : [];
}

/** 读名册那一键（库里原样）。 */
function readRegistryFromDb(paths: IsolatedPaths): TagRegistryLike | null {
  const row = runDbQuery(paths, "SELECT value FROM workspace_meta WHERE key = ?", [
    TAG_REGISTRY_META_KEY,
  ]);
  if (row === null || typeof row.value !== "string") return null;
  return JSON.parse(row.value) as TagRegistryLike;
}

/** 直读 `canvas.json` 里的节点。 */
function readCanvasNode(canvasJson: string, nodeId: string): CanvasNodeLike | null {
  const doc = JSON.parse(fs.readFileSync(canvasJson, "utf8")) as CanvasDocLike;
  return doc.nodes.find((candidate) => candidate.id === nodeId) ?? null;
}

/** 直读 `canvas.json` 里某节点的 `data.tagIds`；节点/键不在回 `null`。 */
function readCanvasNodeTagIds(canvasJson: string, nodeId: string): string[] | null {
  const node = readCanvasNode(canvasJson, nodeId);
  const tagIds = node?.data?.tagIds;
  return Array.isArray(tagIds) ? (tagIds.filter((value) => typeof value === "string") as string[]) : null;
}

// ── 页面内证据：窗口事件录制（观察真实事件，不替身）─────────────────────

async function installTagSyncRecorder(page: Page): Promise<void> {
  await page.evaluate(() => {
    const scope = window as unknown as { __r6TagSyncEvents?: unknown[] };
    scope.__r6TagSyncEvents = [];
    window.addEventListener("stardust:canvas-asset-tags-updated", (event) => {
      scope.__r6TagSyncEvents?.push((event as CustomEvent).detail);
    });
  });
}

function hasTagSyncEvent(events: unknown, assetId: string, expectedTagIds: readonly string[]): boolean {
  if (!Array.isArray(events)) return false;
  return events.some((detail) => {
    if (!Array.isArray(detail)) return false;
    return detail.some((item) => {
      if (item === null || typeof item !== "object") return false;
      const record = item as { id?: unknown; tagIds?: unknown };
      if (record.id !== assetId || !Array.isArray(record.tagIds)) return false;
      const tagIds = record.tagIds as unknown[];
      return (
        tagIds.length === expectedTagIds.length &&
        expectedTagIds.every((tagId, index) => tagIds[index] === tagId)
      );
    });
  });
}

async function readTagSyncEvents(page: Page): Promise<unknown> {
  return page.evaluate(() => {
    const scope = window as unknown as { __r6TagSyncEvents?: unknown[] };
    return scope.__r6TagSyncEvents ?? [];
  });
}

function collectConsoleMessages(page: Page): string[] {
  const messages: string[] = [];
  page.on("console", (message) => messages.push(message.text()));
  return messages;
}

function countRequests(page: Page, predicate: (request: Request) => boolean): () => number {
  let count = 0;
  page.on("request", (request) => {
    if (predicate(request)) count += 1;
  });
  return () => count;
}

// ── 请求身份谓词（响应身份匹配；不许只匹配 URL 前缀）────────────────────

function pathnameOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return url;
  }
}

/**
 * 浏览器侧路径 → 网关侧路径。
 *
 * 页面所有请求都经 vite 的 `/canvas-api` 前缀代理（`vite.config.ts` 的 rewrite 只在
 * 代理侧发生，Playwright 看到的是**浏览器发出的 URL**）⇒ `pathnameOf` 拿到的是
 * `/canvas-api/api/...`。请求身份谓词必须按剥完前缀的那一份比较，否则一条都匹配不上。
 */
function apiPathnameOf(url: string): string {
  const pathname = pathnameOf(url);
  return pathname.startsWith("/canvas-api") ? pathname.slice("/canvas-api".length) : pathname;
}

function isAssetTagMutationRequest(
  request: Request,
  assetId: string,
  tagId: string,
  operation?: "assign" | "remove",
): boolean {
  if (!request.url().includes("/api/assets/tags/mutations/batch")) return false;
  if (request.method() !== "PATCH") return false;
  let body: unknown;
  try {
    body = request.postDataJSON();
  } catch {
    return false;
  }
  if (body === null || typeof body !== "object") return false;
  const record = body as { assetIds?: unknown; tagId?: unknown; operation?: unknown };
  return (
    Array.isArray(record.assetIds) &&
    record.assetIds.includes(assetId) &&
    record.tagId === tagId &&
    (operation === undefined || record.operation === operation)
  );
}

function isAssetTagMutationResponse(
  response: Response,
  assetId: string,
  tagId: string,
  operation?: "assign" | "remove",
): boolean {
  return isAssetTagMutationRequest(response.request(), assetId, tagId, operation);
}

/** 本次身份：POST /api/canvas，且 body 里该节点的 `data.tagIds` 含目标 tagId。 */
function isCanvasSaveRequest(request: Request, nodeId: string, tagId: string): boolean {
  if (request.method() !== "POST") return false;
  if (apiPathnameOf(request.url()) !== "/api/canvas") return false;
  let body: unknown;
  try {
    body = request.postDataJSON();
  } catch {
    return false;
  }
  if (body === null || typeof body !== "object") return false;
  const nodes = (body as { nodes?: unknown }).nodes;
  if (!Array.isArray(nodes)) return false;
  return nodes.some((node) => {
    if (node === null || typeof node !== "object") return false;
    const record = node as { id?: unknown; data?: unknown };
    if (record.id !== nodeId || record.data === null || typeof record.data !== "object") {
      return false;
    }
    const tagIds = (record.data as { tagIds?: unknown }).tagIds;
    return Array.isArray(tagIds) && tagIds.includes(tagId);
  });
}

/** 本次身份：POST /api/canvas，且 body 里该节点**没有** `tagIds` 键（remove 末跳）。 */
function isCanvasSaveWithoutTagIds(request: Request, nodeId: string): boolean {
  if (request.method() !== "POST") return false;
  if (apiPathnameOf(request.url()) !== "/api/canvas") return false;
  let body: unknown;
  try {
    body = request.postDataJSON();
  } catch {
    return false;
  }
  if (body === null || typeof body !== "object") return false;
  const nodes = (body as { nodes?: unknown }).nodes;
  if (!Array.isArray(nodes)) return false;
  return nodes.some((node) => {
    if (node === null || typeof node !== "object") return false;
    const record = node as { id?: unknown; data?: unknown };
    if (record.id !== nodeId) return false;
    if (record.data === null || typeof record.data !== "object") return true;
    return !Object.prototype.hasOwnProperty.call(record.data, "tagIds");
  });
}

// ── 页面动作 ─────────────────────────────────────────────────────────────

async function bootCanvas(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  await expect(page.locator('[data-action-ui-id="global-search.trigger"]')).toBeVisible();
}

/** 选中一个节点并返回它的 React Flow 包装盒。 */
async function selectNode(page: Page, nodeId: string): Promise<Locator> {
  const node = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(node).toBeVisible();
  await node.click({ position: { x: 12, y: 10 } });
  return node;
}

/** 打开画布浮钮菜单 → 「管理标签」，返回面板根（并等真名册到位＋焦点归还落定）。 */
async function openTagManager(page: Page): Promise<Locator> {
  await page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]').click();
  await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();
  const panel = page.locator('[data-action-ui-id="canvas.tag-manager"]');
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-loaded", "true");
  // ★ Radix 下拉关闭后会把焦点**异步**还给触发钮。若这一下晚于面板内输入框的
  // autoFocus，会把「新建关键词」的输入框当场 blur 掉 ⇒ `onBlur` 以空名调用
  // `handleCreate` ⇒ `setCreating(false)`，新建行 200ms 内自己消失（2026-10-17 实测
  // 复现：input 出现 → 200ms 后 activeElement 变成 `canvas.tool-dock-trigger`）。
  // 所以先把「焦点已归还」等出来，再做面板内交互——否则 create-input 用例会抖。
  await expect
    .poll(
      () =>
        page.evaluate(
          () => document.activeElement?.getAttribute("data-action-ui-id") ?? "",
        ),
      { timeout: 5_000 },
    )
    .toBe("canvas.tool-dock-trigger");
  return panel;
}

function managerRow(panel: Locator, tagId: string): Locator {
  return panel.locator(
    `[data-action-ui-id="canvas.tag-manager-row"][data-tag-id="${tagId}"]`,
  );
}

/** 等画布的视口变换与目标节点盒子**连续两次读数一致**（fitView / 测量都是异步的）。 */
async function waitForCanvasLayoutSettled(page: Page, node: Locator): Promise<void> {
  let last = "";
  await expect
    .poll(
      async () => {
        const viewport = await page.evaluate(() => {
          const element = document.querySelector(".react-flow__viewport");
          return element === null ? "" : getComputedStyle(element).transform;
        });
        const box = await node.boundingBox();
        const snapshot = `${viewport}|${JSON.stringify(box)}`;
        const stable = snapshot === last;
        last = snapshot;
        return stable;
      },
      { timeout: 8_000, intervals: [150, 150, 150, 300] },
    )
    .toBe(true);
}

// ── 共享状态 ─────────────────────────────────────────────────────────────

let paths: IsolatedPaths;

test.beforeAll(async () => {
  paths = resolveIsolatedPaths();
  assertPorts();
  const probe = await fetch(`${GATEWAY_BASE}/api/canvas`);
  expect(probe.status, `网关 ${GATEWAY_BASE}/api/canvas 不可用`).toBe(200);
  expect(fs.existsSync(paths.workspaceDb), `工作区索引库不在：${paths.workspaceDb}`).toBe(true);
  // eslint-disable-next-line no-console
  console.log(
    `[r6] 写路径读数 workspaceRoot=${paths.workspaceRoot} canvasJson=${paths.canvasJson} workspaceDb=${paths.workspaceDb} gateway=${GATEWAY_BASE} base=${BASE_URL}`,
  );
});

// ════════════════════════════════════════════════════════════════════════
// 1) canvas.tag-picker-item —— 10 跳（样板；已两跑绿）
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.tag-picker-item：点标签 → 写库 → 快照/事件 → 节点同步落盘（10 跳）", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("picker");
  await seedNodeTagIds(fixture.nodeId, []);

  // 认库：网关写的库必须就是跑测侧要读的这份（先认库，再断言）。
  await expect
    .poll(() => readAssetTagIds(paths, fixture.assetId), { timeout: 10_000 })
    .toEqual([]);

  const mtimeBefore = fs.statSync(paths.canvasJson).mtimeMs;

  await bootCanvas(page);
  const node = await selectNode(page, fixture.nodeId);
  const trigger = node.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await expect(trigger).toBeVisible();

  await trigger.click();
  const panel = node.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(panel).toBeVisible();
  const item = panel.locator(
    `[data-action-ui-id="canvas.tag-picker-item"][data-tag-id="${COLOR_RED}"]`,
  );
  await expect(item).toBeVisible({ timeout: 10_000 });
  await expect(item).toHaveAttribute("aria-pressed", "false");
  // P-164：快选条目给**文字名**（预置 color:red ＝「人物」），不是内部 id。
  await expect(item).toContainText("人物");
  await expect(item).not.toContainText("color:red");

  await installTagSyncRecorder(page);

  const mutationRequestPromise = page.waitForRequest((request) =>
    isAssetTagMutationRequest(request, fixture.assetId, COLOR_RED, "assign"),
  );
  const mutationResponsePromise = page.waitForResponse((response) =>
    isAssetTagMutationResponse(response, fixture.assetId, COLOR_RED, "assign"),
  );
  const saveRequestPromise = page.waitForRequest(
    (request) => isCanvasSaveRequest(request, fixture.nodeId, COLOR_RED),
    { timeout: 30_000 },
  );
  const saveResponsePromise = page.waitForResponse(
    (response) => isCanvasSaveRequest(response.request(), fixture.nodeId, COLOR_RED),
    { timeout: 30_000 },
  );

  await item.click();

  const mutationRequest = await mutationRequestPromise;
  expect(mutationRequest.postDataJSON()).toEqual({
    assetIds: [fixture.assetId],
    tagId: COLOR_RED,
    operation: "assign",
  });

  const mutationResponse = await mutationResponsePromise;
  expect(mutationResponse.status()).toBe(200);
  expect(await mutationResponse.json()).toEqual({
    ok: true,
    updatedAssets: [{ id: fixture.assetId, tagIds: [COLOR_RED] }],
  });

  await expect
    .poll(() => readAssetTagIds(paths, fixture.assetId), { timeout: 10_000 })
    .toEqual([COLOR_RED]);

  await expect(item).toHaveAttribute("aria-pressed", "true");
  const pill = node.locator(
    `[data-action-ui-id="canvas.node-tag-label"][data-tag-id="${COLOR_RED}"]`,
  );
  await expect(pill).toBeVisible();

  await expect
    .poll(
      async () => hasTagSyncEvent(await readTagSyncEvents(page), fixture.assetId, [COLOR_RED]),
      { timeout: 10_000 },
    )
    .toBe(true);

  const saveRequest = await saveRequestPromise;
  const saveBody = saveRequest.postDataJSON() as CanvasDocLike;
  const savedNode = saveBody.nodes.find((candidate) => candidate.id === fixture.nodeId);
  expect(savedNode?.data?.tagIds).toEqual([COLOR_RED]);
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status()).toBe(201);

  await expect
    .poll(() => readCanvasNodeTagIds(paths.canvasJson, fixture.nodeId), { timeout: 10_000 })
    .toEqual([COLOR_RED]);
  expect(fs.statSync(paths.canvasJson).mtimeMs).toBeGreaterThan(mtimeBefore);
});

// ════════════════════════════════════════════════════════════════════════
// 1b) canvas.node-tag-create —— P-164：新建关键词并立即贴到当前资产
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.node-tag-create：新建关键词 → POST tags → 立即 assign 到当前资产", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("create-keyword");
  await seedNodeTagIds(fixture.nodeId, []);
  const name = `kw${RUN_TOKEN}`;
  const registryBefore = await getTagRegistryViaApi();

  await bootCanvas(page);
  const node = await selectNode(page, fixture.nodeId);
  const trigger = node.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await trigger.click();
  const panel = node.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(panel).toBeVisible();

  await panel.locator('[data-action-ui-id="canvas.node-tag-create"]').click();
  const input = panel.locator('[data-action-ui-id="canvas.node-tag-create-input"]');
  await expect(input).toBeVisible();
  await input.fill(name);

  const createRequestPromise = page.waitForRequest(
    (request) =>
      request.method() === "POST" && apiPathnameOf(request.url()) === "/api/canvas/tags",
  );
  const createResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      apiPathnameOf(response.url()) === "/api/canvas/tags",
  );
  const assignRequestPromise = page.waitForRequest((request) => {
    if (request.method() !== "PATCH") return false;
    if (apiPathnameOf(request.url()) !== "/api/assets/tags/mutations/batch") return false;
    const body = request.postDataJSON() as { assetIds?: unknown; operation?: unknown };
    return (
      body.operation === "assign" &&
      Array.isArray(body.assetIds) &&
      body.assetIds.includes(fixture.assetId)
    );
  });

  await page.keyboard.press("Enter");

  // 第 1 跳：建关键词 = DTO 三键（原名册 revision）。
  const createRequest = await createRequestPromise;
  expect(createRequest.postDataJSON()).toEqual({
    name,
    kind: "keyword",
    revision: registryBefore.revision,
  });
  const createResponse = await createResponsePromise;
  expect(createResponse.status()).toBe(201);
  const created = (await createResponse.json()) as {
    tag?: { id?: string; name?: string };
    registry?: TagRegistryLike;
  };
  const tagId = created.tag?.id;
  expect(typeof tagId).toBe("string");
  expect(created.registry?.tags.some((tag) => tag.id === tagId)).toBe(true);

  // 第 2 跳：建完立即贴到当前资产——出网体仍是白名单三键，不拼整份 tagIds。
  const assignRequest = await assignRequestPromise;
  expect(assignRequest.postDataJSON()).toEqual({
    assetIds: [fixture.assetId],
    tagId,
    operation: "assign",
  });

  // 第 3 跳：落库 + 面板出现**文字名**（不是内部 id）。
  await expect
    .poll(() => readAssetTagIds(paths, fixture.assetId), { timeout: 10_000 })
    .toContain(tagId);
  const createdRow = panel.locator(
    `[data-action-ui-id="canvas.tag-picker-item"][data-tag-id="${tagId}"]`,
  );
  await expect(createdRow).toBeVisible();
  await expect(createdRow).toContainText(name);
  await expect(createdRow).toHaveAttribute("aria-pressed", "true");
});

// ════════════════════════════════════════════════════════════════════════
// 2) canvas.node-tag-remove —— 10 跳
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.node-tag-remove：胶囊 × → 摘标签 → 写库 → 同步删键落盘（10 跳）", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("remove");
  await mutateAssetTagViaApi(fixture.assetId, COLOR_RED, "assign");
  await seedNodeTagIds(fixture.nodeId, [COLOR_RED]);
  await expect
    .poll(() => readAssetTagIds(paths, fixture.assetId), { timeout: 10_000 })
    .toEqual([COLOR_RED]);

  const mtimeBefore = fs.statSync(paths.canvasJson).mtimeMs;

  await bootCanvas(page);
  const node = await selectNode(page, fixture.nodeId);
  const pill = node.locator(
    `[data-action-ui-id="canvas.node-tag-label"][data-tag-id="${COLOR_RED}"]`,
  );
  await expect(pill).toBeVisible();
  await pill.hover();
  const removeButton = pill.locator('[data-action-ui-id="canvas.node-tag-remove"]');
  await expect(removeButton).toBeVisible();

  await installTagSyncRecorder(page);

  const mutationRequestPromise = page.waitForRequest((request) =>
    isAssetTagMutationRequest(request, fixture.assetId, COLOR_RED, "remove"),
  );
  const mutationResponsePromise = page.waitForResponse((response) =>
    isAssetTagMutationResponse(response, fixture.assetId, COLOR_RED, "remove"),
  );
  const saveRequestPromise = page.waitForRequest(
    (request) => isCanvasSaveWithoutTagIds(request, fixture.nodeId),
    { timeout: 30_000 },
  );
  const saveResponsePromise = page.waitForResponse(
    (response) => isCanvasSaveWithoutTagIds(response.request(), fixture.nodeId),
    { timeout: 30_000 },
  );

  await removeButton.click();
  // P-15（2026-10-18）：摘标签先弹活确认，点确认才发 PATCH。
  await page.getByTestId("canvas.node-tag-remove-confirm").click();

  // 第 1–3 跳：胶囊 × → useNodeTagRemoval → removeAssetTag → PATCH（operation 恒 remove）。
  const mutationRequest = await mutationRequestPromise;
  expect(mutationRequest.postDataJSON()).toEqual({
    assetIds: [fixture.assetId],
    tagId: COLOR_RED,
    operation: "remove",
  });

  // 第 4 跳：回执（剥过之后那一份）。
  const mutationResponse = await mutationResponsePromise;
  expect(mutationResponse.status()).toBe(200);
  expect(await mutationResponse.json()).toEqual({
    ok: true,
    updatedAssets: [{ id: fixture.assetId, tagIds: [] }],
  });

  // 第 4 跳落库证据：直连 SQLite（`tagIds` 键整个被删，读作空表）。
  await expect
    .poll(() => readAssetTagIds(paths, fixture.assetId), { timeout: 10_000 })
    .toEqual([]);

  // 第 5 跳：store 快照 → 胶囊消失。
  await expect(pill).toHaveCount(0);

  // 第 6 跳：窗口事件（detail 的 tagIds 是空表）。
  await expect
    .poll(
      async () => hasTagSyncEvent(await readTagSyncEvents(page), fixture.assetId, []),
      { timeout: 10_000 },
    )
    .toBe(true);

  // 第 7–9 跳：节点同步删键 → 防抖 → 真 POST /api/canvas（body 里该节点没有 tagIds 键）。
  const saveRequest = await saveRequestPromise;
  const saveBody = saveRequest.postDataJSON() as CanvasDocLike;
  const savedNode = saveBody.nodes.find((candidate) => candidate.id === fixture.nodeId);
  expect(savedNode?.data && Object.prototype.hasOwnProperty.call(savedNode.data, "tagIds")).toBe(
    false,
  );
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status()).toBe(201);

  // 第 10 跳：落盘后节点 `data.tagIds` 键不存在。
  await expect
    .poll(() => readCanvasNode(paths.canvasJson, fixture.nodeId) !== null, { timeout: 10_000 })
    .toBe(true);
  const onDisk = readCanvasNode(paths.canvasJson, fixture.nodeId);
  expect(onDisk?.data && Object.prototype.hasOwnProperty.call(onDisk.data, "tagIds")).toBe(false);
  expect(fs.statSync(paths.canvasJson).mtimeMs).toBeGreaterThan(mtimeBefore);
});

// ════════════════════════════════════════════════════════════════════════
// 3) canvas.node-tag-trigger —— 3 跳（正常支；无 assetId 死点已退役）
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.node-tag-trigger：选中 → 开/合挑选面板", async ({
  page,
}) => {
  const normal = await createTextNodeFixture("trigger-normal");

  await bootCanvas(page);

  // 正常支：触发钮 → setPickerOpen(true) → `pickerOpen && canPick` 渲染面板。
  const normalNode = await selectNode(page, normal.nodeId);
  const normalTrigger = normalNode.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await expect(normalTrigger).toBeVisible();
  await expect(normalTrigger).toHaveAttribute("aria-expanded", "false");

  await normalTrigger.click();
  await expect(normalTrigger).toHaveAttribute("aria-expanded", "true");
  const normalPanel = normalNode.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(normalPanel).toBeVisible();

  await normalTrigger.click();
  await expect(normalTrigger).toHaveAttribute("aria-expanded", "false");
  await expect(normalPanel).toHaveCount(0);
  // 无 assetId 的死点分支已退役：当前画布加载会把 assetId 投回节点，测试夹具
  // 删除 assetId 后仍会被产品补回 ⇒ "无 assetId ⇒ 无钮"不再可达，删该段。
});

// ════════════════════════════════════════════════════════════════════════
// 4) canvas.tag-picker-close —— 2 跳
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.tag-picker-close：面板 × → onClose → setPickerOpen(false)（2 跳）", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("picker-close");
  await bootCanvas(page);
  const node = await selectNode(page, fixture.nodeId);
  const trigger = node.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await trigger.click();
  const panel = node.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(panel).toBeVisible();

  // UI-only：关面板全程不应有新标签请求（防止“关闭顺手写一次”的回归）。
  const mutationCount = countRequests(
    page,
    (request) =>
      request.url().includes("/api/assets/tags/mutations/batch") ||
      apiPathnameOf(request.url()) === "/api/canvas/tags",
  );

  await panel.locator('[data-action-ui-id="canvas.tag-picker-close"]').click();
  await expect(panel).toHaveCount(0);
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await page.waitForTimeout(400);
  expect(mutationCount()).toBe(0);
});

// ════════════════════════════════════════════════════════════════════════
// 5) canvas.tag-filter-clear —— 1 跳
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.tag-filter-clear：清除筛选 → 结果区收起（1 跳）", async ({ page }) => {
  const fixture = await createTextNodeFixture("filter");
  await mutateAssetTagViaApi(fixture.assetId, COLOR_RED, "assign");

  await bootCanvas(page);
  const panel = await openTagManager(page);
  const row = managerRow(panel, COLOR_RED);
  await expect(row).toBeVisible();
  const countCell = row.locator('[data-action-ui-id="canvas.tag-manager-asset-count"]');
  await expect(countCell).toContainText(/\d+/);
  await countCell.click();

  const result = panel.locator('[data-action-ui-id="canvas.tag-filter-result"]');
  await expect(result).toBeVisible();
  await expect(
    panel.locator(
      `[data-action-ui-id="canvas.tag-filter-item"][data-asset-id="${fixture.assetId}"]`,
    ),
  ).toBeVisible();

  await panel.locator('[data-action-ui-id="canvas.tag-filter-clear"]').click();
  await expect(result).toHaveCount(0);
  // 行还在（清除只收结果区，不动名册/行）。
  await expect(row).toBeVisible();
});

// ════════════════════════════════════════════════════════════════════════
// 6) canvas.tag-manager-create-input —— 5 跳（成功支＋重名短路支）
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.tag-manager-create-input：回车建关键词 → 写库＋上屏；重名短路不发请求（5 跳）", async ({
  page,
}) => {
  const name = `in${RUN_TOKEN}`;
  const registryBefore = await getTagRegistryViaApi();

  await bootCanvas(page);
  const panel = await openTagManager(page);
  await panel.locator('[data-action-ui-id="canvas.tag-manager-new"]').click();
  const input = panel.locator('[data-action-ui-id="canvas.tag-manager-create-input"]');
  await expect(input).toBeVisible();

  const postCounter = countRequests(
    page,
    (request) =>
      request.method() === "POST" && apiPathnameOf(request.url()) === "/api/canvas/tags",
  );

  const createRequestPromise = page.waitForRequest(
    (request) =>
      request.method() === "POST" && apiPathnameOf(request.url()) === "/api/canvas/tags",
  );
  const createResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" && apiPathnameOf(response.url()) === "/api/canvas/tags",
  );

  await input.fill(name);
  // 用 page.keyboard 而不是 input.press：Enter 的 keydown 会让 `setCreating(false)`
  // 当场卸载这个 input，`locator.press` 会把「元素被卸载」当失败重试到超时
  // （2026-10-17 实跑：请求已 201、标签已建，测试却红在 press）。键盘事件发给
  // 当前焦点元素，不持有 locator 句柄。
  await page.keyboard.press("Enter");

  // 第 1 跳：回车 → handleCreate（空/重名/超长短路不在此支）。
  const createRequest = await createRequestPromise;
  const body = createRequest.postDataJSON() as {
    name?: string;
    kind?: string;
    revision?: number;
  };
  // 第 2 跳：真 POST，体是 DTO 白名单三键。
  expect(body).toEqual({ name, kind: "keyword", revision: registryBefore.revision });

  // 第 3 跳：后端写 `canvas_tags` 并回新名册。
  const createResponse = await createResponsePromise;
  expect(createResponse.status()).toBe(201);
  const payload = (await createResponse.json()) as {
    tag?: { id?: string; name?: string; kind?: string };
    registry?: TagRegistryLike;
  };
  const newTagId = payload.tag?.id ?? "";
  expect(newTagId.startsWith("keyword:")).toBe(true);
  expect(payload.tag?.name).toBe(name);
  expect(payload.registry?.tags.some((tag) => tag.id === newTagId)).toBe(true);

  const dbRegistry = readRegistryFromDb(paths);
  expect(dbRegistry?.tags.some((tag) => tag.id === newTagId && tag.name === name)).toBe(true);

  // 第 4 跳：applyMutation 采纳回包 → 新行上屏，新建行收起。
  await expect(managerRow(panel, newTagId)).toBeVisible();
  // ⚠️ 别用 `[data-tag-id=…] input` 判“新建行收起”：数据行自带**改名输入框**
  // （`data-tag-name-input`），那样会永远判不过。判的是新建行容器本身。
  await expect(panel.locator('[data-action-ui-id="canvas.tag-manager-create-row"]')).toHaveCount(0);

  // 短路支（第 1 跳的另一半）：重名 → 不发请求，只落状态行。
  await panel.locator('[data-action-ui-id="canvas.tag-manager-new"]').click();
  const secondInput = panel.locator('[data-action-ui-id="canvas.tag-manager-create-input"]');
  await expect(secondInput).toBeVisible();
  const postsBeforeDuplicate = postCounter();
  await secondInput.fill("人物"); // 预置 color:red 的已知名（`get_canvas_tag_known_names`）
  await page.keyboard.press("Enter"); // 同上：短路支也会卸载 input
  await expect(panel.locator('[role="status"]')).toContainText("已有同名标签");
  await page.waitForTimeout(600);
  expect(postCounter()).toBe(postsBeforeDuplicate);
  await expect(secondInput).toHaveCount(0);
});

// ════════════════════════════════════════════════════════════════════════
// 7) canvas.tag-manager-drag —— 9 跳（真指针拖拽）
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.tag-manager-drag：拖柄换位 → 预览 → PUT 排序 → 写库（9 跳）", async ({
  page,
}) => {
  const registryBefore = await getTagRegistryViaApi();

  await bootCanvas(page);
  const panel = await openTagManager(page);
  const colorGroup = panel.locator('[data-tag-group="color"]');
  const keywordGroup = panel.locator('[data-tag-group="keyword"]');
  const colorRows = colorGroup.locator('[data-action-ui-id="canvas.tag-manager-row"]');
  const keywordRows = keywordGroup.locator('[data-action-ui-id="canvas.tag-manager-row"]');
  const colorCount = await colorRows.count();
  expect(colorCount).toBeGreaterThanOrEqual(2);
  // W-113：容器行本身也要真的在屏（此前只被多条的 `count/evaluate` 间接碰到）。
  await expect(colorRows.first()).toBeVisible();
  const colorIds = await colorRows.evaluateAll((rows) =>
    rows.map((row) => row.getAttribute("data-tag-id") ?? ""),
  );
  const keywordIds = await keywordRows.evaluateAll((rows) =>
    rows.map((row) => row.getAttribute("data-tag-id") ?? ""),
  );
  const activeId = colorIds[0];
  const overId = colorIds[1];
  const expectedOrder = [overId, activeId, ...colorIds.slice(2), ...keywordIds];

  // P-164：拖拽**只排序**——落地的必须是 PUT order，且一条资产贴标请求都不许发。
  // 与单元层的"拖拽不触发贴标"同一条判据，这里钉真网关。
  const assetMutationCount = countRequests(
    page,
    (request) =>
      request.method() === "PATCH" &&
      apiPathnameOf(request.url()) === "/api/assets/tags/mutations/batch",
  );

  const activeRow = managerRow(panel, activeId);
  const overRow = managerRow(panel, overId);
  const handle = activeRow.locator('[data-action-ui-id="canvas.tag-manager-drag"]');
  const handleBox = await handle.boundingBox();
  const overBox = await overRow.boundingBox();
  expect(handleBox).not.toBeNull();
  expect(overBox).not.toBeNull();
  if (handleBox === null || overBox === null) throw new Error("拖拽几何量不到");

  const reorderRequestPromise = page.waitForRequest(
    (request) =>
      request.method() === "PUT" && apiPathnameOf(request.url()) === "/api/canvas/tags/order",
    { timeout: 20_000 },
  );
  const reorderResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "PUT" &&
      apiPathnameOf(response.url()) === "/api/canvas/tags/order",
    { timeout: 20_000 },
  );

  // 第 1 跳：pointerdown → beginDrag（主键、preventDefault、组隔离）。
  await page.mouse.move(handleBox.x + handleBox.width / 2, handleBox.y + handleBox.height / 2);
  await page.mouse.down();
  // 第 2 跳：过 4px 阈值（超过阈值前不算拖动）。
  await page.mouse.move(handleBox.x + handleBox.width / 2, handleBox.y + handleBox.height / 2 + 6, {
    steps: 1,
  });
  // 第 3 跳：落点 = 组内最近中心 → 预览重排（displayTags）。
  await page.mouse.move(overBox.x + overBox.width / 2, overBox.y + overBox.height / 2, {
    steps: 1,
  });
  await expect(activeRow).toHaveAttribute("data-dragging", "true");
  await expect(colorRows.first()).toHaveAttribute("data-tag-id", overId);

  // 第 4 跳：pointerup → commitReorder → computeReorderedTagIds（同 kind、非原位）。
  await page.mouse.up();

  const reorderRequest = await reorderRequestPromise;
  const reorderBody = reorderRequest.postDataJSON() as {
    tagIds?: string[];
    revision?: number;
  };
  expect(reorderBody.tagIds).toEqual(expectedOrder);
  expect(reorderBody.revision).toBe(registryBefore.revision);

  // 第 5–7 跳：乐观本地序 → 真 PUT → 后端写 `canvas_tags`＋`orderMode:"custom"`。
  const reorderResponse = await reorderResponsePromise;
  expect(reorderResponse.status()).toBe(200);
  const reorderPayload = (await reorderResponse.json()) as { registry?: TagRegistryLike };
  expect(reorderPayload.registry?.tags.map((tag) => tag.id)).toEqual(expectedOrder);

  // 第 8 跳：applyMutation 换名册 → 行序上屏、拖动态消失。
  await expect(colorRows.first()).toHaveAttribute("data-tag-id", overId);
  await expect(activeRow).not.toHaveAttribute("data-dragging", "true");

  // 第 9 跳：库里名册顺序＋orderMode（直连 SQLite）。
  const dbRegistry = readRegistryFromDb(paths);
  expect(dbRegistry?.orderMode).toBe("custom");
  expect(dbRegistry?.tags.map((tag) => tag.id)).toEqual(expectedOrder);

  // P-164 另一半：整场拖拽没有顺手对任何资产贴/摘标签。
  expect(assetMutationCount()).toBe(0);
});

// ════════════════════════════════════════════════════════════════════════
// 8) canvas.tag-manager-keyword-indicator —— 9 跳
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.tag-manager-keyword-indicator：删关键词 → 同事务剥归属 → 同步落盘（9 跳）", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("keyword-delete");
  const keywordName = `del${RUN_TOKEN}`;
  const created = await createKeywordTagViaApi(keywordName);
  await mutateAssetTagViaApi(fixture.assetId, created.tagId, "assign");
  await seedNodeTagIds(fixture.nodeId, [created.tagId]);
  const registry = await getTagRegistryViaApi();
  expect(registry.tags.some((tag) => tag.id === created.tagId)).toBe(true);

  const mtimeBefore = fs.statSync(paths.canvasJson).mtimeMs;

  await bootCanvas(page);
  const panel = await openTagManager(page);
  const row = managerRow(panel, created.tagId);
  await expect(row).toBeVisible();

  const impactCounter = countRequests(page, (request) =>
    request.url().includes(`/api/canvas/tags/${encodeURIComponent(created.tagId)}/impact`),
  );
  await installTagSyncRecorder(page);

  const deleteRequestPromise = page.waitForRequest(
    (request) =>
      request.method() === "DELETE" &&
      apiPathnameOf(request.url()) ===
        `/api/canvas/tags/${encodeURIComponent(created.tagId)}`,
  );
  const deleteResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      apiPathnameOf(response.url()) === `/api/canvas/tags/${encodeURIComponent(created.tagId)}`,
  );
  const saveRequestPromise = page.waitForRequest(
    (request) => isCanvasSaveWithoutTagIds(request, fixture.nodeId),
    { timeout: 30_000 },
  );

  // 第 1 跳：× → 弹活确认（P-15，2026-10-18）→ 点确认才走 handleDelete（无 impact 请求）。
  await row
    .locator('[data-action-ui-id="canvas.tag-manager-keyword-indicator"]')
    .click();
  await page.getByTestId("canvas.tag-manager-delete-confirm").click();

  // 第 2 跳：DELETE，体只有 revision。
  const deleteRequest = await deleteRequestPromise;
  const deleteBody = deleteRequest.postDataJSON() as { revision?: number };
  expect(Object.keys(deleteBody)).toEqual(["revision"]);
  expect(typeof deleteBody.revision).toBe("number");
  expect(impactCounter()).toBe(0);

  // 第 3 跳：后端预检＋同事务写两处（名册＋资产行）→ 回执一次拿全。
  const deleteResponse = await deleteResponsePromise;
  expect(deleteResponse.status()).toBe(200);
  const deletion = (await deleteResponse.json()) as {
    ok?: boolean;
    tagId?: string;
    assetCount?: number;
    nodeCount?: number;
    registry?: TagRegistryLike;
    updatedAssets?: { id: string; tagIds: string[] }[];
  };
  expect(deletion.ok).toBe(true);
  expect(deletion.tagId).toBe(created.tagId);
  expect(deletion.assetCount).toBe(1);
  expect(deletion.nodeCount).toBe(1);
  expect(deletion.registry?.tags.some((tag) => tag.id === created.tagId)).toBe(false);
  expect(deletion.updatedAssets).toEqual([{ id: fixture.assetId, tagIds: [] }]);

  // 第 3 跳落库证据：名册与资产行（同一事务的两半都要看）。
  const dbRegistry = readRegistryFromDb(paths);
  expect(dbRegistry?.tags.some((tag) => tag.id === created.tagId)).toBe(false);
  await expect
    .poll(() => readAssetTagIds(paths, fixture.assetId), { timeout: 10_000 })
    .toEqual([]);

  // 第 4 跳：applyMutation → 行消失。
  await expect(row).toHaveCount(0);

  // 第 5–6 跳：mergeAssetTagIds ＋ 窗口事件。
  await expect
    .poll(
      async () => hasTagSyncEvent(await readTagSyncEvents(page), fixture.assetId, []),
      { timeout: 10_000 },
    )
    .toBe(true);

  // 第 7–9 跳：画布监听 → 节点同步删键 → 防抖 → POST /api/canvas → canvas.json。
  const saveRequest = await saveRequestPromise;
  const saveBody = saveRequest.postDataJSON() as CanvasDocLike;
  const savedNode = saveBody.nodes.find((candidate) => candidate.id === fixture.nodeId);
  expect(savedNode?.data && Object.prototype.hasOwnProperty.call(savedNode.data, "tagIds")).toBe(
    false,
  );
  await expect
    .poll(() => readCanvasNode(paths.canvasJson, fixture.nodeId) !== null, { timeout: 10_000 })
    .toBe(true);
  const onDisk = readCanvasNode(paths.canvasJson, fixture.nodeId);
  expect(onDisk?.data && Object.prototype.hasOwnProperty.call(onDisk.data, "tagIds")).toBe(false);
  expect(fs.statSync(paths.canvasJson).mtimeMs).toBeGreaterThan(mtimeBefore);
});

// ════════════════════════════════════════════════════════════════════════
// 9) canvas.tag-manager-scroll —— 1 跳（真滚动）
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】canvas.tag-manager-scroll：列表溢出 → 原生滚动到底（1 跳）", async ({ page }) => {
  // 造足够多的关键词行，并把窗口压矮，确保滚动容器真的溢出（不是“看起来像”）。
  for (let index = 0; index < 8; index += 1) {
    await createKeywordTagViaApi(`s${index}${RUN_TOKEN}`);
  }
  await page.setViewportSize({ width: 1280, height: 420 });
  await bootCanvas(page);
  const panel = await openTagManager(page);
  const scroll = panel.locator('[data-action-ui-id="canvas.tag-manager-scroll"]');
  await expect(scroll).toBeVisible();

  const metrics = await scroll.evaluate((element) => ({
    clientHeight: element.clientHeight,
    scrollHeight: element.scrollHeight,
    scrollTop: element.scrollTop,
  }));
  // 判据写全（前端纪律）：容器真溢出、内容盒高度＝容器高。
  expect(metrics.clientHeight).toBeGreaterThan(0);
  expect(metrics.scrollHeight).toBeGreaterThan(metrics.clientHeight);

  await scroll.evaluate((element) => {
    element.scrollTop = element.scrollHeight;
  });
  await expect.poll(() => scroll.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);

  // 最后一行（关键词组末行）在滚动后真的落在容器可视区内。
  const lastRow = panel
    .locator('[data-tag-group="keyword"] [data-action-ui-id="canvas.tag-manager-row"]')
    .last();
  const lastRowVisible = await lastRow.evaluate((element) => {
    const rowRect = element.getBoundingClientRect();
    const container = element.closest('[data-action-ui-id="canvas.tag-manager-scroll"]');
    if (container === null) return false;
    const containerRect = container.getBoundingClientRect();
    return rowRect.top >= containerRect.top - 1 && rowRect.bottom <= containerRect.bottom + 1;
  });
  expect(lastRowVisible).toBe(true);
});

// ════════════════════════════════════════════════════════════════════════
// 10) NodeTagLabels.tsx:293-296 —— pick 的失败支（真 404，控制台唯一出口）
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】NodeTagLabels.tsx:293-296（打标失败支）：真 404 → 只 console.error，界面零变化", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("pick-fail");
  // 让节点指向一个**不存在的资产**：assetId 在、资产行不在 ⇒ 真机点标签必吃真 404。
  const missingAssetId = crypto.randomUUID();
  await rewriteNodeAssetId(fixture.nodeId, missingAssetId);

  const consoleMessages = collectConsoleMessages(page);
  await bootCanvas(page);
  const node = await selectNode(page, fixture.nodeId);
  const trigger = node.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await trigger.click();
  const panel = node.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(panel).toBeVisible();
  const item = panel.locator(
    `[data-action-ui-id="canvas.tag-picker-item"][data-tag-id="${COLOR_RED}"]`,
  );
  await expect(item).toBeVisible({ timeout: 10_000 });

  const mutationRequestPromise = page.waitForRequest((request) =>
    isAssetTagMutationRequest(request, missingAssetId, COLOR_RED, "assign"),
  );
  const mutationResponsePromise = page.waitForResponse((response) =>
    isAssetTagMutationResponse(response, missingAssetId, COLOR_RED, "assign"),
  );

  await item.click();

  // 跳 1–2：点击真的发出了 PATCH；后端回真 404（不是 route 造假码）。
  const mutationRequest = await mutationRequestPromise;
  expect((mutationRequest.postDataJSON() as { operation?: string }).operation).toBe("assign");
  const mutationResponse = await mutationResponsePromise;
  expect(mutationResponse.status()).toBe(404);
  expect((await mutationResponse.json()) as { code?: string }).toMatchObject({
    code: "ASSET_NOT_FOUND",
  });

  // 跳 3：catch 只 console.error（`NodeTagLabels.tsx:293-296`）。
  await expect
    .poll(() => consoleMessages.some((message) => message.includes("[canvas] 打标失败:")), {
      timeout: 10_000,
    })
    .toBe(true);

  // 界面零提示：面板仍开着、没有胶囊、没有状态行。
  await expect(panel).toBeVisible();
  await expect(
    node.locator(`[data-action-ui-id="canvas.node-tag-label"][data-tag-id="${COLOR_RED}"]`),
  ).toHaveCount(0);
  await expect(node.locator('[role="status"]')).toHaveCount(0);
});

// ════════════════════════════════════════════════════════════════════════
// 11) NodeTagLabels.tsx:137-140 —— remove 的失败支（真实资产消失，真 404）
// ════════════════════════════════════════════════════════════════════════
test("【画布·标签】NodeTagLabels.tsx:137-140（摘标签失败支）：资产真消失 → 只 console.error，胶囊原样", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("remove-fail");
  await mutateAssetTagViaApi(fixture.assetId, COLOR_RED, "assign");
  await seedNodeTagIds(fixture.nodeId, [COLOR_RED]);

  const consoleMessages = collectConsoleMessages(page);
  await bootCanvas(page);
  const node = await selectNode(page, fixture.nodeId);
  const pill = node.locator(
    `[data-action-ui-id="canvas.node-tag-label"][data-tag-id="${COLOR_RED}"]`,
  );
  await expect(pill).toBeVisible();
  await pill.hover();
  const removeButton = pill.locator('[data-action-ui-id="canvas.node-tag-remove"]');
  await expect(removeButton).toBeVisible();

  // 真失败：资产行在页面加载后从**隔离库**里消失（网关 `Vault.get` 每次查库 ⇒ 真 404）。
  runDbWrite(paths, "DELETE FROM assets WHERE id = ?", [fixture.assetId]);
  expect(readAssetTagIds(paths, fixture.assetId)).toBeNull();

  const firstMutationPromise = page.waitForRequest((request) =>
    isAssetTagMutationRequest(request, fixture.assetId, COLOR_RED, "remove"),
  );
  const firstResponsePromise = page.waitForResponse((response) =>
    isAssetTagMutationResponse(response, fixture.assetId, COLOR_RED, "remove"),
  );

  await removeButton.click();
  // P-15（2026-10-18）：失败支同样先弹确认，点确认才发 PATCH（真 404 在确认之后）。
  await page.getByTestId("canvas.node-tag-remove-confirm").click();

  const firstMutation = await firstMutationPromise;
  expect((firstMutation.postDataJSON() as { operation?: string }).operation).toBe("remove");
  const firstResponse = await firstResponsePromise;
  expect(firstResponse.status()).toBe(404);
  expect((await firstResponse.json()) as { code?: string }).toMatchObject({
    code: "ASSET_NOT_FOUND",
  });

  // 跳 3：catch 只 console.error（`NodeTagLabels.tsx:137-140`），胶囊保持原样。
  await expect
    .poll(() => consoleMessages.some((message) => message.includes("[canvas] 摘标签失败:")), {
      timeout: 10_000,
    })
    .toBe(true);
  await expect(pill).toBeVisible();
  await expect(node.locator('[role="status"]')).toHaveCount(0);

  // `finally { pendingRef.current = false }`（`:140-142`）：失败后连点闸已复位，再点还能发。
  const secondMutationPromise = page.waitForRequest((request) =>
    isAssetTagMutationRequest(request, fixture.assetId, COLOR_RED, "remove"),
  );
  const secondResponsePromise = page.waitForResponse((response) =>
    isAssetTagMutationResponse(response, fixture.assetId, COLOR_RED, "remove"),
  );
  await pill.hover();
  await removeButton.click();
  // 第二次点同样要过活确认（P-15）；失败后连点闸已复位，确认后才会再发 PATCH。
  await page.getByTestId("canvas.node-tag-remove-confirm").click();
  await secondMutationPromise;
  expect((await secondResponsePromise).status()).toBe(404);
});

// ════════════════════════════════════════════════════════════════════════
// P-27（e1 立案 → 2026-10-19 已修）：canvas.node-tag-trigger 在真实右下角布局被 MiniMap 遮挡
// ════════════════════════════════════════════════════════════════════════
/**
 * **修复前**（e1 2026-10-17 裁决 (a)）是产品红：真实用户把节点拖到画布右下角
 * （MiniMap 所在的浮层区）后，选中节点，节点右上外侧的「标签」触发钮会落在
 * MiniMap 矩形内——**看得见，点不到**：MiniMap 的 SVG 拦截 pointer events，
 * Playwright 点击会报 `subtree intercepts pointer events`。
 *
 * **现状（2026-10-19，`434f5f8f`）已修**：MiniMap 经 portal 进 `.react-flow__pane`、
 * 取 `z-index: 1`（节点 viewport 为 2），触发钮压过 MiniMap 且 MiniMap 自身仍可点/拖。
 * 本用例按**正确行为**断言（点得开挑选面板）＋计算层级硬断言 `z-index: 1`，现为绿；
 * 历史红证据保留在本轮控件测试记录 r6（不入本仓）（单列 P-27）。
 *
 * 几何构造（真实布局，不是夹具坐标造假）：把节点拖到 MiniMap 左侧、与其水平重叠 10px，
 * 使节点自身仍可点、而浮出的触发钮中心落在 MiniMap 矩形内。
 */
test("【P-27 · 已修·可复跑】canvas.node-tag-trigger：右下角 MiniMap 不再遮挡 ⇒ 触发钮可点开面板", async ({
  page,
}) => {
  const fixture = await createTextNodeFixture("p27-minimap");
  await bootCanvas(page);
  const node = page.locator(`[data-testid="rf__node-${fixture.nodeId}"]`);
  const minimap = page.locator('[data-testid="rf__minimap"]');
  await expect(node).toBeVisible();
  await expect(minimap).toBeVisible();
  // P-27 层级牙：MiniMap 的计算层级必须是 `web/src/styles.css` 钉下的 `z-index: 1`
  // （节点 viewport 是 2，浮钮才压得过它）。删掉/改回缺省 5 时这条直接红——
  // 只靠"点击成功"判不出层级（MiniMap 的 SVG 与节点的命中面可能恰好错开）。
  const minimapZIndex = await minimap.evaluate((element) => getComputedStyle(element).zIndex);
  expect(minimapZIndex, "P-27 MiniMap 计算层级必须为 z-index:1").toBe("1");
  // fitView 与节点测量都是异步的；几何必须等变换/盒子稳定后再量（否则拖到半路）。
  await waitForCanvasLayoutSettled(page, node);
  const miniBox = await minimap.boundingBox();
  if (miniBox === null) throw new Error("P-27 MiniMap 几何量不到");

  // 目标：节点左侧大部分在 MiniMap 外（仍可点），右缘与 MiniMap 水平重叠 10px；
  // 触发钮（节点右上外侧）因此落进 MiniMap 矩形。
  // ⚠️ d3-drag 会吃掉第一段 pointermove（阈值前的位移），单次拖会短 10%——迭代拖到收敛。
  let placed: { x: number; y: number; width: number; height: number } | null = null;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const box = await node.boundingBox();
    if (box === null) throw new Error("P-27 节点不可见");
    const desired = { x: miniBox.x - box.width + 10, y: miniBox.y + 40 };
    const deltaX = desired.x - box.x;
    const deltaY = desired.y - box.y;
    if (Math.abs(deltaX) <= 3 && Math.abs(deltaY) <= 3) {
      placed = box;
      break;
    }
    const grabX = box.x + box.width / 2;
    const grabY = box.y + box.height / 2;
    await page.mouse.move(grabX, grabY);
    await page.mouse.down();
    // 先走 8px 触发 dragstart（这段可能被吃掉），再走「剩余 + overshoot 8px」。
    await page.mouse.move(grabX + (deltaX >= 0 ? 8 : -8), grabY + (deltaY >= 0 ? 8 : -8), {
      steps: 1,
    });
    await page.mouse.move(grabX + deltaX + (deltaX >= 0 ? 8 : -8), grabY + deltaY + (deltaY >= 0 ? 8 : -8), {
      steps: 4,
    });
    await page.mouse.up();
    await page.waitForTimeout(200);
    placed = await node.boundingBox();
  }
  if (placed === null) throw new Error("P-27 拖动后节点不可见");
  const finalDesired = { x: miniBox.x - placed.width + 10, y: miniBox.y + 40 };
  expect(
    Math.abs(placed.x - finalDesired.x) + Math.abs(placed.y - finalDesired.y),
    `P-27 落位偏差过大：placed=${JSON.stringify(placed)} desired=${JSON.stringify(finalDesired)}`,
  ).toBeLessThanOrEqual(4);

  // 在 MiniMap 外的节点本体上点一下：选中（真点击，不绕过命中测试）。
  await page.mouse.click(placed.x + 15, placed.y + placed.height / 2);

  const trigger = node.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await expect(trigger).toBeVisible();
  const triggerBox = await trigger.boundingBox();
  expect(triggerBox, "P-27 触发钮量不到").not.toBeNull();
  if (triggerBox === null) throw new Error("P-27 触发钮量不到");
  const centerX = triggerBox.x + triggerBox.width / 2;
  const centerY = triggerBox.y + triggerBox.height / 2;
  const insideMinimap =
    centerX >= miniBox.x &&
    centerX <= miniBox.x + miniBox.width &&
    centerY >= miniBox.y &&
    centerY <= miniBox.y + miniBox.height;
  expect(
    insideMinimap,
    `P-27 几何：trigger=${JSON.stringify(triggerBox)} center=(${centerX},${centerY}) minimap=${JSON.stringify(miniBox)}`,
  ).toBe(true);

  // 正确行为：点得开挑选面板。产品红：MiniMap 的 SVG 拦截 pointer events。
  await trigger.click({ timeout: 5_000 });
  await expect(node.locator('[data-action-ui-id="canvas.tag-picker-panel"]')).toBeVisible();
});
