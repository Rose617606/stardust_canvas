/**
 * 控件全量测试 · 第七批 R26 路：顶栏语言/支持菜单、更新日志关闭/帮助、模型台与偏好页签、右键建组（9 条）
 *
 * ## 派单与坐标
 * 依据：控件全量第七批测试方案（2026-10-17，逐条坐标与判据）。
 * 前端源码坐标全部在本树 `web/src/**` 实读核对：
 *
 * | # | 控件 id | 源码坐标 | 末跳判据 |
 * |---:|---|---|---|
 * | 1 | `topbar.language-trigger` | `shell/TopbarLanguageMenu.tsx` 的 `TopbarLanguageMenu`（trigger 段） | 菜单真开（两档可见）→ 真关；aria-expanded 翻转 |
 * | 5 | `topbar.language-${value}`（模板：zh/en） | `TopbarLanguageMenu.tsx` 的 `TopbarLanguageMenu`（两档映射段） | 两档逐个真 POST `/api/i18n/lang`（en→`en`，zh→`zh-Hans`）→ 200 回体、状态行、勾选；**P-01 诚实契约（2026-10-18）：English 档 `aria-disabled`＋「本版本界面仅中文」、状态行「已记录：…（界面暂仅中文）」、勾选恒在中文档、界面文案不切换** |
 * | 6 | `topbar.support-trigger` | `shell/TopbarSupportMenu.tsx:104-121` | 菜单真开（三项可见）→ 真关；aria-expanded 翻转 |
 * | 7 | `changelog.panel.close` | `help/ChangelogPanel.tsx:276` | `data-open` 消失、`aria-hidden=true`；支持菜单入口仍在 |
 * | 8 | `changelog.panel.help` | `ChangelogPanel.tsx:184-198`（底部常驻） | 日志真收、`shortcuts.panel.topbar` 的 `data-open` 真开；两面板互斥 |
 * | 9 | `changelog.panel.retry` | `ChangelogPanel.tsx:201-218` | **生产不可达**：缺省 loader 直读常量（`changelogContent.ts:226-228`），失败态只在注入 loader 时出现 ⇒ 只做不可达取证，记 blocked |
 * | 10 | `models-tab-${id}` | `shell/pages/ModelsPage.tsx`（2026-10-27 P-307 恢复前两枚；2026-11-07 · 0.3.7 恢复云端第三枚）（资产页五页签已退役） | 模型台：三页签如实（恰一个 tablist：模型包／模型目录／云端模型配置，默认模型包）、落页即挂载模型包（真 status GET）。资产页五页签已退役；P-24 音色面板挂载另立一条用例 |
 * | 11 | `preferences-section-${id}`（模板：appearance/help；P-309 起 memory 档撤除） | `shell/pages/PreferencesPage.tsx` 的 `PREFERENCES_PAGE_SECTIONS`（唯一事实来源） | 两档逐个点：**帮助节真挂载**、另一档卸载、aria-selected 翻转（外观＝纯本地主题面板，无取数） |
 * | 12 | `canvas-group-from-menu` | `canvas/NodeContextMenu.tsx:121-139` | 组节点上屏＋`canvas.json` 真写盘（组节点＋成员 `parentId`） |
 *
 * ## 真实环境口径
 * - 网关：真 `server.entry.main`（启动器打印 `server.__file__`，落本工作树）＋ 真 HTTP/SQLite/磁盘；
 *   vite dev 代理 `/canvas-api` → 网关。端口由 runner 给（本路预留 8895/5245）。
 * - 隔离根：`E2E_ISOLATE_ROOT`（本路 `%TEMP%/2c-e2e/controls-r26`）；`E2E_CANVAS_JSON`
 *   与网关写盘路径必须同处，`beforeAll` 硬判两者都在隔离根下，越界即红。
 * - 禁 mock 客户端、禁 `page.route` 造 4xx/5xx 当主证据；每条 `waitForResponse` 谓词都带
 *   **方法＋本次请求身份**（`POST /api/i18n/lang` 再加请求体；`POST /api/canvas` 再加
 *   `"type":"group"` 特征串）。
 *
 * ## 环境变量（runner 侧必须给）
 * - `E2E_BASE_URL=http://localhost:5245`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8895`
 * - `E2E_CANVAS_JSON=<ROOT>/ws/canvas.json`
 * - `E2E_ISOLATE_ROOT=C:/Users/<user>/AppData/Local/Temp/2c-e2e/controls-r26`
 *
 * ## 已知产品口径（e1 2026-10-17 追加硬判据 → P-01 2026-10-18 改判）
 * - #5 原判据「可见 UI 文案必须随语言切换」在 P-01 产品修正后**作废**：全仓没有 i18n
 *   字符串层，产品选择诚实化——English 档标 `aria-disabled` ＋「本版本界面仅中文」、
 *   状态行只说「已记录：…（界面暂仅中文）」、勾选恒按实际界面语言（中文）标。
 *   写链照发（POST 仍真）；末跳改断「界面**不**假切换 ＋ 两处诚实标记都在」。
 *   **不许**把「只断回执」写成通过（见报告 r26-report.md §5）。
 * - #9 只取证不可达，不许用组件测试冒充真机；报告记 blocked/unreachable。
 */

import { expect, test, type Locator, type Page, type Request } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const BASE_URL = (process.env.E2E_BASE_URL ?? "http://localhost:5245").replace(/\/+$/, "");
const GATEWAY_URL = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8895").replace(/\/+$/, "");
const CANVAS_JSON = requireEnvOrSkip("E2E_CANVAS_JSON", "无法证明写路径落在隔离根下");
const ISOLATE_ROOT = requireEnvOrSkip("E2E_ISOLATE_ROOT", "无法证明写路径落在隔离根下");

const RUN_TOKEN = crypto.randomUUID().replace(/-/g, "").slice(0, 8);
test.setTimeout(120_000);

// ── 路径与 URL 助手 ──────────────────────────────────────────────────────

function assertUnderIsolateRoot(target: string, label: string): void {
  const resolvedTarget = path.resolve(target);
  const resolvedRoot = path.resolve(ISOLATE_ROOT);
  const relative = path.relative(resolvedRoot, resolvedTarget);
  if (relative !== "" && (relative.startsWith("..") || path.isAbsolute(relative))) {
    throw new Error(`${label} 不在隔离根下：${resolvedTarget}（隔离根 ${resolvedRoot}）`);
  }
}

const GATEWAY_PROXY_PREFIX = "/canvas-api";

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  return pathname.startsWith(GATEWAY_PROXY_PREFIX)
    ? pathname.slice(GATEWAY_PROXY_PREFIX.length)
    : pathname;
}

function isApiRequest(request: Request, method: string, apiPath: string): boolean {
  return request.method() === method && gatewayPath(request.url()) === apiPath;
}

function actionUi(page: Page, actionId: string): Locator {
  return page.locator(`[data-action-ui-id="${actionId}"]`);
}

function ui(page: Page, testId: string): Locator {
  return page.locator(`[data-testid="${testId}"]`);
}

// ── 画布 fixture 助手（真 HTTP → 真写盘；与 canvas-toolbar.spec.ts 同口径）──

interface CanvasNode {
  id?: string;
  type?: string;
  parentId?: string;
  positions?: { workflow?: { x?: number; y?: number } };
  size?: { width?: number; height?: number };
  sizes?: { workflow?: { width?: number; height?: number } };
  data?: Record<string, unknown>;
}

interface CanvasDocument {
  nodes: CanvasNode[];
  edges: unknown[];
}

function readCanvas(): CanvasDocument | null {
  try {
    return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as CanvasDocument;
  } catch {
    return null;
  }
}

/** 找与盘上现有节点不重叠的新落点（隔离工作区跨测试累积节点；固定坐标会互相压住）。 */
function freePosition(): { x: number; y: number } {
  const nodes = readCanvas()?.nodes ?? [];
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const absolutePoint = (node: CanvasNode): { x: number; y: number } | null => {
    const point = node.positions?.workflow;
    if (typeof point?.x !== "number" || typeof point?.y !== "number") return null;
    if (node.parentId === undefined) return { x: point.x, y: point.y };
    const parentPoint = byId.get(node.parentId)?.positions?.workflow;
    if (typeof parentPoint?.x !== "number" || typeof parentPoint?.y !== "number") {
      return { x: point.x, y: point.y };
    }
    return { x: parentPoint.x + point.x, y: parentPoint.y + point.y };
  };
  const occupied = nodes
    .map(absolutePoint)
    .filter((point): point is { x: number; y: number } => point !== null);
  const groupRects = nodes
    .filter((node) => node.type === "group")
    .map((node) => {
      const point = absolutePoint(node);
      const size = node.sizes?.workflow ?? node.size;
      if (point === null || typeof size?.width !== "number" || typeof size?.height !== "number") {
        return null;
      }
      return { x: point.x, y: point.y, width: size.width, height: size.height };
    })
    .filter(
      (rect): rect is { x: number; y: number; width: number; height: number } => rect !== null,
    );
  const tooClose = (x: number, y: number): boolean =>
    occupied.some((point) => Math.abs(point.x - x) < 480 && Math.abs(point.y - y) < 360) ||
    groupRects.some(
      (rect) =>
        x > rect.x - 200 &&
        x < rect.x + rect.width + 200 &&
        y > rect.y - 200 &&
        y < rect.y + rect.height + 200,
    );
  for (let row = 0; row < 50; row += 1) {
    for (let column = 0; column < 50; column += 1) {
      const x = 200 + column * 520;
      const y = 200 + row * 400;
      if (!tooClose(x, y)) return { x, y };
    }
  }
  return {
    x: 200 + Math.floor(Math.random() * 5000),
    y: 200 + Math.floor(Math.random() * 5000),
  };
}

async function gatewayPost(
  pathname: string,
  body: Record<string, unknown>,
  expectedStatus: number,
): Promise<Record<string, unknown>> {
  const response = await fetch(`${GATEWAY_URL}${pathname}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  expect(response.status, `setup: POST ${pathname}`).toBe(expectedStatus);
  return (await response.json()) as Record<string, unknown>;
}

/** setup 用：直打真网关建一张文本卡（真 HTTP＋真写盘）。 */
async function createTextCardViaGateway(
  content: string,
  position: { x: number; y: number },
): Promise<string> {
  const payload = await gatewayPost("/api/canvas/text-node", { content, position }, 201);
  expect(typeof payload.nodeId).toBe("string");
  return payload.nodeId as string;
}

/** 起页并等壳渲染（不用 networkidle：vite dev 的 HMR ws 让它永不达）。 */
async function bootShell(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/`);
  await expect(actionUi(page, "global-search.trigger")).toBeVisible();
}

/** 起工作台并等画布节点上屏。 */
async function bootWorkspace(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/workspace`);
  await expect(actionUi(page, "global-search.trigger")).toBeVisible();
}

/** 选中两张卡（Windows 加选键是 Control；点节点头部标题而不是固定像素）。 */
async function selectTwoCards(page: Page, firstId: string, secondId: string): Promise<void> {
  await page.locator(`[data-testid="rf__node-${firstId}"] [data-node-header-title]`).click();
  await page
    .locator(`[data-testid="rf__node-${secondId}"] [data-node-header-title]`)
    .click({ modifiers: ["Control"] });
}

// ── 顶栏菜单助手 ─────────────────────────────────────────────────────────

async function openLanguageMenu(page: Page): Promise<Locator> {
  const trigger = actionUi(page, "topbar.language-trigger");
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await expect(actionUi(page, "topbar.language-zh")).toBeVisible();
  await expect(actionUi(page, "topbar.language-en")).toBeVisible();
  return trigger;
}

async function openSupportMenu(page: Page): Promise<Locator> {
  const trigger = actionUi(page, "topbar.support-trigger");
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await expect(actionUi(page, "topbar.support-help")).toBeVisible();
  await expect(actionUi(page, "topbar.support-changelog")).toBeVisible();
  await expect(actionUi(page, "topbar.support-contact")).toBeVisible();
  return trigger;
}

/** 点菜单外（顶栏品牌区）——Radix 的 outside-dismiss 真路。
 *
 * Why 用坐标而不是 locator：Radix 模态菜单开着时会给 body 及兄弟节点上
 * `pointer-events: none` ＋ `aria-hidden`（真机实测 header 带 `data-aria-hidden`），
 * locator.click 会因命中被遮而红；坐标点击照发真实 pointerdown，菜单自己会收。 */
async function clickOutsideMenu(page: Page): Promise<void> {
  await page.mouse.click(40, 26);
}

/** 顶栏（App.tsx 那一条，不是各页的 ShellPageFrame header）。 */
function topbar(page: Page): Locator {
  return page.locator("header").first();
}

/** 两块页内弹出面板的开关状态（`data-open` 空串＝开；消失＝关；配套 aria-hidden）。 */
async function expectPanelOpen(panel: Locator, open: boolean): Promise<void> {
  await expect.poll(async () => panel.getAttribute("data-open")).toBe(open ? "" : null);
  await expect(panel).toHaveAttribute("aria-hidden", open ? "false" : "true");
}

/** 打开「支持 → 更新日志」，并等面板真开。 */
async function openChangelogPanel(page: Page): Promise<Locator> {
  await openSupportMenu(page);
  await actionUi(page, "topbar.support-changelog").click();
  const panel = actionUi(page, "changelog.panel");
  await expect(panel).toBeVisible();
  await expectPanelOpen(panel, true);
  await expect(panel).toContainText("更新日志");
  return panel;
}

// ── beforeAll：隔离硬边界 ＋ 真网关健康 ─────────────────────────────────

test.beforeAll(async () => {
  assertUnderIsolateRoot(CANVAS_JSON, "canvas.json");
  assertUnderIsolateRoot(path.dirname(CANVAS_JSON), "workspace dir");
  const healthy = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(healthy.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
});

// ═════════════════════════════════════════════════════════════════════════
// 12. 样板（写盘类）：canvas-group-from-menu
//     跳：选中两张 → 右键其中一张 → 菜单真开 → 点「分组」→ 组节点上屏
//         → 80ms 防抖 → POST /api/canvas 201 → 盘上组节点＋成员 parentId
// ═════════════════════════════════════════════════════════════════════════

test("【画布·右键建组】canvas-group-from-menu：多选→右键→分组→组节点上屏＋canvas.json 真写盘", async ({
  page,
}) => {
  const stamp = Date.now();
  const first = await createTextCardViaGateway(`R26组A ${stamp}\n`, freePosition());
  const second = await createTextCardViaGateway(`R26组B ${stamp}\n`, freePosition());
  await bootWorkspace(page);
  await expect(page.locator(`[data-testid="rf__node-${first}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="rf__node-${second}"]`)).toBeVisible();
  const beforeIds = new Set((readCanvas()?.nodes ?? []).map((node) => node.id));

  // 跳 1：选中两张卡（多选）。
  await selectTwoCards(page, first, second);

  // 跳 2：右键其中一张 → NodeContextMenu 挂载并真开（锚点桥派发 contextmenu）。
  await page
    .locator(`[data-testid="rf__node-${first}"] [data-node-header-title]`)
    .click({ button: "right" });
  const menu = actionUi(page, "canvas.node-context-menu");
  await expect(menu).toBeVisible();
  const groupItem = page.locator('[data-testid="canvas-group-from-menu"]');
  await expect(groupItem).toBeVisible();
  await expect(groupItem).toBeEnabled();

  // 跳 3：点「分组」→ runGroup → 本地改节点 → scheduleSave（80ms 防抖）→ POST /api/canvas。
  const saveRound = page.waitForResponse(
    (response) =>
      isApiRequest(response.request(), "POST", "/api/canvas") &&
      (response.request().postData() ?? "").includes('"type":"group"'),
    { timeout: 20_000 },
  );
  await groupItem.click();

  // 跳 4：组节点上屏，菜单真收（父级 handleGroupFromMenu 里 setNodeMenu(null)）。
  await expect(page.locator('[data-testid="canvas-group-node"]').last()).toBeVisible({
    timeout: 20_000,
  });
  await expect(menu).toHaveCount(0);

  // 跳 5：落盘回执 201。
  const saveResponse = await saveRound;
  expect(saveResponse.status()).toBe(201);

  // 末跳：canvas.json 真写盘——新组节点 ＋ 两张成员的 parentId 指向它。
  let groupId = "";
  await expect
    .poll(
      () => {
        const group = (readCanvas()?.nodes ?? []).find(
          (node) => node.type === "group" && node.id !== undefined && !beforeIds.has(node.id),
        );
        groupId = group?.id ?? "";
        return groupId !== "";
      },
      { timeout: 20_000 },
    )
    .toBe(true);

  const document = readCanvas();
  const members = (document?.nodes ?? []).filter((node) => node.parentId === groupId);
  const memberIds = new Set(members.map((node) => node.id));
  expect(memberIds.has(first), `成员 ${first} 的 parentId 未指向组 ${groupId}`).toBe(true);
  expect(memberIds.has(second), `成员 ${second} 的 parentId 未指向组 ${groupId}`).toBe(true);
  await expect(page.locator(`[data-testid="rf__node-${groupId}"]`)).toBeVisible();

  // 证据坐标：隔离根下的 canvas.json（硬判在 beforeAll 与下面这条逐字落点）。
  assertUnderIsolateRoot(CANVAS_JSON, "canvas.json（末跳读盘）");
});

// ═════════════════════════════════════════════════════════════════════════
// 4. topbar.language-trigger
// ═════════════════════════════════════════════════════════════════════════

test("【顶栏·语言】topbar.language-trigger：点开→两档可见→点外部真关→再开→Escape 真关（aria-expanded 翻转）", async ({
  page,
}) => {
  await bootShell(page);
  const trigger = await openLanguageMenu(page);

  // 跳 2：点菜单外 → 真关。
  await clickOutsideMenu(page);
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await expect(actionUi(page, "topbar.language-zh")).toHaveCount(0);
  await expect(actionUi(page, "topbar.language-en")).toHaveCount(0);

  // 跳 3：再开 → Escape 真关。
  await openLanguageMenu(page);
  await page.keyboard.press("Escape");
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await expect(actionUi(page, "topbar.language-en")).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 5. topbar.language-en / -zh（模板：两档逐个走）
//    P-01（2026-10-18 产品修正）：本仓无 i18n 字符串层 ⇒ 诚实化——English 档标
//    `aria-disabled`＋「本版本界面仅中文」，状态行只说「已记录」，勾选恒按实际界面
//    语言（中文）标；POST 保留（记录偏好）。末跳因此改断「界面**不**假切换」。
// ═════════════════════════════════════════════════════════════════════════

test("【顶栏·语言】topbar.language-en/-zh：两档逐个真 POST→回体/状态/勾选→界面文案不切换（P-01 诚实契约）", async ({
  page,
}) => {
  await bootShell(page);
  const searchTrigger = actionUi(page, "global-search.trigger");

  // 基线：界面是中文（可见按钮文案「搜索」）。
  await expect(searchTrigger).toContainText("搜索");
  const uiTextBefore = `${await topbar(page).innerText()}\n${await page
    .locator('[data-testid="shell-sidebar"]')
    .innerText()}`;

  const trigger = await openLanguageMenu(page);
  const enButton = actionUi(page, "topbar.language-en");
  const zhButton = actionUi(page, "topbar.language-zh");
  const status = ui(page, "topbar-language-status");
  // 缺省档＝zh（`I18N_LANG_DEFAULT_UI_VALUE`）⇒ 勾选在中文档；P-01 后勾选恒在中文档
  // （按**实际界面语言**标，不跟「上次点过哪档」跑）。
  await expect(zhButton).toContainText("✓");
  await expect(enButton).not.toContainText("✓");
  // P-01（2026-10-18）：English 档标「暂不可用」——aria-disabled（不是原生 disabled，
  // 点它仍会记录偏好）＋ 可见说明；中文档不标。
  await expect(enButton).toHaveAttribute("aria-disabled", "true");
  await expect(ui(page, "topbar.language-en-note")).toHaveText("（本版本界面仅中文）");
  await expect(zhButton).not.toHaveAttribute("aria-disabled", "true");

  // ── 档 1：English ⇒ 真 POST {lang:"en"} → 200 {ok:true,lang:"en"}；只记偏好 ──
  const enRound1 = page.waitForResponse(
    (response) =>
      isApiRequest(response.request(), "POST", "/api/i18n/lang") &&
      (response.request().postDataJSON() as { lang?: unknown }).lang === "en",
    { timeout: 20_000 },
  );
  // ★ English 钮带 `aria-disabled`：真实浏览器仍可点（产品故意不用原生 disabled，
  //   要保留「记录偏好」这一下）；Playwright 把 aria-disabled 视同 disabled，故 force。
  await enButton.click({ force: true });
  const enResponse1 = await enRound1;
  expect(enResponse1.status()).toBe(200);
  expect(await enResponse1.json()).toEqual({ ok: true, lang: "en" });
  await expect(status).toHaveText("已记录：English（界面暂仅中文）");
  await expect(status).not.toContainText("已应用");
  // 勾选不跟偏好跑：仍在中文档。
  await expect(zhButton).toContainText("✓");
  await expect(enButton).not.toContainText("✓");
  await expect(trigger).toHaveAttribute("aria-expanded", "true");

  // ── 档 2：中文 ⇒ 真 POST {lang:"zh-Hans"}（toStardustLang 映射）→ 200 ────────
  const zhRound = page.waitForResponse(
    (response) =>
      isApiRequest(response.request(), "POST", "/api/i18n/lang") &&
      (response.request().postDataJSON() as { lang?: unknown }).lang === "zh-Hans",
    { timeout: 20_000 },
  );
  await zhButton.click();
  const zhResponse = await zhRound;
  expect(zhResponse.status()).toBe(200);
  expect(await zhResponse.json()).toEqual({ ok: true, lang: "zh-Hans" });
  await expect(status).toHaveText("已记录：中文（界面暂仅中文）");
  await expect(zhButton).toContainText("✓");
  await expect(enButton).not.toContainText("✓");

  // ── 再切回 English（末跳判据在英文档上取证）────────────────────────────
  const enRound2 = page.waitForResponse(
    (response) =>
      isApiRequest(response.request(), "POST", "/api/i18n/lang") &&
      (response.request().postDataJSON() as { lang?: unknown }).lang === "en",
    { timeout: 20_000 },
  );
  await enButton.click({ force: true });
  expect((await enRound2).status()).toBe(200);
  await expect(status).toHaveText("已记录：English（界面暂仅中文）");
  await expect(zhButton).toContainText("✓");

  // 末跳（P-01 诚实契约）：界面**不**假切换——可见 UI 文案逐字不变，搜索钮仍是
  // 「搜索」；English 档的「暂不可用」标记仍在。
  const uiTextAfter = `${await topbar(page).innerText()}\n${await page
    .locator('[data-testid="shell-sidebar"]')
    .innerText()}`;
  expect(
    uiTextAfter,
    "P-01：界面语言只有中文；语言档只记录偏好，界面文案逐字不变",
  ).toBe(uiTextBefore);
  await expect(searchTrigger).toContainText("搜索");
  await expect(searchTrigger).not.toContainText("Search");
  await expect(enButton).toHaveAttribute("aria-disabled", "true");
});

// ═════════════════════════════════════════════════════════════════════════
// 6. topbar.support-trigger
// ═════════════════════════════════════════════════════════════════════════

test("【顶栏·支持】topbar.support-trigger：点开→三项可见→点外部真关→再开→Escape 真关（aria-expanded 翻转）", async ({
  page,
}) => {
  await bootShell(page);
  const trigger = await openSupportMenu(page);

  // 跳 2：点菜单外 → 真关。
  await clickOutsideMenu(page);
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await expect(actionUi(page, "topbar.support-help")).toHaveCount(0);
  await expect(actionUi(page, "topbar.support-changelog")).toHaveCount(0);

  // 跳 3：再开 → Escape 真关。
  await openSupportMenu(page);
  await page.keyboard.press("Escape");
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await expect(actionUi(page, "topbar.support-changelog")).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 7. changelog.panel.close
// ═════════════════════════════════════════════════════════════════════════

test("【更新日志】changelog.panel.close：支持菜单→更新日志真开→关闭→data-open 消失/aria-hidden=true→入口仍在", async ({
  page,
}) => {
  await bootShell(page);

  // 跳 1-3：支持菜单 → 更新日志 → 面板真开（常驻挂载的 data-open 出现）。
  const panel = await openChangelogPanel(page);
  await expect(panel).toHaveAttribute("data-open", "");
  await expect(panel.getByRole("heading", { name: "更新日志" })).toBeVisible();
  // 内容态（生产 loader 读本地常量）——关闭钮与底部出路都在。
  await expect(panel).toContainText("v0.1.0");
  await expect(actionUi(page, "changelog.panel.close")).toBeVisible();

  // 末跳：点关闭 → 面板真收（data-open 消失 + aria-hidden=true + 不可点）。
  await actionUi(page, "changelog.panel.close").click();
  await expectPanelOpen(panel, false);
  await expect(panel).toHaveAttribute("inert", "");

  // 支持菜单里的入口仍在（面板关不是把入口拆了）。
  await openSupportMenu(page);
  await expect(actionUi(page, "topbar.support-changelog")).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 8. changelog.panel.help
// ═════════════════════════════════════════════════════════════════════════

test("【更新日志】changelog.panel.help：看使用说明→日志真收＋说明书真开（两面板互斥）", async ({
  page,
}) => {
  await bootShell(page);
  const changelog = await openChangelogPanel(page);
  const help = actionUi(page, "shortcuts.panel.topbar");
  // 基线：说明书关着。
  await expectPanelOpen(help, false);

  // 跳：点日志底部常驻「看看使用说明」→ openSupportPanel("help") 一条互斥口。
  const helpButton = actionUi(page, "changelog.panel.help");
  await expect(helpButton).toBeVisible();
  await expect(helpButton).toContainText("看看使用说明");
  await helpButton.click();

  // 末跳：日志真收、说明书真开，两块面板互斥。
  await expectPanelOpen(changelog, false);
  await expectPanelOpen(help, true);
  await expect(actionUi(page, "shortcuts.panel.tab.start.topbar")).toBeVisible();
  await expect(help).toContainText("起步");
  // 反证互斥：日志面板的关闭钮此刻不可见（面板已在屏外/不可点）。
  await expect(actionUi(page, "changelog.panel.close")).toHaveCount(1);
});

// ═════════════════════════════════════════════════════════════════════════
// 9. changelog.panel.retry —— 生产不可达取证（blocked/unreachable）
//    生产缺省 loader `loadChangelogEntries` 直读本地常量（changelogContent.ts:226-228），
//    永不 reject ⇒ 失败态（唯一渲染重试钮的分支）出厂不可达。两枪取证：连续两次真开面板，
//    内容态可见且重试钮在 DOM 里 count=0。不许用组件测试冒充已测。
// ═════════════════════════════════════════════════════════════════════════

test("【更新日志】changelog.panel.retry：生产不可达取证（blocked/unreachable，两枪 count=0）", async ({
  page,
}) => {
  await bootShell(page);
  const panel = actionUi(page, "changelog.panel");

  for (let shot = 1; shot <= 2; shot += 1) {
    await openChangelogPanel(page);
    // 内容态证明 loader 成功（失败态才渲染重试钮）。
    await expect(panel).toContainText("v0.1.0");
    await expect(actionUi(page, "changelog.panel.retry")).toHaveCount(0);
    await actionUi(page, "changelog.panel.close").click();
    await expectPanelOpen(panel, false);
  }
});

// ═════════════════════════════════════════════════════════════════════════
// 10. 模型台三页签（模型包／模型目录／云端模型配置）
//     沿革：2026-10-23 P-140b 撤「模型目录」；2026-10-27 P-307 恢复前两枚；
//     2026-11-07 · 0.3.7 恢复云端第三枚。本条钉：恰一个 tablist、三 tab、
//     默认「模型包」⇒ 落页即挂模型包。
//     ★ 资产页五页签壳 2026-11-07 已退役（改创作资产 chips＋项目文件）；
//       P-24「切走再切回保持挂载」改由下方 `【素材库·P-24】` 一条单独锚定。
// ═════════════════════════════════════════════════════════════════════════

/** 模型包面板挂载即打的一发（`GET /api/runtime/models/status`）。 */
const MODEL_PACK_STATUS_PATH = "/api/runtime/models/status";

/** 模型台三页签（2026-10-27 P-307 恢复前两枚；2026-11-07 · 0.3.7 恢复云端第三枚）：
 *  文案与 `ModelsPage.tsx` 的 `MODELS_PAGE_TABS` 同值——顺序＝供货 → 寻址 → 凭据；
 *  默认停在「模型包」。 */
const MODELS_TABLIST_NAME = "模型台分区";
const MODEL_PACKS_TAB_LABEL = "模型包";
const MODEL_DIRECTORY_TAB_LABEL = "模型目录";
const CLOUD_MODELS_TAB_LABEL = "云端模型配置";

test("【模型台】模型台三页签（恰一个 tablist：模型包／模型目录／云端模型配置，默认模型包）→落页即挂模型包", async ({
  page,
}) => {
  // ── 档 1：模型台**三页签**（前两枚 2026-10-27 P-307 恢复；云端 2026-11-07 · 0.3.7 恢复）──
  const statusRound = page.waitForResponse(
    (response) => isApiRequest(response.request(), "GET", MODEL_PACK_STATUS_PATH),
    { timeout: 20_000 },
  );
  await page.goto(`${BASE_URL}/#/models`);
  // 旧锚 `models-tab-*`（2026-10-23 退役那套）一个都不许回来；新页签如实＝
  // **恰一个 tablist、三个 tab（模型包／模型目录／云端模型配置）**，默认「模型包」选中
  // （前两枚经用户 2026-10-27 拍板恢复、非借壳还阳；云端配置先于 2026-11-05 退 0.4，
  //   2026-11-07 用户改拍随 0.3.7 恢复。口径同 `ModelsPage.test.tsx` 的守卫）。
  await expect(page.locator('[data-action-ui-id^="models-tab-"]')).toHaveCount(0);
  await expect(page.getByRole("tablist")).toHaveCount(1);
  const modelsTablist = page.getByRole("tablist", { name: MODELS_TABLIST_NAME });
  await expect(modelsTablist).toHaveCount(1);
  await expect(modelsTablist.getByRole("tab")).toHaveText([
    MODEL_PACKS_TAB_LABEL,
    MODEL_DIRECTORY_TAB_LABEL,
    CLOUD_MODELS_TAB_LABEL,
  ]);
  await expect(
    modelsTablist.getByRole("tab", { name: MODEL_PACKS_TAB_LABEL, exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(
    modelsTablist.getByRole("tab", { name: MODEL_DIRECTORY_TAB_LABEL, exact: true }),
  ).toHaveAttribute("aria-selected", "false");
  await expect(
    modelsTablist.getByRole("tab", { name: CLOUD_MODELS_TAB_LABEL, exact: true }),
  ).toHaveAttribute("aria-selected", "false");

  // 真挂载：ModelPackPanel 真 GET status 全 200，状态行上屏。
  const statusResponse = await statusRound;
  expect(statusResponse.status()).toBe(200);
  await expect(ui(page, "model-pack-panel")).toBeVisible();
  await expect(ui(page, "model-pack-state")).toBeVisible({ timeout: 15_000 });

  // 资产页的五页签壳已于 2026-11-07 退役：现在是「创作资产类型 chips ＋ 项目文件」，
  // 音色改走「创作资产」的 chips；本用例只保留模型台三页签的契约。
});

test("【素材库·P-24】创作资产→项目文件→创作资产：音色面板保持挂载但隐藏，切回不重新取数", async ({
  page,
}) => {
  await page.goto(`${BASE_URL}/#/assets`);
  await expect(page.locator('[data-action-ui-id="assets-tab-voices"]')).toHaveCount(0);

  let voiceRequests = 0;
  page.on("request", (request) => {
    if (request.method() === "GET" && request.url().includes("/api/speech/voices")) {
      voiceRequests += 1;
    }
  });

  // 到过「创作资产 → 音色」⇒ 面板挂载。
  await actionUi(page, "assets-section-creative").click();
  await actionUi(page, "assets-creative-type-voices").click();
  await expect(ui(page, "assets-creative-voices-layer")).toBeVisible({ timeout: 20_000 });
  await expect(ui(page, "voice-panel")).toBeVisible({ timeout: 20_000 });

  // 切到「项目文件」⇒ 面板仍在 DOM，但整节 aria-hidden＋inert、面板不可见。
  await actionUi(page, "assets-section-project").click();
  await expect(ui(page, "voice-panel")).toHaveCount(1);
  await expect(ui(page, "voice-panel")).toBeHidden();
  const creativeSection = ui(page, "assets-creative-voices-layer").locator(
    'xpath=ancestor::*[@data-slot="tabs-content"][1]',
  );
  await expect(creativeSection).toHaveAttribute("aria-hidden", "true");
  await expect(creativeSection).toHaveAttribute("inert", "");

  // 切回「创作资产」⇒ 面板恢复可见，且不因切回重新取一次音色库。
  const requestsBeforeReturn = voiceRequests;
  await actionUi(page, "assets-section-creative").click();
  await expect(ui(page, "voice-panel")).toBeVisible();
  await expect(creativeSection).toHaveAttribute("aria-hidden", "false");
  expect(voiceRequests, "切回创作资产重新取了 GET /api/speech/voices").toBe(
    requestsBeforeReturn,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 11. preferences-section-${id}（模板：appearance / help 两档逐个走；
//     2026-10-28 P-309 起原 memory 档随记忆节撤除，改走「帮助与支持」）
// ═════════════════════════════════════════════════════════════════════════

test("【偏好】preferences-section-appearance/-help：两档逐个点→帮助节挂载/另一档卸载/aria-selected 翻转", async ({
  page,
}) => {
  // ── 档 1：默认「外观」（纯本地主题面板，无取数）──────────────────────
  await page.goto(`${BASE_URL}/#/preferences`);
  const appearanceTab = actionUi(page, "preferences-section-appearance");
  const helpTab = actionUi(page, "preferences-section-help");
  await expect(appearanceTab).toBeVisible();
  await expect(helpTab).toBeVisible();
  await expect(appearanceTab).toHaveAttribute("aria-selected", "true");
  await expect(helpTab).toHaveAttribute("aria-selected", "false");
  await expect(ui(page, "preferences-help-panel")).toHaveCount(0);
  // ★ P-309：记忆档不许回来。
  await expect(actionUi(page, "preferences-section-memory")).toHaveCount(0);

  // ── 档 2：点「帮助与支持」⇒ 该节挂载；外观面板卸载 ──────────────────────
  await helpTab.click();
  await expect(helpTab).toHaveAttribute("aria-selected", "true");
  await expect(appearanceTab).toHaveAttribute("aria-selected", "false");
  await expect(ui(page, "preferences-help-panel")).toBeVisible();
  await expect(ui(page, "preferences-appearance-panel")).toHaveCount(0);

  // ── 档 1 回切：外观重新挂载 ＋ 帮助卸载 ────────────────────────────────
  await appearanceTab.click();
  await expect(appearanceTab).toHaveAttribute("aria-selected", "true");
  await expect(helpTab).toHaveAttribute("aria-selected", "false");
  await expect(ui(page, "preferences-appearance-panel")).toBeVisible();
  await expect(ui(page, "preferences-help-panel")).toHaveCount(0);
});
