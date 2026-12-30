/** cardReferences 四条冻结契约的独立直测（不依赖「新旧一样」，防新旧同时错）。
 *
 * ① 边序优先：入边路径按 `edges` 顺序出现；
 * ② 按路径去重：同一路径无论来自几条边/持久化 id，只出现一次；
 * ③ 各媒体持久化 id 的 type 口径：图/文本查类型，视频/音频不查；
 * ④ 图片位置对齐覆盖规则：满足条件时位置数组接管（含空串占位），否则退回入边或普通结果。
 */

import { describe, expect, it } from "vitest";
import {
  resolveReferenceAudios,
  resolveReferenceImages,
  resolveReferenceTexts,
  resolveReferenceVideos,
  type CardReferenceAssetMeta,
  type CardReferenceNode,
} from "./cardReferences";

function lookup(entries: Record<string, CardReferenceAssetMeta>) {
  return (key: string) => entries[key];
}

function nodes(entries: Record<string, CardReferenceNode>) {
  return (nodeId: string) => entries[nodeId];
}

describe("契约① 边序优先", () => {
  it("图片：输出顺序＝入边顺序（不是路径字典序）", () => {
    const imageNodes = nodes({
      z: { id: "z", type: "image", data: { path: "images/z.png" } },
      a: { id: "a", type: "image", data: { path: "images/a.png" } },
    });
    expect(
      resolveReferenceImages(["z", "a"], undefined, lookup({}), imageNodes),
    ).toEqual(["images/z.png", "images/a.png"]);
  });

  it("视频：输出顺序＝入边顺序", () => {
    const assets = lookup({
      "v-z": { path: "media/z.mp4", type: "video" },
      "v-a": { path: "media/a.mp4", type: "video" },
    });
    expect(resolveReferenceVideos(["v-z", "v-a"], undefined, assets)).toEqual([
      "media/z.mp4",
      "media/a.mp4",
    ]);
  });
});

describe("契约② 按路径去重", () => {
  it("同一路径来自两条入边与一条持久化 id ⇒ 只出现一次", () => {
    const assets = lookup({
      same: { path: "media/same.mp4", type: "video" },
      "ref-same": { path: "media/same.mp4", type: "video" },
    });
    expect(
      resolveReferenceVideos(["same", "same"], ["ref-same"], assets),
    ).toEqual(["media/same.mp4"]);
  });

  it("图片：不同来源解析到同一路径 ⇒ 只出现一次", () => {
    const imageNodes = nodes({
      one: { id: "one", type: "image", data: { path: "images/same.png" } },
      two: { id: "two", type: "image", data: { path: "images/same.png" } },
    });
    expect(
      resolveReferenceImages(["one", "two"], undefined, lookup({}), imageNodes),
    ).toEqual(["images/same.png"]);
  });
});

describe("契约③ 各媒体持久化 id 的 type 口径", () => {
  it("图片：持久化 id 指向视频资产 ⇒ 不收", () => {
    const assets = lookup({ "ref-video": { path: "media/x.mp4", type: "video" } });
    expect(
      resolveReferenceImages([], ["ref-video"], assets, nodes({})),
    ).toEqual([]);
  });

  it("视频：持久化 id 指向图片资产 ⇒ 照收（持久化支不查 type）", () => {
    const assets = lookup({ "ref-image": { path: "media/x.png", type: "image" } });
    expect(resolveReferenceVideos([], ["ref-image"], assets)).toEqual(["media/x.png"]);
  });

  it("音频：持久化 id 指向图片资产 ⇒ 照收（持久化支不查 type）", () => {
    const assets = lookup({ "ref-image": { path: "media/x.png", type: "image" } });
    expect(resolveReferenceAudios([], ["ref-image"], assets)).toEqual(["media/x.png"]);
  });

  it("文本：持久化 id 指向图片资产 ⇒ 不收；且资产命中优先于节点路径", () => {
    const assets = lookup({
      "ref-image": { path: "media/x.png", type: "image" },
      "text-node": { path: "notes/asset.md", type: "text" },
    });
    const textNodes = nodes({
      "text-node": { id: "text-node", type: "text", data: { path: "notes/node.md" } },
    });
    expect(resolveReferenceTexts([], ["ref-image"], assets, textNodes)).toEqual([]);
    expect(resolveReferenceTexts(["text-node"], undefined, assets, textNodes)).toEqual([
      "notes/asset.md",
    ]);
  });
});

describe("契约④ 图片位置对齐覆盖规则", () => {
  it("全解析且与入边路径一致 ⇒ 位置数组接管（含空串占位）", () => {
    const imageNodes = nodes({
      n1: { id: "n1", type: "image", data: { path: "images/a.png" } },
      n2: { id: "n2", type: "image", data: { path: "images/b.png" } },
    });
    const assets = lookup({
      "ref-a": { path: "images/a.png", type: "image" },
      "ref-b": { path: "images/b.png", type: "image" },
    });
    expect(
      resolveReferenceImages(["n1", "n2"], ["ref-a", "", "ref-b"], assets, imageNodes),
    ).toEqual(["images/a.png", "", "images/b.png"]);
  });

  it("有空洞但未全解析、且存在入边路径 ⇒ 退回入边路径（不含占位）", () => {
    const imageNodes = nodes({
      up: { id: "up", type: "image", data: { path: "images/in.png" } },
    });
    const assets = lookup({ "ref-a": { path: "images/a.png", type: "image" } });
    expect(
      resolveReferenceImages(["up"], ["ref-a", "", "missing"], assets, imageNodes),
    ).toEqual(["images/in.png"]);
  });

  it("有空洞、未全解析、无入边 ⇒ 退回已解析的普通结果（不造占位）", () => {
    const assets = lookup({ "ref-a": { path: "images/a.png", type: "image" } });
    expect(
      resolveReferenceImages([], ["ref-a", "", "missing"], assets, nodes({})),
    ).toEqual(["images/a.png"]);
  });

  it("末尾空洞不算中间空洞 ⇒ 不触发位置对齐", () => {
    const assets = lookup({ "ref-a": { path: "images/a.png", type: "image" } });
    expect(
      resolveReferenceImages([], ["ref-a", "", ""], assets, nodes({})),
    ).toEqual(["images/a.png"]);
  });
});
