/** 工作区文件 URL —— `serveFile` / `encodePath` 的对应实现。
 *
 * 编码形态：路径按 `/` 分段 `encodeURIComponent` 再拼回
 * （`/files/${encodePath(path)}`；按 id 取走 `/files/id/${encodeURIComponent(id)}`）。
 *
 * 服务端那条路是文件路由（**没有 `api` 前缀**），
 * 我们这边的落地是 `src/server/routers/media_files.py`。
 *
 * ⚠️ **编码层不负责防越界**：`encodePath("../x")` 照样是 `"../x"`，
 * 越界判据在服务端 `safeResolve`（我们：`media_files.safe_resolve`）。
 * 别把"前端先拦一道"加进来：那会让服务端那道闸永远收不到越界输入、
 * 从而**没人知道它到底还在不在**（本仓的越界测试正是直接打服务端）。
 */

import { resolveGatewayBaseUrl } from "../canvas/constants";

/** 网关基址：显式配置走绝对 URL（生产反代场景）；缺省走同源 `/canvas-api` 代理
 * （vite dev 与 vite preview 的 `server.proxy` / `preview.proxy`）。
 *
 * Why 引用 `canvas/constants.ts` 的同名常量而不是再写一遍 `"/canvas-api"`：
 * 那个串是 vite 代理前缀、`CanvasClient` 基址与本模块三处共用的**同一个事实**，
 * 抄第二份就是"改了一处、另一处留在旧值上"的老路。
 */
export const GATEWAY_BASE_URL: string = resolveGatewayBaseUrl();

/** 文件服务的路由前缀（后端 `media_files.py`）。 */
export const FILES_ROUTE_PREFIX = "/files/";

/** 工作区缓存标记的查询参数名（P-131）。
 *
 * 服务端 `/files/{path}` 只认 `request.scope["raw_path"]`（`media_files.serve_workspace_file`
 * 的 `decode_files_path`），查询串不参与解析、也不在路由上 ⇒ 带它**不会 404**；
 * `_warn_unsupported_query` 只对 `w` / `panorama_preview` 记 warning，本参数不落日志。
 * 值本身只给浏览器当缓存键用：同路径不同工作区 ⇒ 不同 URL。 */
export const MEDIA_WORKSPACE_QUERY_KEY = "workspace";

/**
 * 路径 → URL 路径段。**逐段** `encodeURIComponent`，斜杠保持不变。
 *
 * Why 逐段而不是整串 `encodeURIComponent`：整串会把 `/` 也编成 `%2F`，
 * URL 变成 `a%2Fb.png`——服务端解出来是同一个字符串，但中间多绕一层，
 * 且网关/反代对 `%2F` 的处置各家不同（有的直接拒）。
 *
 * Why 不能换成 `encodeURI`：`encodeURI` 会放过 `#` 与 `?`，于是
 * `a#b.png` 拼出一个带 fragment 的 URL、请求打到 `a` 上——**静默拿错文件**。
 */
export function encodePath(path: string): string {
  return path.split("/").map(encodeURIComponent).join("/");
}

/** 这一发**有**工作区身份（非空串且不是全空白）。类型守卫：真值分支里它一定是 `string`，
 * 追加查询串那一处据此可以直接 `encodeURIComponent`。 */
export function hasWorkspaceTag(workspaceTag: string | null | undefined): workspaceTag is string {
  return typeof workspaceTag === "string" && workspaceTag.trim() !== "";
}

/** "这一发没有工作区身份"（`null` / 缺省 / 空串 / 全空白）——空白一律当没有：
 * 拼一个 `?workspace=` 空值只会让所有工作区又共用同一个键。 */
export function isMissingWorkspaceTag(workspaceTag: string | null | undefined): boolean {
  return !hasWorkspaceTag(workspaceTag);
}

/** 把工作区缓存标记追加到一条已构造好的 URL 上；没有标记直接返回。
 *
 * `?` / `&` 自适应：缩略图那条 URL 没有查询串（`?`），视频流/播放那两条自带
 * `path`/`source`（`&`）。键名与 `encodeURIComponent` 只在这里写一次——P-131 的
 * `mediaFileUrl` 与 P-131b 的三条预览 URL 共用同一条口径，别各抄一份。
 */
export function appendWorkspaceCacheTag(
  url: string,
  workspaceTag: string | null | undefined,
): string {
  if (!hasWorkspaceTag(workspaceTag)) return url;
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}${MEDIA_WORKSPACE_QUERY_KEY}=${encodeURIComponent(workspaceTag)}`;
}

/** 追加一个查询参数；`value === undefined` 直接返回。保留 `#hash`。
 *
 * Why 单独一件：`preview-slot` 的宽度桶与 `previewApi.thumbnailUrl` 的第 4 参
 * 都要“在已有 query 后追加”，两份重复就是两处会各自漂。
 */
export function appendQueryParam(
  url: string,
  key: string,
  value: string | number | undefined,
): string {
  if (value === undefined) return url;
  const hashIndex = url.indexOf("#");
  const hash = hashIndex >= 0 ? url.slice(hashIndex) : "";
  const withoutHash = hashIndex >= 0 ? url.slice(0, hashIndex) : url;
  const separator = withoutHash.includes("?") ? "&" : "?";
  return `${withoutHash}${separator}${encodeURIComponent(key)}=${encodeURIComponent(String(value))}${hash}`;
}

/** 工作区相对路径 → 可放进 `<img src>` / `<video src>` 的 URL。
 *
 * `workspaceTag`（P-131）：**当前工作区的稳定身份**（`api/workspaceTag.ts` 的
 * `getWorkspaceCacheTag()`）。相对路径只在一格工作区里有意义——`media/cover.png`
 * 在两格里可以是两张完全不同的图；不带它时两个工作区拼出同一个 URL，浏览器按 URL
 * 缓存就会串（拿上一格的字节）。有值才追加查询参数；`null` / 缺省 / 空白保持旧形状，
 * 所以既有调用点与测试的期望值完全不变。
 */
export function mediaFileUrl(
  path: string,
  baseUrl: string = GATEWAY_BASE_URL,
  workspaceTag: string | null | undefined = null,
): string {
  // Why 无身份这一支写在最前、且把它写成完整的 return 模板（不抽局部变量）：
  // ① 空白当"没有身份"——`isMissingWorkspaceTag` 的 Why；
  // ② 契约对账（`tests/contract/test_frontend_backend_routes.py` 的形状 F）按函数体
  //    里**第一条** `return` 模板解析本函数产出的路由——把旧形状留在最前，那条绳子
  //    才认得出 `/files/{path}`；改写成先算 `const url` 再 return 会让它抽到 `{}`。
  if (isMissingWorkspaceTag(workspaceTag)) {
    return `${baseUrl}${FILES_ROUTE_PREFIX}${encodePath(path)}`;
  }
  return appendWorkspaceCacheTag(
    `${baseUrl}${FILES_ROUTE_PREFIX}${encodePath(path)}`,
    workspaceTag,
  );
}
