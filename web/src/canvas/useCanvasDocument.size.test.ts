/** 「拖角调整卡片大小」的尺寸写回（用户令 2026-10-30）。
 *
 * 钉的是**写回那一跳**：用户拖完角 ⇒ `updateNodeSize` ⇒ 节点 `size` 与 RF 的
 * `width/height` 一起改 ⇒ 防抖后真的落盘（与 `updateNodeData` 同一条路）。
 * 非法尺寸（NaN/0/负数）与不存在的节点**一格不动**（回 false）——盘上写坏尺寸
 * 会让卡片在画布上消失（与 `blankMediaNode` 对坐标的守卫同一条理由）。
 */

import { describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useCanvasDocument } from "./useCanvasDocument";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";

const TEST_DEBOUNCE_MS = 40;

function makeClient(doc: CanvasFile): {
  client: CanvasDocumentClient;
  saveCanvas: ReturnType<typeof vi.fn>;
} {
  const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
  const client: CanvasDocumentClient = {
    getCanvas: vi.fn(async () => structuredClone(doc)),
    saveCanvas,
  };
  return { client, saveCanvas };
}

function sampleDoc(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "img-1",
        type: "image",
        positions: { workflow: { x: 10, y: 20 } },
        size: { width: 350, height: 250 },
        data: { name: "一张图", path: "media/a.png" },
      },
    ],
    edges: [],
  };
}

async function loadReady(controller: ReturnType<typeof useCanvasDocument>) {
  await act(async () => {
    await controller.load();
  });
}

describe("updateNodeSize：拖角尺寸写回", () => {
  it("写回尺寸 ⇒ 节点 size 与 RF width/height 同步改，并落盘", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadReady(result.current);

    let landed = false;
    act(() => {
      landed = result.current.updateNodeSize("img-1", { width: 520, height: 400 });
    });
    expect(landed).toBe(true);
    const node = result.current.nodes.find((candidate) => candidate.id === "img-1");
    expect(node?.size).toEqual({ width: 520, height: 400 });
    expect(node?.width).toBe(520);
    expect(node?.height).toBe(400);

    await waitFor(() => expect(saveCanvas).toHaveBeenCalled());
    const file = saveCanvas.mock.calls.at(-1)?.[0] as CanvasFile;
    expect(file.nodes.find((candidate) => candidate.id === "img-1")?.size).toEqual({
      width: 520,
      height: 400,
    });
  });

  it("非法尺寸（NaN／0／负数）⇒ 一格不动，回 false，也不落盘", async () => {
    const { client, saveCanvas } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadReady(result.current);
    saveCanvas.mockClear();

    for (const size of [
      { width: Number.NaN, height: 100 },
      { width: 0, height: 100 },
      { width: 100, height: -5 },
    ]) {
      let landed = true;
      act(() => {
        landed = result.current.updateNodeSize("img-1", size);
      });
      expect(landed).toBe(false);
    }
    const node = result.current.nodes.find((candidate) => candidate.id === "img-1");
    expect(node?.size).toEqual({ width: 350, height: 250 });
    // 没有可落盘的改动（防抖窗口过后也不该出网）。
    await new Promise((resolve) => setTimeout(resolve, TEST_DEBOUNCE_MS * 2));
    expect(saveCanvas).not.toHaveBeenCalled();
  });

  it("节点不在画布上 ⇒ 回 false（不虚空造节点）", async () => {
    const { client } = makeClient(sampleDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadReady(result.current);
    let landed = true;
    act(() => {
      landed = result.current.updateNodeSize("nope", { width: 100, height: 100 });
    });
    expect(landed).toBe(false);
  });
});

// ── 批次 12 补测：group 的 sizes 同步分支 ───────────────────────────────

describe("批次 12 补测：group 节点拖角 ⇒ sizes[当前视图] 同步更新", () => {
  function groupDoc(): CanvasFile {
    return {
      version: 1,
      mode: "workflow",
      nodes: [
        {
          id: "g1",
          type: "group",
          positions: { workflow: { x: 10, y: 20 } },
          size: { width: 200, height: 200 },
          sizes: { workflow: { width: 200, height: 200 } },
          data: { label: "组" },
        },
      ],
      edges: [],
    };
  }

  it("updateNodeSize 命中 group ⇒ size 与 sizes.workflow 一起改，落盘 file 也是两份", async () => {
    const { client, saveCanvas } = makeClient(groupDoc());
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await loadReady(result.current);

    let landed = false;
    act(() => {
      landed = result.current.updateNodeSize("g1", { width: 320, height: 280 });
    });
    expect(landed).toBe(true);
    const node = result.current.nodes.find((candidate) => candidate.id === "g1");
    expect(node?.size).toEqual({ width: 320, height: 280 });
    expect(node?.sizes?.workflow).toEqual({ width: 320, height: 280 });
    expect(node?.width).toBe(320);
    expect(node?.height).toBe(280);

    await waitFor(() => expect(saveCanvas).toHaveBeenCalled());
    const file = saveCanvas.mock.calls.at(-1)?.[0] as CanvasFile;
    const persisted = file.nodes.find((candidate) => candidate.id === "g1");
    expect(persisted?.size).toEqual({ width: 320, height: 280 });
    expect(persisted?.sizes?.workflow).toEqual({ width: 320, height: 280 });
  });
});
