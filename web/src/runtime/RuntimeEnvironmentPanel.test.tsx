/** 运行时环境面板（设计 §0/§6；产品未落地 ⇒ 红）。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { RuntimeEnvironmentPanel } from "./RuntimeEnvironmentPanel";
import type { RuntimeClient } from "./runtimeApi";
import {
  RUNTIME_INSTALL_LABEL,
  RUNTIME_OWNED_EXTERNAL,
  RUNTIME_PANEL_TITLE,
  RUNTIME_STATE_LABELS,
  RUNTIME_STOP_LABEL,
  type RuntimeOperation,
  type RuntimeStatus,
} from "./runtimeConstants";

afterEach(() => cleanup());

function status(overrides: Partial<RuntimeStatus> = {}): RuntimeStatus {
  return {
    schemaVersion: 1,
    state: "not-installed",
    installed: false,
    operation: null,
    paths: {
      installRoot: null,
      venvHome: null,
      manifestPath: null,
      controlRoot: null,
      logsDir: null,
      logPath: null,
    },
    process: { pid: null, baseUrl: null, owned: false, recovered: false },
    health: { ok: false, detail: null },
    generation: { baseUrl: null },
    error: null,
    updatedAt: "2026-10-22T00:00:00.000Z",
    ...overrides,
  };
}

function makeClient(overrides: Partial<RuntimeClient> = {}): RuntimeClient {
  return {
    getStatus: vi.fn(async () => status()),
    install: vi.fn(async () => ({ operationId: "op-install" })),
    start: vi.fn(async () => ({ operationId: "op-start" })),
    stop: vi.fn(async () => ({ operationId: "op-stop" })),
    ...overrides,
  };
}

describe("RuntimeEnvironmentPanel", () => {
  it("未安装：显示「运行环境」与「安装运行环境」，不自动安装", async () => {
    const client = makeClient();
    render(<RuntimeEnvironmentPanel client={client} />);
    expect(await screen.findByText(RUNTIME_PANEL_TITLE)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: RUNTIME_INSTALL_LABEL }),
    ).toBeInTheDocument();
    expect(client.install).not.toHaveBeenCalled();
  });

  it("点安装：调用 install，界面进入安装中", async () => {
    let statusCalls = 0;
    const client = makeClient({
      getStatus: vi.fn(async () => {
        statusCalls += 1;
        return statusCalls === 1
          ? status()
          : status({
              state: "installing",
              installed: false,
              operation: {
                id: "op-install",
                bundle: null,
                phase: "downloading",
                progress: null,
              },
            });
      }),
    });
    render(<RuntimeEnvironmentPanel client={client} />);
    fireEvent.click(
      await screen.findByRole("button", { name: RUNTIME_INSTALL_LABEL }),
    );
    await waitFor(() => expect(client.install).toHaveBeenCalledTimes(1));
    expect(
      await screen.findByText(RUNTIME_STATE_LABELS.installing),
    ).toBeInTheDocument();
  });

  it("running：显示已运行与停止钮", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () =>
        status({
          state: "running",
          installed: true,
          process: {
            pid: 4242,
            baseUrl: "http://127.0.0.1:18188",
            owned: true,
            recovered: false,
          },
          health: { ok: true, detail: null },
        }),
      ),
    });
    render(<RuntimeEnvironmentPanel client={client} />);
    expect(
      await screen.findByText(RUNTIME_STATE_LABELS.running),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: RUNTIME_STOP_LABEL }),
    ).toBeInTheDocument();
  });

  it("owned=false：显示「外部实例，无法停止」，不提供停止钮、不调 stop", async () => {
    const client = makeClient({
      getStatus: vi.fn(async () =>
        status({
          state: "running",
          installed: true,
          process: {
            pid: 4242,
            baseUrl: "http://127.0.0.1:18188",
            owned: false,
            recovered: true,
          },
          health: { ok: true, detail: null },
        }),
      ),
    });
    render(<RuntimeEnvironmentPanel client={client} />);
    expect(await screen.findByText(RUNTIME_OWNED_EXTERNAL)).toBeInTheDocument();
    // 按钮仍在但禁用（产品设计：external 可查看，不能停止）。
    expect(
      screen.getByRole("button", { name: RUNTIME_STOP_LABEL }),
    ).toBeDisabled();
    expect(client.stop).not.toHaveBeenCalled();
  });
});

/** P-221：进度只认 `operation.progress`，不跟单一 phase 绑死（H1 后下载完会切 extracting）。 */
function operation(overrides: Partial<RuntimeOperation> = {}): RuntimeOperation {
  return {
    id: "op-install",
    bundle: null,
    phase: "downloading",
    progress: 0.25,
    downloadedBytes: null,
    totalBytes: null,
    ...overrides,
  };
}

describe("RuntimeEnvironmentPanel · P-221 进度 phase 门", () => {
  function renderWithOperation(next: RuntimeStatus) {
    const client = makeClient({ getStatus: vi.fn(async () => next) });
    render(<RuntimeEnvironmentPanel client={client} />);
    return client;
  }

  it("downloading：进度条与阶段文案可见", async () => {
    renderWithOperation(
      status({
        state: "installing",
        operation: operation({ phase: "downloading", progress: 0.25 }),
      }),
    );

    expect(await screen.findByTestId("runtime-progress")).toBeVisible();
    expect(screen.getByTestId("runtime-progress-text")).toHaveTextContent("25%");
    expect(screen.getByTestId("runtime-phase")).toHaveTextContent("下载安装包");
  });

  it("extracting：解压阶段进度条仍可见（不因 phase 变化消失）", async () => {
    renderWithOperation(
      status({
        state: "installing",
        operation: operation({ phase: "extracting", progress: 0.45 }),
      }),
    );

    expect(await screen.findByTestId("runtime-progress")).toBeVisible();
    expect(screen.getByTestId("runtime-progress-text")).toHaveTextContent("45%");
    expect(screen.getByTestId("runtime-phase")).toHaveTextContent("解压安装包");
  });

  it("failed：显示最后进度、阶段与错误码（错误码只一处）", async () => {
    renderWithOperation(
      status({
        state: "failed",
        operation: operation({ phase: "failed", progress: 0.45 }),
        error: {
          code: "missing-comfyui-dir",
          message: "安装包结构不完整",
          retryable: false,
          phase: "failed",
        },
      }),
    );

    expect(await screen.findByTestId("runtime-error-code")).toHaveTextContent(
      "missing-comfyui-dir",
    );
    expect(screen.getByTestId("runtime-progress")).toBeVisible();
    expect(screen.getByTestId("runtime-progress-text")).toHaveTextContent("45%");
    expect(screen.getByTestId("runtime-phase")).toHaveTextContent("失败");
    // 错误码只在 RuntimeErrorCard 一处；操作卡不重复错误文案。
    expect(screen.getAllByText(/missing-comfyui-dir/)).toHaveLength(1);
  });
});
