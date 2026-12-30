/**
 * 控件全量测试 · R18 路：ComfyUI 运行台（15 个控件 ＋ 样板 `comfyui-run-submit`）
 *
 * ## 覆盖（派单 R18 ids，逐条一个 test；样板另列第 0 条）
 *
 * | # | 控件 id | 末跳类型 |
 * |---|---|---|
 * | 0 | `comfyui-run-submit`（样板） | **真实云端产物落盘**＋账本出现/清账＋云端 history 回执＋UI 回执通知 |
 * | 1 | `comfyui-run-picker` | UI（draft-parameters 200 → 参数面＋旋钮行上屏） |
 * | 2 | `comfyui-run-dependencies-btn` | UI（dependencies 200 → 依赖面；models=[] 的已登记偏组） |
 * | 3 | `comfyui-run-edit-submit` | **写盘**（工作流 JSON 变更＋sha）＋回体 issues＋UI 编辑结果 |
 * | 4 | `comfyui-run-input-file` | **写盘**（工作区原名文件）＋**远端 input**（真 ComfyUI `/view` 回读）＋UI 列表 |
 * | 5 | `comfyui-run-input-kind` | 媒种选择进入上传消费链（multipart `media_kind`＋回体/列表） |
 * | 6 | `comfyui-run-input-upload` | 文件选择框拉起 → 选中后走真实上传链（工作区写盘＋UI） |
 * | 7 | `comfyui-run-node-input` | 本地输入态 → `node-lookup` 请求路径消费该值 |
 * | 8 | `comfyui-run-node-lookup` | UI（node-workflows 200 → 结果行上屏；读 canvas.json 绑定） |
 * | 9 | `comfyui-run-ops` | 本地文本态 → `edit-submit` 请求体 `operations` 消费该文本 |
 * | 10 | `comfyui-run-param-{node}-{param}` | 四类控件（checkbox/select/textarea/input）→ build-ops 消费链 |
 * | 11 | `comfyui-run-register-btn` | **写盘**（canvas.json 节点 receipts/summary）＋回体 summary |
 * | 12 | `comfyui-run-register-node` | 本地输入态 → register 请求体 `source_node_id` |
 * | 13 | `comfyui-run-register-prompt` | 本地输入态 → register 请求体 `prompt_id` |
 * | 14 | `comfyui-run-status-refresh` | GET run-status 200 → 状态行更新（账本真记录） |
 * | 15 | `comfyui-run-build-ops` | 本地态（参数改动 → `set_node_parameter` ops 文本）→ edit 消费链 |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；本路 8881/5231。
 * - 真请求：浏览器走 `http://localhost:5231/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**本次请求身份**（工作流 id / 方法 / 回体键）。
 * - 真盘：工作流库、canvas.json、工作区、账本、object_info 缓存全部指向 `controls-r18` 隔离根。
 * - 真云端：`COMFYUI_BASE_URL=http://127.0.0.1:6006`（**现跑云端**，测试不重启任何服务）；
 *   `comfyui-run-submit` 真发活并等云端产物落盘（末跳不停在 201/200）。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ## 隔离硬判据（beforeAll）
 *
 * 工作流库根 / canvas.json / 工作区 / object_info 缓存必须在 `E2E_ISOLATION_ROOT` 下；
 * 显式拒绝仓库内缺省工作流库，否则直接红。
 *
 * ## 刀计划（只交计划；刀由 2c 下）
 *
 * | 控件 | 拆哪个末跳副作用 | 预测红在哪 |
 * |---|---|---|
 * | `submit` | `ledger.begin` 不写 / 不调 `client.submit` | 账本 watcher 未见到 taskId；云端 history 查无 |
 * | `picker` | `selectWorkflow` 不调 `draftParameters` | 参数面等待超时 |
 * | `dependencies-btn` | 跳过 `setDependencies` | 依赖面可见断言 |
 * | `edit-submit` | 跳过 `_write_json_atomically(...)` | 盘上工作流 sha/值断言 |
 * | `input-file` | 跳过 `store_uploaded_file` / `upload_image` | 工作区文件断言 / 远端 `/view` 断言 |
 * | `input-kind` | 上传硬编码 `"image"` | multipart 回体 `media_kind` / 列表断言 |
 * | `input-upload` | `inputFileRef.current?.click()` 改 no-op | filechooser 事件超时 |
 * | `node-input` | `setNodeInput` 改 no-op | lookup 请求路径不含新值 |
 * | `node-lookup` | 跳过 `setNodeLookup` | 结果行可见断言 |
 * | `ops` | `setOpsText` 改 no-op | edit 请求体 `operations` 断言 |
 * | `param-*` | 对应 onChange 改 no-op | opsText 里缺该键/值 |
 * | `register-btn` | 跳过 `patch_node_data` | canvas.json receipts 断言 |
 * | `register-node` | `setRegisterNode` 改 no-op | register 请求体 `source_node_id` 断言 |
 * | `register-prompt` | `setRegisterPrompt` 改 no-op | register 请求体 `prompt_id` 断言 |
 * | `status-refresh` | `handleRefreshStatus` 改 no-op | 刷新请求等待超时 |
 * | `build-ops` | `handleBuildOps` 改 no-op | ops textarea 仍空 |
 *
 * ## 运行命令
 *
 * ```
 * E2E_BASE_URL="http://localhost:5231" E2E_GATEWAY_URL="http://127.0.0.1:8881" \
 *   E2E_ISOLATION_ROOT="$ROOT" E2E_CANVAS_JSON="$ROOT/ws/canvas.json" \
 *   E2E_WORKFLOW_LIBRARY_DIR="$ROOT/data/comfyui-workflows" \
 *   E2E_DATA_DIR="$ROOT/data" E2E_COMFY_URL="http://127.0.0.1:6006" \
 *   npx playwright test controls/comfyui-run-console.spec.ts --config=./playwright.config.ts
 * ```
 */
import { expect, test, type Page } from "@playwright/test";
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
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8881").replace(/\/+$/, "");
const COMFY_BASE = (process.env.E2E_COMFY_URL ?? "http://127.0.0.1:6006").replace(/\/+$/, "");

skipIfAnyEnvMissing(
  ["E2E_ISOLATION_ROOT", "E2E_CANVAS_JSON", "E2E_WORKFLOW_LIBRARY_DIR", "E2E_DATA_DIR"],
  "R18 隔离环境",
);

const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const OBJECT_INFO_CACHE = path.join(WORKSPACE_DIR, ".stardust", "object_info.json");
const ACTIVE_LEDGER = path.join(WORKSPACE_DIR, ".stardust", "active-generations.json");
const QUEUE_LEDGER = path.join(DATA_DIR, ".stardust", "generation-queue.json");

const RUN_TOKEN = crypto.randomUUID().slice(0, 8);
const RUN_WORKFLOW_ID = `r18run-${RUN_TOKEN}`;
const DRAFT_WORKFLOW_ID = `r18draft-${RUN_TOKEN}`;
const RUN_TITLE = `R18 可执行 ${RUN_TOKEN}`;
const DRAFT_TITLE = `R18 参数台 ${RUN_TOKEN}`;

const RUN_WORKFLOW = {
  "1": {
    class_type: "EmptyImage",
    inputs: { width: 32, height: 32, batch_size: 1, color: 16711680 },
  },
  "2": {
    class_type: "SaveImage",
    inputs: { images: ["1", 0], filename_prefix: "r18" },
  },
};

const DRAFT_WORKFLOW = {
  "1": { class_type: "LoadImage", inputs: { image: "example.png" } },
  "2": {
    class_type: "ImageScale",
    inputs: {
      image: ["1", 0],
      upscale_method: "bilinear",
      width: 128,
      height: 128,
      crop: "disabled",
    },
  },
  "3": {
    class_type: "CLIPTextEncode",
    inputs: { text: "r18 textarea prompt", clip: ["4", 0] },
  },
  "4": {
    class_type: "ImageStitch",
    inputs: {
      image1: ["2", 0],
      image2: ["2", 0],
      direction: "right",
      match_image_size: true,
      spacing_width: 0,
      spacing_color: "white",
    },
  },
  "5": { class_type: "PreviewImage", inputs: { images: ["2", 0] } },
};

const TRANSPARENT_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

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
  const seen = new Set<string>();
  for (const id of ledgerTaskIds()) seen.add(id);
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

function listFilesUnder(directory: string): string[] {
  if (!fs.existsSync(directory)) return [];
  const files: string[] = [];
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const absolute = path.join(directory, entry.name);
    if (entry.isDirectory()) files.push(...listFilesUnder(absolute));
    else if (entry.isFile()) files.push(absolute);
  }
  return files;
}

function outputFilesFor(taskId: string): string[] {
  return listFilesUnder(path.join(WORKSPACE_DIR, "output_files", "comfyui", taskId));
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

/** 前置：经真 HTTP 发一条云端小任务，回 taskId（登记/状态两族控件要一个真实 prompt_id）。 */
async function submitRunViaApi(workflowId: string): Promise<string> {
  const { status, body } = await apiJson("POST", `/api/comfyui/workflows/${workflowId}/run`, {});
  expect(status, `fixture run 失败：${JSON.stringify(body)}`).toBe(200);
  const receipt = body as { ok?: boolean; task_id?: string };
  expect(receipt.ok).toBe(true);
  const taskId = String(receipt.task_id ?? "");
  expect(taskId).not.toBe("");
  return taskId;
}

function readWorkflowOnDisk(workflowId: string): Record<string, unknown> {
  return readJsonFile<Record<string, unknown>>(
    path.join(LIBRARY_DIR, `${workflowId}.json`),
  ) as Record<string, unknown>;
}

/**
 * 每个「真发活」用例独立一份工作流 id（fixture 内容与共用那份相同）。
 *
 * Why 不能全文件复用同一个工作流 id：网关 A3 直跑口的提交幂等按
 * `(路由, workflow_id, 载荷 sha256)` 派生键（`submit_idempotency.py` 的
 * `resolve_idempotency_key`）；派生键在 `DERIVED_KEY_REPLAY_TTL_SECONDS`（默认
 * 600s）内命中 `completed` 记录会**重放上一条已完成任务**（`decide_replay` ⇒
 * `ReplayKind.COMPLETED`）。于是同文件里第二条同 id、同载荷（`{}`）的用例拿到
 * 的仍是旧 taskId——账本早已清空、也没有新的 success 窗口 ⇒ 假红。
 * 每个用例换 id 即换键，真发一条新任务。
 */
function createRunWorkflowFixture(suffix: string): string {
  const workflowId = `r18run-${RUN_TOKEN}-${suffix}`;
  writeJsonFile(path.join(LIBRARY_DIR, `${workflowId}.json`), RUN_WORKFLOW);
  writeJsonFile(path.join(LIBRARY_DIR, `${workflowId}.manifest.json`), {
    title: RUN_TITLE,
    media_type: "image",
    params: {},
  });
  return workflowId;
}

// ── 页面 helper ──────────────────────────────────────────────────────────

/** 浏览器侧走 vite 代理：`/canvas-api/api/...`；直连则没有前缀。谓词统一用裸路径。 */
function parsePath(responseUrl: string): string {
  const pathname = new URL(responseUrl).pathname;
  return pathname.startsWith("/canvas-api/") ? pathname.slice("/canvas-api".length) : pathname;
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

async function fillParam(page: Page, nodeId: string, parameter: string, value: string): Promise<void> {
  const field = page.locator(`[data-testid="comfyui-run-param-${nodeId}-${parameter}"]`);
  await expect(field).toBeVisible();
  await field.fill(value);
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
  writeJsonFile(path.join(LIBRARY_DIR, `${RUN_WORKFLOW_ID}.json`), RUN_WORKFLOW);
  writeJsonFile(path.join(LIBRARY_DIR, `${RUN_WORKFLOW_ID}.manifest.json`), {
    title: RUN_TITLE,
    media_type: "image",
    params: {},
  });
  writeJsonFile(path.join(LIBRARY_DIR, `${DRAFT_WORKFLOW_ID}.json`), DRAFT_WORKFLOW);
  writeJsonFile(path.join(LIBRARY_DIR, `${DRAFT_WORKFLOW_ID}.manifest.json`), {
    title: DRAFT_TITLE,
    media_type: "image",
    params: { prompt: { node: "3", input: "text" } },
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
});

// ═════════════════════════════════════════════════════════════════════════
// 0. 样板 · comfyui-run-submit
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-submit：选件 → 改参 → 真提交 → 账本出现 taskId → 云端产物落盘 → 回执上屏", async ({
  page,
}) => {
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const sampleWorkflowId = createRunWorkflowFixture("submit");
  await bootWorkflows(page);
  await selectWorkflow(page, sampleWorkflowId);

  // 第一跳：改一个旋钮（overrides 的来源）——消费链在提交体里断。
  await fillParam(page, "1", "width", "48");

  const watcher = startLedgerWatcher();
  let taskId = "";
  try {
    const runResponsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        parsePath(response.url()) === `/api/comfyui/workflows/${sampleWorkflowId}/run`,
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="comfyui-run-submit"]').click();
    const runResponse = await runResponsePromise;

    // 第二跳：真请求 200 ＋ task_id 回执 ＋ 提交体带本次参数覆盖。
    expect(runResponse.status()).toBe(200);
    const runBody = (await runResponse.json()) as { ok?: boolean; task_id?: string };
    expect(runBody.ok).toBe(true);
    taskId = String(runBody.task_id ?? "");
    expect(taskId).not.toBe("");
    expect(runResponse.request().postData() ?? "").toContain('"1.width":48');

    // 第三跳：账本真记过这一条（begin 在回执之前；成功收口会清账——watcher 记"出现过"）。
    await expect
      .poll(() => watcher.seen().has(taskId), { timeout: 10_000, intervals: [50, 100, 200] })
      .toBe(true);
  } finally {
    watcher.stop();
  }

  // 回执通知也带着同一个任务号（UI 与请求同源）。
  const notice = page.locator('[data-testid="comfyui-run-notice"]');
  await expect(notice).toBeVisible({ timeout: 20_000 });
  await expect(notice).toContainText(taskId);

  // 第四跳：账本收口（成功即清账）——两条账本里都不再有这条活动记录。
  await expect
    .poll(() => ledgerTaskIds().includes(taskId), { timeout: 60_000, intervals: [100, 200, 500] })
    .toBe(false);

  // 末跳 1：**真实云端产物落盘**（不是 201/200 就停）——PNG 真字节、路径在 taskId 落点下。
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
    const bytes = fs.readFileSync(filePath);
    expect(bytes.length).toBeGreaterThan(0);
    expect([...bytes.subarray(0, 8)]).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  }

  // 末跳 2：云端回执同源——history 里这条 completed，outputs 文件名与落盘件一致。
  const historyResponse = await fetch(`${COMFY_BASE}/history/${taskId}`);
  expect(historyResponse.status).toBe(200);
  const history = (await historyResponse.json()) as Record<string, { status?: { completed?: boolean; status_str?: string }; outputs?: Record<string, { images?: { filename?: string }[] }> }>;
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

  // 末跳 3：UI 上屏——回执通知带任务号，状态面挂出（真 taskId 驱动）。
  const statusSection = page.locator('[data-testid="comfyui-run-status"]');
  await expect(statusSection).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('[data-testid="comfyui-run-notice"]')).toContainText(taskId);

  console.log(
    `[R18 sample evidence] task_id=${taskId} outputs=${landed
      .map((filePath) => `${path.basename(filePath)}:${fs.statSync(filePath).size}B:${sha256(
        fs.readFileSync(filePath),
      ).slice(0, 12)}`)
      .join(",")}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 1. comfyui-run-picker
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-picker：选件 → POST draft-parameters 200 → 参数面与四类旋钮上屏", async ({
  page,
}) => {
  await bootWorkflows(page);
  const picker = page.locator('[data-testid="comfyui-run-picker"]');
  await expect(picker.locator(`option[value="${DRAFT_WORKFLOW_ID}"]`)).toHaveCount(1, {
    timeout: 20_000,
  });

  const draftResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/draft-parameters" &&
      (response.request().postData() ?? "").includes(DRAFT_WORKFLOW_ID),
    { timeout: 30_000 },
  );
  await picker.selectOption(DRAFT_WORKFLOW_ID);
  const draftResponse = await draftResponsePromise;

  // 跳 1：真请求 200，回体 title 与控件清单。
  expect(draftResponse.status()).toBe(200);
  const body = (await draftResponse.json()) as {
    workflow_id?: string;
    workflow_title?: string;
    source_sha256?: string;
    draft_parameters?: { node_id?: string; parameter?: string; control?: string }[];
  };
  expect(body.workflow_id).toBe(DRAFT_WORKFLOW_ID);
  expect(body.workflow_title).toBe(DRAFT_TITLE);
  expect(body.source_sha256).toMatch(/^[0-9a-f]{64}$/);
  const controls = new Map(
    (body.draft_parameters ?? []).map((item) => [
      `${item.node_id}.${item.parameter}`,
      item.control,
    ]),
  );
  expect(controls.get("1.image")).toBe("media");
  expect(controls.get("2.width")).toBe("number");
  expect(controls.get("2.upscale_method")).toBe("enum");
  expect(controls.get("3.text")).toBe("textarea");
  expect(controls.get("4.match_image_size")).toBe("boolean");

  // 跳 2：UI 参数面与四类旋钮行上屏（参数值来自回体）。
  const params = page.locator('[data-testid="comfyui-run-params"]');
  await expect(params).toBeVisible({ timeout: 20_000 });
  await expect(params.getByText("1.image")).toBeVisible();
  await expect(page.locator('[data-testid="comfyui-run-param-2-width"]')).toHaveValue("128");
  await expect(page.locator('[data-testid="comfyui-run-param-2-upscale_method"]')).toHaveValue(
    "bilinear",
  );
  await expect(page.locator('[data-testid="comfyui-run-param-3-text"]')).toHaveValue(
    "r18 textarea prompt",
  );
  await expect(page.locator('[data-testid="comfyui-run-param-4-match_image_size"]')).toBeChecked();

  console.log(
    `[R18 evidence] picker workflow=${DRAFT_WORKFLOW_ID} controls=${[...controls.entries()]
      .map(([key, control]) => `${key}:${control}`)
      .join(",")}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 2. comfyui-run-dependencies-btn
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-dependencies-btn：点依赖 → GET dependencies 200 → 依赖面（0 个模型依赖）上屏", async ({
  page,
}) => {
  await bootWorkflows(page);
  await selectWorkflow(page, RUN_WORKFLOW_ID);

  const depsResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      parsePath(response.url()) === `/api/comfyui/workflows/${RUN_WORKFLOW_ID}/dependencies`,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-dependencies-btn"]').click();
  const depsResponse = await depsResponsePromise;

  // 跳 1：真请求 200 ＋ 回体（提交格式没有 properties.models ＝ 已登记偏组）。
  expect(depsResponse.status()).toBe(200);
  const body = (await depsResponse.json()) as { workflow_id?: string; models?: unknown[] };
  expect(body.workflow_id).toBe(RUN_WORKFLOW_ID);
  expect(Array.isArray(body.models)).toBe(true);
  expect(body.models).toHaveLength(0);

  // 跳 2：依赖面上屏，行文案与回体同源（0 个模型依赖 ＋ 已登记说明）。
  const section = page.locator('[data-testid="comfyui-run-dependencies"]');
  await expect(section).toBeVisible({ timeout: 20_000 });
  await expect(section.getByText("0 个模型依赖")).toBeVisible();
  // 提示改成人话（P-306：内部字段名不上屏）——钉「引擎没报模型依赖」这句稳定的表态。
  await expect(section.getByText("引擎没报模型依赖", { exact: false })).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 3. comfyui-run-edit-submit（含节点 data.prompt 双写）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-edit-submit：改提示词 ops → POST edit 200 → 工作流 JSON 落盘（workflow_id 支）", async ({
  page,
}) => {
  // 运行台前端只发 `workflow_id` 支（`comfyuiRunApi.editWorkflow`），路由的
  // `source_node_id` 支（含节点 `data.prompt` 双写）不在本控件负载里——按前端契约
  // 不可达，登记在报告；这里断本控件真能到达的那条链。
  const editWorkflowId = `r18edit-${RUN_TOKEN}`;
  const beforeText = `r18 before ${RUN_TOKEN}`;
  const editedText = `r18 edited ${RUN_TOKEN}`;
  writeJsonFile(path.join(LIBRARY_DIR, `${editWorkflowId}.json`), {
    "1": {
      class_type: "CLIPTextEncode",
      inputs: { text: beforeText, clip: ["missing", 0] },
    },
    "2": { class_type: "PreviewImage", inputs: { images: ["missing", 0] } },
  });
  writeJsonFile(path.join(LIBRARY_DIR, `${editWorkflowId}.manifest.json`), {
    title: `R18 编辑 ${RUN_TOKEN}`,
    media_type: "image",
    params: { prompt: { node: "1", input: "text" } },
  });

  await bootWorkflows(page);
  await selectWorkflow(page, editWorkflowId);

  const beforeSha = sha256(
    fs.readFileSync(path.join(LIBRARY_DIR, `${editWorkflowId}.json`)),
  );
  const operations = [
    { type: "set_node_parameter", node_id: "1", parameter: "text", value: editedText },
  ];
  await page.locator('[data-testid="comfyui-run-ops"]').fill(JSON.stringify(operations));

  const editResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/edit",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-edit-submit"]').click();
  const editResponse = await editResponsePromise;

  // 跳 1：真请求体带本次 workflow_id / operations / CAS 指纹。
  expect(editResponse.status()).toBe(200);
  const requestBody = JSON.parse(editResponse.request().postData() ?? "{}") as {
    workflow_id?: string;
    operations?: unknown[];
    expected_source_sha256?: string;
  };
  expect(requestBody.workflow_id).toBe(editWorkflowId);
  expect(requestBody.operations).toEqual(operations);
  expect(requestBody.expected_source_sha256).toMatch(/^[0-9a-f]{64}$/);

  // 跳 2：回体（已保存 ＋ 应用 1 条 ＋ 新 sha）。
  const body = (await editResponse.json()) as {
    saved?: boolean;
    workflow_id?: string;
    operations_applied?: number;
    issues?: unknown[];
    source_sha256?: string;
  };
  expect(body.saved).toBe(true);
  expect(body.workflow_id).toBe(editWorkflowId);
  expect(body.operations_applied).toBe(1);
  expect(Array.isArray(body.issues)).toBe(true);
  expect(body.source_sha256).toMatch(/^[0-9a-f]{64}$/);

  // 跳 3：工作流 JSON 真落盘（值变了、字节 sha 变了）。
  const afterSha = sha256(fs.readFileSync(path.join(LIBRARY_DIR, `${editWorkflowId}.json`)));
  expect(afterSha).not.toBe(beforeSha);
  const workflow = readWorkflowOnDisk(editWorkflowId);
  const editedNode = workflow["1"] as { inputs?: Record<string, unknown> };
  expect(editedNode.inputs?.text).toBe(editedText);

  // 末跳：UI 编辑结果面（回体计数同源）。
  await expect(page.locator('[data-testid="comfyui-run-edit-result"]')).toContainText(
    "已保存 · 应用 1 条",
  );

  console.log(
    `[R18 evidence] edit-submit workflow=${editWorkflowId} ` +
      `sha=${beforeSha.slice(0, 12)}→${afterSha.slice(0, 12)} text=${editedText}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 4. comfyui-run-input-file
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-input-file：选文件 → POST inputs/import 200 → 工作区原名落盘＋云端 input 回读 → 列表上屏", async ({
  page,
}) => {
  await bootWorkflows(page);
  await selectWorkflow(page, DRAFT_WORKFLOW_ID);
  await expect(page.locator('[data-testid="comfyui-run-inputs"]')).toBeVisible({
    timeout: 20_000,
  });

  const uploadName = `r18input-${RUN_TOKEN}.png`;
  const importResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/inputs/import",
    { timeout: 60_000 },
  );
  await page.setInputFiles(
    '[data-testid="comfyui-run-input-file"]',
    { name: uploadName, mimeType: "image/png", buffer: TRANSPARENT_PNG },
    { timeout: 20_000 },
  );
  const importResponse = await importResponsePromise;

  // 跳 1：真 multipart 请求 200 ＋ 三格回执。
  expect(importResponse.status()).toBe(200);
  const body = (await importResponse.json()) as {
    filename?: string;
    media_kind?: string;
    workspace_path?: string;
  };
  expect(body.media_kind).toBe("image");
  const remoteName = String(body.filename ?? "");
  const workspacePath = String(body.workspace_path ?? "");
  expect(remoteName).toMatch(/^hub-.+\.png$/);
  expect(workspacePath).not.toBe("");

  // 跳 2：工作区真落盘（原名或其让位名；字节与 fixture 同源）。
  const landedPath = path.resolve(WORKSPACE_DIR, workspacePath);
  expect(fs.existsSync(landedPath)).toBe(true);
  expect(sha256(fs.readFileSync(landedPath))).toBe(sha256(TRANSPARENT_PNG));

  // 跳 3：云端 input 真回读（不是"调用了个函数"；取的是 ComfyUI 的 /view）。
  const viewResponse = await fetch(
    `${COMFY_BASE}/view?filename=${encodeURIComponent(remoteName)}&type=input`,
  );
  expect(viewResponse.status, `云端 /view 回读失败：${remoteName}`).toBe(200);
  const remoteBytes = Buffer.from(await viewResponse.arrayBuffer());
  expect(sha256(remoteBytes)).toBe(sha256(TRANSPARENT_PNG));

  // 末跳：UI 输入列表上屏（文件名 · 媒种 · 工作区路径）。
  const listItem = page.locator('[data-testid="comfyui-run-inputs"] li', {
    hasText: remoteName,
  });
  await expect(listItem).toBeVisible({ timeout: 20_000 });
  await expect(listItem).toContainText("image");
  await expect(listItem).toContainText(workspacePath);

  console.log(
    `[R18 evidence] input-file remote=${remoteName} workspace=${workspacePath} ` +
      `sha=${sha256(TRANSPARENT_PNG).slice(0, 12)}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 5. comfyui-run-input-kind
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-input-kind：媒种改 audio → 上传 → 回体 media_kind=audio＋列表与云端同源", async ({
  page,
}) => {
  await bootWorkflows(page);
  await selectWorkflow(page, DRAFT_WORKFLOW_ID);
  await expect(page.locator('[data-testid="comfyui-run-inputs"]')).toBeVisible({
    timeout: 20_000,
  });

  // 跳 1：控件本身——select 改为 audio（上传时由 DOM 读取，不是 React state）。
  const kindSelect = page.locator('[data-testid="comfyui-run-input-kind"]');
  await kindSelect.selectOption("audio");
  await expect(kindSelect).toHaveValue("audio");

  const uploadName = `r18kind-${RUN_TOKEN}.wav`;
  const wavBytes = Buffer.concat([
    Buffer.from("RIFF", "ascii"),
    Buffer.from([36, 0, 0, 0]),
    Buffer.from("WAVEfmt ", "ascii"),
    Buffer.from([16, 0, 0, 0, 1, 0, 1, 0, 68, 172, 0, 0, 136, 88, 1, 0, 2, 0, 16, 0]),
  ]);
  const importResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/inputs/import",
    { timeout: 60_000 },
  );
  await page.setInputFiles(
    '[data-testid="comfyui-run-input-file"]',
    { name: uploadName, mimeType: "audio/wav", buffer: wavBytes },
    { timeout: 20_000 },
  );
  const importResponse = await importResponsePromise;

  // 跳 2：服务端收到的媒种＝控件选中的值（回体与请求体两证）。
  expect(importResponse.status()).toBe(200);
  const body = (await importResponse.json()) as {
    filename?: string;
    media_kind?: string;
    workspace_path?: string;
  };
  expect(body.media_kind).toBe("audio");
  const requestText = importResponse.request().postData() ?? "";
  if (requestText !== "") {
    expect(requestText).toContain('name="media_kind"');
    expect(requestText).toContain("audio");
  }
  const remoteName = String(body.filename ?? "");
  expect(remoteName).toMatch(/^hub-.+\.wav$/);

  // 跳 3：工作区落盘与云端 input 回读。
  const landedPath = path.resolve(WORKSPACE_DIR, String(body.workspace_path ?? ""));
  expect(fs.existsSync(landedPath)).toBe(true);
  expect(sha256(fs.readFileSync(landedPath))).toBe(sha256(wavBytes));
  const viewResponse = await fetch(
    `${COMFY_BASE}/view?filename=${encodeURIComponent(remoteName)}&type=input`,
  );
  expect(viewResponse.status).toBe(200);
  expect(sha256(Buffer.from(await viewResponse.arrayBuffer()))).toBe(sha256(wavBytes));

  // 末跳：列表显示 audio 媒种。
  const listItem = page.locator('[data-testid="comfyui-run-inputs"] li', {
    hasText: remoteName,
  });
  await expect(listItem).toBeVisible({ timeout: 20_000 });
  await expect(listItem).toContainText("audio");
});

// ═════════════════════════════════════════════════════════════════════════
// 6. comfyui-run-input-upload
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-input-upload：点上传钮 → 文件选择框拉起 → 选中文件走真实上传链 → 列表上屏", async ({
  page,
}) => {
  await bootWorkflows(page);
  await selectWorkflow(page, DRAFT_WORKFLOW_ID);
  await expect(page.locator('[data-testid="comfyui-run-inputs"]')).toBeVisible({
    timeout: 20_000,
  });

  // 跳 1：按钮拉起系统文件选择框（Playwright 的 filechooser 事件是可观察终点）。
  const fileChooserPromise = page.waitForEvent("filechooser", { timeout: 20_000 });
  await page.locator('[data-testid="comfyui-run-input-upload"]').click();
  const fileChooser = await fileChooserPromise;
  expect(fileChooser.isMultiple()).toBe(false);

  // 跳 2：选中文件后行走真实上传链（同一控件链的后续跳，不是替身）。
  const uploadName = `r18upload-${RUN_TOKEN}.png`;
  const importResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/inputs/import",
    { timeout: 60_000 },
  );
  await fileChooser.setFiles({
    name: uploadName,
    mimeType: "image/png",
    buffer: TRANSPARENT_PNG,
  });
  const importResponse = await importResponsePromise;
  expect(importResponse.status()).toBe(200);
  const body = (await importResponse.json()) as {
    filename?: string;
    workspace_path?: string;
  };
  const remoteName = String(body.filename ?? "");
  expect(remoteName).not.toBe("");

  // 跳 3：工作区落盘。
  const landedPath = path.resolve(WORKSPACE_DIR, String(body.workspace_path ?? ""));
  expect(fs.existsSync(landedPath)).toBe(true);
  expect(sha256(fs.readFileSync(landedPath))).toBe(sha256(TRANSPARENT_PNG));

  // 末跳：列表上屏。
  await expect(
    page.locator('[data-testid="comfyui-run-inputs"] li', { hasText: remoteName }),
  ).toBeVisible({ timeout: 20_000 });
});

// ═════════════════════════════════════════════════════════════════════════
// 7. comfyui-run-node-input
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-node-input：输入画布节点 id → lookup 请求路径逐字消费该值 → 结果面上屏", async ({
  page,
}) => {
  const canvasNodeId = await openWorkflowNode(DRAFT_WORKFLOW_ID);
  await bootWorkflows(page);

  const field = page.locator('[data-testid="comfyui-run-node-input"]');
  await expect(field).toBeVisible();
  await field.fill(canvasNodeId);
  await expect(field).toHaveValue(canvasNodeId);

  // 消费链：lookup 的 URL 里必须逐字是本次输入值（不是别的节点 id）。
  const lookupResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      parsePath(response.url()) === `/api/comfyui/node-workflows/${encodeURIComponent(canvasNodeId)}`,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-node-lookup"]').click();
  const lookupResponse = await lookupResponsePromise;
  expect(new URL(lookupResponse.url()).pathname).toContain(
    `/node-workflows/${encodeURIComponent(canvasNodeId)}`,
  );
  expect(lookupResponse.status()).toBe(200);

  // 末跳：结果面上屏（本控件的值确实被下游消费）。
  await expect(page.locator('[data-testid="comfyui-run-node-result"]')).toBeVisible({
    timeout: 20_000,
  });
});

// ═════════════════════════════════════════════════════════════════════════
// 8. comfyui-run-node-lookup
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-node-lookup：按节点查 → GET node-workflows 200 → 回体四格＋结果行（读 canvas.json 绑定）", async ({
  page,
}) => {
  const canvasNodeId = await openWorkflowNode(DRAFT_WORKFLOW_ID);
  await bootWorkflows(page);
  await page.locator('[data-testid="comfyui-run-node-input"]').fill(canvasNodeId);

  const lookupResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      parsePath(response.url()) === `/api/comfyui/node-workflows/${encodeURIComponent(canvasNodeId)}`,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-node-lookup"]').click();
  const lookupResponse = await lookupResponsePromise;

  // 跳 1：真请求 200 ＋ 回体身份四格（id / title / current_workflow_id / state）。
  expect(lookupResponse.status()).toBe(200);
  const body = (await lookupResponse.json()) as {
    id?: string;
    title?: string;
    current_workflow_id?: string;
    source_node_id?: string;
    state?: string;
    node_count?: number;
  };
  expect(body.id).toBe(DRAFT_WORKFLOW_ID);
  expect(body.title).toBe(DRAFT_TITLE);
  expect(body.current_workflow_id).toBe(DRAFT_WORKFLOW_ID);
  expect(body.source_node_id).toBe(canvasNodeId);
  expect(body.state).toBe("saved");
  expect(body.node_count).toBe(Object.keys(DRAFT_WORKFLOW).length);

  // 末跳：结果行上屏（title · workflow_id · state）。
  const result = page.locator('[data-testid="comfyui-run-node-result"]');
  await expect(result).toBeVisible({ timeout: 20_000 });
  await expect(result).toContainText(DRAFT_TITLE);
  await expect(result).toContainText(DRAFT_WORKFLOW_ID);
  await expect(result).toContainText("saved");
});

// ═════════════════════════════════════════════════════════════════════════
// 9. comfyui-run-ops
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-ops：文本区写 ops → edit 请求体逐字消费 → 工作流 JSON 落盘", async ({
  page,
}) => {
  await bootWorkflows(page);
  await selectWorkflow(page, DRAFT_WORKFLOW_ID);

  const operations = [
    { type: "set_node_parameter", node_id: "2", parameter: "height", value: 200 },
  ];
  const opsText = JSON.stringify(operations);
  const opsField = page.locator('[data-testid="comfyui-run-ops"]');
  await opsField.fill(opsText);
  await expect(opsField).toHaveValue(opsText);

  const editResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/edit",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-edit-submit"]').click();
  const editResponse = await editResponsePromise;

  // 跳 1：请求体里的 operations 就是文本区那一份（逐字消费）。
  expect(editResponse.status()).toBe(200);
  const requestBody = JSON.parse(editResponse.request().postData() ?? "{}") as {
    workflow_id?: string;
    operations?: unknown[];
  };
  expect(requestBody.workflow_id).toBe(DRAFT_WORKFLOW_ID);
  expect(requestBody.operations).toEqual(operations);

  // 跳 2：盘上工作流 JSON 真变了。
  const workflow = readWorkflowOnDisk(DRAFT_WORKFLOW_ID);
  const node = workflow["2"] as { inputs?: Record<string, unknown> };
  expect(node.inputs?.height).toBe(200);

  // 末跳：UI 编辑结果面。
  await expect(page.locator('[data-testid="comfyui-run-edit-result"]')).toContainText(
    "已保存 · 应用 1 条",
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 10. comfyui-run-param-{node}-{param}（四类控件）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-param-{node}-{param}：number/enum/textarea/checkbox 四类改动 → build-ops → edit 请求体与盘上四值", async ({
  page,
}) => {
  await bootWorkflows(page);
  await selectWorkflow(page, DRAFT_WORKFLOW_ID);

  const promptMarker = `r18 param textarea ${RUN_TOKEN}`;
  await fillParam(page, "2", "width", "320");
  await page.locator('[data-testid="comfyui-run-param-2-upscale_method"]').selectOption("lanczos");
  await fillParam(page, "3", "text", promptMarker);
  await page.locator('[data-testid="comfyui-run-param-4-match_image_size"]').uncheck();

  // 控件回读：值已进本地态。
  await expect(page.locator('[data-testid="comfyui-run-param-2-width"]')).toHaveValue("320");
  await expect(
    page.locator('[data-testid="comfyui-run-param-2-upscale_method"]'),
  ).toHaveValue("lanczos");
  await expect(page.locator('[data-testid="comfyui-run-param-3-text"]')).toHaveValue(
    promptMarker,
  );
  await expect(
    page.locator('[data-testid="comfyui-run-param-4-match_image_size"]'),
  ).not.toBeChecked();

  // 消费链：build-ops 把改动合成 set_node_parameter。
  await page.locator('[data-testid="comfyui-run-build-ops"]').click();
  const opsText = await page.locator('[data-testid="comfyui-run-ops"]').inputValue();
  const operations = JSON.parse(opsText) as {
    type?: string;
    node_id?: string;
    parameter?: string;
    value?: unknown;
  }[];
  const byKey = new Map(operations.map((operation) => [
    `${operation.node_id}.${operation.parameter}`,
    operation,
  ]));
  expect(operations).toHaveLength(4);
  expect(byKey.get("2.width")).toEqual({
    type: "set_node_parameter",
    node_id: "2",
    parameter: "width",
    value: 320,
  });
  expect(byKey.get("2.upscale_method")?.value).toBe("lanczos");
  expect(byKey.get("3.text")?.value).toBe(promptMarker);
  expect(byKey.get("4.match_image_size")?.value).toBe(false);

  // 末跳 1：edit 请求体消费同一份 ops。
  const editResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/edit",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-edit-submit"]').click();
  const editResponse = await editResponsePromise;
  expect(editResponse.status()).toBe(200);
  const requestBody = JSON.parse(editResponse.request().postData() ?? "{}") as {
    operations?: unknown[];
  };
  expect(requestBody.operations).toEqual(operations);

  // 末跳 2：盘上四值真落（number / enum / string / boolean 各一）。
  const workflow = readWorkflowOnDisk(DRAFT_WORKFLOW_ID);
  const node2 = workflow["2"] as { inputs?: Record<string, unknown> };
  const node3 = workflow["3"] as { inputs?: Record<string, unknown> };
  const node4 = workflow["4"] as { inputs?: Record<string, unknown> };
  expect(node2.inputs?.width).toBe(320);
  expect(node2.inputs?.upscale_method).toBe("lanczos");
  expect(node3.inputs?.text).toBe(promptMarker);
  expect(node4.inputs?.match_image_size).toBe(false);

  // 末跳 3：UI 编辑结果面。
  await expect(page.locator('[data-testid="comfyui-run-edit-result"]')).toContainText(
    "已保存 · 应用 4 条",
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 11. comfyui-run-register-btn
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-register-btn：登记外部跑批 → POST runs 200 → canvas.json receipts/summary 落盘＋结果行", async ({
  page,
}) => {
  const canvasNodeId = await openWorkflowNode(DRAFT_WORKFLOW_ID);
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("register-btn");
  const watcher = startLedgerWatcher();
  let promptId = "";
  try {
    promptId = await submitRunViaApi(runWorkflowId);
    await expect
      .poll(() => watcher.seen().has(promptId), { timeout: 10_000, intervals: [50, 100, 200] })
      .toBe(true);
  } finally {
    watcher.stop();
  }
  // 等这条真任务收口（账本清空）再登记，避免后台 finish 与画布写并发。
  await expect
    .poll(() => ledgerTaskIds().includes(promptId), { timeout: 30_000, intervals: [100, 200, 500] })
    .toBe(false);

  await bootWorkflows(page);
  await page.locator('[data-testid="comfyui-run-register-prompt"]').fill(promptId);
  await page.locator('[data-testid="comfyui-run-register-node"]').fill(canvasNodeId);

  const registerResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/runs",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-register-btn"]').click();
  const registerResponse = await registerResponsePromise;

  // 跳 1：真请求 200 ＋ 回体三键。
  expect(registerResponse.status()).toBe(200);
  const body = (await registerResponse.json()) as {
    prompt_id?: string;
    registered?: boolean;
    summary?: { queuedCount?: number; runningCount?: number };
  };
  expect(body.prompt_id).toBe(promptId);
  expect(body.registered).toBe(true);
  expect(body.summary?.queuedCount).toBeGreaterThanOrEqual(1);
  expect(body.summary?.runningCount).toBe(0);

  // 跳 2：canvas.json 节点 data 真写 receipts ＋ summary（不是只回了 200）。
  await expect
    .poll(() => {
      const node = readCanvasNode(canvasNodeId);
      const receipts = node?.data?.["comfyui-run-receipts"];
      return Array.isArray(receipts) ? receipts.length : 0;
    }, { timeout: 20_000, intervals: [100, 200, 500] })
    .toBeGreaterThanOrEqual(1);
  const node = readCanvasNode(canvasNodeId);
  const receipts = node?.data?.["comfyui-run-receipts"] as {
    promptId?: string;
    sourceNodeId?: string;
    state?: string;
  }[];
  const receipt = receipts.find((item) => item.promptId === promptId);
  expect(receipt).toBeDefined();
  expect(receipt?.sourceNodeId).toBe(canvasNodeId);
  expect(receipt?.state).toBe("queued");
  expect(node?.data?.["comfyuiRunSummary"]).toEqual(body.summary);

  // 末跳：UI 登记结果行（排队/运行计数与回体同源）。
  await expect(page.locator('[data-testid="comfyui-run-register-result"]')).toContainText(
    `已登记 · 排队 ${body.summary?.queuedCount} / 运行 ${body.summary?.runningCount}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 12. comfyui-run-register-node
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-register-node：node 输入 → register 请求体 source_node_id 逐字消费", async ({
  page,
}) => {
  const canvasNodeId = await openWorkflowNode(DRAFT_WORKFLOW_ID);
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("register-node");
  const watcher = startLedgerWatcher();
  let promptId = "";
  try {
    promptId = await submitRunViaApi(runWorkflowId);
    await expect
      .poll(() => watcher.seen().has(promptId), { timeout: 10_000, intervals: [50, 100, 200] })
      .toBe(true);
  } finally {
    watcher.stop();
  }
  await expect
    .poll(() => ledgerTaskIds().includes(promptId), { timeout: 30_000, intervals: [100, 200, 500] })
    .toBe(false);

  await bootWorkflows(page);
  await page.locator('[data-testid="comfyui-run-register-prompt"]').fill(promptId);
  const nodeField = page.locator('[data-testid="comfyui-run-register-node"]');
  await nodeField.fill(canvasNodeId);
  await expect(nodeField).toHaveValue(canvasNodeId);

  const registerResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/runs",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-register-btn"]').click();
  const registerResponse = await registerResponsePromise;

  // 消费链：请求体的 source_node_id 就是控件里的值。
  expect(registerResponse.status()).toBe(200);
  const requestBody = JSON.parse(registerResponse.request().postData() ?? "{}") as {
    prompt_id?: string;
    source_node_id?: string;
  };
  expect(requestBody.source_node_id).toBe(canvasNodeId);
  expect(requestBody.prompt_id).toBe(promptId);
});

// ═════════════════════════════════════════════════════════════════════════
// 13. comfyui-run-register-prompt
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-register-prompt：prompt_id 输入 → register 请求体 prompt_id 逐字消费", async ({
  page,
}) => {
  const canvasNodeId = await openWorkflowNode(DRAFT_WORKFLOW_ID);
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("register-prompt");
  const watcher = startLedgerWatcher();
  let promptId = "";
  try {
    promptId = await submitRunViaApi(runWorkflowId);
    await expect
      .poll(() => watcher.seen().has(promptId), { timeout: 10_000, intervals: [50, 100, 200] })
      .toBe(true);
  } finally {
    watcher.stop();
  }
  await expect
    .poll(() => ledgerTaskIds().includes(promptId), { timeout: 30_000, intervals: [100, 200, 500] })
    .toBe(false);

  await bootWorkflows(page);
  const promptField = page.locator('[data-testid="comfyui-run-register-prompt"]');
  await promptField.fill(promptId);
  await expect(promptField).toHaveValue(promptId);
  await page.locator('[data-testid="comfyui-run-register-node"]').fill(canvasNodeId);

  const registerResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/runs",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-register-btn"]').click();
  const registerResponse = await registerResponsePromise;

  // 消费链：请求体的 prompt_id 就是控件里的值。
  expect(registerResponse.status()).toBe(200);
  const requestBody = JSON.parse(registerResponse.request().postData() ?? "{}") as {
    prompt_id?: string;
    source_node_id?: string;
  };
  expect(requestBody.prompt_id).toBe(promptId);
  expect(requestBody.source_node_id).toBe(canvasNodeId);
});

// ═════════════════════════════════════════════════════════════════════════
// 14. comfyui-run-status-refresh
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-status-refresh：点查状态 → GET run-status 真回体 → 状态行/错误面随回体更新（完成即清账 404 分支确定性）", async ({
  page,
}) => {
  // 幂等隔离：本用例独占一个工作流 id（同 id 同载荷会被网关重放上一发已完成任务）。
  const runWorkflowId = createRunWorkflowFixture("status-refresh");
  await bootWorkflows(page);
  await selectWorkflow(page, runWorkflowId);

  const runResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === `/api/comfyui/workflows/${runWorkflowId}/run`,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-submit"]').click();
  const runResponse = await runResponsePromise;
  expect(runResponse.status()).toBe(200);
  const runBody = (await runResponse.json()) as { task_id?: string };
  const taskId = String(runBody.task_id ?? "");
  expect(taskId).not.toBe("");
  await expect(page.locator('[data-testid="comfyui-run-status"]')).toBeVisible({
    timeout: 20_000,
  });

  // 第一跳：先等自动轮询的"立即那一发"落地（状态行出现或错误面出现），
  // 再点「查状态」——保证下面抓到的是按钮触发的那一发，不是自动轮询。
  await expect
    .poll(
      async () => {
        const statusLine =
          (await page.locator('[data-testid="comfyui-run-status"] p').nth(1).textContent()) ?? "";
        const errorVisible = await page
          .locator('[data-testid="comfyui-run-error"]')
          .isVisible()
          .catch(() => false);
        return statusLine !== "…" || errorVisible;
      },
      { timeout: 20_000, intervals: [50, 100, 200] },
    )
    .toBe(true);
  const statusPath = `/api/comfyui/runs/${encodeURIComponent(taskId)}/status`;
  const firstRefreshPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && parsePath(response.url()) === statusPath,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-status-refresh"]').click();
  const firstRefresh = await firstRefreshPromise;
  const firstBody = (await firstRefresh.json()) as {
    status?: string;
    terminal?: boolean;
    code?: string;
    message?: string;
  };
  expect([200, 404]).toContain(firstRefresh.status());
  if (firstRefresh.status() === 200) {
    expect(["running", "succeeded"]).toContain(firstBody.status);
    await expect(page.locator('[data-testid="comfyui-run-status"]')).toContainText(
      String(firstBody.status),
    );
  } else {
    expect(firstBody.code).toBe("COMFYUI_BATCH_NOT_FOUND");
    await expect(page.locator('[data-testid="comfyui-run-error"]')).toContainText(
      "ComfyUI batch not found",
    );
  }

  // 等真任务收口（账本清空＋产物落盘），自动轮询此时会因"完成即清账"转 404 并停表。
  await expect
    .poll(() => ledgerTaskIds().includes(taskId), { timeout: 60_000, intervals: [100, 200, 500] })
    .toBe(false);
  await expect
    .poll(() => outputFilesFor(taskId).length, { timeout: 120_000, intervals: [100, 250, 500] })
    .toBeGreaterThan(0);
  await page.waitForTimeout(4500);

  // 末跳（确定性）：按钮仍发请求，并把 404 回体（完成即清账的登记语义）上屏。
  const secondRefreshPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && parsePath(response.url()) === statusPath,
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-status-refresh"]').click();
  const secondRefresh = await secondRefreshPromise;
  expect(secondRefresh.status()).toBe(404);
  const secondBody = (await secondRefresh.json()) as { code?: string; message?: string };
  expect(secondBody.code).toBe("COMFYUI_BATCH_NOT_FOUND");
  await expect(page.locator('[data-testid="comfyui-run-error"]')).toContainText(
    "ComfyUI batch not found",
  );

  console.log(
    `[R18 evidence] status-refresh task=${taskId} first=${firstRefresh.status()} ` +
      `second=${secondRefresh.status()} outputs=${outputFilesFor(taskId).length}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 15. comfyui-run-build-ops
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-build-ops：旋钮改动 → ops 文本真生成 → edit 请求体逐字消费", async ({
  page,
}) => {
  await bootWorkflows(page);
  await selectWorkflow(page, DRAFT_WORKFLOW_ID);

  const marker = `r18 build ops ${RUN_TOKEN}`;
  await fillParam(page, "2", "width", "192");
  await fillParam(page, "3", "text", marker);

  await page.locator('[data-testid="comfyui-run-build-ops"]').click();
  const opsText = await page.locator('[data-testid="comfyui-run-ops"]').inputValue();
  expect(opsText).not.toBe("");
  const operations = JSON.parse(opsText) as {
    type?: string;
    node_id?: string;
    parameter?: string;
    value?: unknown;
  }[];
  const byKey = new Map(operations.map((operation) => [
    `${operation.node_id}.${operation.parameter}`,
    operation,
  ]));
  expect(operations).toHaveLength(2);
  expect(byKey.get("2.width")?.value).toBe(192);
  expect(byKey.get("2.width")?.type).toBe("set_node_parameter");
  expect(byKey.get("3.text")?.value).toBe(marker);

  // 末跳：ops 文本被 edit-submit 消费（请求体与文本区逐字一致），且真回 200。
  const editResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/edit",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="comfyui-run-edit-submit"]').click();
  const editResponse = await editResponsePromise;
  expect(editResponse.status()).toBe(200);
  const requestBody = JSON.parse(editResponse.request().postData() ?? "{}") as {
    operations?: unknown[];
  };
  expect(requestBody.operations).toEqual(operations);
  await expect(page.locator('[data-testid="comfyui-run-edit-result"]')).toContainText(
    "已保存 · 应用 2 条",
  );
});

