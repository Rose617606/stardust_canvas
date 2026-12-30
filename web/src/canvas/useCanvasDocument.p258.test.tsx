/** P-258 红测（e1）：收到「无 version 的 canvas_updated」后，保存必须带当前版本。
 *
 * 现场（E73）：生成完成前 4s 到达 `canvas_updated`（sequence=12、新增节点/边），
 * 但帧里**没有 version**；前端合并后下一次保存仍带旧 base（`a202c5f5…`），
 * 而盘上当前是 `c314416d…` ⇒ 409 `CANVAS_STALE_VERSION_REJECTED`。
 *
 * 本测只钉可观察契约：帧到达并合并后，下一次 POST /api/canvas 的
 * `x-stardust-canvas-base-version` 必须是服务端**当前**版本（V2），不是载入时的 V1。
 * 修法不限：帧带版本则采纳；不带/没收到则保存前主动取一次版本。
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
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
const V3 = "c".repeat(64);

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
  body: CanvasFile;
}

function makeVersionedFetch() {
  let serverDoc = canvasV1();
  let serverVersion = V1;
  const saves: RecordedSave[] = [];

  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (!url.includes(CANVAS_API_PATH)) {
      return new Response("not found", { status: 404 });
    }
    if (method === "GET") {
      return new Response(JSON.stringify(serverDoc), {
        status: 200,
        headers: { [CANVAS_VERSION_HEADER]: serverVersion },
      });
    }
    const headers = new Headers(init?.headers);
    saves.push({
      baseVersion: headers.get(CANVAS_BASE_VERSION_HEADER) ?? undefined,
      body: JSON.parse(String(init?.body)) as CanvasFile,
    });
    return new Response(JSON.stringify({ ok: true }), {
      status: 201,
      headers: { [CANVAS_VERSION_HEADER]: serverVersion },
    });
  }) as typeof fetch;

  return {
    fetchImpl,
    saves,
    // 服务端生成完成：盘上变 V2；下一发 GET 会带回 V2。
    publishServerChange(): void {
      serverDoc = canvasV2();
      serverVersion = V2;
    },
    // ★ 复红（E76 0.3.2）：服务端帧后**物化推版**（产物落盘又写一笔），
    // 且**不补发帧**——客户端手里的帧版本（V2）发出来就已经旧了（服务端 V3）。
    bumpAfterFrame(): void {
      serverVersion = V3;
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

async function mount(client: CanvasClient): Promise<void> {
  harness.controller = null;
  render(<HookHarness client={client} onController={(c) => (harness.controller = c)} />);
  await waitFor(() => expect(harness.controller).not.toBeNull());
  await current().load();
  await waitFor(() => expect(current().status).toBe("ready"));
}

beforeEach(() => {
  harness.controller = null;
});

afterEach(() => {
  cleanup();
});

describe("P-258：无 version 帧之后保存必须带当前版本", () => {
  it("帧到达（无 version）并合并后，下一发保存 base 应为 V2，不是载入时的 V1", async () => {
    const server = makeVersionedFetch();
    const client = new CanvasClient({ baseUrl: "http://test", fetchImpl: server.fetchImpl });
    await mount(client);

    // 脏页：增量合并只对脏页生效（干净页会整份重取，另有路径）。
    expect(current().updateNodeData("t1", { name: "本地草稿" })).toBe(true);

    // 服务端生成完成：盘上已 V2；帧只带 sequence/节点/边，没有 version。
    server.publishServerChange();
    await act(async () => {
      await current().applyServerCanvasUpdate({
        sequence: 12,
        addedNodes: canvasV2().nodes.slice(1),
        addedEdges: canvasV2().edges,
        updatedNodes: [],
        removedEdgeIds: [],
      });
    });

    // 合并后用户再动一笔，触发常规保存（防抖 80ms）。
    expect(current().updateNodeData("t1", { name: "再改一笔" })).toBe(true);
    await waitFor(() => expect(server.saves.length).toBeGreaterThan(0), { timeout: 5_000 });

    const last = server.saves[server.saves.length - 1];
    expect(last.baseVersion, "P-258：帧后保存仍带旧 base（应取当前 V2）").toBe(V2);
  });

  it("★复红（E76 0.3.2）：帧带 version 已采纳，但服务端帧后物化推版（无后续帧）⇒ 保存 base 必须是服务端当前版，不是帧上那版", async () => {
    const server = makeVersionedFetch();
    const client = new CanvasClient({ baseUrl: "http://test", fetchImpl: server.fetchImpl });
    await mount(client);

    // 脏页：让下一笔走常规（增量）保存。
    expect(current().updateNodeData("t1", { name: "本地草稿" })).toBe(true);

    // 生成完成：帧带 version=V2（修复①形态，E76 实测 seq13 帧键含 version）⇒ 客户端采纳。
    server.publishServerChange();
    await act(async () => {
      await current().applyServerCanvasUpdate({
        sequence: 13,
        addedNodes: canvasV2().nodes.slice(1),
        addedEdges: canvasV2().edges,
        updatedNodes: [],
        removedEdgeIds: [],
        version: V2,
      });
    });

    // E76 决定性现场：产物物化在服务端**又推了一版**且**没有后续帧**
    // （全程仅 2 帧）——帧上那张凭证发出来就旧了。
    server.bumpAfterFrame();

    // 用户再动一笔 → 常规保存。契约：base 必须是服务端**当前**版 V3
    //（保存前取版本兜底），不是帧上的 V2（现网即 409 STALE）。
    expect(current().updateNodeData("t1", { name: "再改一笔" })).toBe(true);
    await waitFor(() => expect(server.saves.length).toBeGreaterThan(0), { timeout: 5_000 });

    const last = server.saves[server.saves.length - 1];
    expect(last.baseVersion, "P-258 复红：保存带帧上历史版本 V2（服务端已 V3，应保存前取当前版）").toBe(V3);
  });
});
