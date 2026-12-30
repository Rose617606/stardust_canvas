/** 详细编辑里的「选模型」与「单张生成」（用户令 2026-11-11 收口 ×N）。
 *
 * 钉的是两类判据：
 * 1. **按状态过滤**：空白卡列 t2i（flux3_klein_t2i）、有源图的图片卡列 i2i（qwen_image_edit）；
 * 2. **单张收口**：详细编辑里**没有**生成数量控件（×2/×3/×4 已按用户令移除）；
 *    点一次生成只发一发、体里不带 count、filename 不带序号；在途连点不发第二发；
 *    `NODE_EXECUTING`（同卡另有在跑，后端 B 防御）按码翻中文、英文内部句不上屏。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
  GenerateApiError,
  GenerateClientProvider,
  type GenerationClient,
  type GenerateSyncResult,
} from "../generation/generationApi";
import {
  ExecuteGroupClientProvider,
  type ExecuteGroupClient,
  type GroupExecutionStatusResult,
} from "./groupExecutionApi";
import { NodeDataWriteProvider, type UpdateNodeDataFn } from "../canvas/nodeDataWrite";
import { WorkflowListProvider } from "./workflowListApi";
import {
  CARD_MODEL_CHIP_TESTID,
  CARD_MODEL_ERROR_TESTID,
  CARD_MODEL_LIST_TESTID,
  cardModelOptionTestId,
} from "./CardModelSelect";
import { createAssetIndexStore, setAssetIndexStore } from "../tags/assetIndex";

afterEach(cleanup);
beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "card-7",
    type: overrides.type ?? "image",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function okSync(executionId: string): GenerateSyncResult {
  return { ok: true, nodeId: `card-run-${executionId}`, executionId, plan: {} };
}

function fakeClient(overrides: Partial<GenerationClient> = {}): GenerationClient {
  return {
    generateImage: vi.fn(async () => okSync("exec-1")),
    submitImage: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "image",
    })),
    generateVideo: vi.fn(async () => okSync("exec-v1")),
    submitVideo: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "video",
    })),
    generateSpeech: vi.fn(async () => ({ ok: true as const, path: "a.mp3", duration: 1 })),
    submitSpeech: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "speech",
    })),
    ...overrides,
  };
}

function fakeStatusClient(
  getExecutionStatus: ExecuteGroupClient["getExecutionStatus"] = vi.fn(
    async (): Promise<GroupExecutionStatusResult> => ({
      status: "running",
      completed: 0,
      failed: 0,
      pending: 1,
      error_message: null,
    }),
  ),
): ExecuteGroupClient {
  return {
    executeGroup: vi.fn(async () => {
      throw new Error("executeGroup is not part of the card path");
    }),
    getExecutionStatus,
  };
}

const WORKFLOWS = [
  { workflowId: "flux3_klein_t2i", displayName: "FLUX3 文生图", mediaType: "image" },
  { workflowId: "qwen_image_edit", displayName: "Qwen 图片编辑", mediaType: "image" },
  { workflowId: "h3_t2v", displayName: "H3 文生视频", mediaType: "video" },
  { workflowId: "flashvsr_upscale", displayName: "FlashVSR 超分", mediaType: "video" },
];

function renderCard(
  element: React.ReactElement,
  client: GenerationClient,
  updateNodeData: UpdateNodeDataFn = vi.fn(() => true),
  workflows: () => Promise<typeof WORKFLOWS> = async () => WORKFLOWS,
) {
  render(
    <GenerateClientProvider value={client}>
      <ExecuteGroupClientProvider value={fakeStatusClient()}>
        <NodeDataWriteProvider value={updateNodeData}>
          <WorkflowListProvider value={workflows}>
            <ReactFlowProvider>{element}</ReactFlowProvider>
          </WorkflowListProvider>
        </NodeDataWriteProvider>
      </ExecuteGroupClientProvider>
    </GenerateClientProvider>,
  );
  openMediaDetail();
}

async function openModelPanel(): Promise<HTMLElement> {
  const chip = screen.getByTestId(CARD_MODEL_CHIP_TESTID);
  // 清单是异步拉的：`canOpen` 之前 chip 的 `aria-expanded` 是 undefined（点了不开列表）。
  await waitFor(() => expect(chip.getAttribute("aria-expanded")).not.toBeNull());
  fireEvent.click(chip);
  return screen.findByTestId(CARD_MODEL_LIST_TESTID);
}

/** 列表里真实可点的模型 id（`canvas-card-model-option-<id>`）。 */
function listOptionIds(): string[] {
  return Array.from(document.querySelectorAll('[data-testid^="canvas-card-model-option-"]'))
    .map((element) => element.getAttribute("data-testid") ?? "")
    .map((testId) => testId.replace("canvas-card-model-option-", ""));
}

async function pickModel(workflowId: string): Promise<void> {
  await openModelPanel();
  fireEvent.click(screen.getByTestId(cardModelOptionTestId(workflowId)));
}

/** 详细编辑里已收口的数量控件：任何 `media-node-generate-count-*` 都不该存在。 */
function generateCountControls(): Element[] {
  return Array.from(
    document.querySelectorAll('[data-testid^="media-node-generate-count-"]'),
  );
}

const TASK_CARD = { name: "卡", model_id: "flux3_klein_t2i", prompt: "落日书店" };

describe("选模型：按卡状态过滤（t2i / i2i）", () => {
  it("空白图片卡 ⇒ 只列 t2i（flux3_klein_t2i）；i2i 与视频行不出现", async () => {
    renderCard(
      <MediaNode {...nodeProps({ type: "image", data: { name: "空白图" } })} />,
      fakeClient(),
    );
    await openModelPanel();
    const values = listOptionIds();
    expect(values).toContain("flux3_klein_t2i");
    expect(values).not.toContain("qwen_image_edit");
    expect(values).not.toContain("h3_t2v");
  });

  it("已放图的图片卡 ⇒ 只列 i2i（qwen_image_edit）；t2i 不出现", async () => {
    renderCard(
      <MediaNode
        {...nodeProps({ type: "image", data: { name: "有图", path: "media/a.png" } })}
      />,
      fakeClient(),
    );
    await openModelPanel();
    const values = listOptionIds();
    expect(values).toContain("qwen_image_edit");
    expect(values).not.toContain("flux3_klein_t2i");
  });

  it("选中模型 ⇒ 写回节点 data.model_id（与提示词同一条写口）", async () => {
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    renderCard(
      <MediaNode {...nodeProps({ type: "image", data: { name: "有图", path: "media/a.png" } })} />,
      fakeClient(),
      updateNodeData,
    );
    await pickModel("qwen_image_edit");
    expect(updateNodeData).toHaveBeenCalledWith("card-7", { model_id: "qwen_image_edit" });
  });

  it("清单拉取失败 ⇒ 原话上屏（role=alert），不静默", async () => {
    renderCard(
      <MediaNode {...nodeProps({ type: "image", data: { name: "有图", path: "media/a.png" } })} />,
      fakeClient(),
      vi.fn(() => true),
      async () => {
        throw new Error("workflows 503");
      },
    );
    const error = await screen.findByTestId(CARD_MODEL_ERROR_TESTID);
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("workflows 503");
  });
});

describe("单张生成：无数量控件、每次只发一发", () => {
  function clickGenerate(): void {
    fireEvent.click(screen.getByTestId("media-node-generate"));
  }

  it("任务卡：详细编辑里没有「生成数量」与 ×2/×3/×4 控件", () => {
    renderCard(<MediaNode {...nodeProps({ data: TASK_CARD })} />, fakeClient());
    expect(generateCountControls()).toHaveLength(0);
    expect(screen.queryByText("生成数量")).toBeNull();
    expect(screen.getByTestId("media-node-generate")).toBeTruthy();
  });

  it("空白卡：数量控件同样不存在（未选模型只留说明）", () => {
    renderCard(
      <MediaNode {...nodeProps({ data: { name: "空白图" } })} />,
      fakeClient(),
    );
    expect(generateCountControls()).toHaveLength(0);
    expect(screen.getByTestId("media-node-generate-hint")).toBeTruthy();
  });

  it("点一次生成只发一发：体里无 count、filename 不带序号", async () => {
    const client = fakeClient();
    renderCard(<MediaNode {...nodeProps({ data: TASK_CARD })} />, client);
    clickGenerate();

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.filename).toBe("img2image-card-7");
    expect(body).not.toHaveProperty("count");
  });

  it("在途连点两下只发一发（重入闸，按钮 disabled 之外的兜底）", async () => {
    const client = fakeClient();
    renderCard(<MediaNode {...nodeProps({ data: TASK_CARD })} />, client);
    clickGenerate();
    clickGenerate();

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    // 再等一拍，确认没有迟到的第二发。
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(client.generateImage).toHaveBeenCalledTimes(1);
  });

  it("P-487 K3b 绕过 disabled 的同拍双击仍只发一发", async () => {
    // 既有「在途连点」用例走 fireEvent：第一击后按钮已 disabled，第二击根本没进 onClick，
    // 所以删掉 generateInflight.current / submitting / polling 两道闸它仍绿。这里用
    // dispatchEvent 绕过 disabled，在同一个 act 里连发两次，真正咬住重入闸。
    const client = fakeClient();
    renderCard(<MediaNode {...nodeProps({ data: TASK_CARD })} />, client);
    const button = screen.getByTestId("media-node-generate");

    await act(async () => {
      button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(client.generateImage).toHaveBeenCalledTimes(1);
  });

  it("P-487 防御：单发撞 NODE_EXECUTING（同卡另有在跑）⇒ 中文原因上屏，英文不上屏", async () => {
    // 收口 ×N 后 UI 不再制造同卡并发；但同一张卡可能在另一个窗口/会话里正在跑，
    // 后端 B 拒绝仍在。这里按码翻中文，后端换回英文原句也不许端上屏。
    const client = fakeClient({
      generateImage: vi.fn(async () => {
        throw new GenerateApiError(
          400,
          "NODE_EXECUTING",
          "Node card-7 is already executing (executionId=exec-1). Wait for the current run to finish or cancel via chat stop.",
        );
      }),
    });
    renderCard(<MediaNode {...nodeProps({ data: TASK_CARD })} />, client);
    clickGenerate();

    const note = await screen.findByTestId("media-node-generate-note");
    expect(note.getAttribute("role")).toBe("alert");
    expect(note.textContent).toContain("正在生成中");
    expect(note.textContent).not.toContain("already executing");
    expect(note.textContent).not.toContain("Node ");
    // 失败后「生成」按钮恢复可点：等当前那次结束后用户能从这里重试。
    expect(screen.getByTestId("media-node-generate")).not.toBeDisabled();
  });
});
