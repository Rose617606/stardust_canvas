/** 预览面三件组件 —— 逐条钉住"取哪条口 / 什么参数 / 失败怎么退"。
 *
 * 夹具只做一件事：把**假 client** 从 `PreviewClientProvider` 注进去
 * （被测物自己不装自己，纪律 #32）。真请求长什么样在 `previewApi.test.ts` 里钉。
 */

import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { AudioWaveform, PreviewClientProvider, TextFilePreview, VideoHoverPreview } from "./MediaPreview";
import type {
  AssetMetadataResult,
  AudioPeaksPayload,
  DocumentReadResult,
  PreviewClient,
  TextPreviewResult,
} from "./previewApi";
import { TEXT_PREVIEW_EMPTY_TEXT, TEXT_PREVIEW_UNSUPPORTED_TEXT } from "./previewConstants";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

// jsdom 没实现媒体三件（`play/pause/load`）——不挡的话每挂一次预览就打三行
// "Not implemented" 噪声。**这不是替被测物撑腰**：`safelyPlay` 的那条 promise 分支
// 恰好靠这个桩才跑得到（真浏览器里 `play()` 回的就是 promise）。
beforeAll(() => {
  HTMLMediaElement.prototype.play = vi.fn(async () => {});
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
});

/** 假 client：四个方法各回一个可改的桩，其余方法本文件用不到。 */
function fakeClient(overrides: Partial<PreviewClient> = {}): PreviewClient {
  return {
    textPreview: vi.fn(
      async (): Promise<TextPreviewResult> => ({ ok: true, text: "", truncated: false, totalChars: 0 }),
    ),
    documentRead: vi.fn(
      async (): Promise<DocumentReadResult> => ({
        ok: true,
        lines: [],
        offset: 1,
        totalLines: 0,
        more: false,
      }),
    ),
    assetMetadata: vi.fn(async (): Promise<AssetMetadataResult> => ({ ok: true, metadata: {} })),
    audioPeaks: vi.fn(async (): Promise<AudioPeaksPayload> => ({ peaks: [[0.5, 0.25]], duration: 1 })),
    ...overrides,
  };
}

function renderWith(client: PreviewClient, element: React.ReactElement) {
  return render(<PreviewClientProvider value={client}>{element}</PreviewClientProvider>);
}

describe("TextFilePreview（TextPreview）", () => {
  it("摘录拿到 → 画 `<pre>`，文案逐字是后端回的那段", async () => {
    const client = fakeClient({
      textPreview: vi.fn(
        async (): Promise<TextPreviewResult> => ({
          ok: true,
          text: "# 标题",
          truncated: true,
          totalChars: 40,
        }),
      ),
    });
    renderWith(client, <TextFilePreview relativePath="a.md" />);
    await waitFor(() => {
      expect(screen.getByTestId("media-node-text-preview")).toHaveTextContent("# 标题");
    });
    // 参数：只给路径（字符数走缺省 200，由构造器给，不在组件里编）。
    expect(client.textPreview).toHaveBeenCalledWith("a.md", undefined, expect.anything());
  });

  it("空文件 → 那一句 `(empty file)`", async () => {
    const client = fakeClient({
      textPreview: vi.fn(async (): Promise<TextPreviewResult> => ({ ok: true, text: "", truncated: false, totalChars: 0 })),
    });
    renderWith(client, <TextFilePreview relativePath="empty.md" />);
    expect(await screen.findByText(TEXT_PREVIEW_EMPTY_TEXT)).toBeTruthy();
  });

  it("后端说读不了（ok:false）→ 那一句 `Preview not supported`", async () => {
    const client = fakeClient({
      textPreview: vi.fn(async (): Promise<TextPreviewResult> => ({ ok: false, reason: "unsupported" })),
    });
    renderWith(client, <TextFilePreview relativePath="a.pdf" />);
    expect(await screen.findByText(TEXT_PREVIEW_UNSUPPORTED_TEXT)).toBeTruthy();
  });

  it("传输层失败 → 同一句（不静默空屏），并在 console 留一条", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const client = fakeClient({
      textPreview: vi.fn(async () => {
        throw new Error("boom");
      }),
    });
    renderWith(client, <TextFilePreview relativePath="a.md" />);
    expect(await screen.findByText(TEXT_PREVIEW_UNSUPPORTED_TEXT)).toBeTruthy();
    expect(warn).toHaveBeenCalled();
  });

  it("挂载即发、卸载即中止（AbortSignal 传下去）", async () => {
    const seen: (AbortSignal | undefined)[] = [];
    const client = fakeClient({
      textPreview: vi.fn(async (_path, _chars, signal): Promise<TextPreviewResult> => {
        seen.push(signal);
        return { ok: true, text: "x", truncated: false, totalChars: 1 };
      }),
    });
    const { unmount } = renderWith(client, <TextFilePreview relativePath="a.md" />);
    await waitFor(() => expect(seen).toHaveLength(1));
    unmount();
    expect(seen[0]?.aborted).toBe(true);
  });
});

describe("AudioWaveform（AudioPreview）", () => {
  it("载荷到手 → 每个桶一根柱（`<rect>` 数＝桶数）", async () => {
    const client = fakeClient({
      audioPeaks: vi.fn(async (): Promise<AudioPeaksPayload> => ({ peaks: [[0, 0.5, 1]], duration: 1 })),
    });
    const { container } = renderWith(client, <AudioWaveform relativePath="a.wav" />);
    await waitFor(() => {
      expect(container.querySelectorAll("svg[data-testid='media-node-waveform'] rect")).toHaveLength(3);
    });
    // 参数：缺省桶数 200（的 `buckets2 = 200`）。
    expect(client.audioPeaks).toHaveBeenCalledWith("a.wav", 200, expect.anything());
  });

  it("静音桶也留一根发丝（柱高恒 > 0）——「静音」与「没画」在屏幕上必须分得开", async () => {
    const client = fakeClient({
      audioPeaks: vi.fn(async (): Promise<AudioPeaksPayload> => ({ peaks: [[0]], duration: 1 })),
    });
    const { container } = renderWith(client, <AudioWaveform relativePath="a.wav" />);
    await waitFor(() => {
      const rect = container.querySelector("svg[data-testid='media-node-waveform'] rect");
      expect(rect).not.toBeNull();
      expect(Number(rect?.getAttribute("height"))).toBeGreaterThan(0);
    });
  });

  it("载荷不合法（peaks 不是数组）→ 一根柱都不画，console 留那一句", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const client = fakeClient({
      audioPeaks: vi.fn(async () => ({ peaks: 1, duration: 1 }) as unknown as never),
    });
    const { container } = renderWith(client, <AudioWaveform relativePath="a.wav" />);
    await waitFor(() => expect(warn).toHaveBeenCalled());
    expect(container.querySelector("svg[data-testid='media-node-waveform']")).toBeNull();
  });

  it("请求失败 → 不画波形（退回只留播放器），不抛给屏幕", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const client = fakeClient({
      audioPeaks: vi.fn(async () => {
        throw new Error("boom");
      }),
    });
    const { container } = renderWith(client, <AudioWaveform relativePath="a.wav" />);
    await waitFor(() => expect(warn).toHaveBeenCalled());
    expect(container.querySelector("svg[data-testid='media-node-waveform']")).toBeNull();
  });

  it("中止（AbortError）**不**打 warn —— 那一格是静默返回", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const client = fakeClient({
      audioPeaks: vi.fn(async () => {
        throw new DOMException("aborted", "AbortError");
      }),
    });
    renderWith(client, <AudioWaveform relativePath="a.wav" />);
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(warn).not.toHaveBeenCalled();
  });
});

describe("VideoHoverPreview（VideoPreview）", () => {
  it("src 走悬停预览流那条口（maxHeight 缺省 480）、静音、inline", () => {
    renderWith(fakeClient(), <VideoHoverPreview relativePath="dir/a b.mp4" />);
    const video = screen.getByTestId("media-node-hover-preview") as HTMLVideoElement;
    // jsdom 把 `src` 属性原样存着（不去解析 base）。
    expect(video.getAttribute("src")).toContain("/api/asset/video-stream?path=");
    expect(video.getAttribute("src")).toContain("maxHeight=480");
    expect(video.muted).toBe(true);
    expect(video.hasAttribute("playsinline") || video.playsInline).toBe(true);
  });

  it("第 5 秒到点回 0（`PREVIEW_LOOP_LIMIT_S`）", () => {
    renderWith(fakeClient(), <VideoHoverPreview relativePath="a.mp4" />);
    const video = screen.getByTestId("media-node-hover-preview") as HTMLVideoElement;
    // jsdom 的 currentTime 是只写 setter 会校验类型；直接赋值再触发事件。
    Object.defineProperty(video, "currentTime", { value: 6, writable: true, configurable: true });
    video.dispatchEvent(new Event("timeupdate"));
    expect(video.currentTime).toBe(0);
  });

  it("第 5 秒以内不动它", () => {
    renderWith(fakeClient(), <VideoHoverPreview relativePath="a.mp4" />);
    const video = screen.getByTestId("media-node-hover-preview") as HTMLVideoElement;
    Object.defineProperty(video, "currentTime", { value: 2, writable: true, configurable: true });
    video.dispatchEvent(new Event("timeupdate"));
    expect(video.currentTime).toBe(2);
  });

  it("卸载时摘掉 src（那三句 pause/removeAttribute/load）", () => {
    const { unmount } = renderWith(fakeClient(), <VideoHoverPreview relativePath="a.mp4" />);
    const video = screen.getByTestId("media-node-hover-preview") as HTMLVideoElement;
    unmount();
    expect(video.getAttribute("src")).toBeNull();
  });
});
