/**
 * e2e 清理判据 —— 「本跑创建的实体」才允许删。
 *
 * Why：旧清理函数是「列出隔离根内全部实体 → 逐条 DELETE」。隔离根一旦被指到真实或
 * 复用的数据目录（E2E_DATA_DIR 配错、根被复用），收尾就会把**整库**删光。本仓 e2e
 * 夹具的实体名/描述一律带本跑 `RUN_TOKEN`（如 `R9-upload-${RUN_TOKEN}`、
 * `R11 ${RUN_TOKEN} suggestions`），因此把清理面收窄为「token 命中者」，误删上限
 * ＝本跑自己创建的实体。
 *
 * 空 token 一律 false：`"".includes("")` 恒真，放行空 token 等于恢复「全删」。
 */
export function isRunOwnedEntity(
  entity: { name?: unknown; description?: unknown },
  runToken: string,
): boolean {
  const token = typeof runToken === "string" ? runToken.trim() : "";
  if (token === "") return false;
  const name = typeof entity.name === "string" ? entity.name : "";
  const description = typeof entity.description === "string" ? entity.description : "";
  return name.includes(token) || description.includes(token);
}
