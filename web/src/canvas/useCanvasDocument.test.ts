import { describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useCanvasDocument } from "./useCanvasDocument";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import { groupSelectedNodes } from "./groupNodes";
import type { CanvasFile, CanvasNode, SaveResult } from "../types/canvas";

// 测试用防抖窗口（真实定时器）：远小于默认 80ms，但足够容纳"多次触发"的间隔。
// 默认值 80ms 本身是常量（SAVE_DEBOUNCE_MS），防抖行为由这里的注入值验证。
const TEST_DEBOUNCE_MS = 40;
const BETWEEN_TRIGGERS_MS = 10;

function makeClient(
  doc: CanvasFile,
): { client: CanvasDocumentClient; saveCanvas: ReturnType<typeof vi.fn> } {
  const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
  const client: CanvasDocumentClient = {
    getCanvas: vi.fn(async () => structuredClone(doc)),
    saveCanvas,
  };
  return { client, saveCanvas };
}

function sampleDoc(): CanvasFile {
  const textNode: CanvasNode = {
    id: "n1",
    type: "text",
    positions: { workflow: { x: 10, y: 20 }, freeform: { x: 1, y: 2 } },
    data: { name: "一篇文本", path: "text/a.md" },
  };
  const groupNode: CanvasNode = {
    id: "g1",
    type: "group",
    positions: { workflow: { x: 0, y: 0 } },
    size: { width: 400, height: 300 },
    data: { label: "一组" },
  };
  const childNode: CanvasNode = {
    id: "c1",
    type: "image",
    positions: { workflow: { x: 30, y: 40 } },
    assetId: "asset-1",
    parentId: "g1",
    data: { name: "一张图", path: "media/a.png" },
  };
  return {
    version: 1,
    mode: "workflow",
    nodes: [textNode, groupNode, childNode],
    edges: [{ id: "n1->c1", source: "n1", target: "c1", type: "derivation", data: { time: "t" } }],
  };
}

async function loadAndReady(controller: ReturnType<typeof useCanvasDocument>) {
  await act(async () => {
    await controller.load();
  });
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

describe("useCanvasDocument（看/拖/存闭环的接线）", () => {
  it("load 把文档投影成 RF 节点：position 取当前 mode，positions 表保留全 mode", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );

    await loadAndReady(result.current);

    expect(result.current.status).toBe("ready");
    const textNode = result.current.nodes.find((node) => node.id === "n1");
    expect(textNode?.position).toEqual({ x: 10, y: 20 });
    expect(textNode?.positions).toEqual({
      workflow: { x: 10, y: 20 },
      freeform: { x: 1, y: 2 },
    });
    expect(result.current.edges).toHaveLength(1);
  });

  it("★ 尺寸链①：盘上 size 映射成 RF 节点的 width/height（非 group 也认）", async () => {
    const doc: CanvasFile = {
      version: 1,
      mode: "workflow",
      nodes: [
        {
          id: "tbl-size",
          type: "table",
          positions: { workflow: { x: 0, y: 0 } },
          size: { width: 350, height: 200 },
          data: { tablePath: ".stardust/tables/a.htable" },
        },
        {
          // 第二个取**不等于**默认值的尺寸：只把 350×200 写死也会绿，就钉不住映射。
          id: "tbl-size-2",
          type: "table",
          positions: { workflow: { x: 400, y: 0 } },
          size: { width: 420, height: 240 },
          data: { tablePath: ".stardust/tables/b.htable" },
        },
      ],
      edges: [],
    };
    const { client } = makeClient(doc);
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );

    await loadAndReady(result.current);

    const bySize = result.current.nodes.find((node) => node.id === "tbl-size");
    expect(bySize?.width).toBe(350);
    expect(bySize?.height).toBe(200);

    const bySize2 = result.current.nodes.find((node) => node.id === "tbl-size-2");
    expect(bySize2?.width).toBe(420);
    expect(bySize2?.height).toBe(240);
  });

  it("拖动后防抖落盘：当前 mode 位置更新，其它 mode 保留", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onNodesChange([
        { id: "n1", type: "position", position: { x: 99, y: 88 } },
      ]);
    });
    act(() => {
      result.current.onNodeDragStop();
    });
    expect(saveCanvas).not.toHaveBeenCalled(); // 防抖窗口未到，不许提前存

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    const savedNode = savedFile.nodes.find((node) => node.id === "n1");
    expect(savedNode?.positions).toEqual({
      workflow: { x: 99, y: 88 },
      freeform: { x: 1, y: 2 }, // 牙齿：抹掉其它 mode 会红
    });
  });

  it("防抖窗口内多次触发只落一次", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onNodesChange([
        { id: "n1", type: "position", position: { x: 1, y: 1 } },
      ]);
      result.current.onNodeDragStop();
    });
    await delay(BETWEEN_TRIGGERS_MS); // 仍在窗口内
    act(() => {
      result.current.onNodesChange([
        { id: "n1", type: "position", position: { x: 2, y: 2 } },
      ]);
      result.current.onNodeDragStop();
    });

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    // 等一个完整窗口确认没有第二次落盘。
    await delay(TEST_DEBOUNCE_MS * 2);
    expect(saveCanvas).toHaveBeenCalledTimes(1);
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    expect(savedFile.nodes.find((node) => node.id === "n1")?.positions.workflow).toEqual({
      x: 2,
      y: 2,
    });
  });

  it("onConnect 新增边（id = source->target）并落盘", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onConnect({ source: "c1", target: "n1" } as never);
    });

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    expect(savedFile.edges).toContainEqual(
      expect.objectContaining({ id: "c1->n1", source: "c1", target: "n1", type: "default" }),
    );
  });

  it("onConnect 连到 group 端点被 isValidConnection 挡住，不落盘", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onConnect({ source: "n1", target: "g1" } as never);
    });
    await delay(TEST_DEBOUNCE_MS * 2);

    expect(result.current.edges).toHaveLength(1); // 还是只有载入的那条
    expect(saveCanvas).not.toHaveBeenCalled();
  });

  it("isValidConnection 拒绝自连 / 重复边 / group 端点", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    expect(result.current.isValidConnection({ source: "n1", target: "n1" } as never)).toBe(false);
    expect(result.current.isValidConnection({ source: "n1", target: "c1" } as never)).toBe(false); // 已有 n1->c1
    expect(result.current.isValidConnection({ source: "n1", target: "g1" } as never)).toBe(false); // target 是 group
    expect(result.current.isValidConnection({ source: "g1", target: "n1" } as never)).toBe(false); // source 是 group
    expect(result.current.isValidConnection({ source: "c1", target: "n1" } as never)).toBe(true);
  });

  it("删除节点 → 落盘带 deletionIntent，被删 id 进 removedNodeIds", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      const deletedNode = result.current.nodes.find((node) => node.id === "c1");
      result.current.onNodesDelete(deletedNode ? [deletedNode] : []);
    });
    act(() => {
      result.current.onNodesChange([{ id: "c1", type: "remove" }]);
    });

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    expect(savedFile.nodes.map((node) => node.id)).not.toContain("c1");
    const options = saveCanvas.mock.calls[0][1] as {
      deletionIntent: { removedNodeIds: string[]; removedEdgeIds?: string[] };
    };
    expect(options.deletionIntent.removedNodeIds).toEqual(["c1"]);
  });

  it("删除节点时同时删除挂接的边，两者都进举证", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      const deletedNode = result.current.nodes.find((node) => node.id === "c1");
      result.current.onNodesDelete(deletedNode ? [deletedNode] : []);
    });
    act(() => {
      result.current.onNodesChange([{ id: "c1", type: "remove" }]);
      result.current.onEdgesChange([{ id: "n1->c1", type: "remove" }]);
    });

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const options = saveCanvas.mock.calls[0][1] as {
      deletionIntent: { removedNodeIds: string[]; removedEdgeIds: string[] };
    };
    expect(options.deletionIntent.removedNodeIds).toEqual(["c1"]);
    expect(options.deletionIntent.removedEdgeIds).toEqual(["n1->c1"]);
  });

  it("load 失败 → status=error 且带错误（不静默）", async () => {
    const client: CanvasDocumentClient = {
      getCanvas: vi.fn(async () => {
        throw new Error("gateway down");
      }),
      saveCanvas: vi.fn(),
    };
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );

    await act(async () => {
      await result.current.load();
    });

    expect(result.current.status).toBe("error");
    expect(result.current.error?.message).toBe("gateway down");
  });

  it("load 前不落盘（未水合的图拒绝持久化）", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );

    act(() => {
      result.current.onNodeDragStop();
    });
    await delay(TEST_DEBOUNCE_MS * 2);

    expect(saveCanvas).not.toHaveBeenCalled();
  });
});

// ── 盯画布那条口（2026-09-27 任务 7）─────────────────────────────────────
//
// 「跑这一组」之后要反复问"画布变了没"。这一组的牙有三颗：
// 变了要**回 true 且真套上**；没变要**回 false 且别白换一遍**；拉不到要
// **原样抛出去**且**不许动 status**（CanvasView 见到 error 会把整块画布换成
// 错误页——那会把正在盯表的群组节点自己卸载掉）。

function makeMutableClient(initial: CanvasFile): {
  client: CanvasDocumentClient;
  getCanvas: ReturnType<typeof vi.fn>;
  saveCanvas: ReturnType<typeof vi.fn>;
  setCanvas: (next: CanvasFile) => void;
} {
  let current = initial;
  const getCanvas = vi.fn(async (): Promise<CanvasFile> => structuredClone(current));
  const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
  return {
    client: { getCanvas, saveCanvas },
    getCanvas,
    saveCanvas,
    setCanvas: (next: CanvasFile) => {
      current = next;
    },
  };
}

describe("useCanvasDocument · refreshIfChanged（跑完之后盯画布）", () => {
  it("画布没变 ⇒ 回 false，节点引用原样（不白换一遍）", async () => {
    const { client } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);
    const before = result.current.nodes;

    let changed: boolean | null = null;
    await act(async () => {
      changed = await result.current.refreshIfChanged();
    });

    expect(changed).toBe(false);
    expect(result.current.nodes).toBe(before);
    expect(result.current.status).toBe("ready");
  });

  it("画布变了（多了一个产物节点）⇒ 回 true ＋ 新节点进了状态", async () => {
    const { client, setCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    const next = sampleDoc();
    next.nodes.push({
      id: "product-1",
      type: "image",
      positions: { workflow: { x: 99, y: 99 } },
      assetId: "asset-9",
      data: { name: "产物", path: "media/out.png" },
    });
    setCanvas(next);

    let changed: boolean | null = null;
    await act(async () => {
      changed = await result.current.refreshIfChanged();
    });

    expect(changed).toBe(true);
    expect(result.current.nodes.map((node) => node.id)).toContain("product-1");
    expect(result.current.status).toBe("ready");
  });

  it("★ 服务端刚直写过（本地一份没改）⇒ 刷新前那一步「先落盘」必须是 noop（C-1 复现修·2026-10-10）", async () => {
    // 2026-10-10 人工路复现：`generation-task` 路由服务端直写建卡后，前端随刷新走的
    // "先落盘、再拉"（C-2）会带着**还没有新卡的旧文档**出网——真环境里必被大删闸
    // （`shrink_guard`「删除必须按 id 举证」）409、红条刷屏。本用例把"不许发这一发"
    // 钉成合同：套用过的服务端文件就是落盘基线，没改动 = noop。
    const { client, saveCanvas, setCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 模拟服务端直写：服务端多了一个节点（例如刚建的生成卡），本地还是旧的那份。
    const next = sampleDoc();
    next.nodes.push({
      id: "route-1",
      type: "video",
      positions: { workflow: { x: 300, y: 300 } },
      isEmpty: true,
      data: { model_id: "h3_t2v" },
    });
    setCanvas(next);

    let changed: boolean | null = null;
    await act(async () => {
      changed = await result.current.refreshIfChanged();
    });

    // 关键牙：本地没有改动 ⇒ 刷新前那一发全量保存不许出网。
    expect(saveCanvas).not.toHaveBeenCalled();
    // 拉回来的新版照常套上（卡要能上屏）。
    expect(changed).toBe(true);
    expect(result.current.nodes.map((node) => node.id)).toContain("route-1");
  });

  it("本地有未落盘改动 ⇒ 刷新仍先落盘再拉（C-2 保护不许被 C-1 修复打穿）", async () => {
    const { client, saveCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 本地改动：拖动 n1（在防抖窗内，还没落盘）。
    act(() => {
      result.current.onNodesChange([
        { id: "n1", type: "position", position: { x: 111, y: 222 } },
      ]);
      result.current.onNodeDragStop();
    });

    await act(async () => {
      await result.current.refreshIfChanged();
    });

    // 有本地改动 ⇒ 那一发必须照发（且带的是改动后的内容）。
    expect(saveCanvas).toHaveBeenCalledTimes(1);
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    expect(savedFile.nodes.find((node) => node.id === "n1")?.positions.workflow).toEqual({
      x: 111,
      y: 222,
    });
  });

  it("只有位置变了 ⇒ 不算变（用户自己拖的，不许当成「跑完了」）", async () => {
    const { client, setCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    const dragged = sampleDoc();
    dragged.nodes[0].positions.workflow = { x: 500, y: 600 };
    setCanvas(dragged);

    let changed: boolean | null = null;
    await act(async () => {
      changed = await result.current.refreshIfChanged();
    });

    expect(changed).toBe(false);
    // 屏上那份不被拉回来的旧位置顶掉。
    expect(result.current.nodes.find((node) => node.id === "n1")?.position).toEqual({
      x: 10,
      y: 20,
    });
  });

  it("拉不到 ⇒ 异常原样抛出去 ＋ status 不被带歪（一次抖动不许把画布打成错误页）", async () => {
    const { client, getCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    getCanvas.mockImplementation(async () => {
      throw new Error("canvas request failed: connection refused");
    });

    let caught: unknown = null;
    await act(async () => {
      caught = await result.current.refreshIfChanged().catch((error: unknown) => error);
    });

    expect(caught).toBeInstanceOf(Error);
    // ★ 这两条是"不许动状态"的牙：status 还留在 ready、节点原样。
    expect(result.current.status).toBe("ready");
    expect(result.current.nodes).toHaveLength(3);
  });
});

// ── ★ P-327（2026-10-28）：跑组前的**落盘闸**不许把「保存失败」当「没变化」──
//
// e1/2c 真栈复验的现场：造保存 409 `CANVAS_STALE_VERSION_REJECTED` 之后，
// `POST /api/canvas/execute-group` 仍然照发（200）、prompt 里没有参考字号、卡片
// 还显示"执行完成"。根因是 `refreshIfChanged` 在 `flushAsync` 失败时回 `false`
// （老语义："没变化"），两条跑组入口都只 catch 抛 ⇒ 把"没存上"当"可以跑"。
//
// 本组钉两件事：
// ① 新口 `confirmCanvasDurableForRun`：**任何**没存上的档都要 reject；
// ② 老口 `refreshIfChanged` 的语义一格不动（轮询/盯表依赖它——见 `canvasRefresh.ts`
//    第二条 Why；把老口一律改抛会连带改掉非跑组路径）。
describe("useCanvasDocument · confirmCanvasDurableForRun（P-327 跑组前的落盘闸）", () => {
  /** 造"有本地未落盘改动"的现场（改动还压在防抖窗里 ⇒ `hasUnsavedLocalChanges()` 为真）。 */
  function makePendingLocalChange(controller: ReturnType<typeof useCanvasDocument>): void {
    act(() => {
      controller.onNodesChange([
        { id: "n1", type: "position", position: { x: 111, y: 222 } },
      ]);
      controller.onNodeDragStop();
    });
  }

  it("保存 409（有本地未保存改动）⇒ 闸 reject（不许把「没存上」当「没变化」）", async () => {
    const { client, saveCanvas } = makeMutableClient(sampleDoc());
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "stale base version"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);
    makePendingLocalChange(result.current);

    let caught: unknown = null;
    await act(async () => {
      caught = await result.current.confirmCanvasDurableForRun().catch((error: unknown) => error);
    });

    // 那一发真出网了（不是"没东西可存"而空过）——闸的 reject 必须来自保存失败。
    expect(saveCanvas).toHaveBeenCalled();
    expect(caught).toBeInstanceOf(CanvasSaveError);
    expect((caught as CanvasSaveError).code).toBe("CANVAS_STALE_VERSION_REJECTED");
  });

  it("同一现场：老口 refreshIfChanged 仍回 false（轮询/盯表的语义不被连带改掉）", async () => {
    const { client, saveCanvas } = makeMutableClient(sampleDoc());
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "stale base version"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);
    makePendingLocalChange(result.current);

    let changed: boolean | null = null;
    await act(async () => {
      changed = await result.current.refreshIfChanged();
    });

    // 老契约（`canvasRefresh.ts`）：回 false ＝ 内容一样。本行是"没被连带改成抛"的牙。
    expect(changed).toBe(false);
  });

  it("保存被非冲突地拒（400）⇒ 闸照样 reject（不是只有 409 才拦）", async () => {
    const { client, saveCanvas } = makeMutableClient(sampleDoc());
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(400, "CANVAS_INVALID_SAVE_REJECTED", "invalid payload"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);
    makePendingLocalChange(result.current);

    let caught: unknown = null;
    await act(async () => {
      caught = await result.current.confirmCanvasDurableForRun().catch((error: unknown) => error);
    });

    expect(caught).toBeInstanceOf(CanvasSaveError);
    expect((caught as CanvasSaveError).code).toBe("CANVAS_INVALID_SAVE_REJECTED");
  });

  it("保存成功（有本地改动）⇒ 闸 resolve，且改动真的落进了那一发", async () => {
    const { client, saveCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);
    makePendingLocalChange(result.current);

    await act(async () => {
      await result.current.confirmCanvasDurableForRun();
    });

    expect(saveCanvas).toHaveBeenCalledTimes(1);
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    expect(savedFile.nodes.find((node) => node.id === "n1")?.positions.workflow).toEqual({
      x: 111,
      y: 222,
    });
  });

  it("409 且本页无未保存改动 ⇒ 自动重取成功时闸放行（既有丙′分档照旧）", async () => {
    const { client, saveCanvas, getCanvas, setCanvas } = makeMutableClient(sampleDoc());
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "stale base version"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 造"页面落后"现场：尺寸回写（不置本地改动记号，同既有 409 分档用例的前提）。
    act(() => {
      result.current.onNodesChange([
        { type: "dimensions", id: "n1", dimensions: { width: 160, height: 80 }, resizing: false },
      ]);
    });
    const serverDoc = sampleDoc();
    serverDoc.nodes.push({
      id: "route-1",
      type: "video",
      positions: { workflow: { x: 300, y: 300 } },
      isEmpty: true,
      data: { model_id: "h3_t2v" },
    });
    setCanvas(serverDoc);
    const pullsBefore = getCanvas.mock.calls.length;

    await act(async () => {
      await result.current.confirmCanvasDurableForRun();
    });

    // 拉回来了 ⇒ 盘上那份（含新卡）已经套上屏幕 ⇒ "已确认落盘"成立。
    expect(getCanvas.mock.calls.length - pullsBefore).toBe(1);
    expect(result.current.nodes.some((node) => node.id === "route-1")).toBe(true);
  });

  it("409 且本页无未保存改动、但自动重取也失败 ⇒ 闸 reject（没拉到不算确认）", async () => {
    const { client, saveCanvas, getCanvas } = makeMutableClient(sampleDoc());
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "stale base version"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);
    act(() => {
      result.current.onNodesChange([
        { type: "dimensions", id: "n1", dimensions: { width: 160, height: 80 }, resizing: false },
      ]);
    });
    getCanvas.mockRejectedValue(new Error("pull boom"));

    let caught: unknown = null;
    await act(async () => {
      caught = await result.current.confirmCanvasDurableForRun().catch((error: unknown) => error);
    });

    expect(caught).toBeInstanceOf(CanvasSaveError);
  });
});

// ── 本地写那一口（2026-09-29 前端两格包一）─────────────────────────────
//
// 「选中 ≥2 ⇒ 分组」走的是**渲染器本地改节点 + 常规落盘**（调研报告 §一.1，转述）。
// 这条链要两样现成设施：
// 1. `mode` —— 建组算法要知道当前视图（`positions[mode]` 是落盘权威的那一格）；
// 2. `applyLocalNodes(nodes)` —— 把**算好的整张节点表**换上去并入队落盘
//    （形状照同文件里的 `applyAssetTagUpdates`：改本地 → scheduleSave）。
//
// ★ 这一组是"组几何只能靠落盘 file 断言"的**单元级**落点：jsdom 里 React Flow
// 没有真尺寸，组框长什么样看不见——能钉死的就是"存出去的文件里那一格是什么数"。

function twoLooseTextDoc(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "t1",
        type: "text",
        positions: { workflow: { x: 0, y: 0 } },
        size: { width: 100, height: 100 },
        data: { name: "甲", path: "text/a.md" },
      },
      {
        id: "t2",
        type: "text",
        positions: { workflow: { x: 200, y: 0 } },
        size: { width: 100, height: 100 },
        data: { name: "乙", path: "text/b.md" },
      },
    ],
    edges: [],
  };
}

describe("useCanvasDocument · 本地建组那一口（mode + applyLocalNodes）", () => {
  it("mode：load 之前是 null，load 之后是文档的当前视图", async () => {
    const { client } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );

    expect(result.current.mode).toBeNull();

    await loadAndReady(result.current);
    expect(result.current.mode).toBe("workflow");
  });

  it("★ applyLocalNodes 落盘：文件里真出现组节点，成员 parentId 指到它、坐标转成相对", async () => {
    const { client, saveCanvas } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    const outcome = groupSelectedNodes({
      nodes: result.current.nodes,
      selectedIds: ["t1", "t2"],
      mode: result.current.mode ?? "workflow",
      newGroupId: () => "group-fixed",
    });
    expect(outcome.kind).toBe("created");
    if (outcome.kind !== "created") return;

    act(() => {
      result.current.applyLocalNodes(outcome.nodes);
    });
    expect(saveCanvas).not.toHaveBeenCalled(); // 防抖窗口未到，不许提前存

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;

    // 文件里真出现组节点，几何是算出来的那一格（两个 100×100、相距 200 ⇒ 宽 348、高 172）。
    const groupInFile = savedFile.nodes.find((node) => node.id === "group-fixed");
    expect(groupInFile?.type).toBe("group");
    expect(groupInFile?.positions).toEqual({ workflow: { x: -24, y: -48 } });
    expect(groupInFile?.size).toEqual({ width: 348, height: 172 });

    // 成员：parentId 指到组、位置转成相对（绝对 − 组原点）。
    const memberInFile = savedFile.nodes.find((node) => node.id === "t1");
    expect(memberInFile?.parentId).toBe("group-fixed");
    expect(memberInFile?.positions).toEqual({ workflow: { x: 24, y: 48 } });

    // ★ 组节点在文件里也排在成员**前面**（React Flow v12 的父先于子；
    // 后端追加在最后——那一条是我方登记过的偏离，见 groupNodes.ts）。
    const ids = savedFile.nodes.map((node) => node.id);
    expect(ids.indexOf("group-fixed")).toBeLessThan(ids.indexOf("t1"));

    // 屏上那份也换了（不是只存了个文件）。
    expect(result.current.nodes.map((node) => node.id)).toContain("group-fixed");
  });

  it("applyLocalNodes 换的节点表原样进队列：别偷偷回写别的节点", async () => {
    const { client, saveCanvas } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    const movedOnly = result.current.nodes.map((node) =>
      node.id === "t2"
        ? {
            ...node,
            position: { x: 999, y: 999 },
            positions: { ...node.positions, workflow: { x: 999, y: 999 } },
          }
        : node,
    );
    act(() => {
      result.current.applyLocalNodes(movedOnly);
    });

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    expect(savedFile.nodes.find((node) => node.id === "t2")?.positions.workflow).toEqual({
      x: 999,
      y: 999,
    });
    expect(savedFile.nodes.find((node) => node.id === "t1")?.positions.workflow).toEqual({
      x: 0,
      y: 0,
    });
  });
});

// ── 「按节点改 data」那一口（2026-09-29 前端两格包二）────────────────────
//
// store 里的 `updateNodeData`（**转述**：`压缩归档` 是打包产物、不在本机
// 可读范围，只到"可搜函数名"级；锚见 《前端两格-路线调研》（2026-09-29，内部文档）
// §一.2）。媒体节点的提示词块落的就是这一口。
//
// ★ 判据全在**落盘 file** 上：jsdom 里看不见节点长什么样，能钉死的是
// "存出去的那份文件里，那一格是什么数"。三颗牙缺一不可：
// - 命中 ⇒ 回 `true` ＋ patch 并进**那个节点**的 `data`（别的节点、别的键一个不动）；
// - 没这个 id / patch 不是普通对象 ⇒ 回 `false` ＋ **一格没动**（连落盘都不许有）；
// - 水合前调用同 `false`（不许给一份还没读上来的画布补写）。

describe("useCanvasDocument · 按节点改 data 那一口（updateNodeData）", () => {
  it("★ 命中：回 true，patch 并进那个节点的 data，落盘 file 的 data.prompt ＝ 输入（别人的一格不动）", async () => {
    const { client, saveCanvas } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    let landed: boolean | null = null;
    act(() => {
      landed = result.current.updateNodeData("t1", { prompt: "落日下的旧书店" });
    });

    expect(landed).toBe(true);
    expect(saveCanvas).not.toHaveBeenCalled(); // 防抖窗口未到，不许提前存

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const savedFile = saveCanvas.mock.calls[0][0] as CanvasFile;
    const target = savedFile.nodes.find((node) => node.id === "t1");
    expect(target?.data?.prompt).toBe("落日下的旧书店");
    // 原本就在的键一个不丢（是**并进** data，不是把 data 换掉）。
    expect(target?.data?.name).toBe("甲");
    expect(target?.data?.path).toBe("text/a.md");
    // 别的节点一格不动（patch 不许外溢到同表其它行）。
    expect(savedFile.nodes.find((node) => node.id === "t2")?.data).toEqual({
      name: "乙",
      path: "text/b.md",
    });
    // 屏上那份也换了（不是只存了个文件）。
    expect(result.current.nodes.find((node) => node.id === "t1")?.data?.prompt).toBe(
      "落日下的旧书店",
    );
  });

  it("同一个节点改两次：第二次是**并进**已有 data，不是把第一次顶掉", async () => {
    const { client, saveCanvas } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.updateNodeData("t1", { prompt: "第一稿" });
    });
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));

    act(() => {
      result.current.updateNodeData("t1", { backend: "local" });
    });
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(2));

    const savedFile = saveCanvas.mock.calls[1][0] as CanvasFile;
    expect(savedFile.nodes.find((node) => node.id === "t1")?.data).toEqual({
      name: "甲",
      path: "text/a.md",
      prompt: "第一稿",
      backend: "local",
    });
  });

  it("画布上没有这个 id ⇒ 回 false 且一格没动（防抖过去也不落盘）", async () => {
    const { client, saveCanvas } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);
    const before = result.current.nodes;

    let landed: boolean | null = null;
    act(() => {
      landed = result.current.updateNodeData("没有这个节点", { prompt: "写点什么" });
    });

    expect(landed).toBe(false);
    expect(result.current.nodes).toBe(before); // 节点表引用都没换（不白换一遍）
    await delay(TEST_DEBOUNCE_MS * 2);
    expect(saveCanvas).not.toHaveBeenCalled();
  });

  it("patch 不是普通对象（null / 数组）⇒ 回 false 且一格没动", async () => {
    const { client, saveCanvas } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    let fromNull: boolean | null = null;
    let fromArray: boolean | null = null;
    act(() => {
      fromNull = result.current.updateNodeData("t1", null as unknown as Record<string, unknown>);
      fromArray = result.current.updateNodeData("t1", ["甲"] as unknown as Record<string, unknown>);
    });

    // 数组展开会造出下标键、null 展开什么都造不出——两种都是"看着成功了"的谎。
    expect(fromNull).toBe(false);
    expect(fromArray).toBe(false);
    await delay(TEST_DEBOUNCE_MS * 2);
    expect(saveCanvas).not.toHaveBeenCalled();
  });

  it("水合前（load 还没跑）⇒ 回 false，不落盘（不给还没读上来的画布补写）", async () => {
    const { client, saveCanvas } = makeClient(twoLooseTextDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );

    let landed: boolean | null = null;
    act(() => {
      landed = result.current.updateNodeData("t1", { prompt: "写点什么" });
    });

    expect(landed).toBe(false);
    await delay(TEST_DEBOUNCE_MS * 2);
    expect(saveCanvas).not.toHaveBeenCalled();
  });
});

// ══ 前端审查 2026-10-08 修复（C-1 / C-2 / C-3）════════════════


import { CanvasSaveError } from "../api/canvasClient";

describe("保存失败的用户可见性（C-1）", () => {
  it("保存被大删闸拒绝时：saveError 暴露 code+message，不再是纯 console 黑洞", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const rejection = new CanvasSaveError(
      409,
      "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
      "Canvas save was rejected",
    );
    saveCanvas.mockRejectedValue(rejection);

    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.updateNodeData("n1", { name: "改个名" });
    });
    await waitFor(() => {
      expect(result.current.saveError).not.toBeNull();
    });
    expect(result.current.saveError?.code).toBe("CANVAS_DESTRUCTIVE_SAVE_REJECTED");
    expect(result.current.saveError?.message).toContain("rejected");
  });

  it("P-45：破坏性 409 的三字段（reason/currentNodeCount/incomingNodeCount）透传到 saveError", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    // 三格取 `canvasClient.test.ts` 同一份现场值（服务端错误体的真形状）。
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_DESTRUCTIVE_SAVE_REJECTED", "Canvas save was rejected", {
        reason: "missing_deletion_evidence",
        currentNodeCount: 6,
        incomingNodeCount: 5,
      }),
    );

    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.updateNodeData("n1", { name: "改个名" });
    });
    await waitFor(() => {
      expect(result.current.saveError).not.toBeNull();
    });
    // 中间层（`handleQueueError` → `setSaveError`）漏透传的话，这三行读到 undefined。
    expect(result.current.saveError?.reason).toBe("missing_deletion_evidence");
    expect(result.current.saveError?.currentNodeCount).toBe(6);
    expect(result.current.saveError?.incomingNodeCount).toBe(5);
  });

  it("dismissSaveError 能清掉错误态；reloadAfterConflict 走 load() 重对齐", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_DESTRUCTIVE_SAVE_REJECTED", "rejected"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.updateNodeData("n1", { name: "改" });
    });
    await waitFor(() => expect(result.current.saveError).not.toBeNull());

    act(() => {
      result.current.dismissSaveError();
    });
    expect(result.current.saveError).toBeNull();

    // 重对齐：load() 再拉（getCanvas 至少被再次调用）
    const callsBefore = (client.getCanvas as ReturnType<typeof vi.fn>).mock.calls.length;
    await act(async () => {
      await result.current.reloadAfterConflict();
    });
    expect(
      (client.getCanvas as ReturnType<typeof vi.fn>).mock.calls.length,
    ).toBeGreaterThan(callsBefore);
  });

  it("★ 2026-10-15 用户拍：下一次保存成功 → 红条自动摘（不再只有手动清口）", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    // ★ P-440：这里用**非冲突**失败（400）验证"下一次成功自动摘"。
    // 冲突码（409）自有封存规则：下一条编辑不许再发，红条要等明确出口——
    // 用 409 当夹具会把两件事缠在一起（P-440 装配牙另行钉住）。
    saveCanvas.mockRejectedValueOnce(
      new CanvasSaveError(400, "CANVAS_INVALID_SAVE_REJECTED", "rejected"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.updateNodeData("n1", { name: "改一" });
    });
    await waitFor(() => expect(result.current.saveError).not.toBeNull());

    // 下一次编辑触发的保存走缺省 mock（成功）——红条应自动摘
    act(() => {
      result.current.updateNodeData("n1", { name: "改二" });
    });
    await waitFor(() => expect(result.current.saveError).toBeNull());
  });
});

describe("刷新不冲掉未保存编辑（C-2）", () => {
  it("refreshIfChanged 先把手头编辑落盘，再拉服务端版", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 服务端「agent 刚加了节点」的版本
    const serverDoc = sampleDoc();
    serverDoc.nodes.push({
      id: "agent-node",
      type: "text",
      positions: { workflow: { x: 99, y: 99 } },
      data: { name: "agent 建的" },
    } as CanvasNode);
    (client.getCanvas as ReturnType<typeof vi.fn>).mockResolvedValue(
      structuredClone(serverDoc),
    );

    // 用户本地编辑（还在防抖窗内就调 refreshIfChanged——直接 refresh 会冲掉它）
    act(() => {
      result.current.updateNodeData("n1", { name: "本地未保存的编辑" });
    });

    let refreshed = false;
    await act(async () => {
      refreshed = await result.current.refreshIfChanged();
    });

    // 本地编辑先落盘：saveCanvas 收到的快照含这条编辑
    expect(saveCanvas).toHaveBeenCalled();
    const savedFile = saveCanvas.mock.calls.at(-1)?.[0] as CanvasFile;
    const savedNode = savedFile.nodes.find((n) => n.id === "n1");
    expect(savedNode?.data?.["name"]).toBe("本地未保存的编辑");
    // 服务端版与本地版结构不同（agent 加了节点）→ 判定"变了"并套用
    expect(refreshed).toBe(true);
    // 套用的是服务端版：agent 的节点进来了
    expect(result.current.nodes.some((n) => n.id === "agent-node")).toBe(true);
  });
});

describe("关页前的冲刷接线（C-3）", () => {
  it("beforeunload 触发时：挂起编辑被同步直发（绕过防抖，saveCanvas 立即被调）", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: 60_000 }), // 防抖窗长到不可能自然到期
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.updateNodeData("n1", { name: "关页前这条" });
    });
    expect(saveCanvas).not.toHaveBeenCalled(); // 还在防抖窗里

    act(() => {
      window.dispatchEvent(new Event("beforeunload"));
    });
    expect(saveCanvas).toHaveBeenCalled(); // 直发，不等防抖
    const savedFile = saveCanvas.mock.calls.at(-1)?.[0] as CanvasFile;
    expect(savedFile.nodes.find((n) => n.id === "n1")?.data?.["name"]).toBe(
      "关页前这条",
    );
  });
});

// ── 父先于子（体验条 #11，2026-10-10 夜班 A2）─────────────────────────────
//
// 后端/MCP 建组把组追加在数组末尾（`group_ops.py` CREATE 支）——那份画布读回来之后，
// 交给 React Flow 的 `nodes` 数组必须是**父先于子**，否则每帧一条
// `Parent node … not found` 告警、且拖组不带走孩子（E2E 现场，画布实测记录发现②）。
// 判据只有一份（`groupNodes.orderParentsBeforeChildren`），这里钉"读回来这条路过了它"。

describe("useCanvasDocument · 父先于子（#11）", () => {
  function backendOrderedDoc(): CanvasFile {
    // 数组序＝后端建组后的真形状：[孩子, 别的节点, 组]（组在最后）。
    const child: CanvasNode = {
      id: "c1",
      type: "image",
      positions: { workflow: { x: 30, y: 40 } },
      assetId: "asset-1",
      parentId: "g1",
      data: { name: "一张图" },
    };
    const text: CanvasNode = {
      id: "n1",
      type: "text",
      positions: { workflow: { x: 10, y: 20 } },
      data: { name: "一篇文本" },
    };
    const group: CanvasNode = {
      id: "g1",
      type: "group",
      positions: { workflow: { x: 0, y: 0 } },
      size: { width: 400, height: 300 },
      data: { label: "一组" },
    };
    return { version: 1, mode: "workflow", nodes: [child, text, group], edges: [] };
  }

  it("★ 组在数组末尾的画布：套上之后**父先于子**（关系字段原样）", async () => {
    const { client } = makeClient(backendOrderedDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );

    await loadAndReady(result.current);

    expect(result.current.nodes.map((node) => node.id)).toEqual(["g1", "c1", "n1"]);
    expect(result.current.nodes.find((node) => node.id === "c1")?.parentId).toBe("g1");
  });

  it("refreshIfChanged 套上的那一份也过同一格（不是只在首屏拉一次）", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 服务端那份换成"组在最后"的形状 ⇒ 结构指纹变了 ⇒ 套上（走 applyCanvasFile）。
    (client.getCanvas as ReturnType<typeof vi.fn>).mockResolvedValueOnce(backendOrderedDoc());
    await act(async () => {
      await result.current.refreshIfChanged();
    });

    expect(result.current.nodes.map((node) => node.id)).toEqual(["g1", "c1", "n1"]);
  });
});

// ════════════════════════════════════════════════════════════════════
// ★ A13（K 撤销）：画布快照栈接线 —— 每条断言都对着 `CanvasInstance` 的
//   同名动作（坐标与判据见 `web/src/undo/canvasHistory.ts` 模块头那张对位表）：
//   load＝水合 ⇒ `snapshot()` 立基线；拖动一次＝一条条目
//   （`onNodeDragStop→moveNodes`）；删除＝同 tick 一条（`scheduleBatchRemove`
//   `queueMicrotask`）；undo/redo ⇒ `persist:flush`；
//   服务端刷新＝不建条目（`setState`）。
// ════════════════════════════════════════════════════════════════════

function positionChange(id: string, x: number, y: number) {
  return { id, type: "position" as const, position: { x, y } };
}

describe("★ A13 快照栈（撤销/重做接线）", () => {
  it("load 立基线：canUndo/canRedo 假，undo() 回 empty", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    expect(result.current.canUndo).toBe(false);
    expect(result.current.canRedo).toBe(false);
    expect(result.current.undo()).toBe("empty");
    expect(result.current.redo()).toBe("empty");
  });

  it("拖动一次＝一条条目：undo 回退位置并落盘，redo 再回来", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onNodesChange([positionChange("n1", 99, 88)]);
      result.current.onNodeDragStop();
    });
    expect(result.current.canUndo).toBe(true);
    // 拖完那一发先落盘（基线之后的第一发）。
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    expect(
      (saveCanvas.mock.calls[0][0] as CanvasFile).nodes.find((node) => node.id === "n1")?.positions
        .workflow,
    ).toEqual({ x: 99, y: 88 });

    act(() => {
      expect(result.current.undo()).toBe("applied");
    });
    expect(result.current.nodes.find((node) => node.id === "n1")?.position).toEqual({ x: 10, y: 20 });
    expect(result.current.canRedo).toBe(true);

    // ★ undo 之后 `persist:flush`——回退态必须落盘
    // （队列按内容去重：回退态 ≠ 上一发已存态 ⇒ 真发第二发）。
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(2));
    const savedFile = saveCanvas.mock.calls[1][0] as CanvasFile;
    expect(savedFile.nodes.find((node) => node.id === "n1")?.positions.workflow).toEqual({ x: 10, y: 20 });

    act(() => {
      expect(result.current.redo()).toBe("applied");
    });
    expect(result.current.nodes.find((node) => node.id === "n1")?.position).toEqual({ x: 99, y: 88 });
  });

  it("删除（节点+边同 tick）＝一条条目：undo 一次全回来", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      // RF 的 deleteElements 在**同一个同步块**里先发边、后发节点（读自
      // `@xyflow/react/dist/esm/index.js:1139-1146`）——两发合一条条目。
      result.current.onEdgesChange([{ id: "n1->c1", type: "remove" }]);
      result.current.onNodesChange([{ id: "c1", type: "remove" }]);
    });
    await act(async () => {}); // 微任务批（`scheduleBatchRemove` 同款时机）
    expect(result.current.canUndo).toBe(true);
    expect(result.current.nodes.some((node) => node.id === "c1")).toBe(false);

    act(() => {
      expect(result.current.undo()).toBe("applied");
    });
    // 一次 undo 同时回来：节点 + 它的边（不是两条撤销）。
    expect(result.current.nodes.some((node) => node.id === "c1")).toBe(true);
    expect(result.current.edges.some((edge) => edge.id === "n1->c1")).toBe(true);
    expect(result.current.canUndo).toBe(false); // 基线在上一步，只此一条
  });

  it("撤销一次建卡（load 带 commit）：回退态落盘带**删除举证**（shrink 闸要按 id 举证）", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 模拟"用户建了一张卡"：服务端那份多一个节点，随后按创建流程重读（记一条）。
    const created: CanvasFile = structuredClone(sampleDoc());
    created.nodes.push({
      id: "new-1",
      type: "text",
      positions: { workflow: { x: 5, y: 5 } },
      data: { name: "新卡" },
    });
    (client.getCanvas as ReturnType<typeof vi.fn>).mockResolvedValueOnce(created);
    await act(async () => {
      await result.current.load({ history: "commit" });
    });
    expect(result.current.canUndo).toBe(true);

    act(() => {
      expect(result.current.undo()).toBe("applied");
    });
    expect(result.current.nodes.some((node) => node.id === "new-1")).toBe(false);

    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    const [, options] = saveCanvas.mock.calls[0] as unknown as [
      CanvasFile,
      { deletionIntent?: { removedNodeIds: string[] } },
    ];
    expect(options.deletionIntent?.removedNodeIds).toEqual(["new-1"]);
  });

  it("服务端刷新（refreshIfChanged）不建条目：就地替换当前条目", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onNodesChange([positionChange("n1", 99, 88)]);
      result.current.onNodeDragStop();
    });

    // 服务端那份多了 n9（外部写）。
    const serverDoc: CanvasFile = structuredClone(sampleDoc());
    serverDoc.nodes.push({
      id: "n9",
      type: "text",
      positions: { workflow: { x: 1, y: 1 } },
      data: { name: "服务端加的" },
    });
    (client.getCanvas as ReturnType<typeof vi.fn>).mockResolvedValueOnce(serverDoc);
    await act(async () => {
      await result.current.refreshIfChanged();
    });
    expect(result.current.nodes.some((node) => node.id === "n9")).toBe(true);

    // undo 仍只退**一条**：回到基线（n9 是就地替换进去的，跟着当前条目一起没了——
    // setState 语义如此，见 canvasHistory.ts 的 setCurrent 用例）。
    act(() => {
      expect(result.current.undo()).toBe("applied");
    });
    expect(result.current.nodes.some((node) => node.id === "n9")).toBe(false);
    expect(result.current.canUndo).toBe(false);
  });

  it("在途生成节点挡住撤销：undo 回 generating、画布不动、canUndo 假", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onNodesChange([positionChange("n1", 99, 88)]);
      result.current.onNodeDragStop();
    });

    // 服务端把一张卡改成"生成中"（外部写、就地替换当前条目）。
    const generating: CanvasFile = structuredClone(sampleDoc());
    generating.nodes.push({
      id: "m1",
      type: "image",
      positions: { workflow: { x: 2, y: 2 } },
      data: { status: "generating" },
    });
    (client.getCanvas as ReturnType<typeof vi.fn>).mockResolvedValueOnce(generating);
    await act(async () => {
      await result.current.refreshIfChanged();
    });

    // 这一发撤下去会把在途的那张卡弄没 ⇒ `decideHistoryStep` 挡。
    expect(result.current.canUndo).toBe(false);
    act(() => {
      expect(result.current.undo()).toBe("generating");
    });
    expect(result.current.nodes.some((node) => node.id === "m1")).toBe(true);
  });

  it("updateNodeData 落一条（提交同款）：undo 把 data 退回去", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      expect(result.current.updateNodeData("n1", { prompt: "写点什么" })).toBe(true);
    });
    expect(result.current.canUndo).toBe(true);

    act(() => {
      expect(result.current.undo()).toBe("applied");
    });
    expect(result.current.nodes.find((node) => node.id === "n1")?.data?.prompt).toBeUndefined();
  });

  it("reloadAfterConflict 重置基线（权威重载同 snapshot()）", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    act(() => {
      result.current.onNodesChange([positionChange("n1", 99, 88)]);
      result.current.onNodeDragStop();
    });
    expect(result.current.canUndo).toBe(true);

    await act(async () => {
      await result.current.reloadAfterConflict();
    });
    expect(result.current.canUndo).toBe(false);
    expect(result.current.canRedo).toBe(false);
  });
});

// ════════════════════════════════════════════════════════════════════
// ★ P-26 / P-28 / P-30（2026-10-19）：建卡链的撤销条目——广播先到（realign 就地
//   替换当前条目）或 refreshIfChanged 缺省 "replace" 套上之后，用户动作的提交
//   （load-commit / commitHistory）不该被"同状态去重"吞掉。两个现场今天必 false。
// ════════════════════════════════════════════════════════════════════

describe("★ P-26/P-28/P-30 建卡链的撤销条目（去重不该吞用户动作）", () => {
  /** 服务端建卡之后的盘上那份：sampleDoc 多一张生成任务卡。 */
  function docWithNewCard(): CanvasFile {
    const created = sampleDoc();
    created.nodes.push({
      id: "card-1",
      type: "video",
      positions: { workflow: { x: 300, y: 300 } },
      isEmpty: true,
      data: { model_id: "h3_t2v" },
    });
    return created;
  }

  it("R1a 广播先到（realign 套上）→ load({history:'commit'}) 仍进撤销栈：undo 把新卡撤掉", async () => {
    const { client, saveCanvas, setCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 服务端建卡：盘上多一张卡（广播那一跳先把它套上——realign 就地替换当前条目）。
    setCanvas(docWithNewCard());

    let outcome: unknown = null;
    await act(async () => {
      outcome = await result.current.realignAfterServerChange();
    });
    expect(outcome).toBe("changed");
    expect(result.current.nodes.some((node) => node.id === "card-1")).toBe(true);

    // 用户动作的重读（文本/表格建卡走的就是 load({history:"commit"})）。
    await act(async () => {
      await result.current.load({ history: "commit" });
    });

    // ★ 今天 false：realign 已把当前条目就地换成"含新卡"那一份，commit 撞同状态去重。
    expect(result.current.canUndo).toBe(true);
    act(() => {
      expect(result.current.undo()).toBe("applied");
    });
    expect(result.current.nodes.some((node) => node.id === "card-1")).toBe(false);
    expect(result.current.canUndo).toBe(false);

    // 回退态落盘（带删除举证）——把防抖窗里的那一发等掉，别留 dangling timer。
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
  });

  it("R1b 无广播确定性：refreshIfChanged 套上 → commitHistory 仍建条目", async () => {
    const { client, saveCanvas, setCanvas } = makeMutableClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    setCanvas(docWithNewCard());
    await act(async () => {
      await result.current.refreshIfChanged();
    });

    act(() => {
      result.current.commitHistory();
    });

    // ★ 今天 false：refreshIfChanged 缺省 "replace" 就地替换当前条目，commitHistory 去重。
    expect(result.current.canUndo).toBe(true);
    act(() => {
      expect(result.current.undo()).toBe("applied");
    });
    expect(result.current.nodes.some((node) => node.id === "card-1")).toBe(false);
    expect(result.current.canUndo).toBe(false);
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
  });

  it("409 分档（既有语义钉）：无本地改动 ⇒ 自动重取恰好一次、saveError 不落、refreshIfChanged 回 true", async () => {
    // 这条是 conflict.test 正档语义在控制器层的同源钉（handler 改走只拉之后，
    // 那个 409 现场由 polling 那一路触发）——自动重取的"恰好一次/横幅不落"不许漂。
    const { client, saveCanvas, getCanvas, setCanvas } = makeMutableClient(sampleDoc());
    saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_DESTRUCTIVE_SAVE_REJECTED", "rejected"),
    );
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadAndReady(result.current);

    // 造出"页面落后"的现场：尺寸回写（不置本地改动记号，同 broadcast.test ② 的承重前提）。
    act(() => {
      result.current.onNodesChange([
        { type: "dimensions", id: "n1", dimensions: { width: 160, height: 80 }, resizing: false },
      ]);
    });
    // 服务端另写一份（页面手里那份已落后）。
    setCanvas(docWithNewCard());
    const pullsBefore = getCanvas.mock.calls.length;

    let changed: boolean | null = null;
    await act(async () => {
      changed = await result.current.refreshIfChanged();
    });

    // 自动重取恰好一次（error 口与 refresh 口两路都调，靠去重合一）。
    expect(getCanvas.mock.calls.length - pullsBefore).toBe(1);
    expect(changed).toBe(true);
    expect(result.current.nodes.some((node) => node.id === "card-1")).toBe(true);
    // 横幅那一路不落（saveError 保持 null）。
    expect(result.current.saveError).toBeNull();
  });
});

// ── 批次 12 补测：flushPending 的直接冲刷 ───────────────────────────────

describe("批次 12 补测：flushPending 同步直发待发快照", () => {
  it("在飞期间压着第二笔 ⇒ flushPending 立即把它发出去，发的是最新内容", async () => {
    let releaseFirst!: () => void;
    const firstGate = new Promise<void>((resolve) => {
      releaseFirst = resolve;
    });
    const saveCanvas = vi.fn<(file: CanvasFile) => Promise<SaveResult>>(async () => ({ ok: true }));
    saveCanvas.mockImplementationOnce(async () => {
      await firstGate;
      return { ok: true as const };
    });
    const client: CanvasDocumentClient = {
      getCanvas: vi.fn(async () => structuredClone(twoLooseTextDoc())),
      saveCanvas,
    };
    const { result } = renderHook(() => useCanvasDocument({ client, debounceMs: 5 }));
    await loadAndReady(result.current);

    act(() => {
      result.current.updateNodeData("t1", { prompt: "第一笔" });
    });
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));

    act(() => {
      result.current.updateNodeData("t1", { prompt: "第二笔" });
    });
    await delay(20); // 防抖到点：第二笔进「待发」，第一发仍在飞
    expect(saveCanvas).toHaveBeenCalledTimes(1);

    act(() => {
      result.current.flushPending();
    });
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(2));
    const flushedFile = saveCanvas.mock.calls[1][0] as CanvasFile;
    expect(flushedFile.nodes.find((node) => node.id === "t1")?.data?.prompt).toBe("第二笔");

    releaseFirst();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  });
});
