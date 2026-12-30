/** 贴纸节点：画布上一张**不可缩放、不可连线**的装饰卡。
 *
 * ## 数据四键（坏形状一律落到安全缺省——画布 JSON 可能被手工改过）
 *
 * | 键 | 含义 | 缺省 |
 * |---|---|---|
 * | `brandId` | 内建贴纸资产 id | 查不到 → 退回 emoji 面 |
 * | `emoji` | 文本面 | `DEFAULT_STICKER_EMOJI`（绝不留空白） |
 * | `rotation` | 旋转角（度） | `0`（非有限数同样按 0） |
 * | `targetId` | 指向节点 id，落到 `data-sticker-target-id` | 不写该属性 |
 *
 * ## 外观两条
 *
 * 1. **资产失败也画得出东西**：资产图 404/加载失败时退回 emoji，不把破图留在画布上。
 * 2. **字与描边走主题变量**：文字用 `--foreground`、描边用 `--background`，换肤时自动
 *    跟随；描边用宽高两枚独立属性画在字外，不占布局（`paintOrder` 保证描边在字下）。
 *
 * ## 形态
 *
 * - 不可缩放：注册表不给端口，也不挂 resize 框；
 * - 选中态＝1px 内描边（inset box-shadow），不占布局，且与贴纸面同步旋转；
 * - 根节点承担 `role="img"` 与可访问名，内部图/字只作视觉内容。
 */

import { useEffect, useState, type CSSProperties } from "react";
import type { NodeProps } from "@xyflow/react";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { NODE_DEFAULT_SIZE_BY_TYPE } from "../canvas/constants";
import { DEFAULT_STICKER_EMOJI, getStickerAsset } from "./stickerAssets";

/** 贴纸默认边长（与后端 `STICKER_CARD_SIZE` 同值）；取 `constants.ts` 那张总表。 */
const STICKER_NODE_DEFAULT_SIZE = NODE_DEFAULT_SIZE_BY_TYPE.sticker;

const ROOT_CLASS = "relative flex items-center justify-center";
const ART_CLASS = "sticker-art relative flex size-full items-center justify-center select-none";
const ASSET_IMAGE_CLASS = "relative size-full select-none object-contain";
const EMOJI_GLYPH_CLASS =
  "relative flex size-full items-center justify-center text-[2.75rem] leading-none";
const FRAME_CLASS = "pointer-events-none absolute inset-0 rounded-[10px]";

/** 描边宽度（像素）：画在字外，不算进贴纸尺寸。 */
const EMOJI_STROKE_WIDTH = "4px";

/** emoji 面的墨色与描边；变量都取自项目主题契约，换肤自动跟随。 */
const EMOJI_INK_STYLE: CSSProperties = {
  color: "var(--foreground)",
  filter: "drop-shadow(0 2px 2px color-mix(in srgb, var(--foreground) 22%, transparent))",
  WebkitTextStrokeWidth: EMOJI_STROKE_WIDTH,
  WebkitTextStrokeColor: "var(--background)",
  paintOrder: "stroke fill",
};

/** `data` 四键的**归一化**结果（唯一读口；坏形状一律落到安全缺省）。 */
export interface StickerNodeData {
  brandId: string | undefined;
  emoji: string;
  rotation: number;
  targetId: string | undefined;
}

/** 非空字符串才当文本用；其余（含数字、空串）一律视作缺席。 */
function asOptionalText(value: unknown): string | undefined {
  return typeof value === "string" && value !== "" ? value : undefined;
}

/** 只接受有限数：`NaN` / `Infinity` 会把 `rotate()` 画坏。 */
function asRotationDegrees(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

export function stickerNodeDataOf(
  data: Record<string, unknown> | undefined,
): StickerNodeData {
  return {
    brandId: asOptionalText(data?.brandId),
    emoji: asOptionalText(data?.emoji) ?? DEFAULT_STICKER_EMOJI,
    rotation: asRotationDegrees(data?.rotation),
    targetId: asOptionalText(data?.targetId),
  };
}

/** 贴纸面与描边共用同一条旋转：两层的圆心都在卡片中心。 */
function rotatedStyle(degrees: number): CSSProperties {
  return { transform: `rotate(${degrees}deg)`, transformOrigin: "center" };
}

/** 选中与否只换描边颜色，宽度始终 1px——不因选中而抖动布局。 */
function outlineStyle(selected: boolean, degrees: number): CSSProperties {
  const outlineColor = selected ? "var(--ring)" : "var(--border)";
  return {
    ...rotatedStyle(degrees),
    boxShadow: `inset 0 0 0 1px ${outlineColor}`,
  };
}

/** 节点尺寸优先用 React Flow 量出的宽高；缺席/非正数回落到默认边长。 */
function resolvedDimension(given: number | undefined | null, fallback: number): number {
  return given != null && given > 0 ? given : fallback;
}

export function StickerNode({
  data,
  selected,
  width,
  height,
}: NodeProps<CanvasFlowNode>): React.ReactElement {
  const sticker = stickerNodeDataOf(data as Record<string, unknown> | undefined);
  const asset = getStickerAsset(sticker.brandId);

  // 换贴纸资产时清掉上一张图的失败态，否则新资产会被旧的失败状态挡住。
  const [assetFailed, setAssetFailed] = useState(false);
  useEffect(() => {
    setAssetFailed(false);
  }, [sticker.brandId]);

  // 图裂或查不到资产 ⇒ 退到 emoji 面；`shownAsset` 收窄后 JSX 里直接取 src。
  const shownAsset = asset !== undefined && !assetFailed ? asset : undefined;
  const accessibleName = `Sticker ${shownAsset?.id ?? sticker.emoji}`;
  const nodeWidth = resolvedDimension(width, STICKER_NODE_DEFAULT_SIZE.width);
  const nodeHeight = resolvedDimension(height, STICKER_NODE_DEFAULT_SIZE.height);

  return (
    <div
      className={ROOT_CLASS}
      style={{ width: nodeWidth, height: nodeHeight }}
      role="img"
      aria-label={accessibleName}
      data-testid="canvas-sticker-node"
      data-action-ui-id="canvas.sticker-node"
      data-sticker-target-id={sticker.targetId}
      data-selected={selected ? "true" : "false"}
    >
      <div
        className={ART_CLASS}
        style={rotatedStyle(sticker.rotation)}
        data-testid="canvas-sticker-art"
      >
        {shownAsset !== undefined ? (
          <img
            src={shownAsset.src}
            alt=""
            draggable={false}
            className={ASSET_IMAGE_CLASS}
            onError={() => setAssetFailed(true)}
          />
        ) : (
          <span className={EMOJI_GLYPH_CLASS} style={EMOJI_INK_STYLE}>
            {sticker.emoji}
          </span>
        )}
      </div>

      <span
        className={FRAME_CLASS}
        aria-hidden="true"
        data-testid="canvas-sticker-frame"
        data-node-selected={selected ? "true" : "false"}
        style={outlineStyle(selected, sticker.rotation)}
      />
    </div>
  );
}
