/**
 * 哨兵 · C-02 新建表格卡 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B C-02「新建表格卡」→ 期望「表格卡出现在双击处，卡面能读到行列」。
 * 路线（从入口走）：**双击画布空白 → 菜单「表格」→ 表格卡上屏（卡头标题＋卡体列/行）**。
 *
 * 链路（读源登记，`CanvasView.tsx` 的 `handleCreateTableNode`）：
 *   ⒈ `position` 取整（同 C-01：后端 `_is_js_integer` 闸，screenToFlowPosition 出浮点）；
 *   ⒉ `writeTableNode({position})`＝`POST /api/canvas/table-node`（201；**本仓一处登记取舍**：
 *      菜单建表走这条接口路径，`.htable` 导入也走同一条，见
 *      `AddNodeMenu.tsx` 文件内注释与 `nodeOpsApi.ts` 契约表）；
 *   ⒊ `controller.load({history:"commit"})`——重读画布让卡上屏（+ 记撤销条目）；
 *   ⒋ 卡体**自拉正文**：`GET /api/files/content?path=<data.tablePath>`
 *      （`TableNode.tsx` 的 `createFilesClient().readContent`，回体 `{content}`）。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 双击出菜单（`canvas.add-node-menu`）且「表格」项（`canvas.menu-add-table`）在位
 *   ② 请求对   —— `writeTableNode` 入参**只带 `position`**（DTO 白名单；菜单不带 title/rows），
 *                 且坐标为**整数对**（取整闸）
 *   ③ 结果可见 —— 重读后 `rf__node-tb1` 上屏；卡头标题＝服务端 `data.title`；卡体列标题与
 *                 行值来自 mock 的 `.htable`（且正文请求路径逐字带 `data.tablePath`）
 *
 * 覆盖面：建表格卡主链（成功档）＋"卡体自拉正文"那一跳（请求路径与回体形状）。
 * 不覆盖面：失败档（写卡失败；正文读不出时卡面走 `role=alert`——本行不钉）；
 *   真布局／双击落点几何（jsdom 不做布局，归真机层）；全屏表格编辑器（本仓未做，
 *   `TableNode.tsx` 头注登记表在案）。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`AddNodeMenu.tsx` 的 `MENU_ADD_TABLE_UI_ID`；
 *   `CanvasView.tsx` 的 `handleCreateTableNode`；`TableNode.tsx` 的 `tableNodeDataOf` /
 *   `parseTableDocument`；`nodeOpsApi.ts` 的 `WriteTableNodeRequest`。
 * 有牙：已演练——**三刀单跑（桩侧，不碰生产文件）**：
 *   刀1（建回执后不 setCanvas）⇒ **it1🔴／it2🟢**（上屏断言咬"重读到新卡"）；
 *   刀2（正文回坏文档 `{}`）⇒ **it1🔴／it2🟢**，失败逐字＝`expected '▦预算表表格内容读不出来
 *   （不是合法的 .htable）' to contain '房租'`（列/行断言咬正文真值，不是只看卡壳）；
 *   刀3（整数期望反转）⇒ **it2🔴／it1🟢**（`expected true to be false`＝取整闸读真值）。
 *   ⇒ **每刀只红它打的那条**；收刀复绿 2/2。证据＝E 盘《桩层C02-对照-只刀1.txt》
 *   《…只刀2.txt》《…只刀3.txt》《桩层C02-收刀复绿-终版.txt》。
 *   ①「点得到」未单独下刀：入口缺项时 `byAnchor` 直接抛错（`锚不存在…`）⇒ 两测同时红，
 *   属结构性兜底，如实登记为"未单独演练"。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, waitFor } from "@testing-library/react";
import { installLayoutShim } from "@/canvas/canvasTestkit";
import type { WriteTableNodeRequest, WriteTableNodeResult } from "@/nodes/nodeOpsApi";
import type { CanvasFile } from "@/types/canvas";
import {
  canvasWithGroup,
  makeCanvasClient,
  makeNodeOpsClient,
  renderCanvasView,
} from "../helpers/canvasHarness";
import { byAnchor } from "../helpers/anchors";
import { installMockBackend, type MockBackend } from "../helpers/stubEnv";

const TABLE_NODE_ID = "tb1";
const TABLE_PATH = ".stardust/tables/tb1.htable";
const TABLE_TITLE = "预算表";

/** mock 正文（`.htable` 形状：`{version, columns[], rows[]}`——`table_node.py` 的
 *  `create_empty_document`；列按 `id` 取单元格，`cellTextOf` 同款）。 */
const TABLE_DOCUMENT_JSON = JSON.stringify({
  version: 1,
  columns: [
    { id: "c1", title: "项目" },
    { id: "c2", title: "金额" },
  ],
  rows: [{ cells: { c1: "房租", c2: "3000" } }],
});

beforeEach(() => {
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** 建后盘上那份：多一张表格卡 tb1（"服务端建完"的物证；同 C-01 的 setCanvas 手法）。 */
function canvasWithNewTableNode(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: TABLE_NODE_ID,
        type: "table",
        positions: { workflow: { x: 200, y: 150 } },
        data: { tablePath: TABLE_PATH, title: TABLE_TITLE },
      },
    ],
    edges: [],
  };
}

function boot(): {
  container: HTMLElement;
  written: WriteTableNodeRequest[];
  backend: MockBackend;
  client: ReturnType<typeof makeCanvasClient>;
} {
  const client = makeCanvasClient(canvasWithGroup());
  const backend = installMockBackend([
    { method: "GET", path: "/api/files/content", respond: { content: TABLE_DOCUMENT_JSON } },
  ]);
  const written: WriteTableNodeRequest[] = [];
  const writeTableNode = vi.fn(
    async (request: WriteTableNodeRequest): Promise<WriteTableNodeResult> => {
      written.push(request);
      // "服务端建完"：换掉盘上那份 ⇒ 建后重读能看到新卡（照 C-01／conflict 测试手法）。
      client.setCanvas(canvasWithNewTableNode());
      return {
        nodeId: TABLE_NODE_ID,
        tablePath: TABLE_PATH,
        columnCount: 2,
        rowCount: 1,
        created: true,
      };
    },
  );
  const { container } = renderCanvasView(client, undefined, {
    nodeOpsClient: makeNodeOpsClient({ writeTableNode }),
  });
  return { container, written, backend, client };
}

/** 双击画布空白 → 开菜单（坐标带小数——与 C-01 同款，顺带覆盖取整闸的输入面）。 */
function openMenu(container: HTMLElement): void {
  fireEvent.dblClick(container.querySelector(".react-flow__pane") as HTMLElement, {
    clientX: 200.4,
    clientY: 150.6,
  });
}

async function clickTableEntry(container: HTMLElement): Promise<void> {
  openMenu(container);
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="canvas.add-node-menu"]')).not.toBeNull(),
  );
  fireEvent.click(byAnchor("canvas.menu-add-table"));
}

describe("哨兵 C-02 · 新建表格卡", () => {
  it("①③ 双击 → 菜单「表格」⇒ 表格卡上屏（卡头标题＋卡体列/行可见）", async () => {
    const { container, backend } = boot();
    await clickTableEntry(container);

    // ③ 上屏：重读后新卡出现在画布上（React Flow 节点锚）。
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-tb1"]')).not.toBeNull(),
    );

    const card = container.querySelector('[data-testid="canvas-table-node"]') as HTMLElement;
    expect(card).not.toBeNull();
    // 卡头＝服务端 data.title（不是缺省"未命名表格"）。
    expect(card.textContent).toContain(TABLE_TITLE);
    // 卡体＝自拉的 .htable：列标题与行值都上屏（异步⇒等）。
    await waitFor(() => expect(card.textContent).toContain("房租"));
    expect(card.textContent).toContain("项目");
    expect(card.textContent).toContain("金额");
    expect(card.textContent).toContain("3000");

    // ③ 的成因那一跳：正文请求路径逐字带 data.tablePath（encodeURIComponent 形态）。
    const contentCalls = backend.callsTo("/api/files/content");
    expect(contentCalls.length).toBeGreaterThan(0);
    expect(contentCalls[0]?.method).toBe("GET");
    expect(contentCalls[0]?.url).toContain(encodeURIComponent(TABLE_PATH));
  });

  it("② 请求对：writeTableNode 只带 position（DTO 白名单）且坐标取整", async () => {
    const { container, written } = boot();
    await clickTableEntry(container);

    await waitFor(() => expect(written.length).toBe(1));
    const request = written[0];
    if (request === undefined) throw new Error("writeTableNode 未收到请求");
    // 白名单：菜单这一支**只给 position**（title/columns/rows 都不该凭空冒出）。
    expect(Object.keys(request)).toEqual(["position"]);
    expect(Number.isInteger(request.position?.x)).toBe(true);
    expect(Number.isInteger(request.position?.y)).toBe(true);
  });
});
