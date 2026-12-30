/** 视频卡「连线加工」三条 —— 卡面与提交体的接缝测（P-304）。
 *
 * 钉的是**卡片这一头**：三条按钮在什么连线状态下能点、点了开什么/发什么体；
 * ★★ P-318 三条在**节点形态**的落点（①开对话框收提示词 ②空串不发键
 * ③非空逐字进请求体）在卡面这一层再钉一遍——判据层（`connectOps.test.ts`）
 * 与卡面层两头都要有牙。取数与体构造的单元判据在 `edit/connectOps.test.ts`。
 *
 * 形制照 `MediaNode.imageSpots.test.tsx` 的 SeedGraph 夹具：假 client 从
 * `MediaEditClientProvider` 注入——**不装被测物**。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useEffect, useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode, CONNECT_FEEDBACK_TESTID, formatGenerationReferencesCount } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import {
  CONNECT_MEDIA_NOUNS,
  LIP_SYNC_CLOUD_ONLY_NOTICE,
  describeIncomingConnectFeedback,
  formatConnectFeedback,
} from "../edit/connectOps";
import type { CanvasFlowEdge, CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
  MediaEditClientProvider,
  type MediaEditClient,
} from "../edit/mediaEditApi";
import {
  LIPSYNC_CLOUD_NOTICE_TESTID,
  LIPSYNC_DIALOG_TESTID,
  LIPSYNC_INPUT_TESTID,
} from "../edit/LipSyncDialog";
import {
  createAssetIndexStore,
  resetDefaultAssetIndexClient,
  setAssetIndexStore,
} from "../tags/assetIndex";

afterEach(cleanup);

beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
  resetDefaultAssetIndexClient();
});

const BLOCK_SELECTOR = '[data-testid="media-node-edit-video"]';

/** P-363：对口型「未开放」常驻标记（与 `MediaNode.tsx` 里那份同串，硬码照邻钮先例）。 */
const LIP_SYNC_UNAVAILABLE_BADGE_TESTID = "media-node-edit-lip-sync-unavailable";

function connectButton(op: string): HTMLButtonElement {
  const found = screen.queryByText<HTMLElement>((_, element) => {
    if (element === null || element.tagName !== "BUTTON") return false;
    return element.getAttribute("data-testid") === `media-node-edit-${op}`;
  });
  if (found === null) throw new Error(`找不到按钮 media-node-edit-${op}`);
  return found as HTMLButtonElement;
}

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "v1",
    type: overrides.type ?? "video",
    data: overrides.data ?? { path: "media/face.mp4" },
    selected: false,
    positionAbsoluteX: 100,
    positionAbsoluteY: 200,
    positions: overrides.positions ?? { workflow: { x: 100, y: 200 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function flowNode(
  id: string,
  type: string,
  data: Record<string, unknown>,
  extra: Partial<CanvasFlowNode> = {},
): CanvasFlowNode {
  return {
    id,
    type,
    data,
    // RF v12 的 `setNodes` 要 `position`（`getNodePositionWithOrigin` 读它）。
    position: { x: 0, y: 0 },
    positions: {},
    ...extra,
  } as CanvasFlowNode;
}

function graphEdge(source: string, target: string): CanvasFlowEdge {
  return { id: `${source}->${target}`, source, target, type: "default", data: {} };
}

const OK_PATH = { ok: true as const, path: "output_files/edit/out.mp4" };

function fakeClient(overrides: Partial<MediaEditClient> = {}): MediaEditClient {
  return {
    removeBackground: vi.fn(async () => OK_PATH),
    eraseImage: vi.fn(async () => OK_PATH),
    enhanceImage: vi.fn(async () => OK_PATH),
    concatenateVideos: vi.fn(async () => OK_PATH),
    embedAudio: vi.fn(async () => OK_PATH),
    extractAudio: vi.fn(async () => OK_PATH),
    asr: vi.fn(async () => ({ ok: true as const, text: "", segments: [] })),
    asrMediaKit: vi.fn(async () => OK_PATH),
    asrWhisper: vi.fn(async () => OK_PATH),
    lipSync: vi.fn(async () => OK_PATH),
    redrawImage: vi.fn(async () => OK_PATH),
    outpaintImage: vi.fn(async () => OK_PATH),
    moveObjectImage: vi.fn(async () => OK_PATH),
    textEditImage: vi.fn(async () => OK_PATH),
    layerDecompose: vi.fn(async () => ({
      ok: true as const,
      asset_ids: [],
      node_ids: [],
      group_id: "g",
    })),
    superResolution: vi.fn(async () => OK_PATH),
    superResolutionPreview: vi.fn(async () => ({
      ok: true as const,
      output_width: 1,
      output_height: 1,
      params: { width: 1, height: 1, scale: 1 },
    })),
    videoUpscale: vi.fn(async () => OK_PATH),
    ...overrides,
  } as MediaEditClient;
}

/** SeedGraph ＋ 被测卡：与 imageSpots 夹具同形（`setNodes/setEdges` 要默认值才 flush）。
 *  被测卡要真的在 store 里，上游 lookup 才查得着——MediaNode 以 nodeTypes 之外的
 *  方式直渲染时 store 里没有它，这里连被测卡一起种。 */
function ConnectCard({
  initialData,
  client,
  nodes = [],
  edges = [],
  nodeId = "v1",
  nodeType = "video",
  seedOverrides = {},
}: {
  initialData: Record<string, unknown>;
  client: MediaEditClient;
  nodes?: CanvasFlowNode[];
  edges?: CanvasFlowEdge[];
  nodeId?: string;
  nodeType?: string;
  /** 被测卡在 store 里的顶层字段（`isEmpty` 是顶层哨兵，`NodeProps` 传不进来——
   *  与 `MediaNode.test.tsx` 同一条读法）。 */
  seedOverrides?: Partial<CanvasFlowNode>;
}) {
  const [data] = useState(initialData);
  return (
    <MediaEditClientProvider value={client}>
      <ReactFlowProvider defaultNodes={[]} defaultEdges={[]}>
        <SeedAll
          nodes={[...nodes, flowNode(nodeId, nodeType, initialData, seedOverrides)]}
          edges={edges}
        />
        <MediaNode {...nodeProps({ id: nodeId, type: nodeType, data })} />
      </ReactFlowProvider>
    </MediaEditClientProvider>
  );
}

function SeedAll({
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

function renderCard(
  overrides: Partial<MediaEditClient> = {},
  graph: {
    nodes?: CanvasFlowNode[];
    edges?: CanvasFlowEdge[];
    nodeId?: string;
    nodeType?: string;
    initialData?: Record<string, unknown>;
    seedOverrides?: Partial<CanvasFlowNode>;
  } = {},
) {
  const client = fakeClient(overrides);
  render(
    <ConnectCard
      initialData={graph.initialData ?? { path: "media/face.mp4" }}
      client={client}
      nodes={graph.nodes}
      edges={graph.edges}
      nodeId={graph.nodeId}
      nodeType={graph.nodeType}
      seedOverrides={graph.seedOverrides}
    />,
  );
  // 用户令 2026-10-30：连线加工块搬进「详细编辑」窗（Portal 挂 body）。
  openMediaDetail();
  return client;
}

const AUDIO_UPSTREAM: CanvasFlowNode[] = [flowNode("a1", "audio", { path: "media/voice.mp3" })];
const VIDEO_UPSTREAM: CanvasFlowNode[] = [flowNode("v2", "video", { path: "media/b.mp4" })];

describe("视频卡连线加工：按钮与禁用原因", () => {
  it("三条按钮都在视频编辑块里；没有连线 ⇒ 全禁用且原因上屏", () => {
    renderCard();
    expect(connectButton("concat").disabled).toBe(true);
    expect(connectButton("embed-audio").disabled).toBe(true);
    expect(connectButton("lip-sync").disabled).toBe(true);
    const block = document.querySelector<HTMLElement>(BLOCK_SELECTOR);
    expect(block?.textContent).toContain("先把要接的另一段视频卡连线到本卡");
    expect(block?.textContent).toContain("先把音频卡连线到本卡");
  });

  it("连一条音频 ⇒ 合成音视频能点；对口型仍禁用（2026-11-11 死入口收口）、拼接仍禁用", () => {
    renderCard({}, { nodes: AUDIO_UPSTREAM, edges: [graphEdge("a1", "v1")] });
    expect(connectButton("lip-sync").disabled).toBe(true);
    expect(connectButton("embed-audio").disabled).toBe(false);
    expect(connectButton("concat").disabled).toBe(true);
    const block = document.querySelector<HTMLElement>(BLOCK_SELECTOR);
    expect(block?.textContent).toContain(LIP_SYNC_CLOUD_ONLY_NOTICE);
  });

  it("连一条视频 ⇒ 拼接能点；连两条视频也能点（卡是第一段）", () => {
    renderCard(
      {},
      {
        nodes: VIDEO_UPSTREAM,
        edges: [graphEdge("v2", "v1"), graphEdge("v2", "v1")],
      },
    );
    expect(connectButton("concat").disabled).toBe(false);
  });

  // ── P-363（用户令 2026-10-29）：「对口型 UI 常驻标『未开放』」 ────────────
  // 判据三格：① **文字**在 DOM 里（不是只挂在 hover 的 title 上——新用户不会
  // hover，触控更没有 hover）；② 不需要先点开对话框；③ 没有遮挡/隐藏属性。
  it("★★ P-363：对口型按钮**常驻可见**「未开放」——不靠 hover、不靠对话框", () => {
    renderCard();
    // 没有任何交互、对话框没开：标记已经在卡面上。
    expect(screen.queryByTestId(LIPSYNC_DIALOG_TESTID)).toBeNull();
    const lipSyncButton = connectButton("lip-sync");
    const badge = screen.getByTestId(LIP_SYNC_UNAVAILABLE_BADGE_TESTID);

    // ① 是**可见文字**：进 textContent；不是只把字塞进 title（hover 才见 ≈ 没有）。
    expect(badge.textContent).toBe("未开放");
    expect(lipSyncButton.textContent).toContain("未开放");
    expect(lipSyncButton.getAttribute("title") ?? "").not.toBe("未开放");

    // ② 标记住在对口型按钮里；邻钮（拼接/合成音视频）不沾这句。
    expect(lipSyncButton.contains(badge)).toBe(true);
    expect(connectButton("concat").textContent).not.toContain("未开放");
    expect(connectButton("embed-audio").textContent).not.toContain("未开放");

    // ③ 没有被藏起来（无障碍树可达）。
    expect(badge.getAttribute("aria-hidden")).toBeNull();
    expect(badge.hasAttribute("hidden")).toBe(false);
  });

  it("★★ P-363 + 2026-11-11：连线就绪时「未开放」仍常驻，但入口禁用、点不开对话框", () => {
    renderCard({}, { nodes: AUDIO_UPSTREAM, edges: [graphEdge("a1", "v1")] });
    const lipSyncButton = connectButton("lip-sync");
    expect(lipSyncButton.disabled).toBe(true);
    expect(lipSyncButton.textContent).toContain("未开放");
    fireEvent.click(lipSyncButton);
    expect(screen.queryByTestId(LIPSYNC_DIALOG_TESTID)).toBeNull();
    expect(connectButton("lip-sync").textContent).toContain("未开放");
  });
});

describe("视频卡连线加工：点了发什么", () => {
  it("★ 拼接 ⇒ concatenateVideos 收 {video_paths:[卡,上游], scale_mode, filename, source_node_id}", async () => {
    const client = renderCard(
      {},
      { nodes: VIDEO_UPSTREAM, edges: [graphEdge("v2", "v1")] },
    );
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith({
      video_paths: ["media/face.mp4", "media/b.mp4"],
      scale_mode: "first",
      filename: "concat-v1",
      source_node_id: "v1",
    });
  });

  it("★ 合成音视频 ⇒ embedAudio 收 {video_path, audio_path, filename, replace:false, source_node_id}", async () => {
    const client = renderCard({}, { nodes: AUDIO_UPSTREAM, edges: [graphEdge("a1", "v1")] });
    fireEvent.click(connectButton("embed-audio"));
    await waitFor(() => expect(client.embedAudio).toHaveBeenCalledTimes(1));
    expect(client.embedAudio).toHaveBeenCalledWith({
      video_path: "media/face.mp4",
      audio_path: "media/voice.mp3",
      filename: "embed-v1",
      replace: false,
      source_node_id: "v1",
    });
  });

  it("★★ 2026-11-11：对口型入口禁用 ⇒ 点不开对话框、零请求（P-318 链路保留但不可达）", () => {
    const client = renderCard({}, { nodes: AUDIO_UPSTREAM, edges: [graphEdge("a1", "v1")] });
    fireEvent.click(connectButton("lip-sync"));
    expect(screen.queryByTestId(LIPSYNC_DIALOG_TESTID)).toBeNull();
    expect(screen.queryByTestId(LIPSYNC_INPUT_TESTID)).toBeNull();
    expect(client.lipSync).not.toHaveBeenCalled();
    // 原因常驻在卡面（不靠 hover / 点完 500）。
    expect(document.querySelector<HTMLElement>(BLOCK_SELECTOR)?.textContent).toContain(
      LIP_SYNC_CLOUD_ONLY_NOTICE,
    );
  });

  it("★ 对口型：强制点击也不发请求（disabled 之外的兜底）", () => {
    const client = renderCard({}, { nodes: AUDIO_UPSTREAM, edges: [graphEdge("a1", "v1")] });
    const lip = connectButton("lip-sync");
    lip.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    lip.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(client.lipSync).not.toHaveBeenCalled();
    expect(screen.queryByTestId(LIPSYNC_DIALOG_TESTID)).toBeNull();
  });
});

describe("音频卡连线加工（P-304 e1 裁定：音频⊕音频属于拼接，产物登记音频卡）", () => {
  it("只有拼接一条；没有上游音频 ⇒ 禁用且原因上屏；合音/对口型不画在音频卡上", () => {
    renderCard(
      {},
      {
        nodeId: "a1",
        nodeType: "audio",
        initialData: { path: "media/voice.mp3" },
      },
    );
    expect(connectButton("concat").disabled).toBe(true);
    expect(screen.queryByTestId("media-node-edit-embed-audio")).toBeNull();
    expect(screen.queryByTestId("media-node-edit-lip-sync")).toBeNull();
    const block = document.querySelector<HTMLElement>('[data-testid="media-node-edit-audio"]');
    expect(block?.textContent).toContain("先把要接的另一段音频卡连线到本卡");
  });

  it("★ 连一条音频 ⇒ 拼接能点；点了发 {video_paths:[本卡,上游], ...}（类型由后端按输入桶判）", async () => {
    const client = renderCard(
      {},
      {
        nodeId: "a1",
        nodeType: "audio",
        initialData: { path: "media/voice.mp3" },
        nodes: [flowNode("a2", "audio", { path: "media/voice2.mp3" })],
        edges: [graphEdge("a2", "a1")],
      },
    );
    expect(connectButton("concat").disabled).toBe(false);
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith({
      video_paths: ["media/voice.mp3", "media/voice2.mp3"],
      scale_mode: "first",
      filename: "concat-a1",
      source_node_id: "a1",
    });
  });

  it("音频卡只连视频 ⇒ 拼接仍禁用（同类型才拼），原因按音频说", () => {
    renderCard(
      {},
      {
        nodeId: "a1",
        nodeType: "audio",
        initialData: { path: "media/voice.mp3" },
        nodes: VIDEO_UPSTREAM,
        edges: [graphEdge("v2", "a1")],
      },
    );
    expect(connectButton("concat").disabled).toBe(true);
    const block = document.querySelector<HTMLElement>('[data-testid="media-node-edit-audio"]');
    expect(block?.textContent).toContain("先把要接的另一段音频卡连线到本卡");
  });
});

describe("输出名（P-304 增量）：卡上输入 → 体逐字／空回落／非法禁用", () => {
  function filenameInput(): HTMLInputElement {
    return screen.getByTestId("media-node-connect-filename") as HTMLInputElement;
  }

  it("★ 填名（中文＋空格）⇒ 拼接体 filename 逐字；清空 ⇒ 回落 concat-v1", async () => {
    const client = renderCard(
      {},
      { nodes: VIDEO_UPSTREAM, edges: [graphEdge("v2", "v1")] },
    );
    fireEvent.change(filenameInput(), { target: { value: "我的 拼接片" } });
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith(
      expect.objectContaining({ filename: "我的 拼接片" }),
    );

    fireEvent.change(filenameInput(), { target: { value: "   " } });
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(2));
    expect(client.concatenateVideos).toHaveBeenLastCalledWith(
      expect.objectContaining({ filename: "concat-v1" }),
    );
  });

  it("★ 已知扩展名自动剥离（x.mp4→x）＋就近亮「保存名」，体里不带扩展名", async () => {
    const client = renderCard({}, { nodes: VIDEO_UPSTREAM, edges: [graphEdge("v2", "v1")] });
    fireEvent.change(filenameInput(), { target: { value: "我的 拼接片.mp4" } });
    expect(screen.getByTestId("media-node-connect-filename-effective").textContent).toContain(
      "我的 拼接片",
    );
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith(
      expect.objectContaining({ filename: "我的 拼接片" }),
    );
  });

  it("未知扩展名保留（x.xyz 不动）", async () => {
    const client = renderCard({}, { nodes: VIDEO_UPSTREAM, edges: [graphEdge("v2", "v1")] });
    fireEvent.change(filenameInput(), { target: { value: "我的 片.xyz" } });
    expect(screen.queryByTestId("media-node-connect-filename-effective")).toBeNull();
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith(
      expect.objectContaining({ filename: "我的 片.xyz" }),
    );
  });

  it("★ 非法字符 ⇒ 三条按钮全禁用＋就近红字＋零请求；对口型对话框也开不了", () => {
    const client = renderCard(
      {},
      { nodes: [...VIDEO_UPSTREAM, ...AUDIO_UPSTREAM], edges: [graphEdge("v2", "v1"), graphEdge("a1", "v1")] },
    );
    fireEvent.change(filenameInput(), { target: { value: "a/b" } });

    for (const op of ["concat", "embed-audio", "lip-sync"]) {
      expect(connectButton(op).disabled, op).toBe(true);
    }
    expect(screen.getByTestId("media-node-connect-filename-error").textContent).toContain(
      "文件名不能含",
    );
    // 禁用钮点不出请求/对话框；再直接点一次确认零调用。
    fireEvent.click(connectButton("concat"));
    fireEvent.click(connectButton("lip-sync"));
    expect(client.concatenateVideos).not.toHaveBeenCalled();
    expect(screen.queryByTestId(LIPSYNC_DIALOG_TESTID)).toBeNull();
  });

  it("纯点号 ⇒ 同样禁用并说清（.／..／...）", () => {
    renderCard({}, { nodes: VIDEO_UPSTREAM, edges: [graphEdge("v2", "v1")] });
    for (const bad of [".", "..", "..."]) {
      fireEvent.change(filenameInput(), { target: { value: bad } });
      expect(connectButton("concat").disabled, bad).toBe(true);
      expect(screen.getByTestId("media-node-connect-filename-error").textContent).toContain(
        "不能只有点号",
      );
    }
  });

  it("★ 对口型：入口禁用，卡面常驻「需云端」；不再开一个注定 500 的对话框", () => {
    renderCard({}, { nodes: AUDIO_UPSTREAM, edges: [graphEdge("a1", "v1")] });
    expect(connectButton("lip-sync").disabled).toBe(true);
    fireEvent.click(connectButton("lip-sync"));
    expect(screen.queryByTestId(LIPSYNC_CLOUD_NOTICE_TESTID)).toBeNull();
    expect(screen.queryByTestId(LIPSYNC_DIALOG_TESTID)).toBeNull();
    expect(document.querySelector<HTMLElement>(BLOCK_SELECTOR)?.textContent).toContain(
      LIP_SYNC_CLOUD_ONLY_NOTICE,
    );
  });
});

describe("★★ P-359 B：空主卡用同类型上游当输入", () => {
  const TWO_VIDEOS: CanvasFlowNode[] = [
    flowNode("v2", "video", { path: "media/a.mp4" }),
    flowNode("v3", "video", { path: "media/b.mp4" }),
  ];

  it("★ 空视频卡也画连线加工块；两条视频上游 ⇒ 拼接能点，体＝整桶（不重复主）", async () => {
    const client = renderCard(
      {},
      {
        initialData: {},
        // 用户空卡：`isEmpty` 是节点**顶层**哨兵（`NodeProps` 传不进来，从 store 读）。
        seedOverrides: { isEmpty: true },
        nodes: TWO_VIDEOS,
        edges: [graphEdge("v2", "v1"), graphEdge("v3", "v1")],
      },
    );
    // 空卡（无 path）此前落 `not-a-video-card`、整块不画——现在必须画出来。
    expect(document.querySelector(BLOCK_SELECTOR)).not.toBeNull();
    expect(connectButton("concat").disabled).toBe(false);
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith({
      video_paths: ["media/a.mp4", "media/b.mp4"],
      scale_mode: "first",
      filename: "concat-v1",
      source_node_id: "v1",
    });
  });

  it("空视频卡 + 1 条同类型上游 ⇒ 拼接禁用，原因上屏说清「至少两条」", () => {
    renderCard(
      {},
      {
        initialData: {},
        seedOverrides: { isEmpty: true },
        nodes: VIDEO_UPSTREAM,
        edges: [graphEdge("v2", "v1")],
      },
    );
    expect(connectButton("concat").disabled).toBe(true);
    const block = document.querySelector<HTMLElement>(BLOCK_SELECTOR);
    expect(block?.textContent).toContain("至少两条");
  });

  it("空视频卡：合音／对口型禁用，且原因可读（不只灰按钮）＋点不出请求", () => {
    renderCard(
      {},
      {
        initialData: {},
        seedOverrides: { isEmpty: true },
        nodes: AUDIO_UPSTREAM,
        edges: [graphEdge("a1", "v1")],
      },
    );
    expect(connectButton("embed-audio").disabled).toBe(true);
    expect(connectButton("lip-sync").disabled).toBe(true);
    const block = document.querySelector<HTMLElement>(BLOCK_SELECTOR);
    expect(block?.textContent).toContain("合成音视频需要一张已有视频的卡");
    expect(block?.textContent).toContain("对口型需要一张已有视频的卡");
    fireEvent.click(connectButton("embed-audio"));
    fireEvent.click(connectButton("lip-sync"));
  });

  it("空视频卡不画单输入工具（音频分离／字幕生成）——空卡没有可加工的源", () => {
    renderCard({}, { initialData: {}, seedOverrides: { isEmpty: true } });
    expect(screen.queryByTestId("media-node-edit-extract-audio")).toBeNull();
    expect(screen.queryByTestId("media-node-edit-asr")).toBeNull();
  });

  it("★ 空音频卡：两条音频上游 ⇒ 拼接能点，体＝整桶（source_node_id＝空卡）", async () => {
    const client = renderCard(
      {},
      {
        nodeId: "a1",
        nodeType: "audio",
        initialData: {},
        seedOverrides: { isEmpty: true },
        nodes: [
          flowNode("a2", "audio", { path: "media/voice2.mp3" }),
          flowNode("a3", "audio", { path: "media/voice3.mp3" }),
        ],
        edges: [graphEdge("a2", "a1"), graphEdge("a3", "a1")],
      },
    );
    expect(document.querySelector<HTMLElement>('[data-testid="media-node-edit-audio"]')).not.toBeNull();
    expect(connectButton("concat").disabled).toBe(false);
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith({
      video_paths: ["media/voice2.mp3", "media/voice3.mp3"],
      scale_mode: "first",
      filename: "concat-a1",
      source_node_id: "a1",
    });
  });
});

describe("★★ P-359 B 收窄：生成任务卡不画连线块（用户空卡才画）", () => {
  // 判据源＝`isBlankCardFace`（`isEmpty` 且**无工作流身份**）：生成任务卡也带
  // `isEmpty:true`（`generation_task_card.py` 的建卡构造器），但 `model_id` 非空
  // ⇒ 不算用户空卡；任务卡的出路是「生成」，不该长出连线加工块。

  it("视频生成任务卡（isEmpty＋model_id、无 path）⇒ 不画视频连线块", () => {
    renderCard(
      {},
      {
        initialData: { model_id: "h3_t2v" },
        seedOverrides: { isEmpty: true },
      },
    );
    expect(document.querySelector(BLOCK_SELECTOR)).toBeNull();
  });

  it("音频生成任务卡（isEmpty＋model_id、无 path）⇒ 不画音频连线块", () => {
    renderCard(
      {},
      {
        nodeId: "a1",
        nodeType: "audio",
        initialData: { model_id: "tts-default" },
        seedOverrides: { isEmpty: true },
      },
    );
    expect(document.querySelector('[data-testid="media-node-edit-audio"]')).toBeNull();
  });

  it("用户空卡（isEmpty＋无 model_id、无 path）⇒ 渲染视频连线块", () => {
    renderCard({}, { initialData: {}, seedOverrides: { isEmpty: true } });
    expect(document.querySelector(BLOCK_SELECTOR)).not.toBeNull();
  });

  it("用户空音频卡（isEmpty＋无 model_id、无 path）⇒ 渲染音频连线块", () => {
    renderCard(
      {},
      { nodeId: "a1", nodeType: "audio", initialData: {}, seedOverrides: { isEmpty: true } },
    );
    expect(document.querySelector('[data-testid="media-node-edit-audio"]')).not.toBeNull();
  });

  it("无 path 且不是用户空卡（普通路径缺失卡）⇒ 视频块不画（判据只认两格）", () => {
    renderCard({}, { initialData: {} });
    expect(document.querySelector(BLOCK_SELECTOR)).toBeNull();
  });

  it("无 path 且不是用户空卡（普通路径缺失卡）⇒ 音频块不画", () => {
    renderCard({}, { nodeId: "a1", nodeType: "audio", initialData: {} });
    expect(document.querySelector('[data-testid="media-node-edit-audio"]')).toBeNull();
  });
});

// ── ★★ P-358（2026-10-29）：加工结果行标出「主／上游」 ───────────────────
//
// 用户真机「无法验证节点之间能否传参」：拼接确实吃了上游，缺的是加工结果行里
// **点名**谁进了体。判据以 `resolveCardVideoConnect` 的 `plan.body` 为准：
// 主＝体里排第一的那条（有主卡＝卡自己；空主卡＝同类型上游第一条，P-359 B），
// 上游＝其余；文件名只取基名（不显示工作区全路径）。
describe("★★ P-358：连线加工结果行标出「主／上游」", () => {
  function videoNote(): HTMLElement {
    return screen.getByTestId("media-node-edit-video-note");
  }

  it("★ 有主卡拼接 ⇒ 主＝本卡文件名、上游＝其余（只显示基名）", async () => {
    const client = renderCard(
      {},
      {
        initialData: { path: "media/face.mp4" },
        nodes: [flowNode("v2", "video", { path: "media/clips/b-roll.mp4" })],
        edges: [graphEdge("v2", "v1")],
      },
    );
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));

    const note = videoNote();
    expect(note.getAttribute("data-edit-status")).toBe("done");
    expect(note.textContent).toContain("主：face.mp4；上游：b-roll.mp4");
    // 只显示基名：全路径不许上屏。
    expect(note.textContent).not.toContain("media/clips/b-roll.mp4");
  });

  it("★ 空主卡拼接 ⇒ 主＝同类型上游第一条（P-359 契约），其余作上游", async () => {
    const client = renderCard(
      {},
      {
        initialData: {},
        seedOverrides: { isEmpty: true },
        nodes: [
          flowNode("v2", "video", { path: "media/a.mp4" }),
          flowNode("v3", "video", { path: "media/b.mp4" }),
        ],
        edges: [graphEdge("v2", "v1"), graphEdge("v3", "v1")],
      },
    );
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));

    expect(videoNote().textContent).toContain("主：a.mp4；上游：b.mp4");
  });

  it("★ 多条上游 ⇒ 上游按连线序全部点名", async () => {
    const client = renderCard(
      {},
      {
        initialData: { path: "media/face.mp4" },
        nodes: [
          flowNode("v2", "video", { path: "media/a.mp4" }),
          flowNode("v3", "video", { path: "media/b.mp4" }),
        ],
        edges: [graphEdge("v2", "v1"), graphEdge("v3", "v1")],
      },
    );
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));

    expect(videoNote().textContent).toContain("主：face.mp4；上游：a.mp4、b.mp4");
  });

  it("★ 下一次加工开始 ⇒ 上一次的「主／上游」先清掉（跑着那句不带旧读数）", async () => {
    const second: {
      release: (() => void) | null;
      hold: boolean;
    } = { release: null, hold: false };
    const client = renderCard(
      {
        concatenateVideos: vi.fn(() => {
          if (!second.hold) return Promise.resolve(OK_PATH);
          return new Promise<typeof OK_PATH>((resolve) => {
            second.release = () => resolve(OK_PATH);
          });
        }),
      },
      {
        initialData: { path: "media/face.mp4" },
        nodes: [flowNode("v2", "video", { path: "media/b.mp4" })],
        edges: [graphEdge("v2", "v1")],
      },
    );
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(videoNote().textContent).toContain("主：face.mp4；上游：b.mp4");

    // 第二枪在飞：结果行只剩"正在跑"那句，旧读数不许留着冒充本轮。
    second.hold = true;
    fireEvent.click(connectButton("concat"));
    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(2));
    expect(videoNote().textContent).toContain("「拼接」正在处理");
    expect(videoNote().textContent).not.toContain("主：");

    second.release?.();
    await waitFor(() => expect(videoNote().textContent).toContain("主：face.mp4；上游：b.mp4"));
  });

  it("★ 失败 ⇒ 保留原错误、不补「主／上游」（不覆盖原因）", async () => {
    const client = renderCard(
      {
        concatenateVideos: vi.fn(async () => {
          throw new Error("拼接上游不可读");
        }),
      },
      {
        initialData: { path: "media/face.mp4" },
        nodes: [flowNode("v2", "video", { path: "media/b.mp4" })],
        edges: [graphEdge("v2", "v1")],
      },
    );
    fireEvent.click(connectButton("concat"));

    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(videoNote().getAttribute("role")).toBe("alert"));
    expect(videoNote().textContent).toBe("拼接上游不可读");
    expect(videoNote().textContent).not.toContain("主：");
  });
});

// ── ★★ P-358 第二步（2026-10-29）：连线即见 ───────────────────────────────
//
// 第一步只管"生成那一刻吃了哪几路"；用户拖一条线连上目标卡之后**仍看不出这条线在
// 起什么作用**。本组钉的是**连上即见**：不点生成、不点加工，目标卡上立刻有一句
// 人话（参考/拼提示词/合音/拼接上游/不参与），移除边同步更新、不留旧话。
const CONNECT_FEEDBACK_SELECTOR = `[data-testid="${CONNECT_FEEDBACK_TESTID}"]`;

function connectFeedback(): HTMLElement | null {
  return document.querySelector<HTMLElement>(CONNECT_FEEDBACK_SELECTOR);
}

/** 可**动态改边**的图（判据③：移除边时反馈同步消失/更新）。与 `SeedAll` 同形，
 *  额外把 `setEdges` 暴露给用例——`onConnect` 落边在 store 里就是这一下 `setEdges`。 */
const liveEdgeApi: { update: ((edges: CanvasFlowEdge[]) => void) | null } = {
  update: null,
};

function SeedEdgesLive({
  nodes,
  initialEdges,
}: {
  nodes: CanvasFlowNode[];
  initialEdges: CanvasFlowEdge[];
}) {
  const { setNodes, setEdges } = useReactFlow<CanvasFlowNode, CanvasFlowEdge>();
  useEffect(() => {
    setNodes(nodes);
  }, [nodes, setNodes]);
  useEffect(() => {
    setEdges(initialEdges);
    liveEdgeApi.update = (next) => setEdges(next);
    return () => {
      liveEdgeApi.update = null;
    };
  }, [initialEdges, setEdges]);
  return null;
}

function renderLiveCard(graph: {
  nodeId?: string;
  nodeType?: string;
  initialData: Record<string, unknown>;
  nodes?: CanvasFlowNode[];
  initialEdges?: CanvasFlowEdge[];
}) {
  const nodeId = graph.nodeId ?? "v1";
  const nodeType = graph.nodeType ?? "video";
  const client = fakeClient();
  render(
    <MediaEditClientProvider value={client}>
      <ReactFlowProvider defaultNodes={[]} defaultEdges={[]}>
        <SeedEdgesLive
          nodes={[...(graph.nodes ?? []), flowNode(nodeId, nodeType, graph.initialData)]}
          initialEdges={graph.initialEdges ?? []}
        />
        <MediaNode {...nodeProps({ id: nodeId, type: nodeType, data: graph.initialData })} />
      </ReactFlowProvider>
    </MediaEditClientProvider>,
  );
  // 用户令 2026-10-30：连线反馈块在「详细编辑」窗里（Portal 挂 body）——打开它。
  openMediaDetail();
  return client;
}

describe("★★ P-358 第二步：目标卡上的连线反馈（连上即见）", () => {
  it("没有入边 ⇒ 整句不画（不添噪音）", () => {
    renderCard({}, { initialData: { path: "media/face.mp4" } });
    expect(connectFeedback()).toBeNull();
  });

  it("图片卡收图片 ⇒「图片参考」", () => {
    renderCard(
      {},
      {
        nodeId: "i1",
        nodeType: "image",
        initialData: { path: "images/face.png" },
        nodes: [flowNode("s1", "image", { path: "images/ref.png" })],
        edges: [graphEdge("s1", "i1")],
      },
    );
    expect(connectFeedback()?.textContent).toContain("图片参考");
  });

  it("图片卡收文本 ⇒「文本会拼进提示词」", () => {
    renderCard(
      {},
      {
        nodeId: "i1",
        nodeType: "image",
        initialData: { path: "images/face.png" },
        nodes: [flowNode("t1", "text", { path: "texts/copy.txt" })],
        edges: [graphEdge("t1", "i1")],
      },
    );
    expect(connectFeedback()?.textContent).toContain("文本会拼进提示词");
  });

  it("图片卡收视频（不收的类型）⇒ 明说「不参与」，不静默", () => {
    renderCard(
      {},
      {
        nodeId: "i1",
        nodeType: "image",
        initialData: { path: "images/face.png" },
        nodes: [flowNode("v2", "video", { path: "media/b.mp4" })],
        edges: [graphEdge("v2", "i1")],
      },
    );
    expect(connectFeedback()?.textContent).toContain("这条线暂不参与（目标卡不吃视频）");
  });

  it("视频卡收图片/音频/文本 ⇒ 各自那门参考（音频是合音/对口型用的）", () => {
    renderCard(
      {},
      {
        nodes: [
          flowNode("s1", "image", { path: "images/ref.png" }),
          flowNode("a1", "audio", { path: "media/voice.mp3" }),
          flowNode("t1", "text", { path: "texts/copy.txt" }),
        ],
        edges: [graphEdge("s1", "v1"), graphEdge("a1", "v1"), graphEdge("t1", "v1")],
      },
    );
    const text = connectFeedback()?.textContent ?? "";
    expect(text).toContain("图片参考");
    expect(text).toContain("合音/对口型的音频");
    expect(text).toContain("文本会拼进提示词");
  });

  it("视频卡收两条视频 ⇒ 每条都参与＋拼接上游计数「已连 2 条，至少 2 条可拼」", () => {
    renderCard(
      {},
      {
        initialData: { path: "media/face.mp4" },
        nodes: [
          flowNode("v2", "video", { path: "media/a.mp4" }),
          flowNode("v3", "video", { path: "media/b.mp4" }),
        ],
        edges: [graphEdge("v2", "v1"), graphEdge("v3", "v1")],
      },
    );
    const text = connectFeedback()?.textContent ?? "";
    expect(text).toContain("视频参考 ×2");
    expect(text).toContain("拼接上游（已连 2 条，至少 2 条可拼）");
  });

  it("空视频卡只连 1 条视频 ⇒ 拼接上游说明还差几条（不足 2 条可拼）", () => {
    renderCard(
      {},
      {
        initialData: {},
        seedOverrides: { isEmpty: true },
        nodes: [flowNode("v2", "video", { path: "media/a.mp4" })],
        edges: [graphEdge("v2", "v1")],
      },
    );
    expect(connectFeedback()?.textContent).toContain(
      "拼接上游（已连 1 条，还差 1 条可拼）",
    );
  });

  it("音频卡收音频 ⇒ 拼接上游计数；收图片 ⇒ 明说不参与", () => {
    renderCard(
      {},
      {
        nodeId: "a1",
        nodeType: "audio",
        initialData: { path: "media/voice.mp3" },
        nodes: [flowNode("a2", "audio", { path: "media/voice2.mp3" })],
        edges: [graphEdge("a2", "a1")],
      },
    );
    expect(connectFeedback()?.textContent).toContain(
      "拼接上游（已连 1 条，至少 2 条可拼）",
    );
    cleanup();

    renderCard(
      {},
      {
        nodeId: "a1",
        nodeType: "audio",
        initialData: { path: "media/voice.mp3" },
        nodes: [flowNode("s1", "image", { path: "images/ref.png" })],
        edges: [graphEdge("s1", "a1")],
      },
    );
    expect(connectFeedback()?.textContent).toContain("这条线暂不参与（目标卡不吃图片）");
  });

  it("上游卡还没有内容（无 path）⇒ 明说「上游…还没有内容」，不冒充参考", () => {
    renderCard(
      {},
      {
        nodes: [flowNode("i2", "image", {})],
        edges: [graphEdge("i2", "v1")],
      },
    );
    expect(connectFeedback()?.textContent).toContain("这条线暂不参与（上游图片还没有内容）");
  });

  it("★ 连上那一刻就出现（onConnect 落边＝store 的一次 setEdges，不点任何按钮）", () => {
    liveEdgeApi.update = null;
    renderLiveCard({
      initialData: { path: "media/face.mp4" },
      nodes: [flowNode("v2", "video", { path: "media/a.mp4" })],
    });
    // 还没连：没有这句。
    expect(connectFeedback()).toBeNull();

    act(() => liveEdgeApi.update?.([graphEdge("v2", "v1")]));
    expect(connectFeedback()?.textContent).toContain("视频参考");
    expect(connectFeedback()?.textContent).toContain("已连 1 条，至少 2 条可拼");
  });

  it("★ 移除一条 ⇒ 计数同步更新；全移除 ⇒ 整句消失（不留旧话）", () => {
    liveEdgeApi.update = null;
    renderLiveCard({
      initialData: { path: "media/face.mp4" },
      nodes: [
        flowNode("v2", "video", { path: "media/a.mp4" }),
        flowNode("v3", "video", { path: "media/b.mp4" }),
      ],
      initialEdges: [graphEdge("v2", "v1"), graphEdge("v3", "v1")],
    });
    expect(connectFeedback()?.textContent).toContain("已连 2 条");

    act(() => liveEdgeApi.update?.([graphEdge("v3", "v1")]));
    expect(connectFeedback()?.textContent).toContain("已连 1 条");
    expect(connectFeedback()?.textContent).not.toContain("已连 2 条");

    act(() => liveEdgeApi.update?.([]));
    expect(connectFeedback()).toBeNull();
  });
});

// ── ★★ e1 2026-10-29 提醒：生成任务卡是风险最高的一类目标卡 ───────────────
//
// P-359 B 那组只钉了「生成任务卡不画**连线加工块**」——它**不覆盖**新的连线回显块。
// 任务卡恰恰是最常接参考边的目标（接图去生成），卡上内容本就多，回显块多画一格或
// 漏画一格都最显眼。这里单独钉三格：
// ① 视频任务卡有图片入边 ⇒ 回显块必须出现（且连线加工块仍不画）；
// ② 图片任务卡同判；
// ③ 任务卡无入边 ⇒ 回显块整件不渲染（容器连 border/margin 都不留，与产品卡同判）。
describe("★★ P-358 第二步 × 生成任务卡（isEmpty＋model_id、无 path）", () => {
  it("★ 视频生成任务卡收一条图片 ⇒ 回显块出现且含「图片参考」", () => {
    renderCard(
      {},
      {
        initialData: { model_id: "h3_t2v" },
        seedOverrides: { isEmpty: true },
        nodes: [flowNode("s1", "image", { path: "images/ref.png" })],
        edges: [graphEdge("s1", "v1")],
      },
    );
    // 任务卡本来就不画连线加工块（上一组已钉死）；新的回显块必须**另有**一份。
    expect(document.querySelector(BLOCK_SELECTOR)).toBeNull();
    const feedback = connectFeedback();
    expect(feedback).not.toBeNull();
    expect(feedback?.textContent).toContain("图片参考");
  });

  it("★ 图片生成任务卡同判：收一条图片 ⇒ 回显块出现且含「图片参考」", () => {
    renderCard(
      {},
      {
        nodeId: "card-img",
        nodeType: "image",
        initialData: { model_id: "qwen_image" },
        seedOverrides: { isEmpty: true },
        nodes: [flowNode("s1", "image", { path: "images/ref.png" })],
        edges: [graphEdge("s1", "card-img")],
      },
    );
    expect(connectFeedback()?.textContent).toContain("图片参考");
  });

  it("★ 同一张生成任务卡没有入边 ⇒ 回显块整件不存在（连 border/margin 都不留）", () => {
    renderCard({}, { initialData: { model_id: "h3_t2v" }, seedOverrides: { isEmpty: true } });
    // 容器不在 DOM 里 = 它带来的 border-t / mt-0.5 一个像素都不占。
    expect(connectFeedback()).toBeNull();
    expect(document.querySelector(CONNECT_FEEDBACK_SELECTOR)).toBeNull();
    // 前缀那句也不许留在卡面上（无入边时不存在"旧话"）。
    expect(document.body.textContent ?? "").not.toContain("连线：");
  });
});

// ── ★★ e1 2026-10-29 口径：两处显示同一套措辞 ─────────────────────────────
//
// 连线回显（第二步）与生成回显（第一步）是**两处显示、一件事**：名词必须同源
// （同一张 `CONNECT_MEDIA_NOUNS` 表、同一词根），不许一处叫"参考素材"、另一处叫
// "吃了哪几路"。这里把四个源类型的**字面量**两两钉死：任一处换词，本组至少断一条。
describe("★★ P-358 两处显示同一套名词（连线回显 ⇄ 生成回显）", () => {
  const cases: Array<{
    sourceType: "image" | "video" | "audio" | "text";
    targetType: "image" | "video";
    connectRole: string;
  }> = [
    { sourceType: "image", targetType: "image", connectRole: "图片参考" },
    { sourceType: "video", targetType: "video", connectRole: "视频参考" },
    { sourceType: "audio", targetType: "video", connectRole: "合音/对口型的音频" },
    { sourceType: "text", targetType: "video", connectRole: "文本会拼进提示词" },
  ];

  for (const testCase of cases) {
    it(`源类型 ${testCase.sourceType}：连线回显与生成回显同词根`, () => {
      const lines = describeIncomingConnectFeedback({
        target: { id: "target", type: testCase.targetType, data: { path: "media/card.mp4" } },
        edges: [
          { id: "edge-1", sourceType: testCase.sourceType, sourcePath: "media/source.mp4" },
        ],
      });
      const connectText = formatConnectFeedback(lines) ?? "";
      const generationText =
        formatGenerationReferencesCount({
          image: testCase.sourceType === "image" ? 1 : 0,
          video: testCase.sourceType === "video" ? 1 : 0,
          audio: testCase.sourceType === "audio" ? 1 : 0,
          text: testCase.sourceType === "text" ? 1 : 0,
        }) ?? "";
      const noun = CONNECT_MEDIA_NOUNS[testCase.sourceType];

      // ① 两处都含**同一个名词**（表里的那一份）。
      expect(connectText).toContain(noun);
      expect(generationText).toContain(noun);
      // ② 字面量钉死：一处换词，另一处没换 ⇒ 断。
      expect(connectText).toContain(testCase.connectRole);
      expect(generationText).toBe(`本次参考：${noun} 1`);
    });
  }
});
