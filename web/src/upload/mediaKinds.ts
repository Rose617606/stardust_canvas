/** 媒体三支的唯一判据：菜单条目、资产过滤、accept 串共用这一份。
 *
 * 为什么单列一个叶子模块：三个地方都要回答"这是哪一种媒体"——建节点的菜单条目、
 * 资产挑选器的清单与文件闸、上传列表的资产过滤。各写一份就会出现"菜单上点得动、
 * 清单里没有"这种两边各自看着都对的组合。
 *
 * 判据分工：资产行的 `type` 是权威（建卡时写好的那一格）；本模块**不从扩展名
 * 再猜一遍**，只有文件名闸 `fileMatchesAccept` 才看扩展名/mime。
 */

import type { AssetIndexEntry } from "../tags/assetIndex";

/** 能做成画布媒体卡的三支（与后端建媒体节点的类型白名单一致）。 */
export const MEDIA_KINDS = ["image", "video", "audio"] as const;

export type MediaKind = (typeof MEDIA_KINDS)[number];

/** 三支的中文标签。 */
export const MEDIA_KIND_LABELS: Readonly<Record<MediaKind, string>> = {
  image: "图片",
  video: "视频",
  audio: "音频",
};

/** 文件选择框的 accept 串（按媒体支给扩展名白名单）。 */
export const MEDIA_KIND_ACCEPT: Readonly<Record<MediaKind, string>> = {
  image: ".png,.jpg,.jpeg,.webp,.gif,.bmp,.heic,.heif",
  video: ".mp4,.mov,.avi,.mkv,.webm",
  audio: ".mp3,.wav,.aac,.flac,.ogg,.m4a",
};

/** 清单里的一行：显示名 + **建卡时写进去的那个 assetPath**（资产 id 只作行身份）。 */
export interface MediaAssetOption {
  assetId: string;
  path: string;
  name: string;
}

/**
 * 文件名是否匹配 accept 串。
 *
 * `accept` 只是选择框的提示，不是闸——用户仍可选"所有文件"，所以 change 事件里
 * 必须再判一次。规则：空 accept 放行；通配全收；`.` 开头按文件名后缀比；
 * mime 通配按 mime 前缀比；其余按 mime 等值比。文件名与 token 都先小写，
 * 大小写不敏感。
 */
/** 单个 token 的规范形：去空白、小写；空项回 undefined（由调用方丢弃）。 */
function normalizeAcceptToken(rawToken: string): string | undefined {
  const normalized = rawToken.trim().toLowerCase();
  return normalized === "" ? undefined : normalized;
}

/** 一个已规范化的 token 是否命中文件名 / mime。
 *
 * 形态按固定优先级判：全通配 → 点开头（名后缀）→ 斜杠星号通配（mime 前缀）→ mime 等值。
 * 顺序不能换：以点开头又以星号收尾的 token 必须先落"后缀"分支，不能当成 mime 通配。
 */
function acceptTokenMatches(token: string, fileName: string, fileMime: string): boolean {
  if (token === "*/*") return true;
  if (token.startsWith(".")) return fileName.endsWith(token);
  if (token.endsWith("/*")) {
    return fileMime.startsWith(token.slice(0, token.length - 1));
  }
  return fileMime === token;
}

export function fileMatchesAccept(
  file: { name: string; type: string },
  accept: string | undefined,
): boolean {
  const trimmedAccept = accept?.trim() ?? "";
  if (trimmedAccept === "") return true;
  const fileName = file.name.toLowerCase();
  const fileMime = file.type.toLowerCase();
  for (const rawToken of trimmedAccept.split(",")) {
    const token = normalizeAcceptToken(rawToken);
    if (token !== undefined && acceptTokenMatches(token, fileName, fileMime)) {
      return true;
    }
  }
  return false;
}

/** path 的最后一段（name 缺席时的回落；浏览器里不引 node:path，只拆这一层）。 */
function baseName(path: string): string {
  const lastSlashIndex = path.lastIndexOf("/");
  if (lastSlashIndex === -1) return path;
  return path.slice(lastSlashIndex + 1) || path;
}

/**
 * 资产表 → 某一种媒体的候选行：过滤、去重、按显示名排序。
 *
 * - **只认 `type`**：行的 type 必须就是目标那一支；不从扩展名再猜（后端 enroll 时
 *   已经算好 type，再猜就是第二个判据）。
 * - **`path` 缺席/空串不算候选**：没有 assetPath 就建不了卡，列出来只会换一次 400。
 * - **同 path 只留第一行**：同一份文件在资产表里可能有多条记录，清单只认一份。
 * - 排序是纯 `localeCompare`（不带 numeric）：保持媒体清单的既有顺序口径，
 *   本文件不擅自改变（"第10期"会排在"第2期"前，这是该口径的已知结果）。
 */
export function mediaAssetsForKind(
  assets: readonly AssetIndexEntry[],
  kind: MediaKind,
): MediaAssetOption[] {
  const rowsByPath = new Map<string, MediaAssetOption>();
  for (const asset of assets) {
    if (asset.type !== kind) continue;
    const path: unknown = asset.path;
    if (typeof path !== "string" || path.length === 0) continue;
    if (rowsByPath.has(path)) continue;
    const displayName =
      typeof asset.name === "string" && asset.name.length > 0 ? asset.name : baseName(path);
    rowsByPath.set(path, { assetId: asset.id, path, name: displayName });
  }
  const rows = Array.from(rowsByPath.values());
  rows.sort((left, right) => left.name.localeCompare(right.name));
  return rows;
}
