/**
 * 哨兵 · W-01 导入工作流 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B W-01「导入工作流」。路线（从入口走）：首页 → 侧栏「流程库」→
 *   「导入」钮旁的 file input 选一个 `.json` → 上传 ⇒ notice「工作流已导入」⇒ 列表重拉出新行。
 *
 * 链路（读源登记，`ComfyUiLibraryPanel.tsx` 的 `handleImport`）：
 *   ⒈ input `onChange` 取 `files[0]`、**先清空 input.value**，再 `client.importWorkflow(file)`；
 *   ⒉ 客户端组 **`FormData`，字段名 `file`**（`form.append("file", file, file.name)`）⇒
 *      **`POST /api/comfyui/workflows/import`**（multipart；回体形状是**包一层的
 *      `{workflow: row}`**——与本页其它口不同，照客户端实读）；
 *   ⒊ 成功后 notice＝「工作流已导入」＋ **`reload()` 重拉列表**（新行从服务端来）。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 导入 input 与按钮在（带 testid）；input 接 `change` 事件
 *   ② 请求对   —— `POST …/import`；**multipart 字段名 `file`、文件名逐字**（respond 函数里
 *                 用 `FormData.get("file")` 现场核）
 *   ③ 结果可见 —— notice「工作流已导入」＋ 列表出现回执那条新行（重拉 GET 的第二发）
 *
 * 覆盖面：导入主链（成功档）＋"上传体字段名"这一格＋"重拉让新行上屏"。
 * 不覆盖面：失败档（`role=alert`）；非 JSON 文件的服务端校验；真机文件选择器
 *   （`input.click()` 的系统弹窗＝浏览器行为，jsdom 不做）；accept 过滤的真实效果。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`comfyuiLibraryApi.ts` 的 `importWorkflow`；
 *   `comfyuiLibraryConstants.ts` 的 `COMFYUI_WORKFLOWS_IMPORT_API_PATH` 与成功 notice 文案。
 * 有牙：已演练——**两刀单跑（桩侧，不碰生产文件）**：
 *   刀1（文件名期望反转）⇒ **it2🔴／it1🟢**，逐字 `expected 'my_flow.json' to be
 *   'wrong-name.json'`（`FormData.get("file").name` 现场取证，不是猜）；
 *   刀2（重拉恒回旧列表）⇒ **it1🔴／it2🟢**，逐字 `expected '<旧列表文本>…' to contain
 *   '导入的工作流'`（新行断言咬**重拉结果**，不是上传回执本地塞行）。
 *   ⇒ **每刀只红它打的那条**；收刀复绿 2/2。证据＝E 盘《桩层W01-对照-只刀1.txt》
 *   《…只刀2.txt》《桩层W01-收刀复绿-终版.txt》。
 *   ①「点得到」未单独下刀：input 缺项时 `byTestId` 直接抛错 ⇒ 两测同红，结构性兜底，如实登记。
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

const WORKFLOW_ROW = {
  id: WORKFLOW_ID,
  name: "h3_t2v",
  title: "文生视频",
  source: "local",
  node_count: 12,
  node_types: ["LoadImage", "KSampler", "SaveVideo"],
  agent_enabled: false,
};

const IMPORTED_ROW = {
  id: "imported_flow",
  name: "imported_flow",
  title: "导入的工作流",
  source: "local",
  node_count: 3,
  node_types: ["KSampler"],
  agent_enabled: false,
};

const IMPORT_FILE_NAME = "my_flow.json";

/**
 * 上传体＝**真提交格式**的最小样本（顶层是「节点 id → 节点对象」，每格带非空 `class_type`）。
 * Why 不再用 `{"workflow": {}}`：真服务 `import_workflow_route` 的 `_require_submission_format`
 * 会按 400 `INVALID_WORKFLOW_UPLOAD` 拒掉它（界面格式/包装体都不是提交格式）——旧夹具
 * 让"导入成功"这条链建立在一个真服务不会收的文件上（B-3 假绿）。
 */
const VALID_IMPORT_BODY = JSON.stringify({ "1": { class_type: "KSampler", inputs: {} } });

interface BootResult {
  backend: MockBackend;
  importedFileName: () => string;
  imported: () => boolean;
}

function boot(): BootResult {
  window.location.hash = "#/home";
  let imported = false;
  let importedFileName = "";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    {
      method: "GET",
      path: "/api/comfyui/workflows",
      // 重拉那一发要能看见新行：imported 之后列表多一条。
      respond: () => ({ workflows: imported ? [IMPORTED_ROW, WORKFLOW_ROW] : [WORKFLOW_ROW] }),
    },
    {
      method: "POST",
      path: "/api/comfyui/workflows/import",
      respond: (init) => {
        const form = init?.body;
        if (form instanceof FormData) {
          const file = form.get("file");
          // ② 现场取证：multipart 字段名必须是 `file`，文件名逐字（不是 "blob"／丢失原名）。
          if (file instanceof File) importedFileName = file.name;
        }
        imported = true;
        return { workflow: IMPORTED_ROW };
      },
    },
  ]);
  render(<App />);
  return { backend, importedFileName: () => importedFileName, imported: () => imported };
}

/** 首页 → 侧栏「流程库」→ 行上屏（同 W-02／W-04／W-05 的入口写法）。 */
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

describe("哨兵 W-01 · 导入工作流", () => {
  it("①③ 选文件 ⇒ notice「工作流已导入」⇒ 列表重拉出现新行", async () => {
    boot();
    await enterWorkflows();

    const file = new File([VALID_IMPORT_BODY], IMPORT_FILE_NAME, { type: "application/json" });
    fireEvent.change(byTestId("comfyui-library-import-input"), { target: { files: [file] } });

    await waitFor(() =>
      expect(byTestId("comfyui-library-notice").textContent).toContain("工作流已导入"),
    );
    // ③ 新行来自重拉的 GET（respond 闭包在 imported 后多回一条）。
    await waitFor(() =>
      expect(document.body.textContent ?? "").toContain(IMPORTED_ROW.title),
    );
  });

  it("② 请求对：POST …/import，multipart 字段名 file、文件名逐字", async () => {
    const result = boot();
    await enterWorkflows();

    const file = new File([VALID_IMPORT_BODY], IMPORT_FILE_NAME, { type: "application/json" });
    fireEvent.change(byTestId("comfyui-library-import-input"), { target: { files: [file] } });

    // ★ 夹具必须是**真提交格式**：真服务只收「节点 id → 带 class_type 的节点对象」。
    //   这一句让"换回包装体/界面格式"当场红（B-3 的刀打在这里）。
    const uploaded = JSON.parse(await file.text()) as Record<string, unknown>;
    expect("workflow" in uploaded).toBe(false);
    for (const node of Object.values(uploaded)) {
      expect(typeof (node as { class_type?: unknown }).class_type).toBe("string");
    }

    await waitFor(() => expect(result.imported()).toBe(true));
    // ★ 只数 POST：页面现在还会 GET `…/workflows/<id>/export` 读工作流本体，
    //   而导入行 id（imported_flow）里正好含 "import" 这一段——按方法收窄才数得对。
    const imports = result.backend
      .callsTo("/api/comfyui/workflows/import")
      .filter((call) => call.method === "POST");
    expect(imports.length).toBe(1);
    expect(imports[0]?.method).toBe("POST");
    expect(result.importedFileName()).toBe(IMPORT_FILE_NAME);
  });
});
