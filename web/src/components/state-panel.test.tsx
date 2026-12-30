/** 四类状态模板契约（UX-04，2026-11-02；审计 §4.4「状态必须带下一步」）。
 *
 * 覆盖四件：
 * - 空态：说清这是什么＋一个动作位，**不画假统计/假数字**（无百分比、无计数块）；
 * - 加载态：骨架保留结构，**不伪造进度百分比**，`aria-busy` 可读屏；
 * - 失败态：人话原因＋重试动作，技术详情**默认折叠**（`<details>` 不带 open）；
 * - 完成态：产物位可见＋一个下一步动作。
 */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { Inbox } from "lucide-react";

import {
  FailureDetail,
  FailureState,
  LoadingState,
  SuccessState,
  StateEmpty,
} from "./state-panel";

describe("StateEmpty（空态）", () => {
  it("说清这是什么＋给一个动作位", () => {
    render(
      <StateEmpty
        icon={Inbox}
        title="当前没有生成任务"
        description="回到工作台开始一次创作。"
        action={<button type="button">回到工作台</button>}
        testId="state-empty"
      />,
    );
    const node = screen.getByTestId("state-empty");
    expect(node.textContent).toContain("当前没有生成任务");
    expect(node.textContent).toContain("回到工作台");
  });

  it("不画假统计：空态里没有任何百分比或计数块", () => {
    render(
      <StateEmpty
        icon={Inbox}
        title="当前没有生成任务"
        action={<button type="button">回到工作台</button>}
        testId="state-empty"
      />,
    );
    const node = screen.getByTestId("state-empty");
    expect(node.textContent).not.toMatch(/\d+%/);
    expect(node.textContent).not.toMatch(/\d/);
  });
});

describe("LoadingState（加载态）", () => {
  it("保留结构（骨架行）且可读屏播报", () => {
    render(<LoadingState label="正在读取任务" rows={3} testId="state-loading" />);
    const node = screen.getByTestId("state-loading");
    expect(node).toHaveAttribute("aria-busy", "true");
    expect(node.querySelectorAll("[data-testid='state-loading-row']")).toHaveLength(3);
    expect(screen.getByText("正在读取任务")).toBeInTheDocument();
  });

  it("不伪造进度百分比：文本没有，非文本进度语义也不许有", () => {
    render(<LoadingState label="正在读取任务" rows={2} testId="state-loading" />);
    const loading = screen.getByTestId("state-loading");
    expect(loading.textContent).not.toMatch(/\d+%/);
    // H12：没有真实进度时，连“非文本进度条”也不许画——元素/角色/ARIA 值三路都断。
    expect(loading.querySelector("progress")).toBeNull();
    expect(loading.querySelector('[role="progressbar"]')).toBeNull();
    expect(
      loading.querySelector("[aria-valuenow], [aria-valuemax], [aria-valuetext]"),
    ).toBeNull();
  });
});

describe("FailureState（失败态）", () => {
  it("人话原因＋重试动作可点", () => {
    const onRetry = vi.fn();
    render(
      <FailureState
        message="读取任务失败，请重试。"
        retryLabel="重试"
        onRetry={onRetry}
        testId="state-failure"
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain("读取任务失败");
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("技术详情默认折叠；给了详情才出现折叠入口", () => {
    const { rerender } = render(
      <FailureState message="读取失败" retryLabel="重试" onRetry={() => {}} testId="state-failure" />,
    );
    expect(screen.queryByTestId("state-failure-detail")).toBeNull();
    rerender(
      <FailureState
        message="读取失败"
        detail="HTTP 500 INTERNAL_ERROR"
        retryLabel="重试"
        onRetry={() => {}}
        testId="state-failure"
      />,
    );
    const details = screen.getByTestId("state-failure-detail");
    expect(details).not.toHaveAttribute("open");
    expect(details.textContent).toContain("HTTP 500 INTERNAL_ERROR");
  });
});

describe("FailureDetail（技术详情折叠，UX-06 复用件）", () => {
  it("默认折叠（不带 open），摘要「查看详情」，原文在 details 内", () => {
    render(<FailureDetail detail="STARDUST_DATA_DIR=C:\\data" testId="fd" />);
    const details = screen.getByTestId("fd");
    expect(details.tagName).toBe("DETAILS");
    expect(details).not.toHaveAttribute("open");
    expect(details.textContent).toContain("查看详情");
    expect(details.textContent).toContain("STARDUST_DATA_DIR");
  });

  it("不传 detail ⇒ 不渲染任何东西（不造空折叠）", () => {
    const { container } = render(<FailureDetail detail={undefined} testId="fd" />);
    expect(container.innerHTML).toBe("");
  });
});

describe("SuccessState（完成态）", () => {
  it("产物位可见＋一个下一步动作", () => {
    const onNext = vi.fn();
    render(
      <SuccessState
        title="生成完成"
        testId="state-success"
        action={
          <button type="button" onClick={onNext}>
            回到画布
          </button>
        }
      >
        <img alt="产物预览" src="data:image/png;base64,AAAA" />
      </SuccessState>,
    );
    expect(screen.getByTestId("state-success").textContent).toContain("生成完成");
    expect(screen.getByAltText("产物预览")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "回到画布" }));
    expect(onNext).toHaveBeenCalledOnce();
  });
});
