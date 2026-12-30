/** ★ P-321 / P-329（2026-11-04）：**外部只改 `.htable`/`.md` ⇒ 客户端要真的落地那一版**。
 *
 * ## 为什么要这一组（回源后的断点）
 *
 * 服务端 P-323/P-330 已经把 `data.tableRevision` 送进 `GET /api/canvas`
 * （`Canvas.get_canvas` 的 `attach_table_revisions`），`TableNode.tsx` 的重读
 * effect 也正等这一格变（P-321 的冲突防线挂在它上面）。P-329 的文本 `.md` 是同一形状：
 * `data.textRevision` 由 `attach_text_revisions` 贴回、`TextNode.tsx` 的重读 effect 等它。
 * 但 `useCanvasDocument.ts` 的 `canvasStructureSignature` 只比「节点 id/type/assetId ＋
 * 边 id」——外部只改内容文件时节点/边一个没变 ⇒ 签名相同 ⇒ `return "unchanged"`，
 * `applyCanvasFile` 不跑 ⇒ `data.*Revision` 永远不前进 ⇒ 卡面重读与冲突提示都不可能发生。
 *
 * 本文件钉的格（e1 的 A 批计划 ＋ P-329 客户端半段）：
 *
 * | 格 | 用例 | 今天（改前）为什么红 |
 * |---|---|---|
 * | ① 签名同、内容变 ⇒ 进 apply | `它是最后一道闸…` | 回 `"unchanged"`，节点数据不换 |
 * | ② revision 真前进（不是常量） | `两次外部改表…` | 两次都回 `"unchanged"` |
 * | ③ 本地脏 × 外部变 ⇒ 不静默覆盖 | 集成两例（脏＝冲突提示；干净＝正常套用） | revision 到不了卡面，冲突提示不出现 |
 * | ④ 文本 `.md` 同一条闸（P-329） | `只有 textRevision 前进…` | 签名只认表 ⇒ 回 `"unchanged"` |
 *
 * 第四条牙：**普通结构不变仍回 `"unchanged"`**（去重不许被本修法废掉）——放进②④的尾段。
 *
 * ## 真假边界
 *
 * - 表内容读写是模块级替身（`../files/filesApi`，与 `TableNode.test.tsx` 同一手法）；
 * - 画布文档走真 `useCanvasDocument`（真结构指纹、真 `applyCanvasFile`、真状态回灌）；
 * - `/ws` 不参与：本组直接调 `realignAfterServerChange()`——它就是收帧之后落地的那一跳
 *   （广播接线本身由 `useCanvasDocument.broadcast.test.tsx` 与真机双窗覆盖）。
 */

import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { useEffect } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const readContent = vi.fn<(path: string) => Promise<string>>();
const writeContent = vi.fn<
  (request: { path: string; content: string }) => Promise<{ ok: true; path: string }>
>();
vi.mock("../files/filesApi", () => ({
  createFilesClient: () => ({ readContent, writeContent }),
}));

import {
  useCanvasDocument,
  type CanvasDocumentClient,
  type CanvasDocumentController,
  type CanvasFlowNode,
} from "./useCanvasDocument";
import { TableNode } from "../nodes/TableNode";
import type { CanvasFile, SaveResult } from "../types/canvas";

const TABLE_NODE_ID = "tbl-1";
const TABLE_PATH = ".stardust/tables/a.htable";
const TABLE_TITLE = "选品表";
const TEXT_NODE_ID = "txt-1";
const TEXT_PATH = "text/a.md";

/** 盘上第一版：一行「思考快与慢」。 */
const INITIAL_TABLE_DOC = JSON.stringify({
  version: 1,
  columns: [{ id: "c1", title: "书名", type: "text", visible: true }],
  rows: [{ cells: { c1: "思考快与慢" } }],
});

/** 外部改过之后盘上那份：同一个文件、内容换了。 */
const EXTERNAL_TABLE_DOC = JSON.stringify({
  version: 1,
  columns: [{ id: "c1", title: "书名", type: "text", visible: true }],
  rows: [{ cells: { c1: "盘上外部改动" } }],
});

/** 画布文档：节点、边、位置、尺寸都不动，只有 `data.tableRevision` 走。
 *
 * 这正是服务端 `attach_table_revisions` 送回来的形状：结构一格没变，
 * 变的是那一格瞬时 revision（`TRANSIENT_DATA_KEYS`，不落盘）。 */
function tableCanvas(options: { tableRevision?: number } = {}): CanvasFile {
  const data: Record<string, unknown> = { tablePath: TABLE_PATH, title: TABLE_TITLE };
  if (options.tableRevision !== undefined) data.tableRevision = options.tableRevision;
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: TABLE_NODE_ID,
        type: "table",
        positions: { workflow: { x: 0, y: 0 } },
        size: { width: 350, height: 200 },
        data,
      },
    ],
    edges: [],
  };
}

/** 文本卡画布：节点、边、位置全不动，只有 `data.textRevision` 走。
 *
 * 形状对应服务端 `text_node.attach_text_revisions` 的读面贴回（P-329）。 */
function textCanvas(options: { textRevision?: number } = {}): CanvasFile {
  const data: Record<string, unknown> = { name: "一篇文本", path: TEXT_PATH };
  if (options.textRevision !== undefined) data.textRevision = options.textRevision;
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: TEXT_NODE_ID,
        type: "text",
        positions: { workflow: { x: 0, y: 0 } },
        data,
      },
    ],
    edges: [],
  };
}

function makeClient(initial: CanvasFile): {
  client: CanvasDocumentClient;
  getCanvas: ReturnType<typeof vi.fn>;
  saveCanvas: ReturnType<typeof vi.fn>;
  setServerCanvas: (next: CanvasFile) => void;
} {
  let current = initial;
  const getCanvas = vi.fn(async (): Promise<CanvasFile> => structuredClone(current));
  const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
  return {
    client: { getCanvas, saveCanvas } as CanvasDocumentClient,
    getCanvas,
    saveCanvas,
    setServerCanvas: (next: CanvasFile): void => {
      current = next;
    },
  };
}

const harness: { controller: CanvasDocumentController | null } = { controller: null };

/** 纯 hook 宿主：只验证"拉 → 比 → 套"这一跳，不渲染任何节点组件。 */
function HookHarness({ client }: { client: CanvasDocumentClient }): null {
  const controller = useCanvasDocument({ client });
  useEffect(() => {
    harness.controller = controller;
  });
  return null;
}

/** 集成宿主：把 hook 回灌出来的节点**真的**交给 `TableNode` 渲染。
 *
 * 这一层是本组的关键——只测 hook 只能证明"套上了"，测不到
 * "revision 变化 ⇒ 卡面重读 ⇒ 冲突提示出现"这条链。 */
function TableIntegrationHarness({ client }: { client: CanvasDocumentClient }): React.ReactElement {
  const controller = useCanvasDocument({ client });
  useEffect(() => {
    harness.controller = controller;
  });
  const tableNode = controller.nodes.find((node) => node.id === TABLE_NODE_ID);
  return (
    <ReactFlowProvider>
      {tableNode ? (
        <TableNode
          {...({
            id: tableNode.id,
            data: tableNode.data,
            selected: true,
          } as unknown as NodeProps<CanvasFlowNode>)}
        />
      ) : null}
    </ReactFlowProvider>
  );
}

function current(): CanvasDocumentController {
  if (harness.controller === null) throw new Error("controller 还没挂上");
  return harness.controller;
}

async function mount(element: React.ReactElement): Promise<void> {
  harness.controller = null;
  render(element);
  await waitFor(() => expect(harness.controller).not.toBeNull());
  await act(async () => {
    await current().load();
  });
  await waitFor(() => expect(current().status).toBe("ready"));
}

async function flushAsync(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

/** 等真实防抖窗过去（集成用例证明"冲突期间不自动写盘"）。 */
async function waitPastDebounce(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 700));
  });
}

function tableNodeData(): Record<string, unknown> {
  const node = current().nodes.find((item) => item.id === TABLE_NODE_ID);
  if (node === undefined) throw new Error("画布上没有表格节点");
  return node.data;
}

function textNodeData(): Record<string, unknown> {
  const node = current().nodes.find((item) => item.id === TEXT_NODE_ID);
  if (node === undefined) throw new Error("画布上没有文本节点");
  return node.data;
}

beforeEach(() => {
  harness.controller = null;
  readContent.mockReset();
  writeContent.mockReset();
  writeContent.mockResolvedValue({ ok: true, path: TABLE_PATH });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("P-321 · 结构指纹必须看见表内容版本", () => {
  it("★ ① 节点/边结构相同、只有 data.tableRevision 前进 ⇒ 仍要进 applyCanvasFile", async () => {
    const fake = makeClient(tableCanvas());
    await mount(<HookHarness client={fake.client} />);
    const nodesBefore = current().nodes;
    expect(tableNodeData().tableRevision).toBeUndefined();

    fake.getCanvas.mockClear();
    // 服务端只改了 `.htable`：id/type/assetId/边都与手里这份相同，只有 revision 前进。
    fake.setServerCanvas(tableCanvas({ tableRevision: 2 }));

    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    });

    expect(fake.getCanvas).toHaveBeenCalledTimes(1);
    // `current()` 读的是最近一次渲染交出来的快照——套用后的 state 要等 React 回灌一次。
    await waitFor(() => expect(tableNodeData().tableRevision).toBe(2));
    // 节点数组被重造 ⇒ 证明真进了 `applyCanvasFile`（早退分支会保持同一引用）。
    expect(current().nodes).not.toBe(nodesBefore);
    expect(fake.saveCanvas).not.toHaveBeenCalled();
  });

  it("★ ② 两次外部改表 ⇒ revision 每次都前进；重复同一份 ⇒ 仍回 unchanged（去重不废）", async () => {
    const fake = makeClient(tableCanvas());
    await mount(<HookHarness client={fake.client} />);
    fake.getCanvas.mockClear();

    fake.setServerCanvas(tableCanvas({ tableRevision: 2 }));
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    });
    await waitFor(() => expect(tableNodeData().tableRevision).toBe(2));

    fake.setServerCanvas(tableCanvas({ tableRevision: 3 }));
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    });
    await waitFor(() => expect(tableNodeData().tableRevision).toBe(3));

    // 第四条牙：没有新变化的重复帧仍走早退——本修法没有把结构去重废掉。
    const settled = current().nodes;
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("unchanged");
    });
    expect(current().nodes).toBe(settled);
  });

  it("★ ④（文本 P-329）节点/边全同、只有 data.textRevision 前进 ⇒ 同样进 applyCanvasFile；缺席≠0", async () => {
    const fake = makeClient(textCanvas());
    await mount(<HookHarness client={fake.client} />);
    const nodesBefore = current().nodes;
    expect(textNodeData().textRevision).toBeUndefined();
    fake.getCanvas.mockClear();

    // 缺席 → 0：也必须算"变了"——版本判据不是真值判（缺席 ≠ 0）。
    fake.setServerCanvas(textCanvas({ textRevision: 0 }));
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    });
    await waitFor(() => expect(textNodeData().textRevision).toBe(0));

    // 0 → 2：文本正文版本真前进，同样要套上。
    fake.setServerCanvas(textCanvas({ textRevision: 2 }));
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    });
    await waitFor(() => expect(textNodeData().textRevision).toBe(2));
    expect(current().nodes).not.toBe(nodesBefore);
    expect(fake.saveCanvas).not.toHaveBeenCalled();

    // 去重：没有新变化的重复帧仍走早退。
    const settled = current().nodes;
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("unchanged");
    });
    expect(current().nodes).toBe(settled);
  });

  it("★ ③（画布脏）本地有未落盘改动 × 外部 revision 前进 ⇒ 不拉、不覆盖，本地值原样在", async () => {
    const fake = makeClient(tableCanvas());
    await mount(<HookHarness client={fake.client} />);
    fake.getCanvas.mockClear();

    // 真漏斗：`updateNodeData` ⇒ `scheduleSave`（防抖窗里）⇒ `hasUnsavedLocalChanges` 为真。
    let updated = false;
    await act(async () => {
      updated = current().updateNodeData(TABLE_NODE_ID, { title: "本地未落盘的标题" });
    });
    expect(updated).toBe(true);

    fake.setServerCanvas(tableCanvas({ tableRevision: 2 }));
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("skipped");
    });

    expect(fake.getCanvas).not.toHaveBeenCalled();
    await waitFor(() => expect(tableNodeData().title).toBe("本地未落盘的标题"));

    // 把防抖窗走完（这一发是本地保存，不是外部变动）——让测试结束时没有悬着的计时器。
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 150));
    });
  });
});

describe("P-321 · 集成：revision 到卡面之后，本地脏不许被静默覆盖", () => {
  it("★ 外部改表 + 编辑器里有未落盘改动 ⇒ 冲突提示上屏、本地值保留、不自动写盘", async () => {
    readContent.mockResolvedValueOnce(INITIAL_TABLE_DOC).mockResolvedValueOnce(EXTERNAL_TABLE_DOC);
    const fake = makeClient(tableCanvas());
    await mount(<TableIntegrationHarness client={fake.client} />);

    await waitFor(() => expect(screen.getByText("思考快与慢")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "全屏编辑" }));
    await flushAsync();

    await act(async () => {
      fireEvent.change(screen.getByLabelText("书名 第 1 行"), {
        target: { value: "本地改动" },
      });
    });

    fake.setServerCanvas(tableCanvas({ tableRevision: 2 }));
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    });
    await flushAsync();

    await waitFor(() =>
      expect(screen.getByTestId("canvas-table-editor-conflict")).toBeInTheDocument(),
    );
    // 本地那一笔还在；盘上那一份**没有**被静默套上。
    expect(screen.getByLabelText("书名 第 1 行")).toHaveValue("本地改动");
    expect(screen.queryByText("盘上外部改动")).toBeNull();

    // 冲突未决期间，防抖计时器到点也不许写盘。
    await waitPastDebounce();
    expect(writeContent).not.toHaveBeenCalled();
  });

  it("对照：外部改表 + 本地不脏 ⇒ 新内容正常上屏、不出冲突提示", async () => {
    readContent.mockResolvedValueOnce(INITIAL_TABLE_DOC).mockResolvedValueOnce(EXTERNAL_TABLE_DOC);
    const fake = makeClient(tableCanvas());
    await mount(<TableIntegrationHarness client={fake.client} />);

    await waitFor(() => expect(screen.getByText("思考快与慢")).toBeInTheDocument());

    fake.setServerCanvas(tableCanvas({ tableRevision: 2 }));
    await act(async () => {
      await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    });
    await flushAsync();

    await waitFor(() => expect(screen.getByText("盘上外部改动")).toBeInTheDocument());
    expect(screen.queryByTestId("canvas-table-node-conflict")).toBeNull();
    expect(writeContent).not.toHaveBeenCalled();
  });
});
