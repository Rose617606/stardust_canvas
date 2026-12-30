import { describe, expect, it } from "vitest";
import assetProjectedKeyTable from "../../../src/canvas/asset_projected_data_keys.json";
import { resolveCardGeneration } from "../generation/cardGeneration";
import {
  ASSET_PROJECTED_DATA_KEYS,
  buildPersistedCanvasFile,
  prunePersistedNodeData,
  sanitizeCanvasPositions,
} from "./persistFile";
import type { PersistFlowNode, PersistFlowEdge } from "./persistFile";
import type { CanvasNode, Position } from "../types/canvas";

function position(x: number, y: number): Position {
  return { x, y };
}

function flowNode(overrides: Partial<PersistFlowNode> = {}): PersistFlowNode {
  return {
    id: "n1",
    type: "text",
    position: position(10, 20),
    positions: { workflow: position(10, 20) },
    data: { name: "一篇文本", path: "text/a.md" },
    ...overrides,
  };
}

function flowEdge(overrides: Partial<PersistFlowEdge> = {}): PersistFlowEdge {
  return {
    id: "n1->n2",
    source: "n1",
    target: "n2",
    type: "derivation",
    data: { time: "2026-09-21T00:00:00.000Z" },
    ...overrides,
  };
}

describe("sanitizeCanvasPositions（坐标清洗）", () => {
  it("非对象 / null / 数组 → 空表且 changed", () => {
    for (const bad of [null, "x", 3, [1, 2]]) {
      const result = sanitizeCanvasPositions(bad);
      expect(result.positions).toEqual({});
      expect(result.changed).toBe(true);
    }
  });

  it("合法两键位置 → changed=false 且保留原引用", () => {
    const original: Record<string, Position> = { workflow: position(1, 2) };
    const result = sanitizeCanvasPositions(original);
    expect(result.changed).toBe(false);
    expect(result.positions).toBe(original);
  });

  it("位置带第三个键 → 修复成只有 x/y 两键", () => {
    const result = sanitizeCanvasPositions({
      workflow: { x: 1, y: 2, z: 99 } as Position,
    });
    expect(result.changed).toBe(true);
    expect(result.positions.workflow).toEqual({ x: 1, y: 2 });
  });

  it("非法 mode 键与非有限坐标被丢弃并计数", () => {
    const result = sanitizeCanvasPositions({
      workflow: position(1, 2),
      bogus: position(3, 4),
      freeform: { x: Number.POSITIVE_INFINITY, y: 0 },
    } as Record<string, Position>);
    expect(result.positions).toEqual({ workflow: { x: 1, y: 2 } });
    expect(result.repairedPositionCount).toBe(2);
  });
});

describe("prunePersistedNodeData（持久化剪枝）", () => {
  it("非对象 → undefined", () => {
    expect(prunePersistedNodeData(null, { nodeType: "text", hasAssetId: false })).toBeUndefined();
    expect(prunePersistedNodeData("x", { nodeType: "text", hasAssetId: false })).toBeUndefined();
  });

  it("transient 与 legacy 键无条件删除", () => {
    const result = prunePersistedNodeData(
      { textRevision: 3, tableRevision: 1, assetMissing: true, imageIds: ["a"], name: "keep" },
      { nodeType: "image", hasAssetId: false },
    );
    expect(result).toEqual({ name: "keep" });
  });

  it("legacy 多图三键（history / activeHistoryIndex / histroy——历史拼写错误）无条件删除", () => {
    // `histroy` 是历史数据里真实出现过的拼写错误键：读到就清，不按未知键透传。
    const legacy = {
      history: [{ nodes: ["old"] }],
      activeHistoryIndex: 2,
      histroy: [{ nodes: ["typo"] }],
      name: "keep",
    };
    // 无条件键与 hasAssetId 无关：两条路都要清掉。
    for (const hasAssetId of [false, true]) {
      const result = prunePersistedNodeData({ ...legacy }, { nodeType: "image", hasAssetId });
      expect(result).toEqual({ name: "keep" });
    }
  });

  it("data 里的 assetId 与 cloneOf 删除（运行时副本，权威在节点层）", () => {
    const result = prunePersistedNodeData(
      { assetId: "asset-1", cloneOf: "n0", name: "keep" },
      { nodeType: "image", hasAssetId: false },
    );
    expect(result).toEqual({ name: "keep" });
  });

  it("hasAssetId 时仍有权威的投影键删除；无 assetId 时保留", () => {
    // 探针用 `width`：P-283/P-286 之后 `prompt` 已停剪（本版无资产库 meta 层），
    // 不再能当"投影键会被剥"的判别格。
    const data = { width: 1920, voiceId: "v", name: "keep" };
    const withAsset = prunePersistedNodeData(data, { nodeType: "image", hasAssetId: true });
    expect(withAsset).toEqual({ name: "keep" });

    const withoutAsset = prunePersistedNodeData(data, { nodeType: "image", hasAssetId: false });
    expect(withoutAsset).toEqual(data);
  });

  it("生成错误状态例外：cloudTraceId / cloudTaskId / providerTaskId 保留", () => {
    const data = {
      status: "error",
      cloudTraceId: "trace-1",
      cloudTaskId: "task-1",
      providerTaskId: "p-1",
      name: "keep",
    };
    const result = prunePersistedNodeData(data, { nodeType: "video", hasAssetId: true });
    expect(result).toEqual({
      status: "error",
      cloudTraceId: "trace-1",
      cloudTaskId: "task-1",
      providerTaskId: "p-1",
      name: "keep",
    });
  });

  it("全部键被删光 → undefined（序列化时键消失）", () => {
    const result = prunePersistedNodeData(
      { textRevision: 1 },
      { nodeType: "text", hasAssetId: false },
    );
    expect(result).toBeUndefined();
  });
});

describe("buildPersistedCanvasFile（落盘文件构造）", () => {
  it("节点键按固定次序落盘，缺失的键不出现", () => {
    const file = buildPersistedCanvasFile({
      nodes: [flowNode()],
      edges: [],
      mode: "workflow",
      savedNodesById: new Map(),
      explicitDeletedNodeIds: new Set(),
    });
    const node = file.nodes[0];
    expect(Object.keys(node)).toEqual(["id", "type", "positions", "data"]);
    expect(file.version).toBe(1);
    expect(file.mode).toBe("workflow");
  });

  it("size / parentId / groupId / round / isEmpty / meta 条件写入", () => {
    const node: PersistFlowNode = flowNode({
      size: { width: 100, height: 200 },
      parentId: "g1",
      groupId: "slot-1",
      round: 2,
      isEmpty: true,
      meta: { zIndex: -1 },
    });
    const file = buildPersistedCanvasFile({
      nodes: [node],
      edges: [],
      mode: "workflow",
      savedNodesById: new Map(),
      explicitDeletedNodeIds: new Set(),
    });
    expect(file.nodes[0]).toMatchObject({
      size: { width: 100, height: 200 },
      parentId: "g1",
      groupId: "slot-1",
      round: 2,
      isEmpty: true,
      meta: { zIndex: -1 },
    });
  });

  it("另一 mode 的 positions 键保留（牙齿：抹掉它会红）", () => {
    const node: PersistFlowNode = flowNode({
      positions: {
        workflow: position(10, 20),
        freeform: position(30, 40),
      },
    });
    const file = buildPersistedCanvasFile({
      nodes: [node],
      edges: [],
      mode: "workflow",
      savedNodesById: new Map(),
      explicitDeletedNodeIds: new Set(),
    });
    expect(file.nodes[0].positions).toEqual({
      workflow: { x: 10, y: 20 },
      freeform: { x: 30, y: 40 },
    });
  });

  it("群组节点 sizes 合并：saved + 自身 sizes，size 写进当前 mode", () => {
    const savedNode: CanvasNode = {
      id: "g1",
      type: "group",
      positions: { workflow: position(0, 0) },
      sizes: { freeform: { width: 100, height: 100 } },
    };
    const group: PersistFlowNode = flowNode({
      id: "g1",
      type: "group",
      size: { width: 300, height: 200 },
      sizes: { workflow: { width: 400, height: 300 } },
      data: { label: "一组" },
    });
    const file = buildPersistedCanvasFile({
      nodes: [group],
      edges: [],
      mode: "workflow",
      savedNodesById: new Map([["g1", savedNode]]),
      explicitDeletedNodeIds: new Set(),
    });
    expect(file.nodes[0].sizes).toEqual({
      freeform: { width: 100, height: 100 },
      workflow: { width: 300, height: 200 }, // size 覆盖同 mode
    });
  });

  it("边的 type 缺省为 default，data 只留 time", () => {
    const edge: PersistFlowEdge = flowEdge({
      type: undefined as unknown as string,
      data: { time: "t", extra: "drop-me" },
    });
    const file = buildPersistedCanvasFile({
      nodes: [],
      edges: [edge],
      mode: "workflow",
      savedNodesById: new Map(),
      explicitDeletedNodeIds: new Set(),
    });
    expect(file.edges[0]).toEqual({ id: "n1->n2", source: "n1", target: "n2", type: "default", data: { time: "t" } });
  });

  it("sourceHandle / targetHandle 只在存在时写入", () => {
    const withHandles: PersistFlowEdge = flowEdge({ sourceHandle: "a", targetHandle: undefined });
    const file = buildPersistedCanvasFile({
      nodes: [],
      edges: [withHandles],
      mode: "workflow",
      savedNodesById: new Map(),
      explicitDeletedNodeIds: new Set(),
    });
    expect(Object.keys(file.edges[0])).not.toContain("targetHandle");
    expect(file.edges[0].sourceHandle).toBe("a");
  });

  it("删除的资产节点进入 hiddenAssetIds；资产重新可见时移除", () => {
    const savedAsset: CanvasNode = {
      id: "a1",
      type: "image",
      positions: { workflow: position(0, 0) },
      assetId: "asset-9",
    };
    const file = buildPersistedCanvasFile({
      nodes: [],
      edges: [],
      mode: "workflow",
      savedNodesById: new Map([["a1", savedAsset]]),
      previousHiddenAssetIds: ["asset-old"],
      explicitDeletedNodeIds: new Set(["a1"]),
    });
    expect(file.hiddenAssetIds).toEqual(["asset-old", "asset-9"]);

    const visibleAgain = buildPersistedCanvasFile({
      nodes: [
        flowNode({ id: "a1", type: "image", assetId: "asset-9", data: { name: "x", path: "x.png" } }),
      ],
      edges: [],
      mode: "workflow",
      savedNodesById: new Map(),
      previousHiddenAssetIds: ["asset-9"],
      explicitDeletedNodeIds: new Set(),
    });
    expect(visibleAgain.hiddenAssetIds).toBeUndefined();
  });

  it("data 经过 prune（transient 键不落盘）", () => {
    const node: PersistFlowNode = flowNode({
      type: "text",
      data: { name: "x", path: "x.md", textRevision: 5 },
    });
    const file = buildPersistedCanvasFile({
      nodes: [node],
      edges: [],
      mode: "workflow",
      savedNodesById: new Map(),
      explicitDeletedNodeIds: new Set(),
    });
    expect(file.nodes[0].data).toEqual({ name: "x", path: "x.md" });
  });
});

// ══════════════════════════════════════════════════════════════════════════
// P-283 / P-286（2026-10-26）：本版没有资产库 meta 层 ⇒ 节点 data 是唯一载体
//
// 判据不是"我写进去了什么"，而是**落盘 → 重新读取后还在不在**：`buildPersistedCanvasFile`
// 是保存，`JSON.parse(JSON.stringify(...))` 是重读（与 `useCanvasDocument.applyCanvasFile`
// 读的同一份字节）。红测的牙齿由 `src/canvas/asset_projected_data_keys.json` 的
// `prune` 开关提供：把任一键改回 true，这些用例当场红。
// ══════════════════════════════════════════════════════════════════════════

function saveAndReload(nodes: PersistFlowNode[]): CanvasNode[] {
  const file = buildPersistedCanvasFile({
    nodes,
    edges: [],
    mode: "workflow",
    savedNodesById: new Map(),
    explicitDeletedNodeIds: new Set(),
  });
  return (JSON.parse(JSON.stringify(file)) as { nodes: CanvasNode[] }).nodes;
}

/** 生成产物卡：有 assetId、有用户写下的生成数据（音频卡/视频卡都长这样）。 */
function generatedCard(overrides: Partial<PersistFlowNode> = {}): PersistFlowNode {
  return flowNode({
    id: "card-1",
    type: "video",
    assetId: "asset-1",
    data: {
      name: "产物.mp4",
      path: "output_files/comfyui/p1/abc/x.mp4",
      prompt: "屋顶追逐，实拍质感",
      model_id: "h3_t2v",
      params: { duration: "10", resolution: "768P" },
    },
    ...overrides,
  });
}

describe("P-283/P-286：无资产库 meta 层的键保存后必须还在", () => {
  it("P-283 音频卡（有 assetId）保存→重读：data.prompt 仍在", () => {
    const [node] = saveAndReload([
      flowNode({
        id: "audio-1",
        type: "audio",
        assetId: "asset-audio",
        data: { name: "语音.mp3", path: "output_files/tts/a.mp3", prompt: "用户写的音频文案" },
      }),
    ]);
    expect(node.data?.prompt).toBe("用户写的音频文案");
  });

  it("P-286 任务卡（有 assetId）保存→重读：model_id 仍在，且判据仍给「可重新生成」", () => {
    const [node] = saveAndReload([generatedCard()]);
    expect(node.data?.model_id).toBe("h3_t2v");

    // 按钮判据就是这一条：`not-a-task-card` ⇒ MediaNode 整个生成块不画（无「重新生成」）。
    const generation = resolveCardGeneration({
      id: node.id,
      type: node.type,
      data: node.data ?? null,
    });
    expect(generation.state).toBe("ready");
  });

  it("P-286 同批 任务卡（有 assetId）保存→重读：data.params 仍在", () => {
    const [node] = saveAndReload([generatedCard()]);
    expect(node.data?.params).toEqual({ duration: "10", resolution: "768P" });
  });

  it("★ 生成→保存→重读：prompt／model_id／params 三者同时都在", () => {
    const [node] = saveAndReload([generatedCard()]);
    expect(node.data).toMatchObject({
      prompt: "屋顶追逐，实拍质感",
      model_id: "h3_t2v",
      params: { duration: "10", resolution: "768P" },
    });
  });

  it("参考素材三桶（有 assetId）保存→重读：不在资产 metadata 里，必须保留", () => {
    // 依据：`src/canvas/media_asset_record.py` 自陈 `reference_images` 那格没抄，
    // 全仓没有把 reference_* 写进资产 metadata 的生产者 ⇒ 剪了就真没了。
    const [node] = saveAndReload([
      generatedCard({
        data: {
          name: "产物.mp4",
          path: "x.mp4",
          referenceImageIds: ["img-1"],
          referenceVideoIds: ["vid-1"],
          referenceAudioIds: ["aud-1"],
        },
      }),
    ]);
    expect(node.data?.referenceImageIds).toEqual(["img-1"]);
    expect(node.data?.referenceVideoIds).toEqual(["vid-1"]);
    expect(node.data?.referenceAudioIds).toEqual(["aud-1"]);
  });

  it("对照：确有权威存储的 voiceId 仍按原规则剪，蛇形 voice_id 持久副本留下", () => {
    // 依据（MediaNode.tsx 的 handleVoiceSelect）：P-114 双写 voiceId＋voice_id，
    // 读侧 (data.voiceId || data.voice_id) 兼容 ⇒ 驼峰可以剪，值不会丢。
    const [node] = saveAndReload([
      generatedCard({
        data: { name: "音频.mp3", path: "a.mp3", voiceId: "voice-9", voice_id: "voice-9" },
      }),
    ]);
    expect(node.data).toEqual({ name: "音频.mp3", path: "a.mp3", voice_id: "voice-9" });
  });

  it("对照：确有权威存储的 width/height 仍按原规则剪（尺寸权威在资产行）", () => {
    // 依据：`cold_load.py` 的 `sweep_node_sizes_on_load` 用资产行 metadata 的
    // width/height 校正 `node.size`；节点 data 上的同名字段没有消费者。
    const [node] = saveAndReload([
      generatedCard({ data: { name: "图.png", path: "i.png", width: 1024, height: 768 } }),
    ]);
    expect(node.data).toEqual({ name: "图.png", path: "i.png" });
  });
});

describe("写盘裁剪键表的单一来源（P-283/P-286 防漂移）", () => {
  it("前端剪枝集合 === 共享 JSON 的 prune=true 键（不许在代码里另写一份）", () => {
    const expected = assetProjectedKeyTable.keys
      .filter((entry) => entry.prune === true)
      .map((entry) => entry.key);
    expect(ASSET_PROJECTED_DATA_KEYS).toEqual(expected);
    // 本批停剪的六个键一个都不许回来（回归的第一道闸）。
    for (const key of [
      "prompt",
      "model_id",
      "params",
      "referenceImageIds",
      "referenceVideoIds",
      "referenceAudioIds",
    ]) {
      expect(ASSET_PROJECTED_DATA_KEYS).not.toContain(key);
    }
    // 控制键：确有权威/零消费者的键仍在表里（防止有人一刀切删整张表）。
    for (const key of ["voiceId", "lyrics", "width", "height", "source_tool"]) {
      expect(ASSET_PROJECTED_DATA_KEYS).toContain(key);
    }
  });

  it("共享表覆盖落盘文件的全部 18 个键，每个键有四列判定且不重复", () => {
    const keys = assetProjectedKeyTable.keys.map((entry) => entry.key);
    expect(new Set(keys).size).toBe(keys.length);
    expect(keys).toHaveLength(18);
    for (const entry of assetProjectedKeyTable.keys) {
      expect(entry.authority.length).toBeGreaterThan(0);
      expect(entry.basis.length).toBeGreaterThan(0);
      expect(entry.action.length).toBeGreaterThan(0);
    }
  });
});
