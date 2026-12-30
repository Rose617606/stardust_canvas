/**
 * 哨兵 · C-03 从工作区挑图建卡 —— 桩层（vitest ＋ jsdom）
 *
 * 路线（从入口走）：画布空白双击 → 菜单「图片」→ 资产清单（`GET /api/assets` 过滤 image）
 * → 挑一行 → `POST /api/canvas/media-node` → 重读画布、新卡上屏。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 菜单里有「图片」；进清单后能看到该资产的**显示名 + assetPath**
 *   ② 请求对   —— `POST /api/canvas/media-node` 体：`{assetPath, position:{x,y}}`，
 *                 位置是**整数对**（写侧 `@IsInt()` 的取整闸）
 *   ③ 结果可见 —— 建后重读（`getCanvas` 第二发）拿到含新卡的文档 ⇒ `rf__node-m-new` 上屏；
 *                 失败档：菜单留在原地、`role=alert` 亮出后端原话
 *
 * 覆盖面：图片这一支的主链（清单过滤/挑行/真传输面/重读上屏）；失败档（500）。
 * 不覆盖面：视频/音频两支（同一条判据，另立）；上传文件那一支（C-04）；真布局（真机层）；
 *   「卡落在双击处」的几何（jsdom 不做布局）。
 * 依据：`AddNodeMenu.tsx`（`canvas.menu-add-image` → `startListingAssets("image")`）、
 *   `MediaAssetPicker.tsx`（行＝显示名＋assetPath）、`uploadApi.listAssets`（`GET /api/assets`
 *   → `mediaAssetsForKind`）、`canvasMediaNodeApi.ts`（`POST /api/canvas/media-node` 体/回执）、
 *   `CanvasView.tsx` 的 `handleCreateMediaNode`（取整 + 重读 + reused 语义）。
 * 刀：**外部脚本（不在本文件内），本文件不含变异动作；刀本次未复跑**。级别 **弱**（e1 2026-10-17 定级）。
 *   跑没跑过：**已演练 2026-10-17**（见本笔交付报告；E 盘 `C03-哨兵-两刀/`：`刀A-不点行.log`／`刀B-资产path改值.log`）；
 *     本文件测试本次复跑 **2 passed**（标签清理前后同数）。
 *   红形状（据交付报告）：刀A（不点行）⇒ **②③红**；刀B（mock 资产 `path` 改值）⇒ **②红**。
 *   证明到哪：桩层 ①菜单与清单／②真路径与体／③重读上屏；**不证明**真网关、真布局、
 *     「卡落在双击处」的几何（jsdom 不做布局）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, waitFor } from "@testing-library/react";
import { installLayoutShim } from "@/canvas/canvasTestkit";
import { createMediaLibrary } from "@/upload/mediaLibrary";
import type { CanvasFile } from "@/types/canvas";
import { installMockBackend, type MockBackend } from "../helpers/stubEnv";
import {
  makeCanvasClient,
  makeNoopCreateTextNode,
  renderCanvasView,
} from "../helpers/canvasHarness";

beforeEach(() => {
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ASSETS = {
  assets: [
    { id: "a-1", path: "media/photo-a.png", type: "image", name: "照片甲" },
    { id: "a-2", path: "media/clip-b.mp4", type: "video", name: "视频乙" },
  ],
};

function emptyCanvas(): CanvasFile {
  return { version: 1, mode: "workflow", nodes: [], edges: [] };
}

function canvasWithMediaNode(): CanvasFile {
  return {
    version: 2,
    mode: "workflow",
    nodes: [
      {
        id: "m-new",
        type: "image",
        positions: { workflow: { x: 100, y: 100 } },
        data: { name: "照片甲", path: "media/photo-a.png" },
      },
    ],
    edges: [],
  };
}

interface BootResult {
  container: HTMLElement;
  backend: MockBackend;
}

function boot(overrides: { mediaNodeStatus?: number; mediaNodeBody?: unknown } = {}): BootResult {
  const client = makeCanvasClient(emptyCanvas());
  const backend = installMockBackend([
    { method: "GET", path: "/api/assets", respond: ASSETS },
    {
      method: "POST",
      path: "/api/canvas/media-node",
      status: overrides.mediaNodeStatus ?? 200,
      respond: (init) => {
        if ((overrides.mediaNodeStatus ?? 200) < 400) {
          // "服务端建完"：换掉盘上那份 ⇒ 建后重读能看到新卡（同 C-01 桩的手法）
          client.setCanvas(canvasWithMediaNode());
          return overrides.mediaNodeBody ?? {
            nodeId: "m-new",
            assetId: "a-1",
            assetType: "image",
            reused: false,
          };
        }
        return overrides.mediaNodeBody ?? {
          code: "MEDIA_NODE_FAILED",
          message: "建卡失败：资产未入册",
        };
      },
    },
  ]);
  const { container } = renderCanvasView(client, makeNoopCreateTextNode(), {
    mediaLibrary: createMediaLibrary({ baseUrl: "http://gw" }),
  });
  return { container, backend };
}

function openMenu(container: HTMLElement): void {
  fireEvent.dblClick(container.querySelector(".react-flow__pane") as HTMLElement, {
    clientX: 200.4,
    clientY: 150.6,
  });
}

async function enterImagePicker(container: HTMLElement): Promise<HTMLElement> {
  openMenu(container);
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="canvas.add-node-menu"]')).not.toBeNull(),
  );
  fireEvent.click(document.querySelector('[data-action-ui-id="canvas.menu-add-image"]') as HTMLElement);
  await waitFor(() => {
    const row = Array.from(document.querySelectorAll(".add-node-menu-list button")).find((button) =>
      (button.textContent ?? "").includes("照片甲"),
    );
    expect(row).toBeDefined();
  });
  return Array.from(document.querySelectorAll(".add-node-menu-list button")).find((button) =>
    (button.textContent ?? "").includes("照片甲"),
  ) as HTMLElement;
}

describe("哨兵 C-03 · 从工作区挑图建卡", () => {
  it("①②③ 菜单「图片」→ 资产清单 → 挑一行 ⇒ POST 体对、新卡上屏", async () => {
    const { container, backend } = boot();
    const row = await enterImagePicker(container);
    // ① 行上两格：显示名 + assetPath（建卡时用的就是它）
    expect(row.textContent ?? "").toContain("media/photo-a.png");

    fireEvent.click(row);
    await waitFor(() => expect(backend.callsTo("/api/canvas/media-node").length).toBe(1));

    // ② 请求对：assetPath 是该行的 path；position 为整数对
    const call = backend.callsTo("/api/canvas/media-node")[0];
    const body = call?.body as { assetPath?: string; position?: { x?: number; y?: number } };
    expect(body.assetPath).toBe("media/photo-a.png");
    expect(Number.isInteger(body.position?.x)).toBe(true);
    expect(Number.isInteger(body.position?.y)).toBe(true);

    // ③ 建后重读 ⇒ 新卡上屏；菜单关闭（成功才关）
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-m-new"]')).not.toBeNull(),
    );
    expect(container.querySelector('[data-action-ui-id="canvas.add-node-menu"]')).toBeNull();
  });

  it("③ 失败档：POST 500 ⇒ 菜单留在原地、role=alert 亮出后端原话", async () => {
    const { container } = boot({
      mediaNodeStatus: 500,
      mediaNodeBody: { code: "MEDIA_NODE_FAILED", message: "建卡失败：资产未入册" },
    });
    const row = await enterImagePicker(container);
    fireEvent.click(row);

    await waitFor(() => {
      const alert = document.querySelector('[role="alert"]');
      expect(alert?.textContent ?? "").toContain("建卡失败：资产未入册");
    });
    // 失败不关菜单（否则错误无处可看）
    expect(document.querySelector('[data-action-ui-id="canvas.add-node-menu"]')).not.toBeNull();
  });
});
