/** 四类状态模板（UX-04；第 4.4 节「状态必须带下一步」）。
 *
 * 四件：
 * - `StateEmpty`：空态——说清这是什么＋一个动作位（复用既有 `EmptyState`，不重造）；
 * - `LoadingState`：加载态——骨架保留结构，**无真实进度就不做假百分比**；
 * - `FailureState`：失败态——人话原因＋重试，技术详情折叠进「详情」；
 * - `SuccessState`：完成态——产物位可见＋一个下一步动作。
 *
 * Why 统一在这一个文件：「跨页一致的动作与状态层级」；四件各带
 * `data-testid` 由调用方命名，测试按语义断言而不是按页面寻址。
 */

import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { EmptyState } from "./empty-state";

/** 空态：直接复用既有 `EmptyState`（图标＋标题＋说明＋动作位）。 */
export interface StateEmptyProps {
  readonly icon: LucideIcon;
  readonly title: string;
  readonly description?: string;
  readonly action?: ReactNode;
  readonly className?: string;
  readonly testId?: string;
}

export function StateEmpty(props: StateEmptyProps) {
  return <EmptyState {...props} />;
}

/** 加载态：骨架行。Why 不给百分比：没有真实进度时任何百分比都是编的
 *（第 4.4 节「加载：保留结构，使用骨架或明确进度，避免布局跳动」）。 */
export interface LoadingStateProps {
  readonly label: string;
  readonly rows?: number;
  readonly testId?: string;
}

const LOADING_SKELETON_DEFAULT_ROWS = 3;
/** 骨架行高度 token（与成片台既有加载态同值，避免两套节奏）。 */
const LOADING_ROW_CLASS = "block h-9 animate-pulse rounded-sm bg-muted motion-reduce:animate-none";

export function LoadingState({ label, rows = LOADING_SKELETON_DEFAULT_ROWS, testId }: LoadingStateProps) {
  return (
    <div className="flex flex-col gap-2" data-testid={testId} aria-busy="true">
      {Array.from({ length: rows }, (_, index) => (
        <span key={index} className={LOADING_ROW_CLASS} data-testid="state-loading-row" />
      ))}
      <span className="sr-only">{label}</span>
    </div>
  );
}

/** 失败态：人话原因＋重试；技术详情默认折叠（「技术细节放查看详情」）。 */
export interface FailureStateProps {
  readonly message: string;
  /** 技术详情（错误码/原始报文）；不给就不渲染折叠入口。 */
  readonly detail?: string;
  readonly retryLabel: string;
  readonly onRetry: () => void;
  readonly testId?: string;
}

const FAILURE_DETAIL_SUMMARY = "查看详情";

/** 技术详情折叠（UX-06 起导出复用）：默认收起（`<details>` 不带 open），
 *  `detail` 为空就不渲染（不造空折叠）。失败卡、模型包卡、媒体卡共用同一形态。 */
export interface FailureDetailProps {
  readonly detail: string | undefined;
  readonly testId?: string;
  /** 折叠内文本节点的 testid（调用方按语义断言"码在折叠里"）。 */
  readonly bodyTestId?: string;
}

export function FailureDetail({ detail, testId, bodyTestId }: FailureDetailProps) {
  if (detail === undefined) return null;
  return (
    <details data-testid={testId} className="w-full">
      <summary className="cursor-pointer select-none text-[11px] text-muted-foreground">
        {FAILURE_DETAIL_SUMMARY}
      </summary>
      <pre
        data-testid={bodyTestId}
        className="mt-1 whitespace-pre-wrap break-all text-[10px] text-muted-foreground"
      >
        {detail}
      </pre>
    </details>
  );
}

export function FailureState({
  message,
  detail,
  retryLabel,
  onRetry,
  testId,
}: FailureStateProps) {
  return (
    <div
      role="alert"
      data-testid={testId}
      className="flex flex-wrap items-center gap-2 rounded-lg border border-destructive/40 bg-destructive/5 px-3 py-2"
    >
      <span className="min-w-0 flex-1 text-[11px] leading-[1.5] text-destructive">{message}</span>
      <button
        type="button"
        onClick={onRetry}
        className="rounded-sm border border-border bg-transparent px-2 py-1 text-[11px] text-foreground hover:bg-secondary"
      >
        {retryLabel}
      </button>
      <FailureDetail
        detail={detail}
        testId={testId === undefined ? undefined : `${testId}-detail`}
      />
    </div>
  );
}

/** 完成态：产物位（children）＋下一步动作。 */
export interface SuccessStateProps {
  readonly title: string;
  readonly children?: ReactNode;
  readonly action?: ReactNode;
  readonly testId?: string;
}

export function SuccessState({ title, children, action, testId }: SuccessStateProps) {
  return (
    <div
      data-testid={testId}
      className="flex flex-col gap-2 rounded-lg border border-border bg-card px-3 py-3"
    >
      <span className="text-[12px] font-medium text-foreground">{title}</span>
      {children}
      {action}
    </div>
  );
}
