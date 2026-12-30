/** 素材槽的**展示口径**（纯函数，无 React）——文件名 / 扩展名 / 类型角标。
 *
 * 口径（成片台改版计划第 7 节）：
 * - 主行只显示**文件名**（basename，`/` 与 `\` 都认）；
 * - 角标用扩展名（大写字），没有扩展名时才退回“视频/音频”；
 * - 完整路径只进 `title` 与“路径”高级区，不截断成 `C:\…\a.mp4` 当主显示。
 */

export type MediaSlotKind = "video" | "audio";

/** 去掉尾部目录分隔符后的最后一段；空串按原值返回。 */
export function fileNameFromPath(value: string): string {
  const trimmed = value.trim().replace(/[\\/]+$/, "");
  if (trimmed === "") return "";
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] ?? "";
}

/** 扩展名（不含点、大写）；没有扩展名或只有隐藏文件名时返回空串。 */
export function fileExtension(value: string): string {
  const name = fileNameFromPath(value);
  const dot = name.lastIndexOf(".");
  if (dot <= 0 || dot === name.length - 1) return "";
  return name.slice(dot + 1).toUpperCase();
}

/** 类型角标：优先扩展名，其次按槽位类型给“视频/音频”。 */
export function mediaTypeBadge(value: string, kind: MediaSlotKind): string {
  const extension = fileExtension(value);
  if (extension !== "") return extension;
  return kind === "video" ? "视频" : "音频";
}

/** 路径是否为空（两端空白不算内容）。 */
export function isBlankPath(value: string): boolean {
  return value.trim() === "";
}
