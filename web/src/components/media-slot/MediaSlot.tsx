/** 素材槽 —— 空槽 / 满槽两态（成片台改版计划第 4.2 节、第 6 节、第 7 节）。
 *
 * 形态参考：
 * - 视频首帧缩略图＝`previewApi.ts` 的 `thumbnailUrl`（服务端只对视频/音频出图，
 *   失败退 `Film` 图标）；
 * - 音频波形＝复用 `MediaPreview.tsx` 的 `AudioWaveform`；
 * - 类型角标＝文件名扩展名。
 *
 * ★ 路径不是主角：主行只给文件名，完整路径进 `title` 与下面“路径”高级区；
 * 高级区**默认收起**（早先定案），但输入框可编辑、手打入口一直可用
 * （P-140 契约 3；P-178 的反面教材是只读）。
 *
 * ★ 本文件**只消费** `PathPickButton`，不改它（计划第 10.3 节，P-140b 重叠约束）。
 */

import { useState } from "react";
import { ArrowDown, ArrowUp, Film, Music, X } from "lucide-react";

import { cn } from "../../lib/utils";
import { AudioWaveform } from "../../preview/MediaPreview";
import { thumbnailUrl } from "../../preview/previewApi";
import { PathPickButton, type PathPickSelection } from "../path-pick-button";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import {
  fileNameFromPath,
  isBlankPath,
  mediaTypeBadge,
  type MediaSlotKind,
} from "./mediaSlotDisplay";

export interface MediaSlotProps {
  readonly kind: MediaSlotKind;
  readonly path: string;
  /** 手打路径（高级区输入框）。 */
  readonly onPathChange: (next: string) => void;
  /** 文件选择回执；只在 `paths` 非空时由调用方写回。 */
  readonly onPicked?: (selection: PathPickSelection) => void;
  readonly disabled?: boolean;
  /** 路径输入框的锚（照用 `media-edit-*` 既有锚，测试线按它寻址）。 */
  readonly testId: string;
  /** 选择/替换钮的锚（照用 `media-edit-*-pick` 既有锚）。 */
  readonly pickTestId?: string;
  /** 无障碍名与空态主文案，例如“视频素材”。 */
  readonly label: string;
  readonly onRemove?: () => void;
  readonly onMoveUp?: () => void;
  readonly onMoveDown?: () => void;
  readonly canMoveUp?: boolean;
  readonly canMoveDown?: boolean;
  readonly className?: string;
}

const SLOT_LABEL_CLASS = "text-[10px] leading-none text-muted-foreground";
const PATH_INPUT_CLASS =
  "h-6 min-w-0 flex-1 rounded-sm border border-input bg-background px-1.5 font-mono text-[10px] text-foreground focus:border-ring focus:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50";

/** 视频首帧；失败退回 Film 图标。`key={path}` 由调用方保证换路径时重置失败态。 */
function VideoThumbnail({ path, alt }: { path: string; alt: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <span className="flex size-12 shrink-0 items-center justify-center rounded-sm bg-muted">
        <Film aria-hidden="true" className="size-4 text-muted-foreground" />
      </span>
    );
  }
  return (
    <img
      src={thumbnailUrl(path)}
      alt={alt}
      loading="lazy"
      className="size-12 shrink-0 rounded-sm object-cover"
      onError={() => setFailed(true)}
    />
  );
}

/** 音频波形；没有 peaks 时保留 Music 图标（不假装有波形）。 */
function AudioThumbnail({ path }: { path: string }) {
  return (
    <span className="relative flex h-10 w-20 shrink-0 items-center justify-center overflow-hidden rounded-sm bg-muted">
      <Music aria-hidden="true" className="absolute size-4 text-muted-foreground" />
      <span className="relative w-full">
        <AudioWaveform relativePath={path} />
      </span>
    </span>
  );
}

export function MediaSlot({
  kind,
  path,
  onPathChange,
  onPicked,
  disabled = false,
  testId,
  pickTestId,
  label,
  onRemove,
  onMoveUp,
  onMoveDown,
  canMoveUp = false,
  canMoveDown = false,
  className,
}: MediaSlotProps) {
  const trimmed = path.trim();
  const filled = !isBlankPath(path);
  const fileName = fileNameFromPath(trimmed);
  const accept = kind === "video" ? "video/*" : "audio/*";
  const emptyPrompt = kind === "video" ? "选择一个视频" : "选择一个音频";
  const inputId = `media-slot-path-${testId}`;

  return (
    <div className={cn("flex min-w-0 flex-col gap-1", className)}>
      {filled ? (
        <div className="flex min-w-0 items-center gap-2 rounded-lg border border-border bg-card px-2 py-1.5">
          {kind === "video" ? (
            <VideoThumbnail key={trimmed} path={trimmed} alt={fileName || label} />
          ) : (
            <AudioThumbnail key={trimmed} path={trimmed} />
          )}
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <span
              className="truncate text-[12px] leading-none text-foreground"
              title={trimmed}
            >
              {fileName || trimmed}
            </span>
            <span className="flex items-center gap-1.5">
              <Badge
                variant="outline"
                className="rounded-sm px-1 py-0.5 font-mono text-[10px] leading-none uppercase text-muted-foreground"
              >
                {mediaTypeBadge(trimmed, kind)}
              </Badge>
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-0.5">
            {onMoveUp === undefined ? null : (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-6"
                aria-label={`上移 ${fileName}`}
                disabled={disabled || !canMoveUp}
                onClick={onMoveUp}
              >
                <ArrowUp aria-hidden="true" />
              </Button>
            )}
            {onMoveDown === undefined ? null : (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-6"
                aria-label={`下移 ${fileName}`}
                disabled={disabled || !canMoveDown}
                onClick={onMoveDown}
              >
                <ArrowDown aria-hidden="true" />
              </Button>
            )}
            {/* 文案不覆盖：P-140 契约要求全站路径口统一「选择文件」（计划第 1.4 节）。 */}
            <PathPickButton
              kind="file"
              accept={accept}
              testId={pickTestId}
              disabled={disabled}
              variant="ghost"
              onPicked={onPicked}
            />
            {onRemove === undefined ? null : (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-6"
                aria-label={`移除 ${fileName}`}
                disabled={disabled}
                onClick={onRemove}
              >
                <X aria-hidden="true" />
              </Button>
            )}
          </div>
        </div>
      ) : (
        <div className="flex min-h-[72px] flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border bg-background/40 px-3 py-3 text-center">
          {kind === "video" ? (
            <Film aria-hidden="true" className="size-4 text-muted-foreground" />
          ) : (
            <Music aria-hidden="true" className="size-4 text-muted-foreground" />
          )}
          <span className={SLOT_LABEL_CLASS}>{emptyPrompt}</span>
          <PathPickButton
            kind="file"
            accept={accept}
            testId={pickTestId}
            disabled={disabled}
            onPicked={onPicked}
          />
        </div>
      )}

      <details className="rounded-md border border-border/70 bg-background/30 px-2 py-1">
        <summary className="cursor-pointer select-none text-[10px] leading-none text-muted-foreground">
          路径
        </summary>
        <div className="mt-1.5 flex flex-col gap-1">
          <label className="text-[10px] leading-none text-muted-foreground" htmlFor={inputId}>
            {label}路径（可手打）
          </label>
          <input
            id={inputId}
            className={PATH_INPUT_CLASS}
            data-testid={testId}
            value={path}
            disabled={disabled}
            placeholder="工作区相对路径或绝对路径"
            onChange={(event) => onPathChange(event.target.value)}
          />
        </div>
      </details>
    </div>
  );
}
