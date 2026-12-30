/** 视频「生成模式」＋ 空目录态 ＋ 编辑工具说明（2026-10-30 第四轮用户令）。
 *
 * 钉的是用户点得到的那一层：
 * 1. 视频卡「模型与参数」区有三档模式（文生视频 / 首尾帧 / 全能参考），与 `model_id`
 *    一一对应；切换只写 `model_id`，**不清** `image_paths`（不丢用户已选图）；
 * 2. 空目录态要说清原因并给「重试」动作；
 * 3. 编辑工具区写清输入来源（「不使用上方提示词」）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useCallback, useEffect, useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import { GenerateClientProvider, type GenerationClient } from "../generation/generationApi";
import { WorkflowListProvider } from "./workflowListApi";
import {
  CARD_MODEL_EMPTY_TESTID,
  CARD_MODEL_ERROR_TESTID,
  CARD_MODEL_CHIP_TESTID,
} from "./CardModelSelect";
import { imageSpotTestId } from "../canvas/CardImageSpotsControl";
import { createAssetIndexStore, setAssetIndexStore } from "../tags/assetIndex";
import { MEDIA_DETAIL_BODY_TESTID } from "./MediaDetailDialog";

afterEach(cleanup);

beforeEach(() => {
  HTMLMediaElement.prototype.play = vi.fn(async () => {});
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
  setAssetIndexStore(createAssetIndexStore());
});

function fakeClient(): GenerationClient {
  const ok = { ok: true as const, nodeId: "n", executionId: "e", plan: {} };
  return {
    generateImage: vi.fn(async () => ok),
    submitImage: vi.fn(async () => ({ ok: true as const, task_id: "t", status: "p", media_type: "image" })),
    generateVideo: vi.fn(async () => ok),
    submitVideo: vi.fn(async () => ({ ok: true as const, task_id: "t", status: "p", media_type: "video" })),
    generateSpeech: vi.fn(async () => ({ ok: true as const, path: "a.mp3", duration: 1 })),
    submitSpeech: vi.fn(async () => ({ ok: true as const, task_id: "t", status: "p", media_type: "speech" })),
  };
}

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "v1",
    type: overrides.type ?? "video",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

/** 有状态卡：`updateNodeData` 真的合并 data（模式切换后槽位要跟着变）。 */
function StatefulCard({
  initialData,
  workflows,
  nodeType = "video",
}: {
  initialData: Record<string, unknown>;
  workflows: () => Promise<Array<{ workflowId: string; displayName: string; mediaType: string }>>;
  nodeType?: "image" | "video" | "audio";
}) {
  const [data, setData] = useState(initialData);
  const updateNodeData = useCallback((_nodeId: string, patch: Record<string, unknown>) => {
    setData((previous) => ({ ...previous, ...patch }));
    return true;
  }, []);
  const { setNodes } = useReactFlow<CanvasFlowNode>();
  useEffect(() => {
    setNodes([
      {
        id: "v1",
        type: nodeType,
        position: { x: 0, y: 0 },
        positions: { workflow: { x: 0, y: 0 } },
        data,
      } as CanvasFlowNode,
    ]);
  }, [data, nodeType, setNodes]);
  return (
    <NodeDataWriteProvider value={updateNodeData}>
      <GenerateClientProvider value={fakeClient()}>
        <WorkflowListProvider value={workflows}>
          <MediaNode {...nodeProps({ type: nodeType, data })} />
        </WorkflowListProvider>
      </GenerateClientProvider>
    </NodeDataWriteProvider>
  );
}

function renderCard(initialData: Record<string, unknown>, workflows = async () => [
  { workflowId: "h3_t2v", displayName: "H3 文生视频（h3_t2v）", mediaType: "video" },
  { workflowId: "h3_r2v", displayName: "H3 全能参考生视频（r2v）", mediaType: "video" },
]) {
  render(
    <ReactFlowProvider defaultNodes={[]}>
      <StatefulCard initialData={initialData} workflows={workflows} />
    </ReactFlowProvider>,
  );
  openMediaDetail();
}

const MODE_TEXT = "media-node-video-mode-text";
const MODE_KEYFRAMES = "media-node-video-mode-keyframes";
const MODE_REFERENCE = "media-node-video-mode-reference";

describe("视频生成模式：三档与 model_id 一一对应", () => {
  it("空白视频卡 ⇒ 三档都在；未选模型时没有档位被选中", () => {
    renderCard({ name: "片卡" });
    expect(screen.getByTestId(MODE_TEXT)).toBeTruthy();
    expect(screen.getByTestId(MODE_KEYFRAMES)).toBeTruthy();
    expect(screen.getByTestId(MODE_REFERENCE)).toBeTruthy();
    expect(screen.getByTestId(MODE_TEXT).getAttribute("aria-pressed")).toBe("false");
  });

  it("点「文生视频」⇒ model_id=h3_t2v，出现首/尾帧两槽", async () => {
    renderCard({ name: "片卡" });
    fireEvent.click(screen.getByTestId(MODE_TEXT));
    await waitFor(() => expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("首帧"));
    expect(screen.getByTestId(imageSpotTestId(1))).toHaveTextContent("尾帧");
    expect(screen.getByTestId(MODE_TEXT).getAttribute("aria-pressed")).toBe("true");
  });

  it("点「全能参考」⇒ model_id=h3_r2v，出现参考图 1/2/3 三槽", async () => {
    renderCard({ name: "片卡" });
    fireEvent.click(screen.getByTestId(MODE_REFERENCE));
    await waitFor(() =>
      expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("参考图 1"),
    );
    expect(screen.getByTestId(imageSpotTestId(2))).toHaveTextContent("参考图 3");
    expect(screen.getByTestId(MODE_REFERENCE).getAttribute("aria-pressed")).toBe("true");
  });

  it("★ 切模式不清 image_paths：已选的两张图仍在（不换成另一个模型的槽位）", async () => {
    renderCard({
      name: "片卡",
      model_id: "h3_t2v",
      prompt: "x",
      image_paths: ["images/a.png", "images/b.png"],
    });
    // 切到全能参考（3 槽）：前两格仍是原来那两张。
    fireEvent.click(screen.getByTestId(MODE_REFERENCE));
    await waitFor(() =>
      expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("参考图 1"),
    );
    expect(
      (document.querySelector(`[data-testid="${imageSpotTestId(0)}-select"]`) as HTMLSelectElement)
        ?.value ?? "",
    ).toBe("images/a.png");
    expect(
      (document.querySelector(`[data-testid="${imageSpotTestId(1)}-select"]`) as HTMLSelectElement)
        ?.value ?? "",
    ).toBe("images/b.png");
  });

  it("已选 h3_t2v + 有槽值 ⇒ 派生为「首尾帧」档；点「文生视频」也不清槽值", async () => {
    renderCard({
      name: "片卡",
      model_id: "h3_t2v",
      prompt: "x",
      image_paths: ["images/a.png", "images/b.png"],
    });
    await waitFor(() =>
      expect(screen.getByTestId(MODE_KEYFRAMES).getAttribute("aria-pressed")).toBe("true"),
    );
    fireEvent.click(screen.getByTestId(MODE_TEXT));
    await waitFor(() => expect(screen.getByTestId(MODE_TEXT).getAttribute("aria-pressed")).toBe("true"));
    // 槽值还在（用户没说要删）。
    expect(
      (document.querySelector(`[data-testid="${imageSpotTestId(0)}-select"]`) as HTMLSelectElement)
        ?.value ?? "",
    ).toBe("images/a.png");
  });
});

describe("空目录态：说清原因 ＋ 重试", () => {
  it("清单为空 ⇒ 人话原因（含「工作流」）＋ 重试钮", async () => {
    renderCard({ name: "片卡" }, async () => []);
    const empty = await screen.findByTestId(CARD_MODEL_EMPTY_TESTID);
    expect(empty.textContent).toContain("工作流");
    expect(screen.getByTestId("canvas-card-model-retry")).toBeTruthy();
  });

  it("点重试 ⇒ 重新拉清单（调用次数 +1）", async () => {
    const list = vi.fn(async () => []);
    renderCard({ name: "片卡" }, list);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByTestId("canvas-card-model-retry"));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });

  it("清单失败 ⇒ role=alert 原话 ＋ 重试钮", async () => {
    renderCard({ name: "片卡" }, async () => {
      throw new Error("workflows 503");
    });
    const error = await screen.findByTestId(CARD_MODEL_ERROR_TESTID);
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("workflows 503");
    expect(screen.getByTestId("canvas-card-model-retry")).toBeTruthy();
  });
});

describe("编辑工具：写清输入来源", () => {
  it("图片卡详情 ⇒ 一句「上方那格提示词对编辑工具不起作用」＋ 每颗钮的输入说明", () => {
    render(
      <ReactFlowProvider defaultNodes={[]}>
        <StatefulCard
          initialData={{ name: "图", path: "media/a.png" }}
          nodeType="image"
          workflows={async () => [
            { workflowId: "flux3_klein_t2i", displayName: "FLUX3", mediaType: "image" },
            { workflowId: "qwen_image_edit", displayName: "Qwen", mediaType: "image" },
          ]}
        />
      </ReactFlowProvider>,
    );
    openMediaDetail();
    const note = screen.getByTestId("media-node-edit-input-note");
    expect(note.textContent).toContain("上方那格提示词对编辑工具不起作用");
    // ★ P-318：扩图在**模式层里**有自己的提示词框——总句必须把扩图算进"打开的窗里输入"，
    // 不能写成"编辑工具都没有提示词"（与扩图那一半矛盾）。
    expect(note.textContent).toContain("扩图");
    expect(note.textContent).toContain("打开的窗里");
    // ★ P-318：去背是**固定指令**（产品 DTO 只收 image_path/source_node_id/filename，
    // 没有 prompt 落点）——总句要说清它不读上方提示词。
    expect(note.textContent).toContain("去背景");
    expect(note.textContent).toContain("固定指令");
    expect(note.textContent).toContain("不碰提示词");

    // 每颗钮下面那行小字（按钮与说明是同一格里的兄弟）。
    const editInputNote = (op: string): string =>
      screen.getByTestId(`media-node-edit-${op}`).parentElement?.querySelector("span")
        ?.textContent ?? "";
    // 扩图那格要说"能写提示词"（与总句的两半一致）。
    expect(editInputNote("outpaint")).toContain("想写提示词也可以");
    // 去背那格要说"不读取提示词"（固定指令）。
    expect(editInputNote("remove-bg")).toContain("不发提示词");

    // 擦除那颗钮下面写清"打开框选层"。
    expect(screen.getByTestId(MEDIA_DETAIL_BODY_TESTID).textContent).toContain("打开框选层");
    void CARD_MODEL_CHIP_TESTID;
  });
});
