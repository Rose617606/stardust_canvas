/**
 * 控件全量测试 · R21 路：文件面板剩余 ＋ ComfyUI 库／运行台剩余
 *
 * ★ 2026-10-30 用户令：画布「文件」钮撤除，`FilePanel` 暂无生产宿主 ⇒ 依赖
 *   `openFilesPanel` 的文件面板用例统一 skip（组件行为仍由 `web/src/files/FilePanel.test.tsx` 覆盖）。
 *
 * 派单：控件全量第五批派单（2026-10-17，不入本仓）（R21）
 * 坐标来源：文件与 ComfyUI 族链路勘测（2026-10-17，不入本仓）
 *
 * ## 覆盖（R21 ids；`comfyui-run-picker` 派单注明 R18 已覆盖 ⇒ skip）
 *
 * | # | 控件 id | 末跳类型 |
 * |---|---|---|
 * | 1 | `files-refresh` | UI（读盘重拉：三口请求 → 盘上新文件上屏） |
 * | 2 | `files-search` | UI（过滤重算：命中行在、未命中行不在） |
 * | 3 | `files-search-clear` | UI（清空搜索：全文案恢复、清除钮消失） |
 * | 4 | `files-view-grid` | UI（网格视图上屏＋aria-pressed） |
 * | 5 | `files-view-tree` | UI（树视图上屏＋aria-pressed） |
 * | 6 | `files-menu-switch-view` | UI（右键菜单切换视图，菜单标签随视图翻转） |
 * | 7 | `comfyui-library-search` | UI（filtered 重算：命中行在、未命中行不在） |
 * | 8 | `comfyui-library-view-{id}` | UI（详情面上屏：标题／id／节点数） |
 * | 9 | `comfyui-run-build-ops` | UI（改旋钮 → ops JSON 生成） |
 * | 10 | `comfyui-run-dependencies-btn` | UI（读库：GET dependencies → 依赖面） |
 * | 11 | `comfyui-run-edit-submit` | **写盘**（工作流 JSON inputs 变更＋回执 sha） |
 * | 12 | `comfyui-run-input-file` | **写盘**（工作区文件落盘）＋远端 upload_image |
 * | 13 | `comfyui-run-input-kind` | **写盘**（媒种参与 import 请求与回执）＋ UI 列表 |
 * | 14 | `comfyui-run-input-upload` | **写盘**（按钮→文件框→import→工作区落盘） |
 * | 15 | `comfyui-run-node-lookup` | UI（读 canvas.json：节点工作流详情上屏） |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；本路 8890/5240。
 * - 真请求：浏览器走 `http://localhost:5240/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**本次请求身份**（工作流 id / 新文件名 / 方法）。
 * - 真盘：`COMFYUI_WORKFLOW_DIR`、`COMFYUI_WORKSPACE_DIR`、`STARDUST_DATA_DIR`、`canvas.json`
 *   全部指向 `%TEMP%/2c-e2e/controls-r21` 隔离根；测试 fixture 与断言读盘都在这一根下。
 * - 说明书缓存：`<COMFYUI_WORKSPACE_DIR>/.stardust/object_info.json` 由本文件 seed（不向执行机拉）。
 * - 参考图上传走**已在跑**的 ComfyUI（`127.0.0.1:6006`，不重启、不发活）——只做
 *   `/upload/image` 一发小文件；这是该控件链路里真实存在的远端跳。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ## 刀计划（只交计划；刀由 2c 下）
 *
 * | 控件 | 拆哪个末跳副作用 | 预测红在哪 |
 * |---|---|---|
 * | `files-refresh` | `refreshRoot` 不调 `files.listFiles`（只刷目录） | 刷新后新文件行断言 |
 * | `files-search` | `matchOf` 恒真（不过滤） | 未命中行仍在的断言 |
 * | `files-search-clear` | `onClick` 改 no-op（不清 search） | 清除后全文案恢复断言 |
 * | `files-view-grid` | `changeView("grid")` 改 no-op | `files-grid` 可见断言 |
 * | `files-view-tree` | `changeView("tree")` 改 no-op | `files-tree` 可见断言 |
 * | `files-menu-switch-view` | `onSelect` 改 no-op（不 setViewMode） | 菜单点击后视图翻转断言 |
 * | `comfyui-library-search` | `setSearch` 改 no-op | 命中/未命中行断言 |
 * | `comfyui-library-view-{id}` | `setDetail(row)` 改 no-op | `comfyui-library-detail` 可见断言 |
 * | `comfyui-run-build-ops` | `setOpsText(...)` 改 no-op | ops textarea 内容断言 |
 * | `comfyui-run-dependencies-btn` | `setDependencies(...)` 改 no-op | `comfyui-run-dependencies` 可见断言 |
 * | `comfyui-run-edit-submit` | 后端跳过 `_write_json_atomically(library.root/...)` | 盘上 `inputs.prompt` 断言（回体仍 200） |
 * | `comfyui-run-input-file` | 后端 `store_uploaded_file` 不落工作区 | 盘上文件／sha 断言（回体仍 200） |
 * | `comfyui-run-input-kind` | `document.querySelector(...input-kind)` 恒回 `"image"` | import 请求 `media_kind`／回执断言 |
 * | `comfyui-run-input-upload` | `inputFileRef.current?.click()` 改 no-op | filechooser 等待超时 |
 * | `comfyui-run-node-lookup` | `setNodeLookup(...)` 改 no-op | `comfyui-run-node-result` 可见断言 |
 *
 * ## 运行命令
 *
 * ```
 * E2E_BASE_URL="http://localhost:5240" E2E_GATEWAY_URL="http://127.0.0.1:8890" \
 *   E2E_ISOLATION_ROOT="$ROOT" E2E_WORKFLOW_LIBRARY_DIR="$ROOT/lib" \
 *   E2E_COMFY_WORKSPACE_DIR="$ROOT/cw" E2E_CANVAS_JSON="$ROOT/ws/canvas.json" \
 *   npx playwright test controls/files-comfyui-rest.spec.ts --config=./playwright.config.ts
 * ```
 */
import { expect, test, type Page, type Request } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { skipIfAnyEnvMissing } from "../helpers/envGate";
import { assertNotPackageDefault } from "../helpers/packageDefaults";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const ISOLATION_ROOT = (process.env.E2E_ISOLATION_ROOT ?? "").trim();
const LIBRARY_DIR = (process.env.E2E_WORKFLOW_LIBRARY_DIR ?? "").trim();
const COMFY_WORKSPACE_DIR = (process.env.E2E_COMFY_WORKSPACE_DIR ?? "").trim();
const CANVAS_JSON = (process.env.E2E_CANVAS_JSON ?? "").trim();
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8890").replace(/\/+$/, "");

skipIfAnyEnvMissing(
  [
    "E2E_ISOLATION_ROOT",
    "E2E_WORKFLOW_LIBRARY_DIR",
    "E2E_COMFY_WORKSPACE_DIR",
    "E2E_CANVAS_JSON",
  ],
  "R21 隔离环境",
);

const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const FIXTURES_DIR = path.join(ISOLATION_ROOT, "fixtures");
const OBJECT_INFO_CACHE = path.join(COMFY_WORKSPACE_DIR, ".stardust", "object_info.json");

const WORKFLOWS_LIST_PATH = "/api/comfyui/workflows";
const DRAFT_PARAMETERS_PATH = "/api/comfyui/workflows/draft-parameters";
const EDIT_PATH = "/api/comfyui/workflows/edit";
const INPUT_IMPORT_PATH = "/api/comfyui/inputs/import";
const NODE_WORKFLOWS_PREFIX = "/api/comfyui/node-workflows/";

const RUN_TOKEN = crypto.randomUUID().slice(0, 8);

/** 运行台主工作流：一条带 prompt/seed/flag/mode 四类旋钮的提交格式图。 */
const RUN_WORKFLOW_ID = `r21-run-${RUN_TOKEN}`;
const RUN_WORKFLOW_TITLE = `R21 运行台 ${RUN_TOKEN}`;
/** 库检索两条：标题带互斥暗号。 */
const SEARCH_ALPHA_ID = `r21-search-alpha-${RUN_TOKEN}`;
const SEARCH_ALPHA_TITLE = `R21 检索甲 ${RUN_TOKEN}`;
const SEARCH_BETA_ID = `r21-search-beta-${RUN_TOKEN}`;
const SEARCH_BETA_TITLE = `R21 检索乙 ${RUN_TOKEN}`;

const EDITED_PROMPT = `edited-by-r21-${RUN_TOKEN}`;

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

interface SubmissionNode {
  class_type: string;
  inputs: Record<string, unknown>;
}

function runWorkflowBody(): Record<string, SubmissionNode> {
  return {
    "1": {
      class_type: "R21Source",
      inputs: { prompt: `初始提示词 ${RUN_TOKEN}`, seed: 7, flag: false, mode: "a" },
    },
    "2": { class_type: "R21Sink", inputs: { label: "sink" } },
  };
}

function simpleWorkflowBody(label: string): Record<string, SubmissionNode> {
  return {
    "1": { class_type: "R21Sink", inputs: { label } },
  };
}

function seedWorkflow(
  workflowId: string,
  title: string,
  body: Record<string, SubmissionNode>,
): void {
  fs.mkdirSync(LIBRARY_DIR, { recursive: true });
  fs.writeFileSync(path.join(LIBRARY_DIR, `${workflowId}.json`), JSON.stringify(body), "utf8");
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

function sha256(buffer: Buffer | string): string {
  return crypto.createHash("sha256").update(buffer).digest("hex");
}

/** 后端 `_source_sha256` 的 JS 对位：`sha256(JSON.stringify(api))`（紧凑分隔）。 */
function sourceSha256(api: unknown): string {
  return sha256(JSON.stringify(api));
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

interface OpenReceipt {
  status?: string;
  workflow_id?: string;
  node_id?: string;
}

/** fixture：经真 HTTP 把工作流开成画布节点（按节点查要一个真绑定）。 */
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

/** 1×1 PNG（真实字节；用于参考图上传链路）。 */
function tinyPng(): Buffer {
  return Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
    "base64",
  );
}

/** 极小 mp4 容器字节（服务端只按扩展名放行；内容由 ComfyUI 原样收下）。 */
function tinyMp4(): Buffer {
  return Buffer.from("00000018667479706d703432000000006d70343269736f6d", "hex");
}

function writeFixture(fileName: string, content: Buffer | string): string {
  fs.mkdirSync(FIXTURES_DIR, { recursive: true });
  const filePath = path.join(FIXTURES_DIR, fileName);
  fs.writeFileSync(filePath, content);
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
      parsePath(response.url()) === WORKFLOWS_LIST_PATH,
  );
  await bootWorkspace(page);
  await page.locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]').click();
  await expect(page.locator('[data-testid="comfyui-library-panel"]')).toBeVisible();
  await expect(page.locator('[data-testid="comfyui-run-panel"]')).toBeVisible();
  await firstList;
}

/** 运行台选件（后续控件的共同前置；不是被测控件）。 */
async function selectRunWorkflow(page: Page, workflowId: string): Promise<void> {
  const picker = page.locator('[data-testid="comfyui-run-picker"]');
  await expect(picker.locator(`option[value="${workflowId}"]`)).toHaveCount(1, {
    timeout: 15_000,
  });
  const draftResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === DRAFT_PARAMETERS_PATH &&
      (response.request().postData() ?? "").includes(workflowId),
  );
  await picker.selectOption(workflowId);
  const draft = await draftResponse;
  expect(draft.status()).toBe(200);
  await expect(page.locator('[data-testid="comfyui-run-params"]')).toBeVisible();
}

/** 在画布顶栏打开文件面板并等挂载三口请求全部回来。 */
async function openFilesPanel(page: Page): Promise<void> {
  // 2026-10-30 用户令：画布「文件」钮撤除；FilePanel 目前没有其他生产宿主。
  test.skip(true, "画布文件入口已撤（2026-10-30 用户令）；FilePanel 暂无生产宿主");
  await bootWorkspace(page);
  const workspaceResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && parsePath(response.url()) === "/api/workspace",
  );
  const filesResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && parsePath(response.url()) === "/api/files",
  );
  const dirsResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && parsePath(response.url()) === "/api/files/dirs",
  );
  await page.locator('[data-testid="canvas-files-launcher"]').click();
  const [workspace, files, dirs] = await Promise.all([
    workspaceResponse,
    filesResponse,
    dirsResponse,
  ]);
  expect(workspace.status()).toBe(200);
  expect(files.status()).toBe(200);
  expect(dirs.status()).toBe(200);
  await expect(page.locator('[data-testid="canvas-files-panel"]')).toBeVisible();
  // 静默判据：loading 结束（图标从 spinner 回到 RefreshCw）——否则 StrictMode 的
  // 第二次挂载请求可能仍在飞，后续「刷新」会误逮到它（实测第二跑踩过）。
  await expect(
    page.locator('[data-testid="files-refresh"] .lucide-refresh-cw'),
  ).toBeVisible();
}

function parsePath(responseUrl: string): string {
  // 浏览器侧走 vite 代理：`/canvas-api/api/...`；`fetch` 直连网关则没有前缀。
  const pathname = new URL(responseUrl).pathname;
  return pathname.startsWith("/canvas-api/")
    ? pathname.slice("/canvas-api".length)
    : pathname;
}

/** 把「这条请求是不是打网关 comfyui 路由」的判定收在一处（负向断言用）。 */
function pushIfComfyRequest(sink: string[], rawUrl: string): void {
  if (parsePath(rawUrl).startsWith("/api/comfyui/")) sink.push(rawUrl);
}

// ═════════════════════════════════════════════════════════════════════════
// 套件级准备
// ═════════════════════════════════════════════════════════════════════════

test.beforeAll(() => {
  for (const [target, label] of [
    [LIBRARY_DIR, "工作流库根"],
    [COMFY_WORKSPACE_DIR, "说明书缓存根"],
    [CANVAS_JSON, "canvas.json"],
    [FIXTURES_DIR, "fixture 根"],
  ] as const) {
    assertInsideRoot(target, label);
  }
  assertNotPackageDefault(LIBRARY_DIR, "工作流库根");

  // 说明书缓存：draft / edit 的读侧要它（态二：有缓存就一个请求都不发）。
  fs.mkdirSync(path.dirname(OBJECT_INFO_CACHE), { recursive: true });
  fs.writeFileSync(
    OBJECT_INFO_CACHE,
    JSON.stringify({
      version: 1,
      fetched_at: "2026-10-17T00:00:00+00:00",
      stale: false,
      object_info: {
        R21Source: {
          input: {
            required: {
              prompt: ["STRING", { multiline: true }],
              seed: ["INT", {}],
              flag: ["BOOLEAN", {}],
              mode: [["a", "b"], {}],
            },
          },
        },
        R21Sink: { input: { required: { label: ["STRING", {}] } } },
      },
    }),
    "utf8",
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 样板（写入类）：comfyui-run-edit-submit
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-edit-submit：选件 → 填 ops → POST /edit 200 → 工作流 JSON 落盘 → 回执 sha 同源 → UI 应用数", async ({
  page,
}) => {
  const workflowFile = path.join(LIBRARY_DIR, `${RUN_WORKFLOW_ID}.json`);
  const originalBody = runWorkflowBody();
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, originalBody);

  const beforeBytes = fs.readFileSync(workflowFile);
  const beforeSha = sha256(beforeBytes);

  await bootWorkflows(page);
  await selectRunWorkflow(page, RUN_WORKFLOW_ID);

  // 第一跳：ops 区上屏（旋钮改动生成 ops 的前提面）。
  const opsTextarea = page.locator('[data-testid="comfyui-run-ops"]');
  await expect(opsTextarea).toBeVisible();

  const operations = [
    { type: "set_node_parameter", node_id: "1", parameter: "prompt", value: EDITED_PROMPT },
  ];
  await opsTextarea.fill(JSON.stringify(operations, null, 2));

  // 第二跳：点提交 → POST /api/comfyui/workflows/edit（谓词带本次 workflow id）。
  const editResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      parsePath(response.url()) === EDIT_PATH &&
      (response.request().postData() ?? "").includes(RUN_WORKFLOW_ID),
  );
  await page.locator('[data-testid="comfyui-run-edit-submit"]').click();
  const edit = await editResponse;
  expect(edit.status()).toBe(200);

  // 第三跳：回执体——saved / workflow_id / operations_applied / issues / source_sha256。
  const receipt = (await edit.json()) as {
    saved?: boolean;
    workflow_id?: string;
    source_sha256?: string;
    operations_applied?: number;
    issues?: unknown[];
  };
  expect(receipt.saved).toBe(true);
  expect(receipt.workflow_id).toBe(RUN_WORKFLOW_ID);
  expect(receipt.operations_applied).toBe(1);
  expect(receipt.issues).toEqual([]);

  // 末跳（写盘）：库内 JSON 的 inputs.prompt 已变；其余键原样；字节 sha 变了。
  const afterBody = readJsonFile<Record<string, SubmissionNode>>(workflowFile);
  expect(afterBody?.["1"]?.inputs.prompt).toBe(EDITED_PROMPT);
  expect(afterBody?.["1"]?.inputs.seed).toBe(originalBody["1"].inputs.seed);
  expect(afterBody?.["2"]?.inputs.label).toBe(originalBody["2"].inputs.label);
  const afterSha = sha256(fs.readFileSync(workflowFile));
  expect(afterSha).not.toBe(beforeSha);

  // 回执 sha 与盘上那份同源（后端算法：sha256(JSON.stringify(api))）。
  expect(receipt.source_sha256).toBe(sourceSha256(afterBody));

  // 末跳（UI）：应用结果上屏。
  const result = page.locator('[data-testid="comfyui-run-edit-result"]');
  await expect(result).toBeVisible();
  await expect(result).toHaveText("已保存 · 应用 1 条 · 缺输入 0 处");

  console.log(
    `[R21 evidence] edit-submit workflow=${RUN_WORKFLOW_ID} before=${beforeSha} ` +
      `after=${afterSha} receipt_sha=${receipt.source_sha256}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 文件面板（剩余 6 个控件）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·画布】files-refresh：盘上新增文件 → 点刷新 → files/dirs/workspace 三口重拉 → 新行上屏", async ({
  page,
}) => {
  await openFilesPanel(page);

  // fixture 在挂载之后才写：证明是「刷新」触发的重拉，不是挂载那一发。
  const fixtureName = `r21-refresh-${RUN_TOKEN}.png`;
  const fixturePath = path.join(WORKSPACE_DIR, fixtureName);
  fs.writeFileSync(fixturePath, tinyPng());
  await expect(page.locator(`[data-testid="file-row-${fixtureName}"]`)).toHaveCount(0);

  // 第一跳：点刷新 → 三口请求（每条谓词带方法＋路径身份；files 那条还带
  // **回体身份**——必须包含本次新文件，否则可能逮到挂载那一发的迟到响应）。
  const filesResponse = page.waitForResponse(async (response) => {
    if (response.request().method() !== "GET" || parsePath(response.url()) !== "/api/files") {
      return false;
    }
    const body = (await response.json()) as { files?: { path?: string }[] };
    return body.files?.some((entry) => entry.path === fixtureName) === true;
  });
  const dirsResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && parsePath(response.url()) === "/api/files/dirs",
  );
  const workspaceResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && parsePath(response.url()) === "/api/workspace",
  );
  await page.locator('[data-testid="files-refresh"]').click();
  const [files, dirs, workspace] = await Promise.all([
    filesResponse,
    dirsResponse,
    workspaceResponse,
  ]);
  expect(files.status()).toBe(200);
  expect(dirs.status()).toBe(200);
  expect(workspace.status()).toBe(200);

  // 第二跳：files 回体含新文件（真读盘）。
  const filesBody = (await files.json()) as { files?: { path?: string }[] };
  expect(filesBody.files?.some((entry) => entry.path === fixtureName)).toBe(true);
  const workspaceBody = (await workspace.json()) as { dir?: string };
  expect(path.resolve(workspaceBody.dir ?? "")).toBe(WORKSPACE_DIR);

  // 末跳：新行上屏。
  await expect(page.locator(`[data-testid="file-row-${fixtureName}"]`)).toBeVisible();
  console.log(`[R21 evidence] files-refresh row=${fixtureName} files=${(filesBody.files ?? []).length}`);
});

test("【入口·画布】files-search：输入检索词 → 命中行在、未命中行不在 → 清除钮出现", async ({
  page,
}) => {
  const alphaName = `r21-search-alpha-${RUN_TOKEN}.png`;
  const betaName = `r21-search-beta-${RUN_TOKEN}.png`;
  fs.writeFileSync(path.join(WORKSPACE_DIR, alphaName), tinyPng());
  fs.writeFileSync(path.join(WORKSPACE_DIR, betaName), tinyPng());

  await openFilesPanel(page);
  await expect(page.locator(`[data-testid="file-row-${alphaName}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="file-row-${betaName}"]`)).toBeVisible();

  // 第一跳：onChange → setSearch（真 DOM 事件）。
  const search = page.locator('[data-testid="files-search"]');
  await search.fill(`r21-search-alpha-${RUN_TOKEN}`);

  // 末跳：visibleRows 重算——命中项在、未命中项整行消失；清除钮上屏。
  await expect(search).toHaveValue(`r21-search-alpha-${RUN_TOKEN}`);
  await expect(page.locator(`[data-testid="file-row-${alphaName}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="file-row-${betaName}"]`)).toHaveCount(0);
  await expect(page.locator('[data-testid="files-search-clear"]')).toBeVisible();
});

test("【入口·画布】files-search-clear：点清除 → search 清空 → 全文案恢复 → 清除钮消失", async ({
  page,
}) => {
  const alphaName = `r21-clear-alpha-${RUN_TOKEN}.png`;
  const betaName = `r21-clear-beta-${RUN_TOKEN}.png`;
  fs.writeFileSync(path.join(WORKSPACE_DIR, alphaName), tinyPng());
  fs.writeFileSync(path.join(WORKSPACE_DIR, betaName), tinyPng());

  await openFilesPanel(page);
  const search = page.locator('[data-testid="files-search"]');
  await search.fill(`r21-clear-alpha-${RUN_TOKEN}`);
  await expect(page.locator(`[data-testid="file-row-${betaName}"]`)).toHaveCount(0);

  // 第一跳：点清除 → setSearch("")。
  await page.locator('[data-testid="files-search-clear"]').click();

  // 末跳：值清空、两条都回来、清除钮按条件卸载。
  await expect(search).toHaveValue("");
  await expect(page.locator(`[data-testid="file-row-${alphaName}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="file-row-${betaName}"]`)).toBeVisible();
  await expect(page.locator('[data-testid="files-search-clear"]')).toHaveCount(0);
});

test("【入口·画布】files-view-grid：默认树视图 → 点网格 → files-grid 上屏＋aria-pressed", async ({
  page,
}) => {
  const fixtureName = `r21-grid-${RUN_TOKEN}.png`;
  fs.writeFileSync(path.join(WORKSPACE_DIR, fixtureName), tinyPng());

  await openFilesPanel(page);
  // 前置：默认树视图。
  await expect(page.locator('[data-testid="files-tree"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-grid"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="files-view-grid"]')).toHaveAttribute(
    "aria-pressed",
    "false",
  );

  // 第一跳：onClick → changeView("grid")。
  await page.locator('[data-testid="files-view-grid"]').click();

  // 末跳：网格上屏、树卸载、按钮 pressed、卡片在。
  await expect(page.locator('[data-testid="files-grid"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-tree"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="files-view-grid"]')).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.locator(`[data-testid="file-grid-${fixtureName}"]`)).toBeVisible();
});

test("【入口·画布】files-view-tree：先切网格 → 点树形 → files-tree 上屏＋aria-pressed", async ({
  page,
}) => {
  const fixtureName = `r21-tree-${RUN_TOKEN}.png`;
  fs.writeFileSync(path.join(WORKSPACE_DIR, fixtureName), tinyPng());

  await openFilesPanel(page);
  await page.locator('[data-testid="files-view-grid"]').click();
  await expect(page.locator('[data-testid="files-grid"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-view-tree"]')).toHaveAttribute(
    "aria-pressed",
    "false",
  );

  // 第一跳：onClick → changeView("tree")。
  await page.locator('[data-testid="files-view-tree"]').click();

  // 末跳：树上屏、网格卸载、按钮 pressed、行在。
  await expect(page.locator('[data-testid="files-tree"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-grid"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="files-view-tree"]')).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.locator(`[data-testid="file-row-${fixtureName}"]`)).toBeVisible();
});

/** 空白区右键菜单：直接派发 `contextmenu` 到 `files-body`。
 *
 * Why 不用 `click({button:"right"})`：工作区残留文件多时整个 body 都铺满行卡，
 * 点在坐标上会命中**行菜单**（另一条链），空白区不存在、测试会随残留量飘。
 * 派发事件打的是同一个 DOM 触发器，行为面等价且与残留量无关。 */
async function openFilesBodyMenu(page: Page): Promise<void> {
  await page.locator('[data-testid="files-body"]').dispatchEvent("contextmenu", {
    bubbles: true,
    cancelable: true,
    button: 2,
    clientX: 180,
    clientY: 60,
  });
}

test("【入口·画布】files-menu-switch-view：右键菜单 → 视图翻转 → 菜单标签随视图翻转", async ({
  page,
}) => {
  await openFilesPanel(page);
  await expect(page.locator('[data-testid="files-tree"]')).toBeVisible();

  // 第一跳：空白区右键 → 菜单展开；tree 态下菜单项标签是「网格视图」。
  await openFilesBodyMenu(page);
  const switchItem = page.locator('[data-testid="files-menu-switch-view"]');
  await expect(switchItem).toBeVisible();
  await expect(switchItem).toHaveText("网格视图");

  // 第二跳：onSelect → setViewMode("grid") → 菜单关闭。
  await switchItem.click();
  await expect(page.locator('[data-testid="files-grid"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-tree"]')).toHaveCount(0);
  await expect(switchItem).toHaveCount(0);

  // 第三跳：再开菜单——标签已翻成「树形视图」；再点回树。
  await openFilesBodyMenu(page);
  await expect(switchItem).toBeVisible();
  await expect(switchItem).toHaveText("树形视图");
  await switchItem.click();
  await expect(page.locator('[data-testid="files-tree"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-grid"]')).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// ComfyUI 库管理（剩余 2 个控件）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-library-search：输入检索词 → filtered 重算 → 命中行在、未命中行不在", async ({
  page,
}) => {
  seedWorkflow(SEARCH_ALPHA_ID, SEARCH_ALPHA_TITLE, simpleWorkflowBody("alpha"));
  seedWorkflow(SEARCH_BETA_ID, SEARCH_BETA_TITLE, simpleWorkflowBody("beta"));
  await bootWorkflows(page);

  const alphaRow = page.locator(
    `[data-testid="comfyui-library-card"][data-workflow-id="${SEARCH_ALPHA_ID}"]`,
  );
  const betaRow = page.locator(
    `[data-testid="comfyui-library-card"][data-workflow-id="${SEARCH_BETA_ID}"]`,
  );
  await expect(alphaRow).toBeVisible();
  await expect(betaRow).toBeVisible();

  // 第一跳：onChange → setSearch（标题/id 子串，大小写不敏感）。
  const search = page.locator('[data-testid="comfyui-library-search"]');
  await search.fill(SEARCH_ALPHA_ID);

  // 末跳：filtered 重算——只留命中那条。
  await expect(alphaRow).toBeVisible();
  await expect(betaRow).toHaveCount(0);

  // 同一控件的第二态：无命中 → 空结果面（不是空列表）。
  await search.fill(`no-such-workflow-${RUN_TOKEN}`);
  await expect(page.locator('[data-testid="comfyui-library-no-match"]')).toBeVisible();
  await expect(page.locator('[data-testid="comfyui-library-card"]')).toHaveCount(0);
});

test("【入口·流程库】comfyui-library-view-{id}：点查看 → 详情面上屏（标题／id／节点数）", async ({
  page,
}) => {
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, runWorkflowBody());
  await bootWorkflows(page);

  const viewButton = page.locator(`[data-testid="comfyui-library-view-${RUN_WORKFLOW_ID}"]`);
  await expect(viewButton).toBeVisible();

  // 第一跳：onClick → setDetail(row)。
  await viewButton.click();

  // 末跳：详情 Sheet 上屏；标题／id／节点数三项可见，原卡片仍留在列表（覆盖，不替换）。
  // ★ 2026-10-28 改期望（e1 裁）：详情副标题只渲染 `comfyUiNodeCountLabel`（「N 节点」），
  //   不再写「节点类型」——见 `ComfyUiWorkflowDetailSheet.tsx` 的 `SheetDescription` 与
  //   `comfyuiLibraryConstants.ts` 的 `comfyUiNodeCountLabel`（P-306 口径）。
  const detail = page.locator('[data-testid="comfyui-library-detail"]');
  await expect(detail).toBeVisible();
  await expect(detail.getByText(RUN_WORKFLOW_TITLE, { exact: true })).toBeVisible();
  await expect(detail.getByText(RUN_WORKFLOW_ID, { exact: false })).toBeVisible();
  await expect(detail).toContainText("2 节点");
  // 详情已是 Sheet 覆盖，列表不再被替换；按本次 id 断言那张卡仍在（总数会随种子变）。
  await expect(
    page.locator(`[data-testid="comfyui-library-card"][data-workflow-id="${RUN_WORKFLOW_ID}"]`),
  ).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// ComfyUI 运行台（剩余 7 个控件；comfyui-run-picker 派单注明 R18 已覆盖 ⇒ skip）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·流程库】comfyui-run-build-ops：改两个旋钮 → 点生成 → ops JSON 逐字生成（不发请求）", async ({
  page,
}) => {
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, runWorkflowBody());
  await bootWorkflows(page);
  await selectRunWorkflow(page, RUN_WORKFLOW_ID);

  // 第一跳：改旋钮（textarea prompt ＋ number seed）。
  const promptField = page.locator('[data-testid="comfyui-run-param-1-prompt"]');
  const seedField = page.locator('[data-testid="comfyui-run-param-1-seed"]');
  const builtPrompt = `built-by-r21-${RUN_TOKEN}`;
  await promptField.fill(builtPrompt);
  await seedField.fill("99");

  // 第二跳：点生成 → opsText（Object.entries(overrides) 的插入序）。
  // 负向：生成 ops 是纯本地动作——点这一下不应产生任何网关请求。
  const requestsDuringBuild: string[] = [];
  const recordRequest = (request: Request): void =>
    pushIfComfyRequest(requestsDuringBuild, request.url());
  page.on("request", recordRequest);
  await page.locator('[data-testid="comfyui-run-build-ops"]').click();

  const opsTextarea = page.locator('[data-testid="comfyui-run-ops"]');
  await expect(opsTextarea).not.toHaveValue("");
  page.off("request", recordRequest);
  expect(requestsDuringBuild).toEqual([]);

  const ops = JSON.parse((await opsTextarea.inputValue()) || "[]") as {
    type?: string;
    node_id?: string;
    parameter?: string;
    value?: unknown;
  }[];

  // 末跳：两条 set_node_parameter，键与值逐字对。
  expect(ops).toEqual([
    { type: "set_node_parameter", node_id: "1", parameter: "prompt", value: builtPrompt },
    { type: "set_node_parameter", node_id: "1", parameter: "seed", value: 99 },
  ]);
});

test("【入口·流程库】comfyui-run-dependencies-btn：未选件禁用 → 选件后点依赖 → GET 200 → 依赖面上屏", async ({
  page,
}) => {
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, runWorkflowBody());
  await bootWorkflows(page);

  const depsButton = page.locator('[data-testid="comfyui-run-dependencies-btn"]');
  // 前置态：未选件 ⇒ 按钮禁用（真 DOM 属性）。
  await expect(depsButton).toBeDisabled();

  await selectRunWorkflow(page, RUN_WORKFLOW_ID);
  await expect(depsButton).toBeEnabled();

  // 第一跳：onClick → GET /workflows/{id}/dependencies（谓词带本次 id）。
  const depsResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      parsePath(response.url()) ===
        `/api/comfyui/workflows/${encodeURIComponent(RUN_WORKFLOW_ID)}/dependencies`,
  );
  await depsButton.click();
  const deps = await depsResponse;
  expect(deps.status()).toBe(200);

  // 第二跳：回体——workflow_id 与 models（提交格式 ⇒ 空数组，已登记偏离）。
  const body = (await deps.json()) as { workflow_id?: string; models?: unknown[] };
  expect(body.workflow_id).toBe(RUN_WORKFLOW_ID);
  expect(body.models).toEqual([]);

  // 末跳：依赖面上屏（0 个模型依赖 ＋ 登记过的空因提示）。
  const panel = page.locator('[data-testid="comfyui-run-dependencies"]');
  await expect(panel).toBeVisible();
  await expect(panel.getByText("0 个模型依赖", { exact: true })).toBeVisible();
  await expect(
    panel.getByText("依赖读的是界面格式的 properties.models——我方运行库只有提交格式 ⇒ 恒空（登记过的偏组）", {
      exact: true,
    }),
  ).toBeVisible();
});

test("【入口·流程库】comfyui-run-input-file：选文件 → POST import 200 → 工作区原字节落盘 → 列表上屏", async ({
  page,
}) => {
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, runWorkflowBody());
  await bootWorkflows(page);
  await selectRunWorkflow(page, RUN_WORKFLOW_ID);
  await expect(page.locator('[data-testid="comfyui-run-inputs"]')).toBeVisible();

  const fixtureName = `r21-input-${RUN_TOKEN}.png`;
  const fixtureBytes = tinyPng();
  const fixturePath = writeFixture(fixtureName, fixtureBytes);
  const fixtureSha = sha256(fixtureBytes);

  // 第一跳：hidden input onChange → POST /api/comfyui/inputs/import（multipart）。
  const importResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.request().method() === "POST" &&
      parsePath(response.url()) === INPUT_IMPORT_PATH,
  );
  await page.locator('[data-testid="comfyui-run-input-file"]').setInputFiles(fixturePath);
  const imported = await importResponse;
  expect(imported.status()).toBe(200);

  // 第二跳：回执三格（filename / media_kind / workspace_path）。
  // ★ 请求身份：Playwright 不暴露 multipart 请求体（postData / postDataBuffer 均为
  //   null，实测），所以身份由**回执里的 workspace_path** 绑定——后端用它落盘、
  //   文件名取自本次 fixture 原名。
  const receipt = (await imported.json()) as {
    filename?: string;
    media_kind?: string;
    workspace_path?: string;
  };
  expect(receipt.media_kind).toBe("image");
  expect(receipt.workspace_path ?? "").not.toBe("");
  expect(path.basename(receipt.workspace_path ?? "")).toBe(fixtureName);
  expect(receipt.filename ?? "").toMatch(/^hub-.*\.png$/);

  // 末跳（写盘）：工作区那份与 fixture 同 sha。
  const storedPath = path.join(WORKSPACE_DIR, receipt.workspace_path ?? "");
  expect(fs.existsSync(storedPath)).toBe(true);
  expect(sha256(fs.readFileSync(storedPath))).toBe(fixtureSha);

  // 末跳（UI）：列表行显示 filename · media_kind · workspace_path。
  const inputs = page.locator('[data-testid="comfyui-run-inputs"]');
  const listed = inputs.locator("li").filter({ hasText: receipt.filename ?? "" });
  await expect(listed).toHaveCount(1);
  await expect(listed).toContainText(receipt.filename ?? "");
  await expect(listed).toContainText("image");
  await expect(listed).toContainText(receipt.workspace_path ?? "");
  console.log(
    `[R21 evidence] input-file workspace_path=${receipt.workspace_path} sha=${fixtureSha}`,
  );
});

test("【入口·流程库】comfyui-run-input-kind：改媒种 video → 上传 mp4 → 请求体与回执都是 video → 落盘", async ({
  page,
}) => {
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, runWorkflowBody());
  await bootWorkflows(page);
  await selectRunWorkflow(page, RUN_WORKFLOW_ID);
  await expect(page.locator('[data-testid="comfyui-run-inputs"]')).toBeVisible();

  const kind = page.locator('[data-testid="comfyui-run-input-kind"]');
  await expect(kind).toHaveValue("image");

  // 第一跳：onChange（非 React state；上传时由 document.querySelector 读值）。
  await kind.selectOption("video");
  await expect(kind).toHaveValue("video");

  const fixtureName = `r21-input-kind-${RUN_TOKEN}.mp4`;
  const fixtureBytes = tinyMp4();
  const fixturePath = writeFixture(fixtureName, fixtureBytes);
  const fixtureSha = sha256(fixtureBytes);

  const importResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.request().method() === "POST" &&
      parsePath(response.url()) === INPUT_IMPORT_PATH,
  );
  await page.locator('[data-testid="comfyui-run-input-file"]').setInputFiles(fixturePath);
  const imported = await importResponse;
  expect(imported.status()).toBe(200);

  // 第二跳：回执——media_kind 是服务端从 multipart 读到的那个值（默认 image 的
  // 反例）；workspace_path 的文件名取自本次 fixture 原名（请求身份绑定）。
  const receipt = (await imported.json()) as {
    filename?: string;
    media_kind?: string;
    workspace_path?: string;
  };
  expect(receipt.media_kind).toBe("video");
  expect(path.basename(receipt.workspace_path ?? "")).toBe(fixtureName);
  expect(receipt.filename ?? "").toMatch(/^hub-.*\.mp4$/);

  // 末跳：工作区落盘同 sha ＋ UI 行显示 video。
  const storedPath = path.join(WORKSPACE_DIR, receipt.workspace_path ?? "");
  expect(sha256(fs.readFileSync(storedPath))).toBe(fixtureSha);
  const inputs = page.locator('[data-testid="comfyui-run-inputs"]');
  const listed = inputs.locator("li").filter({ hasText: receipt.filename ?? "" });
  await expect(listed).toHaveCount(1);
  await expect(listed).toContainText(receipt.filename ?? "");
  await expect(listed).toContainText("video");
  await expect(listed).toContainText(receipt.workspace_path ?? "");
});

test("【入口·流程库】comfyui-run-input-upload：点上传 → 文件选择框 → 选文件 → import 200 → 工作区落盘", async ({
  page,
}) => {
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, runWorkflowBody());
  await bootWorkflows(page);
  await selectRunWorkflow(page, RUN_WORKFLOW_ID);
  await expect(page.locator('[data-testid="comfyui-run-inputs"]')).toBeVisible();

  const fixtureName = `r21-upload-button-${RUN_TOKEN}.png`;
  const fixtureBytes = tinyPng();
  const fixturePath = writeFixture(fixtureName, fixtureBytes);
  const fixtureSha = sha256(fixtureBytes);

  // 第一跳：点按钮 → inputFileRef.click() → 浏览器文件选择框。
  const chooserPromise = page.waitForEvent("filechooser");
  await page.locator('[data-testid="comfyui-run-input-upload"]').click();
  const chooser = await chooserPromise;
  await chooser.setFiles(fixturePath);

  // 第二跳：选中后 onChange → POST import（multipart 含本文件名）。
  const importResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.request().method() === "POST" &&
      parsePath(response.url()) === INPUT_IMPORT_PATH,
  );
  const imported = await importResponse;
  expect(imported.status()).toBe(200);
  const receipt = (await imported.json()) as { workspace_path?: string; filename?: string };
  expect(receipt.workspace_path ?? "").not.toBe("");
  expect(path.basename(receipt.workspace_path ?? "")).toBe(fixtureName);

  // 末跳：盘上工件同 sha ＋ UI 列表。
  const storedPath = path.join(WORKSPACE_DIR, receipt.workspace_path ?? "");
  expect(fs.existsSync(storedPath)).toBe(true);
  expect(sha256(fs.readFileSync(storedPath))).toBe(fixtureSha);
  const listed = page
    .locator('[data-testid="comfyui-run-inputs"] li')
    .filter({ hasText: receipt.filename ?? "" });
  await expect(listed).toHaveCount(1);
  await expect(listed).toContainText(receipt.workspace_path ?? "");
});

test("【入口·流程库】comfyui-run-node-lookup：填画布节点 id → GET 200 → 节点工作流详情上屏", async ({
  page,
}) => {
  seedWorkflow(RUN_WORKFLOW_ID, RUN_WORKFLOW_TITLE, runWorkflowBody());
  // fixture：经真 HTTP 把该工作流开成画布节点（写 canvas.json），拿真 node_id。
  const opened = await openWorkflowViaApi(RUN_WORKFLOW_ID);
  const nodeId = opened.node_id ?? "";
  expect(nodeId).not.toBe("");
  const nodeOnDisk = readCanvasNodes().find((node) => node.id === nodeId);
  expect(nodeOnDisk?.data?.currentWorkflowId).toBe(RUN_WORKFLOW_ID);

  await bootWorkflows(page);

  // 第一跳：填节点 id（本地输入态）。
  await page.locator('[data-testid="comfyui-run-node-input"]').fill(nodeId);

  // 第二跳：点按节点查 → GET /api/comfyui/node-workflows/{id}（谓词带本次 node id）。
  const lookupResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      parsePath(response.url()) === `${NODE_WORKFLOWS_PREFIX}${encodeURIComponent(nodeId)}`,
  );
  await page.locator('[data-testid="comfyui-run-node-lookup"]').click();
  const lookup = await lookupResponse;
  expect(lookup.status()).toBe(200);

  const body = (await lookup.json()) as {
    title?: string;
    current_workflow_id?: string;
    state?: string;
    source_node_id?: string;
  };
  expect(body.source_node_id).toBe(nodeId);
  expect(body.current_workflow_id).toBe(RUN_WORKFLOW_ID);
  expect(body.title).toBe(RUN_WORKFLOW_TITLE);
  expect(body.state).toBe("saved");

  // 末跳：结果行「title · current_workflow_id · state」逐字上屏。
  const result = page.locator('[data-testid="comfyui-run-node-result"]');
  await expect(result).toHaveText(`${RUN_WORKFLOW_TITLE} · ${RUN_WORKFLOW_ID} · saved`);
});
