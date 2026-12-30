/** 错误边界 —— 行为契约。
 *
 * 钉的是什么：语义面就这么几条，逐条钉——
 * ① 无错时**原样透传**子节点；② 子树抛错 ⇒ 出兜底 UI，**不白屏**；
 * ③ 兜底默认**收起**详情，toggle 展开 `error.message`；
 * ④ `getResetKey` 变化 ⇒ **自动复位**；
 * ⑤ `onCatch` 收到 error。
 *
 * ★ 没有的也不钉：没有 `data-testid`、没有 `aria-*`、没有 `role`、
 *   没有「重试／复位」钮（兜底组件只解构 `error`，`reset` 收了不用）。
 */

import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppShell, reportShellError } from "./AppShell";
import { CatchBoundary } from "./CatchBoundary";
import { pageHash } from "./useHashRoute";

/** 渲染期抛错的子树（React 错误边界只吃**渲染期**错误，这是唯一合法触发面）。
 *
 * Why 写返回类型 `ReactNode` 而不是让 TS 推 `never`：推成 `never` 的话
 * `'ThrowingChild' cannot be used as a JSX component`（TS2786）——React 19 的
 * JSX 组件返回类型不收 `never`。函数体恒 throw，所以显式声明也不会"少一条 return"。
 */
function ThrowingChild({ message }: { readonly message: string }): ReactNode {
  throw new Error(message);
}

/** 抛**指定对象**的子树：用来钉 `onCatch` 收到的是那个 error 本体（不是复制）。 */
function ThrowingExact({ error }: { readonly error: Error }): ReactNode {
  throw error;
}

function renderBoundary(options: {
  readonly resetKey?: string;
  readonly onCatch?: (error: Error) => void;
  readonly child?: React.ReactNode;
}) {
  return render(
    <CatchBoundary
      getResetKey={() => options.resetKey ?? "k"}
      onCatch={options.onCatch}
    >
      {options.child ?? <p>子树内容</p>}
    </CatchBoundary>,
  );
}

describe("CatchBoundary", () => {
  let consoleError: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    // React 19 在边界接住错误后仍会往 console.error 打一条"The above error occurred…"。
    // 那是 React 的日志、不是被测行为——按惯例在这里按住，免得把断言输出淹掉。
    consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    consoleError.mockRestore();
  });

  it("无错 ⇒ 原样透传子节点，不出兜底 UI", () => {
    renderBoundary({});
    expect(screen.getByText("子树内容")).toBeInTheDocument();
    expect(screen.queryByText("Something went wrong!")).toBeNull();
  });

  it("★ 子树抛错 ⇒ 兜底 UI 出现（不白屏），抛错子树的内容不再在屏上", () => {
    renderBoundary({ child: <ThrowingChild message="爆了" /> });
    expect(screen.getByText("Something went wrong!")).toBeInTheDocument();
    expect(screen.queryByText("子树内容")).toBeNull();
  });

  it("兜底默认**收起**错误详情；toggle 一下展开 `error.message`，再 toggle 收起", () => {
    renderBoundary({ child: <ThrowingChild message="爆了" /> });

    // 初态收起，按钮写着 "Show Error"。
    expect(screen.queryByText("爆了")).toBeNull();
    const toggle = screen.getByRole("button", { name: "Show Error" });

    fireEvent.click(toggle);
    expect(screen.getByText("爆了")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide Error" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Hide Error" }));
    expect(screen.queryByText("爆了")).toBeNull();
  });

  // ★ 订正（2026-10-14，措辞降级、用例保留）：本题原标 ~~「`getResetKey` 变化 ⇒ 自动复位」~~
  // ——**它没有牙**，别这么读。变异实证（本包 2026-10-14 亲跑：把 `CatchBoundary` 的
  // `componentDidUpdate` 里那句 `this.reset()` 停用后重跑本件）：本题**仍绿**，红的是**两条**
  // ——第 5 条「渲染不再抛错 + resetKey 一变 ⇒ 真的复位回子节点」与末尾 AppShell 组那条
  // 「崩了之后切页 ⇒ 自动复位」。机理＝**终点同色**：复位成功时子树又抛一次、复位没发生时旧错
  // 还挂着，两种情形屏上**都只剩兜底**，本题的断言分不开这两者。⇒ 本题实际验的是「换键那一
  // 下子树仍抛 ⇒ 兜底仍在」，咬的是"换键把树打崩／白屏"那一类退化；**复位那条链由上面那两条
  // 一起兜住**（不是本题）。
  it("★ 换键瞬间子树仍抛 ⇒ 兜底仍在（不白屏）", () => {
    const view = render(
      <CatchBoundary getResetKey={() => "route-a"}>
        <ThrowingChild message="爆了" />
      </CatchBoundary>,
    );
    expect(screen.getByText("Something went wrong!")).toBeInTheDocument();

    view.rerender(
      <CatchBoundary getResetKey={() => "route-b"}>
        <ThrowingChild message="爆了" />
      </CatchBoundary>,
    );
    // ~~复位后子树会再抛一次 ⇒ 又落到兜底上；关键是它**不是**卡在旧错误上不重试。~~
    // ★ 上面那句把终点说成"能区分"了，其实不能——"复位成功"与"复位没发生"在这里**同色**
    // （见本题头上那条订正注）；**复位那条链由第 5 条与 AppShell 组那条一起兜住**，
    // 本条只钉"兜底仍在"。
    expect(screen.getByText("Something went wrong!")).toBeInTheDocument();
  });

  it("渲染不再抛错 + resetKey 一变 ⇒ 真的复位回子节点（复位不是摆设）", () => {
    const view = render(
      <CatchBoundary getResetKey={() => "route-a"}>
        <ThrowingChild message="爆了" />
      </CatchBoundary>,
    );
    expect(screen.getByText("Something went wrong!")).toBeInTheDocument();

    view.rerender(
      <CatchBoundary getResetKey={() => "route-b"}>
        <p>子树内容</p>
      </CatchBoundary>,
    );
    expect(screen.queryByText("Something went wrong!")).toBeNull();
    expect(screen.getByText("子树内容")).toBeInTheDocument();
  });

  it("复位帧契约：换键 + 子树转正常 ⇒ 兜底不再渲染，终态回子节点、onCatch 不重打", () => {
    const fallbackRenders: string[] = [];
    const onCatch = vi.fn();
    function CountingFallback({ error }: { error: Error; reset: () => void }): ReactNode {
      fallbackRenders.push(error.message);
      return <p>计数兜底</p>;
    }

    const view = render(
      <CatchBoundary getResetKey={() => "route-a"} onCatch={onCatch} errorComponent={CountingFallback}>
        <ThrowingChild message="爆了" />
      </CatchBoundary>,
    );
    expect(screen.getByText("计数兜底")).toBeInTheDocument();
    const fallbackRenderCount = fallbackRenders.length; // N0
    expect(fallbackRenderCount).toBeGreaterThan(0);

    view.rerender(
      <CatchBoundary getResetKey={() => "route-b"} onCatch={onCatch} errorComponent={CountingFallback}>
        <p>子树内容</p>
      </CatchBoundary>,
    );
    // ① 复位那一帧不把旧错交给调用方 ⇒ errorComponent 一次都不再渲染
    expect(fallbackRenders).toHaveLength(fallbackRenderCount);
    // ② 终态回子节点、无兜底
    expect(screen.queryByText("计数兜底")).toBeNull();
    expect(screen.getByText("子树内容")).toBeInTheDocument();
    // ③ onCatch 次数不变（初始那一次）
    expect(onCatch).toHaveBeenCalledTimes(1);
  });

  it("兜底 reset：仍抛 ⇒ 兜底仍在（不白屏）；转正常后按 reset ⇒ 回子节点", () => {
    let shouldThrow = true;
    function SwitchChild(): ReactNode {
      if (shouldThrow) throw new Error("爆了");
      return <p>子树内容</p>;
    }
    function ResetFallback({ reset }: { error: Error; reset: () => void }): ReactNode {
      return (
        <button type="button" onClick={reset}>
          复位
        </button>
      );
    }

    render(
      <CatchBoundary getResetKey={() => "k"} errorComponent={ResetFallback}>
        <SwitchChild />
      </CatchBoundary>,
    );
    const resetButton = (): HTMLElement => screen.getByRole("button", { name: "复位" });
    expect(resetButton()).toBeInTheDocument();

    // ① 仍抛时点 reset：子树重新抛 ⇒ 兜底仍在，不是白屏
    fireEvent.click(resetButton());
    expect(resetButton()).toBeInTheDocument();

    // ② 开关转正常后点 reset ⇒ 真的复位回子节点
    shouldThrow = false;
    fireEvent.click(resetButton());
    expect(screen.queryByRole("button", { name: "复位" })).toBeNull();
    expect(screen.getByText("子树内容")).toBeInTheDocument();
  });

  it("`onCatch` 收到抛出的那个 error", () => {
    const onCatch = vi.fn();
    renderBoundary({ onCatch, child: <ThrowingChild message="爆了" /> });
    expect(onCatch).toHaveBeenCalledTimes(1);
    expect((onCatch.mock.calls[0][0] as Error).message).toBe("爆了");
  });

  it("`onCatch` 收到的是抛出的那个对象本体（toBe），componentStack 是串", () => {
    const error = new Error("身份");
    const onCatch = vi.fn();
    render(
      <CatchBoundary getResetKey={() => "k"} onCatch={onCatch}>
        <ThrowingExact error={error} />
      </CatchBoundary>,
    );
    expect(onCatch).toHaveBeenCalledTimes(1);
    const calls = onCatch.mock.calls;
    expect(calls[0][0]).toBe(error);
    expect(typeof calls[0][1].componentStack).toBe("string");
  });
});

describe("CatchBoundary 挂在外壳上（AppShell）", () => {
  let consoleError: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    window.location.hash = pageHash("workspace");
  });

  afterEach(() => {
    consoleError.mockRestore();
    window.location.hash = "";
  });

  it("★ 某页崩了 ⇒ 内容区出兜底（不白屏），侧边栏还在（还能点别页）", () => {
    render(<AppShell workspace={<ThrowingChild message="画布爆了" />} />);
    expect(screen.getByText("Something went wrong!")).toBeInTheDocument();
    // 兜底落在既有的内容区里 —— 没有把 `shell-content` 这个既有契约顶掉。
    expect(screen.getByTestId("shell-content")).toBeInTheDocument();
    expect(screen.getByTestId("shell-sidebar")).toBeInTheDocument();
    // 页壳被兜底替换（崩的是它）。
    expect(document.querySelector('[data-shell-page="workspace"]')).toBeNull();
  });

  it("★ 崩了之后切页 ⇒ 自动复位（复位靠 hash 导航）", () => {
    render(<AppShell workspace={<ThrowingChild message="画布爆了" />} />);
    expect(screen.getByText("Something went wrong!")).toBeInTheDocument();

    // 切到"资产"页（P-303 v3 改名，原「素材库」）——点侧边栏那颗钮
    //（navigate 的语义是当场落定，不等 hashchange）。
    const assetsNav = screen
      .getAllByTestId("shell-nav-item")
      .find((item) => item.textContent?.includes("资产"));
    expect(assetsNav).toBeTruthy();
    fireEvent.click(assetsNav as HTMLElement);

    expect(screen.queryByText("Something went wrong!")).toBeNull();
    expect(document.querySelector('[data-shell-page="assets"]')).toBeTruthy();
  });

  // ★ 我方加严（2026-10-15）：两处挂载都没接 onCatch ⇒ 接住的错不落任何记录。
  // 本件按工程底线第 7 条接上 `reportShellError`。
  it("★ 边界接住的错会落一条可查记录（我方加严：接住即落记录）", () => {
    render(<AppShell workspace={<ThrowingChild message="画布爆了" />} />);

    const calls = consoleError.mock.calls as unknown[][];
    const records = calls.filter((call) =>
      String(call[0]).includes("[shell] 错误边界接住了一个渲染错误"),
    );
    expect(records).toHaveLength(1);
    // 记录三件：一条人话消息 + 原错误对象 + componentStack（留证的那一半）。
    expect((records[0][1] as Error).message).toBe("画布爆了");
    expect(typeof records[0][2]).toBe("string");
  });
});

describe("reportShellError（我方加严的那条记录）", () => {
  it("一行 console.error：消息 + 原错误 + componentStack（三格都在，别只打一句人话）", () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    const error = new Error("爆了");

    reportShellError(error, { componentStack: "\n    at ThrowingChild" });

    expect(consoleError).toHaveBeenCalledTimes(1);
    expect(consoleError.mock.calls[0][0]).toContain("[shell] 错误边界接住了一个渲染错误");
    expect(consoleError.mock.calls[0][1]).toBe(error);
    expect(consoleError.mock.calls[0][2]).toBe("\n    at ThrowingChild");
    consoleError.mockRestore();
  });
});
