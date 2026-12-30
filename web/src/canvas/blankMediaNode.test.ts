/** 空白媒体卡 —— P-359（根 P-271）的建节点模型单测。
 *
 * 判据只有三条（对应 e1 的「不选文件也能建节点」）：
 * - 三支（image／video／audio）都能造出**合法画布节点**：type／positions／size／isEmpty／data.name；
 * - 落点取整（后端 `_is_js_integer` 只收整数；与 `handleCreateTextNode` 同一条 Why）；
 * - 非法入参**响亮拒绝**，不造一张半截卡（防御性编程：外部坐标可能是 NaN）。
 */

import { describe, expect, it } from "vitest";

import {
  BLANK_MEDIA_NODE_NAME,
  createBlankMediaNode,
  createBlankMediaNodeId,
} from "./blankMediaNode";
import { NODE_DEFAULT_SIZE_BY_TYPE } from "./constants";

describe("createBlankMediaNode", () => {
  it("图片：合法画布节点（type=image、workflow 坐标、isEmpty、名字、默认尺寸）", () => {
    const node = createBlankMediaNode({
      kind: "image",
      position: { x: 120.4, y: 80.6 },
      mode: "workflow",
      newNodeId: () => "blank-1",
    });

    expect(node.id).toBe("blank-1");
    expect(node.type).toBe("image");
    expect(node.positions).toEqual({ workflow: { x: 120, y: 81 } });
    expect(node.position).toEqual({ x: 120, y: 81 });
    expect(node.size).toEqual(NODE_DEFAULT_SIZE_BY_TYPE.image);
    // 与 `toFlowNode` 同口径：显式宽高也要给（包装盒按它排，不按内容自量）。
    expect(node.width).toBe(NODE_DEFAULT_SIZE_BY_TYPE.image.width);
    expect(node.height).toBe(NODE_DEFAULT_SIZE_BY_TYPE.image.height);
    expect(node.isEmpty).toBe(true);
    expect(node.data).toEqual({ name: BLANK_MEDIA_NODE_NAME.image });
    // 空白卡**没有**资产身份：一有 assetId 就不是"空卡"了（冷启动迁移也按这条豁免）。
    expect(node).not.toHaveProperty("assetId");
  });

  it("视频 / 音频：类型与默认尺寸各按自己的档（三支一致地能建）", () => {
    const video = createBlankMediaNode({
      kind: "video",
      position: { x: 10, y: 20 },
      mode: "freeform",
      newNodeId: () => "blank-v",
    });
    const audio = createBlankMediaNode({
      kind: "audio",
      position: { x: 10, y: 20 },
      mode: "freeform",
      newNodeId: () => "blank-a",
    });

    expect(video.type).toBe("video");
    // video 没有专属档 ⇒ 落兜底档（image 那一档，`NODE_DEFAULT_SIZE_BY_TYPE` 的注释）。
    expect(video.size).toEqual(NODE_DEFAULT_SIZE_BY_TYPE.image);
    expect(video.positions).toEqual({ freeform: { x: 10, y: 20 } });

    expect(audio.type).toBe("audio");
    expect(audio.size).toEqual(NODE_DEFAULT_SIZE_BY_TYPE.audio);
  });

  it("边界：负坐标同样取整（不是截断）", () => {
    const node = createBlankMediaNode({
      kind: "image",
      position: { x: -12.6, y: -0.4 },
      mode: "workflow",
      newNodeId: () => "blank-2",
    });
    expect(node.positions.workflow).toEqual({ x: -13, y: 0 });
  });

  it("异常：坐标不是有限数 ⇒ 抛错，不造卡（NaN 进画布就是一张点不着的卡）", () => {
    expect(() =>
      createBlankMediaNode({
        kind: "image",
        position: { x: Number.NaN, y: 0 },
        mode: "workflow",
        newNodeId: () => "blank-3",
      }),
    ).toThrow(/position/);
    expect(() =>
      createBlankMediaNode({
        kind: "image",
        position: { x: 0, y: Number.POSITIVE_INFINITY },
        mode: "workflow",
        newNodeId: () => "blank-3",
      }),
    ).toThrow(/position/);
  });
});

describe("createBlankMediaNodeId", () => {
  it("回非空串，且两次不相同（不靠 id 猜测身份）", () => {
    const first = createBlankMediaNodeId();
    const second = createBlankMediaNodeId();
    expect(first.length).toBeGreaterThan(0);
    expect(second.length).toBeGreaterThan(0);
    expect(first).not.toBe(second);
  });
});
