/** P-440「冲突封存」的装配牙：409 且本地有未保存改动 ⇒ 后续编辑不再自动出网。
 *
 * 队列牙（`saveQueue.p440.test.ts`）钉的是"待发不自动发车"；这里钉上层：
 * 用户在冲突后继续编辑、防抖到点，**一发 POST 都不许再出去**——否则就是现场那串
 * 201：服务端收下了，但收下的是落后于它自己的整份文档。
 *
 * 出口：`reloadAfterConflict`（横幅上的「重新加载」）整份套上服务端版 ⇒ 封存解除，
 * 之后的编辑照常落盘。
 */

import { describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { CanvasSaveError } from "../api/canvasClient";
import { useCanvasDocument, type CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";

const TEST_DEBOUNCE_MS = 40;
const AFTER_DEBOUNCE_MS = TEST_DEBOUNCE_MS * 3;

function canvasDoc(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
      { id: "t2", type: "text", positions: { workflow: { x: 300, y: 0 } }, data: { name: "乙" } },
    ],
    edges: [],
  };
}

function conflictError(): CanvasSaveError {
  return new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "base version is stale");
}

function makeClient(): {
  client: CanvasDocumentClient;
  saveCanvas: ReturnType<typeof vi.fn>;
} {
  const saveCanvas = vi
    .fn()
    .mockRejectedValueOnce(conflictError())
    .mockResolvedValue({ ok: true } satisfies SaveResult);
  const client: CanvasDocumentClient = {
    getCanvas: vi.fn(async () => structuredClone(canvasDoc())),
    saveCanvas,
  };
  return { client, saveCanvas };
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

function moveNode(
  controller: ReturnType<typeof useCanvasDocument>,
  x: number,
): void {
  act(() => {
    controller.onNodesChange([{ id: "t1", type: "position", position: { x, y: 0 } }]);
    controller.onNodeDragStop();
  });
}

describe("★ P-440 冲突封存（装配）", () => {
  it("409 且本地有未保存改动 ⇒ 后续编辑不再自动保存；重新加载后恢复", async () => {
    const { client, saveCanvas } = makeClient();
    const { result } = renderHook(() =>
      useCanvasDocument({ client, debounceMs: TEST_DEBOUNCE_MS }),
    );
    await act(async () => {
      await result.current.load();
    });
    await waitFor(() => expect(result.current.status).toBe("ready"));

    // 第一笔本地改动 → 防抖后出网 → 409。
    moveNode(result.current, 10);
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(result.current.saveError?.code).toBe("CANVAS_STALE_VERSION_REJECTED"),
    );

    // 冲突后继续编辑：防抖到点也不许再出网（现场那串 201 的入口）。
    moveNode(result.current, 20);
    await delay(AFTER_DEBOUNCE_MS);
    expect(saveCanvas).toHaveBeenCalledTimes(1);
    expect(result.current.saveError).not.toBeNull();

    // 明确出口：重新加载整份套上服务端版 ⇒ 解除封存，后续编辑照常保存。
    await act(async () => {
      await result.current.reloadAfterConflict();
    });
    await waitFor(() => expect(result.current.status).toBe("ready"));
    moveNode(result.current, 30);
    await waitFor(() => expect(saveCanvas).toHaveBeenCalledTimes(2));
    expect(result.current.saveError).toBeNull();
  });
});
