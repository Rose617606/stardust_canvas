/** 参数 schema 与「选模型」**共用同一条清单请求**（P-461-B C7）。
 *
 * e1 拍板：接受懒取、**不新增 Provider/请求**；参数区复用 `MediaNode` 详细编辑打开时
 * 已有的 `listWorkflows`。本文件钉三件事：
 * 1. 开详细编辑只发**一次**清单请求；
 * 2. 同一份返回里带 `paramSchema` 的行，既给「选模型」用，也给参数区用；
 * 3. 没带 schema 的行照常出现在模型清单里，参数区回落旧表（不崩、不空）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import paramSchemaViewsJson from "../../../tests/fixtures/param_schema_views.json";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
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
import type { WorkflowOption } from "../canvas/generationTaskApi";
import { readParamSchema, type ParamSchemaView } from "../canvas/paramSchema";
import { CARD_MODEL_CHIP_TESTID } from "./CardModelSelect";
import { createAssetIndexStore, setAssetIndexStore } from "../tags/assetIndex";

afterEach(cleanup);
beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
});

const fixture = paramSchemaViewsJson as unknown as {
  localH3T2V: Record<string, unknown>;
};

function h3View(): ParamSchemaView {
  const view = readParamSchema(fixture.localH3T2V);
  if (view === null) throw new Error("H3 夹具 schema 应当可解析");
  return view;
}

function nodeProps(data: Record<string, unknown>): NodeProps<CanvasFlowNode> {
  return {
    id: "card-7",
    type: "video",
    data,
    selected: false,
    position: { x: 0, y: 0 },
    positions: { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function okSync(): GenerateSyncResult {
  return { ok: true, nodeId: "run", executionId: "exec-1", plan: {} };
}

function fakeClient(): GenerationClient {
  return {
    generateImage: vi.fn(async () => okSync()),
    submitImage: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "image",
    })),
    generateVideo: vi.fn(async () => okSync()),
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
  };
}

function fakeStatusClient(): ExecuteGroupClient {
  return {
    executeGroup: vi.fn(async () => {
      throw new Error("executeGroup is not part of the card path");
    }),
    getExecutionStatus: vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "running",
        completed: 0,
        failed: 0,
        pending: 1,
        error_message: null,
      }),
    ),
  };
}

function renderCard(
  workflows: WorkflowOption[],
  data: Record<string, unknown> = { model_id: "h3_t2v", prompt: "落日书店", name: "H3 卡" },
) {
  const update = vi.fn<UpdateNodeDataFn>(() => true);
  render(
    <GenerateClientProvider value={fakeClient()}>
      <ExecuteGroupClientProvider value={fakeStatusClient()}>
        <NodeDataWriteProvider value={update}>
          <WorkflowListProvider value={async () => workflows}>
            <ReactFlowProvider>
              <MediaNode {...nodeProps(data)} />
            </ReactFlowProvider>
          </WorkflowListProvider>
        </NodeDataWriteProvider>
      </ExecuteGroupClientProvider>
    </GenerateClientProvider>,
  );
  openMediaDetail();
  return update;
}

describe("参数 schema 复用详细编辑的清单请求", () => {
  it("★ 打开详细编辑只发一次清单请求；同一行同时喂「选模型」与参数区", async () => {
    const listWorkflows = vi.fn(async () => [
      {
        workflowId: "h3_t2v",
        displayName: "H3 文生视频",
        mediaType: "video",
        paramSchema: h3View(),
      } satisfies WorkflowOption,
    ]);
    render(
      <GenerateClientProvider value={fakeClient()}>
        <ExecuteGroupClientProvider value={fakeStatusClient()}>
          <NodeDataWriteProvider value={vi.fn<UpdateNodeDataFn>(() => true)}>
            <WorkflowListProvider value={listWorkflows}>
              <ReactFlowProvider>
                <MediaNode
                  {...nodeProps({ model_id: "h3_t2v", prompt: "落日书店", name: "H3 卡" })}
                />
              </ReactFlowProvider>
            </WorkflowListProvider>
          </NodeDataWriteProvider>
        </ExecuteGroupClientProvider>
      </GenerateClientProvider>,
    );
    openMediaDetail();

    await waitFor(() =>
      expect(screen.getByTestId("canvas-card-params-megapixels")).toBeInTheDocument(),
    );
    expect(listWorkflows).toHaveBeenCalledTimes(1);
    // 同一份清单也喂了「选模型」那一格（显示名来自这条行）。
    const chip = screen.getByTestId(CARD_MODEL_CHIP_TESTID);
    expect(chip).toHaveTextContent("H3 文生视频");
  });

  it("没带 schema 的行照常进模型清单；参数区回落旧表（不出清晰度）", async () => {
    const update = renderCard([
      {
        workflowId: "h3_t2v",
        displayName: "H3 旧行",
        mediaType: "video",
      },
    ]);
    await waitFor(() =>
      expect(screen.getByTestId("canvas-card-params-aspect-ratio")).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("canvas-card-params-megapixels")).toBeNull();
    expect(screen.getByTestId("canvas-card-params-seed")).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });

  it("点「选模型」不会额外发请求（清单已到手，复用缓存）", async () => {
    const listWorkflows = vi.fn(async () => [
      {
        workflowId: "h3_t2v",
        displayName: "H3 文生视频",
        mediaType: "video",
        paramSchema: h3View(),
      } satisfies WorkflowOption,
    ]);
    render(
      <GenerateClientProvider value={fakeClient()}>
        <ExecuteGroupClientProvider value={fakeStatusClient()}>
          <NodeDataWriteProvider value={vi.fn<UpdateNodeDataFn>(() => true)}>
            <WorkflowListProvider value={listWorkflows}>
              <ReactFlowProvider>
                <MediaNode
                  {...nodeProps({ model_id: "h3_t2v", prompt: "落日书店", name: "H3 卡" })}
                />
              </ReactFlowProvider>
            </WorkflowListProvider>
          </NodeDataWriteProvider>
        </ExecuteGroupClientProvider>
      </GenerateClientProvider>,
    );
    openMediaDetail();
    await waitFor(() =>
      expect(screen.getByTestId("canvas-card-params-megapixels")).toBeInTheDocument(),
    );

    const chip = screen.getByTestId(CARD_MODEL_CHIP_TESTID);
    await waitFor(() => expect(chip.getAttribute("aria-expanded")).not.toBeNull());
    fireEvent.click(chip);
    expect(listWorkflows).toHaveBeenCalledTimes(1);
  });
});
