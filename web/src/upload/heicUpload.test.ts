/** `heicUpload`（选图上传前的 HEIC→JPEG 预转换）—— 纯函数层的行为契约。
 *
 * P-310（2026-11-06）：HEIC 自动转 JPEG 的**唯一判定与转换实现**。
 * 上传咽喉（`uploadApi.uploadFile`）只调它一次；本文件直接钉它的四件事：
 *
 * 1. 非 HEIC 名 ⇒ **原始文件原样返回**（同一个实例），转换器**零调用**；
 * 2. HEIC 成功 ⇒ 转换器一次（原名＋原字节），对象 URL 取回 Blob 后 **revoke**，
 *    产物是同名 `.jpg`、`image/jpeg` 的 `File`；
 * 3. 转换失败（服务端 `{ok:false, message}`）⇒ 抛 `HEIC 转换失败：` ＋ 服务端原话；
 * 4. 转换器自己抛（注入实现违约/网络炸）⇒ 同样包成 `HEIC 转换失败：` 前缀，不静默。
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  HEIC_CONVERSION_FAILED_PREFIX,
  convertHeicFileForUpload,
  jpegFileNameForHeic,
} from "./heicUpload";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubObjectUrlRead(blob: Blob) {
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

describe("heicUpload · 文件名", () => {
  it("扩展名换成 .jpg（大小写都收；多点名只换最后一段；无点名补 .jpg）", () => {
    expect(jpegFileNameForHeic("photo.heic")).toBe("photo.jpg");
    expect(jpegFileNameForHeic("IMG_0001.HEIF")).toBe("IMG_0001.jpg");
    expect(jpegFileNameForHeic("a.b.heic")).toBe("a.b.jpg");
    // `isHeicFilename("heic")` 为真（整名恰等于扩展名，见 miscConstants），转换后补 .jpg。
    expect(jpegFileNameForHeic("heic")).toBe("heic.jpg");
  });
});

describe("heicUpload · convertHeicFileForUpload", () => {
  it("非 HEIC ⇒ 原文件原样返回（同一实例），转换器零调用、零额外请求", async () => {
    const previewHeic = vi.fn();
    const file = new File(["png-bytes"], "photo.png", { type: "image/png" });

    const result = await convertHeicFileForUpload(file, previewHeic);

    expect(result).toBe(file);
    expect(previewHeic).not.toHaveBeenCalled();
  });

  it("HEIC 成功 ⇒ 转换器一次（原名＋原字节）；取回对象 URL 的 Blob、revoke，产物 .jpg / image/jpeg", async () => {
    const jpegBytes = new Uint8Array([0xff, 0xd8, 0xff, 0xe0]);
    const { fetchMock, revoke } = stubObjectUrlRead(new Blob([jpegBytes], { type: "image/jpeg" }));
    const previewHeic = vi.fn(
      async (_filename: string, _bytes: ArrayBuffer | Blob) =>
        ({ ok: true as const, url: "blob:heic-1" }),
    );
    const file = new File(["heic-bytes"], "照片.HEIC", { type: "image/heic" });

    const converted = await convertHeicFileForUpload(file, previewHeic);

    expect(previewHeic).toHaveBeenCalledTimes(1);
    expect(previewHeic.mock.calls[0]?.[0]).toBe("照片.HEIC");
    const passedBytes = previewHeic.mock.calls[0]?.[1] as ArrayBuffer | Blob;
    const passedView =
      passedBytes instanceof Blob
        ? new Uint8Array(await passedBytes.arrayBuffer())
        : new Uint8Array(passedBytes);
    expect(passedView).toEqual(new Uint8Array(await file.arrayBuffer()));

    expect(converted).not.toBe(file);
    expect(converted.name).toBe("照片.jpg");
    expect(converted.type).toBe("image/jpeg");
    expect(new Uint8Array(await converted.arrayBuffer())).toEqual(jpegBytes);
    expect(fetchMock).toHaveBeenCalledWith("blob:heic-1");
    expect(revoke).toHaveBeenCalledWith("blob:heic-1");
  });

  it("转换失败（{ok:false, message}）⇒ 抛 `HEIC 转换失败：` ＋ 服务端原话", async () => {
    const previewHeic = vi.fn(async () => ({
      ok: false as const,
      message: "HEIC conversion failed: sharp: …",
    }));

    await expect(
      convertHeicFileForUpload(new File(["x"], "a.heic", { type: "image/heic" }), previewHeic),
    ).rejects.toThrow("HEIC 转换失败：HEIC conversion failed: sharp: …");
  });

  it("转换器自己抛 ⇒ 同样带 `HEIC 转换失败：` 前缀，不静默", async () => {
    const previewHeic = vi.fn(async () => {
      throw new Error("网关断线");
    });

    await expect(
      convertHeicFileForUpload(new File(["x"], "a.heic", { type: "image/heic" }), previewHeic),
    ).rejects.toThrow(`${HEIC_CONVERSION_FAILED_PREFIX}网关断线`);
  });

  it("对象 URL 读不回来 ⇒ 也归到 `HEIC 转换失败：`（不说成功）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("blob read failed");
      }),
    );
    const revoke = vi.fn();
    Object.defineProperty(URL, "revokeObjectURL", {
      value: revoke,
      configurable: true,
      writable: true,
    });
    const previewHeic = vi.fn(async () => ({ ok: true as const, url: "blob:heic-2" }));

    await expect(
      convertHeicFileForUpload(new File(["x"], "a.heic", { type: "image/heic" }), previewHeic),
    ).rejects.toThrow(/^HEIC 转换失败：/);
    expect(revoke).toHaveBeenCalledWith("blob:heic-2");
  });
});
