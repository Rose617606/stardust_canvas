/** 生成观测（C 族收口件 · B6）—— 六条口的路径常量与形状。
 *
 * 路径照四个路由 py 的实读（`generation_queue.py`／`generation_task_query.py`／
 * `generation_metrics.py`；常量与装饰器一一对应）：
 *
 * | 常量 | 路径 | 出处 |
 * |---|---|---|
 * | `GENERATION_QUEUE_SUMMARY_API_PATH` | `GET /api/generation-queue/summary` | `generation_queue.py` 的 `generation_queue_summary_route` |
 * | `GENERATION_QUEUE_CANCEL_API_PATH` | `POST /api/generation-queue/cancel`（**201**） | `generation_queue.py` 的 `generation_queue_cancel_route` |
 * | `GENERATION_CANCEL_API_PATH` | `POST /api/generation/cancel`（**201**） | `generation_queue.py` 的 `cancel_canvas_generation_route` |
 * | `GENERATION_RETRY_API_PATH` | `POST /api/generation/retry`（**201**；P-275-b 本仓自定面） | `generation.py` 的 `retry_generation_route` |
 * | `GENERATION_LEDGER_FORCE_CLEAR_API_PATH` | `POST /api/generation/ledger/force-clear`（**201**；本仓自创面，后台账 P1 兜底） | `generation_queue.py` 的 `force_clear_ledger_route` |
 * | `generationTaskQueryPath(taskId)`（构造器） | `GET /api/generate/tasks/{task_id}/query` | `generation_task_query.py` 的 `TASK_QUERY_PATH` |
 * | `GENERATION_METRICS_API_PATH` | `GET /api/generate/metrics` | `generation_metrics.py` 的 `METRICS_PATH` |
 */

/** 队列汇总：在跑什么。 */
export const GENERATION_QUEUE_SUMMARY_API_PATH = "/api/generation-queue/summary";

/** 队列取消：叫停还排着队的节点。 */
export const GENERATION_QUEUE_CANCEL_API_PATH = "/api/generation-queue/cancel";

/** 生成取消：叫停已经发出去的。 */
export const GENERATION_CANCEL_API_PATH = "/api/generation/cancel";

/** 生成重试（P-275-b「重试要真能用」）。
 *
 * 后端在 `src/server/routers/generation.py` 的 `retry_generation_route`（POST ⇒ **201**）。
 * 这条口是**本仓自定面**：判据（可重跑五态／占位卡 retryPayload）由服务端自己读画布定，
 * 前端（`generationOpsApi.retryGeneration`）只发 `{node_id}`。
 * 体 `{node_id}`；回体 `{ok, nodeId, executionId, plan, retriedFrom?}`。 */
export const GENERATION_RETRY_API_PATH = "/api/generation/retry";

/** 清账（管理员级；本仓自创面——崩溃后账本残留的最小兜底出口，B-2 定案）。 */
export const GENERATION_LEDGER_FORCE_CLEAR_API_PATH = "/api/generation/ledger/force-clear";

/** 任务查询路径构造器 —— 契约对账抽的是它里面的模板（同例＝`assetCenterEntityPath`）。
 *  ★ 不另立一个导出的模板常量：裸常量没有请求点引用（常量守卫会红），构造器自己就是落点。 */
export function generationTaskQueryPath(taskId: string): string {
  return `/api/generate/tasks/${encodeURIComponent(taskId)}/query`;
}

/** 指标快照。 */
export const GENERATION_METRICS_API_PATH = "/api/generate/metrics";

// ── 形状（逐条对齐四个 py 的实读）────────────────────────────────

/** 队列汇总行（`summarize_queue_records`：分组键用 raw model_id、显示名另算）。 */
export interface GenerationQueueItem {
  model: string;
  mediaType: string | null;
  source: string | null;
  queued: number;
  running: number;
  total: number;
}

/** `GET /api/generation-queue/summary` 的 200 体（`total`＝queued＋running）。 */
export interface GenerationQueueSummary {
  queued: number;
  running: number;
  total: number;
  /** 毫秒时间戳（`Date.now()` 同量具）。 */
  updatedAt: number;
  items: GenerationQueueItem[];
}

/** `POST /api/generation-queue/cancel` 的 201 体（`paused`＝"删到了排队的记录"）。 */
export interface GenerationQueueCancelResult {
  ok: boolean;
  paused: boolean;
}

/** `POST /api/generation/cancel` 的 201 体（`dismissed` 只在 preserve_original 时出现）。 */
export interface GenerationCancelResult {
  ok: boolean;
  cancelled: boolean;
  dismissed?: boolean;
  task_ids: string[];
}

/** `POST /api/generation/retry` 的 201 体（`retriedFrom` 只在占位卡那一档出现：
 *  旧占位卡被换成了一张新建的生成任务卡，新卡 id 在 `nodeId`）。 */
export interface GenerationRetryResult {
  ok: boolean;
  nodeId: string;
  executionId: string;
  /** 起跑返回的 plan（`execute_node` 的原值投影，去掉 executionId）。 */
  plan?: Record<string, unknown>;
  /** 占位卡那一档：被重试的旧卡 id（它随后被清掉）。 */
  retriedFrom?: string;
}

/** `POST /api/generation/ledger/force-clear` 的 201 体。 */
export interface ForceClearResult {
  ok: boolean;
  clearedRecords: number;
  nodeReset: boolean;
}

/** 任务查询的成功体（P 支 `processing` 没有 result/asset；S 支才有）。
 *
 * P-385：`node_id` 是后端在记录带节点身份时追加的**条件键**（P/F 两支都可能出现；
 * S 支的记录已被引擎收口清掉、缓存里也没有请求正文 ⇒ 拿不到，不出现）。
 * 失败卡的「重试」「定位来源卡」都靠它。 */
export interface GenerationTaskQueryResult {
  ok: boolean;
  task_id: string;
  status: "processing" | "succeeded" | "failed";
  result?: { ok: boolean; prompt_id: string; outputs: string[] };
  asset?: { path: string; paths: string[] };
  node_id?: string;
}

/** `GET /api/generate/metrics` 的 200 体（v1 只有账本半边，计数器半边后置）。 */
export interface GenerationMetricsSnapshot {
  active_generation_records: {
    total: number;
    by_phase: Record<string, number>;
    by_disposition: Record<string, number>;
  };
}

// ── 类型筛选（后续增；同日待迁兑现，自 GenerationOpsPanel.tsx 搬入）──────
//
// ★ 迁移来源（原面板内记录注的迁写）：那次派发把允许改动的文件限死在
//   面板件（本文件当时不在允许清单里），故这一族当日先就地常量化在 `GenerationOpsPanel.tsx`
//   （原记录注：照工程规范 #1 禁魔法字符串，仍用具名常量 ⇒ 记为待迁，后续搬进常量件）；
//   本次兑现搬家——常量名／值／逐条注释（含 Why 与坐标出处）未动。

/** 筛选档 —— 三个媒体类型照后端 `REGISTRY_MEDIA_TYPES`（`src/server/routers/generation_queue.py:131`
 * `Final = ("image", "video", "audio")`）；`all` 是本仓的"不筛"档。 */
export const GENERATION_OPS_MEDIA_FILTERS = ["all", "image", "video", "audio"] as const;

export type GenerationOpsMediaFilter = (typeof GENERATION_OPS_MEDIA_FILTERS)[number];

/** 档的中文名 —— 照语言表的 `assetFilter.type*`（「全部」／「图片」／
 * 「视频」／「音频」）。 */
export const GENERATION_OPS_MEDIA_FILTER_LABELS: Readonly<Record<GenerationOpsMediaFilter, string>> = {
  all: "全部",
  image: "图片",
  video: "视频",
  audio: "音频",
};

/** 筛选条的无障碍名 —— 借本仓素材库那一句（`assetCenter/entityLibrary.ts:69` `typeFilterLabel`）。 */
export const GENERATION_OPS_MEDIA_FILTER_LABEL = "按类型筛选";

/** 筛空的句子 —— 「暂无图片」一族，措辞结构照 `assetCenter/entityLibrary.ts:44-52`
 * （`EMPTY_BY_TYPE_LABELS`：`all` 档那句用「队列为空。」）。 */
export function generationOpsFilteredEmptyText(filter: GenerationOpsMediaFilter): string {
  return filter === "all" ? "队列为空。" : `暂无${GENERATION_OPS_MEDIA_FILTER_LABELS[filter]}`;
}

// ── 成片台改版的上半文案 ────────────────────────────────
//
// 口径：数字块/表格/高级区都是**本仓自定面**（版面计划第 2.1.4／2.1.5 节）。
// 空态文案用「当前没有生成排队」。

/** 节标题（版面计划第 5.1 节）。 */
export const GENERATION_OPS_SECTION_TITLE = "生成观测";

/** 表头六列。 */
export const GENERATION_OPS_TABLE_HEADERS = {
  model: "模型",
  mediaType: "类型",
  source: "来源",
  queued: "排队中",
  running: "运行中",
  total: "总计",
} as const;

/** 空态（「当前没有生成排队」）。 */
export const GENERATION_OPS_EMPTY_TEXT = "当前没有生成排队";

/** 加载期文案；骨架行数（版面计划第 8 节：3 行灰条，不做全屏 spinner）。 */
export const GENERATION_OPS_LOADING_TEXT = "读取中…";
export const GENERATION_OPS_SKELETON_ROWS = 3;

/** 数据时间前缀；值由 `generationOpsView.formatGenerationOpsDataTime` 产出。 */
export const GENERATION_OPS_DATA_TIME_PREFIX = "数据时间";

/** 高级区（默认收起，版面计划第 5.1e 节 / 定案）。 */
export const GENERATION_OPS_ADVANCED_SUMMARY = "高级：任务号查询 / 账本详情 / 节点动作";
export const GENERATION_OPS_METRICS_TITLE = "账本详情";
export const GENERATION_OPS_METRICS_NOTE = "管理员视图：相位/判词是后端字典原样，不改写。";
export const GENERATION_OPS_TASK_TITLE = "任务查询";
export const GENERATION_OPS_TASK_NOTE = "按 task_id 查询；状态只有三档：处理中／已完成／生成失败。";
export const GENERATION_OPS_ACTIONS_TITLE = "节点动作";
export const GENERATION_OPS_ACTIONS_NOTE = "管理员级动作：先填节点 id；清账是崩溃兜底。";

/** 任务查询的三档状态词（版面计划第 8 节；状态词用「生成失败」）。 */
export const GENERATION_OPS_TASK_STATUS_LABELS: Readonly<
  Record<GenerationTaskQueryResult["status"], string>
> = {
  processing: "处理中",
  succeeded: "已完成",
  failed: "生成失败",
};

/** UX-10（第 5.6 节）：任务查询为「生成失败」时的下一步句。
 *
 * P-385：后端回体带 `node_id` 之后，这一格**不再是唯一出口**——
 * 带节点身份时下面给「重试」「定位来源卡」两颗真按钮（见
 * `GENERATION_OPS_TASK_FAILED_ACTIONS_HINT`）。本条只在**记录里没有节点 id** 时使用：
 * 如实说缺什么，不造假钮（假钮只能发必被 `Node not found` 拒掉的请求）。 */
export const GENERATION_OPS_TASK_FAILED_HINT =
  "任务已失败：记录里没有节点 id，无法在这里重试或定位；请回到画布上对应卡片查看失败原因。";

/** P-385：失败任务带节点身份时的下一步句（下面紧跟两颗真按钮）。 */
export const GENERATION_OPS_TASK_FAILED_ACTIONS_HINT =
  "任务已失败：可以直接重试，或定位到画布上的来源卡查看失败原因。";

/** P-385：失败卡的两颗真按钮文案（「重试」调 `POST /api/generation/retry`）。 */
export const GENERATION_OPS_TASK_RETRY_LABEL = "重试";
export const GENERATION_OPS_TASK_LOCATE_LABEL = "定位来源卡";

/** 任务结果行前缀与结果句模板（版面计划第 5.1c 节：共 N 组，排队 X，生成 Y）。 */
export const GENERATION_OPS_TASK_RESULT_PREFIX = "任务";
export function generationOpsResultSentence(
  groupCount: number,
  queued: number,
  running: number,
): string {
  return `共 ${groupCount} 组，排队 ${queued}，生成 ${running}`;
}

/** 合计块里那条已知量占比条的无障碍名（不画完成度，只画生成中/合计）。 */
export const GENERATION_OPS_TOTAL_PROGRESS_LABEL = "生成中占比";

/** 账本详情三行前缀（保持既有上屏口径，改版只搬家不改写）。 */
export const GENERATION_OPS_METRICS_ACTIVE_LABEL = "在途记录";
export const GENERATION_OPS_METRICS_PHASE_LABEL = "相位";
export const GENERATION_OPS_METRICS_DISPOSITION_LABEL = "判词";

/** 两个手填框的占位（直接搬到高级区）。 */
export const GENERATION_OPS_TASK_INPUT_PLACEHOLDER = "task_id";
export const GENERATION_OPS_NODE_INPUT_PLACEHOLDER = "节点 id";

/** 两个手填框的无障碍名（占位不是标签；读屏要能读出这一格是什么）。 */
export const GENERATION_OPS_TASK_INPUT_LABEL = "任务号";
export const GENERATION_OPS_NODE_INPUT_LABEL = "节点 id";

/** 自动刷新周期（版面计划第 12 节决策 7：5s；`document.hidden` 时暂停）。 */
export const GENERATION_OPS_AUTO_REFRESH_MS = 5000;
