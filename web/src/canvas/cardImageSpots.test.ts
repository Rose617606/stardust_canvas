/** 图片落点（manifest `params.image_paths.spots` 的卡面对应表）—— 判据单元测。
 *
 * 期望值来源（纪律 #2：只来自实读，不从实现反推）：
 *
 * | 期望 | 出处 |
 * |---|---|
 * | `h3_t2v` 声明两个落点、下标 0/1 | `comfyui-workflows/h3_t2v.manifest.json` 的 `params.image_paths.spots` |
 * | 落点＝`load_first_frame.image` / `load_last_frame.image` | 同一份货单逐字 |
 * | 位置语义＝0 基、`image_paths[0]` 首帧 / `[1]` 尾帧 | `src/engines/workflow_library.py` 的 `SPEC_KEY_INDEX` 注释与 `_select_indexed_item` |
 * | 多出来的图没有落点 ⇒ 响亮失败 | 同文件的 `_reject_extra_indexed_items` |
 * | 空键不发 | `web/src/generation/cardGeneration.ts` 的「为空整键缺席」 |
 */

import { describe, expect, it } from "vitest";
// 盘上的真货单：`resolveJsonModule` 在编译期读进来（同 `cardParams.test.ts` 的先例）。
import manifestJson from "../../../comfyui-workflows/h3_t2v.manifest.json";
import r2vManifestJson from "../../../comfyui-workflows/h3_r2v.manifest.json";
import {
  CARD_IMAGE_SPOT_MEDIA_TYPES,
  CARD_IMAGE_SPOT_SPECS,
  IMAGE_PATHS_PARAM_KEY,
  mergeImageSpotPaths,
  resolveCardImageSpots,
  withImageSpotValue,
} from "./cardImageSpots";

interface WorkflowManifest {
  params: Record<string, { spots?: Array<{ node: string; input: string; index?: number }> }>;
}

function videoCard(modelId: string, data: Record<string, unknown> = {}) {
  return {
    id: "n1",
    type: "video",
    data: { model_id: modelId, prompt: "镜头推进", ...data },
  };
}

describe("货单与前端表对齐（h3_t2v 的 image_paths.spots）", () => {
  const manifest = manifestJson as unknown as WorkflowManifest;
  const declared = manifest.params[IMAGE_PATHS_PARAM_KEY]?.spots ?? [];

  it("表里的落点逐格等于货单声明（node / input / index）", () => {
    const spec = CARD_IMAGE_SPOT_SPECS.h3_t2v;
    expect(spec).toBeDefined();
    expect(spec.paramKey).toBe(IMAGE_PATHS_PARAM_KEY);
    expect(
      spec.spots.map((spot) => ({
        node: spot.node,
        input: spot.input,
        index: spot.index,
      })),
    ).toEqual(declared.map((spot) => ({ node: spot.node, input: spot.input, index: spot.index })));
  });

  it("位置严格是 0＝首帧、1＝尾帧（执行器按下标取图）", () => {
    const spec = CARD_IMAGE_SPOT_SPECS.h3_t2v;
    expect(spec.spots[0]).toMatchObject({
      node: "load_first_frame",
      input: "image",
      index: 0,
      label: "首帧",
    });
    expect(spec.spots[1]).toMatchObject({
      node: "load_last_frame",
      input: "image",
      index: 1,
      label: "尾帧",
    });
  });

  it("卡类型闸与参数表同键：h3_t2v 只挂在 video 卡上", () => {
    expect(CARD_IMAGE_SPOT_MEDIA_TYPES.h3_t2v).toBe("video");
    expect(Object.keys(CARD_IMAGE_SPOT_MEDIA_TYPES).sort()).toEqual(
      Object.keys(CARD_IMAGE_SPOT_SPECS).sort(),
    );
  });
});

describe("货单与前端表对齐（h3_r2v 的 image_paths.spots，2026-10-30 接线批）", () => {
  const manifest = r2vManifestJson as unknown as WorkflowManifest;
  const declared = manifest.params[IMAGE_PATHS_PARAM_KEY]?.spots ?? [];

  it("三格参考图逐格等于货单声明（node / input / index）", () => {
    const spec = CARD_IMAGE_SPOT_SPECS.h3_r2v;
    expect(spec).toBeDefined();
    expect(declared).toHaveLength(3);
    expect(
      spec.spots.map((spot) => ({ node: spot.node, input: spot.input, index: spot.index })),
    ).toEqual(declared.map((spot) => ({ node: spot.node, input: spot.input, index: spot.index })));
  });

  it("标签是参考图 1/2/3（不是首尾帧——货单里没有首尾帧语义）", () => {
    expect(CARD_IMAGE_SPOT_SPECS.h3_r2v.spots.map((spot) => spot.label)).toEqual([
      "参考图 1",
      "参考图 2",
      "参考图 3",
    ]);
  });

  it("卡类型闸：h3_r2v 只挂在 video 卡上", () => {
    expect(CARD_IMAGE_SPOT_MEDIA_TYPES.h3_r2v).toBe("video");
  });

  it("视频卡切到 h3_r2v ⇒ 三格参考图；切回 h3_t2v ⇒ 两格首尾帧（同一判据，不另存模式）", () => {
    const r2v = resolveCardImageSpots(videoCard("h3_r2v"));
    expect(r2v.state).toBe("ready");
    if (r2v.state === "ready") {
      expect(r2v.spots.map((spot) => spot.label)).toEqual(["参考图 1", "参考图 2", "参考图 3"]);
      expect(r2v.values).toEqual(["", "", ""]);
    }
    const t2v = resolveCardImageSpots(videoCard("h3_t2v"));
    expect(t2v.state).toBe("ready");
    if (t2v.state === "ready") {
      expect(t2v.spots.map((spot) => spot.label)).toEqual(["首帧", "尾帧"]);
      expect(t2v.values).toEqual(["", ""]);
    }
    // 图片卡上贴 h3_r2v：发不出去的组合，一格都不画。
    expect(
      resolveCardImageSpots({ id: "n1", type: "image", data: { model_id: "h3_r2v" } }),
    ).toEqual({ state: "not-a-spot-card" });
  });

  it("三格按 0/1/2 进 image_paths；中间留洞被挡住（执行器按位置取图）", () => {
    const spots = CARD_IMAGE_SPOT_SPECS.h3_r2v.spots;
    expect(
      mergeImageSpotPaths(spots, ["ref1.png", "ref2.png", "ref3.png"], []),
    ).toEqual({ ok: true, imagePaths: ["ref1.png", "ref2.png", "ref3.png"] });
    const gap = mergeImageSpotPaths(spots, ["", "ref2.png", ""], []);
    expect(gap.ok).toBe(false);
    if (!gap.ok) {
      expect(gap.reason).toContain("参考图 1");
    }
  });
});

describe("resolveCardImageSpots：哪张卡画这两个落点", () => {
  it("h3_t2v 的视频任务卡 ⇒ ready，两个落点、默认都空", () => {
    expect(resolveCardImageSpots(videoCard("h3_t2v"))).toMatchObject({
      state: "ready",
      paramKey: IMAGE_PATHS_PARAM_KEY,
      values: ["", ""],
    });
  });

  it("读节点上已存的位置数组（0 首帧 / 1 尾帧）", () => {
    const resolved = resolveCardImageSpots(
      videoCard("h3_t2v", { image_paths: ["images/first.png", "images/last.png"] }),
    );
    expect(resolved).toMatchObject({
      state: "ready",
      values: ["images/first.png", "images/last.png"],
    });
  });

  it("坏数据不猜：非数组 ⇒ 两格都空；非字符串项 ⇒ 该格空", () => {
    expect(resolveCardImageSpots(videoCard("h3_t2v", { image_paths: "images/x.png" }))).toMatchObject(
      { state: "ready", values: ["", ""] },
    );
    expect(
      resolveCardImageSpots(videoCard("h3_t2v", { image_paths: [42, "images/last.png"] })),
    ).toMatchObject({ state: "ready", values: ["", "images/last.png"] });
  });

  it("不是 h3_t2v、或卡类型对不上 ⇒ 不画（不猜）", () => {
    expect(resolveCardImageSpots(videoCard("h3_lipsync"))).toEqual({
      state: "not-a-spot-card",
    });
    expect(
      resolveCardImageSpots({ id: "n1", type: "image", data: { model_id: "h3_t2v" } }),
    ).toEqual({ state: "not-a-spot-card" });
    expect(resolveCardImageSpots({ id: "n1", type: "video", data: {} })).toEqual({
      state: "not-a-spot-card",
    });
  });
});

describe("withImageSpotValue：按 index 写位置数组", () => {
  it("第 0 格写首帧", () => {
    expect(withImageSpotValue(undefined, 0, "images/first.png")).toEqual(["images/first.png"]);
  });

  it("第 1 格写尾帧时补空位（0 基，不把尾帧挤到首个位置）", () => {
    expect(withImageSpotValue(undefined, 1, "images/last.png")).toEqual([
      "",
      "images/last.png",
    ]);
  });

  it("不清掉别的格；空串＝清这一格", () => {
    expect(withImageSpotValue(["a.png", "b.png"], 0, "")).toEqual(["", "b.png"]);
  });
});

describe("mergeImageSpotPaths：落点顺序、空值、与上游入边的合并", () => {
  const spots = CARD_IMAGE_SPOT_SPECS.h3_t2v.spots;

  it("首帧、尾帧都在 ⇒ 按下标顺序进 image_paths", () => {
    expect(
      mergeImageSpotPaths(spots, ["images/first.png", "images/last.png"], []),
    ).toEqual({ ok: true, imagePaths: ["images/first.png", "images/last.png"] });
  });

  it("只有首帧 ⇒ 只发一项（尾帧落点缺席，后端会摘掉静态连线）", () => {
    expect(mergeImageSpotPaths(spots, ["images/first.png", ""], [])).toEqual({
      ok: true,
      imagePaths: ["images/first.png"],
    });
  });

  it("只有尾帧 ⇒ 明确挡住（前面空着时位置会错，不静默提交）", () => {
    const merged = mergeImageSpotPaths(spots, ["", "images/last.png"], []);
    expect(merged.ok).toBe(false);
    if (!merged.ok) {
      expect(merged.reason).toContain("首帧");
      expect(merged.reason).toContain("位置");
    }
  });

  it("两格都空 ⇒ 空表（调用方据此整键不发）", () => {
    expect(mergeImageSpotPaths(spots, ["", ""], [])).toEqual({ ok: true, imagePaths: [] });
  });

  it("上游入边按空位顺序补：首帧直接给了，第一张上游图落尾帧", () => {
    expect(mergeImageSpotPaths(spots, ["images/first.png", ""], ["images/up.png"])).toEqual({
      ok: true,
      imagePaths: ["images/first.png", "images/up.png"],
    });
  });

  it("两格都空时，上游两张图按边顺序落首帧/尾帧", () => {
    expect(mergeImageSpotPaths(spots, ["", ""], ["images/a.png", "images/b.png"])).toEqual({
      ok: true,
      imagePaths: ["images/a.png", "images/b.png"],
    });
  });

  it("上游多出来的图没有落点 ⇒ 挡住并点名（执行器对全下标货单会响亮失败）", () => {
    const merged = mergeImageSpotPaths(spots, ["", ""], [
      "images/a.png",
      "images/b.png",
      "images/c.png",
    ]);
    expect(merged.ok).toBe(false);
    if (!merged.ok) {
      expect(merged.reason).toContain("没有去处");
      expect(merged.reason).toContain("2");
    }
  });

  it("同一个路径不重复占两个位置（首帧已直给时，上游同图不顶到尾帧）", () => {
    expect(
      mergeImageSpotPaths(spots, ["images/same.png", ""], ["images/same.png"]),
    ).toEqual({ ok: true, imagePaths: ["images/same.png"] });
  });

  it("空白项不算图（前后空格不生成一个空落点）", () => {
    expect(mergeImageSpotPaths(spots, ["   ", ""], ["images/up.png"])).toEqual({
      ok: true,
      imagePaths: ["images/up.png"],
    });
  });

  it("落点表是数据驱动的：任意 spots 都按 index 排，不认具体工作流 id", () => {
    const synthetic = [
      { node: "load_c", input: "image", index: 2, label: "第三格" },
      { node: "load_a", input: "image", index: 0, label: "第一格" },
      { node: "load_b", input: "image", index: 1, label: "第二格" },
    ];
    expect(
      mergeImageSpotPaths(synthetic, ["images/a.png", "images/b.png", "images/c.png"], []),
    ).toEqual({
      ok: true,
      imagePaths: ["images/a.png", "images/b.png", "images/c.png"],
    });
  });
});
