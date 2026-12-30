/** J 族七条口的消费端 —— 逐条钉住"发什么请求、回体怎么解、失败怎么说话"。
 *
 * 期望值的来源：**后端逐条实读**（`server/routers/asset_preview.py` /
 * `thumbnail.py` / `video_stream.py` / `video_playback.py` / `audio_peaks.py`）
 * ＋ 渲染端 `API_PATHS` 表。
 * 手算的不算证据（纪律 #2）。
 */

import { describe, expect, it, vi } from "vitest";
import {
  DEFAULT_AUDIO_PEAKS_BUCKETS,
  DEFAULT_DOCUMENT_READ_LIMIT,
  DEFAULT_DOCUMENT_READ_OFFSET,
  DEFAULT_TEXT_PREVIEW_CHARS,
  DEFAULT_VIDEO_PLAYBACK_MAX_HEIGHT,
  DEFAULT_VIDEO_STREAM_MAX_HEIGHT,
} from "./previewConstants";
import {
  assetMetadataPath,
  assetTextPreviewPath,
  audioPeaksPath,
  createPreviewClient,
  documentReadPath,
  PreviewApiError,
  thumbnailUrl,
  videoPlaybackUrl,
  videoStreamUrl,
} from "./previewApi";

/** 假 fetch：记下请求，回一个自造的响应。 */
function respondWith(body: unknown, init: { ok?: boolean; status?: number } = {}) {
  const calls: { url: string; method: string | undefined }[] = [];
  const fetchImpl = vi.fn(async (url: string | URL | Request, options?: RequestInit) => {
    calls.push({ url: String(url), method: options?.method });
    return {
      ok: init.ok ?? true,
      status: init.status ?? 200,
      json: async () => body,
    } as unknown as Response;
  }) as unknown as typeof fetch;
  return { fetchImpl, calls };
}

const BASE = "http://127.0.0.1:8001";

describe("路径构造器（API_PATHS 表那七条）", () => {
  it("text-preview：`path` 走 encodeURIComponent、`chars` 是裸数字，缺省 200", () => {
    expect(assetTextPreviewPath("a b/中文.md", undefined, BASE)).toBe(
      `${BASE}/api/asset/text-preview?path=a%20b%2F%E4%B8%AD%E6%96%87.md&chars=200`,
    );
    expect(DEFAULT_TEXT_PREVIEW_CHARS).toBe(200);
  });

  it("document/read：缺省 offset=1、limit=2000（**1 起**）", () => {
    expect(documentReadPath("book.pdf", undefined, undefined, BASE)).toBe(
      `${BASE}/api/internal/document/read?path=book.pdf&offset=1&limit=2000`,
    );
    expect(DEFAULT_DOCUMENT_READ_OFFSET).toBe(1);
    expect(DEFAULT_DOCUMENT_READ_LIMIT).toBe(2000);
  });

  it("asset metadata：id 走路径段并编码", () => {
    expect(assetMetadataPath("a/b", BASE)).toBe(`${BASE}/api/asset/a%2Fb/metadata`);
  });

  it("peaks：缺省 buckets=200", () => {
    expect(audioPeaksPath("x.wav", undefined, BASE)).toBe(
      `${BASE}/api/asset/peaks?path=x.wav&buckets=200`,
    );
    expect(DEFAULT_AUDIO_PEAKS_BUCKETS).toBe(200);
  });

  it("thumbnail：路径**逐段**编码、斜杠保留（的 encodePath）", () => {
    expect(thumbnailUrl("dir/a b.png", BASE)).toBe(`${BASE}/api/thumbnail/dir/a%20b.png`);
  });

  it("video-stream：缺省 maxHeight=480；`path` 是查询串", () => {
    expect(videoStreamUrl("a b.mp4", undefined, BASE)).toBe(
      `${BASE}/api/asset/video-stream?path=a%20b.mp4&maxHeight=480`,
    );
    expect(DEFAULT_VIDEO_STREAM_MAX_HEIGHT).toBe(480);
  });

  it("video-playback：`source` 是 `/files/<路径>`（**不带网关前缀**）、缺省 1080", () => {
    const url = videoPlaybackUrl("dir/a b.mp4", undefined, BASE);
    const parsed = new URL(url);
    expect(parsed.pathname).toBe("/api/asset/video-playback");
    // ★ 双重编码沿用既有行为：`encodePath` 编一次（空格 → `%20`），`URLSearchParams` 再编一次
    //   （`%` → `%25`）。服务端解两次正好解回 `dir/a b.mp4`。
    expect(parsed.searchParams.get("source")).toBe("/files/dir/a%20b.mp4");
    expect(parsed.searchParams.get("maxHeight")).toBe(String(DEFAULT_VIDEO_PLAYBACK_MAX_HEIGHT));
    expect(DEFAULT_VIDEO_PLAYBACK_MAX_HEIGHT).toBe(1080);
  });

  it("video-playback：`source` 的 pathname 必须以 `/files/` 开头（服务端判据）", () => {
    // 拿 `mediaFileUrl` 那种带 `/canvas-api` 前缀的串当 source 会被服务端 400
    // （`video_playback_service.resolve_playback_source` 只认 `/files/` 与 `/files/id/`）——
    // 这条钉子把"别把 baseUrl 拼进 source"钉死。
    const parsed = new URL(videoPlaybackUrl("a.mp4", undefined, BASE));
    const source = parsed.searchParams.get("source");
    expect(source?.startsWith("/files/")).toBe(true);
    expect(source?.includes("127.0.0.1")).toBe(false);
  });
});

describe("三条浏览器取用型 URL · 工作区缓存标记（P-131b）", () => {
  // 身份来自 `GET /api/workspace` 的 `dir`（`api/workspaceTag.ts`）；三条路由
  // （thumbnail / video-stream / video-playback）服务端都用同一个 `workspace_dir`。
  const TAG_A = "D:\\画布\\第一格";
  const TAG_B = "D:\\画布\\第二格";
  const SPECIAL_TAG = "D:\\工作 区#1?&";

  it("thumbnailUrl：不同 tag ⇒ 不同 URL；同 tag 稳定；无 tag 旧形状逐字不变", () => {
    const urlA = thumbnailUrl("dir/a b.png", BASE, TAG_A);
    const urlB = thumbnailUrl("dir/a b.png", BASE, TAG_B);
    expect(urlA).not.toBe(urlB);
    expect(urlA).toBe(thumbnailUrl("dir/a b.png", BASE, TAG_A));

    const legacy = `${BASE}/api/thumbnail/dir/a%20b.png`;
    expect(thumbnailUrl("dir/a b.png", BASE)).toBe(legacy);
    expect(thumbnailUrl("dir/a b.png", BASE, null)).toBe(legacy);
    expect(thumbnailUrl("dir/a b.png", BASE, "")).toBe(legacy);
    expect(thumbnailUrl("dir/a b.png", BASE, "   ")).toBe(legacy);
  });

  it("thumbnailUrl：tag 按 encodeURIComponent 编码（`#` / `?` / `&` 不改 URL 结构）", () => {
    const url = thumbnailUrl("a.png", BASE, SPECIAL_TAG);
    expect(url).toBe(
      `${BASE}/api/thumbnail/a.png?workspace=D%3A%5C%E5%B7%A5%E4%BD%9C%20%E5%8C%BA%231%3F%26`,
    );
    expect(url).not.toContain("#");
  });

  it("videoStreamUrl：不同 tag ⇒ 不同 URL；同 tag 稳定；无 tag 旧形状逐字不变", () => {
    const urlA = videoStreamUrl("a b.mp4", undefined, BASE, TAG_A);
    const urlB = videoStreamUrl("a b.mp4", undefined, BASE, TAG_B);
    expect(urlA).not.toBe(urlB);
    expect(urlA).toBe(videoStreamUrl("a b.mp4", undefined, BASE, TAG_A));

    const legacy = `${BASE}/api/asset/video-stream?path=a%20b.mp4&maxHeight=480`;
    expect(videoStreamUrl("a b.mp4", undefined, BASE)).toBe(legacy);
    expect(videoStreamUrl("a b.mp4", undefined, BASE, null)).toBe(legacy);
    expect(videoStreamUrl("a b.mp4", undefined, BASE, "")).toBe(legacy);
  });

  it("videoStreamUrl：tag 编码正确、原有 path/maxHeight 不受影响", () => {
    const parsed = new URL(videoStreamUrl("a b.mp4", undefined, BASE, SPECIAL_TAG));
    expect(parsed.searchParams.get("workspace")).toBe(SPECIAL_TAG);
    expect(parsed.searchParams.get("path")).toBe("a b.mp4");
    expect(parsed.searchParams.get("maxHeight")).toBe(String(DEFAULT_VIDEO_STREAM_MAX_HEIGHT));
    expect(parsed.href).not.toContain("#");
  });

  it("videoPlaybackUrl：不同 tag ⇒ 不同 URL；同 tag 稳定；无 tag 旧形状逐字不变", () => {
    const urlA = videoPlaybackUrl("dir/a b.mp4", undefined, BASE, TAG_A);
    const urlB = videoPlaybackUrl("dir/a b.mp4", undefined, BASE, TAG_B);
    expect(urlA).not.toBe(urlB);
    expect(urlA).toBe(videoPlaybackUrl("dir/a b.mp4", undefined, BASE, TAG_A));

    const legacy = videoPlaybackUrl("dir/a b.mp4", undefined, BASE);
    expect(videoPlaybackUrl("dir/a b.mp4", undefined, BASE, null)).toBe(legacy);
    expect(videoPlaybackUrl("dir/a b.mp4", undefined, BASE, "")).toBe(legacy);
  });

  it("videoPlaybackUrl：tag 编码正确、`source` 仍是 `/files/<编码路径>`", () => {
    const parsed = new URL(videoPlaybackUrl("dir/a b.mp4", undefined, BASE, SPECIAL_TAG));
    expect(parsed.searchParams.get("workspace")).toBe(SPECIAL_TAG);
    expect(parsed.searchParams.get("source")).toBe("/files/dir/a%20b.mp4");
    expect(parsed.searchParams.get("maxHeight")).toBe(
      String(DEFAULT_VIDEO_PLAYBACK_MAX_HEIGHT),
    );
    expect(parsed.href).not.toContain("#");
  });
});

describe("客户端：四条 fetch 口", () => {
  it("textPreview：GET 到构造器给的那条、回体原样返回（**ok:false 不抛**）", async () => {
    const { fetchImpl, calls } = respondWith({ ok: false, reason: "unsupported" });
    const client = createPreviewClient({ baseUrl: BASE, fetchImpl });
    const result = await client.textPreview("a.md");
    expect(calls).toEqual([
      { url: `${BASE}/api/asset/text-preview?path=a.md&chars=200`, method: "GET" },
    ]);
    expect(result).toEqual({ ok: false, reason: "unsupported" });
  });

  it("documentRead：offset/limit 显式传时照传（不做本地夹取——夹取在后端）", async () => {
    const { fetchImpl, calls } = respondWith({
      ok: true,
      lines: ["a"],
      offset: 3,
      totalLines: 9,
      more: true,
    });
    const client = createPreviewClient({ baseUrl: BASE, fetchImpl });
    const result = await client.documentRead("book.pdf", 3, 7);
    expect(calls[0].url).toBe(`${BASE}/api/internal/document/read?path=book.pdf&offset=3&limit=7`);
    expect(result).toMatchObject({ ok: true, offset: 3 });
  });

  it("assetMetadata：id 编码进路径段", async () => {
    const { fetchImpl, calls } = respondWith({ ok: true, metadata: { mtime: "x" } });
    const client = createPreviewClient({ baseUrl: BASE, fetchImpl });
    await client.assetMetadata("id 1");
    expect(calls[0].url).toBe(`${BASE}/api/asset/id%201/metadata`);
  });

  it("audioPeaks：回的载荷原样交出去（校验在 previewPeaks，不在这里）", async () => {
    const payload = { peaks: [[0.5, 0]], duration: 1 };
    const { fetchImpl, calls } = respondWith(payload);
    const client = createPreviewClient({ baseUrl: BASE, fetchImpl });
    const result = await client.audioPeaks("a.wav");
    expect(calls[0].url).toBe(`${BASE}/api/asset/peaks?path=a.wav&buckets=200`);
    expect(result).toEqual(payload);
  });

  it("非 2xx → 抛 PreviewApiError（带码与状态），**不是**静默回空", async () => {
    const body = { code: "THUMBNAIL_UNSUPPORTED_TYPE", message: "Unsupported file type" };
    const { fetchImpl } = respondWith(body, { ok: false, status: 400 });
    const client = createPreviewClient({ baseUrl: BASE, fetchImpl });
    await expect(client.audioPeaks("a.png")).rejects.toBeInstanceOf(PreviewApiError);
    await expect(client.audioPeaks("a.png")).rejects.toMatchObject({
      status: 400,
      code: "THUMBNAIL_UNSUPPORTED_TYPE",
    });
  });

  it("非 2xx 且体不是 JSON（缩略图那条路的裸 500）→ 仍抛，消息走兜底句", async () => {
    const fetchImpl = vi.fn(async () => ({
      ok: false,
      status: 500,
      json: async () => {
        throw new SyntaxError("not json");
      },
    })) as unknown as typeof fetch;
    const client = createPreviewClient({ baseUrl: BASE, fetchImpl });
    await expect(client.audioPeaks("a.wav")).rejects.toMatchObject({
      status: 500,
      message: "预览请求失败（HTTP 500）",
    });
  });

  it("AbortSignal 原样交给 fetch（这几条都带 signal）", async () => {
    const { fetchImpl, calls } = respondWith({ peaks: [[0]], duration: 0 });
    const controller = new AbortController();
    const client = createPreviewClient({ baseUrl: BASE, fetchImpl });
    await client.audioPeaks("a.wav", 400, controller.signal);
    expect((fetchImpl as unknown as ReturnType<typeof vi.fn>).mock.calls[0][1]).toMatchObject({
      signal: controller.signal,
      method: "GET",
    });
    expect(calls).toHaveLength(1);
  });
});
