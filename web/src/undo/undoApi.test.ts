/** undo 口客户端与文案的判据 —— 单元测（2026-10-11 链A·包A13，K 撤销）。
 *
 * 期望值来源（纪律 #2，坐标法同 `canvasHistory.ts` 模块头）：
 *
 * | 期望 | 出处 |
 * |---|---|
 * | 路径 `/api/operations/undo` | 路径常量 `OPERATIONS_UNDO_PATH` 与本仓后端 `src/server/routers/undo.py` 的 `UNDO_PATH` 同值；渲染端两处真消费者都发这一串 |
 * | 方法 POST、`Content-Type: application/json`、**没有体** |：`gatewayFetch2(OPERATIONS_UNDO_PATH, { method: "POST", headers: { "Content-Type": "application/json" } })`——**没有 `body` 字段**（后端 `undo.py` 模块头也逐字钉了这件事） |
 * | 10 秒 TTL | `DELETE_UNDO_TTL_MS = 1e4`；toast 倒计时 `Math.ceil(DELETE_UNDO_TTL_MS / 1e3)` |
 * | zh 文案 | `fileExplorer.deleteUndoToast`「删除了 {{count}} 个文件，点「撤销」可以恢复」／`fileExplorer.deleteUndoToastUndo`「撤销」／`fileExplorer.undoFailed`「撤销失败」／`fileExplorer.undoPathConflict`「这次撤销没成功，因为目标位置已经有同名文件」；画布菜单词条 `canvas.undo`「撤销」／`canvas.redo`「重做」；挡撤回的四处 `canvas.history.*` |
 * | 快捷键签在非 mac 上＝`["Ctrl","Z"]`／`["Ctrl","Shift","Z"]` | `resolveCanvasShortcut$1`：非 mac 分支逐字 |
 * | 回体形状与"网络错不算回体错" | `handleUndoShortcut`：`await res.json().catch(() => null)`——**回体读不出＝null**；fetch 抛＝网络层失败，单列一条 |
 */

import { describe, expect, it, vi } from "vitest";
import {
  CANVAS_REDO_LABEL,
  CANVAS_UNDO_LABEL,
  DELETE_UNDO_BUTTON_TEXT,
  DELETE_UNDO_TTL_MS,
  UNDO_API_PATH,
  UNDO_FAILED_TEXT,
  UNDO_PATH_CONFLICT_TEXT,
  deleteUndoToastText,
  historyBlockedText,
  resolveCanvasShortcutLabels,
} from "./undoConstants";
import { createUndoClient } from "./undoApi";

function jsonResponse(body: unknown, status = 201): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("常量与文案（逐字）", () => {
  it("路径与 TTL", () => {
    expect(UNDO_API_PATH).toBe("/api/operations/undo");
    expect(DELETE_UNDO_TTL_MS).toBe(10_000);
  });

  it("zh 文案逐字", () => {
    expect(deleteUndoToastText(3)).toBe("删除了 3 个文件，点「撤销」可以恢复");
    expect(DELETE_UNDO_BUTTON_TEXT).toBe("撤销");
    expect(UNDO_FAILED_TEXT).toBe("撤销失败");
    expect(UNDO_PATH_CONFLICT_TEXT).toBe("这次撤销没成功，因为目标位置已经有同名文件");
    expect(CANVAS_UNDO_LABEL).toBe("撤销");
    expect(CANVAS_REDO_LABEL).toBe("重做");
  });

  it("被挡的四句话各自成句（undo/redo × generating/retained）", () => {
    expect(historyBlockedText("undo", "generating")).toBe(
      "正在生成，暂时不能撤销；等这次生成结束再试",
    );
    expect(historyBlockedText("redo", "generating")).toBe(
      "正在生成，暂时不能重做；等这次生成结束再试",
    );
    expect(historyBlockedText("undo", "task_retained")).toBe(
      "这张卡还有未完成的生成任务，现在不能撤销。请先按卡片上的恢复提示处理",
    );
    expect(historyBlockedText("redo", "task_retained")).toBe(
      "这张卡还有未完成的生成任务，现在不能重做。请先按卡片上的恢复提示处理",
    );
  });

  it("快捷键签：非 mac ＝ Ctrl+Z / Ctrl+Shift+Z（非 mac 分支逐字）", () => {
    const originalPlatform = window.navigator.platform;
    Object.defineProperty(window.navigator, "platform", { configurable: true, value: "Win32" });
    try {
      expect(resolveCanvasShortcutLabels("undo")).toEqual(["Ctrl", "Z"]);
      expect(resolveCanvasShortcutLabels("redo")).toEqual(["Ctrl", "Shift", "Z"]);
    } finally {
      Object.defineProperty(window.navigator, "platform", { configurable: true, value: originalPlatform });
    }
  });
});

describe("createUndoClient（handleUndoShortcut 的发法）", () => {
  it("POST 到真路径、带 JSON 头、**没有体**", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ ok: true, restored: ["a.png"] }));
    const client = createUndoClient({ baseUrl: "http://127.0.0.1:8102/canvas-api", fetchImpl });
    const result = await client.undo();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://127.0.0.1:8102/canvas-api/api/operations/undo");
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({ "Content-Type": "application/json" });
    // ★ 没有 body 字段——多带一个体就是把这条窄路改宽（后端那格是"忽略体"的设计）。
    expect(init).not.toHaveProperty("body");
    expect(result.responseOk).toBe(true);
    expect(result.status).toBe(201);
    expect(result.body).toEqual({ ok: true, restored: ["a.png"] });
  });

  it("非 2xx 也把回体交出来（判分支的是调用方，不是这里）", async () => {
    // ★ 2026-10-17 契约订正：空栈现在是 409 + `{code,message}`（不再是 201 + errorType）。
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ code: "UNDO_STACK_EMPTY", message: "Undo stack is empty" }, 409),
    );
    const client = createUndoClient({ baseUrl: "http://x", fetchImpl });
    const result = await client.undo();
    expect(result.responseOk).toBe(false);
    expect(result.status).toBe(409);
    expect(result.body).toEqual({ code: "UNDO_STACK_EMPTY", message: "Undo stack is empty" });
  });

  it("回体读不出 ⇒ body 为 null（`res.json().catch(() => null)`）", async () => {
    const fetchImpl = vi.fn(async () => new Response("not json", { status: 201 }));
    const client = createUndoClient({ baseUrl: "http://x", fetchImpl });
    const result = await client.undo();
    expect(result.body).toBeNull();
  });

  it("网络层失败（fetch 抛）⇒ 原样抛出，由调用方出声", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("boom");
    });
    const client = createUndoClient({ baseUrl: "http://x", fetchImpl });
    await expect(client.undo()).rejects.toThrow("boom");
  });
});
