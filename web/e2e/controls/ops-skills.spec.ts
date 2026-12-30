/**
 * R20 · 生成运维 8 ＋ 技能 8 —— **真机链**（16 个控件 / 16 条用例）。
 *
 * ## 层与入口
 * **真机层**：`server.entry.main` 起的真网关（真 HTTP / 真磁盘 / 真日志）＋ vite dev；
 * 触发一律走 UI（两个面板的埋点是 `data-testid`，不是 `data-action-ui-id`，见下）。
 * **不使用 `page.route`**；生成运维的「在途账本 / 队列表」与技能的「权限文件」全部是
 * **隔离根下的真实文件**，末跳断的就是这些文件的字节与回执体。
 *
 * ## 栈与隔离（派单第 3 节 + ★R20 技能写盘）
 * - 网关 `127.0.0.1:8883`；vite `5233`（`CANVAS_GATEWAY_URL=http://127.0.0.1:8883`）；
 * - 隔离根 `%TEMP%/2c-e2e/controls-r20/`（默认值，可用 `E2E_ISOLATION_ROOT` 覆盖）：
 *   - `ws/canvas.json` —— 网关工作区（`main(Path(ws/canvas.json))`；在途账本在 `ws/.stardust/`）；
 *   - `data/` —— `STARDUST_DATA_DIR`（队列表在 `data/.stardust/generation-queue.json`）；
 *   - `data/skill-permissions.json` —— **`STARDUST_SKILL_PERMISSIONS_FILE` 的落点**（硬要求）；
 *   - `skills/` —— `STARDUST_SKILLS_DIR`（本 spec 写入的夹具技能包）；
 *   - `home/` —— `USERPROFILE`（把 `~/StardustCanvas/skills` 与技能插件数据目录指进隔离根）。
 * - `beforeAll` 用**真 HTTP 哨兵**证明网关读的确实是这几个落点：队列表哨兵记录出现在
 *   `GET /api/generation-queue/summary`、夹具技能出现在 `GET /api/skills`；
 *   技能的写盘由 toggle 用例断言到 `skill-permissions.json` 的字节。
 *
 * ## 每条用例的注释
 * 按链路口径写「跳 1 → 跳 2 → … → 末跳」，并在对应行前注明断的是请求/响应、DOM、
 * 盘上文件还是回执体。
 *
 * ## 定位器口径
 * 两个面板（`GenerationOpsPanel.tsx` / `SkillsPanel.tsx`）的埋点都是 `data-testid`；
 * playwright 配置把 `testIdAttribute` 指向 `data-action-ui-id`，所以这里统一用
 * `[data-testid="…"]` 精确寻址，不按文本猜结构。
 *
 * ## ★ 2026-10-23 成片台改版适配（只改测试，产品未动）
 * 旧→新逐条见 `openAdvanced` 上方那张表。另：本文件各用例上方的
 * `GenerationOpsPanel.tsx:<行号>` 链路坐标写于改版前，**行号已随重排漂移**；
 * 断言口径已按新语义改，行号坐标待链路台账下一轮统一回写（本笔不猜新行号）。
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import {
  expect,
  test,
  type Locator,
  type Page,
  type Response as PlaywrightResponse,
} from "@playwright/test";

test.setTimeout(120_000);

// ── 环境（缺一即停，不猜；所有写路径必须落在隔离根下）────────────────────

const BASE_URL = (process.env.E2E_BASE_URL ?? "http://localhost:5233").replace(/\/+$/, "");
const GATEWAY_URL = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8883").replace(/\/+$/, "");
const ISOLATION_ROOT = (
  process.env.E2E_ISOLATION_ROOT ?? path.join(os.tmpdir(), "2c-e2e", "controls-r20")
).trim();
// ★ 模块顶层不许 throw（P-426 哨兵）：空隔离根改为**整文件跳过**并说清原因。
test.skip(
  ISOLATION_ROOT === "",
  "E2E_ISOLATION_ROOT 为空：无法证明写路径落在隔离根下（见 web/e2e/README.md）",
);

const CANVAS_JSON = path.resolve(
  process.env.E2E_CANVAS_JSON ?? path.join(ISOLATION_ROOT, "ws", "canvas.json"),
);
const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const DATA_ROOT = path.resolve(process.env.E2E_QUEUE_ROOT ?? path.join(ISOLATION_ROOT, "data"));
const QUEUE_FILE = path.join(DATA_ROOT, ".stardust", "generation-queue.json");
const ACTIVE_FILE = path.join(WORKSPACE_DIR, ".stardust", "active-generations.json");
const SKILLS_DIR = path.resolve(
  process.env.E2E_SKILLS_DIR ?? path.join(ISOLATION_ROOT, "skills"),
);
const PERMISSIONS_FILE = path.resolve(
  process.env.E2E_PERMISSIONS_FILE ?? path.join(DATA_ROOT, "skill-permissions.json"),
);

const SKILLS_PANEL = '[data-testid="skills-panel"]';
const OPS_PANEL = '[data-testid="generation-ops-panel"]';

/** 本进程唯一标签：产物类夹具名带上它（同一数据目录连跑时不撞旧文件）。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

// ── 隔离根硬判（越界立即红，绝不写真实目录）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT);
  const resolved = path.resolve(candidate);
  const relative = path.relative(root, resolved);
  if (relative !== "" && (relative.startsWith("..") || path.isAbsolute(relative))) {
    throw new Error(
      `${label} escapes the R20 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside controls-r20.",
    );
  }
}

// ── 盘面小件 ─────────────────────────────────────────────────────────────

function ui(page: Page, testId: string) {
  return page.locator(`[data-testid="${testId}"]`);
}

function readJson<T>(filePath: string): T {
  return JSON.parse(fs.readFileSync(filePath, "utf8")) as T;
}

function writeJson(filePath: string, value: unknown): void {
  assertUnderIsolationRoot(filePath, "JSON fixture");
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, JSON.stringify(value, null, 2), "utf8");
}

/** 浏览器侧请求路径（vite 代理前缀 `/canvas-api` 也算在 pathname 里）：按尾部 + 方法判身份。 */
function isBrowserResponse(
  response: PlaywrightResponse,
  apiPathSuffix: string,
  method: string,
): boolean {
  const pathname = new URL(response.url()).pathname;
  return pathname.endsWith(apiPathSuffix) && response.request().method() === method;
}

function waitForApi(page: Page, apiPathSuffix: string, method: string) {
  return page.waitForResponse((response) => isBrowserResponse(response, apiPathSuffix, method));
}

// ── 页面入口 ─────────────────────────────────────────────────────────────

async function assertGatewayReady(): Promise<void> {
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
}

async function bootSkills(page: Page): Promise<void> {
  await assertGatewayReady();
  await page.goto(`${BASE_URL}/#/skills`);
  await page.locator(SKILLS_PANEL).waitFor();
  await page.locator('[data-testid="skills-row"]').first().waitFor();
}

async function bootOutputs(page: Page): Promise<void> {
  await assertGatewayReady();
  await page.goto(`${BASE_URL}/#/outputs`);
  await page.locator(OPS_PANEL).waitFor();
}

// ── 2026-10-23 成片台改版后的定位口径 ─────────────────────────────────────
// 旧→新（本文件全部相关断言按此改写）：
//   ① 顶上一句「排队中 X · 运行中 Y · 合计 Z」→ 三块数字块（`generation-ops-stat-*`）
//      ＋同作用域结果句「共 N 组，排队 X，生成 Y」（`generation-ops-result-sentence`）；
//   ② 逐条长句「模型（类型／来源）：排队 X · 运行 Y · 合计 Z」→ 六列表格行
//      （类型/来源显示中文标签，计数各占一列）；
//   ③ 任务状态后端原词 `processing`／`succeeded` → 三档中文词「处理中／已完成／生成失败」；
//   ④ 任务号查询 / 账本详情 / 节点动作收进「高级」折叠区（默认收起）⇒ 交互前先展开。

/** 展开「高级：任务号查询 / 账本详情 / 节点动作」折叠区（幂等）。 */
async function openAdvanced(page: Page): Promise<void> {
  const advanced = page.locator(`${OPS_PANEL} details`).first();
  const isOpen = await advanced.evaluate((element) => (element as HTMLDetailsElement).open);
  if (!isOpen) await advanced.locator("summary").click();
  await expect(advanced).toHaveAttribute("open", "");
}

/** 三块数字块＝服务端全局数（不随筛选变）。 */
async function expectSummaryNumbers(
  page: Page,
  expected: { queued: number; running: number; total: number },
): Promise<void> {
  await expect(ui(page, "generation-ops-stat-queued")).toHaveText(`排队${expected.queued}`);
  await expect(ui(page, "generation-ops-stat-running")).toHaveText(`生成中${expected.running}`);
  // 合计块还带一条「生成中/合计」占比条（如 1/4）⇒ 按整块文案正则断。
  await expect(ui(page, "generation-ops-stat-total")).toHaveText(
    new RegExp(`^合计${expected.total}(?:${expected.running}\\/${expected.total})?$`),
  );
}

/** 结果句与可见行同作用域（「共 N 组，排队 X，生成 Y」）。 */
async function expectResultSentence(
  page: Page,
  expected: { groups: number; queued: number; running: number },
): Promise<void> {
  await expect(ui(page, "generation-ops-result-sentence")).toHaveText(
    `共 ${expected.groups} 组，排队 ${expected.queued}，生成 ${expected.running}`,
  );
}

/** 表格行的类型/来源/三计数（列序＝模型/类型/来源/排队/生成/合计）。 */
async function expectQueueRowCells(
  row: Locator,
  expected: { type: string; source: string; queued: number; running: number; total: number },
): Promise<void> {
  await expect(row.locator("td").nth(1)).toHaveText(expected.type);
  await expect(row.locator("td").nth(2)).toHaveText(expected.source);
  await expect(row.locator("td").nth(3)).toHaveText(String(expected.queued));
  await expect(row.locator("td").nth(4)).toHaveText(String(expected.running));
  await expect(row.locator("td").nth(5)).toHaveText(String(expected.total));
}

// ── 技能夹具（全部写在隔离根 `skills/` 下）──────────────────────────────

interface SkillFixture {
  readonly name: string;
  /** 相对技能目录的文件；`Buffer` 用于二进制（图片）。 */
  readonly files?: Readonly<Record<string, string | Buffer>>;
}

/** 1×1 透明 PNG（浏览器可解码；只用于「图片文件上屏」支）。 */
const TINY_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

const SKILL_FIXTURES: readonly SkillFixture[] = [
  { name: "r20-alpha" },
  { name: "r20-beta" },
  { name: "r20-gamma" },
  { name: "r20-toggle" },
  { name: "r20-copy" },
  {
    name: "r20-files",
    files: {
      "top.txt": "top-level file for R20\n",
      "sub/nested.md": "# nested\n\nR20 nested file\n",
      "pixel.png": TINY_PNG,
      // 服务端上限 500KB（`skills_service.MAX_SKILL_FILE_SIZE`）⇒ 这一份必落「文件过大」支。
      "huge.txt": `${"x".repeat(500 * 1024 + 64)}\n`,
    },
  },
];

function ensureSkillFixtures(): void {
  for (const fixture of SKILL_FIXTURES) {
    const skillDir = path.join(SKILLS_DIR, fixture.name);
    assertUnderIsolationRoot(skillDir, "skill fixture dir");
    fs.mkdirSync(skillDir, { recursive: true });
    const frontmatter = [
      "---",
      `name: ${fixture.name}`,
      `summary: ${fixture.name} summary`,
      `summary-cn: ${fixture.name} 摘要`,
      `display-name-zh: ${fixture.name} 中文名`,
      "---",
      "",
      `# ${fixture.name}`,
      "",
    ].join("\n");
    fs.writeFileSync(path.join(skillDir, "SKILL.md"), frontmatter, "utf8");
    for (const [relativePath, content] of Object.entries(fixture.files ?? {})) {
      const target = path.join(skillDir, relativePath);
      assertUnderIsolationRoot(target, "skill fixture file");
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.writeFileSync(target, content);
    }
  }
}

// ── 生成运维盘面夹具 ─────────────────────────────────────────────────────

type JsonRecord = Record<string, unknown>;

interface QueueRecordOptions {
  readonly id: string;
  readonly nodeId?: string;
  readonly model?: string;
  readonly backend?: string;
  readonly mediaType?: "image" | "video" | "audio";
  readonly source?: "canvas" | "agent" | "canvas_group" | "unknown";
  readonly status?: "queued" | "running";
}

/** 一条**合读侧判据**的队列记录（`is_queue_ownership_record`）。 */
function queueRecord(options: QueueRecordOptions): JsonRecord {
  const now = Date.now();
  const record: JsonRecord = {
    id: options.id,
    model: options.model ?? "MiniMax-H3",
    backend: options.backend ?? "comfyui",
    mediaType: options.mediaType ?? "video",
    source: options.source ?? "canvas_group",
    workspaceDir: path.resolve(WORKSPACE_DIR),
    status: options.status ?? "queued",
    enqueuedAt: now,
    updatedAt: now,
    // 进程号必须是「活着的整数」：读侧判据 + 所有权快照两处都看它。
    processId: process.pid,
  };
  if (options.nodeId !== undefined) record.replaceNodeId = options.nodeId;
  return record;
}

interface ActiveRecordOptions {
  readonly taskId: string;
  readonly nodeId: string;
  readonly mediaType?: "image" | "video" | "audio";
  readonly backend?: string;
  readonly updatedAt?: number;
}

/** 一条**合读侧判据**的在途记录（`is_active_ownership_record`）。 */
function activeRecord(options: ActiveRecordOptions): JsonRecord {
  return {
    schemaVersion: 2,
    id: `${options.mediaType ?? "video"}:${options.taskId}`,
    mediaType: options.mediaType ?? "video",
    backend: options.backend ?? "comfyui",
    taskId: options.taskId,
    request: { replace_node_id: options.nodeId },
    startedAt: 1_700_000_000_000,
    updatedAt: options.updatedAt ?? 1_700_000_000_000,
    attempts: 0,
    recoveryPhase: "cloud_pending",
  };
}

function writeQueue(records: readonly JsonRecord[]): void {
  writeJson(QUEUE_FILE, { schemaVersion: 1, records });
}

function readQueueRecords(): JsonRecord[] {
  return readJson<{ records: JsonRecord[] }>(QUEUE_FILE).records;
}

function writeActive(records: readonly JsonRecord[]): void {
  writeJson(ACTIVE_FILE, {
    schemaVersion: 2,
    records,
    cancelTombstones: [],
    turnHandoffMarkers: [],
  });
}

function readActiveRecords(): JsonRecord[] {
  return readJson<{ records: JsonRecord[] }>(ACTIVE_FILE).records;
}

/** 直接写权威画布文件（与网关同一份盘面；`Canvas` 按 mtime/size 指纹重载）。 */
function writeCanvas(nodes: readonly JsonRecord[]): void {
  writeJson(CANVAS_JSON, { version: 1, mode: "freeform", nodes, edges: [] });
}

function canvasNode(nodeId: string, data: JsonRecord): JsonRecord {
  return {
    id: nodeId,
    type: "image",
    positions: { x: 0, y: 0 },
    data: { mediaType: "video", model: "MiniMax-H3", model_id: "MiniMax-H3", ...data },
  };
}

async function canvasNodeData(page: Page, nodeId: string): Promise<JsonRecord> {
  const response = await page.request.get(`${GATEWAY_URL}/api/canvas`);
  expect(response.status()).toBe(200);
  const canvas = (await response.json()) as { nodes: JsonRecord[] };
  const node = canvas.nodes.find((candidate) => candidate.id === nodeId);
  expect(node, `canvas.json 里应有节点 ${nodeId}`).toBeTruthy();
  return (node?.data ?? {}) as JsonRecord;
}

// ── 每个用例前必须成立的隔离前提 ─────────────────────────────────────────

test.describe("R20 · 生成运维／技能控件全量（真机链）", () => {
  test.beforeAll(async () => {
    for (const target of [CANVAS_JSON, QUEUE_FILE, ACTIVE_FILE, PERMISSIONS_FILE, SKILLS_DIR]) {
      assertUnderIsolationRoot(target, "R20 isolation target");
    }
    fs.mkdirSync(WORKSPACE_DIR, { recursive: true });
    fs.mkdirSync(DATA_ROOT, { recursive: true });
    ensureSkillFixtures();
    if (!fs.existsSync(PERMISSIONS_FILE)) {
      writeJson(PERMISSIONS_FILE, {});
    }

    await assertGatewayReady();

    // ★ 哨兵 1：队列表落点。写入一条哨兵记录 → 真 HTTP 读回来 → 删掉。
    writeQueue([queueRecord({ id: "r20-sentinel-queue", nodeId: "r20-sentinel-node" })]);
    const summaryResponse = await fetch(`${GATEWAY_URL}/api/generation-queue/summary`);
    expect(summaryResponse.status, "GET /api/generation-queue/summary 应 200").toBe(200);
    const summary = (await summaryResponse.json()) as { total: number };
    expect(
      summary.total,
      "队列表哨兵没被网关读到：STARDUST_DATA_DIR 没指到隔离根 data/",
    ).toBe(1);
    fs.rmSync(QUEUE_FILE, { force: true });

    // ★ 哨兵 2：技能目录落点。夹具技能必须出现在真 HTTP 清单里。
    const skillsResponse = await fetch(`${GATEWAY_URL}/api/skills`);
    expect(skillsResponse.status, "GET /api/skills 应 200").toBe(200);
    const skills = (await skillsResponse.json()) as { name: string }[];
    expect(
      skills.map((row) => row.name),
      "夹具技能没被网关扫到：STARDUST_SKILLS_DIR 没指到隔离根 skills/",
    ).toEqual(expect.arrayContaining(["r20-alpha", "r20-toggle", "r20-files"]));

    // ★ 哨兵 3：权限文件落点（写盘归属由 toggle 用例断言字节；这里只证明文件在隔离根内）。
    expect(fs.existsSync(PERMISSIONS_FILE), `权限文件不在：${PERMISSIONS_FILE}`).toBe(true);
  });

  // ── 样板（写入类）：skills-toggle-{name} ─────────────────────────────────
  // 链路（许可生成运维技能族链路勘测（2026-10-17，不入本仓）1.3）：
  //   跳 1 `SkillsPanel.tsx:387` onClick → `:201` handleToggle
  //   跳 2 `skillsApi.ts:141` → `:108` fetch（POST /api/skills/{name}/toggle，体 {enabled}）
  //   跳 3 `src/server/routers/skills.py:326` → `skills_service.py:1542` toggle_skill
  //   跳 4 `skills_service.py:1580` persist_overrides → `:1332` 临时件＋os.replace
  //   末跳 写盘 `<STARDUST_SKILL_PERMISSIONS_FILE>`（隔离根）＋ 200 回体 → 行状态翻＋提示。
  test("【入口·技能包】skills-toggle-r20-toggle：POST toggle 200 → 写盘 skill-permissions.json → 行状态翻＋提示", async ({
    page,
  }) => {
    await bootSkills(page);

    const row = page.locator('[data-testid="skills-row"][data-skill-name="r20-toggle"]');
    await expect(row, "技能行 r20-toggle 应在清单里").toBeVisible();
    const toggleButton = row.locator('[data-testid="skills-toggle-r20-toggle"]');
    await expect(toggleButton).toBeVisible();

    // 起手态：钮文案说的是「按下去会做什么」——以此反推当前状态（两次连跑方向会翻）。
    const buttonTextBefore = (await toggleButton.innerText()).trim();
    const wasEnabled = buttonTextBefore === "已停用";
    const nextEnabled = !wasEnabled;

    // 跳 2：点击 → 真请求（身份＝本次 skill 名 + 体里的目标态）。
    const toggleRequest = page.waitForRequest(
      (request) =>
        new URL(request.url()).pathname.endsWith("/api/skills/r20-toggle/toggle") &&
        request.method() === "POST",
    );
    const toggleResponse = waitForApi(page, "/api/skills/r20-toggle/toggle", "POST");
    await toggleButton.click();

    const requestBody = (await (await toggleRequest).postDataJSON()) as { enabled: boolean };
    expect(requestBody).toEqual({ enabled: nextEnabled });

    // 跳 3：真回执 200（`{ok, skill, userOverrides}`）——`skill.enabled` 是服务端读盘后的真值。
    const response = await toggleResponse;
    expect(response.status(), "POST toggle 应 200（不是 201）").toBe(200);
    const body = (await response.json()) as {
      ok: boolean;
      skill: { name: string; enabled: boolean };
      userOverrides: Record<string, string>;
    };
    expect(body.ok).toBe(true);
    expect(body.skill.name).toBe("r20-toggle");
    expect(body.skill.enabled).toBe(nextEnabled);

    // 跳 4／末跳 A：写盘——`STARDUST_SKILL_PERMISSIONS_FILE` 的字节（隔离根内）。
    assertUnderIsolationRoot(PERMISSIONS_FILE, "skill permissions file");
    // 服务端 persist_overrides 在响应前完成；仍用 poll 防文件系统延迟。
    await expect
      .poll(() => readJson<Record<string, string>>(PERMISSIONS_FILE)["r20-toggle"] ?? null)
      .toBe(nextEnabled ? "allow" : null);
    const overrides = readJson<Record<string, string>>(PERMISSIONS_FILE);
    if (nextEnabled) {
      expect(overrides["r20-toggle"]).toBe("allow");
    } else {
      // base 权限为空且无通配 ⇒ 关＝删覆盖（`skills_service.py` toggleSkill 的最后一支）。
      expect(Object.prototype.hasOwnProperty.call(overrides, "r20-toggle")).toBe(false);
    }

    // 末跳 B：上屏——行状态文字翻、钮文案翻（说的是下一步）、提示上屏。
    const expectedLabel = nextEnabled ? "已启用" : "已停用";
    const statusSpan = row.locator("span").filter({ hasText: /^已(启用|停用)$/ }).first();
    await expect(statusSpan).toHaveText(expectedLabel);
    await expect(toggleButton).toHaveText(nextEnabled ? "已停用" : "已启用");
    await expect(ui(page, "skills-notice")).toHaveText(`已切换 · r20-toggle → ${expectedLabel}`);
  });

  // ── skills-view-all ─────────────────────────────────────────────────────
  // 链路：`SkillsPanel.tsx:312` onClick → `:171` load("all") → `:186` effect →
  //   `skillsApi.ts:125` → `:108` fetch → `skills.py:299` → `skills_service.py:1439`
  //   list_skills（`:1404` 扫三处目录、`:1363` 读 SKILL.md）→ 读盘 → 行上屏。
  // ★ 必须先从「运行时」切回：起手视图就是 all，直接点「全部」不会触发 setView 变更、
  //   也不会重发请求（本用例因此先点运行时、再点全部——两跳都是真请求）。
  test("【入口·技能包】skills-view-all：运行时→全部 各发一条 GET，全部清单读盘上屏", async ({
    page,
  }) => {
    await bootSkills(page);
    await expect(ui(page, "skills-stat-value-total")).toHaveText(String(SKILL_FIXTURES.length));

    // 跳 1：运行时视图（真请求 `GET /api/skills/runtime`）。
    const runtimeResponse = waitForApi(page, "/api/skills/runtime", "GET");
    await ui(page, "skills-view-runtime").click();
    expect((await runtimeResponse).status()).toBe(200);
    await expect(ui(page, "skills-runtime-note")).toBeVisible();

    // 跳 2：全部视图（真请求 `GET /api/skills`，裸数组回体）。
    const allResponse = waitForApi(page, "/api/skills", "GET");
    await ui(page, "skills-view-all").click();
    const response = await allResponse;
    expect(response.status()).toBe(200);
    const rows = (await response.json()) as { name: string }[];
    expect(rows.map((row) => row.name).sort()).toEqual(
      SKILL_FIXTURES.map((fixture) => fixture.name).sort(),
    );

    // 末跳：全部清单上屏（行数＝夹具数；运行时口径句消失）。
    await expect(page.locator('[data-testid="skills-row"]')).toHaveCount(SKILL_FIXTURES.length);
    await expect(ui(page, "skills-runtime-note")).toHaveCount(0);
  });

  // ── skills-view-runtime ────────────────────────────────────────────────
  // 链路：`SkillsPanel.tsx:321` onClick → `:171` load("runtime") → `:186` effect →
  //   `skillsApi.ts:133` → fetch → `skills.py:309` → `skills_service.py:1496`
  //   list_runtime_skills → `:1504` list_skills → 读盘 → 行上屏 ＋ 降级口径句。
  test("【入口·技能包】skills-view-runtime：GET /api/skills/runtime 200 → 行上屏＋降级口径句", async ({
    page,
  }) => {
    await bootSkills(page);
    const runtimeResponse = waitForApi(page, "/api/skills/runtime", "GET");
    await ui(page, "skills-view-runtime").click();
    const response = await runtimeResponse;
    expect(response.status()).toBe(200);
    const rows = (await response.json()) as { name: string }[];
    expect(rows.map((row) => row.name)).toEqual(
      expect.arrayContaining(SKILL_FIXTURES.map((fixture) => fixture.name)),
    );

    // 末跳：运行时口径句上屏＋清单仍是本地降级那一份（与「全部」同形）。
    await expect(ui(page, "skills-runtime-note")).toContainText("服务端恒走本地降级");
    await expect(page.locator('[data-testid="skills-row"]')).toHaveCount(SKILL_FIXTURES.length);
    // 选中态走 Button 的 variant（default=bg-primary / secondary）——面板没给这两颗钮
    // 埋 `aria-pressed`（与生成运维的筛选钮不同），所以按可见类断言。
    await expect(ui(page, "skills-view-runtime")).toHaveClass(/bg-primary/);
    await expect(ui(page, "skills-view-all")).not.toHaveClass(/bg-primary/);
  });

  // ── skills-search ───────────────────────────────────────────────────────
  // 链路：`SkillsPanel.tsx:305` onChange → `:263` filtered（纯客户端收窄）→ 行子集变化；
  //   统计三块**不随搜索变**（`:265` 的 `countSkills(rows)`，口径见面板文件头注）。
  test("【入口·技能包】skills-search：输入即收窄（含 / 快捷键前缀），全程不再发网", async ({
    page,
  }) => {
    await bootSkills(page);
    let listRequests = 0;
    page.on("request", (request) => {
      if (
        request.method() === "GET" &&
        new URL(request.url()).pathname.endsWith("/api/skills")
      ) {
        listRequests += 1;
      }
    });

    const search = ui(page, "skills-search");
    // 跳 1：名字子串 → 只剩 r20-beta。
    await search.fill("beta");
    await expect(page.locator('[data-testid="skills-row"]')).toHaveCount(1);
    await expect(page.locator('[data-testid="skills-row"]')).toHaveAttribute(
      "data-skill-name",
      "r20-beta",
    );

    // 跳 2：`/` 前缀＝按调用键过滤 → 只剩 r20-alpha。
    await search.fill("/alpha");
    await expect(page.locator('[data-testid="skills-row"]')).toHaveCount(1);
    await expect(page.locator('[data-testid="skills-row"]')).toHaveAttribute(
      "data-skill-name",
      "r20-alpha",
    );

    // 末跳：筛空 → 空态；统计三块仍是**全量**（不是筛后子集）。
    await search.fill("no-such-skill-xyz");
    await expect(ui(page, "skills-empty")).toBeVisible();
    await expect(ui(page, "skills-stat-value-total")).toHaveText(String(SKILL_FIXTURES.length));
    await expect(ui(page, "skills-stat-value-enabled")).toHaveText(/\d+/);

    // 纯客户端：以上输入一条清单请求都没发。
    expect(listRequests, "搜索只收窄本地清单，不得重发 /api/skills").toBe(0);
  });

  // ── skills-reload ──────────────────────────────────────────────────────
  // 链路（P-16 修复后 `af73bbff`）：`SkillsPanel.tsx` 的 `handleReload` → `skillsApi`
  //   POST `/api/skills/reload` → 路由先 `to_thread(Skills.refresh)`（丢构造期
  //   目录快照 + 重扫 SKILL.md，失败 500 不假装成功）→ emit → 200 `{ok:true}` →
  //   前端 `setNotice` 后**重拉** `GET /api/skills` → 新清单上屏。
  test("【入口·技能包】skills-reload：POST reload 200 → 真重扫 + 重拉清单 1 次 → 提示上屏；权限文件不动", async ({
    page,
  }) => {
    await bootSkills(page);
    const permissionsBefore = fs.readFileSync(PERMISSIONS_FILE, "utf8");
    const skillMtimeBefore = fs.statSync(path.join(SKILLS_DIR, "r20-alpha", "SKILL.md")).mtimeMs;

    let listRequestsAfterReload = 0;
    page.on("request", (request) => {
      if (
        request.method() === "GET" &&
        new URL(request.url()).pathname.endsWith("/api/skills")
      ) {
        listRequestsAfterReload += 1;
      }
    });

    const reloadResponse = waitForApi(page, "/api/skills/reload", "POST");
    await ui(page, "skills-reload").click();
    const response = await reloadResponse;
    expect(response.status(), "reload 应 200（不是 201）").toBe(200);
    expect((await response.json()) as { ok: boolean }).toEqual({ ok: true });

    // 末跳 A：提示上屏。
    await expect(ui(page, "skills-notice")).toHaveText("已重新加载技能清单");

    // 末跳 B：P-16 修复后的真后果——成功后重拉**恰好一次**清单（旧终态是 0 次空转）。
    await page.waitForTimeout(500);
    expect(listRequestsAfterReload, "reload 成功后必重拉一次清单（P-16）").toBe(1);
    // 重扫只**读**盘：不改写 SKILL.md、不碰权限文件（权限有内存覆盖路，重载不重读）。
    expect(fs.readFileSync(PERMISSIONS_FILE, "utf8")).toBe(permissionsBefore);
    expect(
      fs.statSync(path.join(SKILLS_DIR, "r20-alpha", "SKILL.md")).mtimeMs,
      "重扫只读盘，不改写技能文件",
    ).toBe(skillMtimeBefore);
  });

  // ── skills-reload（正确行为 · P-16 修复回归）──────────────────────────
  // 原用例按**正确行为**保持红（P-16 立案时后端只 emit、前端只 setNotice）。
  // `af73bbff` 修复后改判为回归用例：盘上新放技能包 → 点重载 → 新行真上屏。
  test("【入口·技能包】skills-reload（P-16 修复回归）：新增技能包后重载 → 新行上屏", async ({
    page,
  }) => {
    await bootSkills(page);
    const lateSkillDir = path.join(SKILLS_DIR, "r20-reload-late");
    assertUnderIsolationRoot(lateSkillDir, "late skill fixture");
    try {
      fs.mkdirSync(lateSkillDir, { recursive: true });
      fs.writeFileSync(
        path.join(lateSkillDir, "SKILL.md"),
        "---\nname: r20-reload-late\nsummary: late skill\n---\n\n# late\n",
        "utf8",
      );

      const reloadResponse = waitForApi(page, "/api/skills/reload", "POST");
      await ui(page, "skills-reload").click();
      const response = await reloadResponse;
      expect(response.status()).toBe(200);
      await expect(ui(page, "skills-notice")).toHaveText("已重新加载技能清单");

      // 末跳：重载后盘上新技能出现在清单里（真重扫 ＋ 真重拉）。
      await expect(
        page.locator('[data-testid="skills-row"][data-skill-name="r20-reload-late"]'),
      ).toHaveCount(1);
    } finally {
      // 无论红绿都收掉夹具：不让下一次运行的「全部」清单多出一行。
      fs.rmSync(lateSkillDir, { recursive: true, force: true });
    }
  });

  // ── skills-copy-{name} ─────────────────────────────────────────────────
  // 链路：`SkillsPanel.tsx:396` onClick → `:253` handleCopyShortcut → `:256`
  //   `navigator.clipboard.writeText("/name")` → 剪贴板写入 → 提示「已复制 /name」。
  test("【入口·技能包】skills-copy-r20-copy：点击 → 剪贴板写入 /r20-copy → 提示上屏", async ({
    page,
    context,
  }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"], {
      origin: new URL(BASE_URL).origin,
    });
    await bootSkills(page);
    const row = page.locator('[data-testid="skills-row"][data-skill-name="r20-copy"]');
    await row.locator('[data-testid="skills-copy-r20-copy"]').click();

    // 末跳：系统剪贴板真内容（不是"函数被调用"）。
    await expect
      .poll(() => page.evaluate(() => navigator.clipboard.readText()))
      .toBe("/r20-copy");
    await expect(ui(page, "skills-notice")).toHaveText("已复制 /r20-copy");
  });

  // ── skills-files-{name} ────────────────────────────────────────────────
  // 链路：`SkillsPanel.tsx:405` onClick → `:212` handleFiles → `skillsApi.ts:150` →
  //   fetch → `skills.py:377` → `skills_service.py:1522` get_skill_files →
  //   `:1508` resolve_skill_path ＋ `:1150` build_file_tree → 读目录 → 文件树上屏。
  test("【入口·技能包】skills-files-r20-files：GET files 200 → 目录树读盘上屏（目录在前）", async ({
    page,
  }) => {
    await bootSkills(page);
    const filesResponse = waitForApi(page, "/api/skills/r20-files/files", "GET");
    await page.locator('[data-testid="skills-files-r20-files"]').click();
    const response = await filesResponse;
    expect(response.status()).toBe(200);
    const body = (await response.json()) as {
      skillName: string;
      skillPath: string;
      tree: { name: string; path: string; isDirectory: boolean; children?: { name: string }[] }[];
    };
    expect(body.skillName).toBe("r20-files");
    expect(path.resolve(body.skillPath)).toBe(path.resolve(SKILLS_DIR, "r20-files"));
    const directory = body.tree.find((entry) => entry.name === "sub");
    expect(directory?.isDirectory).toBe(true);
    expect(directory?.children?.map((entry) => entry.name)).toEqual(["nested.md"]);
    expect(body.tree[0]?.isDirectory, "目录在前、文件在后").toBe(true);

    // 末跳：树上屏（目录项带子项数；文件名可见）。
    const tree = ui(page, "skills-tree");
    await expect(tree).toBeVisible();
    await expect(tree).toContainText("sub/（1）");
    await expect(tree).toContainText("top.txt");
    await expect(tree.locator("button").filter({ hasText: "nested.md" })).toBeVisible();
  });

  // ── skills-tree-item-{path} ────────────────────────────────────────────
  // 链路：`SkillsPanel.tsx:146`（TreeList 内）→ `:228` handleOpenFile → `skillsApi.ts:158`
  //   → fetch → `skills.py:394` → `skills_service.py:1533` get_skill_file_content →
  //   `:1193` read_skill_file_content → 读文件 → 文本 `pre`／图片 `data:` 上屏；
  //   超大给「文件过大，未读取」。
  test("【入口·技能包】skills-tree-item：点树项 → GET file-content → 文本/图片/超大三分支上屏", async ({
    page,
  }) => {
    await bootSkills(page);
    const filesResponse = waitForApi(page, "/api/skills/r20-files/files", "GET");
    await page.locator('[data-testid="skills-files-r20-files"]').click();
    expect((await filesResponse).status()).toBe(200);
    const tree = ui(page, "skills-tree");

    // 跳 1：文本文件（.txt）。
    const topResponse = waitForApi(page, "/api/skills/r20-files/file-content", "GET");
    await tree.locator("button").filter({ hasText: "top.txt" }).click();
    const top = await topResponse;
    expect(top.status()).toBe(200);
    expect(await top.json()).toEqual({
      content: "top-level file for R20\n",
      mimeType: "text/plain",
    });
    await expect(ui(page, "skills-file-content").locator("pre")).toContainText(
      "top-level file for R20",
    );

    // 跳 2：子目录里的 .md（mimeType=text/markdown）。
    const nestedResponse = waitForApi(page, "/api/skills/r20-files/file-content", "GET");
    await tree.locator("button").filter({ hasText: "nested.md" }).click();
    const nested = await nestedResponse;
    const nestedBody = (await nested.json()) as { content: string; mimeType: string };
    expect(nestedBody.mimeType).toBe("text/markdown");
    expect(nestedBody.content).toContain("R20 nested file");
    await expect(ui(page, "skills-file-content").locator("pre")).toContainText("R20 nested file");

    // 跳 3：图片（png → base64 → data: URI 上屏）。
    const imageResponse = waitForApi(page, "/api/skills/r20-files/file-content", "GET");
    await tree.locator("button").filter({ hasText: "pixel.png" }).click();
    const image = await imageResponse;
    const imageBody = (await image.json()) as { content: string; mimeType: string };
    expect(imageBody.mimeType).toBe("image/png");
    expect(imageBody.content.length).toBeGreaterThan(0);
    await expect(ui(page, "skills-file-image")).toBeVisible();
    await expect(ui(page, "skills-file-image")).toHaveAttribute(
      "src",
      /^data:image\/png;base64,/,
    );

    // 跳 4／末跳：超过 500KB → tooLarge（不读内容）。
    const hugeResponse = waitForApi(page, "/api/skills/r20-files/file-content", "GET");
    await tree.locator("button").filter({ hasText: "huge.txt" }).click();
    const huge = await hugeResponse;
    expect((await huge.json()) as { tooLarge?: boolean }).toMatchObject({
      tooLarge: true,
      content: "",
    });
    await expect(ui(page, "skills-file-content")).toContainText("文件过大，未读取");
  });

  // ── generation-ops-refresh ─────────────────────────────────────────────
  // 链路：`GenerationOpsPanel.tsx:165` onClick → `:88` loadReads → `:90`
  //   Promise.allSettled → `generationOpsApi.ts:132` queueSummary／`:182` metrics →
  //   fetch → `generation_queue.py:227` 读队列表（`generation_ledger.py:721`）＋
  //   `generation_metrics.py:282` 读在途账本（`:1108`）→ 数字重上屏。
  test("【入口·成片台】generation-ops-refresh：点刷新 → 两条 GET 各 200 → 队列数/指标数重上屏", async ({
    page,
  }) => {
    // 起手：队列 1 条、账本空。
    writeQueue([queueRecord({ id: "r20-refresh-1", nodeId: "n-refresh" })]);
    fs.rmSync(ACTIVE_FILE, { force: true });
    await bootOutputs(page);
    // 2026-10-23 改版：三块数字块＋同作用域结果句（旧「排队中 1 · 运行中 0 · 合计 1」已退役）。
    await expectSummaryNumbers(page, { queued: 1, running: 0, total: 1 });
    await expectResultSentence(page, { groups: 1, queued: 1, running: 0 });
    await expect(ui(page, "generation-ops-metrics")).toContainText("在途记录 0");

    // 跳 1：盘面变化（队列 4 条；在途 2 条，两种相位/判词）。
    writeQueue([
      queueRecord({ id: "r20-refresh-2", nodeId: "n-refresh", mediaType: "image" }),
      queueRecord({ id: "r20-refresh-3", nodeId: "n-refresh" }),
      queueRecord({ id: "r20-refresh-4", nodeId: "n-refresh" }),
      queueRecord({ id: "r20-refresh-5", nodeId: "n-refresh", status: "running" }),
    ]);
    const metricsRecordA = activeRecord({ taskId: "task-refresh-a", nodeId: "n-refresh" });
    const metricsRecordB = {
      ...activeRecord({ taskId: "task-refresh-b", nodeId: "n-refresh" }),
      recoveryPhase: "local_materialization_pending",
      lastFailureDisposition: "cloud_transient",
    };
    writeActive([metricsRecordA, metricsRecordB]);

    // 跳 2：点刷新 → 两条真请求（身份：路径 + 方法）。
    const summaryResponse = waitForApi(page, "/api/generation-queue/summary", "GET");
    const metricsResponse = waitForApi(page, "/api/generate/metrics", "GET");
    await ui(page, "generation-ops-refresh").click();

    // 跳 3：两条回执各 200，字段是服务端读盘的真值。
    const summary = await summaryResponse;
    expect(summary.status()).toBe(200);
    const summaryBody = (await summary.json()) as { queued: number; running: number; total: number };
    expect(summaryBody).toMatchObject({ queued: 3, running: 1, total: 4 });

    const metrics = await metricsResponse;
    expect(metrics.status()).toBe(200);
    const metricsBody = (await metrics.json()) as {
      active_generation_records: { total: number };
    };
    expect(metricsBody.active_generation_records.total).toBe(2);

    // 末跳：数字重上屏（不是"函数被调用"）。两行组（image 1 组 ＋ video 1 组），
    // 结果句按可见行同作用域求和：共 2 组，排队 3，生成 1。
    await expectSummaryNumbers(page, { queued: 3, running: 1, total: 4 });
    await expectResultSentence(page, { groups: 2, queued: 3, running: 1 });
    await expect(ui(page, "generation-ops-metrics")).toContainText("在途记录 2");
    await expect(ui(page, "generation-ops-metrics")).toContainText("相位 cloud_pending：1");
    await expect(ui(page, "generation-ops-metrics")).toContainText(
      "相位 local_materialization_pending：1",
    );
    await expect(ui(page, "generation-ops-metrics")).toContainText("判词 cloud_transient：1");
    await expect(ui(page, "generation-ops-metrics")).toContainText("判词 none：1");
  });

  // ── generation-ops-media-filter-{all,image,video,audio} ─────────────────
  // 链路：`GenerationOpsPanel.tsx:199` onClick → `:148` useMemo 收窄 →
  //   逐模型行增减（顶层全局数**不变**）。纯客户端筛选：每次点击都不得发网。
  // 四颗钮同一排、同一条链（派单把四个 id 并作一行）。
  test("【入口·成片台】media-filter 四档：全部→图片→视频→音频，行子集切换且不发网", async ({
    page,
  }) => {
    // 起手：只有 image 与 video 两类 ⇒ 音频档必落「暂无音频」（四档都走到）。
    writeQueue([
      queueRecord({
        id: "r20-filter-img",
        nodeId: "n-f",
        model: "banana-2",
        mediaType: "image",
        source: "agent",
      }),
      queueRecord({ id: "r20-filter-vid-q", nodeId: "n-f" }),
      queueRecord({ id: "r20-filter-vid-r", nodeId: "n-f", status: "running" }),
    ]);
    await bootOutputs(page);
    // 2026-10-23 改版：数字块是服务端全局数；结果句按当前可见行同作用域求和。
    await expectSummaryNumbers(page, { queued: 2, running: 1, total: 3 });
    await expectResultSentence(page, { groups: 2, queued: 2, running: 1 });

    let summaryRequests = 0;
    page.on("request", (request) => {
      if (
        request.method() === "GET" &&
        new URL(request.url()).pathname.endsWith("/api/generation-queue/summary")
      ) {
        summaryRequests += 1;
      }
    });

    const items = page.locator('[data-testid="generation-ops-queue-item"]');
    const allButton = ui(page, "generation-ops-media-filter-all");
    const imageButton = ui(page, "generation-ops-media-filter-image");
    const videoButton = ui(page, "generation-ops-media-filter-video");
    const audioButton = ui(page, "generation-ops-media-filter-audio");

    // 跳 1：全部档（起手态）＝两行。
    await expect(allButton).toHaveAttribute("aria-pressed", "true");
    await expect(items).toHaveCount(2);

    // 跳 2：图片档 → 一行（类型「图片」／来源「Agent」）＋结果句按这一行重算。
    // 2026-10-23 改版：旧的 `image／agent` 原词与「排队 1 · 运行 1 · 合计 2」长句已退役，
    // 改判六列表格的类型/来源中文标签与三列计数。
    await imageButton.click();
    await expect(imageButton).toHaveAttribute("aria-pressed", "true");
    await expect(allButton).toHaveAttribute("aria-pressed", "false");
    await expect(items).toHaveCount(1);
    await expectQueueRowCells(items.first(), {
      type: "图片",
      source: "Agent",
      queued: 1,
      running: 0,
      total: 1,
    });
    await expectResultSentence(page, { groups: 1, queued: 1, running: 0 });

    // 跳 3：视频档 → 一行（类型「视频」／来源「画布组」，排队 1 / 生成 1 / 合计 2）。
    await videoButton.click();
    await expect(videoButton).toHaveAttribute("aria-pressed", "true");
    await expect(items).toHaveCount(1);
    await expectQueueRowCells(items.first(), {
      type: "视频",
      source: "画布组",
      queued: 1,
      running: 1,
      total: 2,
    });
    await expectResultSentence(page, { groups: 1, queued: 1, running: 1 });

    // 跳 4／末跳：音频档 → 零行 ＋ 筛空句；顶层全局数保持服务端那份（不随筛变）；
    // 结果句随可见行归零而**不渲染**（三数同作用域的直接后果）。
    await audioButton.click();
    await expect(audioButton).toHaveAttribute("aria-pressed", "true");
    await expect(items).toHaveCount(0);
    await expect(ui(page, "generation-ops-queue-filtered-empty")).toHaveText("暂无音频");
    await expect(ui(page, "generation-ops-result-sentence")).toHaveCount(0);
    await expectSummaryNumbers(page, { queued: 2, running: 1, total: 3 });

    // 跳 5：回到「全部」档 → 两行恢复（all 档也走 onClick，不是只断起手态）。
    await allButton.click();
    await expect(allButton).toHaveAttribute("aria-pressed", "true");
    await expect(items).toHaveCount(2);
    await expectResultSentence(page, { groups: 2, queued: 2, running: 1 });

    // 纯客户端：五次点击一条汇总请求都没发。
    expect(summaryRequests, "筛选是纯客户端收窄，不得重发 summary").toBe(0);
  });

  // ── generation-ops-task-input ───────────────────────────────────────────
  // 链路：`GenerationOpsPanel.tsx:272` onChange → 本地输入（1 跳）；
  //   消费链：`:279` handleQueryTask 用 `taskId.trim()` 组 URL。
  test("【入口·成片台】generation-ops-task-input：输入态→空白禁用→提交体用 trim 后的 id", async ({
    page,
  }) => {
    // P 支：账本里有这条在途记录 ⇒ 200 processing。
    writeActive([activeRecord({ taskId: "task-r20-input", nodeId: "n-input" })]);
    await bootOutputs(page);
    // 2026-10-23 改版：任务查询收进「高级」折叠区（默认收起）⇒ 先展开再交互。
    await openAdvanced(page);
    const input = ui(page, "generation-ops-task-input");
    const submit = ui(page, "generation-ops-task-submit");

    // 跳 1：空输入 ⇒ 提交禁用。
    await expect(input).toHaveValue("");
    await expect(submit).toBeDisabled();

    // 跳 2：纯空白 ⇒ 仍禁用（trim 后为空）。
    await input.fill("   ");
    await expect(input).toHaveValue("   ");
    await expect(submit).toBeDisabled();

    // 跳 3：带前后空白的 id ⇒ 解锁；受控值原样保留。
    await input.fill("  task-r20-input  ");
    await expect(input).toHaveValue("  task-r20-input  ");
    await expect(submit).toBeEnabled();

    // 末跳（消费链）：URL 用 trim 后的 id；回体 processing；结果行上屏。
    const queryResponse = waitForApi(page, "/api/generate/tasks/task-r20-input/query", "GET");
    await submit.click();
    const response = await queryResponse;
    expect(response.status()).toBe(200);
    expect(new URL(response.url()).pathname).toContain("/api/generate/tasks/task-r20-input/query");
    expect(await response.json()).toEqual({
      ok: true,
      task_id: "task-r20-input",
      status: "processing",
    });
    // 2026-10-23 改版：结果行状态口用三档中文词（旧为后端原词 `processing`）。
    await expect(ui(page, "generation-ops-task-result")).toContainText(
      "任务 task-r20-input：处理中",
    );
  });

  // ── generation-ops-task-submit ──────────────────────────────────────────
  // 链路：`GenerationOpsPanel.tsx:279` onClick → `:112` handleQueryTask →
  //   `generationOpsApi.ts:174` → fetch → `generation_task_query.py` 的
  //   `generation_task_query_route` → `query_generation_task` → 读在途账本（命中＝processing）／探产物目录
  //   （命中＝succeeded）／都没有＝404 业务对象 → 结果行或错误句上屏。
  test("【入口·成片台】generation-ops-task-submit：产物在盘→200 succeeded；查无→404 错误句", async ({
    page,
  }) => {
    // S 支：账本里没有该 taskId，但落点目录有文件。
    // ★ 任务号带本次进程标签：同一隔离根连跑时，上一次留下的落点不会混进这次的回体。
    const succeededTaskId = `task-r20-s-${RUN_TAG}`;
    const missingTaskId = `task-r20-missing-${RUN_TAG}`;
    fs.rmSync(ACTIVE_FILE, { force: true });
    const outputDir = path.join(
      WORKSPACE_DIR,
      "output_files",
      "comfyui",
      succeededTaskId,
      "digest",
    );
    assertUnderIsolationRoot(outputDir, "task output dir");
    fs.mkdirSync(outputDir, { recursive: true });
    const outputFile = path.join(outputDir, "out.png");
    fs.writeFileSync(outputFile, "PNGDATA", "utf8");

    await bootOutputs(page);
    // 2026-10-23 改版：任务查询收进「高级」折叠区（默认收起）⇒ 先展开再交互。
    await openAdvanced(page);
    const input = ui(page, "generation-ops-task-input");
    const submit = ui(page, "generation-ops-task-submit");

    // 跳 1：提交 → GET 任务查询。
    await input.fill(succeededTaskId);
    const succeededResponse = waitForApi(
      page,
      `/api/generate/tasks/${succeededTaskId}/query`,
      "GET",
    );
    await submit.click();
    const succeeded = await succeededResponse;
    expect(succeeded.status()).toBe(200);
    const succeededBody = (await succeeded.json()) as {
      ok: boolean;
      task_id: string;
      status: string;
      asset: { path: string; paths: string[] };
    };
    expect(succeededBody).toMatchObject({
      ok: true,
      task_id: succeededTaskId,
      status: "succeeded",
    });
    expect(path.resolve(succeededBody.asset.path)).toBe(path.resolve(outputFile));
    expect(succeededBody.asset.paths.map((candidate) => path.resolve(candidate))).toEqual([
      path.resolve(outputFile),
    ]);

    // 末跳 A：结果行＋盘上产物上屏。
    // 2026-10-23 改版：状态口 `succeeded` →「已完成」；主显示只给文件名（完整路径进 `title`）。
    await expect(ui(page, "generation-ops-task-result")).toContainText(
      `任务 ${succeededTaskId}：已完成`,
    );
    await expect(ui(page, "generation-ops-task-result")).toContainText("out.png");
    await expect(ui(page, "generation-ops-task-result").locator("span[title]")).toHaveAttribute(
      "title",
      succeededBody.asset.path,
    );

    // 跳 2／末跳 B：查无此任务 → 404 业务对象（error_code=TASK_NOT_FOUND）→ 错误句上屏。
    await input.fill(missingTaskId);
    const missingResponse = waitForApi(page, `/api/generate/tasks/${missingTaskId}/query`, "GET");
    await submit.click();
    const missing = await missingResponse;
    expect(missing.status()).toBe(404);
    const missingBody = (await missing.json()) as {
      ok: boolean;
      error: string;
      error_code: string;
      user_message: string;
    };
    expect(missingBody).toMatchObject({
      ok: false,
      error: "task_id not found",
      error_code: "TASK_NOT_FOUND",
    });
    await expect(ui(page, "generation-ops-task-result")).toHaveCount(0);
    const taskSection = page.locator("section").filter({ hasText: "任务查询" });
    await expect(taskSection.locator('span[role="alert"]')).toHaveText(missingBody.user_message);
  });

  // P-05：失败留残骸/产物超限不得因“有产物”被报成功。
  // 构造不出：状态口只有“产物在盘 ⇒ succeeded”这一条判据，账本不落失败终态
  // （`generation_task_query.py` 的 F 支本仓不可达）；后端 W-03 已用 strict xfail 钉住
  // “不能只看文件在不在”。本前端用例先 skip 登记，等完成标记落地后补真红。
  test.skip(
    "【P-05】失败留残骸/产物超限不得算成功（当前无法构造：无失败完成标记）",
    async () => {
      // 等 generation_task_query 的失败终态/完成标记落地后，再按真失败残骸造。
    },
  );

  // ── generation-ops-node-input ───────────────────────────────────────────
  // 链路：`GenerationOpsPanel.tsx:311` onChange → 本地输入（1 跳）；
  //   消费链：三个动作钮用 `nodeId.trim()` 组体（`:321`／`:336`／`:351`）。
  test("【入口·成片台】generation-ops-node-input：输入态→空白禁用→动作体用 trim 后的 id", async ({
    page,
  }) => {
    writeActive([]);
    await bootOutputs(page);
    // 2026-10-23 改版：节点动作收进「高级」折叠区（默认收起）⇒ 先展开再交互。
    await openAdvanced(page);
    const input = ui(page, "generation-ops-node-input");
    const clearButton = ui(page, "generation-ops-force-clear");

    // 跳 1：空 / 纯空白 ⇒ 三个动作钮禁用。
    await expect(input).toHaveValue("");
    await expect(clearButton).toBeDisabled();
    await input.fill("   ");
    await expect(clearButton).toBeDisabled();

    // 跳 2：带空白的节点 id ⇒ 解锁；受控值原样保留。
    await input.fill("  r20-input-node  ");
    await expect(input).toHaveValue("  r20-input-node  ");
    await expect(clearButton).toBeEnabled();

    // 末跳（消费链）：请求体里的 node_id 是 trim 后的值；幂等回 201。
    const clearResponse = waitForApi(page, "/api/generation/ledger/force-clear", "POST");
    const requestPromise = page.waitForRequest(
      (request) =>
        new URL(request.url()).pathname.endsWith("/api/generation/ledger/force-clear") &&
        request.method() === "POST",
    );
    await clearButton.click();
    const requestBody = (await (await requestPromise).postDataJSON()) as { node_id: string };
    expect(requestBody).toEqual({ node_id: "r20-input-node" });
    const response = await clearResponse;
    expect(response.status()).toBe(201);
    expect(await response.json()).toEqual({
      ok: true,
      clearedRecords: 0,
      nodeReset: false,
    });
    await expect(ui(page, "generation-ops-action-note")).toHaveText(
      "清账：clearedRecords=0 · nodeReset=false",
    );
  });

  // ── generation-ops-queue-cancel ─────────────────────────────────────────
  // 链路：`GenerationOpsPanel` 的取消钮 → runAction → fetch →
  //   `server/routers/generation_queue.py` 的 cancel 路由 →
  //   `generation_ledger.cancel_queued_by_node_id`（物理删 queued）→
  //   `mark_generation_queue_paused` → `service.replace_canvas`。
  // ★ P-18（`4738c34b`）：**一条都没删到 ⇒ 一个字节都不动**，
  //   只回 `paused:false`（无记录时不打 `queue_paused`——那一格已作废）。
  test("【入口·成片台】generation-ops-queue-cancel：201 paused=true → 队列表删记录＋画布打 queue_paused；无记录时 paused=false 且画布不动（P-18）", async ({
    page,
  }) => {
    // 起手：画布两个 image 节点；队列表一条 queued（目标 n-qc）+ 一条 running（同目标）。
    writeCanvas([
      canvasNode("n-qc-node", {
        status: "generating",
        prompt: "old prompt",
        errorMessage: "old error",
        errorReason: "old reason",
        retryPayload: { kind: "video", prompt: "重试用的" },
      }),
      canvasNode("n-qc-node2", { status: "generating" }),
    ]);
    writeQueue([
      queueRecord({ id: "r20-qc-queued", nodeId: "n-qc-node" }),
      queueRecord({ id: "r20-qc-running", nodeId: "n-qc-node", status: "running" }),
      queueRecord({ id: "r20-qc-other", nodeId: "n-other" }),
    ]);
    await bootOutputs(page);
    // 2026-10-23 改版：节点动作收进「高级」折叠区（默认收起）⇒ 先展开再交互。
    await openAdvanced(page);

    const input = ui(page, "generation-ops-node-input");
    const cancelButton = ui(page, "generation-ops-queue-cancel");
    await input.fill("  n-qc-node  ");

    // 跳 1：POST /api/generation-queue/cancel，体里的 node_id 是 trim 后的值。
    const requestPromise = page.waitForRequest(
      (request) =>
        new URL(request.url()).pathname.endsWith("/api/generation-queue/cancel") &&
        request.method() === "POST",
    );
    const responsePromise = waitForApi(page, "/api/generation-queue/cancel", "POST");
    await cancelButton.click();
    expect((await (await requestPromise).postDataJSON()) as { node_id: string }).toEqual({
      node_id: "n-qc-node",
    });

    // 跳 2：201 `{ok,paused:true}`。
    const response = await responsePromise;
    expect(response.status()).toBe(201);
    expect(await response.json()).toEqual({ ok: true, paused: true });

    // 末跳 A：队列表盘面——queued 那条被物理删除，running/其他节点原样保留。
    expect(readQueueRecords().map((record) => record.id).sort()).toEqual(
      ["r20-qc-other", "r20-qc-running"].sort(),
    );

    // 末跳 B：画布盘面——节点打 queue_paused、错误族清掉、retryPayload 留着。
    const nodeData = await canvasNodeData(page, "n-qc-node");
    expect(nodeData.status).toBe("queue_paused");
    expect(nodeData.errorMessage).toBeUndefined();
    expect(nodeData.errorReason).toBeUndefined();
    expect(nodeData.retryPayload).toEqual({ kind: "video", prompt: "重试用的" });
    expect(nodeData.prompt).toBe("old prompt");
    await expect(ui(page, "generation-ops-action-note")).toHaveText("队列取消：paused=true");

    // ── 反向支（P-18 `4738c34b`）：节点上没有 queued 记录 ⇒ 回 `paused=false`，
    //    且**画布一个字节都不动**（无记录时不打 `queue_paused`——该格已作废）。 ──
    await input.fill("n-qc-node2");
    const secondResponse = waitForApi(page, "/api/generation-queue/cancel", "POST");
    await cancelButton.click();
    const second = await secondResponse;
    expect(second.status()).toBe(201);
    expect(await second.json()).toEqual({ ok: true, paused: false });
    const secondNodeData = await canvasNodeData(page, "n-qc-node2");
    // 「不动」的判据：这一发不得把状态改成 `queue_paused`（旧语义）。
    // 不断言恒为 `generating`——并发清扫可能改成 `status_unknown`，与本路由无关。
    expect(secondNodeData.status, "P-18：无排队记录时不得打 queue_paused").not.toBe(
      "queue_paused",
    );
    await expect(ui(page, "generation-ops-action-note")).toHaveText("队列取消：paused=false");
  });

  // ── generation-ops-force-clear ──────────────────────────────────────────
  // 链路：`GenerationOpsPanel.tsx:349` → `:125` runAction → `generationOpsApi.ts:165` →
  //   fetch → `generation_queue.py:706` → `generation_ledger.py:963` finish_cancellation
  //   （`:992` 删在途记录）→ `:763` replace_canvas（摘 `data.status`）→ 201 回话。
  test("【入口·成片台】generation-ops-force-clear：201 clearedRecords=1/nodeReset=true → 账本删记录＋画布摘 status", async ({
    page,
  }) => {
    writeActive([
      activeRecord({ taskId: "task-r20-force-clear", nodeId: "n-fc-node", mediaType: "image" }),
    ]);
    writeCanvas([canvasNode("n-fc-node", { status: "pending" })]);
    await bootOutputs(page);
    // 2026-10-23 改版：节点动作收进「高级」折叠区（默认收起）⇒ 先展开再交互。
    await openAdvanced(page);

    await ui(page, "generation-ops-node-input").fill("n-fc-node");
    const requestPromise = page.waitForRequest(
      (request) =>
        new URL(request.url()).pathname.endsWith("/api/generation/ledger/force-clear") &&
        request.method() === "POST",
    );
    const responsePromise = waitForApi(page, "/api/generation/ledger/force-clear", "POST");
    await ui(page, "generation-ops-force-clear").click();
    expect((await (await requestPromise).postDataJSON()) as { node_id: string }).toEqual({
      node_id: "n-fc-node",
    });

    // 跳 2：201 回执三键（键序也照契约）。
    const response = await responsePromise;
    expect(response.status()).toBe(201);
    const body = (await response.json()) as Record<string, unknown>;
    expect(body).toEqual({ ok: true, clearedRecords: 1, nodeReset: true });
    expect(Object.keys(body)).toEqual(["ok", "clearedRecords", "nodeReset"]);

    // 末跳 A：在途账本记录真没了（盘上字节）。
    expect(readActiveRecords()).toEqual([]);

    // 末跳 B：画布 `data.status` 真没了，`model_id` 还在（回到可重跑形态）。
    const nodeData = await canvasNodeData(page, "n-fc-node");
    expect("status" in nodeData).toBe(false);
    expect(nodeData.model_id).toBe("MiniMax-H3");
    await expect(ui(page, "generation-ops-action-note")).toHaveText(
      "清账：clearedRecords=1 · nodeReset=true",
    );
  });

  // ── generation-ops-generation-cancel ────────────────────────────────────
  // 链路：`GenerationOpsPanel.tsx:334` → `:125` runAction → `generationOpsApi.ts:149` →
  //   fetch → `generation_queue.py:597` → `generation_ledger.py:894` begin_cancellation
  //   （`:960` 写墓碑）→ `generation_queue.py:668` client.interrupt → `:963`
  //   finish_cancellation（确认成功才删记录）。
  // 本栈把 `COMFYUI_BASE_URL` 指到**本机未监听端口 8899**（不碰云端、不重启云）⇒
  //   interrupt 是**真网络失败**走的「没确认」支：记录带墓碑留在账本里。
  //   成功支（确认后删记录）需要活云端，本路不碰——报告里单列。
  test("【入口·成片台】generation-ops-generation-cancel：201 cancelled=true → 在途账本落墓碑（云端未确认支）", async ({
    page,
  }) => {
    const before = 1_700_000_000_000;
    writeActive([
      activeRecord({
        taskId: "task-r20-cancel",
        nodeId: "n-cancel-node",
        updatedAt: before,
      }),
    ]);
    writeCanvas([canvasNode("n-cancel-node", { status: "generating" })]);
    await bootOutputs(page);
    // 2026-10-23 改版：节点动作收进「高级」折叠区（默认收起）⇒ 先展开再交互。
    await openAdvanced(page);

    await ui(page, "generation-ops-node-input").fill("n-cancel-node");
    const requestPromise = page.waitForRequest(
      (request) =>
        new URL(request.url()).pathname.endsWith("/api/generation/cancel") &&
        request.method() === "POST",
    );
    const responsePromise = waitForApi(page, "/api/generation/cancel", "POST");
    await ui(page, "generation-ops-generation-cancel").click();
    expect((await (await requestPromise).postDataJSON()) as { node_id: string }).toEqual({
      node_id: "n-cancel-node",
    });

    // 跳 2：201 `{ok,cancelled,task_ids}`——`cancelled` 的语义是"有在途记录"。
    const response = await responsePromise;
    expect(response.status()).toBe(201);
    expect(await response.json()).toEqual({
      ok: true,
      cancelled: true,
      task_ids: ["task-r20-cancel"],
    });

    // 末跳：账本墓碑（真网络失败 ⇒ 记录留下；updatedAt 取旧值与墓碑的大者）。
    const records = readActiveRecords();
    expect(records.map((record) => record.taskId)).toEqual(["task-r20-cancel"]);
    const record = records[0] as Record<string, number | string>;
    expect(typeof record.cancelRequestedAt).toBe("number");
    expect(record.cancelRequestedAt as number).toBeGreaterThan(0);
    expect(record.updatedAt as number).toBeGreaterThanOrEqual(before);
    expect(record.updatedAt as number).toBeGreaterThanOrEqual(record.cancelRequestedAt as number);
    await expect(ui(page, "generation-ops-action-note")).toHaveText(
      "生成取消：cancelled=true · task_ids=[task-r20-cancel]",
    );
    // E-11 本映射不写画布：节点状态保持原样（不是"已取消"）。
    expect((await canvasNodeData(page, "n-cancel-node")).status).toBe("generating");
  });
});

// ═════════════════════════════════════════════════════════════════════════
// U8 数据态矩阵：GenerationOps loading／empty／error（ready 已由上面各例覆盖）
// ═════════════════════════════════════════════════════════════════════════

test("【成片台·数据态】loading：summary/metrics 延迟 1.5s → 骨架块上屏（sr-only「读取中…」）", async ({
  page,
}) => {
  for (const pathSuffix of ["/api/generation-queue/summary", "/api/generate/metrics"]) {
    await page.route(`**${pathSuffix}`, async (route) => {
      if (route.request().method() !== "GET") {
        await route.continue();
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 1_500));
      await route.continue();
    });
  }

  await bootOutputs(page);
  // 2026-10-23 改版（旧→新）：加载态从一句可见的「读取中…」换成 3 行骨架块
  // （`generation-ops-loading`）；文案保留在 `sr-only` 里给读屏。⇒ 断骨架块可见＋块内文案。
  const loading = ui(page, "generation-ops-loading");
  await expect(loading).toBeVisible();
  await expect(loading).toContainText("读取中…");
});

test("【成片台·数据态】empty：队列盘为空 → 「队列为空。」上屏", async ({ page }) => {
  // 隔离根内的队列/在途夹具清空；刷新后 summary.items=[]。
  fs.rmSync(QUEUE_FILE, { force: true });
  fs.rmSync(ACTIVE_FILE, { force: true });

  await bootOutputs(page);
  await expect(ui(page, "generation-ops-summary")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("队列为空。", { exact: true })).toBeVisible();
});

test("【成片台·数据态】error：真离线点刷新 → 队列错误 alert 上屏", async ({
  page,
  context,
}) => {
  await bootOutputs(page);
  await context.setOffline(true);
  try {
    await ui(page, "generation-ops-refresh").click();
    await expect(
      ui(page, "generation-ops-panel").getByRole("alert").first(),
    ).toBeVisible({ timeout: 15_000 });
  } finally {
    await context.setOffline(false);
  }
});
