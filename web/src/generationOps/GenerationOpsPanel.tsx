/** 成片台上半 · 生成观测（早先改版）。
 *
 * ## 这一版为什么长这样
 *
 * 「看排队 看进度 硬有更好的组件」——早先把三个数埋在
 * “排队中 X · 运行中 Y · 合计 Z”和逐模型长句里，扫读要靠读。改版照计划第 5.1 节：
 *
 * 1. **数字块**（标签在上、数字在下）＋合计块里一条**已知量占比条**；
 * 2. **筛选 chips**（四档，纯客户端收窄）＋结果句；
 * 3. **六列真表格**（模型/类型/来源/排队/生成/合计），按合计降序；
 * 4. **高级区**（默认收起）：账本详情 / 任务号查询 / 节点动作，各带口径说明；
 * 5. 5s 自动刷新（`document.hidden` 暂停；手动刷新与筛选点击顺延下一次）。
 *
 * ## 不造假（计划第 1.5 节、第 12 节决策 2）
 *
 * 数据面**没有百分比完成度、没有单任务耗时**。所以：
 * - 进度条只画 `生成中 / 合计` 这个**有分母**的占比，`total=0` 不渲染；
 * - 任务查询只有三档状态词（处理中/已完成/生成失败），**不画进度条**；
 * - 耗时字段按 P2 不做，界面不显示。
 *
 * ## 三条“不静默”
 *
 * 队列与账本各自结算（一面坏不挡另一面）；动作失败把**后端原始报错**亮出来
 * （`role=alert`）；动作成功也用文字回报（`paused=…`／`cancelled=…`／`clearedRecords=…`）。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Inbox, Loader2, RefreshCw } from "lucide-react";

import { FailureState, LoadingState, StateEmpty } from "../components/state-panel";
import { StatTile } from "../components/stat-tile";
import { StatusDot, type StatusTone } from "../components/status-dot";
import { Button } from "../components/ui/button";
import { Progress } from "../components/ui/progress";
import type {
  GenerationMetricsSnapshot,
  GenerationOpsClient,
  GenerationQueueSummary,
  GenerationTaskQueryResult,
} from "./generationOpsApi";
import {
  GENERATION_OPS_ACTIONS_NOTE,
  GENERATION_OPS_ACTIONS_TITLE,
  GENERATION_OPS_ADVANCED_SUMMARY,
  GENERATION_OPS_AUTO_REFRESH_MS,
  GENERATION_OPS_DATA_TIME_PREFIX,
  GENERATION_OPS_EMPTY_TEXT,
  GENERATION_OPS_LOADING_TEXT,
  GENERATION_OPS_MEDIA_FILTER_LABEL,
  GENERATION_OPS_MEDIA_FILTER_LABELS,
  GENERATION_OPS_MEDIA_FILTERS,
  GENERATION_OPS_METRICS_ACTIVE_LABEL,
  GENERATION_OPS_METRICS_DISPOSITION_LABEL,
  GENERATION_OPS_METRICS_NOTE,
  GENERATION_OPS_METRICS_PHASE_LABEL,
  GENERATION_OPS_METRICS_TITLE,
  GENERATION_OPS_NODE_INPUT_LABEL,
  GENERATION_OPS_NODE_INPUT_PLACEHOLDER,
  GENERATION_OPS_SECTION_TITLE,
  GENERATION_OPS_SKELETON_ROWS,
  GENERATION_OPS_TASK_INPUT_LABEL,
  GENERATION_OPS_TASK_INPUT_PLACEHOLDER,
  GENERATION_OPS_TASK_FAILED_ACTIONS_HINT,
  GENERATION_OPS_TASK_FAILED_HINT,
  GENERATION_OPS_TASK_LOCATE_LABEL,
  GENERATION_OPS_TASK_NOTE,
  GENERATION_OPS_TASK_RESULT_PREFIX,
  GENERATION_OPS_TASK_RETRY_LABEL,
  GENERATION_OPS_TASK_STATUS_LABELS,
  GENERATION_OPS_TASK_TITLE,
  GENERATION_OPS_TOTAL_PROGRESS_LABEL,
  generationOpsFilteredEmptyText,
  generationOpsResultSentence,
  type GenerationOpsMediaFilter,
} from "./generationOpsConstants";
import { GenerationQueueTable } from "./GenerationQueueTable";
import {
  formatGenerationOpsDataTime,
  sortGenerationQueueItems,
} from "./generationOpsView";
import { fileNameFromPath } from "../components/media-slot/mediaSlotDisplay";
import { failureReasonFromError } from "../canvas/errorCopy";

export interface GenerationOpsPanelProps {
  client: GenerationOpsClient;
  /** UX-04（第 5.6 节）：零任务空态的「回到工作台」动作；不注入则不画该钮。 */
  onGoToWorkspace?: () => void;
  /** P-385：失败任务「定位来源卡」的出口（页面注入：先导航到画布、再投递节点 id）。
   *  不注入则不画该钮——不拿一颗点了没反应的钮冒充能力。 */
  onLocateNode?: (nodeId: string) => void;
}

const NOTE_CLASS = "text-[11px] leading-[1.5] text-muted-foreground";
const SUB_TITLE_CLASS = "text-[12px] font-medium text-foreground";
const ERROR_CLASS = "text-[11px] leading-[1.5] text-destructive";
const INPUT_CLASS =
  "h-7 w-64 max-w-full rounded-sm border border-input bg-background px-1.5 font-mono text-[12px] text-foreground focus:border-ring focus:outline-none focus-visible:ring-1 focus-visible:ring-ring";

function errorText(error: unknown): string {
  // P-261：已知引擎码/已知原始文案 → 中文可行动句；未知原因保留原始文案（不编、不吞）。
  return failureReasonFromError(error);
}

/** P-385：回体里的 `node_id` 是**外部输入**（后端回体不可全信）——先验再收。
 *  只认非空字符串；空白串/别的类型一律当"没有"，前端据此不画假钮。 */
function taskNodeId(result: GenerationTaskQueryResult): string | null {
  const value = result.node_id;
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** 任务查询的三档状态（点 + 词；processing 另加一个旋转图标，不画进度条）。 */
const TASK_STATUS_TONES: Readonly<Record<GenerationTaskQueryResult["status"], StatusTone>> = {
  processing: "running",
  succeeded: "success",
  failed: "failed",
};

function TaskStatus({ status }: { status: GenerationTaskQueryResult["status"] }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      {status === "processing" ? (
        <Loader2
          aria-hidden="true"
          className="size-3.5 animate-spin text-muted-foreground motion-reduce:animate-none"
        />
      ) : null}
      <StatusDot tone={TASK_STATUS_TONES[status]} label={GENERATION_OPS_TASK_STATUS_LABELS[status]} />
    </span>
  );
}

export function GenerationOpsPanel({
  client,
  onGoToWorkspace,
  onLocateNode,
}: GenerationOpsPanelProps) {
  const [summary, setSummary] = useState<GenerationQueueSummary | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<GenerationMetricsSnapshot | null>(null);
  const [metricsError, setMetricsError] = useState<string | null>(null);

  const [mediaFilter, setMediaFilter] = useState<GenerationOpsMediaFilter>("all");
  const [taskId, setTaskId] = useState("");
  const [taskResult, setTaskResult] = useState<GenerationTaskQueryResult | null>(null);
  const [taskNote, setTaskNote] = useState<string | null>(null);
  const [taskNoteFailed, setTaskNoteFailed] = useState(false);
  /** P-385：失败卡的「重试」在飞时压住按钮（防连点发两次起跑）。 */
  const [taskActionBusy, setTaskActionBusy] = useState(false);

  const [nodeId, setNodeId] = useState("");
  const [actionNote, setActionNote] = useState<string | null>(null);
  const [actionFailed, setActionFailed] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);

  /** 递增即重建自动刷新计时（手动刷新/筛选点击都会顺延下一次）。 */
  const [refreshNonce, setRefreshNonce] = useState(0);

  const loadReads = useCallback(async (): Promise<void> => {
    // 两面各自结算：一面坏不挡另一面（"不拿一个 bool 罩三面"）。
    await Promise.allSettled([
      client.queueSummary().then(
        (value) => {
          setSummary(value);
          setSummaryError(null);
        },
        (error: unknown) => setSummaryError(errorText(error)),
      ),
      client.metrics().then(
        (value) => {
          setMetrics(value);
          setMetricsError(null);
        },
        (error: unknown) => setMetricsError(errorText(error)),
      ),
    ]);
  }, [client]);

  useEffect(() => {
    void loadReads();
  }, [loadReads]);

  // 5s 自动刷新；页面隐藏时暂停；任何手动操作通过 refreshNonce 重置计时。
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadReads();
    }, GENERATION_OPS_AUTO_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [loadReads, refreshNonce]);

  const refreshNow = useCallback((): void => {
    setRefreshNonce((value) => value + 1);
    void loadReads();
  }, [loadReads]);

  const handleFilter = useCallback((kind: GenerationOpsMediaFilter): void => {
    setMediaFilter(kind);
    // Why 顺延：用户刚点了筛选，不该在下一跳立刻被自动刷新打断；也避免与
    // “筛选是纯客户端收窄”的既有口径抢请求。
    setRefreshNonce((value) => value + 1);
  }, []);

  const handleQueryTask = useCallback(async (): Promise<void> => {
    setTaskNote(null);
    setTaskResult(null);
    setTaskNoteFailed(false);
    try {
      const result = await client.queryTask(taskId.trim());
      setTaskResult(result);
    } catch (error) {
      setTaskNoteFailed(true);
      setTaskNote(errorText(error));
    }
  }, [client, taskId]);

  /** P-385：失败卡的「重试」——调既有 `POST /api/generation/retry`（入参就是查询口
   *  带出来的 `node_id`）。成功/失败都把结果说在任务查询这一节里，不静默；
   *  成功后顺延一次队列刷新（新任务会出现在观测面，等下一次 5s 刷新也行）。 */
  const handleRetryTask = useCallback(
    async (nodeId: string): Promise<void> => {
      if (taskActionBusy) return;
      setTaskActionBusy(true);
      setTaskNote(null);
      setTaskNoteFailed(false);
      try {
        const result = await client.retryGeneration(nodeId);
        setTaskNote(`已重新提交生成（执行 ${result.executionId}）。`);
        refreshNow();
      } catch (error) {
        setTaskNoteFailed(true);
        setTaskNote(errorText(error));
      } finally {
        setTaskActionBusy(false);
      }
    },
    [client, refreshNow, taskActionBusy],
  );

  const runAction = useCallback(
    async (action: () => Promise<string>): Promise<void> => {
      if (actionBusy) return;
      setActionBusy(true);
      setActionNote(null);
      setActionFailed(false);
      try {
        const text = await action();
        setActionNote(text);
      } catch (error) {
        setActionFailed(true);
        setActionNote(errorText(error));
      } finally {
        setActionBusy(false);
      }
    },
    [actionBusy],
  );

  const trimmedNodeId = nodeId.trim();
  /** P-385：这条失败任务指向的画布卡（没有就是 `null`——不画假钮）。 */
  const failedNodeId =
    taskResult !== null && taskResult.status === "failed"
      ? taskNodeId(taskResult)
      : null;

  // 逐模型行的收窄 + 合计降序（`mediaType` 认不出/为 null 的行只在「全部」档看得见——
  // 它们不属于任何一类，硬塞进某一档就是编数据）。
  const visibleQueueItems = useMemo(() => {
    const items = summary?.items ?? [];
    const filtered =
      mediaFilter === "all" ? items : items.filter((item) => item.mediaType === mediaFilter);
    return sortGenerationQueueItems(filtered);
  }, [summary, mediaFilter]);

  // 结果句必须同一作用域：筛选时「组数」与「排队/生成」都按可见行求和；
  // 「全部」档才用全局 summary（否则会把筛选后的组数配全局数字，读起来像自相矛盾）。
  const visibleQueueTotals = useMemo(() => {
    if (mediaFilter === "all") {
      return { queued: summary?.queued ?? 0, running: summary?.running ?? 0 };
    }
    return visibleQueueItems.reduce(
      (totals, item) => ({
        queued: totals.queued + item.queued,
        running: totals.running + item.running,
      }),
      { queued: 0, running: 0 },
    );
  }, [mediaFilter, summary, visibleQueueItems]);

  const dataTime =
    summary === null ? "—" : formatGenerationOpsDataTime(summary.updatedAt);
  const progressPercent =
    summary !== null && summary.total > 0
      ? Math.round((summary.running / summary.total) * 100)
      : 0;

  return (
    <div className="flex flex-col gap-5 p-4" data-testid="generation-ops-panel">
      <section className="flex flex-col gap-3" aria-labelledby="generation-ops-heading">
        <div className="flex flex-wrap items-center gap-2">
          <h2
            id="generation-ops-heading"
            className="font-sans text-[13px] font-medium text-foreground"
          >
            {GENERATION_OPS_SECTION_TITLE}
          </h2>
          <div className="ml-auto flex items-center gap-2">
            <span
              className={NOTE_CLASS}
              data-testid="generation-ops-data-time"
            >
              {GENERATION_OPS_DATA_TIME_PREFIX} {dataTime}
            </span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              data-testid="generation-ops-refresh"
              onClick={refreshNow}
            >
              <RefreshCw aria-hidden="true" />
              刷新
            </Button>
          </div>
        </div>

        {summaryError !== null ? (
          <FailureState
            message={summaryError}
            retryLabel="重试"
            onRetry={() => { void refreshNow(); }}
            testId="generation-ops-error"
          />
        ) : null}

        {summary !== null && summaryError === null && summary.items.length === 0 ? (
          /* UX-04（第 5.6 节）：零任务时不画统计卡与筛选——直接给空态与下一步。
             三张「0」不再是页面主角；有任务时才展开排队/生成中/合计与类型筛选。
             真机补（同日）：**读取失败时不与空态并存**——失败只报失败＋重试，
             不能一边说"网关连不上"一边宣称"当前没有生成任务"（过期值不算数）。 */
          <StateEmpty
            icon={Inbox}
            title={GENERATION_OPS_EMPTY_TEXT}
            description="当前没有生成任务。回到工作台开始一次创作，任务会自动出现在这里。"
            action={
              onGoToWorkspace === undefined ? undefined : (
                <Button type="button" variant="secondary" size="sm" onClick={onGoToWorkspace}>
                  回到工作台
                </Button>
              )
            }
            testId="generation-ops-empty"
          />
        ) : summary !== null ? (
          <div className="flex flex-col gap-3" data-testid="generation-ops-summary">
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <StatTile
                label="排队"
                value={summary.queued}
                testId="generation-ops-stat-queued"
              />
              <StatTile
                label="生成中"
                value={summary.running}
                testId="generation-ops-stat-running"
              />
              <StatTile label="合计" value={summary.total} testId="generation-ops-stat-total">
                {summary.total > 0 ? (
                  <div className="flex items-center gap-2">
                    <Progress
                      value={progressPercent}
                      aria-label={GENERATION_OPS_TOTAL_PROGRESS_LABEL}
                      className="h-1.5 flex-1"
                    />
                    <span className="text-[10px] leading-none tabular-nums text-muted-foreground">
                      {summary.running}/{summary.total}
                    </span>
                  </div>
                ) : null}
              </StatTile>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div
                className="flex flex-wrap items-center gap-1"
                role="group"
                aria-label={GENERATION_OPS_MEDIA_FILTER_LABEL}
              >
                {GENERATION_OPS_MEDIA_FILTERS.map((kind) => (
                  <Button
                    key={kind}
                    type="button"
                    variant="ghost"
                    size="sm"
                    aria-pressed={mediaFilter === kind}
                    data-testid={`generation-ops-media-filter-${kind}`}
                    // 选中＝墨黑反白（与素材库类型 chips 同一语法）；两条 hover 守卫
                    // 挡 ghost 自带的 hover:bg-secondary。
                    className={
                      mediaFilter === kind
                        ? "bg-ink-block text-ink-block-foreground hover:bg-ink-block hover:text-ink-block-foreground"
                        : undefined
                    }
                    onClick={() => handleFilter(kind)}
                  >
                    {GENERATION_OPS_MEDIA_FILTER_LABELS[kind]}
                  </Button>
                ))}
              </div>
              {visibleQueueItems.length === 0 ? null : (
                <span
                  className={`ml-auto ${NOTE_CLASS}`}
                  data-testid="generation-ops-result-sentence"
                >
                  {generationOpsResultSentence(
                    visibleQueueItems.length,
                    visibleQueueTotals.queued,
                    visibleQueueTotals.running,
                  )}
                </span>
              )}
            </div>

            {visibleQueueItems.length === 0 ? (
              <span
                className={NOTE_CLASS}
                data-testid="generation-ops-queue-filtered-empty"
              >
                {generationOpsFilteredEmptyText(mediaFilter)}
              </span>
            ) : (
              <GenerationQueueTable items={visibleQueueItems} />
            )}
          </div>
        ) : summaryError === null ? (
          <LoadingState
            label={GENERATION_OPS_LOADING_TEXT}
            rows={GENERATION_OPS_SKELETON_ROWS}
            testId="generation-ops-loading"
          />
        ) : null}

        {/* 高级区：默认收起（已定案），但不锁死——任务号、账本、节点动作都在这儿。 */}
        <details className="rounded-lg border border-border bg-card">
          <summary className="cursor-pointer select-none px-3 py-2 text-[11px] font-medium text-foreground">
            {GENERATION_OPS_ADVANCED_SUMMARY}
          </summary>
          <div className="flex flex-col gap-4 border-t border-border px-3 py-3">
            <section className="flex flex-col gap-1.5" aria-label={GENERATION_OPS_TASK_TITLE}>
              <span className={SUB_TITLE_CLASS}>{GENERATION_OPS_TASK_TITLE}</span>
              <span className={NOTE_CLASS}>{GENERATION_OPS_TASK_NOTE}</span>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className={INPUT_CLASS}
                  data-testid="generation-ops-task-input"
                  aria-label={GENERATION_OPS_TASK_INPUT_LABEL}
                  placeholder={GENERATION_OPS_TASK_INPUT_PLACEHOLDER}
                  value={taskId}
                  onChange={(event) => setTaskId(event.target.value)}
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="generation-ops-task-submit"
                  onClick={() => void handleQueryTask()}
                  disabled={taskId.trim() === ""}
                >
                  查询
                </Button>
              </div>
              {taskResult !== null ? (
                <div className="flex flex-col gap-1" data-testid="generation-ops-task-result">
                  <span className="flex flex-wrap items-center gap-1.5 text-[11px] text-foreground">
                    {GENERATION_OPS_TASK_RESULT_PREFIX} {taskResult.task_id}：
                    <TaskStatus status={taskResult.status} />
                  </span>
                  {/* UX-10（第 5.6 节）：失败不只给红色状态——补一句下一步。
                      P-385：查询口带回 `node_id` 时给**真按钮**（重试／定位来源卡）；
                      没有节点身份就只如实说明缺什么（不造假钮）。 */}
                  {taskResult.status === "failed" ? (
                    <div className="flex flex-col gap-1.5">
                      <span
                        className={NOTE_CLASS}
                        data-testid="generation-ops-task-failed-hint"
                      >
                        {failedNodeId === null
                          ? GENERATION_OPS_TASK_FAILED_HINT
                          : GENERATION_OPS_TASK_FAILED_ACTIONS_HINT}
                      </span>
                      {failedNodeId === null ? null : (
                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            data-testid="generation-ops-task-retry"
                            disabled={taskActionBusy}
                            onClick={() => void handleRetryTask(failedNodeId)}
                          >
                            {GENERATION_OPS_TASK_RETRY_LABEL}
                          </Button>
                          {onLocateNode === undefined ? null : (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              data-testid="generation-ops-task-locate"
                              onClick={() => onLocateNode(failedNodeId)}
                            >
                              {GENERATION_OPS_TASK_LOCATE_LABEL}
                            </Button>
                          )}
                        </div>
                      )}
                    </div>
                  ) : null}
                  {(taskResult.asset?.paths ?? taskResult.result?.outputs ?? []).map(
                    (path) => (
                      <span
                        key={path}
                        className="truncate font-mono text-[11px] text-muted-foreground"
                        title={path}
                      >
                        {fileNameFromPath(path)}
                      </span>
                    ),
                  )}
                </div>
              ) : null}
              {taskNote !== null ? (
                <span
                  className={taskNoteFailed ? ERROR_CLASS : NOTE_CLASS}
                  data-testid="generation-ops-task-note"
                  role={taskNoteFailed ? "alert" : "status"}
                >
                  {taskNote}
                </span>
              ) : null}
            </section>

            <section className="flex flex-col gap-1.5" aria-label={GENERATION_OPS_METRICS_TITLE}>
              <span className={SUB_TITLE_CLASS}>{GENERATION_OPS_METRICS_TITLE}</span>
              <span className={NOTE_CLASS}>{GENERATION_OPS_METRICS_NOTE}</span>
              {metricsError !== null ? (
                <span className={ERROR_CLASS} role="alert">
                  {metricsError}
                </span>
              ) : metrics !== null ? (
                <div className="flex flex-col gap-1" data-testid="generation-ops-metrics">
                  <span className={NOTE_CLASS}>
                    {GENERATION_OPS_METRICS_ACTIVE_LABEL}{" "}
                    {metrics.active_generation_records.total}
                  </span>
                  {Object.entries(metrics.active_generation_records.by_phase).map(
                    ([phase, count]) => (
                      <span key={`phase-${phase}`} className={NOTE_CLASS}>
                        {GENERATION_OPS_METRICS_PHASE_LABEL} {phase}：{count}
                      </span>
                    ),
                  )}
                  {Object.entries(
                    metrics.active_generation_records.by_disposition,
                  ).map(([disposition, count]) => (
                    <span key={`disp-${disposition}`} className={NOTE_CLASS}>
                      {GENERATION_OPS_METRICS_DISPOSITION_LABEL} {disposition}：{count}
                    </span>
                  ))}
                </div>
              ) : (
                <span className={NOTE_CLASS}>{GENERATION_OPS_LOADING_TEXT}</span>
              )}
            </section>

            <section className="flex flex-col gap-1.5" aria-label={GENERATION_OPS_ACTIONS_TITLE}>
              <span className={SUB_TITLE_CLASS}>{GENERATION_OPS_ACTIONS_TITLE}</span>
              <span className={NOTE_CLASS}>{GENERATION_OPS_ACTIONS_NOTE}</span>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className={INPUT_CLASS}
                  data-testid="generation-ops-node-input"
                  aria-label={GENERATION_OPS_NODE_INPUT_LABEL}
                  placeholder={GENERATION_OPS_NODE_INPUT_PLACEHOLDER}
                  value={nodeId}
                  onChange={(event) => setNodeId(event.target.value)}
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="generation-ops-queue-cancel"
                  disabled={trimmedNodeId === "" || actionBusy}
                  onClick={() =>
                    void runAction(async () => {
                      const result = await client.cancelQueuedNode(trimmedNodeId);
                      return `队列取消：paused=${String(result.paused)}`;
                    })
                  }
                >
                  取消排队
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="generation-ops-generation-cancel"
                  disabled={trimmedNodeId === "" || actionBusy}
                  onClick={() =>
                    void runAction(async () => {
                      const result = await client.cancelGeneration(trimmedNodeId);
                      return `生成取消：cancelled=${String(result.cancelled)} · task_ids=[${result.task_ids.join("，")}]`;
                    })
                  }
                >
                  取消生成
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="generation-ops-force-clear"
                  disabled={trimmedNodeId === "" || actionBusy}
                  onClick={() =>
                    void runAction(async () => {
                      const result = await client.forceClearLedger(trimmedNodeId);
                      return `清账：clearedRecords=${result.clearedRecords} · nodeReset=${String(result.nodeReset)}`;
                    })
                  }
                >
                  清账（崩溃兜底）
                </Button>
              </div>
              {actionNote !== null ? (
                <span
                  className={actionFailed ? ERROR_CLASS : NOTE_CLASS}
                  data-testid="generation-ops-action-note"
                  role={actionFailed ? "alert" : "status"}
                >
                  {actionNote}
                </span>
              ) : null}
            </section>
          </div>
        </details>
      </section>
    </div>
  );
}
