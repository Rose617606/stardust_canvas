/** 卡片预览槽：多张卡片共用的同一底座（主体卡/项目卡/项目资产/附件行/记忆钉/画布媒体/贴纸）。
 *
 * ## 职责边界
 *
 * 本组件只收口四件事：外壳（比例/裁切/底色）、无图兜底（类型图标）、加载骨架、
 * 图片槽（延迟加载、宽度桶、失败回退）。业务字段不进这里；类型图标与实体的
 * 映射也由各卡自行决定——本组件只提供 `PreviewKind` 这一排默认图标档。
 *
 * ## 四态
 *
 * - `empty`：没有可用的 src → 直接画调用方的 `fallback`；
 * - `loading`：有 src、字节未到 → `fallback` 打底，大槽可再叠 `placeholder`；
 * - `ready`：`onLoad` → 图片 150ms 淡入（用户偏好减少动效时直接显示）；
 * - `failed`：`onError` → 卸载 `<img>` 并回到 `fallback`（浏览器不再重试，也不留破图）。
 *
 * ## 缩略宽度
 *
 * 图片类 URL 支持 `?w=` 服务端缩略（图片侧缩放、视频侧抽帧）。宽度按
 * `显示宽度 × min(DPR, 2)` 换算物理宽，再取 `[64,128,256,512,1024,2048]` 中
 * 第一个够用的桶，上限 2048。统一由 `withThumbnailWidth` 追加，调用方只报显示宽度。
 *
 * ## 图标用足色而非半透明
 *
 * 槽内图标用 `text-muted-foreground` 足色（对 `bg-muted` 约 4.9:1）。若降到 60%
 * 不透明度只剩约 2.3:1，低于非文字内容 3:1 的对比度下限，故不采用。
 */

import {
  File as FileIcon,
  FileArchive,
  FileCode,
  FileText,
  FileVideo,
  Image as ImageIcon,
  Music,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import { appendQueryParam } from "../api/mediaUrl";
import { cn } from "../lib/utils";
import { AspectRatio } from "./ui/aspect-ratio";
import { Skeleton } from "./ui/skeleton";

/** 兜底图标的语义档：调用方按文件类型选一档，只决定图标，不决定布局。 */
export type PreviewKind =
  | "image"
  | "video"
  | "audio"
  | "text"
  | "file"
  | "archive"
  | "code";

/** 槽型。三个固定比例，或 `fill`——不套比例壳，尺寸完全交给外层/节点。 */
export type PreviewRatio = "4/3" | "1/1" | "16/9" | "fill";

const RATIO_VALUES: Readonly<Record<Exclude<PreviewRatio, "fill">, number>> = {
  "4/3": 4 / 3,
  "1/1": 1,
  "16/9": 16 / 9,
};

/** 缩略宽桶（像素）；取第一个不小于物理宽的桶，超出末尾则封顶。 */
const THUMBNAIL_WIDTH_BUCKETS = [64, 128, 256, 512, 1024, 2048] as const;
/** DPR 封顶：超过 2 的物理宽换不来看得见的清晰度，只多耗带宽。 */
const MAX_THUMBNAIL_DPR = 2;
const MAX_THUMBNAIL_WIDTH = 2048;
const THUMBNAIL_WIDTH_PARAM = "w";

/** 服务端缩略宽度链是否可用；关掉时 `withThumbnailWidth` 直接返回 URL。 */
export const THUMBNAIL_WIDTH_SUPPORTED = true;

/** 加载失败时补进标题的文案。 */
export const PREVIEW_FAILED_TEXT = "加载失败";

/** 非紧凑兜底槽的图标尺寸（像素）。 */
const FALLBACK_ICON_SIZE = 32;
/** 紧凑兜底槽的图标尺寸（像素）。 */
const COMPACT_FALLBACK_ICON_SIZE = 16;
/** 兜底图标的线宽：1.5 与大卡视觉重量对齐。 */
const FALLBACK_ICON_STROKE_WIDTH = 1.5;

const KIND_ICON: Readonly<Record<PreviewKind, LucideIcon>> = {
  image: ImageIcon,
  video: FileVideo,
  audio: Music,
  text: FileText,
  file: FileIcon,
  archive: FileArchive,
  code: FileCode,
};

/** 图片加载阶段的取值域；集中成常量，避免阶段字符串散落在各个分支里。 */
const IMAGE_PHASE = {
  LOADING: "loading",
  READY: "ready",
  FAILED: "failed",
} as const;

type ImagePhase = (typeof IMAGE_PHASE)[keyof typeof IMAGE_PHASE];

/** 浏览器 DPR；无 `window`（服务端渲染/预渲染）时按 1 处理。 */
function currentDevicePixelRatio(): number {
  if (typeof window === "undefined") return 1;
  return window.devicePixelRatio || 1;
}

/** CSS 显示宽度 → 缩略宽桶：先按 DPR 换算物理宽，再向上取第一个够用的桶。 */
function thumbnailWidthOf(displayWidth: number): number {
  const dpr = Math.min(currentDevicePixelRatio(), MAX_THUMBNAIL_DPR);
  const physicalWidth = Math.max(1, Math.ceil(displayWidth * dpr));
  for (const bucket of THUMBNAIL_WIDTH_BUCKETS) {
    if (physicalWidth <= bucket) return bucket;
  }
  return MAX_THUMBNAIL_WIDTH;
}

/** 给缩略图 URL 追加宽度参数；空 URL 与开关关闭时直接返回。 */
export function withThumbnailWidth(url: string, displayWidth: number): string {
  if (url.length === 0) return url;
  if (!THUMBNAIL_WIDTH_SUPPORTED) return url;
  return appendQueryParam(
    url,
    THUMBNAIL_WIDTH_PARAM,
    thumbnailWidthOf(displayWidth),
  );
}

export interface PreviewFrameProps {
  /** 默认 4:3；`fill` 不加比例壳。 */
  readonly ratio?: PreviewRatio;
  readonly className?: string;
  readonly children?: ReactNode;
  /** 现有钉子的 testid（项目卡把 `projects-cover` 挂在这一层）。 */
  readonly dataTestId?: string;
  /** 状态锚，供外部按四态等待。`idle`（还没开始探测）与 `empty`（探测完确无图）
   *  必须是两个值——混写会让「等待离开 loading」在尚未开始时就误判通过。 */
  readonly dataCoverState?: string;
}

/** 只负责「框」：比例、裁切、底色。 */
export function PreviewFrame({
  ratio = "4/3",
  className,
  children,
  dataTestId,
  dataCoverState,
}: PreviewFrameProps) {
  const frameClassName = cn("relative overflow-hidden bg-muted", className);
  if (ratio === "fill") {
    return (
      <div
        className={frameClassName}
        data-testid={dataTestId}
        data-cover-state={dataCoverState}
      >
        {children}
      </div>
    );
  }
  return (
    <AspectRatio
      ratio={RATIO_VALUES[ratio]}
      className={frameClassName}
      data-testid={dataTestId}
      data-cover-state={dataCoverState}
    >
      {/* 比例壳的根靠 padding-bottom 撑高、自身高度为 0，子节点必须绝对定位才
          铺得满；统一在这里包一层，各调用点就不必自己写 absolute inset-0。 */}
      <div className="absolute inset-0">{children}</div>
    </AspectRatio>
  );
}

export interface PreviewFallbackProps {
  readonly kind: PreviewKind;
  /** 非紧凑槽才显示；不给就不写（大卡默认只有图标）。 */
  readonly title?: string;
  /** 次行信息（名称/大小/路径），截断显示。 */
  readonly meta?: string;
  /** 40/48 行内槽：只留 16px 图标，不出文字。 */
  readonly compact?: boolean;
  /** 加载失败：默认把标题补成失败文案并走 destructive 色。 */
  readonly failed?: boolean;
  /** 图标覆盖：调用方需要通用图标（如 `Library`）时传入，替代类型图标。 */
  readonly icon?: LucideIcon;
  readonly className?: string;
}

/** “没有图时画什么”：类型图标打底；不写「无预览」这类负面提示。 */
export function PreviewFallback({
  kind,
  title,
  meta,
  compact = false,
  failed = false,
  icon,
  className,
}: PreviewFallbackProps) {
  const Icon = icon ?? KIND_ICON[kind];
  const resolvedTitle = title ?? (failed ? PREVIEW_FAILED_TEXT : undefined);
  const showTitle = !compact && resolvedTitle !== undefined;
  const showMeta = !compact && meta !== undefined;
  // 纯装饰（无文字）时整块不进读屏；有标题/元信息时保留可读性。
  const hasVisibleText = showTitle || showMeta;
  return (
    <div
      className={cn(
        "flex size-full flex-col items-center justify-center gap-1 bg-muted text-muted-foreground",
        compact && "gap-0",
        className,
      )}
      aria-hidden={hasVisibleText ? undefined : "true"}
    >
      <Icon
        aria-hidden="true"
        size={compact ? COMPACT_FALLBACK_ICON_SIZE : FALLBACK_ICON_SIZE}
        strokeWidth={FALLBACK_ICON_STROKE_WIDTH}
        className="shrink-0"
      />
      {showTitle ? (
        <span
          className={cn(
            "max-w-full truncate text-[11px] leading-tight",
            failed && "font-medium text-destructive",
          )}
        >
          {resolvedTitle}
        </span>
      ) : null}
      {showMeta ? (
        <span className="max-w-full truncate text-[10px] leading-tight text-muted-foreground/80">
          {meta}
        </span>
      ) : null}
    </div>
  );
}

export interface PreviewSkeletonProps {
  /** 默认 `fill`（由外层给尺寸）；给比例时自带比例壳。 */
  readonly ratio?: PreviewRatio;
  readonly className?: string;
}

/** 加载骨架 —— 只给大封面/媒体槽用；尊重 `prefers-reduced-motion`。 */
export function PreviewSkeleton({
  ratio = "fill",
  className,
}: PreviewSkeletonProps) {
  const skeleton = (
    <Skeleton
      className={cn(
        "size-full rounded-none motion-reduce:animate-none",
        className,
      )}
    />
  );
  return ratio === "fill" ? skeleton : (
    <PreviewFrame ratio={ratio}>{skeleton}</PreviewFrame>
  );
}

export interface PreviewImageProps {
  /** 已解析的 URL（空串/undefined 都按 empty 处理）。 */
  readonly src?: string;
  /** CSS 显示宽度；用于换算缩略宽桶。 */
  readonly displayWidth: number;
  /** 默认空串：名字就在卡/行里，读屏不重复念。 */
  readonly alt?: string;
  readonly objectFit?: "cover" | "contain";
  /** 无 src / 加载失败时画什么。 */
  readonly fallback: ReactNode;
  /** 加载中额外盖在 fallback 上的内容（只给大槽；默认不画）。 */
  readonly placeholder?: ReactNode;
  /** 失败回执（`empty` 留给将来需要区分“没给地址”的调用方）。 */
  readonly onFallback?: (reason: "empty" | "error") => void;
  /** 现有钉子的 testid 要落在真正的 `<img>` 上（如记忆钉的预览）。 */
  readonly imgTestId?: string;
  readonly className?: string;
}

/** 图 + 失败兜底 + 淡入。失败后卸载 `<img>`，不留破图。 */
export function PreviewImage({
  src,
  displayWidth,
  alt = "",
  objectFit = "cover",
  fallback,
  placeholder,
  onFallback,
  imgTestId,
  className,
}: PreviewImageProps) {
  if (src === undefined || src.length === 0) {
    return <>{fallback}</>;
  }
  const resolvedSrc = withThumbnailWidth(src, displayWidth);
  return (
    <PreviewImageContent
      key={resolvedSrc}
      resolvedSrc={resolvedSrc}
      alt={alt}
      objectFit={objectFit}
      fallback={fallback}
      placeholder={placeholder}
      onFallback={onFallback}
      imgTestId={imgTestId}
      className={className}
    />
  );
}

/** 按 src 作 key 的内层实现（`key` 由 `PreviewImage` 传）。
 *
 * 为什么用「换源即重新挂载」而不是在 `useEffect` 里重置状态：浏览器缓存命中时，
 * `onLoad` 可能在父组件 effect 之前就触发；旧写法 `useEffect(() => setState(...), [src])`
 * 会把已经 ready 的状态再打回 loading，图片就永远停在 `opacity:0`。
 * `key={resolvedSrc}` 让换源等于重新挂载：阶段天然从 loading 起，也没有迟到的
 * effect 能把它打回去。 */
function PreviewImageContent({
  resolvedSrc,
  alt,
  objectFit,
  fallback,
  placeholder,
  onFallback,
  imgTestId,
  className,
}: {
  readonly resolvedSrc: string;
  readonly alt: string;
  readonly objectFit: "cover" | "contain";
  readonly fallback: ReactNode;
  readonly placeholder: ReactNode | undefined;
  readonly onFallback: ((reason: "empty" | "error") => void) | undefined;
  readonly imgTestId: string | undefined;
  readonly className: string | undefined;
}) {
  const [phase, setPhase] = useState<ImagePhase>(IMAGE_PHASE.LOADING);

  if (phase === IMAGE_PHASE.FAILED) {
    return <>{fallback}</>;
  }

  const isReady = phase === IMAGE_PHASE.READY;
  return (
    <span className="relative block size-full">
      <span className="absolute inset-0" aria-hidden="true">
        {fallback}
      </span>
      {!isReady && placeholder !== undefined ? (
        <span className="absolute inset-0" aria-hidden="true">
          {placeholder}
        </span>
      ) : null}
      <img
        src={resolvedSrc}
        alt={alt}
        loading="lazy"
        decoding="async"
        draggable={false}
        data-testid={imgTestId}
        onLoad={() => setPhase(IMAGE_PHASE.READY)}
        onError={() => {
          setPhase(IMAGE_PHASE.FAILED);
          onFallback?.("error");
        }}
        className={cn(
          "absolute inset-0 size-full transition-opacity duration-150 motion-reduce:transition-none",
          objectFit === "cover" ? "object-cover" : "object-contain",
          isReady ? "opacity-100" : "opacity-0",
          className,
        )}
      />
    </span>
  );
}
