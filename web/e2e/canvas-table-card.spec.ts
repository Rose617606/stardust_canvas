import { test, expect } from "@playwright/test";
import fs from "node:fs";
import {
  CANVAS_JSON,
  bootWorkspace,
  canvasJsonMtimeMs,
  canvasNodeCountOnDisk,
  doubleClickBlankSpot,
} from "./helpers/realKit";

/**
 * 哨兵 · C-02 新建表格卡（真机层）—— 桩层验不到的三格，这里补：
 *   ① 双击落点**几何**（jsdom 不做布局）；
 *   ② **真落盘**：`POST /api/canvas/table-node` 真写 `.htable`（桩层把文件系统整段 mock 掉）；
 *   ③ 卡体走**真 `GET /api/files/content`** 读那份真文件（桩层用 mock 回体）。
 *
 * 判据先写"改坏会不会红"：
 *   - 落点算错（screenToFlowPosition 坏）⇒ 几何断言红；
 *   - 后端没真写／写错路径 ⇒ 磁盘节点数＋`data.tablePath` 断言红、正文 200 也红；
 *   - 卡体读错口／解析失败 ⇒ "Text／暂无行"断言红且 `表格内容读不出来` 出现。
 *
 * ★ 做法命名（本仓首例，2026-10-17）：**「响应身份匹配」**——`waitForResponse`／录制式断言
 *   必须带**本次请求的身份**（新 nodeId／新 tablePath／新文件名），**不能只匹配 URL 前缀**；
 *   同一 URL 的旧响应会先到（本件实测：旧表卡 `ogs2nklnmcmo` 抢在新卡 `qccbnvfjl723` 之前）。
 *   参考资料未覆盖这一层（Playwright 讲 web-first 等待、Fowler 讲 polling——都不是"响应身份"）。
 * ★ 2026-10-17 首跑发现（**已修**）：表格卡曾渲染成整条画布宽（旧读数
 *   `getComputedStyle(node).width = 1055px`＝画布宽；盘上 `size` 350×200）。
 *   同日修复后：RF 包装盒/内容盒均为 **350×200**（含四边 1px 边框的 border-box 为 352×202，
 *   用户已人眼确认“正常小长方形”）。几何判据仍定为**左上角**（React Flow 把节点左上角
 *   放在双击点；首跑用"中心"是误判，偏 430px＝半张卡宽）。
 *   尺寸缺陷证据＝E 盘《真机C02-发现-表格卡整宽.md》；现由 `canvas-size-projection.spec.ts` 钉住。
 *
 * 三断言（真机形态）：
 *   点得到   —— 真空点双击 → 菜单「表格」可点（照 canvas-loop 的空点扫描）
 *   请求对   —— 盘上 canvas.json 节点 +1、mtime 前移、含 `type:"table"` 与 `data.tablePath`；
 *                正文请求真回 200 且 URL 带该 tablePath
 *   结果可见 —— 表格卡上屏（缺省标题「未命名表格」＋默认单列 "Text" ＋「暂无行」）；
 *                新卡几何落在双击点附近（±220px，覆盖卡半宽/半高）
 *
 * 覆盖面：建表格卡真链（成功档；单页）。
 * 不覆盖面：多窗；失败档；全屏表格编辑器（本仓未做，TableNode.tsx 头注登记）。
 * 依据：《记录-20-auto 对照表》v1；桩层对应件 `e2e/stub/create-table-card.test.tsx`；
 *      `table_node.py` 的 `create_empty_document`（默认单列标题 "Text"／无行）。
 * 有牙：已演练——**两刀单跑（测试侧，不碰生产文件）**：
 *   刀1（改点「文本」代替「表格」）⇒ 🔴，逐字 `expect(locator).toHaveCount(expected) failed`
 *   （**弱刀·动作变异**：证明断言执行在真实状态上；证不了值从哪来）；
 *   刀2（正文 URL 期望改错）⇒ 🔴，逐字 `Expected: true` / `Received: false`（poll 超时）
 *   （**弱刀·期望值**：证明 URL 断言读真响应）。
 *   ★ 2026-10-17 复跑后**在新结构上重验**：正文断言由 `waitForResponse` 改为**录制全部 200
 *   响应再按新 tablePath 断言**（旧结构会抓到旧表卡的请求，实测 `ogs2nklnmcmo` vs 新卡）；
 *   重验证据＝《真机C02-对照-只刀1-录制式重验.txt》《…只刀2-录制式重验.txt》。
 *   收刀复绿在**全量 5 测**里（见 `真机C01-收刀复绿-修复3后全量.txt`：5 passed）。
 * 环境口径：scratch 根 `%TEMP%/2c-e2e/ws-a11y`（网关 `STARDUST_DATA_DIR=%TEMP%/2c-e2e/data-a11y`）；
 *      读数记在本跑日志，换根后需重跑（base env 口径）。
 */
test("层2 · C-02 新建表格卡：双击 → 表格 ⇒ 上屏（几何）＋真落盘＋卡体读真文件", async ({ page }) => {
  await bootWorkspace(page);

  const before = canvasNodeCountOnDisk();
  const mtimeBefore = canvasJsonMtimeMs();
  const tableCardsBefore = await page.locator('[data-testid="canvas-table-node"]').count();

  // ★ 2026-10-17 复跑归因后修：**不能用 `waitForResponse` 抢第一条**——工作区已有别的
  //   表卡时，重读会让旧卡重发正文请求，先到的那条是旧卡的（实测抓到 `ogs2nklnmcmo`）。
  //   改为**录制全部 200 响应**，落盘拿到新 `tablePath` 后再断言"其中有一条是它"。
  const contentUrls: string[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/api/files/content") && response.status() === 200) {
      contentUrls.push(response.url());
    }
  });

  const spot = await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-table"]').click();

  // 结果可见：新表格卡上屏（真布局）
  await expect(page.locator('[data-testid="canvas-table-node"]')).toHaveCount(
    tableCardsBefore + 1,
  );
  const tableCard = page.locator('[data-testid="canvas-table-node"]').last();
  await expect(tableCard).toBeVisible();
  await expect(tableCard).toContainText("无标题表格");
  // 卡体＝真 .htable（默认单列＋空表）；"读不出来"失败态出现即红。
  await expect(tableCard).toContainText("Text");
  await expect(tableCard).toContainText("暂无行");
  await expect(tableCard).not.toContainText("表格内容读不出来");

  // 请求对（真落盘）：节点 +1、mtime 前移、表节点带 tablePath。
  await expect.poll(() => canvasNodeCountOnDisk(), { timeout: 8_000 }).toBe(before + 1);
  expect(canvasJsonMtimeMs()).toBeGreaterThan(mtimeBefore);
  const document = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as {
    nodes: Array<{ type?: string; data?: { tablePath?: string } }>;
  };
  const tableNodes = document.nodes.filter((node) => node.type === "table");
  expect(tableNodes.length).toBeGreaterThanOrEqual(1);
  const tablePath = tableNodes[tableNodes.length - 1]?.data?.tablePath ?? "";
  expect(tablePath).not.toBe("");

  // 结果可见（真读）：正文请求真打网关、200，且**有一条** URL 逐字带新 tablePath。
  await expect
    .poll(() => contentUrls.some((url) => decodeURIComponent(url).includes(tablePath)), {
      timeout: 20_000,
    })
    .toBe(true);

  // 几何：React Flow 把**节点左上角**放在双击点（首跑实测 translate 与双击流坐标逐字对应）；
  // 容差 40px 吸收菜单点击期间视口微移。★ 卡宽缺陷另案（见头注与 E 盘发现件），不在此钉。
  const box = await tableCard.boundingBox();
  expect(box).not.toBeNull();
  expect(Math.abs((box?.x ?? 0) - spot.x)).toBeLessThan(40);
  expect(Math.abs((box?.y ?? 0) - spot.y)).toBeLessThan(40);
});
