/** 图片超分的目标尺寸浮层：按分辨率档位（1080p／2K／4K）换算成绝对宽高，
 * 保持原图比例；量不到原图尺寸时退回「原始×4」（不传 target 键，由后端处理）。
 *
 * ## 档位口径（与现有视频超分对齐）
 *
 * - 1080p＝**短边 1080**、2K＝**长边 2048**：逐条对齐
 *   `src/server/routers/media_edit.py` 的 `_super_resolution_target_edges`
 *   （1080p 只给短边；2K 给短边 1080＋长边 2048）；
 * - 4K＝**长边 4096**：视频本地轨没有 4K 档，与
 *   `src/canvas/media_editor_local.py` 的 `MOVE_OBJECT_RESOLUTION_LONGEST_EDGE`
 *   里 `"4K": 4096` 的同一口径（同一仓里 2K＝2048／4K＝4096 的既有映射）。
 *
 * ## 为什么前端换像素，而不是把档位名发给后端
 *
 * 图片超分打的是 `POST /api/edit/enhance-image`，它的 DTO 只收绝对
 * `target_width`／`target_height`（`src/server/routers/media_edit.py` 的
 * `ENHANCE_IMAGE_FIELDS`），没有 `resolution` 档位键；而工作流货单本来就把这两格
 * 落到 resize 的宽高（`comfyui-workflows/realesrgan_enhance.manifest.json` 的
 * `target_width`／`target_height`）⇒ 前端只做"档位 → 像素"的换算，不改传输面、
 * 不改后端、不改工作流。
 *
 * ## 原图尺寸从哪来
 *
 * 节点 data 与资产索引都没有宽高 ⇒ 浮层用既有测量端口 `measureImageSize`
 * （`edit/outpaintComposite.ts`）量一次 `/files/` 那张图。量不到时**不编尺寸**：
 * 档位提交被挡住，用户可改选「原始×4」——那条仍走旧的"不发 target 键"路径，
 * 由 `src/canvas/media_editor_local.py` 的 `REALESRGAN_DEFAULT_SCALE` 兜底。
 * ★ 该档的**显示尺寸**也与后端同式（P-449）：源图 ×4，长边超 8192 时两维按
 * 同一因子等比夹取——否则界面会写 10944×6144，而真实执行是 8192×4599。
 *
 * ★ 图片侧没有后端预览口（`/api/edit/super-resolution/preview` 只收 `video_path`，
 * 且算的是 FlashVSR 视频工作流）⇒ 这里显示的"输出 W×H"不是探测结果，而是与提交
 * **共用同一个纯函数**算出的派生尺寸；显示与请求不许各算一套。
 */

import { useEffect, useId, useMemo, useState } from "react";

import { GATEWAY_BASE_URL, mediaFileUrl } from "../api/mediaUrl";
import { getWorkspaceCacheTag } from "../api/workspaceTag";
import { Button } from "../components/ui/button";
import { domImageCanvasPort } from "./imageCanvasPort";
import { measureImageSize } from "./outpaintComposite";

export interface ImageSuperResolutionTarget {
  readonly targetWidth?: number;
  readonly targetHeight?: number;
}

/** 三档分辨率（顺序＝上屏顺序）。 */
export const IMAGE_SUPER_RESOLUTION_TIERS = ["1080p", "2K", "4K"] as const;
export type ImageSuperResolutionTier = (typeof IMAGE_SUPER_RESOLUTION_TIERS)[number];

/** 「原始×4」兜底档：不发 target 键，由后端保持源图 ×4（长边超 8192 时等比夹取）。 */
export const IMAGE_SUPER_RESOLUTION_SOURCE_X4 = "source-x4" as const;
export type ImageSuperResolutionChoice =
  | ImageSuperResolutionTier
  | typeof IMAGE_SUPER_RESOLUTION_SOURCE_X4;

/** 默认档：2K（1080p 对多数图片偏小；4K 更慢更吃显存。2K 是中间档）。 */
export const DEFAULT_IMAGE_SUPER_RESOLUTION_CHOICE: ImageSuperResolutionChoice = "2K";

/** 档位 → 锚哪条边。口径出处见模块头。 */
interface ImageSuperResolutionTierRule {
  readonly edge: "short" | "long";
  readonly pixels: number;
}
export const IMAGE_SUPER_RESOLUTION_TIER_RULES: Record<
  ImageSuperResolutionTier,
  ImageSuperResolutionTierRule
> = {
  "1080p": { edge: "short", pixels: 1080 },
  "2K": { edge: "long", pixels: 2048 },
  "4K": { edge: "long", pixels: 4096 },
};

/** 后端 `REALESRGAN_DEFAULT_SCALE` 的前端对应值：只用于「原始×4」档的显示，
 * 不参与请求（那一档不发 target 键）。 */
const IMAGE_SUPER_RESOLUTION_SOURCE_X4_FACTOR = 4;

/** 后端 `REALESRGAN_MAX_OUTPUT_SIDE` 的前端对应值：stock ComfyUI `ImageScale` 的
 * INT 上限（超过会被静默钳宽，比例被改——P-449）。 */
const IMAGE_SUPER_RESOLUTION_MAX_OUTPUT_SIDE = 8192;

export interface ImageSuperResolutionTargetPixels {
  readonly targetWidth: number;
  readonly targetHeight: number;
}

/** 档位 → 绝对像素：档位就是**输出目标**（与视频超分选"这一档"同义），
 * 以源图比例为锚等比缩放——不拉伸；源图更大时缩到该档、更小时放大到该档。 */
export function computeImageSuperResolutionTarget(
  sourceWidth: number,
  sourceHeight: number,
  tier: ImageSuperResolutionTier,
): ImageSuperResolutionTargetPixels {
  if (
    !Number.isInteger(sourceWidth) ||
    sourceWidth <= 0 ||
    !Number.isInteger(sourceHeight) ||
    sourceHeight <= 0
  ) {
    throw new Error("超分：原图宽高必须是正整数，量不出尺寸时不能按档位换算。");
  }
  const rule = IMAGE_SUPER_RESOLUTION_TIER_RULES[tier];
  if (rule === undefined) {
    throw new Error(`超分：不认识的分辨率档位 ${String(tier)}。`);
  }
  const sourceShortEdge = Math.min(sourceWidth, sourceHeight);
  const sourceLongEdge = Math.max(sourceWidth, sourceHeight);
  const sourceEdge = rule.edge === "short" ? sourceShortEdge : sourceLongEdge;
  // Why 不夹"不许小于源图"：档位是**输出目标**，用户选 1080p 就是想拿 1080p
  //（源图更大时按比例缩到该档）；夹住会让"选 1080p 却输出 4K"变成界面骗人。
  const scale = rule.pixels / sourceEdge;
  return {
    targetWidth: Math.max(1, Math.round(sourceWidth * scale)),
    targetHeight: Math.max(1, Math.round(sourceHeight * scale)),
  };
}

/** 「原始×4」档的显示尺寸：与后端 `_realesrgan_default_size` **同一公式**。
 *
 * 源图 ×4；长边超 `IMAGE_SUPER_RESOLUTION_MAX_OUTPUT_SIDE` 时两维乘**同一个**
 * 因子等比夹取（长边四舍五入到上限）。Why 必须与后端同式：后端真实提交/执行的是夹取后
 * 的尺寸，界面若还写 10944×6144，用户看到的输出尺寸就是假的（P-449）。
 * 仅用于显示；该档提交仍不发 target 键，由后端按同一公式兜底。
 */
export function computeImageSuperResolutionSourceX4(
  sourceWidth: number,
  sourceHeight: number,
): ImageSuperResolutionTargetPixels {
  if (
    !Number.isInteger(sourceWidth) ||
    sourceWidth <= 0 ||
    !Number.isInteger(sourceHeight) ||
    sourceHeight <= 0
  ) {
    throw new Error("超分：原图宽高必须是正整数，量不出尺寸时不能按倍数换算。");
  }
  const width = sourceWidth * IMAGE_SUPER_RESOLUTION_SOURCE_X4_FACTOR;
  const height = sourceHeight * IMAGE_SUPER_RESOLUTION_SOURCE_X4_FACTOR;
  const longestEdge = Math.max(width, height);
  if (longestEdge <= IMAGE_SUPER_RESOLUTION_MAX_OUTPUT_SIDE) {
    return { targetWidth: width, targetHeight: height };
  }
  const scale = IMAGE_SUPER_RESOLUTION_MAX_OUTPUT_SIDE / longestEdge;
  return {
    targetWidth: Math.max(1, Math.round(width * scale)),
    targetHeight: Math.max(1, Math.round(height * scale)),
  };
}

/** 测量结果三态：读尺寸中／拿到正整数宽高／量不到（说清原因）。 */
type SourceSizeState =
  | { status: "loading" }
  | { status: "ready"; width: number; height: number }
  | { status: "failed"; message: string };

function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

/** 生产缺省测量口：工作区相对路径 → `/files/` URL → 浏览器 `new Image()`。 */
async function measureSourceSizeFromPath(
  sourcePath: string,
): Promise<{ width: number; height: number }> {
  const sourceUrl = mediaFileUrl(sourcePath, GATEWAY_BASE_URL, getWorkspaceCacheTag());
  return measureImageSize(sourceUrl, domImageCanvasPort, "超分");
}

interface ImageSuperResolutionPopoverProps {
  readonly running: boolean;
  /** 源图工作区相对路径；缺省＝量不到尺寸（只能选「原始×4」）。 */
  readonly sourcePath?: string;
  /** 测试注入的尺寸测量口；生产不传（走上面的 `measureSourceSizeFromPath`）。 */
  readonly measureSourceSize?: (
    sourcePath: string,
  ) => Promise<{ width: number; height: number }>;
  readonly onConfirm: (target: ImageSuperResolutionTarget) => void;
  readonly onCancel: () => void;
}

export const IMAGE_SUPER_RESOLUTION_POPOVER_TESTID = "image-super-resolution-popover";
export const IMAGE_SUPER_RESOLUTION_RESOLUTION_TESTID = "image-super-resolution-resolution";
export const IMAGE_SUPER_RESOLUTION_OUTPUT_TESTID = "image-super-resolution-output";
export const IMAGE_SUPER_RESOLUTION_SUBMIT_TESTID = "image-super-resolution-submit";

export function ImageSuperResolutionPopover({
  running,
  sourcePath,
  measureSourceSize,
  onConfirm,
  onCancel,
}: ImageSuperResolutionPopoverProps): React.ReactElement {
  const selectId = useId();
  const [choice, setChoice] = useState<ImageSuperResolutionChoice>(
    DEFAULT_IMAGE_SUPER_RESOLUTION_CHOICE,
  );
  const [sourceSize, setSourceSize] = useState<SourceSizeState>({ status: "loading" });
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setSourceSize({ status: "loading" });
    if (typeof sourcePath !== "string" || sourcePath.trim() === "") {
      setSourceSize({ status: "failed", message: "没有源图路径。" });
      return;
    }
    const measure = measureSourceSize ?? measureSourceSizeFromPath;
    let pending: Promise<{ width: number; height: number }>;
    try {
      pending = Promise.resolve(measure(sourcePath));
    } catch (cause) {
      setSourceSize({
        status: "failed",
        message: cause instanceof Error ? cause.message : String(cause),
      });
      return;
    }
    void pending
      .then((size) => {
        if (cancelled) return;
        if (!isPositiveInteger(size.width) || !isPositiveInteger(size.height)) {
          setSourceSize({
            status: "failed",
            message: `量到的宽高不是正整数（${String(size.width)}×${String(size.height)}）。`,
          });
          return;
        }
        setSourceSize({ status: "ready", width: size.width, height: size.height });
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setSourceSize({
          status: "failed",
          message: cause instanceof Error ? cause.message : String(cause),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [measureSourceSize, sourcePath]);

  // Why 在渲染期算一次、提交时复用同一份：显示与请求共用一个对象，
  // 不可能出现"界面写 2048×1152、请求发别的一组"。
  const computedTarget = useMemo((): ImageSuperResolutionTargetPixels | null => {
    if (choice === IMAGE_SUPER_RESOLUTION_SOURCE_X4 || sourceSize.status !== "ready") {
      return null;
    }
    return computeImageSuperResolutionTarget(sourceSize.width, sourceSize.height, choice);
  }, [choice, sourceSize]);

  // 「原始×4」档只用于显示（提交不发 target 键），但显示也必须与后端同式夹取。
  const sourceX4Target = useMemo((): ImageSuperResolutionTargetPixels | null => {
    if (sourceSize.status !== "ready") {
      return null;
    }
    return computeImageSuperResolutionSourceX4(sourceSize.width, sourceSize.height);
  }, [sourceSize]);
  // 只有真的超限时才在文案里提夹取；未超限保持原来的「（源图×4）」。
  const sourceX4Clamped =
    sourceSize.status === "ready" &&
    Math.max(sourceSize.width, sourceSize.height) * IMAGE_SUPER_RESOLUTION_SOURCE_X4_FACTOR >
      IMAGE_SUPER_RESOLUTION_MAX_OUTPUT_SIDE;

  const submit = (): void => {
    try {
      if (choice === IMAGE_SUPER_RESOLUTION_SOURCE_X4) {
        setError(null);
        onConfirm({ targetWidth: undefined, targetHeight: undefined });
        return;
      }
      if (computedTarget === null) {
        throw new Error(
          sourceSize.status === "loading"
            ? "正在读取原图尺寸，请稍候。"
            : "量不到原图尺寸；请改选「原始×4」。",
        );
      }
      setError(null);
      onConfirm({
        targetWidth: computedTarget.targetWidth,
        targetHeight: computedTarget.targetHeight,
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  };

  const outputText = ((): string => {
    if (choice === IMAGE_SUPER_RESOLUTION_SOURCE_X4) {
      if (sourceSize.status !== "ready" || sourceX4Target === null) {
        return "源图×4（由后端按原图尺寸处理）";
      }
      const clampNote = sourceX4Clamped ? "；超 8192 等比夹取" : "";
      return `输出 ${sourceX4Target.targetWidth}×${sourceX4Target.targetHeight}（源图×4${clampNote}）`;
    }
    if (sourceSize.status === "loading") {
      return "正在读取原图尺寸…";
    }
    if (sourceSize.status === "failed") {
      return "量不到原图尺寸，可改选「原始×4」";
    }
    return `输出 ${computedTarget?.targetWidth ?? "?"}×${computedTarget?.targetHeight ?? "?"}（保持原图比例）`;
  })();

  const submitDisabled =
    running ||
    (choice !== IMAGE_SUPER_RESOLUTION_SOURCE_X4 && sourceSize.status !== "ready");

  return (
    <form
      data-testid={IMAGE_SUPER_RESOLUTION_POPOVER_TESTID}
      noValidate
      className="nodrag nopan nowheel flex w-full min-w-0 flex-col gap-2 rounded-lg border border-border bg-card p-2.5 shadow-sm"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <div className="text-[13px] leading-[1.3] font-medium text-foreground">超分</div>
      <div className="flex flex-col gap-1">
        <label htmlFor={selectId} className="text-[11px] text-muted-foreground">
          分辨率
        </label>
        <select
          id={selectId}
          data-testid={IMAGE_SUPER_RESOLUTION_RESOLUTION_TESTID}
          className="h-6 w-full min-w-0 cursor-pointer rounded-sm border border-input bg-background px-2 text-[12px] text-foreground disabled:cursor-not-allowed disabled:opacity-60"
          value={choice}
          disabled={running}
          title={
            sourceSize.status === "failed"
              ? sourceSize.message
              : "1080p＝短边 1080；2K＝长边 2048；4K＝长边 4096"
          }
          onChange={(event) => {
            setChoice(event.target.value as ImageSuperResolutionChoice);
            setError(null);
          }}
        >
          {IMAGE_SUPER_RESOLUTION_TIERS.map((tier) => (
            <option key={tier} value={tier}>
              {tier}
            </option>
          ))}
          <option value={IMAGE_SUPER_RESOLUTION_SOURCE_X4}>原始×4</option>
        </select>
      </div>
      <span
        data-testid={IMAGE_SUPER_RESOLUTION_OUTPUT_TESTID}
        className="min-w-0 text-[11px] leading-[1.3] text-muted-foreground"
        title={sourceSize.status === "failed" ? sourceSize.message : undefined}
      >
        {outputText}
      </span>
      <span className="text-[10px] leading-[14px] text-muted-foreground">
        按原图比例换算，不拉伸。
      </span>
      {/* Why 写明轨道口径：本地轨固定 ×4 再出目标尺寸，档位不是倍数；
          不写清楚用户会以为「1080p/2K/4K」是可选的放大倍数。 */}
      <span className="text-[10px] leading-[14px] text-muted-foreground">
        本地轨固定 ×4 放大，再按所选分辨率输出；这里选的是输出尺寸，不是放大倍数。倍数设置仅云端轨生效。
      </span>
      {error !== null ? (
        <span role="alert" className="text-[11px] leading-[1.3] text-destructive">
          {error}
        </span>
      ) : null}
      <div className="flex items-center justify-end gap-1.5">
        <Button type="button" variant="ghost" size="sm" disabled={running} onClick={onCancel}>
          取消
        </Button>
        <Button
          type="submit"
          size="sm"
          disabled={submitDisabled}
          data-testid={IMAGE_SUPER_RESOLUTION_SUBMIT_TESTID}
        >
          {running ? "正在跑…" : "生成"}
        </Button>
      </div>
    </form>
  );
}
