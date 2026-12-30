/** 搜索面的**「哪一路挂了」** —— 合并层（`CanvasSearchOverlay`）两源四发时，
 * 失败必须点明来源，否则用户拿到一句「搜索失败」**不知道该修哪儿**，
 * 「报错」就退化成另一种静默（负责人定案：静默降级＝假阴性，
 * 用户会以为「没有」，实际是「没搜到」）。
 *
 * 本前端与"路"一一对应的四发：
 *
 * | `source` | 上屏名 | 是谁在发 |
 * |---|---|---|
 * | `canvas` | 画布搜索 | `searchCanvasNodes`（`GET /api/canvas/search`）|
 * | `workspace` | 工作区取根 | `files.getWorkspace`（`GET /api/workspace`，`files_read.py:441` 的 `get_workspace`）|
 * | `files` | 文件搜索 | `files.mentionSearch`（`GET /api/files/mention-search`）|
 * | `projects` | 项目库 | `projects.listProjects`（`GET /api/projects`，本仓自造口，见 `projects/projectConstants.ts`）|
 *
 * ⚠️ **撤单不算失败**：`tagSearchLeg` 对 `AbortError` **照旧放行**——包成
 * `SearchLegError` 会让 `useCanvasSearch` 的 `isAbortError` 判据认不出，
 * 于是每换一个字（防抖窗口里撤掉上一发）都会闪一次错误态。
 *
 * ★ **P-25 追加三条腿**（三条现成后端接口，前端只加腿、不改后端）；
 * ★ P-309：`memory` 腿撤下（偏好页记忆节已撤除——记忆归 agent
 *   自治，人肉搜索面无场景；后端路由与 MCP `memory` 工具未动）：
 *
 * | `source` | 上屏名 | 是谁在发 |
 * |---|---|---|
 * | `assetCenter` | 素材实体搜索 | `GET /api/asset-center/search`（`asset_center.py` 的 `search`）|
 * | `projectAssets` | 项目资产搜索 | `GET /api/files/project-asset-mention-search`（`project_assets.py`）|
 *
 * 合并口径为**每条腿单独结算**（`settleSearchLeg`）：一条腿失败只少一组结果，
 * 不再连坐整发（早先"任一路失败整发报错"是过渡口径，已被取代）。
 */

import { isAbortError } from "./canvasSearchClient";

/** P-25 的三条「全量列表」腿（拉一次全量、之后本地过滤；缓存只在本次开面有效）。
 * ★ 模型目录页签已移除（P-140b），对应腿同步撤下。 */
export type SearchListLegId = "workflows" | "skills" | "voices";

export type SearchLegId =
  | "canvas"
  | "workspace"
  | "files"
  | "projects"
  // P-25：两条现成后端搜索接口（`memory` 随 P-309 撤下，见文件头）
  | "assetCenter"
  | "projectAssets"
  // P-25：四条全量列表
  | SearchListLegId;

/** 上屏用的路名。对话框的错误条拼 `搜索失败（{label}）：{message}`。
 * ★ 四条都是**本仓措辞**（这一层要回答"哪一路挂了"——失败不吞成空结果）；
 * 现成接口那两条同规。 */
export const SEARCH_LEG_LABELS: Readonly<Record<SearchLegId, string>> = {
  canvas: "画布搜索",
  workspace: "工作区取根",
  files: "文件搜索",
  projects: "项目库",
  assetCenter: "素材实体搜索",
  projectAssets: "项目资产搜索",
  workflows: "工作流",
  skills: "技能包",
  voices: "音色",
};

/** 带来源的搜索失败。
 *
 * Why 单立一个类而不是给 `CanvasSearchError` / `FilesApiError` 加字段：
 * 那两个是**各自契约**的名（保存栅栏 vs 搜索入参；见 `canvasSearchClient.ts` 头注），
 * 而"哪一路挂了"是**合并层**才知道的事——两层的信息别混进一个类型里。
 * `cause` 保原始错误（排障要它的 status/code）。 */
export class SearchLegError extends Error {
  readonly source: SearchLegId;
  readonly cause: unknown;

  constructor(source: SearchLegId, cause: unknown) {
    super(cause instanceof Error ? cause.message : String(cause));
    this.name = "SearchLegError";
    this.source = source;
    this.cause = cause;
  }
}

/** 跑一路搜索：失败包成 `SearchLegError`（带 `source`），**撤单直接穿出**。
 *
 * ★ 已经带过来源的错误**不再包一层**：files 腿里还套着 workspace 腿，内层报
 * 「工作区取根」时外层照旧放行——否则错误条会把来源改写成「文件搜索」，
 * 用户按那个名字去修会修错地方（P-25 `settleSearchLeg` 依赖这条）。 */
export async function tagSearchLeg<T>(
  source: SearchLegId,
  run: () => Promise<T>,
): Promise<T> {
  try {
    return await run();
  } catch (error) {
    if (isAbortError(error)) throw error;
    if (error instanceof SearchLegError) throw error;
    throw new SearchLegError(source, error);
  }
}

/** 一条腿的结算结果。`ok: false` 时带**已经带过来源**的错误（内层先包的来源优先，
 * 例如 files 腿里的 workspace 失败仍报「工作区取根」）。 */
export type SearchLegOutcome<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly error: SearchLegError };

/** 跑一路并把失败**收成数据**而不是抛出去 —— P-25 的口径：
 * **一条腿失败不影响其他腿**（十一条腿并发，坏一条只少一组结果 ＋ 一条带腿名的错误）。
 *
 * Why 不直接 `Promise.all`：`Promise.all` 一拒整发就只剩错误条，其余腿的结果全被丢掉；
 * 这里把每条腿包成可判定的 outcome，合并层再统一上屏。
 * ★ 撤单照旧直接穿出（`tagSearchLeg` 已经先放行 AbortError，这里再兜一次判据）。
 */
export async function settleSearchLeg<T>(
  source: SearchLegId,
  run: () => Promise<T>,
): Promise<SearchLegOutcome<T>> {
  try {
    return { ok: true, value: await tagSearchLeg(source, run) };
  } catch (error) {
    if (isAbortError(error)) throw error;
    return {
      ok: false,
      error: error instanceof SearchLegError ? error : new SearchLegError(source, error),
    };
  }
}

/** 错误条的一条文案（对话框与测试共用一份，别两处各拼一遍）。
 * 带来源的拼「搜索失败（路名）：原因」；不带的维持老文案。 */
export function formatSearchFailure(error: Error): string {
  const source = error instanceof SearchLegError ? `（${SEARCH_LEG_LABELS[error.source]}）` : "";
  return `搜索失败${source}：${error.message}`;
}
