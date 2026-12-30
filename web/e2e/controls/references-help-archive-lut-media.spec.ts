/**
 * 层 2 · 控件全量 · R4（引用 / 帮助 / 归档 / LUT / 媒体播放器）
 *
 * 本文件只覆盖派单里点名的 **15 个控件**（归档 / LUT / 媒体播放器因超出 15 个，
 * 按派单要求留到下一路，未走项在报告里逐条列 `未走`）：
 *
 * | # | 控件 id | 生产坐标（e1 链路行） | 本文件用例 |
 * |---|---|---|---|
 * | 1 | `mention-tab-references` | `web/src/references/ReferencesPanel.tsx:143` | ① |
 * | 2 | `mention-tab-lineage` | `ReferencesPanel.tsx:146` | ② |
 * | 3 | `references-search-submit` | `ReferencesPanel.tsx:160-163`（无埋点 id） | ③ |
 * | 4 | `references-item-checkbox` | `ReferencesPanel.tsx:215-220`（无埋点 id） | ④ |
 * | 5 | `references-check-availability` | `ReferencesPanel.tsx:239-247`（无埋点 id） | ⑤ |
 * | 6 | `references-asset-id` | `ReferencesPanel.tsx:257-262`（无埋点 id） | ⑥ |
 * | 7 | `lineage-section-toggle` | `web/src/references/LineageTree.tsx:261-271` | ⑦ |
 * | 8 | `lineage-depth-toggle` | `LineageTree.tsx:342-349` | ⑧ |
 * | 9 | `lineage-asset-row` | `LineageTree.tsx:218-229`（2026-10-18 P-19 起生产**可点**：`ReferencesPanel` 传 `onSelectAsset`） | ⑨ |
 * | 10 | `canvas.help.trigger`（**2026-10-30 撤除**） | 画布不再挂帮助钮；功能在顶栏「支持」（⑬） | ⑩（反方向：不存在） |
 * | 11 | `shortcuts.panel.close.topbar` | `web/src/help/HelpPanel.tsx` 关闭钮（顶栏实例） | ⑪ |
 * | 12 | `shortcuts.panel.tab.<id>.topbar` | `HelpPanel.tsx` 三页签（顶栏实例） | ⑫（三个分类 id 全走） |
 * | 13 | `topbar.support-help` | `web/src/shell/TopbarSupportMenu.tsx:130` | ⑬ |
 * | 14 | `topbar.support-changelog` | `TopbarSupportMenu.tsx:142` | ⑭ |
 * | 15 | `topbar.support-contact-copy` | `TopbarSupportMenu.tsx:198`（无埋点 id） | ⑮ |
 *
 * ## 真实环境（不 mock）
 * - 真 HTTP → 隔离栈的 `entry.main`（端口 8844）＋ vite（5194），前端请求经 `/canvas-api` 代理。
 * - 真 SQLite：引用搜索读资产中心库（`<E2E_QUEUE_ROOT>/.asset-center`）；
 *   依赖树读工作区库（`<workspace>/.stardust/index.sqlite`）。
 * - 真磁盘：引用可用性检查 `stat` 的是资产中心 blob；本文件在隔离目录里删掉一个
 *   blob 来制造 `missing`（不是 mock 返回码）。
 * - 数据播种全部走**产品自己的公开路由**（`/api/assets/reconcile`、`/api/dependencies`、
 *   `/api/asset-center/*`），不直写 SQLite、不 mock 客户端。
 *
 * ## 定位器口径
 * `testIdAttribute` 在 `playwright.config.ts` 里指向 `data-action-ui-id`，有埋点的控件一律
 * `getByTestId`。**无埋点 id 的控件**（搜索钮 / 勾选框 / 检查钮 / 资产 ID 输入 / 三处折叠 /
 * 资产行 / 复制钮）用「角色 ＋ 可访问名」定位——它们都有 `aria-label` 或按钮文案，属于
 * 用户可见契约，不是按文本猜结构；缺 `data-action-ui-id` 这一笔在报告里单列给 e1。
 *
 * ## 栈的环境变量（由派单命令注入）
 * - `E2E_BASE_URL`：vite 地址（本文件还必须用它起真浏览器探针，见下）
 * - `E2E_GATEWAY_URL`：真网关地址（播种走它）
 * - `E2E_CANVAS_JSON`：工作区里的 canvas.json（工作区根＝它的父目录）
 * - `E2E_QUEUE_ROOT`：`STARDUST_DATA_DIR`（资产中心根＝`<它>/.asset-center`）
 *
 * ## ★ 前端构建期前提：`VITE_SUPPORT_CONTACT`（启动 vite 时注入）——两态都要覆盖
 *
 * ⑮ `topbar.support-contact-copy` 的两种真实形态由**前端构建期**的
 * `VITE_SUPPORT_CONTACT` 决定（`TopbarSupportMenu.tsx` 的 `readContact()` 读
 * `import.meta.env.VITE_SUPPORT_CONTACT`，值在 **vite 启动时**烘焙进 bundle，
 * 测试进程和网关都读不到）：
 *
 * | 启动方式 | 菜单项 | 复制路径 |
 * |---|---|---|
 * | **不带** `VITE_SUPPORT_CONTACT` | `aria-disabled="true"`、文案「联系方式（未配置）」、`pointer-events:none` | **不存在**（没有对话框、没有复制钮） |
 * | **带** `VITE_SUPPORT_CONTACT="<纯文本>"` | 正常菜单项 | 对话框 ＋「复制」→「已复制」→ 2s 回落 |
 *
 * 因此本文件用 **`E2E_SUPPORT_CONTACT_MODE`** 声明这一趟跑的是哪一态（必填，缺失或非法
 * 一律响亮报错）：
 *
 * - `E2E_SUPPORT_CONTACT_MODE=configured` ⇒ 起 vite 时必须带 `VITE_SUPPORT_CONTACT`；
 *   可选 `E2E_SUPPORT_CONTACT_VALUE="<准确文本>"`，给了就逐字断言对话框内容。
 * - `E2E_SUPPORT_CONTACT_MODE=unconfigured` ⇒ 起 vite 时**不带** `VITE_SUPPORT_CONTACT`；
 *   ⑮ 断「菜单项禁用 ＋ 复制钮不出现」。
 *
 * 两条启动命令（vite 段）：
 *
 * ```
 * # 未配置态
 * CANVAS_GATEWAY_URL="http://127.0.0.1:8844" npx vite --port 5194 --strictPort
 * # 已配置态
 * CANVAS_GATEWAY_URL="http://127.0.0.1:8844" VITE_SUPPORT_CONTACT="R4-客服群-8848" \
 *   npx vite --port 5194 --strictPort
 * ```
 *
 * ★ **`R4-客服群-8848` 是为覆盖两态注入的夹具值，不是真实数据**。本机没有真实客服配置
 * （仓库内无 `.env*`、进程环境无 `VITE_SUPPORT_CONTACT`）；将来若有真实配置，以真实值为准
 * 替换这条夹具，并在报告里改口径。**夹具值通过 ≠ 真实环境通过。**
 *
 * 缺前提时不许退化成 30 秒点击超时：`beforeAll` 用真浏览器点开支持菜单，先断
 * 「实际 DOM 形态与声明的 mode 一致」；不一致立刻抛带 mode 与 DOM 读数的错误。
 */

import fs from "node:fs";
import path from "node:path";

import {
  expect,
  test,
  type APIRequestContext,
  type Browser,
  type Locator,
  type Page,
} from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮地失败；绝不回落到用户真实工作区）──────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated R4 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const QUEUE_ROOT = requireEnv("E2E_QUEUE_ROOT");
const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const ASSET_CENTER_ROOT = path.join(QUEUE_ROOT, ".asset-center");

/** ⑮ 的两种前端构建形态（由 vite 启动时是否注入 `VITE_SUPPORT_CONTACT` 决定）。 */
type SupportContactMode = "configured" | "unconfigured";

function requireSupportContactMode(): SupportContactMode {
  // 缺 env ⇒ 整文件跳过（P-426）；**给了但值不合法**仍响亮失败（配置错不是缺省）。
  const raw = (process.env.E2E_SUPPORT_CONTACT_MODE ?? "").trim();
  if (raw === "") {
    test.skip(
      true,
      "缺 E2E_SUPPORT_CONTACT_MODE：本件需要 configured / unconfigured 两种构建形态（见 web/e2e/README.md）",
    );
    return "configured";
  }
  if (raw !== "configured" && raw !== "unconfigured") {
    throw new Error(
      'E2E_SUPPORT_CONTACT_MODE must be "configured" or "unconfigured", got ' +
        JSON.stringify(raw),
    );
  }
  return raw;
}

const SUPPORT_CONTACT_MODE = requireSupportContactMode();

/** 夹具值（两态覆盖用；本机无真实客服配置时以它为准，报告里必须标“夹具值”）。 */
const FIXTURE_SUPPORT_CONTACT = "R4-客服群-8848";

/** 可选：configured 模式下要逐字断言的联系方式文本。 */
const EXPECTED_SUPPORT_CONTACT = (process.env.E2E_SUPPORT_CONTACT_VALUE ?? "").trim();

// ── 播种常量（文件名即断言锚）──────────────────────────────────────────

const ENTITY_NAME = "R4引用实体A";
const REF_AVAILABLE_FILE = "r4-ref-available.txt";
const REF_MISSING_FILE = "r4-ref-missing.txt";
const LINEAGE_CHILD_FILE = "r4-lineage-child.txt";
const LINEAGE_PARENT_A_FILE = "r4-lineage-parent-a.txt";
const LINEAGE_PARENT_B_FILE = "r4-lineage-parent-b.txt";
const LINEAGE_GRANDPARENT_FILE = "r4-lineage-grandparent.txt";
const LINEAGE_DOWNSTREAM_FILE = "r4-lineage-downstream.txt";

/** 只有这两个文件会被挂到资产中心实体上（引用面）。 */
const REFERENCE_FILES = [REF_AVAILABLE_FILE, REF_MISSING_FILE] as const;

/** 依赖边（child ＝ 产物，parent ＝ 输入；角色照 `ASSET_ROLES`）。 */
const SEEDED_EDGES = [
  { child: LINEAGE_CHILD_FILE, parent: LINEAGE_PARENT_A_FILE, role: "source" },
  { child: LINEAGE_CHILD_FILE, parent: LINEAGE_PARENT_B_FILE, role: "init_image" },
  { child: LINEAGE_PARENT_A_FILE, parent: LINEAGE_GRANDPARENT_FILE, role: "source" },
  { child: LINEAGE_DOWNSTREAM_FILE, parent: LINEAGE_CHILD_FILE, role: "source" },
] as const;

// ── 播种产物（模块级，beforeAll 填）─────────────────────────────────────

interface SeedState {
  readonly assetIdByFile: ReadonlyMap<string, string>;
  readonly entityId: string;
  readonly missingAttachmentBlobPath: string;
}

let seed: SeedState;

interface AssetRow {
  readonly id: string;
  readonly path: string;
  readonly name: string;
}

interface AssetListResponse {
  readonly assets: readonly AssetRow[];
}

interface EntityRow {
  readonly id: string;
  readonly name: string;
}

interface EntityListResponse {
  readonly entities: readonly EntityRow[];
}

interface CreatedEntityResponse {
  readonly entity: { readonly id: string };
}

interface CreatedAttachmentResponse {
  readonly attachment: {
    readonly id: string;
    readonly blobPath: string;
    readonly originalFilename: string;
  };
}

interface LineageNode {
  readonly id: number;
  readonly parent_name: string | null;
  readonly child_name: string | null;
  readonly depth?: number;
}

interface LineageResponse {
  readonly nodes: readonly LineageNode[];
}

interface InputsResponse {
  readonly inputs: readonly LineageNode[];
}

// ── HTTP 播种助手（全部走产品自己的公开路由）────────────────────────────

async function writeSeedFile(fileName: string): Promise<void> {
  fs.mkdirSync(WORKSPACE_DIR, { recursive: true });
  fs.writeFileSync(path.join(WORKSPACE_DIR, fileName), `R4 isolated seed: ${fileName}\n`, "utf8");
}

async function listAssets(request: APIRequestContext): Promise<readonly AssetRow[]> {
  const response = await request.get(`${GATEWAY_URL}/api/assets`);
  expect(response.status(), "GET /api/assets 必须 200").toBe(200);
  const body = (await response.json()) as AssetListResponse;
  return body.assets;
}

async function collectDependencyEdges(
  request: APIRequestContext,
  assetId: string,
): Promise<readonly number[]> {
  const ids: number[] = [];
  const endpoints = ["upstream?depth=5", "downstream?depth=5", "inputs"];
  for (const endpoint of endpoints) {
    const response = await request.get(`${GATEWAY_URL}/api/dependencies/${assetId}/${endpoint}`);
    expect(response.status(), `GET ${endpoint} 必须 200`).toBe(200);
    const body = (await response.json()) as LineageResponse & InputsResponse;
    for (const node of [...(body.nodes ?? []), ...(body.inputs ?? [])]) {
      ids.push(node.id);
    }
  }
  return ids;
}

async function deleteEdges(request: APIRequestContext, ids: readonly number[]): Promise<void> {
  for (const id of new Set(ids)) {
    const response = await request.delete(`${GATEWAY_URL}/api/dependencies/${id}`);
    expect(response.status(), `DELETE /api/dependencies/${id} 必须 200`).toBe(200);
  }
}

/**
 * 前端构建期前提探针（⑮ 专用）——同时校验「声明的 mode」与「vite 实际烘焙出的 DOM」一致。
 *
 * `VITE_SUPPORT_CONTACT` 在 **vite 启动时**烘焙进 bundle：测试进程读 `process.env` 读不到它，
 * 网关也没有这条配置。唯一可信的判据是**真浏览器看 DOM**。
 *
 * Why 放在 beforeAll：缺前提/前提与 mode 不符时要在**整文件开跑前**响亮地说出
 * 「缺什么、怎么补」，不许让 ⑮ 退化成 30 秒点击超时（独立复验就是这么红的）。
 */
async function assertSupportContactEnvironment(browser: Browser): Promise<void> {
  const probe = await browser.newPage({ baseURL: BASE_URL });
  try {
    await probe.goto("/#/assets");
    await probe.getByTestId("topbar.support-trigger").click();
    const contactItem = probe.getByTestId("topbar.support-contact");
    try {
      await expect(contactItem).toBeVisible({ timeout: 8000 });
    } catch (error) {
      throw new Error(
        "ENV PREREQUISITE UNKNOWN: 支持菜单里的「联系方式」没有出现——" +
          "先确认 vite 在 " + BASE_URL + " 可用；原始错误：" + String(error),
      );
    }
    const ariaDisabled = await contactItem.getAttribute("aria-disabled");
    const label = ((await contactItem.textContent()) ?? "").trim();
    const pointerEvents = await contactItem.evaluate(
      (element) => getComputedStyle(element).pointerEvents,
    );
    const looksUnconfigured = ariaDisabled === "true" || label.includes("未配置");

    if (SUPPORT_CONTACT_MODE === "unconfigured") {
      if (!looksUnconfigured || pointerEvents !== "none") {
        throw new Error(
          "ENV PREREQUISITE MISMATCH: E2E_SUPPORT_CONTACT_MODE=unconfigured，" +
            "但 vite 显然注入了 VITE_SUPPORT_CONTACT。请**不带** VITE_SUPPORT_CONTACT 重启 vite。" +
            `当前 DOM 文案=${JSON.stringify(label)} aria-disabled=${JSON.stringify(ariaDisabled)} ` +
            `pointer-events=${JSON.stringify(pointerEvents)}`,
        );
      }
      return;
    }

    // configured：DOM 必须是「已配置」形态；纯文本 vs 链接形态在 DOM 上分不出来，
    // 交给 ⑮ 的「对话框 vs 新标签」赛跑去断（那里会给出定向错误）。
    if (looksUnconfigured) {
      throw new Error(
        "ENV PREREQUISITE MISSING: E2E_SUPPORT_CONTACT_MODE=configured，但 vite 没注入 " +
          `VITE_SUPPORT_CONTACT。请用 VITE_SUPPORT_CONTACT="${FIXTURE_SUPPORT_CONTACT}" ` +
          "（夹具值）或真实配置重启 vite。" +
          `当前 DOM 文案=${JSON.stringify(label)} aria-disabled=${JSON.stringify(ariaDisabled)}`,
      );
    }
  } finally {
    await probe.close();
  }
}

test.beforeAll(async ({ request, browser }) => {
  // 0) 环境前提（前端构建期）：缺了立刻响，不拖到 ⑮ 的超时。
  await assertSupportContactEnvironment(browser);

  // 1) 工作区落真文件——`/api/assets/reconcile` 会把它们入册（真磁盘 + 真 SQLite）。
  for (const fileName of [
    ...REFERENCE_FILES,
    LINEAGE_CHILD_FILE,
    LINEAGE_PARENT_A_FILE,
    LINEAGE_PARENT_B_FILE,
    LINEAGE_GRANDPARENT_FILE,
    LINEAGE_DOWNSTREAM_FILE,
  ]) {
    await writeSeedFile(fileName);
  }
  const reconcile = await request.post(`${GATEWAY_URL}/api/assets/reconcile`);
  expect(reconcile.status(), "POST /api/assets/reconcile 必须 201").toBe(201);

  const assets = await listAssets(request);
  const assetIdByFile = new Map<string, string>();
  for (const asset of assets) {
    assetIdByFile.set(asset.path.split("/").pop() ?? asset.path, asset.id);
  }
  for (const fileName of SEEDED_EDGES.flatMap((edge) => [edge.child, edge.parent])) {
    expect(assetIdByFile.get(fileName), `工作区文件 ${fileName} 必须已入册`).toBeTruthy();
  }

  // 2) 依赖边：先删旧边（可重跑），再按真资产 id 建边。
  const childId = assetIdByFile.get(LINEAGE_CHILD_FILE)!;
  const parentAId = assetIdByFile.get(LINEAGE_PARENT_A_FILE)!;
  const staleEdgeIds = [
    ...(await collectDependencyEdges(request, childId)),
    ...(await collectDependencyEdges(request, parentAId)),
  ];
  await deleteEdges(request, staleEdgeIds);
  for (const edge of SEEDED_EDGES) {
    const response = await request.post(`${GATEWAY_URL}/api/dependencies`, {
      data: {
        child_id: assetIdByFile.get(edge.child),
        parent_id: assetIdByFile.get(edge.parent),
        role: edge.role,
      },
    });
    expect(response.status(), `POST /api/dependencies (${edge.child}→${edge.parent}) 必须 201`).toBe(
      201,
    );
  }

  // 3) 资产中心实体：删掉同名旧实体（软删，搜索不再返回），再建一份新的。
  const listed = await request.get(`${GATEWAY_URL}/api/asset-center/entities`);
  expect(listed.status()).toBe(200);
  const listedBody = (await listed.json()) as EntityListResponse;
  for (const entity of listedBody.entities) {
    if (entity.name === ENTITY_NAME) {
      const deleted = await request.delete(`${GATEWAY_URL}/api/asset-center/entities/${entity.id}`);
      expect(deleted.status(), "DELETE 旧实体必须 200").toBe(200);
    }
  }
  const created = await request.post(`${GATEWAY_URL}/api/asset-center/entities`, {
    data: { type: "custom", name: ENTITY_NAME, description: "R4 controls seed" },
  });
  expect(created.status(), "POST /api/asset-center/entities 必须 201").toBe(201);
  const createdBody = (await created.json()) as CreatedEntityResponse;
  const entityId = createdBody.entity.id;

  // 4) 两个附件：一个留作 available，一个在 ⑤ 里删 blob 制造 missing。
  const attachments: CreatedAttachmentResponse[] = [];
  for (const fileName of REFERENCE_FILES) {
    const attached = await request.post(
      `${GATEWAY_URL}/api/asset-center/entities/${entityId}/attachments-from-workspace`,
      { data: { workspaceRelPath: fileName } },
    );
    expect(attached.status(), `挂附件 ${fileName} 必须 201`).toBe(201);
    attachments.push((await attached.json()) as CreatedAttachmentResponse);
  }
  const missingAttachment = attachments.find(
    (item) => item.attachment.originalFilename === REF_MISSING_FILE,
  );
  if (missingAttachment === undefined) {
    throw new Error(`attachment ${REF_MISSING_FILE} was not created`);
  }

  seed = {
    assetIdByFile,
    entityId,
    missingAttachmentBlobPath: missingAttachment.attachment.blobPath,
  };
});

// ── 页面助手 ───────────────────────────────────────────────────────────

/** 引用面板的根（内层 Tabs 容器）——面板内断言一律从它往下取，避免与页面别处串味。 */
function referencesPanel(page: Page): Locator {
  return page.getByTestId("mention-tab-references").locator("xpath=../..");
}

/** 进素材库并切到「引用与依赖」页（`ReferencesPanel` 只在这里挂载）。 */
async function openReferencesPanel(page: Page): Promise<void> {
  await page.goto("/#/assets");
  const assetsTab = page.getByTestId("assets-tab-references");
  await expect(assetsTab).toBeVisible();
  await assetsTab.click();
  const searchInput = page.getByTestId("asset-mention-list.search");
  await expect(searchInput).toBeVisible();
}

/** 搜索并等真响应；返回响应体供逐跳断言。 */
async function searchEntity(page: Page, query: string) {
  const input = page.getByTestId("asset-mention-list.search");
  await input.fill(query);
  const responsePromise = page.waitForResponse((response) => {
    if (!response.url().includes("/api/canvas-references/search")) return false;
    if (response.request().method() !== "GET") return false;
    return new URL(response.url()).searchParams.get("q") === query;
  });
  await referencesPanel(page).getByRole("button", { name: "搜索", exact: true }).click();
  const response = await responsePromise;
  expect(response.status(), "GET /api/canvas-references/search 必须 200").toBe(200);
  return response;
}

/** 进依赖页签并填资产 ID，等三条真请求都回来。 */
async function loadLineage(page: Page, assetId: string) {
  await page.getByTestId("mention-tab-lineage").click();
  const assetIdInput = page.getByLabel("资产 ID");
  await expect(assetIdInput).toBeVisible();

  const upstreamPromise = page.waitForResponse((response) =>
    response.url().includes(`/api/dependencies/${assetId}/upstream`),
  );
  const downstreamPromise = page.waitForResponse((response) =>
    response.url().includes(`/api/dependencies/${assetId}/downstream`),
  );
  const inputsPromise = page.waitForResponse((response) =>
    response.url().includes(`/api/dependencies/${assetId}/inputs`),
  );
  await assetIdInput.fill(assetId);

  const [upstream, downstream, inputs] = await Promise.all([
    upstreamPromise,
    downstreamPromise,
    inputsPromise,
  ]);
  expect(upstream.status(), "GET upstream 必须 200").toBe(200);
  expect(downstream.status(), "GET downstream 必须 200").toBe(200);
  expect(inputs.status(), "GET inputs 必须 200").toBe(200);
  return {
    upstream: (await upstream.json()) as LineageResponse,
    downstream: (await downstream.json()) as LineageResponse,
    inputs: (await inputs.json()) as InputsResponse,
  };
}

/** 某一块面板（按 `data-action-ui-id` 精确值取，避免 canvas / topbar 两份同族面板串味）。 */
function helpPanel(page: Page, uiId: string): Locator {
  return page.locator(`[data-action-ui-id="${uiId}"]`);
}

function sectionByTitle(page: Page, title: string): Locator {
  return referencesPanel(page).locator("section").filter({ hasText: title });
}

// ══════════════════════════════════════════════════════════════════════
// ① mention-tab-references / ② mention-tab-lineage —— 页签切换
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】mention-tab-references：页签切换 → 引用段上屏（搜索框可见）", async ({
  page,
}) => {
  await page.goto("/#/assets");
  await page.getByTestId("assets-tab-references").click();

  // 第一跳：Radix TabsTrigger 的 onMouseDown 切值 → 面板默认 references 段。
  const referencesTab = page.getByTestId("mention-tab-references");
  await expect(referencesTab).toBeVisible();
  await expect(referencesTab).toHaveAttribute("aria-selected", "true");

  // 末跳：引用段内容（搜索输入框）可见；依赖段的资产 ID 输入不在 DOM（非活动页签卸载）。
  await expect(page.getByTestId("asset-mention-list.search")).toBeVisible();
  await expect(page.getByLabel("资产 ID")).toHaveCount(0);

  // 反向：切走再切回，引用段整件重挂、输入框回来（Radix Presence 的卸载语义）。
  await page.getByTestId("mention-tab-lineage").click();
  await expect(page.getByLabel("资产 ID")).toBeVisible();
  await page.getByTestId("mention-tab-references").click();
  await expect(page.getByTestId("asset-mention-list.search")).toBeVisible();
});

test("【素材库·引用与依赖】mention-tab-lineage：页签切换 → 依赖段上屏（资产 ID 输入可见）", async ({
  page,
}) => {
  await page.goto("/#/assets");
  await page.getByTestId("assets-tab-references").click();

  const lineageTab = page.getByTestId("mention-tab-lineage");
  await expect(lineageTab).toBeVisible();
  await lineageTab.click();

  // 末跳：依赖段上屏——资产 ID 输入可见、未选态提示可见；引用段的搜索框被卸载。
  await expect(lineageTab).toHaveAttribute("aria-selected", "true");
  await expect(page.getByLabel("资产 ID")).toBeVisible();
  await expect(page.getByText("先选一个资产，才能查看它的依赖关系")).toBeVisible();
  await expect(page.getByTestId("asset-mention-list.search")).toHaveCount(0);
});

// ══════════════════════════════════════════════════════════════════════
// ③ references-search-submit —— 搜索钮 → 真请求 → 候选上屏 / 空态
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】U8 数据态 loading：搜索请求延迟 1.5s → 「搜索中...」上屏", async ({
  page,
}) => {
  await openReferencesPanel(page);
  await page.route("**/api/canvas-references/search*", async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    await route.continue();
  });

  const input = page.getByTestId("asset-mention-list.search");
  await input.fill(ENTITY_NAME);
  await referencesPanel(page).getByRole("button", { name: "搜索", exact: true }).click();
  await expect(page.getByText("正在搜索…", { exact: true })).toBeVisible();
});

test("【素材库·引用与依赖】U8 数据态 error：真离线搜索 → 「加载引用时出了问题，请稍后再试一次」上屏", async ({
  page,
  context,
}) => {
  await openReferencesPanel(page);
  const input = page.getByTestId("asset-mention-list.search");
  await input.fill(ENTITY_NAME);

  await context.setOffline(true);
  try {
    await referencesPanel(page).getByRole("button", { name: "搜索", exact: true }).click();
    await expect(
      page.getByText("加载引用时出了问题，请稍后再试一次", { exact: true }),
    ).toBeVisible({ timeout: 15_000 });
  } finally {
    await context.setOffline(false);
  }
});

test("【素材库·引用与依赖】references-search-submit：form submit → 搜索请求 → 候选上屏；无结果回空态", async ({
  page,
}) => {
  await openReferencesPanel(page);

  // 第一跳：填词（`asset-mention-list.search` 的 onChange）→ 点搜索钮（form onSubmit）。
  const response = await searchEntity(page, ENTITY_NAME);

  // 中间跳：真 HTTP 回体——一条候选、两个附件引用（名字与 kind 都来自资产中心库）。
  const candidates = (await response.json()) as Array<{
    id: string;
    name: string;
    source: string;
    entityType?: string;
    references: Array<{ name: string; kind: string }>;
  }>;
  expect(candidates).toHaveLength(1);
  expect(candidates[0].name).toBe(ENTITY_NAME);
  expect(candidates[0].source).toBe("subject");
  expect(candidates[0].entityType).toBe("custom");
  expect(candidates[0].references.map((reference) => reference.name).sort()).toEqual(
    [REF_AVAILABLE_FILE, REF_MISSING_FILE].sort(),
  );
  expect(candidates[0].references.map((reference) => reference.kind)).toEqual(["text", "text"]);

  // 末跳：候选与两条引用上屏（用户可见）。★ 作用域**限定在引用面板内**：素材库页面
  // 同屏还有资产中心实体卡（同名文案，`asset-center-entity-card`），全页 `getByText`
  // 会命中 2 处（strict mode violation）。本用例的判定对象是引用搜索结果，不是那张卡。
  const panel = referencesPanel(page);
  await expect(panel.getByText(ENTITY_NAME, { exact: true })).toBeVisible();
  await expect(panel.getByText(REF_AVAILABLE_FILE, { exact: true })).toBeVisible();
  await expect(panel.getByText(REF_MISSING_FILE, { exact: true })).toBeVisible();
  await expect(panel.getByText("主体", { exact: true })).toBeVisible();

  // 第二格末跳：换一个必定无结果的词 → 真请求回空数组 → 空态文案上屏。
  const emptyResponse = await searchEntity(page, "r4-no-such-entity-zzz");
  expect((await emptyResponse.json()) as unknown[]).toHaveLength(0);
  await expect(panel.getByText("没有搜到相关的文件")).toBeVisible();
  await expect(panel.getByText(ENTITY_NAME, { exact: true })).toHaveCount(0);
});

// ══════════════════════════════════════════════════════════════════════
// ④ references-item-checkbox —— 勾选 → selected 集合与「已选 N」
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】references-item-checkbox：勾选/取消 → selected 集合 →「已选 N」上屏", async ({
  page,
}) => {
  await openReferencesPanel(page);
  await searchEntity(page, ENTITY_NAME);
  await expect(page.getByText(REF_AVAILABLE_FILE, { exact: true })).toBeVisible();

  const available = page.getByRole("checkbox", { name: REF_AVAILABLE_FILE });
  const missing = page.getByRole("checkbox", { name: REF_MISSING_FILE });

  // 第一跳：勾第一个（onChange → toggle）→ 勾选态 + 「已选 1」。
  await available.check();
  await expect(available).toBeChecked();
  await expect(page.getByText("已选 1", { exact: true })).toBeVisible();

  // 中间跳：勾第二个 → 「已选 2」。
  await missing.check();
  await expect(missing).toBeChecked();
  await expect(page.getByText("已选 2", { exact: true })).toBeVisible();

  // 末跳：取消第一个 → 「已选 1」、第一个回到未选。
  await available.uncheck();
  await expect(available).not.toBeChecked();
  await expect(page.getByText("已选 1", { exact: true })).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑤ references-check-availability —— 勾选 → 真 resolve → 状态标签上屏
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】references-check-availability：勾选 → POST resolve（真 stat）→ 问题态标签上屏", async ({
  page,
}) => {
  await openReferencesPanel(page);
  await searchEntity(page, ENTITY_NAME);
  await expect(page.getByText(REF_AVAILABLE_FILE, { exact: true })).toBeVisible();

  await page.getByRole("checkbox", { name: REF_AVAILABLE_FILE }).check();
  await page.getByRole("checkbox", { name: REF_MISSING_FILE }).check();
  await expect(page.getByText("已选 2", { exact: true })).toBeVisible();

  // 造 missing：删掉资产中心里那个 blob（真磁盘副作用，不是 mock 返回码）。
  const missingBlob = path.join(ASSET_CENTER_ROOT, seed.missingAttachmentBlobPath);
  expect(fs.existsSync(missingBlob), "missing 样本的 blob 播种时必须存在").toBe(true);
  fs.rmSync(missingBlob);
  expect(fs.existsSync(missingBlob), "missing 样本的 blob 必须已删").toBe(false);

  const checkButton = page.getByRole("button", { name: "检查是否可用" });
  await expect(checkButton).toBeEnabled();
  const resolvePromise = page.waitForResponse(
    (response) =>
      response.url().includes("/api/canvas-references/resolve") &&
      response.request().method() === "POST",
  );
  await checkButton.click();
  const resolveResponse = await resolvePromise;
  expect(resolveResponse.status(), "POST /api/canvas-references/resolve 必须 200").toBe(200);

  // 中间跳：请求体＝两条引用本体；回体逐条 status（顺序与勾选一致）。
  const requestBody = resolveResponse.request().postDataJSON() as Array<{
    source: string;
    id: string;
    name: string;
  }>;
  expect(requestBody.map((item) => item.name)).toEqual([REF_AVAILABLE_FILE, REF_MISSING_FILE]);
  const resolutions = (await resolveResponse.json()) as Array<{ status: string; name?: string }>;
  expect(resolutions.map((item) => item.status)).toEqual(["available", "missing"]);

  // 末跳：只有问题态上屏，而且**只挂在 missing 那一行**（available 行不挂标签）。
  const panel = referencesPanel(page);
  const missingRow = panel
    .locator("li")
    .filter({ has: page.getByRole("checkbox", { name: REF_MISSING_FILE }) });
  const availableRow = panel
    .locator("li")
    .filter({ has: page.getByRole("checkbox", { name: REF_AVAILABLE_FILE }) });
  await expect(missingRow.getByText("文件缺失", { exact: true })).toHaveCount(1);
  await expect(availableRow.getByText("文件缺失", { exact: true })).toHaveCount(0);
  await expect(availableRow.getByText(/已删除|文件缺失|暂不可用/)).toHaveCount(0);
  await expect(checkButton).toBeEnabled();
});

// ══════════════════════════════════════════════════════════════════════
// ⑥ references-asset-id —— 输入资产 ID → 三条依赖读 → 三段树上屏
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】references-asset-id：输入资产 ID → 三条依赖请求 → 三段树上屏", async ({
  page,
}) => {
  await openReferencesPanel(page);
  await page.getByTestId("mention-tab-lineage").click();
  await expect(page.getByText("先选一个资产，才能查看它的依赖关系")).toBeVisible();

  const childId = seed.assetIdByFile.get(LINEAGE_CHILD_FILE)!;
  const { upstream, downstream, inputs } = await loadLineage(page, childId);

  // 中间跳：三条回体逐条断（上游两层、下游一条、直接输入两条）。
  expect(upstream.nodes).toHaveLength(3);
  expect(upstream.nodes.filter((node) => node.depth === 1)).toHaveLength(2);
  expect(upstream.nodes.filter((node) => node.depth === 2)).toHaveLength(1);
  expect(downstream.nodes.map((node) => node.child_name)).toEqual([LINEAGE_DOWNSTREAM_FILE]);
  expect(inputs.inputs.map((node) => node.parent_name).sort()).toEqual(
    [LINEAGE_PARENT_A_FILE, LINEAGE_PARENT_B_FILE].sort(),
  );

  // 末跳：三段标题、层标签、资产行全部上屏。
  const panelRoot = referencesPanel(page);
  await expect(panelRoot.getByText("上游来源", { exact: true })).toBeVisible();
  await expect(panelRoot.getByText("下游衍生", { exact: true })).toBeVisible();
  await expect(panelRoot.getByText("直接输入", { exact: true })).toBeVisible();
  await expect(panelRoot.getByText("1 层依赖 · 2 项", { exact: true })).toBeVisible();
  await expect(panelRoot.getByText("2 层依赖 · 1 项", { exact: true })).toBeVisible();

  const upstreamSection = sectionByTitle(page, "上游来源");
  await expect(upstreamSection.getByText(LINEAGE_PARENT_A_FILE, { exact: true })).toBeVisible();
  await expect(upstreamSection.getByText(LINEAGE_PARENT_B_FILE, { exact: true })).toBeVisible();
  // 角色胶囊：两条 source 行（parent-a 与第 2 层 grandparent）＋ 一条 init_image 行。
  await expect(upstreamSection.getByText("原始资产", { exact: true })).toHaveCount(2);
  await expect(upstreamSection.getByText("起始图", { exact: true })).toHaveCount(1);
  await expect(sectionByTitle(page, "下游衍生").getByText(LINEAGE_DOWNSTREAM_FILE)).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑦ lineage-section-toggle —— 三段标题折叠/展开
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】lineage-section-toggle：点三段标题 → 该节内容收起/展开", async ({
  page,
}) => {
  await openReferencesPanel(page);
  const childId = seed.assetIdByFile.get(LINEAGE_CHILD_FILE)!;
  await loadLineage(page, childId);

  const upstreamSection = sectionByTitle(page, "上游来源");
  const sectionToggle = upstreamSection.getByRole("button", { name: "上游来源", exact: true });
  await expect(upstreamSection.getByText("1 层依赖 · 2 项")).toBeVisible();

  // 第一跳：onClick → setCollapsed(true) → 该节 children 整段不渲染。
  await sectionToggle.click();
  await expect(upstreamSection.getByText("1 层依赖 · 2 项")).toHaveCount(0);
  await expect(upstreamSection.getByText(LINEAGE_PARENT_A_FILE, { exact: true })).toHaveCount(0);

  // 另两节不受影响（同一控件只折叠自己那一节）。
  await expect(sectionByTitle(page, "下游衍生").getByText(LINEAGE_DOWNSTREAM_FILE)).toBeVisible();

  // 末跳：再点一次 → 展开，层标签与行回来。
  await sectionToggle.click();
  await expect(upstreamSection.getByText("1 层依赖 · 2 项", { exact: true })).toBeVisible();
  await expect(upstreamSection.getByText(LINEAGE_PARENT_A_FILE, { exact: true })).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑧ lineage-depth-toggle —— 上游每层折叠/展开
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】lineage-depth-toggle：点「第 N 层」→ 该层行收起/展开", async ({ page }) => {
  await openReferencesPanel(page);
  const childId = seed.assetIdByFile.get(LINEAGE_CHILD_FILE)!;
  await loadLineage(page, childId);

  const upstreamSection = sectionByTitle(page, "上游来源");
  const levelOne = upstreamSection.getByRole("button", { name: "1 层依赖 · 2 项", exact: true });
  await expect(levelOne).toBeVisible();
  await expect(upstreamSection.getByText(LINEAGE_PARENT_A_FILE, { exact: true })).toBeVisible();

  // 第一跳：onClick → setCollapsed(true) → 该层 <ul> 不渲染。
  await levelOne.click();
  await expect(upstreamSection.getByText(LINEAGE_PARENT_A_FILE, { exact: true })).toHaveCount(0);
  await expect(upstreamSection.getByText(LINEAGE_PARENT_B_FILE, { exact: true })).toHaveCount(0);
  // 第 2 层不受这一层折叠影响。
  await expect(upstreamSection.getByText("2 层依赖 · 1 项", { exact: true })).toBeVisible();

  // 末跳：再点一次 → 展开，行回来。
  await levelOne.click();
  await expect(upstreamSection.getByText(LINEAGE_PARENT_A_FILE, { exact: true })).toBeVisible();
  await expect(upstreamSection.getByText(LINEAGE_PARENT_B_FILE, { exact: true })).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑨ lineage-asset-row —— 点资产行 → 资产 ID 切到它、血缘以它为根重查（P-19）
// ══════════════════════════════════════════════════════════════════════

test("【素材库·引用与依赖】lineage-asset-row：点上游行 → 资产 ID 切到该资产、三段血缘以新 id 重查", async ({
  page,
}) => {
  await openReferencesPanel(page);
  const childId = seed.assetIdByFile.get(LINEAGE_CHILD_FILE)!;
  const parentAId = seed.assetIdByFile.get(LINEAGE_PARENT_A_FILE)!;
  await loadLineage(page, childId);

  const assetIdInput = page.getByLabel("资产 ID");
  await expect(assetIdInput).toHaveValue(childId);

  // 跳 1：新语义（P-19，2026-10-18）——生产挂载传了 `onSelectAsset` ⇒ 行可点。
  const upstreamSection = sectionByTitle(page, "上游来源");
  const assetRow = upstreamSection
    .getByRole("button")
    .filter({ hasText: LINEAGE_PARENT_A_FILE })
    .first();
  await expect(assetRow).toBeVisible();
  await expect(assetRow).toBeEnabled();
  await expect(assetRow).toHaveClass(/cursor-pointer/);
  await expect(assetRow).not.toHaveClass(/cursor-default/);

  // 跳 2：点行 ⇒ `onSelectAsset(parentAId)` ⇒ 资产 ID 输入框切到被点资产；
  // `LineageTree` 的 `assetId` 变化触发三个查询以**新 id** 重查（不是重查旧 id）。
  const upstreamPromise = page.waitForResponse((response) =>
    response.url().includes(`/api/dependencies/${parentAId}/upstream`),
  );
  const downstreamPromise = page.waitForResponse((response) =>
    response.url().includes(`/api/dependencies/${parentAId}/downstream`),
  );
  const inputsPromise = page.waitForResponse((response) =>
    response.url().includes(`/api/dependencies/${parentAId}/inputs`),
  );
  await assetRow.click();

  const [upstream, downstream, inputs] = await Promise.all([
    upstreamPromise,
    downstreamPromise,
    inputsPromise,
  ]);
  expect(upstream.status(), "GET 新 id 的 upstream 必须 200").toBe(200);
  expect(downstream.status(), "GET 新 id 的 downstream 必须 200").toBe(200);
  expect(inputs.status(), "GET 新 id 的 inputs 必须 200").toBe(200);
  expect(
    new URL(upstream.request().url()).pathname,
    "getUpstream 必须以被点资产的 id 调用",
  ).toContain(`/${parentAId}/upstream`);

  await expect(assetIdInput).toHaveValue(parentAId);

  // 跳 3（末跳，可观察）：上游区随之变化——以 parent-a 为根只有祖父一层，
  // 原来那一棵的两条 parent 行不再在屏幕上；下游换成 child。
  await expect(upstreamSection.getByText("1 层依赖 · 1 项", { exact: true })).toBeVisible();
  await expect(
    upstreamSection.getByText(LINEAGE_GRANDPARENT_FILE, { exact: true }),
  ).toBeVisible();
  await expect(upstreamSection.getByText(LINEAGE_PARENT_B_FILE, { exact: true })).toHaveCount(0);
  await expect(
    sectionByTitle(page, "下游衍生").getByText(LINEAGE_CHILD_FILE, { exact: true }),
  ).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑩ canvas.help.trigger —— 2026-10-30 用户令撤除：画布不再挂帮助钮
// ══════════════════════════════════════════════════════════════════════

test("【工作台·画布】canvas.help.trigger：已撤除，画布不再挂帮助钮；帮助改由顶栏「支持」打开", async ({
  page,
}) => {
  await page.goto("/#/workspace");
  await expect(page.getByTestId("canvas.tool-dock-trigger")).toBeVisible({ timeout: 15000 });

  // 反方向：画布上既没有帮助钮，也没有画布这份说明书面板。
  await expect(page.getByTestId("canvas.help.trigger")).toHaveCount(0);
  await expect(helpPanel(page, "shortcuts.panel")).toHaveCount(0);

  // 功能没丢：顶栏「支持」→「使用说明」仍能打开同一份面板（服务两层实例，id 带 .topbar）。
  await page.getByTestId("topbar.support-trigger").click();
  await page.getByTestId("topbar.support-help").click();
  const panel = helpPanel(page, "shortcuts.panel.topbar");
  await expect(panel).toHaveAttribute("data-open", "");
  await expect(panel.getByText("这块画布是干什么的", { exact: true })).toBeVisible();
});

// ══════════════════════════════════════════════════════════════════════
// ⑪ shortcuts.panel.close.topbar —— 关闭钮 → 面板收起
// ══════════════════════════════════════════════════════════════════════

test("【顶栏·支持】shortcuts.panel.close.topbar：点关闭 → 面板收起", async ({ page }) => {
  await page.goto("/#/workspace");
  await page.getByTestId("topbar.support-trigger").click();
  await page.getByTestId("topbar.support-help").click();

  const panel = helpPanel(page, "shortcuts.panel.topbar");
  const closeButton = page.getByTestId("shortcuts.panel.close.topbar");
  await expect(closeButton).toBeVisible();

  // 第一跳：onClick → onOpenChange(false)。
  await closeButton.click();

  // 末跳：面板收起（data-open 撤、aria-hidden/inert 挂上、退出视口）。
  await expect(panel).not.toHaveAttribute("data-open", "");
  await expect(panel).toHaveAttribute("aria-hidden", "true");
  await expect(panel).toHaveAttribute("inert", "");
  await expect(panel).not.toBeInViewport();
});

// ══════════════════════════════════════════════════════════════════════
// ⑫ shortcuts.panel.tab.<id>.topbar —— 三个分类页签全走
// ══════════════════════════════════════════════════════════════════════

test("【顶栏·支持】shortcuts.panel.tab.<id>.topbar：起步/画布/留心三页签逐个切换 → 对应正文上屏", async ({
  page,
}) => {
  await page.goto("/#/workspace");
  await page.getByTestId("topbar.support-trigger").click();
  await page.getByTestId("topbar.support-help").click();

  const panel = helpPanel(page, "shortcuts.panel.topbar");
  const categories = [
    { id: "start", title: "这块画布是干什么的" },
    { id: "canvas", title: "建东西" },
    { id: "edges", title: "看着像坏、其实不是" },
  ] as const;

  // 三个页签都属于「<id>.topbar」这一族——先断 id 齐全（参数化控件的每个取值都走）。
  for (const category of categories) {
    await expect(page.getByTestId(`shortcuts.panel.tab.${category.id}.topbar`)).toBeVisible();
  }

  for (const category of categories) {
    const tab = page.getByTestId(`shortcuts.panel.tab.${category.id}.topbar`);
    // 第一跳：Radix TabsTrigger onMouseDown 切值。
    await tab.click();
    await expect(tab).toHaveAttribute("aria-selected", "true");

    // 末跳：当前分类正文上屏；非活动分类的正文已被卸载。
    await expect(panel.getByText(category.title, { exact: true })).toBeVisible();
    for (const other of categories) {
      if (other.id === category.id) continue;
      await expect(panel.getByText(other.title, { exact: true })).toHaveCount(0);
    }
  }
});

// ══════════════════════════════════════════════════════════════════════
// ⑬ topbar.support-help —— 顶栏支持菜单 → 使用说明面板
// ══════════════════════════════════════════════════════════════════════

test("【顶栏·支持】topbar.support-help：菜单项 → 使用说明面板开、更新日志面板保持关", async ({
  page,
}) => {
  await page.goto("/#/assets");
  const trigger = page.getByTestId("topbar.support-trigger");
  await expect(trigger).toBeVisible();

  // 入口跳：支持菜单展开（菜单本身不是本控件，只作为到达手段）。
  await trigger.click();
  const helpItem = page.getByTestId("topbar.support-help");
  await expect(helpItem).toBeVisible();

  const helpPanelElement = helpPanel(page, "shortcuts.panel.topbar");
  const changelogPanelElement = helpPanel(page, "changelog.panel");
  await expect(helpPanelElement).toHaveCount(1);

  // 第一跳：onClick → openSupportPanel("help")。
  await helpItem.click();

  // 末跳：使用说明面板打开并进入视口；更新日志面板保持关闭（一次只摊一块）。
  await expect(helpPanelElement).toHaveAttribute("data-open", "");
  await expect(helpPanelElement).toHaveAttribute("aria-hidden", "false");
  await expect(helpPanelElement).toBeInViewport();
  await expect(helpPanelElement.getByText("这块画布是干什么的", { exact: true })).toBeVisible();
  await expect(changelogPanelElement).toHaveAttribute("aria-hidden", "true");
  await expect(changelogPanelElement).not.toHaveAttribute("data-open", "");
  // Radix 菜单选中后收起。
  await expect(helpItem).toHaveCount(0);
});

// ══════════════════════════════════════════════════════════════════════
// ⑭ topbar.support-changelog —— 顶栏支持菜单 → 更新日志面板
// ══════════════════════════════════════════════════════════════════════

test("【顶栏·支持】topbar.support-changelog：菜单项 → 更新日志面板开、使用说明面板收", async ({
  page,
}) => {
  await page.goto("/#/assets");
  const trigger = page.getByTestId("topbar.support-trigger");
  await trigger.click();

  const changelogItem = page.getByTestId("topbar.support-changelog");
  await expect(changelogItem).toBeVisible();

  const changelogPanelElement = helpPanel(page, "changelog.panel");
  const helpPanelElement = helpPanel(page, "shortcuts.panel.topbar");
  await expect(changelogPanelElement).toHaveCount(1);

  // 第一跳：onClick → openSupportPanel("changelog")。
  await changelogItem.click();

  // 末跳：日志面板打开并进入视口，**按结构与可见文案断**（不钉具体版本号——
  // 以后追加条目/改版本号不该把这条用例弄红）：
  //   面板标题「更新日志」＋ 至少一条日志条目（ol > li），条目里有标题(h3)与要点(ul > li)。
  await expect(changelogPanelElement).toHaveAttribute("data-open", "");
  await expect(changelogPanelElement).toHaveAttribute("aria-hidden", "false");
  await expect(changelogPanelElement).toBeInViewport();
  await expect(changelogPanelElement.getByText("更新日志", { exact: true }).first()).toBeVisible();
  const firstEntry = changelogPanelElement.locator("ol > li").first();
  await expect(firstEntry).toBeVisible();
  await expect(firstEntry.locator("h3")).toBeVisible();
  await expect(firstEntry.locator("h3")).not.toHaveText("");
  await expect(firstEntry.locator("ul > li").first()).toBeVisible();
  await expect(helpPanelElement).toHaveAttribute("aria-hidden", "true");
  await expect(helpPanelElement).not.toHaveAttribute("data-open", "");
});

// ══════════════════════════════════════════════════════════════════════
// ⑮ topbar.support-contact-copy —— 联系方式对话框 → 复制到真剪贴板
// ══════════════════════════════════════════════════════════════════════

test(`【顶栏·支持】topbar.support-contact-copy[${SUPPORT_CONTACT_MODE}]：未配置态禁用/无复制钮；已配置态复制到真剪贴板`, async ({
  page,
  context,
}) => {
  // 真剪贴板读写要权限（Chromium 下 `navigator.clipboard` 需要安全上下文 —— localhost 满足）。
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/#/assets");

  const trigger = page.getByTestId("topbar.support-trigger");
  await trigger.click();
  const contactItem = page.getByTestId("topbar.support-contact");
  await expect(contactItem).toBeVisible({ timeout: 8000 });

  // ── 未配置态（不给 VITE_SUPPORT_CONTACT）────────────────────────────
  // 要真断到：菜单项禁用（aria-disabled + pointer-events:none），复制钮**不出现**。
  if (SUPPORT_CONTACT_MODE === "unconfigured") {
    await expect(contactItem).toHaveAttribute("aria-disabled", "true");
    await expect(contactItem).toHaveText(/联系方式（未配置）/);
    await expect(contactItem).toHaveCSS("pointer-events", "none");

    // 真点一下：Playwright 会因 pointer-events:none 拒绝点击；1.5s 内失败，
    // 不是 30s 超时。点完什么都不许开——没有对话框、没有复制钮。
    await contactItem.click({ timeout: 1500 }).catch(() => undefined);
    await expect(page.getByRole("dialog", { name: "联系方式" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "复制", exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "已复制", exact: true })).toHaveCount(0);
    return;
  }

  // ── 已配置态（VITE_SUPPORT_CONTACT 为纯文本）────────────────────────
  // 入口跳：纯文本联系方式 → 对话框（不是新标签）。
  // 这里用「对话框 vs 新标签」赛跑，而不是裸等 30s：链接形态（http/mailto）会开新标签、
  // 不会出现对话框——那是**环境前提不符**，要立刻说清楚。
  const dialog = page.getByRole("dialog", { name: "联系方式" });
  await contactItem.click();
  const outcome = await Promise.race([
    dialog.waitFor({ state: "visible", timeout: 8000 }).then(() => "dialog" as const),
    page.waitForEvent("popup", { timeout: 8000 }).then(() => "popup" as const),
  ]).catch(() => "none" as const);
  if (outcome === "popup") {
    throw new Error(
      "ENV PREREQUISITE MISMATCH: VITE_SUPPORT_CONTACT 是链接形态（http(s)/mailto），" +
        "本用例要求纯文本（对话框 + 复制）；请用 " +
        `VITE_SUPPORT_CONTACT="${FIXTURE_SUPPORT_CONTACT}"（夹具值）或真实纯文本配置重启 vite。`,
    );
  }
  if (outcome === "none") {
    throw new Error(
      "ENV PREREQUISITE MISSING: 点「联系方式」后既没有对话框也没有新标签——" +
        "请确认 VITE_SUPPORT_CONTACT " +
        `="${FIXTURE_SUPPORT_CONTACT}"（夹具值）或真实配置已在启动 vite 时注入。`,
    );
  }
  // 不钉夹具值：配置值从对话框 DOM 现读（第一段 <p> 就是联系方式本体）；
  // 若显式给了 `E2E_SUPPORT_CONTACT_VALUE`，再逐字核对——换真实配置也不用改测试。
  const contactText = ((await dialog.locator("p").first().textContent()) ?? "").trim();
  expect(contactText).not.toBe("");
  if (EXPECTED_SUPPORT_CONTACT !== "") {
    expect(contactText).toBe(EXPECTED_SUPPORT_CONTACT);
  }

  const copyButton = dialog.getByRole("button", { name: "复制", exact: true });
  await expect(copyButton).toBeVisible();

  // 第一跳：onClick → copyContact → navigator.clipboard.writeText。
  await copyButton.click();

  // 中间跳：真剪贴板里读回同一串字。
  const clipboardText = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboardText).toBe(contactText);

  // 末跳：按钮文案三态里的「已复制」，2 秒后回落「复制」。
  await expect(dialog.getByRole("button", { name: "已复制", exact: true })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "复制", exact: true })).toBeVisible({
    timeout: 4000,
  });
});
