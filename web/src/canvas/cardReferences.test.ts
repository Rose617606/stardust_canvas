/** 跨类型传参第一段＋第二段 —— 边 → 上游 source id → 上游图片路径（纯函数单元测）。
 *
 * 期望值来源（纪律 #2：只来自实读，不从我方实现反推）——渲染端 bundle
 * `压缩归档`：
 *
 * - `getIncomingSourceIds`：目标匹配即 push，顺序＝ edges 顺序；
 * - `resolveReferenceImages`：每个 sourceId 四级回落——
 *   节点 `data.path` → 节点 `assetId`（data 副本优先，节点层兜底）→ 资产表按
 *   assetId 查 → 资产表按 **sourceId** 查（的
 *   `getAssetMetaByNodeIdFromStore(assetMetadataStore, sourceId)`）；`Set` 去重；
 *   `referenceImageIds` 中间有空洞时走**位置对齐分支**，
 *   返回值含空串占位。
 *
 * 下面每个 `it` 对应一条判据；删掉实现里对应的映射，当场红。
 */

import { describe, expect, it } from "vitest";
import {
  getIncomingSourceIds,
  resolveReferenceAudios,
  resolveReferenceImages,
  resolveReferenceTexts,
  resolveReferenceVideos,
  type CardReferenceAssetMeta,
  type CardReferenceNode,
} from "./cardReferences";

/** 资产表替身 —— `assetMetadataStore.getState().assets` 是一张 Map。 */
function lookupFrom(entries: Record<string, CardReferenceAssetMeta>) {
  return (key: string) => entries[key];
}

/** 节点表替身 —— `getNodeById`。 */
function nodeLookup(nodes: Record<string, CardReferenceNode>) {
  return (nodeId: string) => nodes[nodeId];
}

describe("getIncomingSourceIds：边 → 上游 source（逐字）", () => {
  it("判据 1：两条边指向同一目标 ⇒ 按 edges 顺序返回两个 source", () => {
    const edges = [
      { source: "up-b", target: "target" },
      { source: "up-a", target: "target" },
      { source: "not-upstream", target: "other" },
    ];
    expect(getIncomingSourceIds(edges, "target")).toEqual(["up-b", "up-a"]);
  });

  it("判据 5：无上游 ⇒ []", () => {
    expect(getIncomingSourceIds([{ source: "a", target: "b" }], "c")).toEqual([]);
    expect(getIncomingSourceIds([], "c")).toEqual([]);
  });

  it("不过滤重复：两条边 source 相同也原样返回两项", () => {
    const edges = [
      { source: "up", target: "target" },
      { source: "up", target: "target" },
    ];
    expect(getIncomingSourceIds(edges, "target")).toEqual(["up", "up"]);
  });
});

describe("resolveReferenceImages：上游图片路径", () => {
  it("判据 2：上游是图片节点且 data.path 非空 ⇒ 输出该路径", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { path: "images/a.png" } },
    });
    expect(resolveReferenceImages(["up"], undefined, lookupFrom({}), nodes)).toEqual([
      "images/a.png",
    ]);
  });

  it("判据 3a：上游非图片节点 ⇒ 跳过（不抛）", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "video", data: { path: "videos/a.mp4" } },
    });
    expect(resolveReferenceImages(["up"], undefined, lookupFrom({}), nodes)).toEqual([]);
  });

  it("判据 3b：图片节点无 path、无 assetId（资产表也落空）⇒ 跳过（不抛）", () => {
    const nodes = nodeLookup({ up: { id: "up", type: "image", data: {} } });
    expect(resolveReferenceImages(["up"], undefined, lookupFrom({}), nodes)).toEqual([]);
  });

  it("判据 3c：图片节点有 assetId 但资产表没有这一条 ⇒ 跳过（不抛）", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { assetId: "missing-asset" } },
    });
    expect(resolveReferenceImages(["up"], undefined, lookupFrom({}), nodes)).toEqual([]);
  });

  it("判据 4：同一路径来自两个源 ⇒ 只出现一次", () => {
    const nodes = nodeLookup({
      a: { id: "a", type: "image", data: { path: "images/same.png" } },
      b: { id: "b", type: "image", data: { path: "images/same.png" } },
    });
    expect(resolveReferenceImages(["a", "b"], undefined, lookupFrom({}), nodes)).toEqual([
      "images/same.png",
    ]);
  });

  it("判据 5：无上游 ⇒ []（带 referenceImageIds 也不凭空产路径）", () => {
    expect(resolveReferenceImages([], undefined, lookupFrom({}), nodeLookup({}))).toEqual([]);
    expect(
      resolveReferenceImages([], ["ref-missing"], lookupFrom({}), nodeLookup({})),
    ).toEqual([]);
  });
});

describe("四级回落（逐段）", () => {
  it("节点 data.path 优先于资产路径（directPath ?? imagePathForAsset）", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { path: "node.png", assetId: "asset-1" } },
    });
    const lookup = lookupFrom({ "asset-1": { path: "asset.png", type: "image" } });
    expect(resolveReferenceImages(["up"], undefined, lookup, nodes)).toEqual(["node.png"]);
  });

  it("无 data.path 时用 data.assetId 查资产表（第一段）", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { assetId: "asset-1" } },
    });
    const lookup = lookupFrom({ "asset-1": { path: "asset.png", type: "image" } });
    expect(resolveReferenceImages(["up"], undefined, lookup, nodes)).toEqual(["asset.png"]);
  });

  it("data.assetId 缺席时用节点层 node.assetId（第二段）", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", assetId: "asset-2", data: {} },
    });
    const lookup = lookupFrom({ "asset-2": { path: "asset2.png", type: "image" } });
    expect(resolveReferenceImages(["up"], undefined, lookup, nodes)).toEqual(["asset2.png"]);
  });

  it("data.assetId 优先于节点层 node.assetId（三元顺序）", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", assetId: "asset-node", data: { assetId: "asset-data" } },
    });
    const lookup = lookupFrom({
      "asset-data": { path: "from-data.png", type: "image" },
      "asset-node": { path: "from-node.png", type: "image" },
    });
    expect(resolveReferenceImages(["up"], undefined, lookup, nodes)).toEqual([
      "from-data.png",
    ]);
  });

  it("节点查不到时按 sourceId 查资产表（getAssetMetaByNodeIdFromStore）", () => {
    const lookup = lookupFrom({ "node-1": { path: "by-node-id.png", type: "image" } });
    expect(resolveReferenceImages(["node-1"], undefined, lookup, nodeLookup({}))).toEqual([
      "by-node-id.png",
    ]);
  });

  it("资产行 type 不是 image 时不用它的 path（的类型闸）", () => {
    const lookup = lookupFrom({ "node-1": { path: "videos/a.mp4", type: "video" } });
    expect(resolveReferenceImages(["node-1"], undefined, lookup, nodeLookup({}))).toEqual([]);
  });

  it("getNodeById 缺省时只走资产表（`if (getNodeById)` 守卫）", () => {
    const lookup = lookupFrom({ "node-1": { path: "by-node-id.png", type: "image" } });
    expect(resolveReferenceImages(["node-1"], undefined, lookup, undefined)).toEqual([
      "by-node-id.png",
    ]);
  });

  it("资产表缺省（索引未就绪）时只走节点路径", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { path: "images/a.png" } },
    });
    expect(resolveReferenceImages(["up"], undefined, undefined, nodes)).toEqual([
      "images/a.png",
    ]);
  });
});

describe("referenceImageIds 追加与位置对齐", () => {
  it("无空洞：持久化的参考 id 追加在入边路径之后，且与入边路径去重", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { path: "images/a.png" } },
    });
    const lookup = lookupFrom({
      "ref-a": { path: "images/a.png", type: "image" },
      "ref-b": { path: "images/b.png", type: "image" },
    });
    expect(
      resolveReferenceImages(["up"], ["ref-a", "ref-b"], lookup, nodes),
    ).toEqual(["images/a.png", "images/b.png"]);
  });

  it("判据 6：referenceImageIds 中间有空洞 ⇒ 走位置对齐分支，返回带空串占位的数组", () => {
    const lookup = lookupFrom({
      "ref-a": { path: "images/a.png", type: "image" },
      "ref-b": { path: "images/b.png", type: "image" },
    });
    // 空洞在第 1 位（空串）；它后面还有 ref-b ⇒ hasInteriorGap = true。
    expect(
      resolveReferenceImages([], ["ref-a", "", "ref-b"], lookup, nodeLookup({})),
    ).toEqual(["images/a.png", "", "images/b.png"]);
  });

  it("位置对齐：入边路径与持久化路径逐项一致时也返回位置数组（含占位）", () => {
    const nodes = nodeLookup({
      n1: { id: "n1", type: "image", data: { path: "images/a.png" } },
      n2: { id: "n2", type: "image", data: { path: "images/b.png" } },
    });
    const lookup = lookupFrom({
      "ref-a": { path: "images/a.png", type: "image" },
      "ref-b": { path: "images/b.png", type: "image" },
    });
    expect(
      resolveReferenceImages(["n1", "n2"], ["ref-a", "", "ref-b"], lookup, nodes),
    ).toEqual(["images/a.png", "", "images/b.png"]);
  });

  it("位置对齐分支的两个前提不成立时：有入边路径 ⇒ 返回入边路径", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { path: "images/incoming.png" } },
    });
    const lookup = lookupFrom({
      "ref-a": { path: "images/a.png", type: "image" },
      // 空洞后的 ref-b 解析不出来 ⇒ everyPersistedIdResolved = false。
    });
    expect(
      resolveReferenceImages(["up"], ["ref-a", "", "ref-b"], lookup, nodes),
    ).toEqual(["images/incoming.png"]);
  });

  it("位置对齐条件不成立且没有入边路径 ⇒ 退回已解析路径（不返回占位空串）", () => {
    const lookup = lookupFrom({
      "ref-a": { path: "images/a.png", type: "image" },
    });
    expect(
      resolveReferenceImages([], ["ref-a", "", "missing-ref"], lookup, nodeLookup({})),
    ).toEqual(["images/a.png"]);
  });

  it("末尾空洞不算中间空洞（slice(index+1).some(Boolean)）", () => {
    const lookup = lookupFrom({
      "ref-a": { path: "images/a.png", type: "image" },
    });
    expect(
      resolveReferenceImages([], ["ref-a", "", ""], lookup, nodeLookup({})),
    ).toEqual(["images/a.png"]);
  });

  it("referenceImageIds 非数组（外部数据形状不对）按缺席处理（我方防御，登记为偏离）", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "image", data: { path: "images/a.png" } },
    });
    const malformed = "not-an-array" as unknown as readonly string[];
    expect(resolveReferenceImages(["up"], malformed, lookupFrom({}), nodes)).toEqual([
      "images/a.png",
    ]);
  });
});

// 期望值来源：`resolveReferenceVideos`（逐字见 `cardReferences.ts`
// 头注）。与图片版的两处**故意不同**都逐字保留：
// ① 入边只查资产表（没有 `getNodeById` 那一跳，函数签名就是三参）；
// ② persisted 循环**不查 type**——混进图片 id 也照收。
describe("resolveReferenceVideos：上游视频路径（逐字）", () => {
  it("判据 1：源节点 id 经资产表命中 video 行 ⇒ 收该路径", () => {
    // 调用方（`MediaNode`）的 lookup 是**节点 id 感知**的：节点 id 会先换算成 assetId
    //（`buildNodeIdMetaAliases`），所以这里的替身直接按
    //"节点 id 键"建表，等价于别名表已建好。
    const lookup = lookupFrom({ "src-video": { path: "media/up.mp4", type: "video" } });
    expect(resolveReferenceVideos(["src-video"], undefined, lookup)).toEqual([
      "media/up.mp4",
    ]);
  });

  it("判据 2：入边资产行 type 不是 video ⇒ 跳过（image／type 缺席都不收）", () => {
    const lookup = lookupFrom({
      "src-image": { path: "media/a.png", type: "image" },
      "src-unknown": { path: "media/b.bin" },
    });
    expect(
      resolveReferenceVideos(["src-image", "src-unknown"], undefined, lookup),
    ).toEqual([]);
  });

  it("判据 3：persisted refIds 追加且**不查 type**——混进图片 id 也照收（逐字）", () => {
    // ★ 这是既定行为，不是漏写：persisted 那一支只判 `path` 真值，没有 `type === "video"`。
    //   要改它属于产品口径变更（判据见模块头注）。
    const lookup = lookupFrom({
      "ref-video": { path: "media/ref.mp4", type: "video" },
      "ref-image": { path: "media/ref.png", type: "image" },
    });
    expect(
      resolveReferenceVideos([], ["ref-video", "ref-image"], lookup),
    ).toEqual(["media/ref.mp4", "media/ref.png"]);
  });

  it("判据 4：同一路径来自两个源或 persisted ⇒ 只出现一次", () => {
    const lookup = lookupFrom({
      s1: { path: "media/same.mp4", type: "video" },
      s2: { path: "media/same.mp4", type: "video" },
      "ref-1": { path: "media/same.mp4", type: "video" },
    });
    expect(
      resolveReferenceVideos(["s1", "s2"], ["ref-1"], lookup),
    ).toEqual(["media/same.mp4"]);
  });

  it("判据 5：无上游、无 persisted ⇒ []", () => {
    expect(resolveReferenceVideos([], undefined, lookupFrom({}))).toEqual([]);
  });

  it("判据 6：lookup 缺省（资产索引未就绪）⇒ []", () => {
    expect(resolveReferenceVideos(["s1"], ["ref-1"], undefined)).toEqual([]);
  });

  it("判据 7：refIds 非数组 ⇒ 按缺席；入边照常收", () => {
    const lookup = lookupFrom({ s1: { path: "media/up.mp4", type: "video" } });
    const malformed = "not-an-array" as unknown as readonly string[];
    expect(resolveReferenceVideos(["s1"], malformed, lookup)).toEqual([
      "media/up.mp4",
    ]);
  });

  it("防御：path 不是非空字符串 ⇒ 跳过（空串／数字／缺键）", () => {
    const lookup = lookupFrom({
      empty: { path: "", type: "video" },
      numeric: { path: 5, type: "video" },
      missing: { type: "video" },
    });
    expect(
      resolveReferenceVideos(["empty", "numeric", "missing"], undefined, lookup),
    ).toEqual([]);
  });

  it("防御：persisted 里的空/falsy id 跳过（`if (!refId) continue`）", () => {
    const lookup = lookupFrom({ "ref-v": { path: "media/ref.mp4", type: "video" } });
    expect(
      resolveReferenceVideos(
        [],
        ["", null, undefined, "ref-v"],
        lookup,
      ),
    ).toEqual(["media/ref.mp4"]);
  });
});

// 期望值来源：`resolveReferenceAudios`（逐字见
// `cardReferences.ts` 头注）。与视频版同构，两处**故意不同**照旧保留：
// ① 入边只查资产表（函数签名三参，没有 `getNodeById` 那一跳）；
// ② persisted 循环**不查 type**（内第二段）——混进图片 id 也照收。
describe("resolveReferenceAudios：上游音频路径（逐字）", () => {
  it("判据 1：源节点 id 经资产表命中 audio 行 ⇒ 收该路径", () => {
    // 调用方的 lookup 是**节点 id 感知**的（`buildNodeIdMetaAliases`，
    //）——这里的替身直接按"节点 id 键"建表，等价于别名表已建好。
    const lookup = lookupFrom({ "src-audio": { path: "media/up.mp3", type: "audio" } });
    expect(resolveReferenceAudios(["src-audio"], undefined, lookup)).toEqual([
      "media/up.mp3",
    ]);
  });

  it("判据 2：入边资产行 type 不是 audio ⇒ 跳过（image／video／type 缺席都不收）", () => {
    const lookup = lookupFrom({
      "src-image": { path: "media/a.png", type: "image" },
      "src-video": { path: "media/b.mp4", type: "video" },
      "src-unknown": { path: "media/c.bin" },
    });
    expect(
      resolveReferenceAudios(
        ["src-image", "src-video", "src-unknown"],
        undefined,
        lookup,
      ),
    ).toEqual([]);
  });

  it("判据 3：persisted refIds 追加且**不查 type**——混进图片 id 也照收（第二段逐字）", () => {
    // ★ 这是既定行为，不是漏写：persisted 那一支只判 `path` 真值，没有 `type === "audio"`。
    //   要改它属于产品口径变更（判据见模块头注）。
    const lookup = lookupFrom({
      "ref-audio": { path: "media/ref.mp3", type: "audio" },
      "ref-image": { path: "media/ref.png", type: "image" },
    });
    expect(
      resolveReferenceAudios([], ["ref-audio", "ref-image"], lookup),
    ).toEqual(["media/ref.mp3", "media/ref.png"]);
  });

  it("判据 4：同一路径来自两个源或 persisted ⇒ 只出现一次", () => {
    const lookup = lookupFrom({
      s1: { path: "media/same.mp3", type: "audio" },
      s2: { path: "media/same.mp3", type: "audio" },
      "ref-1": { path: "media/same.mp3", type: "audio" },
    });
    expect(
      resolveReferenceAudios(["s1", "s2"], ["ref-1"], lookup),
    ).toEqual(["media/same.mp3"]);
  });

  it("判据 5：无上游、无 persisted ⇒ []", () => {
    expect(resolveReferenceAudios([], undefined, lookupFrom({}))).toEqual([]);
  });

  it("判据 6：lookup 缺省（资产索引未就绪）⇒ []", () => {
    expect(resolveReferenceAudios(["s1"], ["ref-1"], undefined)).toEqual([]);
  });

  it("判据 7：refIds 非数组 ⇒ 按缺席；入边照常收", () => {
    const lookup = lookupFrom({ s1: { path: "media/up.mp3", type: "audio" } });
    const malformed = "not-an-array" as unknown as readonly string[];
    expect(resolveReferenceAudios(["s1"], malformed, lookup)).toEqual([
      "media/up.mp3",
    ]);
  });

  it("防御：path 不是非空字符串 ⇒ 跳过（空串／数字／缺键）", () => {
    const lookup = lookupFrom({
      empty: { path: "", type: "audio" },
      numeric: { path: 5, type: "audio" },
      missing: { type: "audio" },
    });
    expect(
      resolveReferenceAudios(["empty", "numeric", "missing"], undefined, lookup),
    ).toEqual([]);
  });

  it("防御：persisted 里的空/falsy id 跳过（`if (!refId) continue`）", () => {
    const lookup = lookupFrom({ "ref-a": { path: "media/ref.mp3", type: "audio" } });
    expect(
      resolveReferenceAudios(
        [],
        ["", null, undefined, "ref-a"],
        lookup,
      ),
    ).toEqual(["media/ref.mp3"]);
  });
});

// 期望值来源：`resolveReferenceTexts`（逐字见
// `cardReferences.ts` 头注）。三处行为沿用同一口径：
// ① 入边先查资产表，命中 text 就 `continue`（不再读节点 data.path）；
// ② 未命中资产表才读文本节点的 `data.path`；
// ③ persisted 追加在入边之后，且只收 `type === "text"`。
describe("resolveReferenceTexts：上游文本路径（逐字）", () => {
  it("判据 1：源节点 id 经资产表命中 text 行 ⇒ 收该路径", () => {
    const lookup = lookupFrom({ "src-text": { path: "notes/a.md", type: "text" } });
    expect(resolveReferenceTexts(["src-text"], undefined, lookup)).toEqual([
      "notes/a.md",
    ]);
  });

  it("判据 2：资产表未命中 ⇒ 回落读文本节点的 data.path", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "text", data: { path: "notes/up.md" } },
    });
    expect(
      resolveReferenceTexts(["up"], undefined, lookupFrom({}), nodes),
    ).toEqual(["notes/up.md"]);
  });

  it("判据 3：资产表命中 text 行时**不再读**节点 data.path（continue）", () => {
    const lookup = lookupFrom({ up: { path: "notes/asset.md", type: "text" } });
    const nodes = nodeLookup({
      up: { id: "up", type: "text", data: { path: "notes/node.md" } },
    });
    expect(resolveReferenceTexts(["up"], undefined, lookup, nodes)).toEqual([
      "notes/asset.md",
    ]);
  });

  it("判据 4：非 text 的资产行不命中；节点不是 text 也不收", () => {
    const lookup = lookupFrom({
      "src-image": { path: "media/a.png", type: "image" },
      "src-file": { path: "files/a.bin", type: "file" },
    });
    const nodes = nodeLookup({
      "src-image": { id: "src-image", type: "image", data: { path: "media/a.png" } },
      "src-file": { id: "src-file", type: "file", data: { path: "files/a.bin" } },
    });
    expect(
      resolveReferenceTexts(
        ["src-image", "src-file"],
        undefined,
        lookup,
        nodes,
      ),
    ).toEqual([]);
  });

  it("判据 5：persisted refIds 追加在入边之后，且只收 text", () => {
    const lookup = lookupFrom({
      "ref-text": { path: "notes/ref.md", type: "text" },
      "ref-image": { path: "media/ref.png", type: "image" },
    });
    expect(
      resolveReferenceTexts([], ["ref-text", "ref-image"], lookup),
    ).toEqual(["notes/ref.md"]);
  });

  it("判据 6：同一路径来自入边与 persisted ⇒ 只出现一次", () => {
    const lookup = lookupFrom({
      up: { path: "notes/same.md", type: "text" },
      "ref-1": { path: "notes/same.md", type: "text" },
    });
    expect(resolveReferenceTexts(["up"], ["ref-1"], lookup)).toEqual([
      "notes/same.md",
    ]);
  });

  it("判据 7：无上游、无 persisted ⇒ []", () => {
    expect(resolveReferenceTexts([], undefined, lookupFrom({}))).toEqual([]);
  });

  it("判据 8：lookup 与 getNodeById 都缺省 ⇒ []（资产索引未就绪）", () => {
    expect(resolveReferenceTexts(["s1"], ["ref-1"], undefined)).toEqual([]);
  });

  it("防御：refIds 非数组 ⇒ 按缺席；节点 data 缺席不抛", () => {
    const nodes = nodeLookup({
      up: { id: "up", type: "text", data: undefined },
    });
    const malformed = "not-an-array" as unknown as readonly string[];
    expect(
      resolveReferenceTexts(["up"], malformed, lookupFrom({}), nodes),
    ).toEqual([]);
  });

  it("防御：path 不是非空字符串 ⇒ 跳过（空串／数字／缺键）", () => {
    const lookup = lookupFrom({
      empty: { path: "", type: "text" },
      numeric: { path: 5, type: "text" },
      missing: { type: "text" },
    });
    expect(
      resolveReferenceTexts(
        ["empty", "numeric", "missing"],
        undefined,
        lookup,
      ),
    ).toEqual([]);
  });
});
