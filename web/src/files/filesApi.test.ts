/** I 族二十条口的消费端 —— 期望值**全部来自后端原句**（不是从我们的实现反推）。
 *
 * 前端一侧的判据（纪律 #67②）：路径字符串只许住在客户端模块里，所以本文件断的是
 * **出去的那一发**（方法 / 路径 / 体 / 头），不是常量本身。
 *
 * 后端坐标（`<repo>/src/server/routers/`，逐条实读）：
 * - 写 9：`file_writes.py:65-73` 九个路径常量（装饰器行 :418/:431/:446/:466/:485/:500/:515/:530/:551）；
 * - 读 10：`files_read.py:298/:304/:311/:319/:339/:357/:391/:412/:418/:445`；
 * - by-id 1：`files_by_id.py:101`（`/files/id/{asset_id}`）。
 */

import { describe, expect, it, vi } from "vitest";
import {
  assetFileUrl,
  createFilesClient,
  filesContentPath,
  filesScanMediaPath,
  filesWorkspaceSummaryPath,
  localFileUrl,
} from "./filesApi";
import { ADOPT_IDEMPOTENCY_HEADER } from "./filesConstants";

interface RecordedCall {
  url: string;
  init: RequestInit | undefined;
}

/** 假 fetch：记下每一发，按路径回一份最小可用体。 */
function makeFetchStub(reply: (url: string) => unknown = () => ({})) {
  const calls: RecordedCall[] = [];
  const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(reply(url)), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  });
  return { calls, fetchImpl };
}

function bodyOf(call: RecordedCall): unknown {
  return call.init?.body === undefined ? undefined : JSON.parse(String(call.init.body));
}

function headersOf(call: RecordedCall): Record<string, string> {
  return (call.init?.headers ?? {}) as Record<string, string>;
}

/** 缺省基址空串＝相对路径（断路径本身那些用例用）；**基址回归那组必须给非空值**，
 * 否则 `"" + path` 与旧行为同形、测不出「没拼基址」这个缺陷（假绿的正是这一格）。 */
function makeClient(reply?: (url: string) => unknown, baseUrl = "") {
  const { calls, fetchImpl } = makeFetchStub(reply);
  const client = createFilesClient({ baseUrl, fetchImpl: fetchImpl as unknown as typeof fetch });
  return { calls, client };
}

describe("读面十条", () => {
  it("getWorkspace 打 GET /api/workspace", async () => {
    const { calls, client } = makeClient(() => ({ dir: "D:/ws" }));
    await expect(client.getWorkspace()).resolves.toEqual({ dir: "D:/ws" });
    expect(calls[0].url).toBe("/api/workspace");
    expect(calls[0].init?.method).toBe("GET");
  });

  it("setWorkspace 打 POST /api/workspace（无体）", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, dir: "D:/ws" }));
    await client.setWorkspace();
    expect(calls[0].url).toBe("/api/workspace");
    expect(calls[0].init?.method).toBe("POST");
    expect(calls[0].init?.body).toBeUndefined();
  });

  it("listFiles 只把有值的 type/sort 拼进查询串（urlWithParams 滤 undefined）", async () => {
    const { calls, client } = makeClient(() => ({ files: [], folders: [] }));
    await client.listFiles();
    // ★ 一处登记过的微差：无参数时本仓发尾随问号（`/api/files?`），而不是 `/api/files`。
    expect(calls[0].url).toBe("/api/files?");
    await client.listFiles({ type: "image", sort: "name" });
    expect(calls[1].url).toBe("/api/files?type=image&sort=name");
    await client.listFiles({ sort: "time" });
    expect(calls[2].url).toBe("/api/files?sort=time");
  });

  it("★ listFiles 把基址拼在路径前面（回归：不带基址在 5330 dev 上吃 SPA 的 index.html，看 200 实为 HTML）", async () => {
    const { calls, client } = makeClient(() => ({ files: [], folders: [] }), "/canvas-api");
    await client.listFiles({ type: "image" });
    expect(calls[0].url).toBe("/canvas-api/api/files?type=image");
  });

  it("scanMedia 的 dir 走 encodeURIComponent，limit 默认 3", async () => {
    const { calls, client } = makeClient(() => ({ files: [] }));
    await client.scanMedia("D:/a b");
    expect(calls[0].url).toBe("/api/files/scan-media?dir=D%3A%2Fa%20b&limit=3");
  });

  it("scanMedia 显式 limit 时带上它", async () => {
    const { calls, client } = makeClient(() => ({ files: [] }));
    await client.scanMedia("D:/ws", 5);
    expect(calls[0].url).toBe("/api/files/scan-media?dir=D%3A%2Fws&limit=5");
    // 缺省基址＝空串（相对路径）——那是给 `projects/projectMediaApi.ts` 那一支既有调用方留的形制。
    expect(filesScanMediaPath("D:/ws")).toBe("/api/files/scan-media?dir=D%3A%2Fws&limit=3");
  });

  it("★ scanMedia 把基址拼在路径前面（回归：同 listFiles 的假绿）", async () => {
    const { calls, client } = makeClient(() => ({ files: [] }), "/canvas-api");
    await client.scanMedia("D:/ws", 5);
    expect(calls[0].url).toBe("/canvas-api/api/files/scan-media?dir=D%3A%2Fws&limit=5");
    // 构造器本身也带基址（缺省空串＝相对路径，只服务既有调用方那一支，见件内头注）。
    expect(filesScanMediaPath("D:/ws", 5, "/canvas-api")).toBe(
      "/canvas-api/api/files/scan-media?dir=D%3A%2Fws&limit=5",
    );
  });

  it("workspaceSummary 打 GET /api/files/workspace-summary?dir=", async () => {
    const { calls, client } = makeClient(() => ({ counts: {} }));
    await client.workspaceSummary("D:/ws");
    expect(calls[0].url).toBe("/api/files/workspace-summary?dir=D%3A%2Fws");
    expect(calls[0].init?.method).toBe("GET");
    // 空基址：这条断的是路径与查询串本身（带基址的那一面另有专测）。
    expect(filesWorkspaceSummaryPath("D:/ws", "")).toBe(
      "/api/files/workspace-summary?dir=D%3A%2Fws",
    );
  });

  it("★ workspaceSummary 把基址拼在路径前面（回归：同 listFiles 的假绿）", async () => {
    const { calls, client } = makeClient(() => ({ counts: {} }), "/canvas-api");
    await client.workspaceSummary("D:/ws");
    expect(calls[0].url).toBe("/canvas-api/api/files/workspace-summary?dir=D%3A%2Fws");
    expect(filesWorkspaceSummaryPath("D:/ws", "/canvas-api")).toBe(
      "/canvas-api/api/files/workspace-summary?dir=D%3A%2Fws",
    );
  });

  it("mentionSearch 打 GET /api/files/mention-search（workspace 必填，q/limit 有值才带）", async () => {
    const { calls, client } = makeClient(() => ({ results: [] }));
    await client.mentionSearch({ workspace: "D:/ws" });
    expect(calls[0].url).toBe("/api/files/mention-search?workspace=D%3A%2Fws");
    await client.mentionSearch({ workspace: "D:/ws", q: "a b", limit: 10 });
    expect(calls[1].url).toBe(
      "/api/files/mention-search?workspace=D%3A%2Fws&q=a+b&limit=10",
    );
  });

  it("mentionSearch 读出 `{items, truncated}`（后端出网体，`files_read.py:383-388` → `mention_search.py:_search_entry`）", async () => {
    const item = { name: "a.txt", path: "sub/a.txt", kind: "text", score: 12 };
    const { client } = makeClient(() => ({ items: [item], truncated: true }));
    await expect(client.mentionSearch({ workspace: "D:/ws", q: "a" })).resolves.toEqual({
      items: [item],
      truncated: true,
    });
  });

  it("mentionSearch 的 items 不是数组时回空表（`readArrayField(data, \"items\")`，搜索框会话族打包产物中按函数名可搜——不抛、不猜）", async () => {
    const { client } = makeClient(() => ({ nope: 1 }));
    await expect(client.mentionSearch({ workspace: "D:/ws" })).resolves.toEqual({
      items: [],
      truncated: false,
    });
  });

  it("checkConflicts 打 POST /api/files/check-conflicts，体是 {items, targetDir}", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, conflicts: [] }));
    await client.checkConflicts({
      items: [{ name: "a.png", sourcePath: "C:/x/a.png", kind: "file" }],
      targetDir: "sub",
    });
    expect(calls[0].url).toBe("/api/files/check-conflicts");
    expect(calls[0].init?.method).toBe("POST");
    expect(bodyOf(calls[0])).toEqual({
      items: [{ name: "a.png", sourcePath: "C:/x/a.png", kind: "file" }],
      targetDir: "sub",
    });
  });

  it("checkConflicts 不传 targetDir 时体里没有这个键（缺省＝工作区根）", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, conflicts: [] }));
    await client.checkConflicts({ items: [{ name: "a.png" }] });
    expect(bodyOf(calls[0])).toEqual({ items: [{ name: "a.png" }] });
  });

  it("listDirs 打 GET /api/files/dirs", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, dirs: [] }));
    await client.listDirs();
    expect(calls[0].url).toBe("/api/files/dirs");
  });

  it("readContent 打 GET /api/files/content?path= 并把 {content} 拆开", async () => {
    const { calls, client } = makeClient(() => ({ content: "hi" }));
    await expect(client.readContent("a b.md")).resolves.toBe("hi");
    expect(calls[0].url).toBe("/api/files/content?path=a%20b.md");
    // 空基址：这条断的是 `%20`（encodeURIComponent）那一面（带基址的那一面另有专测）。
    expect(filesContentPath("a b.md", "")).toBe("/api/files/content?path=a%20b.md");
  });

  it("★ readContent 把基址拼在路径前面（回归：不带基址时 JSON.parse 吃到 index.html）", async () => {
    const { calls, client } = makeClient(() => ({ content: "hi" }), "/canvas-api");
    await expect(client.readContent("a b.md")).resolves.toBe("hi");
    expect(calls[0].url).toBe("/canvas-api/api/files/content?path=a%20b.md");
    expect(filesContentPath("a b.md", "/canvas-api")).toBe(
      "/canvas-api/api/files/content?path=a%20b.md",
    );
  });

  it("两个取用型 URL 是纯函数（不发网）；基址缺省＝同源代理前缀", () => {
    // 缺省基址是 `resolveGatewayBaseUrl()`（未配 env 时＝`/canvas-api`，vite 代理前缀）。
    expect(localFileUrl("D:/a b/x.png", "")).toBe("/api/local-file?path=D%3A%2Fa%20b%2Fx.png");
    expect(localFileUrl("x", "/canvas-api")).toBe("/canvas-api/api/local-file?path=x");
    // by-id：路径段整段 `encodeURIComponent`（逐字）。
    expect(assetFileUrl("a/b", "")).toBe("/files/id/a%2Fb");
    expect(assetFileUrl("id-1", "/canvas-api")).toBe("/canvas-api/files/id/id-1");
  });
});

describe("写面九条", () => {
  it("mkdir 打 POST /api/files/mkdir，体 {path}", async () => {
    const { calls, client } = makeClient(() => ({ ok: true }));
    await expect(client.mkdir("新建")).resolves.toEqual({ ok: true });
    expect(calls[0].url).toBe("/api/files/mkdir");
    expect(calls[0].init?.method).toBe("POST");
    expect(bodyOf(calls[0])).toEqual({ path: "新建" });
  });

  it("rename 打 POST /api/files/rename，体 {path, new_name}", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, new_path: "b.md", new_name: "b.md" }));
    await expect(client.rename("a.md", "b.md")).resolves.toEqual({
      ok: true,
      new_path: "b.md",
      new_name: "b.md",
    });
    expect(calls[0].url).toBe("/api/files/rename");
    expect(bodyOf(calls[0])).toEqual({ path: "a.md", new_name: "b.md" });
  });

  it("forkRename 打 POST /api/files/fork-rename", async () => {
    const { calls, client } = makeClient(() => ({ ok: true }));
    await client.forkRename("a.md", "副本");
    expect(calls[0].url).toBe("/api/files/fork-rename");
    expect(bodyOf(calls[0])).toEqual({ path: "a.md", new_name: "副本" });
  });

  it("move 打 POST /api/files/move，体 {paths, target}", async () => {
    const { calls, client } = makeClient(() => ({ ok: true }));
    await client.move(["a.md", "b.md"], "sub");
    expect(calls[0].url).toBe("/api/files/move");
    expect(bodyOf(calls[0])).toEqual({ paths: ["a.md", "b.md"], target: "sub" });
  });

  it("copy 打 POST /api/files/copy，体 {paths, target}", async () => {
    const { calls, client } = makeClient(() => ({ ok: true }));
    await client.copy(["a.md"], "sub");
    expect(calls[0].url).toBe("/api/files/copy");
    expect(bodyOf(calls[0])).toEqual({ paths: ["a.md"], target: "sub" });
  });

  it("duplicate 打 POST /api/files/duplicate，体 {paths} 并回 {duplicated}", async () => {
    const { calls, client } = makeClient(() => ({ duplicated: [{ src: "a", dst: "a 2" }] }));
    await expect(client.duplicate(["a.md"])).resolves.toEqual({
      duplicated: [{ src: "a", dst: "a 2" }],
    });
    expect(calls[0].url).toBe("/api/files/duplicate");
    expect(bodyOf(calls[0])).toEqual({ paths: ["a.md"] });
  });

  it("deleteFiles 打 POST /api/files/delete，体 {paths}", async () => {
    const { calls, client } = makeClient(() => ({ ok: true }));
    await client.deleteFiles(["a.md"]);
    expect(calls[0].url).toBe("/api/files/delete");
    expect(bodyOf(calls[0])).toEqual({ paths: ["a.md"] });
  });

  it("writeContent 打 PUT /api/files/content；unique 为真才带这个键（三元判据）", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, path: "a.txt" }));
    await client.writeContent({ path: "a.txt", content: "hi" });
    expect(calls[0].url).toBe("/api/files/content");
    expect(calls[0].init?.method).toBe("PUT");
    expect(bodyOf(calls[0])).toEqual({ path: "a.txt", content: "hi" });
    await client.writeContent({ path: "a.txt", content: "hi", unique: true });
    expect(bodyOf(calls[1])).toEqual({ path: "a.txt", content: "hi", unique: true });
    await client.writeContent({ path: "a.txt", content: "hi", unique: false });
    expect(bodyOf(calls[2])).toEqual({ path: "a.txt", content: "hi" });
  });

  it("writeContent 的 keepalive 只进 fetch init、不进请求体（P-418 卸载冲刷用）", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, path: "a.txt" }));
    await client.writeContent({ path: "a.txt", content: "hi" });
    // 普通保存（防抖路径）不带 keepalive——行为与改前逐字一致。
    expect(calls[0].init?.keepalive).toBeUndefined();

    await client.writeContent({ path: "a.txt", content: "hi", keepalive: true });
    expect(calls[1].init?.keepalive).toBe(true);
    // 后端写口是白名单 DTO：keepalive 不许漏进请求体。
    expect(bodyOf(calls[1])).toEqual({ path: "a.txt", content: "hi" });
  });

  it("adopt 打 POST /api/files/adopt，体 {paths, targetDir}；给了幂等键才带那根头", async () => {
    const { calls, client } = makeClient(() => ({ paths: [], adopted: [], errors: [] }));
    await client.adopt(["a.png"], "D:/ws");
    expect(calls[0].url).toBe("/api/files/adopt");
    expect(bodyOf(calls[0])).toEqual({ paths: ["a.png"], targetDir: "D:/ws" });
    expect(headersOf(calls[0])[ADOPT_IDEMPOTENCY_HEADER]).toBeUndefined();

    await client.adopt(["a.png"], "D:/ws", "3f2504e0-4f89-41d3-9a0c-0305e82c3301");
    expect(headersOf(calls[1])[ADOPT_IDEMPOTENCY_HEADER]).toBe(
      "3f2504e0-4f89-41d3-9a0c-0305e82c3301",
    );
  });
});

describe("失败面", () => {
  it("非 2xx 抛 FilesApiError，带状态码与后端 message", async () => {
    const fetchImpl = vi.fn(
      async () =>
        new Response(JSON.stringify({ code: "FILE_NOT_FOUND", message: "File not found: a.md" }), {
          status: 404,
          headers: { "content-type": "application/json" },
        }),
    );
    const client = createFilesClient({ baseUrl: "", fetchImpl: fetchImpl as unknown as typeof fetch });
    await expect(client.readContent("a.md")).rejects.toMatchObject({
      name: "FilesApiError",
      status: 404,
      code: "FILE_NOT_FOUND",
    });
  });

  it("基址拼在路径前面（生产走 /canvas-api 代理）", async () => {
    const { calls, fetchImpl } = makeFetchStub(() => ({ ok: true }));
    const client = createFilesClient({ baseUrl: "/canvas-api", fetchImpl: fetchImpl as unknown as typeof fetch });
    await client.mkdir("x");
    expect(calls[0].url).toBe("/canvas-api/api/files/mkdir");
  });
});
