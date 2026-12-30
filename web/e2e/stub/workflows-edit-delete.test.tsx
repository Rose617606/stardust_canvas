/**
 * 哨兵 · W-05 编辑／删除工作流 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B W-05「编辑／删除工作流」。路线（从入口走）：首页 → 侧栏「流程库」→
 *   行上「编辑」（改名/简介弹窗保存）与「删除」（确认弹窗→删→清绑定）。
 *
 * 链路（读源登记，`ComfyUiLibraryPanel.tsx`）：
 *   ⒈ 编辑：`handleEdit` 开 `EditWorkflowDialog` → 保存 ⇒
 *      **`PATCH /api/comfyui/workflows/<id>/metadata`**，体**两键都发**
 *      `{displayName, shortDesc}`（路由两格必填，缺键＝400）⇒ 回执行 ⇒ `replaceRow`；
 *   ⒉ 删除：`handleDelete` ⇒ **`DELETE /api/comfyui/workflows/<id>`** ⇒ 回执 `{deleted}` ⇒
 *      **`POST …/clear-deleted-bindings`**（我方接线：防幽灵绑定）⇒ 行移除＋notice
 *      「工作流已删除，已清理 N 处画布绑定」（N＝回执 `cleared_node_ids.length`）。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 行上两钮在（带 id）；两个弹窗各自开得出来（`…-edit-dialog`／`…-delete-dialog`）
 *   ② 请求对   —— 编辑＝PATCH metadata、体两键逐字；删除＝DELETE 空体 ⇒ 再 POST 清绑定
 *   ③ 结果可见 —— 编辑 ⇒ 弹窗关、列表行标题换成回执新名；删除 ⇒ 行消失、
 *                 notice 带清理数（N 取自清绑定回执，不是本地猜）
 *
 * 覆盖面：编辑主链＋删除主链（含"清绑定回执驱动 notice"那一格）。
 * 不覆盖面：失败档（保存失败／删除失败／清绑定失败的 `role=alert`）；名称空串禁用钮；
 *   最大长度截断；真机可达（Radix 弹窗真焦点管理归真机层）。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`comfyuiLibraryConstants.ts` 的
 *   `ComfyUiDeleteResult`／`ComfyUiClearBindingsResult`／`comfyUiClearedBindingsLabel`；
 *   `comfyuiLibraryApi.ts` 的两条口。
 * 有牙：已演练——**两刀单跑（桩侧，不碰生产文件）**：
 *   刀1（编辑回执不应用新名）⇒ **it1🔴／it2🟢**，逐字＝`expected '文生视频Agent 可见h3_t2v ·
 *   12 节点 · 3 节点类型查看…' to contain '文生视频 2'`（行标题咬回执值，不是本地草稿）；
 *   刀2（清绑定回执清零）⇒ **it2🔴／it1🟢**，逐字＝`expected '工作流已删除' to contain
 *   '已清理 N 处画布绑定'`（notice 的清理数咬回执长度，不是本地猜）。
 *   ⇒ **每刀只红它打的那条**；收刀复绿 2/2。证据＝E 盘《桩层W05-对照-只刀1.txt》
 *   《…只刀2.txt》《桩层W05-收刀复绿-终版.txt》。
 * ★ **2026-10-17 假牙补强（e1 裁定 ⑦）**：原 mock 回 **2 个** id、断言「已清理 2 处」——
 *   **断言值＝mock 值＝生产最可能写死的值**（14 号线实测：生产把 `length` 换成常数 2，
 *   测试照样绿）。**改 mock 回 7 个、断言「已清理 7 处」**：生产写死 2 ⇒ 期望 7 实得 2 ⇒ 红。
 *   **为什么是 7 不是 3**：2 是已被写死过的数；3 仍像"手边常数"；7 不顺手、更不可能是默认值。
 *   复验（把生产写死成常数 2 ⇒ it2 必红）按 e1 分工交 14 号线（本线不碰生产件）。
 *   ①「点得到」未单独下刀：入口缺项时 `byTestId` 直接抛错 ⇒ 两测同红，结构性兜底，如实登记。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { EMPTY_CANVAS_BODY, installMockBackend, type MockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const WORKFLOW_ID = "h3_t2v";
const ORIGINAL_TITLE = "文生视频";

const WORKFLOW_ROW = {
  id: WORKFLOW_ID,
  name: "h3_t2v",
  title: ORIGINAL_TITLE,
  source: "local",
  node_count: 12,
  node_types: ["LoadImage", "KSampler", "SaveVideo"],
  agent_enabled: true,
};

/** 编辑保存回执：按请求体的 `displayName` 换标题（模拟服务端落库）。 */
function metadataResponse(init?: RequestInit): Record<string, unknown> {
  const raw = init?.body;
  const body = typeof raw === "string" ? (JSON.parse(raw) as { displayName?: unknown }) : {};
  const displayName = typeof body.displayName === "string" ? body.displayName : WORKFLOW_ROW.title;
  return { ...WORKFLOW_ROW, title: displayName };
}

function boot(): MockBackend {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/comfyui/workflows", respond: { workflows: [WORKFLOW_ROW] } },
    { method: "PATCH", path: `/api/comfyui/workflows/${WORKFLOW_ID}/metadata`, respond: metadataResponse },
    { method: "DELETE", path: `/api/comfyui/workflows/${WORKFLOW_ID}`, respond: { workflow_id: WORKFLOW_ID, deleted: true } },
    {
      method: "POST",
      path: `/api/comfyui/workflows/${WORKFLOW_ID}/clear-deleted-bindings`,
      // ★ 2026-10-17 变性刀补牙：mock 回 **7 个** id（不是顺手的 2）——生产若把清理数
      //   写死成常数 2（14 号线实测过这种写法照样绿），这里期望 7 实得 2 ⇒ 当场红。
      // ★ 变形刀数据（见头注）：7 个 id，专防"生产写死 2"。
      respond: {
        workflow_id: WORKFLOW_ID,
        cleared_node_ids: ["n1", "n2", "n3", "n4", "n5", "n6", "n7"],
      },
    },
  ]);
  render(<App />);
  return backend;
}

/** 首页 → 侧栏「流程库」→ 行上屏（同 W-02／W-04 的入口写法）。 */
async function enterWorkflows(): Promise<void> {
  const navItem = document.querySelector(
    '[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]',
  );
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

describe("哨兵 W-05 · 编辑／删除工作流", () => {
  it("①③ 编辑：改名保存 ⇒ PATCH 两键体、弹窗关、行标题换成回执新名", async () => {
    const backend = boot();
    await enterWorkflows();

    // P-305 用户定：编辑收进详情。
    fireEvent.click(byTestId(`comfyui-library-view-${WORKFLOW_ID}`));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-detail"]')).not.toBeNull(),
    );
    fireEvent.click(byTestId("comfyui-library-detail-edit"));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-edit-dialog"]')).not.toBeNull(),
    );

    fireEvent.change(byTestId("comfyui-library-edit-name"), { target: { value: "文生视频 2" } });
    fireEvent.change(byTestId("comfyui-library-edit-summary"), { target: { value: "新简介" } });
    fireEvent.click(byTestId("comfyui-library-edit-save"));

    // ③ 弹窗关＋行标题换成回执值（不是本地草稿）。
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-edit-dialog"]')).toBeNull(),
    );
    await waitFor(() =>
      expect(byTestId("comfyui-library-card").textContent).toContain("文生视频 2"),
    );

    // ② 体两键都发、逐字；方法/路径对。
    const patches = backend.callsTo(`/api/comfyui/workflows/${WORKFLOW_ID}/metadata`);
    expect(patches.length).toBe(1);
    expect(patches[0]?.method).toBe("PATCH");
    expect(patches[0]?.body).toEqual({ displayName: "文生视频 2", shortDesc: "新简介" });
  });

  it("①③ 删除：确认 ⇒ DELETE ⇒ POST 清绑定 ⇒ 行消失＋notice 带清理数（读回执）", async () => {
    const backend = boot();
    await enterWorkflows();

    fireEvent.click(byTestId(`comfyui-library-view-${WORKFLOW_ID}`));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-detail"]')).not.toBeNull(),
    );
    fireEvent.click(byTestId("comfyui-library-detail-delete"));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-delete-dialog"]')).not.toBeNull(),
    );
    fireEvent.click(byTestId("comfyui-library-delete-confirm"));

    // ③ 行消失＋notice：清理数 2 来自清绑定回执（mock 给 n1/n2）。
    await waitFor(() =>
      expect(document.querySelector('[data-testid="comfyui-library-card"]')).toBeNull(),
    );
    const notice = byTestId("comfyui-library-notice").textContent ?? "";
    expect(notice).toContain("工作流已删除");
    expect(notice).toContain("已清理 7 处画布绑定");

    // ② DELETE 先行、清绑定随后（两发都在，且 DELETE 体为空）。
    const deletes = backend.callsTo(`/api/comfyui/workflows/${WORKFLOW_ID}`);
    const deleteCall = deletes.find((call) => call.method === "DELETE");
    expect(deleteCall).toBeDefined();
    expect(deleteCall?.body).toBeUndefined();
    const clears = backend.callsTo("/clear-deleted-bindings");
    expect(clears.length).toBe(1);
    expect(clears[0]?.method).toBe("POST");
  });
});
