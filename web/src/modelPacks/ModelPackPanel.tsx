/** 模型包面板 —— 把 0.2.0 的「图像／视频模型包」下载与安装搬上偏好页。
 *
 * ## 这一面做什么
 *
 * 后端契约（`src/server/routers/comfyui_models.py`）：
 * - `GET /api/runtime/models/status` → 200 快照（state／packs／files／operation／error）；
 * - `POST /api/runtime/models/install` → 202 新受理／200 重复或已装；409 另一包在跑；
 *   400 坏包名／403 缺动作头；错误体 `{code,message,retryable,phase,at}`。
 *
 * 面板按 `state` 出按钮：
 * - 未安装 →「安装全部」；部分已装 →「继续下载全部」/「继续下载」；
 * - 失败 →「重试安装」/「重试」；下载中 → 按钮置灰，按 1.5 秒轮询 status；
 * - 已安装 → 按钮置灰；未知（模型根不可用）→ 安装置灰，只给刷新。
 *
 * ## 不造假
 *
 * - 进度只认 `operation.progress` 或 `bytesDone/bytesTotal`；后端没给就只画空轨道＋
 *   「网关还没有回报百分比」，**不补 0% / 假宽度**；
 * - 文件「已安装」只认 `installed === true`；`partialBytes > 0` 只显示「继续下载」；
 * - 动作受理（202）只代表**受理**，不把界面改成「已完成」；完成只认轮询到的 status。
 *
 * ## 三态（加载／成功／失败）
 *
 * - 首次加载：`role="status"`；读取失败：`role="alert"`＋原始文案＋重试；
 * - 后台轮询失败：保留最后一份快照，顶部给「状态刷新失败，正在自动重试」，不把面板打回空白。
 *
 * ## 错误与隐私
 *
 * - 错误按 `code` 查人话，原 `message` 也过 `redactDiagnosticValue` 再上屏；不整段 JSON；
 * - 不展示 URL／绝对路径：status 口不回 URL，本面板也不读 `relativePath`；
 *   当前文件只显示 basename。
 *
 * ## 轮询清理
 *
 * 1.5 秒一档，递归 `setTimeout`（不叠请求）；卸载时清定时器＋置 `mountedRef`，
 * 迟到的回体按请求序号丢弃。偏好页的 `TabsContent` 切走即卸载本面板，轮询随之停。
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "../components/ui/button";
import { FailureDetail } from "../components/state-panel";
import { redactDiagnosticValue } from "../environment/environmentConstants";
import { cn } from "../lib/utils";
import { ModelPackApiError, type ModelPackClient } from "./modelPackApi";
import {
  MODEL_PACK_ACCEPTED_HINT,
  MODEL_PACK_CANCEL_ACCEPTED_HINT,
  MODEL_PACK_CANCELLED_ERROR_CODE,
  MODEL_PACK_CANCELLING_LABEL,
  MODEL_PACK_CANCEL_LABEL,
  MODEL_PACK_CANCEL_WAITING_LABEL,
  MODEL_PACK_CONTINUE_ALL_LABEL,
  MODEL_PACK_CONTINUE_PACK_LABEL,
  MODEL_PACK_CURRENT_FILE_LABEL,
  MODEL_PACK_DOWNLOADING_LABEL,
  MODEL_PACK_EMPTY_PACKS,
  MODEL_PACK_ERROR_CODE_LABEL,
  MODEL_PACK_ERROR_GENERIC,
  MODEL_PACK_FILES_LABEL,
  MODEL_PACK_FILE_STATE_LABELS,
  MODEL_PACK_INSTALLED_LABEL,
  MODEL_PACK_INSTALLED_SIZE_LABEL,
  MODEL_PACK_INSTALL_ALL_LABEL,
  MODEL_PACK_INSTALL_PACK_LABEL,
  MODEL_PACK_LICENSE_LABEL,
  MODEL_PACK_LICENSE_MISSING,
  MODEL_PACK_LOADING_HINT,
  MODEL_PACK_LOADING_LABEL,
  MODEL_PACK_LOAD_FAILED,
  MODEL_PACK_MISSING_SIZE_LABEL,
  MODEL_PACK_MODELS_ROOT_HINT,
  MODEL_PACK_OPERATION_PACKS_LABEL,
  MODEL_PACK_PANEL_SUBTITLE,
  MODEL_PACK_PANEL_TITLE,
  MODEL_PACK_PARTIAL_PROGRESS_LABEL,
  MODEL_PACK_PHASE_LABEL,
  MODEL_PACK_POLL_INTERVAL_MS,
  MODEL_PACK_PROGRESS_LABEL,
  MODEL_PACK_PROGRESS_UNKNOWN,
  MODEL_PACK_REFRESH_FAILED,
  MODEL_PACK_REFRESH_LABEL,
  MODEL_PACK_RETRYABLE_NO,
  MODEL_PACK_RETRYABLE_YES,
  MODEL_PACK_RETRY_ALL_LABEL,
  MODEL_PACK_RETRY_LABEL,
  MODEL_PACK_RETRY_PACK_LABEL,
  MODEL_PACK_STATE_DESCRIPTIONS,
  MODEL_PACK_STATE_LABELS,
  MODEL_PACK_SUBMITTING_LABEL,
  MODEL_PACK_TOTAL_SIZE_LABEL,
  MODEL_PACK_UNIT_STATE_LABELS,
  MODEL_PACK_WAITING_LABEL,
  formatBytes,
  modelFileBaseName,
  modelFileDisplayName,
  modelPackErrorCodeText,
  modelPackFileState,
  modelPackFileSummary,
  modelPackKindLabel,
  modelPackPercent,
  modelPackPhaseText,
  modelPackUnitState,
  modelTargetSubdirLabel,
  type ModelPack,
  type ModelPackErrorInfo,
  type ModelPackFile,
  type ModelPackOperation,
  type ModelPackState,
  type ModelPackStatus,
  type ModelPackUnitState,
} from "./modelPackConstants";

export interface ModelPackPanelProps {
  readonly client: ModelPackClient;
}

type PanelState =
  | { readonly status: "loading" }
  | { readonly status: "ready"; readonly snapshot: ModelPackStatus }
  | { readonly status: "error"; readonly error: DisplayError };

interface DisplayError {
  readonly code: string | null;
  readonly message: string;
  readonly retryable: boolean;
  readonly phase: string | null;
}

/** 安装目标：`null`＝全部包；数组＝选包。 */
type InstallTarget = readonly string[] | null;

/** 正在提交的安装：`null` 状态＝没有动作；`target: null`＝正在提交「全部」。 */
interface PendingInstall {
  readonly target: InstallTarget;
}

const HINT_CLASS = "text-[11px] leading-snug text-muted-foreground";
/* 卡片档 8px（第 4 节「面板内嵌块」；`rounded-xl` 在本仓 theme 映射到 `--radius`）。
   五件套返工：与同页「模型目录」页签统一卡片语言（返工前这里是 4px 控件档，
   两个页签一个 4px 一个 12px，同一页两种卡片形状）。文件行内的小块仍留 4px 控件档。 */
const CARD_CLASS = "flex flex-col gap-2 rounded-xl border border-border p-3";
const PILL_CLASS =
  "inline-flex items-center rounded-full border border-border px-1.5 py-0.5 text-[10px] leading-none";

/** 错误文案也要脱敏：fetch 的原始报错可能带整条 URL。 */
function describeError(error: unknown): string {
  return redactDiagnosticValue(error instanceof Error ? error.message : String(error));
}

function toDisplayError(error: unknown): DisplayError {
  if (error instanceof ModelPackApiError) {
    return {
      code: error.code ?? null,
      message: describeError(error),
      retryable: error.retryable,
      phase: error.phase,
    };
  }
  return {
    code: null,
    message: describeError(error),
    retryable: false,
    phase: null,
  };
}

function statusErrorToDisplay(error: ModelPackErrorInfo): DisplayError {
  return {
    code: error.code,
    message: redactDiagnosticValue(error.message),
    retryable: error.retryable,
    phase: error.phase,
  };
}

function stateClass(state: ModelPackState): string {
  if (state === "installed") return "text-success";
  if (state === "failed") return "text-destructive";
  if (state === "downloading") return "text-accent-ink";
  if (state === "partial" || state === "cancelled") return "text-warning";
  return "text-muted-foreground";
}

function unitStateClass(state: ModelPackUnitState): string {
  if (state === "installed") return "text-success";
  if (state === "partial") return "text-warning";
  return "text-muted-foreground";
}

function bytesText(value: number | null): string | null {
  return value === null ? null : formatBytes(value);
}

/** 操作进度：优先后端比例；没有比例但有字节数才换算。两者都没有 → `null`（不补 0%）。 */
function operationPercent(operation: ModelPackOperation): number | null {
  if (operation.progress !== null) return modelPackPercent(operation.progress);
  if (
    operation.bytesDone !== null &&
    operation.bytesTotal !== null &&
    operation.bytesTotal > 0
  ) {
    return modelPackPercent(operation.bytesDone / operation.bytesTotal);
  }
  return null;
}

/** 一个包内的许可证集合（starter 清单里同包通常同证；混证时逐个列）。 */
function packLicenseText(pack: ModelPack): string {
  const licenses = new Set<string>();
  for (const file of pack.files) {
    const license = file.license?.trim() ?? "";
    if (license !== "") licenses.add(license);
  }
  return licenses.size === 0
    ? MODEL_PACK_LICENSE_MISSING
    : [...licenses].join("、");
}

function DownloadProgress({
  percent,
  label,
  valueText,
  testId,
}: {
  readonly percent: number | null;
  readonly label: string;
  readonly valueText: string;
  readonly testId: string;
}) {
  return (
    <div
      data-testid={testId}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent ?? undefined}
      aria-valuetext={valueText}
      className="h-1.5 overflow-hidden rounded-full bg-muted"
    >
      {/* 只在后端给了比例时画填充；没给就留空轨道，不补假宽度。 */}
      {percent !== null && (
        <div
          className="h-full rounded-full bg-primary"
          style={{ width: `${percent}%` }}
        />
      )}
    </div>
  );
}

function ErrorCard({
  error,
  busy,
  onRetry,
  testId,
  title,
}: {
  readonly error: DisplayError;
  readonly busy: boolean;
  readonly onRetry?: () => void;
  readonly testId: string;
  readonly title?: string;
}) {
  const human = modelPackErrorCodeText(error.code);
  const phaseText = modelPackPhaseText(error.phase);
  return (
    <section
      data-testid={testId}
      role="alert"
      className={cn(CARD_CLASS, "border-destructive/40")}
    >
      <p className="text-xs font-medium text-destructive">
        {title ?? human ?? MODEL_PACK_ERROR_GENERIC}
      </p>
      <p
        data-testid={`${testId}-message`}
        className="break-words text-xs leading-snug text-foreground"
      >
        {error.message}
      </p>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
        <span
          data-testid={`${testId}-retryable`}
          className={error.retryable ? "text-warning" : "text-muted-foreground"}
        >
          {error.retryable ? MODEL_PACK_RETRYABLE_YES : MODEL_PACK_RETRYABLE_NO}
        </span>
        {phaseText !== null && (
          <span data-testid={`${testId}-phase`}>
            {MODEL_PACK_PHASE_LABEL}：{" "}
            {phaseText}
          </span>
        )}
      </div>
      {/* UX-06（第 5.8 节）：工程错误码不默认露在卡面——收进
          「查看详情」折叠；主文案只保留人话标题＋可读说明。 */}
      <FailureDetail
        detail={
          error.code === null
            ? undefined
            : `${MODEL_PACK_ERROR_CODE_LABEL}：${error.code}`
        }
        testId={`${testId}-detail`}
        bodyTestId={`${testId}-code`}
      />
      {onRetry !== undefined && error.retryable && (
        <div>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid={`${testId}-retry`}
            disabled={busy}
            onClick={onRetry}
          >
            {MODEL_PACK_RETRY_LABEL}
          </Button>
        </div>
      )}
    </section>
  );
}

function FileRow({
  pack,
  file,
  index,
}: {
  readonly pack: ModelPack;
  readonly file: ModelPackFile;
  readonly index: number;
}) {
  const fileState = modelPackFileState(file);
  const partialBytes = file.partialBytes ?? 0;
  const partialPercent =
    partialBytes > 0 && file.sizeBytes > 0
      ? modelPackPercent(partialBytes / file.sizeBytes)
      : null;
  const partialText =
    partialBytes > 0
      ? `${MODEL_PACK_PARTIAL_PROGRESS_LABEL} ${
          bytesText(partialBytes) ?? String(partialBytes)
        } / ${bytesText(file.sizeBytes) ?? String(file.sizeBytes)}${
          partialPercent !== null ? `（${partialPercent}%）` : ""
        }`
      : null;
  const fileErrorText =
    file.error === null
      ? null
      : `${modelPackErrorCodeText(file.error.code) ?? MODEL_PACK_ERROR_GENERIC}：${redactDiagnosticValue(file.error.message)}`;
  const licenseText = file.license?.trim() ?? "";
  return (
    <li
      data-testid={`model-pack-file-${pack.id}-${index}`}
      className="flex flex-col gap-1 rounded-sm border border-border/70 bg-muted/20 p-2"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
        <span
          data-testid={`model-pack-file-name-${pack.id}-${index}`}
          className="min-w-0 break-words text-xs font-medium text-foreground"
          title={file.file}
        >
          {modelFileDisplayName(file.file)}
        </span>
        <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
          {bytesText(file.sizeBytes) ?? String(file.sizeBytes)}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]">
        <span className={PILL_CLASS}>{modelTargetSubdirLabel(file.targetSubdir)}</span>
        <span
          data-testid={`model-pack-file-state-${pack.id}-${index}`}
          className={cn("font-medium", unitStateClass(fileState))}
        >
          {MODEL_PACK_FILE_STATE_LABELS[fileState]}
        </span>
        {licenseText !== "" && (
          <span className="text-muted-foreground">{licenseText}</span>
        )}
      </div>
      {partialText !== null && (
        <div className="flex flex-col gap-1">
          <span
            data-testid={`model-pack-file-partial-${pack.id}-${index}`}
            className="text-[11px] tabular-nums text-warning"
          >
            {partialText}
          </span>
          <DownloadProgress
            percent={partialPercent}
            label={MODEL_PACK_PARTIAL_PROGRESS_LABEL}
            valueText={partialText}
            testId={`model-pack-file-progress-${pack.id}-${index}`}
          />
        </div>
      )}
      {fileErrorText !== null && (
        <p
          data-testid={`model-pack-file-error-${pack.id}-${index}`}
          className="break-words text-[11px] leading-snug text-destructive"
        >
          {fileErrorText}
        </p>
      )}
    </li>
  );
}

function packActionLabel(
  pack: ModelPack,
  snapshot: ModelPackStatus,
  unitState: ModelPackUnitState,
  busy: boolean,
  pendingPack: boolean,
): string {
  if (unitState === "installed") return MODEL_PACK_INSTALLED_LABEL;
  if (busy) {
    return pendingPack ? MODEL_PACK_SUBMITTING_LABEL : MODEL_PACK_WAITING_LABEL;
  }
  if (snapshot.state === "downloading") {
    return snapshot.operation?.packIds.includes(pack.id) ?? false
      ? MODEL_PACK_DOWNLOADING_LABEL
      : MODEL_PACK_WAITING_LABEL;
  }
  if (snapshot.state === "failed") return MODEL_PACK_RETRY_PACK_LABEL;
  if (unitState === "partial") return MODEL_PACK_CONTINUE_PACK_LABEL;
  return MODEL_PACK_INSTALL_PACK_LABEL;
}

function PackCard({
  pack,
  snapshot,
  busy,
  pendingPack,
  onInstall,
}: {
  readonly pack: ModelPack;
  readonly snapshot: ModelPackStatus;
  readonly busy: boolean;
  readonly pendingPack: boolean;
  readonly onInstall: (packId: string) => void;
}) {
  const unitState = modelPackUnitState(pack);
  const totalText = bytesText(pack.totalBytes);
  const installedText = bytesText(pack.installedBytes);
  const missingText = bytesText(pack.missingBytes);
  const disabled =
    busy ||
    snapshot.state === "downloading" ||
    snapshot.state === "unknown" ||
    unitState === "installed" ||
    snapshot.packs.length === 0;
  return (
    <section
      data-testid={`model-pack-${pack.id}`}
      className={CARD_CLASS}
      aria-label={pack.label}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="min-w-0 break-words text-sm font-semibold text-foreground">
              {pack.label}
            </h3>
            <span className={PILL_CLASS}>{modelPackKindLabel(pack.kind)}</span>
            <span
              data-testid={`model-pack-unit-state-${pack.id}`}
              className={cn(PILL_CLASS, "font-medium", unitStateClass(unitState))}
            >
              {MODEL_PACK_UNIT_STATE_LABELS[unitState]}
            </span>
          </div>
          <p className={HINT_CLASS}>
            {MODEL_PACK_TOTAL_SIZE_LABEL}：{" "}
            {totalText ?? "—"}
            {installedText !== null
              ? ` · ${MODEL_PACK_INSTALLED_SIZE_LABEL}：${installedText}`
              : ""}
            {missingText !== null
              ? ` · ${MODEL_PACK_MISSING_SIZE_LABEL}：${missingText}`
              : ""}
          </p>
          <p
            data-testid={`model-pack-license-${pack.id}`}
            className={HINT_CLASS}
          >
            {MODEL_PACK_LICENSE_LABEL}：{" "}
            {packLicenseText(pack)}
          </p>
        </div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid={`model-pack-install-${pack.id}`}
          disabled={disabled}
          onClick={() => onInstall(pack.id)}
        >
          {packActionLabel(pack, snapshot, unitState, busy, pendingPack)}
        </Button>
      </div>
      <ul className="flex flex-col gap-2">
        {pack.files.map((file, index) => (
          <FileRow key={`${pack.id}-${file.file}-${index}`} pack={pack} file={file} index={index} />
        ))}
      </ul>
    </section>
  );
}

function OperationCard({
  snapshot,
  cancelPending,
  cancelRequested,
  cancelDisabled,
  onCancel,
}: {
  readonly snapshot: ModelPackStatus;
  readonly cancelPending: boolean;
  readonly cancelRequested: boolean;
  readonly cancelDisabled: boolean;
  readonly onCancel: () => void;
}) {
  const operation = snapshot.operation;
  const percent = operation === null ? null : operationPercent(operation);
  const doneText = operation === null ? null : bytesText(operation.bytesDone);
  const totalText = operation === null ? null : bytesText(operation.bytesTotal);
  const sizeText =
    doneText !== null && totalText !== null
      ? `${doneText} / ${totalText}`
      : doneText ?? null;
  const valueText =
    percent !== null ? `下载 ${percent}%` : MODEL_PACK_PROGRESS_UNKNOWN;
  const packLabels =
    operation === null || operation.packIds.length === 0
      ? null
      : operation.packIds
          .map((packId) => snapshot.packs.find((pack) => pack.id === packId)?.label ?? packId)
          .join("、");
  const currentFile =
    operation === null ||
    operation.currentFile === null ||
    operation.currentFile.trim() === ""
      ? null
      : modelFileDisplayName(modelFileBaseName(operation.currentFile));
  // 只在确有活跃 operation 时给取消钮；operation 已收口/缺失一律不画。
  const cancelAvailable = operation !== null && operation.finishedAt === null;
  return (
    <section data-testid="model-pack-operation" className={CARD_CLASS}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className={HINT_CLASS}>{MODEL_PACK_PROGRESS_LABEL}</span>
        <div className="flex flex-wrap items-center gap-2">
          <span
            data-testid="model-pack-progress-text"
            className="text-[11px] tabular-nums text-foreground"
          >
            {percent !== null ? `${percent}%` : MODEL_PACK_PROGRESS_UNKNOWN}
            {sizeText !== null ? `（${sizeText}）` : ""}
          </span>
          {cancelAvailable && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              data-testid="model-pack-cancel"
              disabled={cancelDisabled}
              onClick={onCancel}
            >
              {cancelPending
                ? MODEL_PACK_CANCELLING_LABEL
                : cancelRequested
                  ? MODEL_PACK_CANCEL_WAITING_LABEL
                  : MODEL_PACK_CANCEL_LABEL}
            </Button>
          )}
        </div>
      </div>
      <DownloadProgress
        percent={percent}
        label={MODEL_PACK_PROGRESS_LABEL}
        valueText={valueText}
        testId="model-pack-progress"
      />
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
        {packLabels !== null && (
          <span data-testid="model-pack-operation-packs">
            {MODEL_PACK_OPERATION_PACKS_LABEL}：{" "}
            {packLabels}
          </span>
        )}
        {operation !== null &&
          operation.filesDone !== null &&
          operation.filesTotal !== null && (
            <span data-testid="model-pack-operation-files" className="tabular-nums">
              {MODEL_PACK_FILES_LABEL}：{" "}
              {operation.filesDone}/{operation.filesTotal}
            </span>
          )}
        {currentFile !== null && (
          <span data-testid="model-pack-current-file" className="min-w-0 break-words">
            {MODEL_PACK_CURRENT_FILE_LABEL}：{" "}
            {currentFile}
          </span>
        )}
      </div>
    </section>
  );
}

export function ModelPackPanel({ client }: ModelPackPanelProps) {
  const [state, setState] = useState<PanelState>({ status: "loading" });
  const [pendingAction, setPendingAction] = useState<PendingInstall | null>(null);
  const [cancelPending, setCancelPending] = useState(false);
  const [cancelNotice, setCancelNotice] = useState(false);
  const [actionError, setActionError] = useState<DisplayError | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [acceptedNotice, setAcceptedNotice] = useState(false);

  const mountedRef = useRef(true);
  // 连点/轮询竞态：只认最后一次请求的回体（同 `RuntimeEnvironmentPanel` 的 requestSeq 口径）。
  const requestSeqRef = useRef(0);
  const hasSnapshotRef = useRef(false);
  const pendingRef = useRef<PendingInstall | null>(null);
  const cancelPendingRef = useRef(false);
  // 最近一次用户动作：错误卡上的「重试」按同一目标重发，不擅自扩大成「全部」。
  const lastActionRef = useRef<InstallTarget | undefined>(undefined);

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
        // 终态到了就让位给 status 自己的 error：避免一次 409 的旧提示盖住真正的失败原因。
        if (
          snapshot.state === "installed" ||
          snapshot.state === "failed" ||
          snapshot.state === "cancelled"
        ) {
          setActionError(null);
        }
        setState({ status: "ready", snapshot });
      } catch (error) {
        if (!mountedRef.current || requestSeqRef.current !== seq) return;
        const display = toDisplayError(error);
        setRefreshError(display.message);
        // 有旧快照就保留（后台轮询失败不该把面板打回空白）；没有才进错误态。
        if (!hasSnapshotRef.current) {
          setState({ status: "error", error: display });
        }
      }
    },
    [client],
  );

  const performInstall = useCallback(
    async (target: InstallTarget): Promise<void> => {
      if (pendingRef.current !== null) return;
      pendingRef.current = { target };
      setPendingAction({ target });
      setActionError(null);
      setAcceptedNotice(false);
      setCancelNotice(false);
      lastActionRef.current = target;
      try {
        const response = await client.install(target === null ? undefined : target);
        if (!mountedRef.current) return;
        // 202 只代表受理；完成只认随后轮询到的 status。
        setAcceptedNotice(response.accepted === true);
        await loadStatus({ initial: false });
      } catch (error) {
        if (!mountedRef.current) return;
        setAcceptedNotice(false);
        setActionError(toDisplayError(error));
        await loadStatus({ initial: false });
      } finally {
        if (mountedRef.current) {
          pendingRef.current = null;
          setPendingAction(null);
        }
      }
    },
    [client, loadStatus],
  );

  const performCancel = useCallback(
    async (): Promise<void> => {
      if (cancelPendingRef.current) return;
      cancelPendingRef.current = true;
      setCancelPending(true);
      setCancelNotice(false);
      setActionError(null);
      setAcceptedNotice(false);
      try {
        const response = await client.cancel();
        if (!mountedRef.current) return;
        // 202 只代表受理；200 的 not-running / already-cancelling 也都不改界面。
        // state 仍是 downloading ⇒ operation 还活跃（可能已在取消中），给「等待取消」提示。
        setCancelNotice(
          response.accepted === true || response.state === "downloading",
        );
        await loadStatus({ initial: false });
      } catch (error) {
        if (!mountedRef.current) return;
        setCancelNotice(false);
        setActionError(toDisplayError(error));
        await loadStatus({ initial: false });
      } finally {
        if (mountedRef.current) {
          cancelPendingRef.current = false;
          setCancelPending(false);
        }
      }
    },
    [client, loadStatus],
  );

  // 1.5 秒轮询；递归 setTimeout 保证不叠请求，卸载时清定时器。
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
      }, MODEL_PACK_POLL_INTERVAL_MS);
    };

    void (async () => {
      await loadStatus({ initial: true });
      if (cancelled) return;
      timer = window.setTimeout(() => {
        void poll();
      }, MODEL_PACK_POLL_INTERVAL_MS);
    })();

    return () => {
      cancelled = true;
      mountedRef.current = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [loadStatus]);

  // 受理提示只在网关还停在「未安装」时露面；状态一翻就走。
  useEffect(() => {
    if (!acceptedNotice || state.status !== "ready") return;
    if (state.snapshot.state !== "missing") setAcceptedNotice(false);
  }, [acceptedNotice, state]);

  // 取消受理提示只在仍有活跃 operation 时露面；status 翻成 cancelled/failed/installed 就走。
  useEffect(() => {
    if (!cancelNotice || state.status !== "ready") return;
    if (
      state.snapshot.state !== "downloading" ||
      state.snapshot.operation === null
    ) {
      setCancelNotice(false);
    }
  }, [cancelNotice, state]);

  const snapshot = state.status === "ready" ? state.snapshot : null;
  const busy = pendingAction !== null || cancelPending;
  const loading = state.status === "loading";

  const files = snapshot === null ? [] : snapshot.packs.flatMap((pack) => pack.files);
  const installedCount = files.filter((file) => file.installed === true).length;
  const partialCount = files.filter(
    (file) => file.installed !== true && (file.partialBytes ?? 0) > 0,
  ).length;
  const allInstalled =
    snapshot !== null && snapshot.packs.length > 0
      ? snapshot.packs.every((pack) => pack.installed === true)
      : false;
  const anyPartial =
    snapshot !== null &&
    snapshot.packs.some((pack) => modelPackUnitState(pack) === "partial");
  const totalText = snapshot === null ? null : bytesText(snapshot.totalBytes);
  const installedText = snapshot === null ? null : bytesText(snapshot.installedBytes);
  const missingText = snapshot === null ? null : bytesText(snapshot.missingBytes);

  const primaryLabel =
    pendingAction !== null
      ? MODEL_PACK_SUBMITTING_LABEL
      : cancelPending
        ? MODEL_PACK_CANCEL_WAITING_LABEL
        : snapshot === null
          ? MODEL_PACK_INSTALL_ALL_LABEL
          : snapshot.state === "downloading"
            ? MODEL_PACK_DOWNLOADING_LABEL
            : allInstalled
              ? MODEL_PACK_INSTALLED_LABEL
              : snapshot.state === "failed"
                ? MODEL_PACK_RETRY_ALL_LABEL
                : anyPartial
                  ? MODEL_PACK_CONTINUE_ALL_LABEL
                  : MODEL_PACK_INSTALL_ALL_LABEL;

  const primaryDisabled =
    busy ||
    snapshot === null ||
    snapshot.state === "downloading" ||
    snapshot.state === "unknown" ||
    allInstalled ||
    snapshot.packs.length === 0;

  const lastAction = lastActionRef.current;
  const retryTarget: InstallTarget =
    lastAction !== undefined
      ? lastAction
      : snapshot !== null &&
          snapshot.operation !== null &&
          snapshot.operation.packIds.length > 0
        ? snapshot.operation.packIds
        : null;

  // 取消不是失败：后端收口 cancelled 时 status.error 会带 code=cancelled，
  // 这里把它当状态（已取消）而不是红色错误卡。
  const snapshotError: DisplayError | null =
    snapshot !== null &&
    snapshot.error !== null &&
    !(
      snapshot.state === "cancelled" &&
      snapshot.error.code === MODEL_PACK_CANCELLED_ERROR_CODE
    )
      ? statusErrorToDisplay(snapshot.error)
      : null;

  const shownError: DisplayError | null = actionError ?? snapshotError;

  return (
    <div data-testid="model-pack-panel" className="flex h-full min-h-0 flex-col gap-3 p-4">
      <header className="flex flex-col gap-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-foreground">{MODEL_PACK_PANEL_TITLE}</h2>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="model-pack-refresh"
            disabled={loading || busy}
            onClick={() => void loadStatus({ initial: !hasSnapshotRef.current })}
          >
            {MODEL_PACK_REFRESH_LABEL}
          </Button>
        </div>
        <p className={HINT_CLASS}>{MODEL_PACK_PANEL_SUBTITLE}</p>
        <p data-testid="model-pack-root-hint" className={HINT_CLASS}>
          {MODEL_PACK_MODELS_ROOT_HINT}
        </p>
      </header>

      <div
        data-testid="model-pack-scroll"
        role="region"
        aria-label="模型包内容"
        tabIndex={0}
        className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {state.status === "loading" && (
          <div
            data-testid="model-pack-loading"
            role="status"
            aria-live="polite"
            className={CARD_CLASS}
          >
            <p className="text-xs font-medium text-foreground">{MODEL_PACK_LOADING_LABEL}</p>
            <p className={HINT_CLASS}>{MODEL_PACK_LOADING_HINT}</p>
          </div>
        )}

        {state.status === "error" && (
          <ErrorCard
            error={state.error}
            busy={loading}
            onRetry={() => void loadStatus({ initial: true })}
            testId="model-pack-load-error"
            title={MODEL_PACK_LOAD_FAILED}
          />
        )}

        {snapshot !== null && (
          <>
            {refreshError !== null && (
              <div
                data-testid="model-pack-refresh-error"
                role="status"
                className={cn(CARD_CLASS, "border-warning/40")}
              >
                <p className="text-[11px] font-medium text-warning">
                  {MODEL_PACK_REFRESH_FAILED}
                </p>
                <p className="break-words text-[11px] leading-snug text-muted-foreground">
                  {refreshError}
                </p>
              </div>
            )}

            <section className={CARD_CLASS}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="flex min-w-0 flex-col gap-1">
                  <span
                    data-testid="model-pack-state"
                    className={cn(
                      "inline-flex items-center gap-1.5 text-sm font-semibold",
                      stateClass(snapshot.state),
                    )}
                  >
                    <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />
                    {MODEL_PACK_STATE_LABELS[snapshot.state]}
                  </span>
                  <p className="text-xs leading-snug text-muted-foreground">
                    {MODEL_PACK_STATE_DESCRIPTIONS[snapshot.state]}
                  </p>
                </div>
                <Button
                  type="button"
                  size="sm"
                  data-testid="model-pack-install-all"
                  disabled={primaryDisabled}
                  onClick={() => void performInstall(null)}
                >
                  {primaryLabel}
                </Button>
              </div>
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
                <span data-testid="model-pack-file-summary">
                  {MODEL_PACK_FILES_LABEL}：{" "}
                  {modelPackFileSummary(installedCount, files.length, partialCount)}
                </span>
                {totalText !== null && (
                  <span>
                    {MODEL_PACK_TOTAL_SIZE_LABEL}：{" "}
                    {totalText}
                  </span>
                )}
                {installedText !== null && (
                  <span>
                    {MODEL_PACK_INSTALLED_SIZE_LABEL}：{" "}
                    {installedText}
                  </span>
                )}
                {missingText !== null && (
                  <span>
                    {MODEL_PACK_MISSING_SIZE_LABEL}：{" "}
                    {missingText}
                  </span>
                )}
              </div>
            </section>

            {acceptedNotice && (
              <p
                data-testid="model-pack-accepted"
                role="status"
                className="text-[11px] leading-snug text-accent-ink"
              >
                {MODEL_PACK_ACCEPTED_HINT}
              </p>
            )}

            {cancelNotice && (
              <p
                data-testid="model-pack-cancel-accepted"
                role="status"
                className="text-[11px] leading-snug text-warning"
              >
                {MODEL_PACK_CANCEL_ACCEPTED_HINT}
              </p>
            )}

            {shownError !== null && (
              <ErrorCard
                error={shownError}
                busy={busy}
                onRetry={() => void performInstall(retryTarget)}
                testId="model-pack-error"
              />
            )}

            {snapshot.state === "downloading" && (
              <OperationCard
                snapshot={snapshot}
                cancelPending={cancelPending}
                cancelRequested={cancelNotice}
                cancelDisabled={
                  cancelPending || cancelNotice || pendingAction !== null
                }
                onCancel={() => void performCancel()}
              />
            )}

            {snapshot.packs.length === 0 ? (
              <p data-testid="model-pack-empty" className={cn(CARD_CLASS, HINT_CLASS)}>
                {MODEL_PACK_EMPTY_PACKS}
              </p>
            ) : (
              snapshot.packs.map((pack) => {
                const pendingPack = pendingAction?.target?.includes(pack.id) ?? false;
                return (
                  <PackCard
                    key={pack.id}
                    pack={pack}
                    snapshot={snapshot}
                    busy={busy}
                    pendingPack={pendingPack}
                    onInstall={(packId) => void performInstall([packId])}
                  />
                );
              })
            )}
          </>
        )}
      </div>
    </div>
  );
}
