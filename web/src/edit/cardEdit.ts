/** 图片卡上三条小件（去背景／超分／擦除）的判据与请求体组装。
 *
 * 三条的产物与请求体口径：
 * - 去背景：不带 data URI，后端按工作区相对路径取图；
 * - 超分：可带可选的 `target_width/target_height`；不发 `tool_version`（当前轨固定 ×4）；
 * - 擦除：源图先转成 PNG 的 data URI，再发 `{image_data_uri, resolution, prompt,
 *   source_node_id, filename}`。擦除不画框、不发 `bboxes/aspect_ratio`——当前工作流
 *   按提示词整图擦除，`resolution` 是 DTO 必填的固定常量。
 *
 * 为什么把判断提成一个导出函数：卡片要拿它决定画不画按钮／禁不禁用，发请求要拿它
 * 决定发什么体——一处两份就会漂。
 */

import {
  ENHANCE_IMAGE_API_PATH,
  ERASE_API_PATH,
  REMOVE_BACKGROUND_API_PATH,
  type ImageEditResolution,
  type EraseImageBody,
} from "./mediaEditApi";
import { isWorkspaceRelativeMediaPath } from "./workspaceMediaPath";

/** 卡上三条小件的名字（按钮与用例共用一处）。 */
export type CardEditOp = "remove-bg" | "erase" | "sr";

/** 三条按钮的中文名。超分取既有叫法「超分」，不用带分辨率的后端名。 */
export const CARD_EDIT_LABELS: Record<CardEditOp, string> = {
  "remove-bg": "去背景",
  erase: "擦除",
  sr: "超分",
};

/** 去背景产物的口径。
 *
 * Why 必须上屏：产品默认轨已切到 `flux3_klein_remove_bg`，它输出的是**白底 RGB、
 * 不含透明通道**（598/616 实测；旧 `birefnet_remove_bg` 才带 alpha）。成品入册后
 * 看起来就是一张普通白底图——不说清，用户会以为"抠图坏了"或"透明底丢了"。
 * 这是产物**口径**而不是失败：原图仍在画布上可下载。
 * 撤法：产品恢复透明底（`OPERATION_SPECS` 里改回 `birefnet_remove_bg`）时删这一句。 */
export const REMOVE_BG_OPAQUE_OUTPUT_NOTE =
  "本次去背景输出为白底图片（不含透明通道）；原图仍在画布上可下载。";

/** 卡片给这一层的入参：节点 id／类型／data 三格（**不多要**——同 B1）。 */
export interface CardEditNode {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

export interface CardEditOptions {
  /** 图片超分目标宽度；缺省由后端保持源图 ×4（长边超 8192 时等比夹取）。 */
  readonly targetWidth?: number;
  /** 图片超分目标高度；只给一边时由后端按比例补齐。 */
  readonly targetHeight?: number;
}

export type CardEdit =
  | { state: "not-an-image-card" }
  | { state: "blocked"; op: CardEditOp; reason: string }
  | { state: "ready"; op: CardEditOp; path: string; body: Record<string, unknown> }
  /** ★ 点了**先开框选层**：体要等那一层产出的
   *（源图换的 data URI ＋ 千分框）才算得出来，所以这一支**不背 body**，
   * 只背开层要的那几格（形制与 `mediaEditOps` 的模式层分支一致）。 */
  | {
      state: "opens-mode";
      op: "erase";
      interaction: typeof ERASE_INTERACTION;
      /** 传输面路径（确认时按它发）。 */
      path: string;
      /** 源图的工作区相对路径（开层与取图都按它）。 */
      sourcePath: string;
      sourceNodeId: string;
    };

/** 擦除的 DTO 必填档位。界面不摆档位：当前工作流的 `ignored_params.resolution`
 * 明写不生效 ⇒ 发固定 2K，用户看不到一个"调了也没用"的控件。 */
export const DEFAULT_ERASE_RESOLUTION: ImageEditResolution = "2K";

/** 擦除的交互型：先开框选层。 */
export const ERASE_INTERACTION = "opens_mode";

function readNonBlankString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  return text === "" ? null : value;
}

function optionalTargetDimension(value: number | undefined, label: string): number | undefined {
  if (value === undefined) return undefined;
  if (!Number.isInteger(value) || value <= 0) {
    throw new Error(`超分：${label}必须是正整数。`);
  }
  return value;
}

/** 这张卡 + 这个操作现在是什么处境（**本模块唯一的判据**，卡片与发请求两处共用）。 */
export function resolveCardEdit(
  node: CardEditNode,
  op: CardEditOp,
  options: CardEditOptions = {},
): CardEdit {
  const isImage = typeof node.type === "string" && node.type === "image";
  const data = node.data ?? {};
  const imagePath = readNonBlankString(data.path);
  // 编辑要有图可编：任务卡（只有 model_id）与空卡上不给这三条入口。
  if (!isImage || imagePath === null) return { state: "not-an-image-card" };

  if (op === "erase") {
    // ★ 框选那一层已落地 ⇒ 这一格从 blocked 改判 opens-mode。
    // 判据与扩图/重绘那两格同形：图在（上面已判）＋ 路径发得出去（取图按它）。
    if (!isWorkspaceRelativeMediaPath(imagePath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    return {
      state: "opens-mode",
      op: "erase",
      interaction: ERASE_INTERACTION,
      path: ERASE_API_PATH,
      sourcePath: imagePath,
      sourceNodeId: node.id,
    };
  }
  // 超分与去背景共用同样两块来源格（擦除走上面 opens-mode，不产体）。
  const sourceFields = { image_path: imagePath, source_node_id: node.id };
  if (op === "sr") {
    const targetWidth = optionalTargetDimension(options.targetWidth, "目标宽度");
    const targetHeight = optionalTargetDimension(options.targetHeight, "目标高度");
    return {
      state: "ready",
      op,
      path: ENHANCE_IMAGE_API_PATH,
      body: {
        ...sourceFields,
        filename: `sr-${node.id}`,
        ...(targetWidth !== undefined ? { target_width: targetWidth } : {}),
        ...(targetHeight !== undefined ? { target_height: targetHeight } : {}),
      },
    };
  }
  return {
    state: "ready",
    op,
    path: REMOVE_BACKGROUND_API_PATH,
    body: {
      ...sourceFields,
      filename: `remove-bg-${node.id}`,
    },
  };
}

// ── 擦除：产出请求体那一层 ────────────────────────────────────────

/** `buildEraseCardBody` 的入参：源图换的那张 PNG ＋ 描述擦除目标的提示词。
 * ★ 已**不再收框**（框没有消费方，界面也不再画）。 */
export interface EraseCardBodyInput {
  readonly nodeId: string;
  /** `data:image/png;base64,…`（源图换了个壳，由编辑层产出）。 */
  readonly imageDataUri: string;
  /** FLUX3 无框擦除靠它描述擦除目标。界面必填；构建层对空值仍防御性拦截。 */
  readonly prompt: string;
}

/** 擦除请求体：保留 DTO 必填的 `resolution`（固定常量）与
 *  `image_data_uri`/`source_node_id`/`filename`；`bboxes`/`aspect_ratio` 不发
 * （当前货单 `ignored_params` 明写不消费）。
 *
 * ★ 防御：提示词为空在本地就说清（界面也必填；两边同判）。
 */
export function buildEraseCardBody(input: EraseCardBodyInput): EraseImageBody {
  if (typeof input.imageDataUri !== "string" || input.imageDataUri.trim() === "") {
    throw new Error("擦除：data URI 不能为空（DTO 那格是必填非空）。");
  }
  const prompt = typeof input.prompt === "string" ? input.prompt.trim() : "";
  if (prompt === "") {
    throw new Error("擦除：请先描述要擦掉的对象（当前工作流按提示词整图擦除）。");
  }
  return {
    image_data_uri: input.imageDataUri,
    // DTO 必填、货单忽略：固定档位只用于过契约，不再摆一个用户调不动结果的控件。
    resolution: DEFAULT_ERASE_RESOLUTION,
    prompt,
    source_node_id: input.nodeId,
    filename: `erase-${input.nodeId}`,
  };
}
