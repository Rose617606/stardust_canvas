/** UX-14：生成完成「连接亮起 → 作品落卡」的检测判据（2026-11-02）。
 *
 * 依据＝审计 §4.5（生成完成：一次克制的"连接亮起→结果出现"）＋§5.2
 *（结果卡与来源卡之间的连接是品牌表现重点）。
 * 纯函数：只认「服务端**新增**了一张**带资产的媒体卡**，且**新增**一条指向它的边」，
 * 且这一笔必须是**生成写入**（`changeOrigin === "generation"`，P-387）。
 */

import { describe, expect, it } from "vitest";

import {
  GENERATION_ARRIVAL_EDGE_CLASS,
  GENERATION_ARRIVAL_MS,
  GENERATION_ARRIVAL_NODE_CLASS,
  detectGenerationArrival,
  prefersReducedMotion,
} from "./generationArrival";
import type { CanvasUpdatedBuckets } from "./canvasSocket";
import type { CanvasNode } from "../types/canvas";

function buckets(partial: Partial<CanvasUpdatedBuckets>): CanvasUpdatedBuckets {
  return {
    sequence: null,
    addedNodes: [],
    addedEdges: [],
    updatedNodes: [],
    removedEdgeIds: [],
    ...partial,
  };
}

function mediaNode(id: string, type: "image" | "video" | "audio" = "image"): CanvasNode {
  return {
    id,
    type,
    positions: { workflow: { x: 0, y: 0 } },
    assetId: `asset-${id}`,
  };
}

describe("detectGenerationArrival", () => {
  it("生成写入：新增媒体卡 + 指向它的新边 ⇒ 报落卡与连接", () => {
    const result = detectGenerationArrival(
      buckets({
        changeOrigin: "generation",
        addedNodes: [mediaNode("result-1")],
        addedEdges: [{ id: "e1", source: "src-1", target: "result-1", type: "default" }],
      }),
    );
    expect(result).toEqual({ nodeIds: ["result-1"], edgeIds: ["e1"] });
  });

  it("changeOrigin=user（跨窗口粘贴/拖入）⇒ null（这一笔不是生成）", () => {
    expect(
      detectGenerationArrival(
        buckets({
          changeOrigin: "user",
          addedNodes: [mediaNode("pasted-1")],
          addedEdges: [{ id: "e1", source: "src-1", target: "pasted-1", type: "default" }],
        }),
      ),
    ).toBeNull();
  });

  it("changeOrigin 缺失（旧服务端/旧帧）⇒ null（宁可不闪，不许误报）", () => {
    expect(
      detectGenerationArrival(
        buckets({
          addedNodes: [mediaNode("result-1")],
          addedEdges: [{ id: "e1", source: "src-1", target: "result-1", type: "default" }],
        }),
      ),
    ).toBeNull();
  });

  it("只更新节点（不是新增）⇒ null（不是落卡）", () => {
    expect(
      detectGenerationArrival(
        buckets({
          updatedNodes: [mediaNode("result-1")],
          addedEdges: [{ id: "e1", source: "src-1", target: "result-1", type: "default" }],
        }),
      ),
    ).toBeNull();
  });

  it("新边指向的是既有节点（不是新增）⇒ null", () => {
    expect(
      detectGenerationArrival(
        buckets({
          addedNodes: [],
          addedEdges: [{ id: "e1", source: "src-1", target: "src-1", type: "default" }],
        }),
      ),
    ).toBeNull();
  });

  it("新增的是文本/组节点 ⇒ null（不是作品落卡）", () => {
    const text: CanvasNode = {
      id: "text-1",
      type: "text",
      positions: { workflow: { x: 0, y: 0 } },
    };
    expect(
      detectGenerationArrival(
        buckets({
          addedNodes: [text],
          addedEdges: [{ id: "e1", source: "src-1", target: "text-1", type: "default" }],
        }),
      ),
    ).toBeNull();
  });

  it("新增媒体卡但无资产（空卡）⇒ null（还没出作品）", () => {
    const empty: CanvasNode = {
      id: "result-1",
      type: "image",
      positions: { workflow: { x: 0, y: 0 } },
      isEmpty: true,
    };
    expect(
      detectGenerationArrival(
        buckets({
          addedNodes: [empty],
          addedEdges: [{ id: "e1", source: "src-1", target: "result-1", type: "default" }],
        }),
      ),
    ).toBeNull();
  });

  it("多条结果一起到 ⇒ 全报（一次反馈覆盖同批落卡）", () => {
    const result = detectGenerationArrival(
      buckets({
        changeOrigin: "generation",
        addedNodes: [mediaNode("r1"), mediaNode("r2", "video")],
        addedEdges: [
          { id: "e1", source: "src-1", target: "r1", type: "default" },
          { id: "e2", source: "src-1", target: "r2", type: "default" },
        ],
      }),
    );
    expect(result).toEqual({ nodeIds: ["r1", "r2"], edgeIds: ["e1", "e2"] });
  });

  it("空桶 ⇒ null", () => {
    expect(detectGenerationArrival(buckets({}))).toBeNull();
  });
});

describe("常量与降级", () => {
  it("类名与时长是稳定契约（CSS 文件名/时长对得上）", () => {
    expect(GENERATION_ARRIVAL_EDGE_CLASS).toBe("generation-arrived-edge");
    expect(GENERATION_ARRIVAL_NODE_CLASS).toBe("generation-arrived-node");
    expect(GENERATION_ARRIVAL_MS).toBeGreaterThanOrEqual(600);
    expect(GENERATION_ARRIVAL_MS).toBeLessThanOrEqual(1200);
  });

  it("prefersReducedMotion：matchMedia 缺失/抛错 ⇒ false（不挡反馈）", () => {
    const original = window.matchMedia;
    // @ts-expect-error 故意删掉以模拟旧环境
    delete window.matchMedia;
    expect(prefersReducedMotion()).toBe(false);
    window.matchMedia = original;
  });

  it("prefersReducedMotion：reduce ⇒ true", () => {
    const original = window.matchMedia;
    window.matchMedia = ((query: string) =>
      ({
        matches: query.includes("prefers-reduced-motion: reduce"),
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }) as unknown as MediaQueryList) as unknown as typeof window.matchMedia;
    expect(prefersReducedMotion()).toBe(true);
    if (original === undefined) {
      // @ts-expect-error jsdom 无此 API，恢复"缺失"这一档
      delete window.matchMedia;
    } else {
      window.matchMedia = original;
    }
  });
});
