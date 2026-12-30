/** 画布上的 LUT 库与 水印设置入口（2026-10-30 起都在底部「画布工具」清单里）—— 集成测（2026-10-11 链A·包A11）。
 *
 * 钉的是**挂点这一跳**：两件都不再常驻画布（左上 / 右下），改从底部「画布工具」菜单点开。
 * 两件各自的行为层在 `luts/LutLibraryEntry.test.tsx`（3 格）／
 * `canvas/WatermarkChip.test.tsx`（12 格）单钉过——本文件不重复那一层。
 *
 * ## ★ 不覆盖（登记）
 *
 * - **真浏览器没验**：命中测试 / 浮层盖没盖住画布 / 与右下角别的浮层（建组提示等）
 *   会不会叠——要 5173 ＋ 8001 两个服务，本文件是 DOM 事件级；
 * - **`localStorage` 那份落盘值**不在这：见 `WatermarkChip.test.tsx` 那一组。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { CanvasView } from "./CanvasView";
import {
  CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID,
  CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID,
  CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID,
} from "./canvasToolDockConstants";
import { LUT_ENTRY_LABEL } from "../luts/LutLibraryEntry";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

function emptyCanvas(): CanvasFile {
  return { version: 1, mode: "workflow", nodes: [], edges: [] };
}

function makeClient(initial: CanvasFile): CanvasDocumentClient {
  return {
    getCanvas: vi.fn(async () => structuredClone(initial)),
    saveCanvas: vi.fn(async (): Promise<SaveResult> => ({ ok: true })),
  };
}

function noopCreateTextNode(): CreateTextNodeFn {
  return vi.fn<CreateTextNodeFn>(async () => ({
    nodeId: "nobody",
    assetId: "nobody",
    path: "nobody.md",
    contentLength: 1,
    created: true,
  }));
}

function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

function renderCanvas(): HTMLElement {
  const { container } = render(
    <CanvasView
      registry={registerDefaultNodes(new NodeRegistry())}
      client={makeClient(emptyCanvas())}
      createTextNode={noopCreateTextNode()}
      generationTaskClient={noopGenerationTaskClient()}
    />,
  );
  return container;
}

beforeEach(() => {
  installLayoutShim();
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("画布上的 LUT 库入口", () => {
  it("左上角不再常驻（2026-10-30 用户令：移到「画布工具」清单里）；挂载期不拉列表", async () => {
    renderCanvas();
    // 等画布首帧（底栏工具条在）再断言，避免拿"还没画"当"没有"。
    await waitFor(() => {
      expect(
        document.querySelector(`[data-action-ui-id="${CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID}"]`),
      ).not.toBeNull();
    });
    // 2026-10-30 同一批用户令：左上「文件／帮助」也撤了——这一排彻底没有常驻入口。
    expect(document.querySelector('[data-action-ui-id="canvas.help.trigger"]')).toBeNull();
    expect(screen.queryByTestId("canvas-files-launcher")).toBeNull();
    // 常驻入口的两枚锚都不在了：钮（testid）与埋点名。
    expect(screen.queryByTestId("lut-library-entry")).toBeNull();
    expect(document.querySelector('[data-action-ui-id="color-adjust.lut-library-entry"]')).toBeNull();
    expect(screen.queryByTestId("lut-library-panel")).toBeNull();
  });

  it("从底部「画布工具」→「LUT 库」点开 ⇒ 库面板上屏（挂载期不发请求，点开才拉）", async () => {
    renderCanvas();
    const trigger = await waitFor(() => {
      const element = document.querySelector(
        `[data-action-ui-id="${CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID}"]`,
      );
      expect(element).not.toBeNull();
      return element as HTMLElement;
    });
    expect(screen.queryByTestId("lut-library-panel")).toBeNull();

    // 键盘路径与仓里先例一致：Radix 菜单认 Enter。
    fireEvent.keyDown(trigger, { key: "Enter" });
    const item = await waitFor(() => {
      const element = document.querySelector(
        `[data-action-ui-id="${CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID}"]`,
      );
      expect(element).not.toBeNull();
      return element as HTMLElement;
    });
    expect(item.textContent).toContain(LUT_ENTRY_LABEL);

    fireEvent.click(item);

    // 浮层走 `DialogPortal` ⇒ 落在 `document.body` 上（不在 render 的 container 里）。
    expect(await screen.findByTestId("lut-library-panel")).toBeInTheDocument();
  });
});

describe("画布上的水印设置入口", () => {
  it("右下角不再常驻水印 chip（2026-10-30 用户令：移到「画布工具」清单里）", async () => {
    renderCanvas();
    // 等画布首帧（底栏工具条在）再断言，避免拿"还没画"当"没有"。
    await waitFor(() => {
      expect(
        document.querySelector(`[data-action-ui-id="${CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID}"]`),
      ).not.toBeNull();
    });
    expect(screen.queryByTestId("canvas-watermark-settings")).toBeNull();
    expect(document.querySelector('[data-action-ui-id="canvas.watermark-settings"]')).toBeNull();
    expect(document.querySelector('[data-canvas-corner="bottom-right"]')).toBeNull();
  });

  it("从底部「画布工具」→「水印设置」点开 ⇒ 水印面板上屏", async () => {
    renderCanvas();
    const trigger = await waitFor(() => {
      const element = document.querySelector(
        `[data-action-ui-id="${CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID}"]`,
      );
      expect(element).not.toBeNull();
      return element as HTMLElement;
    });
    expect(screen.queryByTestId("watermark-panel")).toBeNull();

    fireEvent.keyDown(trigger, { key: "Enter" });
    const item = await waitFor(() => {
      const element = document.querySelector(
        `[data-action-ui-id="${CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID}"]`,
      );
      expect(element).not.toBeNull();
      return element as HTMLElement;
    });
    expect(item.textContent).toContain("水印设置");

    fireEvent.click(item);

    expect(await screen.findByTestId("watermark-panel")).toBeInTheDocument();
  });
});
