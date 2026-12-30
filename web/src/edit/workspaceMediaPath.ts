/** 工作区相对媒体路径判据：媒体编辑链路在发请求前统一用它挡住不可用来源。
 *
 * 只接受非空、非 http(s)、非旧 `/files/` 前缀、且不含 `..` 的字符串；其余一律拒绝。
 * 单独成模块，是为了让图片与视频各 op 共用同一条判据，避免两处各写一份后漂移。
 */

/** 是否工作区相对媒体路径。 */
export function isWorkspaceRelativeMediaPath(value: unknown): value is string {
  // 非字符串输入先归一成 null 哨兵，后面的判据只面对"去掉首尾空白后的路径"。
  const path = typeof value === "string" ? value.trim() : null;
  if (path === null) return false;
  const isEmpty = path.length === 0;
  const isRemoteUrl = /^https?:\/\//i.test(path);
  const isLegacyFilesPath = path.startsWith("/files/");
  const escapesWorkspace = path.includes("..");
  return !(isEmpty || isRemoteUrl || isLegacyFilesPath || escapesWorkspace);
}
