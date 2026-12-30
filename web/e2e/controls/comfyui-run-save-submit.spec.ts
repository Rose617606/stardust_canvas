/**
 * 控件全量测试 · R27 路：ComfyUI 运行台尾数 8（submit／save-run 三件／save-node 四件）
 *
 * ## 覆盖（派单 R27 ids，逐条一个 test；#8 为样板，先跑两遍绿）
 *
 * | # | 控件 id | 末跳类型 |
 * |---|---|---|
 * | 8 | `comfyui-run-save-node`（样板） | **写盘**（隔离工作流库 `<name>.json` ＋货单）＋回体＋列表回读 |
 * | 5 | `comfyui-run-save-node-input` | 本地态 → save-node 请求体 `source_node_id`（逐字） |
 * | 6 | `comfyui-run-save-node-mode` | 选中值翻转 → 两种模式各自请求体 `mode` 对得上 |
 * | 7 | `comfyui-run-save-node-name` | 输入值逐字 → 请求体 `name` → 回体 `workflow_id` → 盘上文件 |
 * | 1 | `comfyui-run-submit` | 真 `POST run` 200/201 ＋ taskId → 账本 → 状态面 → `-status-refresh` 真状态 → **云端产物落盘** |
 * | 2 | `comfyui-run-save-run-name` | 成功窗口内输入值逐字；未点保存前 0 个 save 请求 → 请求体 `name` |
 * | 3 | `comfyui-run-save-run-mode` | copy/overwrite 翻转 → 请求体 `mode` ＋回体 `mode` ＋配方 sidecar |
 * | 4 | `comfyui-run-save-run` | **写盘**（隔离库 `<name>.json`＋货单＋`recipes/<name>.json`）＋回体＋列表回读 |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；本路 8896/5246。
 * - 真请求：浏览器走 `http://localhost:5246/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**本次请求身份**（工作流 id／源节点 id／模式／新名）。
 * - 真盘：工作流库、canvas.json、工作区、账本、object_info 缓存全部指向 `controls-r27` 隔离根；
 *   写类末跳一律先 `assertInsideRoot` 再断文件存在/内容/md5。
 * - 真云端：`COMFYUI_BASE_URL=http://127.0.0.1:6006`（**现跑隧道，测试不重启任何服务**）。
 *   #1 真发活并等云端产物落盘；#2–#4 各自一份便宜工作流（EmptyImage 16 帧 → SaveImage）
 *   ——**每个用例独立 workflow id**（幂等隔离，见 `createRunWorkflowFixture`）；
 *   **两枪内**没有可保存的成功窗口 ⇒ 红（真提交/状态/失败原因留痕），不拿假状态顶。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ## 隔离硬判据（beforeAll）
 *
 * 工作流库根 / canvas.json / 工作区 / object_info 缓存 / 数据根必须在 `E2E_ISOLATION_ROOT` 下；
 * 显式拒绝仓库内缺省工作流库，否则直接红。
 *
 * ## 刀计划（只交计划；刀由 2c 下）
 *
 * | 控件 | 拆哪个末跳副作用 | 预测红在哪 |
 * |---|---|---|
 * | `submit` | `client.submit` 不调 / `ledger.begin` 不写（`comfyui_engine.py`） | run 响应等待超时，或账本 watcher 未见到 taskId |
 * | `save-run-name` | `onChange` 改 no-op（`ComfyUiRunConsolePanel.tsx:671`） | `toHaveValue(name)` 与请求体 `name` |
 * | `save-run-mode` | `onChange` 改 no-op 或 `handleSaveRun` 硬编码 `"copy"`（`:678/:293`） | 请求体 `mode` ≠ 所选 |
 * | `save-run` | 不调 `client.saveRunWorkflow`（`:292`） | save-workflow 响应等待超时；库文件断言 |
 * | `save-node-input` | `onChange` 改 no-op（`:810`） | 请求体 `source_node_id` 不含输入值 |
 * | `save-node-mode` | `onChange` 改 no-op／恒 `"save"`（`:819`） | `save_as` 名字输入不出现；请求体 `mode` |
 * | `save-node-name` | `onChange` 改 no-op（`:833`） | `toHaveValue(name)` 与请求体 `name` |
 * | `save-node` | 不调 `client.saveNodeWorkflow`（`:378`） | save-node-workflow 响应等待超时；库文件断言 |
 *
 * ## 运行命令
 *
 * ```
 * E2E_BASE_URL="http://localhost:5246" E2E_GATEWAY_URL="http://127.0.0.1:8896" \
 *   E2E_ISOLATION_ROOT="$ROOT" E2E_CANVAS_JSON="$ROOT/ws/canvas.json" \
 *   E2E_WORKFLOW_LIBRARY_DIR="$ROOT/data/comfyui-workflows" \
 *   E2E_DATA_DIR="$ROOT/data" E2E_COMFY_URL="http://127.0.0.1:6006" \
 *   npx playwright test controls/comfyui-run-save-submit.spec.ts --config=./playwright.config.ts
 * ```
 */
import { expect, test, type Page, type Request, type Response } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { skipIfAnyEnvMissing } from "../helpers/envGate";
import { assertNotPackageDefault } from "../helpers/packageDefaults";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const ISOLATION_ROOT = (process.env.E2E_ISOLATION_ROOT ?? "").trim();
const CANVAS_JSON = (process.env.E2E_CANVAS_JSON ?? "").trim();
const LIBRARY_DIR = (process.env.E2E_WORKFLOW_LIBRARY_DIR ?? "").trim();
const DATA_DIR = (process.env.E2E_DATA_DIR ?? "").trim();
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8896").replace(/\/+$/, "");
const COMFY_BASE = (process.env.E2E_COMFY_URL ?? "http://127.0.0.1:6006").replace(/\/+$/, "");

skipIfAnyEnvMissing(
  ["E2E_ISOLATION_ROOT", "E2E_CANVAS_JSON", "E2E_WORKFLOW_LIBRARY_DIR", "E2E_DATA_DIR"],
  "R27 隔离环境",
);

const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const OBJECT_INFO_CACHE = path.join(WORKSPACE_DIR, ".stardust", "object_info.json");
const ACTIVE_LEDGER = path.join(WORKSPACE_DIR, ".stardust", "active-generations.json");
const QUEUE_LEDGER = path.join(DATA_DIR, ".stardust", "generation-queue.json");
const OUTPUT_ROOT = path.join(WORKSPACE_DIR, "output_files", "comfyui");

const RUN_TOKEN = crypto.randomUUID().slice(0, 8);
const SAVE_WORKFLOW_ID = `r27node-${RUN_TOKEN}`;
const SAVE_WORKFLOW_TITLE = `R27 存件台 ${RUN_TOKEN}`;
const RUN_WORKFLOW_TITLE = `R27 可执行 ${RUN_TOKEN}`;

/** 存件 fixture：只要求工作流在库里、可被节点绑定；不跑它。 */
const SAVE_WORKFLOW = {
  "1": {
    class_type: "EmptyImage",
    inputs: { width: 16, height: 16, batch_size: 1, color: 65280 },
  },
  "2": {
    class_type: "SaveImage",
    inputs: { images: ["1", 0], filename_prefix: "r27node" },
  },
};

/**
 * 可执行 fixture：`EmptyImage` 批量 16 帧 → `SaveImage`。
 * Why 批量 16（不是 1）：`save-run` 的现场＝「账本记录还在 ＋ 产物已落地」（路由 docstring
 * 自述只覆盖这个窗口）。多帧产物让引擎逐份下载+回画布的时间窗变宽，UI 的「查状态」
 * 才有可命中的 `succeeded_count>0` 窗口——这是为了测到产品真行为，不是绕过它。
 * 成本：32×32 纯色图 16 张，云端算力可忽略。
 */
const RUN_WORKFLOW = {
  "1": {
    class_type: "EmptyImage",
    inputs: { width: 32, height: 32, batch_size: 16, color: 16711680 },
  },
  "2": {
    class_type: "SaveImage",
    inputs: { images: ["1", 0], filename_prefix: "r27" },
  },
};

/** 绑定到 SAVE_WORKFLOW 的画布节点 id（beforeAll 经真 HTTP open 造出来）。 */
let boundNodeId = "";

/**
 * 每个「真发活」用例独立一份工作流 id（fixture 内容与共用那份相同）。
 *
 * Why 不能全文件复用同一个工作流 id：网关 A3 直跑口的提交幂等按
 * `(路由, workflow_id, 载荷 sha256)` 派生键（`submit_idempotency.py` 的
 * `resolve_idempotency_key`）；派生键在 `DERIVED_KEY_REPLAY_TTL_SECONDS`（默认
 * 600s）内命中 `completed` 记录会**重放上一条已完成任务**（`decide_replay` ⇒
 * `ReplayKind.COMPLETED`）。于是同文件里后一个用例再提交同 id、同载荷时，拿到的
 * 仍是上一条已完成 taskId——账本已清空、`save-run` 的「成功窗口」（账本还在＋
 * 产物已落地）永远不出现 ⇒ 假红。每个用例换 id 即换键，真发一条新任务。
 */
function createRunWorkflowFixture(suffix: string): string {
  const workflowId = `r27run-${RUN_TOKEN}-${suffix}`;
  writeJsonFile(path.join(LIBRARY_DIR, `${workflowId}.json`), RUN_WORKFLOW);
  writeJsonFile(path.join(LIBRARY_DIR, `${workflowId}.manifest.json`), {
    title: RUN_WORKFLOW_TITLE,
    media_type: "image",
    params: { width: { node: "1", input: "width" } },
  });
  return workflowId;
}

test.setTimeout(240_000);

// ── 隔离判据 ─────────────────────────────────────────────────────────────

function assertInsideRoot(target: string, label: string): void {
  const absolute = path.resolve(target);
  const relative = path.relative(path.resolve(ISOLATION_ROOT), absolute);
  if (relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative))) return;
  throw new Error(
    `${label} 不在隔离根下：${absolute}；E2E_ISOLATION_ROOT=${path.resolve(ISOLATION_ROOT)}`,
  );
}


// ── 盘上读法（只读隔离根）───────────────────────────────────────────────

function readJsonFile<T>(filePath: string): T | null {
  try {
    return JSON.parse(fs.readFileSync(filePath, "utf8")) as T;
  } catch {
    return null;
  }
}

function sha256(buffer: Buffer): string {
  return crypto.createHash("sha256").update(buffer).digest("hex");
}

function writeJsonFile(filePath: string, payload: unknown): void {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, JSON.stringify(payload), "utf8");
}

function listFilesUnder(directory: string): string[] {
  if (!fs.existsSync(directory)) return [];
  const files: string[] = [];
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const absolute = path.join(directory, entry.name);
    if (entry.isDirectory()) files.push(...listFilesUnder(absolute));
    else if (entry.isFile()) files.push(absolute);
  }
  return files.sort();
}

function outputFilesFor(taskId: string): string[] {
  return listFilesUnder(path.join(OUTPUT_ROOT, taskId));
}

function ledgerTaskIds(): string[] {
  const ids: string[] = [];
  for (const filePath of [ACTIVE_LEDGER, QUEUE_LEDGER]) {
    const document = readJsonFile<{ records?: unknown[] }>(filePath);
    const records = document?.records;
    if (!Array.isArray(records)) continue;
    for (const record of records) {
      if (typeof record === "object" && record !== null) {
        const taskId = (record as { taskId?: unknown }).taskId;
        if (typeof taskId === "string" && taskId !== "") ids.push(taskId);
      }
    }
  }
  return ids;
}

/** 提交那一刻开始盯账本：`ledger.begin` 写在 HTTP 回执之前，而成功收口会清账，
 *  固定时刻读一次会漏（实测：1 秒内就从 active 清空）。20ms 采样把"出现过"记下来。 */
function startLedgerWatcher(): { stop: () => void; seen: () => Set<string> } {
  const seen = new Set<string>(ledgerTaskIds());
  const timer = setInterval(() => {
    for (const id of ledgerTaskIds()) seen.add(id);
  }, 20);
  return {
    stop: () => clearInterval(timer),
    seen: () => seen,
  };
}

interface CanvasNodeOnDisk {
  id?: string;
  type?: string;
  data?: Record<string, unknown>;
}

function readCanvasNode(nodeId: string): CanvasNodeOnDisk | null {
  const document = readJsonFile<{ nodes?: CanvasNodeOnDisk[] }>(CANVAS_JSON);
  return (document?.nodes ?? []).find((node) => node.id === nodeId) ?? null;
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function apiJson(
  method: string,
  pathname: string,
  payload?: unknown,
): Promise<{ status: number; body: unknown }> {
  const response = await fetch(`${GATEWAY_BASE}${pathname}`, {
    method,
    headers: { "content-type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const text = await response.text();
  let body: unknown = undefined;
  try {
    body = JSON.parse(text);
  } catch {
    body = text;
  }
  return { status: response.status, body };
}

/** 造一个画布 comfyui 节点（真 HTTP open：写 canvas.json 绑定）。 */
async function openWorkflowNode(workflowId: string): Promise<string> {
  const { status, body } = await apiJson("POST", `/api/comfyui/workflows/${workflowId}/open`, {
    target: "new",
    open_editor: false,
  });
  expect(status, `fixture open 失败：${JSON.stringify(body)}`).toBe(200);
  const receipt = body as { status?: string; node_id?: string };
  expect(receipt.status).toBe("opened");
  const nodeId = String(receipt.node_id ?? "");
  expect(nodeId).not.toBe("");
  return nodeId;
}

// ── 页面 helper ──────────────────────────────────────────────────────────

/** 浏览器侧走 vite 代理：`/canvas-api/api/...`；直连则没有前缀。谓词统一用裸路径。 */
function parsePath(responseUrl: string): string {
  const pathname = new URL(responseUrl).pathname;
  return pathname.startsWith("/canvas-api/") ? pathname.slice("/canvas-api".length) : pathname;
}

function readRequestBody(response: Response): Record<string, unknown> {
  const raw = response.request().postData() ?? "";
  try {
    const parsed: unknown = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null
      ? (parsed as Record<string, unknown>)
      : {};
  } catch {
    return {};
  }
}

interface TrackedRequests {
  items: Request[];
  stop: () => void;
}

function trackRequests(page: Page, predicate: (request: Request) => boolean): TrackedRequests {
  const items: Request[] = [];
  const handler = (request: Request): void => {
    if (predicate(request)) items.push(request);
  };
  page.on("request", handler);
  return { items, stop: () => page.off("request", handler) };
}

async function bootWorkflows(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor();
  const firstList = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      parsePath(response.url()) === "/api/comfyui/workflows",
  );
  await page.locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]').click();
  await expect(page.locator('[data-testid="comfyui-run-panel"]')).toBeVisible({ timeout: 20_000 });
  await firstList;
  // ★ P-306 产品化（2026-10-28 第 1 批）：引擎那一层（参数/上传/提交/状态/改图/登记/存件）
  //   收进「手动试跑（高级）」折叠区，默认收起——控件网要够到它们，先展开。
  //   产品层（选件、这条能调什么）不需要展开。
  const advanced = page.locator('[data-testid="comfyui-run-advanced"]');
  await expect(advanced).toBeVisible({ timeout: 20_000 });
  if ((await advanced.getAttribute("open")) === null) {
    await page.locator('[data-testid="comfyui-run-advanced-summary"]').click();
  }
}

async function selectWorkflow(page: Page, workflowId: string): Promise<void> {
  const picker = page.locator('[data-testid="comfyui-run-picker"]');
  await expect(picker.locator(`option[value="${workflowId}"]`)).toHaveCount(1, { timeout: 20_000 });
  const draftResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/draft-parameters" &&
      (response.request().postData() ?? "").includes(workflowId),
    { timeout: 30_000 },
  );
  await picker.selectOption(workflowId);
  const draftResponse = await draftResponsePromise;
  expect(draftResponse.status()).toBe(200);
  const draftBody = (await draftResponse.json()) as { draft_parameters?: unknown[] };
  expect(Array.isArray(draftBody.draft_parameters)).toBe(true);
  await expect(page.locator('[data-testid="comfyui-run-params"]')).toBeVisible({
    timeout: 20_000,
  });
}

async function fillParam(
  page: Page,
  nodeId: string,
  parameter: string,
  value: string,
): Promise<void> {
  const field = page.locator(`[data-testid="comfyui-run-param-${nodeId}-${parameter}"]`);
  await expect(field).toBeVisible();
  await field.fill(value);
}

// ── 运行 / 状态 / 保存链 helper（#1–#4）──────────────────────────────────

interface RunReceipt {
  ok?: boolean;
  task_id?: string;
}

interface StatusBody {
  batch_id?: string;
  workflow_id?: string;
  status?: string;
  terminal?: boolean;
  queued_count?: number;
  running_count?: number;
  succeeded_count?: number;
  failed_count?: number;
  output_paths?: string[];
}

interface SaveRunReceipt {
  saved?: boolean;
  mode?: string;
  source_run_id?: string;
  source_workflow_id?: string;
  workflow_id?: string;
}

interface SaveNodeReceipt {
  saved?: boolean;
  mode?: string;
  workflow_id?: string;
  source_node_id?: string;
  source_sha256?: string;
}

/** 点「提交运行」→ 真 POST 200/201 带 taskId（第一跳；不在这里等出活）。
 *  `workflowId` 必须是**本用例独占**的那一份（见 `createRunWorkflowFixture` 的幂等说明）。 */
async function clickSubmitAndGetTaskId(page: Page, workflowId: string): Promise<string> {
  const runResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === `/api/comfyui/workflows/${workflowId}/run`,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-submit"]').click();
  const runResponse = await runResponsePromise;
  expect([200, 201]).toContain(runResponse.status());
  const runBody = (await runResponse.json()) as RunReceipt;
  expect(runBody.ok).toBe(true);
  const taskId = String(runBody.task_id ?? "");
  expect(taskId).not.toBe("");
  return taskId;
}

/**
 * 抢「成功窗口」：UI 的保存运行区只在 `status.succeeded_count > 0` 时出现，而后端
 * `save-run` 的现场＝账本记录还在＋产物已落地。窗口宽度＝剩余产物的下载/回画布时间。
 * 做法：快速点「查状态」（真按钮、真 GET），一旦保存名输入出现即停；见到 404
 * （完成即清账）就认定这一枪错过。
 */
async function catchSucceededWindow(page: Page, taskId: string): Promise<boolean> {
  const refresh = page.locator('[data-testid="comfyui-run-status-refresh"]');
  const nameInput = page.locator('[data-testid="comfyui-run-save-run-name"]');
  await expect(refresh).toBeVisible({ timeout: 20_000 });
  let sawTerminalMiss = false;
  const statusPath = `/api/comfyui/runs/${taskId}/status`;
  const onResponse = (response: Response): void => {
    if (response.request().method() !== "GET" || parsePath(response.url()) !== statusPath) return;
    if (response.status() === 404) sawTerminalMiss = true;
  };
  page.on("response", onResponse);
  try {
    const deadline = Date.now() + 60_000;
    while (Date.now() < deadline) {
      if (await nameInput.isVisible().catch(() => false)) return true;
      if (sawTerminalMiss) return false;
      await refresh.click({ force: true, timeout: 2_000 }).catch(() => undefined);
      await page.waitForTimeout(10);
    }
    return await nameInput.isVisible().catch(() => false);
  } finally {
    page.off("response", onResponse);
  }
}

interface SaveRunOutcome {
  status: number;
  requestBody: Record<string, unknown>;
  body: SaveRunReceipt;
}

/** 点「存为工作流」（真 POST）。调用前名字已填、模式已选。 */
async function clickSaveRun(page: Page, taskId: string): Promise<SaveRunOutcome> {
  const responsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === `/api/comfyui/runs/${taskId}/save-workflow`,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-save-run"]').click();
  const response = await responsePromise;
  const body = (await response.json()) as SaveRunReceipt;
  return { status: response.status(), requestBody: readRequestBody(response), body };
}

/**
 * 两枪内拿到一次「成功窗口」并执行 save。错过窗口（状态 404）或点保存时账本已清
 * （400 `Completed ComfyUI run not found`）⇒ 重开一枪（新真任务）；两枪都失败才红。
 */
async function withSucceededRunAndSave(
  page: Page,
  workflowId: string,
  namePrefix: string,
  beforeSave: (taskId: string, attempt: number) => Promise<void>,
): Promise<{ taskId: string; outcome: SaveRunOutcome & { name: string } }> {
  const attemptLog: string[] = [];
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    const taskId = await clickSubmitAndGetTaskId(page, workflowId);
    const caught = await catchSucceededWindow(page, taskId);
    if (!caught) {
      attemptLog.push(`第${attempt}枪：成功窗口未命中（taskId=${taskId}）`);
      continue;
    }
    const name = `${namePrefix}-${RUN_TOKEN}-${attempt}`;
    const nameInput = page.locator('[data-testid="comfyui-run-save-run-name"]');
    await expect(nameInput).toBeVisible();
    await nameInput.fill(name);
    await expect(nameInput).toHaveValue(name);
    await beforeSave(taskId, attempt);
    const outcome = await clickSaveRun(page, taskId);
    if (outcome.status === 200) {
      return { taskId, outcome: { ...outcome, name } };
    }
    attemptLog.push(
      `第${attempt}枪：save 回 ${outcome.status} ${JSON.stringify(outcome.body)}（taskId=${taskId}）`,
    );
  }
  throw new Error(`两枪内未拿到可保存的成功窗口：${attemptLog.join("；")}`);
}

// ═════════════════════════════════════════════════════════════════════════
// 套件级准备
// ═════════════════════════════════════════════════════════════════════════

test.beforeAll(async () => {
  for (const [target, label] of [
    [LIBRARY_DIR, "工作流库根"],
    [CANVAS_JSON, "canvas.json"],
    [WORKSPACE_DIR, "工作区根"],
    [OBJECT_INFO_CACHE, "object_info 缓存"],
    [DATA_DIR, "数据根"],
  ] as const) {
    assertInsideRoot(target, label);
  }
  assertNotPackageDefault(LIBRARY_DIR, "工作流库根");

  // 工作流库 fixture：每跑一个唯一 id，同隔离根连跑两遍不覆盖上一跑的数据。
  writeJsonFile(path.join(LIBRARY_DIR, `${SAVE_WORKFLOW_ID}.json`), SAVE_WORKFLOW);
  writeJsonFile(path.join(LIBRARY_DIR, `${SAVE_WORKFLOW_ID}.manifest.json`), {
    title: SAVE_WORKFLOW_TITLE,
    media_type: "image",
    params: {},
  });

  // 说明书缓存：从现跑云端真拉一次（不是 mock）；有缓存后网关不再打云端。
  if (!fs.existsSync(OBJECT_INFO_CACHE)) {
    const response = await fetch(`${COMFY_BASE}/object_info`);
    expect(response.status, "从现跑云端拉 object_info 失败").toBe(200);
    const objectInfo = (await response.json()) as unknown;
    writeJsonFile(OBJECT_INFO_CACHE, {
      version: 1,
      fetched_at: new Date().toISOString(),
      stale: false,
      object_info: objectInfo,
    });
  }

  // 绑定节点：真 HTTP open 写 canvas.json（三格闸：type=file / pluginId=comfyui /
  // currentWorkflowId 非空）。存件四件的输入就是这个**真实节点 id**。
  boundNodeId = await openWorkflowNode(SAVE_WORKFLOW_ID);
  const node = readCanvasNode(boundNodeId);
  expect(node?.type, `画布节点 ${boundNodeId} 不在 canvas.json`).toBe("file");
  expect(node?.data?.pluginId).toBe("comfyui");
  expect(node?.data?.currentWorkflowId).toBe(SAVE_WORKFLOW_ID);
});

// ═════════════════════════════════════════════════════════════════════════
// 8. 样板 · comfyui-run-save-node（写库类）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-save-node：真实节点 → save 幂等确认 → save_as 真写工作流库（文件+货单+列表回读）", async ({
  page,
}) => {
  await bootWorkflows(page);

  // 跳 0：输入真实画布节点 id（控件输入本身由 #5 覆盖；这里是 #8 的前置态）。
  const nodeInput = page.locator('[data-testid="comfyui-run-save-node-input"]');
  await expect(nodeInput).toBeVisible({ timeout: 20_000 });
  await nodeInput.fill(boundNodeId);
  await expect(nodeInput).toHaveValue(boundNodeId);

  const tracker = trackRequests(
    page,
    (request) =>
      request.method() === "POST" &&
      parsePath(request.url()) === "/api/comfyui/workflows/save-node-workflow",
  );
  try {
    // ── 支 1：默认 save ＝幂等确认（路由 docstring：不落盘，只回已保存）──
    // 盘面快照要在点击**之前**取：同隔离根连跑时 `recipes/` 可能已由 save-run 那族建过，
    // 只断"目录不存在"会把上一跑的状态当成本次写入（实测踩过）。判据＝文件清单不变。
    const filesBeforeSave = listFilesUnder(LIBRARY_DIR);
    const saveResponsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        parsePath(response.url()) === "/api/comfyui/workflows/save-node-workflow" &&
        (response.request().postData() ?? "").includes('"mode":"save"'),
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="comfyui-run-save-node"]').click();
    const saveResponse = await saveResponsePromise;

    // 跳 1：真请求 200 ＋ 回体身份四格（source_node_id / mode / workflow_id / sha）。
    expect(saveResponse.status()).toBe(200);
    const saveRequest = readRequestBody(saveResponse);
    expect(saveRequest.source_node_id).toBe(boundNodeId);
    expect(saveRequest.mode).toBe("save");
    expect(saveRequest.name).toBeUndefined();
    const saveBody = (await saveResponse.json()) as SaveNodeReceipt;
    expect(saveBody.saved).toBe(true);
    expect(saveBody.mode).toBe("save");
    expect(saveBody.workflow_id).toBe(SAVE_WORKFLOW_ID);
    expect(saveBody.source_node_id).toBe(boundNodeId);
    expect(saveBody.source_sha256).toMatch(/^[0-9a-f]{64}$/);

    // 跳 2：save 分支**不写库**（这是路由的裁定；盘面必须证明它没写）。
    expect(listFilesUnder(LIBRARY_DIR)).toEqual(filesBeforeSave);

    // 跳 3：UI 回执面挂出同一个 workflow_id。
    const notice = page.locator('[data-testid="comfyui-run-notice"]');
    await expect(notice).toBeVisible({ timeout: 20_000 });
    await expect(notice).toContainText(`已存件 · ${SAVE_WORKFLOW_ID}`);

    // ── 支 2：save_as ＝真写工作流库（提交格式＋货单复制）──
    const targetName = `r27saved-${RUN_TOKEN}`;
    const targetFile = path.join(LIBRARY_DIR, `${targetName}.json`);
    const targetManifest = path.join(LIBRARY_DIR, `${targetName}.manifest.json`);
    assertInsideRoot(targetFile, "save_as 落点");
    assertInsideRoot(targetManifest, "save_as 货单落点");
    expect(fs.existsSync(targetFile)).toBe(false);

    await page.locator('[data-testid="comfyui-run-save-node-mode"]').selectOption("save_as");
    const nameInput = page.locator('[data-testid="comfyui-run-save-node-name"]');
    await expect(nameInput).toBeVisible({ timeout: 20_000 });
    await nameInput.fill(targetName);
    await expect(nameInput).toHaveValue(targetName);

    const writeResponsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        parsePath(response.url()) === "/api/comfyui/workflows/save-node-workflow" &&
        (response.request().postData() ?? "").includes(targetName),
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="comfyui-run-save-node"]').click();
    const writeResponse = await writeResponsePromise;

    // 跳 4：写请求体与回体（mode/name/身份逐字）。
    expect(writeResponse.status()).toBe(200);
    const writeRequest = readRequestBody(writeResponse);
    expect(writeRequest.source_node_id).toBe(boundNodeId);
    expect(writeRequest.mode).toBe("save_as");
    expect(writeRequest.name).toBe(targetName);
    const writeBody = (await writeResponse.json()) as SaveNodeReceipt;
    expect(writeBody.saved).toBe(true);
    expect(writeBody.mode).toBe("save_as");
    expect(writeBody.workflow_id).toBe(targetName);
    expect(writeBody.source_node_id).toBe(boundNodeId);
    expect(writeBody.source_sha256).toMatch(/^[0-9a-f]{64}$/);

    // 末跳 1：库文件**真出现**在隔离根下，内容＝源工作流提交格式（不是只断按钮）。
    await expect.poll(() => fs.existsSync(targetFile), { timeout: 20_000 }).toBe(true);
    const writtenBuffer = fs.readFileSync(targetFile);
    expect(writtenBuffer.length).toBeGreaterThan(0);
    expect(readJsonFile(targetFile)).toEqual(SAVE_WORKFLOW);
    // 货单跟着复制（路由 `_copy_manifest_if_present`）：标题可追回。
    await expect.poll(() => fs.existsSync(targetManifest), { timeout: 20_000 }).toBe(true);
    expect(readJsonFile(targetManifest)).toEqual({
      title: SAVE_WORKFLOW_TITLE,
      media_type: "image",
      params: {},
    });

    // 末跳 2：列表口读回（真库、真 HTTP）——新 id 在册。
    const { status: listStatus, body: listBody } = await apiJson("GET", "/api/comfyui/workflows");
    expect(listStatus).toBe(200);
    const listed = (listBody as { workflows?: { id?: string }[] }).workflows ?? [];
    expect(listed.map((row) => String(row.id ?? ""))).toContain(targetName);

    // 末跳 3：UI 回执换成新 id。
    await expect(notice).toContainText(`已存件 · ${targetName}`);

    console.log(
      `[R27 sample evidence] bound_node=${boundNodeId} save=save(no-write) save_as=${targetName} ` +
        `file=${path.basename(targetFile)}:${writtenBuffer.length}B:${sha256(writtenBuffer).slice(0, 12)} ` +
        `manifest=${path.basename(targetManifest)} requests=${tracker.items.length}`,
    );
  } finally {
    tracker.stop();
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 5. comfyui-run-save-node-input
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-save-node-input：填真实节点 id → 输入值逐字上屏 → 未点保存 0 请求 → 请求体逐字消费", async ({
  page,
}) => {
  await bootWorkflows(page);
  const input = page.locator('[data-testid="comfyui-run-save-node-input"]');
  await expect(input).toBeVisible({ timeout: 20_000 });

  const tracker = trackRequests(
    page,
    (request) =>
      request.method() === "POST" &&
      parsePath(request.url()) === "/api/comfyui/workflows/save-node-workflow",
  );
  try {
    // 跳 1：真实节点 id 逐字进受控输入。
    await input.fill(boundNodeId);
    await expect(input).toHaveValue(boundNodeId);

    // 跳 2：未点保存前 0 个 save-node 请求（输入只进本地态，不抢跑）。
    await page.waitForTimeout(150);
    expect(tracker.items).toHaveLength(0);

    // 跳 3（消费）：点保存节点（默认 save 分支）→ 请求体 source_node_id 逐字是输入值。
    const responsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        parsePath(response.url()) === "/api/comfyui/workflows/save-node-workflow" &&
        (response.request().postData() ?? "").includes(boundNodeId),
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="comfyui-run-save-node"]').click();
    const response = await responsePromise;
    expect(response.status()).toBe(200);
    const requestBody = readRequestBody(response);
    expect(requestBody.source_node_id).toBe(boundNodeId);
    expect(requestBody.mode).toBe("save");
    const body = (await response.json()) as SaveNodeReceipt;
    expect(body.workflow_id).toBe(SAVE_WORKFLOW_ID);
    await expect(page.locator('[data-testid="comfyui-run-notice"]')).toContainText(
      `已存件 · ${SAVE_WORKFLOW_ID}`,
    );
    expect(tracker.items).toHaveLength(1);

    console.log(
      `[R27 evidence] save-node-input value=${boundNodeId} request_body=${JSON.stringify(requestBody)}`,
    );
  } finally {
    tracker.stop();
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 6. comfyui-run-save-node-mode
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-save-node-mode：save/save_as 选中值翻转 → 名字输入显隐 → 两种模式请求体对得上", async ({
  page,
}) => {
  await bootWorkflows(page);
  await page.locator('[data-testid="comfyui-run-save-node-input"]').fill(boundNodeId);

  const mode = page.locator('[data-testid="comfyui-run-save-node-mode"]');
  const nameInput = page.locator('[data-testid="comfyui-run-save-node-name"]');
  await expect(mode).toBeVisible({ timeout: 20_000 });

  // 跳 1：默认 save；名字输入不出现（条件渲染 `saveNodeMode === "save_as"`）。
  await expect(mode).toHaveValue("save");
  await expect(nameInput).toHaveCount(0);

  // 跳 2：切 save_as → 选中值翻转、名字输入出现。
  await mode.selectOption("save_as");
  await expect(mode).toHaveValue("save_as");
  await expect(nameInput).toBeVisible({ timeout: 20_000 });

  // 跳 3：切回 save → 名字输入消失。
  await mode.selectOption("save");
  await expect(mode).toHaveValue("save");
  await expect(nameInput).toHaveCount(0);

  // 跳 4（消费，save_as 支）：新名 + save_as → 请求体 `mode`/`name` 与所选一致；
  // 回体 mode=save_as，且真写出库文件。
  const saveAsName = `r27mode-${RUN_TOKEN}`;
  await mode.selectOption("save_as");
  await expect(nameInput).toBeVisible();
  await nameInput.fill(saveAsName);
  const saveAsResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/save-node-workflow" &&
      (response.request().postData() ?? "").includes('"mode":"save_as"') &&
      (response.request().postData() ?? "").includes(saveAsName),
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-save-node"]').click();
  const saveAsResponse = await saveAsResponsePromise;
  expect(saveAsResponse.status()).toBe(200);
  const saveAsRequest = readRequestBody(saveAsResponse);
  expect(saveAsRequest.mode).toBe("save_as");
  expect(saveAsRequest.name).toBe(saveAsName);
  const saveAsBody = (await saveAsResponse.json()) as SaveNodeReceipt;
  expect(saveAsBody.mode).toBe("save_as");
  expect(saveAsBody.workflow_id).toBe(saveAsName);
  await expect
    .poll(() => fs.existsSync(path.join(LIBRARY_DIR, `${saveAsName}.json`)), { timeout: 20_000 })
    .toBe(true);

  // 跳 5（消费，save 支）：切回 save → 请求体 `mode: "save"`、不带 name；回体 mode=save。
  await mode.selectOption("save");
  await expect(nameInput).toHaveCount(0);
  const saveResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/save-node-workflow" &&
      (response.request().postData() ?? "").includes('"mode":"save"'),
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-save-node"]').click();
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status()).toBe(200);
  const saveRequest = readRequestBody(saveResponse);
  expect(saveRequest.mode).toBe("save");
  expect(saveRequest.name).toBeUndefined();
  const saveBody = (await saveResponse.json()) as SaveNodeReceipt;
  expect(saveBody.mode).toBe("save");

  console.log(
    `[R27 evidence] save-node-mode save_as_body=${JSON.stringify(saveAsRequest)} ` +
      `save_body=${JSON.stringify(saveRequest)} file=${saveAsName}.json`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 7. comfyui-run-save-node-name
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-save-node-name：仅 save_as 出现 → 名字逐字 → 未点保存 0 请求 → 请求体 name → 盘上同名文件", async ({
  page,
}) => {
  await bootWorkflows(page);
  await page.locator('[data-testid="comfyui-run-save-node-input"]').fill(boundNodeId);
  const mode = page.locator('[data-testid="comfyui-run-save-node-mode"]');
  const nameInput = page.locator('[data-testid="comfyui-run-save-node-name"]');

  // 跳 1：save 模式不出现（条件渲染），切 save_as 才出现。
  await expect(mode).toHaveValue("save");
  await expect(nameInput).toHaveCount(0);
  await mode.selectOption("save_as");
  await expect(nameInput).toBeVisible({ timeout: 20_000 });

  const tracker = trackRequests(
    page,
    (request) =>
      request.method() === "POST" &&
      parsePath(request.url()) === "/api/comfyui/workflows/save-node-workflow",
  );
  try {
    // 跳 2：名字输入值逐字（受控输入）。
    const saveName = `r27name-${RUN_TOKEN}`;
    await nameInput.fill(saveName);
    await expect(nameInput).toHaveValue(saveName);

    // 跳 3：未点保存前 0 个 save-node 请求。
    await page.waitForTimeout(150);
    expect(tracker.items).toHaveLength(0);

    // 跳 4（消费）：请求体 name 逐字；回体 workflow_id＝派生 id（＝安全文件名）。
    const responsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        parsePath(response.url()) === "/api/comfyui/workflows/save-node-workflow" &&
        (response.request().postData() ?? "").includes(saveName),
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="comfyui-run-save-node"]').click();
    const response = await responsePromise;
    expect(response.status()).toBe(200);
    const requestBody = readRequestBody(response);
    expect(requestBody.name).toBe(saveName);
    expect(requestBody.mode).toBe("save_as");
    const body = (await response.json()) as SaveNodeReceipt;
    expect(body.workflow_id).toBe(saveName);

    // 末跳：盘上同名工作流文件真出现（隔离根下），内容＝源提交格式。
    const writtenPath = path.join(LIBRARY_DIR, `${saveName}.json`);
    assertInsideRoot(writtenPath, "save-node-name 落点");
    await expect.poll(() => fs.existsSync(writtenPath), { timeout: 20_000 }).toBe(true);
    expect(readJsonFile(writtenPath)).toEqual(SAVE_WORKFLOW);

    console.log(
      `[R27 evidence] save-node-name name=${saveName} request_body=${JSON.stringify(requestBody)} ` +
        `file=${path.basename(writtenPath)}:${fs.statSync(writtenPath).size}B:${sha256(
          fs.readFileSync(writtenPath),
        ).slice(0, 12)}`,
    );
  } finally {
    tracker.stop();
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 1. comfyui-run-submit
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-submit：选件 → 改参 → 真提交 → 账本出现 taskId → 查状态真回体 → 云端产物落盘", async ({
  page,
}) => {
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("submit");
  await bootWorkflows(page);
  await selectWorkflow(page, runWorkflowId);

  // 第一跳：改一个旋钮（overrides 的来源）——消费链在提交体里断。
  await fillParam(page, "1", "width", "48");

  const watcher = startLedgerWatcher();
  try {
    const runResponsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        parsePath(response.url()) === `/api/comfyui/workflows/${runWorkflowId}/run`,
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="comfyui-run-submit"]').click();
    const runResponse = await runResponsePromise;

    // 第二跳：真请求 200/201 ＋ task_id 回执 ＋ 提交体带本次参数覆盖（不许停在 201）。
    expect([200, 201]).toContain(runResponse.status());
    const runBody = (await runResponse.json()) as RunReceipt;
    expect(runBody.ok).toBe(true);
    const taskId = String(runBody.task_id ?? "");
    expect(taskId).not.toBe("");
    expect(runResponse.request().postData() ?? "").toContain('"1.width":48');

    // 第三跳：账本真记过这一条（begin 在回执之前；成功收口会清账——watcher 记"出现过"）。
    await expect
      .poll(() => watcher.seen().has(taskId), { timeout: 10_000, intervals: [50, 100, 200] })
      .toBe(true);

    // 第四跳：回执通知与状态面真上屏（同一 taskId 驱动）。
    const notice = page.locator('[data-testid="comfyui-run-notice"]');
    await expect(notice).toBeVisible({ timeout: 20_000 });
    await expect(notice).toContainText(taskId);
    const statusSection = page.locator('[data-testid="comfyui-run-status"]');
    await expect(statusSection).toBeVisible({ timeout: 20_000 });

    // 第五跳：`-status-refresh` 读到真状态（running/succeeded）并上屏；
    // 回体身份＝本 taskId、正路两档之一。
    const statusResponsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        parsePath(response.url()) === `/api/comfyui/runs/${taskId}/status`,
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="comfyui-run-status-refresh"]').click();
    const statusResponse = await statusResponsePromise;
    expect(statusResponse.status()).toBe(200);
    const statusBody = (await statusResponse.json()) as StatusBody;
    expect(statusBody.batch_id).toBe(taskId);
    expect(statusBody.workflow_id).toBe(runWorkflowId);
    expect(["running", "succeeded"]).toContain(String(statusBody.status));
    expect(typeof statusBody.succeeded_count).toBe("number");
    expect(typeof statusBody.running_count).toBe("number");
    await expect
      .poll(() => statusSection.textContent(), { timeout: 20_000 })
      .toMatch(/(running|succeeded) · 排队 \d+ \/ 运行 \d+ \/ 成功 \d+ \/ 失败 \d+/);

    // 末跳 1：**真实云端产物落盘**（不是 200 就停）——PNG 真字节、路径在隔离根下。
    let landed: string[] = [];
    await expect
      .poll(
        () => {
          landed = outputFilesFor(taskId);
          return landed.length;
        },
        { timeout: 120_000, intervals: [100, 250, 500, 1000] },
      )
      .toBeGreaterThan(0);
    for (const filePath of landed) {
      assertInsideRoot(filePath, "产物落点");
      const bytes = fs.readFileSync(filePath);
      expect(bytes.length).toBeGreaterThan(0);
      expect([...bytes.subarray(0, 8)]).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    }

    // 末跳 2：云端回执同源——history 里这条 completed，outputs 文件名与落盘件一致。
    const historyResponse = await fetch(`${COMFY_BASE}/history/${taskId}`);
    expect(historyResponse.status).toBe(200);
    const history = (await historyResponse.json()) as Record<
      string,
      {
        status?: { completed?: boolean; status_str?: string };
        outputs?: Record<string, { images?: { filename?: string }[] }>;
      }
    >;
    const record = history[taskId];
    expect(record?.status?.completed).toBe(true);
    expect(record?.status?.status_str).toBe("success");
    const historyFilenames = Object.values(record?.outputs ?? {})
      .flatMap((output) => (Array.isArray(output?.images) ? output.images : []))
      .map((image) => String(image?.filename ?? ""))
      .filter((name: string) => name !== "");
    expect(historyFilenames.length).toBeGreaterThan(0);
    for (const filePath of landed) {
      expect(historyFilenames).toContain(path.basename(filePath));
    }

    console.log(
      `[R27 evidence] submit task_id=${taskId} status=${String(statusBody.status)} ` +
        `outputs=${landed
          .map((filePath) => `${path.basename(filePath)}:${fs.statSync(filePath).size}B:${sha256(
            fs.readFileSync(filePath),
          ).slice(0, 12)}`)
          .join(",")}`,
    );
  } finally {
    watcher.stop();
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 2. comfyui-run-save-run-name
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-save-run-name：真成功窗口内出现 → 输入值逐字 → 未点保存 0 请求 → 请求体 name 逐字", async ({
  page,
}) => {
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("save-run-name");
  await bootWorkflows(page);
  await selectWorkflow(page, runWorkflowId);

  const saveTracker = trackRequests(
    page,
    (request) =>
      request.method() === "POST" &&
      parsePath(request.url()).startsWith("/api/comfyui/runs/") &&
      parsePath(request.url()).endsWith("/save-workflow"),
  );
  try {
    let observedZero = false;
    const { taskId, outcome } = await withSucceededRunAndSave(
      page,
      runWorkflowId,
      "r27name",
      async () => {
        // 跳 1：保存名输入**只在真成功窗口（succeeded_count>0）出现**——能填就是窗口命中。
        const nameInput = page.locator('[data-testid="comfyui-run-save-run-name"]');
        await expect(nameInput).toBeVisible();
        // 跳 2：未点保存前 0 个 save 请求（名字只是本地态）。
        expect(saveTracker.items).toHaveLength(0);
        observedZero = true;
      },
    );
    expect(observedZero).toBe(true);

    // 跳 3：请求体 name 逐字；回体身份真。
    expect(outcome.status).toBe(200);
    expect(outcome.requestBody.mode).toBe("copy");
    expect(outcome.requestBody.name).toBe(outcome.name);
    expect(outcome.body.saved).toBe(true);
    expect(outcome.body.mode).toBe("copy");
    expect(outcome.body.source_run_id).toBe(taskId);
    expect(outcome.body.workflow_id).toBe(outcome.name);

    // 末跳：名字真进了库（文件出现）＋UI 回执同 id。
    const writtenPath = path.join(LIBRARY_DIR, `${outcome.name}.json`);
    assertInsideRoot(writtenPath, "save-run-name 落点");
    await expect.poll(() => fs.existsSync(writtenPath), { timeout: 20_000 }).toBe(true);
    expect(readJsonFile(writtenPath)).toEqual(RUN_WORKFLOW);
    await expect(page.locator('[data-testid="comfyui-run-notice"]')).toContainText(
      `已存为工作流 · ${outcome.name}`,
    );

    console.log(
      `[R27 evidence] save-run-name task_id=${taskId} name=${outcome.name} ` +
        `request_body=${JSON.stringify(outcome.requestBody)} file=${path.basename(writtenPath)}`,
    );
  } finally {
    saveTracker.stop();
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 3. comfyui-run-save-run-mode
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-save-run-mode：copy/overwrite 翻转 → 请求体 mode 对得上 → overwrite 写同名源＋配方 sidecar", async ({
  page,
}) => {
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("save-run-mode");
  await bootWorkflows(page);
  await selectWorkflow(page, runWorkflowId);

  let modeSnapshot = "";
  const { taskId, outcome } = await withSucceededRunAndSave(
    page,
    runWorkflowId,
    "r27mode",
    async (_, attempt) => {
      const mode = page.locator('[data-testid="comfyui-run-save-run-mode"]');
      await expect(mode).toBeVisible();
      // 跳 1：默认 copy；切 overwrite / 切回 / 再切 overwrite —— 选中值真翻转。
      await expect(mode).toHaveValue("copy");
      await mode.selectOption("overwrite");
      await expect(mode).toHaveValue("overwrite");
      await mode.selectOption("copy");
      await expect(mode).toHaveValue("copy");
      await mode.selectOption("overwrite");
      await expect(mode).toHaveValue("overwrite");
      modeSnapshot = `attempt=${attempt},copy→overwrite→copy→overwrite`;
    },
  );

  // 跳 2：请求体与回体都必须是 overwrite（不是只断按钮）。
  expect(outcome.status).toBe(200);
  expect(outcome.requestBody.mode).toBe("overwrite");
  expect(outcome.body.saved).toBe(true);
  expect(outcome.body.mode).toBe("overwrite");
  expect(outcome.body.source_run_id).toBe(taskId);
  expect(outcome.body.source_workflow_id).toBe(runWorkflowId);
  expect(outcome.body.workflow_id).toBe(runWorkflowId);

  // 末跳：overwrite 支真写「源工作流同名文件」＋配方 sidecar（隔离根下）。
  const sourcePath = path.join(LIBRARY_DIR, `${runWorkflowId}.json`);
  assertInsideRoot(sourcePath, "overwrite 落点");
  expect(readJsonFile(sourcePath)).toEqual(RUN_WORKFLOW);
  const recipePath = path.join(LIBRARY_DIR, "recipes", `${runWorkflowId}.json`);
  assertInsideRoot(recipePath, "overwrite 配方落点");
  await expect.poll(() => fs.existsSync(recipePath), { timeout: 20_000 }).toBe(true);
  const recipe = readJsonFile<{
    schema_version?: number;
    source_run_id?: string;
    source_workflow_id?: string;
    source_sha256?: string;
    params?: Record<string, unknown>;
    reference_image_paths?: unknown[];
    saved_at?: number;
  }>(recipePath);
  expect(recipe?.source_run_id).toBe(taskId);
  expect(recipe?.source_workflow_id).toBe(runWorkflowId);
  expect(recipe?.source_sha256).toMatch(/^[0-9a-f]{64}$/);
  await expect(page.locator('[data-testid="comfyui-run-notice"]')).toContainText(
    `已存为工作流 · ${runWorkflowId}`,
  );

  console.log(
    `[R27 evidence] save-run-mode ${modeSnapshot} request_body=${JSON.stringify(
      outcome.requestBody,
    )} recipe=${path.basename(recipePath)}:${sha256(fs.readFileSync(recipePath)).slice(0, 12)}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 4. comfyui-run-save-run
// ═════════════════════════════════════════════════════════════════════════

test("【入口·运行台】comfyui-run-save-run：真成功窗口 → 点保存运行 → 隔离库文件＋货单＋配方落盘 → 列表回读", async ({
  page,
}) => {
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("save-run");
  await bootWorkflows(page);
  await selectWorkflow(page, runWorkflowId);

  const { taskId, outcome } = await withSucceededRunAndSave(
    page,
    runWorkflowId,
    "r27save",
    async () => {
      const mode = page.locator('[data-testid="comfyui-run-save-run-mode"]');
      await expect(mode).toHaveValue("copy");
    },
  );

  // 跳 2：真回执四格（不是只断按钮）。
  expect(outcome.status).toBe(200);
  expect(outcome.requestBody.mode).toBe("copy");
  expect(outcome.requestBody.name).toBe(outcome.name);
  expect(outcome.body.saved).toBe(true);
  expect(outcome.body.mode).toBe("copy");
  expect(outcome.body.source_run_id).toBe(taskId);
  expect(outcome.body.source_workflow_id).toBe(runWorkflowId);
  expect(outcome.body.workflow_id).toBe(outcome.name);

  // 末跳 1：工作流库文件真出现（隔离根下）＋内容＝源提交格式。
  const targetFile = path.join(LIBRARY_DIR, `${outcome.name}.json`);
  const targetManifest = path.join(LIBRARY_DIR, `${outcome.name}.manifest.json`);
  const recipeFile = path.join(LIBRARY_DIR, "recipes", `${outcome.name}.json`);
  for (const [target, label] of [
    [targetFile, "save-run 落点"],
    [targetManifest, "save-run 货单落点"],
    [recipeFile, "save-run 配方落点"],
  ] as const) {
    assertInsideRoot(target, label);
  }
  await expect.poll(() => fs.existsSync(targetFile), { timeout: 20_000 }).toBe(true);
  const fileBytes = fs.readFileSync(targetFile);
  expect(readJsonFile(targetFile)).toEqual(RUN_WORKFLOW);
  await expect.poll(() => fs.existsSync(targetManifest), { timeout: 20_000 }).toBe(true);
  expect(readJsonFile(targetManifest)).toEqual({
    title: RUN_WORKFLOW_TITLE,
    media_type: "image",
    params: { width: { node: "1", input: "width" } },
  });
  await expect.poll(() => fs.existsSync(recipeFile), { timeout: 20_000 }).toBe(true);
  const recipe = readJsonFile<{ source_run_id?: string; source_workflow_id?: string }>(recipeFile);
  expect(recipe?.source_run_id).toBe(taskId);
  expect(recipe?.source_workflow_id).toBe(runWorkflowId);

  // 末跳 2：列表口读回（真库、真 HTTP）——新 id 在册。
  const { status: listStatus, body: listBody } = await apiJson("GET", "/api/comfyui/workflows");
  expect(listStatus).toBe(200);
  const listed = (listBody as { workflows?: { id?: string }[] }).workflows ?? [];
  expect(listed.map((row) => String(row.id ?? ""))).toContain(outcome.name);

  // 末跳 3：UI 回执带同一个 id。
  await expect(page.locator('[data-testid="comfyui-run-notice"]')).toContainText(
    `已存为工作流 · ${outcome.name}`,
  );

  console.log(
    `[R27 evidence] save-run task_id=${taskId} name=${outcome.name} ` +
      `file=${path.basename(targetFile)}:${fileBytes.length}B:${sha256(fileBytes).slice(0, 12)} ` +
      `recipe=${path.basename(recipeFile)}`,
  );
});
