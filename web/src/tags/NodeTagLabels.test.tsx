/** 节点上画哪几条标签 —— 期望值来自 resolver 与两个常量。
 *
 * **这不是"我们挑的"**：`canvasTags.keywordInfo` 自己写着 =
 * "与画布标签不同，**关键词不会显示在画布上**，可用于关联、搜索和筛选素材。"（中文表）。
 *
 * **夹具纪律**：只测纯函数 `nodeTagLabels`，不 stub 任何东西。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { MAX_VISIBLE_CANVAS_TAG_COLORS, NodeTagLabels, nodeTagLabels } from "./NodeTagLabels";
import {
  CANVAS_TAG_REGISTRY_VERSION,
  type CanvasTag,
  type CanvasTagRegistry,
} from "./tagRegistry";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  resetDefaultAssetIndexClient,
  setAssetIndexStore,
  setDefaultAssetIndexClient,
  type AssetIndexClientLike,
} from "./assetIndex";
import { publishTagRegistry, resetTagRegistrySnapshot } from "./tagRegistryStore";

function registry(): CanvasTagRegistry {
  return {
    version: CANVAS_TAG_REGISTRY_VERSION,
    revision: 3,
    orderMode: "default",
    tags: [
      { id: "color:red", kind: "color", color: "#FF5F57", legacyNameKey: "canvasTags.preset.red" },
      { id: "color:blue", kind: "color", color: "#0A84FF", legacyNameKey: "canvasTags.preset.blue" },
      { id: "keyword:主角", kind: "keyword", name: "主角" },
    ],
  };
}

describe("nodeTagLabels —— 节点上画哪几条", () => {
  it("★ **关键字标签不上画布**（语言表自己写着的那句）", () => {
    expect(nodeTagLabels(["keyword:主角"], registry())).toEqual([]);
    // 混着给也只留彩色的那一条。
    expect(nodeTagLabels(["keyword:主角", "color:red"], registry()).map((t) => t.id)).toEqual([
      "color:red",
    ]);
  });

  it("★ **最多一条**（`MAX_VISIBLE_CANVAS_TAG_COLORS` = `MAX_COLOR_TAGS_PER_ASSET` = 1）", () => {
    expect(MAX_VISIBLE_CANVAS_TAG_COLORS).toBe(1);
    // 挂了两条彩色也只画第一条（按资产自己的 tagIds 次序）。
    expect(nodeTagLabels(["color:red", "color:blue"], registry()).map((t) => t.id)).toEqual([
      "color:red",
    ]);
    expect(nodeTagLabels(["color:blue", "color:red"], registry()).map((t) => t.id)).toEqual([
      "color:blue",
    ]);
  });

  it("名册里没有的 id 直接丢（`resolveTagIds`）", () => {
    expect(nodeTagLabels(["color:red", "color:不存在"], registry()).map((t) => t.id)).toEqual([
      "color:red",
    ]);
    expect(nodeTagLabels(["keyword:不存在"], registry())).toEqual([]);
  });

  it("没给 / 空表 → 不给任何胶囊", () => {
    expect(nodeTagLabels(undefined, registry())).toEqual([]);
    expect(nodeTagLabels([], registry())).toEqual([]);
  });

  it("画出来的是**名册里那一条对象**（名字/颜色从名册取，不从资产行猜）", () => {
    const [tag] = nodeTagLabels(["color:red"], registry());
    expect(tag.color).toBe("#FF5F57");
    expect(tag.legacyNameKey).toBe("canvasTags.preset.red");
  });
});

/**
 * 胶囊上的移除叉 —— **危险操作确认**（2026-10-18 用户令）。
 *
 * 这个组件吃 React Flow 的节点上下文（`useNodeId` / `getNode`），所以夹具起一个
 * 真 `<ReactFlow>` 只装一个自定义节点；被钉的是**点击 → 确认 → 才发摘除**这条链。
 * 资产索引客户端替的是**网关**（`PATCH /api/assets/tags/mutations/batch` 那一跳），
 * `removeAssetTag` 的两个下游照走真代码。
 */
const RED_TAG: CanvasTag = {
  id: "color:red",
  kind: "color",
  color: "#FF5F57",
  legacyNameKey: "canvasTags.preset.red",
};

class FakeAssetIndexClient implements AssetIndexClientLike {
  calls: { assetIds: readonly string[]; tagId: string; operation: "assign" | "remove" }[] = [];

  async getAssets(): Promise<never[]> {
    return [];
  }

  async getCanvasAssetIds(): Promise<Set<string>> {
    return new Set();
  }

  async mutateAssetTags(request: {
    assetIds: readonly string[];
    tagId: string;
    operation: "assign" | "remove";
  }): Promise<{ id: string; tagIds: string[] }[]> {
    this.calls.push({ ...request });
    return request.assetIds.map((id) => ({ id, tagIds: [] }));
  }
}

function HarnessNode() {
  return <NodeTagLabels tags={[RED_TAG]} />;
}

const NODE_TYPES = { harness: HarnessNode };

let client: FakeAssetIndexClient;

beforeEach(() => {
  client = new FakeAssetIndexClient();
  setAssetIndexStore(createAssetIndexStore());
  getAssetIndexStore().setReady(
    [{ id: "a1", path: "img/a.png", tagIds: [RED_TAG.id] }],
    new Set(["a1"]),
  );
  publishTagRegistry({
    version: CANVAS_TAG_REGISTRY_VERSION,
    revision: 1,
    orderMode: "default",
    tags: [RED_TAG],
  });
  setDefaultAssetIndexClient(client);
});

afterEach(() => {
  cleanup();
  resetDefaultAssetIndexClient();
  resetTagRegistrySnapshot();
  vi.restoreAllMocks();
});

async function mountNodeTag(): Promise<void> {
  render(
    <ReactFlowProvider>
      <ReactFlow
        nodes={[
          {
            id: "n1",
            type: "harness",
            position: { x: 0, y: 0 },
            data: {},
            assetId: "a1",
          } as never,
        ]}
        edges={[]}
        nodeTypes={NODE_TYPES}
        proOptions={{ hideAttribution: true }}
      />
    </ReactFlowProvider>,
  );
  await waitFor(() =>
    expect(
      document.querySelector('[data-action-ui-id="canvas.node-tag-remove"]'),
    ).not.toBeNull(),
  );
}

function removeButton(): HTMLElement {
  return document.querySelector<HTMLElement>('[data-action-ui-id="canvas.node-tag-remove"]')!;
}

describe("节点标签移除（危险操作确认）", () => {
  it("点 × 只弹确认框，不发摘除请求", async () => {
    await mountNodeTag();
    fireEvent.click(removeButton());

    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    expect(screen.getByRole("dialog").textContent).toContain("删除后不可恢复");
    // P-48：画布工具浮坞 z-[57]，对话框必须到 60（同 TagManager 的档位钉）。
    expect(screen.getByRole("dialog").className).toContain("z-[60]");
    expect(client.calls).toHaveLength(0);
  });

  it("确认后**恰一次**摘除，参数与原来一致（assetIds / tagId / operation）", async () => {
    await mountNodeTag();
    fireEvent.click(removeButton());
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    fireEvent.click(
      document.querySelector('[data-action-ui-id="canvas.node-tag-remove-confirm"]')!,
    );

    await waitFor(() => expect(client.calls).toHaveLength(1));
    expect(client.calls[0]).toEqual({
      assetIds: ["a1"],
      tagId: "color:red",
      operation: "remove",
    });
  });

  it("取消后不发摘除请求，确认框收起，焦点回触发钮", async () => {
    await mountNodeTag();
    const trigger = removeButton();
    trigger.focus();
    fireEvent.click(trigger);
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());

    fireEvent.click(
      document.querySelector('[data-action-ui-id="canvas.node-tag-remove-cancel"]')!,
    );

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(client.calls).toHaveLength(0);
    expect(document.activeElement).toBe(trigger);
  });

  it("Escape 关闭确认框、不发请求，焦点回触发钮", async () => {
    await mountNodeTag();
    const trigger = removeButton();
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = await waitFor(() => screen.getByRole("dialog"));

    fireEvent.keyDown(dialog, { key: "Escape", code: "Escape" });

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(client.calls).toHaveLength(0);
    expect(document.activeElement).toBe(trigger);
  });

  it("点遮罩关闭确认框、不发请求", async () => {
    await mountNodeTag();
    fireEvent.click(removeButton());
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());

    const overlay = document.querySelector('[data-slot="dialog-overlay"]');
    expect(overlay).not.toBeNull();
    // Radix 的 DismissableLayer 在挂载后隔一个宏任务才装 pointerdown 监听。
    await new Promise((resolve) => setTimeout(resolve, 0));
    fireEvent.pointerDown(overlay as Element, { button: 0 });
    fireEvent.click(overlay as Element);

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(client.calls).toHaveLength(0);
  });
});
