/**
 * 批次 12 控件 e2e（A 栈）：跑组落盘闸、两个入口的 409 拦截、P-328 提示栈、own-card 横幅。
 *
 * 依据：`W4-B12-CONTROL-RECEIPT.md` 的 A5/A6/A7/A9/B5 与
 * `W4-B13-CONTROL-TEST-DISPATCH-SPEC.md` §1.1（5 例）。
 *
 * ## @fake 注入点（除下列外全部走真网关）
 * 1. `POST /api/canvas/execute-group` → 固定 `started`；`GET …/status` 第一发 `running`、
 *    第二发 `succeeded`（#1/#4）。
 * 2. `POST /api/canvas` → 409 `{code:"CANVAS_STALE_VERSION_REJECTED"}`（#2/#3/#4）。
 * 3. `GET /api/canvas` → 500 读断窗口（#5 建卡后那一拉）。
 * ★ #5 的最终 409 是**真服务器**大删闸（`CANVAS_DESTRUCTIVE_SAVE_REJECTED`），不注入；
 *   正常网络下建卡后 +3ms 的第二次 GET 会换发凭证，不出现 own-card 横幅（B12 O1）。
 *
 * ## 负向可红点（给 e1 下刀；写者不跑刀）
 * - #1 请求序：把 `CanvasView.runPickedGroup` 里的 `confirmCanvasDurableForRun()` 改成
 *   直接 resolve ⇒ 先 execute 后落盘，`saveIndex < getIndex < executeIndex` 红。
 * - #2/#3 execute=0：把跑组闸的 `failurePolicy` 从 `"throw"` 改回 `"report-unchanged"`
 *   ⇒ 保存 409 仍发 execute，`calls.execute === 0` 红。
 * - #4 提示栈：把 `canvas-run-group-notice` 搬出 `flex flex-col` 容器（或给它加
 *   `absolute`）⇒ 上下间距/中心点命中断言红。
 * - #5 own-card：把 `useCanvasDocument.noteCardCreated()` 改 no-op ⇒
 *   `data-conflict-context` 变 `other-writer`，专属文案断言红。
 *
 * ## 产品观察（不写成失败判据、不迁就改测；交 design/f4）
 * - O1 层叠：组贴画布顶部时，画布级冲突横幅会盖住组卡 `bottom-full` 提示条中心。
 *   本件在判命中前把组下移 240px（调整前置布局），该遮挡本身不判红。
 * - O2 可达性：选中子卡时，子卡浮动「编辑文本」条会盖住组卡「跑这一组」按钮的一部分。
 *   本件在点组卡跑之前先清选区，该遮挡本身不判红。
 *
 * 环境：`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`／`E2E_ISOLATION_ROOT`。
 * 缺一即整文件 skip（`envGate`），不猜数据根。
 */
import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

import { requireEnvOrSkip } from "../helpers/envGate";
import {
  ensureBaselineCanvas,
  ensureImageAsset,
  readNodePosition,
  type BaselineNode,
} from "../helpers/b13CanvasFixture";
import {
  bootWorkspaceWithBaseline,
  centerHitsSelf,
  collectPageErrors,
  createGroupFromBaseline,
  dragGroup,
  dragNodeBy,
  installGroupMock,
  installStale409,
  isFullCanvasPost,
  pathnameOf,
  selectBaselineTwo,
  type RequestEntry,
} from "../helpers/b13StackKit";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "本件要真 Vite 栈").replace(/\/+$/, "");
const GATEWAY_BASE = requireEnvOrSkip("E2E_GATEWAY_URL", "本件要真网关").replace(/\/+$/, "");
const CANVAS_JSON = requireEnvOrSkip("E2E_CANVAS_JSON", "本件要隔离工作区的 canvas.json");
const ISOLATION_ROOT = requireEnvOrSkip("E2E_ISOLATION_ROOT", "本件只许写隔离根");

/** 两张基线文本卡（名字固定：夹具跨跑幂等）。 */
const BASELINE_NAMES = ["b13-gate-one.md", "b13-gate-two.md"] as const;
/** own-card 用例的图片资产（真上传入册）。 */
const IMAGE_ASSET_NAME = "b13-gate-img.png";
/** 1×1 透明 PNG（合法图片；与既有 e2e 同一枚底）。 */
const PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";

/** 跑组前落盘闸的逐字文案（`CanvasView.runPickedGroup` / `GroupNode` 同源）。 */
const RUN_GATE_FAILURE_COPY = "还没能确认画布已落盘——稍后重试一次。";
/** 组卡两态逐字文案（`GroupNode.describeProgress` / `describeResult`）。 */
const GROUP_RUNNING_COPY = "跑着呢 —— 共 2 个节点 / 1 层。";
const GROUP_DONE_COPY = "执行完成：2 个节点成功。产物落画布以画布更新为准。";
/** own-card 横幅逐字（P-124／P-440，`CanvasView.tsx` 的 `causedByOwnCardCreate` 支）。 */
const OWN_CARD_COPY =
  "已建卡：画布已被这次建卡更新过（不是别的写入者）。重新加载可对齐最新画布，未保存的修改将丢失。";

test.describe.configure({ mode: "serial" });
test.setTimeout(180_000);

async function baseline(): Promise<BaselineNode[]> {
  return ensureBaselineCanvas({
    gatewayBase: GATEWAY_BASE,
    canvasJson: CANVAS_JSON,
    names: BASELINE_NAMES,
  });
}

test.beforeAll(async ({ request }) => {
  const root = path.resolve(ISOLATION_ROOT);
  const canvasPath = path.resolve(CANVAS_JSON);
  const relative = path.relative(root, canvasPath);
  if (
    relative === "" ||
    relative === ".." ||
    relative.startsWith(`..${path.sep}`) ||
    path.isAbsolute(relative)
  ) {
    throw new Error(
      `E2E_CANVAS_JSON 不在隔离根下：${canvasPath}（隔离根 ${root}）——拒绝写真实工作区`,
    );
  }
  fs.mkdirSync(path.dirname(canvasPath), { recursive: true });
  await ensureImageAsset(request, GATEWAY_BASE, IMAGE_ASSET_NAME, PNG_BASE64);
});

// ── #1 组卡跑组：先落盘再 execute ─────────────────────────────────────────

test("@b13 @real @fake 组卡跑组：请求序 save→GET→execute；running/done 文案逐字；组位置落盘不回落", async ({
  page,
}) => {
  const requests: RequestEntry[] = [];
  page.on("request", (request) => {
    requests.push({ method: request.method(), path: pathnameOf(request.url()), at: Date.now() });
  });
  const errors = collectPageErrors(page);
  const calls = await installGroupMock(page);
  const seeded = await baseline();
  await bootWorkspaceWithBaseline(page, BASE_URL, seeded);

  const groupId = await createGroupFromBaseline(page, seeded, CANVAS_JSON);
  const before = readNodePosition(CANVAS_JSON, groupId);
  expect(before, "组节点应有 workflow 坐标").not.toBeNull();

  // 序的观测起点放在**建组落盘之后**：只数这一拖动＋跑组发出去的请求。
  const startedAt = Date.now();
  const saveAfterDrag = page.waitForResponse(isFullCanvasPost, { timeout: 20_000 });
  await dragGroup(page, 24, 16);
  await page.locator('[data-testid="group-run-button"]').first().click();

  const notice = page.locator('[data-testid="group-run-notice"]').first();
  await expect(notice, "组卡在跑时应出 running 提示").toHaveAttribute(
    "data-run-status",
    "running",
    { timeout: 15_000 },
  );
  await expect(notice).toHaveText(GROUP_RUNNING_COPY);
  expect((await saveAfterDrag).ok(), "跑组前的整份保存应被真网关受理").toBe(true);

  await expect(notice).toHaveAttribute("data-run-status", "done", { timeout: 20_000 });
  await expect(notice).toHaveText(GROUP_DONE_COPY);
  expect(calls.execute, "execute-group 应恰发 1 次").toBe(1);

  const sequence = requests
    .filter((entry) => entry.at >= startedAt)
    .map((entry) => `${entry.method} ${entry.path}`)
    .filter(
      (line) =>
        line === "POST /api/canvas" ||
        line === "GET /api/canvas" ||
        line === "POST /api/canvas/execute-group",
    );
  const saveIndex = sequence.indexOf("POST /api/canvas");
  const getIndex = sequence.findIndex(
    (line, index) => index > saveIndex && line === "GET /api/canvas",
  );
  const executeIndex = sequence.indexOf("POST /api/canvas/execute-group");
  expect(saveIndex, `请求序缺整份保存：${sequence.join(" → ")}`).toBeGreaterThanOrEqual(0);
  expect(getIndex, `保存后没有 GET 对齐：${sequence.join(" → ")}`).toBeGreaterThan(saveIndex);
  expect(executeIndex, `execute 必须在落盘确认之后：${sequence.join(" → ")}`).toBeGreaterThan(
    getIndex,
  );

  const afterDrag = readNodePosition(CANVAS_JSON, groupId);
  expect(afterDrag, "拖动后组位置应已落盘").not.toBeNull();
  expect(afterDrag).not.toEqual(before);
  expect(readNodePosition(CANVAS_JSON, groupId), "跑完后盘上位置不许被回落").toEqual(afterDrag);
  expect(errors).toEqual([]);
});

// ── #2 工具条入口：409 不发 execute ─────────────────────────────────────

test("@b13 @fake 保存 409（陈旧凭证）→ 工具条入口不发 execute，失败句逐字，冲突横幅在场", async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  const calls = await installGroupMock(page);
  const seeded = await baseline();
  await bootWorkspaceWithBaseline(page, BASE_URL, seeded);
  // ★ 先让建组真落盘（2c 的 S2 同序）：409 桩装早了会把建组那一发也拒掉，
  //   后半段的「拖动产生待落盘」现场就造不出来。
  await createGroupFromBaseline(page, seeded, CANVAS_JSON);
  await installStale409(page);

  const saveAfterDrag = page.waitForResponse(isFullCanvasPost, { timeout: 20_000 });
  await dragGroup(page, 25, 15);
  expect((await saveAfterDrag).status(), "注入的整份保存应回 409").toBe(409);

  const banner = page.locator('[data-testid="canvas-save-error"]');
  await expect(banner, "冲突横幅应上屏").toBeVisible({ timeout: 20_000 });
  await expect(banner).toHaveAttribute("data-conflict-context", "other-writer");

  await selectBaselineTwo(page, seeded);
  const runButton = page.locator('[data-action-ui-id="canvas.execute-group-button"]');
  await expect(runButton).toBeVisible();
  await expect(runButton, "有未落盘改动时跑组钮仍可点（点了由闸拦）").toBeEnabled();
  await runButton.click();

  const notice = page.locator('[data-testid="canvas-run-group-notice"]');
  await expect(notice, "跑组闸失败提示应上屏").toHaveAttribute("data-run-status", "failed", {
    timeout: 20_000,
  });
  await expect(notice).toHaveText(RUN_GATE_FAILURE_COPY);
  expect(calls.execute, "保存没确认时 execute-group 一次都不许发").toBe(0);
  await expect(banner).toBeVisible();
  expect(errors).toEqual([]);
});

// ── #3 组卡入口：同一 409 同样不发 execute ───────────────────────────────

test("@b13 @fake 保存 409（陈旧凭证）→ 组卡入口不发 execute，组卡提示条逐字", async ({ page }) => {
  const errors = collectPageErrors(page);
  const calls = await installGroupMock(page);
  const seeded = await baseline();
  await bootWorkspaceWithBaseline(page, BASE_URL, seeded);
  await createGroupFromBaseline(page, seeded, CANVAS_JSON);
  await installStale409(page);

  const saveAfterDrag = page.waitForResponse(isFullCanvasPost, { timeout: 20_000 });
  await dragGroup(page, 25, 15);
  expect((await saveAfterDrag).status()).toBe(409);
  const banner = page.locator('[data-testid="canvas-save-error"]');
  await expect(banner).toBeVisible({ timeout: 20_000 });

  await page.locator('[data-testid="group-run-button"]').first().click();
  const notice = page.locator('[data-testid="group-run-notice"]').first();
  await expect(notice).toHaveAttribute("data-run-status", "failed", { timeout: 20_000 });
  await expect(notice).toHaveText(RUN_GATE_FAILURE_COPY);
  expect(calls.execute, "组卡入口同样一次都不许发 execute-group").toBe(0);
  await expect(banner).toBeVisible();
  expect(errors).toEqual([]);
});

// ── #4 P-328 提示栈：同屏、不重叠、各自命中自己 ───────────────────────────

test("@b13 @real @fake 提示栈同屏与命中（P-328）：冲突横幅＋跑组失败提示不重叠，组卡提示中心命中自己", async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await installGroupMock(page);
  const seeded = await baseline();
  await bootWorkspaceWithBaseline(page, BASE_URL, seeded);
  await createGroupFromBaseline(page, seeded, CANVAS_JSON);
  await installStale409(page);

  await dragGroup(page, 25, 15);
  const banner = page.locator('[data-testid="canvas-save-error"]');
  await expect(banner).toBeVisible({ timeout: 20_000 });

  await selectBaselineTwo(page, seeded);
  await page.locator('[data-action-ui-id="canvas.execute-group-button"]').click();
  const toolbarNotice = page.locator('[data-testid="canvas-run-group-notice"]');
  await expect(toolbarNotice).toHaveAttribute("data-run-status", "failed", { timeout: 20_000 });

  const bannerBox = await banner.boundingBox();
  const noticeBox = await toolbarNotice.boundingBox();
  expect(bannerBox, "冲突横幅应有包围盒").not.toBeNull();
  expect(noticeBox, "跑组失败提示应有包围盒").not.toBeNull();
  expect(noticeBox!.y, "跑组失败提示应在冲突横幅下方（DOM/堆叠顺序）").toBeGreaterThan(
    bannerBox!.y,
  );
  const verticalGap = noticeBox!.y - (bannerBox!.y + bannerBox!.height);
  expect(
    verticalGap,
    `两条提示重叠（gap=${verticalGap}px，要求 ≥8px 的 flex gap-2）`,
  ).toBeGreaterThanOrEqual(7);
  expect(await centerHitsSelf(page, "canvas-save-error"), "冲突横幅中心点没命中自己").toBe(true);
  expect(
    await centerHitsSelf(page, "canvas-run-group-notice"),
    "跑组失败提示中心点没命中自己（被别的层盖住？）",
  ).toBe(true);

  // F6a（2c 评审）：先清选区——选中子卡的浮动「编辑文本」条会盖住组卡右上
  // 「跑这一组」按钮（O2，产品可达性观察；不改产品，也不把遮挡写成失败判据）。
  // 空白点 (400,650) 避开底栏 dock（2c 实测可用）。
  await page.mouse.click(400, 650);
  await expect(
    page.locator('[data-action-ui-id="canvas.execute-group-button"]'),
    "清选区后浮动工具条应消失",
  ).toHaveCount(0);

  await page.locator('[data-testid="group-run-button"]').first().click();
  const groupNotice = page.locator('[data-testid="group-run-notice"]').first();
  await expect(groupNotice).toHaveAttribute("data-run-status", "failed", { timeout: 20_000 });

  // F6b（2c 评审）：组贴顶时，画布级冲突横幅（`top-14` 提示栈）会合法盖住组卡
  // `bottom-full` 提示条的中心（O1，产品层叠观察）。只调整**前置布局**：把组下移
  // 240px 再判命中；「中心点命中自己」与「上下不重叠」两条断言都保留。
  await dragGroup(page, 0, 240);
  await expect
    .poll(() => centerHitsSelf(page, "group-run-notice"), {
      timeout: 10_000,
      message: "组卡提示条中心点应命中自己（已把组下移 240px，排除画布横幅的合法遮挡）",
    })
    .toBe(true);
  expect(errors).toEqual([]);
});

// ── #5 own-card 409 横幅（P-124）：读断窗口注入＋真服务器大删闸 ────────────

test("@b13 @fake own-card 409 横幅（P-124）：真 media-node 201＋读断窗口＋真 DESTRUCTIVE 409", async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  const seeded = await baseline();
  await bootWorkspaceWithBaseline(page, BASE_URL, seeded);

  let blockCanvasGets = false;
  let blockedGets = 0;
  await page.route("**/api/canvas", async (route) => {
    if (
      route.request().method() === "GET" &&
      pathnameOf(route.request().url()) === "/api/canvas" &&
      blockCanvasGets
    ) {
      blockedGets += 1;
      return route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ code: "INTERNAL_ERROR", message: "b13 mock canvas read outage" }),
      });
    }
    return route.continue();
  });

  blockCanvasGets = true;
  await page.locator('[data-action-ui-id="canvas.toolbar-add-image"]').click();
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu).toBeVisible({ timeout: 15_000 });
  const assetRow = menu
    .locator(".add-node-menu-list button")
    .filter({ hasText: IMAGE_ASSET_NAME })
    .first();
  await expect(assetRow, `媒体屏应有资产行「${IMAGE_ASSET_NAME}」`).toBeVisible({
    timeout: 20_000,
  });

  const mediaNodeResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()) === "/api/canvas/media-node",
    { timeout: 20_000 },
  );
  await assetRow.click();
  expect((await mediaNodeResponse).status(), "真 media-node 应 201").toBe(201);

  await expect(menu, "建卡后那一拉失败应在菜单里说清楚").toContainText("媒体卡已经在画布上", {
    timeout: 20_000,
  });
  await expect(menu).toContainText("没读回来");
  expect(blockedGets, "读断窗口应至少挡住一发 GET /api/canvas").toBeGreaterThan(0);
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0, { timeout: 10_000 });

  const saveAfterDrag = page.waitForResponse(isFullCanvasPost, { timeout: 20_000 });
  await dragNodeBy(page, seeded[1].id, 30, 20);
  const saveResponse = await saveAfterDrag;
  expect(saveResponse.status(), "本页不知道建卡后盘上多了一张，真服务器应回 409").toBe(409);
  const saveBody = (await saveResponse.json()) as { code?: string };
  expect(
    saveBody.code,
    `期望真服务器大删闸 CANVAS_DESTRUCTIVE_SAVE_REJECTED；实际 ${String(saveBody.code)}`,
  ).toBe("CANVAS_DESTRUCTIVE_SAVE_REJECTED");

  const banner = page.locator('[data-testid="canvas-save-error"]');
  await expect(banner).toBeVisible({ timeout: 20_000 });
  await expect(banner).toHaveAttribute("data-conflict-context", "own-card-create");
  await expect(banner).toContainText(OWN_CARD_COPY);
  await expect(banner).not.toContainText("服务器上有新的修改");
  expect(errors).toEqual([]);
});
