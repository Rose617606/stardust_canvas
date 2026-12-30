/** 工作流页（原「流程库」，2026-10-30 改名）—— 钉的是**页这一层**：谁在哪儿、选中怎么串、注入怎么走。
 *
 * ★ 面板一律打桩：本件测的是页（两栏的位序与同一份选中状态，以及「编辑/加工」进页内加工面）；
 *   面板自己的行为归 `ComfyUiLibraryPanel.test.tsx` ／ `ComfyUiWorkflowWorkbench.test.tsx`。
 * ★ 证不了的：1024 下两栏挤不挤、抽屉滑出观感——布局归真机截图。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect, useRef } from "react";

import { WorkflowsPage, type WorkflowsPageClients } from "./WorkflowsPage";

const libraryPanelSpy = vi.fn();

/** 打桩面板：真面板会「拉完清单回传 onListed」——桩也必须演这一步，否则页面拿不到 id。 */
vi.mock("../../comfyui/ComfyUiLibraryPanel", () => ({
  ComfyUiLibraryPanel: (props: {
    profiles: Record<string, unknown>;
    modelStatus: unknown;
    environment: unknown;
    onUsed: (row: { id: string }) => void;
    onListed: (rows: readonly unknown[]) => void;
    onStartRuntime?: () => Promise<{ ok: boolean }>;
    onCardOverrideChange?: (workflowId: string, key: string, value: string | boolean) => void;
    manifestParamKeys?: Record<string, readonly string[]>;
  }) => {
    libraryPanelSpy(props);
    const announced = useRef(false);
    useEffect(() => {
      if (announced.current) return;
      announced.current = true;
      props.onListed([{ id: "h3_t2v" }]);
      // Why 只报一次：真面板在 `reload` 后回传，`reload` 只在 client 变化时重跑。
    }, [props]);
    return (
      <div data-testid="panel-workflow-library">
        <button type="button" data-testid="mock-use" onClick={() => props.onUsed({ id: "h3_t2v" })}>
          在画布使用
        </button>
        <button
          type="button"
          data-testid="mock-start-runtime"
          onClick={() => void props.onStartRuntime?.()}
        >
          启动 ComfyUI
        </button>
        <button
          type="button"
          data-testid="mock-override"
          onClick={() => props.onCardOverrideChange?.("h3_t2v", "selector.aspect_ratio", "1:1")}
        >
          改参数
        </button>
      </div>
    );
  },
}));

vi.mock("../../comfyui/ComfyUiRunConsolePanel", () => ({
  ComfyUiRunConsolePanel: (props: {
    selectedId: string;
    onSelect?: (workflowId: string) => void;
    seedOverrides?: Record<string, string | boolean>;
  }) => (
    <div
      data-testid="panel-run-console"
      data-selected={props.selectedId}
      data-seed={JSON.stringify(props.seedOverrides ?? null)}
    >
      <button type="button" data-testid="mock-run-select" onClick={() => props.onSelect?.("h3_t2v")}>
        选
      </button>
    </div>
  ),
}));

afterEach(() => {
  cleanup();
  libraryPanelSpy.mockClear();
});

function fakeClients(overrides: Partial<WorkflowsPageClients> = {}): WorkflowsPageClients {
  return {
    library: {
      listWorkflows: vi.fn(async () => [
        {
          id: "h3_t2v",
          name: "h3_t2v",
          title: "H3 文生视频",
          source: "user",
          node_count: 3,
          node_types: ["X"],
          agent_enabled: true,
        },
      ]),
      getWorkflow: vi.fn(),
      exportWorkflowUrl: vi.fn((id: string) => `http://gw/${id}/export`),
      fetchWorkflowGraph: vi.fn(async () => ({
        a: { class_type: "UNETLoader", inputs: { unet_name: "a.safetensors" } },
        b: { class_type: "SaveImage", inputs: { images: ["a", 0] } },
      })),
      setAgentAccess: vi.fn(),
      setWorkflowMetadata: vi.fn(),
      deleteWorkflow: vi.fn(),
      importWorkflow: vi.fn(),
      preflight: vi.fn(),
      openWorkflow: vi.fn(),
      clearDeletedBindings: vi.fn(),
      listManifestParamKeys: vi.fn(async () => ({
        workflows: [{ id: "h3_t2v", params: ["aspect_ratio", "seed"] }],
      })),
    } as unknown as WorkflowsPageClients["library"],
    run: {} as WorkflowsPageClients["run"],
    modelPacks: {
      getStatus: vi.fn(async () => ({ packs: [] })),
      install: vi.fn(),
      cancel: vi.fn(),
    } as unknown as WorkflowsPageClients["modelPacks"],
    environment: { getReport: vi.fn() } as unknown as WorkflowsPageClients["environment"],
    runtime: {
      getStatus: vi.fn(async () => ({ state: "running" })),
      install: vi.fn(),
      start: vi.fn(async () => ({ operationId: "op-1", state: null })),
      stop: vi.fn(),
    } as unknown as WorkflowsPageClients["runtime"],
    ...overrides,
  };
}

describe("WorkflowsPage", () => {
  it("页头写着「工作流」（不再是「流程库」）＋一句这页干什么", () => {
    render(<WorkflowsPage clients={fakeClients()} />);
    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading).toHaveTextContent("工作流");
    expect(heading.textContent).not.toContain("流程库");
    expect(screen.getByText(/可以调整哪些参数/)).toBeInTheDocument();
  });

  it("★ 两栏同时挂载（不是页签），左库右用（DOM 序）", () => {
    render(<WorkflowsPage clients={fakeClients()} />);
    const left = screen.getByTestId("panel-workflow-library");
    const right = screen.getByTestId("panel-run-console");
    expect(left).toBeInTheDocument();
    expect(right).toBeInTheDocument();
    expect(left.compareDocumentPosition(right) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("★ 两栏都在页面主体里、不在对话框里", () => {
    render(<WorkflowsPage clients={fakeClients()} />);
    for (const testId of ["panel-workflow-library", "panel-run-console"]) {
      expect(screen.getByTestId(testId).closest('[data-shell-page="workflows"]'), testId).not.toBeNull();
    }
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("★ 货单参数名批量取一次，喂给左栏（卡片据此只画 manifest 真有的）", async () => {
    const clients = fakeClients();
    render(<WorkflowsPage clients={clients} />);
    await waitFor(() => expect(clients.library.listManifestParamKeys).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      const props = libraryPanelSpy.mock.calls.at(-1)?.[0] as {
        manifestParamKeys?: Record<string, readonly string[]>;
      };
      expect(props.manifestParamKeys).toEqual({ h3_t2v: ["aspect_ratio", "seed"] });
    });
  });

  it("★ 卡片上改的高频参数会喂给右栏试跑（seedOverrides）", async () => {
    render(<WorkflowsPage clients={fakeClients()} />);
    fireEvent.click(screen.getByTestId("mock-run-select"));
    fireEvent.click(screen.getByTestId("mock-override"));
    await waitFor(() =>
      expect(screen.getByTestId("panel-run-console").getAttribute("data-seed")).toContain(
        "selector.aspect_ratio",
      ),
    );
  });

  it("★ ComfyUI 未运行时：页面给的启动入口是真启动＋轮询到 running", async () => {
    const clients = fakeClients();
    render(<WorkflowsPage clients={clients} />);
    fireEvent.click(screen.getByTestId("mock-start-runtime"));
    await waitFor(() => expect(clients.runtime.start).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(clients.runtime.getStatus).toHaveBeenCalled());
  });

  it("左栏一列出清单，页面就给每条拉画像（真接口：读图），并把结果喂给两栏", async () => {
    const clients = fakeClients();
    render(<WorkflowsPage clients={clients} />);
    await waitFor(() => expect(clients.library.fetchWorkflowGraph).toHaveBeenCalledWith("h3_t2v"));
    await waitFor(() => {
      const props = libraryPanelSpy.mock.calls.at(-1)?.[0] as {
        profiles: Record<string, { status: string }>;
      };
      expect(props.profiles.h3_t2v?.status).toBe("ready");
    });
  });

  it("画像认不出形状：该条状态带 unreadable（卡片据此挂「未验证」）", async () => {
    const clients = fakeClients({
      library: {
        ...fakeClients().library,
        // 形状读不出（不是提交格式的节点表）⇒ 画像为 null。
        fetchWorkflowGraph: vi.fn(async () => ({ a: "不是节点" })),
      } as unknown as WorkflowsPageClients["library"],
    });
    render(<WorkflowsPage clients={clients} />);
    await waitFor(() => {
      const props = libraryPanelSpy.mock.calls.at(-1)?.[0] as {
        profiles: Record<string, { status: string; unreadable?: boolean }>;
      };
      expect(props.profiles.h3_t2v?.status).toBe("failed");
      expect(props.profiles.h3_t2v?.unreadable).toBe(true);
    });
  });

  it("画像拉不下来（接口失败）：failed 但不带 unreadable（不冒称「认不出」）", async () => {
    const clients = fakeClients({
      library: {
        ...fakeClients().library,
        fetchWorkflowGraph: vi.fn(async () => {
          throw new Error("gateway down");
        }),
      } as unknown as WorkflowsPageClients["library"],
    });
    render(<WorkflowsPage clients={clients} />);
    await waitFor(() => {
      const props = libraryPanelSpy.mock.calls.at(-1)?.[0] as {
        profiles: Record<string, { status: string; unreadable?: boolean }>;
      };
      expect(props.profiles.h3_t2v?.status).toBe("failed");
      expect(props.profiles.h3_t2v?.unreadable).toBeUndefined();
    });
  });

  it("模型包状态：页面级拉一次，喂给两栏（卡片、抽屉、右栏同一份快照）", async () => {
    const clients = fakeClients();
    render(<WorkflowsPage clients={clients} />);
    await waitFor(() => expect(clients.modelPacks.getStatus).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      const props = libraryPanelSpy.mock.calls.at(-1)?.[0] as { modelStatus: unknown };
      expect(props.modelStatus).not.toBeNull();
    });
  });

  it("模型包读不到：页面不炸，左栏拿到 null（＝状态未知）", async () => {
    const clients = fakeClients({
      modelPacks: {
        getStatus: vi.fn(async () => {
          throw new Error("gateway down");
        }),
        install: vi.fn(),
        cancel: vi.fn(),
      } as unknown as WorkflowsPageClients["modelPacks"],
    });
    render(<WorkflowsPage clients={clients} />);
    await waitFor(() => expect(clients.modelPacks.getStatus).toHaveBeenCalled());
    await waitFor(() => {
      const props = libraryPanelSpy.mock.calls.at(-1)?.[0] as { modelStatus: unknown };
      expect(props.modelStatus).toBeNull();
    });
  });
});
