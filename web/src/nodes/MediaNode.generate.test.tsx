/** 媒体节点上的「生成」入口 —— 单元测（2026-10-10 夜班 B1「单卡能跑」）。
 *
 * 钉的是**卡片这一头**：哪张卡上有入口、点了往那一口送什么、成功了/失败了说什么。
 * 传输面本身（URL/方法/体）在 `generation/generationApi.test.ts`；"发哪条口、发什么体"
 * 的判据在 `generation/cardGeneration.test.ts` 与 `cardGeneration.ts`。
 *
 * 假 client 从 `GenerateClientProvider` 注入（与 `GroupNode` 的「跑这一组」同款做法）
 * ——**不装被测物**：被测的是"点击 ⇒ 调 client"这一跳，client 本身另有用例。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useEffect } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import {
  MediaNode,
  loadUpstreamTextContent,
  pickFreshGeneratedNodeId,
  REVEAL_PRODUCT_RETRY_DELAY_MS,
  // ★ P-358：生成回显的两件纯函数（计数只看**真实发出去的那份体**；四路齐全的
  // 组合没有任何工作流同时支持，见下方用例的说明）。
  summarizeGenerationReferences,
  formatGenerationReferencesCount,
} from "./MediaNode";
import { composePromptWithReferenceText } from "../generation/promptComposition";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowEdge, CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
  GenerateClientProvider,
  type GenerateSpeechResult,
  type GenerateSyncResult,
  type GenerationClient,
} from "../generation/generationApi";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  setAssetIndexStore,
} from "../tags/assetIndex";
import { NodeDataWriteProvider, type UpdateNodeDataFn } from "../canvas/nodeDataWrite";
import {
  ExecuteGroupClientProvider,
  type ExecuteGroupClient,
  type GroupExecutionStatusResult,
} from "./groupExecutionApi";
import {
  GROUP_STATUS_POLL_BACKOFF_FACTOR,
  GROUP_STATUS_POLL_INITIAL_DELAY_MS,
  GROUP_STATUS_POLL_MAX_DELAY_MS,
} from "./GroupNode";
import { GROUP_RUN_POLL_MAX_MS } from "../canvas/constants";
// ★ P-284：终态成功后的**只拉不落盘**刷新缝（与建卡链同一个注入点——服务端刚写过
//   新产物节点，客户端手里还是旧凭证，走"先落盘再拉"会撞 409 STALE）。
import {
  CanvasCreateRefreshProvider,
  type CanvasCreateRefresh,
} from "../canvas/canvasRefresh";
import {
  TextContentClientProvider,
  type TextContentClient,
} from "../editor/textContentApi";
import {
  GenerationOpsClientProvider,
  type GenerationOpsClient,
  type GenerationRetryResult,
} from "../generationOps/generationOpsApi";
// P-261：失败原因上屏前过统一映射——组件断言用同一份文案常量，避免测试抄一份字符串。
import { WORKFLOW_IMAGE_SLOT_COPY, WORKFLOW_UNUSABLE_COPY } from "../canvas/errorCopy";
import { EnvironmentReportProvider } from "../environment/environmentReport";
import type { EnvironmentCheck, EnvironmentReport } from "../environment/environmentConstants";
import { VRAM_WARNING_TESTID } from "../environment/vramWarning";
// ★ 2026-10-23：音频卡「管理音色」把页签请求投给素材库通道（音色已从模型台迁入素材库）。
// 通道在这里被**打桩**（只换 `openAssetsTab`，常数照用真件）——本件钉的是"卡上这一跳
// 把 voices 投给谁"，通道自身的投递/挂载语义在 `shell/shellFocusChannel.test.tsx`。
import { ASSETS_VOICES_TAB_ID } from "../shell/shellFocusChannel";

const voiceSelectApiMock = vi.hoisted(() => ({
  voices: [] as Array<{ voice_id: string; name: string }>,
  error: null as Error | null,
}));

// P-275-b：失败卡的「删除」走 A 族 `POST /api/canvas/nodes/delete`（`nodeOpsApi`）。
// 本文件只消费 `deleteNodes` 这一格；`createNodeOpsClient` 换成模块替身。
const nodeOpsMock = vi.hoisted(() => ({
  deleteNodes: vi.fn<(nodeIds: string[]) => Promise<{ removedNodeIds: string[]; removedEdgeIds: string[] }>>(),
}));

vi.mock("./nodeOpsApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./nodeOpsApi")>();
  return {
    ...actual,
    createNodeOpsClient: () => ({ deleteNodes: nodeOpsMock.deleteNodes }),
  };
});

const focusChannelMock = vi.hoisted(() => ({ openAssetsTab: vi.fn() }));

// ★ P-284 B：视口定位走既有的 `useCanvasFocus`（`fitView` 调度器）。本文件**整体
// mock 了这个 hook**，所以只钉"补拉带回新产物之后有没有**发出定位请求**"；
// **视口真的居中不在本件判据内**——它由 `search/canvasFocusScheduler.test.ts` /
// `CanvasSearchOverlay.test.tsx`（真调度器＋真 fitView）守，控件面由 2c 的 e2e 守。
// 2026-10-27 假绿补牙登记：此处只到请求层，别把本条当"视口内可见"的证据。
const canvasFocusMock = vi.hoisted(() => ({ focus: vi.fn() }));
vi.mock("../search/useCanvasFocus", () => ({
  useCanvasFocus: () => canvasFocusMock.focus,
}));

vi.mock("../shell/shellFocusChannel", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../shell/shellFocusChannel")>();
  return {
    ...actual,
    openAssetsTab: focusChannelMock.openAssetsTab,
  };
});

vi.mock("../voice/voiceApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../voice/voiceApi")>();
  return {
    ...actual,
    createVoiceClient: () => ({
      listVoices: async () => {
        if (voiceSelectApiMock.error !== null) throw voiceSelectApiMock.error;
        return voiceSelectApiMock.voices;
      },
      cloneVoice: async () => ({ voice_id: "" }),
      designVoice: async () => ({ voice_id: "", trial_audio_url: "" }),
      isolateVoice: async () => ({ ok: true, path: "" }),
    }),
  };
});

afterEach(cleanup);

// 资产表是模块级单例（`assetMetadataStore` 的最小对应物）：逐用例清零，
// 免得上一条的资产行漏到下一条（本文件只在这里种视频资产行）。
beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
  voiceSelectApiMock.voices = [
    { voice_id: "happy_1", name: "Happy Voice" },
    { voice_id: "audiobook_male_1", name: "沉稳男声" },
  ];
  voiceSelectApiMock.error = null;
  focusChannelMock.openAssetsTab.mockClear();
  nodeOpsMock.deleteNodes.mockReset();
  nodeOpsMock.deleteNodes.mockResolvedValue({ removedNodeIds: [], removedEdgeIds: [] });
});

const GENERATE_SELECTOR = '[data-testid="media-node-generate"]';
const NOTE_SELECTOR = '[data-testid="media-node-generate-note"]';
/** 提示词输入框的埋点名（与 `MediaNode.prompt.test.tsx` 同一个锚）。 */
const PROMPT_INPUT_SELECTOR = '[data-action-ui-id="popover.prompt-input"]';

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "m1",
    type: overrides.type ?? "image",
    data: overrides.data ?? {},
    selected: false,
    // 真 NodeProps 里就有这两格（v12 的接口形状）——夹具照真件铺满，组件用不用是它的事。
    positionAbsoluteX: 100,
    positionAbsoluteY: 200,
    positions: overrides.positions ?? { workflow: { x: 100, y: 200 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function fakeClient(overrides: Partial<GenerationClient> = {}): GenerationClient {
  const ok: GenerateSyncResult = {
    ok: true,
    nodeId: "card-run",
    executionId: "exec-7",
    plan: {},
  };
  return {
    generateImage: vi.fn(async () => ok),
    submitImage: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "image",
    })),
    generateVideo: vi.fn(async () => ok),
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

/** 状态口的缺省假件：一直 running。
 *
 * Why 所有生成用例都注入它：P-232c 起 201 后会起轮询；不注入就会落回真 client
 * （jsdom 里发真网络请求），用例就从"钉接线"变成"看环境脸色"。
 */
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

function withTextContentClient(
  tree: React.ReactElement,
  client: TextContentClient | undefined,
): React.ReactElement {
  return client === undefined ? (
    tree
  ) : (
    <TextContentClientProvider value={client}>{tree}</TextContentClientProvider>
  );
}

/** P-275-b：生成观测 client 的替身（失败卡的重试走 `POST /api/generation/retry`）。 */
interface FakeGenerateOps {
  client: GenerationOpsClient;
  retryGeneration: ReturnType<typeof vi.fn>;
}

function fakeOps(overrides: Partial<GenerationOpsClient> = {}): FakeGenerateOps {
  const retryGeneration = vi.fn(
    async (): Promise<GenerationRetryResult> => ({
      ok: true,
      nodeId: "card-7",
      executionId: "exec-retry-1",
    }),
  );
  const client: GenerationOpsClient = {
    queueSummary: async () => ({ queued: 0, running: 0, total: 0, updatedAt: 0, items: [] }),
    cancelQueuedNode: async () => ({ ok: true, paused: true }),
    cancelGeneration: async () => ({ ok: true, cancelled: true, task_ids: [] }),
    retryGeneration,
    forceClearLedger: async () => ({ ok: true, clearedRecords: 0, nodeReset: false }),
    queryTask: async () => ({ ok: true, task_id: "t", status: "processing" }),
    metrics: async () => ({ active_generation_records: { total: 0, by_phase: {}, by_disposition: {} } }),
    ...overrides,
  };
  return { client, retryGeneration };
}

function openDetail(view: ReturnType<typeof render>) {
  openMediaDetail();
  return { ...view, container: document.body };
}

function renderNode(
  element: React.ReactElement,
  client: GenerationClient,
  executeGroupClient: ExecuteGroupClient = fakeStatusClient(),
  report: EnvironmentReport | null | undefined = undefined,
  textContentClient: TextContentClient | undefined = undefined,
  ops: GenerationOpsClient | undefined = undefined,
) {
  const tree = (
    <GenerateClientProvider value={client}>
      <ExecuteGroupClientProvider value={executeGroupClient}>
        <ReactFlowProvider>
          {ops === undefined ? (
            element
          ) : (
            <GenerationOpsClientProvider value={ops}>{element}</GenerationOpsClientProvider>
          )}
        </ReactFlowProvider>
      </ExecuteGroupClientProvider>
    </GenerateClientProvider>
  );
  // ★ 2026-10-30 用户令：卡面只留媒体与入口，生成/提示词等块在「详细编辑」窗里
  // （Radix Portal 挂 body）——旧用例统一在这里开窗，并把 container 换成 body。
  return openDetail(render(
    withTextContentClient(
      report === undefined ? (
        tree
      ) : (
        <EnvironmentReportProvider value={report}>{tree}</EnvironmentReportProvider>
      ),
      textContentClient,
    ),
  ));
}

/** ★ P-284：带画布刷新缝的树——终态成功后补拉产物那一格的夹具。
 *
 * 缝的语义照 `canvasRefresh.ts` 的 `CanvasCreateRefresh`（GET-only、四档结局）；
 * 本文件只关心"这一格拉了没有、拉了几次"，具体拉取语义在
 * `CanvasView.p124.test.tsx` / `useCanvasDocument` 自己的用例里。 */
function renderNodeWithCanvasRefresh(
  element: React.ReactElement,
  client: GenerationClient,
  executeGroupClient: ExecuteGroupClient,
  canvasRefresh: CanvasCreateRefresh,
  extra: React.ReactNode = null,
  ops: GenerationOpsClient | undefined = undefined,
) {
  return openDetail(render(
    <GenerateClientProvider value={client}>
      <ExecuteGroupClientProvider value={executeGroupClient}>
        <CanvasCreateRefreshProvider value={canvasRefresh}>
          <ReactFlowProvider defaultNodes={[]} defaultEdges={[]}>
            {extra}
            {ops === undefined ? (
              element
            ) : (
              <GenerationOpsClientProvider value={ops}>{element}</GenerationOpsClientProvider>
            )}
          </ReactFlowProvider>
        </CanvasCreateRefreshProvider>
      </ExecuteGroupClientProvider>
    </GenerateClientProvider>,
  ));
}

/** 把 React Flow store 交给用例（P-284 B：模拟"补拉把产物节点套进来"）。 */
function FlowStoreProbe({
  onReady,
}: {
  onReady: (flow: ReturnType<typeof useReactFlow<CanvasFlowNode, CanvasFlowEdge>>) => void;
}) {
  const flow = useReactFlow<CanvasFlowNode, CanvasFlowEdge>();
  useEffect(() => {
    onReady(flow);
  }, [onReady, flow]);
  return null;
}

/** 一张服务端物化出来的产物节点（身份凭据＝assetId＋data.path）。 */
function generatedProductNode(id = "generated-product"): CanvasFlowNode {
  return {
    id,
    type: "image",
    position: { x: 550, y: 100 },
    positions: { workflow: { x: 550, y: 100 } },
    assetId: "asset-generated",
    data: { name: "产物", path: "output_files/generated.png" },
  };
}

function fakeCanvasRefresh(
  overrides: Partial<CanvasCreateRefresh> = {},
): CanvasCreateRefresh {
  return {
    pull: vi.fn(async (): Promise<"changed"> => "changed"),
    hasNode: vi.fn(() => true),
    noteCardCreated: vi.fn(),
    reload: vi.fn(async (): Promise<void> => {}),
    ...overrides,
  };
}

/** 需要音色选择器（P-114）时：额外注入节点数据写入口（选择器只在有写口时挂载）。 */
function renderNodeWithWrite(
  element: React.ReactElement,
  client: GenerationClient,
  updateNodeData: UpdateNodeDataFn,
) {
  return openDetail(render(
    <GenerateClientProvider value={client}>
      <NodeDataWriteProvider value={updateNodeData}>
        <ReactFlowProvider>{element}</ReactFlowProvider>
      </NodeDataWriteProvider>
    </GenerateClientProvider>,
  ));
}

/** ★ P-360：需要**提示词框**（有写口才画）＋ 点击后轮询（假的组状态口）。 */
function renderNodeForPromptFlush(
  element: React.ReactElement,
  client: GenerationClient,
  updateNodeData: UpdateNodeDataFn,
) {
  return openDetail(render(
    <GenerateClientProvider value={client}>
      <ExecuteGroupClientProvider value={fakeStatusClient()}>
        <NodeDataWriteProvider value={updateNodeData}>
          <ReactFlowProvider>{element}</ReactFlowProvider>
        </NodeDataWriteProvider>
      </ExecuteGroupClientProvider>
    </GenerateClientProvider>,
  ));
}

/** 把上游节点与边种进 React Flow store（夹具，不是被测物）。
 *
 * Why 走 `setNodes`/`setEdges` 而不是从 props 塞：被测组件读的是
 * `useReactFlow().getEdges()/getNode()`（与生产同一条路）；从 props 传就装不出
 * "边/节点 → 提交体"这一跳。effect 在 `render` 的 act 里同步跑完，点击前图已就位。
 */
function SeedGraph({
  nodes,
  edges,
}: {
  nodes: CanvasFlowNode[];
  edges: CanvasFlowEdge[];
}) {
  const { setNodes, setEdges } = useReactFlow<CanvasFlowNode, CanvasFlowEdge>();
  useEffect(() => {
    setNodes(nodes);
    setEdges(edges);
  }, [nodes, edges, setNodes, setEdges]);
  return null;
}

function renderNodeWithGraph(
  element: React.ReactElement,
  client: GenerationClient,
  nodes: CanvasFlowNode[],
  edges: CanvasFlowEdge[],
  executeGroupClient: ExecuteGroupClient = fakeStatusClient(),
  textContentClient: TextContentClient | undefined = undefined,
) {
  return openDetail(render(
    withTextContentClient(
      <GenerateClientProvider value={client}>
        <ExecuteGroupClientProvider value={executeGroupClient}>
          {/* ⚠️ `defaultNodes`/`defaultEdges` 是给种子机制用的：v12 的
              `useReactFlow().setNodes/setEdges` 只把更新压进 BatchProvider 的队列，
              而队列处理器的落盘条件是 `hasDefaultNodes`（或受控的 `onNodesChange`）
              ——裸 provider 两者都没有 ⇒ 种不进去（实读 `@xyflow/react` v12.11.6 的
              `BatchProvider`）。给空缺省即让队列真的 flush，被测的读边那一跳不变。 */}
          <ReactFlowProvider defaultNodes={[]} defaultEdges={[]}>
            <SeedGraph nodes={nodes} edges={edges} />
            {element}
          </ReactFlowProvider>
        </ExecuteGroupClientProvider>
      </GenerateClientProvider>,
      textContentClient,
    ),
  ));
}

/** 上游图片节点：`data.path` 就是工作区相对路径（`asset_projection.build_asset_node_data`）。 */
function imageSourceNode(id: string, path: string): CanvasFlowNode {
  return {
    id,
    type: "image",
    position: { x: 0, y: 0 },
    positions: {},
    data: { path },
  };
}

/** 上游视频节点：视频那一路**只认资产表**（`resolveReferenceVideos` 不读节点
 * `data.path`）——所以夹具只铺"节点 id → assetId"这一格，
 * 路径在资产行里（`seedVideoAsset` 种进去）。 */
function videoSourceNode(overrides: Partial<CanvasFlowNode>): CanvasFlowNode {
  return {
    id: "src-video",
    type: "video",
    position: { x: 0, y: 0 },
    positions: {},
    data: {},
    ...overrides,
  };
}

/** 种一条视频资产行（资产表快照是 `MediaNode` 查 sourceId → 资产行的那一张）。 */
function seedVideoAsset(id: string, path: string): void {
  getAssetIndexStore().setReady([{ id, path, type: "video" }], new Set([id]));
}

/** 上游音频节点：与视频那一路同形——只认资产表（`resolveReferenceAudios`
 * 不读节点 `data.path`）。 */
function audioSourceNode(overrides: Partial<CanvasFlowNode>): CanvasFlowNode {
  return {
    id: "src-audio",
    type: "audio",
    position: { x: 0, y: 0 },
    positions: {},
    data: {},
    ...overrides,
  };
}

/** 种一条音频资产行（第三刀：`resolveReferenceAudios` 的入边只查这张表）。 */
function seedAudioAsset(id: string, path: string): void {
  getAssetIndexStore().setReady([{ id, path, type: "audio" }], new Set([id]));
}

function graphEdge(source: string, target: string): CanvasFlowEdge {
  return { id: `${source}->${target}`, source, target, type: "default", data: {} };
}

const TASK_CARD = { model_id: "wf-1", prompt: "落日下的旧书店" };

function environmentCheck(overrides: Partial<EnvironmentCheck> = {}): EnvironmentCheck {
  return { ok: true, detail: "就绪", hint: null, ...overrides };
}

function environmentReport(overrides: Partial<EnvironmentReport> = {}): EnvironmentReport {
  return {
    ok: true,
    comfyui: { ...environmentCheck(), base_url: "http://127.0.0.1:6006" },
    gpu: environmentCheck({ detail: "NVIDIA RTX 4090" }),
    vram: {
      ...environmentCheck({ detail: "显存 24 GB" }),
      total_gb: 24,
      required_gb: 24,
    },
    ffmpeg: { ...environmentCheck(), path: "C:/apps/ffmpeg.exe" },
    ...overrides,
  };
}

describe("MediaNode：生成任务卡上の「生成」入口", () => {
  it("图片任务卡 ⇒ 有「生成」按钮且可点", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", ...TASK_CARD } })} />,
      fakeClient(),
    );
    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    expect(button).not.toBeNull();
    expect(button.disabled).toBe(false);
    expect(button.textContent).toContain("生成");
  });

  it("★ P-267 显存不足 ⇒ 生成入口旁逐字显示后端 hint，且入口仍可点（只提示不拦）", () => {
    const backendHint =
      "显存 16 GB，低于本地轨要求 24 GB：① 换显存 ≥24 GB 的 NVIDIA 卡；② 或用云卡跑 ComfyUI。";
    const report = environmentReport({
      ok: false,
      vram: {
        ...environmentCheck({ ok: false, detail: "16 GB", hint: backendHint }),
        total_gb: 16,
        required_gb: 24,
      },
    });
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", ...TASK_CARD } })} />,
      fakeClient(),
      fakeStatusClient(),
      report,
    );

    const warning = container.querySelector(
      `[data-testid="${VRAM_WARNING_TESTID}"]`,
    ) as HTMLElement | null;
    expect(warning).not.toBeNull();
    expect(warning?.textContent).toBe(backendHint);
    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    expect(button.disabled).toBe(false);
  });

  it("★ P-267 行为级跟随：后端 required_gb=99 ＋ 自定义 hint ⇒ 页面逐字跟着变", () => {
    const backendHint = "显存 12 GB，低于支持配置 99 GB：请换卡或用云卡（COMFYUI_BASE_URL）。";
    const report = environmentReport({
      ok: false,
      vram: {
        ...environmentCheck({ ok: false, detail: "12 GB", hint: backendHint }),
        total_gb: 12,
        required_gb: 99,
      },
    });
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", ...TASK_CARD } })} />,
      fakeClient(),
      fakeStatusClient(),
      report,
    );
    expect(
      container.querySelector(`[data-testid="${VRAM_WARNING_TESTID}"]`)?.textContent,
    ).toBe(backendHint);
  });

  it("★ P-267 vram.ok=true ⇒ 生成入口旁没有显存提示", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", ...TASK_CARD } })} />,
      fakeClient(),
      fakeStatusClient(),
      environmentReport(),
    );
    expect(container.querySelector(`[data-testid="${VRAM_WARNING_TESTID}"]`)).toBeNull();
  });

  it("★ 点它 ⇒ 调 generateImage，体带上**这一张卡**的 id / model_id / prompt", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "card-7", type: "image", data: { name: "卡", ...TASK_CARD } })} />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    expect(client.generateImage).toHaveBeenCalledWith({
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "落日下的旧书店",
      filename: "img2image-card-7",
      source_node_id: "card-7",
      replace_node_id: "card-7",
    });
    // 成功出声（role=status）；P-277：进行中文案去技术化——只留用户看得懂的那句，
    // 执行号**不上屏**（对账把手走服务端日志与 201 回执，不靠卡面）。
    const note = container.querySelector(NOTE_SELECTOR);
    await waitFor(() => expect(note?.textContent).toContain("正在生成"));
    expect(note?.getAttribute("role")).toBe("status");
    expect(note?.textContent).not.toContain("exec-7");
    expect(note?.textContent).not.toContain("执行");
    // ★ P-277（2026-10-26 用户手测）：「完成后刷新可见」是给排障者的技术提示，
    // 普通用户读不懂——进行中只说"正在生成"，不许教用户刷新。
    expect(note?.textContent).not.toContain("刷新一下就能看到");
  });

  it("★ P-517：图片卡选 source 能力模型（qwen_image_edit）⇒ 体带本卡素材 data.path", async () => {
    // 用户真机手测：选「重绘（Qwen-Image-Edit-2511 本地轨）」→ 生成 ⇒ ComfyUI 400
    // （`load_source` 留默认 `example.png`）。`source` 能力模型＝原图＝本卡素材（单图）。
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "card-7",
          type: "image",
          data: {
            name: "卡",
            path: "media/样例.jpg",
            model_id: "qwen_image_edit",
            prompt: "换成黄色和绿色的方块",
          },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["media/样例.jpg"]);
    expect(body.prompt).toBe("换成黄色和绿色的方块");
    expect(body.model_id).toBe("qwen_image_edit");
  });

  // ── ★ P-360（2026-10-29）：提示词草稿 ≠ 已保存值 —— 生成前必须同步进请求体 ──
  //
  // 现场：「卡上填提示词 → 不点保存 → 生成 → 模型收到旧值/空」（任务 `8fcd1496`
  // 提交体 `116 PrimitiveStringMultiline.value=""`）。判据（e1 给了两条合理做法，
  // 控制者定的是"生成入口先 flush"）：**未点保存的编辑也要进请求体**；
  // **清空后不许静默回落到旧值**（该拦就拦，不许发旧词）。

  it("★ P-360：填了提示词但不点保存 ⇒ 生成前先落进 data.prompt，请求体带**新值**", async () => {
    const client = fakeClient();
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const { container } = renderNodeForPromptFlush(
      <MediaNode
        {...nodeProps({
          id: "card-7",
          type: "image",
          data: { name: "卡", model_id: "wf-1", prompt: "旧提示词" },
        })}
      />,
      client,
      updateNodeData,
    );

    const input = await waitFor(() => {
      const element = container.querySelector(PROMPT_INPUT_SELECTOR);
      expect(element).not.toBeNull();
      return element as HTMLTextAreaElement;
    });
    // 只打字、**不点保存**。
    fireEvent.change(input, { target: { value: "落日下的旧书店" } });

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    // ① 草稿先落进节点 data（"保存"那一步在生成入口补做）。
    expect(updateNodeData).toHaveBeenCalledWith("card-7", { prompt: "落日下的旧书店" });
    // ② 请求体带的是**新值**，不是 data 里那个旧的。
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.prompt).toBe("落日下的旧书店");
  });

  it("★ P-360：data.prompt 是空串时按钮原本禁用；打了字（未保存）⇒ 按钮变可点、体里带新值", async () => {
    const client = fakeClient();
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const { container } = renderNodeForPromptFlush(
      <MediaNode
        {...nodeProps({
          id: "card-8",
          type: "image",
          data: { name: "卡", model_id: "wf-1", prompt: "" },
        })}
      />,
      client,
      updateNodeData,
    );

    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    // 存过的是空串 ⇒ 图片卡按既有判据禁用（不是本次改动）。
    expect(button.disabled).toBe(true);

    const input = await waitFor(() => {
      const element = container.querySelector(PROMPT_INPUT_SELECTOR);
      expect(element).not.toBeNull();
      return element as HTMLTextAreaElement;
    });
    fireEvent.change(input, { target: { value: "刚打的提示词" } });

    // ★ 渲染期判据也要看草稿：否则按钮一直禁用，用户"填了也点不了"。
    // ⚠️ 必须**重新取**按钮：blocked 档外面包着 Tooltip/span，ready 档是裸按钮，
    // 两棵树不同 ⇒ React 会换元素（拿旧句柄会一直读到 disabled 的旧节点）。
    await waitFor(() => {
      const fresh = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
      expect(fresh.disabled).toBe(false);
    });
    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.prompt).toBe("刚打的提示词");
  });

  it("★ P-360：清空提示词（未保存）⇒ 不发请求、也不静默拿旧值凑一发", async () => {
    const client = fakeClient();
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const { container } = renderNodeForPromptFlush(
      <MediaNode
        {...nodeProps({
          id: "v-clear",
          type: "video",
          // h3_t2v 是"要求提示词"的视频工作流（`cardGeneration.ts` 的登记表）。
          data: { name: "片卡", model_id: "h3_t2v", prompt: "旧提示词" },
        })}
      />,
      client,
      updateNodeData,
    );

    const input = await waitFor(() => {
      const element = container.querySelector(PROMPT_INPUT_SELECTOR);
      expect(element).not.toBeNull();
      return element as HTMLTextAreaElement;
    });
    fireEvent.change(input, { target: { value: "" } });

    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    // 草稿也被判据看见：空 ⇒ 禁用（不会拿 data 里的"旧提示词"当可以跑）。
    await waitFor(() =>
      expect((container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement).disabled).toBe(true),
    );
    fireEvent.click(button);

    // 没有请求、也没有把"清空"伪造成"没动过"（不 flush 一个不会发的请求）。
    expect(client.generateVideo).not.toHaveBeenCalled();
    expect(client.generateImage).not.toHaveBeenCalled();
    expect(updateNodeData).not.toHaveBeenCalled();
    // 原因上屏（不静默；禁用态那句 reason 是内联文字，不走 generate-note）。
    expect(screen.getByText(/先在卡上写提示词/)).toBeInTheDocument();
  });

  it("★ P-360 边界：没动过笔 ⇒ 不重复写节点（不攒空撤销条目），体用已存值", async () => {
    const client = fakeClient();
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const { container } = renderNodeForPromptFlush(
      <MediaNode
        {...nodeProps({
          id: "card-clean",
          type: "image",
          data: { name: "卡", model_id: "wf-1", prompt: "已存的提示词" },
        })}
      />,
      client,
      updateNodeData,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    expect(updateNodeData).not.toHaveBeenCalled();
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.prompt).toBe("已存的提示词");
  });

  it("★ P-360 异常：草稿落不进节点（写入口回 false）⇒ 不发请求、把原因亮出来", async () => {
    const client = fakeClient();
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => false);
    const { container } = renderNodeForPromptFlush(
      <MediaNode
        {...nodeProps({
          id: "card-gone",
          type: "image",
          data: { name: "卡", model_id: "wf-1", prompt: "旧提示词" },
        })}
      />,
      client,
      updateNodeData,
    );

    const input = await waitFor(() => {
      const element = container.querySelector(PROMPT_INPUT_SELECTOR);
      expect(element).not.toBeNull();
      return element as HTMLTextAreaElement;
    });
    fireEvent.change(input, { target: { value: "新提示词" } });

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => {
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("提示词没能保存");
    });
    expect(client.generateImage).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert");
  });

  it("视频卡缺提示词也能跑：走 generateVideo，体里**不带** prompt（DTO 那格可选）", async () => {    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "v1", type: "video", data: { name: "片卡", model_id: "wf-h3" } })} />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    expect(client.generateImage).not.toHaveBeenCalled();
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body).not.toHaveProperty("prompt");
    expect(body.filename).toBe("img2video-v1");
  });

  it("★ 上游图片连进来 ⇒ 点击生成时体里带 image_paths，值就是上游 data.path（跨类型传参终点）", async () => {
    // 这一段若被删：边读取（getIncomingSourceIds）/ 上游节点查找（getNode）/
    // 体键（resolveCardGeneration 的 image_paths）任何一处断了，这条都当场红。
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({ id: "card-7", type: "image", data: { name: "卡", ...TASK_CARD } })}
      />,
      client,
      [imageSourceNode("src-image", "images/a.png")],
      [graphEdge("src-image", "card-7")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/a.png"]);
  });

  it("★ 全能参考：三张上游图片按入边顺序进入 h3_r2v 的 image_paths", async () => {
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "card-7",
          type: "video",
          data: { name: "片卡", model_id: "h3_r2v", prompt: "让画面动起来" },
        })}
      />,
      client,
      [
        imageSourceNode("src-a", "images/a.png"),
        imageSourceNode("src-b", "images/b.png"),
        imageSourceNode("src-c", "images/c.png"),
      ],
      [
        graphEdge("src-a", "card-7"),
        graphEdge("src-b", "card-7"),
        graphEdge("src-c", "card-7"),
      ],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/a.png", "images/b.png", "images/c.png"]);
  });

  it("★ 上游文本节点连进来 ⇒ 点击时读正文、拼进 prompt；空 prompt 也可提交", async () => {
    // 节点传参第四刀（2026-10-27）：边 → 文本节点 → 正文客户端 → prompt。
    // 体里**不带 text_paths**（同一次请求只拼一次；服务端拼留给组执行）。
    const client = fakeClient();
    const textClient: TextContentClient = {
      loadTextContent: vi.fn(async () => "  参考正文  \n"),
      saveTextContent: vi.fn(async () => {}),
    };
    const textSource: CanvasFlowNode = {
      id: "src-text",
      type: "text",
      position: { x: 0, y: 0 },
      positions: {},
      data: { path: "notes/brief.md" },
    };
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "card-7",
          type: "image",
          data: { name: "卡", model_id: "wf-1", prompt: "" },
        })}
      />,
      client,
      [textSource],
      [graphEdge("src-text", "card-7")],
      fakeStatusClient(),
      textClient,
    );

    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    expect(textClient.loadTextContent).toHaveBeenCalledWith("src-text");
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.prompt).toContain("<reference_text>");
    expect(body.prompt).toContain("参考正文");
    // 空 prompt ⇒ 参考正文兼作 user_prompt（恒拼主指令段）。
    expect(body.prompt).toContain("\n\n<user_prompt>\n参考正文\n</user_prompt>");
    expect(body).not.toHaveProperty("text_paths");
  });

  it("★ 上游正文读失败 ⇒ 不发请求、卡面亮出原话（不静默降级成没带参考）", async () => {
    const client = fakeClient();
    const textClient: TextContentClient = {
      loadTextContent: vi.fn(async () => {
        throw new Error("正文读取 500");
      }),
      saveTextContent: vi.fn(async () => {}),
    };
    const textSource: CanvasFlowNode = {
      id: "src-text",
      type: "text",
      position: { x: 0, y: 0 },
      positions: {},
      data: { path: "notes/brief.md" },
    };
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "card-7",
          type: "image",
          data: { name: "卡", model_id: "wf-1", prompt: "" },
        })}
      />,
      client,
      [textSource],
      [graphEdge("src-text", "card-7")],
      fakeStatusClient(),
      textClient,
    );

    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(client.generateImage).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("正文读取 500");
  });

  it("★ 上游图接到没有落点的工作流（h3_lipsync）⇒ 点击本地挡住、不发请求、把原因亮出来", async () => {
    // manifest 没有 `image_paths` 落点 ⇒ 后端会在同步口 201 之后的**后台**才失败
    //（`workflow-unusable`），前端看不到。所以在点击这一刻本地拦住。
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "h3_lipsync", prompt: "镜头推进" },
        })}
      />,
      client,
      [imageSourceNode("src-image", "images/a.png")],
      [graphEdge("src-image", "v1")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(client.generateVideo).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("参考图");
  });

  it("★ 上游视频连进来 ⇒ 点击生成时体里带 video_paths（跨类型传参第二刀终点）", async () => {
    // 这一段若被删：边读取（getIncomingSourceIds）/ **节点 id 别名**（sourceId → assetId
    // → 资产行）/ 体键（resolveCardGeneration 的 video_paths）任何一处断了，这条都当场红。
    seedVideoAsset("asset-up", "media/up.mp4");
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "flashvsr_upscale", prompt: "放大" },
        })}
      />,
      client,
      // `buildNodeIdMetaAliases`：节点 id 与 assetId 不同名时
      // 资产表要能按**节点 id** 命中——夹具铺的就是这一格。
      [videoSourceNode({ id: "src-video", assetId: "asset-up" })],
      [graphEdge("src-video", "v1")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.video_paths).toEqual(["media/up.mp4"]);
  });

  it("★ 节点 id 别名的三路回落：节点层 assetId／data.assetId／`assetId~cloneId`", async () => {
    // 资产表同时认节点 id（`buildNodeIdMetaAliases`）。
    // 我方快照按资产 id 建表 ⇒ `MediaNode` 的 lookup 现补三路：
    // ① 节点层 assetId（那一格）；② `data.assetId`（我方节点 data 副本）；
    // ③ `<assetId>~<cloneId>` id（`parseNodeId`）。
    const fixtures: Partial<CanvasFlowNode>[] = [
      { id: "src-video", assetId: "asset-up", data: {} },
      { id: "src-video", data: { assetId: "asset-up" } },
      { id: "asset-up~clone-9", data: {} },
    ];
    for (const fixture of fixtures) {
      seedVideoAsset("asset-up", "media/up.mp4");
      const client = fakeClient();
      const { container } = renderNodeWithGraph(
        <MediaNode
          {...nodeProps({
            id: "v1",
            type: "video",
            data: { name: "片卡", model_id: "flashvsr_upscale", prompt: "放大" },
          })}
        />,
        client,
        [videoSourceNode(fixture)],
        [graphEdge(String(fixture.id), "v1")],
      );

      fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
      await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
      const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
      expect(body.video_paths).toEqual(["media/up.mp4"]);
      cleanup();
    }
  });

  it("★ 节点上持久化的 referenceVideoIds ⇒ 体里带对应资产路径（点击现取）", async () => {
    seedVideoAsset("asset-ref", "media/ref.mp4");
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: {
            name: "片卡",
            model_id: "flashvsr_upscale",
            prompt: "放大",
            referenceVideoIds: ["asset-ref"],
          },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.video_paths).toEqual(["media/ref.mp4"]);
  });

  it("★ 没有上游视频 ⇒ video_paths 整键缺席（空表不带，后端把空表当没带）", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "flashvsr_upscale", prompt: "放大" },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body).not.toHaveProperty("video_paths");
  });

  it("★ 上游音频连进来 ⇒ 点击生成时体里带 audio_paths（跨类型传参第三刀终点）", async () => {
    // 这一段若被删：边读取（getIncomingSourceIds）/ **节点 id 别名**（sourceId → assetId
    // → 资产行）/ 体键（resolveCardGeneration 的 audio_paths）任何一处断了，这条都当场红。
    seedAudioAsset("asset-audio", "media/up.mp3");
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "h3_lipsync", prompt: "对上口型" },
        })}
      />,
      client,
      // `buildNodeIdMetaAliases`：节点 id 与 assetId 不同名时
      // 资产表要能按**节点 id** 命中——夹具铺的就是这一格。
      [audioSourceNode({ id: "src-audio", assetId: "asset-audio" })],
      [graphEdge("src-audio", "v1")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.audio_paths).toEqual(["media/up.mp3"]);
  });

  it("★ 节点上持久化的 referenceAudioIds ⇒ 体里带对应资产路径（点击现取）", async () => {
    seedAudioAsset("asset-ref-audio", "media/ref.mp3");
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: {
            name: "片卡",
            model_id: "h3_lipsync",
            prompt: "对上口型",
            referenceAudioIds: ["asset-ref-audio"],
          },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.audio_paths).toEqual(["media/ref.mp3"]);
  });

  it("★ 没有上游音频 ⇒ audio_paths 整键缺席（空表不带，后端把空表当没带）", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "h3_lipsync", prompt: "对上口型" },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body).not.toHaveProperty("audio_paths");
  });

  it("★ 工作流不在参考音频能力集合（h3_t2v）＋ 上游音频 ⇒ 点击本地挡住、不发请求", async () => {
    // `h3_t2v.manifest.json` 没有 `audio_paths` 落点 ⇒ 传了必 workflow-unusable，
    // 且失败在同步口 201 之后的**后台**，前端看不见。点击这一刻本地拦住。
    seedAudioAsset("asset-audio", "media/up.mp3");
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "h3_t2v", prompt: "镜头推进" },
        })}
      />,
      client,
      [audioSourceNode({ id: "src-audio", assetId: "asset-audio" })],
      [graphEdge("src-audio", "v1")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(client.generateVideo).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("参考音频");
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("h3_t2v");
  });

  it("★ 工作流不在参考视频能力集合（h3_t2v）＋ 上游视频 ⇒ 点击本地挡住、不发请求", async () => {
    // `h3_t2v.manifest.json` 没有 `video_paths` 落点 ⇒ 传了必 workflow-unusable，
    // 且失败在同步口 201 之后的**后台**，前端看不见。点击这一刻本地拦住。
    seedVideoAsset("asset-up", "media/up.mp4");
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "h3_t2v", prompt: "镜头推进" },
        })}
      />,
      client,
      [videoSourceNode({ id: "src-video", assetId: "asset-up" })],
      [graphEdge("src-video", "v1")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(client.generateVideo).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("参考视频");
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("h3_t2v");
  });

  it("★ 失败出声不静默：role=alert ＋ 后端那句话（别把它吞成一句「失败了」）", async () => {
    const client = fakeClient({
      generateImage: vi.fn(async (): Promise<GenerateSyncResult> => {
        throw new Error("prompt should not be empty");
      }),
    });
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", ...TASK_CARD } })} />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain(
      "prompt should not be empty",
    );
  });

  it("开着的时候连点两下 ⇒ 只发一次（重入闸在卡片这一层）", async () => {
    // 用持有对象而不是裸 `let`：TS 的控制流分析看不出 executor 里的赋值，
    // 裸变量到 `release?.()` 那一行会被收窄成 never（tsc 报"not callable"）。
    const deferred: { release: (() => void) | null } = { release: null };
    const client = fakeClient({
      generateImage: vi.fn(
        () =>
          new Promise<GenerateSyncResult>((resolve) => {
            deferred.release = () =>
              resolve({ ok: true, nodeId: "n", executionId: "e", plan: {} });
          }),
      ),
    });
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", ...TASK_CARD } })} />,
      client,
    );

    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    fireEvent.click(button);
    fireEvent.click(button);
    // 文本读取那一跳在发请求之前（无文本上游时也会 await 一次空表），所以等一拍；
    // 关键判据仍是「两次点击只发一次」。
    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    expect(client.generateImage).toHaveBeenCalledTimes(1);
    expect(button.disabled).toBe(true);

    deferred.release?.();
    await waitFor(() => expect(container.querySelector(NOTE_SELECTOR)).not.toBeNull());
  });

  it("产品卡（有 path、没有 model_id）⇒ 生成按钮画出来但禁用（用户令 2026-10-30：未选模型时也要看得见）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ type: "image", data: { name: "成片", path: "media/a.png" } })}
      />,
      fakeClient(),
    );
    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    expect(button).not.toBeNull();
    expect(button.disabled).toBe(true);
    // 底栏给一句下一步，不留四个字。
    expect(container.textContent).toContain("选一个工作流");
  });

  it("★ 禁用原因走 Tooltip（素坯审计 §二·B1 订正）：hover 出那句原因", async () => {
    // 禁用时的结构是 `Tooltip{content}{span.inline-flex{button}}`——禁用钮不吃
    // hover，触发面在包壳 span 上（同款接法）。`ui/tooltip` 已在用（GroupToolbar）。
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", model_id: "wf-1" } })} />,
      fakeClient(),
    );
    const trigger = container.querySelector('[data-slot="tooltip-trigger"]');
    expect(trigger).not.toBeNull();
    // Radix 的触发面在 pointerMove/focus；delayDuration＝0（ui/tooltip 头注）。
    fireEvent.pointerMove(trigger as Element);
    const tip = await screen.findByRole("tooltip");
    expect(tip.textContent).toContain("提示词");
    // 原生 title 已撤掉（`title: isDisabled ? void 0 : title`）。
    expect(
      (container.querySelector(GENERATE_SELECTOR) as HTMLElement).getAttribute("title"),
    ).toBeNull();
  });

  it("图片卡缺提示词 ⇒ 按钮画出来但禁用 ＋ 说清缺什么（不装作能跑）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "卡", model_id: "wf-1" } })} />,
      fakeClient(),
    );
    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(container.textContent).toContain("提示词");
  });

  it("音频卡 ⇒ 不画「生成」按钮（底栏只给图片/视频；音频入口是「生成语音」）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          type: "audio",
          data: { name: "音卡", model_id: "wf-a", prompt: "念这段" },
        })}
      />,
      fakeClient(),
    );
    expect(container.querySelector(GENERATE_SELECTOR)).toBeNull();
    expect(container.querySelector('[data-testid="media-node-speech"]')).not.toBeNull();
  });
});

// ── P-232c：201 之后消费组跑状态口（2026-10-24）──────────────────────
//
// E19：同步口 201 只代表"后台已开跑"——400-after-201（后台随后失败）若不轮询，卡上
// 永远显示"已提交…产物稍后"。这一段钉：201 后起**一条**链式轮询，终态时把状态口
// 的 `error_message` 原话搬上卡面；查不到（404/410）说"状态未知"，绝不当成功。
// 节奏与清理照 `GroupNode`：一轮结算才发下一轮、退避、连续失败到数收手、卸载清 timer。
describe("P-232c：201 后消费组跑状态口", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    canvasFocusMock.focus.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  async function flushAsync(): Promise<void> {
    await act(async () => {
      for (let index = 0; index < 6; index += 1) await Promise.resolve();
    });
  }

  async function advance(milliseconds: number): Promise<void> {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(milliseconds);
    });
  }

  function taskCard(id = "card-7"): React.ReactElement {
    return (
      <MediaNode {...nodeProps({ id, type: "image", data: { name: "卡", ...TASK_CARD } })} />
    );
  }

  function clickGenerate(container: HTMLElement): void {
    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
  }

  function generateNote(container: HTMLElement): HTMLElement {
    const found = container.querySelector(NOTE_SELECTOR) as HTMLElement | null;
    if (found === null) throw new Error("generate note not rendered");
    return found;
  }

  const RUNNING_STATUS: GroupExecutionStatusResult = {
    status: "running",
    completed: 0,
    failed: 0,
    pending: 1,
    error_message: null,
  };

  it("★ failed 快照带原因 ⇒ 卡片 failed、原因翻成中文上屏、不再说「已提交」", async () => {
    const backendMessage =
      "1 node(s) failed: card-7 (workflow-unusable: no image_paths slot)";
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "failed",
        completed: 0,
        failed: 1,
        pending: 0,
        error_message: backendMessage,
      }),
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    // 在途那一拍仍是「正在生成」（201 确实发生了）——201 后只停在这里才是 E19。
    expect(generateNote(container).textContent).toContain("正在生成");
    expect(generateNote(container).textContent).not.toContain("exec-7");

    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(getExecutionStatus).toHaveBeenCalledWith("exec-7");
    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("failed");
    expect(note.getAttribute("role")).toBe("alert");
    // P-261：现场原话 `workflow-unusable: no image_paths slot` 翻成中文可行动句；
    // 原始英文不再上屏（仍在状态口回体/日志里）。
    expect(note.textContent).toContain(`生成失败：${WORKFLOW_IMAGE_SLOT_COPY}`);
    expect(note.textContent).not.toContain("workflow-unusable");
    expect(note.textContent).not.toContain("no image_paths slot");
    expect(note.textContent).not.toContain("1 node(s) failed");
    expect(note.textContent).not.toContain("正在生成");
    // ★ P-275-a（2026-10-27 用户拍板）：「失败档 内部编号 不要显示」——执行号从卡面撤掉，
    // 只留在轮询状态与后端日志里（对账靠 201 回执，不靠用户念一串内部 id）。
    expect(note.textContent).not.toContain("exec-7");
    expect(note.textContent).not.toContain("执行");

    // 终态即停：不再查（失败也不会自己变成功）。
    await advance(60_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  it("failed 但后端没给原因（error_message=null）⇒ 明说没给原因，不编", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "failed",
        completed: 0,
        failed: 1,
        pending: 0,
        error_message: null,
      }),
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("failed");
    expect(note.textContent).toContain("后端未给原因");
    expect(note.textContent).not.toContain("已提交");
  });

  it("★ succeeded ⇒ 完成句，终态后不再轮询", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      }),
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("succeeded");
    expect(note.textContent).toContain("已经完成");
    // P-277：成功档也不带执行号（与进行中同一类"正常状态"）。
    expect(note.textContent).not.toContain("exec-7");
    expect(note.textContent).not.toContain("执行");

    await advance(60_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  it("★ P-284 succeeded ⇒ 渲染层切终态 ＋ 补拉一次画布（产物自己上屏，不用手动刷新）", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      }),
    );
    const canvasRefresh = fakeCanvasRefresh();
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      canvasRefresh,
    );

    clickGenerate(container);
    await flushAsync();
    // 在途：只显示正在生成，画布不动（产物还没写）。
    expect(generateNote(container).getAttribute("data-generate-status")).toBe("polling");
    expect(canvasRefresh.pull).not.toHaveBeenCalled();

    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    // ① 状态真的送到渲染层（不是"轮询停了"就算数）。
    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("succeeded");
    expect(note.textContent).toContain("已经完成");
    // ② 产物在服务端是**新建节点**（`canvas_materializer` 写盘），本端必须补拉一次——
    //    否则界面只能等用户手动刷新（P-284 的现场）。
    expect(canvasRefresh.pull).toHaveBeenCalledTimes(1);
    // ③ 一次一发：终态后再推一分钟，不许跟着轮询重复拉。
    await advance(60_000);
    expect(canvasRefresh.pull).toHaveBeenCalledTimes(1);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  it("★ P-284 复现 d8 现场序列（4 拍 running → 第 5 拍 succeeded）⇒ 渲染层必翻转", async () => {
    // 现场读数：19:02:12/14/18/26 四拍 200（running），19:02:34 第五拍（执行已完成 2 秒）。
    // 这条用例就是把那五拍按同一节奏重放：**若真拿到 succeeded，渲染层必然切终态**——
    // 也就是说"轮询停了但文案还是正在生成"在单实例链上复现不出来（根因见回执）。
    const getExecutionStatus = vi
      .fn<() => Promise<GroupExecutionStatusResult>>()
      .mockResolvedValueOnce(RUNNING_STATUS)
      .mockResolvedValueOnce(RUNNING_STATUS)
      .mockResolvedValueOnce(RUNNING_STATUS)
      .mockResolvedValueOnce(RUNNING_STATUS)
      .mockResolvedValue({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      });
    const canvasRefresh = fakeCanvasRefresh();
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      canvasRefresh,
    );

    clickGenerate(container);
    await flushAsync();
    // 退避节奏照 GroupNode：1s → 2s → 4s → 8s → 8s（与现场五拍间隔 2/4/8/8 一致）。
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR);
    await advance(
      GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR ** 2,
    );
    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS);
    expect(getExecutionStatus).toHaveBeenCalledTimes(4);
    expect(generateNote(container).getAttribute("data-generate-status")).toBe("polling");

    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS);
    expect(getExecutionStatus).toHaveBeenCalledTimes(5);
    expect(generateNote(container).getAttribute("data-generate-status")).toBe("succeeded");
    expect(canvasRefresh.pull).toHaveBeenCalledTimes(1);

    // 终态即停：第六拍不再有。
    await advance(60_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(5);
  });

  it("★ P-284 failed ⇒ 不补拉画布（没有产物要上屏），失败原话照旧上屏", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "failed",
        completed: 0,
        failed: 1,
        pending: 0,
        error_message: "node failed",
      }),
    );
    const canvasRefresh = fakeCanvasRefresh();
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      canvasRefresh,
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(generateNote(container).getAttribute("data-generate-status")).toBe("failed");
    expect(canvasRefresh.pull).not.toHaveBeenCalled();
  });

  it("★ P-284 unknown ⇒ 不补拉画布（装了 refresh provider 也不拉）", async () => {
    // 假绿补牙（2026-10-27）：旧 unknown 用例没装 CanvasCreateRefreshProvider，
    // pull 恒为 null——变异成「unknown 也拉」仍全绿。这一条把 provider 装上，
    // 钉住 `finish` 的 `state === "succeeded"` 门：unknown 是「不知道有没有产物」，
    // 拉一次会把「不知道」渲染成「没有」。
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({ status: "unknown" }),
    );
    const canvasRefresh = fakeCanvasRefresh();
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      canvasRefresh,
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(generateNote(container).getAttribute("data-generate-status")).toBe("unknown");
    expect(canvasRefresh.pull).not.toHaveBeenCalled();
  });

  it("★ P-284 补拉失败 ⇒ 终态仍是 succeeded（结论只来自状态口），但失败要留痕", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      }),
    );
    const canvasRefresh = fakeCanvasRefresh({
      pull: vi.fn(async (): Promise<never> => {
        throw new Error("画布拉取失败");
      }),
    });
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      canvasRefresh,
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    // 执行结论来自状态口：补拉失败**不许**把「已完成」改写成失败/未知。
    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("succeeded");
    expect(note.textContent).toContain("已经完成");
    // 但也不许静默（排障要靠这一条）。
    expect(errorSpy).toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it("★ P-284 B：补拉带回新产物 ⇒ 请求把视口定位到它（不刷新不拖动也看得见）", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      }),
    );
    // Why 是 ref 对象而不是 `let flow`：赋值发生在回调里，TS 的控制流分析看不见，
    // 会把变量窄化成 `null`（`flow?.getNodes()` 于是报 "property does not exist on never"）。
    const flowRef: {
      current: ReturnType<typeof useReactFlow<CanvasFlowNode, CanvasFlowEdge>> | null;
    } = { current: null };
    const canvasRefresh = fakeCanvasRefresh({
      // 这一发模拟服务端物化出来的产物被补拉套进 store（真件在
      // `useCanvasDocument.pullAfterCreate` 里做同一件事）。
      pull: vi.fn(async (): Promise<"changed"> => {
        await act(async () => {
          flowRef.current?.setNodes((nodes) => [...nodes, generatedProductNode()]);
        });
        return "changed";
      }),
    });
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      canvasRefresh,
      <FlowStoreProbe onReady={(ready) => { flowRef.current = ready; }} />,
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    await flushAsync();
    // 产物要等 React Flow 的批次 flush；组件在同一拍会重试（见
    // `REVEAL_PRODUCT_RETRY_DELAY_MS` 的 Why），这里推进一拍重试窗口。
    await advance(REVEAL_PRODUCT_RETRY_DELAY_MS);
    await flushAsync();

    // 先证明"新产物真的进了 store"——否则下面那条会误报成"没定位"。
    expect(generateNote(container).getAttribute("data-generate-status")).toBe("succeeded");
    expect(canvasRefresh.pull).toHaveBeenCalledTimes(1);
    const storedProduct = flowRef.current
      ?.getNodes()
      .find((node) => node.id === "generated-product");
    expect(storedProduct?.assetId).toBe("asset-generated");
    expect(storedProduct?.data?.path).toBe("output_files/generated.png");
    expect(canvasFocusMock.focus).toHaveBeenCalledWith("generated-product");
    // 只定位这一次（不是每拍都抢一次视口）。
    expect(canvasFocusMock.focus).toHaveBeenCalledTimes(1);
  });

  it("★ P-284 B：产物在点击前就在画布上 ⇒ 不挪视口（别打断用户）", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      }),
    );
    const canvasRefresh = fakeCanvasRefresh();
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      canvasRefresh,
      <FlowStoreProbe
        onReady={(ready) => {
          // 点击之前这张产物就已经在图里 ⇒ 它不在"这次新出现"的集合里。
          ready.setNodes([generatedProductNode()]);
        }}
      />,
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(generateNote(container).getAttribute("data-generate-status")).toBe("succeeded");
    expect(canvasFocusMock.focus).not.toHaveBeenCalled();
  });

  it("pickFreshGeneratedNodeId：只认「新出现 + 有身份凭据」的节点", () => {
    const known = new Set(["old-product", "old-card"]);
    const oldProduct = { ...generatedProductNode("old-product") };
    const freshCard = {
      id: "fresh-card",
      type: "image",
      position: { x: 0, y: 0 },
      positions: {},
      data: { name: "空生成卡" },
    } as CanvasFlowNode;
    const freshProduct = generatedProductNode("fresh-product");

    // 新出现的空生成卡（无 assetId/path）不算产物；新出现的产物才算。
    expect(
      pickFreshGeneratedNodeId([oldProduct, freshCard, freshProduct], known),
    ).toBe("fresh-product");
    // 只有旧节点 ⇒ 不定位。
    expect(pickFreshGeneratedNodeId([oldProduct], known)).toBeNull();
  });

  it("★ unknown（404/410 折成）⇒ 明说状态未知、请查画布，不当成功", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({ status: "unknown" }),
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("unknown");
    // P-275-a：一句说清"查不到状态"，不带执行号、不写实现细节。
    expect(note.textContent).toContain("这次生成的状态没能查到");
    expect(note.textContent).toContain("请到画布上确认结果");
    expect(note.textContent).not.toContain("已经完成");
    expect(note.textContent).not.toContain("正在生成");
    // 同失败档（P-275-a）：unknown 也不带执行号——内部标识一律不上屏。
    expect(note.textContent).not.toContain("exec-7");

    // 查不到就收手，不无限重查。
    await advance(60_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  it("★ 状态查询连续失败 ⇒ 到数收手，但这是「查不到状态」不是「生成失败」", async () => {
    const getExecutionStatus = vi.fn(async (): Promise<GroupExecutionStatusResult> => {
      throw new Error("status endpoint 503");
    });
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    // 退避节奏照 GroupNode：1s → 2s → 4s → 8s，第 4 次失败收手。
    await advance(15_000);

    expect(getExecutionStatus).toHaveBeenCalledTimes(4);
    const note = generateNote(container);
    // ★ 状态口抛错 ≠ 后台生成失败：落 unknown、非红；只有 `status=failed` 才 red。
    expect(note.getAttribute("data-generate-status")).toBe("unknown");
    expect(note.getAttribute("role")).toBe("status");
    expect(note.className).not.toContain("text-destructive");
    expect(note.textContent).toContain("连着好几次都没拿到生成状态");
    expect(note.textContent).toContain("请到画布上确认结果");
    expect(note.textContent).not.toContain("生成失败");
    expect(note.textContent).not.toContain("已经完成");
  });

  it("★ 5 分钟仍在 running ⇒ 超时收手，说迟迟没有跑完、不当成功", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => RUNNING_STATUS,
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_RUN_POLL_MAX_MS + GROUP_STATUS_POLL_MAX_DELAY_MS);

    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("unknown");
    expect(note.getAttribute("role")).toBe("status");
    expect(note.textContent).toContain("迟迟没有跑完");
    expect(note.textContent).toContain("请到画布上确认结果");
    expect(note.textContent).not.toContain("已经完成");
    expect(getExecutionStatus.mock.calls.length).toBeGreaterThan(1);

    const callsAtTimeout = getExecutionStatus.mock.calls.length;
    await advance(60_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(callsAtTimeout);
  });

  it("★ 5 分钟超时的下界：4 分钟仍在轮询，5 分钟+ 才收手", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => RUNNING_STATUS,
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    // ★ 字面量 4 分钟：不引用 timeout 常量——常量被改小时不能变成负 tick 崩溃，
    //   要让变异红在“4 分钟仍 polling”这条语义断言上。
    await advance(4 * 60 * 1_000);

    const atFour = generateNote(container);
    expect(atFour.getAttribute("data-generate-status")).toBe("polling");
    expect(atFour.textContent).not.toContain("迟迟没有跑完");
    const callsAtFour = getExecutionStatus.mock.calls.length;
    expect(callsAtFour).toBeGreaterThan(1);

    await advance(60_000 + GROUP_STATUS_POLL_MAX_DELAY_MS);
    const atTimeout = generateNote(container);
    expect(atTimeout.getAttribute("data-generate-status")).toBe("unknown");
    expect(atTimeout.textContent).toContain("迟迟没有跑完");
    expect(atTimeout.textContent).toContain("请到画布上确认结果");
    const callsAtTimeout = getExecutionStatus.mock.calls.length;
    expect(callsAtTimeout).toBeGreaterThan(callsAtFour);
    await advance(60_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(callsAtTimeout);
  });

  it("★ 201 但拿不到 executionId ⇒ unknown 防御支：不轮询、请查画布", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => RUNNING_STATUS,
    );
    const client = fakeClient({
      generateImage: vi.fn(
        async (): Promise<GenerateSyncResult> => ({
          ok: true,
          nodeId: "card-run",
          executionId: "",
          plan: {},
        }),
      ),
    });
    const { container } = renderNode(
      taskCard(),
      client,
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();

    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("unknown");
    expect(note.getAttribute("role")).toBe("status");
    expect(note.textContent).toContain("执行状态查不到");
    expect(note.textContent).toContain("请到画布上确认结果");
    // 这一支不轮询；「已提交」在这是事实（201 确实回了），只不许装成终局成功。

    // 没有执行号 ⇒ 一次状态查询都不发。
    await advance(60_000);
    expect(getExecutionStatus).not.toHaveBeenCalled();
  });

  it("★ 卸载 ⇒ 清掉 timer，之后不再查", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => RUNNING_STATUS,
    );
    const view = renderNode(taskCard(), fakeClient(), fakeStatusClient(getExecutionStatus));

    clickGenerate(view.container);
    await flushAsync();
    expect(getExecutionStatus).not.toHaveBeenCalled();

    view.unmount();
    // 旧 timer 必须真被清掉（不是只靠 cancelled 标志把它拦在回调里）。
    // 「详细编辑」窗是 Radix 模态（FocusScope / DismissableLayer 自己会排 0ms 定时器），
    // 它随整棵树一起卸载——先让这些 0ms 定时器跑完，剩下的必须只有 0：
    // 轮询链若泄漏，这里会留一条（下一拍 advance 还会真的去查）。
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(vi.getTimerCount()).toBe(0);
    await advance(60_000);
    expect(getExecutionStatus).not.toHaveBeenCalled();
  });

  it("★ 201 后再次点击 ⇒ 不再发 /api/generate/*，也不起第二套轮询", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => RUNNING_STATUS,
    );
    const client = fakeClient();
    const { container } = renderNode(
      taskCard(),
      client,
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    expect(client.generateImage).toHaveBeenCalledTimes(1);
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);

    // `dispatchEvent` 绕得过 disabled（同 P-109 那条重入用例的写法）：
    // 挡第二下的必须是处理器自己的闸，不是 UI。
    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    act(() => {
      button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await flushAsync();

    expect(client.generateImage).toHaveBeenCalledTimes(1);
    // 没有第二套 timer（按钮 disabled 只是第一层，处理器自己的闸才是判据）。
    expect(vi.getTimerCount()).toBe(1);
    // 单链的下一拍在 +2s；若多起一套，+1s 就会多一发。
    await advance(2_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(2);
  });

  it("★ 201 后父组件重渲染 ⇒ 复用同一条轮询，不起第二套", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => RUNNING_STATUS,
    );
    const client = fakeClient();
    const statusClient = fakeStatusClient(getExecutionStatus);
    const element = taskCard();
    const view = renderNode(element, client, statusClient);

    clickGenerate(view.container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);

    view.rerender(
      <GenerateClientProvider value={client}>
        <ExecuteGroupClientProvider value={statusClient}>
          <ReactFlowProvider>{element}</ReactFlowProvider>
        </ExecuteGroupClientProvider>
      </GenerateClientProvider>,
    );
    await flushAsync();

    await advance(2_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(2);
  });

  it("★ 重渲染换了状态 client 引用 ⇒ 旧 timer 被清，仍只剩一条链", async () => {
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => RUNNING_STATUS,
    );
    const client = fakeClient();
    const element = taskCard();
    const firstStatusClient = fakeStatusClient(getExecutionStatus);
    const view = renderNode(element, client, firstStatusClient);

    clickGenerate(view.container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);

    // 换一个 client **对象**（effect 依赖变了）：旧 timer 必须被 cleanup 清掉，
    // 否则旧链在 +2s、新链在 +1s 各来一发，读数会多出一发。
    const secondStatusClient = fakeStatusClient(getExecutionStatus);
    view.rerender(
      <GenerateClientProvider value={client}>
        <ExecuteGroupClientProvider value={secondStatusClient}>
          <ReactFlowProvider>{element}</ReactFlowProvider>
        </ExecuteGroupClientProvider>
      </GenerateClientProvider>,
    );
    await flushAsync();

    // 只有新链的那一只 timer；旧链若没清，这里会是 2。
    expect(vi.getTimerCount()).toBe(1);
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(getExecutionStatus).toHaveBeenCalledTimes(2);
    // 新链下一拍在 +2s；旧链若还活着会在 +1s（即上面那一拍之后 1s）多一发。
    await advance(2_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(3);
  });

  it("★ 上一轮结算后重新生成 ⇒ 新链只查新 executionId，旧链不再发", async () => {
    let attempt = 0;
    const client = fakeClient({
      generateImage: vi.fn(async (): Promise<GenerateSyncResult> => {
        attempt += 1;
        return {
          ok: true,
          nodeId: `card-run-${attempt}`,
          executionId: `exec-${attempt}`,
          plan: {},
        };
      }),
    });
    const getExecutionStatus = vi.fn(
      async (executionId: string): Promise<GroupExecutionStatusResult> =>
        executionId === "exec-1"
          ? {
              status: "succeeded",
              completed: 1,
              failed: 0,
              pending: 0,
              error_message: null,
            }
          : RUNNING_STATUS,
    );
    const { container } = renderNode(
      taskCard(),
      client,
      fakeStatusClient(getExecutionStatus),
    );

    clickGenerate(container);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(generateNote(container).textContent).toContain("已经完成");
    expect(getExecutionStatus.mock.calls).toEqual([["exec-1"]]);

    clickGenerate(container);
    await flushAsync();
    expect(client.generateImage).toHaveBeenCalledTimes(2);
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(getExecutionStatus.mock.calls).toEqual([["exec-1"], ["exec-2"]]);

    await advance(60_000);
    expect(
      getExecutionStatus.mock.calls.filter(([executionId]) => executionId === "exec-1"),
    ).toHaveLength(1);
  });
});

// ── P-275：失败卡的重试与删除（2026-10-27 用户拍板）────────────────────
//
// 用户原话：「失败后 重试/删除 要功能要有 要给人重试」「失败档 内部编号 不要显示」。
// 本段钉三件：
// ① 失败提示是**一句原因**（去执行号、去工程话术）；
// ② 失败卡上真有「重试」钮，点了打 `POST /api/generation/retry`，回执的执行号接管轮询；
// ③ 失败卡上真有「删除」钮，走 A 族 `POST /api/canvas/nodes/delete` 并拉一次画布。
describe("P-275：失败卡的重试与删除", () => {
  const GENERATE_RETRY_SELECTOR = '[data-testid="media-node-generate-retry"]';
  const GENERATE_DELETE_SELECTOR = '[data-testid="media-node-generate-delete"]';
  const FAILED_RETRY_SELECTOR = '[data-testid="media-node-failed-retry"]';
  const FAILED_DELETE_SELECTOR = '[data-testid="media-node-failed-delete"]';

  beforeEach(() => {
    vi.useFakeTimers();
    canvasFocusMock.focus.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  async function flushAsync(): Promise<void> {
    await act(async () => {
      for (let index = 0; index < 8; index += 1) await Promise.resolve();
    });
  }

  async function advance(milliseconds: number): Promise<void> {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(milliseconds);
    });
  }

  function taskCard(id = "card-7"): React.ReactElement {
    return (
      <MediaNode {...nodeProps({ id, type: "image", data: { name: "卡", ...TASK_CARD } })} />
    );
  }

  function generateNote(container: HTMLElement): HTMLElement {
    const found = container.querySelector(NOTE_SELECTOR) as HTMLElement | null;
    if (found === null) throw new Error("generate note not rendered");
    return found;
  }

  function failedStatusClient(): ExecuteGroupClient {
    return fakeStatusClient(
      vi.fn(
        async (): Promise<GroupExecutionStatusResult> => ({
          status: "failed",
          completed: 0,
          failed: 1,
          pending: 0,
          error_message: "1 node(s) failed: workflow-unusable",
        }),
      ),
    );
  }

  /** 走一遍"点生成 → 状态口说 failed"，返回已失败的卡。 */
  async function failTheCard(
    container: HTMLElement,
  ): Promise<void> {
    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);
    await flushAsync();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
  }

  it("★ P-267：失败 + 无 path ⇒ 卡面失败脸（中文可执行句），不再「还没生成」", async () => {
    // 现场形状：同步口 201 后后台失败，状态口的 error_message 是组跑聚合句
    // `N node(s) failed: <id> (<引擎原因>)`。卡面要显示**括号里那句中文**，
    // 不显示 `1 node(s) failed` 与节点 id（P-275-a：失败档内部编号不要显示）。
    const statusClient = fakeStatusClient(
      vi.fn(
        async (): Promise<GroupExecutionStatusResult> => ({
          status: "failed",
          completed: 0,
          failed: 1,
          pending: 0,
          error_message:
            "1 node(s) failed: card-7 (本地运行时未启动或不可达——请先在「环境」页的「运行环境」里点「启动」，启动完成后再试一次。)",
        }),
      ),
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      statusClient,
      undefined,
      undefined,
      fakeOps().client,
    );

    await failTheCard(container);

    const face = container.querySelector('[data-testid="media-node-face-failed"]');
    expect(face).not.toBeNull();
    expect(container.querySelector('[data-testid="media-node-face-empty"]')).toBeNull();
    expect(container.querySelector('[data-testid="media-node-face-idle"]')).toBeNull();
    expect(face?.textContent).toContain("本地运行时未启动或不可达");
    expect(face?.textContent).toContain("「环境」页");
    // 内部编号与英文聚合前缀都不许上卡面。
    expect(face?.textContent).not.toContain("1 node(s) failed");
    expect(face?.textContent).not.toContain("card-7");
    // 出路仍在卡上（既有工具条那一排）。
    expect(container.querySelector(GENERATE_RETRY_SELECTOR)).not.toBeNull();
    expect(container.querySelector(GENERATE_DELETE_SELECTOR)).not.toBeNull();
  });

  it("★ P-275：后端新中文聚合句直出卡面——不二次包裹、不露内部 id", async () => {
    // P-275（2026-11-04）起 `run_layers` 的 `error_message` 已是
    // 「失败 N 个任务：<原因>」；卡面原样显示这句，不再叠一层兜底文案。
    const backendMessage =
      "失败 1 个任务：本地运行时未启动或不可达——请先在「环境」页的「运行环境」里点「启动」，启动完成后再试一次。";
    const statusClient = fakeStatusClient(
      vi.fn(
        async (): Promise<GroupExecutionStatusResult> => ({
          status: "failed",
          completed: 0,
          failed: 1,
          pending: 0,
          error_message: backendMessage,
        }),
      ),
    );
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      statusClient,
      undefined,
      undefined,
      fakeOps().client,
    );

    await failTheCard(container);

    const face = container.querySelector('[data-testid="media-node-face-failed"]');
    expect(face).not.toBeNull();
    expect(face?.textContent).toContain("失败 1 个任务：");
    expect(face?.textContent).toContain("本地运行时未启动或不可达");
    // 不二次包裹：不再出现"生成服务异常"这类兜底句。
    expect(face?.textContent).not.toContain("生成服务异常");
    // 内部编号与旧英文壳都不许上卡面。
    expect(face?.textContent).not.toContain("node(s) failed");
    expect(face?.textContent).not.toContain("card-7");
  });

  it("★ 失败 ⇒ 原因一句（无执行号）＋「重试」「删除」都在卡上", async () => {
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      failedStatusClient(),
      undefined,
      undefined,
      fakeOps().client,
    );

    await failTheCard(container);

    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("failed");
    expect(note.textContent).toContain("生成失败");
    // P-261：`workflow-unusable` 是已知引擎码 ⇒ 中文通用句；英文码不再上屏。
    expect(note.textContent).toContain(WORKFLOW_UNUSABLE_COPY);
    expect(note.textContent).not.toContain("workflow-unusable");
    // 用户点名：失败档的内部编号不要显示。
    expect(note.textContent).not.toContain("exec-7");
    expect(note.textContent).not.toContain("执行");
    expect(note.textContent).not.toContain("execution");
    // 「原因一句＋重试＋删除」三件同屏。
    expect(container.querySelector(GENERATE_RETRY_SELECTOR)).not.toBeNull();
    expect(container.querySelector(GENERATE_DELETE_SELECTOR)).not.toBeNull();
    // P-275 返工：动作主次——重试＝主 CTA（墨黑），删除＝次级纸白＋hover 转红。
    const retry = container.querySelector(GENERATE_RETRY_SELECTOR) as HTMLButtonElement;
    const remove = container.querySelector(GENERATE_DELETE_SELECTOR) as HTMLButtonElement;
    expect(retry.className).toContain("bg-primary");
    expect(remove.className).toContain("bg-card");
    expect(remove.className).toContain("hover:text-destructive");
    // 动作组有可读的 group 语义（不是一排裸按钮）。
    const actionGroup = container.querySelector(
      '[data-testid="media-node-generate-retry-actions"]',
    );
    expect(actionGroup?.getAttribute("role")).toBe("group");
    expect(actionGroup?.getAttribute("aria-label")).toBe("失败处理");
  });

  it.each(["image", "video"] as const)(
    "E96：%s 卡本轮生成失败后，重试入口就在卡面而不是只藏在详细编辑窗",
    async (nodeType) => {
      const { container } = renderNode(
        <MediaNode
          {...nodeProps({
            id: `failed-${nodeType}`,
            type: nodeType,
            data: { name: "卡", ...TASK_CARD },
          })}
        />,
        fakeClient(),
        failedStatusClient(),
        undefined,
        undefined,
        fakeOps().client,
      );

      await failTheCard(container);

      const retry = container.querySelector(GENERATE_RETRY_SELECTOR);
      const cardFace = container.querySelector('[data-testid="canvas-media-node"]');
      expect(retry).not.toBeNull();
      expect(cardFace?.contains(retry)).toBe(true);
    },
  );

  it("E96：音频合成失败后，卡面能直接重新生成并真发第二次请求", async () => {
    const generateSpeech = vi
      .fn()
      .mockRejectedValueOnce(new Error("语音服务不可用"))
      .mockResolvedValue({ ok: true as const, path: "a.mp3", duration: 1 });
    const client = fakeClient({ generateSpeech });
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "failed-audio",
          type: "audio",
          data: { name: "音卡", prompt: "念这一段" },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector('[data-testid="media-node-speech"]') as HTMLElement);
    await flushAsync();
    expect(generateSpeech).toHaveBeenCalledTimes(1);

    const cardFace = container.querySelector('[data-testid="canvas-media-node"]');
    const retry = cardFace?.querySelector('[data-testid="media-node-speech-retry"]') as
      | HTMLButtonElement
      | null
      | undefined;
    expect(retry).not.toBeNull();
    fireEvent.click(retry as HTMLButtonElement);
    await flushAsync();
    expect(generateSpeech).toHaveBeenCalledTimes(2);
  });

  it("★ 点重试 ⇒ 真打重试口（node.id），回执的执行号接管轮询", async () => {
    const ops = fakeOps();
    // 第一拍：失败（把卡带进失败态）；重试之后：running（新执行号在跑）。
    const getExecutionStatus = vi
      .fn<() => Promise<GroupExecutionStatusResult>>()
      .mockResolvedValueOnce({
        status: "failed",
        completed: 0,
        failed: 1,
        pending: 0,
        error_message: "1 node(s) failed: workflow-unusable",
      })
      .mockResolvedValue({
        status: "running",
        completed: 0,
        failed: 0,
        pending: 1,
        error_message: null,
      });
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      undefined,
      undefined,
      ops.client,
    );

    await failTheCard(container);
    fireEvent.click(container.querySelector(GENERATE_RETRY_SELECTOR) as HTMLElement);
    await flushAsync();

    expect(ops.retryGeneration).toHaveBeenCalledWith("card-7");
    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("polling");
    expect(note.textContent).toContain("正在生成");

    // 重试回执里的执行号真的接管了轮询（不是拿旧号查）。
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(getExecutionStatus).toHaveBeenCalledWith("exec-retry-1");
  });

  it("★ 重试中 ⇒ 重试钮 aria-busy=true（在途语义，不只看文案）", async () => {
    let resolveRetry!: (result: GenerationRetryResult) => void;
    const pendingRetry = new Promise<GenerationRetryResult>((resolve) => {
      resolveRetry = resolve;
    });
    const ops = fakeOps({ retryGeneration: vi.fn(() => pendingRetry) });
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      failedStatusClient(),
      undefined,
      undefined,
      ops.client,
    );

    await failTheCard(container);
    fireEvent.click(container.querySelector(GENERATE_RETRY_SELECTOR) as HTMLElement);
    await flushAsync();

    const busy = container.querySelector(GENERATE_RETRY_SELECTOR) as HTMLButtonElement;
    expect(busy.getAttribute("aria-busy")).toBe("true");
    expect(busy.disabled).toBe(true);

    // 收束 pending，避免留下悬挂 promise；成功后失败动作组退出，按钮不再需要复位到可点。
    await act(async () => {
      resolveRetry({ ok: true, nodeId: "card-7", executionId: "exec-retry-1" });
    });
    await flushAsync();
    expect(container.querySelector(GENERATE_RETRY_SELECTOR)).toBeNull();
  });

  it("★ 重试被拒（后端 400 原话）⇒ 原话上屏 role=alert，不起轮询", async () => {
    const ops = fakeOps({
      retryGeneration: vi.fn(async () => {
        throw new Error("这张卡现在不能重试");
      }),
    });
    const getExecutionStatus = vi
      .fn<() => Promise<GroupExecutionStatusResult>>()
      .mockResolvedValue({
        status: "failed",
        completed: 0,
        failed: 1,
        pending: 0,
        error_message: "1 node(s) failed: workflow-unusable",
      });
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      fakeStatusClient(getExecutionStatus),
      undefined,
      undefined,
      ops.client,
    );

    await failTheCard(container);
    const callsBeforeRetry = getExecutionStatus.mock.calls.length;
    fireEvent.click(container.querySelector(GENERATE_RETRY_SELECTOR) as HTMLElement);
    await flushAsync();

    const note = generateNote(container);
    expect(note.getAttribute("data-generate-status")).toBe("failed");
    expect(note.textContent).toContain("这张卡现在不能重试");
    expect(note.getAttribute("role")).toBe("alert");
    // 重试没接上就**不许起新一轮轮询**（只有最初那一拍失败查询）。
    await advance(60_000);
    expect(getExecutionStatus).toHaveBeenCalledTimes(callsBeforeRetry);
  });

  it("★ 重试成功后 pull 回 unchanged ⇒ 补一次 reload（失败面才会翻回任务卡）", async () => {
    // 真机逮住的那一格：重试只改 data.status（结构指纹不变）⇒ 只 pull 会把失败面留在卡上。
    const canvasRefresh = fakeCanvasRefresh({ pull: vi.fn(async (): Promise<"unchanged"> => "unchanged") });
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      failedStatusClient(),
      canvasRefresh,
      null,
      fakeOps().client,
    );

    await failTheCard(container);
    fireEvent.click(container.querySelector(GENERATE_RETRY_SELECTOR) as HTMLElement);
    await flushAsync();

    expect(canvasRefresh.pull).toHaveBeenCalledTimes(1);
    expect(canvasRefresh.reload).toHaveBeenCalledTimes(1);
  });

  it("★ 点删除 ⇒ nodes/delete 带这张卡 id，成功后拉一次画布", async () => {
    const canvasRefresh = fakeCanvasRefresh();
    const { container } = renderNodeWithCanvasRefresh(
      taskCard(),
      fakeClient(),
      failedStatusClient(),
      canvasRefresh,
      null,
      fakeOps().client,
    );

    await failTheCard(container);
    fireEvent.click(container.querySelector(GENERATE_DELETE_SELECTOR) as HTMLElement);
    await flushAsync();

    expect(nodeOpsMock.deleteNodes).toHaveBeenCalledWith(["card-7"]);
    expect(canvasRefresh.pull).toHaveBeenCalledTimes(1);
  });

  it("★ 删除失败 ⇒ 后端原话上屏 role=alert", async () => {
    nodeOpsMock.deleteNodes.mockRejectedValueOnce(new Error("节点删除失败：磁盘忙"));
    const { container } = renderNode(
      taskCard(),
      fakeClient(),
      failedStatusClient(),
      undefined,
      undefined,
      fakeOps().client,
    );

    await failTheCard(container);
    fireEvent.click(container.querySelector(GENERATE_DELETE_SELECTOR) as HTMLElement);
    await flushAsync();

    const note = generateNote(container);
    expect(note.textContent).toContain("节点删除失败：磁盘忙");
    expect(note.getAttribute("role")).toBe("alert");
  });

  it("★ 失败面（data.status=error）⇒ 卡上也有「重试」「删除」（重读之后的卡）", async () => {
    const ops = fakeOps();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "card-9",
          type: "image",
          data: { name: "卡", ...TASK_CARD, status: "error", errorMessage: "上次失败" },
        })}
      />,
      fakeClient(),
      fakeStatusClient(),
      undefined,
      undefined,
      ops.client,
    );

    expect(container.querySelector('[data-testid="media-node-face-failed"]')?.getAttribute("role")).toBe(
      "alert",
    );
    const retry = container.querySelector(FAILED_RETRY_SELECTOR) as HTMLButtonElement | null;
    expect(retry).not.toBeNull();
    expect(retry?.disabled).toBe(false);
    expect(container.querySelector(FAILED_DELETE_SELECTOR)).not.toBeNull();

    fireEvent.click(retry as HTMLElement);
    await flushAsync();
    expect(ops.retryGeneration).toHaveBeenCalledWith("card-9");
    // P-275 返工：回执归失败面（动作按钮旁边），不再落在卡内滚动区下面的生成块里。
    const failureNote = container.querySelector(
      '[data-testid="media-node-failed-note"]',
    ) as HTMLElement | null;
    expect(failureNote).not.toBeNull();
    expect(failureNote?.textContent).toContain("正在生成");
    // 同一句话不许在卡上出现两次（生成块那一处让位）。
    expect(container.querySelector(NOTE_SELECTOR)).toBeNull();
  });

  it("★ 失败面的删除钮真打 nodes/delete（不只是画出来）", async () => {
    const canvasRefresh = fakeCanvasRefresh();
    const { container } = renderNodeWithCanvasRefresh(
      <MediaNode
        {...nodeProps({
          id: "card-9",
          type: "image",
          data: { name: "卡", ...TASK_CARD, status: "error", errorMessage: "上次失败" },
        })}
      />,
      fakeClient(),
      failedStatusClient(),
      canvasRefresh,
      null,
      fakeOps().client,
    );

    const remove = container.querySelector(FAILED_DELETE_SELECTOR) as HTMLElement | null;
    expect(remove).not.toBeNull();
    fireEvent.click(remove as HTMLElement);
    await flushAsync();

    expect(nodeOpsMock.deleteNodes).toHaveBeenCalledWith(["card-9"]);
    expect(canvasRefresh.pull).toHaveBeenCalledTimes(1);
  });

  it("★ status=recoverable_error 不画重试（五态里不可重跑——假按钮不许画）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "card-9",
          type: "image",
          data: { name: "卡", ...TASK_CARD, status: "recoverable_error" },
        })}
      />,
      fakeClient(),
    );

    expect(container.querySelector(FAILED_RETRY_SELECTOR)).toBeNull();
    expect(container.querySelector(FAILED_DELETE_SELECTOR)).toBeNull();
  });
});

// ── P-109：音频卡语音块（2026-10-19）──────────────────────────────────
//
// 这一段钉的是**另一条入口**：音频卡不要求 `model_id`（真实音频产品卡没有这一格），
// 体也不带 `model_id`/`backend:"comfyui"`——语音口把那格当 TTS 模型名读，而建卡口
// 的 `model_id` 是工作流 id。判据与传输面：`generation/generationApi.ts` 的
// `GenerateSpeechBody` / `POST /api/generate/speech`。
describe("音频卡语音块（P-109）", () => {
  const SPEECH_SELECTOR = '[data-testid="media-node-speech"]';
  const SPEECH_NOTE_SELECTOR = '[data-testid="media-node-speech-note"]';

  it("音频产品卡（无 model_id、有 voiceId）⇒ 按钮可点，体＝auto／trim 后提示词／文件名／源节点，且无 model_id", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-7",
          type: "audio",
          data: { name: "音卡", prompt: " 念这段 ", voiceId: "happyreading1" },
        })}
      />,
      client,
    );

    const button = container.querySelector(SPEECH_SELECTOR) as HTMLButtonElement;
    expect(button).not.toBeNull();
    expect(button.disabled).toBe(false);
    expect(button.textContent).toContain("生成语音");

    fireEvent.click(button);
    await waitFor(() => expect(client.generateSpeech).toHaveBeenCalledTimes(1));
    expect(client.generateSpeech).toHaveBeenCalledWith({
      backend: "auto",
      prompt: "念这段",
      filename: "txt2audio-audio-7",
      source_node_id: "audio-7",
      params: { voice_id: "happyreading1" },
    });
    // ★ 两条禁令逐条钉：建卡口的 model_id（工作流 id）不进语音口；路线不是 comfyui。
    const body = (client.generateSpeech as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body).not.toHaveProperty("model_id");
    expect(body.backend).not.toBe("comfyui");
  });

  it("★ P-360：语音口同一条规则——填了提示词不保存 ⇒ 先 flush 草稿，体里带**新值**", async () => {
    const client = fakeClient();
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const { container } = renderNodeWithWrite(
      <MediaNode
        {...nodeProps({
          id: "audio-p360",
          type: "audio",
          data: { name: "音卡", prompt: "旧台词" },
        })}
      />,
      client,
      updateNodeData,
    );

    const input = await waitFor(() => {
      const element = container.querySelector(PROMPT_INPUT_SELECTOR);
      expect(element).not.toBeNull();
      return element as HTMLTextAreaElement;
    });
    fireEvent.change(input, { target: { value: "新台词" } });

    fireEvent.click(container.querySelector(SPEECH_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateSpeech).toHaveBeenCalledTimes(1));
    expect(updateNodeData).toHaveBeenCalledWith("audio-p360", { prompt: "新台词" });
    const body = (client.generateSpeech as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.prompt).toBe("新台词");
  });

  it("没有音色 ⇒ 体里**没有 params**（服务端缺省 Friendly_Person）", async () => {    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-8",
          type: "audio",
          data: { name: "音卡", prompt: "念这段" },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(SPEECH_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateSpeech).toHaveBeenCalledTimes(1));
    const body = (client.generateSpeech as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body).not.toHaveProperty("params");
    expect(body.backend).toBe("auto");
  });

  it("蛇形 voice_id 也认（真实节点的持久化键）", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-9",
          type: "audio",
          data: { name: "音卡", prompt: "念这段", voice_id: "snake_voice" },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(SPEECH_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.generateSpeech).toHaveBeenCalledTimes(1));
    const body = (client.generateSpeech as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.params).toEqual({ voice_id: "snake_voice" });
  });

  it("提示词只有空白 ⇒ 按钮禁用＋内联原因含「提示词」，点了也不发请求", () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-10",
          type: "audio",
          data: { name: "音卡", prompt: "   \n\t ", voiceId: "happyreading1" },
        })}
      />,
      client,
    );

    const button = container.querySelector(SPEECH_SELECTOR) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(container.textContent).toContain("提示词");
    // `dispatchEvent` 能绕 `disabled`；处理器自己也要挡住（不能只靠 UI）。
    fireEvent.click(button);
    expect(client.generateSpeech).not.toHaveBeenCalled();
  });

  it("成功 ⇒ 提示含成品路径与「刷新一下就能看到」（无推送层，后端已入册回画布）", async () => {
    const client = fakeClient({
      generateSpeech: vi.fn(
        async (): Promise<GenerateSpeechResult> => ({
          ok: true,
          path: "audio/out.mp3",
          duration: 2.5,
        }),
      ),
    });
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-11",
          type: "audio",
          data: { name: "音卡", prompt: "念这段" },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(SPEECH_SELECTOR) as HTMLElement);
    await waitFor(() =>
      expect(container.querySelector(SPEECH_NOTE_SELECTOR)).not.toBeNull(),
    );
    const note = container.querySelector(SPEECH_NOTE_SELECTOR);
    expect(note?.textContent).toContain("audio/out.mp3");
    expect(note?.textContent).toContain("刷新一下就能看到");
    expect(note?.getAttribute("role")).toBe("status");
  });

  it("失败 ⇒ 亮后端原话（role=alert），不静默", async () => {
    const client = fakeClient({
      generateSpeech: vi.fn(async (): Promise<GenerateSpeechResult> => {
        throw new Error("语音上游 500");
      }),
    });
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-12",
          type: "audio",
          data: { name: "音卡", prompt: "念这段" },
        })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(SPEECH_SELECTOR) as HTMLElement);
    await waitFor(() =>
      expect(container.querySelector(SPEECH_NOTE_SELECTOR)?.getAttribute("role")).toBe(
        "alert",
      ),
    );
    expect(container.querySelector(SPEECH_NOTE_SELECTOR)?.textContent).toContain(
      "语音上游 500",
    );
  });

  it("合成中连点两下 ⇒ 只发一次（重入闸走 ref）", async () => {
    const deferred: { release: (() => void) | null } = { release: null };
    const client = fakeClient({
      generateSpeech: vi.fn(
        () =>
          new Promise<GenerateSpeechResult>((resolve) => {
            deferred.release = () =>
              resolve({ ok: true, path: "audio/out.mp3", duration: 1 });
          }),
      ),
    });
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-13",
          type: "audio",
          data: { name: "音卡", prompt: "念这段" },
        })}
      />,
      client,
    );

    const button = container.querySelector(SPEECH_SELECTOR) as HTMLButtonElement;
    // ★ "同一拍"：两下放在**同一个 act** 里——第一下引发的重渲染要等 act 结束才落，
    // 所以第二下时 `disabled` 仍是 false（React 对 disabled 钮根本不派发 onClick，
    // 靠它挡不住"同一拍"）；挡第二下的只能是 ref 闸。`fireEvent.click` 每次自带
    // 一个 act，会把两下拆成两拍 ⇒ 这里直接 `dispatchEvent`（也绕得过 disabled）。
    act(() => {
      button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(client.generateSpeech).toHaveBeenCalledTimes(1);
    expect(button.disabled).toBe(true);

    deferred.release?.();
    await waitFor(() =>
      expect(container.querySelector(SPEECH_NOTE_SELECTOR)).not.toBeNull(),
    );
  });

  it("非音频卡不画语音块（图片／视频产品卡）", () => {
    for (const type of ["image", "video"] as const) {
      const { container } = renderNode(
        <MediaNode
          {...nodeProps({
            id: `card-${type}`,
            type,
            data: { name: "卡", prompt: "念这段", voiceId: "happyreading1" },
          })}
        />,
        fakeClient(),
      );
      expect(container.querySelector(SPEECH_SELECTOR)).toBeNull();
      cleanup();
    }
  });

  it("★ 音频卡「管理音色」：控件在卡上，触发即把 voices 页签投给素材库通道（2026-10-23 迁页入口）", () => {
    // 为什么钉这一跳：音色的**管理面**（浏览/克隆/设计/去噪）已从模型台迁进素材库，
    // 卡内只剩这枚链接；它若丢了或投错页签，用户从画布就再也走不到音色管理面。
    // 判据三层：① 控件在；② href 是素材库页（键盘/状态栏语义）；③ 点击拦默认跳转、
    // 把 `voices` 交给壳层通道（导航与投递由通道统一做，画布不自己拼路由）。
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "audio-manage",
          type: "audio",
          data: { name: "音卡", prompt: "念这段" },
        })}
      />,
      fakeClient(),
    );

    const link = container.querySelector(
      '[data-testid="media-node-manage-voices"]',
    ) as HTMLAnchorElement | null;
    expect(link).not.toBeNull();
    expect(link?.textContent).toBe("管理音色");
    expect(link?.getAttribute("href")).toBe("#/assets");

    // `fireEvent.click` 回 false ＝ `preventDefault` 被调过（真实浏览器里那条默认
    // 导航已交给通道，两套路由不会各走各的）。
    const defaultNavigationRan = fireEvent.click(link as HTMLAnchorElement);
    expect(defaultNavigationRan).toBe(false);
    expect(focusChannelMock.openAssetsTab).toHaveBeenCalledTimes(1);
    expect(focusChannelMock.openAssetsTab).toHaveBeenCalledWith(ASSETS_VOICES_TAB_ID);
    expect(ASSETS_VOICES_TAB_ID).toBe("voices");
  });
});

// ── P-275 返工：空态/缺路径的下一步（2026-10-27）───────────────────────
//
// ui-ux-pro-max：「错误/空态要给出下一步」。这两条钉**呈现契约**——
// 空卡不只报"还没生成"、缺路径不只报"路径缺失"。
describe("P-275 返工：空态与缺路径的下一步", () => {
  it("任务卡空态 ⇒ 指向卡内已有的生成入口（想开始生成，先把提示词填好，再点「生成」）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ id: "idle-1", type: "image", data: { name: "卡", model_id: "wf-1" } })}
      />,
      fakeClient(),
    );
    const face = container.querySelector('[data-testid="media-node-face-idle"]');
    expect(face).not.toBeNull();
    expect(face?.textContent).toContain("还没生成");
    expect(face?.textContent).toContain("想开始生成，先把提示词填好，再点「生成」");
  });

  it("没有生成入口的卡 ⇒ 不假装有「生成」，只说这张卡还没有内容", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "idle-2",
          type: "file",
          data: { name: "插件卡", currentWorkflowId: "h3_t2v" },
        })}
      />,
      fakeClient(),
    );
    const face = container.querySelector('[data-testid="media-node-face-idle"]');
    expect(face?.textContent).toContain("这张卡目前是空的");
    expect(face?.textContent).not.toContain("点「生成」");
  });

  it("音频空卡 ⇒ 指向「生成语音」，不指向那张卡上禁用的「生成」", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "idle-audio",
          type: "audio",
          data: { name: "音卡", model_id: "wf-audio" },
        })}
      />,
      fakeClient(),
    );
    // ★ 用户令 2026-10-30：空白音频卡＝波形占位＋禁用播放钮＋一句下一步，
    // 不再是「空白卡／这张卡目前是空的」的空脸。
    expect(container.querySelector('[data-testid="media-node-audio-stage"]')).not.toBeNull();
    expect(
      container.querySelector('[data-testid="media-node-waveform-placeholder"]'),
    ).not.toBeNull();
    expect(container.textContent).toContain("还没有音频，选择文件或生成语音");
    expect(container.textContent).not.toContain("点「生成」开始");
  });

  it("缺路径卡 ⇒ 给出下一步；「路径缺失」仍只有一个状态标签", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "missing-1", type: "image", data: { name: "没有路径" } })} />,
      fakeClient(),
    );
    const face = container.querySelector('[data-testid="media-node-face-missing-path"]');
    expect(face).not.toBeNull();
    expect(face?.getAttribute("role")).toBe("status");
    expect(face?.textContent).toContain("这个文件不在工作区");
    expect(screen.getAllByText(/路径缺失/)).toHaveLength(1);
  });

  it("★ 三态文案分离：空任务 / 缺路径 / 媒体加载失败各一句下一步", () => {
    const emptyView = renderNode(
      <MediaNode
        {...nodeProps({ id: "empty-1", type: "image", data: { name: "卡", model_id: "wf-1" } })}
      />,
      fakeClient(),
    );
    const emptyText =
      emptyView.container.querySelector('[data-testid="media-node-face-idle"]')?.textContent ?? "";
    emptyView.unmount();

    const missingView = renderNode(
      <MediaNode
        {...nodeProps({ id: "missing-1", type: "image", data: { name: "没有路径" } })}
      />,
      fakeClient(),
    );
    const missingText =
      missingView.container.querySelector('[data-testid="media-node-face-missing-path"]')?.textContent ??
      "";
    missingView.unmount();

    const mediaView = renderNode(
      <MediaNode
        {...nodeProps({ id: "media-1", type: "image", data: { name: "图", path: "media/missing.png" } })}
      />,
      fakeClient(),
    );
    fireEvent.error(mediaView.container.querySelector("img") as Element);
    const mediaText = screen.getByTestId("media-node-media-load-hint").textContent ?? "";
    mediaView.unmount();

    // 三句各不相同，且各自给出可执行的下一步。
    expect(new Set([emptyText, missingText, mediaText]).size).toBe(3);
    expect(emptyText).toContain("想开始生成，先把提示词填好，再点「生成」");
    expect(missingText).toContain("重新导入");
    expect(mediaText).toContain("刷新画布");
  });
});

// ── 上游文本读取质量（2026-10-27 复核整改）──────────────────────────────
//
// 判据来源：`loadReferenceTextContent`——`[...new Set(paths)]`
// 按 **path** 去重、`Promise.all(uniquePaths.map(...))` 并行；失败口径按我方更严的
// 登记（任一条失败即 reject，调用方不发请求）。
describe("loadUpstreamTextContent：多上游 / 同 path / 单条失败", () => {
  const textNode = (id: string, path: string): CanvasFlowNode => ({
    id,
    type: "text",
    position: { x: 0, y: 0 },
    positions: {},
    data: { path },
  });
  const byId = (nodes: CanvasFlowNode[]) => {
    const map = new Map(nodes.map((node) => [node.id, node]));
    return (nodeId: string) => map.get(nodeId);
  };

  it("多上游：并行读（未 resolve 就已全部发出）且结果保持 source 顺序", async () => {
    const resolvers = new Map<string, (value: string) => void>();
    const client: TextContentClient = {
      loadTextContent: vi.fn(
        (nodeId: string) =>
          new Promise<string>((resolve) => {
            resolvers.set(nodeId, resolve);
          }),
      ),
      saveTextContent: vi.fn(async () => {}),
    };
    const promise = loadUpstreamTextContent(
      ["s1", "s2"],
      byId([textNode("s1", "notes/a.md"), textNode("s2", "notes/b.md")]),
      client,
    );
    // 并行判据：两条都没 resolve，两次读取已经发出去（循环里逐个 await 只会发出一次）。
    expect(client.loadTextContent).toHaveBeenCalledTimes(2);
    expect(client.loadTextContent).toHaveBeenNthCalledWith(1, "s1");
    expect(client.loadTextContent).toHaveBeenNthCalledWith(2, "s2");
    // 故意让后一条先回：Promise.all 保序 ⇒ 拼接顺序仍是 s1 → s2。
    resolvers.get("s2")?.("  第二段  ");
    resolvers.get("s1")?.("  第一段  ");
    await expect(promise).resolves.toBe("第一段\n\n第二段");
  });

  it("同 path 去重：两个文本节点指向同一文件只读一次", async () => {
    const client: TextContentClient = {
      loadTextContent: vi.fn(async () => "同一份正文"),
      saveTextContent: vi.fn(async () => {}),
    };
    await expect(
      loadUpstreamTextContent(
        ["a", "b"],
        byId([textNode("a", "notes/same.md"), textNode("b", "notes/same.md")]),
        client,
      ),
    ).resolves.toBe("同一份正文");
    expect(client.loadTextContent).toHaveBeenCalledTimes(1);
    expect(client.loadTextContent).toHaveBeenCalledWith("a");
  });

  it("其中一条读失败 ⇒ 整体 reject，错误带出是哪一条", async () => {
    const client: TextContentClient = {
      loadTextContent: vi.fn(async (nodeId: string) => {
        if (nodeId === "bad") throw new Error("磁盘读不到");
        return "ok";
      }),
      saveTextContent: vi.fn(async () => {}),
    };
    await expect(
      loadUpstreamTextContent(
        ["s1", "bad"],
        byId([textNode("s1", "notes/a.md"), textNode("bad", "notes/b.md")]),
        client,
      ),
    ).rejects.toThrow("上游文本节点「bad」这次读取没有成功，具体的失败原因在下面：磁盘读不到");
  });

  it("★ 两条上游里一条读失败 ⇒ 点击时亮原话且不发请求", async () => {
    const client = fakeClient();
    const textClient: TextContentClient = {
      loadTextContent: vi.fn(async (nodeId: string) => {
        if (nodeId === "src-bad") throw new Error("第二段读取失败");
        return "第一段正文";
      }),
      saveTextContent: vi.fn(async () => {}),
    };
    const sources: CanvasFlowNode[] = [
      {
        id: "src-ok",
        type: "text",
        position: { x: 0, y: 0 },
        positions: {},
        data: { path: "notes/a.md" },
      },
      {
        id: "src-bad",
        type: "text",
        position: { x: 0, y: 200 },
        positions: {},
        data: { path: "notes/b.md" },
      },
    ];
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "card-7",
          type: "image",
          data: { name: "卡", model_id: "wf-1", prompt: "画猫" },
        })}
      />,
      client,
      sources,
      [graphEdge("src-ok", "card-7"), graphEdge("src-bad", "card-7")],
      fakeStatusClient(),
      textClient,
    );

    const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("第二段读取失败");
    expect(client.generateImage).not.toHaveBeenCalled();
  });
});

// ── ★★ P-358（2026-10-29）：生成时回显「这次吃了哪几路」 ──────────────────
//
// 用户真机原话「无法验证节点之间能否传参」：连线确实在传，缺的是**可见反馈**。
// 判据只有一条：回显必须按 `handleGenerate` **实际发出去的那份体**计数，不另算一份
// 猜的（`resolveCardGeneration` 的 `body` 是唯一事实）。四路齐全的组合在现有工作流
// 里不存在——能力集合两两不相交（`cardGeneration.ts` 的 `IMAGE/VIDEO/AUDIO_REFERENCE_*`），
// 所以「四路都进体」那一格钉在**计数缝**上（入参就是出体形状）；卡面另外钉两格
// 真实组合：图片卡（图片）与 h3_lipsync（视频＋音频＋文本）。
const REFERENCES_SELECTOR = '[data-testid="media-node-generate-references"]';

describe("★★ P-358：生成时回显本次吃进的参考路线", () => {
  it("四路都进请求体 ⇒ 计数逐字：图片 2、视频 1、音频 1、文本 1", () => {
    // 体形状照真件：prompt 由 `composePromptWithReferenceText` 拼成（与
    // `resolveCardGeneration` 同一条路），三个路径桶就是 DTO 那三格。
    const body = {
      prompt: composePromptWithReferenceText("参考正文", "画一只猫"),
      image_paths: ["images/a.png", "images/b.png"],
      video_paths: ["media/v.mp4"],
      audio_paths: ["media/a.mp3"],
    };

    const counts = summarizeGenerationReferences(body, "参考正文");

    expect(counts).toEqual({ image: 2, video: 1, audio: 1, text: 1 });
    expect(formatGenerationReferencesCount(counts)).toBe(
      "本次参考：图片 2、视频 1、音频 1、文本 1",
    );
  });

  it("文本没拼进 prompt（读出来是空串）⇒ 文本那一路不计；全空 ⇒ 没有回显句", () => {
    const counts = summarizeGenerationReferences({ prompt: "只有卡上提示词" }, "");
    expect(counts).toEqual({ image: 0, video: 0, audio: 0, text: 0 });
    expect(formatGenerationReferencesCount(counts)).toBeNull();
  });

  it("★ 只连图片 ⇒ 回显只报图片几路（数从发出去的那份体来）", async () => {
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({ id: "card-7", type: "image", data: { name: "卡", ...TASK_CARD } })}
      />,
      client,
      [
        imageSourceNode("src-image-1", "images/a.png"),
        imageSourceNode("src-image-2", "images/b.png"),
      ],
      [graphEdge("src-image-1", "card-7"), graphEdge("src-image-2", "card-7")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/a.png", "images/b.png"]);
    const echo = await screen.findByTestId("media-node-generate-references");
    expect(echo.textContent).toBe("本次参考：图片 2");
  });

  it("★ 两条边指向同一张图 ⇒ 体里只有一条、回显按体算 1（不按边数猜）", async () => {
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({ id: "card-7", type: "image", data: { name: "卡", ...TASK_CARD } })}
      />,
      client,
      [imageSourceNode("src-image", "images/a.png")],
      [graphEdge("src-image", "card-7"), graphEdge("src-image", "card-7")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/a.png"]);
    const echo = await screen.findByTestId("media-node-generate-references");
    expect(echo.textContent).toBe("本次参考：图片 1");
  });

  it("★ 视频卡连视频＋音频＋文本 ⇒ 三路都报（视频 1、音频 1、文本 1）", async () => {
    // 两个资产行必须**一次**种进快照：`setReady` 是整表替换（分行种会互相抹掉）。
    getAssetIndexStore().setReady(
      [
        { id: "asset-v", path: "media/v.mp4", type: "video" },
        { id: "asset-a", path: "media/a.mp3", type: "audio" },
      ],
      new Set(["asset-v", "asset-a"]),
    );
    const client = fakeClient();
    const textClient: TextContentClient = {
      loadTextContent: vi.fn(async () => "参考正文"),
      saveTextContent: vi.fn(async () => {}),
    };
    const textSource: CanvasFlowNode = {
      id: "src-text",
      type: "text",
      position: { x: 0, y: 0 },
      positions: {},
      data: { path: "notes/brief.md" },
    };
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "v1",
          type: "video",
          data: { name: "片卡", model_id: "h3_lipsync", prompt: "对上口型" },
        })}
      />,
      client,
      [
        videoSourceNode({ id: "src-video", assetId: "asset-v" }),
        audioSourceNode({ id: "src-audio", assetId: "asset-a" }),
        textSource,
      ],
      [
        graphEdge("src-video", "v1"),
        graphEdge("src-audio", "v1"),
        graphEdge("src-text", "v1"),
      ],
      fakeStatusClient(),
      textClient,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.video_paths).toEqual(["media/v.mp4"]);
    expect(body.audio_paths).toEqual(["media/a.mp3"]);
    expect(body.prompt).toContain("参考正文");
    const echo = await screen.findByTestId("media-node-generate-references");
    expect(echo.textContent).toBe("本次参考：视频 1、音频 1、文本 1");
  });

  it("★ 连了边但该模型不吃这一路 ⇒ 报「未参与」并点名只吃什么（不静默）", async () => {
    // 图片卡只吃图片参考（`resolveCardGeneration` 只在 video 口写 video_paths/
    // audio_paths）⇒ 上游视频边**连了也不会进体**。这里必须先证明体里真没有它，
    // 再证明卡面把这件事说出来了。
    seedVideoAsset("asset-up", "media/up.mp4");
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({ id: "card-7", type: "image", data: { name: "卡", ...TASK_CARD } })}
      />,
      client,
      [videoSourceNode({ id: "src-video", assetId: "asset-up" })],
      [graphEdge("src-video", "card-7")],
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    const body = (client.generateImage as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body).not.toHaveProperty("video_paths");
    const echo = await screen.findByTestId("media-node-generate-references");
    expect(echo.textContent).toContain("本次生成没有用上上游连线");
    expect(echo.textContent).toContain("该模型能接收的内容有限，只有这些：参考只收图片");
  });

  it("★ 「生成语音」同一条：连了边但语音体不收参考素材 ⇒ 报「未参与」", async () => {
    const client = fakeClient();
    const { container } = renderNodeWithGraph(
      <MediaNode
        {...nodeProps({
          id: "audio-7",
          type: "audio",
          data: { name: "音卡", prompt: "念这段" },
        })}
      />,
      client,
      [audioSourceNode({ id: "src-audio" })],
      [graphEdge("src-audio", "audio-7")],
    );

    fireEvent.click(container.querySelector('[data-testid="media-node-speech"]') as HTMLElement);

    await waitFor(() => expect(client.generateSpeech).toHaveBeenCalledTimes(1));
    const echo = await screen.findByTestId("media-node-speech-references");
    expect(echo.textContent).toContain("本次生成没有用上上游连线");
    expect(echo.textContent).toContain("不接收参考素材");
  });

  it("★ 完全没连边 ⇒ 不显示回显（不添噪音）", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ id: "card-7", type: "image", data: { name: "卡", ...TASK_CARD } })}
      />,
      client,
    );

    fireEvent.click(container.querySelector(GENERATE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.generateImage).toHaveBeenCalledTimes(1));
    expect(container.querySelector(REFERENCES_SELECTOR)).toBeNull();
  });

  describe("状态生命周期（假时钟）", () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });
    afterEach(() => {
      cleanup();
      vi.clearAllTimers();
      vi.useRealTimers();
    });

    async function flushAsync(): Promise<void> {
      await act(async () => {
        for (let index = 0; index < 6; index += 1) await Promise.resolve();
      });
    }

    async function advance(milliseconds: number): Promise<void> {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(milliseconds);
      });
    }

    it("★ 下一轮生成开始 ⇒ 上一轮回显先清掉；本轮成功也不把旧回显带回来", async () => {
      const getExecutionStatus = vi.fn(
        async (): Promise<GroupExecutionStatusResult> => ({
          status: "succeeded",
          completed: 1,
          failed: 0,
          pending: 0,
          error_message: null,
        }),
      );
      const client = fakeClient();
      const flowRef: {
        current: ReturnType<typeof useReactFlow<CanvasFlowNode, CanvasFlowEdge>> | null;
      } = { current: null };
      const { container } = renderNodeWithGraph(
        <>
          <FlowStoreProbe
            onReady={(flow) => {
              flowRef.current = flow;
            }}
          />
          <MediaNode
            {...nodeProps({ id: "card-7", type: "image", data: { name: "卡", ...TASK_CARD } })}
          />
        </>,
        client,
        [imageSourceNode("src-image", "images/a.png")],
        [graphEdge("src-image", "card-7")],
        fakeStatusClient(getExecutionStatus),
      );

      const button = container.querySelector(GENERATE_SELECTOR) as HTMLButtonElement;
      fireEvent.click(button);
      await flushAsync();
      expect(container.querySelector(REFERENCES_SELECTOR)?.textContent).toBe("本次参考：图片 1");
      // 成功/失败后**保留**本轮回显（不是一闪而过）：轮询收口之后它仍在。
      await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
      expect(container.querySelector(REFERENCES_SELECTOR)?.textContent).toBe("本次参考：图片 1");
      expect(button.disabled).toBe(false);

      // 第二轮：断边之后再点「生成」——点击那一刻旧回显必须消失（本轮没连边）。
      await act(async () => {
        flowRef.current?.setEdges([]);
      });
      fireEvent.click(button);
      await flushAsync();
      expect(client.generateImage).toHaveBeenCalledTimes(2);
      expect(container.querySelector(REFERENCES_SELECTOR)).toBeNull();
      await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
      expect(container.querySelector(REFERENCES_SELECTOR)).toBeNull();
    });
  });
});
