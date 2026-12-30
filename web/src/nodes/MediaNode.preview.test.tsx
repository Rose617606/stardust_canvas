/** 媒体卡上的**预览面**（2026-10-11 夜班 A8，J 族七条口）。
 *
 * 本文件只管"卡片有没有把预览那几条口接对"：请求发没发、发的哪条、什么时候发。
 * 传输层与判据层分别在 `preview/previewApi.test.ts`、`preview/previewPeaks.test.ts`、
 * `preview/MediaPreview.test.tsx` 里钉——本文件用假 client 注入
 * （`PreviewClientProvider` 就是 `CanvasView` 将来要挂的那一格，同 `GenerateClientProvider`）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { PreviewClientProvider } from "../preview/MediaPreview";
import type {
  AssetMetadataResult,
  AudioPeaksPayload,
  DocumentReadResult,
  PreviewClient,
  TextPreviewResult,
} from "../preview/previewApi";
import { mediaFileUrl } from "../api/mediaUrl";
import {
  resetWorkspaceCacheTagForTests,
  syncWorkspaceCacheTag,
} from "../api/workspaceTag";
import { thumbnailUrl, videoPlaybackUrl, videoStreamUrl } from "../preview/previewApi";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(cleanup);

beforeEach(() => {
  // jsdom 没实现媒体三件（与 `preview/MediaPreview.test.tsx` 同一桩）。
  HTMLMediaElement.prototype.play = vi.fn(async () => {});
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "m1",
    type: overrides.type ?? "image",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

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

function renderNode(element: React.ReactElement, client: PreviewClient = fakeClient()) {
  return render(
    <PreviewClientProvider value={client}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </PreviewClientProvider>,
  );
}

describe("视频卡：画布播放 + 抽帧封面（A8）", () => {
  it("src 走 video-playback、poster 走 thumbnail —— 都不再是原始文件 URL", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    const video = container.querySelector("video");
    expect(video?.getAttribute("src")).toBe(videoPlaybackUrl("media/b.mp4"));
    // 封面带宽度：`MediaNode.tsx` 的 `VIDEO_POSTER_THUMBNAIL_WIDTH`（480）走
    // `thumbnailUrl` 第 4 参 ⇒ `?w=480`。
    expect(video?.getAttribute("poster")).toBe(
      thumbnailUrl("media/b.mp4", undefined, null, 480),
    );
  });

  it("图片卡**不动**：仍是 /files/ 直吃（图片缩略图是 `?w=` 那条路，不在本口）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    const image = container.querySelector("img");
    expect(image?.getAttribute("src")).toBe(mediaFileUrl("media/a.png"));
    expect(image?.hasAttribute("poster")).toBe(false);
  });
});

describe("视频卡：悬停预览流", () => {
  it("**不悬停不发**——挂载时没有那层（Hover-only）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    expect(container.querySelector("[data-testid='media-node-hover-preview']")).toBeNull();
  });

  it("鼠标进媒体块 → 预览层出现，src 走 video-stream（maxHeight 480）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    const zone = container.querySelector("video")?.parentElement;
    expect(zone).not.toBeNull();
    fireEvent.mouseEnter(zone as Element);
    const preview = container.querySelector("[data-testid='media-node-hover-preview']");
    expect(preview?.getAttribute("src")).toBe(videoStreamUrl("media/b.mp4"));
  });

  it("鼠标离开 → 预览层撤掉", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    const zone = container.querySelector("video")?.parentElement as Element;
    fireEvent.mouseEnter(zone);
    expect(container.querySelector("[data-testid='media-node-hover-preview']")).not.toBeNull();
    fireEvent.mouseLeave(zone);
    expect(container.querySelector("[data-testid='media-node-hover-preview']")).toBeNull();
  });

  it("★ 真播放器一响，悬停层让位（我方规则：画面不许与声音打架）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    const zone = container.querySelector("video")?.parentElement as Element;
    fireEvent.mouseEnter(zone);
    expect(container.querySelector("[data-testid='media-node-hover-preview']")).not.toBeNull();
    fireEvent.play(container.querySelector("video") as Element);
    expect(container.querySelector("[data-testid='media-node-hover-preview']")).toBeNull();
  });

  it("音频卡没有悬停预览层（它走波形那条路）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "audio", data: { name: "音频", path: "media/c.mp3" } })} />,
    );
    const zone = container.querySelector("audio")?.parentElement as Element;
    fireEvent.mouseEnter(zone);
    expect(container.querySelector("[data-testid='media-node-hover-preview']")).toBeNull();
  });
});

describe("音频卡：波形（A8）", () => {
  it("挂载即要波形，桶数 200；柱子按桶数画出来", async () => {
    const client = fakeClient({
      audioPeaks: vi.fn(async (): Promise<AudioPeaksPayload> => ({ peaks: [[0.1, 0.2, 0.3]], duration: 2 })),
    });
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "audio", data: { name: "音频", path: "media/c.mp3" } })} />,
      client,
    );
    await waitFor(() => {
      expect(
        container.querySelectorAll("svg[data-testid='media-node-waveform'] rect"),
      ).toHaveLength(3);
    });
    expect(client.audioPeaks).toHaveBeenCalledWith("media/c.mp3", 200, expect.anything());
  });

  it("波形要不到 → 播放器照旧在（退回只留播放器，不空白）", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const client = fakeClient({
      audioPeaks: vi.fn(async () => {
        throw new Error("boom");
      }),
    });
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "audio", data: { name: "音频", path: "media/c.mp3" } })} />,
      client,
    );
    await waitFor(() => expect(warn).toHaveBeenCalled());
    expect(container.querySelector("audio")?.getAttribute("src")).toBe(mediaFileUrl("media/c.mp3"));
  });
});

describe("file 卡：文本降级路径（A8，「文本无降级路径」那个缺口）", () => {
  it("读得了 → 摘录画出来（`<pre>`）", async () => {
    const client = fakeClient({
      textPreview: vi.fn(
        async (): Promise<TextPreviewResult> => ({
          ok: true,
          text: "# 陪跑节点",
          truncated: false,
          totalChars: 6,
        }),
      ),
    });
    renderNode(
      <MediaNode {...nodeProps({ type: "file", data: { name: "稿子", path: "a.md" } })} />,
      client,
    );
    await waitFor(() => {
      expect(screen.getByTestId("media-node-text-preview")).toHaveTextContent("# 陪跑节点");
    });
    // 只给路径：字符数走缺省 200（`previewApi.ts` 的构造器）。
    expect(client.textPreview).toHaveBeenCalledWith("a.md", undefined, expect.anything());
  });

  it("读不了（后端 ok:false）→ `Preview not supported` 那句，不是空白", async () => {
    const client = fakeClient({
      textPreview: vi.fn(async (): Promise<TextPreviewResult> => ({ ok: false, reason: "unsupported" })),
    });
    renderNode(
      <MediaNode {...nodeProps({ type: "file", data: { name: "文档", path: "a.pdf" } })} />,
      client,
    );
    expect(await screen.findByText("暂不支持预览此文件")).toBeTruthy();
  });

  it("有内联元素的那几类**不**去要文本（image 卡一次 text-preview 都不发）", () => {
    const client = fakeClient();
    renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
      client,
    );
    expect(client.textPreview).not.toHaveBeenCalled();
  });

  it("没有 path 的空卡**一发都不发**（路径缺失那支连预览块都不挂）", () => {
    const client = fakeClient();
    renderNode(<MediaNode {...nodeProps({ type: "file", data: { name: "空卡" } })} />, client);
    expect(client.textPreview).not.toHaveBeenCalled();
  });
});

describe("视频卡三条字节口带工作区缓存键（P-131b）", () => {
  const TAG = "D:\\ws\\第一格";
  const TAG_QUERY = `workspace=${encodeURIComponent(TAG)}`;

  beforeEach(async () => {
    resetWorkspaceCacheTagForTests();
    await syncWorkspaceCacheTag(async () => TAG);
  });

  afterEach(() => {
    resetWorkspaceCacheTagForTests();
  });

  it("playback src / poster / 悬停流三条都带同一个 workspace 键，且不再是旧 URL", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    const video = container.querySelector("video") as HTMLVideoElement | null;
    const playback = video?.getAttribute("src") ?? "";
    const poster = video?.getAttribute("poster") ?? "";

    // 带牙判据：不是"与同一实现再算一遍相等"，而是"确实比旧 URL 多出了缓存键"。
    expect(playback).not.toBe(videoPlaybackUrl("media/b.mp4"));
    expect(playback).toContain(TAG_QUERY);
    expect(poster).not.toBe(thumbnailUrl("media/b.mp4"));
    expect(poster).toContain(TAG_QUERY);

    fireEvent.mouseEnter(video?.parentElement as Element);
    const preview = container.querySelector("[data-testid='media-node-hover-preview']");
    const stream = preview?.getAttribute("src") ?? "";
    expect(stream).not.toBe(videoStreamUrl("media/b.mp4"));
    expect(stream).toContain(TAG_QUERY);
  });
});
