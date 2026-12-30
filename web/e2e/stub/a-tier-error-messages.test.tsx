/**
 * A 档四处“错误原话上屏”验证（2026-10-17，e1 派单）—— **只测 UI 消费层**。
 *
 * ## 这条证什么 / 不证什么
 * **证**：后端错误体里的 `message`（一个**独特字符串**）真的到了用户可见面：
 *   ① `textContentApi.loadTextContent` 的 rejection 原话；
 *   ② `projectMediaApi.scanMedia` 的 rejection 原话；
 *   ③ `canvasReferencesApi.loadReferenceText` 的 rejection 原话；
 *   ④ `FilePanel` 面板 Ctrl+Z（undo 口 HTTP 非 2xx）的 **toast 原话**。
 * **不证**：后端会不会发 `message`（那是契约件的活）；不证所有错误都有 message；
 *   不证脱敏、超长截断。
 *
 * ## 牙（每处一条，只改那句话）
 * 把响应体的 `message` 换成另一句 ⇒ 对应断言必须红。**不改状态码、不改 code**——
 * 这样才证明断言咬的是“那句话上屏了没有”，不是“显示了某个错误”。
 *
 * 本文件是**新增的未跟踪测试件**；不碰 `web/src/**` 的现有文件与生产件。
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createTextContentClient } from "@/editor/textContentApi";
import { createProjectMediaClient } from "@/projects/projectMediaApi";
import { createCanvasReferencesClient } from "@/references/canvasReferencesApi";
import { FilePanel } from "@/files/FilePanel";
import type { FileListEntry, FilesClient } from "@/files/filesApi";

const NOW_SECONDS = 1_700_000_000;

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** 只给 FilePanel 挂载所需的那些口；断言只关心 undo。 */
function makeFilesClient(): FilesClient {
  const file = (name: string): FileListEntry => ({
    name,
    path: name,
    type: "text",
    folder: "",
    size: 10,
    url: `/files/${name}`,
    mtime: NOW_SECONDS,
  });
  return {
    getWorkspace: vi.fn(async () => ({ dir: "D:/ws" })),
    setWorkspace: vi.fn(async () => ({ ok: true as const, dir: "D:/ws" })),
    listFiles: vi.fn(async () => ({ files: [file("a.md")], folders: [] })),
    listDirs: vi.fn(async () => ({ ok: true as const, dirs: [] })),
    scanMedia: vi.fn(async () => ({ files: [] })),
    workspaceSummary: vi.fn(async () => ({
      counts: { image: 0, video: 0, audio: 0, text: 0 },
    })),
    mentionSearch: vi.fn(async () => ({})),
    checkConflicts: vi.fn(async () => ({ ok: true as const, conflicts: [] })),
    readContent: vi.fn(async () => ""),
    writeContent: vi.fn(async () => ({ ok: true as const, path: "" })),
    mkdir: vi.fn(async () => ({ ok: true as const })),
    rename: vi.fn(async () => ({ ok: true as const, new_path: "", new_name: "" })),
    forkRename: vi.fn(async () => ({
      ok: true as const,
      new_path: "",
      new_id: "",
      new_name: "",
      type: "",
    })),
    move: vi.fn(async () => ({ ok: true as const })),
    copy: vi.fn(async () => ({ ok: true as const })),
    duplicate: vi.fn(async () => ({ duplicated: [] })),
    deleteFiles: vi.fn(async () => ({ ok: true as const })),
    adopt: vi.fn(async () => ({ paths: [], adopted: [], errors: [] })),
  } as unknown as FilesClient;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("A 档：后端 message 必须原话到用户可见面", () => {
  it("textContentApi.loadTextContent：非 2xx 时 rejection 原话＝后端 message", async () => {
    const client = createTextContentClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () =>
        jsonResponse({ code: "NODE_DETAIL_FAILED", message: "独特串-TEXT" }, 500),
      ) as unknown as typeof fetch,
    });

    await expect(client.loadTextContent("n1")).rejects.toThrow("独特串-TEXT");
  });

  it("projectMediaApi.scanMedia：非 2xx 时 rejection 原话＝后端 message", async () => {
    const client = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () =>
        jsonResponse({ code: "SCAN_FAILED", message: "独特串-SCAN" }, 500),
      ) as unknown as typeof fetch,
    });

    await expect(client.scanMedia("D:\\ws")).rejects.toThrow("独特串-SCAN");
  });

  it("canvasReferencesApi.loadReferenceText：非 2xx 时 rejection 原话＝后端 message", async () => {
    const client = createCanvasReferencesClient({
      baseUrl: "http://gw",
      fetchImpl: vi.fn(async () =>
        jsonResponse({ code: "REFERENCE_UNAVAILABLE", message: "独特串-REF" }, 500),
      ) as unknown as typeof fetch,
    });

    await expect(client.loadReferenceText("stardust-ref:ent-1/att-1")).rejects.toThrow(
      "独特串-REF",
    );
  });

  it("FilePanel 面板 Ctrl+Z：undo 口非 2xx 时 toast 原话＝后端 message", async () => {
    const undo = vi.fn(async () => ({
      responseOk: false,
      status: 500,
      statusText: "Internal Server Error",
      body: { code: "INTERNAL_ERROR", message: "独特串-UNDO" },
    }));
    render(
      <FilePanel
        client={makeFilesClient()}
        undoClient={{ undo } as unknown as Parameters<typeof FilePanel>[0]["undoClient"]}
        nowMilliseconds={NOW_SECONDS * 1000}
      />,
    );

    const panel = await screen.findByTestId("canvas-files-panel");
    fireEvent.keyDown(panel, { key: "z", ctrlKey: true });
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toContain("独特串-UNDO");
  });
});
