/**
 * P-15 四个危险操作的**活确认**真机走查（2026-10-18，e1 派单 B）
 *
 * 四个框（`04caa781` 加）：
 * 1. `asset-center-attachment-remove` → 确认 `asset-center-attachment-remove-confirm`
 * 2. `asset-center-batch-delete` → 确认 `asset-center-batch-delete-confirm`
 * 3. `canvas.tag-manager-keyword-indicator` → 确认 `canvas.tag-manager-delete-confirm`
 * 4. `canvas.node-tag-remove` → 确认 `canvas.node-tag-remove-confirm`
 *
 * 每个框都走「弹出 → 取消（无副作用）→ 再弹出 → 确认（操作发生）」：
 * - 取消的"无副作用"判据＝**零请求**（PATCH/DELETE 计数 0）＋目标对象仍在屏上；
 * - 确认的判据＝真请求 200 ＋ 目标对象消失/数量变化。
 *
 * ## 真环境
 * - 前端走真 vite；请求经 `/canvas-api` 代理到真 `server.entry.main`；fixture 全部走
 *   产品公开路由（`POST /api/asset-center/entities`、`POST /api/canvas/text-node`、
 *   `POST /api/canvas/tags`、`PATCH /api/assets/tags/mutations/batch`）。
 * - 截图逐框落 `<E2E_ISOLATION_ROOT>/evidence/p15/`。
 *
 * ## 环境（runner 侧必须给）
 * - `E2E_BASE_URL` / `E2E_GATEWAY_URL` / `E2E_CANVAS_JSON` / `E2E_ISOLATION_ROOT`
 * - 资产中心数据根＝`E2E_DATA_DIR`（缺省 `<隔离根>/data`，与网关 `STARDUST_DATA_DIR` 同根）
 */

import { expect, test, type Locator, type Page } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { requireEnvOrSkip } from "../helpers/envGate";

test.setTimeout(180_000);

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 P-15 确认对话框走查的栈");
}

const GATEWAY_BASE = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const DATA_ROOT = ((process.env.E2E_DATA_DIR ?? "").trim() !== ""
  ? (process.env.E2E_DATA_DIR ?? "").trim()
  : path.join(ISOLATION_ROOT, "data"));
const ASSET_CENTER_ROOT = path.join(DATA_ROOT, ".asset-center");
const EVIDENCE_DIR = path.join(ISOLATION_ROOT, "evidence", "p15");

const CANVAS_VERSION_HEADER = "x-stardust-canvas-version";
const CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version";
const COLOR_RED = "color:red";

const RUN_TOKEN = crypto.randomUUID().slice(0, 8);

interface AttachmentRow {
  id: string;
  blobPath: string;
  originalFilename: string;
}

interface AssetEntity {
  id: string;
  name: string;
}

interface NodeFixture {
  nodeId: string;
  assetId: string;
}

interface CanvasDocLike {
  version?: number;
  mode?: string;
  nodes: { id?: string; assetId?: string; data?: Record<string, unknown>; [key: string]: unknown }[];
  edges: unknown[];
  [key: string]: unknown;
}

async function gatewayJson(
  pathname: string,
  init: RequestInit = { method: "GET" },
): Promise<{ response: globalThis.Response; text: string; json: unknown }> {
  const response = await fetch(`${GATEWAY_BASE}${pathname}`, init);
  const text = await response.text();
  let json: unknown = null;
  try {
    json = text === "" ? null : (JSON.parse(text) as unknown);
  } catch {
    json = null;
  }
  return { response, text, json };
}

function assertInsideIsolationRoot(target: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT);
  const resolved = path.resolve(target);
  const relative = path.relative(root, resolved);
  const inside =
    relative !== "" && !relative.startsWith(`..${path.sep}`) && relative !== ".." && !path.isAbsolute(relative);
  if (!inside) {
    throw new Error(`${label} 不在隔离根下：${resolved}（隔离根=${root}）`);
  }
}

function screenshotPath(name: string): string {
  const target = path.join(EVIDENCE_DIR, `${RUN_TOKEN}-${name}.png`);
  assertInsideIsolationRoot(target, "截图");
  return target;
}

async function shot(page: Page, name: string): Promise<string> {
  const target = screenshotPath(name);
  // `animations: "disabled"`：Radix fade-in 未结束就拍会拍到半透明帧（e1 复核退回）；
  // 该选项会把动画/过渡快进到终态再截。
  await page.screenshot({ path: target, animations: "disabled" });
  return target;
}

/** 沿祖先链取最大的显式 z-index（Radix content 自身的 z，或外层浮坞的 z）。 */
async function effectiveZIndex(locator: Locator): Promise<number> {
  return locator.evaluate((element) => {
    let node: Element | null = element;
    let max = Number.NEGATIVE_INFINITY;
    while (node !== null) {
      const value = getComputedStyle(node).zIndex;
      if (value !== "auto" && value !== "") {
        const parsed = Number(value);
        if (Number.isFinite(parsed)) max = Math.max(max, parsed);
      }
      node = node.parentElement;
    }
    return Number.isFinite(max) ? max : 0;
  });
}

/**
 * 确认框可读性/层级判据（e1 2026-10-18 复核退回的遮挡问题）：
 * - 对话框**计算 z-index 必须高于背后的面板/浮坞**（P-48：标签管理器 z-57 vs
 *   Radix 对话框 z-50；点击能过是因为面板 `pointer-events:none`，`toBeVisible`
 *   不查遮挡）；
 * - 框面应有标题与描述（`h1/h2/h3` 与 `p` 均非空）；
 * - 确认钮在视口内。
 */
async function assertDialogShell(
  confirm: Locator,
  competitor: Locator,
  label: string,
): Promise<void> {
  await expect(confirm).toBeVisible();
  const surface = confirm.locator('xpath=ancestor::*[@data-slot="dialog-content"][1]');
  await expect(surface, `${label}：确认钮应在 dialog-content 内`).toHaveCount(1);
  expect(await surface.locator("h1,h2,h3").count(), `${label}：缺标题`).toBeGreaterThan(0);
  expect(await surface.locator("p").count(), `${label}：缺描述`).toBeGreaterThan(0);
  const text = (await surface.innerText()).trim();
  expect(text, `${label}：确认框文本为空`).not.toBe("");
  const dialogZ = await effectiveZIndex(surface);
  const competitorZ = await effectiveZIndex(competitor);
  expect(
    dialogZ,
    `${label}：对话框 z-index(${dialogZ}) 应高于后台面板(${competitorZ})——否则视觉被遮挡`,
  ).toBeGreaterThan(competitorZ);
  await expect(confirm).toBeInViewport();
}

// ── 真 HTTP fixture 面 ───────────────────────────────────────────────────

function writeBlobFixture(filename: string): { blobPath: string; byteSize: number; absPath: string } {
  const attachmentId = crypto.randomUUID();
  const extension = path.extname(filename);
  const blobPath = `attachments/${attachmentId}${extension}`;
  const absPath = path.join(ASSET_CENTER_ROOT, ...blobPath.split("/"));
  fs.mkdirSync(path.dirname(absPath), { recursive: true });
  const bytes = Buffer.from(`P15 ${RUN_TOKEN} ${attachmentId}`, "utf8");
  fs.writeFileSync(absPath, bytes);
  return { blobPath, byteSize: bytes.length, absPath };
}

async function createEntity(input: {
  type: string;
  name: string;
  description?: string;
  attachments?: { blobPath: string; kind: string; originalFilename: string; byteSize: number }[];
}): Promise<AssetEntity> {
  const { response, text, json } = await gatewayJson("/api/asset-center/entities", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  expect(response.status, `POST entities 失败：${text}`).toBe(201);
  const entity = (json as { entity?: AssetEntity } | null)?.entity;
  if (!entity || typeof entity.id !== "string") throw new Error(`POST entities 回体缺 entity：${text}`);
  return entity;
}

async function getEntityAttachments(entityId: string): Promise<AttachmentRow[]> {
  const { response, text, json } = await gatewayJson(
    `/api/asset-center/entities/${encodeURIComponent(entityId)}?fields=canvas`,
  );
  expect(response.status, `GET entity canvas 失败：${text}`).toBe(200);
  return ((json as { entity?: { attachments?: AttachmentRow[] } } | null)?.entity?.attachments ?? []);
}

async function createKeywordTag(name: string): Promise<string> {
  const registry = await gatewayJson("/api/canvas/tag-registry");
  expect(registry.response.status).toBe(200);
  const revision = (registry.json as { registry?: { revision?: number } } | null)?.registry?.revision;
  if (typeof revision !== "number") throw new Error("tag-registry 回体缺 revision");
  const { response, text, json } = await gatewayJson("/api/canvas/tags", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ name, kind: "keyword", revision }),
  });
  expect(response.status, `POST tags 失败：${text}`).toBe(201);
  const tagId = (json as { tag?: { id?: unknown } } | null)?.tag?.id;
  if (typeof tagId !== "string" || tagId === "") throw new Error(`POST tags 回体缺 tag.id：${text}`);
  return tagId;
}

async function createTextNode(label: string): Promise<NodeFixture> {
  const { response, text, json } = await gatewayJson("/api/canvas/text-node", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content: `p15 ${label} ${RUN_TOKEN}`, name: `p15-${label}-${RUN_TOKEN}` }),
  });
  expect(response.status, `POST text-node 失败：${text}`).toBe(201);
  const payload = json as { nodeId?: unknown; assetId?: unknown } | null;
  if (typeof payload?.nodeId !== "string" || typeof payload?.assetId !== "string") {
    throw new Error(`text-node 回体缺 nodeId/assetId：${text}`);
  }
  return { nodeId: payload.nodeId, assetId: payload.assetId };
}

async function assignTag(assetId: string, tagId: string): Promise<void> {
  const { response, text } = await gatewayJson("/api/assets/tags/mutations/batch", {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ assetIds: [assetId], tagId, operation: "assign" }),
  });
  expect(response.status, `PATCH tags mutations 失败：${text}`).toBe(200);
}

async function seedNodeTagIds(nodeId: string, tagIds: readonly string[]): Promise<void> {
  const read = await fetch(`${GATEWAY_BASE}/api/canvas`);
  expect(read.status).toBe(200);
  const version = read.headers.get(CANVAS_VERSION_HEADER) ?? "";
  expect(version, "GET canvas 缺版本凭证").not.toBe("");
  const canvas = (await read.json()) as CanvasDocLike;
  const node = canvas.nodes.find((candidate) => candidate.id === nodeId);
  if (!node) throw new Error(`画布上找不到节点 ${nodeId}`);
  node.data = { ...(node.data ?? {}), tagIds: [...tagIds] };
  const save = await fetch(`${GATEWAY_BASE}/api/canvas`, {
    method: "POST",
    headers: { "content-type": "application/json", [CANVAS_BASE_VERSION_HEADER]: version },
    body: JSON.stringify(canvas),
  });
  expect(save.status, `POST canvas（fixture）失败：${await save.text()}`).toBe(201);
}

// ── 页面小件 ─────────────────────────────────────────────────────────────

async function bootAssets(page: Page): Promise<void> {
  const firstList = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      new URL(response.url()).pathname.endsWith("/api/asset-center/entities"),
  );
  await page.goto("/#/assets");
  await page.getByTestId("asset-center-panel").waitFor();
  await firstList;
  await expect(page.getByText("主体加载中…", { exact: true })).toHaveCount(0);
}

function entityCard(page: Page, entityId: string): Locator {
  return page.locator(
    `[data-action-ui-id="asset-center-entity-card"][data-entity-id="${entityId}"]`,
  );
}

function attachmentRow(page: Page, attachmentId: string): Locator {
  return page.locator(
    `[data-action-ui-id="asset-center-attachment-row"][data-attachment-id="${attachmentId}"]`,
  );
}

async function openEntityEditor(page: Page, entityId: string): Promise<void> {
  await entityCard(page, entityId).click();
  await expect(page.getByTestId("asset-center-dialog-title")).toHaveText("修改主体");
  await expect(page.getByTestId("asset-center-attachments")).toBeVisible();
}

async function bootCanvas(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  await expect(page.locator('[data-action-ui-id="global-search.trigger"]')).toBeVisible();
}

async function selectNode(page: Page, nodeId: string): Promise<Locator> {
  const node = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(node).toBeVisible();
  await node.click({ position: { x: 12, y: 10 } });
  return node;
}

async function openTagManager(page: Page): Promise<Locator> {
  await page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]').click();
  await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();
  const panel = page.locator('[data-action-ui-id="canvas.tag-manager"]');
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-loaded", "true");
  await expect
    .poll(() => page.evaluate(() => document.activeElement?.getAttribute("data-action-ui-id") ?? ""), {
      timeout: 5_000,
    })
    .toBe("canvas.tool-dock-trigger");
  return panel;
}

/** 数某类请求（取消后"零请求"的反证）。 */
function countRequests(page: Page, predicate: (request: import("@playwright/test").Request) => boolean): () => number {
  let count = 0;
  page.on("request", (request) => {
    if (predicate(request)) count += 1;
  });
  return () => count;
}

function pathnameOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return "";
  }
}

/** 取消/确认之间留的观察窗（本地无网请求，300ms 足够让任何意外异步发起暴露）。 */
const CANCEL_OBSERVE_MS = 300;

// ═════════════════════════════════════════════════════════════════════════

test.beforeAll(() => {
  fs.mkdirSync(EVIDENCE_DIR, { recursive: true });
});

test("P-15 框①：移除附件 —— 弹出→取消零 PATCH→再弹→确认 PATCH 200、行消失", async ({ page }) => {
  const filename = `p15-att-${RUN_TOKEN}.png`;
  const blob = writeBlobFixture(filename);
  const entity = await createEntity({
    type: "character",
    name: `P15-att-${RUN_TOKEN}`,
    description: "P-15 附件确认",
    attachments: [
      { blobPath: blob.blobPath, kind: "image", originalFilename: filename, byteSize: blob.byteSize },
    ],
  });
  const attachments = await getEntityAttachments(entity.id);
  expect(attachments).toHaveLength(1);
  const attachmentId = attachments[0].id;

  await bootAssets(page);
  await openEntityEditor(page, entity.id);
  const row = attachmentRow(page, attachmentId);
  await expect(row).toBeVisible();

  const patches = countRequests(
    page,
    (request) =>
      request.method() === "PATCH" && pathnameOf(request.url()).endsWith(`/entities/${entity.id}`),
  );

  // 弹出 → 取消：零副作用。
  await row.getByTestId("asset-center-attachment-remove").click();
  const confirm = page.getByTestId("asset-center-attachment-remove-confirm");
  await assertDialogShell(confirm, page.getByTestId("asset-center-panel"), "框①附件移除");
  const firstShot = await shot(page, "1-attachment-dialog");
  await page.getByTestId("asset-center-attachment-remove-cancel").click();
  await expect(confirm).toHaveCount(0);
  await page.waitForTimeout(CANCEL_OBSERVE_MS);
  expect(patches(), "取消后不应发出 PATCH").toBe(0);
  await expect(row).toBeVisible();

  // 再弹 → 确认：PATCH 200、行消失。
  await row.getByTestId("asset-center-attachment-remove").click();
  await assertDialogShell(confirm, page.getByTestId("asset-center-panel"), "框①附件移除（确认前）");
  const secondShot = await shot(page, "1-attachment-confirm-dialog");
  const patchResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      pathnameOf(response.url()).endsWith(`/entities/${entity.id}`),
  );
  await confirm.click();
  const patched = await patchResponse;
  expect(patched.status(), "确认后 PATCH 应 200").toBe(200);
  expect(patches()).toBe(1);
  await expect(row).toHaveCount(0);

  console.log(`[P15] attachment shots=${firstShot};${secondShot} patches=${patches()}`);
});

test("P-15 框②：批量删除 —— 弹出→取消零 DELETE→再弹→确认两条 DELETE 200、卡消失", async ({
  page,
}) => {
  const first = await createEntity({ type: "character", name: `P15-batch-A-${RUN_TOKEN}` });
  const second = await createEntity({ type: "scene", name: `P15-batch-B-${RUN_TOKEN}` });

  await bootAssets(page);
  await entityCard(page, first.id)
    .locator('[data-action-ui-id="asset-center-entity-card.select"]')
    .click();
  await entityCard(page, second.id)
    .locator('[data-action-ui-id="asset-center-entity-card.select"]')
    .click();
  await expect(page.getByTestId("asset-center-batch-action-bar")).toContainText("已选择 2 项");

  const deletes = countRequests(
    page,
    (request) => request.method() === "DELETE" && pathnameOf(request.url()).includes("/entities/"),
  );

  await page.getByTestId("asset-center-batch-delete").click();
  const confirm = page.getByTestId("asset-center-batch-delete-confirm");
  await assertDialogShell(confirm, page.getByTestId("asset-center-panel"), "框②批量删除");
  const firstShot = await shot(page, "2-batch-dialog");
  await page.getByTestId("asset-center-batch-delete-cancel").click();
  await expect(confirm).toHaveCount(0);
  await page.waitForTimeout(CANCEL_OBSERVE_MS);
  expect(deletes(), "取消后不应发出 DELETE").toBe(0);
  await expect(entityCard(page, first.id)).toBeVisible();
  await expect(entityCard(page, second.id)).toBeVisible();

  await page.getByTestId("asset-center-batch-delete").click();
  await assertDialogShell(confirm, page.getByTestId("asset-center-panel"), "框②批量删除（确认前）");
  const secondShot = await shot(page, "2-batch-confirm-dialog");
  // 两条 DELETE 是串行发的；按实体 id 各等一条回执（只数请求会早于第二条回执）。
  const firstDelete = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      pathnameOf(response.url()).includes(encodeURIComponent(first.id)),
  );
  const secondDelete = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      pathnameOf(response.url()).includes(encodeURIComponent(second.id)),
  );
  await confirm.click();
  const [firstResponse, secondResponse] = await Promise.all([firstDelete, secondDelete]);
  expect(firstResponse.status(), "第一条 DELETE 应 200").toBe(200);
  expect(secondResponse.status(), "第二条 DELETE 应 200").toBe(200);
  await expect.poll(() => deletes(), { timeout: 15_000 }).toBe(2);
  await expect(entityCard(page, first.id)).toHaveCount(0, { timeout: 15_000 });
  await expect(entityCard(page, second.id)).toHaveCount(0);

  console.log(`[P15] batch shots=${firstShot};${secondShot} deletes=${deletes()}`);
});

test("P-15 框③：删关键词标签 —— 弹出→取消零 DELETE→再弹→确认 DELETE 200、行消失", async ({
  page,
}) => {
  // 标签名上限 12 字符（`CANVAS_TAG_NAME_TOO_LONG`）：p15 + 6 位唯一串。
  const tagName = `p15${RUN_TOKEN.slice(0, 6)}`;
  const tagId = await createKeywordTag(tagName);

  await bootCanvas(page);
  const panel = await openTagManager(page);
  const row = panel.locator(`[data-action-ui-id="canvas.tag-manager-row"][data-tag-id="${tagId}"]`);
  await expect(row).toBeVisible();

  const deletes = countRequests(
    page,
    (request) =>
      request.method() === "DELETE" &&
      pathnameOf(request.url()).endsWith(`/api/canvas/tags/${encodeURIComponent(tagId)}`),
  );

  await row.locator('[data-action-ui-id="canvas.tag-manager-keyword-indicator"]').click();
  const confirm = page.getByTestId("canvas.tag-manager-delete-confirm");
  await assertDialogShell(
    confirm,
    page.locator('[data-action-ui-id="canvas.tag-manager"]'),
    "框③删关键词标签",
  );
  const firstShot = await shot(page, "3-tag-manager-dialog");
  await page.getByTestId("canvas.tag-manager-delete-cancel").click();
  await expect(confirm).toHaveCount(0);
  await page.waitForTimeout(CANCEL_OBSERVE_MS);
  expect(deletes(), "取消后不应发出 DELETE").toBe(0);
  await expect(row).toBeVisible();

  await row.locator('[data-action-ui-id="canvas.tag-manager-keyword-indicator"]').click();
  await assertDialogShell(
    confirm,
    page.locator('[data-action-ui-id="canvas.tag-manager"]'),
    "框③删关键词标签（确认前）",
  );
  const secondShot = await shot(page, "3-tag-manager-confirm-dialog");
  const deleteResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "DELETE" &&
      pathnameOf(response.url()).endsWith(`/api/canvas/tags/${encodeURIComponent(tagId)}`),
  );
  await confirm.click();
  const deleted = await deleteResponse;
  expect(deleted.status(), "确认后 DELETE 应 200").toBe(200);
  await expect(row).toHaveCount(0, { timeout: 15_000 });

  console.log(`[P15] tag-manager shots=${firstShot};${secondShot} deletes=${deletes()}`);
});

test("P-15 框④：摘节点标签 —— 弹出→取消零 PATCH→再弹→确认 PATCH 200、胶囊消失", async ({
  page,
}) => {
  const fixture = await createTextNode("remove");
  await assignTag(fixture.assetId, COLOR_RED);
  await seedNodeTagIds(fixture.nodeId, [COLOR_RED]);

  await bootCanvas(page);
  const node = await selectNode(page, fixture.nodeId);
  const pill = node.locator(
    `[data-action-ui-id="canvas.node-tag-label"][data-tag-id="${COLOR_RED}"]`,
  );
  await expect(pill).toBeVisible();
  await pill.hover();
  const removeButton = pill.locator('[data-action-ui-id="canvas.node-tag-remove"]');
  await expect(removeButton).toBeVisible();

  const patches = countRequests(
    page,
    (request) =>
      request.method() === "PATCH" && pathnameOf(request.url()).includes("/api/assets/tags/"),
  );

  await removeButton.click();
  const confirm = page.getByTestId("canvas.node-tag-remove-confirm");
  await assertDialogShell(
    confirm,
    page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]'),
    "框④摘节点标签",
  );
  const firstShot = await shot(page, "4-node-tag-dialog");
  await page.getByTestId("canvas.node-tag-remove-cancel").click();
  await expect(confirm).toHaveCount(0);
  await page.waitForTimeout(CANCEL_OBSERVE_MS);
  expect(patches(), "取消后不应发出标签 PATCH").toBe(0);
  await expect(pill).toBeVisible();

  // 取消后弹层收起、焦点离开胶囊 ⇒ 叉钮回到 hidden；再点前必须重新 hover。
  await pill.hover();
  await removeButton.click();
  await assertDialogShell(
    confirm,
    page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]'),
    "框④摘节点标签（确认前）",
  );
  const secondShot = await shot(page, "4-node-tag-confirm-dialog");
  const mutationResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      pathnameOf(response.url()).includes("/api/assets/tags/"),
  );
  await confirm.click();
  const mutated = await mutationResponse;
  expect(mutated.status(), "确认后标签 PATCH 应 200").toBe(200);
  await expect.poll(() => patches(), { timeout: 15_000 }).toBe(1);
  await expect(pill).toHaveCount(0, { timeout: 15_000 });

  console.log(`[P15] node-tag shots=${firstShot};${secondShot} patches=${patches()}`);
});
