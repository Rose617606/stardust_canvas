/** P-346 整页入口回归：**用户从画布入口能不能走通二次加工**。
 *
 * 为什么必须有这一条（卡级测试守不住）：
 * - `MediaNode.connectOps.test.tsx` 直接渲染卡片，能证明“按钮在、能点”，
 *   但它绕过了 `CanvasView`：双击空白 → AddNodeMenu → 建卡 → React Flow 真连线
 *   → 卡面刷新。任何一段在整页壳里断掉（菜单入口、建卡落盘、拖 Handle、边回传、
 *   空卡脸判定），卡级测试都不会红。
 * - 本件从 `#/workspace` 开始，走真整页、真鼠标拖拽、真点「拼接」、真 201、
 *   真「成品回到画布」；它守的是 P-359 B 的核心用法：“空卡能不能当主卡做拼接”。
 *
 * 数据前置自带：
 * - 两段视频 fixture 由本 spec 用仓内 vendor ffmpeg 现场生成（不依赖 media-edit.spec）；
 * - canvas.json 只放两张上游视频卡，空卡由 UI 新建；跑前覆盖种子，可重复运行。
 *
 * 环境：隔离栈（真网关 + vite）；不需要 ASR。
 * ★ 已知环境红（不是本 spec 的产品判定）：media-edit.spec 的「字幕生成」两红是
 *   网关把临时音频写到 `%TEMP%`、而 ASR worker 的 `LOCAL_WORKER_ALLOWED_ROOT`
 *   是隔离根，worker 回 400「audio_path 不在允许根内」——看到这两红先查该 env，
 *   不要当成 P-346/生成链路的产品缺陷。
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Locator, type Page } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const FFMPEG = path.resolve(SPEC_DIR, "../../../vendor/ffmpeg/ffmpeg.exe");
const FIXTURE_DIR = path.join(WORKSPACE_DIR, "p346-fixtures");
const SMALL = path.join(FIXTURE_DIR, "small.mp4");
const LARGE = path.join(FIXTURE_DIR, "large.mp4");

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated P-346 栈");
}

function ensureFixtures(): void {
  fs.mkdirSync(FIXTURE_DIR, { recursive: true });
  if (!fs.existsSync(SMALL)) {
    execFileSync(
      FFMPEG,
      [
        "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=red:s=320x240:d=1:r=15",
        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-y", SMALL,
      ],
      { stdio: "pipe" },
    );
  }
  if (!fs.existsSync(LARGE)) {
    execFileSync(
      FFMPEG,
      [
        "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=blue:s=640x360:d=1:r=15",
        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-y", LARGE,
      ],
      { stdio: "pipe" },
    );
  }
  for (const fixture of [SMALL, LARGE]) {
    if (!fs.existsSync(fixture) || fs.statSync(fixture).size === 0) {
      throw new Error(`fixture missing or empty: ${fixture}`);
    }
  }
}

function seedCanvas(): void {
  const nodes = [
    { id: "p346-src-a", name: "上游 A", path: path.relative(WORKSPACE_DIR, SMALL).split(path.sep).join("/"), x: 80, y: 80 },
    { id: "p346-src-b", name: "上游 B", path: path.relative(WORKSPACE_DIR, LARGE).split(path.sep).join("/"), x: 80, y: 620 },
  ].map((source) => ({
    id: source.id,
    type: "video",
    position: { x: source.x, y: source.y },
    positions: { workflow: { x: source.x, y: source.y } },
    size: { width: 350, height: 440 },
    sizes: { workflow: { width: 350, height: 440 } },
    data: { name: source.name, path: source.path },
  }));
  fs.writeFileSync(
    CANVAS_JSON,
    JSON.stringify({ version: 1, mode: "workflow", nodes, edges: [] }, null, 2),
    "utf8",
  );
}

async function cardByText(page: Page, text: string): Promise<Locator> {
  return page.locator('[data-testid="canvas-media-node"]').filter({ hasText: text }).first();
}

async function nodeIdOf(card: Locator): Promise<string> {
  const id = await card.evaluate((element) => {
    const wrapper = element.closest("[data-id]");
    return wrapper?.getAttribute("data-id") ?? "";
  });
  if (id === "") throw new Error("canvas card has no React Flow data-id");
  return id;
}

async function dragHandleToHandle(page: Page, source: Locator, target: Locator): Promise<void> {
  await expect(source).toBeVisible();
  await expect(target).toBeVisible();
  const sourceBox = await source.boundingBox();
  const targetBox = await target.boundingBox();
  if (sourceBox === null || targetBox === null) throw new Error("拿不到 Handle 包围盒");
  const start = { x: sourceBox.x + sourceBox.width / 2, y: sourceBox.y + sourceBox.height / 2 };
  const end = { x: targetBox.x + targetBox.width / 2, y: targetBox.y + targetBox.height / 2 };
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 8, start.y, { steps: 2 });
  await page.mouse.move(end.x, end.y, { steps: 12 });
  await page.mouse.up();
}

test.beforeAll(() => {
  ensureFixtures();
});

test.setTimeout(120_000);

test("【画布整页】空视频卡：双击空白建卡 → 拖两条上游 → 拼接可用、合音/对口型有原因 → 点拼接 201", async ({
  page,
}) => {
  seedCanvas();
  await page.goto(`${BASE_URL}/#/workspace`);
  await page.locator('[data-testid="canvas-media-node"]').first().waitFor({ timeout: 30_000 });

  const sourceA = await cardByText(page, "上游 A");
  const sourceB = await cardByText(page, "上游 B");
  await expect(sourceA).toBeVisible();
  await expect(sourceB).toBeVisible();
  const sourceAId = await nodeIdOf(sourceA);
  const sourceBId = await nodeIdOf(sourceB);

  // ① 画布入口：双击空白 → 视频屏 → 新建空白卡（不是直接渲染卡片组件）。
  // ★ 2026-11-05 实测：建卡落点太靠下时，空卡底部的「详细编辑」会被**固定底栏**
  //   （`canvas.toolbar`，bottom-3 居中）盖住，真鼠标点不到——双击点抬到画布上半区。
  await page.locator(".react-flow__pane").dblclick({ position: { x: 720, y: 200 } });
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu).toBeVisible({ timeout: 10_000 });
  await menu.getByText("视频", { exact: true }).click();
  await menu.getByText("新建空白卡", { exact: true }).click();

  const blankCard = await cardByText(page, "空白视频卡");
  await expect(blankCard).toBeVisible({ timeout: 15_000 });
  const blankId = await nodeIdOf(blankCard);

  // ② 真鼠标拖两条上游到空卡；上游顺序＝A、B。
  const targetHandle = page.locator(`[data-id="${blankId}"] .react-flow__handle.target`);
  await dragHandleToHandle(
    page,
    page.locator(`[data-id="${sourceAId}"] .react-flow__handle.source`),
    targetHandle,
  );
  await dragHandleToHandle(
    page,
    page.locator(`[data-id="${sourceBId}"] .react-flow__handle.source`),
    targetHandle,
  );

  // ③ 空卡是“结果卡位”：拼接可用；合音/对口型不能当主卡，且说清原因。
  // ★ 2026-10-30 产品改版：编辑工具块搬进「详细编辑」Dialog——先开层，再读控件。
  await blankCard.locator('[data-testid="media-node-detail-open"]').click();
  const dialog = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  const block = dialog.locator('[data-testid="media-node-edit-video"]');
  await expect(block).toBeVisible({ timeout: 15_000 });
  const concat = dialog.locator('[data-testid="media-node-edit-concat"]');
  await expect(concat).toBeVisible();
  await expect(concat).toBeEnabled({ timeout: 15_000 });
  await expect(dialog.locator('[data-testid="media-node-edit-embed-audio"]')).toBeDisabled();
  await expect(dialog.locator('[data-testid="media-node-edit-lip-sync"]')).toBeDisabled();
  await expect(block).toContainText("合成音视频需要一张已有视频的卡");
  await expect(block).toContainText("对口型需要一张已有视频的卡");

  // ④ 点拼接 → 真请求 → 201 → 卡面成品回执。
  const responsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/api/edit/concatenate-videos"),
    { timeout: 30_000 },
  );
  await concat.click();
  const response = await responsePromise;
  expect(response.status()).toBe(201);
  await expect(dialog.locator('[data-testid="media-node-edit-video-note"]')).toContainText(
    "成品回到画布",
    { timeout: 30_000 },
  );
});

// ── 批次 13 追加（append-only）：空白**图片**卡的 isEmpty 落盘 ─────────────
//
// 缺口依据：`W4-BATCH13-CONTROL-TEST-PLAN.md` §1「空白图片卡 isEmpty（0 命中）」＋
// `W4-B13-CONTROL-TEST-DISPATCH-SPEC.md` §1.3。既有本文件只覆盖空白**视频**卡的拼接链。
// 负向可红点（给 e1）：把 `createBlankMediaNode` 返回体里的 `isEmpty: true` 删掉
// ⇒ 盘上 `isEmpty` 断言红（卡仍上屏，所以只看屏幕是抓不到的）。

test("@b13 @real 空白图片卡：底栏图片→新建空白卡→卡上屏；canvas.json 该节点 type=image／isEmpty:true／无 assetId；重载后仍在", async ({
  page,
}) => {
  seedCanvas();
  await page.goto(`${BASE_URL}/#/workspace`);
  await page.locator('[data-testid="canvas-media-node"]').first().waitFor({ timeout: 30_000 });
  await expect(page.locator('[data-action-ui-id="canvas.toolbar"]')).toHaveAttribute(
    "data-canvas-ready",
    "true",
    { timeout: 30_000 },
  );

  // 入口：底栏「图片」→ 媒体屏 →「新建空白卡」（不选文件）。
  await page.locator('[data-action-ui-id="canvas.toolbar-add-image"]').click();
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu).toBeVisible({ timeout: 15_000 });
  await menu.getByText("新建空白卡", { exact: true }).click();

  const blankCard = await cardByText(page, "空白图片卡");
  await expect(blankCard, "空白图片卡应上屏").toBeVisible({ timeout: 20_000 });

  // 落盘：按名字找（id 是运行时 uuid，不写死）。
  type DiskNode = {
    id?: string;
    type?: string;
    isEmpty?: boolean;
    assetId?: string;
    data?: { name?: string };
  };
  const readBlank = (): DiskNode | undefined => {
    const doc = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as { nodes?: DiskNode[] };
    return doc.nodes?.find((node) => node.data?.name === "空白图片卡");
  };
  await expect.poll(() => readBlank() !== undefined, { timeout: 15_000 }).toBe(true);
  const saved = readBlank();
  expect(saved?.type, "空白图片卡的盘上 type 应为 image").toBe("image");
  expect(saved?.isEmpty, "空白图片卡应带顶层 isEmpty:true（后端迁移按它豁免换 id）").toBe(true);
  expect(
    saved !== undefined && Object.prototype.hasOwnProperty.call(saved, "assetId"),
    "空白图片卡不该有 assetId（它没有资产身份）",
  ).toBe(false);

  // 持久化：整页重载后仍从盘上读回这张卡。
  await page.reload();
  await expect(
    page.locator('[data-testid="canvas-media-node"]').filter({ hasText: "空白图片卡" }),
    "重载后空白图片卡应仍在",
  ).toBeVisible({ timeout: 30_000 });
});
