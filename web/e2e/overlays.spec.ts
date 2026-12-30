import { test, expect, type Page, type TestInfo } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

/**
 * 层 1 · 全控件体检（可访问性）—— **弹层组**（不点不出现的那一层）。
 *
 * 四项：① 加节点菜单（画布双击）／② 画布右键菜单／③ 项目「新建」对话框／④ 顶栏支持菜单。
 * 形态同层1 主表＝**基线总数守卫**（`violations ≤ 基线`、只许降；降基线随修复提交走）。
 *
 * 覆盖面：四项弹层**打开后**的整页扫描（含弹层本体）。
 * 不覆盖面：节点右键菜单（需先有节点——空工作区态没有，留下一轮）／其余对话框族（逐个补）；
 *   axe 检不出的那半（归人工/探索）。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；e1 裁定"发现项只出清单、修复走其转同步单"；
 *      弹层选择器与交互照本仓既有测试（`CanvasView.group.test.tsx` 的 dblClick 写法等）。
 */

/** ★ 弹层**双维**基线（**violations ＋ incomplete**）——2026-10-17 加固（a11y 定点核实岗
 *  要求，e1 转呈）：单看 violations 一维时，**同一个问题换视口会被 axe 判成 `incomplete`**
 *  ⇒ v 减 i 增 ⇒ 单维守卫**静默放行**。双维**各自只许降**（降基线随修复提交走）。
 *
 * ── 基线重定档（2026-10-17 重测笔，e1 批；**重定≠放宽**，逐项新旧对照在案）──
 * 旧值（首扫 `6cbe6258`＋M-01 在途；树含"甲在飞面"）→ 新值（HEAD `4e65db80` 树净；
 * 隔离态 `STARDUST_DATA_DIR=%TEMP%/e2e-data-a11y`）：
 *   ① addNodeMenu 4/1→**1/1**——`aria-required-children`（critical）／`heading-order`／
 *      `aria-hidden-focus`(3) 三条随 `501fabae`（①②）清零；**剩 `region`×7 节点**
 *      （旧表即"region 7"——该格原样未动）。
 *   ② paneContextMenu 2/1→**1/1**——降的 1 条在 `501fabae` 修复范围内（自账
 *      "REMOVED=23"）；**剩 `region`×7 节点**（portal 一族）。
 *   ③ createProjectDialog 0/2→**0/1**——剩 i 维 `color-contrast`×5 节点（axe 判不了，
 *      待人工终判）。
 *   ④ topbarSupportMenu 4/1→**4/1（原样未动）**。
 *
 * ── 已知未修登记（四要素同 a11y.spec.ts）──**每一格必须有名字、有出口**：
 *   ① addNodeMenu／② paneContextMenu 的 `region`＝**portal 一族**（根因见下）；出口＝
 *      `501fabae` 已挂「a11y 第二批」（含"两条一行可修"）＋「3 个未覆盖菜单宿主」点名中。
 *   ③ createProjectDialog 的 `color-contrast`×5＝axe 判不了（待人工终判）；出口＝a11y 第二批。
 *   ④ topbarSupportMenu 四条 violations＝`landmark-one-main`／`page-has-heading-one`／
 *      `region`／`aria-hidden-focus`(serious×1)；i 维＝`aria-hidden-focus`×2 节点。
 *      其中 `aria-hidden-focus` **不在 `panelShell.ts` 修复覆盖面**（该笔覆盖 HelpPanel×2
 *      ＋ChangelogPanel 三宿主）⇒ **请开发线点名归族**（是否＝其登记的"未覆盖菜单宿主"）；
 *      两条 landmark 类＝模态 hideOthers 根因（见下），出口＝a11y 第二批。
 * ★ 口径句（e1 2026-10-17）：**基线内不许静静地钉成常态——每一格必须有名字、有出口。**
 * ★ **根因更正**（a11y 定点核实岗受控复现，2026-10-17）：先前"region/landmark 类均为
 *   portal 一族"**部分被推翻**——`region`＝portal ✓；`landmark-one-main`／
 *   `page-has-heading-one`＝**不是 portal**，真因＝**模态浮层（Radix 默认 modal 的
 *   hideOthers）把 `#root` 整块打 `aria-hidden`** ⇒ 主内容移出无障碍树（硬佐证：
 *   `modal={false}` 的菜单有 region 无这两条）。
 * ★ 复验约定：绿跑全量 JSON 附件会被丢弃——复验**请 tee console 输出到 E 盘**
 *   （★ 重测笔起 digest 含两维）。
 * ★ 基线口径（2026-10-17，a11y 修复写者提出、e1 背书）：**下调研判必须在本线自己的栈
 *   （空数据态）重测后定**——他栈有真数据，跑出的红/读数**不作下调依据**（非回归）；
 *   下调随本线重测/修复提交走、**两维一并更新**。 */
const OVERLAY_BASELINE: Record<string, { violations: number; incomplete: number }> = {
  addNodeMenu: { violations: 1, incomplete: 1 },
  paneContextMenu: { violations: 1, incomplete: 1 },
  // ★ 双维的活样本（历史注）：本项曾 violations=0 而 incomplete=2——"读数含义被掏空"
  //   的现场；重定后 0/1（剩 color-contrast×5），双维下仍不装干净（断言不增长）。
  createProjectDialog: { violations: 0, incomplete: 1 },
  // ★ 2026-11-05 P-431（判不了 ⇒ 基线随实测钉住，不是放宽）：i 维 1→2 多出来的那条与
  //   `a11y.spec.ts` 的 home 是**同一个节点**——首页示意区小字「从素材到作品」压在点阵
  //   装饰底纹上（父层 `bg-bed` ＋ `radial-gradient` 圆点）。实测：文字 rgb(111,107,104)／
  //   底 rgb(242,240,240)＝**4.65:1**；axe 因父层背景图无法判定背景色 ⇒ 报 `color-contrast`
  //   incomplete。★ 与 home 的一处差别（实测）：本弹层打开时 `#root` 被 Radix 打
  //   `aria-hidden`，`elementFromPoint` 在该点返回 `HTML`（页面不做命中测试）——所以
  //   「未被遮挡」这句在**本格不适用**，只认颜色值与 4.65:1。
  topbarSupportMenu: { violations: 4, incomplete: 2 },
};

async function scanAndAssert(
  page: Page,
  testInfo: TestInfo,
  key: keyof typeof OVERLAY_BASELINE,
): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze();
  await testInfo.attach(`axe-full-results-${key}`, {
    body: JSON.stringify(results, null, 2),
    contentType: "application/json",
  });
  // ★ 2026-10-17 重测笔：**两维都进 digest**——复验/审计只能读 tee 的 console，
  //   只印 violations ⇒ incomplete 维条目没有名字（同 a11y.spec.ts 的同款说明）。
  const digest = (items: typeof results.violations) =>
    items
      .map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help }))
      .sort((a, b) => (a.impact ?? "zz").localeCompare(b.impact ?? "zz"));
  const violations = results.violations.length;
  const incomplete = results.incomplete.length;
  console.log(`[a11y] ${key} violations=${violations} incomplete=${incomplete}`);
  console.log("violations:", JSON.stringify(digest(results.violations), null, 2));
  console.log("incomplete:", JSON.stringify(digest(results.incomplete), null, 2));
  const base = OVERLAY_BASELINE[key];
  expect(violations).toBeLessThanOrEqual(base.violations);
  expect(incomplete).toBeLessThanOrEqual(base.incomplete);
}

test("弹层① · 加节点菜单（双击画布）", async ({ page }, testInfo) => {
  await page.goto("/#/workspace");
  await page.dblclick(".react-flow__pane", { position: { x: 300, y: 200 } });
  await page.locator('[data-action-ui-id="canvas.add-node-menu"]').waitFor();
  await scanAndAssert(page, testInfo, "addNodeMenu");
});

test("弹层② · 画布右键菜单", async ({ page }, testInfo) => {
  await page.goto("/#/workspace");
  await page.click(".react-flow__pane", { button: "right", position: { x: 320, y: 220 } });
  await page.locator('[data-action-ui-id="canvas.pane-context-menu"]').waitFor();
  await scanAndAssert(page, testInfo, "paneContextMenu");
});

test("弹层③ · 项目「新建」对话框", async ({ page }, testInfo) => {
  await page.goto("/#/projects");
  await page.locator('[data-action-ui-id="projects-create-open"]').click();
  await page.locator('[data-action-ui-id="create-project-dialog"]').waitFor();
  await scanAndAssert(page, testInfo, "createProjectDialog");
});

test("弹层④ · 顶栏「支持」菜单", async ({ page }, testInfo) => {
  await page.goto("/#/home");
  await page.locator('[data-action-ui-id="topbar.support-trigger"]').click();
  await page.locator('[data-action-ui-id="topbar.support-help"]').waitFor();
  await scanAndAssert(page, testInfo, "topbarSupportMenu");
});
