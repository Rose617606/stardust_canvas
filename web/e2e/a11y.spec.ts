import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { waitForPreviewSlotsSettled } from "./helpers/previewSettle";

/**
 * 层 1 · 全控件体检（可访问性）—— axe 逐页扫描（九页版）。
 *
 * 形态＝「**基线总数守卫**」（体检期既不装绿、也不空转）：
 * - 断言 `violations.length ≤ A11Y_BASELINE[页]`（基线＝首扫实数，之后**只许降**）；
 * - **新引入**的可访问性问题 ⇒ 超基线 ⇒ 当场红；
 * - ★ 加固（e1 2026-10-17）：基线**写死＋注明首扫日期与 sha**；**降基线随修复提交走**
 *   （不许静默放宽）。
 * ⇒ 到来信号：**修掉一项 → 基线随修复提交下调；引入新问题 → 本哨兵红**。
 *
 * 覆盖面：九页首屏（workbench 空工作区态）。
 * 不覆盖面：弹层组①加节点菜单／②右键菜单／③对话框族／④常驻浮层（**已另立
 *   `overlays.spec.ts`**，2026-10-17 重测笔订正——此行原写"下一轮补"，早已落地）；
 *   **有数据态的 assets**（本线栈＝空数据态；实体列表非空时读数可能不同——2026-10-17
 *   重测笔登记为独立一格，待补"有数据态"扫描轮）；
 *   axe 检不出的可访问性问题（资料逐字："many accessibility problems can only be
 *   discovered through manual testing"）；"好不好看/好不好用"（归探索与人工）。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；《Playwright - 可访问性测试》；
 *      e1 裁定：**发现项只出清单、修复走其转同步单**（本线不动 web/src/**）。
 */

/** 九页（页 id ↔ hash；id 同 `shellConstants` 的 SHELL_PAGES）。 */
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

/** ★ 双维基线（**violations ＋ incomplete**）——2026-10-17 加固（a11y 定点核实岗要求，
 *  e1 转呈）：单看 violations 一维时，**同一个问题换视口会被 axe 判成 `incomplete`**
 *  ⇒ v 减 i 增 ⇒ 单维守卫**静默放行**（"读数含义被掏空"同族洞）。双维**各自只许降**。
 *
 * ── 基线重定档（2026-10-17 重测笔，e1 批；**重定≠放宽**，逐页新旧对照在案）──
 * 旧值＝首扫实数（HEAD `2f732e8e`，**未隔离**、无加载等待）→ 新值＝隔离态复读
 * （HEAD `4e65db80` 树净；`STARDUST_DATA_DIR=%TEMP%/e2e-data-a11y` 空数据态；带加载等待）：
 *   home 1/0→**0/0** · workspace 1/1→**0/1** · assets 2/0→**0/0** · outputs 1/0→**0/0** ·
 *   workflows 1/0→**0/0** · models 1/0→**0/0** · skills 1/0→**0/0** · projects 1/0→**0/0** ·
 *   preferences 1/0→**0/0**。
 * 降因＝**销账**（不是口径漂）：`501fabae`「a11y 首扫修复三件」自账
 * "violations ADDED=0／REMOVED=23"，与本轮降幅逐条对上——九页 `aria-hidden-focus`
 * 每页 2 节点（workspace 3）⇒0（修在 `help/panelShell.ts` 共用外壳）＋ assets 排序钮
 * `label-content-name-mismatch`（修在 `EntityLibraryPanel.tsx`）⇒0。审计点出的
 * 「基线余量」（v 维 +9／assets +2）＝旧基线高于实读的存量，本次重定一并清零。
 * ★ workflows 对表定案（e1 列）：旧 1（首扫）／审计 2（修复前实读）／现 **0**（修复后
 *   实读）——差值全部归 `501fabae` 落笔，非口径残留。
 * ★★ **该「现 0」已被治本笔推翻（2026-10-17 上午）**：它是**空页假绿**——跑在
 *   「正在加载工作流…」的空列表上（0 行），**0 有两个来源**：真无违规／页面没画完。
 *   依据链三条＝代码面零差（`4e65db80..HEAD` 的 `web/src` 无改动）＋重定前的 spec 已含
 *   300ms＋3 连跑不抖 ⇒ 差值只在"扫描瞬间的数据态"。**按现口径重定 ＝ `v2/i0`**：
 *   治本前在正常栈上 **4/4 红**（`Expected ≤ 0 / Received 2`）——**该格从未真正被守住过**。
 *   **治本两件（分列）**：① **改等待＝消假绿窗口**（就绪锚，见 `PAGE_READY_ANCHOR`）
 *   ② **基线 `0→2` ＝重定接受 2 条**（登记见下 ⒝）。三跑验收（B 假绿复现／A 正向／
 *   C 掐接口必红）见《记录-29》；账本条目＝《未闭合清单》`581`。
 *
 * ── 已知未修登记（e1 转＋背书：**别让基线把缺陷"合法化"**）——
 * 基线的**任何非零格**＝已知未修、故意留在基线内，四要素齐：
 *   ① 谁批：e1（转开发线要求并背书）；本线登记。
 *   ② 何时：2026-10-17 重测笔。
 *   ③ 为何（未修理由与去向）：**workspace i=1 的本体＝`color-contrast`（serious、
 *      1 节点）**——axe 对该节点对比度**判不了**（待人工/真机终判；旧登记只记了"i=1"
 *      没留本体名，本轮实读定名）。去向＝随本轮重测出清单，转 e1 → 开发线 a11y 第二批。
 *   ④ 出口（销账点）：**修掉后基线随修复提交下调＝这条登记的销账**；届时本段同步收敛
 *      （或经人工终判为"非缺陷"⇒ 本格改 0 并在此记明判据）。
 *   ⒝ **workflows `v=2`（治本笔重定，2026-10-17）**：`color-contrast`（serious、**5 节点**、
 *      `violations` 维）＋`label-content-name-mismatch`（serious、**5 节点**、`violations` 维）。
 *      **定性＝真违规**（axe 机器确定；**不写"待人工终判"**）。**去向＝《未闭合清单》`581` 条**，
 *      措辞照裁：「**基线重定接受之；是否修复另议**」——**不许写"已修"、不许留白**。四要素：
 *      ① 谁批＝控制者（e1 提请）本轮裁定；② 何时＝2026-10-17 治本笔；
 *      ③ 为何＝真违规；本体节点 target **未逐条取到**（失败跑 JSON 未落独立附件——**如实记**）；
 *      ④ 出口＝修掉随修复提交下调＝销账（或经 `581` 条另议后销）。
 *      ★ 与 workspace `i=1` 的分别：那格是 `incomplete`（axe 判不了）；这格是 `violations`（判定了）。
 *   ⒞ **projects `i=1`（治本笔重定，2026-10-17；**升**档，逐条交代）**：`color-contrast`
 *      （serious、**4 节点**、`incomplete` 维）——**来自栈根迁移**（scratch 从 `%TEMP%/e2e-ws-a11y`
 *      迁到 `%TEMP%/2c-e2e/ws-a11y`：项目扫描面从"整个 TEMP"缩到专用根，**项目页数据态
 *      随之改变**），**不是本笔改等待所致**（其余八页读数不变＝佐证）。四要素：
 *      ① 谁批＝e1（本轮判分支试验）；② 何时＝2026-10-17 治本笔；
 *      ③ 为何＝axe 对那 4 个节点对比度**判不了**（`incomplete`，非机器判定违规）；去向＝待人工终判；
 *      ④ 出口＝终判"非缺陷"⇒ 本格回 0（记明判据）／判为缺陷 ⇒ 随修复提交下调。
 *      ★ 口径：**升也要逐条交代**（"降＝销账"的反向）；本格**带原因、带出口**。
 * ★ 口径句（e1 2026-10-17）：**基线内不许静静地钉成常态——每一格必须有名字、有出口。**
 * ★ 复验约定（核实岗建议 2026-10-17）：绿跑的全量 JSON 附件会被 Playwright 丢弃——
 *   复验/审计**请 tee console 输出到 E 盘**（digest 即 console 那份，无需现场重放；
 *   ★ 2026-10-17 重测笔起 **digest 含两维**——此前只印 violations，incomplete 维条目
 *   在留档里没有名字）。
 * ★ 基线口径（2026-10-17，a11y 修复写者提出、e1 背书）：**下调研判必须在本线自己的栈
 *   （空数据态）重测后定**——他栈有真数据，跑出的红/读数**不作下调依据**（非回归）；
 *   下调随本线重测/修复提交走、**两维一并更新**。
 * ★ **2026-10-23 卡片预览 lane：`assets` / `projects` 两页待复跑**——产品笔 `c1411657`
 *   统一七处卡片预览（主体卡/项目卡预览位改共享预览槽、兜底从文字改为图标；
 *   项目资产卡 4:3→1:1）。两页的 a11y 读数可能变化（尤其 `color-contrast` 的
 *   `incomplete` 维）；**本笔不改基线数据**，复跑后再按上列口径决定是否调整。
 */
const A11Y_BASELINE: Record<(typeof PAGES)[number]["id"], { violations: number; incomplete: number }> = {
  // ★ 2026-11-05 P-431（判不了 ⇒ 基线随实测钉住，不是放宽）：首页示意区左下角小字
  //   「从素材到作品」压在**点阵装饰底纹**上（父层 `bg-bed` ＋ `radial-gradient` 圆点）。
  //   实测：文字 rgb(111,107,104)／底 rgb(242,240,240)＝**4.65:1**；`elementFromPoint`
  //   命中文字自身，未被遮挡；axe 因父层背景图无法判定背景色 ⇒ 报 `color-contrast`
  //   incomplete ×1。判据：同一节点在 home（i 0→1）与 overlays 的 topbarSupportMenu
  //   （i 1→2）各计一次，两处同因同节点。
  home: { violations: 0, incomplete: 1 },
  workspace: { violations: 0, incomplete: 1 },
  // ★ 待复跑（卡片预览 lane，2026-10-23）：读数待重测，基线数值本笔不动。
  assets: { violations: 0, incomplete: 0 },
  // ★ 2026-10-23 成片台改版：outputs 页 DOM/文案大改（数字块／筛选 chips／六列表格／
  //   二次加工五卡）⇒ 本格读数**待复跑**（空数据隔离栈重扫后按两维实读重定）。
  //   本笔不擅自增减基线；复跑前这格只是旧读数，**不当作改版后的验收结论**。
  outputs: { violations: 0, incomplete: 0 },
  // ★ 2026-10-28 P-305 第 1 批（流程库重写）下调 2→0＝**销账**，不是放宽：
  //   旧 2 条（`color-contrast` ×2、`label-content-name-mismatch`）长在**旧的行卡表格**上，
  //   该页已整页重写（卡片网格＋抽屉），那两个节点不复存在。
  //   本线口径「下调研判必须在空数据态重测」照办：**axe 4.14 实测 1024×700 亮/暗 ×
  //   空数据态／15 卡数据态 四组 = v0 / i0**（证据＝P305 取证记录，2026-10-28，不入本仓）。
  workflows: { violations: 0, incomplete: 0 },
  models: { violations: 0, incomplete: 0 },
  skills: { violations: 0, incomplete: 0 },
  // ★ 待复跑（卡片预览 lane，2026-10-23）：读数待重测，基线数值本笔不动。
  projects: { violations: 0, incomplete: 1 }, // ★ 治本笔重定 i 0→1（栈根迁专用目录，数据态变；登记见上 ⒞）
  preferences: { violations: 0, incomplete: 0 },
};

/** ★ 按页「就绪锚」（2026-10-17 治本笔）：**数据驱动的页必须先等它自己画出来再扫**。
 *  Why：`workflows` 维曾用固定 300ms 碰运气——扫在「正在加载工作流…」的空列表上 ⇒
 *  **静默给 0**（假绿窗口；复现证据＝《记录-29》跑 B）。锚＝**列表行或空态二选一出现**；
 *  两者皆不出现（如接口被掐）⇒ **响亮超时**——**修的是"扫不到就说扫不到"，不是
 *  "扫得准一点"**（治本笔验收第二根牙：掐接口＋本锚 ⇒ **必须红，绝不回退给 0**）。
 *  其余八页行为不动（最小改动、一笔一事）。 */
const PAGE_READY_ANCHOR: Partial<Record<(typeof PAGES)[number]["id"], string>> = {
  workflows: '[data-testid="comfyui-library-card"], [data-testid="comfyui-library-empty"]',
  // ★ 2026-10-23 卡片预览 lane 复跑（记录 661）：两页都是数据驱动，加载文案消失≠已画完。
  // assets：列表 / 空库 / 筛选空 / 读失败四态任一 —— 四态都只在实体请求落地后才挂。
  assets:
    '[data-action-ui-id="asset-center-grid"], [data-action-ui-id="asset-center-list"], [data-action-ui-id="asset-center-empty-create"], [data-action-ui-id="asset-center-filtered-empty"], [data-action-ui-id="asset-center-load-error"]',
  // projects：列表 / 空态任一（项目列表落地前两者都不在）。
  projects: '[data-testid="projects-list"], [data-testid="projects-empty"]',
};

for (const target of PAGES) {
  test(`层1 · ${target.id} axe 扫描（基线总数守卫）`, async ({ page }, testInfo) => {
    await page.goto(`/${target.hash}`);
    // ★ 加载完成等待（2026-10-17 修，e1 列下一批）：此前直扫会在数据加载前收工，
    //   与「交互后扫」读数不一致（漏 landmark/region 类）。形态同 visual.spec：
    //   壳锚 + 短窗（不用 networkidle——vite dev 的 HMR ws 让它永不达）。
    await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor();
    const readyAnchor = PAGE_READY_ANCHOR[target.id];
    if (readyAnchor !== undefined) {
      // ★ 数据驱动页：等就绪锚出现（列表行/空态）；等不到 ⇒ 响亮超时，**绝不静默给 0**。
      await page.locator(readyAnchor).first().waitFor({ timeout: 20_000 });
      // ★ 2026-10-23 卡片预览 lane：列表已挂 ≠ 封面已派生（异步 scan-media / 图片解码）。
      //   不等这一跳时 `incomplete` 维会在 0/1 之间漂（实测 assets）。判据与视觉快照同源。
      if (target.id === "assets" || target.id === "projects") {
        await waitForPreviewSlotsSettled(page, target.id);
      }
    } else {
      await page.waitForTimeout(300);
    }

    const results = await new AxeBuilder({ page }).analyze();

    // 全量结果留档（附件，诊断用）。
    await testInfo.attach(`axe-full-results-${target.id}`, {
      body: JSON.stringify(results, null, 2),
      contentType: "application/json",
    });

    // 人读清单（按影响级升序＝serious 在前）——★ 2026-10-17 重测笔：**两维都进 digest**。
    // Why：复验/审计散场后只能读 tee 出来的 console（绿跑附件被 Playwright 丢弃）——
    //   只印 violations ⇒ incomplete 维的条目**没有名字**，登记/定名/销账都落不下来。
    const digest = (items: typeof results.violations) =>
      items
        .map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help }))
        .sort((a, b) => (a.impact ?? "zz").localeCompare(b.impact ?? "zz"));
    const violations = results.violations.length;
    const incomplete = results.incomplete.length;
    console.log(`[a11y] ${target.id} violations=${violations} incomplete=${incomplete}`);
    console.log("violations:", JSON.stringify(digest(results.violations), null, 2));
    console.log("incomplete:", JSON.stringify(digest(results.incomplete), null, 2));

    const base = A11Y_BASELINE[target.id];
    expect(violations).toBeLessThanOrEqual(base.violations);
    expect(incomplete).toBeLessThanOrEqual(base.incomplete);
  });
}
