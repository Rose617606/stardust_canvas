/** 说明书面板「导出诊断包」的行为契约（2026-10-17 前端按钮包）。
 *
 * 钉七件事：
 * ① 面板底部常驻一条操作区，按钮有可读名；
 * ② 点按钮 ⇒ 确认弹窗，说明写明"打包什么 / 不含什么"；
 * ③ 确认 ⇒ `POST /api/diagnostics/bundle`（无请求体）；加载中按钮 disabled ＋ 文案变化；
 * ④ 成功 ⇒ 路径 / 大小 / 生成时间 / 「复制路径」都在；
 * ⑤ 失败 ⇒ 后端 `{code, message}` 原样上屏（不静默）；
 * ⑥ 取消 ⇒ 一次请求都不发；
 * ⑦ 复制成功 / 失败的兜底提示（`navigator.clipboard` 在非安全上下文里会失败）。
 *
 * 夹具只换**网络边界**（全局 `fetch`）与剪贴板（jsdom 没有）；组件、portal、弹窗、
 * 状态机照走真代码。既有行为（常驻挂载 / Escape / 焦点释放）由
 * `HelpPanel.test.tsx` 继续钉住，本文件只补新增这一格。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { GATEWAY_PROXY_PATH } from "../canvas/constants";
import { DIAGNOSTICS_BUNDLE_PATH } from "../api/diagnosticsApi";
import { HelpPanel } from "./HelpPanel";

const EXPORT_SELECTOR = '[data-action-ui-id="help.diagnostics.export"]';
const CONFIRM_SELECTOR = '[data-action-ui-id="help.diagnostics.confirm"]';

const EXPECTED_URL = `${GATEWAY_PROXY_PATH}${DIAGNOSTICS_BUNDLE_PATH}`;
const BUNDLE_PATH =
  "C:\\Users\\tester\\AppData\\Roaming\\Stardust\\diagnostics\\bundle-20261017.zip";
const CREATED_AT = "2026-10-17T12:34:56Z";
const BUNDLE_BYTES = 2048;

const SUCCESS_BODY: Record<string, unknown> = {
  bundle_path: BUNDLE_PATH,
  bytes: BUNDLE_BYTES,
  created_at: CREATED_AT,
};

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolveFn, rejectFn) => {
    resolve = resolveFn;
    reject = rejectFn;
  });
  return { promise, resolve, reject };
}

/** `navigator.clipboard` 在 jsdom 里不存在（真机非安全上下文也可能没有）——按需装上 / 复原。 */
const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");

function stubClipboard(writeText: (text: string) => Promise<void>): void {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn(async () => jsonResponse(200, SUCCESS_BODY));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  if (originalClipboard) {
    Object.defineProperty(navigator, "clipboard", originalClipboard);
  } else {
    Reflect.deleteProperty(navigator, "clipboard");
  }
});

/** 打开确认弹窗（面板必须是开着的——关着时整棵子树 `inert`，点不动）。 */
function openConfirmDialog(onOpenChange: (open: boolean) => void = () => {}): void {
  render(<HelpPanel open onOpenChange={onOpenChange} />);
  fireEvent.click(document.querySelector(EXPORT_SELECTOR) as HTMLElement);
}

/** 走完一次成功的导出（回到弹窗"已生成"那一屏）。 */
async function exportSuccessfully(): Promise<void> {
  openConfirmDialog();
  fireEvent.click(await screen.findByRole("button", { name: "导出" }));
  await screen.findByText(new RegExp("bundle-20261017\\.zip"));
}

describe("导出诊断包：入口与确认", () => {
  it("面板底部有「导出诊断包」按钮（可读名 ＋ 本族埋点名）", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    const trigger = screen.getByRole("button", { name: "导出诊断包" });
    expect(trigger).not.toBeNull();
    expect(trigger.getAttribute("data-action-ui-id")).toBe("help.diagnostics.export");
  });

  it("点按钮 ⇒ 确认弹窗打开；说明写明打包范围与「不含」的东西", async () => {
    openConfirmDialog();
    const dialog = await screen.findByRole("dialog", { name: "导出诊断包" });
    expect(dialog.textContent).toContain("日志");
    expect(dialog.textContent).toContain("崩溃记录");
    expect(dialog.textContent).toContain("环境信息");
    expect(dialog.textContent).toContain("不含画布内容和素材");
  });

  it("取消 ⇒ 一次请求都不发，弹窗收起", async () => {
    openConfirmDialog();
    fireEvent.click(await screen.findByRole("button", { name: "取消" }));
    expect(fetchMock).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("导出诊断包：确认后的三态", () => {
  it("确认 ⇒ POST 正确 URL（无请求体）；加载中 disabled ＋ 文案变化", async () => {
    const gate = deferred<Response>();
    fetchMock.mockImplementation(() => gate.promise);
    openConfirmDialog();

    fireEvent.click(await screen.findByRole("button", { name: "导出" }));

    const confirm = document.querySelector(CONFIRM_SELECTOR) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    expect(confirm.textContent).toContain("导出中");

    gate.resolve(jsonResponse(200, SUCCESS_BODY));
    await screen.findByText(new RegExp("bundle-20261017\\.zip"));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(EXPECTED_URL);
    expect(init.method).toBe("POST");
    expect(init.body).toBeUndefined();
  });

  it("成功 ⇒ 路径（可选中）/ 文件大小 / 生成时间 / 复制按钮四件都在", async () => {
    await exportSuccessfully();

    expect(document.body.textContent).toContain(BUNDLE_PATH);
    expect(document.body.textContent).toContain("2.0 KB");
    expect(document.body.textContent).toContain(String(BUNDLE_BYTES));
    expect(document.body.textContent).toContain(CREATED_AT);
    expect(screen.getByRole("button", { name: "复制路径" })).not.toBeNull();
  });

  it("失败 ⇒ 显示后端 {code, message}，且确认钮回到可点（能重试）", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(500, {
        code: "DIAGNOSTICS_BUNDLE_FAILED",
        message: "打包失败：日志目录不可写",
      }),
    );
    openConfirmDialog();

    fireEvent.click(await screen.findByRole("button", { name: "导出" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("DIAGNOSTICS_BUNDLE_FAILED");
    expect(alert.textContent).toContain("打包失败：日志目录不可写");
    expect((document.querySelector(CONFIRM_SELECTOR) as HTMLButtonElement).disabled).toBe(false);
  });

  it("网络层失败（status 0）⇒ 显示「网络失败」与原因", async () => {
    fetchMock.mockRejectedValue(new Error("Failed to fetch"));
    openConfirmDialog();

    fireEvent.click(await screen.findByRole("button", { name: "导出" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("网络失败");
    expect(alert.textContent).toContain("Failed to fetch");
  });
});

describe("导出诊断包：复制路径", () => {
  it("复制成功 ⇒ 按钮变「已复制」", async () => {
    const writeText = vi.fn(async () => {});
    stubClipboard(writeText);
    await exportSuccessfully();

    fireEvent.click(screen.getByRole("button", { name: "复制路径" }));

    await screen.findByText("已复制");
    expect(writeText).toHaveBeenCalledWith(BUNDLE_PATH);
  });

  it("复制失败 ⇒ 「复制失败」＋ 手动复制的兜底提示（不许静默）", async () => {
    stubClipboard(vi.fn(async () => Promise.reject(new Error("denied"))));
    await exportSuccessfully();

    fireEvent.click(screen.getByRole("button", { name: "复制路径" }));

    await screen.findByText("复制失败");
    expect(document.body.textContent).toContain("手动选中");
  });
});

describe("与既有开合语义的边界", () => {
  it("弹窗开着时按 Escape：不把整块说明书收掉（Escape 归弹窗）", async () => {
    const onOpenChange = vi.fn();
    openConfirmDialog(onOpenChange);
    await screen.findByRole("dialog", { name: "导出诊断包" });

    fireEvent.keyDown(document.body, { key: "Escape" });

    expect(onOpenChange).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
