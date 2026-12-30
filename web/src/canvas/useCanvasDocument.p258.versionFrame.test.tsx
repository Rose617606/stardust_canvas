/** ★ P-258（2026-10-25，第三轮 2026-10-26 订正）：帧带 version 时的那条腿。
 *
 * 与 e1 那条红测（`useCanvasDocument.p258.test.tsx`，帧**不带** version ⇒ 保存前刷新）
 * 配对：本文件钉"帧带版本也**不能免掉**保存前刷新"。
 *
 * ★ 第三轮为什么把旧判据（"帧带 version ⇒ 不额外发刷新 GET"）翻过来：E76（0.3.2
 * 实测）证明帧版本**发出去就已旧**——服务端一笔生成完成写两次画布（物化发帧带 V2 →
 * 成功终态清回执推进 V3），客户端逐字采纳 V2，下一发保存仍 409 STALE。帧上的版本
 * 只等于"那一笔写完之后"，盘上随时可能再进一步 ⇒ 合并后一律标记"凭证可能过期"，
 * 下一次保存前向服务端现取。旧判据钉的是错误假设，故按新契约改写。
 *
 * 判据：帧到达并合并后，下一发 `POST /api/canvas` 的 base 必须是服务端**当前**版，
 * 且载入之后、保存之前发生过一次刷新 GET（GET 计数 2：载入 + 刷新）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor, act } from "@testing-library/react";
import { useEffect } from "react";
import { useCanvasDocument, type CanvasDocumentController } from "./useCanvasDocument";
import { CanvasClient } from "../api/canvasClient";
import {
  CANVAS_API_PATH,
  CANVAS_BASE_VERSION_HEADER,
  CANVAS_VERSION_HEADER,
} from "./constants";
import type { CanvasFile } from "../types/canvas";

const V1 = "a".repeat(64);
const V2 = "b".repeat(64);

function canvasV1(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
    ],
    edges: [],
  };
}

function canvasV2(): CanvasFile {
  const doc = canvasV1();
  doc.nodes.push({
    id: "media-1",
    type: "image",
    positions: { workflow: { x: 300, y: 300 } },
    assetId: "asset-1",
    data: { path: "output_files/media-1.png", name: "media-1.png" },
  });
  doc.edges.push({ id: "edge-1", source: "media-1", target: "t1", type: "derivation" });
  return doc;
}

interface RecordedSave {
  baseVersion: string | undefined;
}

function makeVersionedFetch() {
  let serverDoc = canvasV1();
  let serverVersion = V1;
  const saves: RecordedSave[] = [];
  let getCount = 0;

  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (!url.includes(CANVAS_API_PATH)) {
      return new Response("not found", { status: 404 });
    }
    if (method === "GET") {
      getCount += 1;
      return new Response(JSON.stringify(serverDoc), {
        status: 200,
        headers: { [CANVAS_VERSION_HEADER]: serverVersion },
      });
    }
    const headers = new Headers(init?.headers);
    saves.push({ baseVersion: headers.get(CANVAS_BASE_VERSION_HEADER) ?? undefined });
    return new Response(JSON.stringify({ ok: true }), {
      status: 201,
      headers: { [CANVAS_VERSION_HEADER]: serverVersion },
    });
  }) as typeof fetch;

  return {
    fetchImpl,
    saves,
    getCount: (): number => getCount,
    publishServerChange(): void {
      serverDoc = canvasV2();
      serverVersion = V2;
    },
    /** 安全边用例要自定义"盘上那份"与它对应的版本。 */
    setServer(nextDoc: CanvasFile, nextVersion: string): void {
      serverDoc = structuredClone(nextDoc);
      serverVersion = nextVersion;
    },
  };
}

function HookHarness({
  client,
  onController,
}: {
  client: CanvasClient;
  onController: (controller: CanvasDocumentController) => void;
}) {
  const controller = useCanvasDocument({ client });
  useEffect(() => {
    onController(controller);
  });
  return null;
}

const harness: { controller: CanvasDocumentController | null } = { controller: null };

function current(): CanvasDocumentController {
  if (harness.controller === null) throw new Error("controller 还没挂上");
  return harness.controller;
}

beforeEach(() => {
  harness.controller = null;
});

afterEach(() => {
  cleanup();
});

describe("P-258：帧带 version ⇒ 采纳它，但保存前仍要刷新当前版本", () => {
  it("帧到达（带 version）并合并后，下一发保存 base 为服务端当前版（V2），刷新 GET 发生过一次", async () => {
    const server = makeVersionedFetch();
    const client = new CanvasClient({ baseUrl: "http://test", fetchImpl: server.fetchImpl });

    render(<HookHarness client={client} onController={(c) => (harness.controller = c)} />);
    await waitFor(() => expect(harness.controller).not.toBeNull());
    await current().load();
    await waitFor(() => expect(current().status).toBe("ready"));
    expect(server.getCount()).toBe(1); // 载入那一发

    // 脏页：增量合并只对脏页生效（干净页走整份重取，那一条自己会领到新版本）。
    expect(current().updateNodeData("t1", { name: "本地草稿" })).toBe(true);

    server.publishServerChange();
    await act(async () => {
      await current().applyServerCanvasUpdate({
        sequence: 12,
        version: V2,
        addedNodes: canvasV2().nodes.slice(1),
        addedEdges: canvasV2().edges,
        updatedNodes: [],
        removedEdgeIds: [],
      });
    });

    // 合并后用户再动一笔，触发常规保存。
    expect(current().updateNodeData("t1", { name: "再改一笔" })).toBe(true);
    await waitFor(() => expect(server.saves.length).toBeGreaterThan(0), { timeout: 5_000 });

    const last = server.saves[server.saves.length - 1];
    expect(last.baseVersion).toBe(V2);
    // 第三轮判据：合并后**必须**有一发刷新 GET（载入 1 ＋ 保存前 1）。
    // 改坏了会红：把 `markCanvasVersionStale` 从合并落地里摘掉 ⇒ getCount 退回 1，
    // 而 E76 现场正是"少这一发"导致 409 STALE。
    expect(server.getCount()).toBe(2);
  });
});

/** ★ P-258 P2（2026-10-25 复核）：两条**安全边**——帧版本不采纳（也不标过期）。
 *
 * 这两条是"别把不安全的内容声称成已对齐"的守卫：
 * - P-253 补端点那一发：内容靠 GET 补齐，凭证只认 GET 响应头（帧上那张可能更旧）；
 * - 悬空边补不回来：这一帧没并全，不能声称"已基于这一版"。
 * 改坏了会红：删守卫 ⇒ 两个 spy 至少一个被调用（或保存带上帧上那张历史版本）。
 */
describe("P-258 安全边：这两种帧不许 adopt / 不许标过期", () => {
  function docWithGhost(): CanvasFile {
    const doc = canvasV1();
    doc.nodes.push({
      id: "ghost",
      type: "text",
      positions: { workflow: { x: 200, y: 0 } },
      data: { name: "补回来的端点" },
    });
    doc.edges.push({
      id: "ghost->t1",
      source: "ghost",
      target: "t1",
      type: "derivation",
    });
    return doc;
  }

  it("① P-253 补端点：帧带历史版本 ⇒ 不 adopt 帧版本；保存只用补端点 GET 的版本", async () => {
    const server = makeVersionedFetch();
    const client = new CanvasClient({ baseUrl: "http://test", fetchImpl: server.fetchImpl });
    const adoptSpy = vi.spyOn(client, "adoptCanvasVersion");
    const staleSpy = vi.spyOn(client, "markCanvasVersionStale");

    render(<HookHarness client={client} onController={(c) => (harness.controller = c)} />);
    await waitFor(() => expect(harness.controller).not.toBeNull());
    await current().load();
    await waitFor(() => expect(current().status).toBe("ready"));

    expect(current().updateNodeData("t1", { name: "本地草稿" })).toBe(true);

    // 盘上已经 V2（含 ghost）；帧只带那条边，且帧上版本是旧的 V1。
    server.setServer(docWithGhost(), V2);
    await act(async () => {
      await current().applyServerCanvasUpdate({
        sequence: 12,
        version: V1,
        addedNodes: [],
        addedEdges: [{ id: "ghost->t1", source: "ghost", target: "t1", type: "derivation" }],
        updatedNodes: [],
        removedEdgeIds: [],
      });
    });

    expect(adoptSpy).not.toHaveBeenCalled();
    expect(staleSpy).not.toHaveBeenCalled();

    expect(current().updateNodeData("t1", { name: "再改一笔" })).toBe(true);
    await waitFor(() => expect(server.saves.length).toBeGreaterThan(0), { timeout: 5_000 });
    // 补端点那一发 GET 的版本（V2）——不是帧上的 V1。
    expect(server.saves[server.saves.length - 1].baseVersion).toBe(V2);
  });

  it("② 悬空边补不回来：不 adopt、也不标过期（凭旧凭证 409 走横幅是安全出口）", async () => {
    const server = makeVersionedFetch();
    const client = new CanvasClient({ baseUrl: "http://test", fetchImpl: server.fetchImpl });
    const adoptSpy = vi.spyOn(client, "adoptCanvasVersion");
    const staleSpy = vi.spyOn(client, "markCanvasVersionStale");

    render(<HookHarness client={client} onController={(c) => (harness.controller = c)} />);
    await waitFor(() => expect(harness.controller).not.toBeNull());
    await current().load();
    await waitFor(() => expect(current().status).toBe("ready"));

    expect(current().updateNodeData("t1", { name: "本地草稿" })).toBe(true);

    // 盘上也没有 ghost ⇒ 端点补不回来，这条边不进图。
    server.setServer(canvasV1(), V2);
    await act(async () => {
      await current().applyServerCanvasUpdate({
        sequence: 13,
        version: V2,
        addedNodes: [],
        addedEdges: [{ id: "ghost->t1", source: "ghost", target: "t1", type: "derivation" }],
        updatedNodes: [],
        removedEdgeIds: [],
      });
    });

    expect(adoptSpy).not.toHaveBeenCalled();
    expect(staleSpy).not.toHaveBeenCalled();
  });
});
