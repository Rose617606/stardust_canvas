/** `uploadApi`（H1 五条口的传输面）的单测 —— 期望值全部来自实跑。
 *
 * 坐标：`G:行号` = 实读压缩归档的行号（`split("\n")` 数行，纪律 #63）。
 * 期望值的出处逐条写在断言旁：
 * - upload：`uploadFile`/ `uploadCanvasReferenceFile`；
 * - commit：`commitFiles`+ `uploadCommitResponse` 形状闸；
 * - finalize：`acknowledgeUploadCommit`；
 * - abort：`requestUploadCommitAbort`；
 * - staging delete：`requestStagedFileDeletion`；
 * - 稳定 operationId：`stableUploadCommitOperationId`。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { createUploadClient, stableUploadCommitOperationId } from "./uploadApi";
import type { HeicPreviewOutcome } from "../misc/miscApi";

const BASE_URL = "http://gw.test";

interface Recorded {
  url: string;
  init: RequestInit;
}

/** 假 fetch：记请求、按脚本回响应。**夹具只走被测那条路**（不替被测塞实现）。 */
function fakeFetch(responder: (recorded: Recorded) => Response | Promise<Response>) {
  const recorded: Recorded[] = [];
  const fetchImpl = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const entry = { url: String(url), init: init ?? {} };
    recorded.push(entry);
    return responder(entry);
  });
  return { fetchImpl: fetchImpl as unknown as typeof fetch, recorded };
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeClient(responder: (recorded: Recorded) => Response | Promise<Response>) {
  const { fetchImpl, recorded } = fakeFetch(responder);
  return { client: createUploadClient({ baseUrl: BASE_URL, fetchImpl }), recorded };
}

describe("uploadApi · POST /api/upload", () => {
  it("直传：FormData 带 file（文件名照传），**不带** staging", async () => {
    const { client, recorded } = makeClient(() =>
      jsonResponse(201, { ok: true, path: "photo.png", relative: "photo.png", id: "asset-1" }),
    );
    const file = new File(["x"], "photo.png", { type: "image/png" });

    const result = await client.uploadFile(file);

    expect(recorded[0].url).toBe(`${BASE_URL}/api/upload`);
    expect(recorded[0].init.method).toBe("POST");
    const form = recorded[0].init.body as FormData;
    expect(form.get("file")).toBeInstanceOf(File);
    expect((form.get("file") as File).name).toBe("photo.png");
    expect(form.get("staging")).toBeNull();
    expect(result).toEqual({
      path: "photo.png",
      relative: "photo.png",
      staged: false,
      assetId: "asset-1",
      enrollError: undefined,
    });
  });

  it("staging: true → 表单多一格 staging=true", async () => {
    const { client, recorded } = makeClient(() =>
      jsonResponse(201, { ok: true, path: ".tmp/a.png", relative: ".tmp/a.png", staged: true }),
    );

    const result = await client.uploadFile(new File(["x"], "a.png"), { staging: true });

    const form = recorded[0].init.body as FormData;
    expect(form.get("staging")).toBe("true");
    expect(result.staged).toBe(true);
    expect(result.assetId).toBeUndefined();
  });

  it("2xx 但回执里没有 relative：当场抛（的 `missing relative path`）", async () => {
    const { client } = makeClient(() => jsonResponse(201, { ok: true }));

    await expect(client.uploadFile(new File(["x"], "a.png"))).rejects.toThrow(/missing relative path/);
  });

  it("非 2xx：读 `{code|error_code, message|error}` 两格", async () => {
    const { client } = makeClient(() =>
      jsonResponse(413, { code: "PAYLOAD_TOO_LARGE", message: "File too large" }),
    );

    await expect(client.uploadFile(new File(["x"], "big.mp4"))).rejects.toMatchObject({
      name: "UploadApiError",
      status: 413,
      code: "PAYLOAD_TOO_LARGE",
      message: "File too large",
    });
  });

  it("网络层直接抛：包成 status 0（不静默）", async () => {
    const { client } = makeClient(() => {
      throw new TypeError("Failed to fetch");
    });

    await expect(client.uploadFile(new File(["x"], "a.png"))).rejects.toMatchObject({
      status: 0,
      code: undefined,
    });
  });
});

describe("uploadApi · HEIC 自动转 JPEG（P-310）", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  /** 对象 URL 的读取走**全局 fetch**（它不是网关请求，不进注入的 fetchImpl）。
   *  同时把 `URL.revokeObjectURL` 换成可断言的桩（jsdom 没有这个 API）。 */
  function stubObjectUrl(blob: Blob) {
    // jsdom 的 Blob 与 undici 的 Response 不同源：`new Response(jsdomBlob)` 会把体
    // 变成 "[Object Blob]" 字符串。所以给 Response 形状的桩（同 `miscApi.test.ts`）。
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      blob: async () => blob,
    }) as unknown as Response);
    vi.stubGlobal("fetch", fetchMock);
    const revoke = vi.fn();
    Object.defineProperty(URL, "revokeObjectURL", {
      value: revoke,
      configurable: true,
      writable: true,
    });
    return { fetchMock, revoke };
  }

  function makeHeicClient(
    previewHeic: (filename: string, bytes: ArrayBuffer | Blob) => Promise<HeicPreviewOutcome>,
    responder: (recorded: Recorded) => Response | Promise<Response> = () =>
      jsonResponse(201, { ok: true, relative: "photo.jpg" }),
  ) {
    const { fetchImpl, recorded } = fakeFetch(responder);
    return {
      client: createUploadClient({ baseUrl: BASE_URL, fetchImpl, heicPreview: previewHeic }),
      recorded,
    };
  }

  it("HEIC 文件 ⇒ 转换器一次（原名＋原字节）；上传 FormData 里是 .jpg / image/jpeg", async () => {
    const jpegBytes = new Uint8Array([0xff, 0xd8, 0xff, 0xe0]);
    const { fetchMock, revoke } = stubObjectUrl(new Blob([jpegBytes], { type: "image/jpeg" }));
    const previewHeic = vi.fn(
      async (_filename: string, _bytes: ArrayBuffer | Blob) =>
        ({ ok: true as const, url: "blob:heic-1" }),
    );
    const { client, recorded } = makeHeicClient(previewHeic);
    const file = new File(["heic-bytes"], "photo.heic", { type: "image/heic" });

    const result = await client.uploadFile(file);

    expect(previewHeic).toHaveBeenCalledTimes(1);
    expect(previewHeic.mock.calls[0]?.[0]).toBe("photo.heic");
    const passedBytes = previewHeic.mock.calls[0]?.[1] as ArrayBuffer | Blob;
    const passedView =
      passedBytes instanceof Blob
        ? new Uint8Array(await passedBytes.arrayBuffer())
        : new Uint8Array(passedBytes);
    expect(passedView).toEqual(new Uint8Array(await file.arrayBuffer()));
    expect(fetchMock).toHaveBeenCalledWith("blob:heic-1");
    expect(revoke).toHaveBeenCalledWith("blob:heic-1");

    expect(recorded).toHaveLength(1);
    const form = recorded[0].init.body as FormData;
    const sent = form.get("file") as File;
    expect(sent.name).toBe("photo.jpg");
    expect(sent.type).toBe("image/jpeg");
    expect(new Uint8Array(await sent.arrayBuffer())).toEqual(jpegBytes);
    expect(result.relative).toBe("photo.jpg");
  });

  it("转换失败 ⇒ 拒绝（消息含 `HEIC 转换失败：` ＋ 服务端原话），且**不发上传请求**", async () => {
    const previewHeic = vi.fn(async () => ({
      ok: false as const,
      message: "HEIC conversion failed: sharp: …",
    }));
    const { client, recorded } = makeHeicClient(previewHeic);

    await expect(
      client.uploadFile(new File(["x"], "a.heic", { type: "image/heic" })),
    ).rejects.toThrow("HEIC 转换失败：HEIC conversion failed: sharp: …");
    expect(recorded).toHaveLength(0);
  });

  it("非 HEIC ⇒ 转换器零调用、零额外请求；上传文件原名原类型", async () => {
    const previewHeic = vi.fn(async () => ({ ok: true as const, url: "blob:never" }));
    const { client, recorded } = makeHeicClient(previewHeic);
    const file = new File(["png"], "photo.png", { type: "image/png" });

    await client.uploadFile(file);

    expect(previewHeic).not.toHaveBeenCalled();
    expect(recorded).toHaveLength(1);
    const sent = (recorded[0].init.body as FormData).get("file") as File;
    expect(sent.name).toBe("photo.png");
    expect(sent.type).toBe("image/png");
  });
});

describe("uploadApi · POST /api/upload/commit", () => {
  const PATHS = ["a.png", "b.mp4"];

  it("出网恰好三键（contextPaths 空时不带）；回执按 from→to 逐条校验", async () => {
    const { client, recorded } = makeClient(() =>
      jsonResponse(201, {
        committed: [
          { from: "a.png", to: "image/a.png" },
          { from: "b.mp4", to: "video/b.mp4" },
        ],
      }),
    );

    const result = await client.commitFiles(PATHS, "op-1");

    expect(recorded[0].url).toBe(`${BASE_URL}/api/upload/commit`);
    expect(recorded[0].init.method).toBe("POST");
    expect(JSON.parse(String(recorded[0].init.body))).toEqual({
      paths: PATHS,
      operationId: "op-1",
    });
    expect(result.committed).toEqual([
      { from: "a.png", to: "image/a.png" },
      { from: "b.mp4", to: "video/b.mp4" },
    ]);
  });

  it("contextPaths 非空才带上", async () => {
    const { client, recorded } = makeClient(() => jsonResponse(201, { committed: [{ from: "a.png", to: "a.png" }] }));

    await client.commitFiles(["a.png"], "op-1", ["a.png"]);

    expect(JSON.parse(String(recorded[0].init.body))).toEqual({
      paths: ["a.png"],
      operationId: "op-1",
      contextPaths: ["a.png"],
    });
  });

  it("回执条数/覆盖对不上：抛「invalid upload commit response」", async () => {
    const { client } = makeClient(() => jsonResponse(201, { committed: [{ from: "a.png", to: "x" }] }));

    await expect(client.commitFiles(PATHS, "op-1")).rejects.toThrow(/invalid upload commit response/);
  });

  it("422 + error_code=UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED：单独一个错误类型", async () => {
    const { client } = makeClient(() =>
      jsonResponse(422, {
        statusCode: 422,
        error: "Unprocessable Entity",
        message: "workspace filesystem does not support safe attachment publishing",
        error_code: "UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED",
      }),
    );

    await expect(client.commitFiles(PATHS, "op-1")).rejects.toMatchObject({
      name: "UploadCommitUnsupportedError",
      status: 422,
      code: "UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED",
    });
  });
});

describe("uploadApi · finalize / abort / staging delete", () => {
  it("finalize：ok → acknowledged；404/410 → terminal；其它非 2xx → retry", async () => {
    const ok = makeClient(() => jsonResponse(201, { ok: true }));
    await expect(ok.client.finalizeCommit("op-1")).resolves.toBe("acknowledged");
    expect(ok.recorded[0].url).toBe(`${BASE_URL}/api/upload/commit/finalize`);
    expect(JSON.parse(String(ok.recorded[0].init.body))).toEqual({ operationId: "op-1" });

    const gone = makeClient(() => jsonResponse(404, { code: "NOT_FOUND" }));
    await expect(gone.client.finalizeCommit("op-1")).resolves.toBe("terminal");

    const broken = makeClient(() => jsonResponse(500, { code: "INTERNAL_ERROR" }));
    await expect(broken.client.finalizeCommit("op-1")).resolves.toBe("retry");
  });

  it("abort：空 paths 不发网；ok → aborted；409 → pending；网络抛 → pending", async () => {
    const empty = makeClient(() => jsonResponse(201, { ok: true }));
    await expect(empty.client.abortCommit("op-1", [])).resolves.toBe("aborted");
    expect(empty.recorded).toHaveLength(0);

    const ok = makeClient(() => jsonResponse(201, { ok: true }));
    await expect(ok.client.abortCommit("op-1", ["image/a.png"])).resolves.toBe("aborted");
    expect(JSON.parse(String(ok.recorded[0].init.body))).toEqual({
      operationId: "op-1",
      paths: ["image/a.png"],
    });

    const pending = makeClient(() => jsonResponse(409, { code: "PUBLICATION_PENDING" }));
    await expect(pending.client.abortCommit("op-1", ["image/a.png"])).resolves.toBe("pending");

    const network = makeClient(() => {
      throw new TypeError("Failed to fetch");
    });
    await expect(network.client.abortCommit("op-1", ["image/a.png"])).resolves.toBe("pending");
  });

  it("★ abort 的失败面**永不回抛**：非 409 的非 2xx（500）也回 pending（throw 写在 try 内、被自家 catch 接住）", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const internal = makeClient(() => jsonResponse(500, { code: "INTERNAL_ERROR" }));

      await expect(internal.client.abortCommit("op-1", ["image/a.png"])).resolves.toBe("pending");
      // 原句：非 409 才打那句 warn（409 那一格不吵）。
      expect(warn).toHaveBeenCalledTimes(1);
      expect(String(warn.mock.calls[0]?.[0])).toContain("500");

      const conflict = makeClient(() => jsonResponse(409, { code: "PUBLICATION_PENDING" }));
      await conflict.client.abortCommit("op-1", ["image/a.png"]);
      expect(warn).toHaveBeenCalledTimes(1); // 409 不再加一条
    } finally {
      warn.mockRestore();
    }
  });

  it("staging delete：POST {paths}；失败**吞掉**（best-effort）", async () => {
    const ok = makeClient(() => jsonResponse(201, { ok: true }));
    await ok.client.deleteStagedFiles(["image/a.png"]);
    expect(ok.recorded[0].url).toBe(`${BASE_URL}/api/upload/staging/delete`);
    expect(JSON.parse(String(ok.recorded[0].init.body))).toEqual({ paths: ["image/a.png"] });

    const bad = makeClient(() => jsonResponse(500, { code: "INTERNAL_ERROR" }));
    await expect(bad.client.deleteStagedFiles(["image/a.png"])).resolves.toBeUndefined();

    const empty = makeClient(() => jsonResponse(201, { ok: true }));
    await empty.client.deleteStagedFiles([]);
    expect(empty.recorded).toHaveLength(0);
  });
});

describe("uploadApi · listAssets", () => {
  it("GET /api/assets → 只要该类型的行（实测值：本用例的三行）", async () => {
    const { client, recorded } = makeClient(() =>
      jsonResponse(200, {
        assets: [
          { id: "a1", path: "image/b.png", type: "image", name: "b.png" },
          { id: "a2", path: "video/c.mp4", type: "video", name: "c.mp4" },
        ],
      }),
    );

    await expect(client.listAssets("image")).resolves.toEqual([
      { assetId: "a1", path: "image/b.png", name: "b.png" },
    ]);
    expect(recorded[0].url).toBe(`${BASE_URL}/api/assets`);
  });
});

describe("uploadApi · stableUploadCommitOperationId", () => {
  it("SHA-256(JSON.stringify(paths)) 前 16 字节 → 两行面罩 → UUID 形状", async () => {
    // 期望值是**实跑值**：`hashlib.sha256('["a.png","b.mp4"]')` 前 16 字节套同一套位运算
    // （面罩写的是十进制 80 / 128 ⇒ 版本位落 5、变体位落 8；后端形状闸收版本位 [1-8]，
    // `canvas/upload_commit.py:73-77`）。
    await expect(stableUploadCommitOperationId(["a.png", "b.mp4"])).resolves.toBe(
      "1af783c9-67e1-5222-8447-3953c25c05c5",
    );
  });

  it("同一批路径两次调用同值（stable 这个名字的含义）", async () => {
    const first = await stableUploadCommitOperationId(["a.png", "b.mp4"]);
    const second = await stableUploadCommitOperationId(["a.png", "b.mp4"]);
    expect(first).toBe(second);
  });
});

describe("uploadApi · H2/H3 导入两口", () => {
  it("importExternal：POST /api/files/import-external {paths}；回执只留带非空 id＋path 的行（按真值 filter）", async () => {
    const { client, recorded } = makeClient(() =>
      jsonResponse(201, {
        ok: true,
        imported: [
          { id: "a1", path: "photo.png", type: "image" },
          { id: "", path: "bad.png" }, // id 空 → 丢
          { id: "a2", path: "" }, // path 空 → 丢
        ],
      }),
    );

    const result = await client.importExternal(["D:\pics\photo.png"]);

    expect(recorded[0].url).toBe(`${BASE_URL}/api/files/import-external`);
    expect(recorded[0].init.method).toBe("POST");
    expect(JSON.parse(String(recorded[0].init.body))).toEqual({ paths: ["D:\pics\photo.png"] });
    expect(result).toEqual({ imported: [{ assetId: "a1", path: "photo.png", url: undefined }], errors: [] });
  });

  it("importExternal：空表不发网", async () => {
    const { client, recorded } = makeClient(() => jsonResponse(201, { ok: true, imported: [] }));
    await expect(client.importExternal([])).resolves.toEqual({ imported: [], errors: [] });
    expect(recorded).toHaveLength(0);
  });

  it("importExternal：逐条失败读进 errors[]（200 照回，不炸批）", async () => {
    const { client } = makeClient(() =>
      jsonResponse(201, {
        ok: true,
        imported: [],
        errors: [{ path: "D:\pics\gone.png", error: "No such file or directory" }],
      }),
    );

    await expect(client.importExternal(["D:\pics\gone.png"])).resolves.toEqual({
      imported: [],
      errors: [{ path: "D:\pics\gone.png", error: "No such file or directory" }],
    });
  });

  it("importUrls：POST /api/files/import-url {urls}；回执带来源 url（后端契约 files_import.import_urls）", async () => {
    const { client, recorded } = makeClient(() =>
      jsonResponse(201, {
        ok: true,
        imported: [{ url: "https://example.com/a.png", id: "a9", path: "a.png", type: "image" }],
      }),
    );

    const result = await client.importUrls(["https://example.com/a.png"]);

    expect(recorded[0].url).toBe(`${BASE_URL}/api/files/import-url`);
    expect(JSON.parse(String(recorded[0].init.body))).toEqual({ urls: ["https://example.com/a.png"] });
    expect(result.imported).toEqual([
      { assetId: "a9", path: "a.png", url: "https://example.com/a.png" },
    ]);
  });

  it("importUrls：非 2xx 读 {code,message}；2xx 形状不对当场抛", async () => {
    const bad = makeClient(() => jsonResponse(400, { code: "INVALID_REQUEST", message: "urls must not be empty" }));
    await expect(bad.client.importUrls(["http://x"])).rejects.toMatchObject({
      status: 400,
      code: "INVALID_REQUEST",
      message: "urls must not be empty",
    });

    const shape = makeClient(() => jsonResponse(201, { ok: true }));
    await expect(shape.client.importUrls(["http://x"])).rejects.toThrow(/shape mismatch/);
  });
});
