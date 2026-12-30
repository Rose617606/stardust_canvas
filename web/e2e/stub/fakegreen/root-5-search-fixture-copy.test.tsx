/**
 * 回归钉 · 根因 ⑤「夹具文案冒充服务文案」—— 1 条。
 *
 * ## 依据（逐字来自审计报告）
 * 替身一致性扫描报告（2026-10-17，不入本仓）§5.2 根因表：
 * > 「夹具文案冒充服务文案｜**1**｜`CanvasSearchOverlay:195`」
 *
 * 代表条目（§4.1 A-13，逐字）：
 * > 「`web/src/search/CanvasSearchOverlay.test.tsx:195`｜500 `{code:"BOOM",message:"后端炸了"}`｜
 * > 真 500 体 `{code:<映射码>,message:str(error)}`（`http_errors.py`）；形状对，
 * > 夹具文案不是真服务会发的｜**咬**——断言 UI 显示"后端炸了"」
 *
 * 真契约坐标：`src/server/http_errors.py` 的 `error_response` 返回
 * `{"code": code, "message": str(error)}`；`code` 来自 `src/server/app.py` 的
 * `map_error_to_http`——通用异常落 `return 500, "INTERNAL_ERROR"`（本钉从后端源码
 * **现场读取这一行作锚**，免得"真实码"只是我随手挑的字符串）。`message` 是异常原句
 * （`str(error)`），不是产品措辞。
 *
 * ## 这条钉补的是哪一格
 * 既有失败传播/路标测试（`CanvasSearchOverlay.test.tsx:377-407`、`:626-634`）覆盖的是
 * 「哪一路挂了要出声」——但夹具用 `BOOM`／`后端炸了` 这种**真服务不会发的码与文案**。
 * 本钉换**真形状**（`INTERNAL_ERROR` ＋ 一条异常原句），并：
 * - 客户端层：断言 `CanvasSearchError.code/message` 逐字透传，且**不等于**旧夹具值；
 * - UI 层：真客户端 ＋ 真对话框，断言错误条显示的是**服务消息**，不是产品自造词。
 * 把夹具改回 `BOOM/后端炸了`，本钉当场红（见有牙记录）。
 *
 * ## 三断言
 * ① 点得到/可调用 —— `searchCanvasNodes` 可调用；对话框输入框可敲字。
 * ② 请求对 —— `GET /api/canvas/search?query=乙&limit=20`。
 * ③ 结果可见/该红的形状 —— 客户端抛 `CanvasSearchError`（500＋`INTERNAL_ERROR`＋
 *    异常原句）；UI 错误条逐字 `搜索失败（画布搜索）：<异常原句>`；不等于旧夹具
 *    `BOOM`／`后端炸了`。
 *
 * 覆盖面：搜索画布那一路的 500 体读取 ＋ 对话框错误条上屏。
 * 不覆盖面：另外三条搜索路（workspace/files/projects）与真机布局；不在本根因内。
 *
 * ## 有牙记录（刀）
 * 刀（中·改 mock 返回）：把 500 体改回旧夹具 `{code:"BOOM",message:"后端炸了"}`
 *   ⇒ 客户端 `code/message` 断言与 UI 错误条断言同时红
 *   （逐字 `expected 'BOOM' to be 'INTERNAL_ERROR'`／错误条含"后端炸了"）。
 *   日志与恢复 sha256 见回传消息。
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { CanvasSearchDialog } from "@/search/CanvasSearchDialog";
import { CanvasSearchError, searchCanvasNodes } from "@/search/canvasSearchClient";
import { buildCanvasResult } from "@/search/searchResults";
import { tagSearchLeg } from "@/search/searchLegs";

/** jsdom 缺 `scrollIntoView`（cmdk 选中项要用）——环境垫片，不是被测对象的替身。 */
Element.prototype.scrollIntoView = () => undefined;

const BASE_URL = "http://gateway.test";

/** `map_error_to_http` 的通用异常映射：`return 500, "INTERNAL_ERROR"`。 */
const REAL_INTERNAL_ERROR_CODE = "INTERNAL_ERROR";
/** `error_response` 的 message 是 `str(error)`——这里给一条真实异常会产出的原句。 */
const REAL_EXCEPTION_MESSAGE = "list index out of range";

/** 旧夹具（审计点名的"另一个世界"）——本钉显式断言结果不等于它。 */
const OLD_FIXTURE_CODE = "BOOM";
const OLD_FIXTURE_MESSAGE = "后端炸了";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** 真 500 体：`{code:<映射码>, message:str(error)}`（`http_errors.py`）。 */
function internalErrorResponse(): Response {
  return jsonResponse(500, {
    code: REAL_INTERNAL_ERROR_CODE,
    message: REAL_EXCEPTION_MESSAGE,
  });
}

interface RecordedCall {
  url: string;
  init: RequestInit;
}

function makeStub(): { fetchImpl: typeof fetch; calls: RecordedCall[] } {
  const calls: RecordedCall[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    calls.push({ url: String(input), init: init ?? {} });
    return internalErrorResponse();
  }) as typeof fetch;
  return { fetchImpl, calls };
}

afterEach(() => {
  cleanup();
});

describe("根因 ⑤ · 夹具文案冒充服务文案（canvas search 500）", () => {
  it("真 500 体（INTERNAL_ERROR＋异常原文）被客户端与错误条逐字带出；旧夹具 BOOM/后端炸了 被排除", async () => {
    // 现场锚：通用异常映射确实是 `INTERNAL_ERROR`（不是 BOOM）。
    // Why 用 cwd 而不是 import.meta.url：vitest 的 jsdom 环境把模块 URL 改写成非 file 协议
    // （实测 `fileURLToPath` 抛 `The URL must be of scheme file`）；本套件的跑法固定为
    // `cd <repo>/web && npx vitest run …`，cwd 的上一级就是后端根。
    const appPyPath = resolve(process.cwd(), "../src/server/app.py");
    const appPy = readFileSync(appPyPath, "utf8");
    expect(appPy).toContain('return 500, "INTERNAL_ERROR"');

    // ── 客户端层 ──────────────────────────────────────────────────────
    const clientStub = makeStub();
    // ① 可调用：发一次搜索。
    const caught = await searchCanvasNodes("乙", {
      baseUrl: BASE_URL,
      fetchImpl: clientStub.fetchImpl,
    }).catch((error: unknown) => error);

    // ② 请求对：GET /api/canvas/search，query/limit 两键。
    expect(clientStub.calls).toHaveLength(1);
    const requestUrl = new URL(clientStub.calls[0]?.url ?? "");
    expect(requestUrl.pathname).toBe("/api/canvas/search");
    expect(requestUrl.searchParams.get("query")).toBe("乙");
    expect(requestUrl.searchParams.get("limit")).toBe("20");
    expect(clientStub.calls[0]?.init.method ?? "GET").toBe("GET");

    // ③ 结果可见/该红的形状：真体制值逐字透传，且不是旧夹具值。
    if (!(caught instanceof CanvasSearchError)) {
      throw new Error(`预期 CanvasSearchError，实际是 ${String(caught)}`);
    }
    expect(caught.status).toBe(500);
    expect(caught.code).toBe(REAL_INTERNAL_ERROR_CODE);
    expect(caught.message).toBe(REAL_EXCEPTION_MESSAGE);
    expect(caught.code).not.toBe(OLD_FIXTURE_CODE);
    expect(caught.message).not.toBe(OLD_FIXTURE_MESSAGE);

    // ── UI 层：真客户端 ＋ 真对话框 ──────────────────────────────────
    const uiStub = makeStub();
    render(
      <CanvasSearchDialog
        runSearch={(query, signal) =>
          tagSearchLeg("canvas", async () => {
            const matches = await searchCanvasNodes(query, {
              baseUrl: BASE_URL,
              fetchImpl: uiStub.fetchImpl,
              signal,
            });
            return matches.map(buildCanvasResult);
          })
        }
        onClose={() => undefined}
        onNavigateNode={() => undefined}
        onNavigateFile={() => undefined}
      />,
    );

    // ① 点得到：输入框可敲字（防抖后发请求）。
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    // ③ 结果可见：错误条显示服务消息原句，而不是自造的产品措辞。
    const alert = await screen.findByRole("alert", {}, { timeout: 3_000 });
    expect(alert.textContent ?? "").toContain(
      `搜索失败（画布搜索）：${REAL_EXCEPTION_MESSAGE}`,
    );
    expect(alert.textContent ?? "").not.toContain(OLD_FIXTURE_MESSAGE);
  });
});
