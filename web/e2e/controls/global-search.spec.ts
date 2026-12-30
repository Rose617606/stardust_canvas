/**
 * 控件全量测试 · R28 路：全局搜索族（`global-search.*`，5 个控件族 / 20 个运行时值；
 * ★ P-313：筛选页签 14→4 ＋ 组内下拉 1 ⇒ 运行时值 23→20）
 *
 * 来源：控件全量第九批派单（2026-10-17，不入本仓）的逐条坐标与 e1 四条硬判据 ＋
 *       标签搜索族链路勘测（2026-10-17，不入本仓）的「C. 全局搜索」段。
 *
 * | # | 控件 id | 运行时值 | 本文件用例 |
 * |---|---|---:|---|
 * | 1 | `global-search.trigger` | 1（×3 页态） | 工作台（绿）；首页／项目页（**P-25 产品红**，单列两条） |
 * | 2 | `global-search.input` | 1 | 样板（6 跳＋防抖＋11 路真 GET＋新旧各类结果）；空态（真回体空表）；错误条（真 500 回体） |
 * | 3 | `global-search.filter.${group.id}` ＋ `.scope` | 5 | 4 个分组页签＋组内下拉；逐个组/子筛点（收窄＋选中归零＋焦点回填＋零新网络）。★ P-313：旧「14 个平铺页签」口径作废 |
 * | 4 | `global-search.result.${category}.${index}` | 12 | canvas／file／hubProject／command(settings)／command(new-project)／route×6（4 壳页＋changelog 面板＋help 面板；P-313 撤 plugin:market、快捷键改投 help 面板）／help(query) |
 * | 5 | `global-search.backdrop` | 1 | 点外关＋点内不关＋Esc 关（Esc 为退出步骤，不计控件） |
 *
 * 0 步容器 `global-search.dialog/.results/.error/.empty` 只作上屏断言，不单列控件数。
 * 键盘 `Ctrl+K`／`Escape`／`↑↓` 按 419 口径不算 JSX 控件——本文件只把它们当入口/退出步骤。
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（**不是 `create_app`**）＋ vite dev 代理；缺省端口
 *   **8897／5247**，可用 `E2E_GATEWAY_PORT`／`E2E_VITE_PORT` 覆盖（`E2E_GATEWAY_URL`／
 *   `E2E_BASE_URL` 若给出，必须与端口一致）。
 * - 隔离根：`%TEMP%/2c-e2e/controls-r28/`，可用 `E2E_ISOLATION_ROOT` 覆盖；工作区
 *   （`E2E_CANVAS_JSON`，缺省 `<隔离根>/ws/canvas.json`）必须落在隔离根内。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**方法＋路径＋本次查询词**。
 * - 真数据：画布节点经真 `POST /api/canvas/text-node`；项目经真 `POST /api/projects`；
 *   文件是隔离工作区里的真文件。搜索是**纯读**：本文件断「11 路 GET 200／空表／500」，
 *   并断搜索窗口内没有画布保存（`POST /api/canvas`）与 `canvas.json` mtime 不变。
 * - 禁项：**零 mock、零 `page.route`**。错误条用**真 500 回体**（把 `canvas.json`
 *   临时换成同名目录 → `service.get_canvas()` 读目录 → 真 `500 INTERNAL_ERROR`）；
 *   空态用**真 200 空表**（逐条腿断言 200；空态由「查询无命中」成立）。两处夹具都只动隔离根，`finally` 恢复。
 *
 * ## P-25（非工作台页 trigger 可见但无反应）
 *
 * `CanvasSearchOverlay` 只挂在 `CanvasView`（工作台）里；顶栏 `global-search.trigger`
 * 在所有页可见。首页／项目页点它只派 `stardust:open-global-search`，**没有收听方**。
 * 本文件按 **e1 口径**用正确行为断言「应打开对话框」，**保持真红、单列**——
 * 不写 `test.fail()`、不改期望、不改产品。
 *
 * ## fixture 口径（全部真 HTTP；同一隔离根可重复跑）
 *
 * - 固定名字（跨跑幂等）：`r28skill-image.png`／`-video.mp4`／`-text.md`／`-audio.mp3`、
 *   画布文本节点 `r28skill-canvas-node`（落成 `r28skill-canvas-node.md`）、项目
 *   `r28skill-project`。画布节点经真画布保存口挪到远点 `(3000,2200)`，供视口位移判据。
 * - `beforeAll` 用真接口回读校验四类结果都在（mention-search 有 30s 扫描缓存，
 *   用 `expect.poll` 等缓存过期后重扫，不猜）。
 *
 * ## 刀计划（每控件一条；只交计划，刀由 2c 下）
 *
 * 见本轮控件测试记录 r28（不入本仓）的「刀计划」表。本文件只写测试，不碰生产件。
 *
 * 运行命令见报告。缺省命令：
 * `E2E_BASE_URL=http://localhost:5247 E2E_GATEWAY_URL=http://127.0.0.1:8897 \
 *  E2E_ISOLATION_ROOT=<隔离根> E2E_CANVAS_JSON=<隔离根>/ws/canvas.json \
 *  npx playwright test controls/global-search.spec.ts --config=./playwright.config.ts`
 */
import {
  expect,
  test,
  type Page,
  type Response as PlaywrightResponse,
} from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

test.setTimeout(120_000);

// ── 环境（缺省即本路分配值；e1 独立复跑可用三个 env 覆盖）──────────────────

const DEFAULT_ISOLATION_ROOT = path.join(os.tmpdir(), "2c-e2e", "controls-r28");
const ISOLATION_ROOT =
  (process.env.E2E_ISOLATION_ROOT ?? "").trim() === ""
    ? DEFAULT_ISOLATION_ROOT
    : path.resolve((process.env.E2E_ISOLATION_ROOT ?? "").trim());

const DEFAULT_GATEWAY_PORT = "8897";
const DEFAULT_VITE_PORT = "5247";
const GATEWAY_PORT =
  (process.env.E2E_GATEWAY_PORT ?? "").trim() === ""
    ? DEFAULT_GATEWAY_PORT
    : (process.env.E2E_GATEWAY_PORT ?? "").trim();
const VITE_PORT =
  (process.env.E2E_VITE_PORT ?? "").trim() === ""
    ? DEFAULT_VITE_PORT
    : (process.env.E2E_VITE_PORT ?? "").trim();

const GATEWAY_BASE = (
  (process.env.E2E_GATEWAY_URL ?? "").trim() || `http://127.0.0.1:${GATEWAY_PORT}`
).replace(/\/+$/, "");
const BASE_URL = (
  (process.env.E2E_BASE_URL ?? "").trim() || `http://localhost:${VITE_PORT}`
).replace(/\/+$/, "");

const CANVAS_JSON = path.resolve(
  (process.env.E2E_CANVAS_JSON ?? "").trim() ||
    path.join(ISOLATION_ROOT, "ws", "canvas.json"),
);
const WORKSPACE_DIR = path.dirname(CANVAS_JSON);

// ── fixture 常量（固定名＝跨跑幂等）───────────────────────────────────────

const FIXTURE_QUERY = "skill";
const FIXTURE_PROJECT_NAME = "r28skill-project";
const FIXTURE_CANVAS_NAME_STEM = "r28skill-canvas-node";
const FIXTURE_FILES: readonly { name: string; content: string }[] = [
  { name: "r28skill-image.png", content: "r28 fixture image v1\n" },
  { name: "r28skill-video.mp4", content: "r28 fixture video v1\n" },
  { name: "r28skill-text.md", content: "r28 fixture text v1\n" },
  { name: "r28skill-audio.mp3", content: "r28 fixture audio v1\n" },
];
/** 画布节点远点（视口 fitView 必须移动；见 `useCanvasFocus` 的 padding/maxZoom）。 */
const CANVAS_FIXTURE_POSITION = { x: 3000, y: 2200 } as const;
/** 「skill」这发搜索里静态结果的标题（`searchStatic.ts` 的清单 × 打分面）。 */
const SKILL_STATIC_TITLES: readonly string[] = [
  "打开 Skill",
  "管理我的 Skill",
  "如何创建 Skill",
  "模板对应 Skill 和 Plugin",
  "如何安装 Plugin",
];
/** 动作组四类（原 `QUICK_ACTION_CATEGORIES`；P-313 起不再是合并页签，只是分类集合）。 */
const ACTION_CATEGORIES = new Set(["skill", "plugin", "command", "help"]);
/** 内容组两类（画布与文件）。 */
const CONTENT_CATEGORIES = new Set(["file", "canvas"]);
/** 资产组七类（文件与资源账本；记忆随 P-309 退役）。 */
const ASSET_CATEGORIES = new Set([
  "file",
  "assetEntity",
  "projectAsset",
  "hubProject",
  "workflow",
  "skillPackage",
  "voice",
]);

/**
 * 音色腿的可接受状态：200＝正常；500＝上游失败；503＝本地 TTS worker 未起。
 * Why 不把 503 判红：搜索的十条腿里音色是旁路，默认本地轨没起 worker 时整份
 * 搜索 e2e 不该被它绑架；503 时只跳过音色断言，其余搜索腿照常断言。
 */
const VOICE_ACCEPTABLE_STATUSES = [200, 500, 503] as const;

/** ★ P-313（2026-10-28）：顶层**四个分组页签**（不再是 14 个平铺页签）。 */
const FILTER_GROUP_IDS = ["all", "content", "assets", "actions"] as const;
/** 组内下拉的子筛值（`all` 组没有下拉）。 */
const FILTER_SCOPE_IDS: Readonly<Record<(typeof FILTER_GROUP_IDS)[number], readonly string[]>> = {
  all: ["all"],
  content: ["content", "image", "video", "text", "audio"],
  assets: [
    "assets",
    "file",
    "assetEntity",
    "projectAsset",
    "hubProject",
    "workflow",
    "skillPackage",
    "voice",
  ],
  actions: ["actions", "command", "skill", "plugin", "help"],
};

const IMAGE_EXTENSIONS = new Set(["png", "jpg", "jpeg", "gif", "bmp", "webp", "svg", "ico", "tiff"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "mov", "webm", "mkv", "avi", "m4v"]);
const AUDIO_EXTENSIONS = new Set(["mp3", "wav", "m4a", "aac", "flac", "ogg"]);
const TEXT_EXTENSIONS = new Set([
  "txt", "md", "markdown", "json", "csv", "tsv", "html", "css", "js", "jsx", "ts", "tsx",
  "py", "go", "rs", "java", "c", "cpp", "h", "hpp", "xml", "yaml", "yml",
]);

// ── 形状（运行时读出来的；不认识的一律不 cast）─────────────────────────────

interface CanvasNodeLike {
  id: string;
  type?: string;
  positions?: { workflow?: { x?: number; y?: number } };
  data?: Record<string, unknown>;
  [key: string]: unknown;
}

interface CanvasDocLike {
  version?: number;
  mode?: string;
  nodes: CanvasNodeLike[];
  edges: unknown[];
  [key: string]: unknown;
}

interface ProjectRowLike {
  name: string;
  dir: string;
  canvasPath: string;
  isCurrent: boolean;
}

interface ProjectsBody {
  root: string;
  current: string;
  projects: ProjectRowLike[];
}

interface MentionItemLike {
  name: string;
  path: string;
  kind?: string;
  score?: number;
  mtimeMs?: number;
}

interface MentionBody {
  items: MentionItemLike[];
  truncated?: boolean;
}

interface CanvasSearchBody {
  count?: number;
  matches?: { id?: string; name?: string; type?: string; [key: string]: unknown }[];
}

interface WorkspaceBody {
  dir: string;
}

interface FixtureState {
  projectDir: string;
  canvasNodeId: string;
  canvasNodeTitle: string;
  expectedFileNames: string[];
}

let fixtures: FixtureState;

// ── 路径与端口闸（beforeAll 必过；缺一即红）───────────────────────────────

function assertInsideIsolationRoot(candidate: string, label: string, allowSelf = false): void {
  const root = path.resolve(ISOLATION_ROOT);
  const resolved = path.resolve(candidate);
  const relative = path.relative(root, resolved);
  const inside =
    (allowSelf && relative === "") ||
    (relative !== "" &&
      !relative.startsWith(`..${path.sep}`) &&
      relative !== ".." &&
      !path.isAbsolute(relative));
  if (!inside) {
    throw new Error(
      `${label} 不在本路隔离根下：${resolved}（要求落在 ${root} 内）。` +
        "拒绝用包内缺省库/用户真实工作区跑控件测试。",
    );
  }
}

function assertPorts(): void {
  let gatewayPort = "";
  let vitePort = "";
  try {
    gatewayPort = new URL(GATEWAY_BASE).port;
    vitePort = new URL(BASE_URL).port;
  } catch {
    throw new Error(`E2E_GATEWAY_URL / E2E_BASE_URL 不是合法 URL：${GATEWAY_BASE} / ${BASE_URL}`);
  }
  if (gatewayPort !== GATEWAY_PORT) {
    throw new Error(
      `E2E_GATEWAY_URL=${GATEWAY_BASE} 不是本路分配的 :${GATEWAY_PORT}；拒绝打别的栈。`,
    );
  }
  if (vitePort !== VITE_PORT) {
    throw new Error(
      `E2E_BASE_URL=${BASE_URL} 不是本路分配的 :${VITE_PORT}；拒绝跑错栈。`,
    );
  }
}

// ── 真 HTTP helper（跑测侧直打网关；不是被测链的替身）─────────────────────

async function gatewayJson(
  pathname: string,
  init: RequestInit = { method: "GET" },
): Promise<{ status: number; text: string; json: unknown }> {
  const response = await fetch(`${GATEWAY_BASE}${pathname}`, init);
  const text = await response.text();
  let json: unknown = null;
  try {
    json = text === "" ? null : JSON.parse(text);
  } catch {
    json = null;
  }
  return { status: response.status, text, json };
}

function parseJson<T>(text: string, context: string): T {
  try {
    return JSON.parse(text) as T;
  } catch (error) {
    throw new Error(`${context} 回体不是 JSON：${text.slice(0, 300)}（${String(error)}）`);
  }
}

async function readCanvasWithVersion(): Promise<{ canvas: CanvasDocLike; version: string }> {
  const response = await fetch(`${GATEWAY_BASE}/api/canvas`);
  const text = await response.text();
  expect(response.status, `GET /api/canvas 失败：${text}`).toBe(200);
  const version = response.headers.get("x-stardust-canvas-version") ?? "";
  expect(version, "GET /api/canvas 缺版本凭证头").not.toBe("");
  const canvas = parseJson<CanvasDocLike>(text, "GET /api/canvas");
  expect(Array.isArray(canvas.nodes), "GET /api/canvas 回体缺 nodes 数组").toBe(true);
  return { canvas, version };
}

async function saveCanvasFixture(canvas: CanvasDocLike, version: string): Promise<void> {
  const response = await fetch(`${GATEWAY_BASE}/api/canvas`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-stardust-canvas-base-version": version,
    },
    body: JSON.stringify(canvas),
  });
  const text = await response.text();
  expect(response.status, `POST /api/canvas（fixture）失败：${text}`).toBe(201);
}

async function listProjects(): Promise<ProjectsBody> {
  const { status, text, json } = await gatewayJson("/api/projects");
  expect(status, `GET /api/projects 失败：${text}`).toBe(200);
  return parseJson<ProjectsBody>(text, "GET /api/projects");
}

function isCanvasFixtureNode(node: CanvasNodeLike): boolean {
  const name = typeof node.data?.name === "string" ? node.data.name : "";
  return name.startsWith(FIXTURE_CANVAS_NAME_STEM);
}

/** beforeAll：固定夹具（跨跑幂等）＋真接口回读校验。 */
test.beforeAll(async () => {
  assertPorts();
  assertInsideIsolationRoot(ISOLATION_ROOT, "ISOLATION_ROOT", true);
  assertInsideIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");
  assertInsideIsolationRoot(WORKSPACE_DIR, "workspace");

  // 栈必须真活着，且 `/api/workspace` 指的就是隔离工作区。
  const workspace = await gatewayJson("/api/workspace");
  expect(workspace.status, `GET /api/workspace 失败：${workspace.text}`).toBe(200);
  const workspaceBody = parseJson<WorkspaceBody>(workspace.text, "GET /api/workspace");
  expect(
    path.resolve(workspaceBody.dir).toLowerCase(),
    "网关绑定的工作区不是本路隔离工作区",
  ).toBe(path.resolve(WORKSPACE_DIR).toLowerCase());

  // 1) 真文件（固定名；重复跑覆盖写，内容同）。
  for (const file of FIXTURE_FILES) {
    const target = path.join(WORKSPACE_DIR, file.name);
    assertInsideIsolationRoot(target, "fixture file");
    fs.writeFileSync(target, file.content, "utf8");
  }

  // 2) 真项目（GET 先查；不存在才 POST 建）。
  const projectsBefore = await listProjects();
  assertInsideIsolationRoot(projectsBefore.root, "projects root", true); // 缺省＝工作区父目录，可能等于隔离根
  let projectRow = projectsBefore.projects.find((row) => row.name === FIXTURE_PROJECT_NAME);
  if (!projectRow) {
    const created = await gatewayJson("/api/projects", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ name: FIXTURE_PROJECT_NAME }),
    });
    expect(created.status, `POST /api/projects 失败：${created.text}`).toBe(201);
    const createdBody = parseJson<{ project: ProjectRowLike }>(created.text, "POST /api/projects");
    projectRow = createdBody.project;
  }
  expect(projectRow, "隔离项目根里没有 fixture 项目").toBeTruthy();
  assertInsideIsolationRoot(projectRow.dir, "fixture project dir");
  assertInsideIsolationRoot(projectRow.canvasPath, "fixture project canvas");

  // 3) 真画布文本节点（不存在才建；建完把所有同名重复节点收成一个，并摆到远点）。
  let { canvas, version } = await readCanvasWithVersion();
  let nodes = canvas.nodes.filter(isCanvasFixtureNode);
  if (nodes.length === 0) {
    const created = await gatewayJson("/api/canvas/text-node", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        content: "r28 skill canvas fixture v1",
        name: FIXTURE_CANVAS_NAME_STEM,
      }),
    });
    expect(created.status, `POST /api/canvas/text-node 失败：${created.text}`).toBe(201);
    ({ canvas, version } = await readCanvasWithVersion());
    nodes = canvas.nodes.filter(isCanvasFixtureNode);
  }
  expect(nodes.length, "画布上没有 fixture 文本节点").toBeGreaterThan(0);

  const [kept, ...duplicates] = nodes;
  const currentPosition = kept.positions?.workflow ?? {};
  const needsSave =
    duplicates.length > 0 ||
    currentPosition.x !== CANVAS_FIXTURE_POSITION.x ||
    currentPosition.y !== CANVAS_FIXTURE_POSITION.y;
  if (needsSave) {
    const duplicateIds = new Set(duplicates.map((node) => node.id));
    const nextCanvas: CanvasDocLike = {
      ...canvas,
      nodes: canvas.nodes
        .filter((node) => !duplicateIds.has(node.id))
        .map((node) =>
          node.id === kept.id
            ? {
                ...node,
                positions: { ...(node.positions ?? {}), workflow: { ...CANVAS_FIXTURE_POSITION } },
              }
            : node,
        ),
    };
    await saveCanvasFixture(nextCanvas, version);
    ({ canvas } = await readCanvasWithVersion());
    nodes = canvas.nodes.filter(isCanvasFixtureNode);
  }
  expect(nodes.length, "fixture 画布节点去重后仍不是 1 条").toBe(1);
  const node = nodes[0];
  const nodeTitle = typeof node.data?.name === "string" ? node.data.name : node.id;

  // 4) 真接口回读：四类结果都在（mention-search 有 30s 扫描缓存，poll 等它过期重扫）。
  const canvasSearch = await gatewayJson(
    `/api/canvas/search?query=${encodeURIComponent(FIXTURE_QUERY)}&limit=20`,
  );
  expect(canvasSearch.status, `GET /api/canvas/search 失败：${canvasSearch.text}`).toBe(200);
  const matches = parseJson<CanvasSearchBody>(canvasSearch.text, "canvas search").matches ?? [];
  expect(matches.map((match) => match.id)).toContain(node.id);

  let expectedFileNames: string[] = [];
  await expect
    .poll(
      async () => {
        const mention = await gatewayJson(
          `/api/files/mention-search?workspace=${encodeURIComponent(WORKSPACE_DIR)}` +
            `&q=${encodeURIComponent(FIXTURE_QUERY)}&limit=20`,
        );
        expect(mention.status, `GET /api/files/mention-search 失败：${mention.text}`).toBe(200);
        const items = parseJson<MentionBody>(mention.text, "mention-search").items ?? [];
        expectedFileNames = items.map((item) => item.name);
        return expectedFileNames.slice().sort();
      },
      { timeout: 45_000, message: "mention-search 45s 内没有回读到全部 fixture 文件（缓存未过期？）" },
    )
    .toEqual([...FIXTURE_FILES.map((file) => file.name), nodeTitle].sort());

  const projectsAfter = await listProjects();
  expect(
    projectsAfter.projects.map((row) => row.name),
    "GET /api/projects 里没有 fixture 项目",
  ).toContain(FIXTURE_PROJECT_NAME);

  fixtures = {
    projectDir: projectRow.dir,
    canvasNodeId: node.id,
    canvasNodeTitle: nodeTitle,
    expectedFileNames,
  };
});

// ── UI helper ─────────────────────────────────────────────────────────────

const UI = {
  trigger: '[data-action-ui-id="global-search.trigger"]',
  dialog: '[data-action-ui-id="global-search.dialog"]',
  input: '[data-action-ui-id="global-search.input"]',
  results: '[data-action-ui-id="global-search.results"]',
  error: '[data-action-ui-id="global-search.error"]',
  empty: '[data-action-ui-id="global-search.empty"]',
  backdrop: '[data-action-ui-id="global-search.backdrop"]',
  resultPrefix: '[data-action-ui-id^="global-search.result."]',
  filterPrefix: '[data-action-ui-id^="global-search.filter."]',
  groupHeading: "[cmdk-group-heading]",
} as const;

const SEARCH_API_PATHS = {
  canvas: "/api/canvas/search",
  workspace: "/api/workspace",
  files: "/api/files/mention-search",
  projects: "/api/projects",
  // P-25 第二笔两条后端搜索腿（记忆那条随 P-309 撤下）。
  assetCenter: "/api/asset-center/search",
  projectAssets: "/api/files/project-asset-mention-search",
  // P-25 第三笔三条全量列表腿（每次开面第一发非空搜索各拉一次，之后走缓存）。
  workflows: "/api/comfyui/workflows",
  skills: "/api/skills",
  voices: "/api/speech/voices",
} as const;

/** 九条腿的路径（样板里逐个等回体；列表腿只在开面第一发出现）。 */
const SEARCH_LEG_PATHS = [
  SEARCH_API_PATHS.canvas,
  SEARCH_API_PATHS.workspace,
  SEARCH_API_PATHS.files,
  SEARCH_API_PATHS.projects,
  SEARCH_API_PATHS.assetCenter,
  SEARCH_API_PATHS.projectAssets,
  SEARCH_API_PATHS.workflows,
  SEARCH_API_PATHS.skills,
  SEARCH_API_PATHS.voices,
] as const;

function urlPathname(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return "";
  }
}

function waitForApi(
  page: Page,
  apiPath: string,
  method = "GET",
  matches?: (url: URL) => boolean,
): Promise<PlaywrightResponse> {
  return page.waitForResponse((response) => {
    if (response.request().method() !== method) return false;
    if (!urlPathname(response.url()).endsWith(apiPath)) return false;
    return matches ? matches(new URL(response.url())) : true;
  });
}

/** 进工作台（画布页）并等画布真挂上。 */
async function gotoWorkbench(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/workspace`, { waitUntil: "domcontentloaded" });
  await expect(page.locator(".react-flow")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".react-flow__node").first()).toBeVisible({ timeout: 30_000 });
}

/** 点顶栏 trigger 开搜索面，并吃掉「开面默认组」那一发 `GET /api/projects`。 */
async function openSearchViaTrigger(page: Page): Promise<ProjectsBody> {
  const projectsResponse = waitForApi(page, SEARCH_API_PATHS.projects);
  await page.locator(UI.trigger).click();
  await expect(page.locator(UI.dialog)).toBeVisible({ timeout: 10_000 });
  await expect(page.locator(UI.input)).toBeFocused();
  const response = await projectsResponse;
  expect(response.status(), "开面默认组 GET /api/projects 非 200").toBe(200);
  return (await response.json()) as ProjectsBody;
}

/**
 * 输入查询词并等齐**每一发都会重发的五条腿**（canvas／files／projects／
 * asset-center／project-asset-mention；记忆腿随 P-309 撤下）。
 *
 * 另外四条腿不在每发都出现：`/api/workspace` 取到根后由 `workspaceDirRef` 缓存
 * （同一面里第二次搜索不再发）；三条全量列表腿走 `searchListCache`（开面第一发
 * 各拉一次）。要断它们，用 `waitForWorkspaceAndListLegs` **在 fill 之前**挂等待。
 */
async function searchByFill(
  page: Page,
  query: string,
): Promise<
  Pick<
    Record<keyof typeof SEARCH_API_PATHS, PlaywrightResponse>,
    "canvas" | "files" | "projects" | "assetCenter" | "projectAssets"
  >
> {
  const trimmed = query.trim();
  const waits = {
    canvas: waitForApi(
      page,
      SEARCH_API_PATHS.canvas,
      "GET",
      (url) => url.searchParams.get("query") === trimmed,
    ),
    files: waitForApi(
      page,
      SEARCH_API_PATHS.files,
      "GET",
      (url) => url.searchParams.get("q") === trimmed,
    ),
    projects: waitForApi(page, SEARCH_API_PATHS.projects),
    assetCenter: waitForApi(page, SEARCH_API_PATHS.assetCenter),
    projectAssets: waitForApi(page, SEARCH_API_PATHS.projectAssets),
  };
  await page.locator(UI.input).fill(query);
  return {
    canvas: await waits.canvas,
    files: await waits.files,
    projects: await waits.projects,
    assetCenter: await waits.assetCenter,
    projectAssets: await waits.projectAssets,
  };
}

/** 开面后**第一发**非空搜索才出现的四条腿（取根＋三条全量列表）——fill 前挂。 */
function waitForWorkspaceAndListLegs(page: Page): {
  workspace: Promise<PlaywrightResponse>;
  workflows: Promise<PlaywrightResponse>;
  skills: Promise<PlaywrightResponse>;
  voices: Promise<PlaywrightResponse>;
} {
  return {
    workspace: waitForApi(page, SEARCH_API_PATHS.workspace),
    workflows: waitForApi(page, SEARCH_API_PATHS.workflows),
    skills: waitForApi(page, SEARCH_API_PATHS.skills),
    voices: waitForApi(page, SEARCH_API_PATHS.voices),
  };
}

interface ResultRowView {
  uiId: string;
  category: string;
  index: number;
  title: string;
  selected: boolean;
}

function parseResultUiId(uiId: string): { category: string; index: number } {
  const match = /^global-search\.result\.([A-Za-z]+)\.(\d+)$/.exec(uiId);
  if (!match) throw new Error(`结果行 id 不符合契约：${uiId}`);
  return { category: match[1], index: Number(match[2]) };
}

async function collectResultRows(page: Page): Promise<ResultRowView[]> {
  const raw = await page.locator(UI.resultPrefix).evaluateAll((elements) =>
    elements.map((element) => ({
      uiId: element.getAttribute("data-action-ui-id") ?? "",
      selected: element.getAttribute("data-selected") === "true",
      title: element.querySelector(":scope > span > span")?.textContent ?? "",
    })),
  );
  return raw.map((row) => ({ ...row, ...parseResultUiId(row.uiId) }));
}

function locateResultByTitle(page: Page, title: string, category?: string) {
  const scope = category
    ? page.locator(`[data-action-ui-id^="global-search.result.${category}."]`)
    : page.locator(UI.resultPrefix);
  return scope.filter({ hasText: title }).first();
}

async function expectResultRowCategory(
  page: Page,
  title: string,
  expectedCategory: string,
): Promise<string> {
  const row = locateResultByTitle(page, title, expectedCategory);
  await expect(row, `结果行「${title}」（${expectedCategory}）不在屏上`).toBeVisible();
  const uiId = (await row.getAttribute("data-action-ui-id")) ?? "";
  expect(parseResultUiId(uiId).category, `「${title}」的分类不是 ${expectedCategory}`).toBe(
    expectedCategory,
  );
  return uiId;
}

function fileExtension(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot + 1).toLowerCase() : "";
}

function md5(buffer: Buffer): string {
  return crypto.createHash("md5").update(buffer).digest("hex");
}

// ── 1. trigger（工作台，绿）───────────────────────────────────────────────

test("【工作台·顶栏】global-search.trigger：点击 → 事件 → 对话框开 → 输入聚焦 → 默认组真发 GET /api/projects（空查询零搜索）", async ({
  page,
}) => {
  await gotoWorkbench(page);

  const projectsResponsePromise = waitForApi(page, SEARCH_API_PATHS.projects);
  const requestsSinceOpen: string[] = [];
  page.on("request", (request) => requestsSinceOpen.push(`${request.method()} ${request.url()}`));

  // 第一跳：点顶栏搜索钮（`App.tsx:155` onClick → `requestGlobalSearch`）。
  await page.locator(UI.trigger).click();

  // 第二跳：`CanvasSearchOverlay` 的监听 → `setOpen(true)` → 对话框真挂载。
  await expect(page.locator(UI.dialog)).toBeVisible({ timeout: 10_000 });
  // 第三跳：打开的 rAF 聚焦真落在输入框上。
  await expect(page.locator(UI.input)).toBeFocused();
  // 第四跳：默认组真发 `GET /api/projects`（空查询那一屏的唯一请求）。
  const projectsResponse = await projectsResponsePromise;
  expect(projectsResponse.status(), "默认组 GET /api/projects 非 200").toBe(200);
  const projectsBody = (await projectsResponse.json()) as ProjectsBody;
  expect(projectsBody.projects.map((row) => row.name)).toContain(FIXTURE_PROJECT_NAME);
  expect(
    path.resolve(projectsBody.root).toLowerCase().startsWith(ISOLATION_ROOT.toLowerCase()),
    `项目根不在隔离根下：${projectsBody.root}`,
  ).toBe(true);

  // 末跳：默认组真上屏（项目组＋推荐操作组），且没有发出任何搜索请求。
  await expect(page.locator(UI.groupHeading)).toHaveText(["项目", "推荐操作"]);
  await expect(
    page.locator('[data-action-ui-id^="global-search.result.hubProject."]').filter({
      hasText: FIXTURE_PROJECT_NAME,
    }),
  ).toBeVisible();
  await page.waitForTimeout(500); // 负判据的沉降窗（空查询不发搜索）
  expect(
    requestsSinceOpen.filter((line) => {
      const url = line.split(" ").slice(1).join(" ");
      return (
        urlPathname(url).endsWith(SEARCH_API_PATHS.canvas) ||
        urlPathname(url).endsWith(SEARCH_API_PATHS.files) ||
        urlPathname(url).endsWith(SEARCH_API_PATHS.workspace)
      );
    }),
    "空查询下不应发出画布/文件/工作区搜索请求",
  ).toEqual([]);

  // 退出（键盘为辅助步骤，不计控件）：Esc 关面 + 组件卸载。
  await page.keyboard.press("Escape");
  await expect(page.locator(UI.dialog)).toHaveCount(0);
  await expect(page.locator(UI.input)).toHaveCount(0);

  // Ctrl+K 辅助入口（419 口径：不算 JSX 控件，只作入口步骤）。
  await page.keyboard.press("Control+k");
  await expect(page.locator(UI.dialog)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(UI.dialog)).toHaveCount(0);
});

// ── 2/3. trigger（首页/项目页，P-25 产品红，单列）─────────────────────────

test("【首页·顶栏】global-search.trigger（正确行为 · P-25 产品红）：点击应打开搜索对话框", async ({
  page,
}) => {
  await page.goto(`${BASE_URL}/#/home`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-shell-page="home"]')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(UI.trigger)).toBeVisible();

  // 第一跳可证：钮真派发了 `stardust:open-global-search`。
  await page.evaluate(() => {
    (window as unknown as { __r28SearchEvents: number }).__r28SearchEvents = 0;
    window.addEventListener("stardust:open-global-search", () => {
      const holder = window as unknown as { __r28SearchEvents: number };
      holder.__r28SearchEvents += 1;
    });
  });
  await page.locator(UI.trigger).click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __r28SearchEvents: number }).__r28SearchEvents))
    .toBe(1);

  // ★ 正确行为（e1 口径）：首页上点它也应打开搜索面。P-25 现状：只派事件、无收听方
  //   （`CanvasSearchOverlay` 只挂在 `CanvasView`＝工作台），对话框不会出现 ⇒ 这一行保持真红。
  //   不写 `test.fail()`、不改期望、不改产品。
  await expect(page.locator(UI.dialog)).toBeVisible({ timeout: 3_000 });
});

test("【项目页·顶栏】global-search.trigger（正确行为 · P-25 产品红）：点击应打开搜索对话框", async ({
  page,
}) => {
  await page.goto(`${BASE_URL}/#/projects`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-shell-page="projects"]')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(UI.trigger)).toBeVisible();

  await page.evaluate(() => {
    (window as unknown as { __r28SearchEvents: number }).__r28SearchEvents = 0;
    window.addEventListener("stardust:open-global-search", () => {
      const holder = window as unknown as { __r28SearchEvents: number };
      holder.__r28SearchEvents += 1;
    });
  });
  await page.locator(UI.trigger).click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __r28SearchEvents: number }).__r28SearchEvents))
    .toBe(1);

  // ★ P-25 产品红（同上）：项目页点 trigger 也应打开搜索面。
  await expect(page.locator(UI.dialog)).toBeVisible({ timeout: 3_000 });
});

// ── 4. input（样板：6 跳＋防抖＋四路真 GET＋四类结果）──────────────────────

test("【工作台·搜索】global-search.input（样板）：逐字输入 → 200ms 防抖只发一发 → 四路真 GET 200 → canvas/file/action/query 四类结果上屏", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);

  const requests: { method: string; url: string; at: number }[] = [];
  page.on("request", (request) =>
    requests.push({ method: request.method(), url: request.url(), at: Date.now() }),
  );
  const canvasMtimeBefore = fs.statSync(CANVAS_JSON).mtimeMs;

  // 第 1 跳：onChange → setQuery（逐字敲，测试防抖窗口）。
  const canvasResponse = waitForApi(
    page,
    SEARCH_API_PATHS.canvas,
    "GET",
    (url) => url.searchParams.get("query") === FIXTURE_QUERY,
  );
  const workspaceResponse = waitForApi(page, SEARCH_API_PATHS.workspace);
  const filesResponse = waitForApi(
    page,
    SEARCH_API_PATHS.files,
    "GET",
    (url) => url.searchParams.get("q") === FIXTURE_QUERY,
  );
  const projectsResponse = waitForApi(page, SEARCH_API_PATHS.projects);
  // P-25 第二/三笔：另外五条腿（两条后端搜索＋三条全量列表；记忆腿随 P-309 撤下）。
  const assetCenterResponse = waitForApi(page, SEARCH_API_PATHS.assetCenter);
  const projectAssetsResponse = waitForApi(page, SEARCH_API_PATHS.projectAssets);
  const workflowsResponse = waitForApi(page, SEARCH_API_PATHS.workflows);
  const skillsResponse = waitForApi(page, SEARCH_API_PATHS.skills);
  const voicesResponse = waitForApi(page, SEARCH_API_PATHS.voices);

  await page.locator(UI.input).pressSequentially(FIXTURE_QUERY, { delay: 40 });

  // 第 2 跳：防抖 200ms——连续 5 个字符只允许一发画布搜索（不是每字一发）。
  //   （下一发要等 200ms 定时器，所以先等回体，再数请求。）

  // 第 3-4 跳：九条腿真回体（画布 / 工作区取根 / 文件 / 项目库 / 两条后端搜索 /
  //   三条全量列表）。
  const canvas = await canvasResponse;
  expect(canvas.status(), "GET /api/canvas/search 非 200").toBe(200);
  const canvasBody = (await canvas.json()) as CanvasSearchBody;
  expect((canvasBody.matches ?? []).map((match) => match.id)).toContain(fixtures.canvasNodeId);
  const requestedUrl = new URL(canvas.url());
  expect(requestedUrl.searchParams.get("query")).toBe(FIXTURE_QUERY);
  expect(requestedUrl.searchParams.get("limit")).toBe("20");

  const workspace = await workspaceResponse;
  expect(workspace.status(), "GET /api/workspace 非 200").toBe(200);
  expect(path.resolve(((await workspace.json()) as WorkspaceBody).dir).toLowerCase()).toBe(
    path.resolve(WORKSPACE_DIR).toLowerCase(),
  );

  const files = await filesResponse;
  expect(files.status(), "GET /api/files/mention-search 非 200").toBe(200);
  const filesBody = (await files.json()) as MentionBody;
  expect((filesBody.items ?? []).map((item) => item.name).sort()).toEqual(
    [...fixtures.expectedFileNames].sort(),
  );

  const projects = await projectsResponse;
  expect(projects.status(), "搜索那一发 GET /api/projects 非 200").toBe(200);
  expect(((await projects.json()) as ProjectsBody).projects.map((row) => row.name)).toContain(
    FIXTURE_PROJECT_NAME,
  );

  // 新增五条腿：每条都必须真发；同一批里除音色外必须 200。音色腿在无本地 TTS 的
  // 隔离栈里可能是 500 或 503（worker 未起）；500 时错误条点名音色，其余结果照常上屏；
  // 503 时音色断言跳过，搜索断言继续。
  const extraLegs: readonly { path: string; response: PlaywrightResponse }[] = [
    { path: SEARCH_API_PATHS.assetCenter, response: await assetCenterResponse },
    { path: SEARCH_API_PATHS.projectAssets, response: await projectAssetsResponse },
    { path: SEARCH_API_PATHS.workflows, response: await workflowsResponse },
    { path: SEARCH_API_PATHS.skills, response: await skillsResponse },
  ];
  for (const leg of extraLegs) {
    expect(leg.response.status(), `搜索腿 ${leg.path} 非 200`).toBe(200);
  }
  const voicesStatus = (await voicesResponse).status();
  expect(
    VOICE_ACCEPTABLE_STATUSES,
    `GET /api/speech/voices 意外状态 ${voicesStatus}`,
  ).toContain(voicesStatus);
  if (voicesStatus === 500) {
    await expect(page.locator(UI.error)).toContainText("搜索失败（音色）");
  }

  // 防抖判据（等回体之后再数；再沉降 300ms 确认没有追加请求）。
  await page.waitForTimeout(300);
  const canvasHits = requests.filter(
    (entry) =>
      entry.method === "GET" &&
      urlPathname(entry.url).endsWith(SEARCH_API_PATHS.canvas) &&
      new URL(entry.url).searchParams.get("query") === FIXTURE_QUERY,
  );
  expect(canvasHits.length, `连续输入只应发 1 发画布搜索，实际 ${canvasHits.length}`).toBe(1);

  // 第 5 跳：结果状态 → 分组 → displayGroups（组序照 CATEGORY_ORDER）。
  await expect(page.locator(UI.groupHeading)).toHaveText([
    "项目",
    "文件",
    "画布节点",
    "Skill",
    "帮助",
  ]);

  // 第 6 跳：四类真结果上屏（canvas／file／action[route/open-project]／query 之后换词再验）。
  const rows = await collectResultRows(page);
  expect(rows.map((row) => row.title)).toEqual([
    FIXTURE_PROJECT_NAME,
    ...fixtures.expectedFileNames,
    fixtures.canvasNodeTitle,
    ...SKILL_STATIC_TITLES,
  ]);
  expect(rows[0].category).toBe("hubProject");
  expect(rows.filter((row) => row.category === "file")).toHaveLength(
    fixtures.expectedFileNames.length,
  );
  expect(rows.filter((row) => row.category === "canvas")).toHaveLength(1);
  expect(rows.filter((row) => row.category === "skill").map((row) => row.title)).toEqual([
    "打开 Skill",
    "管理我的 Skill",
  ]);
  expect(rows.filter((row) => row.category === "help").map((row) => row.title)).toEqual([
    "如何创建 Skill",
    "模板对应 Skill 和 Plugin",
    "如何安装 Plugin",
  ]);
  // 输入值与请求体一致。
  await expect(page.locator(UI.input)).toHaveValue(FIXTURE_QUERY);

  // 纯读：搜索窗口内没有画布保存，`canvas.json` mtime 不变。
  expect(
    requests.filter(
      (entry) => entry.method === "POST" && urlPathname(entry.url).endsWith("/api/canvas"),
    ),
    "搜索窗口内出现了画布保存请求（搜索应为纯读）",
  ).toEqual([]);
  expect(fs.statSync(CANVAS_JSON).mtimeMs, "搜索窗口内 canvas.json 被改写").toBe(canvasMtimeBefore);

  // query 类结果（action.type === "query"）：换词到「模型」，`help:model` 应上屏。
  const modelCanvasResponse = waitForApi(
    page,
    SEARCH_API_PATHS.canvas,
    "GET",
    (url) => url.searchParams.get("query") === "模型",
  );
  const modelFilesResponse = waitForApi(
    page,
    SEARCH_API_PATHS.files,
    "GET",
    (url) => url.searchParams.get("q") === "模型",
  );
  await page.locator(UI.input).fill("模型");
  const modelCanvas = await modelCanvasResponse;
  expect(modelCanvas.status(), "换词后 GET /api/canvas/search 非 200").toBe(200);
  expect((await modelFilesResponse).status()).toBe(200);
  await expect(locateResultByTitle(page, "模型选择帮助")).toBeVisible();
  await expect(page.locator(UI.input)).toHaveValue("模型");
  await expect(
    page.locator(UI.resultPrefix).filter({ hasText: FIXTURE_PROJECT_NAME }),
  ).toHaveCount(0);
});

// ── 5. input 空态（真 200 空表）────────────────────────────────────────────

test("【工作台·搜索】global-search.input：无命中查询 → 9 路真回 200 空表 → 空态上屏（不是只断容器在屏）", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);

  const query = `zzz-r28-no-match-${crypto.randomUUID().slice(0, 8)}`;
  const firstLegs = waitForWorkspaceAndListLegs(page);
  const responses = await searchByFill(page, query);
  expect(responses.canvas.status(), "GET /api/canvas/search 非 200").toBe(200);
  expect(responses.files.status(), "GET /api/files/mention-search 非 200").toBe(200);
  expect((await firstLegs.workspace).status()).toBe(200);
  expect(responses.projects.status()).toBe(200);
  // 新增五条腿真发；音色腿在无本地 TTS 的隔离栈里可能是 500 或 503（worker 未起）——
  // 500 必须有名有姓地上错误条（见下）；503 只跳过音色断言，空态/搜索断言继续。
  for (const [label, response] of [
    ["asset-center/search", responses.assetCenter],
    ["project-asset-mention-search", responses.projectAssets],
    ["comfyui/workflows", await firstLegs.workflows],
    ["skills", await firstLegs.skills],
  ] as const) {
    expect(response.status(), `GET /api/${label} 非 200`).toBe(200);
  }
  const voicesStatus = (await firstLegs.voices).status();
  expect(
    VOICE_ACCEPTABLE_STATUSES,
    `GET /api/speech/voices 意外状态 ${voicesStatus}`,
  ).toContain(voicesStatus);

  const canvasBody = (await responses.canvas.json()) as CanvasSearchBody;
  expect(canvasBody.matches ?? [], "空态查询在画布一路仍有命中").toEqual([]);
  const filesBody = (await responses.files.json()) as MentionBody;
  expect(filesBody.items ?? [], "空态查询在文件一路仍有命中").toEqual([]);
  // 两条后端搜索腿对无命中词也必须回空表（不是回全量）。
  expect(((await responses.assetCenter.json()) as { entities?: unknown[] }).entities ?? []).toEqual([]);
  expect(((await responses.projectAssets.json()) as { items?: unknown[] }).items ?? []).toEqual([]);

  await expect(page.locator(UI.empty)).toBeVisible();
  await expect(page.locator(UI.empty)).toContainText(`“${query}”没有搜到相关内容`);
  await expect(page.locator(UI.empty)).toContainText("可以试试别的关键词，或者调整筛选条件。");
  await expect(page.locator(UI.resultPrefix)).toHaveCount(0);
  // 音色腿 200 ⇒ 无错误条；真 500 ⇒ 错误条点名音色，且空态仍在（错误与空态同屏）。
  // 503（worker 未起）⇒ 跳过音色断言；空态与搜索腿断言不受影响。
  if (voicesStatus === 200) {
    await expect(page.locator(UI.error)).toHaveCount(0);
  } else if (voicesStatus === 500) {
    await expect(page.locator(UI.error)).toBeVisible();
    await expect(page.locator(UI.error)).toContainText("搜索失败（音色）");
  }
});

// ── 6. input 错误条（真 500 回体）──────────────────────────────────────────

test("【工作台·搜索】global-search.input：画布一路真 500（canvas.json 变同名目录）→ 错误条与其余腿结果**同屏**；文件恢复后重搜回到正常", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);

  const canvasBytes = fs.readFileSync(CANVAS_JSON);
  const canvasMd5 = md5(canvasBytes);
  let swapped = false;
  try {
    // 真夹具：把画布文件临时换成同名目录 ⇒ `service.get_canvas()` 读目录 → 真 500。
    fs.rmSync(CANVAS_JSON);
    fs.mkdirSync(CANVAS_JSON);
    swapped = true;

    const canvasResponsePromise = waitForApi(page, SEARCH_API_PATHS.canvas);
    const filesResponsePromise = waitForApi(page, SEARCH_API_PATHS.files);
    const projectsResponsePromise = waitForApi(page, SEARCH_API_PATHS.projects);
    // 其余五条腿也要等齐，才能断言「一条坏、其余照常上屏」。
    const assetCenterPromise = waitForApi(page, SEARCH_API_PATHS.assetCenter);
    const projectAssetsPromise = waitForApi(page, SEARCH_API_PATHS.projectAssets);
    const workflowsPromise = waitForApi(page, SEARCH_API_PATHS.workflows);
    const skillsPromise = waitForApi(page, SEARCH_API_PATHS.skills);
    const voicesPromise = waitForApi(page, SEARCH_API_PATHS.voices);
    await page.locator(UI.input).fill(FIXTURE_QUERY);

    const canvasResponse = await canvasResponsePromise;
    expect(canvasResponse.status(), "画布搜索一路应为真 500").toBe(500);
    const failureBody = (await canvasResponse.json()) as { code?: string; message?: string };
    expect(failureBody.code).toBe("INTERNAL_ERROR");
    expect(failureBody.message ?? "").toContain("canvas.json");

    // 其余八条腿仍真发；除音色外都 200——错误条点名的来源必须是「画布搜索」，
    // 不是整站失败。音色腿在无本地 TTS 的隔离栈里本身就是真 500（环境事实，不是本次夹具）。
    const filesResponse = await filesResponsePromise;
    expect(filesResponse.status(), "文件一路不应被画布失败连坐").toBe(200);
    expect((await projectsResponsePromise).status()).toBe(200);
    for (const [label, promise] of [
      ["asset-center/search", assetCenterPromise],
      ["project-asset-mention-search", projectAssetsPromise],
      ["comfyui/workflows", workflowsPromise],
      ["skills", skillsPromise],
    ] as const) {
      expect((await promise).status(), `${label} 不应被画布失败连坐`).toBe(200);
    }
    const voicesStatus = (await voicesPromise).status();
    expect(
      VOICE_ACCEPTABLE_STATUSES,
      `GET /api/speech/voices 意外状态 ${voicesStatus}`,
    ).toContain(voicesStatus);

    await expect(page.locator(UI.error)).toBeVisible();
    await expect(page.locator(UI.error)).toContainText("搜索失败（画布搜索）");
    await expect(page.locator(UI.error)).toContainText("canvas.json");
    await expect(page.locator(UI.input)).toHaveValue(FIXTURE_QUERY);

    // ★ 新口径（P-25 十条腿）：一条腿 500 时其余腿**照常上屏**——
    //   错误条与结果同屏（旧断言「结果数 0」已作废）。
    await expect(page.locator(UI.resultPrefix).first()).toBeVisible();
    await expect(
      locateResultByTitle(page, fixtures.canvasNodeTitle, "canvas"),
      "画布腿失败时不该出现画布结果",
    ).toHaveCount(0);
    await expect(locateResultByTitle(page, FIXTURE_PROJECT_NAME, "hubProject")).toBeVisible();
  } finally {
    if (swapped) {
      fs.rmSync(CANVAS_JSON, { recursive: true, force: true });
      fs.writeFileSync(CANVAS_JSON, canvasBytes);
      expect(md5(fs.readFileSync(CANVAS_JSON)), "canvas.json 恢复后字节不一致").toBe(canvasMd5);
    }
  }

  // 恢复后重搜：错误条消失、结果回来（错误态是活的，不是永久容器）。
  const recoveredCanvas = waitForApi(
    page,
    SEARCH_API_PATHS.canvas,
    "GET",
    (url) => url.searchParams.get("query") === FIXTURE_QUERY,
  );
  // 尾随空格会让 query state 变化并再次触发搜索；trim 后仍是同一个词。
  await page.locator(UI.input).fill(`${FIXTURE_QUERY} `);
  const recovered = await recoveredCanvas;
  expect(recovered.status(), "恢复后 GET /api/canvas/search 非 200").toBe(200);
  // 画布那一条错误必须消失。错误条**可能整条消失**：本栈音色腿真 200 ⇒ 本发零失败腿，
  // `shownErrors` 为空即整个条不渲染；音色腿若 500/503，则仍留着「音色」那一条
  // （两条腿独立结算——这正是十条腿的错误契约）。
  // 所以只断「不再点名画布搜索」，不能断「错误条一定存在」——Playwright 的
  // `not.toContainText` 在元素不存在时同样判红，会把"整条消失"误报成失败。
  await expect(
    page.locator(UI.error).filter({ hasText: "画布搜索" }),
    "恢复后错误条仍点名画布搜索",
  ).toHaveCount(0);
  await expect(locateResultByTitle(page, fixtures.canvasNodeTitle, "canvas")).toBeVisible();
});

// ── 7. filter.*（14 个页签逐个）───────────────────────────────────────────

test("【工作台·搜索】global-search.filter.*：4 个分组页签 + 组内下拉逐个切 → 结果真收窄 → 选中归零＋焦点回填 → 零新网络", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  const firstLegs = waitForWorkspaceAndListLegs(page);
  const responses = await searchByFill(page, FIXTURE_QUERY);
  expect(responses.canvas.status()).toBe(200);
  expect(responses.files.status()).toBe(200);
  // `runSearch` 等全部腿（含三条全量列表）结算后才上屏；列表腿回包即算，
  // 状态不计入本用例（音色腿此栈真 500，见输入篇）。
  await Promise.all([
    firstLegs.workspace,
    firstLegs.workflows,
    firstLegs.skills,
    firstLegs.voices,
  ]);
  await expect(page.locator(UI.resultPrefix).first()).toBeVisible();

  const allRows = await collectResultRows(page);
  expect(allRows.length, "all 组没有结果").toBeGreaterThan(0);
  const titlesOf = (predicate: (row: ResultRowView) => boolean): string[] =>
    allRows.filter(predicate).map((row) => row.title);
  const categoryTitles = (category: string): string[] =>
    titlesOf((row) => row.category === category);
  const byCategories = (categories: ReadonlySet<string>): string[] =>
    titlesOf((row) => categories.has(row.category));
  const fileTitles = titlesOf((row) => row.category === "file");
  const canvasTitles = titlesOf((row) => row.category === "canvas");
  const mediaTitles = (extensions: ReadonlySet<string>): string[] =>
    fileTitles.filter((title) => extensions.has(fileExtension(title)));
  const imageTitles = mediaTitles(IMAGE_EXTENSIONS);
  const videoTitles = mediaTitles(VIDEO_EXTENSIONS);
  const audioTitles = mediaTitles(AUDIO_EXTENSIONS);
  const textFileTitles = mediaTitles(TEXT_EXTENSIONS);
  // 画布文本节点的媒体档由 `data.type === "text"` 判（`inferResultMediaFilter`），
  // 上屏结果行看不到 type ⇒ 断言时把 canvas 行整体归入 text 档。
  expect(imageTitles.length, "image 子筛需要至少一个图片文件").toBeGreaterThan(0);
  expect(videoTitles.length, "video 子筛需要至少一个视频文件").toBeGreaterThan(0);
  expect(audioTitles.length, "audio 子筛需要至少一个音频文件").toBeGreaterThan(0);
  expect(textFileTitles.length, "text 子筛需要至少一个文本文件").toBeGreaterThan(0);

  // 期望值按**筛选值**（组级"全部X"＋子筛）各算一份。
  const expectedTitles: Record<string, string[]> = {
    all: allRows.map((row) => row.title),
    content: byCategories(CONTENT_CATEGORIES),
    image: imageTitles,
    video: videoTitles,
    text: [...textFileTitles, ...canvasTitles],
    audio: audioTitles,
    assets: byCategories(ASSET_CATEGORIES),
    file: fileTitles,
    // P-25 三笔的分类子筛各按同名分类收窄（与 `resultMatchesPrimaryFilter` 同格；
    // 记忆随 P-309 退役，不再有这一格）。
    assetEntity: categoryTitles("assetEntity"),
    projectAsset: categoryTitles("projectAsset"),
    workflow: categoryTitles("workflow"),
    skillPackage: categoryTitles("skillPackage"),
    voice: categoryTitles("voice"),
    hubProject: categoryTitles("hubProject"),
    actions: byCategories(ACTION_CATEGORIES),
    command: categoryTitles("command"),
    skill: categoryTitles("skill"),
    plugin: categoryTitles("plugin"),
    help: categoryTitles("help"),
  };
  const expectedCategories: Record<string, ReadonlySet<string>> = {
    all: new Set(allRows.map((row) => row.category)),
    content: CONTENT_CATEGORIES,
    image: new Set(["file", "canvas"]),
    video: new Set(["file", "canvas"]),
    text: new Set(["file", "canvas"]),
    audio: new Set(["file", "canvas"]),
    assets: ASSET_CATEGORIES,
    file: new Set(["file"]),
    assetEntity: new Set(["assetEntity"]),
    projectAsset: new Set(["projectAsset"]),
    workflow: new Set(["workflow"]),
    skillPackage: new Set(["skillPackage"]),
    voice: new Set(["voice"]),
    hubProject: new Set(["hubProject"]),
    actions: ACTION_CATEGORIES,
    command: new Set(["command"]),
    skill: new Set(["skill"]),
    plugin: new Set(["plugin"]),
    help: new Set(["help"]),
  };

  // 顶层只有 4 个分组页签；此刻停在「全部」，所以组内下拉不出现。
  await expect(page.locator(UI.filterPrefix)).toHaveCount(FILTER_GROUP_IDS.length);
  for (const id of FILTER_GROUP_IDS) {
    await expect(page.locator(`[data-action-ui-id="global-search.filter.${id}"]`)).toBeVisible();
  }

  const requestsDuringFiltering: string[] = [];
  page.on("request", (request) => {
    if (urlPathname(request.url()).includes("/canvas-api/api/")) {
      requestsDuringFiltering.push(`${request.method()} ${request.url()}`);
    }
  });

  const scopeSelect = page.locator('[data-action-ui-id="global-search.filter.scope"]');

  for (const groupId of FILTER_GROUP_IDS) {
    const tab = page.locator(`[data-action-ui-id="global-search.filter.${groupId}"]`);
    await tab.click();
    // 选中态（不是唯一判据，但是契约的一半）。
    await expect(tab).toHaveAttribute("aria-pressed", "true");
    for (const other of FILTER_GROUP_IDS) {
      if (other === groupId) continue;
      await expect(
        page.locator(`[data-action-ui-id="global-search.filter.${other}"]`),
      ).toHaveAttribute("aria-pressed", "false");
    }
    const scopes = FILTER_SCOPE_IDS[groupId];
    if (groupId === "all") {
      await expect(scopeSelect, "「全部」组不该有组内下拉").toHaveCount(0);
    } else {
      await expect(scopeSelect, `${groupId} 组缺少组内下拉`).toBeVisible();
      // 点组页签 ⇒ 落在该组第一档（组级"全部X"）。
      await expect(scopeSelect).toHaveValue(scopes[0]);
    }

    for (const scope of scopes) {
      if (groupId !== "all") await scopeSelect.selectOption(scope);
      // 组内换子筛时组页签保持选中（不跳组）。
      await expect(tab).toHaveAttribute("aria-pressed", "true");
      // 「选中索引归零 + 焦点回填」：第一行选中、输入框重新聚焦。
      const rows = await collectResultRows(page);
      expect(rows.map((row) => row.title), `${scope} 子筛的分组结果没有收窄`).toEqual(
        expectedTitles[scope],
      );
      for (const row of rows) {
        expect(
          expectedCategories[scope].has(row.category),
          `${scope} 子筛里出现了不该出现的分类：${row.uiId}`,
        ).toBe(true);
        expect(row.uiId).toMatch(
          /^global-search\.result\.(canvas|file|hubProject|skill|plugin|command|help|assetEntity|projectAsset|workflow|skillPackage|voice)\.\d+$/,
        );
      }
      if (rows.length > 0) {
        await expect(page.locator(UI.resultPrefix).first()).toHaveAttribute("data-selected", "true");
      }
      await expect(page.locator(UI.input)).toBeFocused();
      if (scope === "all") {
        await expect(page.locator(UI.groupHeading)).toHaveText([
          "项目",
          "文件",
          "画布节点",
          "Skill",
          "帮助",
        ]);
      }
    }
  }

  // 客户端过滤：整段切页签/子筛没有一条新网络。
  expect(requestsDuringFiltering, `筛选期间出现了新网络请求：${requestsDuringFiltering.join("\n")}`).toEqual(
    [],
  );
});

// ── 8. result.canvas（视口真移动）─────────────────────────────────────────

test("【工作台·搜索】global-search.result.canvas.<i>：点选 → 面关 + 视口真移动（fitView）+ 不选中节点", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, FIXTURE_QUERY);

  const uiId = await expectResultRowCategory(page, fixtures.canvasNodeTitle, "canvas");
  const viewport = page.locator(".react-flow__viewport");
  const before = (await viewport.getAttribute("style")) ?? "";
  expect(before, "点选前读不到视口 transform").toContain("transform:");

  await locateResultByTitle(page, fixtures.canvasNodeTitle, "canvas").click();

  // 第 2 跳：先关面再分派（`handleSelect` 的 ③）。
  await expect(page.locator(UI.dialog)).toHaveCount(0);
  // 第 3-4 跳：调度器等到节点量好尺寸 → `fitView({padding:0.2,maxZoom:1,duration:400})`。
  //   先等 transform 离开起点（动画开始），再等动画收口到 `maxZoom=1` 的落点
  //   （400ms 动画期间会读到中间值，不能拿第一帧当末跳）。
  const readTransform = async (): Promise<string> => (await viewport.getAttribute("style")) ?? "";
  const readScale = async (): Promise<number> => {
    const style = await readTransform();
    return Number(/scale\(([^)]+)\)/.exec(style)?.[1] ?? "NaN");
  };
  await expect.poll(readTransform, { timeout: 8_000 }).not.toBe(before);
  await expect
    .poll(readScale, { timeout: 8_000, message: "fitView 没有收口到 maxZoom=1" })
    .toBeLessThanOrEqual(1);
  const after = await readTransform();
  const scale = await readScale();
  expect(Number.isFinite(scale), `视口 transform 解析不出 scale：${after}`).toBe(true);
  // `select` 一路未传 ⇒ 只挪视口，不选中节点。
  await expect(page.locator(".react-flow__node.selected")).toHaveCount(0);
  // 结果行 id 契约（供报告引用）。
  expect(uiId).toMatch(/^global-search\.result\.canvas\.\d+$/);
});

// ── 9. result.file（新标签真读原件）───────────────────────────────────────

test("【工作台·搜索】global-search.result.file.<i>：点选 → 面关 + 新标签打开 /api/local-file，字节与原文件一致", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, FIXTURE_QUERY);

  const fileName = "r28skill-image.png";
  await expectResultRowCategory(page, fileName, "file");
  const absolutePath = `${WORKSPACE_DIR.replace(/[/\\]+$/, "")}/${fileName}`;

  const popupPromise = page.waitForEvent("popup", { timeout: 10_000 });
  await locateResultByTitle(page, fileName).click();
  await expect(page.locator(UI.dialog)).toHaveCount(0);
  const popup = await popupPromise;
  const popupUrl = popup.url();
  expect(popupUrl).toContain("/api/local-file?path=");
  expect(decodeURIComponent(popupUrl)).toContain(absolutePath);

  // 真回体：直接打网关那条口，字节必须与源文件一致（md5）。
  const served = await fetch(
    `${GATEWAY_BASE}/api/local-file?path=${encodeURIComponent(absolutePath)}`,
  );
  expect(served.status, "GET /api/local-file 非 200").toBe(200);
  const servedBytes = Buffer.from(await served.arrayBuffer());
  const originalBytes = fs.readFileSync(path.join(WORKSPACE_DIR, fileName));
  expect(md5(servedBytes), "新标签取到的字节与原文件不一致").toBe(md5(originalBytes));
  await popup.close();
});

// ── 10. result.hubProject（hash 真跳项目详情）─────────────────────────────

test("【工作台·搜索】global-search.result.hubProject.<i>：点选 → 面关 + hash 真跳 #/projects/<目录> + 项目详情上屏", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, FIXTURE_QUERY);

  await expectResultRowCategory(page, FIXTURE_PROJECT_NAME, "hubProject");
  await locateResultByTitle(page, FIXTURE_PROJECT_NAME).click();

  await expect(page.locator(UI.dialog)).toHaveCount(0);
  await expect
    .poll(() => page.evaluate(() => decodeURIComponent(window.location.hash)))
    .toBe(`#/projects/${fixtures.projectDir}`);
  await expect(page.locator('[data-shell-page="projects"]')).toBeVisible();
  await expect(page.locator('[data-action-ui-id="project-detail.breadcrumb"]')).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="project-detail.breadcrumb"]'),
  ).toContainText(FIXTURE_PROJECT_NAME);
});

// ── 11. result.command（settings → preferences）───────────────────────────

test("【工作台·搜索】global-search.result.command.<i>（settings）：点选 → 面关 + hash 真跳 #/preferences", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, "打开设置");

  await expectResultRowCategory(page, "打开设置", "command");
  await locateResultByTitle(page, "打开设置").click();

  await expect(page.locator(UI.dialog)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.location.hash)).toBe("#/preferences");
  await expect(page.locator('[data-shell-page="preferences"]')).toBeVisible();
});

// ── 12. result.route（4 个壳页 target 逐个）───────────────────────────────
//
// ★ P-313：`plugin:market`「打开 Plugin 市场」整条撤掉（本仓没有 Plugin 市场，
// 且它是推荐项 ⇒ 假入口），所以这一组从 5 条变 4 条。

test("【工作台·搜索】global-search.result.route.<i>：4 个壳页 target 逐个点 → 面关 + hash 真跳对应页", async ({
  page,
}) => {
  const cases: readonly { query: string; title: string; hash: string; page: string; category: string }[] = [
    { query: "主体素材库", title: "打开主体素材库", hash: "#/assets", page: "assets", category: "command" },
    { query: "打开 Skill", title: "打开 Skill", hash: "#/skills", page: "skills", category: "skill" },
    { query: "管理我的 Skill", title: "管理我的 Skill", hash: "#/skills", page: "skills", category: "skill" },
    { query: "管理已安装 Plugin", title: "管理已安装 Plugin", hash: "#/skills", page: "skills", category: "plugin" },
  ];

  for (const item of cases) {
    await gotoWorkbench(page);
    await openSearchViaTrigger(page);
    const responses = await searchByFill(page, item.query);
    expect(responses.canvas.status(), `${item.query} 的搜索失败`).toBe(200);

    await expectResultRowCategory(page, item.title, item.category);
    await locateResultByTitle(page, item.title).click();

    await expect(page.locator(UI.dialog)).toHaveCount(0);
    await expect
      .poll(() => page.evaluate(() => window.location.hash), {
        message: `${item.query} 没有跳到 ${item.hash}`,
      })
      .toBe(item.hash);
    await expect(page.locator(`[data-shell-page="${item.page}"]`)).toBeVisible();
  }
});

// ── 13. result.route（changelog → 支持面板真开）───────────────────────────

test("【工作台·搜索】global-search.result.help.<i>（route→changelog）：点选 → 面关 + 顶栏更新日志面板真开（不跳页）", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, "更新日志");

  await expectResultRowCategory(page, "打开更新日志", "help");
  await locateResultByTitle(page, "打开更新日志").click();

  await expect(page.locator(UI.dialog)).toHaveCount(0);
  // 落点是顶栏「支持」里的面板，不是页。
  expect(await page.evaluate(() => window.location.hash)).toBe("#/workspace");
  const panel = page.locator('[data-action-ui-id="changelog.panel"]');
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-open", "");
  await expect(panel).toContainText("更新日志");
  // 收掉面板，避免影响后续用例（本页随即被下一次 goto 重置）。
  await page.locator('[data-action-ui-id="changelog.panel.close"]').click();
  await expect(panel).not.toHaveAttribute("data-open", "");
});

// ── 13b. result.help（快捷键 → 使用说明面板真开；P-313）────────────────────

test("【工作台·搜索】global-search.result.help.<i>（route→help）：点「快捷键」→ 面关 + 顶栏使用说明面板真开（不跳设置页）", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, "快捷键");

  await expectResultRowCategory(page, "快捷键", "help");
  await locateResultByTitle(page, "快捷键").click();

  await expect(page.locator(UI.dialog)).toHaveCount(0);
  // 落点是顶栏「支持」里的使用说明面板（里面有快捷键一节），不是偏好页。
  expect(await page.evaluate(() => window.location.hash)).toBe("#/workspace");
  const panel = page.locator('[data-action-ui-id="shortcuts.panel.topbar"]');
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-open", "");
  // 收掉面板，避免影响后续用例。
  await page.locator('[data-action-ui-id="shortcuts.panel.close.topbar"]').click();
  await expect(panel).not.toHaveAttribute("data-open", "");
});

// ── 14. result.help（query 回填 + 重发搜索）───────────────────────────────

test("【工作台·搜索】global-search.result.help.<i>（query）：点选 → 面不关 + 输入框回填 + 用新词重发真搜索", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, "模型");

  await expectResultRowCategory(page, "模型选择帮助", "help");
  const refillRequest = waitForApi(
    page,
    SEARCH_API_PATHS.canvas,
    "GET",
    (url) => url.searchParams.get("query") === "model",
  );
  const refillResponse = waitForApi(
    page,
    SEARCH_API_PATHS.canvas,
    "GET",
    (url) => url.searchParams.get("query") === "model",
  );
  await locateResultByTitle(page, "模型选择帮助").click();

  // 面不关；词回填；焦点回输入框；新词真发搜索。
  await expect(page.locator(UI.dialog)).toBeVisible();
  await expect(page.locator(UI.input)).toHaveValue("model");
  await expect(page.locator(UI.input)).toBeFocused();
  const request = await refillRequest;
  expect(new URL(request.url()).searchParams.get("query")).toBe("model");
  const response = await refillResponse;
  expect(response.status(), "回填后的重新搜索非 200").toBe(200);
  await expect(locateResultByTitle(page, "模型选择帮助")).toBeVisible();
});

// ── 15. result.command（new-project → 项目页）─────────────────────────────

test("【工作台·搜索】global-search.result.command.<i>（new-project）：点选 → 面关 + hash 真跳 #/projects + 项目页上屏", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await searchByFill(page, "开始创作");

  await expectResultRowCategory(page, "开始创作", "command");
  await locateResultByTitle(page, "开始创作").click();

  await expect(page.locator(UI.dialog)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.location.hash)).toBe("#/projects");
  await expect(page.locator('[data-shell-page="projects"]')).toBeVisible();
  await expect(page.locator('[data-action-ui-id="projects-list-section"]')).toBeVisible();
});

// ── 16. backdrop（点外关 / 点内不关 / Esc）────────────────────────────────

test("【工作台·搜索】global-search.backdrop：点外 → 面关/组件卸载；点内 → 不关；Esc → 面关", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  await expect(page.locator(UI.dialog)).toBeVisible();

  // 点内（分组页签）：不关。
  await page.locator('[data-action-ui-id="global-search.filter.content"]').click();
  await expect(page.locator(UI.dialog)).toBeVisible();

  // 点外（遮罩左上角，对话框在 top-[12vh] 居中，不挡这个点）：
  // `onPointerDownOutside` → preventDefault + closeWithReason("dialog") → setOpen(false) → 卸载。
  await page.mouse.click(8, 8);
  await expect(page.locator(UI.dialog)).toHaveCount(0);
  await expect(page.locator(UI.input)).toHaveCount(0);

  // Esc（键盘辅助步骤，不计控件）：重开 → 关面。
  await page.locator(UI.trigger).click();
  await expect(page.locator(UI.dialog)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(UI.dialog)).toHaveCount(0);
});

// ── 批次 13 追加（append-only）：P-504 选中夹回（观测位）────────────────────
//
// 依据：`W4-B9-CONTROL-RECEIPT.md` §5-O1「7 条时选中 canvas.6（末条）→ 查询缩到
// 2 条后选中变 file.0（首条）」；历史问题总表（2026-10-17，不入本仓）P-504 已定性为
// **既有行为/非缺陷**（pre/post A/B 同读数），方向待 design 裁定。
// ★ 本用例只写**不变量**：选中仍在有效范围、且恰 1 条；**不把 first/last 写成期望**，
//   也不用 `test.fail`（现状不是缺陷，只是观测）。
//
// 负向可红点（给 e1）：把 `CanvasSearchDialog.tsx` 里 `clamp-selection` 的 dispatch
// 删掉 ⇒ 结果收窄后选中序号仍停在 6，超出 [0,1]，`index <= 1` 断言红。

test("@b13 @observation 选中夹回（P-504）：结果收窄后选中仍在有效范围、且恰 1 条；方向待裁定", async ({
  page,
}) => {
  await gotoWorkbench(page);
  await openSearchViaTrigger(page);
  const firstLegs = waitForWorkspaceAndListLegs(page);
  await searchByFill(page, FIXTURE_QUERY);
  await Promise.all([
    firstLegs.workspace,
    firstLegs.workflows,
    firstLegs.skills,
    firstLegs.voices,
  ]);
  await expect(page.locator(UI.resultPrefix).first()).toBeVisible();

  const allRows = await collectResultRows(page);
  expect(allRows.length, "「skill」这发应有 ≥7 条结果（B9 现场是 7 条）").toBeGreaterThanOrEqual(7);

  // 选中末条：初始选中首条，ArrowDown N-1 次到末条。
  for (let step = 0; step < allRows.length - 1; step += 1) {
    await page.keyboard.press("ArrowDown");
  }
  const beforeRows = await collectResultRows(page);
  const selectedBefore = beforeRows.filter((row) => row.selected);
  expect(selectedBefore, "ArrowDown 到末条后应有且只有 1 条选中").toHaveLength(1);
  expect(selectedBefore[0].index, "箭头选中应落在末条（这是造现场的步骤，不是夹回期望）").toBe(
    allRows.length - 1,
  );

  // 收窄到一个恰好 2 条的查询：画布节点名 → 画布结果 1 条 ＋ 同名 .md 文件结果 1 条。
  const narrowQuery = fixtures.canvasNodeTitle;
  const narrowLegs = await searchByFill(page, narrowQuery);
  expect(narrowLegs.canvas.status()).toBe(200);
  expect(narrowLegs.files.status()).toBe(200);

  // 只断言不变量（web-first：等结果真的收窄到 2 条并且选中已夹回有效范围）。
  await expect
    .poll(
      async () => {
        const rows = await collectResultRows(page);
        const selected = rows.filter((row) => row.selected);
        return (
          rows.length === 2 &&
          selected.length === 1 &&
          selected[0].index >= 0 &&
          selected[0].index <= 1
        );
      },
      { timeout: 15_000, message: "收窄到 2 条后选中未夹回有效范围，或选中不是恰 1 条" },
    )
    .toBe(true);

  const afterRows = await collectResultRows(page);
  const selectedAfter = afterRows.filter((row) => row.selected);
  expect(afterRows, `查询「${narrowQuery}」应收窄到 2 条`).toHaveLength(2);
  expect(selectedAfter, "夹回后必须恰有 1 条选中").toHaveLength(1);
  expect(selectedAfter[0].index, "选中序号必须落在有效范围 [0,1]").toBeGreaterThanOrEqual(0);
  expect(selectedAfter[0].index, "选中序号必须落在有效范围 [0,1]").toBeLessThanOrEqual(1);
  // 方向（first / last）不作期望：见用例头 P-504 观测口径。
});
