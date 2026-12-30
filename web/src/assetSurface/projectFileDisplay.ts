/** 项目文件表的人话显示层（UX-09）。
 *
 * 依据＝审计《整体 UI 与交互优化审计》（2026-10-30） 第 5.5 节：
 * - 类型显示「图片／视频／音频／文本」，大小显示 KB/MB/GB；原始字节、完整路径放详情或 title；
 * - 图片与视频可增加小缩略图；没有缩略图时用一致的媒体图标，不使用无意义占位纹理。
 *
 * 为什么单独一层：表格格、详情抽屉、缩略图三处都要同一套判据；散在组件里就会出现
 * 「表格写图片、详情写 image」这类不同源。文案与映射都住这里，组件只消费。
 *
 * 外部输入不可信：kind/size 都来自外部回体（或项目资产候选，只有 name/path/kind/mtimeMs），
 * 读不懂一律回空串/undefined，由调用方回退「—」，不编造类别、不编 0 字节。
 */

import { mediaFileUrl } from "../api/mediaUrl";
import { getWorkspaceCacheTag } from "../api/workspaceTag";
import type { PreviewKind } from "../components/preview-slot";
import { localFileUrl } from "../files/filesApi";
import { thumbnailUrl } from "../preview/previewApi";

/** 四类媒体的人话标签（唯一事实来源；未知类型直接上屏，不猜）。 */
export const FILE_KIND_LABELS: Readonly<Record<string, string>> = {
  image: "图片",
  video: "视频",
  audio: "音频",
  text: "文本",
};

/** 类型 → 人话。已知四类映射；未知类型直接返回（trim 后），空值回空串。 */
export function describeFileKind(kind: string): string {
  const trimmed = kind.trim();
  if (trimmed === "") return "";
  const label = FILE_KIND_LABELS[trimmed.toLocaleLowerCase()];
  return label ?? trimmed;
}

const SIZE_UNITS = [
  { threshold: 1024 ** 3, unit: "GB", divisor: 1024 ** 3 },
  { threshold: 1024 ** 2, unit: "MB", divisor: 1024 ** 2 },
  { threshold: 1024, unit: "KB", divisor: 1024 },
] as const;

/** 字节 → 人话（B/KB/MB/GB，≥KB 保留一位小数、整数不带 `.0`）。
 *  Why 1024 进制：与后端 fileSize 的口径一致（不是磁盘厂商标称的 1000 进制）。
 *  坏值（非数字/负/无穷）回空串——格子回退「—」，原始字节仍可放 title。 */
export function formatHumanFileSize(size: number | null | undefined): string {
  if (typeof size !== "number" || !Number.isFinite(size) || size < 0) return "";
  for (const { threshold, unit, divisor } of SIZE_UNITS) {
    if (size >= threshold) {
      const rounded = Math.round((size / divisor) * 10) / 10;
      const text = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
      return `${text} ${unit}`;
    }
  }
  return `${Math.round(size)} B`;
}

/** 类型 → 预览槽语义档（图片/视频/音频/文本；其余归 file，统一图标兜底）。 */
export function filePreviewKind(kind: string): PreviewKind {
  const normalized = kind.trim().toLocaleLowerCase();
  switch (normalized) {
    case "image":
    case "video":
    case "audio":
    case "text":
      return normalized;
    default:
      return "file";
  }
}

/** 绝对路径三支：Windows 盘符（`D:\` / `D:/`）、UNC（`\\server\share`）、POSIX 根（`/`）。
 *
 *  Why 要分：两条取字节的口**互不通用**——`/api/local-file` 只吃绝对路径（相对路径回
 *  400 `PATH_NOT_ABSOLUTE`），`/api/thumbnail/{path}` 与 `/files/{path}` 只吃工作区相对
 *  路径（绝对路径会被 `safe_resolve` 判越界）。P-347 就是账本行（相对路径）被喂给了
 *  `/api/local-file`：缩略图与预览双双 400，界面上只剩兜底图标。 */
const WINDOWS_DRIVE_ABSOLUTE = /^[a-zA-Z]:[\\/]/;
const UNC_ABSOLUTE = /^\\\\/;
const POSIX_ABSOLUTE = /^\//;

/** 外部来的路径不可信：只认这三种**显式**形态为绝对路径，其余一律按工作区相对处理。 */
export function isAbsoluteLocalPath(path: string): boolean {
  const trimmed = path.trim();
  return (
    WINDOWS_DRIVE_ABSOLUTE.test(trimmed) ||
    UNC_ABSOLUTE.test(trimmed) ||
    POSIX_ABSOLUTE.test(trimmed)
  );
}

/** 类型 + 路径 → 缩略图 URL；只有图片/视频出缩略图。其余档回 undefined ⇒ 调用方用
 *  一致的媒体图标兜底（不拉不该拉的字节）。
 *
 *  ★ P-347（按真栈两轮更正）：三条口各管一类，**不能混用**——
 *  - 相对 **图片** → `/files/{path}`（`?w=` 由 `PreviewImage` 追加；后端
 *    `media_files.serve_workspace_file` 对 `?w=` 走 Pillow 缩略）。`thumbnailUrl`
 *    的件头明写「图片不要用本口（图片走 `/files/?w=`）」——真栈用它图片缩略图 400、
 *    视频 200；
 *  - 相对 **视频** → `/api/thumbnail/{path}`（后端抽帧口，E99 核对 200/304）；
 *  - **绝对路径**（两者）→ `/api/local-file?path=`（`/files`/`thumbnail` 都只收工作区
 *    相对路径，绝对路径会被 `safe_resolve` 判越界）。
 *  相对路径统一带工作区缓存键（P-131）：两格工作区里同名的 `output_files/…` 不能共用缓存。 */
export function filePreviewUrl(path: string, kind: string): string | undefined {
  const trimmed = path.trim();
  if (trimmed === "") return undefined;
  const normalized = kind.trim().toLocaleLowerCase();
  if (normalized !== "image" && normalized !== "video") return undefined;
  if (isAbsoluteLocalPath(trimmed)) return localFileUrl(trimmed);
  const workspaceTag = getWorkspaceCacheTag();
  return normalized === "image"
    ? mediaFileUrl(trimmed, undefined, workspaceTag)
    : thumbnailUrl(trimmed, undefined, workspaceTag);
}

/** 路径 → 「点开查看」用的原件 URL（图片原图、视频/音频可播、文本可读）。
 *
 *  相对路径走 `/files/{path}`（服务端 `send@1.2.1` 对应实现：`Accept-Ranges` ＋ 206 分段，
 *  视频可拖动进度）并带工作区缓存键；绝对路径走 `/api/local-file?path=`。
 *  空路径回 undefined（调用方走图标/出口，不拼坏 URL）。 */
export function fileViewerUrl(path: string): string | undefined {
  const trimmed = path.trim();
  if (trimmed === "") return undefined;
  return isAbsoluteLocalPath(trimmed)
    ? localFileUrl(trimmed)
    : mediaFileUrl(trimmed, undefined, getWorkspaceCacheTag());
}
