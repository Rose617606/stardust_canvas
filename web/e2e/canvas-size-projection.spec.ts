import { test, expect } from "@playwright/test";
import fs from "node:fs";
import { CANVAS_JSON, bootWorkspace, doubleClickBlankSpot } from "./helpers/realKit";

/**
 * 哨兵 · 尺寸投影：**盘上 `size` ↔ 屏幕上实际宽高**（2026-10-17）。
 *
 * ## 判据
 * 盘上节点写多大，屏幕上（换算回**流坐标**后）就该多大——容差 **1 流单位**
 * （整数尺寸＋缩放换算，无取整余地）。
 *
 * ## ★ 缺陷已修（2026-10-17）
 * 旧读数：新建表格卡，盘上 `size: {width:350,height:200}`（`table_node.py` 恒写），
 * 屏幕实测（流坐标）**1057 × 76**——宽被撑到 3 倍、高反而缩到 0.38 倍：
 * **盘上 `size` 对渲染的两个维度都没有约束力**（只报"宽度 bug"会误导修复方向）。
 * 修后：React Flow 包装盒 **350×200**；卡片根 `clientWidth/clientHeight` ＝ **350×200**。
 * ★ **+2 的来源（实测，不是猜）**：卡片根 `box-sizing: content-box` 且四边 `border-width: 1px`
 *   ⇒ `getBoundingClientRect()` 含边框，流坐标读成 352×202；`rect/scale − client` ＝ 2。
 *   2026-10-17 **用户人眼确认**："表格卡正常像小长方形 没问题 确认" ⇒ **边框不算缺陷**。
 *   ⇒ 本件改测**内容盒**（`clientWidth/clientHeight`），**容差仍 1 流单位、一个字不改**；
 *   **绝不放宽到 2**（那会让真差 2 的回归永远抓不到）。
 * 台账：已知红 → **已修（2026-10-17）**；`test.fail()` 已摘。
 *
 * ## 为什么三套现测当初都漏
 * - 真机（`canvas-table-card.spec.ts`）只断左上角落点，头注自述"宽度另案"；
 * - 单测当初只断分组节点的 width/height（`useCanvasDocument` 的 `docNodeToFlowNode`）；
 * - 组件测在 jsdom 里（**不做布局**），测试垫片把节点固定成 160×80。
 *
 * 覆盖面：**表格卡**（唯一"后端恒写 size"的实例）的尺寸投影。
 * 不覆盖面：其余节点类型（size 由实测回写，缺省不稳定）；缩放上限/下限（另条）。
 * 依据：建表节点的 size 字段（`table_node.py` 的 `build_table_node`）；
 *   `node_size.py:40`（350×200）；`useCanvasDocument.ts` 的 `docNodeToFlowNode`（把 `size` 写进
 *   RF 包装盒的 `width`/`height`；修复前只对 group 搬）。
 * 环境口径：`网关 8821〔数据根=%TEMP%/2c-e2e/data-a11y；scratch=%TEMP%/2c-e2e/ws-a11y〕
 *   ／vite 5173／浏览器＝npx playwright test 每测自起独立实例`。
 */
const SIZE_TOLERANCE_FLOW_UNITS = 1;

interface CanvasSizeNode {
  id?: string;
  type?: string;
  size?: { width?: number; height?: number };
}

test("层2 · 尺寸投影：盘上 size 350×200 ⇒ 屏幕内容盒宽高必须一致", async ({ page }) => {
  await bootWorkspace(page);

  const beforeDocument = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as {
    nodes: CanvasSizeNode[];
  };
  const beforeIds = new Set(beforeDocument.nodes.map((node) => node.id));

  // 建一张表格卡（与 C-02 同一条入口：双击空白 → 菜单「表格」）。
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-table"]').click();
  const tableCard = page.locator('[data-testid="canvas-table-node"]').last();
  await expect(tableCard).toBeVisible({ timeout: 20_000 });

  // 等盘上出现新表节点并读它的 size（判据源）。
  let tableNode: CanvasSizeNode | undefined;
  await expect
    .poll(
      () => {
        const current = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as {
          nodes: CanvasSizeNode[];
        };
        tableNode = current.nodes.find(
          (node) => node.type === "table" && !beforeIds.has(node.id),
        );
        return tableNode !== undefined;
      },
      { timeout: 10_000 },
    )
    .toBe(true);

  const declaredWidth = tableNode?.size?.width ?? -1;
  const declaredHeight = tableNode?.size?.height ?? -1;
  expect(declaredWidth).toBeGreaterThan(0);
  expect(declaredHeight).toBeGreaterThan(0);

  // 缩放（流单位 → viewport px 的换算因子）从 `.react-flow__viewport` 的矩阵读。
  const scale = await page.evaluate(() => {
    const viewport = document.querySelector(".react-flow__viewport");
    if (viewport === null) return null;
    return new DOMMatrixReadOnly(getComputedStyle(viewport).transform).a;
  });
  expect(scale).not.toBeNull();
  expect(scale).toBeGreaterThan(0);

  const box = await tableCard.boundingBox();
  expect(box).not.toBeNull();
  // ★ 判据用**内容盒**：`clientWidth/clientHeight` 已是流坐标（transform 之前的布局像素），
  //   且不含边框。卡片根是 `content-box` + 四边 1px 边框；用 `boundingBox()`（含边框、
  //   还要除以缩放）会稳定多算 2——那不是缺陷（2026-10-17 人眼确认"正常小长方形"）。
  const contentBox = await tableCard.evaluate((element) => ({
    width: element.clientWidth,
    height: element.clientHeight,
  }));
  const actualWidthFlowUnits = contentBox.width;
  const actualHeightFlowUnits = contentBox.height;

  // ★ 读数原样（报告/台账用）：期望 vs 实得，含读法（borderBox 只作诊断，不参与断言）。
  // eslint-disable-next-line no-console
  console.log(
    `[size-projection] declared=${declaredWidth}x${declaredHeight} ` +
      `viewportBox=${box?.width?.toFixed(2)}x${box?.height?.toFixed(2)} scale=${String(scale)} ` +
      `contentBox=${contentBox.width}x${contentBox.height} ` +
      `borderBoxFlowUnits=${((box?.width ?? 0) / (scale as number)).toFixed(2)}x${(
        (box?.height ?? 0) / (scale as number)
      ).toFixed(2)} ` +
      `(assert read: clientWidth/clientHeight; borderBox read: transform.a + boundingBox)`,
  );

  // 已知红点：宽度 1055 ≫ 350；高度 76 ≪ 200（两条都会红，信息都在）。
  expect(Math.abs(actualWidthFlowUnits - declaredWidth)).toBeLessThanOrEqual(
    SIZE_TOLERANCE_FLOW_UNITS,
  );
  expect(Math.abs(actualHeightFlowUnits - declaredHeight)).toBeLessThanOrEqual(
    SIZE_TOLERANCE_FLOW_UNITS,
  );
});
