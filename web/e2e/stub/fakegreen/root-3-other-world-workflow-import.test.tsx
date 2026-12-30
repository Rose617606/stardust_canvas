/**
 * 回归钉 · 根因 ③「'另一世界'的业务成功/失败」—— 7 条。
 *
 * ## 依据（逐字来自审计报告）
 * 替身一致性扫描报告（2026-10-17，不入本仓）§5.2 根因表：
 * > 「"另一世界"的业务成功/失败｜**7**｜workflows-import／preflight／B-1~B-5」
 *
 * 代表条目（§2.1 S-1，逐字）：
 * > 「`web/e2e/stub/workflows-import.test.tsx:87-100`（上传体见 `:129`／`:145`）｜
 * > `POST /api/comfyui/workflows/import` → **200** `{workflow: IMPORTED_ROW}`；
 * > 上传文件内容 `{"workflow": {}}`｜**400** `{"code":"INVALID_WORKFLOW_UPLOAD",
 * > "message":"workflow JSON must be a ComfyUI submission-format graph (top-level node ids,
 * > each with class_type)"}`——`comfyui_workflows.py` 调 `_require_submission_format`；
 * > 闸在 `src/engines/workflow_library.py`：顶层成员 `workflow` 是 `{}`，`class_type` 缺席
 * > ⇒ `_fail`｜**状态级假绿**（测试断言「工作流已导入」＋列表出新行，真服务会走 400）」
 *
 * 真契约坐标：`src/server/routers/comfyui_workflows.py` 的
 * `WORKFLOW_FORMAT_INVALID_MESSAGE`／`INVALID_WORKFLOW_UPLOAD_CODE` 与导入路由；
 * 格式闸 `src/engines/workflow_library.py` 的 `_require_submission_format`
 * （顶层每个成员必须是带非空 `class_type` 的节点对象）。
 *
 * ## 这条钉补的是哪一格
 * 现有 `workflows-import.test.tsx` 覆盖的是**成功档**，但它的替身正好是审计点名的
 * 「另一世界」：用 `{"workflow": {}}` 这个真服务必拒的文件，mock 回 200。
 * 本钉不重复成功档——用**同一个文件**、把替身改成**执行真格式闸**的契约替身，
 * 断言 UI 走失败分支：`role=alert`「导入工作流失败：…真文案」，且**不出现**
 * 「工作流已导入」、**不重拉列表**。把 mock 改回 200，本钉当场红（见有牙记录）。
 *
 * ## 三断言
 * ① 点得到 —— 流程库面板挂载、导入 input 在，`change` 事件可执行。
 * ② 请求对 —— `POST /api/comfyui/workflows/import`；multipart 字段名 `file`、
 *    文件名逐字 `my_flow.json`。
 * ③ 结果可见/该红的形状 —— `role=alert` 显示真服务 400 文案；无成功 notice；列表只在
 *    挂载时拉过一次（失败不重拉）。
 *
 * 覆盖面：导入失败档 ＋ 格式闸语义 ＋ 上传体字段名。
 * 不覆盖面：成功档（已由 `workflows-import.test.tsx` 覆盖，本钉不重复）；
 *   真机文件选择器、preflight/B-1~B-5 其余 6 条（同根因、另立条目，未在本钉重复）。
 *
 * ## 有牙记录（刀）
 * 刀（中·改 mock 返回）：把导入分支改回审计里的 `200 {workflow: IMPORTED_ROW}`
 *   ⇒ `waitFor(alert)` 超时红（逐字 `Unable to find … comfyui-library-error`），
 *   且成功 notice 会出现。日志与恢复 sha256 见回传消息。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ComfyUiLibraryPanel } from "@/comfyui/ComfyUiLibraryPanel";
import { createComfyUiLibraryClient } from "@/comfyui/comfyuiLibraryApi";
import type { ComfyUiWorkflowRow } from "@/comfyui/comfyuiLibraryConstants";

const BASE_URL = "http://gateway.test";
const WORKFLOWS_PATH = "/api/comfyui/workflows";
const IMPORT_PATH = "/api/comfyui/workflows/import";

/** `WORKFLOW_FORMAT_INVALID_MESSAGE`（`comfyui_workflows.py`），逐字。 */
const WORKFLOW_FORMAT_INVALID_MESSAGE =
  "workflow JSON must be a ComfyUI submission-format graph " +
  "(top-level node ids, each with class_type)";

const WORKFLOW_ROW: ComfyUiWorkflowRow = {
  id: "h3_t2v",
  name: "h3_t2v",
  title: "文生视频",
  source: "local",
  node_count: 12,
  node_types: ["LoadImage", "KSampler", "SaveVideo"],
  agent_enabled: false,
};

interface RecordedCall {
  method: string;
  url: string;
  fileName: string;
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** 真服务格式闸的最小等价物：顶层每个成员都得是带非空 `class_type` 的对象。 */
function isSubmissionFormat(payload: unknown): boolean {
  if (payload === null || typeof payload !== "object" || Array.isArray(payload)) return false;
  const members = Object.values(payload as Record<string, unknown>);
  if (members.length === 0) return false;
  return members.every((node) => {
    if (node === null || typeof node !== "object" || Array.isArray(node)) return false;
    const classType = (node as Record<string, unknown>).class_type;
    return typeof classType === "string" && classType.length > 0;
  });
}

/**
 * 契约执行型替身：
 * - GET 列表 ⇒ 200 `{workflows:[WORKFLOW_ROW]}`；
 * - POST 导入 ⇒ 读 multipart 里的文件、按真格式闸判；`{"workflow": {}}` ⇒ 400 真文案；
 *   合法提交格式 ⇒ 200 `{workflow: IMPORTED_ROW}`（成功档不在本钉断言范围）。
 */
function createContractServer(): {
  fetchImpl: typeof fetch;
  calls: RecordedCall[];
} {
  const calls: RecordedCall[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();

    if (method === "GET" && url.endsWith(WORKFLOWS_PATH)) {
      calls.push({ method, url, fileName: "" });
      return jsonResponse(200, { workflows: [WORKFLOW_ROW] });
    }

    if (method === "POST" && url.endsWith(IMPORT_PATH)) {
      let fileName = "";
      let valid = false;
      const body = init?.body;
      if (body instanceof FormData) {
        const file = body.get("file");
        if (file instanceof File) {
          fileName = file.name;
          try {
            valid = isSubmissionFormat(JSON.parse(await file.text()) as unknown);
          } catch {
            valid = false;
          }
        }
      }
      calls.push({ method, url, fileName });
      if (!valid) {
        return jsonResponse(400, {
          code: "INVALID_WORKFLOW_UPLOAD",
          message: WORKFLOW_FORMAT_INVALID_MESSAGE,
        });
      }
      return jsonResponse(200, { workflow: { ...WORKFLOW_ROW, id: "imported_flow" } });
    }

    return jsonResponse(404, { code: "MOCK_NO_ROUTE", message: `${method} ${url}` });
  }) as typeof fetch;
  return { fetchImpl, calls };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("根因 ③ · '另一世界'的业务成功/失败（workflows-import）", () => {
  it("用审计里那个必拒文件导入 ⇒ 真 400 文案上屏；不出现成功 notice、不重拉列表", async () => {
    const server = createContractServer();
    const client = createComfyUiLibraryClient({ baseUrl: BASE_URL, fetchImpl: server.fetchImpl });

    // ① 点得到：面板挂载后导入 input 在位。
    render(<ComfyUiLibraryPanel client={client} />);
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-card")).not.toBeNull());
    const importInput = screen.getByTestId("comfyui-library-import-input");

    // 审计里的同一个上传体：顶层 `workflow` 是 `{}`，缺 `class_type`。
    const file = new File(['{"workflow": {}}'], "my_flow.json", {
      type: "application/json",
    });
    fireEvent.change(importInput, { target: { files: [file] } });

    // ③ 结果可见/该红的形状：失败分支的 role=alert，文案逐字是真服务那句。
    const alert = await waitFor(() => screen.getByTestId("comfyui-library-error"));
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent ?? "").toContain(`导入工作流未成功：${WORKFLOW_FORMAT_INVALID_MESSAGE}`);

    // ③ 反例：不能出现成功 notice（旧替身的世界里它会出现）。
    expect(screen.queryByTestId("comfyui-library-notice")).toBeNull();

    // ② 请求对：POST 导入；multipart 字段名 `file`（否则这里拿不到文件名）＋文件名逐字。
    const importCalls = server.calls.filter((call) => call.method === "POST");
    expect(importCalls).toHaveLength(1);
    expect(importCalls[0]?.url).toBe(`${BASE_URL}${IMPORT_PATH}`);
    expect(importCalls[0]?.fileName).toBe("my_flow.json");

    // 失败后不重拉列表：GET 只有挂载时那一发。
    const listCalls = server.calls.filter((call) => call.method === "GET");
    expect(listCalls).toHaveLength(1);
  });
});
