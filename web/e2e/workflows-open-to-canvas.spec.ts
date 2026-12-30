import { test, expect } from "@playwright/test";
import fs from "node:fs";
import { CANVAS_JSON, bootWorkspace } from "./helpers/realKit";

/**
 * 层：**真 UI 打真网关**（真 UI 点「使用」→ 真网关的 `POST .../open` → 画布上屏）。
 * ★ **不用 `page.request` 代打动作**；**不 mock `comfyuiLibraryApi`**（一 mock 就变成两半）。
 *
 * ## 本条守的是拼接面 #10「工作流 open/use → 画布上屏」这一根线
 *
 * 三断言（真机形态，按执行顺序）：
 *   ① 点得到   —— 侧栏「流程库」→ 工作流行（`data-workflow-id`）上的「使用」钮
 *                可见、可点、文案是「使用」；
 *   ② 请求对   —— `waitForResponse` 捕**本次这一条** `POST /api/comfyui/workflows/<id>/open`
 *                （身份＝行上取到的 workflow id，不只匹配 URL 前缀）；
 *                断言 200、请求体 `target/open_editor`、回执 `{status:"opened",
 *                workflow_id:<id>, node_id:<uuid>}` 且键集就是这三格；
 *                另外断言 UI 消费了回执（`comfyui-library-notice` 出现「已添加到画布」）；
 *   ③ 结果可见 —— 切回「工作台」页（见下「为什么要切页」），画布出现
 *                `[data-testid="rf__node-<node_id>"]` 卡；
 *                且**盘上** `canvas.json`（`CANVAS_JSON` 实读）里确有该 `node_id`，
 *                `type === "file"`、`data.pluginId === "comfyui"`、
 *                `data.currentWorkflowId === <id>`、`data.currentWorkflowName` 非空。
 *
 * ## 为什么要切回「工作台」页（不是可选动作）
 *
 * `shell/ShellContent.tsx` 只渲染**当前页**：人在「流程库」页时 `<CanvasView>` 是**卸载**的。
 * 点「使用」成功后，`ComfyUiLibraryPanel.tsx` 的 `handleOpen` 派 `CANVAS_RELOAD_EVENT_NAME`，
 * `App.tsx` 的收听块把 `reloadKey` +1；随后切回工作台时 `WorkspacePage` 重新渲染
 * `<CanvasView key={reloadKey}>`，画布**挂载即从网关重读**（`CanvasView.tsx` 的
 * `useCanvasDocument(...).load()`），新节点靠这一次重读上屏。
 * 点侧栏 `[data-testid="shell-sidebar"] [data-shell-page-id="workspace"]` 就是这一跳。
 *
 * ## 覆盖面 / 不覆盖面
 *
 * 覆盖面：#10 这一根线（UI 点「使用」→ 真 POST /open → 网关造节点并落盘 → 切回工作台后画布出卡）。
 * 不覆盖面：
 *   - 导入（`workflows-import-roundtrip.spec.ts` 已守）、导出（`workflows-export.spec.ts` 已守）、
 *     预检、删除、Agent 开关、编辑（各有桩层/单测）；
 *   - **失败档**：`workflow_not_found`（200 带 status）、绑定失败回滚、400 形状校验
 *     （`tests/server/test_comfyui_binding_routes.py` 已覆盖后端；本条只走成功档）；
 *   - **`CANVAS_RELOAD_EVENT_NAME` 在「画布已挂载时」的即时重载**：本壳的库面板只住在流程库页，
 *     人点「使用」时画布已卸载，切回是**重新挂载重读** ⇒ 本条咬的是
 *     「网关真写了 ＋ 画布真从盘上读出来」，**不是事件派发那一跳**（事件派发由
 *     `ComfyUiLibraryPanel.test.tsx` 的组件测试守）。
 *   - 两个真窗口同时写（`canvas-multi-window.spec.ts` 头注明说不覆盖，本件不重复）。
 *
 * ## 依据（源码文件 ＋ 符号名）
 *
 * - `web/src/comfyui/ComfyUiLibraryPanel.tsx`：`handleOpen`（`client.openWorkflow(row.id)`；
 *   `result.status === "opened"` ⇒ 置 `COMFYUI_LIBRARY_OPENED_NOTICE` 并派
 *   `CANVAS_RELOAD_EVENT_NAME`）；行锚 `data-testid="comfyui-library-card"` ＋
 *   `data-workflow-id={row.id}`；「使用」钮 `data-testid={`comfyui-library-use-${row.id}`}`
 *   （文案常量 `COMFYUI_LIBRARY_USE_LABEL`）；回话锚 `data-testid="comfyui-library-notice"`。
 * - `web/src/comfyui/comfyuiLibraryApi.ts`：`openWorkflow` —— `POST`
 *   `comfyuiWorkflowOpenPath(id)`（即 `/api/comfyui/workflows/<id>/open`），体
 *   `{target:"new", open_editor:false}`（缺省无 `position`）。
 * - `web/src/comfyui/comfyuiLibraryConstants.ts`：`COMFYUI_LIBRARY_USE_LABEL = "使用"`、
 *   `COMFYUI_LIBRARY_OPENED_NOTICE = "已添加到画布"`、`ComfyUiOpenResult`、
 *   `CANVAS_RELOAD_EVENT_NAME = "flowforge:canvas-reload"`。
 * - `web/src/shell/pages/WorkflowsPage.tsx`：左栏＝`<ComfyUiLibraryPanel client={clients.library}>`；
 *   生产 client 由 `resolveGatewayBaseUrl()` 自建（缺省 `/canvas-api`，见
 *   `web/src/canvas/constants.ts` 的 `GATEWAY_PROXY_PATH`）。
 * - `web/src/shell/ShellContent.tsx` / `WorkspacePage.tsx`：只有当前页被渲染；切页会卸载/重挂载画布。
 * - `web/src/App.tsx`：收听 `CANVAS_RELOAD_EVENT_NAME` ⇒ `setReloadKey`；
 *   `<CanvasView key={reloadKey}>`。
 * - `src/server/routers/comfyui_workflows.py`：`open_workflow_route`（`WORKFLOW_OPEN_PATH`）
 *   —— 200 恒 `BINDING_SUCCESS_STATUS_CODE`；`opened` 档回 `{status, workflow_id, node_id}`
 *   （`OPEN_STATUS_OPENED`、`KEY_STATUS`、`KEY_WORKFLOW_ID`）；节点落盘键
 *   `KEY_PLUGIN_ID = "pluginId"`、`KEY_CURRENT_WORKFLOW_ID = "currentWorkflowId"`、
 *   `KEY_CURRENT_WORKFLOW_NAME = "currentWorkflowName"`、`NODE_FIELD_FILE_TYPE = "file"`。
 * - `tests/server/test_comfyui_binding_routes.py`：`test_打开_正路_节点造出来_绑定也落盘`
 *   —— 200；`list(body) == ["status","workflow_id","node_id"]`；盘上节点
 *   `type === "file"`、`data.pluginId === "comfyui"`、`data.currentWorkflowId === "w"`、
 *   `data.currentWorkflowName === "标题"`。
 * - `web/e2e/helpers/realKit.ts`：`bootWorkspace`、`CANVAS_JSON`。
 * - `web/playwright.config.ts`：`baseURL = process.env.E2E_BASE_URL ?? "http://localhost:5173"`；
 *   `workers: 1`；`testIdAttribute` 指 `data-action-ui-id`（本件用显式
 *   `[data-testid="…"]` 属性选择器，不受它影响）。
 * - React Flow 节点外壳：`node_modules/@xyflow/react/dist/esm/index.js` 的 NodeWrapper
 *   写 `data-testid: \`rf__node-${id}\``（画布卡的定位锚即它）。
 *
 * ## 前置（条件没造出来就是硬红，不许静默跳过）
 *
 * 工作流库（网关进程 CWD 下的 `comfyui-workflows/`；验证树 CWD 是
 * `canvas-verify/<repo>`，2026-10-17 静态清点 **9 份工作流 JSON**）里
 * 必须**至少有一条**可打开的工作流。没有 ⇒ 失败原句写
 * 「前置未满足：工作区没有可打开的工作流（条件未造出）」。
 * ★ 本条不新建工作流（建工作流属导入那条线）；也**不清理**它造出的画布节点：
 *   画布确有 UI 删除口（`CanvasView.tsx` 的 `deleteKeyCode={["Backspace","Delete"]}` →
 *   `useCanvasDocument.ts` 的 `onNodesDelete` 记账 → 落盘带 `deletionIntent`），但那是
 *   **另一条拼缝**（删除/保存队列），本条不做，避免把 #10 的判定掺进第二条链。
 *   ⇒ 本件会在工作区留下一个 `uuid` 节点（与 `canvas-text-card.spec.ts` 留文本卡同口径）。
 *
 * ## 环境口径（★ 两个值必须同源）
 *
 * 验证树：
 *   - 网关：CWD＝`<verify>/<repo>`，`PYTHONPATH=src`，
 *     `main(Path(r'<工作区>\canvas.json'), port=8822)`；
 *   - vite：CWD＝`<verify>/<repo>/web`，端口 **5174**，
 *     `CANVAS_GATEWAY_URL=http://127.0.0.1:8822`；
 *   - Playwright：`E2E_BASE_URL=http://localhost:5174`；
 *   - `E2E_CANVAS_JSON=<工作区>\canvas.json` —— **必须与网关 `main(Path(...))` 的参数逐字同值**。
 * ★ `E2E_CANVAS_JSON` 只决定「测试读哪一份 canvas.json」；「网关写哪一份」由网关自己的
 *   工作区参数决定。两者不配成同一处 ⇒ 测试读到的是没变化的旧盘——**那不是失败，是两个世界**
 *   （`realKit.ts` 的 `CANVAS_JSON` 常量注释里已有同一条实证）。
 * ★ 开发树同形换端口：网关 8821 / vite 5173 / 工作区 `%TEMP%/2c-e2e/ws-a11y/canvas.json`；
 *   本件按验证树口径（8822/5174）写。
 *
 * ## 刀（只写预测，未跑；级别照 e1 四分法：弱/中/强/变形）
 *
 * - 刀A（对应 ①，**中刀·生产件侧**）：验证树副本把 `ComfyUiLibraryPanel.tsx` 里「使用」钮的
 *   `data-testid={`comfyui-library-use-${row.id}`}` 改成 `...-openX-...`。
 *   行还在、前置照过 ⇒ 红在 `await expect(openButton).toBeVisible()`，原句形状：
 *   `Error: expect(locator).toBeVisible: Timeout 10000ms exceeded. Call log: - locator resolved
 *   to 0 elements - expect.toBeVisible …`。级别：中（证明 ① 锚的是真按钮，不是行/别的钮）。
 *   弱刀对照（测试侧）：把行定位器改成不存在的 `data-workflow-id` ⇒ 红在 `expect(row).toBeVisible`，
 *   `locator resolved to 0 elements`；级别：弱（只证期望值）。
 * - 刀B（对应 ②，**强刀·替身侧，只在刀的运行时副本里**）：给 `POST .../open` 挂
 *   `page.route`，仍然回 **200** 但把回体换成
 *   `{status:"failed", workflow_id:<id>, node_id:<uuid>, error:"…"}`。
 *   红在 `expect(receipt.status).toBe("opened")`，原句形状：
 *   `Expected: "opened" / Received: "failed"`。级别：强（**200 但回执坏**正是本条要咬的：
 *   只断状态码会绿，断承重键才红）。
 *   弱刀对照（测试侧）：把期望状态码改成 201 ⇒ 红在 `expect(openResponse.status()).toBe(201)`，
 *   `Expected: 201 / Received: 200`；级别：弱。
 * - 刀C（对应 ③ 的**上屏**，**强刀·生产件侧**）：验证树副本把 `open_workflow_route` 改成
 *   「回 `opened` ＋ 随机 `node_id`，但跳过 `replace_canvas` / `patch_node_data`」。
 *   ② 与回话照过；切回工作台后卡等不到 ⇒ 红在
 *   `await expect(card).toBeVisible({ timeout: 20_000 })`，原句形状：
 *   `Error: expect(locator).toBeVisible: Timeout 20000ms exceeded. Call log: - locator resolved
 *   to 0 elements - expect.toBeVisible …`。级别：强（证明 ③ 不是把回执回声一遍，
 *   而是要求节点真存在、真渲染）。
 * - 刀D（对应 ③ 的**盘上**，**中刀·环境侧**）：把 `E2E_CANVAS_JSON` 指向另一份旧工作区的
 *   `canvas.json`（网关仍写当前工作区）。卡可能绿，但盘断言红在
 *   `expect.poll(...)`，原句形状带本条写的 message：
 *   `盘上 canvas.json（<path>）里没有本次节点 <node_id>；先核 E2E_CANVAS_JSON 与网关工作区是否同值（两个世界）`
 *   ＋ `Timed out 10000ms`。级别：中（证明盘断言真读运行中那座栈的盘，不是格式检查）。
 *   弱刀对照（测试侧）：把期望 `currentWorkflowId` 改成 `<id>-x` ⇒ 红在
 *   `expect(...currentWorkflowId).toBe(...)`，`Expected: "<id>-x" / Received: "<id>"`；级别：弱。
 * - 前置刀（对应前置，**中刀·环境侧**）：把 `comfyui-workflows/` 全部 JSON 移走（或把网关 CWD
 *   指到空库）⇒ 红在 `rows.first()` 的等待，异常原句就是本条抛的
 *   `前置未满足：工作区没有可打开的工作流（条件未造出）`。级别：中。
 * - ★ **负预测（机制事实，记此防后人误判「有牙」）**：删掉 `App.tsx` 里
 *   `CANVAS_RELOAD_EVENT_NAME` 的收听块，本条 ③ **仍会绿**——因为切回工作台时
 *   `CanvasView` 本来就会重新挂载并从网关重读；本条咬的是「open 真落盘 ＋ 画布真读到」，
 *   **不是事件派发**。要咬事件派发需另立一条（前提是将来有「画布保持挂载」的使用入口）。
 *
 * ## 跑法（主控执行；本件只写不跑）
 *
 * 起栈（Git Bash 形态，CWD 逐字）：
 *   ```
 *   cd <verify>/<repo>
 *   PYTHONPATH=src STARDUST_DATA_DIR=<data-root> python -c "from pathlib import Path; from server.entry import main; main(Path(r'<workspace>/canvas.json'), port=8822)"
 *   ```
 *   ```
 *   cd <verify>/<repo>/web
 *   CANVAS_GATEWAY_URL=http://127.0.0.1:8822 npm run dev -- --port 5174
 *   ```
 *   （`npm run dev` 就是 `vite`；`npx vite --port 5174` 等价。）
 * 跑：
 *   ```
 *   cd <tree>/<repo>/web
 *   E2E_BASE_URL=http://localhost:5174 E2E_CANVAS_JSON=<workspace>/canvas.json \
 *     npx playwright test e2e/workflows-open-to-canvas.spec.ts
 *   ```
 * ★ 失败时把本树 `<repo>/web/test-results/` 整目录拷到
 *   `E:/H3云端卡备份/测试产物-20261017/`（**每一刀一拷，不是整轮拷一次**）。
 *
 * ★ 本件**尚未运行**（只写不跑，等主控串行起栈）——未跑就是未跑。
 */
test.setTimeout(120_000);

const WORKFLOWS_PAGE_ID = "workflows";
const WORKSPACE_PAGE_ID = "workspace";
const LIBRARY_ROW_SELECTOR = '[data-testid="comfyui-library-card"]';
const OPEN_BUTTON_SELECTOR = '[data-testid^="comfyui-library-use-"]';
const OPENED_NOTICE_TEST_ID = '[data-testid="comfyui-library-notice"]';
/** `ComfyUiLibraryPanel.tsx` 的「使用」钮文案（常量 `COMFYUI_LIBRARY_USE_LABEL`）。 */
const USE_BUTTON_LABEL = "使用";
/** `comfyuiLibraryConstants.ts` 的 `COMFYUI_LIBRARY_OPENED_NOTICE`（逐字）。 */
const OPENED_NOTICE_LABEL = "已添加到画布";
/** 条件未造出来时的硬红原句（不许静默跳过）。 */
const PRECONDITION_MISSING_MESSAGE =
  "前置未满足：工作区没有可打开的工作流（条件未造出）";
const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** 盘上 canvas.json 里的一个节点（只声明本条要读的格子）。 */
interface CanvasNodeOnDisk {
  id?: string;
  type?: string;
  data?: Record<string, unknown>;
}

/** 按 node id 从 `CANVAS_JSON` 那份盘上读节点；读不到/读不动返回 null（由调用方判红）。 */
function readCanvasNodeOnDisk(nodeId: string): CanvasNodeOnDisk | null {
  let raw: string;
  try {
    raw = fs.readFileSync(CANVAS_JSON, "utf8");
  } catch {
    // 读不到盘（路径配错/工作区还没写出来）：按"节点不在"处理，由 poll 的 message 指路。
    return null;
  }
  let document: { nodes?: CanvasNodeOnDisk[] };
  try {
    document = JSON.parse(raw) as { nodes?: CanvasNodeOnDisk[] };
  } catch {
    // 落盘写到一半读到半截 JSON 是瞬态（durable_write 的原子替换窗口外可能撞上重读）。
    return null;
  }
  const nodes = document.nodes ?? [];
  return nodes.find((node) => node.id === nodeId) ?? null;
}

test("层2 · #10 工作流 open/use：点「使用」⇒ 真 POST /open ⇒ 画布出卡＋盘上有节点", async ({
  page,
}) => {
  await bootWorkspace(page);

  // ── ① 点得到：流程库页 → 行 → 「使用」钮 ───────────────────────────────
  await page
    .locator(`[data-testid="shell-sidebar"] [data-shell-page-id="${WORKFLOWS_PAGE_ID}"]`)
    .click();

  const rows = page.locator(LIBRARY_ROW_SELECTOR);
  try {
    await expect(rows.first()).toBeVisible({ timeout: 20_000 });
  } catch {
    throw new Error(PRECONDITION_MISSING_MESSAGE);
  }
  const rowCount = await rows.count();
  if (rowCount === 0) {
    throw new Error(PRECONDITION_MISSING_MESSAGE);
  }

  const row = rows.first();
  const workflowId = (await row.getAttribute("data-workflow-id")) ?? "";
  expect(workflowId).not.toBe("");

  const openButton = row.locator(OPEN_BUTTON_SELECTOR);
  await expect(openButton).toBeVisible();
  await expect(openButton).toBeEnabled();
  await expect(openButton).toHaveText(USE_BUTTON_LABEL);

  // ── ② 请求对：本次 workflow id 的 open 那一条 ───────────────────────────
  // ★ 身份＝行上取到的 id（不是只匹配 URL 前缀）：同 URL 前缀下别的 workflow 请求不算数。
  const openApiPath = `/api/comfyui/workflows/${encodeURIComponent(workflowId)}/open`;
  const openResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      // 用 pathname 收尾匹配（不吃 query；也不会把 `/open/extra` 当成这条）。
      new URL(response.url()).pathname.endsWith(openApiPath),
    { timeout: 20_000 },
  );
  await openButton.click();
  const openResponse = await openResponsePromise;

  expect(openResponse.status()).toBe(200);
  const requestBody = openResponse.request().postDataJSON() as {
    target?: string;
    open_editor?: boolean;
  } | null;
  // 两格是客户端 `openWorkflow` 的固定请求体（服务端只校验形状，不消费效果）。
  expect(requestBody).toMatchObject({ target: "new", open_editor: false });

  const receipt = (await openResponse.json()) as {
    status?: string;
    workflow_id?: string;
    node_id?: string;
  };
  expect(receipt.status).toBe("opened");
  expect(receipt.workflow_id).toBe(workflowId);
  const nodeId = receipt.node_id ?? "";
  expect(nodeId).toMatch(UUID_PATTERN);
  // 回执的承重键就是这三格（后端 `test_打开_正路_节点造出来_绑定也落盘` 钉了逐字键序）。
  expect(Object.keys(receipt).sort()).toEqual(["node_id", "status", "workflow_id"]);

  // UI 真消费了回执（不是只有 HTTP 200）：opened 分支才设置这句 notice。
  await expect(page.locator(OPENED_NOTICE_TEST_ID)).toHaveText(OPENED_NOTICE_LABEL);

  // ── ③ 结果可见：切回工作台 → 画布出卡；盘上确有该节点 ───────────────────
  // ★ 切页是必需动作：流程库页上 `<CanvasView>` 已卸载；切回来时按 reloadKey 重新挂载并重读。
  await page
    .locator(`[data-testid="shell-sidebar"] [data-shell-page-id="${WORKSPACE_PAGE_ID}"]`)
    .click();

  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible({ timeout: 20_000 });

  let nodeOnDisk: CanvasNodeOnDisk | null = null;
  await expect
    .poll(
      () => {
        nodeOnDisk = readCanvasNodeOnDisk(nodeId);
        return nodeOnDisk !== null;
      },
      {
        timeout: 10_000,
        message:
          `盘上 canvas.json（${CANVAS_JSON}）里没有本次节点 ${nodeId}；` +
          "先核 E2E_CANVAS_JSON 与网关工作区是否同值（两个世界）",
      },
    )
    .toBe(true);

  const diskNode = nodeOnDisk as CanvasNodeOnDisk | null;
  expect(diskNode).not.toBeNull();
  expect(diskNode?.type).toBe("file");
  expect(diskNode?.data?.pluginId).toBe("comfyui");
  expect(diskNode?.data?.currentWorkflowId).toBe(workflowId);
  const boundWorkflowName = diskNode?.data?.currentWorkflowName;
  expect(typeof boundWorkflowName).toBe("string");
  expect((boundWorkflowName as string).trim()).not.toBe("");

  // eslint-disable-next-line no-console
  console.log(
    `[workflows-open-to-canvas] workflowId=${workflowId} nodeId=${nodeId} ` +
      `canvasJson=${CANVAS_JSON} rowCount=${rowCount}`,
  );
});
