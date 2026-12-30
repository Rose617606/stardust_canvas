/** 项目归档客户端（B11 · N 族两条用户口）—— 路径/方法/体逐条钉死。
 *
 * 期望值出处＝`src/server/routers/project_archive.py` 逐条实读（自创面两条，
 * `:620-709`）：
 * - `POST /api/projects/archive/export-zip` 体 `{destPath?}` → **200**
 *   `{filePath, size, opencodeSessionCount, dedupAliasCount}`（`export_zip_route`）
 * - `POST /api/projects/archive/import-zip` 体 `{zipPath, destDir?}` → **200**
 *   解包器七键（含 `targetDir`；`import_zip_route`）
 *
 * ★ 两条都是**自创面**（网关没有这两条路由；对位桌面端 `exportProjectToZip`／
 * `importProjectFromZip`）——成功码 **200** 不是 201。
 * ★ 体是**宽收**（无 DTO whitelist、多余键忽略），但 `destPath`/`destDir` 给了就必须
 * 是**非空字符串**（给了空串服务端回 400 `should not be empty`）⇒ 客户端空串不发键。
 */

import { describe, expect, it, vi } from "vitest";
import { ArchiveApiError, createArchiveClient } from "./archiveApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const EXPORT_RESULT = {
  filePath: "D:/workspace/e2e-ws-1009-2026-10-11-14-00-00.zip",
  size: 2048,
  opencodeSessionCount: 0,
  dedupAliasCount: 0,
};

const IMPORT_RESULT = {
  targetDir: "D:/workspace/demo-2",
  name: "demo-2",
  originalName: "demo",
  opencodeSessionCount: 0,
  expectedOpencodeSessionCount: 0,
  opencodeImportError: null,
  rematerializedAliasCount: 0,
};

describe("archiveApi：两条 zip 口逐条", () => {
  it("导出：POST /api/projects/archive/export-zip（不给落点 ⇒ 体里不带 destPath 键）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, EXPORT_RESULT));
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.exportProjectZip();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/projects/archive/export-zip");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({});
    expect(result.filePath).toBe(EXPORT_RESULT.filePath);
    expect(result.size).toBe(2048);
  });

  it("导出：给了落点 ⇒ 体里带 destPath（逐字）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, EXPORT_RESULT));
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    await client.exportProjectZip("D:/out/proj.zip");
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ destPath: "D:/out/proj.zip" });
  });

  it("导出：空串/纯空白落点 ⇒ 当作没给（服务端对空串回 400，客户端不许发出去）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, EXPORT_RESULT));
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    await client.exportProjectZip("   ");
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({});
  });

  it("导入：POST /api/projects/archive/import-zip（zipPath 必发；destDir 不给不带键）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, IMPORT_RESULT));
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.importProjectZip({ zipPath: "D:/in/proj.zip" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/projects/archive/import-zip");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ zipPath: "D:/in/proj.zip" });
    expect(result.targetDir).toBe(IMPORT_RESULT.targetDir);
    expect(result.opencodeImportError).toBeNull();
  });

  it("导入：给了落点目录 ⇒ 体里带 destDir", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, IMPORT_RESULT));
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    await client.importProjectZip({ zipPath: "D:/in/proj.zip", destDir: "D:/out" });
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ zipPath: "D:/in/proj.zip", destDir: "D:/out" });
  });

  it("导入：空串落点同上（不发键）；zipPath 自身是必填——空串由调用方拦在面板层", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, IMPORT_RESULT));
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    await client.importProjectZip({ zipPath: "D:/in/proj.zip", destDir: "" });
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ zipPath: "D:/in/proj.zip" });
  });

  it("非 2xx：读本边界两键信封 {code, message} ⇒ ArchiveApiError", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(400, {
        code: "INVALID_REQUEST",
        message: "Project archive export to zip failed: Export destination must be outside the project folder",
      }),
    );
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    const error = await client.exportProjectZip("D:/ws/inner.zip").catch((err: unknown) => err);
    expect(error).toBeInstanceOf(ArchiveApiError);
    expect((error as ArchiveApiError).status).toBe(400);
    expect((error as ArchiveApiError).code).toBe("INVALID_REQUEST");
    expect((error as ArchiveApiError).message).toContain("must be outside the project folder");
  });

  it("网络层失败：包成 status 0，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createArchiveClient({ baseUrl: "http://gw", fetchImpl });
    const error = await client.exportProjectZip().catch((err: unknown) => err);
    expect(error).toBeInstanceOf(ArchiveApiError);
    expect((error as ArchiveApiError).status).toBe(0);
    expect((error as ArchiveApiError).message).toContain("Failed to fetch");
  });

  it("构造期：baseUrl 缺失当场抛（与 memory 客户端同一条防御）", () => {
    expect(() => createArchiveClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });
});
