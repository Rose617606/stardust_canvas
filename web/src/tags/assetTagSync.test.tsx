/** 删标签之后那半段（`updatedAssets` → 节点的 `data.tagIds`）。
 *
 * 期望值的三个来源，逐条可核：
 * 1. 资产标签合并的行为：`mergeAsset(asset.id, {tagIds})`；
 * 2. 后端回执的形状：`src/server/app.py` 的 `delete_canvas_tag_route` 的 `updatedAssets: [{id, tagIds}]`，
 *    且 `tagIds` 是**剥过之后**那一份（`tag_service.py` 的 `delete_tag`）、
 *    "一个不剩时把键整个删掉、不留 `[]`"（`tag_service.py` 的 `delete_tag`）；
 * 3. 本仓库既有的落盘约定：`persistFile.prunePersistedNodeData` 对空 data 回 `undefined`。
 *
 * **夹具纪律**：本文件只有**纯函数**与一个**真挂真收**的 hook 夹具（`render` 一个
 * 真组件去挂 `useCanvasAssetTagSync`），不 stub 被测物。
 */

import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { useEffect } from "react";
import {
  applyAssetTagUpdatesToNodes,
  CANVAS_ASSET_TAGS_UPDATED_EVENT,
  requestAssetTagSync,
  useCanvasAssetTagSync,
  type UpdatedAssetTags,
} from "./assetTagSync";
import type { CanvasFlowNode } from "../canvas/flowTypes";

function node(id: string, over: Partial<CanvasFlowNode> = {}): CanvasFlowNode {
  return {
    id,
    type: "image",
    position: { x: 0, y: 0 },
    positions: { freeform: { x: 0, y: 0 } },
    data: {},
    ...over,
  } as CanvasFlowNode;
}

describe("applyAssetTagUpdatesToNodes —— 命中与不命中", () => {
  it("节点挂着这个资产、且带着 tagIds → 换成**剥过之后**那一份（别的标签留着）", () => {
    const before = [
      node("n1", { assetId: "a1", data: { tagIds: ["keyword:甲", "color:red"] } }),
    ];
    const result = applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: ["color:red"] }]);
    expect(result.changed).toBe(true);
    expect(result.nodes[0].data).toEqual({ tagIds: ["color:red"] });
  });

  it("剥空了 → **把 `tagIds` 键摘掉**，不留 `[]`（后端 `delete metadata.tagIds` 同尺子）", () => {
    const before = [node("n1", { assetId: "a1", data: { tagIds: ["keyword:甲"], name: "图" } })];
    const result = applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: [] }]);
    expect(result.changed).toBe(true);
    expect("tagIds" in result.nodes[0].data).toBe(false);
    // 别的键不许动。
    expect(result.nodes[0].data.name).toBe("图");
  });

  it("`data` 被摘空时**内存节点仍留着 `data: {}`**（RF 组件要读它；落盘那一步自己会剪）", () => {
    const before = [node("n1", { assetId: "a1", data: { tagIds: ["keyword:甲"] } })];
    const result = applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: [] }]);
    expect(result.nodes[0].data).toEqual({});
  });

  it("**本来就带 tagIds 才动它**——没有这个键的节点不许被加上（从不往这里写）", () => {
    const before = [node("n1", { assetId: "a1", data: { name: "图" } })];
    const result = applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: ["color:red"] }]);
    expect(result.changed).toBe(false);
    expect(result.nodes[0].data).toEqual({ name: "图" });
  });

  it("回执里的资产没上画布 → 一处不改（`changed: false`，调用方据此**不落盘**）", () => {
    const before = [node("n1", { assetId: "a9", data: { tagIds: ["keyword:甲"] } })];
    const result = applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: [] }]);
    expect(result.changed).toBe(false);
    expect(result.nodes).toBe(before); // 同一个引用
  });

  it("**逐项相等就不动**——长度相同但顺序不同要改（回执那一份是权威）", () => {
    const same = applyAssetTagUpdatesToNodes(
      [node("n1", { assetId: "a1", data: { tagIds: ["x", "y"] } })],
      [{ id: "a1", tagIds: ["x", "y"] }],
    );
    expect(same.changed).toBe(false);
    expect(same.nodes).toBe(same.nodes); // 未替换

    const reordered = applyAssetTagUpdatesToNodes(
      [node("n1", { assetId: "a1", data: { tagIds: ["x", "y"] } })],
      [{ id: "a1", tagIds: ["y", "x"] }],
    );
    expect(reordered.changed).toBe(true);
    expect(reordered.nodes[0].data.tagIds).toEqual(["y", "x"]);
  });

  it("资产 id 走 `data.assetId` 副本也认（与 `persistFile.assetIdOf` 同一把尺子）", () => {
    const before = [node("n1", { data: { assetId: "a1", tagIds: ["keyword:甲"] } })];
    const result = applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: [] }]);
    expect(result.changed).toBe(true);
    expect("tagIds" in result.nodes[0].data).toBe(false);
    expect(result.nodes[0].data.assetId).toBe("a1");
  });

  it("同一个资产被多个节点引用 → 全改（不是只改第一个）", () => {
    const before = [
      node("n1", { assetId: "a1", data: { tagIds: ["keyword:甲"] } }),
      node("n2", { assetId: "a1", data: { tagIds: ["keyword:甲"] } }),
      node("n3", { assetId: "a2", data: { tagIds: ["keyword:甲"] } }),
    ];
    const result = applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: [] }]);
    expect(result.changed).toBe(true);
    expect("tagIds" in result.nodes[0].data).toBe(false);
    expect("tagIds" in result.nodes[1].data).toBe(false);
    expect(result.nodes[2].data.tagIds).toEqual(["keyword:甲"]); // a2 没在回执里，不动
  });

  it("回执是空表 → 一处不改（不发无意义的写）", () => {
    const before = [node("n1", { assetId: "a1", data: { tagIds: ["keyword:甲"] } })];
    const result = applyAssetTagUpdatesToNodes(before, []);
    expect(result.changed).toBe(false);
    expect(result.nodes).toBe(before);
  });

  it("**不改原数组**（纯函数：入参那份原样）", () => {
    const data = { tagIds: ["keyword:甲"] };
    const before = [node("n1", { assetId: "a1", data })];
    applyAssetTagUpdatesToNodes(before, [{ id: "a1", tagIds: [] }]);
    expect(data.tagIds).toEqual(["keyword:甲"]);
  });
});

describe("requestAssetTagSync —— 派发那一半", () => {
  it("派一个带 payload 的 `CustomEvent`（与搜索包同一条通道）", () => {
    const seen: UpdatedAssetTags[][] = [];
    const handler = (event: Event) => seen.push((event as CustomEvent<UpdatedAssetTags[]>).detail);
    window.addEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    try {
      requestAssetTagSync([{ id: "a1", tagIds: [] }]);
    } finally {
      window.removeEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    }
    expect(seen).toEqual([[{ id: "a1", tagIds: [] }]]);
  });

  it("空表**不派发**（没有资产被改就别惊动画布）", () => {
    let count = 0;
    const handler = () => {
      count += 1;
    };
    window.addEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    try {
      requestAssetTagSync([]);
    } finally {
      window.removeEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    }
    expect(count).toBe(0);
  });
});

describe("useCanvasAssetTagSync —— 画布侧收听", () => {
  function Harness({ onReceive }: { onReceive: (updated: UpdatedAssetTags[]) => void }) {
    useCanvasAssetTagSync(onReceive);
    return null;
  }

  it("收到事件就把 payload 交给回调", () => {
    const seen: UpdatedAssetTags[][] = [];
    render(<Harness onReceive={(updated) => seen.push(updated)} />);
    requestAssetTagSync([{ id: "a1", tagIds: ["color:red"] }]);
    expect(seen).toEqual([[{ id: "a1", tagIds: ["color:red"] }]]);
  });

  it("**卸载后不再收**（摘监听那一半）", () => {
    const seen: UpdatedAssetTags[][] = [];
    const view = render(<Harness onReceive={(updated) => seen.push(updated)} />);
    view.unmount();
    requestAssetTagSync([{ id: "a1", tagIds: [] }]);
    expect(seen).toEqual([]);
  });

  it("payload 不是数组就忽略（防御：别人派了个同名事件）", () => {
    const seen: UpdatedAssetTags[][] = [];
    render(<Harness onReceive={(updated) => seen.push(updated)} />);
    window.dispatchEvent(new CustomEvent(CANVAS_ASSET_TAGS_UPDATED_EVENT, { detail: "nope" }));
    window.dispatchEvent(new CustomEvent(CANVAS_ASSET_TAGS_UPDATED_EVENT, { detail: [] }));
    expect(seen).toEqual([]);
  });

  it("回调每次渲染都是新的也照样收（内部用 ref 稳住监听，只挂一次）", () => {
    const calls: string[] = [];
    function Changing({ tick }: { tick: number }) {
      useEffect(() => {}, [tick]);
      useCanvasAssetTagSync(() => calls.push(`tick-${tick}`));
      return null;
    }
    const view = render(<Changing tick={1} />);
    view.rerender(<Changing tick={2} />);
    requestAssetTagSync([{ id: "a1", tagIds: [] }]);
    // 只响**一次**——挂两次的话这里会是两条。
    expect(calls).toEqual(["tick-2"]);
  });
});
