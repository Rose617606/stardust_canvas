/** 8 个内建贴纸资产——Stardust 原创扁平几何 SVG，打包进前端 bundle。
 *
 * 每张资产由 `id`（画布数据里的 `brandId`）、中文标签与打包后的图片地址三部分组成。
 * 图片走 Vite 资产导入：构建时产出带哈希的 URL，开发态由 Vite 直接伺服。
 */

import stickerApproved from "./assets/sticker-approved.svg";
import stickerDot from "./assets/sticker-dot.svg";
import stickerHeart from "./assets/sticker-heart.svg";
import stickerQuestion from "./assets/sticker-question.svg";
import stickerRejected from "./assets/sticker-rejected.svg";
import stickerStar from "./assets/sticker-star.svg";
import stickerThumbsDown from "./assets/sticker-thumbs-down.svg";
import stickerThumbsUp from "./assets/sticker-thumbs-up.svg";

/** 贴纸在 `data` 里缺 `emoji` 时的兜底字。
 *
 * 画布 JSON 可能被手工改过，坏数据也要画得出东西——节点侧用它兜底，测试钉住。 */
export const DEFAULT_STICKER_EMOJI = "⭐";

export interface StickerAsset {
  readonly id: string;
  /** 中文标签。 */
  readonly label: string;
  /** 打包后的图片地址（Vite 资产导入）。 */
  readonly src: string;
}

export const STICKER_ASSETS: readonly StickerAsset[] = [
  { id: "sticker-star", label: "星形", src: stickerStar },
  { id: "sticker-heart", label: "心形", src: stickerHeart },
  { id: "sticker-dot", label: "圆点", src: stickerDot },
  { id: "sticker-question", label: "问号", src: stickerQuestion },
  { id: "sticker-thumbs-up", label: "赞", src: stickerThumbsUp },
  { id: "sticker-thumbs-down", label: "踩", src: stickerThumbsDown },
  { id: "sticker-approved", label: "通过", src: stickerApproved },
  { id: "sticker-rejected", label: "拒绝", src: stickerRejected },
];

const STICKER_ASSET_BY_ID = new Map(STICKER_ASSETS.map((asset) => [asset.id, asset]));

/** 按 id 查内建资产。
 *
 * 防御：`id` 来自画布文件，可能是手工改过的任意 JSON ⇒ 非字符串 / 空串一律当
 * "查不到"（回 `undefined`），由调用方回落 emoji——**不抛、不空白**。 */
export function getStickerAsset(id: unknown): StickerAsset | undefined {
  if (typeof id !== "string" || id === "") return undefined;
  return STICKER_ASSET_BY_ID.get(id);
}
