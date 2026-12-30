/** 画布说明书入口 —— **撤除钉子**（2026-10-30 用户令「帮助 和文件 按钮都拿掉吧 保持简洁」
 * ＋「相应的功能在其他地方都有」）。
 *
 * 本文件钉的是**反方向**：画布上不再有 `HelpButton`，因此 `canvas.help.trigger` 与画布这份
 * `shortcuts.panel` 都不存在。帮助功能仍在别处：
 * - 顶栏「支持」→ 使用说明（`shell/TopbarSupportMenu.tsx` 以 `instanceId="topbar"` 挂同一份
 *   `HelpPanel`，面板 id 带 `.topbar` 后缀）；
 * - 偏好页「帮助与支持」小节走同一条支持面板通道。
 * 面板自身行为在 `help/HelpPanel.test.tsx` 单独钉——本文件不重复那一层。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

const HELP_TRIGGER_SELECTOR = '[data-action-ui-id="canvas.help.trigger"]';
const HELP_PANEL_SELECTOR = '[data-action-ui-id="shortcuts.panel"]';
const TOOL_DOCK_TRIGGER_SELECTOR = '[data-action-ui-id="canvas.tool-dock-trigger"]';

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
});

afterEach(cleanup);

describe("画布不再挂帮助入口", () => {
  it("画布上没有帮助钮，也没有画布这份说明书面板", async () => {
    const container = renderCanvas();
    // 等画布首帧（底栏工具条在）再断言，避免拿"还没画"当"没有"。
    await waitFor(() => expect(container.querySelector(TOOL_DOCK_TRIGGER_SELECTOR)).not.toBeNull());
    expect(container.querySelector(HELP_TRIGGER_SELECTOR)).toBeNull();
    expect(document.querySelector(HELP_PANEL_SELECTOR)).toBeNull();
  });
});
