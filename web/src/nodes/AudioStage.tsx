/** 音频舞台 —— 卡面与「详细编辑」窗共用的一块。
 *
 *
 * - 「音频卡：波形撑满卡面＋播放/暂停钮可直接听」；
 * - 「空白音频卡……不许只显示『空白卡』：要有静态波形占位（灰波或虚线波）＋禁用态的
 *   播放钮＋一句『还没有音频，选择文件或生成语音』」；
 * - 「音频卡详细编辑页……也要有波形预览＋播放/暂停」。
 *
 * 所以这一件把「波形 + 播放机械 + 空态」收成一份，卡面与详情都渲染它：
 * - 有 `path`：隐藏真 `<audio>`（`/files/` 直吃，与 `AudioWaveform` 同一口）＋波形
 *   （`fill` 撑满）＋播放/暂停钮；按钮切真元素的 `play()/pause()`，状态由元素事件回写
 *   （原生播放器行为也算数，不是假按钮）。
 * - 无 `path`：**静态波形占位**（固定的灰波，不发请求）＋**禁用**播放钮＋一句下一步。
 *   Why 不发请求：空卡没有文件可拉 peaks；对空路径发请求只会制造 404 噪音。
 */

import { useCallback, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";
import { Button } from "../components/ui/button";
import { GATEWAY_BASE_URL, mediaFileUrl } from "../api/mediaUrl";
import { getWorkspaceCacheTag } from "../api/workspaceTag";
import { AudioWaveform } from "../preview/MediaPreview";

export const AUDIO_STAGE_TESTID = "media-node-audio-stage";
export const AUDIO_TOGGLE_TESTID = "media-node-audio-toggle";
export const AUDIO_EMPTY_HINT_TESTID = "media-node-audio-empty-hint";

const EMPTY_AUDIO_HINT = "还没有音频，选择文件或生成语音。";
const LOADING_TEXT = "加载中…";

/** 空态占位波形：固定序列（不随机，保证每次渲染/截图一致），中线上下对称。 */
const PLACEHOLDER_BARS: readonly number[] = Array.from({ length: 48 }, (_, index) => {
  const wave = Math.sin(index / 3.1) * 0.35 + Math.sin(index / 1.7) * 0.15;
  return Math.max(0.08, Math.abs(wave));
});

function PlaceholderWaveform(): React.ReactElement {
  const width = PLACEHOLDER_BARS.length * 3;
  const height = 40;
  const middle = height / 2;
  return (
    <svg
      role="img"
      aria-label="波形占位（还没有音频）"
      data-testid="media-node-waveform-placeholder"
      className="h-full min-h-0 w-full rounded-sm bg-muted"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
    >
      {PLACEHOLDER_BARS.map((amplitude, index) => {
        const half = Math.max(amplitude * middle, 0.5);
        return (
          <rect
            key={index}
            x={index * 3}
            y={middle - half}
            width={2}
            height={half * 2}
            className="fill-muted-foreground/35"
          />
        );
      })}
    </svg>
  );
}

export interface AudioStageProps {
  /** 工作区相对路径；空串＝这张卡还没有音频。 */
  path: string;
  /** 尺寸档：卡面吃满剩余高度；详情窗给一个固定高度（窗里还能滚）。 */
  variant: "card" | "detail";
}

export function AudioStage({ path, variant }: AudioStageProps) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [loadState, setLoadState] = useState<"loading" | "loaded" | "failed">("loading");
  const hasAudio = path.trim() !== "";
  // 卡面与详情窗可能**同屏**（详情开着时卡也在）——testid 按 variant 分开，
  // 自动化/排查不会认错是哪一块（详情里也要波形预览）。
  const suffix = variant === "detail" ? "-detail" : "";
  const stageTestId = `${AUDIO_STAGE_TESTID}${suffix}`;
  const toggleTestId = `${AUDIO_TOGGLE_TESTID}${suffix}`;
  const emptyHintTestId = `${AUDIO_EMPTY_HINT_TESTID}${suffix}`;

  const toggle = useCallback((): void => {
    const audio = audioRef.current;
    if (audio === null) return;
    if (audio.paused) {
      // 自动播放被拒时别把按钮卡在"播放中"（与 `safelyPlay` 同一条兜底）。
      const started = audio.play();
      if (started !== undefined && typeof started.catch === "function") {
        void started.catch(() => setPlaying(false));
      }
      return;
    }
    audio.pause();
  }, []);

  return (
    <div
      className={
        variant === "card"
          ? "relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-sm"
          : "relative flex h-[88px] flex-none flex-col overflow-hidden rounded-sm"
      }
      data-testid={stageTestId}
      data-audio-has-source={hasAudio ? "true" : "false"}
    >
      {hasAudio ? (
        <>
          <audio
            ref={audioRef}
            src={mediaFileUrl(path, GATEWAY_BASE_URL, getWorkspaceCacheTag())}
            preload="metadata"
            className="hidden"
            data-testid="media-node-element"
            onLoadedData={() => setLoadState("loaded")}
            onError={() => setLoadState("failed")}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onEnded={() => setPlaying(false)}
          />
          <AudioWaveform relativePath={path} fill />
        </>
      ) : (
        <PlaceholderWaveform />
      )}
      <Button
        type="button"
        variant="secondary"
        size="icon"
        className={
          variant === "card"
            ? "nodrag nopan nowheel z-10 absolute top-1/2 left-1/2 size-10 -translate-x-1/2 -translate-y-1/2 rounded-full border border-border bg-popover/95 text-foreground shadow-pop hover:bg-secondary disabled:opacity-60"
            : "nodrag nopan nowheel z-10 absolute top-1/2 left-1/2 size-8 -translate-x-1/2 -translate-y-1/2 rounded-full border border-border bg-popover/95 text-foreground shadow-pop hover:bg-secondary disabled:opacity-60"
        }
        data-testid={toggleTestId}
        aria-label={playing ? "暂停" : "播放"}
        aria-pressed={playing}
        disabled={!hasAudio}
        title={hasAudio ? undefined : EMPTY_AUDIO_HINT}
        onClick={toggle}
      >
        {playing ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
      </Button>
      {!hasAudio ? (
        // 这句不许和波形糊在一起。波形铺满整块，所以给提示
        // **叠一层实底**（卡底色）而不是直接把灰字压到波形条上；播放钮 z-10 置顶，
        // 底条从它下面穿过也不遮按钮。
        <span
          className="pointer-events-none absolute inset-x-1.5 bottom-1 z-0 rounded-sm border border-border/60 bg-card/95 px-1 py-0.5 text-center text-[11px] leading-[1.3] text-muted-foreground shadow-sm"
          data-testid={emptyHintTestId}
        >
          {EMPTY_AUDIO_HINT}
        </span>
      ) : loadState === "loading" ? (
        <span className="pointer-events-none absolute right-1.5 bottom-1 text-[10px] leading-none text-muted-foreground">
          {LOADING_TEXT}
        </span>
      ) : loadState === "failed" ? (
        <span className="pointer-events-none absolute right-1.5 bottom-1 text-[10px] leading-none text-destructive">
          文件打不开
        </span>
      ) : null}
    </div>
  );
}
