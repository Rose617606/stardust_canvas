/**
 * 接缝网 · P-04 —— 组卡「跑完了」抢跑（**正确行为回归：状态口说了算**）
 *
 * 计划出处：《接缝网 3 条测试计划》（2026-10-18，不入本仓）:125（P-04 造法）＋
 * 《接缝网测试专项》（2026-10-19，不入本仓）§一 P-04 判据 ＋ 2026-10-19 e1 口径更新
 * （**终态不是产物落画布**；e2e 传输无关，只钉用户可见行为。★ 引擎实际的子任务收口在
 * `finish_workflow` 等 `/history`，所以夹具也必须造 `/history` 终态，不能只控提交回执）。
 *
 * ## 接缝名
 *
 * 真 UI「跑这一组」→ `POST /api/canvas/execute-group`（200 started）
 *   → 组执行器逐个 `dispatch_node` → 引擎提交＋等 `/history`（ComfyUI 在**外部服务
 *     边界**，用假服务）→ **子任务收口（成功/失败）** → 组卡轮询/状态口
 *   → `group-run-notice` 的 `data-run-status` 与文案（本 spec 的末跳）。
 *
 * ## 判据（正确契约，不迁就现状）
 *
 * - **本组每个子任务都到收口**（引擎判成功或失败）才 `done`；
 * - 还有子任务未收口 ⇒ `running`；
 * - 任一子任务收口失败 ⇒ `failed`；
 * - **`canvas-updated` 不许冒充完成**：画布变了不等于本组跑完了——别的子任务可能还没收口，
 *   画布变化也可能来自与本次组跑**无关**的写者。
 *
 * ## 造法（延迟**收口**造慢子；不碰真云/真卡）
 *
 * 1. 两张真实生成任务卡（`POST /api/canvas/generation-task`，`h3_t2v`）→ 真 UI 选中 →
 *    「分组」→ 盘上出现 `type:"group"` 节点（真保存链路）；
 * 2. 点「跑这一组」→ 真 `execute-group`（`executableCount=2`）；
 * 3. 假 ComfyUI（本 spec 内的 HTTP 服务，`127.0.0.1:$E2E_FAKE_COMFY_PORT`）按**卡片
 *    提示词里的标签**分流。★ 引擎的收口在 `ComfyUIGenerateEngine._generate`：`/prompt`
 *    回执之后还要 `finish_workflow` 等 `/history` 到终态——只控提交回执造不出终态，
 *    所以本件的快/慢以 **`/history` 收口**为准：
 *    - `P04_FAST_*`：`/prompt` 200 后，`/history` **立刻回 DONE**
 *      （`status:{completed:true,status_str:"success"}`，无产物）⇒ 引擎收口成功；
 *    - `P04_SLOW_*`：`/prompt` 也回 200（提交回执已拿到），但 `/history` 在
 *      `releaseSlow()` 之前恒回 `{}`（RUNNING）⇒ **子任务未收口**；
 *    - `P04_FAIL_*`：`/prompt` 200，`/history` 回 `status_str:"error"` ⇒ 引擎收口失败；
 *    - `P04_OK_*`：`/prompt` 200，`/history` 回 DONE。
 *    产物一律为空（`outputs:{}`）：**本 spec 不依赖任何产物落画布**。
 * 4. 用 `page.routeWebSocket` 阻掉页面的 `/ws`（同 S3 的确定性造法）：服务端写画布不会
 *    经广播提前 realign，**组卡的轮询一定看得见**那次变化；
 * 5. 快子已收口、慢子未收口时，runner 直写一张**无关文本卡**（真 HTTP、真落盘）⇒
 *    画布变了。正确行为：组卡仍 `running`，且文案不得说「画布已更新」「跑完了」；
 * 6. 放行慢子（`/history` 转 DONE）⇒ 两个子任务都收口 ⇒ 才 `done`。完成态文案按
 *    「执行完成（产物落画布以画布更新为准）」断言：不得宣称「画布已更新」「跑完了」；
 * 7. 第二例：失败子的 `/history` 回 failed、成功子的回 DONE ⇒ 两子都到终态后
 *    `failed`，同样不许拿无关画布变化冒充完成。
 *
 * ## 预期（正确契约）
 *
 * 状态唯一来自 `GET /api/canvas/execute-group/{executionId}/status`（P-04 定案 A），
 * 画布变化不是完成信号。第一例在慢子未收口时必须 `running`，放行后 `done`；第二例
 * 在失败子收口后 `failed`。**不迁就现状：断言的期望值不改**——夹具已把两子的
 * `/history` 收口路径都造出来，若仍红即为产品红（照实报，不改产品）。
 *
 * ## 不证明
 * - 产物画面/编码（假 ComfyUI 不产生成功产物；本件只到引擎收口，不证产物落画布）；
 * - 组内按连线分层的调度（本件两张卡无连线，同层并发）；
 * - 服务端最终用哪一路数据源（只读组状态口 / ledger / 画布节点状态）——那是修法自由；
 * - 真 GPU/真云（外部服务边界用替身，符合接缝网范围约定）。
 *
 * ## 环境（runner 侧必须给）
 * - 真 `server.entry.main` 网关 `127.0.0.1:8827`（本路独占）
 * - 真 vite `localhost:5179`
 * - `COMFYUI_BASE_URL=http://127.0.0.1:18901`（与 `E2E_FAKE_COMFY_PORT` 同一处）
 * - `COMFYUI_WORKFLOW_DIR=<repo>/comfyui-workflows`（要 `h3_t2v`）
 * - `E2E_BASE_URL=http://localhost:5179`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8827`
 * - `E2E_CANVAS_JSON=%TEMP%/2c-e2e/seam-p04-group-run/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=%TEMP%/2c-e2e/seam-p04-group-run`
 * - `E2E_FAKE_COMFY_PORT=18901`
 *
 * ## 刀（外部临时改、跑完即恢复；本 spec 不执行）
 * - 把组卡的完成判据改回「首次画布变化 ⇒ finish」⇒ 本条红（它要证的正是这一格）；
 * - 让完成判据读组状态口（子任务收口且失败上屏 failed）⇒ 本条绿。
 *
 * 隔离根硬边界：任何写路径越界即红（本 spec 只读盘、只经真 HTTP 写隔离工作区）。
 */

import http from "node:http";

import fs from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { bootWorkspace } from "./helpers/realKit";
import { anyEnvMissing, requireEnvOrSkip } from "./helpers/envGate";

// ── 常量（线上名字与端点都是合约）──────────────────────────────────────

const GENERATION_TASK_API_PATH = "/api/canvas/generation-task";
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const EXECUTE_GROUP_API_PATH = "/api/canvas/execute-group";
const GROUP_RUN_BUTTON_TEST_ID = "group-run-button";
const GROUP_RUN_NOTICE_TEST_ID = "group-run-notice";

/** 正确契约下的三态（`data-run-status`）。`canvas-updated` 不在其中：它不是完成。 */
const RUN_STATUS_RUNNING = "running";
const RUN_STATUS_DONE = "done";
const RUN_STATUS_FAILED = "failed";
/** 文案红线：产物没落画布时，这两句都等于撒谎。 */
const CANVAS_UPDATED_CLAIM = "画布已更新";
const DONE_CLAIM = "跑完了";
/** 完成态文案（口径：「执行完成」＋「产物落画布以画布更新为准」）。 */
const COMPLETION_COPY_TOKEN = "执行完成";
const CANVAS_AUTHORITY_COPY = "产物落画布以画布更新为准";

/** 产线慢子期间跨过的轮询时长：UI 退避 1→2→4→8s，10s 至少跨 3 拍。 */
const RUNNING_SETTLE_MS = 10_000;

const UI_TIMEOUT_MS = 20_000;
const CHILD_TERMINAL_TIMEOUT_MS = 60_000;

const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

// 一例一个纵向区域：两例在同一根里连续跑，卡片不叠（React Flow `fitView` 会装进视口）。
const CASE_ONE_POSITIONS = { fast: { x: 200, y: 200 }, slow: { x: 700, y: 200 } };
const CASE_TWO_POSITIONS = { fail: { x: 200, y: 900 }, ok: { x: 700, y: 900 } };
const UNRELATED_TEXT_POSITIONS = {
  caseOne: { x: 1200, y: 200 },
  caseTwo: { x: 1200, y: 900 },
};

test.setTimeout(240_000);

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated seam-p04-group-run 栈");
}

const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const FAKE_COMFY_PORT = Number(requireEnv("E2E_FAKE_COMFY_PORT"));

// ★ 模块顶层不许 throw（P-426 哨兵）：非法端口改为**整文件跳过**并说清原因——
//   顶层 throw 会让 `playwright test --list` 整轮归零，一个坏 env 拖垮全部文件。
test.skip(
  !Number.isSafeInteger(FAKE_COMFY_PORT) || FAKE_COMFY_PORT <= 0 || FAKE_COMFY_PORT > 65_535,
  `E2E_FAKE_COMFY_PORT 不是可用 TCP 端口：${String(FAKE_COMFY_PORT)}（见 web/e2e/README.md）`,
);

// ── 隔离根断言（写路径越界即红）────────────────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the seam-p04-group-run isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside seam-p04-group-run.",
    );
  }
}

if (!anyEnvMissing(["E2E_CANVAS_JSON", "E2E_ISOLATION_ROOT"])) {
  assertUnderIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");
}

// ── 盘上 canvas.json（只作「无关画布变化真的发生了」的物证）───────────────

interface DiskNode {
  id?: string;
  type?: string;
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${what} is not an object: ${JSON.stringify(value)}`);
  }
  return value as Record<string, unknown>;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string" || value === "") {
    throw new Error(`${what} is not a non-empty string: ${JSON.stringify(value)}`);
  }
  return value;
}

function readCanvasNodesOrEmpty(): DiskNode[] {
  try {
    const raw = fs.readFileSync(CANVAS_JSON, "utf8");
    const doc = asRecord(JSON.parse(raw) as unknown, "canvas.json");
    const nodes = doc.nodes;
    return Array.isArray(nodes) ? (nodes as DiskNode[]) : [];
  } catch {
    return [];
  }
}

// ── 假 ComfyUI（外部服务边界替身；真 HTTP，不 mock 被测物）───────────────

type FakePromptKind = "fast" | "slow" | "fail" | "ok";

interface FakeComfyServer {
  /** 已经给出提交回执（`/prompt` 200）的数量。 */
  receiptCount(kind: FakePromptKind): number;
  /** `/history/*` 已回**终态**（DONE/FAILED）的次数——即引擎侧子任务收口的证据。 */
  historyTerminalCount(kind: FakePromptKind): number;
  /** `/history/*` 已回 RUNNING（`{}`）的次数——慢子未收口的证据。 */
  historyRunningCount(kind: FakePromptKind): number;
  /** history 请求序列（诊断用；原样进 annotation）。 */
  historyLog(): string[];
  /** 清空计数与 history 序列：每例的读数只属于本例（假服务跨用例复用）。 */
  resetDiagnostics(): void;
  /** 放行慢子：从这一刻起它的 `/history` 回 DONE。 */
  releaseSlow(): void;
  close(): Promise<void>;
}

async function readRequestBody(request: http.IncomingMessage): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const chunk of request) {
    chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : (chunk as Buffer));
  }
  return Buffer.concat(chunks).toString("utf8");
}

function writeJson(response: http.ServerResponse, status: number, body: unknown): void {
  const payload = JSON.stringify(body);
  response.writeHead(status, {
    "content-type": "application/json",
    "content-length": Buffer.byteLength(payload),
  });
  response.end(payload);
}

function detectPromptKind(body: string): FakePromptKind | null {
  if (body.includes(`P04_FAST_${RUN_TAG}`)) return "fast";
  if (body.includes(`P04_SLOW_${RUN_TAG}`)) return "slow";
  if (body.includes(`P04_FAIL_${RUN_TAG}`)) return "fail";
  if (body.includes(`P04_OK_${RUN_TAG}`)) return "ok";
  return null;
}

async function startFakeComfyServer(port: number): Promise<FakeComfyServer> {
  const promptKinds = new Map<string, FakePromptKind>();
  const receiptCounts = new Map<FakePromptKind, number>();
  const terminalCounts = new Map<FakePromptKind, number>();
  const runningCounts = new Map<FakePromptKind, number>();
  const historyRequests: string[] = [];
  let counter = 0;
  let slowReleased = false;

  const bump = (map: Map<FakePromptKind, number>, kind: FakePromptKind): void => {
    map.set(kind, (map.get(kind) ?? 0) + 1);
  };

  const writeHistory = (
    response: http.ServerResponse,
    promptId: string,
    entry: Record<string, unknown>,
  ): void => {
    writeJson(response, 200, { [promptId]: entry });
  };

  const server = http.createServer((request, response) => {
    void (async () => {
      const url = new URL(request.url ?? "/", `http://127.0.0.1:${String(port)}`);

      if (request.method === "POST" && url.pathname === "/prompt") {
        const body = await readRequestBody(request);
        const kind = detectPromptKind(body);
        if (kind === null) {
          writeJson(response, 400, {
            error: { message: "P-04 fake ComfyUI: no P04_* prompt tag in workflow" },
          });
          return;
        }
        counter += 1;
        const promptId = `${kind}-${String(counter)}-${RUN_TAG}`;
        promptKinds.set(promptId, kind);
        // 四种子卡都先给提交回执。**慢子慢在 `/history` 收口**，不在提交：
        // 引擎的终态在 `finish_workflow` 里等 `/history`，只扣 `/prompt` 造不出「已提交、
        // 未收口」这一格（P-04 复核发现：旧夹具 `/history` 恒 `{}`，绿路径根本走不到）。
        writeJson(response, 200, { prompt_id: promptId });
        bump(receiptCounts, kind);
        return;
      }

      if (request.method === "GET" && url.pathname.startsWith("/history/")) {
        const promptId = decodeURIComponent(url.pathname.slice("/history/".length));
        const kind = promptKinds.get(promptId);
        if (kind === undefined) {
          // 没见过的 id：按 RUNNING 处理（引擎只会为已提交的 id 来问）。
          writeJson(response, 200, {});
          return;
        }
        if (kind === "slow" && !slowReleased) {
          historyRequests.push(`${kind}:${promptId}:RUNNING`);
          bump(runningCounts, kind);
          writeJson(response, 200, {});
          return;
        }
        if (kind === "fail") {
          historyRequests.push(`${kind}:${promptId}:FAILED`);
          bump(terminalCounts, kind);
          writeHistory(response, promptId, {
            status: {
              completed: true,
              status_str: "error",
              messages: [
                [
                  "execution_error",
                  { exception_message: "P-04 fake ComfyUI: history reports failure" },
                ],
              ],
            },
            outputs: {},
          });
          return;
        }
        historyRequests.push(`${kind}:${promptId}:DONE`);
        bump(terminalCounts, kind);
        writeHistory(response, promptId, {
          status: { completed: true, status_str: "success" },
          // 无产物：产物落画布以画布更新为准，本 spec 不制造产物。
          outputs: {},
        });
        return;
      }

      if (request.method === "POST" && url.pathname === "/upload/image") {
        writeJson(response, 200, { name: "upload.png", subfolder: "", type: "input" });
        return;
      }

      writeJson(response, 404, {
        error: { message: `P-04 fake ComfyUI: unknown endpoint ${request.method} ${url.pathname}` },
      });
    })().catch((error: unknown) => {
      // 假服务自身出错要响亮，但不许把测试进程打崩（写回 500 让引擎侧有判词）。
      try {
        writeJson(response, 500, {
          error: { message: `P-04 fake ComfyUI handler failed: ${String(error)}` },
        });
      } catch {
        // 响应已关闭：无力回天，测试侧会在等待收口超时时报红。
      }
    });
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", () => {
      server.off("error", reject);
      resolve();
    });
  });

  return {
    receiptCount(kind: FakePromptKind): number {
      return receiptCounts.get(kind) ?? 0;
    },
    historyTerminalCount(kind: FakePromptKind): number {
      return terminalCounts.get(kind) ?? 0;
    },
    historyRunningCount(kind: FakePromptKind): number {
      return runningCounts.get(kind) ?? 0;
    },
    historyLog(): string[] {
      return [...historyRequests];
    },
    resetDiagnostics(): void {
      promptKinds.clear();
      receiptCounts.clear();
      terminalCounts.clear();
      runningCounts.clear();
      historyRequests.length = 0;
    },
    releaseSlow(): void {
      slowReleased = true;
    },
    async close(): Promise<void> {
      server.closeAllConnections();
      await new Promise<void>((resolve, reject) => {
        server.close((error) => (error === undefined ? resolve() : reject(error)));
      });
    },
  };
}

let fakeComfy: FakeComfyServer;

test.beforeAll(async () => {
  fakeComfy = await startFakeComfyServer(FAKE_COMFY_PORT);
});

test.afterAll(async () => {
  if (fakeComfy !== undefined) await fakeComfy.close();
});

// ── 页面/HTTP 小件 ─────────────────────────────────────────────────────

function nodeCard(page: Page, nodeId: string) {
  if (!/^[A-Za-z0-9_-]+$/.test(nodeId)) {
    throw new Error(`unexpected node id: ${JSON.stringify(nodeId)}`);
  }
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

function groupNotice(page: Page, groupId: string) {
  if (!/^[A-Za-z0-9_-]+$/.test(groupId)) {
    throw new Error(`unexpected group id: ${JSON.stringify(groupId)}`);
  }
  return page.locator(
    `[data-testid="rf__node-${groupId}"] [data-testid="${GROUP_RUN_NOTICE_TEST_ID}"]`,
  );
}

/**
 * T-20：同一隔离根连跑两例时，上一例留下的组卡会盖住下一例的第一张卡，
 * 导致 `groupTwoCards` 的 `first.click` 等不到可点位置。
 *
 * 只清「组节点」，不清子卡：组卡是覆盖层，子卡位置按用例分区（不会互相盖）；
 * 清组后画布状态与干净根第一跑一致，断言不放松。
 */
function removePersistedGroupNodes(): void {
  let raw: string;
  try {
    raw = fs.readFileSync(CANVAS_JSON, "utf8");
  } catch {
    return; // 首次跑：文件还不存在，无需清理
  }
  const doc = asRecord(JSON.parse(raw) as unknown, "canvas.json");
  const nodes = doc.nodes;
  if (!Array.isArray(nodes)) return;
  const kept = (nodes as DiskNode[]).filter((node) => node.type !== "group");
  if (kept.length === nodes.length) return;
  fs.writeFileSync(
    CANVAS_JSON,
    JSON.stringify({ ...doc, nodes: kept }, null, 2),
    "utf8",
  );
}

async function bootCanvas(page: Page): Promise<void> {
  removePersistedGroupNodes();
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
  await bootWorkspace(page);
}

interface Point {
  x: number;
  y: number;
}

/** 真 HTTP 建一张生成任务卡（`h3_t2v`）；返回 nodeId。 */
async function createGenerationTaskCard(prompt: string, position: Point): Promise<string> {
  const response = await fetch(`${GATEWAY_URL}${GENERATION_TASK_API_PATH}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ nodeType: "video", modelId: "h3_t2v", prompt, position }),
  });
  expect(response.status, `POST ${GENERATION_TASK_API_PATH} (${prompt})`).toBe(201);
  const body = asRecord((await response.json()) as unknown, "generation-task body");
  return asString(body.nodeId, "generation-task nodeId");
}

/** runner 直写一张**与组跑无关**的文本卡（真 HTTP、真落盘），制造一次画布变化。 */
async function createUnrelatedTextNode(content: string, position: Point): Promise<string> {
  const response = await fetch(`${GATEWAY_URL}${TEXT_NODE_API_PATH}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content, position }),
  });
  expect(response.status, `POST ${TEXT_NODE_API_PATH}`).toBe(201);
  const body = asRecord((await response.json()) as unknown, "text-node body");
  return asString(body.nodeId, "text-node nodeId");
}

/** 真 UI：点第一张 → Ctrl 加选第二张 → 工具条「分组」→ 等组节点落盘。 */
async function groupTwoCards(page: Page, nodeIds: [string, string]): Promise<string> {
  const first = nodeCard(page, nodeIds[0]);
  const second = nodeCard(page, nodeIds[1]);
  await expect(first).toBeVisible({ timeout: UI_TIMEOUT_MS });
  await expect(second).toBeVisible({ timeout: UI_TIMEOUT_MS });

  // React Flow 在 Windows 默认 `multiSelectionKeyCode = Control`（同既有 C-20 哨兵）。
  await first.click({ position: { x: 12, y: 12 } });
  await second.click({ position: { x: 12, y: 12 }, modifiers: ["Control"] });

  const groupButton = page.locator('[data-action-ui-id="canvas.group-button"]');
  await expect(groupButton).toBeVisible({ timeout: UI_TIMEOUT_MS });

  const beforeIds = new Set(readCanvasNodesOrEmpty().map((node) => node.id));
  await groupButton.click();

  let groupId = "";
  await expect
    .poll(
      () => {
        const group = readCanvasNodesOrEmpty().find(
          (node) => node.type === "group" && typeof node.id === "string" && !beforeIds.has(node.id),
        );
        groupId = group?.id ?? "";
        return groupId;
      },
      { timeout: UI_TIMEOUT_MS, message: "盘上没有新建的 group 节点（分组没有落盘）" },
    )
    .not.toBe("");
  return groupId;
}

interface ExecuteGroupBody {
  executableCount?: unknown;
  noop?: unknown;
}

async function runGroup(page: Page, groupId: string): Promise<ExecuteGroupBody> {
  const groupNode = nodeCard(page, groupId);
  await expect(groupNode).toBeVisible({ timeout: UI_TIMEOUT_MS });

  const responsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().includes(EXECUTE_GROUP_API_PATH),
    { timeout: 30_000 },
  );
  await groupNode.locator(`[data-testid="${GROUP_RUN_BUTTON_TEST_ID}"]`).click();
  const response = await responsePromise;
  expect(response.status(), "execute-group 应回 200").toBe(200);
  return (await response.json()) as ExecuteGroupBody;
}

/** 等一次无关画布变化真的落盘（POST 201 之后取权威文件回读）。 */
async function expectTextNodeOnDisk(nodeId: string): Promise<void> {
  await expect
    .poll(() => readCanvasNodesOrEmpty().some((node) => node.id === nodeId), {
      timeout: UI_TIMEOUT_MS,
      message: "无关文本卡没有落盘（画布变化没有发生）",
    })
    .toBe(true);
}

// ── 用例一：一慢一快 ───────────────────────────────────────────────────

test("P-04 一慢一快：快子已收口、慢子未收口时组卡仍 running，两子都收口才 done（不许 canvas-updated 冒充）", async ({
  page,
}) => {
  // 阻掉页面的 /ws：服务端写画布不会经广播提前 realign ⇒ 组卡轮询一定看得见变化
  // （同 S3 已验证的确定性造法；本 spec 不依赖 WS 行为）。
  await page.routeWebSocket(/\/ws$/, () => {});

  const fastId = await createGenerationTaskCard(`P04_FAST_${RUN_TAG}`, CASE_ONE_POSITIONS.fast);
  const slowId = await createGenerationTaskCard(`P04_SLOW_${RUN_TAG}`, CASE_ONE_POSITIONS.slow);

  await bootCanvas(page);
  const groupId = await groupTwoCards(page, [fastId, slowId]);

  const result = await runGroup(page, groupId);
  expect(result.noop, "组里两张可执行卡，不应 noop").toBe(false);
  expect(result.executableCount, "本组应恰有两个可执行子节点").toBe(2);

  try {
    // 两个子任务都拿到了提交回执（慢子慢在 `/history` 收口，不在提交）。
    await expect
      .poll(() => fakeComfy.receiptCount("fast"), {
        timeout: CHILD_TERMINAL_TIMEOUT_MS,
        message: "快子没有提交回执（注入或引擎闸先失败了）",
      })
      .toBeGreaterThanOrEqual(1);
    await expect
      .poll(() => fakeComfy.receiptCount("slow"), {
        timeout: CHILD_TERMINAL_TIMEOUT_MS,
        message: "慢子没有提交回执（注入或引擎闸先失败了）",
      })
      .toBeGreaterThanOrEqual(1);

    // 真正的慢在**收口**：快子的 `/history` 已回 DONE（引擎收口成功），
    // 慢子的 `/history` 仍回 `{}`（RUNNING）⇒ 慢子这个子任务还没到终态。
    await expect
      .poll(() => fakeComfy.historyTerminalCount("fast"), {
        timeout: CHILD_TERMINAL_TIMEOUT_MS,
        message: "快子的 history 没有回终态（引擎收口路径没走到）",
      })
      .toBeGreaterThanOrEqual(1);
    await expect
      .poll(() => fakeComfy.historyRunningCount("slow"), {
        timeout: CHILD_TERMINAL_TIMEOUT_MS,
        message: "慢子的 history 没有进入轮询（引擎没走到收口那一步）",
      })
      .toBeGreaterThanOrEqual(1);
    expect(
      fakeComfy.historyTerminalCount("slow"),
      "慢子还没放行，history 不应已回终态（判据的前提）",
    ).toBe(0);

    // 一次与组跑无关的画布变化：正确行为必须无视它。
    const unrelatedId = await createUnrelatedTextNode(
      `P04_UNRELATED_${RUN_TAG}`,
      UNRELATED_TEXT_POSITIONS.caseOne,
    );
    await expectTextNodeOnDisk(unrelatedId);

    const notice = groupNotice(page, groupId);
    await expect(notice).toBeVisible({ timeout: UI_TIMEOUT_MS });

    // 快子已收口、慢子未收口，跨过若干组轮询拍：状态口必须仍报 running。
    await page.waitForTimeout(RUNNING_SETTLE_MS);
    test.info().annotations.push({
      type: "P-04 快子已收口、慢子未收口时的组卡读数",
      description:
        `data-run-status=${String(await notice.getAttribute("data-run-status"))}；` +
        `文案=${(await notice.textContent()) ?? ""}；` +
        `history=${fakeComfy.historyLog().join(" | ")}`,
    });

    await expect(
      notice,
      "快子已收口、慢子仍未收口：组卡必须仍 running，不得宣布完成",
    ).toHaveAttribute("data-run-status", RUN_STATUS_RUNNING);
    await expect(notice, "在途时不得宣称画布已更新").not.toContainText(CANVAS_UPDATED_CLAIM);
    await expect(notice, "在途时不得出现「跑完了」").not.toContainText(DONE_CLAIM);

    // 放行慢子 ⇒ 它的 `/history` 转 DONE ⇒ 两个子任务都收口 ⇒ 才允许 done。
    fakeComfy.releaseSlow();
    await expect
      .poll(() => fakeComfy.historyTerminalCount("slow"), {
        timeout: CHILD_TERMINAL_TIMEOUT_MS,
        message: "慢子的 history 没有回终态",
      })
      .toBeGreaterThanOrEqual(1);
    await expect(notice, "两个子任务都收口后才允许 done").toHaveAttribute(
      "data-run-status",
      RUN_STATUS_DONE,
      { timeout: CHILD_TERMINAL_TIMEOUT_MS },
    );
    // 产物没有落画布（假 ComfyUI 的 outputs 为空）⇒ 不得宣称「画布已更新」；
    // 完成态文案必须说「执行完成」＋「产物落画布以画布更新为准」。
    await expect(notice, "完成态不得宣称画布已更新").not.toContainText(CANVAS_UPDATED_CLAIM);
    await expect(notice, "完成态不得用「跑完了」冒充产物已更新").not.toContainText(DONE_CLAIM);
    await expect(notice, "完成态应说「执行完成」").toContainText(COMPLETION_COPY_TOKEN);
    await expect(notice, "完成态应说明产物落画布以画布更新为准").toContainText(
      CANVAS_AUTHORITY_COPY,
    );
    test.info().annotations.push({
      type: "P-04 done 态读数",
      description:
        `data-run-status=${String(await notice.getAttribute("data-run-status"))}；` +
        `文案=${(await notice.textContent()) ?? ""}；` +
        `history=${fakeComfy.historyLog().join(" | ")}`,
    });
  } finally {
    // 失败退出时也要放行慢子，免得引擎的 httpx 挂到超时。
    fakeComfy.releaseSlow();
  }
});

// ── 用例二：一失败 ─────────────────────────────────────────────────────

test("P-04 一失败：失败子收口失败 ⇒ failed（不许无关画布变化冒充完成）", async ({ page }) => {
  // 假服务跨用例复用：本例读数只算本例（上一例的 fast/slow 序列不进本例 annotation）。
  fakeComfy.resetDiagnostics();
  await page.routeWebSocket(/\/ws$/, () => {});

  const failId = await createGenerationTaskCard(`P04_FAIL_${RUN_TAG}`, CASE_TWO_POSITIONS.fail);
  const okId = await createGenerationTaskCard(`P04_OK_${RUN_TAG}`, CASE_TWO_POSITIONS.ok);

  await bootCanvas(page);
  const groupId = await groupTwoCards(page, [failId, okId]);

  const result = await runGroup(page, groupId);
  expect(result.noop, "组里两张可执行卡，不应 noop").toBe(false);
  expect(result.executableCount, "本组应恰有两个可执行子节点").toBe(2);

  // 两个子任务都拿到提交回执（都是 200）；失败在**收口**：失败子的 `/history`
  // 回 `status_str:"error"`，成功子的 `/history` 回 DONE。
  await expect
    .poll(() => fakeComfy.receiptCount("fail"), {
      timeout: CHILD_TERMINAL_TIMEOUT_MS,
      message: "失败子没有拿到提交回执",
    })
    .toBeGreaterThanOrEqual(1);
  await expect
    .poll(() => fakeComfy.receiptCount("ok"), {
      timeout: CHILD_TERMINAL_TIMEOUT_MS,
      message: "成功子没有拿到提交回执",
    })
    .toBeGreaterThanOrEqual(1);

  // 两子都到终态（失败子 FAILED、成功子 DONE）——这是「组卡 failed」的前提。
  await expect
    .poll(() => fakeComfy.historyTerminalCount("fail"), {
      timeout: CHILD_TERMINAL_TIMEOUT_MS,
      message: "失败子的 history 没有回 failed 终态",
    })
    .toBeGreaterThanOrEqual(1);
  await expect
    .poll(() => fakeComfy.historyTerminalCount("ok"), {
      timeout: CHILD_TERMINAL_TIMEOUT_MS,
      message: "成功子的 history 没有回 DONE 终态",
    })
    .toBeGreaterThanOrEqual(1);

  // 无关画布变化：它不许冒充完成，也不许把 failed 冲掉。
  const unrelatedId = await createUnrelatedTextNode(
    `P04_UNRELATED_${RUN_TAG}`,
    UNRELATED_TEXT_POSITIONS.caseTwo,
  );
  await expectTextNodeOnDisk(unrelatedId);

  const notice = groupNotice(page, groupId);
  await expect(notice).toBeVisible({ timeout: UI_TIMEOUT_MS });
  test.info().annotations.push({
    type: "P-04 一失败场景的组卡读数",
    description:
      `data-run-status=${String(await notice.getAttribute("data-run-status"))}；` +
      `文案=${(await notice.textContent()) ?? ""}；` +
      `history=${fakeComfy.historyLog().join(" | ")}`,
  });

  await expect(
    notice,
    "任一子收口失败：组卡必须是 failed，不得把「画布变了」当完成",
  ).toHaveAttribute("data-run-status", RUN_STATUS_FAILED, { timeout: 30_000 });
  await expect(notice, "失败时不得宣称画布已更新").not.toContainText(CANVAS_UPDATED_CLAIM);
  await expect(notice, "失败时不得用「跑完了」冒充完成").not.toContainText(DONE_CLAIM);
  test.info().annotations.push({
    type: "P-04 failed 态读数",
    description:
      `data-run-status=${String(await notice.getAttribute("data-run-status"))}；` +
      `文案=${(await notice.textContent()) ?? ""}；` +
      `history=${fakeComfy.historyLog().join(" | ")}`,
  });
});
