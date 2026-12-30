/**
 * 控件全量测试 · 第十批 B2 路：标签管理器（5）＋ 文件面板（8）＝ 13 控件
 *
 * ★ 2026-10-30 用户令：画布「文件」钮撤除，`FilePanel` 暂无生产宿主 ⇒ 依赖
 *   `openFilePanel` 的文件面板用例统一 skip（组件行为仍由 `web/src/files/FilePanel.test.tsx` 覆盖）。
 *
 * 来源：
 * - 控件全量第十批派单（2026-10-18，不入本仓）的 B2 段与「共同要求」；
 * - 缺口 109 审计（2026-10-18，不入本仓）的 C 真缺口 39 行中本路 13 行
 *   （逐行证据与末跳）；优先行 = **W-177 / W-193 / W-196 / W-199（全仓零测试）**。
 *
 * ## 覆盖（13 控件，逐条一个 test）
 *
 * | # | 控件（W 行） | 末跳类型 | 判定 |
 * |---|---|---|---|
 * | 1 | W-115 行内改名输入 | **写库（workspace_meta 名册）**＋UI | 已测 |
 * | 2 | W-117 颜色指示器 | UI 状态（palette `aria-expanded` 翻转，零网络） | 已测 |
 * | 3 | W-118 调色板色块 | **写库（名册 color）**＋UI | 已测 |
 * | 4 | W-233 面板关闭钮 | UI 状态（`onClose` → 面板卸载） | 已测 |
 * | 5 | W-234 错误态重试钮 | 接口（真 500 → 修复名册后 `GET tag-registry` 200 → 错误态换掉） | 已测（P-38 修复后复跑） |
 * | 6 | W-177 右键刷新 | **接口（`GET /api/files` 200）**＋UI（新行上屏） | 已测 |
 * | 7 | W-192 文件行单击 | UI 状态（`aria-selected` 翻转；文件夹行展开子行） | 已测 |
 * | 8 | W-193 文件行双击 | 读盘（新标签 `GET /api/local-file` 200 ＋原字节） | 已测 |
 * | 9 | W-194 文件行 dragStart | **写盘（移动）＋接口（`POST /api/files/move` 201）** | 已测 |
 * | 10 | W-195 文件行 drop 目标 | **写盘（移动到目标目录）＋接口** | 已测 |
 * | 11 | W-196 files-body 根区 drop | **写盘（移动到工作区根）＋接口（`target:"."`）** | 已测（P-39 修复后复跑） |
 * | 12 | W-198 网格行单击 | UI 状态（`aria-selected` 翻转） | 已测 |
 * | 13 | W-199 网格行双击 | 读盘（新标签 `GET /api/local-file` 200 ＋原字节） | 已测 |
 *
 * ## 真实环境口径（缺一不做）
 *
 * - 真服务：`server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口缺省
 *   **网关 8961／vite 5301**，可由 `E2E_GATEWAY_PORT` / `E2E_VITE_PORT` 覆盖；
 *   起后打 `server.__file__`（报告 §收工读数）。
 * - 真请求：浏览器走 `http://localhost:5301/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词带**方法 + 路径**，写类再带**本次请求身份**（新名／新色／
 *   唯一文件路径）。
 * - 真库：`<workspace>/.stardust/index.sqlite` 的 `workspace_meta` 键
 *   `canvas_tag_registry.v2`（跑测侧用 `node:sqlite` **另起进程**读；W-234 用同一口制造
 *   **真坏名册**——不是 `page.route` 造假码）。
 * - 真盘：工作区＝`E2E_CANVAS_JSON` 的父目录，硬判在 `E2E_ISOLATION_ROOT` 下；
 *   本路隔离根 `%TEMP%/2c-e2e/gap-b2/`。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ## 覆盖头（本路）
 *
 * `本路 13 = 已测 11 + 部分 2（P-38/P-39 产品红） + 阻塞 0 + 未测 0`
 * （判定逐条见 `gap-b2-report.md`；头注修正见 `gap-p1-p2-report.md` §P1；产品红独立标注，不藏）。
 *
 * ## 刀计划（每控件一条；只交计划，刀由 e1/2c 下）
 *
 * 见缺口 B2 测试记录（不入本仓）的「刀计划」表。本文件只写测试，不碰生产件。
 *
 * ## 运行命令
 *
 * ```
 * E2E_BASE_URL="http://localhost:5301" E2E_GATEWAY_URL="http://127.0.0.1:8961" \
 *   E2E_ISOLATION_ROOT="C:/Users/<user>/AppData/Local/Temp/2c-e2e/gap-b2" \
 *   E2E_CANVAS_JSON="C:/Users/<user>/AppData/Local/Temp/2c-e2e/gap-b2/ws/canvas.json" \
 *   npx playwright test controls/gap-tags-files.spec.ts --config=./playwright.config.ts
 * ```
 */

import { expect, test, type Locator, type Page, type Request } from "@playwright/test";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

test.setTimeout(120_000);

// ── 隔离根与端口（硬边界；缺一即停，不猜）────────────────────────────────

/**
 * 本路隔离根。缺省 `%TEMP%/2c-e2e/gap-b2`；e1 独立复跑可用
 * `E2E_ISOLATION_ROOT` 指到自己的根（路径闸仍会拒绝隔离根之外的路径）。
 */
const DEFAULT_ISOLATION_ROOT = path.join(os.tmpdir(), "2c-e2e", "gap-b2");
const ISOLATION_ROOT =
  (process.env.E2E_ISOLATION_ROOT ?? "").trim() === ""
    ? DEFAULT_ISOLATION_ROOT
    : (process.env.E2E_ISOLATION_ROOT ?? "").trim();

/**
 * 本路端口缺省 8961/5301；e1 独立复跑可用 `E2E_GATEWAY_PORT` / `E2E_VITE_PORT`
 * 覆盖（`E2E_GATEWAY_URL` / `E2E_BASE_URL` 仍须带同一个端口——不一致就红）。
 */
const DEFAULT_GATEWAY_PORT = "8961";
const DEFAULT_VITE_PORT = "5301";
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

/** 名册在 `workspace_meta` 的键（`vault_store/repo.py` 的 `TAG_REGISTRY_META_KEY`）。 */
const TAG_REGISTRY_META_KEY = "canvas_tag_registry.v2";

/** 调色板（`tagRegistry.ts` 的 `CANVAS_TAG_COLOR_PALETTE`，顺序即默认序）。 */
const CANVAS_TAG_COLOR_PALETTE = [
  "#0A84FF",
  "#BF5AF2",
  "#FF9F0A",
  "#5E3DF5",
  "#FF5F57",
  "#30D158",
  "#FFD60A",
] as const;

/** 拖放 MIME（`FilePanel.tsx` 的 `FILES_DRAG_MIME`）。 */
const FILES_DRAG_MIME = "application/x-stardust-resource";

/** 本进程的唯一串：名字/内容都带它，避免与历史残留撞名。 */
const RUN_TOKEN = crypto.randomUUID().replace(/-/g, "").slice(0, 6);

// ── 形状 ─────────────────────────────────────────────────────────────────

interface TagLike {
  id: string;
  kind?: string;
  name?: string;
  color?: string;
}

interface TagRegistryLike {
  version?: number;
  revision: number;
  orderMode?: string;
  tags: TagLike[];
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
        "%TEMP%/2c-e2e/gap-b2）下的 ws 里跑，拒绝猜一个缺省工作区（会读到/写到真实数据）。",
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
    throw new Error(`E2E_BASE_URL=${BASE_URL} 不是本路分配的 :${EXPECTED_VITE_PORT}；拒绝跑错栈。`);
  }
}

// ── 助手：路径 / 请求身份 ────────────────────────────────────────────────

/** 浏览器侧请求 URL → 网关路径（剥 vite 的 `/canvas-api` 代理前缀）。 */
function apiPathnameOf(url: string): string {
  let pathname = "";
  try {
    pathname = new URL(url).pathname;
  } catch {
    return url;
  }
  return pathname.startsWith("/canvas-api/")
    ? pathname.slice("/canvas-api".length)
    : pathname;
}

/** 工作区相对路径 → 隔离盘绝对路径（并硬判在隔离根下）。 */
function workspaceFile(relativePath: string): string {
  const absolute = path.join(paths.workspaceRoot, ...relativePath.split("/"));
  assertInsideIsolationRoot(absolute, `夹具 ${relativePath}`);
  return absolute;
}

function writeFileFixture(relativePath: string, content: string): string {
  const absolute = workspaceFile(relativePath);
  fs.mkdirSync(path.dirname(absolute), { recursive: true });
  fs.writeFileSync(absolute, content, "utf8");
  return absolute;
}

function makeFolderFixture(relativePath: string): string {
  const absolute = workspaceFile(relativePath);
  fs.mkdirSync(absolute, { recursive: true });
  return absolute;
}

// ── 助手：真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）──────────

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

async function getTagRegistryViaApi(): Promise<TagRegistryLike> {
  const { response, text, json } = await gatewayJson("/api/canvas/tag-registry");
  expect(response.status, `GET /api/canvas/tag-registry 失败：${text}`).toBe(200);
  const registry = (json as { registry?: TagRegistryLike } | null)?.registry;
  if (!registry || !Array.isArray(registry.tags)) {
    throw new Error(`tag-registry 回体缺 registry.tags：${text}`);
  }
  return registry;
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

function runDbWrite(sql: string, params: readonly string[] = []): void {
  assertInsideIsolationRoot(paths.workspaceDb, "workspaceDb(fixture write)");
  execFileSync(process.execPath, ["-e", DB_WRITE_SCRIPT, paths.workspaceDb, sql, ...params], {
    encoding: "utf8",
  });
}

/** 读名册那一键（库里原样；不解析也能拿到原串）。 */
function readRegistryRawFromDb(): string | null {
  const row = runDbQuery("SELECT value FROM workspace_meta WHERE key = ?", [
    TAG_REGISTRY_META_KEY,
  ]);
  if (row === null || typeof row.value !== "string") return null;
  return row.value;
}

function writeRegistryRawToDb(raw: string): void {
  runDbWrite(
    "INSERT INTO workspace_meta (key, value) VALUES (?, ?) " +
      "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
    [TAG_REGISTRY_META_KEY, raw],
  );
}

function readRegistryFromDb(): TagRegistryLike | null {
  const raw = readRegistryRawFromDb();
  if (raw === null) return null;
  return JSON.parse(raw) as TagRegistryLike;
}

// ── 页面动作 ─────────────────────────────────────────────────────────────

async function bootCanvas(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  await expect(page.locator('[data-action-ui-id="global-search.trigger"]')).toBeVisible();
}

/** 打开画布浮钮菜单 → 「管理标签」，返回面板根（并等真名册到位＋焦点归还落定）。 */
async function openTagManager(page: Page): Promise<Locator> {
  await page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]').click();
  await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();
  const panel = page.locator('[data-action-ui-id="canvas.tag-manager"]');
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-loaded", "true");
  // Radix 下拉关闭后会把焦点**异步**还给触发钮。若这一下晚于面板内输入框的
  // autoFocus，会把输入框当场 blur 掉（见 `tags-search.spec.ts` 的同一处注释）。
  await expect
    .poll(
      () => page.evaluate(() => document.activeElement?.getAttribute("data-action-ui-id") ?? ""),
      { timeout: 5_000 },
    )
    .toBe("canvas.tool-dock-trigger");
  return panel;
}

function managerRow(panel: Locator, tagId: string): Locator {
  return panel.locator(`[data-action-ui-id="canvas.tag-manager-row"][data-tag-id="${tagId}"]`);
}

/** 开栈后的文件面板入口：工作台页 → 点「文件」→ 面板挂载（等首轮三口真请求落地）。 */
async function openFilePanel(page: Page): Promise<void> {
  // 2026-10-30 用户令：画布「文件」钮撤除；FilePanel 目前没有其他生产宿主。
  test.skip(true, "画布文件入口已撤（2026-10-30 用户令）；FilePanel 暂无生产宿主");
  await page.goto("/#/workspace");
  const launcher = page.locator('[data-testid="canvas-files-launcher"]');
  await launcher.waitFor();

  // React StrictMode（dev 恒开）把挂载 effect 连跑两遍 ⇒ refreshRoot 发两轮三口。
  // 第二轮的响应会截胡后续用例的 waitForResponse；这里只等它落地，不做断言。
  const cycles = { files: 0, dirs: 0, workspace: 0 };
  page.on("response", (response) => {
    if (response.request().method() !== "GET") return;
    const pathname = apiPathnameOf(response.url());
    if (pathname === "/api/files") cycles.files += 1;
    else if (pathname === "/api/files/dirs") cycles.dirs += 1;
    else if (pathname === "/api/workspace") cycles.workspace += 1;
  });

  const workspaceResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/workspace",
  );
  const filesResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files",
  );
  const dirsResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files/dirs",
  );

  await launcher.click();

  const [workspace, files, dirs] = await Promise.all([
    workspaceResponse,
    filesResponse,
    dirsResponse,
  ]);
  expect(workspace.status()).toBe(200);
  expect(files.status()).toBe(200);
  expect(dirs.status()).toBe(200);
  const body = (await workspace.json()) as { dir?: string };
  expect(path.resolve(body.dir ?? "")).toBe(paths.workspaceRoot);

  await expect(page.locator('[data-testid="canvas-files-panel"]')).toBeVisible();
  await expect
    .poll(() => Math.min(cycles.files, cycles.dirs, cycles.workspace), { timeout: 2_000 })
    .toBeGreaterThanOrEqual(2)
    .catch(() => undefined);
}

function rowLocator(page: Page, relativePath: string): Locator {
  return page.locator(`[data-testid="file-row-${relativePath}"]`);
}

/** 空白右键 → 面板根菜单。点 (2,2) 落在 files-tree 的 4px padding 上。 */
async function openRootMenu(page: Page): Promise<void> {
  await page.locator('[data-testid="files-body"]').click({
    button: "right",
    position: { x: 2, y: 2 },
  });
  await expect(page.locator('[data-testid="files-menu-new-folder"]')).toBeVisible();
}

// ── 共享状态 ─────────────────────────────────────────────────────────────

let paths: IsolatedPaths;

test.beforeAll(async () => {
  paths = resolveIsolatedPaths();
  assertPorts();
  // 同根两跑前置：把上一跑留下的 `b2-` 夹具清掉。
  // Why：每跑都会新建一整套 `b2-*`，不清则根层目录越积越多，拖拽源/目标会被
  // 滚出同一屏（真机第二跑 W-194/W-195 的拖拽因此落空、move 一路 0 发）。
  // 只删本 spec 自己的前缀，别的工作区内容一律不动。
  for (const entry of fs.readdirSync(paths.workspaceRoot, { withFileTypes: true })) {
    if (!entry.name.startsWith("b2-")) continue;
    fs.rmSync(path.join(paths.workspaceRoot, entry.name), { recursive: true, force: true });
  }
  const probe = await fetch(`${GATEWAY_BASE}/api/canvas`);
  expect(probe.status, `网关 ${GATEWAY_BASE}/api/canvas 不可用`).toBe(200);
  expect(fs.existsSync(paths.workspaceDb), `工作区索引库不在：${paths.workspaceDb}`).toBe(true);
  // eslint-disable-next-line no-console
  console.log(
    `[b2] 写路径读数 workspaceRoot=${paths.workspaceRoot} canvasJson=${paths.canvasJson} ` +
      `workspaceDb=${paths.workspaceDb} gateway=${GATEWAY_BASE} base=${BASE_URL}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 1. 样板：W-115 行内改名输入（写类）
// ═════════════════════════════════════════════════════════════════════════

test("【标签管理器】W-115 行内改名：改 color:red 名 → 失焦 → PATCH 200 → SQLite 名册更新 → 输入框显示新名", async ({
  page,
}) => {
  const tagId = "color:red";
  // 名字上界 12 个宽度单位（`CANVAS_TAG_NAME_MAX_LENGTH`）；`b2n-` + 6 = 10。
  const nextName = `b2n-${RUN_TOKEN}`;

  await bootCanvas(page);
  const panel = await openTagManager(page);
  const input = panel.locator(`[data-tag-name-input="${tagId}"]`);
  await expect(input).toBeVisible();
  await expect(input).not.toHaveValue(nextName);

  // 第一跳：改名输入框失焦 ⇒ `saveName()` 发 PATCH；谓词带本次新名（请求身份）。
  const patchPromise = page.waitForResponse((response) => {
    if (response.request().method() !== "PATCH") return false;
    if (apiPathnameOf(response.url()) !== `/api/canvas/tags/${encodeURIComponent(tagId)}`) {
      return false;
    }
    let body: unknown;
    try {
      body = response.request().postDataJSON();
    } catch {
      return false;
    }
    return (body as { name?: string } | null)?.name === nextName;
  });

  await input.fill(nextName);
  await input.press("Enter");
  const patch = await patchPromise;

  // 第二跳：网关 200，回执 `{registry, tag}` 的名字是新名。
  expect(patch.status(), "PATCH /api/canvas/tags/color:red 未回 200").toBe(200);
  const payload = (await patch.json()) as {
    tag?: TagLike;
    registry?: TagRegistryLike;
  };
  expect(payload.tag?.id).toBe(tagId);
  expect(payload.tag?.name).toBe(nextName);
  expect(payload.registry?.tags.find((tag) => tag.id === tagId)?.name).toBe(nextName);

  // 末跳 A：SQLite 名册（`workspace_meta` / `canvas_tag_registry.v2`）真的落了新名。
  await expect
    .poll(
      () => readRegistryFromDb()?.tags.find((tag) => tag.id === tagId)?.name ?? null,
      { timeout: 10_000 },
    )
    .toBe(nextName);

  // 末跳 B：输入框显示回执后的新名（面板已采纳应答名册）。
  await expect(input).toHaveValue(nextName);

  // eslint-disable-next-line no-console
  console.log(
    `[B2 evidence] W-115 tagId=${tagId} name=${nextName} PATCH=${patch.status()} ` +
      `db=workspace_meta/${TAG_REGISTRY_META_KEY}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 2. W-117 颜色指示器
// ═════════════════════════════════════════════════════════════════════════

test("【标签管理器】W-117 颜色指示器：点色点 → palette 展开 aria-expanded 翻转 → 零网络", async ({
  page,
}) => {
  await bootCanvas(page);
  const panel = await openTagManager(page);
  const indicator = panel
    .locator('[data-action-ui-id="canvas.tag-manager-color-indicator"]')
    .first();
  await expect(indicator).toHaveAttribute("aria-expanded", "false");

  const observed: string[] = [];
  const record = (request: Request): void => {
    observed.push(`${request.method()} ${apiPathnameOf(request.url())}`);
  };

  // 基线静默窗：面板挂载的取数（assets/canvas）先落地，再清零开始记——
  // 这是「零网络」的观察窗，不是同步等待（没有可用的事件来证明"没有请求"）。
  await page.waitForTimeout(400);
  observed.length = 0;
  page.on("request", record);

  await indicator.click();

  // 第一跳：指示器自身状态翻转。
  await expect(indicator).toHaveAttribute("aria-expanded", "true");
  // 第二跳：调色板浮层上屏（7 个色块）。
  const palette = panel.locator('[role="group"][aria-label="更改标签颜色"]');
  await expect(palette).toBeVisible();
  await expect(palette.locator("[data-swatch]")).toHaveCount(7);

  // 末跳：零网络（纯组件态）。
  await page.waitForTimeout(300);
  page.off("request", record);
  expect(observed, `palette 展开期间出现网络请求：${observed.join(" | ")}`).toEqual([]);

  // 再点一次收起（同一个开关）。
  await indicator.click();
  await expect(indicator).toHaveAttribute("aria-expanded", "false");
  await expect(palette).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 3. W-118 调色板色块
// ═════════════════════════════════════════════════════════════════════════

test("【标签管理器】W-118 调色板色块：点非当前色 → PATCH {revision,color} 200 → SQLite 名册改色 → palette 收起", async ({
  page,
}) => {
  const tagId = "color:red";
  const registry = await getTagRegistryViaApi();
  const current = registry.tags.find((tag) => tag.id === tagId);
  expect(current, "名册里没有 color:red").toBeTruthy();
  const targetColor = CANVAS_TAG_COLOR_PALETTE.find((color) => color !== current?.color);
  expect(targetColor, "调色板里找不到可切换的颜色").toBeTruthy();
  const chosenColor = targetColor as string;

  await bootCanvas(page);
  const panel = await openTagManager(page);
  const row = managerRow(panel, tagId);
  const indicator = row.locator('[data-action-ui-id="canvas.tag-manager-color-indicator"]');
  await indicator.click();
  await expect(indicator).toHaveAttribute("aria-expanded", "true");

  // 第一跳：点色块 ⇒ `onUpdate(tag.id,{color})` 发 PATCH；谓词带本次颜色（请求身份）。
  const patchPromise = page.waitForResponse((response) => {
    if (response.request().method() !== "PATCH") return false;
    if (apiPathnameOf(response.url()) !== `/api/canvas/tags/${encodeURIComponent(tagId)}`) {
      return false;
    }
    let body: unknown;
    try {
      body = response.request().postDataJSON();
    } catch {
      return false;
    }
    return (body as { color?: string } | null)?.color === chosenColor;
  });

  await row.locator(`[data-swatch="${chosenColor}"]`).click();
  const patch = await patchPromise;

  // 第二跳：网关 200，回执的 tag/registry 都是新色。
  expect(patch.status(), "PATCH /api/canvas/tags/color:red 未回 200").toBe(200);
  const payload = (await patch.json()) as { tag?: TagLike; registry?: TagRegistryLike };
  expect(payload.tag?.id).toBe(tagId);
  expect(payload.tag?.color).toBe(chosenColor);
  expect(payload.registry?.tags.find((tag) => tag.id === tagId)?.color).toBe(chosenColor);

  // 第三跳：palette 收起（点击色块的同一条路径里 setPaletteOpen(false)）。
  await expect(indicator).toHaveAttribute("aria-expanded", "false");
  await expect(row.locator("[data-swatch]")).toHaveCount(0);

  // 末跳：SQLite 名册真的写了新色。
  await expect
    .poll(
      () => readRegistryFromDb()?.tags.find((tag) => tag.id === tagId)?.color ?? null,
      { timeout: 10_000 },
    )
    .toBe(chosenColor);

  // eslint-disable-next-line no-console
  console.log(
    `[B2 evidence] W-118 tagId=${tagId} color=${chosenColor} previous=${current?.color ?? ""} ` +
      `PATCH=${patch.status()} db=workspace_meta/${TAG_REGISTRY_META_KEY}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 4. W-233 面板关闭钮
// ═════════════════════════════════════════════════════════════════════════

test("【标签管理器】W-233 面板关闭钮：点关闭 → onClose → 面板卸载；同一入口可再开", async ({
  page,
}) => {
  await bootCanvas(page);
  const panel = await openTagManager(page);
  await expect(panel).toBeVisible();

  // 第一跳：关闭钮 → `onClose`（`CanvasToolDock` 的 `setTagManagerOpen(false)`）。
  await panel.locator('button[aria-label="关闭"]').click();

  // 末跳：整段 `{tagManagerOpen ? … : null}` 卸载——DOM 里一条都不剩。
  await expect(page.locator('[data-action-ui-id="canvas.tag-manager"]')).toHaveCount(0);

  // 状态机没卡死：同一入口还能再开（回归证据，不是本控件的末跳）。
  const reopened = await openTagManager(page);
  await expect(reopened).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 5. W-234 错误态重试钮
// ═════════════════════════════════════════════════════════════════════════

test("【标签管理器】W-234 错误态重试钮：真坏名册 → GET 500 错误态 → 修复库 → 点重试 GET 200 → 错误态换掉", async ({
  page,
}) => {
  // 真名册原串先落一份（恢复用；不经过任何替身）。
  await getTagRegistryViaApi();
  const rawBefore = readRegistryRawFromDb();
  expect(rawBefore, `workspace_meta/${TAG_REGISTRY_META_KEY} 原串读不到`).not.toBeNull();
  const restore = rawBefore as string;

  // 真坏名册：revision 不是安全非负整数（`parse_persisted_registry` 第 3 道闸）。
  const corrupted = JSON.stringify({ version: 2, revision: "not-a-number", tags: [] });

  try {
    writeRegistryRawToDb(corrupted);

    // 先证「服务端真的会发 500」——不是 page.route 造的码。
    const probe = await gatewayJson("/api/canvas/tag-registry");
    expect(probe.response.status).toBe(500);
    expect((probe.json as { code?: string } | null)?.code).toBe(
      "CANVAS_TAG_REGISTRY_CORRUPTED",
    );

    await bootCanvas(page);

    // 工具浮钮挂载时那条 `publishTagRegistry` 会吞掉失败（设计如此：首屏锦上添花）。
    await page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]').click();
    await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();

    const panel = page.locator('[data-action-ui-id="canvas.tag-manager"]');
    await expect(panel).toBeVisible();
    await expect(panel).toHaveAttribute("role", "alert");
    await expect(panel).toContainText("读取标签名册失败");
    const retryButton = panel.getByRole("button", { name: "重试" });
    await expect(retryButton).toBeVisible();

    // 真修复：把原串写回同一个 SQLite 键（不是 mock）。
    writeRegistryRawToDb(restore);

    // 第一跳：点「重试」⇒ `reload()` 真发 GET。
    const retryPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        apiPathnameOf(response.url()) === "/api/canvas/tag-registry",
    );
    await retryButton.click();
    const retryResponse = await retryPromise;

    // 第二跳：网关 200。
    expect(retryResponse.status(), "重试后 GET /api/canvas/tag-registry 未回 200").toBe(200);

    // 末跳（P-38 `bc18c780` 修复后）：重试 200 ⇒ 错误壳整个换掉——`role=alert`
    // 计数 0、重试钮消失、正常面板（`data-loaded` ＋标签行）上屏。
    await expect(page.locator('[data-action-ui-id="canvas.tag-manager"][role="alert"]')).toHaveCount(0);
    await expect(retryButton).toHaveCount(0);
    await expect(panel).toHaveAttribute("data-loaded", "true");
    await expect(panel.locator(`[data-tag-name-input="color:red"]`)).toBeVisible();

    // eslint-disable-next-line no-console
    console.log(
      `[B2 evidence] W-234 corrupt=500 retry=${retryResponse.status()} db=workspace_meta/${TAG_REGISTRY_META_KEY}`,
    );
  } finally {
    // 无论红绿都把名册恢复原串（同一隔离根两跑的前提）。
    writeRegistryRawToDb(restore);
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 5b. U8 数据态矩阵：TagManager empty
// ═════════════════════════════════════════════════════════════════════════

test("【标签管理器】U8 空态：关键词组无标签 → 「暂无标签，点击创建」上屏", async ({
  page,
}) => {
  const registry = await getTagRegistryViaApi();
  const rawBefore = readRegistryRawFromDb();
  expect(rawBefore, `workspace_meta/${TAG_REGISTRY_META_KEY} 原串读不到`).not.toBeNull();
  const restore = rawBefore as string;

  try {
    // 颜色组恒有七条预置；空态实际落在关键词组。只保留 color，剔除所有 keyword。
    const colorOnly = {
      ...registry,
      revision: registry.revision + 1,
      tags: registry.tags.filter((tag) => tag.kind === "color"),
    };
    writeRegistryRawToDb(JSON.stringify(colorOnly));
    // 先证服务端真回“只有颜色组”的名册（不是页面自己猜的空态）。
    const probe = await gatewayJson("/api/canvas/tag-registry");
    expect(probe.response.status).toBe(200);
    const tags = (probe.json as { registry?: TagRegistryLike } | null)?.registry?.tags ?? [];
    expect(tags.length).toBeGreaterThan(0);
    expect(tags.every((tag) => tag.kind === "color")).toBe(true);

    await bootCanvas(page);
    const panel = await openTagManager(page);

    await expect(panel).toContainText("暂无标签，点击创建");
    await expect(panel.locator('[data-tag-name-input^="keyword:"]')).toHaveCount(0);
  } finally {
    writeRegistryRawToDb(restore);
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 6. W-177 右键刷新
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板】W-177 右键刷新：盘上新文件 → 根菜单「刷新」→ GET /api/files 200 → 新行上屏", async ({
  page,
}) => {
  await openFilePanel(page);
  const fileName = `b2-refresh-${RUN_TOKEN}.txt`;
  const content = `b2 refresh ${RUN_TOKEN}\n`;
  writeFileFixture(fileName, content);

  const observed: string[] = [];
  const record = (request: Request): void => {
    if (request.method() === "GET") observed.push(apiPathnameOf(request.url()));
  };
  page.on("request", record);

  // 第一跳：空白右键 → 根菜单「刷新」。
  await openRootMenu(page);
  const filesResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files",
  );
  await page.locator('[data-testid="files-menu-refresh"]').click();
  const response = await filesResponse;
  page.off("request", record);

  // 第二跳：网关 200，回体里带盘上刚写的这一条（按 path 认身份）。
  expect(response.status()).toBe(200);
  const body = (await response.json()) as {
    files?: { path?: string; name?: string }[];
  };
  expect(
    body.files?.some((entry) => entry.path === fileName || entry.name === fileName),
    `GET /api/files 回体里没有 ${fileName}`,
  ).toBe(true);

  // 末跳：新文件行上屏。
  await expect(rowLocator(page, fileName)).toBeVisible();

  // 审计行的「末跳」列写的是 files/dirs/workspace 三口；源码（`FilePanel.tsx:918-924`）
  // 这一格是 `onSelect={() => void loadList()}` ⇒ 只有 `/api/files` 一口。读数照实记。
  // eslint-disable-next-line no-console
  console.log(`[B2 evidence] W-177 GET endpoints=${observed.join(",")} status=${response.status()}`);
});

// ═════════════════════════════════════════════════════════════════════════
// 7. W-192 文件行单击
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板】W-192 文件行单击：aria-selected 翻转 + 文件夹行展开子行", async ({ page }) => {
  const fileA = `b2-sel-a-${RUN_TOKEN}.txt`;
  const fileB = `b2-sel-b-${RUN_TOKEN}.txt`;
  const folder = `b2-sel-dir-${RUN_TOKEN}`;
  // 展开证据用**子目录**（`list_dirs` 走工作区相对 POSIX 路径）。★ 不用嵌套文件：
  // 后端 `list_files` 在 Windows 上回 `folder\\file` 的反斜杠 path，前端树按 `/` 切父路径
  // ⇒ 嵌套文件落到根上（横切产品缺陷 P-B2-1，见报告；与本控件无关，不拿它当夹具）。
  const subFolder = `${folder}/sub-${RUN_TOKEN}`;
  writeFileFixture(fileA, `b2 sel a ${RUN_TOKEN}\n`);
  writeFileFixture(fileB, `b2 sel b ${RUN_TOKEN}\n`);
  makeFolderFixture(subFolder);

  await openFilePanel(page);
  const rowA = rowLocator(page, fileA);
  const rowB = rowLocator(page, fileB);
  const folderRow = rowLocator(page, folder);
  await expect(rowA).toBeVisible();
  await expect(rowB).toBeVisible();
  await expect(folderRow).toBeVisible();
  await expect(rowA).toHaveAttribute("aria-selected", "false");

  // 第一跳：点文件行走 `onSelect(path)`。
  await rowA.click();
  await expect(rowA).toHaveAttribute("aria-selected", "true");

  // 第二跳：点另一行 ⇒ 选中态转移（同一时刻只有一行 true）。
  await rowB.click();
  await expect(rowB).toHaveAttribute("aria-selected", "true");
  await expect(rowA).toHaveAttribute("aria-selected", "false");

  // 第三跳：点文件夹行 ⇒ 选中 + `onToggle(path)` 展开子行。
  await folderRow.click();
  await expect(folderRow).toHaveAttribute("aria-selected", "true");
  await expect(rowLocator(page, subFolder)).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 8. W-193 文件行双击
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板】W-193 文件行双击：新标签 GET /api/local-file 200 → 原字节", async ({
  page,
  context,
}) => {
  const relativePath = `b2-open-${RUN_TOKEN}.txt`;
  const content = `b2 open original ${RUN_TOKEN}\n第二行 ${RUN_TOKEN}\n`;
  const absolutePath = writeFileFixture(relativePath, content);

  await openFilePanel(page);
  const row = rowLocator(page, relativePath);
  await expect(row).toBeVisible();

  // 第一跳：双击行 ⇒ `openFile(entry)` → `window.open('/canvas-api/api/local-file?path=…')`。
  const pagePromise = context.waitForEvent("page");
  const responsePromise = context.waitForEvent("response", {
    predicate: (response) => {
      if (!response.url().includes("/api/local-file")) return false;
      const requested = new URL(response.url()).searchParams.get("path") ?? "";
      return path.resolve(requested) === path.resolve(absolutePath);
    },
  });
  await row.dblclick();
  const popup = await pagePromise;
  const response = await responsePromise;

  // 第二跳：真网关 200。
  expect(response.status(), "GET /api/local-file 未回 200").toBe(200);

  // 末跳：响应体与盘上原字节逐字节相同 + 新标签 URL 指的就是这个绝对路径。
  const bytes = await response.body();
  expect(bytes.equals(fs.readFileSync(absolutePath)), "local-file 回体与盘上原字节不同").toBe(true);
  await popup.waitForLoadState("domcontentloaded");
  expect(new URL(popup.url()).searchParams.get("path")).toBe(absolutePath);
  await popup.close();

  // eslint-disable-next-line no-console
  console.log(
    `[B2 evidence] W-193 path=${relativePath} status=${response.status()} bytes=${bytes.length} ` +
      `popup=${new URL(popup.url()).pathname}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 9. W-194 文件行 dragStart
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板】W-194 文件行 dragStart：dragstart 带路径 → 拖到文件夹 → POST move 201 → 盘上移动＋行迁移", async ({
  page,
}) => {
  const source = `b2-drag-src-${RUN_TOKEN}.txt`;
  const folder = `b2-drag-dst-${RUN_TOKEN}`;
  const content = `b2 drag source ${RUN_TOKEN}\n`;
  const sourceAbsolute = writeFileFixture(source, content);
  makeFolderFixture(folder);

  await openFilePanel(page);
  const sourceRow = rowLocator(page, source);
  const targetRow = rowLocator(page, folder);
  await expect(sourceRow).toBeVisible();
  await expect(targetRow).toBeVisible();

  // 先展开落点目录（移动后子行要能上屏；`expanded` 是面板态，不被 drop 重置）。
  await targetRow.click();
  await expect(targetRow).toHaveAttribute("aria-selected", "true");

  // 观测浏览器真实 dragstart 写进 DataTransfer 的载荷（只读记录，不替身）。
  await page.evaluate((mime) => {
    const scope = window as unknown as { __b2DragPayload?: string | null };
    scope.__b2DragPayload = null;
    document.addEventListener("dragstart", (event) => {
      const dataTransfer = (event as DragEvent).dataTransfer;
      scope.__b2DragPayload = dataTransfer ? dataTransfer.getData(mime) : null;
    });
  }, FILES_DRAG_MIME);

  // 移动后 `handleDrop` 会重拉 files + dirs（`FilePanel.tsx:658-661`）：先挂等待再拖。
  const reloadPromise = Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files",
    ),
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        apiPathnameOf(response.url()) === "/api/files/dirs",
    ),
  ]);
  const movePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "POST") return false;
    if (apiPathnameOf(response.url()) !== "/api/files/move") return false;
    let body: unknown;
    try {
      body = response.request().postDataJSON();
    } catch {
      return false;
    }
    const record = body as { paths?: string[]; target?: string } | null;
    return (
      record?.target === folder &&
      Array.isArray(record.paths) &&
      record.paths.includes(source)
    );
  });

  // 第一跳：真 HTML5 拖拽（dragstart → dragover → drop）。
  await sourceRow.dragTo(targetRow);

  // 第二跳：`handleDrop` 发 POST /api/files/move，体 `{paths:[源], target:文件夹}`。
  const move = await movePromise;
  expect(move.status(), "POST /api/files/move 未回 201").toBe(201);
  expect(await move.json()).toEqual({ ok: true });

  // 第三跳：dragstart 的 DataTransfer 里就是这条相对路径。
  const payload = await page.evaluate(
    () => (window as unknown as { __b2DragPayload?: string | null }).__b2DragPayload ?? null,
  );
  expect(payload, "dragstart 没有把源路径写进 DataTransfer").toBe(source);

  // 第四跳：重拉两口都 200（`loadList` + `loadDirs`）。
  const [reloadFiles, reloadDirs] = await reloadPromise;
  expect(reloadFiles.status()).toBe(200);
  expect(reloadDirs.status()).toBe(200);

  // 末跳：盘上真的移动（源不在、目标在且字节一致）＋ 源行消失。
  // ⚠️ 不断言「目标文件夹下出现子行」：后端 `list_files` 在 Windows 回反斜杠 path，
  // 前端树按 POSIX `/` 切父路径 ⇒ 嵌套文件落在根上（横切产品缺陷 P-B2-1）。
  // 本控件末跳按 audit 行断的是 POST＋盘上移动，不受这条影响。
  expect(fs.existsSync(sourceAbsolute), "源文件仍在原处").toBe(false);
  const movedAbsolute = workspaceFile(`${folder}/${source}`);
  expect(fs.existsSync(movedAbsolute), "目标目录里没有移动后的文件").toBe(true);
  expect(fs.readFileSync(movedAbsolute, "utf8")).toBe(content);
  await expect(rowLocator(page, source)).toHaveCount(0);
  // 正确行为：一次拖放只应产生一次移动，不应出现错误横幅（body 根区那条会被
  // `sourceParent === targetDir` 的守卫挡掉，见 `FilePanel.tsx:648-655`）。
  await expect(page.locator('[data-testid="files-error"]')).toHaveCount(0);

  // eslint-disable-next-line no-console
  console.log(
    `[B2 evidence] W-194 source=${source} target=${folder} POST=${move.status()} ` +
      `dragPayload=${payload}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 10. W-195 文件行 drop 目标
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板】W-195 文件行 drop 目标：拖到文件夹行 → POST move target=文件夹 201 → 盘上移动", async ({
  page,
}) => {
  const source = `b2-drop-src-${RUN_TOKEN}.txt`;
  const folder = `b2-drop-dst-${RUN_TOKEN}`;
  const content = `b2 drop source ${RUN_TOKEN}\n`;
  const sourceAbsolute = writeFileFixture(source, content);
  makeFolderFixture(folder);

  await openFilePanel(page);
  await expect(rowLocator(page, source)).toBeVisible();
  const targetRow = rowLocator(page, folder);
  await expect(targetRow).toBeVisible();
  await targetRow.click(); // 展开目标目录（drop 落点行）

  // 移动后 `handleDrop` 会重拉 files + dirs（`FilePanel.tsx:658-661`）：先挂等待再拖。
  const reloadPromise = Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files",
    ),
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        apiPathnameOf(response.url()) === "/api/files/dirs",
    ),
  ]);
  const movePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "POST") return false;
    if (apiPathnameOf(response.url()) !== "/api/files/move") return false;
    let body: unknown;
    try {
      body = response.request().postDataJSON();
    } catch {
      return false;
    }
    const record = body as { paths?: string[]; target?: string } | null;
    return (
      record?.target === folder &&
      Array.isArray(record.paths) &&
      record.paths.includes(source)
    );
  });

  // 第一跳：把根上的文件拖进目标文件夹行（行 li 的 onDrop → `handleDrop`）。
  await rowLocator(page, source).dragTo(targetRow);
  const move = await movePromise;

  // 第二跳：POST 201 `{ok:true}`。
  expect(move.status(), "POST /api/files/move 未回 201").toBe(201);
  expect(await move.json()).toEqual({ ok: true });

  // 第三跳：重拉两口都 200。
  const [reloadFiles, reloadDirs] = await reloadPromise;
  expect(reloadFiles.status()).toBe(200);
  expect(reloadDirs.status()).toBe(200);

  // 末跳：盘上移动到目标目录（源不在、目标在）＋ 源行消失。
  // （不断言目标文件夹下的子行：见 P-B2-1，`list_files` 反斜杠 path 使嵌套文件落根。）
  expect(fs.existsSync(sourceAbsolute), "源文件仍在原处").toBe(false);
  const movedAbsolute = workspaceFile(`${folder}/${source}`);
  expect(fs.existsSync(movedAbsolute), "目标目录里没有移动后的文件").toBe(true);
  expect(fs.readFileSync(movedAbsolute, "utf8")).toBe(content);
  await expect(rowLocator(page, source)).toHaveCount(0);
  await expect(page.locator('[data-testid="files-error"]')).toHaveCount(0);

  // eslint-disable-next-line no-console
  console.log(
    `[B2 evidence] W-195 source=${source} target=${folder} POST=${move.status()} ` +
      `reload=${reloadFiles.status()}/${reloadDirs.status()}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 11. W-196 files-body 根区 drop
// ═════════════════════════════════════════════════════════════════════════

test('【文件面板】W-196 files-body 根区 drop：拖子目录文件夹 → 根区 → POST move target="." 201 → 盘上回到根', async ({
  page,
}) => {
  const folder = `b2-root-nest-${RUN_TOKEN}`;
  const innerName = `b2-root-inner-${RUN_TOKEN}`;
  const child = `${folder}/${innerName}`;
  // 源用**子目录**（`list_dirs` 是工作区相对 POSIX）——嵌套文件在 Windows 上因
  // `list_files` 反斜杠 path 落不到父目录下（P-B2-1）；本控件测的是根区落点，不含那条。
  const childAbsolute = makeFolderFixture(child);
  // 落点用**一个真文件行**：文件行不处理 drop（`TreeRow` 的 onDrop 对非目录早退），
  // 事件冒泡到 `files-body` 的根区口。★ 不能拿"列表底部"当落点——根层目录多时
  // 底部那行仍是目录行，会先被行口搬进目录、再冒泡到根口二次搬（真机已撞）。
  const dropFile = `b2-root-drop-${RUN_TOKEN}.txt`;
  writeFileFixture(dropFile, `b2 root drop target ${RUN_TOKEN}\n`);

  await openFilePanel(page);
  const folderRow = rowLocator(page, folder);
  await expect(folderRow).toBeVisible();
  await folderRow.click(); // 展开，子行才可拖
  const childRow = rowLocator(page, child);
  await expect(childRow).toBeVisible();
  const dropRow = rowLocator(page, dropFile);
  await expect(dropRow).toBeVisible();

  // 移动后 `handleDrop` 会重拉 files + dirs（`FilePanel.tsx:658-661`）：先挂等待再拖。
  const reloadPromise = Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files",
    ),
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        apiPathnameOf(response.url()) === "/api/files/dirs",
    ),
  ]);
  const movePromise = page.waitForResponse((response) => {
    if (response.request().method() !== "POST") return false;
    if (apiPathnameOf(response.url()) !== "/api/files/move") return false;
    let bodyJson: unknown;
    try {
      bodyJson = response.request().postDataJSON();
    } catch {
      return false;
    }
    const record = bodyJson as { paths?: string[]; target?: string } | null;
    // 根标记＝ `"."`（P-39 `file_writes.py` 的 `WORKSPACE_ROOT_TARGET`；空串会被
    // MoveDto 的 IsNotEmpty 拒掉）。旧断言 `target === ""` 已作废。
    return (
      record?.target === "." &&
      Array.isArray(record.paths) &&
      record.paths.includes(child)
    );
  });

  // 第一跳：拖到根区（落在一个文件行上，事件冒泡到 files-body 的根区口）。
  await childRow.dragTo(dropRow);
  const move = await movePromise;

  // 第二跳：POST 体 `{paths:[子路径], target:"."}`，201 `{ok:true}`。
  expect(move.status(), "POST /api/files/move 未回 201").toBe(201);
  expect(await move.json()).toEqual({ ok: true });

  // 第三跳：重拉两口都 200。
  const [reloadFiles, reloadDirs] = await reloadPromise;
  expect(reloadFiles.status()).toBe(200);
  expect(reloadDirs.status()).toBe(200);

  // 末跳：盘上从子目录回到工作区根＋根行上屏。
  expect(fs.existsSync(childAbsolute), "子目录里的源目录仍在").toBe(false);
  const rootAbsolute = workspaceFile(innerName);
  expect(fs.existsSync(rootAbsolute), "工作区根上没有移动后的目录").toBe(true);
  await expect(rowLocator(page, child)).toHaveCount(0);
  await expect(rowLocator(page, innerName)).toBeVisible();
  await expect(page.locator('[data-testid="files-error"]')).toHaveCount(0);

  // eslint-disable-next-line no-console
  console.log(
    `[B2 evidence] W-196 source=${child} target="." POST=${move.status()} ` +
      `reload=${reloadFiles.status()}/${reloadDirs.status()}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 12. W-198 网格行单击
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板】W-198 网格行单击：aria-selected 翻转", async ({ page }) => {
  const fileA = `b2-grid-a-${RUN_TOKEN}.txt`;
  const fileB = `b2-grid-b-${RUN_TOKEN}.txt`;
  writeFileFixture(fileA, `b2 grid a ${RUN_TOKEN}\n`);
  writeFileFixture(fileB, `b2 grid b ${RUN_TOKEN}\n`);

  await openFilePanel(page);
  // 第一跳：切到网格视图（`gridFiles` = 平铺文件清单）。
  await page.locator('[data-testid="files-view-grid"]').click();
  const grid = page.locator('[data-testid="files-grid"]');
  await expect(grid).toBeVisible();

  const cellA = page.locator(`[data-testid="file-grid-${fileA}"]`);
  const cellB = page.locator(`[data-testid="file-grid-${fileB}"]`);
  await expect(cellA).toBeVisible();
  await expect(cellB).toBeVisible();
  await expect(cellA).toHaveAttribute("aria-selected", "false");

  // 第二跳：点格子 A ⇒ `setSelectedPath`。
  await cellA.click();
  await expect(cellA).toHaveAttribute("aria-selected", "true");

  // 第三跳：点格子 B ⇒ 选中态转移。
  await cellB.click();
  await expect(cellB).toHaveAttribute("aria-selected", "true");
  await expect(cellA).toHaveAttribute("aria-selected", "false");
});

// ═════════════════════════════════════════════════════════════════════════
// 13. W-199 网格行双击
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板】W-199 网格行双击：新标签 GET /api/local-file 200 → 原字节", async ({
  page,
  context,
}) => {
  const relativePath = `b2-grid-open-${RUN_TOKEN}.txt`;
  const content = `b2 grid open original ${RUN_TOKEN}\n`;
  const absolutePath = writeFileFixture(relativePath, content);

  await openFilePanel(page);
  await page.locator('[data-testid="files-view-grid"]').click();
  const cell = page.locator(`[data-testid="file-grid-${relativePath}"]`);
  await expect(cell).toBeVisible();

  // 第一跳：网格格双击 ⇒ `openFile(entry)`。
  const pagePromise = context.waitForEvent("page");
  const responsePromise = context.waitForEvent("response", {
    predicate: (response) => {
      if (!response.url().includes("/api/local-file")) return false;
      const requested = new URL(response.url()).searchParams.get("path") ?? "";
      return path.resolve(requested) === path.resolve(absolutePath);
    },
  });
  await cell.dblclick();
  const popup = await pagePromise;
  const response = await responsePromise;

  // 第二跳：真网关 200。
  expect(response.status(), "GET /api/local-file 未回 200").toBe(200);

  // 末跳：原字节 + 新标签 URL 指向该绝对路径。
  const bytes = await response.body();
  expect(bytes.equals(fs.readFileSync(absolutePath)), "local-file 回体与盘上原字节不同").toBe(true);
  await popup.waitForLoadState("domcontentloaded");
  expect(new URL(popup.url()).searchParams.get("path")).toBe(absolutePath);
  await popup.close();

  // eslint-disable-next-line no-console
  console.log(
    `[B2 evidence] W-199 path=${relativePath} status=${response.status()} bytes=${bytes.length}`,
  );
});
