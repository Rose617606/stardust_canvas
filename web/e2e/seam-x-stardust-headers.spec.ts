/**
 * 接缝网 · 首批第 2 条 —— 请求头 `x-stardust-*` 的**运行时使用与两侧语义**
 *
 * 计划出处：《接缝网 3 条测试计划》（2026-10-18，不入本仓）§二（e1 只读代理产出）。
 *
 * ## 接缝名
 *
 * `App.tsx` 的 env（`VITE_CANVAS_WORKSPACE_INSTANCE` / `VITE_CANVAS_WORKSPACE_GENERATION`）
 *   → `CanvasClient.saveCanvas()` 发出四根请求头：
 *     `x-stardust-canvas-writer-revision`（每次保存单调递增）、
 *     `x-stardust-canvas-base-version`（载入时领到的版本凭证）、
 *     `x-stardust-workspace-instance` / `x-stardust-workspace-generation`（写者身份）
 *   → `app.py` 的 `_parse_canvas_writer_fence`（身份栅栏）＋ `replace_canvas` 的
 *     `base_version` 判定
 *   → 响应头 `x-stardust-canvas-version` 换发新凭证（下一次保存的 base-version）。
 *
 * ## 这条证什么（一条测试里把五根头的运行时值全抓下来，并让服务端分别作出可区分的结果）
 * 1. 真 UI 的第一发整份保存：四根请求头**都在**，值与 env／载入凭证逐字对得上；
 * 2. 响应 201 且换发新凭证 V1（≠ V0）；第二发保存的 revision **严格递增**、
 *    base-version **等于 V1**、201；盘上位置更新；无错误横幅；
 * 3. 真 HTTP 重放同一份 body **四格**，证明**后端读的就是同一组名字**：
 *    - 旧 revision ＋ 当前 base-version ⇒ 201 `{ok:true, superseded:true, revision:<最新>}`，
 *      盘上字节不变（序号栅栏生效）；
 *    - **等价内容** ＋ 更新 revision ＋ 伪造 base-version ⇒ 201 `{ok:true}`，且盘上
 *      字节与 mtime **都不变**（版本闸 ⑦′ 的"等价内容例外"：无覆盖风险时按 `skipped`
 *      放行——这是设计内行为，必须有一条正向断言钉住，别只靠反向用例）；
 *    - **改一处可落盘内容**（节点 position +1）＋ 更新 revision ＋ 伪造 base-version
 *      ⇒ 409 `CANVAS_STALE_VERSION_REJECTED`，message 是 **stale** 那一句
 *      （不是 missing——这一格区分"头没被读到"与"头被读到但不符"）；
 *    - 更新 revision ＋ 正确 base-version ＋ **错误 instance** ⇒ 409
 *      `WORKSPACE_IDENTITY_MISMATCH`（若后端头名漂了，会看成"没带头"而回 428，
 *      本条当场红）。
 *
 * ## 预期绿（净）
 * 现行头名两侧一致、语义成立。若红：说明头名/语义已漂，问题号待立；**停手回传，不改期望**。
 *
 * ## 不证明
 * - 栅栏中间件层（本仓没有 `WORKSPACE_IDENTITY_REQUIRED` 那层）；
 * - GET 是否带头（本件只看整份保存这一发与响应换发）；
 * - 跨窗同时写（`canvas-two-writers.spec.ts` 已接）；
 * - 契约声明对表本身（`tests/contract/test_canvas_wire_contract.py` 已接）。
 *
 * ## 环境（runner 侧必须给；栅栏**开**）
 * - 真 `server.entry.main` 网关 `127.0.0.1:8825`（本路独占），设
 *   `STARDUST_WORKSPACE_INSTANCE_ID` / `STARDUST_WORKSPACE_GENERATION`
 * - 真 vite `localhost:5177`，设**同值**的
 *   `VITE_CANVAS_WORKSPACE_INSTANCE` / `VITE_CANVAS_WORKSPACE_GENERATION`
 * - Playwright 进程：`E2E_WORKSPACE_INSTANCE` / `E2E_WORKSPACE_GENERATION` = 上面同值
 * - `E2E_BASE_URL=http://localhost:5177`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8825`
 * - `E2E_CANVAS_JSON=%TEMP%/2c-e2e/seam-x-stardust-headers/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=%TEMP%/2c-e2e/seam-x-stardust-headers`
 *
 * ## 刀（外部临时改、跑完即恢复；本 spec 不执行）
 * - 改前端任一常量（`web/src/canvas/constants.ts` 的五根头名之一）⇒ 第 1／2 跳捕获断言红；
 * - 改后端同名常量（`src/server/app.py` 的五根之一）⇒ 第 3 跳的 superseded／等价例外／
 *   stale／identity 四格中至少一格红（头名漂 ⇒ 428 或 201 但语义不符）。
 */

import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { expect, test, type Page, type Request, type Response } from "@playwright/test";

import { bootWorkspace } from "./helpers/realKit";
import { requireEnvOrSkip } from "./helpers/envGate";

// ── 常量（线上名字是合约：故意写死，生产改成别的名字这条必须红）───────────

const CANVAS_API_PATH = "/api/canvas";
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const REVISION_HEADER = "x-stardust-canvas-writer-revision";
const VERSION_HEADER = "x-stardust-canvas-version";
const BASE_VERSION_HEADER = "x-stardust-canvas-base-version";
const INSTANCE_HEADER = "x-stardust-workspace-instance";
const GENERATION_HEADER = "x-stardust-workspace-generation";
const STALE_VERSION_CODE = "CANVAS_STALE_VERSION_REJECTED";
const IDENTITY_MISMATCH_CODE = "WORKSPACE_IDENTITY_MISMATCH";

const REQUEST_TIMEOUT_MS = 60_000;
const UI_TIMEOUT_MS = 20_000;
const DRAG_DELTA_X = 60;
const DRAG_DELTA_Y = 40;
const DRAG_STEPS = 12;

/** 本次进程唯一标签：节点正文用它区分（同根重跑不撞车、不断言绝对总数）。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

test.setTimeout(180_000);

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated seam-x-stardust-headers 栈");
}

const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const EXPECTED_INSTANCE = requireEnv("E2E_WORKSPACE_INSTANCE");
const EXPECTED_GENERATION = requireEnv("E2E_WORKSPACE_GENERATION");

// ── 隔离根断言（e1 硬边界：写路径越界即红）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the seam-x-stardust-headers isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside seam-x-stardust-headers.",
    );
  }
}

assertUnderIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");

// ── 盘上 canvas.json（末跳物证）────────────────────────────────────────

interface DiskNode {
  id: string;
  type?: string;
  positions?: Record<string, unknown>;
}

interface Point {
  x: number;
  y: number;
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

function readCanvasNodesFromDisk(): DiskNode[] {
  const raw = fs.readFileSync(CANVAS_JSON, "utf8");
  const doc = asRecord(JSON.parse(raw) as unknown, "canvas.json");
  const nodes = doc.nodes;
  if (!Array.isArray(nodes)) throw new Error("canvas.json nodes is not an array");
  return nodes as DiskNode[];
}

function nodePositionOnDisk(nodeId: string): Point | null {
  const node = readCanvasNodesFromDisk().find((candidate) => candidate.id === nodeId);
  const positions = node?.positions;
  if (typeof positions !== "object" || positions === null) return null;
  const workflow = (positions as Record<string, unknown>).workflow;
  if (typeof workflow !== "object" || workflow === null) return null;
  const point = workflow as Record<string, unknown>;
  if (typeof point.x !== "number" || typeof point.y !== "number") return null;
  return { x: point.x, y: point.y };
}

function sha256File(filePath: string): string {
  return createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
}

function fileMtimeMs(filePath: string): number {
  return fs.statSync(filePath).mtimeMs;
}

/** 把重放体里某个节点的 `positions.workflow.x` 平移 `delta`——造"与盘上不等价"的入站。
 *
 * Why 只动这一格：它是**真会被落盘**的内容（不是 `data` 里被裁剪的派生字段），
 * 且不改变节点 id 集合 ⇒ 过删减闸、只让版本闸的 hash 不等，正好命中 stale 那一支。 */
function shiftNodePositionX(
  body: Record<string, unknown>,
  nodeId: string,
  delta: number,
): Record<string, unknown> {
  const nodes = body.nodes;
  if (!Array.isArray(nodes)) throw new Error("replay body.nodes is not an array");
  let shifted = false;
  const nextNodes = nodes.map((raw) => {
    const node = asRecord(raw, "replay node");
    if (node.id !== nodeId) return raw;
    const positions = asRecord(node.positions, "replay node.positions");
    const workflow = asRecord(positions.workflow, "replay node.positions.workflow");
    const x = workflow.x;
    if (typeof x !== "number" || !Number.isFinite(x)) {
      throw new Error(`replay node ${nodeId} has no finite positions.workflow.x`);
    }
    shifted = true;
    return { ...node, positions: { ...positions, workflow: { ...workflow, x: x + delta } } };
  });
  if (!shifted) throw new Error(`replay body does not contain node ${nodeId}`);
  return { ...body, nodes: nextNodes };
}

// ── 网关夹具（真 HTTP；不是被测末跳）──────────────────────────────────

interface JsonResult {
  status: number;
  body: unknown;
}

async function gatewayJson(
  method: "GET" | "POST",
  apiPath: string,
  payload?: unknown,
): Promise<JsonResult> {
  const response = await fetch(`${GATEWAY_URL}${apiPath}`, {
    method,
    headers: payload === undefined ? {} : { "content-type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text === "" ? null : (JSON.parse(text) as unknown);
  } catch {
    body = text;
  }
  return { status: response.status, body };
}

async function seedTextNode(content: string, position: Point): Promise<string> {
  const rounded = { x: Math.round(position.x), y: Math.round(position.y) };
  const result = await gatewayJson("POST", TEXT_NODE_API_PATH, { content, position: rounded });
  expect(result.status, `POST ${TEXT_NODE_API_PATH}`).toBe(201);
  return asString(asRecord(result.body, "text-node body").nodeId, "nodeId");
}

// ── 请求观察（响应身份匹配：绑定同一个 Request 对象）──────────────────

interface ObservedCall {
  request: Request;
  response: Response;
}

function pathnameOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return "";
  }
}

/** 端点匹配：同源代理（`/canvas-api/api/...`）与直连（`/api/...`）两种基址都认。 */
function matchesEndpoint(url: string, endpointPath: string): boolean {
  const pathname = pathnameOf(url);
  return pathname === endpointPath || pathname === `/canvas-api${endpointPath}`;
}

function nextApiCall(
  page: Page,
  method: "GET" | "POST",
  endpointPath: string,
): Promise<ObservedCall> {
  return new Promise<ObservedCall>((resolve, reject) => {
    const timeout = setTimeout(() => {
      page.off("request", onRequest);
      reject(
        new Error(
          `等 ${method} ${endpointPath} 超时：${String(REQUEST_TIMEOUT_MS)}ms 内没有发出该请求`,
        ),
      );
    }, REQUEST_TIMEOUT_MS);

    const onRequest = (request: Request): void => {
      if (request.method() !== method) return;
      if (!matchesEndpoint(request.url(), endpointPath)) return;
      clearTimeout(timeout);
      page.off("request", onRequest);
      page
        .waitForResponse((response) => response.request() === request, {
          timeout: REQUEST_TIMEOUT_MS,
        })
        .then((response) => resolve({ request, response }))
        .catch((error: unknown) => {
          reject(error instanceof Error ? error : new Error(String(error)));
        });
    };

    page.on("request", onRequest);
  });
}

async function responseJson(response: Response): Promise<Record<string, unknown>> {
  return asRecord((await response.json()) as unknown, "response body");
}

// ── 页面小件 ─────────────────────────────────────────────────────────

function nodeCard(page: Page, nodeId: string) {
  if (!/^[A-Za-z0-9_-]+$/.test(nodeId)) {
    throw new Error(`unexpected node id: ${JSON.stringify(nodeId)}`);
  }
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

async function bootCanvas(page: Page): Promise<void> {
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
  await bootWorkspace(page);
}

/** 从卡中心按下，位移 (60,40) 屏幕像素后松手（同 canvas-two-writers 的探针结论）。 */
async function dragNode(page: Page, nodeId: string): Promise<void> {
  const node = nodeCard(page, nodeId);
  await node.waitFor({ state: "visible" });
  const box = await node.boundingBox();
  if (box === null) throw new Error(`拖卡前置失败：拿不到节点 ${nodeId} 的包围盒`);
  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  const viewport = page.viewportSize();
  if (
    viewport !== null &&
    (startX < 0 || startY < 0 || startX >= viewport.width || startY >= viewport.height)
  ) {
    throw new Error(
      `拖卡前置失败：节点 ${nodeId} 的中心 (${String(startX)}, ${String(startY)}) 不在视口内`,
    );
  }
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + DRAG_DELTA_X, startY + DRAG_DELTA_Y, { steps: DRAG_STEPS });
  await page.mouse.up();
}

function requireRevision(headers: Record<string, string>, label: string): number {
  const raw = headers[REVISION_HEADER] ?? "";
  expect(raw, `${label}：${REVISION_HEADER} 不在或不是十进制整数`).toMatch(/^\d+$/);
  const parsed = Number(raw);
  expect(
    Number.isSafeInteger(parsed) && parsed >= 1,
    `${label}：${REVISION_HEADER} 不是 >=1 的安全整数（值=${raw}）`,
  ).toBe(true);
  return parsed;
}

function requireVersion(headers: Record<string, string>, label: string): string {
  const value = headers[VERSION_HEADER] ?? "";
  expect(value, `${label}：响应没有换发 ${VERSION_HEADER}`).not.toBe("");
  return value;
}

// ── 用例 ─────────────────────────────────────────────────────────────

test("x-stardust-* 五根头：前端发／后端读／响应换发 —— 四根请求头逐字对 env，四格服务端语义可区分（superseded／等价例外／stale／identity）", async ({
  page,
  request,
}) => {
  // 夹具：一张文本卡（真 POST），随后页面载入（载入即领版本凭证 V0）。
  const nodeId = await seedTextNode(`seam-headers ${RUN_TAG}\n`, { x: 420, y: 320 });

  const initialGet = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && matchesEndpoint(response.url(), CANVAS_API_PATH),
    { timeout: REQUEST_TIMEOUT_MS },
  );
  await bootCanvas(page);
  const v0Response = await initialGet;
  expect(v0Response.status(), "GET /api/canvas 应回 200").toBe(200);
  const V0 = requireVersion(v0Response.headers(), "载入");
  await expect(nodeCard(page, nodeId)).toBeVisible({ timeout: UI_TIMEOUT_MS });

  // ── 第 1 发整份保存：四根请求头全抓 ────────────────────────────────
  const firstSave = nextApiCall(page, "POST", CANVAS_API_PATH);
  await dragNode(page, nodeId);
  const first = await firstSave;
  expect(first.response.status(), "第一发整份保存应回 201").toBe(201);

  const firstHeaders = await first.request.allHeaders();
  const revision1 = requireRevision(firstHeaders, "第一发保存");
  expect(firstHeaders[BASE_VERSION_HEADER], "base-version 应等于载入时领到的 V0").toBe(V0);
  expect(firstHeaders[INSTANCE_HEADER], "instance 头不在／值不等于 env").toBe(EXPECTED_INSTANCE);
  expect(firstHeaders[GENERATION_HEADER], "generation 头不在／值不等于 env").toBe(
    EXPECTED_GENERATION,
  );
  const firstBody = await responseJson(first.response);
  expect(firstBody.ok, "201 响应体应带 ok:true").toBe(true);
  const V1 = requireVersion(first.response.headers(), "第一发保存");
  expect(V1, "第一发保存应换发一张不同于 V0 的凭证").not.toBe(V0);

  const positionAfterFirst = nodePositionOnDisk(nodeId);
  expect(positionAfterFirst, "第一发保存后盘上没有该节点的位置").not.toBeNull();

  // ── 第 2 发：revision 严格递增 ＋ base-version 等于 V1 ＋ 201 ──────
  const secondSave = nextApiCall(page, "POST", CANVAS_API_PATH);
  await dragNode(page, nodeId);
  const second = await secondSave;
  expect(second.response.status(), "第二发整份保存应回 201").toBe(201);

  const secondHeaders = await second.request.allHeaders();
  const revision2 = requireRevision(secondHeaders, "第二发保存");
  expect(revision2, "写序号必须严格递增").toBeGreaterThan(revision1);
  expect(secondHeaders[BASE_VERSION_HEADER], "第二发的 base-version 应等于 V1").toBe(V1);
  expect(secondHeaders[INSTANCE_HEADER]).toBe(EXPECTED_INSTANCE);
  expect(secondHeaders[GENERATION_HEADER]).toBe(EXPECTED_GENERATION);
  const secondBody = await responseJson(second.response);
  expect(secondBody.ok, "201 响应体应带 ok:true").toBe(true);
  const V2 = requireVersion(second.response.headers(), "第二发保存");
  expect(V2, "第二发保存应换发一张不同于 V1 的凭证").not.toBe(V1);

  const secondPostData = second.request.postData();
  if (secondPostData === null || secondPostData === "") {
    throw new Error("第二发保存没有请求体：无法重放服务端语义三格");
  }
  const replayBody = asRecord(JSON.parse(secondPostData) as unknown, "第二发保存请求体");

  // 末跳（页面侧）：第二发之后盘上位置变了；没有错误横幅。
  await expect
    .poll(
      () => {
        const point = nodePositionOnDisk(nodeId);
        return point === null ? null : `${String(point.x)},${String(point.y)}`;
      },
      { timeout: UI_TIMEOUT_MS, message: "第二发保存后盘上位置没有更新" },
    )
    .not.toBe(
      positionAfterFirst === null
        ? null
        : `${String(positionAfterFirst.x)},${String(positionAfterFirst.y)}`,
    );
  await expect(page.locator('[data-testid="canvas-save-error"]')).toHaveCount(0);

  // ── 第 3 跳：真 HTTP 重放，四格服务端语义 ──────────────────────────
  // ★ 3b/3c/3d 各用一个**高于已落盘 revision2** 的新序号：用 revision2 会被序号
  //   栅栏先判 superseded（201），根本走不到版本/身份判定（首跑实测踩过）。
  const revisionForEquivalent = revision2 + 1;
  const revisionForStale = revision2 + 2;
  const revisionForMismatch = revision2 + 3;
  const bytesBeforeReplays = sha256File(CANVAS_JSON);
  const forgedVersion = "0".repeat(64);

  // 3a. 旧 revision ＋ 当前 base-version ⇒ superseded（序号栅栏生效、盘不写）
  const superseded = await request.post(`${GATEWAY_URL}${CANVAS_API_PATH}`, {
    headers: {
      "content-type": "application/json",
      [REVISION_HEADER]: String(revision1),
      [BASE_VERSION_HEADER]: V2,
      [INSTANCE_HEADER]: EXPECTED_INSTANCE,
      [GENERATION_HEADER]: EXPECTED_GENERATION,
    },
    data: replayBody,
  });
  expect(superseded.status(), "旧 revision 重放应被受理并回 superseded（201）").toBe(201);
  const supersededBody = asRecord((await superseded.json()) as unknown, "superseded 响应体");
  expect(supersededBody.ok).toBe(true);
  expect(supersededBody.superseded, "旧 revision 没被序号栅栏去重").toBe(true);
  expect(supersededBody.revision, "superseded 回执应带最新已落盘序号").toBe(revision2);

  // 3b. **等价内容** ＋ 更高 revision ＋ 伪造 base-version ⇒ 201 `{ok:true}` 且**不落盘**。
  // 这是 `service.py` 版本闸 ⑦′ 的「等价内容例外」：入站与盘上等价 ⇒ 无覆盖风险 ⇒
  // 不因凭证陈旧而拒；持久化层按 `skipped` 跳过写。正向钉住它，免得这条设计内行为
  // 只靠反向用例隐身（首跑就是因为没钉它、误把 201 当产品红）。
  const mtimeBeforeEquivalent = fileMtimeMs(CANVAS_JSON);
  const equivalent = await request.post(`${GATEWAY_URL}${CANVAS_API_PATH}`, {
    headers: {
      "content-type": "application/json",
      [REVISION_HEADER]: String(revisionForEquivalent),
      [BASE_VERSION_HEADER]: forgedVersion,
      [INSTANCE_HEADER]: EXPECTED_INSTANCE,
      [GENERATION_HEADER]: EXPECTED_GENERATION,
    },
    data: replayBody,
  });
  expect(
    equivalent.status(),
    "等价内容＋陈旧 base-version 应被放行（201，设计内的等价内容例外）",
  ).toBe(201);
  const equivalentBody = asRecord((await equivalent.json()) as unknown, "等价放行响应体");
  expect(equivalentBody.ok, "等价放行应回 ok:true").toBe(true);
  expect(
    equivalentBody.superseded,
    "等价内容那一发不该被序号栅栏去重（revision 已高于已落盘值）",
  ).toBeUndefined();
  expect(
    equivalent.headers()[VERSION_HEADER],
    "等价放行不换版本凭证",
  ).toBe(V2);
  expect(
    sha256File(CANVAS_JSON),
    "等价内容放行应跳过落盘（盘上字节不变）",
  ).toBe(bytesBeforeReplays);
  expect(
    fileMtimeMs(CANVAS_JSON),
    "等价内容放行应跳过落盘（mtime 不变）",
  ).toBe(mtimeBeforeEquivalent);

  // 3c. **改一处可落盘内容**（节点 position +1）＋ 更高 revision ＋ 伪造 base-version
  // ⇒ 409 stale（证明 base-version 头真被读到且真参与判定）。
  const shiftedBody = shiftNodePositionX(replayBody, nodeId, 1);
  const stale = await request.post(`${GATEWAY_URL}${CANVAS_API_PATH}`, {
    headers: {
      "content-type": "application/json",
      [REVISION_HEADER]: String(revisionForStale),
      [BASE_VERSION_HEADER]: forgedVersion,
      [INSTANCE_HEADER]: EXPECTED_INSTANCE,
      [GENERATION_HEADER]: EXPECTED_GENERATION,
    },
    data: shiftedBody,
  });
  expect(stale.status(), "改过内容的陈旧 base-version 应回 409").toBe(409);
  const staleBody = asRecord((await stale.json()) as unknown, "stale 响应体");
  expect(staleBody.code, "stale 那一支的码").toBe(STALE_VERSION_CODE);
  const staleMessage = String(staleBody.message ?? "");
  // 出网体（`http_errors.error_response` 的兜底 `{code,message}`）没有 reason 键：
  // 用**文案**区分 stale／missing 两支（两句话不同，见 `canvas/errors.py` 的
  // `_STALE_VERSION_MESSAGE`）。头名漂了会走 missing 那句，本断言当场红。
  expect(staleMessage, "不是 stale 那一句（头名可能没被读到）").toContain(
    "基础版本已过期",
  );
  expect(staleMessage, "落到了 missing_version 那一句（base-version 头没被读到）").not.toContain(
    "没有携带基础版本凭证",
  );

  // 3d. 更高 revision ＋ 正确 base-version ＋ 错误 instance ⇒ 409 身份不符
  const mismatch = await request.post(`${GATEWAY_URL}${CANVAS_API_PATH}`, {
    headers: {
      "content-type": "application/json",
      [REVISION_HEADER]: String(revisionForMismatch),
      [BASE_VERSION_HEADER]: V2,
      [INSTANCE_HEADER]: `seam-wrong-instance-${RUN_TAG}`,
      [GENERATION_HEADER]: EXPECTED_GENERATION,
    },
    data: replayBody,
  });
  expect(
    mismatch.status(),
    "错误 instance 应回 409（若回 428，说明 instance 头没被后端读到）",
  ).toBe(409);
  const mismatchBody = asRecord((await mismatch.json()) as unknown, "identity 响应体");
  expect(mismatchBody.code, "身份不符那一支的码").toBe(IDENTITY_MISMATCH_CODE);

  // 两格拒绝都不落盘；3b 的等价放行也是 skipped ⇒ 盘上字节与重放前逐字相同。
  expect(sha256File(CANVAS_JSON), "拒绝/跳过路径不应改写 canvas.json").toBe(bytesBeforeReplays);
});
