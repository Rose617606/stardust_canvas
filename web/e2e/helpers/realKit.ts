/**
 * 真机层哨兵 · 小工具 kit —— canvas 闭环 / 广播对齐类哨兵共用。
 *
 * 依赖环境（窗口内才成立）：网关 `127.0.0.1:8821`（scratch 工作区见下）＋ vite 5173。
 * ★ 数据隔离口径：**不断言绝对总数**（工作区带残留）——一律用**相对量**
 *   （跑前 count → 跑后再比），抗残留、可重跑。
 *   ★ 这是绕法；根治＝每测重建工作区（Fowler "Lack of Isolation"／Playwright 最佳实践），
 *     重建成本未评估——见下方 `createTextCard` 的绕法声明。
 * ★ 等待口径（本仓命名，2026-10-17）：**「响应身份匹配」**——凡 `waitForResponse` 或录制式
 *   响应断言，谓词里必须带**本次请求的身份**（新 nodeId／新 tablePath／新文件名），
 *   不能只匹配 URL 前缀：同一 URL 的旧请求会先到（实测旧表卡抢在新卡之前）。
 *
 * ★★ **写任何测试前的第一问（e1 2026-10-17 定，来自两次真实误判）：这个行为发生在哪一层？**
 *   前端／网关／工作流／上游服务。**把服务端语义当成前端语义，会把"产品对"写成"产品错"；
 *   反过来会把"产品错"写成"产品对"。**
 *   - 实证①（584）：票体是 snake_case，**映射在前端客户端那一层**（前端 API 客户端层的
 *     `toTokenPair`）——用原始 API 按 camelCase 取值，测的根本不是那一层；
 *   - 实证②（P-01）：**"空名单回空表"是服务端语义**，前端只是透传——首跑把它当成了前端行为，
 *     于是空名单档喂出假绿/假红；正解是**让 mock 按请求体分流**，不是改期望、也不是改实现。
 *   ⇒ **判"错在哪一层"比"改到绿"值钱：改期望＝迁就；改实现＝冤枉产品；改 mock＝错在 mock。**
 */
import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

/**
 * 三套环境（★ 2026-10-17 控制者点名：两棵树要能同时跑）：
 * - `E2E_BASE_URL`：浏览器侧基址（Playwright `baseURL`，已在 `playwright.config.ts` 读；本文件不重复）；
 * - `E2E_GATEWAY_URL`：网关基址（默认 127.0.0.1:8821）；
 * - `E2E_COMFY_URL`：ComfyUI 基址（默认 127.0.0.1:6006）。
 * ★ 验证树（`canvas-verify`）与开发树各用一套 env ⇒ 端口不撞；**默认值保持今天的 5173/8821/6006**。
 */
export const GATEWAY_BASE = process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8821";

/** ComfyUI 的 HTTP 基址（history 查询等）；与网关分开配。 */
export const COMFY_BASE = process.env.E2E_COMFY_URL ?? "http://127.0.0.1:6006";

/** scratch 工作区的 canvas.json —— **必须与起栈命令里的那个路径逐字一致**。
 *  ★ 2026-10-17 迁移（治本笔配套小笔）：`%TEMP%/e2e-ws-a11y` → **`%TEMP%/2c-e2e/ws-a11y`**。
 *  Why：旧位置父目录＝`%TEMP%` ⇒ 网关「项目扫描」把整个 TEMP 当项目列，TEMP 越脏越易
 *  把事件循环拖死（实测 3/3；迁专用根后自愈——见 E 盘《记录-29》§五）。
 *  ★ 2026-10-17 补：读 `E2E_CANVAS_JSON`（默认仍是 `ws-a11y`）——端口/基址 env 化时漏了数据根。
 *  Why（e1 点名）：验证树跑 e2e 时若代码指验证树、数据还指开发树 ⇒ ① 可能撞上开发树正在用的
 *  工作区；② "验证树验证"连数据根都没换，**验的是什么说不清**。
 *  ★★ **边界（2026-10-17 反证刀实测后补，e1 要求）**：`E2E_CANVAS_JSON` **只决定"测试读哪一份
 *  canvas.json"**；**"网关写哪一份"由网关自己的数据根配置决定，不吃这个 env。**
 *  **两者必须配成同一处**，否则测试读到的永远是没变化的旧盘——**那不是失败，那是两个世界**
 *  （反证刀里网关仍把卡写进 `ws-verify`、测试去死路径读 ⇒ 红的是"读的那份盘"，正是这条的实证）。
 *  ★ 假绿警告：**旧根若残留 canvas.json，读旧路径照样"读得到"**——量到的就不是运行中那座栈。
 *   本常量、env 与起栈命令是**一组**，改一边必须改另一边（验法见报告：实际读到的绝对路径＋mtime 动态证据）。 */
export const CANVAS_JSON =
  process.env.E2E_CANVAS_JSON ?? path.join(os.tmpdir(), "2c-e2e", "ws-a11y", "canvas.json");

/** 起页并等壳渲染（真机哨兵统一的首载姿势；不用 networkidle——vite dev 的 HMR ws 让它永不达）。 */
export async function bootWorkspace(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor();
}

/** 画布上的节点卡选择器。 */
export function nodeCards(page: Page) {
  return page.locator('[data-testid^="rf__node-"]');
}

/** 盘上 canvas.json 的节点数（runner 侧实读；读不到回 -1）。 */
export function canvasNodeCountOnDisk(): number {
  try {
    const doc = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as { nodes?: unknown[] };
    return doc.nodes?.length ?? 0;
  } catch {
    return -1;
  }
}

/** 盘上 canvas.json 的 mtime（毫秒；读不到回 -1）——**"保存真发生了"的物证**
 *（防"没保存所以也没帧"的假绿）。 */
export function canvasJsonMtimeMs(): number {
  try {
    return fs.statSync(CANVAS_JSON).mtimeMs;
  } catch {
    return -1;
  }
}

/** 在空白处双击开「加节点」菜单，返回**双击的 viewport 坐标**（几何断言用）。
 *
 * ★ 2026-10-17 首跑归因后修：**固定坐标会撞已有卡**——双击落在卡上＝**选中**（不开菜单，
 *   探②观察同一行为）⇒ 菜单项等不到、超时。改为**先找一个不与任何已有卡相交的空点**
 *   （viewport 坐标网格扫描，卡矩形外扩 30px 缓冲）再双击——同轮多 test、带残留的工作区都稳。 */
export async function doubleClickBlankSpot(page: Page): Promise<{ x: number; y: number }> {
  const boxes: { x: number; y: number; width: number; height: number }[] = [];
  for (const card of await nodeCards(page).all()) {
    const box = await card.boundingBox();
    if (box !== null) boxes.push(box);
  }
  const overlaps = (x: number, y: number): boolean =>
    boxes.some(
      (b) => x >= b.x - 30 && x <= b.x + b.width + 30 && y >= b.y - 30 && y <= b.y + b.height + 30,
    );
  let spot = { x: 500, y: 450 };
  outer: for (let y = 160; y <= 680; y += 90) {
    for (let x = 260; x <= 1180; x += 90) {
      if (!overlaps(x, y)) {
        spot = { x, y };
        break outer;
      }
    }
  }
  await page.mouse.dblclick(spot.x, spot.y);
  return spot;
}

/** 双击空白 → 菜单「文本」→ **等"新卡真的多出来"**再返回。
 *
 * ★ 2026-10-17 复跑归因后修：修前只等 `nodeCards().first()`——工作区已有卡时那个
 *   等待**立刻满足**（等的是旧卡）⇒ 调用方拿到的基线可能还没含新卡，后续"+1"断言
 *   在重载/广播后当场错位（实测 loop 23→24、realign 27→28 两处假红）。
 *   改为**先记数、建完等 count+1**——相对量、抗残留。
 *
 * ★★ **这是绕法，不是根治（e1 2026-10-17 裁定，头注必须写）**：
 *   根治＝**每测重建工作区**（Fowler《Eradicating Non-Determinism》的 "Lack of Isolation"
 *   ——"rebuild your starting state from scratch"；Playwright 最佳实践——"Each test should
 *   be completely isolated… its own data"）。本仓暂用绕法，**理由＝重建成本未评估**（每测
 *   起栈/建数据的耗时可能远超测试本身）。★ 读到这里的人请注意：**这个坑还欠一个根治**。 */
export async function createTextCard(page: Page): Promise<void> {
  const before = await nodeCards(page).count();
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-text"]').click();
  await expect(nodeCards(page)).toHaveCount(before + 1);
}

// ── 底栏入口（2026-10-27；与双击入口**并存**，只给底栏专属 spec 用）──────────

/** 底栏七颗创建钮的 kind → `data-action-ui-id`（与 `canvasToolDockConstants.ts` 同值）。 */
export const CANVAS_TOOLBAR_ADD_ACTION_IDS = {
  text: "canvas.toolbar-add-text",
  table: "canvas.toolbar-add-table",
  image: "canvas.toolbar-add-image",
  video: "canvas.toolbar-add-video",
  audio: "canvas.toolbar-add-audio",
  workflow: "canvas.toolbar-add-comfyui-workflow",
} as const;

export type CanvasToolbarAddKind = keyof typeof CANVAS_TOOLBAR_ADD_ACTION_IDS;

/** 点底栏创建钮（先等 `status==="ready"` 后按钮解除禁用）。 */
export async function clickCanvasToolbarAdd(
  page: Page,
  kind: CanvasToolbarAddKind,
): Promise<void> {
  const button = page.locator(`[data-action-ui-id="${CANVAS_TOOLBAR_ADD_ACTION_IDS[kind]}"]`);
  await expect(button, `底栏「${kind}」钮应可见且已就绪`).toBeEnabled({ timeout: 30_000 });
  await button.click();
}

/** 点底栏媒体三支／ComfyUI 工作流，等菜单上屏；返回 menu locator。
 *  ★ 媒体屏/工作流屏的 GET 在点击那一刻就发——要 waitForResponse 先挂 promise。 */
export async function openAddMenuViaToolbar(
  page: Page,
  kind: "image" | "video" | "audio" | "workflow",
): Promise<Locator> {
  await clickCanvasToolbarAdd(page, kind);
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu, "底栏入口没打开建节点菜单").toBeVisible({ timeout: 20_000 });
  return menu;
}

/** 底栏「文本/表格」直接建卡（不经过菜单），等节点数 +1。 */
export async function createCardViaToolbar(page: Page, kind: "text" | "table"): Promise<void> {
  const before = await nodeCards(page).count();
  await clickCanvasToolbarAdd(page, kind);
  await expect(nodeCards(page), `底栏「${kind}」建卡后节点数应 +1`).toHaveCount(before + 1, {
    timeout: 30_000,
  });
}

/** 找一个不与任何已有卡相交的 viewport 空点（**不点击**；拖拽/反向断言用）。
 *  扫描区与 `doubleClickBlankSpot` 同一条（y=160..680、x=260..1180）。 */
export async function findBlankCanvasPoint(page: Page): Promise<{ x: number; y: number }> {
  const boxes: { x: number; y: number; width: number; height: number }[] = [];
  for (const card of await nodeCards(page).all()) {
    const box = await card.boundingBox();
    if (box !== null) boxes.push(box);
  }
  const overlaps = (x: number, y: number): boolean =>
    boxes.some(
      (b) => x >= b.x - 30 && x <= b.x + b.width + 30 && y >= b.y - 30 && y <= b.y + b.height + 30,
    );
  let spot = { x: 500, y: 450 };
  outer: for (let y = 160; y <= 680; y += 90) {
    for (let x = 260; x <= 1180; x += 90) {
      if (!overlaps(x, y)) {
        spot = { x, y };
        break outer;
      }
    }
  }
  return spot;
}

/** 挂 `canvas_updated` 帧计数——**必须在 page.goto 之前调用**；返回 getter。 */
export function countCanvasUpdatedFrames(page: Page): () => number {
  let frames = 0;
  page.on("websocket", (ws) => {
    ws.on("framereceived", (frame) => {
      const payload = typeof frame.payload === "string" ? frame.payload : "";
      if (payload.includes("canvas_updated")) frames += 1;
    });
  });
  return () => frames;
}

/** 真 HTTP 上传一张 1×1 PNG 并以 `POST /api/canvas/media-node` 建图片媒体卡。
 *
 * 返回新节点 id（调用方按 `rf__node-<id>` 精确取卡——**不要**用
 * `.react-flow__node-image` 的 `first()`：工作区是累积的，那可能是上一跑的卡）。
 * 来源＝`tag-count-*` 两条探针原先各自内联的那段（批次 B 收口成一处）。 */
export async function uploadPngAndCreateMediaNode(
  request: APIRequestContext,
  fileName: string,
  position = { x: 220, y: 180 },
): Promise<{ nodeId: string; relative: string }> {
  const png = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    "base64",
  );
  const upload = await request.post(`${GATEWAY_BASE}/api/upload`, {
    multipart: { file: { name: fileName, mimeType: "image/png", buffer: png } },
  });
  expect(upload.status(), "setup: 上传 PNG 应 201").toBe(201);
  const uploaded = (await upload.json()) as { relative?: string };
  const relative = uploaded.relative ?? "";
  expect(relative, "setup: 上传回体缺 relative").not.toBe("");
  const media = await request.post(`${GATEWAY_BASE}/api/canvas/media-node`, {
    data: { assetPath: relative, position },
  });
  expect(media.status(), "setup: 建媒体卡应 201").toBe(201);
  const created = (await media.json()) as { nodeId?: string };
  const nodeId = created.nodeId ?? "";
  expect(nodeId, "setup: 建媒体卡回体缺 nodeId").not.toBe("");
  return { nodeId, relative };
}

/** 服务端写者：runner 直打网关建文本卡（**不经页面**）；返回 HTTP 状态。 */
export async function serverWriteTextNode(content: string, position = { x: 650, y: 320 }): Promise<number> {
  const resp = await fetch(`${GATEWAY_BASE}/api/canvas/text-node`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content, position }),
  });
  return resp.status;
}
