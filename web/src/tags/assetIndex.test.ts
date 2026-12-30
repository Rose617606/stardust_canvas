/** 资产表那半段的判据 —— 期望值来自实读的两段，逐条可核：
 * - 取数闸 `selectDownloadableCanvasAssets`：四条判据 + 按 id 去重；
 * - 计数 `summarizeCanvasTagDownloads`：名册**不认识的 tagId 不计**、
 *   单位是**资产**。
 *
 * ⚠️ 本文件是**被一次变异逼出来的**：`M10`（把 `if (!known.has(tagId)) continue;` 删掉）
 * 当时**全绿**——说明那三条判据里"认识才计"这一条没有任何断言守着。补在这里。
 *
 * **夹具纪律**：全是纯函数 + 一个真 store，不 stub 被测物。
 */

import { describe, expect, it, vi } from "vitest";
import {
  assignAssetTag,
  canvasAssetIdsFromNodes,
  createAssetIndexStore,
  filterCanvasAssetsByTag,
  removeAssetTag,
  selectCanvasTaggedAssets,
  summarizeCanvasTagDownloads,
  type AssetIndexEntry,
} from "./assetIndex";
import { CANVAS_ASSET_TAGS_UPDATED_EVENT } from "./assetTagSync";

const asset = (over: Partial<AssetIndexEntry> & { id: string }): AssetIndexEntry => ({
  path: `img/${over.id}.png`,
  ...over,
});

describe("selectCanvasTaggedAssets —— 四条判据 + 去重", () => {
  const canvas = new Set(["a1", "a2", "a3", "a4"]);

  it("① 不在画布上的不算", () => {
    const assets = [asset({ id: "a1", tagIds: ["t"] }), asset({ id: "a9", tagIds: ["t"] })];
    expect(selectCanvasTaggedAssets(assets, canvas).map((a) => a.id)).toEqual(["a1"]);
  });

  it("② `status: \"missing\"` 不算", () => {
    const assets = [
      asset({ id: "a1", tagIds: ["t"], status: "active" }),
      asset({ id: "a2", tagIds: ["t"], status: "missing" }),
    ];
    expect(selectCanvasTaggedAssets(assets, canvas).map((a) => a.id)).toEqual(["a1"]);
  });

  it("③ `path` 为空串不算", () => {
    const assets = [asset({ id: "a1", tagIds: ["t"], path: "" }), asset({ id: "a2", tagIds: ["t"] })];
    expect(selectCanvasTaggedAssets(assets, canvas).map((a) => a.id)).toEqual(["a2"]);
  });

  it("④ 一条标签都没有的不算（`tagIds` 缺席与空表同判）", () => {
    const assets = [
      asset({ id: "a1", tagIds: [] }),
      asset({ id: "a2" }), // 键缺席（后端非数组就不给这个键）
      asset({ id: "a3", tagIds: ["t"] }),
    ];
    expect(selectCanvasTaggedAssets(assets, canvas).map((a) => a.id)).toEqual(["a3"]);
  });

  it("同一 id 出现两次只算一条（靠 `Map` 去重）", () => {
    const assets = [asset({ id: "a1", tagIds: ["t"] }), asset({ id: "a1", tagIds: ["t"] })];
    expect(selectCanvasTaggedAssets(assets, canvas)).toHaveLength(1);
  });
});

describe("summarizeCanvasTagDownloads —— 计数那两个承重判据", () => {
  const canvas = new Set(["a1", "a2", "a3"]);

  it("★ **名册里不认识的 tagId 不计**，也不算「它打了标签」", () => {
    const assets = [
      // 同时挂着一个认识的 + 一个悬空的（删标签之后资产行上留下的死 id 就是这个形状）
      asset({ id: "a1", tagIds: ["keyword:认识", "keyword:悬空"] }),
      // 只挂着悬空的那一个
      asset({ id: "a2", tagIds: ["keyword:悬空"] }),
    ];
    const { assetCountsByTag, taggedAssetCount } = summarizeCanvasTagDownloads(
      assets,
      canvas,
      ["keyword:认识"],
    );
    expect([...assetCountsByTag.entries()]).toEqual([["keyword:认识", 1]]);
    expect(assetCountsByTag.has("keyword:悬空")).toBe(false);
    // a2 一个"认识的"标签都没有 ⇒ 不进 taggedAssetCount（`hasKnownTag` 只被认识的置真）。
    expect(taggedAssetCount).toBe(1);
  });

  it("单位是**资产**：同一资产挂了两个认识的标签 → 两条各 +1（不是按节点、也不是按标签个数合计）", () => {
    const assets = [asset({ id: "a1", tagIds: ["t1", "t2"] })];
    const { assetCountsByTag, taggedAssetCount } = summarizeCanvasTagDownloads(assets, canvas, [
      "t1",
      "t2",
    ]);
    expect(assetCountsByTag.get("t1")).toBe(1);
    expect(assetCountsByTag.get("t2")).toBe(1);
    expect(taggedAssetCount).toBe(1);
  });

  it("一条都没有的画布 → 两个数都是空的（不是抛、也不是全 0 表）", () => {
    const { assetCountsByTag, taggedAssetCount } = summarizeCanvasTagDownloads([], canvas, ["t1"]);
    expect(assetCountsByTag.size).toBe(0);
    expect(taggedAssetCount).toBe(0);
  });

  it("**多个节点指向同一条资产时只算一次**（这正是「数资产」与「数节点」分岔的那一格）", () => {
    // 画布上是同一个 a1（`canvasAssetIds` 是**集合**，重复的节点 id 进不来第二条）。
    const assets = [asset({ id: "a1", tagIds: ["t1"] })];
    const { assetCountsByTag } = summarizeCanvasTagDownloads(assets, canvas, ["t1"]);
    expect(assetCountsByTag.get("t1")).toBe(1);
  });
});

describe("filterCanvasAssetsByTag —— 筛选与计数同一把尺子", () => {
  it("筛出来的集合与 `selectCanvasTaggedAssets` 逐条一致（不会宽一个窄一个）", () => {
    const assets = [
      asset({ id: "a1", tagIds: ["t1"] }),
      asset({ id: "a2", tagIds: ["t1", "t2"] }),
      asset({ id: "a9", tagIds: ["t1"] }), // 不在画布上
    ];
    const canvas = new Set(["a1", "a2"]);
    expect(filterCanvasAssetsByTag(assets, canvas, "t1").map((a) => a.id)).toEqual(["a1", "a2"]);
    expect(filterCanvasAssetsByTag(assets, canvas, "t2").map((a) => a.id)).toEqual(["a2"]);
    expect(filterCanvasAssetsByTag(assets, canvas, "不认识")).toEqual([]);
  });
});

describe("canvasAssetIdsFromNodes", () => {
  it("节点层 `assetId` 优先，`data.assetId` 副本兜底", () => {
    const ids = canvasAssetIdsFromNodes([
      { assetId: "a1" },
      { data: { assetId: "a2" } },
      { assetId: "a3", data: { assetId: "a4" } }, // 两层都有 → 取节点层
      { data: {} },
      {},
      { assetId: "" },
    ]);
    expect([...ids].sort()).toEqual(["a1", "a2", "a3"]);
  });
});

describe("★ removeAssetTag —— 胶囊上那个叉按下去之后走的那一条", () => {
  /** 记请求 + 按后端语义改自己那份的最小替身。 */
  function fakeClient(updated: { id: string; tagIds: string[] }[]) {
    const calls: { assetIds: readonly string[]; tagId: string; operation: string }[] = [];
    return {
      calls,
      async getAssets() {
        return [];
      },
      async getCanvasAssetIds() {
        return new Set<string>();
      },
      async mutateAssetTags(request: {
        assetIds: readonly string[];
        tagId: string;
        operation: "assign" | "remove";
      }) {
        calls.push({ ...request });
        return updated;
      },
    };
  }

  it("★ 出网体恰好三个键、方向恒 `remove`", async () => {
    const client = fakeClient([{ id: "a1", tagIds: [] }]);
    await removeAssetTag(client, "a1", "color:red");
    expect(client.calls).toHaveLength(1);
    expect(Object.keys(client.calls[0]).sort()).toEqual(["assetIds", "operation", "tagId"]);
    expect(client.calls[0].operation).toBe("remove");
    expect(client.calls[0].assetIds).toEqual(["a1"]);
    expect(client.calls[0].tagId).toBe("color:red");
  });

  it("★ **两个下游都喂**：① 快照换掉 ② 节点同步事件派出去", async () => {
    const store = createAssetIndexStore();
    store.setReady(
      [
        { id: "a1", path: "img/a1.png", tagIds: ["color:red", "color:blue"] },
        { id: "a2", path: "img/a2.png", tagIds: ["color:red"] },
      ],
      new Set(["a1", "a2"]),
    );
    const client = fakeClient([{ id: "a1", tagIds: ["color:blue"] }]);

    const seen: unknown[] = [];
    const handler = (event: Event) => seen.push((event as CustomEvent).detail);
    window.addEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    try {
      await removeAssetTag(client, "a1", "color:red", store);
    } finally {
      window.removeEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    }

    // ① 快照：a1 剥掉了 red、**蓝色的留着**；a2 没在回执里，不动
    expect(store.getSnapshot().assets.find((a) => a.id === "a1")?.tagIds).toEqual(["color:blue"]);
    expect(store.getSnapshot().assets.find((a) => a.id === "a2")?.tagIds).toEqual(["color:red"]);
    // ② 节点同步那一路
    expect(seen).toEqual([[{ id: "a1", tagIds: ["color:blue"] }]]);
  });

  it("写失败 → 抛出去（调用方负责记痕迹），**两个下游都不动**", async () => {
    const store = createAssetIndexStore();
    store.setReady([{ id: "a1", path: "img/a1.png", tagIds: ["color:red"] }], new Set(["a1"]));
    const before = store.getSnapshot();
    const failing = { ...fakeClient([]), async mutateAssetTags() { throw new Error("写不进去"); } };

    const seen: unknown[] = [];
    const handler = (event: Event) => seen.push((event as CustomEvent).detail);
    window.addEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    try {
      await expect(removeAssetTag(failing, "a1", "color:red", store)).rejects.toThrow("写不进去");
    } finally {
      window.removeEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    }
    expect(store.getSnapshot()).toBe(before); // 快照没动
    expect(seen).toEqual([]); // 事件没派
  });
});

describe("★ assignAssetTag —— 节点上那个打标入口按下之后走的那一条", () => {
  function fakeClient(updated: { id: string; tagIds: string[] }[]) {
    const calls: { assetIds: readonly string[]; tagId: string; operation: string }[] = [];
    return {
      calls,
      async getAssets() {
        return [];
      },
      async getCanvasAssetIds() {
        return new Set<string>();
      },
      async mutateAssetTags(request: {
        assetIds: readonly string[];
        tagId: string;
        operation: "assign" | "remove";
      }) {
        calls.push({ ...request });
        return updated;
      },
    };
  }

  it("方向是 `assign`、出网体恰好三个键", async () => {
    const client = fakeClient([{ id: "a1", tagIds: ["color:blue"] }]);
    await assignAssetTag(client, "a1", "color:blue");
    expect(client.calls[0].operation).toBe("assign");
    expect(Object.keys(client.calls[0]).sort()).toEqual(["assetIds", "operation", "tagId"]);
  });

  it("★ **两个下游都喂**（与摘同一条规矩：少一个就有一半是旧的）", async () => {
    const store = createAssetIndexStore();
    store.setReady([{ id: "a1", path: "img/a1.png", tagIds: [] }], new Set(["a1"]));
    const client = fakeClient([{ id: "a1", tagIds: ["color:blue"] }]);

    const seen: unknown[] = [];
    const handler = (event: Event) => seen.push((event as CustomEvent).detail);
    window.addEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    try {
      await assignAssetTag(client, "a1", "color:blue", store);
    } finally {
      window.removeEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    }
    // ① 快照（面板计数/筛选读它）
    expect(store.getSnapshot().assets.find((a) => a.id === "a1")?.tagIds).toEqual(["color:blue"]);
    // ② 节点同步（胶囊 + 落盘）
    expect(seen).toEqual([[{ id: "a1", tagIds: ["color:blue"] }]]);
  });
});

describe("★ P-138 —— 启动后才建的卡，打标后计数必须立即是 1", () => {
  /** "服务端世界"最小替身：资产表与画布集合都在打标**之后**才含新卡。 */
  function freshCardClient(assetRows: AssetIndexEntry[], canvasIds: string[]) {
    const calls = { getAssets: 0, getCanvasAssetIds: 0 };
    return {
      calls,
      async getAssets() {
        calls.getAssets += 1;
        return assetRows;
      },
      async getCanvasAssetIds() {
        calls.getCanvasAssetIds += 1;
        return new Set(canvasIds);
      },
      async mutateAssetTags() {
        return [{ id: "fresh", tagIds: ["color:red"] }];
      },
    };
  }

  it("新卡不在启动快照里：打标回执里第一次出现 → 补行 + 刷新画布集合，计数=1", async () => {
    const store = createAssetIndexStore();
    // 真实时序：入口挂载时 `loadAssetIndex` 在**空工作区**上拉过一次，卡是之后建的。
    store.setReady([], new Set());
    const client = freshCardClient(
      [{ id: "fresh", path: "img/fresh.png", tagIds: ["color:red"] }],
      ["fresh"],
    );

    await assignAssetTag(client, "fresh", "color:red", store);

    const snapshot = store.getSnapshot();
    expect(snapshot.assets.map((entry) => entry.id)).toEqual(["fresh"]);
    const { assetCountsByTag } = summarizeCanvasTagDownloads(
      snapshot.assets,
      snapshot.canvasAssetIds,
      ["color:red"],
    );
    expect(assetCountsByTag.get("color:red")).toBe(1);
    // 缺两样就补两样（各一发）
    expect(client.calls.getAssets).toBe(1);
    expect(client.calls.getCanvasAssetIds).toBe(1);
  });

  it("行已在快照里、但画布集合是旧的（卡是启动后才挂上画布的）：刷新画布 → 计数=1", async () => {
    const store = createAssetIndexStore();
    store.setReady([{ id: "fresh", path: "img/fresh.png", tagIds: [] }], new Set());
    const client = freshCardClient(
      [{ id: "fresh", path: "img/fresh.png", tagIds: ["color:red"] }],
      ["fresh"],
    );

    await assignAssetTag(client, "fresh", "color:red", store);

    const snapshot = store.getSnapshot();
    const { assetCountsByTag } = summarizeCanvasTagDownloads(
      snapshot.assets,
      snapshot.canvasAssetIds,
      ["color:red"],
    );
    expect(assetCountsByTag.get("color:red")).toBe(1);
    expect(client.calls.getCanvasAssetIds).toBe(1);
    // 行已经在本地 ⇒ 不为补行重拉整张资产表（增量，不是每次打标都全量刷）
    expect(client.calls.getAssets).toBe(0);
  });

  it("行和画布集合都已知 → 打标只发那一发 PATCH（不为刷新白拉两发 GET）", async () => {
    const store = createAssetIndexStore();
    store.setReady([{ id: "fresh", path: "img/fresh.png", tagIds: [] }], new Set(["fresh"]));
    const client = freshCardClient([], []);

    await assignAssetTag(client, "fresh", "color:red", store);

    expect(client.calls.getAssets).toBe(0);
    expect(client.calls.getCanvasAssetIds).toBe(0);
    expect(store.getSnapshot().assets[0]?.tagIds).toEqual(["color:red"]);
  });

  it("补行请求失败 → 不把已经落地的打标当失败抛（只记日志）", async () => {
    const store = createAssetIndexStore();
    store.setReady([], new Set());
    const client = {
      async getAssets(): Promise<AssetIndexEntry[]> {
        throw new Error("网络断了");
      },
      async getCanvasAssetIds() {
        return new Set(["fresh"]);
      },
      async mutateAssetTags() {
        return [{ id: "fresh", tagIds: ["color:red"] }];
      },
    };
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      // 写已经落地：不能抛（否则调用方会把成功的打标记成"打标失败"）
      await expect(assignAssetTag(client, "fresh", "color:red", store)).resolves.toBeUndefined();
      // 失败只记日志：钉住日志文案＋错误对象，且不把失败的刷新结果半截写进快照。
      expect(errorSpy).toHaveBeenCalledWith(
        "[tags] 打标后刷新资产索引失败:",
        expect.any(Error),
      );
      expect(store.getSnapshot().assets).toEqual([]);
    } finally {
      errorSpy.mockRestore();
    }
  });

  it("混合刷新：同一次 GET 同时含旧行＋新行——旧行不覆盖本地（写回执为准），只追加新行", async () => {
    const store = createAssetIndexStore();
    // 本地已有旧行 a1；它的 tagIds 是本次打标写回后的值（blue 已在）。
    store.setReady(
      [{ id: "a1", path: "img/a1.png", tagIds: ["color:blue"] }],
      new Set(["a1"]),
    );
    const calls = { getAssets: 0, getCanvasAssetIds: 0 };
    const client = {
      async getAssets() {
        calls.getAssets += 1;
        // 生产 refresh 的真实形状：整张资产表同时含旧行与启动后才建的新行；
        // 旧行的那一份可能是这次写之前的快照（red 还没落进去）。
        return [
          { id: "a1", path: "img/a1.png", tagIds: ["color:red"] },
          { id: "fresh", path: "img/fresh.png", tagIds: ["color:red"] },
        ];
      },
      async getCanvasAssetIds() {
        calls.getCanvasAssetIds += 1;
        return new Set(["a1", "fresh"]);
      },
      async mutateAssetTags() {
        return [{ id: "fresh", tagIds: ["color:red"] }];
      },
    };

    await assignAssetTag(client, "fresh", "color:red", store);

    const snapshot = store.getSnapshot();
    expect(snapshot.assets.map((entry) => entry.id)).toEqual(["a1", "fresh"]);
    // 旧行的 tagIds 以**写回执**为准：旧 GET 里的 red 不许盖掉本地的 blue。
    expect(snapshot.assets.find((entry) => entry.id === "a1")?.tagIds).toEqual(["color:blue"]);
    // 新行被追加（合并语义"没有才补"）。
    expect(snapshot.assets.find((entry) => entry.id === "fresh")?.tagIds).toEqual(["color:red"]);
    expect(calls).toEqual({ getAssets: 1, getCanvasAssetIds: 1 });
    // 计数按更新后的快照走：red 只算新卡 1 条，blue 仍算旧行 1 条。
    const { assetCountsByTag } = summarizeCanvasTagDownloads(
      snapshot.assets,
      snapshot.canvasAssetIds,
      ["color:red", "color:blue"],
    );
    expect(assetCountsByTag.get("color:red")).toBe(1);
    expect(assetCountsByTag.get("color:blue")).toBe(1);
  });
});

describe("store：`mergeAssetTagIds`（`mergeAsset` 的对应物）", () => {
  it("命中就换掉 `tagIds`，**没命中的资产不动**（`if (!base2) return state2`）", () => {
    const store = createAssetIndexStore();
    store.setReady(
      [asset({ id: "a1", tagIds: ["t1"] }), asset({ id: "a2", tagIds: ["t1"] })],
      new Set(["a1"]),
    );
    store.mergeAssetTagIds([{ id: "a1", tagIds: [] }]);
    const after = store.getSnapshot().assets;
    expect(after.find((a) => a.id === "a1")?.tagIds).toEqual([]);
    expect(after.find((a) => a.id === "a2")?.tagIds).toEqual(["t1"]);
  });

  it("一条都没命中 → `getSnapshot()` 返回**同一个引用**（订阅者不被白叫一次）", () => {
    const store = createAssetIndexStore();
    store.setReady([asset({ id: "a1", tagIds: ["t1"] })], new Set(["a1"]));
    const before = store.getSnapshot();
    store.mergeAssetTagIds([{ id: "不存在", tagIds: [] }]);
    expect(store.getSnapshot()).toBe(before);
  });

  it("空表 → 不动", () => {
    const store = createAssetIndexStore();
    store.setReady([asset({ id: "a1", tagIds: ["t1"] })], new Set(["a1"]));
    const before = store.getSnapshot();
    store.mergeAssetTagIds([]);
    expect(store.getSnapshot()).toBe(before);
  });
});
