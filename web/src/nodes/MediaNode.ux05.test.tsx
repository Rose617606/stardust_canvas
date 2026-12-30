/** UX-05「媒体详细编辑：看着媒体编辑」（2026-11-02，审计 §5.3）。
 *
 * 钉五件（红测先写）：
 * 1. 媒体预览固定在左栏：图片可放大、视频可播放、音频波形在预览位；
 * 2. 桌面双栏（≥960px）、窄屏单列——布局容器带响应式类，预览列在参数列之前；
 * 3. 空白卡预览位给真实空态（不画假媒体）；「本卡素材」区不画（P-458 2026-11-07
 *    去掉空白卡的「选择文件」入口——各生成模式的素材选择已覆盖，这枚是重复入口）；
 * 4. 底栏统一：状态与校验在左、数量与主操作在右（`data-slot="status"` / `"actions"`）；
 * 5. 对话框桌面宽档 1080px（原 720px 单列档作废，审计 §5.3「960–1080px 双栏」）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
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
  const view = render(
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
  openMediaDetail();
  return view;
}

describe("UX-05 预览位：媒体在左栏可见", () => {
  it("图片卡（有 path）⇒ 预览列里有一张真图片（src 指向该文件）", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const column = screen.getByTestId("media-node-detail-preview-column");
    const image = within(column).getByTestId(
      "media-node-detail-preview-element",
    ) as HTMLImageElement;
    expect(image.tagName).toBe("IMG");
    expect(image.getAttribute("src") ?? "").toContain("media/a.png");
  });

  it("★ H17：详情预览一次失败 ⇒ 卡面与详情同时进失败态（同一 loadState）", () => {
    const { container } = renderCard(
      <MediaNode
        {...nodeProps({ type: "image", data: { name: "图", path: "media/missing.png" } })}
      />,
    );
    const previewColumn = screen.getByTestId("media-node-detail-preview-column");
    fireEvent.error(within(previewColumn).getByTestId("media-node-detail-preview-element"));

    // 同一个 state 驱动两处：详情窗撤坏图，卡面也换失败兜底＋提示。
    expect(
      within(previewColumn).queryByTestId("media-node-detail-preview-element"),
    ).toBeNull();
    expect(screen.getByTestId("media-node-detail-preview-failed")).toHaveTextContent(
      "预览不可用",
    );
    expect(screen.getByTestId("media-node-media-load-hint")).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("★ H17：卡面一次失败 ⇒ 详情预览同时进失败态（反方向也同一源）", () => {
    const { container } = renderCard(
      <MediaNode
        {...nodeProps({ type: "image", data: { name: "图", path: "media/missing.png" } })}
      />,
    );
    const previewColumn = screen.getByTestId("media-node-detail-preview-column");
    fireEvent.error(container.querySelector("img") as Element);

    expect(screen.getByTestId("media-node-detail-preview-failed")).toHaveTextContent(
      "预览不可用",
    );
    expect(
      within(previewColumn).queryByTestId("media-node-detail-preview-element"),
    ).toBeNull();
    expect(screen.getByTestId("media-node-media-load-hint")).toBeInTheDocument();
  });

  it("★ H16：点详情预览图 ⇒ 放大层出现；点关闭钮可关（渲染级）", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const preview = within(screen.getByTestId("media-node-detail-preview-column"))
      .getByTestId("media-node-detail-preview-element");
    // 点前没有层；断的是“点击之后出现了什么”，不是“组件渲染了什么”。
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
    fireEvent.click(preview);
    const lightbox = screen.getByTestId("media-node-image-lightbox");
    expect(lightbox.querySelector("img")?.getAttribute("src") ?? "").toContain("media/a.png");
    // 关闭路径也要通：点关闭钮 ⇒ 层从 DOM 撤下。
    fireEvent.click(screen.getByTestId("media-node-image-lightbox-close"));
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
  });

  it("视频卡（有 path）⇒ 预览列里是带 controls 的视频（可播放）", () => {
    renderCard(
      <MediaNode
        {...nodeProps({ type: "video", data: { name: "视频", path: "media/v.mp4" } })}
      />,
    );
    const column = screen.getByTestId("media-node-detail-preview-column");
    const video = within(column).getByTestId(
      "media-node-detail-preview-element",
    ) as HTMLVideoElement;
    expect(video.tagName).toBe("VIDEO");
    expect(video.hasAttribute("controls")).toBe(true);
  });

  it("音频卡 ⇒ 波形舞台在预览列（且全窗只有一份，不重复渲染）", () => {
    renderCard(
      <MediaNode
        {...nodeProps({ type: "audio", data: { name: "音频", path: "media/c.mp3" } })}
      />,
    );
    const column = screen.getByTestId("media-node-detail-preview-column");
    expect(within(column).getByTestId("media-node-audio-stage-detail")).toBeTruthy();
    // 全文档只此一份（卡面那份 testid 无 -detail 后缀，不冲突）。
    expect(screen.getAllByTestId("media-node-audio-stage-detail")).toHaveLength(1);
  });

  it("空白图片卡 ⇒ 预览位给真实空态；「本卡素材」区整块不画（P-458）", () => {
    renderCard(<MediaNode {...nodeProps({ data: { name: "空白图" } })} />);
    const column = screen.getByTestId("media-node-detail-preview-column");
    const emptyText = within(column).getByTestId(
      "media-node-detail-preview-empty",
    ).textContent;
    expect(emptyText).toContain("还没有素材");
    // P-458b：空态文案不许再指向已删入口（「本卡素材」区与右侧选文件入口在 P-458 已移除），
    // 否则文案教用户点一个不存在的按钮——这是本笔自己的回归。
    expect(emptyText).not.toContain("卡片素材");
    expect(emptyText).not.toContain("右侧");
    // P-458：空白卡不再画「本卡素材」区（连空行都不留），选文件入口一并消失。
    expect(screen.queryByTestId("media-node-detail-section-asset")).toBeNull();
    expect(screen.queryByTestId("media-node-file-picker")).toBeNull();
  });

  it("有素材时文件名仍在本卡素材区（预览与文件名各就各位）", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const assetSection = screen.getByTestId("media-node-detail-section-asset");
    expect(within(assetSection).getByTestId("media-node-detail-asset-path").textContent).toBe(
      "a.png",
    );
  });
});

describe("UX-05 布局：桌面双栏、窄屏单列", () => {
  it("布局容器带 flex-col 与 ≥960px 才横排的响应式类；预览列在参数列之前", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const layout = screen.getByTestId("media-node-detail-layout");
    expect(layout.className).toContain("flex-col");
    expect(layout.className).toContain("min-[960px]:flex-row");
    const children = Array.from(layout.children).map((element) =>
      element.getAttribute("data-testid"),
    );
    expect(children[0]).toBe("media-node-detail-preview-column");
    expect(children[1]).toBe("media-node-detail-body");
    const previewColumn = screen.getByTestId("media-node-detail-preview-column");
    expect(previewColumn.className).toContain("min-[960px]:w-[42%]");
  });

  it("对话框桌面宽档 1080px（原 720px 单列档作废）", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const dialog = screen.getByTestId("media-node-detail-dialog");
    expect(dialog.className).toContain("w-[min(1080px,calc(100vw-2rem))]");
  });
});

describe("UX-05 底栏：状态在左、主操作在右（数量控件已按用户令 2026-11-11 收口）", () => {
  it("任务卡 ⇒ 底栏有 status 与 actions 两槽，actions 里是生成主钮", () => {
    renderCard(
      <MediaNode
        {...nodeProps({ data: { name: "卡", model_id: "flux3_klein_t2i", prompt: "x" } })}
      />,
    );
    const footer = screen.getByTestId("media-node-detail-footer");
    const status = footer.querySelector('[data-slot="status"]');
    const actions = footer.querySelector('[data-slot="actions"]');
    expect(status).not.toBeNull();
    expect(actions).not.toBeNull();
    expect(
      (actions as HTMLElement).querySelector('[data-testid="media-node-generate"]'),
    ).not.toBeNull();
    expect(
      footer.querySelectorAll('[data-testid^="media-node-generate-count-"]'),
    ).toHaveLength(0);
  });

  it("未选模型 ⇒ 缺项说明在左槽（写明缺什么），不在右槽", () => {
    renderCard(<MediaNode {...nodeProps({ data: { name: "空白图" } })} />);
    const footer = screen.getByTestId("media-node-detail-footer");
    const status = footer.querySelector('[data-slot="status"]') as HTMLElement;
    expect(
      within(status).getByTestId("media-node-generate-hint").textContent,
    ).toContain("选一个工作流");
    const actions = footer.querySelector('[data-slot="actions"]') as HTMLElement;
    expect(within(actions).queryByTestId("media-node-generate-hint")).toBeNull();
  });
});
