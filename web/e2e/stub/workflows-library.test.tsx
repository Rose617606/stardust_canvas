/**
 * 哨兵 · W-02 流程库：查看／导出 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）W-02。路线（从入口走）：首页 → 侧栏「流程库」→ 行上「详情」→
 * 详情区（导出锚在详情里；P-305 用户定：导出收进详情/更多）。
 *
 * ★ 2026-10-30 `b5` 拍板把「预检钮」从详情移除（诊断改由卡片状态灯自动跑，
 *   `ComfyUiWorkflowDetailSheet.tsx:5-8`）；本条随功能移除删掉预检用例，不 skip。
 *
 * 两断言（桩层形态）：
 *   ① 点得到   —— 行在（`comfyui-library-card`）＋「详情」钮在（带 id）
 *   ② 锚形状   —— 导出是**锚直链不是 fetch**（`<a href=…/export>`）；
 *                 jsdom 不做真下载，下载发生归真机层
 *   ③ 结果可见 —— 查看 ⇒ 详情区上屏（title／id）；返回 ⇒ 回列表
 *
 * 覆盖面：查看／导出主链（有数据档）。
 * 不覆盖面：预检／Agent 开关（2026-10-30 已移除）；搜索／刷新／导入／编辑／删除；
 *           失败态；真机可达（真下载）归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`comfyui/comfyuiLibraryConstants.ts` 的
 *      `ComfyUiWorkflowRow`；`ComfyUiLibraryPanel.tsx` 的详情与导出锚。
 * 有牙：本批重写后复演（2026-11-02）——刀「删详情 setDetail」⇒ 查看用例红；
 *   刀「删 detail-export 锚」⇒ 导出用例红。实际用例名与读数见 P-389 回执。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const WORKFLOW_ID = "h3_t2v";

const WORKFLOW_ROW = {
  id: WORKFLOW_ID,
  name: "h3_t2v",
  title: "文生视频",
  source: "local",
  node_count: 12,
  node_types: ["LoadImage", "KSampler", "SaveVideo"],
  agent_enabled: true,
};

function boot() {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    // 导出那条口也吃 GET（页面用它读工作流本体算依赖）：必须排在清单前面，
    // 否则 url.includes("/api/comfyui/workflows") 会把它当清单请求。
    {
      method: "GET",
      path: `/api/comfyui/workflows/${WORKFLOW_ID}/export`,
      respond: {
        a: { class_type: "UNETLoader", inputs: { unet_name: "a.safetensors" } },
        b: { class_type: "SaveImage", inputs: { images: ["a", 0] } },
      },
    },
    { method: "GET", path: "/api/comfyui/workflows", respond: { workflows: [WORKFLOW_ROW] } },
  ]);
  render(<App />);
  return backend;
}

/** 首页 → 侧栏「流程库」→ 行上屏。 */
async function enterWorkflows(): Promise<void> {
  const navItem = document.querySelector('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]');
  if (navItem === null) throw new Error("侧栏「流程库」项不在");
  fireEvent.click(navItem);
  await waitFor(() =>
    expect(document.querySelector('[data-testid="comfyui-library-card"]')).not.toBeNull(),
  );
}

function byTestId(id: string): HTMLElement {
  const el = document.querySelector(`[data-testid="${id}"]`);
  if (el === null) throw new Error(`testid 不在：${id}`);
  return el as HTMLElement;
}

describe("哨兵 W-02 · 流程库查看／导出", () => {
  it("①③ 查看 ⇒ 详情区上屏（title／id）；返回 ⇒ 回列表", async () => {
    boot();
    await enterWorkflows();
    fireEvent.click(byTestId(`comfyui-library-view-${WORKFLOW_ID}`));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-detail"]')).not.toBeNull(),
    );
    const detailText = byTestId("comfyui-library-detail").textContent ?? "";
    expect(detailText).toContain("文生视频");
    expect(detailText).toContain(WORKFLOW_ID);

    fireEvent.click(byTestId("comfyui-library-detail-back"));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-detail"]')).toBeNull(),
    );
    expect(document.querySelector('[data-testid="comfyui-library-card"]')).not.toBeNull();
  });

  it("② 导出钮＝锚直链，href 指向 /export（非 fetch——诚实口径）", async () => {
    boot();
    await enterWorkflows();
    // P-305 用户定：导出收进详情/更多——从详情的导出锚取证（同一头 href 形状）。
    fireEvent.click(byTestId(`comfyui-library-view-${WORKFLOW_ID}`));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-detail"]')).not.toBeNull(),
    );
    const anchor = document.querySelector('[data-testid="comfyui-library-detail-export"]');
    expect(anchor).not.toBeNull();
    expect(anchor?.getAttribute("href") ?? "").toContain(
      `/api/comfyui/workflows/${WORKFLOW_ID}/export`,
    );
    // 诚实注：href **不是 fetch**——点了之后浏览器是否真下载归真机层。
  });
});
