/** R4「运行环境」面板 —— 把网关托管的 ComfyUI 生命周期搬上偏好页。
 *
 * ## 这一面做什么
 *
 * 方案 《运行时管家接线设计》（2026-10-22） 第 2 节：
 * `GET status` 拿快照；`POST install/start/stop` 只受理动作（202/200），真进度靠 1 秒轮询。
 * 面板按 `state` 出按钮：
 * - 未安装 → 安装（**不自动下载**，必须用户点）；
 * - 已安装 → 启动；
 * - 运行中 → 停止（`process.owned=false` 时禁用并显示「外部实例，无法停止」；状态只认轮询结果）；
 * - 安装中/启动中/停止中 → 对应按钮置灰；
 * - 失败 → 重试（已安装重试启动，未安装重试安装）。
 *
 * ## 安装成功后自动启动一次
 *
 * 后端 `install` **只到 installed，不自动 start**；本面板在两种情况下补一次 `start`：
 * ① 本面板发起 install 且动作被受理（一次性标志）；② 轮询亲自看到 `installing → installed`。
 * 页面首次加载就看到 `installed` **不**自动启动（方案第 6 节开放问题 1 的默认值）；
 * `stopping → installed` 也不启动（那是停止完成，不是安装完成）。
 *
 * `process.owned=false` 时 stop 按钮禁用并显示「外部实例，无法停止」：网关可能对 stop 回
 * 200 `already-stopped`，但 status 仍是 running——面板只以轮询到的 status 为准，绝不乐观改状态。
 *
 * ## 三态（加载／成功／失败）
 *
 * - 首次加载：`role="status"`；读取失败：`role="alert"`＋原始报错＋重试；
 * - 后台轮询失败：保留最后一份快照，顶部给「状态刷新失败，正在自动重试」，不把面板打回加载态。
 *
 * ## 不造假
 *
 * - 进度只认 `operation.progress`（0–1）；后端没给就只画不确定态，不补百分比；
 * - 已用时优先用后端 `elapsedMs/startedAt`，否则用本面板观测起点，标题写明是下限；
 * - 状态/阶段/错误码都查表；未记录阶段按原值显示，未记录错误码显示通用标题＋原码。
 *
 * ## 脱敏与字段白名单
 *
 * 路径/地址/错误 message 上屏前统一过 `environment/environmentConstants.ts` 的
 * `redactDiagnosticValue` / `redactBaseUrl`；长值居中截短、完整值留在 `title`。
 * 面板只按白名单读 `paths`/`process`/`health`/`error`，不整段 JSON 上屏。
 * 不写日志、不落 localStorage/sessionStorage。
 *
 * ## 轮询清理
 *
 * 1 秒一档，递归 `setTimeout`（不叠请求）；卸载时清定时器＋置 `mountedRef`，
 * 迟到的回体按请求序号丢弃。偏好页的 `TabsContent` 切走即卸载本面板，轮询随之停。
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "../components/ui/button";
import {
  redactBaseUrl,
  redactDiagnosticValue,
  truncateDiagnosticValue,
} from "../environment/environmentConstants";
import { cn } from "../lib/utils";
import { callRuntimeAction, RuntimeApiError, type RuntimeClient } from "./runtimeApi";
import {
  RUNTIME_AUTO_START_HINT,
  RUNTIME_BASE_URL_LABEL,
  RUNTIME_BUNDLE_LABEL,
  RUNTIME_CONTROL_ROOT_LABEL,
  RUNTIME_ELAPSED_LABEL,
  RUNTIME_ELAPSED_OBSERVED_HINT,
  RUNTIME_ELAPSED_SERVER_HINT,
  RUNTIME_ERROR_CODE_LABEL,
  RUNTIME_ERROR_GENERIC,
  RUNTIME_HEALTH_FAILED,
  RUNTIME_HEALTH_LABEL,
  RUNTIME_HEALTH_OK,
  RUNTIME_HEALTH_UNKNOWN,
  RUNTIME_INSTALL_HINT,
  RUNTIME_INSTALL_LABEL,
  RUNTIME_INSTALL_ROOT_LABEL,
  RUNTIME_INSTALLING_LABEL,
  RUNTIME_LOAD_FAILED,
  RUNTIME_LOADING_HINT,
  RUNTIME_LOADING_LABEL,
  RUNTIME_LOG_PATH_LABEL,
  RUNTIME_MANIFEST_PATH_LABEL,
  RUNTIME_OWNED_EXTERNAL,
  RUNTIME_OWNED_EXTERNAL_DETAIL,
  RUNTIME_PANEL_SUBTITLE,
  RUNTIME_PANEL_TITLE,
  RUNTIME_PHASE_LABEL,
  RUNTIME_PID_LABEL,
  RUNTIME_POLL_INTERVAL_MS,
  RUNTIME_PROGRESS_LABEL,
  RUNTIME_PROGRESS_UNKNOWN,
  RUNTIME_RECOVERED_NOTE,
  RUNTIME_REFRESH_FAILED,
  RUNTIME_REFRESH_LABEL,
  RUNTIME_RETRY_LABEL,
  RUNTIME_RETRYABLE_NO,
  RUNTIME_RETRYABLE_YES,
  RUNTIME_START_LABEL,
  RUNTIME_STARTING_LABEL,
  RUNTIME_STATE_DESCRIPTIONS,
  RUNTIME_STATE_LABELS,
  RUNTIME_STOP_LABEL,
  RUNTIME_STOPPING_LABEL,
  RUNTIME_VENV_HOME_LABEL,
  formatBytes,
  formatDuration,
  isRuntimeActiveState,
  runtimeErrorCodeText,
  runtimePhaseText,
  runtimeProgressPercent,
  type RuntimeActionKind,
  type RuntimeErrorInfo,
  type RuntimeOperation,
  type RuntimeState,
  type RuntimeStatus,
} from "./runtimeConstants";

export interface RuntimeEnvironmentPanelProps {
  readonly client: RuntimeClient;
}

type PanelState =
  | { readonly status: "loading" }
  | { readonly status: "ready"; readonly snapshot: RuntimeStatus }
  | { readonly status: "error"; readonly message: string };

interface DisplayError {
  readonly code: string | null;
  readonly message: string;
  readonly retryable: boolean;
  readonly phase: string | null;
}

const HINT_CLASS = "text-[11px] leading-snug text-muted-foreground";
const CARD_CLASS = "flex flex-col gap-2 rounded-sm border border-border p-3";
/** 失败态的操作卡是**历史**：后端 `_operation` 保留到下一次动作，别让用户以为还在跑。 */
const RUNTIME_LAST_OPERATION_NOTE = "上一次操作";

/** 错误文案也要脱敏：fetch 的原始报错可能带整条 URL（B65 的缝就在这）。 */
function describeError(error: unknown): string {
  return redactDiagnosticValue(error instanceof Error ? error.message : String(error));
}

function toDisplayError(error: unknown): DisplayError {
  if (error instanceof RuntimeApiError) {
    return {
      code: error.code ?? null,
      message: describeError(error),
      retryable: error.retryable,
      phase: null,
    };
  }
  return {
    code: null,
    message: describeError(error),
    retryable: false,
    phase: null,
  };
}

function statusErrorToDisplay(error: RuntimeErrorInfo): DisplayError {
  return {
    code: error.code,
    message: redactDiagnosticValue(error.message),
    retryable: error.retryable,
    phase: error.phase,
  };
}

function redactedPath(value: string | null | undefined): string | null {
  // 注入方/后端可能只给空 paths 对象：undefined 必须当「没有」，不能喂给脱敏器。
  if (value === null || value === undefined) return null;
  const redacted = redactDiagnosticValue(value).trim();
  return redacted === "" ? null : redacted;
}

function redactedAddress(value: string | null | undefined): string | null {
  if (value === null || value === undefined || value.trim() === "") return null;
  const redacted = redactBaseUrl(value).trim();
  return redacted === "" ? null : redacted;
}

function runtimeStateClass(state: RuntimeState): string {
  if (state === "running") return "text-success";
  if (state === "failed") return "text-destructive";
  if (isRuntimeActiveState(state)) return "text-accent-ink";
  return "text-muted-foreground";
}

interface ResolvedElapsed {
  readonly text: string;
  readonly hint: string;
}

/** 已用时：后端值 → 后端开始时刻 → 本面板观测起点（最后这档是下限，标题写明）。 */
function resolveElapsed(
  operation: RuntimeOperation | null,
  observedStartMs: number | null,
): ResolvedElapsed | null {
  const serverElapsedMs = operation?.elapsedMs ?? null;
  if (serverElapsedMs !== null) {
    const text = formatDuration(serverElapsedMs);
    if (text !== null) return { text, hint: RUNTIME_ELAPSED_SERVER_HINT };
  }
  const startedAt = operation?.startedAt ?? null;
  if (startedAt !== null) {
    const startedMs = Date.parse(startedAt);
    if (Number.isFinite(startedMs)) {
      const text = formatDuration(Math.max(0, Date.now() - startedMs));
      if (text !== null) return { text, hint: RUNTIME_ELAPSED_SERVER_HINT };
    }
  }
  if (observedStartMs !== null) {
    const text = formatDuration(Math.max(0, Date.now() - observedStartMs));
    if (text !== null) return { text, hint: RUNTIME_ELAPSED_OBSERVED_HINT };
  }
  return null;
}

function pendingActionLabel(action: RuntimeActionKind): string {
  switch (action) {
    case "install":
      return RUNTIME_INSTALLING_LABEL;
    case "start":
      return RUNTIME_STARTING_LABEL;
    case "stop":
      return RUNTIME_STOPPING_LABEL;
  }
}

interface RuntimeActionButtonProps {
  readonly snapshot: RuntimeStatus;
  readonly pendingAction: RuntimeActionKind | null;
  readonly onAction: (action: RuntimeActionKind) => void;
}

/** 按 state 出按钮；过渡态保持同名锚（测试可盯 `runtime-install/start/stop` 的 disabled）。 */
function RuntimeActionButton({
  snapshot,
  pendingAction,
  onAction,
}: RuntimeActionButtonProps) {
  const busy = pendingAction !== null;
  switch (snapshot.state) {
    case "not-installed":
      return (
        <Button
          type="button"
          size="sm"
          data-testid="runtime-install"
          disabled={busy}
          onClick={() => onAction("install")}
        >
          {pendingAction === null ? RUNTIME_INSTALL_LABEL : pendingActionLabel(pendingAction)}
        </Button>
      );
    case "installed":
      return (
        <Button
          type="button"
          size="sm"
          data-testid="runtime-start"
          disabled={busy}
          onClick={() => onAction("start")}
        >
          {pendingAction === null ? RUNTIME_START_LABEL : pendingActionLabel(pendingAction)}
        </Button>
      );
    case "running":
      // 外部实例（owned=false）保留停止钮但禁用＋写清原因；网关即使回 200 already-stopped，
      // status 仍是 running，面板绝不乐观显示「已停止」。
      return (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid="runtime-stop"
          disabled={busy || !snapshot.process.owned}
          title={snapshot.process.owned ? undefined : RUNTIME_OWNED_EXTERNAL}
          onClick={() => onAction("stop")}
        >
          {pendingAction === null ? RUNTIME_STOP_LABEL : pendingActionLabel(pendingAction)}
        </Button>
      );
    case "installing":
      return (
        <Button
          type="button"
          size="sm"
          data-testid="runtime-install"
          disabled
        >
          {RUNTIME_INSTALLING_LABEL}
        </Button>
      );
    case "starting":
      return (
        <Button
          type="button"
          size="sm"
          data-testid="runtime-start"
          disabled
        >
          {RUNTIME_STARTING_LABEL}
        </Button>
      );
    case "stopping":
      return (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid="runtime-stop"
          disabled
        >
          {RUNTIME_STOPPING_LABEL}
        </Button>
      );
    case "failed": {
      const retryAction: RuntimeActionKind = snapshot.installed ? "start" : "install";
      return (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid="runtime-action-retry"
          disabled={busy}
          onClick={() => onAction(retryAction)}
        >
          {busy && pendingAction !== null
            ? pendingActionLabel(pendingAction)
            : RUNTIME_RETRY_LABEL}
        </Button>
      );
    }
  }
}

function DiagnosticValue({
  id,
  label,
  value,
}: {
  readonly id: string;
  readonly label: string;
  readonly value: string | null;
}) {
  if (value === null) return null;
  return (
    <div data-testid={`runtime-diagnostic-${id}`} className="flex flex-col gap-0.5">
      <dt className="text-[11px] text-muted-foreground">{label}</dt>
      <dd
        className="break-all font-mono text-[11px] leading-snug text-foreground"
        title={value}
      >
        {truncateDiagnosticValue(value)}
      </dd>
    </div>
  );
}

function PlainValue({
  id,
  label,
  value,
}: {
  readonly id: string;
  readonly label: string;
  readonly value: string;
}) {
  return (
    <div data-testid={`runtime-diagnostic-${id}`} className="flex flex-col gap-0.5">
      <dt className="text-[11px] text-muted-foreground">{label}</dt>
      <dd className="break-all font-mono text-[11px] leading-snug text-foreground">{value}</dd>
    </div>
  );
}

function ProgressBar({ operation }: { readonly operation: RuntimeOperation }) {
  const percent = runtimeProgressPercent(operation.progress);
  const downloaded = formatBytes(operation.downloadedBytes ?? null);
  const total = formatBytes(operation.totalBytes ?? null);
  const sizeText =
    downloaded !== null && total !== null
      ? `${downloaded} / ${total}`
      : downloaded !== null
        ? downloaded
        : null;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className={HINT_CLASS}>{RUNTIME_PROGRESS_LABEL}</span>
        <span
          data-testid="runtime-progress-text"
          className="text-[11px] tabular-nums text-foreground"
        >
          {percent !== null ? `${percent}%` : RUNTIME_PROGRESS_UNKNOWN}
          {sizeText !== null ? `（${sizeText}）` : ""}
        </span>
      </div>
      <div
        data-testid="runtime-progress"
        role="progressbar"
        aria-label={RUNTIME_PROGRESS_LABEL}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent ?? undefined}
        aria-valuetext={percent !== null ? `下载 ${percent}%` : RUNTIME_PROGRESS_UNKNOWN}
        className="h-1.5 overflow-hidden rounded-full bg-muted"
      >
        {/* 只在后端给了比例时画填充；没给就留空轨道，不补 0% / 假宽度。 */}
        {percent !== null && (
          <div
            className="h-full rounded-full bg-primary"
            style={{ width: `${percent}%` }}
          />
        )}
      </div>
    </div>
  );
}

function RuntimeErrorCard({
  error,
  logPath,
}: {
  readonly error: DisplayError;
  readonly logPath: string | null | undefined;
}) {
  const human = error.code === null ? null : runtimeErrorCodeText(error.code);
  const logValue = redactedPath(logPath);
  const phaseText = runtimePhaseText(error.phase);
  return (
    <section data-testid="runtime-error-card" role="alert" className={cn(CARD_CLASS, "border-destructive/40")}>
      <p className="text-xs font-medium text-destructive">
        {human ?? RUNTIME_ERROR_GENERIC}
      </p>
      <p
        data-testid="runtime-error-message"
        className="break-words text-xs leading-snug text-foreground"
      >
        {error.message}
      </p>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
        {error.code !== null && (
          <span data-testid="runtime-error-code">
            {RUNTIME_ERROR_CODE_LABEL}：
            <code className="font-mono text-foreground">{error.code}</code>
          </span>
        )}
        <span
          data-testid="runtime-error-retryable"
          className={error.retryable ? "text-warning" : "text-muted-foreground"}
        >
          {error.retryable ? RUNTIME_RETRYABLE_YES : RUNTIME_RETRYABLE_NO}
        </span>
        {phaseText !== null && (
          <span data-testid="runtime-error-phase">
            {RUNTIME_PHASE_LABEL}：{phaseText}
          </span>
        )}
      </div>
      {logValue !== null && (
        <p
          data-testid="runtime-error-log"
          className="flex flex-wrap items-baseline gap-1.5 text-[11px] text-muted-foreground"
        >
          <span>{RUNTIME_LOG_PATH_LABEL}：</span>
          <span className="break-all font-mono" title={logValue}>
            {truncateDiagnosticValue(logValue)}
          </span>
        </p>
      )}
    </section>
  );
}

export function RuntimeEnvironmentPanel({ client }: RuntimeEnvironmentPanelProps) {
  const [state, setState] = useState<PanelState>({ status: "loading" });
  const [pendingAction, setPendingAction] = useState<RuntimeActionKind | null>(null);
  const [actionError, setActionError] = useState<DisplayError | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  // 安装动作已受理、但轮询还没看到状态翻过 not-installed 的这段：显示「安装中」。
  // Why 允许这一层：动作已被网关受理（202），不是编造进度；后端一旦回报新状态就立刻让位。
  const [installRequested, setInstallRequested] = useState(false);

  const mountedRef = useRef(true);
  // 连点/轮询竞态：只认最后一次请求的回体（同 `EnvironmentPanel` 的 requestSeq 口径）。
  const requestSeqRef = useRef(0);
  const hasSnapshotRef = useRef(false);
  const pendingActionRef = useRef<RuntimeActionKind | null>(null);
  // Why 一次性：本面板发起 install 且被受理才武装；页面初载看到 installed 不自动启动。
  const autoStartArmedRef = useRef(false);
  // 上一次看到的 state：用来识别「轮询亲眼看到 installing → installed」。
  const previousStateRef = useRef<RuntimeState | null>(null);
  // 本面板首次看到「过渡态」的时刻；后端没给 elapsed 时用它算下限。
  const observedStartRef = useRef<number | null>(null);

  const loadStatus = useCallback(
    async ({ initial }: { readonly initial: boolean }): Promise<void> => {
      const seq = requestSeqRef.current + 1;
      requestSeqRef.current = seq;
      if (initial) setState({ status: "loading" });
      try {
        const snapshot = await client.getStatus();
        if (!mountedRef.current || requestSeqRef.current !== seq) return;
        hasSnapshotRef.current = true;
        setRefreshError(null);
        setState({ status: "ready", snapshot });
      } catch (error) {
        if (!mountedRef.current || requestSeqRef.current !== seq) return;
        const message = describeError(error);
        setRefreshError(message);
        // 有旧快照就保留（后台轮询失败不该把面板打回空白）；没有才进错误态。
        if (!hasSnapshotRef.current) {
          setState({ status: "error", message });
        }
      }
    },
    [client],
  );

  const performAction = useCallback(
    async (action: RuntimeActionKind): Promise<void> => {
      if (pendingActionRef.current !== null) return;
      pendingActionRef.current = action;
      setPendingAction(action);
      setActionError(null);
      if (action === "install") {
        autoStartArmedRef.current = true;
        setInstallRequested(true);
      }
      try {
        await callRuntimeAction(client, action);
        if (!mountedRef.current) return;
        // 动作只代表受理；立刻拉一次状态，让 UI 进入 安装中/启动中/停止中。
        void loadStatus({ initial: false });
      } catch (error) {
        if (!mountedRef.current) return;
        autoStartArmedRef.current = false;
        if (action === "install") setInstallRequested(false);
        setActionError(toDisplayError(error));
        void loadStatus({ initial: false });
      } finally {
        if (mountedRef.current) {
          pendingActionRef.current = null;
          setPendingAction(null);
        }
      }
    },
    [client, loadStatus],
  );

  // 1 秒轮询；递归 setTimeout 保证不叠请求，卸载时清定时器。
  useEffect(() => {
    mountedRef.current = true;
    let cancelled = false;
    let timer: number | undefined;

    const poll = async (): Promise<void> => {
      if (cancelled) return;
      await loadStatus({ initial: false });
      if (cancelled) return;
      timer = window.setTimeout(() => {
        void poll();
      }, RUNTIME_POLL_INTERVAL_MS);
    };

    void (async () => {
      await loadStatus({ initial: true });
      if (cancelled) return;
      timer = window.setTimeout(() => {
        void poll();
      }, RUNTIME_POLL_INTERVAL_MS);
    })();

    return () => {
      cancelled = true;
      mountedRef.current = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [loadStatus]);

  // install 只到 installed（后端不自动 start）。两种来源各补一次 start：
  // ① 本面板受理过 install（armed）；② 本面板亲自看到 installing → installed。
  // ★ `stopping → installed` 不启动：那是停止完成，不是安装完成。
  useEffect(() => {
    if (state.status !== "ready") return;
    const snapshot = state.snapshot;
    const previous = previousStateRef.current;
    previousStateRef.current = snapshot.state;
    if (snapshot.state === "failed" || snapshot.state === "running") {
      autoStartArmedRef.current = false;
      return;
    }
    const installedAfterInstall =
      snapshot.state === "installed" &&
      (autoStartArmedRef.current || previous === "installing");
    if (installedAfterInstall && pendingActionRef.current === null) {
      autoStartArmedRef.current = false;
      void performAction("start");
    }
  }, [state, performAction]);

  // 网关状态一旦翻过 not-installed（installing/installed/failed...），乐观层立刻让位给真状态。
  useEffect(() => {
    if (state.status !== "ready") return;
    if (state.snapshot.state !== "not-installed") setInstallRequested(false);
  }, [state]);

  const snapshot = state.status === "ready" ? state.snapshot : null;
  // 乐观显示只覆盖「点过安装、动作已受理、网关还停在 not-installed」这一格。
  const displaySnapshot: RuntimeStatus | null =
    snapshot === null
      ? null
      : installRequested && snapshot.state === "not-installed"
        ? { ...snapshot, state: "installing" }
        : snapshot;
  const displayState = displaySnapshot?.state ?? null;
  const activeState = displayState !== null && isRuntimeActiveState(displayState);
  // 失败态只在“顶层状态 failed ＋ 这次 operation 也是 failed”时展示最后进度；
  // 后端每次新动作会替换 `_operation`，所以它确实是最后一次操作（卡头标“上一次操作”）。
  const showsFailedOperation =
    displaySnapshot !== null &&
    displayState === "failed" &&
    displaySnapshot.operation !== null &&
    displaySnapshot.operation.phase === "failed";

  // 过渡态的观测起点：只在「进入/离开过渡态」时置/清，不随每次轮询重开。
  useEffect(() => {
    if (!activeState) {
      observedStartRef.current = null;
      return;
    }
    if (observedStartRef.current === null) observedStartRef.current = Date.now();
  }, [activeState]);

  const loading = state.status === "loading";
  const shownError: DisplayError | null =
    actionError ??
    (displaySnapshot !== null && displaySnapshot.error !== null
      ? statusErrorToDisplay(displaySnapshot.error)
      : null);
  const elapsed =
    displaySnapshot === null || !isRuntimeActiveState(displaySnapshot.state)
      ? null
      : resolveElapsed(displaySnapshot.operation, observedStartRef.current);

  return (
    <div data-testid="runtime-panel" className="flex h-full min-h-0 flex-col gap-3 p-4">
      <header className="flex flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-foreground">{RUNTIME_PANEL_TITLE}</h2>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="runtime-refresh"
            disabled={loading || pendingAction !== null}
            onClick={() => void loadStatus({ initial: false })}
          >
            {RUNTIME_REFRESH_LABEL}
          </Button>
        </div>
        <p className={HINT_CLASS}>{RUNTIME_PANEL_SUBTITLE}</p>
      </header>

      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
        {state.status === "loading" && (
          <div
            data-testid="runtime-loading"
            role="status"
            aria-live="polite"
            className={CARD_CLASS}
          >
            <p className="text-xs font-medium text-foreground">{RUNTIME_LOADING_LABEL}</p>
            <p className={HINT_CLASS}>{RUNTIME_LOADING_HINT}</p>
          </div>
        )}

        {state.status === "error" && (
          <div
            data-testid="runtime-error"
            role="alert"
            className={cn(CARD_CLASS, "border-destructive/40")}
          >
            <p className="text-xs font-medium text-destructive">{RUNTIME_LOAD_FAILED}</p>
            <p className="break-all text-xs leading-snug text-foreground">{state.message}</p>
            <div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="runtime-retry"
                onClick={() => void loadStatus({ initial: true })}
              >
                {RUNTIME_RETRY_LABEL}
              </Button>
            </div>
          </div>
        )}

        {displaySnapshot !== null && (
          <>
            {refreshError !== null && (
              <div
                data-testid="runtime-refresh-error"
                role="status"
                className={cn(CARD_CLASS, "border-warning/40")}
              >
                <p className="text-[11px] font-medium text-warning">{RUNTIME_REFRESH_FAILED}</p>
                <p className="break-all text-[11px] leading-snug text-muted-foreground">
                  {refreshError}
                </p>
              </div>
            )}

            <section className={CARD_CLASS}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="flex min-w-0 flex-col gap-1">
                  <span
                    data-testid="runtime-state"
                    className={cn(
                      "inline-flex items-center gap-1.5 text-sm font-semibold",
                      runtimeStateClass(displaySnapshot.state),
                    )}
                  >
                    <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />
                    {RUNTIME_STATE_LABELS[displaySnapshot.state]}
                  </span>
                  <p className="text-xs leading-snug text-muted-foreground">
                    {RUNTIME_STATE_DESCRIPTIONS[displaySnapshot.state]}
                  </p>
                </div>
                <RuntimeActionButton
                  snapshot={displaySnapshot}
                  pendingAction={pendingAction}
                  onAction={(action) => void performAction(action)}
                />
              </div>

              {displaySnapshot.state === "not-installed" && (
                <p data-testid="runtime-install-hint" className={HINT_CLASS}>
                  {RUNTIME_INSTALL_HINT}
                </p>
              )}
              {displaySnapshot.state === "installing" && (
                <p data-testid="runtime-auto-start-hint" className={HINT_CLASS}>
                  {RUNTIME_AUTO_START_HINT}
                </p>
              )}
              {displaySnapshot.state === "running" && !displaySnapshot.process.owned && (
                <div
                  data-testid="runtime-owned-note"
                  className="flex flex-col gap-0.5 text-[11px] leading-snug text-warning"
                >
                  <span>{RUNTIME_OWNED_EXTERNAL}</span>
                  <span className={HINT_CLASS}>{RUNTIME_OWNED_EXTERNAL_DETAIL}</span>
                </div>
              )}
              {displaySnapshot.process.recovered && (
                <p data-testid="runtime-recovered-note" className={HINT_CLASS}>
                  {RUNTIME_RECOVERED_NOTE}
                </p>
              )}
              {(displaySnapshot.health.ok !== null ||
                (displaySnapshot.health.detail ?? null) !== null) && (
                <p
                  data-testid="runtime-health"
                  className={cn(
                    "text-[11px] leading-snug",
                    displaySnapshot.health.ok === false ? "text-destructive" : "text-muted-foreground",
                  )}
                >
                  {RUNTIME_HEALTH_LABEL}：
                  {displaySnapshot.health.ok === null
                    ? RUNTIME_HEALTH_UNKNOWN
                    : displaySnapshot.health.ok
                      ? RUNTIME_HEALTH_OK
                      : RUNTIME_HEALTH_FAILED}
                  {(displaySnapshot.health.detail ?? null) !== null
                    ? `（${redactDiagnosticValue(displaySnapshot.health.detail ?? "")}）`
                    : ""}
                </p>
              )}
            </section>

            {shownError !== null && (
              <RuntimeErrorCard
                error={shownError}
                logPath={displaySnapshot.paths.logPath ?? displaySnapshot.paths.logsDir}
              />
            )}

            {displaySnapshot.operation !== null &&
              (activeState || showsFailedOperation) && (
              <section data-testid="runtime-operation" className={CARD_CLASS}>
                {showsFailedOperation && (
                  <p data-testid="runtime-last-operation" className={HINT_CLASS}>
                    {RUNTIME_LAST_OPERATION_NOTE}
                  </p>
                )}
                {displaySnapshot.operation.bundle !== null && (
                  <p className="flex flex-wrap items-baseline gap-1.5 text-[11px] text-muted-foreground">
                    <span>{RUNTIME_BUNDLE_LABEL}：</span>
                    <span
                      className="break-all font-mono text-foreground"
                      title={redactDiagnosticValue(displaySnapshot.operation.bundle)}
                    >
                      {truncateDiagnosticValue(
                        redactDiagnosticValue(displaySnapshot.operation.bundle),
                      )}
                    </span>
                  </p>
                )}
                {runtimePhaseText(displaySnapshot.operation.phase) !== null && (
                  <p data-testid="runtime-phase" className="text-xs leading-snug text-foreground">
                    {RUNTIME_PHASE_LABEL}：
                    {runtimePhaseText(displaySnapshot.operation.phase)}
                  </p>
                )}
                {elapsed !== null && (
                  <p
                    data-testid="runtime-elapsed"
                    className="text-[11px] text-muted-foreground"
                    title={elapsed.hint}
                  >
                    {RUNTIME_ELAPSED_LABEL}：{elapsed.text}
                  </p>
                )}
                {/* 进度只认 operation.progress：H1 起下载完会切 extracting/creating-venv/
                    installing，按单一 phase 门会让整段进度条消失（P-221）。 */}
                {displaySnapshot.operation.progress !== null && (
                  <ProgressBar operation={displaySnapshot.operation} />
                )}
              </section>
            )}

            <dl className="grid grid-cols-1 gap-x-4 gap-y-2 md:grid-cols-2">
              <DiagnosticValue
                id="install-root"
                label={RUNTIME_INSTALL_ROOT_LABEL}
                value={redactedPath(displaySnapshot.paths.installRoot)}
              />
              <DiagnosticValue
                id="venv-home"
                label={RUNTIME_VENV_HOME_LABEL}
                value={redactedPath(displaySnapshot.paths.venvHome)}
              />
              <DiagnosticValue
                id="manifest-path"
                label={RUNTIME_MANIFEST_PATH_LABEL}
                value={redactedPath(displaySnapshot.paths.manifestPath)}
              />
              <DiagnosticValue
                id="control-root"
                label={RUNTIME_CONTROL_ROOT_LABEL}
                value={redactedPath(displaySnapshot.paths.controlRoot)}
              />
              <DiagnosticValue
                id="logs-dir"
                label={RUNTIME_LOG_PATH_LABEL}
                value={redactedPath(displaySnapshot.paths.logsDir)}
              />
              <DiagnosticValue
                id="base-url"
                label={RUNTIME_BASE_URL_LABEL}
                value={redactedAddress(displaySnapshot.process.baseUrl)}
              />
              {displaySnapshot.process.pid !== null &&
                displaySnapshot.process.pid !== undefined && (
                <PlainValue
                  id="pid"
                  label={RUNTIME_PID_LABEL}
                  value={String(displaySnapshot.process.pid)}
                />
              )}
            </dl>
          </>
        )}
      </div>
    </div>
  );
}
