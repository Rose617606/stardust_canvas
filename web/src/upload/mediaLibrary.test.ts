/** `mediaLibrary` 门面的接线单测 —— 三件口各自落在哪条路由上（URL 与方法是断言的全部）。
 *
 * 期望值出处：`API_PATHS` 表与资产面路由
 * （`assets.py` 的 `GET_ALL_ASSETS_PATH`）。
 */

import { describe, expect, it, vi } from "vitest";
import { createMediaLibrary } from "./mediaLibrary";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("createMediaLibrary", () => {
  it("三件口分别打到 GET /api/assets、POST /api/upload、POST /api/canvas/media-node", async () => {
    const calls: string[] = [];
    const fetchImpl = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${String(url)}`);
      if (String(url).endsWith("/api/assets")) {
        return jsonResponse(200, { assets: [{ id: "a1", path: "image/x.png", type: "image", name: "x.png" }] });
      }
      if (String(url).endsWith("/api/upload")) {
        return jsonResponse(201, { ok: true, path: "x.png", relative: "x.png", id: "a1" });
      }
      return jsonResponse(201, { nodeId: "n1", assetId: "a1", assetType: "image", reused: false });
    }) as unknown as typeof fetch;

    const library = createMediaLibrary({ baseUrl: "http://gw.test", fetchImpl });

    await library.listAssets("image");
    await library.uploadFile(new File(["x"], "x.png"));
    await library.createMediaNode({ assetPath: "x.png", position: { x: 1, y: 2 } });

    expect(calls).toEqual([
      "GET http://gw.test/api/assets",
      "POST http://gw.test/api/upload",
      "POST http://gw.test/api/canvas/media-node",
    ]);
  });
});
