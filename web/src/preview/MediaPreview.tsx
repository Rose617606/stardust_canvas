/** 预览面上的三件**组件**（文本摘录 / 音频波形 / 悬停预览流）＋客户端注入点。
 *
 * | 组件 | 数据口 | 挂载点 |
 * |---|---|---|
 * | `TextFilePreview` | `GET /api/asset/text-preview` | **媒体节点卡** |
 * | `AudioWaveform` | `GET /api/asset/peaks` | 同上 |
 * | `VideoHoverPreview` | `GET /api/asset/video-stream` | 同上 |
 *
 * 这三件挂在**媒体节点卡**上（文件面板＝A6 已落、资产中心＝A4/A5 已落，两者本仓都禁碰）。
 * 机制（取哪条口、什么参数、失败怎么退）以本文件为准，视觉自研（约定 #67③）。
 */

import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_AUDIO_PEAKS_BUCKETS,
  PREVIEW_LOOP_LIMIT_S,
  TEXT_PREVIEW_EMPTY_TEXT,
  TEXT_PREVIEW_UNSUPPORTED_TEXT,
} from "./previewConstants";
import { createPreviewClient, videoStreamUrl, type PreviewClient } from "./previewApi";
// P-131b：悬停预览流同样是工作区相对文件的字节口——URL 带当前工作区缓存键。
import { getWorkspaceCacheTag } from "../api/workspaceTag";
import { isAudioPeaksPayload, readPeaksChannel } from "./previewPeaks";

/**
 * 注入点。Why 用 context 而不是把 client 当 prop 传下来：媒体节点是 React Flow 按
 * `nodeTypes` 表渲染的（与 `GenerateClientProvider` / `MediaEditClientProvider` 同一条理由）
 * ——测试从这里注入假 client，**不装被测物本身**。
 */
const PreviewClientContext = createContext<PreviewClient | null>(null);

export const PreviewClientProvider = PreviewClientContext.Provider;

/** 再导出：卡面只需要认"这里有个 PreviewClient"，不必知道它住在 `previewApi`。 */
export type { PreviewClient };

export function usePreviewClient(): PreviewClient {
  const injected = useContext(PreviewClientContext);
  // Why useMemo：没有 provider 时每次 render 现造一个，会让它成为"每次都是新对象"的依赖。
  return useMemo(() => injected ?? createPreviewClient(), [injected]);
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

// ── 文本摘录 ────────────────────

/** 摘录文案的三种非正常态（loading / error / 空）。 */
type TextPreviewState =
  | { status: "loading" }
  | { status: "ready"; text: string }
  | { status: "empty" }
  | { status: "unsupported" };

/** 文本类文件的摘录块 —— `GET /api/asset/text-preview?path=&chars=`。
 *
 * 判据：`enabled: asset.type === "text"`那一格由**调用方**决定
 * （`MediaNode` 按扩展名表筛），本文件只负责"给了路径就去要"。
 * `ok:false` 的那几种 reason 在屏幕上只有一句话（`assetPreview.unsupportedText`）
 *——`reason` 进 `title` 供排障，不进正文。
 */
export function TextFilePreview({ relativePath }: { relativePath: string }) {
  const client = usePreviewClient();
  const [state, setState] = useState<TextPreviewState>({ status: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    setState({ status: "loading" });
    client
      .textPreview(relativePath, undefined, controller.signal)
      .then((result) => {
        if (cancelled) return;
        if (!result.ok) {
          setState({ status: "unsupported" });
          return;
        }
        setState(result.text === "" ? { status: "empty" } : { status: "ready", text: result.text });
      })
      .catch((error: unknown) => {
        if (cancelled || isAbortError(error)) return;
        // 传输层失败（本口设计上不该有 4xx/5xx，见 `previewApi.ts` 模块头）——按"读不了"退。
        console.warn("[text-preview] endpoint failed:", error);
        setState({ status: "unsupported" });
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [client, relativePath]);

  if (state.status === "loading") {
    return (
      <div className="flex flex-col gap-1" data-testid="media-node-text-preview-loading">
        <span className={`${TEXT_LINE_CLASS} w-full`} />
        <span className={`${TEXT_LINE_CLASS} w-5/6`} />
        <span className={`${TEXT_LINE_CLASS} w-4/5`} />
      </div>
    );
  }
  if (state.status === "unsupported") {
    return <span className={TEXT_DIM_CLASS}>{TEXT_PREVIEW_UNSUPPORTED_TEXT}</span>;
  }
  if (state.status === "empty") {
    return <span className={TEXT_DIM_CLASS}>{TEXT_PREVIEW_EMPTY_TEXT}</span>;
  }
  return (
    <pre
      className="max-h-[120px] overflow-hidden font-mono text-[11px] leading-[1.5] whitespace-pre-wrap break-words text-muted-foreground"
      data-testid="media-node-text-preview"
    >
      {state.text}
    </pre>
  );
}

const TEXT_LINE_CLASS = "block h-2 rounded-sm bg-muted";
const TEXT_DIM_CLASS = "block text-[11px] leading-[1.5] text-muted-foreground/60";

// ── 音频波形 ────────────────────

/** 波形柱高（px）。卡面比悬停卡窄，本文件自定一个更矮的值（视觉自研，记录）。 */
const WAVEFORM_HEIGHT_PX = 40;
/** 柱宽/柱距——按 2:1 比例。 */
const WAVEFORM_BAR_WIDTH_PX = 2;
const WAVEFORM_BAR_GAP_PX = 1;
/** 桶数上限：卡面宽度有限，超过 200 桶（缺省值）画出来就糊成一条（视觉自研）。 */
const MAX_WAVEFORM_BARS = DEFAULT_AUDIO_PEAKS_BUCKETS;

/** 音频文件的波形块 —— `GET /api/asset/peaks?path=&buckets=200`。
 *
 * 失败**不抛给屏幕**：本仓没有客户端解码器（那是 wavesurfer 的能力）——
 * 退成**只留播放器**，并在 `console.warn` 留一条。已记录在案。
 *
 * `fill`（「音频卡：波形撑满卡面」）：卡面把波形当**主视觉**，
 * 给 `h-full` 吃掉剩余高度；悬停卡那一档仍用固定 40px（不传即默认，两处共用一份）。
 */
export function AudioWaveform({
  relativePath,
  fill = false,
}: {
  relativePath: string;
  fill?: boolean;
}) {
  const client = usePreviewClient();
  const [bars, setBars] = useState<number[] | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    setBars(null);
    client
      .audioPeaks(relativePath, DEFAULT_AUDIO_PEAKS_BUCKETS, controller.signal)
      .then((payload) => {
        if (cancelled) return;
        if (!isAudioPeaksPayload(payload)) {
          // 载荷形状不对只 warn，不打断卡面。
          console.warn("[audio-preview] peaks endpoint returned malformed payload");
          return;
        }
        setBars(readPeaksChannel(payload).slice(0, MAX_WAVEFORM_BARS));
      })
      .catch((error: unknown) => {
        // 中止静默，其余 warn 后退回。
        if (cancelled || isAbortError(error)) return;
        console.warn("[audio-preview] peaks endpoint failed, falling back to plain player:", error);
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [client, relativePath]);

  if (bars === null || bars.length === 0) return null;

  const step = WAVEFORM_BAR_WIDTH_PX + WAVEFORM_BAR_GAP_PX;
  const width = bars.length * step;
  const middle = WAVEFORM_HEIGHT_PX / 2;
  return (
    <svg
      role="img"
      aria-label="波形"
      data-testid="media-node-waveform"
      className={
        fill
          ? "h-full min-h-0 w-full rounded-sm bg-muted"
          : "h-[40px] w-full flex-none rounded-sm bg-muted"
      }
      viewBox={`0 0 ${width} ${WAVEFORM_HEIGHT_PX}`}
      preserveAspectRatio="none"
    >
      {bars.map((amplitude, index) => {
        // 最小 1px：静音桶（0）也留一根发丝，否则"静音段"与"没画"分不开。
        const half = Math.max(amplitude * middle, 0.5);
        return (
          <rect
            key={index}
            x={index * step}
            y={middle - half}
            width={WAVEFORM_BAR_WIDTH_PX}
            height={half * 2}
            className="fill-muted-foreground"
          />
        );
      })}
    </svg>
  );
}

// ── 悬停预览流 ──────────────────

/** jsdom 里 `HTMLMediaElement.play()` 未实现（会抛/回 undefined）——包一层，
 *  同时也是"自动播放被浏览器拒绝"的兜底。 */
function safelyPlay(video: HTMLVideoElement): void {
  try {
    const started = video.play();
    if (started && typeof started.catch === "function") void started.catch(() => {});
  } catch {
    // 自动播放被拒 / 环境没实现播放——预览流本就是锦上添花，不打断卡片渲染。
  }
}

/** 视频的**静音悬停预览** —— `GET /api/asset/video-stream?path=&maxHeight=480`。
 *
 * 挂载即 `muted = true` ＋ 起播；每圈只放前 5 秒
 * （`onTimeUpdate` 里 `currentTime >= 5` 就回 0）；卸载时 pause ＋ 摘 src ＋ load()。
 * **本文件不画**按 `currentTime` 走的进度条（视觉自研；记录）。
 */
export function VideoHoverPreview({ relativePath }: { relativePath: string }) {
  // P-131b：标记在画布载入前就已就位（`CanvasView` 挂载 effect 的时序），
  // 悬停层是用户停在卡上才挂载的，读模块标记不需要再订阅。
  const src = useMemo(
    () => videoStreamUrl(relativePath, undefined, undefined, getWorkspaceCacheTag()),
    [relativePath],
  );
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.src = src;
    video.muted = true;
    safelyPlay(video);
    return () => {
      try {
        video.pause();
        video.removeAttribute("src");
        video.load();
      } catch {
        // 卸载清理失败不该把卡片的卸载带崩。
      }
    };
  }, [src]);

  const handleTimeUpdate = () => {
    const video = videoRef.current;
    if (!video) return;
    if (video.currentTime >= PREVIEW_LOOP_LIMIT_S) video.currentTime = 0;
  };

  return (
    <video
      ref={videoRef}
      muted
      playsInline
      onTimeUpdate={handleTimeUpdate}
      // `pointer-events-none`：这一层只做视觉，点/拖照旧落到下面那台真播放器上。
      className="pointer-events-none absolute inset-0 h-full w-full rounded-sm bg-background object-contain"
      data-testid="media-node-hover-preview"
    />
  );
}
