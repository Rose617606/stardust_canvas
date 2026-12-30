/** 当前工作区的媒体缓存标记（P-131）。
 *
 * ## 为什么需要它
 *
 * `/files/{path}` 的 `path` 是**相对工作区**的（`media_files.serve_workspace_file` 的
 * `safe_resolve(service.workspace_dir, relative_path)`）：两个工作区里各有一张
 * `media/cover.png` 时，`mediaFileUrl()` 会拼出**同一个 URL**，浏览器按 URL 缓存，
 * 切项目后拿到的还是上一格那张图。
 *
 * ## 身份从哪来（稳定且随工作区变）
 *
 * `GET /api/workspace` 的 `dir`（`src/server/routers/files_read.py` 的 `get_workspace`：装饰器
 * `@router.get("/api/workspace")` ＋ 回 `{"dir": _workspace_dir(request)}`，读的是
 * `request.app.state.canvas_service.workspace_dir`）。它与 `/files/` 解析路径用的是
 * **同一个服务实例**；切工作区走 `switch_workspace` 的 `service.rebind(canvas_path)`
 * （`src/server/projects.py` 的 `switch_workspace`）——同一个对象就地换绑 ⇒ 切格它必变、同一格内它不变。
 *
 * Why 不用 `Date.now()` / `Math.random()` / 递增计数器：那不是版本，是"每次都换"——
 * 串图修好了，缓存却永远不命中。目录来自盘上那一格本身，同一格完全稳定。
 *
 * ## 为什么是模块级标记（而不是 Context / 每个调用点各发一次请求）
 *
 * `mediaFileUrl()` 是同步函数、在渲染期被调用（`nodes/MediaNode.tsx` 的 `mediaFileUrl` 调用点等四处）；
 * 工作区身份只能异步取。把"最近一次取到的身份"放模块里，调用点同步读；写入只发生在
 * **画布载入之前**：`CanvasView` 挂载 effect 先 `await syncWorkspaceCacheTag(...)`、
 * 再 `controller.load()`；节点要等画布数据回来才渲染 ⇒ 第一张 `<img>` / `<audio>`
 * 拼 URL 时标记已在位（不会"先请求旧 URL、再改 src"）。
 *
 * ## 清理时机
 *
 * - 取不到身份（网络失败 / 回体没有 dir）：**清空标记并留一条 warning**——宁可退回
 *   旧的 URL 形状（已知的"跨工作区共用缓存键"缺陷面），也不拿上一格的身份去拼新格的
 *   URL（那是拿错文件，比不命中更糟）。
 * - 切工作区：`App` 用 `key={reloadKey}` 重建 `CanvasView`（`CANVAS_RELOAD_EVENT_NAME`），
 *   新挂载先取新格身份；**旧发后到**由代次判据丢弃（见下）。
 * - 测试：`resetWorkspaceCacheTagForTests()`；本模块用例在 `beforeEach` / `afterEach` 都调。
 *
 * ## 已知边界（如实记录）
 *
 * 标记只在画布挂载这一跳刷新（App 层另有一发，覆盖"直接落在非画布页"的入口）。
 * 若**另一个客户端**在别处切了工作区、而本页停在非画布页（如音色面板），标记会旧到
 * 下一次画布载入。单单进程单工作区、UI 内切格必经 `CANVAS_RELOAD_EVENT_NAME` 重建画布
 * ⇒ 不覆盖这条跨客户端路径。
 */

/** 标记：当前工作区的绝对目录（`GET /api/workspace` 的 `dir`，只 trim）。 */
let currentTag: string | null = null;

/** 代次：每发一次同步 +1。晚到的旧结果按代次丢弃（切格时旧发可能后回）。 */
let syncGeneration = 0;

/** 最新一发同步的 promise。旧代次那一发**返回前要等它落定**——
 * `App` 与 `CanvasView` 各发一次时，若旧发先回而直接返回，`CanvasView` 会在新标记
 * 写入前就去读画布（第一张图又用旧 URL 发一次）。 */
let latestSync: Promise<string | null> | null = null;

/** 目录 → 缓存标记。**完全保留目录**（只 trim 首尾空白）：身份要可审计——它是一个
 * 真实坐标，不是哈希/随机数；空值一律当"没有身份"（`null`），不造 `?workspace=`。 */
export function workspaceCacheTagFromDir(dir: string | null | undefined): string | null {
  if (typeof dir !== "string") return null;
  const trimmed = dir.trim();
  return trimmed === "" ? null : trimmed;
}

/** 最近一次同步的标记（同步读；没有就是 `null`，调用点据此保持旧 URL 形状）。 */
export function getWorkspaceCacheTag(): string | null {
  return currentTag;
}

/** 取一次工作区身份并写入标记。`loadDir` 缺省（测试替身 / 旧客户端）⇒ 清空标记。
 *
 * Why 失败时清空而不是保留：清空后 URL 退回旧形状（已知缺陷面），保留则可能拿
 * *上一格* 的身份去拼 *新格* 的 URL——浏览器会跳过网络、直接给上错的文件。
 */
export function syncWorkspaceCacheTag(
  loadDir: (() => Promise<string>) | undefined,
): Promise<string | null> {
  const generation = ++syncGeneration;
  const run = (async (): Promise<string | null> => {
    let dir: string | null = null;
    if (loadDir !== undefined) {
      try {
        dir = await loadDir();
      } catch (error) {
        // 不许静默（工程规范 #7）：这一发失败意味着缓存键暂时分不开两个工作区。
        console.warn(
          "[workspace-tag] 取当前工作区目录失败：媒体 URL 退回旧形状（跨工作区可能共用缓存键）",
          error,
        );
        dir = null;
      }
    }
    if (generation !== syncGeneration) {
      // 已经有更新的一发开始了——本发（哪怕成功）也不许盖掉新标记；但**返回前要等
      // 最新那一发落定**，否则调用方（CanvasView）会以为"同步完了"、拿空标记去读画布。
      return latestSync !== null ? await latestSync : currentTag;
    }
    currentTag = workspaceCacheTagFromDir(dir);
    return currentTag;
  })();
  latestSync = run;
  return run;
}

/** 清空并让在飞的旧发作废（测试用；生产没有"清成空"的时机——换格是**写新值**）。 */
export function resetWorkspaceCacheTagForTests(): void {
  currentTag = null;
  latestSync = null;
  syncGeneration += 1;
}
