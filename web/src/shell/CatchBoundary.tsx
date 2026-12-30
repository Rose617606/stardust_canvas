/** 错误边界：子树渲染期抛错时接住并显示兜底 UI，避免整块内容白屏。
 *
 * 对外契约（冻结）：
 * - 无错时直接返回 children，不额外包宿主元素；
 * - 出错时改渲染 `errorComponent`（缺省内置兜底），交给它 `{ error, reset }`；
 *   `reset()` 清错，让子树重新尝试；
 * - `getResetKey` 值变化即复位：渲染阶段发现"键已变、state 里还压着旧错"的那一帧
 *   按无错渲染（不把过期错误交给调用方），提交后再把旧错清掉；
 * - `onCatch` 按原值收到 `(error, errorInfo)`（componentStack 原样），边界自己不吞日志。
 */

import {
  Component,
  useState,
  type ComponentType,
  type ErrorInfo,
  type ReactNode,
} from "react";

import { Button } from "../components/ui/button";

/** 兜底 UI 的固定文案（契约值，逐字不改）。 */
const ERROR_TITLE = "Something went wrong!";
const SHOW_ERROR_LABEL = "Show Error";
const HIDE_ERROR_LABEL = "Hide Error";

/** 边界交给调用方的两样。 */
export type CatchBoundaryRenderProps = {
  readonly error: Error | null;
  readonly reset: () => void;
};

export type CatchBoundaryProps = {
  /** 复位键。变了就复位（可以是路由 key 字符串，也可以是数字时间戳）。 */
  readonly getResetKey: () => string | number;
  readonly onCatch?: (error: Error, errorInfo: ErrorInfo) => void;
  readonly errorComponent?: ComponentType<{ error: Error; reset: () => void }>;
  readonly children: ReactNode;
};

/** 边界状态由三格组成：
 * - `error`：最近一次接住的错误（复位时清空）；
 * - `resetKey`：渲染阶段见到的复位键，用来发现"键翻了"；
 * - `discardStaleError`：本次渲染发现键已翻、而 state 里还压着旧错 ⇒ 本帧按无错
 *   渲染，提交后（componentDidUpdate）再把旧错清掉。复位动作必须在渲染之后做，
 *   否则"复位即重抛"的子树会把同一帧打回兜底，调用方永远看不到复位后的那一帧。
 */
type CatchBoundaryState = {
  readonly error: Error | null;
  readonly resetKey: string | number | undefined;
  readonly discardStaleError: boolean;
};

/** 内置兜底卡：固定标题 ＋ Show/Hide 切换；详情默认收起，展开才显示 `error.message`。
 * 只解构 `error`——复位由 `getResetKey` 驱动的边界状态负责，这里不提供复位钮。 */
function DefaultErrorPanel({ error }: { readonly error: Error }) {
  const [detailsOpen, setDetailsOpen] = useState(false);

  return (
    <div className="max-w-full p-2">
      <div className="flex items-center gap-2">
        <strong className="text-base">{ERROR_TITLE}</strong>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => setDetailsOpen((open) => !open)}
        >
          {detailsOpen ? HIDE_ERROR_LABEL : SHOW_ERROR_LABEL}
        </Button>
      </div>
      <div className="h-1" />
      {detailsOpen ? (
        <div>
          <pre className="overflow-auto rounded-sm border border-destructive p-[0.3rem] text-[0.7em] text-destructive">
            {error.message ? <code>{error.message}</code> : null}
          </pre>
        </div>
      ) : null}
    </div>
  );
}

export class CatchBoundary extends Component<
  CatchBoundaryProps,
  CatchBoundaryState
> {
  constructor(props: CatchBoundaryProps) {
    super(props);
    this.state = { error: null, resetKey: undefined, discardStaleError: false };
  }

  /** 每次渲染前比对复位键：键翻了且 state 里还压着旧错 ⇒ 给本帧打上丢弃标记。 */
  static getDerivedStateFromProps(
    props: CatchBoundaryProps,
    state: CatchBoundaryState,
  ): Partial<CatchBoundaryState> {
    const resetKey = props.getResetKey();
    if (resetKey === state.resetKey) return { resetKey };
    return { resetKey, discardStaleError: state.error !== null };
  }

  /** 新接住的错误一定是抛在当前复位键下的，不是过期错误 ⇒ 同时撤掉丢弃标记。 */
  static getDerivedStateFromError(error: Error): Partial<CatchBoundaryState> {
    return { error, discardStaleError: false };
  }

  /** 复位发生在渲染之后：被丢弃的旧错在提交后清掉，下一帧起回到正常树。 */
  componentDidUpdate(): void {
    if (this.state.discardStaleError) {
      this.setState({ error: null, discardStaleError: false });
    }
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo): void {
    this.props.onCatch?.(error, errorInfo);
  }

  private readonly reset = (): void => {
    this.setState({ error: null, discardStaleError: false });
  };

  render(): ReactNode {
    const boundaryApi: CatchBoundaryRenderProps = {
      error: this.state.discardStaleError ? null : this.state.error,
      reset: this.reset,
    };
    const { error, reset } = boundaryApi;
    if (error === null) return this.props.children;

    const Fallback = this.props.errorComponent ?? DefaultErrorPanel;
    return <Fallback error={error} reset={reset} />;
  }
}
