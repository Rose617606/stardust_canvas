/** 框选模式层（画布上那一层）—— 单元测（2026-10-14 框选包；2026-11-11 参数收口重写）。
 *
 * 钉的是**层这一头**在新口径下的事实：
 * - 擦除/重绘：默认轨货单不消费框 ⇒ 不画框、不摆分辨率，只收提示词；
 * - 文字编辑：框是真能力（qwen 适配器转蒙版，P-489）⇒ 框、撤销/重做、payload.bbox 全保留；
 * - P-447 重绘预缩放仍生效；源图失败留在层里说话；Esc/取消/点底关层。
 *
 * 形制照 `OutpaintModeOverlay.test.tsx`：假件从外部注入——画布那一口走 `port` 道具
 *（jsdom 没有真画布），开层那一口走 context 的真值（`RegionSelectProvider`），
 * 画布那一头挂一个真的 `<ReactFlow>`（本层用 `useStore`/`useViewport` 读节点与视口）。
 */

import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import {
  REGION_SELECT_ERASE_PROMPT_LABEL,
  REGION_SELECT_ERASE_PROMPT_PLACEHOLDER,
  REGION_SELECT_PROMPT_LABEL,
  REGION_SELECT_PROMPT_PLACEHOLDER,
  RegionSelectOverlay,
  RegionSelectProvider,
  type RegionSelectConfirmPayload,
  type RegionSelectContextValue,
  type RegionSelectRequest,
} from "./RegionSelectOverlay";
import type { ImageCanvasPort } from "./imageCanvasPort";

afterEach(() => {
  cleanup();
  setViewport(1024, 768);
});

/** 本层在量不到容器尺寸时会退到 `window.innerWidth/Height`（jsdom 里 clientWidth 恒 0）。 */
function setViewport(width: number, height: number): void {
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true });
  Object.defineProperty(window, "innerHeight", { value: height, configurable: true, writable: true });
}

function fakePort(
  state: { size: { width: number; height: number } | null },
  size: { width: number; height: number } = { width: 1024, height: 768 },
): ImageCanvasPort {
  return {
    async loadImage() {
      return { naturalWidth: size.width, naturalHeight: size.height };
    },
    createCanvas(width, height) {
      state.size = { width, height };
      return {
        getContext() {
          return { fillStyle: "", fillRect() {}, drawImage() {} };
        },
        async toPngBlob() {
          return new Blob(["png"], { type: "image/png" });
        },
      };
    },
  };
}

/** 画布上那一张图（节点 320×240 ⇒ 本层退到"节点矩形 × 视口"当框选面）。 */
function imageNode() {
  return [
    {
      id: "img-1",
      type: "image",
      position: { x: 0, y: 0 },
      width: 320,
      height: 240,
      data: { name: "一张图", path: "media/a.png" },
    },
  ];
}

function renderLayer(options: {
  kind: "erase" | "redraw" | "text-edit";
  onSubmit?: (payload: RegionSelectConfirmPayload) => void;
  nodeId?: string;
  port?: ImageCanvasPort;
  strict?: boolean;
}) {
  const onSubmit = options.onSubmit ?? vi.fn();
  const cancel = vi.fn();
  const request: RegionSelectRequest = {
    kind: options.kind,
    nodeId: options.nodeId ?? "img-1",
    sourcePath: "media/a.png",
    sourceName: "一张图",
    onSubmit,
  };
  const value: RegionSelectContextValue = {
    active: request,
    startRegionSelect: vi.fn(),
    cancelRegionSelect: cancel,
  };
  const tree = (
    <ReactFlowProvider>
      <RegionSelectProvider value={value}>
        <ReactFlow nodes={imageNode()} edges={[]} onError={() => undefined} />
        <RegionSelectOverlay port={options.port ?? fakePort({ size: null })} />
      </RegionSelectProvider>
    </ReactFlowProvider>
  );
  const view = render(options.strict === true ? <StrictMode>{tree}</StrictMode> : tree);
  return { ...view, onSubmit, cancel };
}

function find(container: HTMLElement, testId: string): HTMLElement | null {
  return container.querySelector(`[data-testid="${testId}"]`);
}

function surface(container: HTMLElement): HTMLElement {
  const element = find(container, "region-select-surface");
  if (element === null) throw new Error("框选面没画出来");
  return element;
}

/** 在图上从 (x1,y1) 拖到 (x2,y2)——坐标是**画布坐标**（面 320×240，原点在图的左上）。 */
function drag(container: HTMLElement, from: [number, number], to: [number, number]): void {
  fireEvent.pointerDown(surface(container), {
    clientX: from[0],
    clientY: from[1],
    button: 0,
    isPrimary: true,
  });
  fireEvent.pointerMove(window, { clientX: to[0], clientY: to[1] });
  fireEvent.pointerUp(window);
}

function boxes(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>('[data-testid^="region-select-box-"]'));
}

function confirmButton(container: HTMLElement): HTMLButtonElement {
  const element = find(container, "region-select-confirm");
  if (element === null) throw new Error("确认钮没画出来");
  return element as HTMLButtonElement;
}

async function openKind(
  kind: "erase" | "redraw" | "text-edit",
  overrides: {
    onSubmit?: (payload: RegionSelectConfirmPayload) => void;
    size?: { width: number; height: number };
    port?: ImageCanvasPort;
  } = {},
) {
  const drawn = { size: null as { width: number; height: number } | null };
  const view = renderLayer({
    kind,
    onSubmit: overrides.onSubmit,
    port: overrides.port ?? fakePort(drawn, overrides.size),
  });
  await waitFor(() => expect(find(view.container, "region-select-panel")).not.toBeNull());
  return { ...view, drawn };
}

function typePrompt(container: HTMLElement, value: string): void {
  fireEvent.change(find(container, "region-select-prompt") as HTMLTextAreaElement, {
    target: { value },
  });
}

describe("RegionSelectOverlay：没开层 / 够不到节点", () => {
  it("active=null ⇒ 一层都不落", () => {
    const value: RegionSelectContextValue = {
      active: null,
      startRegionSelect: vi.fn(),
      cancelRegionSelect: vi.fn(),
    };
    const { container } = render(
      <ReactFlowProvider>
        <RegionSelectProvider value={value}>
          <ReactFlow nodes={imageNode()} edges={[]} />
          <RegionSelectOverlay port={fakePort({ size: null })} />
        </RegionSelectProvider>
      </ReactFlowProvider>,
    );
    expect(find(container, "region-select-overlay")).toBeNull();
  });

  it("★ 节点不在画布上 ⇒ 不画（够不着那一格就退，不画一个拖不动的空面）", async () => {
    const { container } = renderLayer({ kind: "erase", nodeId: "no-such-node" });
    await waitFor(() => expect(find(container, "region-select-overlay")).toBeNull());
  });
});

describe("擦除/重绘：不画框、不摆分辨率，只收提示词（2026-11-11 收口）", () => {
  it("擦除：框选面禁用 ＋ 常驻说明；没有分辨率/计数/撤销/重做控件", async () => {
    const { container } = await openKind("erase");
    expect(surface(container).getAttribute("data-region-select-boxes")).toBe("disabled");
    expect(find(container, "region-select-no-box-note")?.textContent).toContain(
      "按提示词整图处理",
    );
    expect(find(container, "region-select-resolution")).toBeNull();
    expect(find(container, "region-select-count")).toBeNull();
    expect(find(container, "region-select-undo")).toBeNull();
    expect(find(container, "region-select-redo")).toBeNull();
  });

  it("重绘：同样禁用框面；提示词标签/占位符保持既定口径", async () => {
    const { container } = await openKind("redraw");
    expect(surface(container).getAttribute("data-region-select-boxes")).toBe("disabled");
    const prompt = find(container, "region-select-prompt") as HTMLTextAreaElement | null;
    expect(prompt?.placeholder).toBe(REGION_SELECT_PROMPT_PLACEHOLDER);
    expect(find(container, "region-select-resolution")).toBeNull();
    const label = container.querySelector('label[for="img-1-redraw-region-prompt"]');
    expect(label?.textContent).toBe(REGION_SELECT_PROMPT_LABEL);
  });

  it("★ 框面禁用：拖一下不产生框/草稿，确认钮只看提示词", async () => {
    const { container } = await openKind("erase");
    drag(container, [32, 24], [160, 120]);
    expect(boxes(container)).toHaveLength(0);
    expect(find(container, "region-select-draft")).toBeNull();
    expect(confirmButton(container).disabled).toBe(true);
    typePrompt(container, "擦掉画面左侧的行人");
    expect(confirmButton(container).disabled).toBe(false);
  });

  it("★ 擦除层打开第一眼是输入框——「擦掉什么」在面板最上、13px（可发现性判据）", async () => {
    const { container } = await openKind("erase");
    const prompt = find(container, "region-select-prompt") as HTMLTextAreaElement | null;
    expect(prompt).not.toBeNull();
    const label = container.querySelector('label[for="img-1-erase-region-prompt"]');
    expect(label?.textContent).toBe(REGION_SELECT_ERASE_PROMPT_LABEL);
    expect(prompt?.placeholder).toBe(REGION_SELECT_ERASE_PROMPT_PLACEHOLDER);
    expect(prompt?.className).toContain("text-[13px]");
    expect(prompt?.className).not.toContain("text-[12px]");
  });
});

describe("文字编辑：框是真能力（P-489 不动）——拖框、计数、撤销/重做、payload.bbox", () => {
  it("框面启用；拖一下出框、计数/撤销/重做可用", async () => {
    const { container } = await openKind("text-edit");
    expect(surface(container).getAttribute("data-region-select-boxes")).toBe("enabled");
    expect(find(container, "region-select-no-box-note")).toBeNull();
    expect(find(container, "region-select-count")?.textContent).toContain("0");
    drag(container, [32, 24], [160, 120]);
    expect(boxes(container)).toHaveLength(1);
    expect(find(container, "region-select-count")?.textContent).toContain("1");
    const box = boxes(container)[0];
    expect(box.style.left).toBe("32px");
    expect(box.style.top).toBe("24px");
    expect(box.style.width).toBe("128px");
    expect(box.style.height).toBe("96px");
    fireEvent.click(find(container, "region-select-undo") as HTMLElement);
    expect(boxes(container)).toHaveLength(0);
    fireEvent.click(find(container, "region-select-redo") as HTMLElement);
    expect(boxes(container)).toHaveLength(1);
  });

  it("拖到一半 ⇒ 虚线草稿；一划拉没动 ⇒ 不算框", async () => {
    const { container } = await openKind("text-edit");
    fireEvent.pointerDown(surface(container), {
      clientX: 32,
      clientY: 24,
      button: 0,
      isPrimary: true,
    });
    fireEvent.pointerMove(window, { clientX: 160, clientY: 120 });
    const draft = find(container, "region-select-draft");
    expect(draft).not.toBeNull();
    expect(draft?.className).toContain("border-dashed");
    fireEvent.pointerUp(window);
    expect(find(container, "region-select-draft")).toBeNull();
    expect(boxes(container)).toHaveLength(1);
    drag(container, [40, 40], [40, 40]);
    expect(boxes(container)).toHaveLength(1);
  });

  it("★ 有框：payload 带 bbox；提示词必填", async () => {
    const onSubmit = vi.fn();
    const { container } = await openKind("text-edit", { onSubmit });
    drag(container, [32, 24], [160, 120]);
    expect(confirmButton(container).disabled).toBe(true);
    typePrompt(container, "改成「原装正品」");
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    if (payload.kind !== "text-edit") throw new Error("应当是文字编辑那一支");
    expect(payload.bbox).toEqual({ x1: 100, y1: 100, x2: 500, y2: 500 });
    expect(payload.prompt).toBe("改成「原装正品」");
  });

  it("★ 无框：只写提示词就能确认，payload 不带 bbox", async () => {
    const onSubmit = vi.fn();
    const { container } = await openKind("text-edit", { onSubmit });
    typePrompt(container, "把包装上的英文改成中文");
    expect(confirmButton(container).disabled).toBe(false);
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    if (payload.kind !== "text-edit") throw new Error("应当是文字编辑那一支");
    expect(payload.prompt).toBe("把包装上的英文改成中文");
    expect(payload.bbox).toBeUndefined();
    expect(payload.imageDataUri).toContain("data:");
  });
});

describe("两条 op 交什么出来（协议键由卡片层补）", () => {
  it("★ 擦除：只交源图 PNG ＋ 提示词（无 bbox/resolution/aspect），且关层", async () => {
    const drawn = { size: null as { width: number; height: number } | null };
    const onSubmit = vi.fn();
    const { container, cancel } = renderLayer({
      kind: "erase",
      onSubmit,
      port: fakePort(drawn),
    });
    await waitFor(() => expect(find(container, "region-select-panel")).not.toBeNull());
    typePrompt(container, "擦掉画面左侧的行人");
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    if (payload.kind !== "erase") throw new Error("应当是擦除那一支");
    expect(payload).toEqual({
      kind: "erase",
      imageDataUri: expect.stringContaining("data:") as unknown as string,
      prompt: "擦掉画面左侧的行人",
    });
    expect(payload).not.toHaveProperty("bboxes");
    expect(payload).not.toHaveProperty("resolution");
    expect(payload).not.toHaveProperty("aspectRatio");
    // 画布按**原图自身像素**建（1024×768），不是节点卡的 320×240。
    expect(drawn.size).toEqual({ width: 1024, height: 768 });
    expect(cancel).toHaveBeenCalledTimes(1);
  });

  it("★ 重绘：只交源图 PNG ＋ 提示词；不交 bbox/resolution/aspect", async () => {
    const onSubmit = vi.fn();
    const { container } = await openKind("redraw", { onSubmit });
    typePrompt(container, "换成蓝天");
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    if (payload.kind !== "redraw") throw new Error("应当是重绘那一支");
    expect(payload.prompt).toBe("换成蓝天");
    expect(payload).not.toHaveProperty("bbox");
    expect(payload).not.toHaveProperty("resolution");
    expect(payload).not.toHaveProperty("aspectRatio");
    expect(payload.imageDataUri).toContain("data:");
  });
});

describe("P-447 重绘前按长边尺寸 2048 预缩放", () => {
  it("★ 重绘 8192×4416 ⇒ 画布缩成 2048×1104 ＋ payload.sourceScale（原→缩）", async () => {
    const onSubmit = vi.fn();
    const { container, drawn } = await openKind("redraw", {
      onSubmit,
      size: { width: 8192, height: 4416 },
    });
    typePrompt(container, "换成蓝天");
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    if (payload.kind !== "redraw") throw new Error("应当是重绘那一支");
    expect(drawn.size).toEqual({ width: 2048, height: 1104 });
    expect(payload.sourceScale).toEqual({
      fromWidth: 8192,
      fromHeight: 4416,
      toWidth: 2048,
      toHeight: 1104,
    });
    expect(payload.imageDataUri).toContain("data:");
  });

  it("★ 重绘 2048×1152（长边恰好 2048）⇒ 原样：画布不改、payload 不带 sourceScale", async () => {
    const onSubmit = vi.fn();
    const { container, drawn } = await openKind("redraw", {
      onSubmit,
      size: { width: 2048, height: 1152 },
    });
    typePrompt(container, "换成蓝天");
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    if (payload.kind !== "redraw") throw new Error("应当是重绘那一支");
    expect(drawn.size).toEqual({ width: 2048, height: 1152 });
    expect(payload.sourceScale).toBeUndefined();
  });

  it("★ 擦除不吃这个闸：8192×4416 ⇒ 画布仍按原图、payload 不带 sourceScale", async () => {
    const eraseSubmit = vi.fn();
    const erase = await openKind("erase", {
      onSubmit: eraseSubmit,
      size: { width: 8192, height: 4416 },
    });
    typePrompt(erase.container, "擦掉行人");
    fireEvent.click(confirmButton(erase.container));
    await waitFor(() => expect(eraseSubmit).toHaveBeenCalledTimes(1));
    const erasePayload = eraseSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    expect(erase.drawn.size).toEqual({ width: 8192, height: 4416 });
    expect("sourceScale" in erasePayload).toBe(false);
  });
});

describe("RegionSelectOverlay：关层与失败", () => {
  it("★ Esc ⇒ 关层", async () => {
    const { container, cancel } = await openKind("erase");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(container).toBeTruthy();
  });

  it("★ 「取消」那颗钮同样关层", async () => {
    const { container, cancel } = await openKind("erase");
    fireEvent.click(find(container, "region-select-cancel") as HTMLElement);
    expect(cancel).toHaveBeenCalledTimes(1);
  });

  it("★ 点图外那一片底 ⇒ 关层（backdrop 那一支）", async () => {
    const { container, cancel } = await openKind("erase");
    const backdrop = find(container, "region-select-backdrop") as HTMLElement;
    fireEvent.pointerDown(backdrop);
    fireEvent.click(backdrop);
    expect(cancel).toHaveBeenCalledTimes(1);
  });

  it("★ 源图那一跳失败 ⇒ **留在层里**把话说清（role=alert）、不交料、不关层", async () => {
    const onSubmit = vi.fn();
    const port: ImageCanvasPort = {
      async loadImage() {
        throw new Error("图挂了");
      },
      createCanvas() {
        throw new Error("不该走到这");
      },
    };
    const { container, cancel } = await openKind("erase", { onSubmit, port });
    typePrompt(container, "擦掉行人");
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(find(container, "region-select-failure")).not.toBeNull());
    expect(find(container, "region-select-failure")?.getAttribute("role")).toBe("alert");
    expect(find(container, "region-select-failure")?.textContent).toContain("图挂了");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(cancel).not.toHaveBeenCalled();
  });
});

describe("RegionSelectOverlay：撤销栈取尾 / Esc 清理 / 捕获阶段（f6 追加）", () => {
  it("★ 多框撤销按栈尾：先删最后一框，连续两次撤销顺序正确", async () => {
    const onSubmit = vi.fn();
    const cancel = vi.fn();
    // 文字编辑是「后框替前框」；要构造 ≥2 框的撤销栈，第二次拖动先在文字编辑下按下，
    // 拖动途中切到会追加的 erase、松手入栈，再切回文字编辑查看两框。验的是撤销取尾，
    // 不是这条切换路径本身。
    const makeTree = (kind: "erase" | "redraw" | "text-edit") => {
      const value: RegionSelectContextValue = {
        active: {
          kind,
          nodeId: "img-1",
          sourcePath: "media/a.png",
          sourceName: "一张图",
          onSubmit,
        },
        startRegionSelect: vi.fn(),
        cancelRegionSelect: cancel,
      };
      return (
        <ReactFlowProvider>
          <RegionSelectProvider value={value}>
            <ReactFlow nodes={imageNode()} edges={[]} onError={() => undefined} />
            <RegionSelectOverlay port={fakePort({ size: null })} />
          </RegionSelectProvider>
        </ReactFlowProvider>
      );
    };

    const view = render(makeTree("text-edit"));
    await waitFor(() => expect(find(view.container, "region-select-panel")).not.toBeNull());

    // 第一框 A：32,24 → 160,120。
    drag(view.container, [32, 24], [160, 120]);
    expect(boxes(view.container)).toHaveLength(1);

    // 第二框 B：文字编辑下先按下，拖动途中切 erase（追加），松手入栈。
    fireEvent.pointerDown(surface(view.container), {
      clientX: 200,
      clientY: 150,
      button: 0,
      isPrimary: true,
    });
    view.rerender(makeTree("erase"));
    fireEvent.pointerMove(window, { clientX: 300, clientY: 220 });
    fireEvent.pointerUp(window);

    // 切回文字编辑：两框都在，计数 2。
    view.rerender(makeTree("text-edit"));
    expect(boxes(view.container)).toHaveLength(2);
    expect(find(view.container, "region-select-count")?.textContent).toContain("2");

    // 第一次撤销必须删后框 B；取头变异会留下 B（200,150 起）当场红。
    fireEvent.click(find(view.container, "region-select-undo") as HTMLElement);
    const remaining = boxes(view.container);
    expect(remaining).toHaveLength(1);
    expect(remaining[0].style.left).toBe("32px");
    expect(remaining[0].style.top).toBe("24px");

    // 第二次撤销：A 也出栈，顺序与入栈相反。
    fireEvent.click(find(view.container, "region-select-undo") as HTMLElement);
    expect(boxes(view.container)).toHaveLength(0);
  });

  it("★ 卸载后 Esc 不再触发 onCancel（cleanup 真移除监听）", async () => {
    const { cancel, unmount } = await openKind("erase");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(cancel).toHaveBeenCalledTimes(1);

    unmount();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(cancel).toHaveBeenCalledTimes(1);
  });

  it("★ Esc 在捕获阶段接住：document 冒泡监听收不到", async () => {
    const { container, cancel } = await openKind("erase");
    const prompt = find(container, "region-select-prompt") as HTMLTextAreaElement | null;
    expect(prompt).not.toBeNull();

    const bubbleListener = vi.fn();
    document.addEventListener("keydown", bubbleListener);
    try {
      fireEvent.keyDown(prompt as HTMLTextAreaElement, { key: "Escape" });
    } finally {
      document.removeEventListener("keydown", bubbleListener);
    }

    expect(cancel).toHaveBeenCalledTimes(1);
    expect(bubbleListener).not.toHaveBeenCalled();
  });
});

describe("RegionSelectOverlay：多框撤销后重做恢复栈尾（f6 追加二）", () => {
  it("★ 撤销删后框 B 后，重做恢复的必须是 B 而不是 A", async () => {
    const onSubmit = vi.fn();
    const cancel = vi.fn();
    // 同「撤销栈取尾」那条：文字编辑后框替前框，第二条在拖动途中切 erase 入栈，
    // 再切回文字编辑，得到 A（32,24 起）与 B（200,150 起）两框。
    const makeTree = (kind: "erase" | "redraw" | "text-edit") => {
      const value: RegionSelectContextValue = {
        active: {
          kind,
          nodeId: "img-1",
          sourcePath: "media/a.png",
          sourceName: "一张图",
          onSubmit,
        },
        startRegionSelect: vi.fn(),
        cancelRegionSelect: cancel,
      };
      return (
        <ReactFlowProvider>
          <RegionSelectProvider value={value}>
            <ReactFlow nodes={imageNode()} edges={[]} onError={() => undefined} />
            <RegionSelectOverlay port={fakePort({ size: null })} />
          </RegionSelectProvider>
        </ReactFlowProvider>
      );
    };

    const view = render(makeTree("text-edit"));
    await waitFor(() => expect(find(view.container, "region-select-panel")).not.toBeNull());
    drag(view.container, [32, 24], [160, 120]);
    fireEvent.pointerDown(surface(view.container), {
      clientX: 200,
      clientY: 150,
      button: 0,
      isPrimary: true,
    });
    view.rerender(makeTree("erase"));
    fireEvent.pointerMove(window, { clientX: 300, clientY: 220 });
    fireEvent.pointerUp(window);
    view.rerender(makeTree("text-edit"));
    expect(boxes(view.container)).toHaveLength(2);

    // 撤销删尾 B；随后重做必须把 B 放回来。`removed = current[0]` 的变异仍会
    // 用 slice(0,-1) 删掉 B，但 redo 栈里存的是 A ⇒ 重做后是两只 A、没有 200px 那只。
    fireEvent.click(find(view.container, "region-select-undo") as HTMLElement);
    expect(boxes(view.container)).toHaveLength(1);
    fireEvent.click(find(view.container, "region-select-redo") as HTMLElement);

    const afterRedo = boxes(view.container);
    expect(afterRedo).toHaveLength(2);
    const restoredTail = afterRedo.find((box) => box.style.left === "200px");
    expect(restoredTail).not.toBeUndefined();
    expect(restoredTail?.style.top).toBe("150px");
    // 前框 A 仍在原位，且不是两只 A。
    expect(afterRedo.filter((box) => box.style.left === "32px")).toHaveLength(1);
  });
});

describe("RegionSelectOverlay：StrictMode 下撤销/重做（updater 双调用不得污染栈）", () => {
  it("★ StrictMode：画 1 框 → undo → redo ⇒ 1 框、redo 空；再 undo ⇒ 0 框", async () => {
    const view = renderLayer({ kind: "text-edit", strict: true });
    await waitFor(() => expect(find(view.container, "region-select-panel")).not.toBeNull());

    drag(view.container, [32, 24], [160, 120]);
    expect(boxes(view.container)).toHaveLength(1);

    const undoButton = () => find(view.container, "region-select-undo") as HTMLButtonElement;
    const redoButton = () => find(view.container, "region-select-redo") as HTMLButtonElement;

    fireEvent.click(undoButton());
    expect(boxes(view.container)).toHaveLength(0);
    expect(undoButton().disabled).toBe(true);
    expect(redoButton().disabled).toBe(false);

    // 早先的实现（setState updater 里再调 setState）在 StrictMode 双调用下会让
    // redo 栈重复入栈 ⇒ 重做后框数翻倍。这里框数必须仍是 1、redo 栈随之清空。
    fireEvent.click(redoButton());
    expect(boxes(view.container)).toHaveLength(1);
    expect(redoButton().disabled).toBe(true);
    expect(undoButton().disabled).toBe(false);

    // 再撤一次：栈未被双调用污染，干净回到 0。
    fireEvent.click(undoButton());
    expect(boxes(view.container)).toHaveLength(0);
  });
});
