/** `h3_t2v` 卡上的首帧/尾帧落点 —— 卡面与提交体的接缝测（P-231）。
 *
 * 钉的是**卡片这一头**：manifest 声明了 `image_paths.spots` 的工作流会画出两格；
 * 用户选的图按 `index` 顺序进提交体 `image_paths`；只给尾帧 / 上游多图没有落点 /
 * 两格都空（整键不发）三条边界都出声或照契约办。
 *
 * 判据本身在 `canvas/cardImageSpots.ts`（另有单元测）；本文件只钉"卡上画了没有、
 * 点了发什么"。上传口的细节在 `CardImageSpotsControl.test.tsx`。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useCallback, useEffect, useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowEdge, CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
  GenerateClientProvider,
  type GenerationClient,
} from "../generation/generationApi";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  resetDefaultAssetIndexClient,
  setAssetIndexStore,
} from "../tags/assetIndex";
import {
  CARD_IMAGE_SPOTS_BLOCK_TESTID,
  imageSpotTestId,
} from "../canvas/CardImageSpotsControl";

afterEach(cleanup);

beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
  resetDefaultAssetIndexClient();
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "v1",
    type: overrides.type ?? "video",
    data: overrides.data ?? {},
    selected: false,
    positionAbsoluteX: 100,
    positionAbsoluteY: 200,
    positions: overrides.positions ?? { workflow: { x: 100, y: 200 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function fakeClient(): GenerationClient {
  const ok = { ok: true as const, nodeId: "card-run", executionId: "exec-7", plan: {} };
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
  };
}

function imageSourceNode(id: string, path: string): CanvasFlowNode {
  return {
    id,
    type: "image",
    position: { x: 0, y: 0 },
    positions: {},
    data: { path },
  };
}

function graphEdge(source: string, target: string): CanvasFlowEdge {
  return { id: `${source}->${target}`, source, target, type: "default", data: {} };
}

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

/** 有状态的任务卡：让 `updateNodeData` 真的改 `data`，从而把"选择 → 回填 → 提交"
 *  这条跳接起来（同一条 provider 契约，不装被测物）。 */
function StatefulCard({
  initialData,
  client,
  nodes = [],
  edges = [],
}: {
  initialData: Record<string, unknown>;
  client: GenerationClient;
  nodes?: CanvasFlowNode[];
  edges?: CanvasFlowEdge[];
}) {
  const [data, setData] = useState(initialData);
  const updateNodeData = useCallback(
    (_nodeId: string, patch: Record<string, unknown>): boolean => {
      setData((previous) => ({ ...previous, ...patch }));
      return true;
    },
    [],
  );
  return (
    <GenerateClientProvider value={client}>
      <NodeDataWriteProvider value={updateNodeData}>
        {/* `defaultNodes/defaultEdges`：v12 的 `setNodes/setEdges` 要这两个默认值
            才会真的 flush（同 `MediaNode.generate.test.tsx` 的夹具注释）。 */}
        <ReactFlowProvider defaultNodes={[]} defaultEdges={[]}>
          <SeedGraph nodes={nodes} edges={edges} />
          <MediaNode {...nodeProps({ id: "v1", type: "video", data })} />
        </ReactFlowProvider>
      </NodeDataWriteProvider>
    </GenerateClientProvider>
  );
}

/** 渲染后打开「详细编辑」窗（用户令 2026-10-30：落点块搬进窗里）。 */
function renderCard(element: React.ReactElement) {
  const view = render(element);
  openMediaDetail();
  return view;
}

const H3_CARD = { model_id: "h3_t2v", prompt: "镜头推进" };

function seedImageAssets(assets: readonly { id: string; path: string; name?: string }[]): void {
  getAssetIndexStore().setReady(
    assets.map((asset) => ({
      id: asset.id,
      path: asset.path,
      type: "image",
      name: asset.name ?? asset.path,
    })),
    new Set(assets.map((asset) => asset.id)),
  );
}

describe("h3_t2v 卡：首帧/尾帧落点", () => {
  it("任务卡上有两个图片落点（首帧/尾帧），并按 0/1 排", () => {
    renderCard(<StatefulCard initialData={H3_CARD} client={fakeClient()} />);
    expect(screen.getByTestId(CARD_IMAGE_SPOTS_BLOCK_TESTID)).toBeInTheDocument();
    expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("首帧");
    expect(screen.getByTestId(imageSpotTestId(1))).toHaveTextContent("尾帧");
  });

  it("节点上已存首/尾帧 ⇒ 提交体 image_paths 严格按 0/1 顺序", async () => {
    const client = fakeClient();
    renderCard(
      <StatefulCard
        initialData={{
          ...H3_CARD,
          image_paths: ["images/first.png", "images/last.png"],
        }}
        client={client}
      />,
    );
    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/first.png", "images/last.png"]);
  });

  it("只有首帧 ⇒ 只发一项（不塞空串占位）", async () => {
    const client = fakeClient();
    renderCard(
      <StatefulCard
        initialData={{ ...H3_CARD, image_paths: ["images/first.png", ""] }}
        client={client}
      />,
    );
    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/first.png"]);
  });

  it("只有尾帧 ⇒ 本地挡住、不发请求，并在卡上说明原因", async () => {
    const client = fakeClient();
    renderCard(
      <StatefulCard
        initialData={{ ...H3_CARD, image_paths: ["", "images/last.png"] }}
        client={client}
      />,
    );
    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-generate-note").getAttribute("role")).toBe("alert"),
    );
    expect(client.generateVideo).not.toHaveBeenCalled();
    expect(screen.getByTestId("media-node-generate-note").textContent).toContain("首帧");
  });

  it("两格都空 ⇒ 体里整键不带 image_paths（沿用空表不带键的契约）", async () => {
    const client = fakeClient();
    renderCard(<StatefulCard initialData={H3_CARD} client={client} />);
    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body).not.toHaveProperty("image_paths");
  });

  it("直接给了首帧 + 一张上游入边 ⇒ 入边补尾帧（位置不缺）", async () => {
    const client = fakeClient();
    renderCard(
      <StatefulCard
        initialData={{ ...H3_CARD, image_paths: ["images/direct.png"] }}
        client={client}
        nodes={[imageSourceNode("src-image", "images/up.png")]}
        edges={[graphEdge("src-image", "v1")]}
      />,
    );
    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/direct.png", "images/up.png"]);
  });

  it("两格都直给 + 还有上游图 ⇒ 上游那张没有落点，本地挡住并点名", async () => {
    const client = fakeClient();
    renderCard(
      <StatefulCard
        initialData={{
          ...H3_CARD,
          image_paths: ["images/first.png", "images/last.png"],
        }}
        client={client}
        nodes={[imageSourceNode("src-image", "images/up.png")]}
        edges={[graphEdge("src-image", "v1")]}
      />,
    );
    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-generate-note").getAttribute("role")).toBe("alert"),
    );
    expect(client.generateVideo).not.toHaveBeenCalled();
    expect(screen.getByTestId("media-node-generate-note").textContent).toContain("没有去处");
  });

  it("卡上选首帧 → 选尾帧 → 生成：两格回填并按顺序进体", async () => {
    seedImageAssets([
      { id: "asset-first", path: "images/first.png", name: "first.png" },
      { id: "asset-last", path: "images/last.png", name: "last.png" },
    ]);
    const client = fakeClient();
    renderCard(<StatefulCard initialData={H3_CARD} client={client} />);

    fireEvent.change(
      document.querySelector(`[data-testid="${imageSpotTestId(0)}-select"]`) as HTMLElement,
      { target: { value: "images/first.png" } },
    );
    await waitFor(() =>
      expect(
        document.querySelector(`[data-testid="${imageSpotTestId(0)}-select"]`),
      ).toHaveValue("images/first.png"),
    );
    fireEvent.change(
      document.querySelector(`[data-testid="${imageSpotTestId(1)}-select"]`) as HTMLElement,
      { target: { value: "images/last.png" } },
    );
    await waitFor(() =>
      expect(
        document.querySelector(`[data-testid="${imageSpotTestId(1)}-select"]`),
      ).toHaveValue("images/last.png"),
    );

    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/first.png", "images/last.png"]);
  });
});

// ── h3_r2v（2026-10-30 接线批，用户令）──────────────────────────────────
//
// 判据：模型切到 h3_r2v ⇒ 卡上**按它的货单**画 3 个参考图槽；切回 h3_t2v ⇒ 仍按
// h3_t2v 自己的货单画首/尾帧。同一张表（`cardImageSpots`）同一道判据，不另存模式状态。
describe("h3_r2v：三个参考图槽（与 h3_t2v 同一张落点表）", () => {
  it("h3_r2v 视频卡 ⇒ 三格参考图 1/2/3（不是首尾帧）", () => {
    renderCard(
      <StatefulCard
        initialData={{ model_id: "h3_r2v", prompt: "三张参考图" }}
        client={fakeClient()}
      />,
    );
    expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("参考图 1");
    expect(screen.getByTestId(imageSpotTestId(1))).toHaveTextContent("参考图 2");
    expect(screen.getByTestId(imageSpotTestId(2))).toHaveTextContent("参考图 3");
    expect(document.querySelector(`[data-testid="${imageSpotTestId(3)}"]`)).toBeNull();
  });

  it("切回 h3_t2v ⇒ 两格首帧/尾帧（同一判据按 model_id 分流）", () => {
    renderCard(
      <StatefulCard initialData={H3_CARD} client={fakeClient()} />,
    );
    expect(screen.getByTestId(imageSpotTestId(0))).toHaveTextContent("首帧");
    expect(screen.getByTestId(imageSpotTestId(1))).toHaveTextContent("尾帧");
    expect(document.querySelector(`[data-testid="${imageSpotTestId(2)}"]`)).toBeNull();
  });

  it("三格都直填 ⇒ 生成体 image_paths 按 0/1/2 顺序三项", async () => {
    const client = fakeClient();
    renderCard(
      <StatefulCard
        initialData={{
          model_id: "h3_r2v",
          prompt: "三张参考图",
          image_paths: ["images/r1.png", "images/r2.png", "images/r3.png"],
        }}
        client={client}
      />,
    );
    fireEvent.click(screen.getByTestId("media-node-generate"));
    await waitFor(() => expect(client.generateVideo).toHaveBeenCalledTimes(1));
    const body = (client.generateVideo as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(body.image_paths).toEqual(["images/r1.png", "images/r2.png", "images/r3.png"]);
    expect(body.model_id).toBe("h3_r2v");
  });
});
