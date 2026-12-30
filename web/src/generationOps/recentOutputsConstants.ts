/** UX-10「最近完成」的文案与口径常量。
 *
 * 数据源＝当前项目目录的真实媒材（`GET /api/files/scan-media`，与首页「最近作品」、
 * 项目详情页**同一条口**）——仓内唯一"当前项目真实产物清单"口径。**不伪造统计**：
 * 没有文件就只画空态，不画数量、趋势、时长。
 */

/** 扫几张：一屏能看清的短名单（全量归资产/项目页）。 */
export const RECENT_OUTPUTS_LIMIT = 12;

/** 页签与节标题。 */
export const RECENT_OUTPUTS_TAB_LABEL = "最近完成";
export const QUEUE_TAB_LABEL = "队列";

/** 空态文案（真实空态：没有产物就是没有产物）。 */
export const RECENT_OUTPUTS_EMPTY_TITLE = "还没有生成产物";
export const RECENT_OUTPUTS_EMPTY_DESCRIPTION =
  "产出会按时间出现在这里。回到工作台发起一次生成，完成后就能在这里看到。";

/** 加载 / 重试词（与全仓状态面板同族）。 */
export const RECENT_OUTPUTS_LOADING_LABEL = "正在读取最近产物…";
export const RECENT_OUTPUTS_RETRY_LABEL = "重试";

/** 「回到工作台」动作词（与 UX-04 空态同词）。 */
export const RECENT_OUTPUTS_GO_WORKSPACE_LABEL = "回到工作台";

/** P-451：产物卡的查看动作词（无障碍名＝「查看 <文件名>」；点击打开查看器）。 */
export const RECENT_OUTPUTS_OPEN_ACTION_LABEL = "查看";

/** P-451：缩略图网格。**auto-fit 而不是固定列数**——视口断点（2xl）算的是整窗宽，
 *  内容区还要扣侧栏；固定 6 列在窄内容区会硬撑出横向溢出（用户截图第 6 张被右缘裁掉）。
 *  `minmax(160px, 1fr)`＝一格最窄 160px，再窄就换行；`auto-fit` 把放不下的列收掉、
 *  剩下的列均分整行（`auto-fill` 会留一条空轨道，1920 实测右侧空 ~190px）。 */
export const RECENT_OUTPUTS_GRID_CLASS =
  "grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-3 p-4";

/** 渲染级 testid（测试与真机脚本共用；改这里就是改契约）。 */
export const RECENT_OUTPUTS_TESTIDS = {
  root: "recent-outputs",
  loading: "recent-outputs-loading",
  error: "recent-outputs-error",
  empty: "recent-outputs-empty",
  item: "recent-output-item",
} as const;
