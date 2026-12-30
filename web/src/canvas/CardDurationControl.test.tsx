/** 卡上的「时长」控件 —— 单元测（2026-10-11 链A·包A9，体验 #3）。
 *
 * 钉的是**控件这一头**：哪张卡上画出来、拖/敲之后往 `updateNodeData` 送什么。
 * "这张卡算不算时长卡、值怎么归一"的判据在 `cardDuration.test.ts`（那边另有 20 格）；
 * 值进执行口之后的链路在 `cardDuration.ts` 模块头（逐跳坐标）。
 *
 * 期望值来源＝`ParamDurationSlider`（打包产物中按组件名可搜，转述）的
 * 行为面：容器/四颗子件的埋点名、min/max 两端标签、数字输入框（`step=1`、尾部 `s`）、
 * 拖拽中只预览、松手才提交、输入框里的字是**草稿**、失焦才提交。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { CardDurationControl } from "./CardDurationControl";
import { NodeDataWriteProvider, type UpdateNodeDataFn } from "./nodeDataWrite";
// 拖滑杆的夹具（jsdom 欠的两样：真尺寸的框 ＋ 指针捕获）——见件头那三条 Why。
import { dragSliderToMax } from "./sliderDragTestkit";

afterEach(cleanup);

const CONTROL_SELECTOR = '[data-action-ui-id="canvas.params.duration-control"]';
const INPUT_SELECTOR = '[data-action-ui-id="canvas.params.duration-input"]';
const SLIDER_THUMB_SELECTOR = '[data-action-ui-id="canvas.params.duration-slider"]';

/** 视频任务卡（`model_id` ＝ 工作流 id）。 */
function videoCard(data: Record<string, unknown> = {}) {
  return { id: "n1", type: "video", data: { model_id: "h3_t2v", ...data } };
}

function renderControl(
  node: { id: string; type?: string | null; data?: Record<string, unknown> | null },
  updateNodeData: UpdateNodeDataFn | null = vi.fn(() => true),
) {
  render(
    <NodeDataWriteProvider value={updateNodeData}>
      <CardDurationControl node={node} />
    </NodeDataWriteProvider>,
  );
  return updateNodeData;
}

function readInput(): HTMLInputElement {
  const input = document.querySelector(INPUT_SELECTOR);
  if (input === null) throw new Error("数字输入框没画出来");
  return input as HTMLInputElement;
}

describe("画不画这一格", () => {
  it("h3_t2v 的视频任务卡 ⇒ 画（标签「时长」＋两端标签＋滑杆＋数字框）", () => {
    renderControl(videoCard());
    expect(document.querySelector(CONTROL_SELECTOR)).not.toBeNull();
    expect(screen.getByText("时长")).toBeTruthy();
    expect(screen.getByText("4s")).toBeTruthy();
    expect(screen.getByText("15s")).toBeTruthy();
    expect(document.querySelector(SLIDER_THUMB_SELECTOR)).not.toBeNull();
    expect(readInput().value).toBe("5");
  });

  it("★ 数字框与滑杆都显式选了 `box-border`（真机抓过的溢出，见下）", () => {
    // 本仓刻意不引 Tailwind preflight（`theme.css:9-13`）⇒ 全局没有
    // `box-sizing: border-box`，`<input>` 是 content-box：`w-full` 会变成
    // 父宽 ＋ 内边距 ＋ 边框（真机读数 94px vs 父 64px），数字框**冲出卡片右边缘**
    // （卡片右 1118 ／ 数字框右 1151，2026-10-11 真机实测）。
    // ⚠️ **jsdom 没有排版，这条量不出宽度**——它只钉"这一格选了 border-box"这个决定；
    // 真正的证据是真机截图（报告栏 4）。删掉 `box-border` 这条会红，溢出会回来。
    renderControl(videoCard());
    expect(readInput().className).toContain("box-border");
    expect(document.querySelector(SLIDER_THUMB_SELECTOR)?.closest("[data-slot=slider]")?.className).toContain(
      "box-border",
    );
  });

  it("卡上已经写过 8 ⇒ 数字框显示 8（不是我方缺省）", () => {
    renderControl(videoCard({ params: { duration: "8" } }));
    expect(readInput().value).toBe("8");
  });

  it("★ 初始卡只有旧键 ⇒ 显示旧值；改后 patch 只有 `duration`（旧键一并清掉）", () => {
    const update = renderControl(videoCard({ params: { "140:133.value": "8" } }));
    expect(readInput().value).toBe("8");
    fireEvent.keyDown(document.querySelector(SLIDER_THUMB_SELECTOR) as Element, {
      key: "ArrowRight",
    });
    // 8 的下一档是 9；落盘只剩 manifest 名，旧键不许留在 patch 里。
    expect(update).toHaveBeenCalledWith("n1", { params: { duration: "9" } });
  });

  it("不是时长卡的（图片卡 / 别的工作流 / 产品卡）⇒ 整块不画", () => {
    const cases = [
      { id: "n1", type: "image", data: { model_id: "h3_t2v" } },
      { id: "n1", type: "video", data: { model_id: "other_flow" } },
      { id: "n1", type: "video", data: { path: "a.mp4" } },
    ];
    for (const node of cases) {
      const { container } = render(
        <NodeDataWriteProvider value={vi.fn(() => true)}>
          <CardDurationControl node={node} />
        </NodeDataWriteProvider>,
      );
      expect(container.querySelector(CONTROL_SELECTOR)).toBeNull();
      cleanup();
    }
  });

  it("没接写入口（provider 缺席）⇒ 整块不画（点了也存不了，画出来是骗人）", () => {
    const { container } = render(<CardDurationControl node={videoCard()} />);
    expect(container.querySelector(CONTROL_SELECTOR)).toBeNull();
  });
});

describe("改了之后写什么", () => {
  it("滑杆上按一次方向键 ⇒ 提交下一档（manifest 名那一格，值是字符串）", () => {
    const update = renderControl(videoCard());
    fireEvent.keyDown(document.querySelector(SLIDER_THUMB_SELECTOR) as Element, {
      key: "ArrowRight",
    });
    expect(update).toHaveBeenCalledWith("n1", { params: { duration: "6" } });
  });

  it("★ 拖**拇指**到最右端 ⇒ 松手提交一次 15（拖拽路不许静默）", () => {
    const update = renderControl(videoCard());
    dragSliderToMax(document.querySelector(SLIDER_THUMB_SELECTOR) as Element);
    expect(update).toHaveBeenCalledWith("n1", { params: { duration: "15" } });
  });

  it("★ 拖**轨道**（在轨道上按下再拖）⇒ 同样提交一次 15", () => {
    const update = renderControl(videoCard());
    dragSliderToMax(document.querySelector("[data-slot=slider-track]") as Element);
    expect(update).toHaveBeenCalledWith("n1", { params: { duration: "15" } });
  });

  it("拖拽那一路**只提交一次**（松手一次＝一次落盘，不是每帧都写）", () => {
    const update = renderControl(videoCard());
    dragSliderToMax(document.querySelector(SLIDER_THUMB_SELECTOR) as Element);
    expect((update as ReturnType<typeof vi.fn>).mock.calls.length).toBe(1);
  });

  it("提交是**合并**：卡上原有的别的参数一个不丢", () => {
    const update = renderControl(
      videoCard({ params: { "140:131.prompt": "留着我", duration: "5" } }),
    );
    fireEvent.keyDown(document.querySelector(SLIDER_THUMB_SELECTOR) as Element, {
      key: "ArrowRight",
    });
    expect(update).toHaveBeenCalledWith("n1", {
      params: { "140:131.prompt": "留着我", duration: "6" },
    });
  });

  it("数字框里敲一个合法档位 ⇒ 当场提交", () => {
    const update = renderControl(videoCard());
    fireEvent.change(readInput(), { target: { value: "12" } });
    expect(update).toHaveBeenCalledWith("n1", { params: { duration: "12" } });
  });

  it("数字框里敲了超界的数、失焦 ⇒ 夹到最近的一档（不许把 99 送出去）", () => {
    const update = renderControl(videoCard());
    fireEvent.change(readInput(), { target: { value: "99" } });
    expect(update).not.toHaveBeenCalled();
    // ⚠️ `focusOut` 不是 `blur`：React 17+ 的 `onBlur` 委托给**冒泡的** `focusout`
    // （先例＝`tags/TagManagerPanel.test.tsx:250` 那段实打实红过一次的注释）。
    fireEvent.focusOut(readInput());
    expect(update).toHaveBeenCalledWith("n1", { params: { duration: "15" } });
  });

  it("数字框里敲了中间值、回车 ⇒ 提交最近的一档（7.4 → 7）", () => {
    const update = renderControl(videoCard());
    const input = readInput();
    fireEvent.change(input, { target: { value: "7.4" } });
    // 回车那一格是 `event.currentTarget.blur()` ⇒ 走的是失焦那条路，
    // 夹具照它的路走：先让输入框真拿到焦点，回车才会真的失焦。
    input.focus();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(update).toHaveBeenCalledWith("n1", { params: { duration: "7" } });
  });

  it("草稿被打回时不许写到盘上：输入框清空后失焦 ⇒ 一个提交都不发", () => {
    const update = renderControl(videoCard());
    fireEvent.change(readInput(), { target: { value: "" } });
    fireEvent.focusOut(readInput());
    expect(update).not.toHaveBeenCalled();
  });

  it("写失败（节点没了 ⇒ updateNodeData 回 false）也不静默：出红字", () => {
    renderControl(videoCard(), vi.fn(() => false));
    fireEvent.keyDown(document.querySelector(SLIDER_THUMB_SELECTOR) as Element, {
      key: "ArrowRight",
    });
    expect(screen.getByRole("alert").textContent).toContain("没有这个节点");
  });
});

describe("补测（0F 缺口）：草稿丢弃 / 取消拖拽 / 禁用边 / 失败后复位", () => {
  it("Escape 丢掉数字框草稿：不提交，显示回到卡上已存值", () => {
    const update = renderControl(videoCard());
    const input = readInput();
    fireEvent.change(input, { target: { value: "99" } });
    expect(update).not.toHaveBeenCalled();
    expect(input.value).toBe("99");

    fireEvent.keyDown(input, { key: "Escape" });
    expect(input.value).toBe("5");

    // 草稿已丢：随后的失焦也不许把它提交出去。
    fireEvent.focusOut(input);
    expect(update).not.toHaveBeenCalled();
  });

  it("滑杆 pointerCancel 取消拖拽：不提交，预览复位到已存值", async () => {
    const update = renderControl(videoCard());
    const sliderRoot = document.querySelector("[data-slot=slider]") as Element;
    const thumb = document.querySelector(SLIDER_THUMB_SELECTOR) as Element;
    const { installPointerCapture, stubSliderRect } = await import("./sliderDragTestkit");
    stubSliderRect(sliderRoot);
    installPointerCapture(thumb);

    fireEvent.pointerDown(thumb, { pointerId: 1, clientX: 0 });
    fireEvent.pointerMove(thumb, { pointerId: 1, clientX: 160 });
    expect(readInput().value).toBe("15"); // 预览已经生效

    fireEvent.pointerCancel(thumb, { pointerId: 1 });
    expect(readInput().value).toBe("5"); // 预览被取消，回到已存值
    expect(update).not.toHaveBeenCalled(); // 取消不是提交
  });

  it("写失败出红字，下一次成功提交后错误态复位", () => {
    let attempts = 0;
    const update = vi.fn(() => {
      attempts += 1;
      return attempts > 1;
    });
    renderControl(videoCard(), update);

    fireEvent.change(readInput(), { target: { value: "6" } });
    expect(update).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alert").textContent).toContain("没有这个节点");

    fireEvent.change(readInput(), { target: { value: "7" } });
    expect(update).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
