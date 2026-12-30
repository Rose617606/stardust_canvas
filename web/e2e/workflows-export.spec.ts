import { test, expect } from "@playwright/test";
import fs from "node:fs";
import { bootWorkspace } from "./helpers/realKit";

/**
 * 哨兵 · W-02 流程库导出（真机层）—— 补桩层只能断 href 的那一格：
 *   **浏览器 download 事件 ＋ 落盘文件与"列表响应"同源一致**。
 *
 * 判据先写"改坏会不会红"：
 *   - 点击不触发下载 ⇒ `waitForEvent("download")` 超时红；
 *   - 下载体写死成某一条 ⇒ **两条互异工作流的"节点数与节点类型集合"同源断言**必红；
 *   - 文件名不按 id ⇒ `suggestedFilename()` 断言红（`<id>` 取自行上 `data-workflow-id`）。
 *
 * 三断言（真机形态）：
 *   点得到   —— 侧栏「流程库」→ 行（`data-workflow-id`）上的导出锚可见可点
 *   请求对   —— 真有 download：`suggestedFilename()`＝`<id>.json`；落盘文件可 `JSON.parse`
 *   结果可见 —— 导出体＝**提交格式**（顶层以节点 id 为键、值带 `class_type`）；
 *                `class_type` 条数＝列表响应的 `node_count`、集合＝`node_types`（同源一致）
 *
 * ★ 两条独立下载触发（e1 2026-10-17 交底）：前端 `<a download>` 与后端
 *   `Content-Disposition: attachment` **各自都能触发下载**——单删一处杀不掉 download 事件。
 *   所以牙要打"响应"（abort／换体），不能只打一处触发器。
 *
 * 覆盖面：导出真链（两条互异工作流；成功档）。
 * 不覆盖面：404（不存在的 id）；目录里坏文件导致 500；非 ASCII id 的 RFC 5987 文件名（库面无此 id）。
 * 依据：《记录-20-auto 对照表》v1；`comfyui_workflows.py` 的 `export_workflow_route` docstring
 *   （200／`application/json`／`attachment; filename="<id>.json"`／体＝盘上原始字节）。
 * 有牙：已演练——**两把中刀单跑（测试侧，不碰生产文件）**：
 *   刀A（**中刀·改落盘工件**：下载后把文件覆盖成 `{1:{class_type:"WRONG_TYPE"}}`）⇒ 🔴，
 *    逐字 `Expected: 27` / `Received: 1`（同源断言读的是**落盘字节**）；
 *   刀B（**中刀·杀下载事件**：去 `download` 属性＋把锚改到内联 JSON）⇒ 🔴，
 *    逐字 `TimeoutError: page.waitForEvent: Timeout 5000ms exceeded while waiting for event "download"`。
 *   ★ **负结果（机制事实，记此防后人重踩）**：**下载型导航请求不过 `page.route`**——
 *    探针实测 `routeFired: 0`（连 `page.request` 事件都不露面），`route.fulfill` 被无视、
 *    浏览器仍下真文件（探针 probe5.cjs，本机取证，不入本仓）。⇒ **下载类哨兵的牙只能打
 *    "落盘工件"或"DOM 触发器"，不能打 `page.route`。**
 *   收刀复绿：`1 passed`《真机W02-收刀复绿-终版.txt》。
 * 环境口径：真栈 `STARDUST_DATA_DIR=%TEMP%/2c-e2e/data-a11y`；库清单随环境变——**至少要有两条
 *   节点类型集合不同的工作流**，否则本件按"库面不足"红（环境变更，非产品缺陷）。
 */
test("层2 · W-02 导出：download 真发生、文件与列表响应同源一致", async ({ page }) => {
  await bootWorkspace(page);
  await page.locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]').click();
  await page.locator('[data-testid="comfyui-library-card"]').first().waitFor();

  // 列表响应＝判据源（服务端就是从同一份文件算出的 node_count／node_types）。
  const listResponse = await page.request.get("/canvas-api/api/comfyui/workflows");
  expect(listResponse.status()).toBe(200);
  const { workflows } = (await listResponse.json()) as {
    workflows: Array<{ id: string; node_count: number; node_types: string[] }>;
  };

  // 选**两条节点类型集合不同**的工作流：导出体若写死成同一条，另一条必红。
  const first = workflows[0];
  const second = workflows.find(
    (workflow) =>
      workflow.id !== first?.id &&
      workflow.node_types.slice().sort().join("|") !== first?.node_types.slice().sort().join("|"),
  );
  expect(first).toBeDefined();
  expect(second).toBeDefined();
  const cases = [first!, second!];

  for (const entry of cases) {
    // ★ id 从行上取（输入推期望），不是常量表。
    const row = page.locator(
      `[data-testid="comfyui-library-card"][data-workflow-id="${entry.id}"]`,
    );
    await expect(row).toBeVisible();
    await page.locator(`[data-testid="comfyui-library-more-${entry.id}"]`).click();
    const anchor = page.locator(`[data-testid="comfyui-library-export-${entry.id}"]`);
    await expect(anchor).toBeVisible();
    const href = await anchor.getAttribute("href");
    expect(href ?? "").toContain(`/api/comfyui/workflows/${entry.id}/export`);

    // 结果可见（真下载）：浏览器 download 事件＋落盘文件。
    const downloadPromise = page.waitForEvent("download");
    await anchor.click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toBe(`${entry.id}.json`);

    const downloadPath = await download.path();
    expect(downloadPath).not.toBeNull();
    const raw = fs.readFileSync(downloadPath as string, "utf8");
    // 导出体＝**提交格式**（顶层以节点 id 为键、值带 `class_type`；首跑实测纠正过"nodes[]"的误猜）。
    const parsed = JSON.parse(raw) as Record<string, { class_type?: string }>;
    const classTypes = Object.values(parsed).map((node) => node.class_type ?? "");
    expect(classTypes.length).toBe(entry.node_count);
    expect(new Set(classTypes)).toEqual(new Set(entry.node_types));
  }
});
