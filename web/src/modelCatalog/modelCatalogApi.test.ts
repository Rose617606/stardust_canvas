/** 模型目录客户端（B6）—— 八条口的路径/方法/体逐条钉死。
 *
 * 期望值出处＝`model_catalog.py` 的逐条实读（模块头两张表 ＋ 各路由 docstring）：
 * - `GET /api/models`、`GET /api/v1/models/config` → 200（五键对象）
 * - `GET /api/models/image`、`/video`、`/api/mention-models`、`/api/models/speech` → 200（裸数组）
 * - `GET /api/v1/models/concurrency/limits` → 200 `{items:[{model,total_concurrency}]}`
 * - `POST /api/v1/models/concurrency/usage` → **201** `{items:[{model,used_concurrency}]}`
 */

import { describe, expect, it, vi } from "vitest";
import { createModelCatalogClient, ModelCatalogApiError } from "./modelCatalogApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("modelCatalogApi：八条口逐条", () => {
  it("目录：GET /api/models（五键对象原样）", async () => {
    const body = {
      imageModels: [{ id: "g-image-2", name: "图像 2" }],
      videoModels: [],
      audioModels: [],
      textModels: [],
      defaultTextModelId: "",
    };
    const fetchImpl = vi.fn(async () => jsonResponse(200, body));
    const client = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl });
    const catalog = await client.catalog();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/models");
    expect(init.method).toBe("GET");
    expect(catalog.imageModels[0]?.id).toBe("g-image-2");
  });

  it("config 别名：GET /api/v1/models/config", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        imageModels: [],
        videoModels: [],
        audioModels: [],
        textModels: [],
        defaultTextModelId: "t",
      }),
    );
    const client = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl });
    await client.catalogConfig();
    const [url] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/v1/models/config");
  });

  it("三张媒体表＋语音：四条裸数组口各打各的路径", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, []));
    const client = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl });
    await client.imageModels();
    await client.videoModels();
    await client.speechModels();
    const calls = fetchImpl.mock.calls as unknown as [string, RequestInit][];
    expect(calls[0][0]).toBe("http://gw/api/models/image");
    expect(calls[1][0]).toBe("http://gw/api/models/video");
    expect(calls[2][0]).toBe("http://gw/api/models/speech");
  });

  it("提及表：GET /api/mention-models（九键条目原样）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, [
        {
          id: "g-image-2",
          type: "image",
          display_name: "图像 2",
          model_name: "g-image-2",
          mention_name: "g-image-2",
          description: "",
          icon_url: "",
          visibility: "",
          series_id: "g-image-2",
        },
      ]),
    );
    const client = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl });
    const rows = await client.mentionModels();
    const [url] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/mention-models");
    expect(rows[0]?.mention_name).toBe("g-image-2");
  });

  it("并发上限：GET /api/v1/models/concurrency/limits", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { items: [{ model: "g-image-2", total_concurrency: 10 }] }),
    );
    const client = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl });
    const limits = await client.concurrencyLimits();
    const [url] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/v1/models/concurrency/limits");
    expect(limits.items[0]?.total_concurrency).toBe(10);
  });

  it("并发占用：POST /api/v1/models/concurrency/usage（体＝{models[]}；201）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { items: [{ model: "g-image-2", used_concurrency: 1 }] }),
    );
    const client = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl });
    const usage = await client.concurrencyUsage(["g-image-2"]);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/v1/models/concurrency/usage");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ models: ["g-image-2"] });
    expect(usage.items[0]?.used_concurrency).toBe(1);
  });

  it("★ 失败不静默：非 2xx 抛 ModelCatalogApiError；连不上＝status 0", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(500, { code: "INTERNAL_ERROR", message: "x" }));
    const client = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.catalog()).rejects.toBeInstanceOf(ModelCatalogApiError);

    const boom = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    const client2 = createModelCatalogClient({ baseUrl: "http://gw", fetchImpl: boom });
    await expect(client2.imageModels()).rejects.toMatchObject({ status: 0 });
  });
});
