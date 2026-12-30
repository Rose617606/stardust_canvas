import { test, expect, type Locator, type Page } from "@playwright/test";
import { waitForPreviewSlotsSettled } from "./helpers/previewSettle";

/**
 * 层 1b · 视觉基线 —— 九页 `toHaveScreenshot()`（首跑生成基线、此后比对）。
 *
 * ★ 生成环境（e1 要求：基线是环境敏感的，漂了要能归因）：
 *   Playwright 1.60.0 ／ chromium-1223 ／ Windows 11 ／ 视口＝Desktop Chrome 默认
 *   （1280×720）／ vite dev（5173）→ 网关 8821／**空工作区态**；首扫日 2026-10-17，
 *   首扫 sha 见引入提交信息。
 * ★ 更新基线：`npx playwright test e2e/visual.spec.ts --update-snapshots`——
 *   改了 UI 要**人工过目 diff 再更**，不许盲更；更新随提交走（同 a11y 基线纪律）。
 * ★ 隔离态复跑（2026-10-17 重测笔，e1 批）：HEAD `4e65db80` 树净、隔离栈
 *   （`STARDUST_DATA_DIR=%TEMP%/e2e-data-a11y` 空数据态）复跑——**9/9 逐张一致**，不改基线、
 *   不重生成 ⇒ ①隔离（含 assets 空数据态）不影响九页画面；②`501fabae`（a11y 修复）自陈
 *   "零版式漂移"由本线独立复跑佐证。旧基线（未隔离首扫）**继续有效**，不属"需重生成"档。
 * ★ **跨实例口径**（a11y 复核岗实测 2026-10-17，e1 转呈方法学）：**跨服务器实例/会话的
 *   截图不能逐字节比**——同代码两实例（8865 vs 8866）同页差 **12,157 像素**，差分放大后
 *   **全部是字形抗锯齿相位**（几何/边框/色块全同）；**同实例对比才是有效判据**（同实例
 *   21/25 逐字节同、连拍 3 张 hash 唯一）。⇒ 本基线**只在同机同实例比**（现状口径成立）；
 *   将来若跨机/CI 比：**锁渲染环境／按"抗锯齿相位"量级设 `maxDiffPixels`／同实例重跑校准**
 *   （三选一）。
 *
 * ★ **2026-10-20 U9 修复：等待判据（等待「已加载」而不是等固定 300ms）**
 *   修前只 `waitForTimeout(300)`（固定窗口）。空数据隔离栈上数据 API 晚于这个窗口
 *   ⇒ 九张基线里八张抓在「加载中」态（见 U9 视觉基线差异分析（2026-10-20，不入本仓））。
 *   现改为**逐页正信号**：等该页应有的数据块/空态容器出现（`PAGE_LOADED_RULES`），
 *   再断言加载文案已从 DOM 消失。
 *   **为什么不能只等「加载文案不存在」**：加载文案是异步请求**回来之前**的中间态——
 *   若在它挂上 DOM 之前就查"不存在"，会立刻通过（竞态）。⇒ 正信号是主判据，
 *   反信号（`loadingTexts`）只是补刀：正信号出现后再确认文案已消失。
 *   阈值 `maxDiffPixels: 200` 不放大；九页 `PAGES` 列表不变；**本次不重定基线**。
 *
 * ★ **2026-10-20 截图遮罩（只遮环境相关文本，不遮结构性内容）**
 *   - `home`：「最近项目」行的时间列。`updatedAt` ＝画布文件 mtime（后端
 *     `src/server/projects.py` 的 `_entry_for`），空数据隔离栈每跑新建一次 ws
 *     ⇒ 时间文本每次不同，不遮必漂。
 *   - `projects`：项目根路径与项目卡上的目录路径。隔离栈每次换一个 root，
 *     路径内容与长度都不同（U9 报告实测两跑差 2858 vs 3023，含路径长度项）。
 *   两处遮的都是**文本 `<span>`**：行/卡/工具栏/标题仍在画面里，结构性内容不被遮。
 *   遮罩区域＝元素包围盒（时间列宽度相同则盒宽相同）。
 *
 * 覆盖面：九页首屏（空工作区态）。
 * 不覆盖面：弹层／交互态（另立）；跨浏览器与跨平台（现只有 chromium／本机）。
 * 依据：《Playwright - 视觉比对》；《记录-20-auto-哨兵判据对照表》v1；
 *       《2026-10-20 U9 视觉基线差异分析》§6。
 *
 * ★ **2026-10-23 卡片预览 lane：`assets` / `projects` 两页快照待重拍（复核后定）**
 *   产品笔 `c1411657` 统一了七处卡片预览：项目卡封面改由 `scan-media` **异步派生**
 *   （可见后 240ms 稳定再发请求）＋空/失败改画渐变兜底；项目资产卡比例 4:3→1:1；
 *   素材库主体卡换成共享预览槽（类型图标/失败兜底）。
 *   - `projects` 基线里有项目卡（封面位写着「无预览」）⇒ **必然漂**，待重拍；
 *   - `assets` 基线（目前空库态）**没有卡片**，但卡片预览位属本页改动面 ⇒ 统一标
 *     "待复核重拍"：人工过目 diff 后若确无差异，则本页不必重拍（不虚报漂移）。
 *   ⇒ **本笔只标注、一张基线图都不改**；待人工过目 diff 后再另起
 *   `--update-snapshots`（基线随产品提交走，不盲更）。
 */

const PAGES = [
  { id: "home", hash: "#/home" },
  { id: "workspace", hash: "#/workspace" },
  { id: "assets", hash: "#/assets" },
  { id: "outputs", hash: "#/outputs" },
  { id: "workflows", hash: "#/workflows" },
  { id: "models", hash: "#/models" },
  { id: "skills", hash: "#/skills" },
  { id: "projects", hash: "#/projects" },
  { id: "preferences", hash: "#/preferences" },
] as const;

type ShellPageId = (typeof PAGES)[number]["id"];

/**
 * 一页的「已加载」判据。
 *
 * Why 每页单列而不是一把「等所有加载文案消失」：各页的加载态长相不同
 * （skills 加载时整行不渲染、连文案都没有；workspace 无异步数据；assets/models
 * 是「数据块出现」而不是「文案消失」）⇒ 判据必须按页给。
 */
interface PageLoadedRule {
  /** 任一可见即算「已加载」（OR；每项一条 CSS 选择器）。 */
  readonly readyAny?: readonly string[];
  /** 必须全部可见（AND；同一页多块并行取数时用）。 */
  readonly readyAll?: readonly string[];
  /** 加载期文案：正信号出现后必须已从 DOM 消失（补刀，防竞态）。 */
  readonly loadingTexts?: readonly string[];
  /** 截图遮罩：只遮环境相关文本（时间戳／绝对路径），不遮结构性内容。 */
  readonly mask?: readonly string[];
}

/** 逐页判据（`Record<ShellPageId, …>` ⇒ 加页/删页时 tsc 当场报错，不会静默漏一页）。 */
const PAGE_LOADED_RULES: Record<ShellPageId, PageLoadedRule> = {
  // 首页：2026-11-02 P-408 改版后由 HomeHero/HomeRecentWorks 承担（旧宫格/最近行退役）。
  //   已加载正信号＝Hero（ready 两模式都画）；时间文本每跑不同，遮卡片副行。
  home: {
    readyAny: ['[data-testid="home-hero"]'],
    loadingTexts: ["加载中..."],
    mask: ['[data-testid="home-recent-work-card"] p'],
  },
  // 工作台：画布无异步数据；「画布壳」＝底部工具条（2026-10-30 起左上「文件/帮助」已撤，
  // 原 readyAny 的 `canvas-files-launcher` 随之退役）。
  workspace: {
    readyAny: ['[data-action-ui-id="canvas.tool-dock-trigger"]'],
  },
  // 素材库：落地页签＝主体库面板；空库/列表/筛选空/读失败四态任一。
  // ★ 待重拍（卡片预览 lane）·待复核：卡片预览位已换共享预览槽（类型图标/失败兜底）；
  //   本页现行基线是空库态（无卡片），**是否真漂以人工过目 diff 为准**——本笔不改图。
  assets: {
    readyAny: [
      // ★ 2026-10-23 卡片预览 lane（记录 661）：有数据时落地视图是网格，原规则只列了
      //   `asset-center-list`（列表档）⇒ 数据态会等不到（实测 5s 超时）。补网格档；
      //   其余四态不动。
      '[data-action-ui-id="asset-center-grid"]',
      '[data-action-ui-id="asset-center-list"]',
      '[data-action-ui-id="asset-center-empty-create"]',
      '[data-action-ui-id="asset-center-filtered-empty"]',
      '[data-action-ui-id="asset-center-load-error"]',
    ],
    loadingTexts: ["主体加载中…"],
  },
  // 成片台：上半「生成观测」两路取数（队列 summary／在途 metrics）。
  // ★ 2026-10-23 改版：metrics 收进「高级」折叠区（默认收起）⇒ 不再可见，不能当
  //   `readyAll` 的可见正信号；可见正信号只留 summary 数字块，**两路都落地**由
  //   `loadingTexts` 补刀（metrics 未回时「读取中…」仍在 DOM，折叠不隐藏 DOM）。
  //   下半 `MediaEditPanel` 无初载请求（纯表单），不另等。
  // ★ 基线待重拍：2026-10-23 成片台改版（数字块／筛选 chips／六列表格／二次加工五卡）
  //   后 `outputs.png` 必然漂——需人工过目 diff 后 `--update-snapshots`（本笔不动基线图）。
  outputs: {
    // 2026-10-30 改版后 `generation-ops-summary` 退役；页面主体 `outputs-upper` 常驻。
    readyAny: ['[data-action-ui-id="outputs-upper"]'],
    loadingTexts: ["读取中…"],
    // 数据时间＝服务端 `updatedAt`（`formatGenerationOpsDataTime` 渲染），每跑各不同；
    // 只遮这一个文本 span，数字块/筛选 chips/表格仍留在画面里（结构性内容不被遮）。
    mask: ['[data-testid="generation-ops-data-time"]'],
  },
  // 流程库：左栏 `ComfyUiLibraryPanel` 有加载文案＋四态；右栏运行台的
  // `listWorkflows` 在空栈回空表，加载前后 DOM 相同（不产可见差），不另等。
  workflows: {
    readyAny: [
      '[data-testid="comfyui-library-empty"]',
      '[data-testid="comfyui-library-card"]',
      '[data-testid="comfyui-library-no-match"]',
      '[data-testid="comfyui-library-detail"]',
      '[data-testid="comfyui-library-error"]',
    ],
    loadingTexts: ["正在加载工作流…"],
  },
  // 模型台：落地页签＝模型包（2026-10-23 起；原「模型目录」页签已移除）；
  // 等状态行（或读失败卡）出现，再等加载文案消失。
  // ★ 基线待重拍：页签内容已由目录表换成模型包面板，九页基线里 `models` 那张必然漂，
  //   需人工过目 diff 后 `--update-snapshots`（本笔不擅自改图）。
  models: {
    readyAny: [
      '[data-testid="model-pack-state"]',
      '[data-testid="model-pack-load-error"]',
    ],
    loadingTexts: ["正在读取模型包状态…"],
  },
  // 技能包：`rows === null`（读取中/读失败）时整行不渲染——加载态**没有文案**，
  // 统计条是「读到了」的正信号（空栈落地为 技能0/已启用0/已停用0）。
  skills: {
    readyAll: ['[data-testid="skills-stats"]'],
  },
  // 项目页：列表/空态任一落地即已加载；根路径与卡上目录是环境数据 ⇒ 遮罩。
  // ★ 基线待重拍（卡片预览 lane）：项目卡封面改为 `scan-media` 异步派生，截图时点
  //   可能落在载入/兜底之间 ⇒ 旧图必漂；本笔不改图（见文件头注）。
  projects: {
    readyAny: ['[data-testid="projects-list"]', '[data-testid="projects-empty"]'],
    loadingTexts: ["加载中..."],
    mask: ['[data-testid="projects-panel"] span[title]'],
  },
  // 偏好：落地小节＝外观（主题亮/暗，纯本地偏好，挂载即可见）。
  // ★ 2026-10-28（P-309）：原判据是记忆面板（默认小节曾是记忆）；记忆节撤除后
  // 默认小节回到「外观」，判据随之改为主题面板根。
  preferences: {
    readyAny: ['[data-testid="preferences-appearance-panel"]'],
    loadingTexts: ["加载中…"],
  },
};

/** 按页判据等「已加载」：先正信号（全部 AND / 任一 OR），再确认加载文案已消失。 */
async function waitForPageLoaded(page: Page, rule: PageLoadedRule): Promise<void> {
  const all = rule.readyAll ?? [];
  const any = rule.readyAny ?? [];
  if (all.length === 0 && any.length === 0) {
    // 判据表自身写错时**当场响**，别静默放行（否则页面没加载也去截图）。
    throw new Error("PAGE_LOADED_RULES：每页至少要给一个 ready 正信号");
  }
  for (const selector of all) {
    await expect(page.locator(selector).first()).toBeVisible();
  }
  if (any.length > 0) {
    const union: Locator = any
      .map((selector) => page.locator(selector))
      .reduce((left, right) => left.or(right));
    await expect(union.first()).toBeVisible();
  }
  for (const text of rule.loadingTexts ?? []) {
    // 正信号已在 ⇒ 此时再断言「文案不在 DOM」不会误判为「还没出现就通过」。
    await expect(page.getByText(text, { exact: true })).toHaveCount(0);
  }
}

for (const target of PAGES) {
  test(`层1b · ${target.id} 视觉基线`, async ({ page }) => {
    await page.goto(`/${target.hash}`);
    // ★ 2026-10-30 资产页 v3：默认分区是「项目文件」，`asset-center-*` 住在「创作资产」。
    //   截图前先切分区（与 a11y / P-429 批次 A 的 bootAssets 同一条根因）。
    if (target.id === "assets") {
      await page.locator('[data-action-ui-id="assets-section-creative"]').click();
    }
    // 壳渲染完成信号（顶栏搜索钮常驻）。
    // ★ 不用 `waitForLoadState("networkidle")`——vite dev 的 HMR websocket 让网络
    //   永不 idle（首版实测：9 条全 30s 超时）。稳定性交给 `toHaveScreenshot` 的内置
    //   "连续两张截图一致"检查（《Playwright - 视觉比对》逐字）；数据加载由
    //   `waitForPageLoaded` 给确定性判据（见文件头注 U9 一节）。
    await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor();
    const rule = PAGE_LOADED_RULES[target.id];
    await waitForPageLoaded(page, rule);
    // 卡片预览异步派生（2026-10-23 卡片预览 lane）：两页补「预览槽已画完」的等待。
    if (target.id === "assets" || target.id === "projects") {
      await waitForPreviewSlotsSettled(page, target.id);
    }
    // 消悬停态（资料：截图前把鼠标移开，避免 hover 效果入镜）。
    await page.mouse.move(-1, -1);
    await expect(page).toHaveScreenshot(`${target.id}.png`, {
      // 首版给宽松阈值吸收字体渲染微差；基线稳定后再收紧。**U9 不放大**（放大=把真回归一起放过）。
      maxDiffPixels: 200,
      ...(rule.mask === undefined
        ? {}
        : { mask: rule.mask.map((selector) => page.locator(selector)) }),
    });
  });
}
