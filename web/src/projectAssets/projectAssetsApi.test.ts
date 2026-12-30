/** P 族客户端 ＋ 常量层 —— 路径/方法/体/上限/文案逐条钉死。
 *
 * 期望值出处＝`src/server/routers/project_assets.py` 与后端服务层逐条实读；
 * 文案出处＝渲染端中文语言包（`B:` 行号）。
 */

import { describe, expect, it, vi } from "vitest";

import {
  ANCHOR_PROJECT_ASSET_API_PATH,
  PROJECT_ASSET_MENTION_SEARCH_API_PATH,
  PROJECT_ASSET_PROPAGATE_API_PATH,
  PROJECT_ASSETS_EMPTY,
  PROJECT_ASSETS_TAB_LABEL,
  TRACK_FILE_API_PATH,
  anchorProjectAssetPath,
  projectAssetMentionSearchPath,
  projectAssetPropagatePath,
  trackFilePath,
} from "./projectAssetsConstants";
import { ProjectAssetsApiError, createProjectAssetsClient } from "./projectAssetsApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("projectAssetsConstants：端点与文案", () => {
  it("四条端点逐字照后端", () => {
    expect(PROJECT_ASSET_MENTION_SEARCH_API_PATH).toBe("/api/files/project-asset-mention-search");
    expect(ANCHOR_PROJECT_ASSET_API_PATH).toBe("/api/files/anchor-project-asset");
    expect(PROJECT_ASSET_PROPAGATE_API_PATH).toBe("/api/files/project-asset-propagate");
    expect(TRACK_FILE_API_PATH).toBe("/api/files/track");
  });

  it("文案取中文表（页签／空态）", () => {
    expect(PROJECT_ASSETS_TAB_LABEL).toBe("项目资产");
    expect(PROJECT_ASSETS_EMPTY).toBe("当前项目还没有资产");
  });

  it("路径构造：q 编码；limit 给了才带（缺省是尾随空 —— 后端 limit 缺省 50）", () => {
    expect(projectAssetMentionSearchPath("猫", "http://gw")).toBe(
      "http://gw/api/files/project-asset-mention-search?q=%E7%8C%AB",
    );
    expect(projectAssetMentionSearchPath("猫", "http://gw", 20)).toBe(
      "http://gw/api/files/project-asset-mention-search?q=%E7%8C%AB&limit=20",
    );
    expect(anchorProjectAssetPath("http://gw")).toBe("http://gw/api/files/anchor-project-asset");
    expect(projectAssetPropagatePath("http://gw")).toBe("http://gw/api/files/project-asset-propagate");
    expect(trackFilePath("http://gw")).toBe("http://gw/api/files/track");
  });
});

describe("projectAssetsApi：提及搜索", () => {
  it("GET，回 {items, truncated}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { items: [{ name: "a.png", path: "a.png", kind: "image" }], truncated: true }),
    );
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.searchProjectAssetMentions("a", 20);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/project-asset-mention-search?q=a&limit=20");
    expect(init.method).toBe("GET");
    expect(result.items).toHaveLength(1);
    expect(result.truncated).toBe(true);
  });

  it("坏形状（数组）⇒ 抛，不静默当空数据", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, [1, 2]));
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.searchProjectAssetMentions("a")).rejects.toThrow(ProjectAssetsApiError);
  });
});

describe("projectAssetsApi：锚定", () => {
  it("POST `{items:[…]}`，201 回锚定行；errors 缺席时不补键", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, anchored: [{ path: ".stardust/project-assets/a.png", filename: "a.png" }] }),
    );
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.anchorProjectAssets([{ path: "D:/x/a.png" }]);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/anchor-project-asset");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ items: [{ path: "D:/x/a.png" }] });
    expect(result.anchored[0]?.filename).toBe("a.png");
    expect("errors" in result).toBe(false);
  });

  it("有错的一批：anchored 与 errors 同时回（逐条成败）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, {
        ok: true,
        anchored: [],
        errors: [{ path: "rel/x.png", error: "Path must be absolute" }],
      }),
    );
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.anchorProjectAssets([{ path: "rel/x.png" }]);
    expect(result.errors?.[0]?.error).toBe("Path must be absolute");
  });

  it("超过 100 条 ⇒ 本地就拒（DTO 的 MaxSize）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true, anchored: [] }));
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    const tooMany = Array.from({ length: 101 }, (_, index) => ({ path: `D:/x/${index}.png` }));
    await expect(client.anchorProjectAssets(tooMany)).rejects.toThrow(/no more than 100/);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});

describe("projectAssetsApi：传播（渲染端零消费者，客户端补齐）", () => {
  it("POST `{events:[…]}`，201 回五键计数器", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, relinked: 1, rekeyed: 0, removed: 2, noop: 0, failed: 0 }),
    );
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.propagateProjectAssetEvents([
      { type: "deleted", assetId: "a1", projectFolderName: "p" },
    ]);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/project-asset-propagate");
    expect(JSON.parse(String(init.body))).toEqual({
      events: [{ type: "deleted", assetId: "a1", projectFolderName: "p" }],
    });
    expect(result.removed).toBe(2);
  });

  it("事件类型不在三类里 ⇒ 本地就拒（`IsIn` 那句逐字）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true }));
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    await expect(
      client.propagateProjectAssetEvents([
        { type: "nope" as unknown as "deleted", assetId: "a1", projectFolderName: "p" },
      ]),
    ).rejects.toThrow(/content-replaced, deleted, rekeyed/);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});

describe("projectAssetsApi：登记（track）", () => {
  it("POST `{path}`，201 回资产行", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, {
        ok: true,
        id: "as-1",
        path: "out/x.png",
        type: "image",
        metadata: { model: "imported" },
      }),
    );
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.trackFile("out/x.png");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/track");
    expect(JSON.parse(String(init.body))).toEqual({ path: "out/x.png" });
    expect(result.id).toBe("as-1");
  });

  it("description 给了才进体（DTO 白名单只有两键）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, id: "as-1", path: "x", type: "text", metadata: {} }),
    );
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    await client.trackFile("x", "备注");
    const [ , init ] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      path: "x",
      description: "备注",
    });
  });

  it("空路径 ⇒ 本地就拒（`path should not be empty`）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true }));
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.trackFile("")).rejects.toThrow(/should not be empty/);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("文件不在 ⇒ 404 带 code FILE_NOT_FOUND", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, { code: "FILE_NOT_FOUND", message: "File not found: nope.png" }),
    );
    const client = createProjectAssetsClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.trackFile("nope.png")).rejects.toMatchObject({
      status: 404,
      code: "FILE_NOT_FOUND",
    });
  });
});

describe("projectAssetsApi：网络层", () => {
  it("fetch 直接抛 ⇒ status 0", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("boom");
    });
    const client = createProjectAssetsClient({
      baseUrl: "http://gw",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(client.searchProjectAssetMentions("a")).rejects.toMatchObject({ status: 0 });
  });

  it("baseUrl 缺失 ⇒ 构造期就抛", () => {
    expect(() => createProjectAssetsClient({ baseUrl: "" })).toThrow(/baseUrl/);
  });
});
