/** 首页的媒材小工具（P-408）——**三个消费者共用一份**，不许各写一份。
 *
 * 消费者：Hero 右侧场景（图片/成片）、最近作品卡（缩略图）、HomePage（选片）。
 * 口径与项目详情页/资产页同一条：`FILE_TYPE_BY_EXTENSION` 是唯一扩展名表，
 * 图片走 `/api/local-file`、视频走抽帧口、音频/其它**没有缩略图就不画假图**。
 */

import { localVideoThumbnailUrl } from "../preview/previewApi";
import { FILE_TYPE_BY_EXTENSION } from "../files/filesConstants";
import { localFileUrl, type ScannedMediaFile } from "../files/filesApi";

export type HomeMediaKind = "image" | "video" | "audio" | "other";

/** 文件扩展名 → 媒体大类。 */
export function mediaKindOf(fileName: string): HomeMediaKind {
  const dot = fileName.lastIndexOf(".");
  const extension = dot >= 0 ? fileName.slice(dot).toLowerCase() : "";
  const kind = FILE_TYPE_BY_EXTENSION[extension];
  return kind === "image" || kind === "video" || kind === "audio" ? kind : "other";
}

/** 文件名的可读标题：去掉最后一个扩展名（「a.webp」→「a」）。点开头的隐藏文件保留原名。 */
export function displayTitleOf(fileName: string): string {
  const dot = fileName.lastIndexOf(".");
  return dot > 0 ? fileName.slice(0, dot) : fileName;
}

/** 缩略图地址：图片走原始文件、视频走抽帧口、音频/其它回 `null`（调用方画文字槽/波形槽）。 */
export function previewSourceOf(
  file: ScannedMediaFile,
  projectDir: string,
  baseUrl: string,
): string | null {
  const kind = mediaKindOf(file.name);
  if (kind === "video") return localVideoThumbnailUrl(file.absolutePath, projectDir, baseUrl);
  if (kind === "image") return localFileUrl(file.absolutePath, baseUrl);
  return null;
}
