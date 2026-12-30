/** 「详细编辑」窗的分区与两处体验修正（用户令 2026-10-30 第二/三轮）。
 *
 * 钉三件：
 * 1. 分区顺序＝本卡素材 / 工作流与参数 / 提示词 / 生成 / 编辑工具（**没有标签区**——
 *    用户 2026-10-30：「内部不要标签按钮 多余」；卡面标签入口保持原样）；
 * 2. 未选模型时「生成」区**不许整块消失**：有一行说明 ＋ 数量档位预览（禁用）；
 * 3. 窗内滚动保留（`overflow-y-auto`），宽度/居中不变（DialogContent 仍 720px 档）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";

afterEach(cleanup);

beforeEach(() => {
  HTMLMediaElement.prototype.play = vi.fn(async () => {});
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "m1",
    type: overrides.type ?? "image",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function renderCard(element: React.ReactElement) {
  render(
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
  openMediaDetail();
}

const SECTION_IDS = [
  "media-node-detail-section-asset",
  "media-node-detail-section-model",
  "media-node-detail-section-prompt",
  "media-node-detail-section-generate",
  "media-node-detail-section-tools",
] as const;

describe("详细编辑：分区顺序", () => {
  it("图片卡 ⇒ 素材 / 工作流与参数 / 提示词 / 生成 / 编辑工具（无标签区）", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const body = screen.getByTestId("media-node-detail-body");
    const sections = Array.from(body.querySelectorAll("[data-testid]"))
      .map((element) => element.getAttribute("data-testid") ?? "")
      .filter((id) => id.startsWith("media-node-detail-section-"));
    expect(sections).toEqual([...SECTION_IDS]);
    // 图片卡这一格选的是工作流，标题不许再叫「模型」（P-403）。
    expect(
      screen.getByTestId("media-node-detail-section-model").getAttribute("aria-label"),
    ).toBe("工作流与参数");
  });

  it("窗内滚动保留（内容区 overflow-y-auto），对话框桌面宽档 1080px 居中", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    // 内容区走官方 `ScrollArea`（2026-10-30 取 shadcn scroll-area）：滚动在 viewport 上。
    const body = screen.getByTestId("media-node-detail-body");
    expect(body.getAttribute("data-slot")).toBe("scroll-area");
    expect(
      body.querySelector('[data-slot="scroll-area-viewport"]'),
    ).not.toBeNull();
    const dialog = screen.getByTestId("media-node-detail-dialog");
    expect(dialog.className).toContain("h-[min(85vh,760px)]");
    // ★ UX-05（2026-11-02）改写：原断言 `w-[min(720px,…)]` 是单列档，按审计 §5.3
    //   「桌面 960–1080px 双栏」改为 1080px 宽档（窄屏仍靠 calc(100vw-2rem) 收）。
    expect(dialog.className).toContain("w-[min(1080px,calc(100vw-2rem))]");
  });
});

describe("未选模型：生成区不消失（数量档位已按用户令 2026-11-11 收口）", () => {
  function generateCountControls(): Element[] {
    return Array.from(
      document.querySelectorAll('[data-testid^="media-node-generate-count-"]'),
    );
  }

  it("空白图片卡 ⇒ 有一行说明；没有数量控件，生成主钮禁用", () => {
    renderCard(<MediaNode {...nodeProps({ data: { name: "空白图" } })} />);
    const hint = screen.getByTestId("media-node-generate-hint");
    expect(hint.textContent).toContain("选一个工作流后出现生成参数与生成按钮");
    expect(generateCountControls()).toHaveLength(0);
    expect(screen.getByTestId("media-node-generate")).toBeDisabled();
  });

  it("选了模型（任务卡）⇒ 说明消失、生成主钮可点", () => {
    renderCard(
      <MediaNode
        {...nodeProps({ data: { name: "卡", model_id: "flux3_klein_t2i", prompt: "x" } })}
      />,
    );
    expect(screen.queryByTestId("media-node-generate-hint")).toBeNull();
    expect(generateCountControls()).toHaveLength(0);
    expect(screen.getByTestId("media-node-generate")).not.toBeDisabled();
  });

  it("音频卡 ⇒ 不画「选一个工作流」说明与数量控件（它的入口是语音块，不写假话）", () => {
    renderCard(
      <MediaNode {...nodeProps({ type: "audio", data: { name: "音频", path: "media/c.mp3" } })} />,
    );
    expect(screen.queryByTestId("media-node-generate-hint")).toBeNull();
    expect(generateCountControls()).toHaveLength(0);
    // 语音块照旧在「生成」区里。
    expect(screen.getByTestId("media-node-speech-block")).toBeTruthy();
    // 音频卡现在有「模型与参数」区，但内容是**语音模型**（不是媒体工作流）：
    // 不写「选一个工作流后出现生成参数」（那是图片/视频的生成口），也没有数量控件。
    expect(
      screen.getByTestId("media-node-detail-section-model").getAttribute("aria-label"),
    ).toBe("模型与参数");
    expect(screen.getByTestId("speech-model-select")).toBeTruthy();
  });
});

describe("详情窗：没有标签区（用户 2026-10-30「内部不要标签按钮 多余」）", () => {
  it("图片卡详情里既没有标签分区，也没有标签入口/胶囊", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "空白图" } })} />,
    );
    expect(screen.queryByTestId("media-node-detail-section-tags")).toBeNull();
    expect(screen.queryByTestId("media-node-detail-tags")).toBeNull();
    expect(screen.queryByTestId("media-node-tag-disabled")).toBeNull();
    expect(screen.queryByTestId("media-node-detail-tag")).toBeNull();
  });
});
