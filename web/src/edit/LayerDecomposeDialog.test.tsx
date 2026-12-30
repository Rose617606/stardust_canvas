/** 图层拆分对话框—— 单元测（P-318 立，P-370／P-371／P-372 改，2026-10-29；E96 可编辑）。
 *
 * 钉的是**对话框这一头**：
 * - P-370：**没有第二个输入框**——拆分描述只有卡面「提示词」这一份草稿
 *   （用户填错框 ⇒ 模型收到空指令的硬证据 `116.value=""`）；
 * - E96-Ⅶ-16：这份草稿在框里**可直接改**，提交时随两格参数交回宿主同步回卡面；
 *   提示语明说"可改、会同步"（P-370 的只读预览被用户当成"无法键入"）；
 * - P-371：提示词 trim 后为空 ⇒ **提交禁用** ＋ 一句"先在本框写清图里有什么"；
 * - P-372：两格参数——长边尺寸（P-314）＋ **图层数**（默认 2，选项 2/3/4/5）；
 * - running 禁用、服务端原话上屏、取消（同 `MoveObjectDialog.test.tsx` 形制）。
 *
 * 请求体与网络归宿主（`MediaNode` 的 `submitLayerDecompose`），判据在
 * `mediaEditOps.test.ts` 与 `nodes/MediaNode.edit.test.tsx`。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import {
  LAYER_DECOMPOSE_CANCEL_TESTID,
  LAYER_DECOMPOSE_DIALOG_TESTID,
  LAYER_DECOMPOSE_ERROR_TESTID,
  LAYER_DECOMPOSE_LAYERS_TESTID,
  LAYER_DECOMPOSE_LARGEST_SIZE_TESTID,
  LAYER_DECOMPOSE_PROMPT_EMPTY_HINT_TESTID,
  LAYER_DECOMPOSE_PROMPT_NOTICE_TESTID,
  LAYER_DECOMPOSE_PROMPT_PREVIEW_TESTID,
  LAYER_DECOMPOSE_SUBMIT_TESTID,
  LayerDecomposeDialog,
} from "./LayerDecomposeDialog";

afterEach(cleanup);

const CARD_PROMPT = "把人物和背景分开";

interface RenderOverrides {
  readonly prompt?: string;
  readonly running?: boolean;
  readonly error?: string | null;
  readonly onConfirm?: (selection: { largestSize: number; layers: number; prompt: string }) => void;
  readonly onCancel?: () => void;
}

function renderDialog(overrides: RenderOverrides = {}) {
  const props = {
    prompt: overrides.prompt ?? CARD_PROMPT,
    running: overrides.running ?? false,
    error: overrides.error ?? null,
    onConfirm: overrides.onConfirm ?? vi.fn(),
    onCancel: overrides.onCancel ?? vi.fn(),
  };
  const view = render(<LayerDecomposeDialog {...props} />);
  const dialog = view.container.querySelector(`[data-testid="${LAYER_DECOMPOSE_DIALOG_TESTID}"]`);
  const submit = view.container.querySelector(
    `[data-testid="${LAYER_DECOMPOSE_SUBMIT_TESTID}"]`,
  ) as HTMLButtonElement | null;
  return { ...view, ...props, dialog, submit };
}

function byTestId(container: HTMLElement, testId: string): HTMLElement {
  const element = container.querySelector(`[data-testid="${testId}"]`);
  if (element === null) throw new Error(`缺了 ${testId}`);
  return element as HTMLElement;
}

describe("LayerDecomposeDialog：拆分描述可编辑", () => {
  it("★ 对话框里恰一个提示词输入框，初始值来自卡面草稿", () => {
    const { dialog } = renderDialog({ prompt: `  ${CARD_PROMPT}  ` });
    expect(dialog).not.toBeNull();
    const preview = byTestId(dialog as HTMLElement, LAYER_DECOMPOSE_PROMPT_PREVIEW_TESTID);
    expect(preview.tagName).toBe("TEXTAREA");
    expect((preview as HTMLTextAreaElement).value).toBe(CARD_PROMPT);
    const notice = byTestId(dialog as HTMLElement, LAYER_DECOMPOSE_PROMPT_NOTICE_TESTID);
    expect(notice.textContent).toContain("必填");
  });

  it("★ 修改提示词后提交，草稿随两格参数一起交回", () => {
    const onConfirm = vi.fn();
    const { container } = renderDialog({ onConfirm });
    fireEvent.change(byTestId(container, LAYER_DECOMPOSE_PROMPT_PREVIEW_TESTID), {
      target: { value: "把商品、文字和背景分成三层" },
    });
    fireEvent.click(byTestId(container, LAYER_DECOMPOSE_SUBMIT_TESTID));
    expect(onConfirm).toHaveBeenCalledWith({
      largestSize: 640,
      layers: 2,
      prompt: "把商品、文字和背景分成三层",
    });
  });
});

describe("LayerDecomposeDialog：E96-Ⅶ-16 能键入且说人话", () => {
  it("★ 提示词框可直接改；空框里打字后提交钮解禁并带上新值", () => {
    const onConfirm = vi.fn();
    const { container, submit } = renderDialog({ prompt: "", onConfirm });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    const editor = byTestId(container, LAYER_DECOMPOSE_PROMPT_PREVIEW_TESTID) as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: "把人物和背景分成两层" } });
    expect(editor.value).toBe("把人物和背景分成两层");
    expect((submit as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(submit as HTMLElement);
    expect(onConfirm).toHaveBeenCalledWith({
      largestSize: 640,
      layers: 2,
      prompt: "把人物和背景分成两层",
    });
  });

  it("★ 提示词提示语明说「可直接在这里改、提交时同步回卡面」", () => {
    const { container } = renderDialog();
    const notice = byTestId(container, LAYER_DECOMPOSE_PROMPT_NOTICE_TESTID);
    expect(notice.textContent).toContain("可直接在这里");
    expect(notice.textContent).toContain("同步");
  });

  it("★ 尺寸参数叫「长边尺寸」，旧词「最长边」不再出现", () => {
    const { dialog } = renderDialog();
    const text = dialog?.textContent ?? "";
    expect(text).toContain("长边尺寸");
    expect(text).not.toContain("最长边");
  });

  it("★ 尺寸参数带一句人话解释：较长那条边的像素、短边按原图比例", () => {
    const { dialog } = renderDialog();
    const text = dialog?.textContent ?? "";
    expect(text).toContain("较长那条边的像素");
    expect(text).toContain("短边按原图比例");
  });
});

describe("LayerDecomposeDialog：P-371 提示词必填", () => {
  it("★ 提示词为空 ⇒ 提交禁用 ＋ 指路「先在本框写清图里有什么」（点了也不发）", () => {
    const onConfirm = vi.fn();
    const { container, submit } = renderDialog({ prompt: "", onConfirm });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    const hint = byTestId(container, LAYER_DECOMPOSE_PROMPT_EMPTY_HINT_TESTID);
    expect(hint.textContent).toContain("本框");
    expect(hint.textContent).toContain("写清图里有什么");
    fireEvent.click(submit as HTMLElement);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("★ 纯空白也按空处理（trim 口径与请求体那一层同源）", () => {
    const onConfirm = vi.fn();
    const { submit } = renderDialog({ prompt: "   \n  ", onConfirm });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(submit as HTMLElement);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("★ 提示词非空 ⇒ 空提示那条**不出现**（别在能提交时挂一句吓人话）", () => {
    const { dialog } = renderDialog({ prompt: CARD_PROMPT });
    expect(
      dialog?.querySelector(`[data-testid="${LAYER_DECOMPOSE_PROMPT_EMPTY_HINT_TESTID}"]`),
    ).toBeNull();
  });
});

describe("LayerDecomposeDialog：P-372 两格参数", () => {
  it("★ 默认：长边尺寸 640、图层数 2；选项 2/3/4/5", () => {
    const { container } = renderDialog();
    const largestSize = byTestId(container, LAYER_DECOMPOSE_LARGEST_SIZE_TESTID) as HTMLSelectElement;
    const layers = byTestId(container, LAYER_DECOMPOSE_LAYERS_TESTID) as HTMLSelectElement;
    expect(largestSize.value).toBe("640");
    expect(Array.from(largestSize.options).map((option) => option.value)).toEqual([
      "640",
      "1024",
      "1360",
    ]);
    expect(layers.value).toBe("2");
    expect(Array.from(layers.options).map((option) => option.value)).toEqual([
      "2",
      "3",
      "4",
      "5",
    ]);
  });

  it("★ 换两格后提交 ⇒ onConfirm 收到所选的两格（不再有对话框输入的提示词那一格）", () => {
    const onConfirm = vi.fn();
    const { container } = renderDialog({ onConfirm });
    fireEvent.change(byTestId(container, LAYER_DECOMPOSE_LARGEST_SIZE_TESTID), {
      target: { value: "1024" },
    });
    fireEvent.change(byTestId(container, LAYER_DECOMPOSE_LAYERS_TESTID), {
      target: { value: "3" },
    });
    fireEvent.click(byTestId(container, LAYER_DECOMPOSE_SUBMIT_TESTID));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith({ largestSize: 1024, layers: 3, prompt: CARD_PROMPT });
  });

  it("★ 层数提示：越多越慢越吃显存，官方建议从 3 层起", () => {
    const { dialog } = renderDialog();
    const text = dialog?.textContent ?? "";
    expect(text).toContain("越慢");
    expect(text).toContain("显存");
    expect(text).toContain("从 3 层起");
  });

  it("★ P-314 固有那条照旧明说（补画是模型重新想象出来的，不是渲染坏了）", () => {
    const { dialog } = renderDialog();
    const text = dialog?.textContent ?? "";
    expect(text).toContain("重新");
    expect(text).toContain("补画");
    expect(text).toContain("不是渲染坏");
  });
});

describe("LayerDecomposeDialog：状态面", () => {
  it("★ running ⇒ 两格与提交都禁用（换档不丢，取消仍可用）", () => {
    const { container, submit } = renderDialog({ running: true });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    expect(
      (byTestId(container, LAYER_DECOMPOSE_LAYERS_TESTID) as HTMLSelectElement).disabled,
    ).toBe(true);
    expect(
      (byTestId(container, LAYER_DECOMPOSE_LARGEST_SIZE_TESTID) as HTMLSelectElement).disabled,
    ).toBe(true);
    expect(
      (byTestId(container, LAYER_DECOMPOSE_CANCEL_TESTID) as HTMLButtonElement).disabled,
    ).toBe(false);
  });

  it("★ 服务端失败原话上屏（role=alert）", () => {
    renderDialog({ error: "后端那句原话" });
    const alert = document.querySelector(`[data-testid="${LAYER_DECOMPOSE_ERROR_TESTID}"]`);
    expect(alert).not.toBeNull();
    expect(alert?.getAttribute("role")).toBe("alert");
    expect(alert?.textContent).toContain("后端那句原话");
  });

  it("★ 取消 ⇒ onCancel（不发确认）", () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    const { container } = renderDialog({ onConfirm, onCancel });
    fireEvent.click(byTestId(container, LAYER_DECOMPOSE_CANCEL_TESTID));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});

// ══════════════════════════════════════════════════════════════════════
// e1 四刀补测（2026-10-29）：P-370 从「没有 textarea」升级为「数据源唯一」。
//
// 14 的变体 B——对话框里塞一枚可见 `<input type="text">` ＋ 本地 state——能让旧的
// 127 条全绿：那些用例只查"没有 textarea/旧 testid"，查不出"又多了一个可写提示词的
// 控件"、也查不出"预览不再跟着卡面数据走"。下面两条把这两格都钉死。
// ══════════════════════════════════════════════════════════════════════

describe("LayerDecomposeDialog：P-370 数据源唯一（e1 补测）", () => {
  it("★ 恰一个可写提示词框＋两颗参数下拉，不再混有第二份提示词控件", () => {
    const { dialog } = renderDialog({ prompt: "B：卡面这句" });
    expect(dialog).not.toBeNull();
    expect(dialog?.querySelectorAll("textarea")).toHaveLength(1);
    expect(dialog?.querySelectorAll("input")).toHaveLength(0);
    expect(dialog?.querySelectorAll("select")).toHaveLength(2);
    expect(dialog?.querySelectorAll("[contenteditable='true']")).toHaveLength(0);
  });

  it("★ 未编辑时重渲 prompt A→B ⇒ 输入框跟着变 B（卡面草稿仍是唯一来源）", () => {
    const onConfirm = vi.fn();
    const view = render(
      <LayerDecomposeDialog
        prompt="A：先抠人物"
        running={false}
        error={null}
        onConfirm={onConfirm}
        onCancel={vi.fn()}
      />,
    );
    const preview = (): HTMLTextAreaElement =>
      byTestId(view.container, LAYER_DECOMPOSE_PROMPT_PREVIEW_TESTID) as HTMLTextAreaElement;
    expect(preview().value).toBe("A：先抠人物");

    view.rerender(
      <LayerDecomposeDialog
        prompt="B：换成海边背景"
        running={false}
        error={null}
        onConfirm={onConfirm}
        onCancel={vi.fn()}
      />,
    );
    expect(preview().value).toBe("B：换成海边背景");
  });
});
