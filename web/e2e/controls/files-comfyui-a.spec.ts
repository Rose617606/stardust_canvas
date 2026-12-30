/**
 * 控件全量测试 · R5 路：文件面板 ＋ ComfyUI 库（12 个控件；Agent 开关、open/preflight UI 已撤）
 *
 * ## 覆盖（派单 ids，逐条一个 test）
 *
 * | # | 控件 id | 末跳类型 |
 * |---|---|---|
 * | 1 | `canvas-files-launcher`（**2026-10-30 撤除**） | 反方向：画布不再挂「文件」钮/面板（FilePanel 暂无生产宿主） |
 * | 2 | ~~`comfyui-library-agent-toggle-{id}`~~（2026-11-07 已撤） | — |
 * | 3 | `comfyui-library-delete-confirm` | **写盘**（删库文件＋清 metadata/agent）＋ **写盘**（canvas.json 清绑定） |
 * | 4 | `comfyui-library-delete-{id}` | UI（删除确认框上屏） |
 * | 5 | `comfyui-library-detail-back` | UI（详情面收回） |
 * | 6 | `comfyui-library-edit-name` | UI（本地草稿） |
 * | 7 | `comfyui-library-edit-save` | **写盘**（workflow-metadata.json）＋ 重进仍在 |
 * | 8 | `comfyui-library-edit-summary` | UI（本地草稿） |
 * | 9 | `comfyui-library-edit-{id}` | UI（编辑框上屏） |
 * | 10 | `comfyui-library-export-{id}` | 浏览器下载（盘上工件可回读，sha 同源） |
 * | 11 | `comfyui-library-import-button` | 文件选择框 → 导入写盘 |
 * | 12 | `comfyui-library-import-input` | **写盘**（<库根>/<id>.json，sha 同源） |
 * | 13 | `comfyui-library-refresh` | UI（读库重拉：盘上新文件经按钮上屏） |

 * 注：`comfyui-library-open-{id}` / `preflight-{id}` 的 UI 入口已于 2026-11-07 撤除
 * （现 UI 只有 detail-open 抽屉与 open-in-comfyui 外部编辑器；服务端 /open /preflight
 * 路由仍在但 UI 不可达）。两条整用例已删。
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；本路 8850/5200。
 * - 真请求：浏览器走 `http://localhost:5200/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**本次请求身份**（工作流 id / 方法 / 回体键）。
 * - 真盘：`COMFYUI_WORKFLOW_DIR`、`STARDUST_PLUGIN_DATA_DIR`、`COMFYUI_WORKSPACE_DIR`、
 *   `canvas.json` 全部指向 `controls-r5` 隔离根；测试 fixture 与断言读盘都在这一根下。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ## 隔离硬判据（beforeAll）
 *
 * 库根 / 插件数据根 / 说明书缓存根 / canvas.json 必须在 `E2E_ISOLATION_ROOT` 下；
 * 显式拒绝仓库内缺省工作流库与用户 home，否则直接红。
 *
 * ## 刀计划（只交计划；刀由 2c 下）
 *
 * | 控件 | 拆哪个末跳副作用 | 预测红在哪 |
 * |---|---|---|
 * | `canvas-files-launcher`（2026-10-30 撤除） | —（反方向用例：钮/面板都不许出现；无写盘副作用） | — |
 * | `delete-confirm` | 前端点确认后不调 `clearDeletedBindings` | clear-bindings 响应等待／canvas 绑定断言 |
 * | `delete-{id}` | `setDeleting(row)` 改 no-op | 删除框可见断言 |
 * | `detail-back` | `setDetail(null)` 改 no-op | 返回后 detail count=0 断言 |
 * | `edit-name` | `setDraftName` 改 no-op | 输入框 value 断言 |
 * | `edit-save` | 跳过 `_write_json_atomically(workflow_metadata_file(), overrides)` | metadata 盘断言 |
 * | `edit-summary` | `setDraftShortDesc` 改 no-op | textarea value 断言 |
 * | `edit-{id}` | `setEditing(row)` 改 no-op | 编辑框可见断言 |
 * | `export-{id}` | 导出路由回改过的字节 | 下载工件 sha 断言 |
 * | `import-button` | `importInputRef.current?.click()` 改 no-op | filechooser 等待超时 |
 * | `import-input` | 导入路由不 `write_bytes` | 导入后盘上 sha 断言 |
 * | `refresh` | `reload` 改 no-op | 盘上新文件点刷新后行可见断言 |
 *
 * ## 运行命令
 *
 * ```
 * E2E_BASE_URL="http://localhost:5200" E2E_GATEWAY_URL="http://127.0.0.1:8850" \
 *   E2E_ISOLATION_ROOT="$ROOT" E2E_WORKFLOW_LIBRARY_DIR="$LIB" E2E_PLUGIN_DATA_DIR="$PD" \
 *   E2E_COMFY_WORKSPACE_DIR="$CW" E2E_CANVAS_JSON="$WS/canvas.json" \
 *   npx playwright test controls/files-comfyui-a.spec.ts --config=./playwright.config.ts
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
const LIBRARY_DIR = (process.env.E2E_WORKFLOW_LIBRARY_DIR ?? "").trim();
const PLUGIN_DATA_DIR = (process.env.E2E_PLUGIN_DATA_DIR ?? "").trim();
const COMFY_WORKSPACE_DIR = (process.env.E2E_COMFY_WORKSPACE_DIR ?? "").trim();
const CANVAS_JSON = (process.env.E2E_CANVAS_JSON ?? "").trim();
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8850").replace(/\/+$/, "");

skipIfAnyEnvMissing(
  [
    "E2E_ISOLATION_ROOT",
    "E2E_WORKFLOW_LIBRARY_DIR",
    "E2E_PLUGIN_DATA_DIR",
    "E2E_COMFY_WORKSPACE_DIR",
    "E2E_CANVAS_JSON",
  ],
  "R5 隔离环境",
);

const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const FIXTURES_DIR = path.join(ISOLATION_ROOT, "data", "fixtures");
const AGENT_ACCESS_FILE = path.join(PLUGIN_DATA_DIR, "comfyui", "agent-workflow-access.json");
const METADATA_FILE = path.join(PLUGIN_DATA_DIR, "comfyui", "workflow-metadata.json");
const OBJECT_INFO_CACHE = path.join(COMFY_WORKSPACE_DIR, ".stardust", "object_info.json");

const WORKFLOWS_LIST_PATH = "/api/comfyui/workflows";
const MODAL_KEY = "Escape";

/**
 * P-331 的人手节奏（菜单展开后停一下，点编辑后再等框稳定）。
 * Why 不让人工节奏被快速 click 遮掉：非模态框会被菜单关闭时的焦点归还挤掉；
 * 快速点击恰好抢在焦点归还之前，会得到假绿。P-331 修好前，这条节奏应红。
 */
const HUMAN_EDIT_MENU_PAUSE_MS = 300;
const HUMAN_EDIT_DIALOG_SETTLE_MS = 250;

const RUN_TOKEN = crypto.randomUUID().slice(0, 8);

test.setTimeout(120_000);

// ── 隔离判据 ─────────────────────────────────────────────────────────────

function assertInsideRoot(target: string, label: string): void {
  const absolute = path.resolve(target);
  const relative = path.relative(path.resolve(ISOLATION_ROOT), absolute);
  if (relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative))) return;
  throw new Error(
    `${label} 不在隔离根下：${absolute}；E2E_ISOLATION_ROOT=${path.resolve(ISOLATION_ROOT)}`,
  );
}


// ── 夹具（直接写隔离盘；不是被测控件的行为）───────────────────────────────

/** 一条合法的 ComfyUI 提交格式工作流（每个节点带非空 class_type / inputs）。 */
function submissionWorkflow(): Record<string, unknown> {
  return {
    "1": { class_type: "R5Source", inputs: { seed: 42 } },
    "2": { class_type: "R5Sink", inputs: { label: "r5" } },
  };
}

function seedWorkflow(
  workflowId: string,
  title: string,
  body: Record<string, unknown> = submissionWorkflow(),
): void {
  fs.mkdirSync(LIBRARY_DIR, { recursive: true });
  fs.writeFileSync(
    path.join(LIBRARY_DIR, `${workflowId}.json`),
    JSON.stringify(body),
    "utf8",
  );
  fs.writeFileSync(
    path.join(LIBRARY_DIR, `${workflowId}.manifest.json`),
    JSON.stringify({ title, media_type: "video", params: {} }),
    "utf8",
  );
}

function readJsonFile<T>(filePath: string): T | null {
  try {
    return JSON.parse(fs.readFileSync(filePath, "utf8")) as T;
  } catch {
    return null;
  }
}

function readAgentDisabledIds(): string[] {
  const payload = readJsonFile<{ disabled_workflow_ids?: unknown }>(AGENT_ACCESS_FILE);
  const ids = payload?.disabled_workflow_ids;
  return Array.isArray(ids) ? ids.filter((item): item is string => typeof item === "string") : [];
}

function readMetadataOverrides(): Record<string, { displayName?: string; shortDesc?: string }> {
  return readJsonFile<Record<string, { displayName?: string; shortDesc?: string }>>(METADATA_FILE) ?? {};
}

interface CanvasNodeOnDisk {
  id?: string;
  type?: string;
  data?: Record<string, unknown>;
}

function readCanvasNodes(): CanvasNodeOnDisk[] {
  const document = readJsonFile<{ nodes?: CanvasNodeOnDisk[] }>(CANVAS_JSON);
  return document?.nodes ?? [];
}

function readCanvasNode(workflowNodeId: string): CanvasNodeOnDisk | null {
  return readCanvasNodes().find((node) => node.id === workflowNodeId) ?? null;
}

function sha256(buffer: Buffer): string {
  return crypto.createHash("sha256").update(buffer).digest("hex");
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function setAgentDisabled(workflowId: string): Promise<void> {
  const response = await fetch(
    `${GATEWAY_BASE}/api/comfyui/workflows/${encodeURIComponent(workflowId)}/agent-access`,
    {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ enabled: false }),
    },
  );
  const text = await response.text();
  expect(response.status, `fixture agent-access(disabled) 失败：${text}`).toBe(200);
}

async function setMetadataOverride(
  workflowId: string,
  displayName: string,
  shortDesc = "",
): Promise<void> {
  const response = await fetch(
    `${GATEWAY_BASE}/api/comfyui/workflows/${encodeURIComponent(workflowId)}/metadata`,
    {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ displayName, shortDesc }),
    },
  );
  const text = await response.text();
  expect(response.status, `fixture metadata 失败：${text}`).toBe(200);
}

interface OpenReceipt {
  status?: string;
  workflow_id?: string;
  node_id?: string;
}

/** fixture：经真 HTTP 把工作流开成画布节点（删除/清绑定用例要一个真绑定）。 */
async function openWorkflowViaApi(workflowId: string): Promise<OpenReceipt> {
  const response = await fetch(
    `${GATEWAY_BASE}/api/comfyui/workflows/${encodeURIComponent(workflowId)}/open`,
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ target: "new", open_editor: false }),
    },
  );
  const text = await response.text();
  expect(response.status, `fixture open 失败：${text}`).toBe(200);
  const receipt = JSON.parse(text) as OpenReceipt;
  expect(receipt.status).toBe("opened");
  expect(receipt.node_id ?? "").not.toBe("");
  return receipt;
}

/** 导入源文件：写在隔离根下（不是用户的真实文件）。 */
function writeImportSource(fileName: string): string {
  fs.mkdirSync(FIXTURES_DIR, { recursive: true });
  const filePath = path.join(FIXTURES_DIR, fileName);
  fs.writeFileSync(filePath, JSON.stringify(submissionWorkflow()), "utf8");
  return filePath;
}

// ── 页面 helper ──────────────────────────────────────────────────────────

async function bootWorkspace(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor();
}

/** 进「流程库」页并等首次清单 GET（真请求）。 */
async function bootWorkflows(page: Page): Promise<void> {
  const firstList = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      new URL(response.url()).pathname.endsWith(WORKFLOWS_LIST_PATH),
  );
  await bootWorkspace(page);
  await page.locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]').click();
  await expect(page.locator('[data-testid="comfyui-library-panel"]')).toBeVisible();
  await firstList;
}

function libraryRow(page: Page, workflowId: string) {
  return page.locator(
    `[data-testid="comfyui-library-card"][data-workflow-id="${workflowId}"]`,
  );
}

async function openEditDialog(
  page: Page,
  workflowId: string,
  options: { humanPace?: boolean } = {},
): Promise<void> {
  await page.locator(`[data-testid="comfyui-library-more-${workflowId}"]`).click();
  if (options.humanPace === true) {
    await page.waitForTimeout(HUMAN_EDIT_MENU_PAUSE_MS);
  }
  await page.locator(`[data-testid="comfyui-library-edit-${workflowId}"]`).click();
  if (options.humanPace === true) {
    // 框在这段窗口里会因焦点归还消失；等完再断言，才有资格叫“编辑框可用”。
    await page.waitForTimeout(HUMAN_EDIT_DIALOG_SETTLE_MS);
  }
}

function parsePath(responseUrl: string): string {
  // 浏览器侧走 vite 代理：`/canvas-api/api/...`；`page.request` 与网关直连则没有前缀。
  // 统一剥掉前缀，谓词才能对"同一件事"用同一个等值判据。
  const pathname = new URL(responseUrl).pathname;
  return pathname.startsWith("/canvas-api/")
    ? pathname.slice("/canvas-api".length)
    : pathname;
}

// ═════════════════════════════════════════════════════════════════════════
// 套件级准备
// ═════════════════════════════════════════════════════════════════════════

test.beforeAll(() => {
  for (const [target, label] of [
    [LIBRARY_DIR, "工作流库根"],
    [PLUGIN_DATA_DIR, "插件数据根"],
    [COMFY_WORKSPACE_DIR, "说明书缓存根"],
    [CANVAS_JSON, "canvas.json"],
    [FIXTURES_DIR, "fixture 根"],
  ] as const) {
    assertInsideRoot(target, label);
  }
  assertNotPackageDefault(LIBRARY_DIR, "工作流库根");

  // 说明书缓存：draft 的读侧要它（态二：有缓存就一个请求都不发）。
  // 节点定义与下方 seedWorkflow 的 R5Source / R5Sink / LoadImage 对齐。
  fs.mkdirSync(path.dirname(OBJECT_INFO_CACHE), { recursive: true });
  fs.writeFileSync(
    OBJECT_INFO_CACHE,
    JSON.stringify({
      version: 1,
      fetched_at: "2026-10-17T00:00:00+00:00",
      stale: false,
      object_info: {
        R5Source: { input: { required: { seed: ["INT", {}] } } },
        R5Sink: { input: { required: { label: ["STRING", {}] } } },
        LoadImage: { input: { required: { image: [["a.png", "b.png"], {}] } } },
      },
    }),
    "utf8",
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 1. canvas-files-launcher
// ═════════════════════════════════════════════════════════════════════════

test("【入口·画布】canvas-files-launcher：2026-10-30 已撤除——画布不再挂「文件」钮与面板", async ({
  page,
}) => {
  await bootWorkspace(page);
  // 反方向：钮与面板都不在；面板组件的行为由 `web/src/files/FilePanel.test.tsx` 覆盖。
  await expect(page.locator('[data-testid="canvas-files-launcher"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="canvas-files-panel"]')).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 2. comfyui-library-delete-confirm
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-delete-confirm：确认删除 → DELETE 200 → 库文件消失 → 清 metadata/agent → clear-deleted-bindings 清画布绑定", async ({
  page,
}) => {
  const workflowId = `r5-delconf-${RUN_TOKEN}`;
  const title = `R5 删除确认 ${RUN_TOKEN}`;
  const overrideTitle = `R5 删除确认-改名 ${RUN_TOKEN}`;
  seedWorkflow(workflowId, title);
  const opened = await openWorkflowViaApi(workflowId);
  const boundNodeId = opened.node_id ?? "";
  expect(boundNodeId).not.toBe("");
  await setMetadataOverride(workflowId, overrideTitle, "删除前先种一条 metadata 覆盖");
  await setAgentDisabled(workflowId);
  await expect.poll(() => readAgentDisabledIds()).toContain(workflowId);

  await bootWorkflows(page);
  const row = libraryRow(page, workflowId);
  await expect(row).toBeVisible({ timeout: 15_000 });
  await expect(row).toContainText(overrideTitle);

  // 第一跳：行上「删除」→ 确认框（删除框本身另有测试，这里只当入口动作）。
  await page.locator(`[data-testid="comfyui-library-more-${workflowId}"]`).click();
  await page.locator(`[data-testid="comfyui-library-delete-${workflowId}"]`).click();
  const dialog = page.locator('[data-testid="comfyui-library-delete-dialog"]');
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText(overrideTitle);

  // 第二/三跳：确认 → DELETE（带本次 id）→ clear-deleted-bindings（带本次 id）。
  const deleteResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      parsePath(response.url()) === `/api/comfyui/workflows/${workflowId}`,
  );
  const clearResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()).endsWith(
        `/api/comfyui/workflows/${workflowId}/clear-deleted-bindings`,
      ),
  );
  await page.locator('[data-testid="comfyui-library-delete-confirm"]').click();

  const deleteResponse = await deleteResponsePromise;
  expect(deleteResponse.status()).toBe(200);
  const deleteBody = (await deleteResponse.json()) as {
    workflow_id?: string;
    deleted?: boolean;
  };
  expect(deleteBody.workflow_id).toBe(workflowId);
  expect(deleteBody.deleted).toBe(true);

  const clearResponse = await clearResponsePromise;
  expect(clearResponse.status()).toBe(200);
  const clearBody = (await clearResponse.json()) as {
    workflow_id?: string;
    cleared_node_ids?: string[];
  };
  expect(clearBody.workflow_id).toBe(workflowId);
  expect(clearBody.cleared_node_ids).toContain(boundNodeId);

  // 第四跳：库文件与货单真的从隔离盘消失。
  await expect
    .poll(() => fs.existsSync(path.join(LIBRARY_DIR, `${workflowId}.json`)), { timeout: 10_000 })
    .toBe(false);
  expect(fs.existsSync(path.join(LIBRARY_DIR, `${workflowId}.manifest.json`))).toBe(false);

  // 第五跳：metadata 覆盖与 agent 名单都清掉了这一条。
  await expect.poll(() => workflowId in readMetadataOverrides(), { timeout: 10_000 }).toBe(false);
  expect(readAgentDisabledIds()).not.toContain(workflowId);

  // 末跳：canvas.json 上的绑定被清（七个键抹掉、comfyuiWorkflowDeleted=true）。
  await expect
    .poll(() => readCanvasNode(boundNodeId)?.data?.currentWorkflowId ?? null, {
      timeout: 10_000,
    })
    .toBeNull();
  const clearedNode = readCanvasNode(boundNodeId);
  expect(clearedNode?.data?.comfyuiWorkflowDeleted).toBe(true);
  expect(clearedNode?.data?.comfyuiDeletedWorkflowName).toBe(title);
  expect(readCanvasNodes().some((node) => node.id === boundNodeId)).toBe(true);

  // UI：行消失 + 回话带清理数。
  await expect(libraryRow(page, workflowId)).toHaveCount(0);
  await expect(page.locator('[data-testid="comfyui-library-notice"]')).toContainText(
    "工作流已删除，已清理 1 处画布绑定",
  );

  console.log(
    `[R5 evidence] delete-confirm id=${workflowId} node=${boundNodeId} ` +
      `cleared=${JSON.stringify(clearBody.cleared_node_ids)} ` +
      `canvasData=${JSON.stringify(clearedNode?.data)}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 4. comfyui-library-delete-{id}
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-delete-{id}：点行内删除 → 删除确认框上屏（标题/说明/确认钮）", async ({
  page,
}) => {
  const workflowId = `r5-delopen-${RUN_TOKEN}`;
  const title = `R5 删除框 ${RUN_TOKEN}`;
  seedWorkflow(workflowId, title);
  await bootWorkflows(page);
  await expect(libraryRow(page, workflowId)).toBeVisible({ timeout: 15_000 });

  // 第一跳/末跳：点删除 → 确认框上屏；标题与说明逐字含本行标题。
  await page.locator(`[data-testid="comfyui-library-more-${workflowId}"]`).click();
  await page.locator(`[data-testid="comfyui-library-delete-${workflowId}"]`).click();
  const dialog = page.locator('[data-testid="comfyui-library-delete-dialog"]');
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("确定删除此工作流？");
  await expect(dialog).toContainText(`"${title}" 以及其中已保存的可执行数据会被永久删除。`);
  await expect(page.locator('[data-testid="comfyui-library-delete-confirm"]')).toBeVisible();
  await expect(page.locator('[data-testid="comfyui-library-delete-confirm"]')).toHaveText("删除");

  // 收梢：Esc 关框（不改任何状态），行仍在。
  await page.keyboard.press(MODAL_KEY);
  await expect(dialog).toHaveCount(0);
  await expect(libraryRow(page, workflowId)).toBeVisible();
  expect(fs.existsSync(path.join(LIBRARY_DIR, `${workflowId}.json`))).toBe(true);
});

// ═════════════════════════════════════════════════════════════════════════
// 5. comfyui-library-detail-back
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-detail-back：查看 → 详情面 → 返回 → 回列表", async ({ page }) => {
  const workflowId = `r5-detail-${RUN_TOKEN}`;
  const title = `R5 详情返回 ${RUN_TOKEN}`;
  seedWorkflow(workflowId, title);
  await bootWorkflows(page);
  await expect(libraryRow(page, workflowId)).toBeVisible({ timeout: 15_000 });

  // 第一跳：行上「查看」→ 详情面（标题、id、节点数都在）。
  await page.locator(`[data-testid="comfyui-library-view-${workflowId}"]`).click();
  const detail = page.locator('[data-testid="comfyui-library-detail"]');
  await expect(detail).toBeVisible();
  await expect(detail).toContainText(title);
  await expect(detail).toContainText(workflowId);
  await expect(detail).toContainText("2 节点");

  // 末跳：点「返回工作流」→ 详情面卸载、清单行回来。
  await page.locator('[data-testid="comfyui-library-detail-back"]').click();
  await expect(detail).toHaveCount(0);
  await expect(libraryRow(page, workflowId)).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 6. comfyui-library-edit-name
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-edit-name：编辑框名称输入 → 本地草稿上屏 → 保存闸开合", async ({
  page,
}) => {
  const workflowId = `r5-editname-${RUN_TOKEN}`;
  const title = `R5 改名草稿 ${RUN_TOKEN}`;
  seedWorkflow(workflowId, title);
  await bootWorkflows(page);
  await expect(libraryRow(page, workflowId)).toBeVisible({ timeout: 15_000 });
  await openEditDialog(page, workflowId, { humanPace: true });

  const nameInput = page.locator('[data-testid="comfyui-library-edit-name"]');
  const save = page.locator('[data-testid="comfyui-library-edit-save"]');
  await expect(nameInput).toHaveValue(title);

  // 第一跳：改值 → 本地草稿上屏。
  const draftName = `${title}-draft`;
  await nameInput.fill(draftName);
  await expect(nameInput).toHaveValue(draftName);
  await expect(save).toBeEnabled();

  // 末跳：清空 → 保存闸关死（证明闸吃的是这一格的值）。
  await nameInput.fill("");
  await expect(nameInput).toHaveValue("");
  await expect(save).toBeDisabled();

  await page.keyboard.press(MODAL_KEY);
  await expect(page.locator('[data-testid="comfyui-library-edit-dialog"]')).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 7. comfyui-library-edit-save
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-edit-save：保存 → PATCH metadata 200 → workflow-metadata.json 落盘 → 行标题更新 → 重进仍在", async ({
  page,
}) => {
  const workflowId = `r5-editsave-${RUN_TOKEN}`;
  const title = `R5 保存前 ${RUN_TOKEN}`;
  const savedTitle = `R5 保存后 ${RUN_TOKEN}`;
  const savedSummary = `R5 简介 ${RUN_TOKEN}`;
  seedWorkflow(workflowId, title);
  await bootWorkflows(page);
  await expect(libraryRow(page, workflowId)).toBeVisible({ timeout: 15_000 });
  await openEditDialog(page, workflowId, { humanPace: true });
  await expect(page.locator('[data-testid="comfyui-library-edit-dialog"]')).toBeVisible({ timeout: 5_000 });

  // 第一跳：两格从 UI 填（不是塞 API）。
  await page.locator('[data-testid="comfyui-library-edit-name"]').fill(savedTitle);
  await page.locator('[data-testid="comfyui-library-edit-summary"]').fill(savedSummary);
  await expect(page.locator('[data-testid="comfyui-library-edit-save"]')).toBeEnabled();

  // 第二跳：保存 → PATCH /workflows/{id}/metadata（谓词带本次 id）。
  const patchResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      parsePath(response.url()) === `/api/comfyui/workflows/${workflowId}/metadata`,
  );
  await page.locator('[data-testid="comfyui-library-edit-save"]').click();
  const patchResponse = await patchResponsePromise;
  expect(patchResponse.status()).toBe(200);
  const patchBody = (await patchResponse.json()) as { id?: string; title?: string };
  expect(patchBody.id).toBe(workflowId);
  expect(patchBody.title).toBe(savedTitle);

  // 第三跳：编辑框关、行标题换成新名（服务端回体被 UI 消费）。
  await expect(page.locator('[data-testid="comfyui-library-edit-dialog"]')).toHaveCount(0);
  await expect(libraryRow(page, workflowId)).toContainText(savedTitle);

  // 末跳：隔离盘 metadata 文件真有这一条；重进页面后仍在。
  await expect
    .poll(() => readMetadataOverrides()[workflowId]?.displayName ?? null, { timeout: 10_000 })
    .toBe(savedTitle);
  const override = readMetadataOverrides()[workflowId];
  expect(override?.shortDesc).toBe(savedSummary);

  await page.reload();
  await expect(page.locator('[data-testid="comfyui-library-panel"]')).toBeVisible({
    timeout: 20_000,
  });
  await expect(libraryRow(page, workflowId)).toContainText(savedTitle, { timeout: 15_000 });

  console.log(
    `[R5 evidence] edit-save id=${workflowId} metadata=${JSON.stringify(override)} ` +
      `patch=${JSON.stringify(patchBody)}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 8. comfyui-library-edit-summary
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-edit-summary：编辑框简介输入 → 本地草稿上屏", async ({ page }) => {
  const workflowId = `r5-editsum-${RUN_TOKEN}`;
  seedWorkflow(workflowId, `R5 简介草稿 ${RUN_TOKEN}`);
  await bootWorkflows(page);
  await expect(libraryRow(page, workflowId)).toBeVisible({ timeout: 15_000 });
  await openEditDialog(page, workflowId, { humanPace: true });
  await expect(page.locator('[data-testid="comfyui-library-edit-dialog"]')).toBeVisible({ timeout: 5_000 });

  const summary = page.locator('[data-testid="comfyui-library-edit-summary"]');
  // 起点为空（写而不读：清单里没有 short_desc，见面板头注）。
  await expect(summary).toHaveValue("");
  const draft = `R5 简介草稿内容 ${RUN_TOKEN}`;
  await summary.fill(draft);
  await expect(summary).toHaveValue(draft);

  await page.keyboard.press(MODAL_KEY);
  await expect(page.locator('[data-testid="comfyui-library-edit-dialog"]')).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 9. comfyui-library-edit-{id}
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-edit-{id}：点行内编辑 → 编辑框上屏（名称初值=行标题，简介空）", async ({
  page,
}) => {
  const workflowId = `r5-editopen-${RUN_TOKEN}`;
  const title = `R5 编辑框 ${RUN_TOKEN}`;
  seedWorkflow(workflowId, title);
  await bootWorkflows(page);
  await expect(libraryRow(page, workflowId)).toBeVisible({ timeout: 15_000 });

  // 第一跳/末跳：点编辑 → 对话框、名称/简介两格都在；名称初值等于行标题。
  await openEditDialog(page, workflowId, { humanPace: true });
  const dialog = page.locator('[data-testid="comfyui-library-edit-dialog"]');
  await expect(dialog).toBeVisible({ timeout: 5_000 });
  await expect(dialog).toContainText("修改工作流在 Hub 中显示的名称与简介。");
  await expect(page.locator('[data-testid="comfyui-library-edit-name"]')).toHaveValue(title);
  await expect(page.locator('[data-testid="comfyui-library-edit-summary"]')).toHaveValue("");
  await expect(page.locator('[data-testid="comfyui-library-edit-save"]')).toBeEnabled();

  await page.keyboard.press(MODAL_KEY);
  await expect(dialog).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 10. comfyui-library-export-{id}
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-export-{id}：点导出 → GET /export 200 → 浏览器下载 → 落盘工件与库文件 sha 同源", async ({
  page,
}) => {
  const workflowId = `r5-export-${RUN_TOKEN}`;
  seedWorkflow(workflowId, `R5 导出 ${RUN_TOKEN}`);
  const libraryPath = path.join(LIBRARY_DIR, `${workflowId}.json`);
  const librarySha = sha256(fs.readFileSync(libraryPath));
  await bootWorkflows(page);
  await expect(libraryRow(page, workflowId)).toBeVisible({ timeout: 15_000 });

  await page.locator(`[data-testid="comfyui-library-more-${workflowId}"]`).click();
  const anchor = page.locator(`[data-testid="comfyui-library-export-${workflowId}"]`);
  await expect(anchor).toBeVisible();
  const href = await anchor.getAttribute("href");
  expect(href ?? "").toContain(`/api/comfyui/workflows/${workflowId}/export`);

  // 第一跳：导出 GET 200（真 HTTP 取证；下载型导航的响应事件不可靠，见 e1 记录）。
  const exportResponse = await page.request.get(
    `/canvas-api/api/comfyui/workflows/${workflowId}/export`,
  );
  expect(exportResponse.status()).toBe(200);
  expect(exportResponse.headers()["content-disposition"] ?? "").toContain(
    `${workflowId}.json`,
  );
  const exportBytes = Buffer.from(await exportResponse.body());
  expect(sha256(exportBytes)).toBe(librarySha);

  // 末跳：浏览器下载真发生；落盘工件可回读且与库文件逐字同源。
  const downloadPromise = page.waitForEvent("download");
  await anchor.click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe(`${workflowId}.json`);
  fs.mkdirSync(FIXTURES_DIR, { recursive: true });
  const artifactPath = path.join(FIXTURES_DIR, `${workflowId}-download.json`);
  await download.saveAs(artifactPath);
  const artifactBytes = fs.readFileSync(artifactPath);
  expect(artifactBytes.length).toBeGreaterThan(0);
  expect(sha256(artifactBytes)).toBe(librarySha);

  console.log(
    `[R5 evidence] export id=${workflowId} artifact=${artifactPath} ` +
      `sha=${librarySha} bytes=${artifactBytes.length}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 11. comfyui-library-import-button
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-import-button：点导入 → 文件选择框 → 选中 JSON → 导入写盘 → 列表出条", async ({
  page,
}) => {
  const sourceName = `r5-importbtn-${RUN_TOKEN}.json`;
  const sourcePath = writeImportSource(sourceName);
  const expectedId = sourceName.slice(0, -".json".length);
  await bootWorkflows(page);
  await expect(page.locator('[data-testid="comfyui-library-panel"]')).toBeVisible();

  // 第一跳：点「导入」→ 浏览器弹出文件选择框（可观察的 chooser 事件）。
  const chooserPromise = page.waitForEvent("filechooser");
  await page.locator('[data-testid="comfyui-library-import-button"]').click();
  const chooser = await chooserPromise;
  expect(chooser.isMultiple()).toBe(false);

  // 第二跳：选中本用例写在隔离根下的源文件 → 真 POST /import。
  const importResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/import",
  );
  await chooser.setFiles(sourcePath);
  const importResponse = await importResponsePromise;
  expect(importResponse.status()).toBe(200);
  const importBody = (await importResponse.json()) as { workflow?: { id?: string } };
  expect(importBody.workflow?.id).toBe(expectedId);

  // 第三跳：隔离盘上出现 <id>.json，且字节 sha 与源文件同源。
  const importedPath = path.join(LIBRARY_DIR, `${expectedId}.json`);
  await expect.poll(() => fs.existsSync(importedPath), { timeout: 10_000 }).toBe(true);
  expect(sha256(fs.readFileSync(importedPath))).toBe(sha256(fs.readFileSync(sourcePath)));

  // 末跳：UI 回话 + 列表出条（reload 之后的行）。
  await expect(page.locator('[data-testid="comfyui-library-notice"]')).toHaveText(
    "工作流已导入",
  );
  await expect(libraryRow(page, expectedId)).toBeVisible({ timeout: 15_000 });

  console.log(
    `[R5 evidence] import-button source=${sourcePath} id=${expectedId} disk=${importedPath}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 12. comfyui-library-import-input
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-import-input：选文件 → POST /import 200 → 盘上原字节落库 → 列表出条 → 重进仍在", async ({
  page,
}) => {
  const sourceName = `r5-importinput-${RUN_TOKEN}.json`;
  const sourcePath = writeImportSource(sourceName);
  const expectedId = sourceName.slice(0, -".json".length);
  const sourceBytes = fs.readFileSync(sourcePath);
  await bootWorkflows(page);

  // 第一跳：file input 选文件（UI 的用户动作）→ 真 POST。
  const importResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === "/api/comfyui/workflows/import",
  );
  await page.locator('[data-testid="comfyui-library-import-input"]').setInputFiles(sourcePath);
  const importResponse = await importResponsePromise;
  expect(importResponse.status()).toBe(200);
  const importBody = (await importResponse.json()) as {
    workflow?: { id?: string; title?: string; node_count?: number };
  };
  expect(importBody.workflow?.id).toBe(expectedId);
  expect(importBody.workflow?.title).toBe(expectedId);
  expect(importBody.workflow?.node_count).toBe(2);

  // 第二跳：盘上文件存在，且与源文件逐字同源（导入不做格式转换）。
  const importedPath = path.join(LIBRARY_DIR, `${expectedId}.json`);
  await expect.poll(() => fs.existsSync(importedPath), { timeout: 10_000 }).toBe(true);
  const importedBytes = fs.readFileSync(importedPath);
  expect(importedBytes.length).toBe(sourceBytes.length);
  expect(sha256(importedBytes)).toBe(sha256(sourceBytes));

  // 第三跳：回话 + 列表出条。
  await expect(page.locator('[data-testid="comfyui-library-notice"]')).toHaveText(
    "工作流已导入",
  );
  await expect(libraryRow(page, expectedId)).toBeVisible({ timeout: 15_000 });

  // 末跳：重进页面后仍在（入仓文件与"库自己写的"两条路径的区别）。
  await page.reload();
  await expect(page.locator('[data-testid="comfyui-library-panel"]')).toBeVisible({
    timeout: 20_000,
  });
  await expect(libraryRow(page, expectedId)).toBeVisible({ timeout: 15_000 });

  console.log(
    `[R5 evidence] import-input source=${sourcePath} id=${expectedId} ` +
      `sha=${sha256(importedBytes)} bytes=${importedBytes.length}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 13. comfyui-library-refresh
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-refresh：盘上新增工作流 → 点刷新 → GET 重拉 → 新行上屏", async ({
  page,
}) => {
  const firstId = `r5-refresh-base-${RUN_TOKEN}`;
  const newId = `r5-refresh-new-${RUN_TOKEN}`;
  seedWorkflow(firstId, `R5 刷新基线 ${RUN_TOKEN}`);
  await bootWorkflows(page);
  await expect(libraryRow(page, firstId)).toBeVisible({ timeout: 15_000 });

  // fixture：在初始清单之后直接写盘一条新工作流（挂载期 GET 还没有它）。
  seedWorkflow(newId, `R5 刷新新增 ${RUN_TOKEN}`);
  await expect(libraryRow(page, newId)).toHaveCount(0);

  // 第一跳：点刷新 → GET /workflows；谓词咬**回体里出现本次新 id**。
  const refreshResponsePromise = page.waitForResponse(async (response) => {
    if (response.request().method() !== "GET") return false;
    if (!parsePath(response.url()).endsWith(WORKFLOWS_LIST_PATH)) return false;
    const body = (await response.json().catch(() => null)) as {
      workflows?: { id?: string }[];
    } | null;
    return Array.isArray(body?.workflows) && body.workflows.some((row) => row.id === newId);
  });
  await page.locator('[data-testid="comfyui-library-refresh"]').click();
  const refreshResponse = await refreshResponsePromise;
  expect(refreshResponse.status()).toBe(200);
  const refreshBody = (await refreshResponse.json()) as {
    workflows?: { id?: string; title?: string }[];
  };
  const newRow = refreshBody.workflows?.find((row) => row.id === newId);
  expect(newRow?.title).toBe(`R5 刷新新增 ${RUN_TOKEN}`);

  // 末跳：UI 行上屏（消费重拉回体）。
  await expect(libraryRow(page, newId)).toBeVisible({ timeout: 10_000 });
  await expect(libraryRow(page, newId)).toContainText(`R5 刷新新增 ${RUN_TOKEN}`);

  console.log(
    `[R5 evidence] refresh newId=${newId} row=${JSON.stringify(newRow)} ` +
      `libraryFile=${path.join(LIBRARY_DIR, `${newId}.json`)}`,
  );
});
