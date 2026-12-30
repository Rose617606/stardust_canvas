/**
 * W-427 · project-assets-anchor-submit —— 真机 e2e（独立件；不改既有 spec）
 *
 * 台账行（《控件台账》（内部文档，不入本仓），2026-10-20 状态＝「部分（假 client；真机未验）」）：
 * | W-427 | `project-assets-anchor-submit` | 补坐标 | 4 |
 * | 第一跳 | `ProjectAssetsPanel.tsx` 的 `runAnchor`（路径输入 → 「锚定」钮） |
 * | 出网 | `projectAssetsApi.ts` 的 `anchorProjectAssets` → `POST /api/files/anchor-project-asset` |
 * | 后端 | `server/routers/project_assets.py` 的 `anchor_project_asset_route`（201）→
 *   `canvas/project_assets.py` 的 `anchor_project_assets` → `anchor_one_project_asset` |
 * | 末跳 | 工作区 `.stardust/project-assets/` 落盘（硬链接/复制）＋ 201 回执 |
 *
 * ## 本件覆盖（2 条）
 * 1. 成功支（W-427 本体）：填**真实绝对路径** → 点「锚定」→ POST 体 `{items:[{path}]}`
 *    → 201 `{ok:true, anchored:[{path, filename}]}` → 锚点文件真落盘且**逐字节**等于源
 *    → 回执行（文件名＋路径）上屏 → 再点「搜索」→ 真
 *    `GET /api/files/project-asset-mention-search?q=&limit=50` 200 → 候选行
 *    （名字/类型/路径）上屏（列表渲染）。
 * 2. 失败回执支：不存在的绝对路径 → 真后端逐条 `errors[]`（201 批回执）
 *    → 错误句「“<path>”导入失败：<error>」上屏（不静默）。
 *
 * ## 真实环境（不 mock 客户端、不用 `page.route` 造响应）
 * - 真服务：`server.entry.main`（不是 `create_app`）；
 * - 真 vite：`/canvas-api` 代理把浏览器请求转进真网关；
 * - 真隔离根：fixture 与锚点都在 `E2E_ISOLATION_ROOT` 下（写前 `assertUnderIsolationRoot`）；
 * - 真 HTTP：每个 `waitForResponse` 谓词都带本次 `RUN_TAG`／本次路径身份；
 * - 真盘：锚点按字节回读，断言与源 fixture 相同。
 *
 * ## 运行命令（独立端口；同一隔离根连跑两跑、不清库）
 * ```
 * MSYS_NO_PATHCONV=1 E2E_BASE_URL="http://localhost:5317" \
 *   E2E_GATEWAY_URL="http://127.0.0.1:8827" \
 *   E2E_CANVAS_JSON="$ROOT/ws/canvas.json" E2E_ISOLATION_ROOT="$ROOT" \
 *   E2E_LOG_FILE="$ROOT/logs/backend.log" \
 *   npx playwright test controls/project-assets-real.spec.ts --config=./playwright.config.ts
 * ```
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { expect, test, type Page, type Response } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated W-427 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const LOG_FILE = requireEnv("E2E_LOG_FILE");

const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const FIXTURE_DIR = path.join(WORKSPACE_DIR, "w427-fixtures");
const ANCHOR_RELATIVE_DIR = ".stardust/project-assets";

/** 本进程唯一标签：文件名、搜索词、请求谓词都靠它区分两跑。 */
const RUN_TAG = `${Date.now().toString(36).slice(-6)}${crypto.randomUUID().slice(0, 2)}`;

/** 1×1 PNG（与 gap-voice-project-assets 同一份最小 fixture）。 */
const TINY_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

test.setTimeout(120_000);

// ── 小件 ───────────────────────────────────────────────────────────────

function actionUi(page: Page, actionId: string) {
  return page.locator(`[data-action-ui-id="${actionId}"]`);
}

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  return pathname.startsWith("/canvas-api") ? pathname.slice("/canvas-api".length) : pathname;
}

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the W-427 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside the isolated root.",
    );
  }
}

/** 进「素材库」→「项目资产」页签，等面板两段可寻址（页签是首次点开才挂，P-24）。 */
async function bootProjectAssetsTab(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/assets`);
  await actionUi(page, "assets-tab-project-assets").click();
  await expect(page.getByLabel("在项目资产中搜索")).toBeVisible();
  await expect(page.getByLabel("文件绝对路径")).toBeVisible();
}

function writePngFixture(target: string): void {
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, Buffer.from(TINY_PNG_BASE64, "base64"));
}

function isAnchorSubmit(response: Response): boolean {
  return (
    response.request().method() === "POST" &&
    gatewayPath(response.url()) === "/api/files/anchor-project-asset"
  );
}

function isMentionSearch(response: Response): boolean {
  if (response.request().method() !== "GET") return false;
  if (gatewayPath(response.url()) !== "/api/files/project-asset-mention-search") return false;
  return new URL(response.url()).searchParams.get("q") === RUN_TAG;
}

// ── 套件级准备（只读核对，不写盘）──────────────────────────────────────

test.beforeAll(() => {
  assertUnderIsolationRoot(WORKSPACE_DIR, "workspace dir");
  assertUnderIsolationRoot(LOG_FILE, "gateway log file");
  assertUnderIsolationRoot(FIXTURE_DIR, "fixture dir");
});

// ═════════════════════════════════════════════════════════════════════════
// W-427 成功支：锚定 → 201 → 落盘 → 回执行 → 搜索候选行
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库/项目资产】W-427 project-assets-anchor-submit：绝对路径→POST 201→锚点逐字节落盘→回执行上屏→搜索候选行上屏", async ({
  page,
}) => {
  const fileName = `w427-${RUN_TAG}.png`;
  const fixtureAbs = path.join(FIXTURE_DIR, fileName);
  writePngFixture(fixtureAbs);
  assertUnderIsolationRoot(fixtureAbs, "anchor source fixture");
  const sourceBytes = fs.readFileSync(fixtureAbs);
  expect(sourceBytes.length).toBeGreaterThan(0);

  // 跳 0：进「素材库」→「项目资产」页签（面板两段挂上）。
  await bootProjectAssetsTab(page);

  // 跳 1：空白路径 ⇒ 锚定钮禁用；填真实绝对路径 ⇒ 解禁（onChange → state）。
  const anchorButton = page.getByRole("button", { name: "锚定", exact: true });
  const pathInput = page.getByLabel("文件绝对路径");
  await expect(anchorButton).toBeDisabled();
  await pathInput.fill(fixtureAbs);
  await expect(pathInput).toHaveValue(fixtureAbs);
  await expect(anchorButton).toBeEnabled();

  // 跳 2：点「锚定」→ POST /api/files/anchor-project-asset，体只有本次 items 支。
  const postResponse = page.waitForResponse(isAnchorSubmit);
  await anchorButton.click();
  const response = await postResponse;
  expect(response.request().postDataJSON()).toEqual({ items: [{ path: fixtureAbs }] });

  // 跳 3（末跳·接口）：201 {ok:true, anchored:[{path, filename}]}，无 errors 键。
  const text = await response.text();
  expect(response.status(), `POST /api/files/anchor-project-asset -> ${text}`).toBe(201);
  const payload = JSON.parse(text) as {
    ok?: boolean;
    anchored?: Array<{ path?: string; filename?: string }>;
    errors?: unknown;
  };
  expect(payload.ok).toBe(true);
  expect(payload.errors).toBeUndefined();
  expect(payload.anchored).toHaveLength(1);
  const anchored = payload.anchored?.[0];
  expect(anchored?.filename).toBe(fileName);
  const expectedAnchorRel = `${ANCHOR_RELATIVE_DIR}/${fileName}`;
  expect(anchored?.path).toBe(expectedAnchorRel);

  // 跳 4（末跳·盘）：锚点文件真落盘，内容逐字节等于源 fixture。
  const anchorAbs = path.join(WORKSPACE_DIR, ...expectedAnchorRel.split("/"));
  assertUnderIsolationRoot(anchorAbs, "anchored file");
  await expect.poll(() => fs.existsSync(anchorAbs), { timeout: 10_000 }).toBe(true);
  expect(fs.statSync(anchorAbs).isFile()).toBe(true);
  expect(fs.readFileSync(anchorAbs).equals(sourceBytes)).toBe(true);

  // 跳 5（末跳·UI）：锚定回执行（文件名＋锚点相对路径）上屏。
  const anchorSection = page.locator("section").filter({ hasText: "挂接到 agent" });
  const anchorRow = anchorSection.locator("li").filter({ hasText: expectedAnchorRel });
  await expect(anchorRow).toBeVisible();
  await expect(anchorRow.getByText(fileName, { exact: true })).toBeVisible();

  // 跳 6：真实列表渲染——填本次 RUN_TAG → 点「搜索」→ 真 GET 200。
  const searchInput = page.getByLabel("在项目资产中搜索");
  await searchInput.fill(RUN_TAG);
  await expect(searchInput).toHaveValue(RUN_TAG);
  const searchResponse = page.waitForResponse(isMentionSearch);
  await page.getByRole("button", { name: "搜索", exact: true }).click();
  const listResponse = await searchResponse;
  const listText = await listResponse.text();
  expect(
    listResponse.status(),
    `GET /api/files/project-asset-mention-search -> ${listText}`,
  ).toBe(200);
  const searchBody = JSON.parse(listText) as {
    items?: Array<{ name?: string; path?: string; kind?: string }>;
    truncated?: boolean;
  };
  expect(searchBody.truncated).toBe(false);
  const matched = searchBody.items?.find((item) => item.name === fileName);
  expect(matched?.path, `search body=${listText}`).toBe(expectedAnchorRel);
  expect(matched?.kind).toBe("image");

  // 跳 7（末跳·UI）：候选列表容器与首行上屏，行内含名字/类型/路径。
  await expect(actionUi(page, "asset-mention-list")).toBeVisible();
  const firstRow = actionUi(page, "asset-mention-row-0");
  await expect(firstRow).toBeVisible();
  await expect(firstRow).toContainText(fileName);
  await expect(firstRow).toContainText(expectedAnchorRel);
  await expect(firstRow).toContainText("image");
});

// ═════════════════════════════════════════════════════════════════════════
// W-427 失败回执支：真后端逐条 errors[] → 错误句上屏
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库/项目资产】W-427 失败回执：不存在的绝对路径→201 errors[]→「导入失败」句上屏", async ({
  page,
}) => {
  const missingAbs = path.join(FIXTURE_DIR, `w427-missing-${RUN_TAG}.png`);
  assertUnderIsolationRoot(missingAbs, "missing path fixture");
  expect(fs.existsSync(missingAbs)).toBe(false);

  await bootProjectAssetsTab(page);

  const pathInput = page.getByLabel("文件绝对路径");
  await pathInput.fill(missingAbs);
  await expect(pathInput).toHaveValue(missingAbs);

  const postResponse = page.waitForResponse(isAnchorSubmit);
  await page.getByRole("button", { name: "锚定", exact: true }).click();
  const response = await postResponse;
  const text = await response.text();
  expect(response.status(), `POST /api/files/anchor-project-asset -> ${text}`).toBe(201);
  const payload = JSON.parse(text) as {
    ok?: boolean;
    anchored?: unknown[];
    errors?: Array<{ path?: string; error?: string }>;
  };
  // 批回执：整批 ok，逐条失败落 errors（不把整批打成 4xx/5xx）。
  expect(payload.ok).toBe(true);
  expect(payload.anchored).toEqual([]);
  expect(payload.errors).toHaveLength(1);
  expect(payload.errors?.[0]?.path).toBe(missingAbs);
  expect((payload.errors?.[0]?.error ?? "").length).toBeGreaterThan(0);

  // 末跳·UI：错误句上屏（“<path>”导入失败：<error>），且带本次文件名。
  const anchorSection = page.locator("section").filter({ hasText: "挂接到 agent" });
  const errorRow = anchorSection.getByText(/导入失败/).first();
  await expect(errorRow).toBeVisible();
  await expect(errorRow).toContainText(`w427-missing-${RUN_TAG}.png`);
});
