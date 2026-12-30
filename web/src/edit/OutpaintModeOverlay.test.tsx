/** 扩图模式层（画布上那一层）—— 单元测（2026-10-14 扩图接前端；P-252 2026-10-25 改产品路径）。
 *
 * 钉的是**层这一头**：开层之后框/面板在不在、选比例与档位之后框变没变、
 * 拖一下框动不动、Esc 关不关、按「生成」交出来的**是不是原图 ＋ 四个扩边量 ＋ 最终画布尺寸**。
 *
 * 形制照 `MediaNode.edit.test.tsx`：假件从外部注入——原图换壳/offsets 那一口走 `port` 道具
 *（jsdom 没有真画布），开层那一口走 context 的真值（`OutpaintModeProvider`），
 * 画布那一头挂一个真的 `<ReactFlow>`（本层用 `useStore`／`useViewport` 读节点与视口，
 * 不在真 provider 底下就什么也读不到）。
 *
 * 几何在 `outpaintGeometry.test.ts`、offsets/原图换壳在 `outpaintComposite.test.ts`、
 * 预设表在 `outpaintPresets.test.ts`——本件只测"接起来对不对"。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import {
  OutpaintModeOverlay,
  OutpaintModeProvider,
  type OutpaintConfirmPayload,
  type OutpaintModeContextValue,
  type OutpaintModeRequest,
} from "./OutpaintModeOverlay";
import type { OutpaintCompositePort } from "./outpaintComposite";
import { buildOutpaintCardBody } from "./mediaEditOps";

afterEach(() => {
  cleanup();
  // 复原 jsdom 的缺省视口，免得"改小了窗口"的用例污染同文件后面的用例。
  setViewport(1024, 768);
});

/** 本层在容器量不到尺寸时会退到 `window.innerWidth/Height`（jsdom 里 clientWidth 恒 0）
 *  ⇒ 用改窗口的办法把"容器多大"喂给它。 */
function setViewport(width: number, height: number): void {
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true });
  Object.defineProperty(window, "innerHeight", { value: height, configurable: true, writable: true });
}

// ── 假件与脚手架 ───────────────────────────────────────────────────────

interface Drawn {
  readonly canvasWidth: number;
  readonly canvasHeight: number;
  readonly drawX: number;
  readonly drawY: number;
  /** 五参 drawImage 的缩放宽高（P-452：短边 >1536 的源图走这一支）；两参时为 undefined。 */
  readonly drawW: number | undefined;
  readonly drawH: number | undefined;
  readonly fills: readonly string[];
}

/** 记下"建了多大的画布、有没有铺底、把图贴在哪"的假端口。 */
function fakePort(state: { drawn: Drawn | null }, imageSize = { naturalWidth: 1024, naturalHeight: 768 }) {
  const port: OutpaintCompositePort = {
    async loadImage() {
      return imageSize;
    },
    createCanvas(width, height) {
      let drawX = 0;
      let drawY = 0;
      let drawW: number | undefined;
      let drawH: number | undefined;
      const fills: string[] = [];
      let fillStyle = "";
      return {
        getContext() {
          return {
            set fillStyle(value: string) {
              fillStyle = value;
            },
            fillRect() {
              fills.push(fillStyle);
            },
            drawImage(_image, x: number, y: number, w?: number, h?: number) {
              drawX = x;
              drawY = y;
              drawW = w;
              drawH = h;
            },
          };
        },
        async toPngBlob() {
          state.drawn = {
            canvasWidth: width,
            canvasHeight: height,
            drawX,
            drawY,
            drawW,
            drawH,
            fills,
          };
          return new Blob(["png"], { type: "image/png" });
        },
      };
    },
  };
  return port;
}

/** 画布上那一张图（尺寸写在 `data` 上 ⇒ 本层不必再去量）。 */
function imageNode(data: Record<string, unknown> = { width: 1024, height: 768 }) {
  return [
    {
      id: "img-1",
      type: "image",
      position: { x: 0, y: 0 },
      width: 320,
      height: 240,
      data: { name: "一张图", path: "media/a.png", ...data },
    },
  ];
}

function renderLayer(options: {
  onSubmit: (payload: OutpaintConfirmPayload) => void;
  nodeId?: string;
  drawn?: { drawn: Drawn | null };
  nodes?: ReturnType<typeof imageNode>;
  imageSize?: { naturalWidth: number; naturalHeight: number };
}) {
  const drawnState = options.drawn ?? { drawn: null };
  const request: OutpaintModeRequest = {
    nodeId: options.nodeId ?? "img-1",
    sourcePath: "media/a.png",
    sourceName: "一张图",
    onSubmit: options.onSubmit,
  };
  const cancelOutpaint = vi.fn();
  const value: OutpaintModeContextValue = {
    active: request,
    startOutpaint: vi.fn(),
    cancelOutpaint,
  };
  const view = render(
    <ReactFlowProvider>
      <OutpaintModeProvider value={value}>
        <ReactFlow
          nodes={options.nodes ?? imageNode()}
          edges={[]}
          // React Flow 会往控制台报"容器没有尺寸"——那是 jsdom 的常态，不是被测行为。
          onError={() => undefined}
        />
        <OutpaintModeOverlay
          port={fakePort(drawnState, options.imageSize ?? { naturalWidth: 1024, naturalHeight: 768 })}
        />
      </OutpaintModeProvider>
    </ReactFlowProvider>,
  );
  return { ...view, cancelOutpaint, drawnState, request };
}

function find(container: HTMLElement, testId: string): HTMLElement | null {
  return container.querySelector(`[data-testid="${testId}"]`);
}

function targetSizeText(container: HTMLElement): string | null {
  return find(container, "outpaint-mode-target-size")?.textContent ?? null;
}

function frameTransform(container: HTMLElement): string {
  return (find(container, "outpaint-mode-frame") as HTMLElement)?.style.transform ?? "";
}

// ── 用例 ───────────────────────────────────────────────────────────────

describe("OutpaintModeOverlay：没开层 / 够不到节点", () => {
  it("active=null ⇒ 一层都不落（不画一个拖不动的空框）", () => {
    const value: OutpaintModeContextValue = {
      active: null,
      startOutpaint: vi.fn(),
      cancelOutpaint: vi.fn(),
    };
    const { container } = render(
      <ReactFlowProvider>
        <OutpaintModeProvider value={value}>
          <ReactFlow nodes={imageNode()} edges={[]} />
          <OutpaintModeOverlay port={fakePort({ drawn: null })} />
        </OutpaintModeProvider>
      </ReactFlowProvider>,
    );
    expect(find(container, "outpaint-mode-overlay")).toBeNull();
  });

  it("★ 节点不在画布上 ⇒ 不画（够不着那一格就退）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn(), nodeId: "no-such-node" });
    await waitFor(() => expect(find(container, "outpaint-mode-overlay")).toBeNull());
  });
});

describe("OutpaintModeOverlay：开层之后有什么（框与面板）", () => {
  it("★ 框 ＋ 八颗柄 ＋ 面板四件，全在", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-frame")).not.toBeNull());
    for (const handle of ["tl", "tr", "bl", "br", "t", "b", "l", "r"] as const) {
      expect(find(container, `outpaint-mode-handle-${handle}`), `缺手柄 ${handle}`).not.toBeNull();
    }
    expect(find(container, "outpaint-mode-frame-move")).not.toBeNull();
    expect(find(container, "outpaint-mode-panel")).not.toBeNull();
    expect(find(container, "outpaint-mode-scale")).not.toBeNull();
    // ★ 2026-11-11：分辨率是货单 ignored 参数，界面不再摆控件。
    expect(find(container, "outpaint-mode-resolution")).toBeNull();
    expect(find(container, "outpaint-mode-preset")).not.toBeNull();
    expect(find(container, "outpaint-mode-ratios")).not.toBeNull();
  });

  it("★ 缺省：缩放 1x、选中「原始比例」、框＝原图大小；不摆分辨率", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    expect(find(container, "outpaint-mode-resolution")).toBeNull();
    expect((find(container, "outpaint-mode-scale") as HTMLSelectElement).value).toBe("1");
    expect(find(container, "outpaint-mode-ratio-general:original")?.dataset.selected).toBe("true");
    expect(targetSizeText(container)).toBe("1024 × 768");
  });

  it("★ 六族预设都在那个下拉里（取自 `OUTPAINT_STYLE_PRESETS`）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-preset")).not.toBeNull());
    const select = find(container, "outpaint-mode-preset") as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.value)).toEqual([
      "general",
      "instagram",
      "facebook",
      "tiktok",
      "linkedin",
      "twitter",
    ]);
  });
});

describe("OutpaintModeOverlay：面板不许被裁在容器外（真机踩过）", () => {
  it("★ 窄容器 ⇒ 面板**宽度按容器收**（写死 260 会让它整块落到容器外）", async () => {
    // 【改坏了它会怎么红】把 `panelWidth` 换回常量 `PANEL_WIDTH` ⇒ 下面第一行
    // 期望 184 实收 260，当场红（2026-10-14 实测，见回传）。
    // 【为什么要有这条】真机 375×812 实测：画布那一格只有 150px，而面板是写死的
    // 260px ⇒ 面板右半边整块在视口外，"生成"谁来都点不到。
    setViewport(200, 900);
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const panel = find(container, "outpaint-mode-panel") as HTMLElement;
    const wrapper = panel.parentElement as HTMLElement;
    const width = Number(panel.style.width.replace("px", ""));
    const left = Number(/translate3d\((-?[\d.]+)px/.exec(wrapper.style.transform)?.[1] ?? "NaN");
    // 不变量：整块面板留在容器内（左右各让出 8px）。
    expect(width).toBe(184); // ＝ min(260, 200 − 8×2)
    expect(left).toBeGreaterThanOrEqual(8);
    expect(left + width).toBeLessThanOrEqual(200 - 8);
  });

  it("★ 矮容器 ⇒ 面板**高度被压进容器**（不压的话「生成」掉出视口）", async () => {
    // 【改坏了它会怎么红】把那格 `maxHeight` 从面板的 style 里摘掉 ⇒ 下面第一条
    // 期望 "284px" 实收 ""，当场红（2026-10-14 实测，见回传）。
    // 【为什么要有这条】真机 1024×768 实测：面板自然高 579px，写死的
    // `PANEL_MIN_HEIGHT = 480` 不够，底部的「生成」被推出视口。
    setViewport(1440, 300);
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const panel = find(container, "outpaint-mode-panel") as HTMLElement;
    expect(panel.style.maxHeight).toBe("284px"); // ＝ 300 − 8×2
    expect(Number(panel.style.maxHeight.replace("px", ""))).toBeLessThanOrEqual(300 - 16);
  });

  it("★ 节点贴左边缘时，「翻到左边」算出的负坐标被夹回容器内", async () => {
    // 真机 2026-10-14：节点在画布左侧 ⇒ `panelOnRight` 为真但算出负 x ⇒
    // 面板整个落在容器外，四颗控件一个都点不到。本件补一道夹取。
    const nodes = [
      {
        id: "img-1",
        type: "image",
        position: { x: -400, y: 0 },
        width: 320,
        height: 240,
        data: { name: "一张图", path: "media/a.png", width: 1024, height: 768 },
      },
    ];
    const { container } = renderLayer({ onSubmit: vi.fn(), nodes });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const wrapper = find(container, "outpaint-mode-panel")?.parentElement as HTMLElement;
    const left = Number(/translate3d\((-?[\d.]+)px/.exec(wrapper.style.transform)?.[1] ?? "NaN");
    expect(Number.isFinite(left)).toBe(true);
    expect(left).toBeGreaterThanOrEqual(8);
  });
});

describe("OutpaintModeOverlay：选比例 / 选档位 / 拖动 ⇒ 框跟着变", () => {
  it("★ 选 1:1（宽图上）⇒ 竖着长，读数变 1024 × 1024", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-ratio-general:1:1") as HTMLElement);
    expect(targetSizeText(container)).toBe("1024 × 1024");
  });

  it("★ P-452 改口径：1024×768 上 1.5/2 可点（2x 输出短边正好 1536），3/4 禁用", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const select = find(container, "outpaint-mode-scale") as HTMLSelectElement;
    const options = Array.from(select.options);
    expect(options.find((option) => option.value === "1.5")?.disabled).toBe(false);
    expect(options.find((option) => option.value === "2")?.disabled).toBe(false);
    expect(options.find((option) => option.value === "3")?.disabled).toBe(true);
    expect(options.find((option) => option.value === "4")?.disabled).toBe(true);
    // P-295／P-452：档位被短边 1536 上限禁用时，旁边那行说明必须说清原因与最大可扩尺寸。
    const note = find(container, "outpaint-mode-scale-limit-note");
    expect(note).not.toBeNull();
    const text = note?.textContent ?? "";
    expect(text).toContain("短边尺寸 768");
    expect(text).toContain("1536");
    expect(text).toContain("3x、4x");
    expect(text).toContain("最多到 2048×1536");
    // 主分支证据：尺寸是几何链算出来的真实输出，不是退化的「再扩 Npx」说法。
    expect(text).toContain("8 对齐后的真实输出");
  });

  it("★ 选 1.5x ⇒ 从中心放大，读数变 1536 × 1536（产品上限内）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-ratio-general:1:1") as HTMLElement);
    fireEvent.change(find(container, "outpaint-mode-scale") as HTMLElement, {
      target: { value: "1.5" },
    });
    expect(targetSizeText(container)).toBe("1536 × 1536");
  });

  it("★ 换预设 ⇒ 比例表跟着换（facebook 只有三条）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.change(find(container, "outpaint-mode-preset") as HTMLElement, {
      target: { value: "facebook" },
    });
    expect(find(container, "outpaint-mode-ratio-facebook:story")).not.toBeNull();
    expect(find(container, "outpaint-mode-ratio-general:1:1")).toBeNull();
  });

  it("★ 拖框身 ⇒ 框真的动（框位置跟着位移走）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    // 先选 1:1：缺省框（原图大小）在 `calcOutpaintRectMove` 里恒被夹回原地，拖不动。
    fireEvent.click(find(container, "outpaint-mode-ratio-general:1:1") as HTMLElement);
    const before = frameTransform(container);

    // `isPrimary: true` ＝**主指针**（真浏览器里鼠标恒是主指针；jsdom 的
    // `PointerEvent` 构造器把 isPrimary 默认为 false，不显式给会被守卫挡在门外）。
    fireEvent.pointerDown(find(container, "outpaint-mode-frame-move") as HTMLElement, {
      clientX: 0,
      clientY: 0,
      button: 0,
      isPrimary: true,
    });
    // 容器读到 0 ⇒ 本层退到 window 尺寸（jsdom 默认 1024×768）；往下拖 76.8px ＝ +0.1。
    fireEvent.pointerMove(window, { clientX: 0, clientY: 76.8 });
    fireEvent.pointerUp(window);

    expect(frameTransform(container)).not.toBe(before);
  });

  it("★ 拖手柄 ⇒ 框长出来（右/下边被 2.5 倍封顶）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.pointerDown(find(container, "outpaint-mode-handle-br") as HTMLElement, {
      clientX: 0,
      clientY: 0,
      button: 0,
      isPrimary: true,
    });
    // 往右下拖 1024*2.5 px ＝ +2.5（超过 1.5 倍上限，落回 2.5 封顶）。
    fireEvent.pointerMove(window, { clientX: 2560, clientY: 1920 });
    fireEvent.pointerUp(window);
    expect(targetSizeText(container)).toBe("2560 × 1920");
  });

  it("★ 非主指针（第二根手指）不启动拖动（`if (!e.isPrimary) return`）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-ratio-general:1:1") as HTMLElement);
    const before = frameTransform(container);

    fireEvent.pointerDown(find(container, "outpaint-mode-frame-move") as HTMLElement, {
      clientX: 0,
      clientY: 0,
      button: 0,
      isPrimary: false,
    });
    fireEvent.pointerMove(window, { clientX: 0, clientY: 76.8 });
    fireEvent.pointerUp(window);

    expect(frameTransform(container)).toBe(before);
  });

  it("★ Esc ⇒ 关层", async () => {
    const { container, cancelOutpaint } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(cancelOutpaint).toHaveBeenCalledTimes(1);
  });

  it("★ 「取消」那颗钮同样关层", async () => {
    const { container, cancelOutpaint } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-cancel")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-cancel") as HTMLElement);
    expect(cancelOutpaint).toHaveBeenCalledTimes(1);
  });
});

describe("OutpaintModeOverlay：P-295 倍率被 1536 上限禁用时给人话原因与最大尺寸", () => {
  it("★ P-452 改口径：1360×768 ⇒ 1.5/2 可点、3/4 禁用，说明按短边 768 与真实输出", async () => {
    // 【改坏了它会怎么红】把说明那一行摘掉 ⇒ `queryByTestId` 为空，第二条断言当场红；
    // 只写「已禁用」不写原因/尺寸 ⇒ 短边 768/1536 那两条断言红。
    const { container, queryByTestId } = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 1360, height: 768 }),
      imageSize: { naturalWidth: 1360, naturalHeight: 768 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const select = find(container, "outpaint-mode-scale") as HTMLSelectElement;
    const options = Array.from(select.options);
    expect(options.find((option) => option.value === "1")?.disabled).toBe(false);
    expect(options.find((option) => option.value === "1.5")?.disabled).toBe(false);
    expect(options.find((option) => option.value === "2")?.disabled).toBe(false);
    for (const scale of ["3", "4"]) {
      expect(options.find((option) => option.value === scale)?.disabled, `${scale}x 应被禁用`).toBe(true);
    }
    expect(select.value).toBe("1");

    const note = queryByTestId("outpaint-mode-scale-limit-note");
    expect(note).not.toBeNull();
    const text = note?.textContent ?? "";
    expect(text).toContain("短边尺寸 768");
    expect(text).toContain("1536");
    expect(text).toContain("3x、4x");
    // 主分支证据：1360×768 的上限试算必须走通几何链，不许退化。
    expect(text).toContain("8 对齐后的真实输出");
    // 说明是「不可用」的原因行，不是「可选」的推销行。
    expect(text).not.toContain("倍数可选");
  });

  it("★ 300×300 小图 ⇒ 五档全可用，说明不出现（防常驻噪音）", async () => {
    // 【改坏了它会怎么红】把说明做成常驻行（不判 disabledScales）⇒ `queryByTestId`
    // 拿到元素，第一条断言当场红。
    const { container, queryByTestId } = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 300, height: 300 }),
      imageSize: { naturalWidth: 300, naturalHeight: 300 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const select = find(container, "outpaint-mode-scale") as HTMLSelectElement;
    const options = Array.from(select.options);
    for (const scale of ["1", "1.5", "2", "3", "4"]) {
      expect(options.find((option) => option.value === scale)?.disabled, `${scale}x 不应被禁用`).toBe(false);
    }
    expect(queryByTestId("outpaint-mode-scale-limit-note")).toBeNull();
  });

  it("★ P-452 改口径：1800×600 ⇒ 3x/4x 被短边禁用，但不再说「1x 也无法提交」", async () => {
    // 短边 600：2x 输出短边 1200 可提交；3x 1800、4x 2400 超 1536。
    const { container, queryByTestId } = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 1800, height: 600 }),
      imageSize: { naturalWidth: 1800, naturalHeight: 600 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const select = find(container, "outpaint-mode-scale") as HTMLSelectElement;
    const options = Array.from(select.options);
    expect(options.find((option) => option.value === "2")?.disabled).toBe(false);
    expect(options.find((option) => option.value === "3")?.disabled).toBe(true);
    expect(options.find((option) => option.value === "4")?.disabled).toBe(true);
    const note = queryByTestId("outpaint-mode-scale-limit-note");
    expect(note).not.toBeNull();
    const text = note?.textContent ?? "";
    expect(text).toContain("短边尺寸 600");
    expect(text).toContain("1536");
    expect(text).toContain("3x、4x");
    expect(text).not.toContain("1x 也无法提交");
    expect(text).toContain("最多到 4608×1536");
  });
});

describe("OutpaintModeOverlay：按「生成」⇒ 交**原图 ＋ offsets**（不再预合成白底图）", () => {
  it("★ 缺省框：交出原图 data URI ＋ 四个 0 offset，画布按原图尺寸、不铺白底", async () => {
    const onSubmit = vi.fn();
    const drawn = { drawn: null as Drawn | null };
    const { container, cancelOutpaint } = renderLayer({ onSubmit, drawn });
    await waitFor(() => expect(find(container, "outpaint-mode-confirm")).not.toBeNull());

    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as OutpaintConfirmPayload;
    expect(payload.offsets).toEqual({ left: 0, top: 0, right: 0, bottom: 0 });
    expect(payload.targetWidth).toBe(1024);
    expect(payload.targetHeight).toBe(768);
    // ★ 2026-11-11：payload 不再背分辨率（体里由构建层补协议默认 2K）。
    expect(payload).not.toHaveProperty("resolution");
    expect(payload.imageDataUri.startsWith("data:image/png;base64,")).toBe(true);
    // ★ 产品路径的物证：画布＝**原图尺寸**、图贴 (0,0)、**一次白底都没铺**。
    expect(drawn.drawn).toEqual({
      canvasWidth: 1024,
      canvasHeight: 768,
      drawX: 0,
      drawY: 0,
      drawW: undefined,
      drawH: undefined,
      fills: [],
    });
    // 交出去之后关层。
    expect(cancelOutpaint).toHaveBeenCalled();
  });

  it("★ 选 1.5x + 1:1 之后：offsets 与最终画布都跟着框走", async () => {
    const onSubmit = vi.fn();
    const drawn = { drawn: null as Drawn | null };
    const { container } = renderLayer({ onSubmit, drawn });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-ratio-general:1:1") as HTMLElement);
    fireEvent.change(find(container, "outpaint-mode-scale") as HTMLElement, {
      target: { value: "1.5" },
    });
    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as OutpaintConfirmPayload;
    // 框 {x:-0.25, y:-0.5, w:1.5, h:2} ⇒ 最终 1536×1536、原图贴 (256, 384)。
    expect(payload.offsets).toEqual({ left: 256, top: 384, right: 256, bottom: 384 });
    expect(payload.targetWidth).toBe(1536);
    expect(payload.targetHeight).toBe(1536);
    // 交出去的图仍是**原图**（1024×768 的画布），不是 1536×1536 的白底整图。
    expect(drawn.drawn?.canvasWidth).toBe(1024);
    expect(drawn.drawn?.canvasHeight).toBe(768);
    expect(drawn.drawn?.fills).toEqual([]);
  });

  it("★ P-452：输出短边超过 1536 ⇒ 留在层里明确报错（不静默缩、不交出去）", async () => {
    const onSubmit = vi.fn();
    const { container } = renderLayer({ onSubmit });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    // 把右下手柄拖到 2.5 倍封顶：1024×768 → 2560×1920，短边 1920 超过 1536。
    fireEvent.pointerDown(find(container, "outpaint-mode-handle-br") as HTMLElement, {
      clientX: 0,
      clientY: 0,
      button: 0,
      isPrimary: true,
    });
    fireEvent.pointerMove(window, { clientX: 2560, clientY: 1920 });
    fireEvent.pointerUp(window);

    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(find(container, "outpaint-mode-failure")).not.toBeNull());
    const failure = find(container, "outpaint-mode-failure")?.textContent ?? "";
    expect(failure).toContain("输出短边");
    expect(failure).toContain("1536");
    expect(failure).toContain("2560×1920");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(find(container, "outpaint-mode-panel")).not.toBeNull();
  });

  it("★ 读原图失败 ⇒ **留在层里**把话说清（可重试），不装作交出去了", async () => {
    const onSubmit = vi.fn();
    const failingPort: OutpaintCompositePort = {
      async loadImage() {
        return { naturalWidth: 1024, naturalHeight: 768 };
      },
      createCanvas() {
        return {
          getContext: () => null,
          async toPngBlob() {
            return new Blob(["x"]);
          },
        };
      },
    };
    const value: OutpaintModeContextValue = {
      active: {
        nodeId: "img-1",
        sourcePath: "media/a.png",
        sourceName: "一张图",
        onSubmit,
      },
      startOutpaint: vi.fn(),
      cancelOutpaint: vi.fn(),
    };
    const { container } = render(
      <ReactFlowProvider>
        <OutpaintModeProvider value={value}>
          <ReactFlow nodes={imageNode()} edges={[]} />
          <OutpaintModeOverlay port={failingPort} />
        </OutpaintModeProvider>
      </ReactFlowProvider>,
    );
    await waitFor(() => expect(find(container, "outpaint-mode-confirm")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(find(container, "outpaint-mode-failure")).not.toBeNull());
    expect(find(container, "outpaint-mode-failure")?.getAttribute("role")).toBe("alert");
    expect(find(container, "outpaint-mode-failure")?.textContent).toContain("2d 上下文");
    expect(onSubmit).not.toHaveBeenCalled();
    // 层还在（面板没被撤掉）⇒ 用户能改参数再试。
    expect(find(container, "outpaint-mode-panel")).not.toBeNull();
  });
});

describe("OutpaintModeOverlay：P-452 短边口径（源图自动缩 / 输出短边判限）", () => {
  function sourceScaleNote(container: HTMLElement): HTMLElement | null {
    return find(container, "outpaint-mode-source-scale-note");
  }

  it("D1 2736×1536（短边正好上限）⇒ 不缩、无提示、读数原样、1.5x 起禁用、确认成功", async () => {
    const onSubmit = vi.fn();
    const drawn = { drawn: null as Drawn | null };
    const { container } = renderLayer({
      onSubmit,
      drawn,
      nodes: imageNode({ width: 2736, height: 1536 }),
      imageSize: { naturalWidth: 2736, naturalHeight: 1536 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    expect(sourceScaleNote(container)).toBeNull();
    expect(targetSizeText(container)).toBe("2736 × 1536");
    const select = find(container, "outpaint-mode-scale") as HTMLSelectElement;
    const options = Array.from(select.options);
    expect(options.find((option) => option.value === "1.5")?.disabled).toBe(true);

    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as OutpaintConfirmPayload;
    expect(payload.targetWidth).toBe(2736);
    expect(payload.targetHeight).toBe(1536);
    expect(payload.offsets).toEqual({ left: 0, top: 0, right: 0, bottom: 0 });
    expect(drawn.drawn).toEqual({
      canvasWidth: 2736,
      canvasHeight: 1536,
      drawX: 0,
      drawY: 0,
      drawW: undefined,
      drawH: undefined,
      fills: [],
    });
  });

  it("D2 3000×2000 ⇒ 开层即提示已缩到 2304×1536；读数/画布/提交同基准", async () => {
    const onSubmit = vi.fn();
    const drawn = { drawn: null as Drawn | null };
    const { container } = renderLayer({
      onSubmit,
      drawn,
      nodes: imageNode({ width: 3000, height: 2000 }),
      imageSize: { naturalWidth: 3000, naturalHeight: 2000 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());

    const note = sourceScaleNote(container);
    expect(note).not.toBeNull();
    expect(note?.getAttribute("role")).toBe("status");
    const noteText = note?.textContent ?? "";
    expect(noteText).toContain("源图短边尺寸 2000px");
    expect(noteText).toContain("1536");
    expect(noteText).toContain("已等比缩到");
    expect(noteText).toContain("2304×1536");
    expect(targetSizeText(container)).toBe("2304 × 1536");

    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as OutpaintConfirmPayload;
    expect(payload.targetWidth).toBe(2304);
    expect(payload.targetHeight).toBe(1536);
    expect(payload.offsets).toEqual({ left: 0, top: 0, right: 0, bottom: 0 });
    expect(drawn.drawn).toEqual({
      canvasWidth: 2304,
      canvasHeight: 1536,
      drawX: 0,
      drawY: 0,
      drawW: 2304,
      drawH: 1536,
      fills: [],
    });
  });

  it("D3 2000×3000 竖图 ⇒ 提示与读数都是 1536×2304", async () => {
    const onSubmit = vi.fn();
    const { container } = renderLayer({
      onSubmit,
      nodes: imageNode({ width: 2000, height: 3000 }),
      imageSize: { naturalWidth: 2000, naturalHeight: 3000 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    expect(sourceScaleNote(container)?.textContent).toContain("已等比缩到 1536×2304");
    expect(targetSizeText(container)).toBe("1536 × 2304");
  });

  it("D4 1024×768（短边未超）⇒ 不出源图缩放提示（防常驻噪音）", async () => {
    const { container } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    expect(sourceScaleNote(container)).toBeNull();
  });

  it("D5 3000×2000 + 1:1 ⇒ 提示仍在；1x 也无法提交；确认后失败行含 1536，不交出去", async () => {
    const onSubmit = vi.fn();
    const { container } = renderLayer({
      onSubmit,
      nodes: imageNode({ width: 3000, height: 2000 }),
      imageSize: { naturalWidth: 3000, naturalHeight: 2000 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-ratio-general:1:1") as HTMLElement);

    expect(sourceScaleNote(container)).not.toBeNull();
    const scaleNote = find(container, "outpaint-mode-scale-limit-note")?.textContent ?? "";
    expect(scaleNote).toContain("1x 也无法提交");
    expect(scaleNote).toContain("短边尺寸 2304");
    expect(scaleNote).toContain("1536");

    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);
    await waitFor(() => expect(find(container, "outpaint-mode-failure")).not.toBeNull());
    const failure = find(container, "outpaint-mode-failure")?.textContent ?? "";
    expect(failure).toContain("输出短边");
    expect(failure).toContain("1536");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(find(container, "outpaint-mode-panel")).not.toBeNull();
  });

  it("D9 2000×1000 + 1:1 ⇒ 框短边 2000 >1536，1x 也无法提交", async () => {
    const { container } = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 2000, height: 1000 }),
      imageSize: { naturalWidth: 2000, naturalHeight: 1000 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.click(find(container, "outpaint-mode-ratio-general:1:1") as HTMLElement);
    const scaleNote = find(container, "outpaint-mode-scale-limit-note")?.textContent ?? "";
    expect(scaleNote).toContain("短边尺寸 2000");
    expect(scaleNote).toContain("1x 也无法提交");
    expect(scaleNote).toContain("把框调小");
  });

  it("D11 重新开层：3000×2000 的已缩提示再次出现（派生值，不靠残留 state）", async () => {
    const first = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 3000, height: 2000 }),
      imageSize: { naturalWidth: 3000, naturalHeight: 2000 },
    });
    await waitFor(() => expect(find(first.container, "outpaint-mode-panel")).not.toBeNull());
    expect(sourceScaleNote(first.container)).not.toBeNull();
    first.unmount();

    const second = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 3000, height: 2000 }),
      imageSize: { naturalWidth: 3000, naturalHeight: 2000 },
    });
    await waitFor(() => expect(find(second.container, "outpaint-mode-panel")).not.toBeNull());
    expect(sourceScaleNote(second.container)).not.toBeNull();
  });

  it("G7 6000×1000 ⇒ 档位说明区分长边 8000 原因（不只甩锅短边）", async () => {
    const { container } = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 6000, height: 1000 }),
      imageSize: { naturalWidth: 6000, naturalHeight: 1000 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const scaleNote = find(container, "outpaint-mode-scale-limit-note")?.textContent ?? "";
    expect(scaleNote).toContain("长边尺寸 6000");
    expect(scaleNote).toContain("8000");
    expect(scaleNote).toContain("1.5x");
  });

  it("G8 100×2667 ⇒ 3x 名义长边 8001，但 8 对齐真实输出正好 8000 ⇒ 3x 必须可点", async () => {
    // 【改坏了它会怎么红】把判限换回名义值 `baseLongestPx * scale > 8000` ⇒ 3x 被禁，
    // 下面「3x 可点」当场红。这一格就是 G8「用缩放后真实输出判限」的判别用例。
    const { container } = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 100, height: 2667 }),
      imageSize: { naturalWidth: 100, naturalHeight: 2667 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const select = find(container, "outpaint-mode-scale") as HTMLSelectElement;
    const options = Array.from(select.options);
    expect(options.find((option) => option.value === "3")?.disabled).toBe(false);
    expect(options.find((option) => option.value === "4")?.disabled).toBe(true);
  });

  it("G5 节点声明 1024×768、真实 3000×2000 ⇒ 按真实尺寸显示已缩（不许信声明）", async () => {
    // 【改坏了它会怎么红】把量尺寸改回「有声明就用声明」⇒ 读数停在 1024×768、
    // 已缩提示不出现，两条断言当场红。声明过期正是 G5 要堵的静默错基准。
    const { container } = renderLayer({
      onSubmit: vi.fn(),
      nodes: imageNode({ width: 1024, height: 768 }),
      imageSize: { naturalWidth: 3000, naturalHeight: 2000 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    expect(sourceScaleNote(container)).not.toBeNull();
    expect(sourceScaleNote(container)?.textContent).toContain("已等比缩到 2304×1536");
    expect(targetSizeText(container)).toBe("2304 × 1536");
  });

  it("G5 节点声明了尺寸但真实量图失败 ⇒ 明确失败（不许静默按声明尺寸算）", async () => {
    const onSubmit = vi.fn();
    const failingMeasurePort: OutpaintCompositePort = {
      async loadImage() {
        throw new Error("图打不开");
      },
      createCanvas() {
        throw new Error("量图失败时不该建画布");
      },
    };
    const value: OutpaintModeContextValue = {
      active: {
        nodeId: "img-1",
        sourcePath: "media/a.png",
        sourceName: "一张图",
        onSubmit,
      },
      startOutpaint: vi.fn(),
      cancelOutpaint: vi.fn(),
    };
    const { container } = render(
      <ReactFlowProvider>
        <OutpaintModeProvider value={value}>
          <ReactFlow nodes={imageNode({ width: 1024, height: 768 })} edges={[]} />
          <OutpaintModeOverlay port={failingMeasurePort} />
        </OutpaintModeProvider>
      </ReactFlowProvider>,
    );
    await waitFor(() =>
      expect(find(container, "outpaint-mode-overlay")?.querySelector('[role="alert"]')).not.toBeNull(),
    );
    expect(find(container, "outpaint-mode-overlay")?.textContent).toContain("图打不开");
    expect(find(container, "outpaint-mode-panel")).toBeNull();
    expect(onSubmit).not.toHaveBeenCalled();
  });
});

describe("OutpaintModeOverlay：P-318 扩图提示词", () => {
  it("★ 面板有提示词输入框；填了 ⇒ 层交出的 payload 与请求体都带上（trim）", async () => {
    const onSubmit = vi.fn();
    const { container } = renderLayer({ onSubmit });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());

    const input = find(container, "outpaint-mode-prompt");
    expect(input).not.toBeNull();
    fireEvent.change(input as HTMLElement, { target: { value: "  把海面续成黄昏  " } });
    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as OutpaintConfirmPayload;
    expect(payload.prompt).toBe("把海面续成黄昏");
    // 与 MediaNode 那一跳同形：只把 payload 的字段转交给体构造器。
    const body = buildOutpaintCardBody({ nodeId: "img-1", ...payload });
    expect(body.prompt).toBe("把海面续成黄昏");
  });

  it("★ 留空 ⇒ 请求体不带 prompt 键（模板默认提示词照旧）", async () => {
    const onSubmit = vi.fn();
    const { container } = renderLayer({ onSubmit });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());

    fireEvent.click(find(container, "outpaint-mode-confirm") as HTMLElement);

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as OutpaintConfirmPayload;
    expect(payload.prompt).toBe("");
    const body = buildOutpaintCardBody({ nodeId: "img-1", ...payload });
    expect(body).not.toHaveProperty("prompt");
  });
});

describe("OutpaintModeOverlay：节点上没有宽高时现场量一次", () => {
  it("★ `data.width/height` 缺 ⇒ 用图自己的 naturalWidth/Height 兜", async () => {
    const onSubmit = vi.fn();
    const { container } = renderLayer({
      onSubmit,
      nodes: imageNode({ width: undefined, height: undefined }),
      imageSize: { naturalWidth: 800, naturalHeight: 600 },
    });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    expect(targetSizeText(container)).toBe("800 × 600");
  });
});

describe("OutpaintModeOverlay：Esc 清理与捕获阶段（f6 追加）", () => {
  it("★ 卸载后 Esc 不再触发 onCancel（cleanup 真移除监听）", async () => {
    const { container, cancelOutpaint, unmount } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(cancelOutpaint).toHaveBeenCalledTimes(1);

    unmount();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(cancelOutpaint).toHaveBeenCalledTimes(1);
  });

  it("★ Esc 在捕获阶段接住：document 冒泡监听收不到", async () => {
    const { container, cancelOutpaint } = renderLayer({ onSubmit: vi.fn() });
    await waitFor(() => expect(find(container, "outpaint-mode-panel")).not.toBeNull());
    const prompt = find(container, "outpaint-mode-prompt") as HTMLTextAreaElement | null;
    expect(prompt).not.toBeNull();

    const bubbleListener = vi.fn();
    document.addEventListener("keydown", bubbleListener);
    try {
      fireEvent.keyDown(prompt as HTMLTextAreaElement, { key: "Escape" });
    } finally {
      document.removeEventListener("keydown", bubbleListener);
    }

    expect(cancelOutpaint).toHaveBeenCalledTimes(1);
    expect(bubbleListener).not.toHaveBeenCalled();
  });
});
