/** 媒体卡详情里的参数区：按 schema 渲染 ＋ 请求体剥内部 id（P-461-B C7）。
 *
 * 钉的是**卡片这一头**：
 * - 清单行未到 ⇒ 骨架屏（不先画旧两格再跳三格）；
 * - 行到 ⇒ H3 三格（宽高比 / 清晰度 / 种子）＋摘要「16:9 ｜ 0.4」；
 * - 点/输 ⇒ 真写回 `data.params`，派生分辨率与警告跟着变；
 * - 生成请求体**不出现 ComfyUI 内部 id**（`115.` / `140:` / `class_type` / `inputs`），
 *   旧原始键不注入（schema 值胜）；
 * - 卡面/非任务卡没有参数区。
 */

import { useState, type ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
import { WorkflowListProvider, type ListWorkflowsFn } from "./workflowListApi";
import type { WorkflowOption } from "../canvas/generationTaskApi";
import { readParamSchema } from "../canvas/paramSchema";
import {
  CARD_PARAMS_CHIP_TESTID,
  CARD_PARAMS_SKELETON_TESTID,
} from "../canvas/CardParamsControl";
import { CARD_MODEL_LOADING_TESTID } from "./CardModelSelect";
import { createAssetIndexStore, setAssetIndexStore } from "../tags/assetIndex";

afterEach(cleanup);
beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
});

const fixture = paramSchemaViewsJson as unknown as {
  localH3T2V: Record<string, unknown>;
};

const H3_SCHEMA = readParamSchema(fixture.localH3T2V);
if (H3_SCHEMA === null) throw new Error("H3 夹具 schema 应当可解析");

const H3_ROW: WorkflowOption = {
  workflowId: "h3_t2v",
  displayName: "H3 文生视频",
  mediaType: "video",
  paramSchema: H3_SCHEMA,
};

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

function okSync(executionId: string): GenerateSyncResult {
  return { ok: true, nodeId: `card-run-${executionId}`, executionId, plan: {} };
}

function fakeClient(): GenerationClient {
  return {
    generateImage: vi.fn(async () => okSync("exec-i1")),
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

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason: unknown) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

interface RenderOptions {
  updateNodeData?: UpdateNodeDataFn;
  nodeData?: Record<string, unknown>;
}

/** 静态挂法（只钉“清单 → 参数区 → 请求体”）。 */
function renderCard(
  listWorkflows: ListWorkflowsFn,
  client: GenerationClient,
  options: RenderOptions = {},
) {
  const updateNodeData = options.updateNodeData ?? vi.fn<UpdateNodeDataFn>(() => true);
  render(
    <GenerateClientProvider value={client}>
      <ExecuteGroupClientProvider value={fakeStatusClient()}>
        <NodeDataWriteProvider value={updateNodeData}>
          <WorkflowListProvider value={listWorkflows}>
            <ReactFlowProvider>
              <MediaNode
                {...nodeProps(
                  options.nodeData ?? {
                    model_id: "h3_t2v",
                    prompt: "落日书店",
                    name: "H3 卡",
                  },
                )}
              />
            </ReactFlowProvider>
          </WorkflowListProvider>
        </NodeDataWriteProvider>
      </ExecuteGroupClientProvider>
    </GenerateClientProvider>,
  );
  openMediaDetail();
  return updateNodeData;
}

/** 带状态的挂法：写回真并进 `node.data` 再重渲（点/输之后派生值跟着变）。 */
function renderStatefulCard(
  listWorkflows: ListWorkflowsFn,
  client: GenerationClient,
  initialData: Record<string, unknown>,
) {
  const update = vi.fn<UpdateNodeDataFn>(() => true);
  function Harness(): ReactElement {
    const [data, setData] = useState(initialData);
    const handleUpdate: UpdateNodeDataFn = (nodeId, patch) => {
      const landed = update(nodeId, patch);
      if (landed) setData((previous) => ({ ...previous, ...patch }));
      return landed;
    };
    return (
      <GenerateClientProvider value={client}>
        <ExecuteGroupClientProvider value={fakeStatusClient()}>
          <NodeDataWriteProvider value={handleUpdate}>
            <WorkflowListProvider value={listWorkflows}>
              <ReactFlowProvider>
                <MediaNode {...nodeProps(data)} />
              </ReactFlowProvider>
            </WorkflowListProvider>
          </NodeDataWriteProvider>
        </ExecuteGroupClientProvider>
      </GenerateClientProvider>
    );
  }
  render(<Harness />);
  openMediaDetail();
  return update;
}

const ASPECT_GROUP = "canvas-card-params-aspect-ratio";
const MEGAPIXELS_INPUT = "canvas-card-params-megapixels";
const SEED_INPUT = "canvas-card-params-seed";

describe("MediaNode：schema 行未到 ⇒ 骨架，不先画旧两格", () => {
  it("★ 清单在途：骨架在、旧宽高比/种子都不出现；行到后换三格", async () => {
    const gate = deferred<WorkflowOption[]>();
    renderCard(() => gate.promise, fakeClient());

    expect(screen.getByTestId(CARD_PARAMS_SKELETON_TESTID)).toBeInTheDocument();
    expect(screen.queryByTestId(ASPECT_GROUP)).toBeNull();
    expect(screen.queryByTestId(SEED_INPUT)).toBeNull();
    expect(screen.queryByTestId("canvas-card-params")).toBeNull();
    // ★ blocker ②：加载中不得把空表误报成「没有可选的工作流」，也不给重试。
    expect(screen.queryByText(/没有可选的工作流/)).toBeNull();
    expect(screen.queryByTestId("canvas-card-model-retry")).toBeNull();
    expect(screen.getByTestId(CARD_MODEL_LOADING_TESTID)).toBeInTheDocument();

    await act(async () => {
      gate.resolve([H3_ROW]);
      await gate.promise;
    });

    await waitFor(() => expect(screen.getByTestId(MEGAPIXELS_INPUT)).toBeInTheDocument());
    expect(screen.queryByTestId(CARD_PARAMS_SKELETON_TESTID)).toBeNull();
    expect(screen.getByTestId(ASPECT_GROUP)).toBeInTheDocument();
    expect(screen.getByTestId(SEED_INPUT)).toBeInTheDocument();
    expect(screen.queryByTestId(CARD_MODEL_LOADING_TESTID)).toBeNull();
  });
});

describe("MediaNode：H3 三格与写回", () => {
  it("★ 清单到 ⇒ 三格 ＋ 摘要 16:9 ｜ 0.4", async () => {
    renderCard(async () => [H3_ROW], fakeClient());
    await waitFor(() => expect(screen.getByTestId(MEGAPIXELS_INPUT)).toBeInTheDocument());
    expect(screen.getByTestId(ASPECT_GROUP)).toBeInTheDocument();
    expect(screen.getByTestId(SEED_INPUT)).toBeInTheDocument();
    expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toHaveAttribute(
      "data-params-summary",
      "16:9 ｜ 0.4",
    );
  });

  it("★ 点 9:16 / 输 0.92 ⇒ 写回 data.params，派生/警告/摘要跟着变", async () => {
    const update = renderStatefulCard(async () => [H3_ROW], fakeClient(), {
      model_id: "h3_t2v",
      prompt: "落日书店",
      name: "H3 卡",
    });
    await waitFor(() => expect(screen.getByTestId(MEGAPIXELS_INPUT)).toBeInTheDocument());

    const aspectGroup = screen.getByTestId(ASPECT_GROUP);
    const nineSixteen = Array.from(aspectGroup.querySelectorAll("button")).find(
      (button) => button.textContent?.trim() === "9:16",
    );
    if (nineSixteen === undefined) throw new Error("9:16 选项没画出来");
    fireEvent.click(nineSixteen);
    expect(update).toHaveBeenCalledWith(
      "card-7",
      expect.objectContaining({
        params: expect.objectContaining({ aspect_ratio: "9:16 (Portrait Widescreen)" }),
      }),
    );

    fireEvent.change(screen.getByTestId(MEGAPIXELS_INPUT), { target: { value: "0.92" } });
    expect(screen.getByTestId(MEGAPIXELS_INPUT)).toHaveValue(0.92);
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-resolution`)).toHaveTextContent(
      "约 736×1312",
    );
    expect(screen.getByTestId(`${MEGAPIXELS_INPUT}-warning`)).toHaveTextContent(
      "未验证：可能显存不足/更慢",
    );
    expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toHaveAttribute(
      "data-params-summary",
      "9:16 ｜ 0.92",
    );
  });

  it("★ 旧卡带 `115.aspect_ratio` ⇒ 界面按 schema 缺省 16:9（旧键不参与读）", async () => {
    renderCard(async () => [H3_ROW], fakeClient(), {
      nodeData: {
        model_id: "h3_t2v",
        prompt: "落日书店",
        params: { "115.aspect_ratio": "1:1 (Square)" },
      },
    });
    await waitFor(() => expect(screen.getByTestId(ASPECT_GROUP)).toBeInTheDocument());
    const aspectGroup = screen.getByTestId(ASPECT_GROUP);
    const buttons = Array.from(aspectGroup.querySelectorAll("button"));
    const selected = buttons.filter((button) => button.getAttribute("aria-pressed") === "true");
    expect(selected.map((button) => button.textContent?.trim())).toEqual(["16:9"]);
  });
});

describe("MediaNode：生成请求体只剥 schema 覆盖的旧键", () => {
  it("★ 三格齐全 + 三种旧键 ⇒ `115.aspect_ratio`/`140:129.noise_seed` 剥离；duration 旧键保留", async () => {
    const client = fakeClient();
    renderCard(async () => [H3_ROW], client, {
      nodeData: {
        model_id: "h3_t2v",
        prompt: "落日书店",
        params: {
          "115.aspect_ratio": "1:1 (Square)",
          "140:129.noise_seed": "42",
          "140:133.value": "10",
          aspect_ratio: "9:16 (Portrait Widescreen)",
          megapixels: "0.92",
        },
      },
    });
    await waitFor(() => expect(screen.getByTestId(MEGAPIXELS_INPUT)).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalled());

    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0] as {
      params?: Record<string, unknown>;
    };
    expect(body.params).toEqual({
      "140:133.value": "10",
      aspect_ratio: "9:16 (Portrait Widescreen)",
      megapixels: "0.92",
    });
    expect(Object.keys(body.params ?? {}).sort()).toEqual([
      "140:133.value",
      "aspect_ratio",
      "megapixels",
    ]);
    const serialized = JSON.stringify(body.params);
    // schema 覆盖的旧键与 ComfyUI 类型名不出现；duration 旧键按 e1 收窄口径保留。
    expect(serialized).not.toMatch(/115\.|140:129|class_type|inputs/);
  });
});

describe("MediaNode：卡面无参数区", () => {
  it("不是任务卡（没有 model_id）⇒ 连骨架都不画", async () => {
    renderCard(async () => [H3_ROW], fakeClient(), {
      nodeData: { name: "空白图", path: "media/a.png" },
    });
    // 详细编辑可能没有入口（空白卡）；无论如何参数区/骨架都不该出现。
    expect(screen.queryByTestId(CARD_PARAMS_SKELETON_TESTID)).toBeNull();
    expect(screen.queryByTestId(CARD_PARAMS_CHIP_TESTID)).toBeNull();
    expect(screen.queryByTestId(MEGAPIXELS_INPUT)).toBeNull();
  });
});
