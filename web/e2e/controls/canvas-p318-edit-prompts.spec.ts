/**
 * 2c 控件层 · P-318 图层拆分 / P-294 擦除提示词（2026-10-27；2026-11-05 批次 B：旧锚＋自带种子）。
 *
 * 入口：全部【入口·画布】（点卡「详细编辑」→ 编辑工具里的按钮 → 对话框/框选层 → 真 HTTP 提交）。
 * 环境：`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`（隔离栈）。
 * 假 Comfy 有没有不影响本件判据：四条都只钉**请求体/几何**，路由只要不是 404（真路由在）。
 * ★ 本件 untracked：读数标「测试件未入库（待控制者提交）」。
 *
 * 种子（本件自造，不依赖 runner 手工播种）：
 * - 图片卡 `img-1`（`data.path=p318-source.png`）＋**真 PNG 文件**写进工作区；
 * - 每测开头重建（`E2E_CANVAS_JSON` 未显式给出时拒绝跑）。
 *
 * 判据（e1）：
 * 1 图层拆分填提示词 → `POST /api/edit/layer-decompose` 体 `prompt` **等于用户输入**；
 * 2 ★ 2026-10-29 P-370／P-371 反转：拆分描述**必填**（E95 空串产出全透明 0.0%），
 *   留空时提交钮 disabled＋指路提示——旧判据「留空提交、体不带 prompt」已不成立；
 * 3 擦除层打开第一眼：提示框**位置/尺寸/标签**可见（不藏底部）；
 * 4 擦除填提示词 → `POST /api/edit/erase` 体带同一 `prompt`。
 *
 * ★ 2026-10-30 产品改版：编辑工具按钮住在「详细编辑」Dialog 的「编辑工具」区；
 *   旧流程「直接在卡上点」已不成立。图层拆分的提示框 testid 也从
 *   `layer-decompose-prompt-input` 改成 `layer-decompose-prompt-preview`（可编辑草稿）。
 */
import fs from "node:fs";
import path from "node:path";
import { test, expect, type Page } from "@playwright/test";

import { CANVAS_JSON, bootWorkspace } from "../helpers/realKit";
// ★ 2026-11-11：文案从产品常量 import，不再在 spec 里复制（防下次漂）。
import {
  REGION_SELECT_ERASE_PROMPT_LABEL as ERASE_PROMPT_LABEL,
  REGION_SELECT_ERASE_PROMPT_PLACEHOLDER as ERASE_PROMPT_PLACEHOLDER,
} from "../../src/edit/regionSelectCopy";

const PROMPT = "__p318_ctrl_x7__";
const LAYER_PATH = "/api/edit/layer-decompose";
const ERASE_PATH = "/api/edit/erase";
/** 固定 UUID：冷加载会迁移**非 UUID 的旧节点 id**（实测 `img-1`→随机 UUID，
 *  画布上的 `rf__node-img-1` 当场消失）——种子必须直接用产品认的形态。 */
const CARD_ID = "11111111-1111-4111-8111-111111111111";
const ERASE_PROMPT_ID = `${CARD_ID}-erase-region-prompt`;
const SOURCE_FILE = "p318-source.png";
const LAYER_PROMPT_NOTICE = "拆分描述：可直接在这里改，提交时同步回卡面「提示词」（必填）";
const LAYER_PROMPT_EMPTY_HINT = "先在本框写清图里有什么";

const DETAIL_OPEN = '[data-testid="media-node-detail-open"]';
const DETAIL_DIALOG = '[data-testid="media-node-detail-dialog"]';

/** 96×96 纯色 PNG：卡面源图必须**真能解码**（擦除层抓源靠 naturalWidth > 0），
 *  且要有足够像素让框选面可拖动（1×1 的源图会让擦除框选面缩成针尖）。 */
const PNG_SOURCE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAIAAABt+uBvAAAApUlEQVR4nO3QMQ0AIBDAwPevh5kZWThgpcMlFdDcrH30aL4fxAMECBAgQOEAAQIECFA4QIAAAQIUDhAgQIAAhQMECBAgQOEAAQIECFA4QIAAAQIUDhAgQIAAhQMECBAgQOEAAQIECFA4QIAAAQIUDhAgQIAAhQMECBAgQOEAAQIECFA4QIAAAQIUDhAgQIAAhQMECBAgQOEAAQIECFA4QIAAAfrZBasdLLGWjSq6AAAAAElFTkSuQmCC",
  "base64",
);

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

/** 每测重建画布＋真源图（`E2E_CANVAS_JSON` 未显式给出 ⇒ 拒绝覆盖默认工作区）。 */
function seedImageCard(): void {
  if (process.env.E2E_CANVAS_JSON === undefined) {
    throw new Error("本件会整份覆盖 canvas.json——必须显式给 E2E_CANVAS_JSON");
  }
  const workspace = path.dirname(CANVAS_JSON);
  fs.writeFileSync(path.join(workspace, SOURCE_FILE), PNG_SOURCE);
  const card = {
    id: CARD_ID,
    type: "image",
    positions: { workflow: { x: 240, y: 160 } },
    size: { width: 420, height: 360 },
    sizes: { workflow: { width: 420, height: 360 } },
    // ★ 必须带 assetId：asset-backed 节点缺 assetId 会触发冷加载的 **id 迁移**
    // （`normalize_canvas_file_node_ids` 的 `node_needs_migration`），固定 id 当场被换掉。
    assetId: "p318-asset-1",
    data: { name: SOURCE_FILE, path: SOURCE_FILE },
  };
  fs.writeFileSync(
    CANVAS_JSON,
    JSON.stringify({ version: 1, mode: "workflow", nodes: [card], edges: [] }, null, 2),
    "utf8",
  );
}

async function bootCard(page: Page) {
  await bootWorkspace(page);
  await expect(page.locator('[data-action-ui-id="canvas.toolbar"]')).toHaveAttribute(
    "data-canvas-ready",
    "true",
    { timeout: 30_000 },
  );
  const card = page.locator(`[data-testid="rf__node-${CARD_ID}"]`);
  await expect(card).toBeVisible({ timeout: 30_000 });
  const media = card.locator('[data-testid="media-node-element"]');
  await expect(media).toBeVisible({ timeout: 20_000 });
  await expect
    .poll(
      () =>
        media.evaluate((element) =>
          element instanceof HTMLImageElement
            ? element.complete && element.naturalWidth > 0
            : true,
        ),
      { timeout: 20_000, message: "卡面源图未加载（擦除层抓源要靠它）" },
    )
    .toBe(true);
  return card;
}

/** 打开「详细编辑」Dialog（编辑工具按钮都在里面）。 */
async function openCardDetail(page: Page) {
  const card = page.locator(`[data-testid="rf__node-${CARD_ID}"]`);
  await card.locator(DETAIL_OPEN).click();
  const dialog = page.locator(DETAIL_DIALOG);
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  return { card, dialog };
}

async function openLayerDialog(page: Page) {
  await bootCard(page);
  const { card, dialog } = await openCardDetail(page);
  const entry = dialog.locator('[data-testid="media-node-edit-layer-decompose"]');
  await expect(entry).toBeVisible({ timeout: 10_000 });
  await entry.click();
  const layerDialog = page.locator('[data-testid="layer-decompose-dialog"]');
  await expect(layerDialog).toBeVisible({ timeout: 10_000 });
  const input = layerDialog.locator('[data-testid="layer-decompose-prompt-preview"]');
  await expect(input).toBeVisible({ timeout: 10_000 });
  return { card, dialog, layerDialog, input };
}

async function submitLayer(page: Page, layerDialog: ReturnType<Page["locator"]>) {
  const responsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith(LAYER_PATH),
    { timeout: 30_000 },
  );
  await layerDialog.locator('[data-testid="layer-decompose-submit"]').click();
  const response = await responsePromise;
  const body = JSON.parse(response.request().postData() ?? "{}") as Record<string, unknown>;
  console.log("[p318][layer] status=", response.status(), "prompt=", JSON.stringify(body.prompt));
  expect(response.status(), "layer-decompose 路由应存在（非 404）").not.toBe(404);
  return body;
}

test.describe("2c 控件 · P-318/P-294（真前端打真后端；测试件未入库）", () => {
  test.setTimeout(3 * 60_000);

  test("#1 图层拆分：填 __p318_ctrl_x7__ → 请求体 prompt 等于用户输入", async ({ page }) => {
    seedImageCard();
    const { layerDialog, input } = await openLayerDialog(page);
    await expect(
      layerDialog.locator('[data-testid="layer-decompose-prompt-notice"]'),
    ).toHaveText(LAYER_PROMPT_NOTICE);
    await expect(input).toHaveAttribute("placeholder", "写清图里有什么（必填）");
    await input.fill(PROMPT);
    await expect(input).toHaveValue(PROMPT);
    const body = await submitLayer(page, layerDialog);
    expect(body.prompt, "请求体 prompt 必须逐字等于用户输入（空串/固定值即红）").toBe(PROMPT);
  });

  test("#2 图层拆分：留空 ⇒ 提交 disabled＋指路提示（P-370 反转：描述必填）", async ({
    page,
  }) => {
    seedImageCard();
    const { layerDialog, input } = await openLayerDialog(page);
    await expect(input).toHaveValue("");
    const requests: string[] = [];
    page.on("request", (request) => {
      if (
        request.method() === "POST" &&
        pathnameOf(request.url()).endsWith(LAYER_PATH)
      ) {
        requests.push(request.url());
      }
    });
    await expect(layerDialog.locator('[data-testid="layer-decompose-submit"]')).toBeDisabled();
    await expect(
      layerDialog.locator('[data-testid="layer-decompose-prompt-empty-hint"]'),
    ).toHaveText(LAYER_PROMPT_EMPTY_HINT);
    await page.waitForTimeout(800);
    expect(requests, "空描述不许发生成请求").toHaveLength(0);
  });

  test("#3 擦除层第一眼：输入框位置/尺寸/标签可见（不藏底部）", async ({ page }) => {
    seedImageCard();
    await bootCard(page);
    const { dialog } = await openCardDetail(page);
    await dialog.locator('[data-testid="media-node-edit-erase"]').click();
    const overlay = page.locator('[data-testid="region-select-overlay"]');
    await expect(overlay).toBeVisible({ timeout: 10_000 });
    const prompt = page.locator('[data-testid="region-select-prompt"]');
    await expect(prompt).toBeVisible({ timeout: 10_000 });

    const label = page.locator(`label[for="${ERASE_PROMPT_ID}"]`);
    await expect(label).toHaveText(ERASE_PROMPT_LABEL);
    await expect(prompt).toHaveAttribute("placeholder", ERASE_PROMPT_PLACEHOLDER);
    await expect(prompt).toHaveCSS("font-size", "13px");

    const promptBox = await prompt.boundingBox();
    const panelBox = await page.locator('[data-testid="region-select-panel"]').boundingBox();
    const viewport = page.viewportSize();
    expect(promptBox, "擦除提示框不存在").not.toBeNull();
    expect(panelBox, "擦除面板不存在").not.toBeNull();
    expect(viewport, "视口尺寸不可读").not.toBeNull();
    // ★ 2026-11-11：分辨率是货单 ignored 参数，界面不再摆控件；框面禁用并写明原因。
    await expect(
      page.locator('[data-testid="region-select-resolution"]'),
      "分辨率假控件已按用户令撤除",
    ).toHaveCount(0);
    await expect(
      page.locator('[data-testid="region-select-surface"]'),
      "擦除不该再画框选面",
    ).toHaveAttribute("data-region-select-boxes", "disabled");
    await expect(page.locator('[data-testid="region-select-no-box-note"]')).toBeVisible();

    // 尺寸：宽高都要有；不是 0×0 的隐形格。
    expect(promptBox!.width, "提示框宽度过小").toBeGreaterThan(120);
    expect(promptBox!.height, "提示框高度过小").toBeGreaterThan(24);
    // 位置：在面板内、在视口内、在分辨率行**上方**（P-294 的可发现性判据）。
    expect(promptBox!.x).toBeGreaterThanOrEqual(panelBox!.x - 1);
    expect(promptBox!.y).toBeGreaterThanOrEqual(panelBox!.y - 1);
    expect(promptBox!.x + promptBox!.width).toBeLessThanOrEqual(panelBox!.x + panelBox!.width + 1);
    expect(promptBox!.y + promptBox!.height).toBeLessThanOrEqual(panelBox!.y + panelBox!.height + 1);
    expect(promptBox!.x).toBeGreaterThanOrEqual(0);
    expect(promptBox!.y).toBeGreaterThanOrEqual(0);
    expect(promptBox!.x + promptBox!.width).toBeLessThanOrEqual(viewport!.width + 1);
    expect(promptBox!.y + promptBox!.height).toBeLessThanOrEqual(viewport!.height + 1);

    // 卡心命中：不是被面板/遮罩盖住的“DOM 里有、屏幕上看不见”。
    const hit = await prompt.evaluate((element) => {
      const rect = element.getBoundingClientRect();
      const target = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return target === element || element.contains(target);
    });
    expect(hit, "提示框中心被其它元素盖住").toBe(true);

    const evidence = process.env.E2E_EVIDENCE_PATH ?? "";
    if (evidence !== "") {
      const dir = path.dirname(evidence);
      fs.mkdirSync(dir, { recursive: true });
      await page.screenshot({ path: path.join(dir, "p318-erase-prompt-first-glance.png") });
    }
  });

  test("#4 擦除：填 __p318_ctrl_x7__ → 请求体带同一 prompt", async ({ page }) => {
    seedImageCard();
    await bootCard(page);
    const { dialog } = await openCardDetail(page);
    await dialog.locator('[data-testid="media-node-edit-erase"]').click();
    const overlay = page.locator('[data-testid="region-select-overlay"]');
    await expect(overlay).toBeVisible({ timeout: 10_000 });
    const prompt = page.locator('[data-testid="region-select-prompt"]');
    await expect(prompt).toBeVisible({ timeout: 10_000 });
    await prompt.fill(PROMPT);
    await expect(prompt).toHaveValue(PROMPT);

    // ★ 2026-11-11：擦除不再画框——填提示词即可确认；请求体不携带 bboxes。
    const confirm = page.locator('[data-testid="region-select-confirm"]');
    await expect(confirm).toBeEnabled({ timeout: 10_000 });
    const responsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        pathnameOf(response.url()).endsWith(ERASE_PATH),
      { timeout: 30_000 },
    );
    await confirm.click();
    const response = await responsePromise;
    const body = JSON.parse(response.request().postData() ?? "{}") as {
      prompt?: unknown;
      bboxes?: unknown;
      resolution?: unknown;
      image_data_uri?: unknown;
    };
    console.log(
      "[p318][erase] status=",
      response.status(),
      "prompt=",
      JSON.stringify(body.prompt),
      "resolution=",
      JSON.stringify(body.resolution),
    );
    expect(response.status(), "erase 路由应存在（非 404）").not.toBe(404);
    expect(body.prompt, "擦除请求体必须带用户输入（缺/固定值即红）").toBe(PROMPT);
    expect(body.bboxes, "框已收口：请求体不再带 bboxes").toBeUndefined();
    expect(body.resolution, "DTO 必填键仍保留（固定 2K）").toBe("2K");
    expect(String(body.image_data_uri ?? ""), "源图未进请求体").toMatch(/^data:image\//);
  });
});
