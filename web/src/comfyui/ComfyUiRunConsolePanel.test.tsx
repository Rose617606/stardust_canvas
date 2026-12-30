/** 使用工作流面板（P-306 产品化）—— 两层分别钉死：
 *
 * **产品层**（常显，不需要引擎）：选一条 → 这条要什么／能调什么／模型几装了几；
 * **手动试跑（高级）**（默认收起）：展开后才发 `draft-parameters`，引擎那套旋钮/上传/
 * 提交/状态/改图/登记/存件全部照旧可用。
 *
 * ★ 两条本批新增的**反向**判据（改坏了会红）：
 * ① 只选不展开 ⇒ **一次引擎请求都不发**（页面打开不该因为引擎没起而报错）；
 * ② 展开后选件 ⇒ 才拉草稿。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ComfyUiRunConsolePanel } from "./ComfyUiRunConsolePanel";
import { ComfyUiRunApiError, type ComfyUiRunClient } from "./comfyuiRunApi";
import { deriveWorkflowProfile, type WorkflowProfile } from "./workflowProfile";
import type { WorkflowProfileMap } from "./useWorkflowProfiles";
import type { ModelPackStatus } from "../modelPacks/modelPackConstants";

afterEach(cleanup);

const GRAPH = {
  unet: { class_type: "UNETLoader", inputs: { unet_name: "a.safetensors" } },
  clamp: { class_type: "CLIPTextEncode", inputs: { text: "海边的猫" } },
  save: { class_type: "SaveVideo", inputs: { video: ["unet", 0] } },
};

function profiles(): WorkflowProfileMap {
  const profile: WorkflowProfile | null = deriveWorkflowProfile(GRAPH);
  if (profile === null) throw new Error("样本图应当读得出画像");
  return { h3_t2v: { status: "ready", profile } };
}

function modelStatus(installed: boolean): ModelPackStatus {
  return {
    schemaVersion: 1,
    state: "installed",
    packs: [
      {
        id: "video",
        kind: "video",
        label: "视频 · H3",
        fileCount: 1,
        totalBytes: 10,
        installedBytes: 10,
        missingBytes: 0,
        installed,
        files: [
          {
            file: "a.safetensors",
            targetSubdir: "diffusion_models",
            relativePath: null,
            sizeBytes: 10,
            installed,
            bytesOnDisk: 10,
            partialBytes: 0,
            license: "H3 Community License",
            sha256: null,
            error: null,
          },
        ],
      },
    ],
    totalBytes: 10,
    installedBytes: 10,
    missingBytes: 0,
    operation: null,
    error: null,
    updatedAt: null,
  };
}

function row(overrides: Record<string, unknown> = {}) {
  return {
    id: "h3_t2v",
    name: "h3_t2v",
    title: "H3 文生视频",
    source: "user",
    node_count: 3,
    node_types: ["X"],
    agent_enabled: true,
    ...overrides,
  };
}

function draft(overrides: Record<string, unknown> = {}) {
  return {
    workflow_id: "h3_t2v",
    workflow_title: "H3 文生视频",
    source_sha256: "a".repeat(64),
    draft_parameters: [
      {
        node_id: "140:131",
        parameter: "prompt",
        label: "提示词",
        control: "textarea",
        value: "海边的猫",
      },
      {
        node_id: "3",
        parameter: "steps",
        label: "步数",
        control: "number",
        value: 20,
        min: 1,
        max: 50,
        integer: true,
      },
    ],
    ...overrides,
  };
}

function statusBody(overrides: Record<string, unknown> = {}) {
  return {
    batch_id: "t-1",
    workflow_id: "h3_t2v",
    source_node_id: "",
    status: "running",
    terminal: false,
    requested_count: 1,
    submitted_count: 1,
    queued_count: 0,
    running_count: 1,
    materializing_count: 0,
    succeeded_count: 0,
    failed_count: 0,
    completed_count: 0,
    elapsed_ms: 1000,
    revision: 5,
    has_temporary_inputs: false,
    requires_workflow_save: false,
    runs: [],
    output_paths: [],
    output_node_ids: [],
    ...overrides,
  };
}

function fakeClient(overrides: Partial<ComfyUiRunClient> = {}): ComfyUiRunClient {
  return {
    listWorkflows: vi.fn(async () => [row()]),
    draftParameters: vi.fn(async () => draft()),
    importInput: vi.fn(async () => ({
      filename: "hub-abc-ref.png",
      media_kind: "image",
      workspace_path: "ref.png",
    })),
    runWorkflow: vi.fn(async () => ({ ok: true, task_id: "t-1" })),
    runStatus: vi.fn(async () => statusBody()),
    dependencies: vi.fn(async () => ({ workflow_id: "h3_t2v", models: [] })),
    nodeWorkflow: vi.fn(async () => ({
      id: "h3_t2v",
      name: "h3_t2v",
      title: "H3 文生视频",
      source: "user",
      node_count: 3,
      node_types: ["X"],
      inputs: [],
      outputs: [],
      link_count: 0,
      source_node_id: "n-1",
      effective_source: "node_draft",
      source_sha256: "b".repeat(64),
      current_workflow_id: "h3_t2v",
      state: "saved",
      has_unsaved_changes: false,
    })),
    registerRun: vi.fn(async () => ({
      prompt_id: "p-1",
      registered: true,
      summary: { queuedCount: 1, runningCount: 0 },
    })),
    editWorkflow: vi.fn(async () => ({
      saved: true,
      workflow_id: "h3_t2v",
      source_sha256: "c".repeat(64),
      operations_applied: 1,
      issues: [],
    })),
    saveNodeWorkflow: vi.fn(async () => ({
      saved: true,
      mode: "save" as const,
      workflow_id: "h3_t2v",
      source_node_id: "n-1",
      source_sha256: "d".repeat(64),
    })),
    saveRunWorkflow: vi.fn(async () => ({
      saved: true,
      mode: "copy" as const,
      source_run_id: "t-1",
      source_workflow_id: "h3_t2v",
      workflow_id: "h3_t2v-copy",
    })),
    ...overrides,
  };
}

/** 打开「手动试跑（高级）」这一折（`<details>`）。 */
function openAdvanced(): void {
  const summary = screen.getByTestId("comfyui-run-advanced-summary");
  fireEvent.click(summary);
}

/** 展开高级 → 选件 → 等草稿面（引擎那一层的入口）。 */
async function pickWorkflow(client: ComfyUiRunClient) {
  render(<ComfyUiRunConsolePanel client={client} profiles={profiles()} modelStatus={modelStatus(true)} />);
  await waitFor(() => expect(screen.getByRole("option", { name: "H3 文生视频" })).toBeInTheDocument());
  openAdvanced();
  fireEvent.change(screen.getByTestId("comfyui-run-picker"), { target: { value: "h3_t2v" } });
  await waitFor(() => expect(client.draftParameters).toHaveBeenCalledWith("h3_t2v"));
  await waitFor(() => expect(screen.getByTestId("comfyui-run-params")).toBeInTheDocument());
}

describe("ComfyUiRunConsolePanel：产品层（不碰引擎）", () => {
  it("没选中：给一句怎么开始（从左侧选择后可试跑；编辑走「在 ComfyUI 编辑」）", async () => {
    const client = fakeClient();
    render(<ComfyUiRunConsolePanel client={client} />);
    expect(await screen.findByTestId("comfyui-run-empty")).toHaveTextContent(
      "从左侧选择一条工作流后可在这里试跑（执行）；要改参数或结构，点卡片上的「在 ComfyUI 编辑」（编辑）。",
    );
    expect(screen.getByText("先看这条工作流要什么、能不能用；要拧旋钮再展开高级")).toBeInTheDocument();
  });

  it("★ 只选不展开：产品层答三问，**一次引擎请求都不发**", async () => {
    const client = fakeClient();
    render(
      <ComfyUiRunConsolePanel client={client} profiles={profiles()} modelStatus={modelStatus(true)} />,
    );
    await waitFor(() => expect(screen.getByRole("option", { name: "H3 文生视频" })).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("comfyui-run-picker"), { target: { value: "h3_t2v" } });
    // 产品层：能调什么（人话）＋要准备什么＋模型就绪度
    expect(screen.getByTestId("comfyui-run-profile").textContent).toContain("提示词");
    expect(screen.getByTestId("comfyui-run-profile").textContent).toContain("海边的猫");
    expect(screen.getByTestId("comfyui-run-profile-needs").textContent).toContain("只要一段文字提示");
    expect(screen.getByTestId("comfyui-run-profile-models").textContent).toBe("模型 1/1 已装");
    // ★ 反向判据：折叠着就不发 draft-parameters（引擎没起也不该在这里报错）
    expect(client.draftParameters).not.toHaveBeenCalled();
  });

  it("缺模型：产品层给「还差 N 个」＋「去模型台」", async () => {
    render(
      <ComfyUiRunConsolePanel
        client={fakeClient()}
        profiles={profiles()}
        modelStatus={modelStatus(false)}
      />,
    );
    await waitFor(() => expect(screen.getByRole("option", { name: "H3 文生视频" })).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("comfyui-run-picker"), { target: { value: "h3_t2v" } });
    expect(screen.getByTestId("comfyui-run-profile-models").textContent).toBe("模型 0/1 已装");
    expect(screen.getByTestId("comfyui-run-profile-goto-models")).toHaveAttribute("href", "#/models");
  });

  it("产品层「放到画布」真调 onUse（成功不吭声）＋导出链接照注入走", async () => {
    const onUse = vi.fn(async () => null);
    render(
      <ComfyUiRunConsolePanel
        client={fakeClient()}
        profiles={profiles()}
        modelStatus={modelStatus(true)}
        onUse={onUse}
        exportHref={(id) => `http://gw/x/${id}/export`}
      />,
    );
    await waitFor(() => expect(screen.getByRole("option", { name: "H3 文生视频" })).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("comfyui-run-picker"), { target: { value: "h3_t2v" } });
    fireEvent.click(screen.getByTestId("comfyui-run-profile-use"));
    await waitFor(() => expect(onUse).toHaveBeenCalledWith("h3_t2v"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByTestId("comfyui-run-profile-export")).toHaveAttribute(
      "href",
      "http://gw/x/h3_t2v/export",
    );
  });

  it("产品层「放到画布」失败：把人话照实上屏（不静默吞）", async () => {
    const onUse = vi.fn(async () => "添加工作流失败：绑定没生效");
    render(
      <ComfyUiRunConsolePanel client={fakeClient()} profiles={profiles()} modelStatus={modelStatus(true)} onUse={onUse} />,
    );
    await waitFor(() => expect(screen.getByRole("option", { name: "H3 文生视频" })).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("comfyui-run-picker"), { target: { value: "h3_t2v" } });
    fireEvent.click(screen.getByTestId("comfyui-run-profile-use"));
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("绑定没生效"),
    );
  });
});

describe("ComfyUiRunConsolePanel：手动试跑（高级）", () => {
  it("展开后选件才拉草稿，旋钮上屏（标签＋现值）", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    const params = screen.getByTestId("comfyui-run-params");
    expect(params.textContent).toContain("提示词");
    expect(params.textContent).toContain("步数");
    expect((screen.getByTestId("comfyui-run-param-140:131-prompt") as HTMLTextAreaElement).value).toBe(
      "海边的猫",
    );
  });

  it("旋钮改动 → 提交运行：overrides 键＝`<节点id>.<输入名>`（inject 键约定，实读）", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.change(screen.getByTestId("comfyui-run-param-140:131-prompt"), {
      target: { value: "新提示词" },
    });
    fireEvent.click(screen.getByTestId("comfyui-run-submit"));
    await waitFor(() =>
      expect(client.runWorkflow).toHaveBeenCalledWith("h3_t2v", {
        overrides: { "140:131.prompt": "新提示词" },
        imagePaths: undefined,
      }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-notice").textContent).toContain("t-1"),
    );
  });

  it("参考图上传：选文件＋媒种 ⇒ importInput；上传的图自动挂进本次运行（image_paths）", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    const file = new File([new Uint8Array([1])], "ref.png", { type: "image/png" });
    fireEvent.change(screen.getByTestId("comfyui-run-input-file"), { target: { files: [file] } });
    await waitFor(() => expect(client.importInput).toHaveBeenCalledTimes(1));
    expect((client.importInput as ReturnType<typeof vi.fn>).mock.calls[0]?.[1]).toBe("image");
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-inputs").textContent).toContain("hub-abc-ref.png"),
    );
    fireEvent.click(screen.getByTestId("comfyui-run-submit"));
    await waitFor(() =>
      expect(client.runWorkflow).toHaveBeenCalledWith("h3_t2v", {
        overrides: undefined,
        imagePaths: ["ref.png"],
      }),
    );
  });

  it("提交后立即查一次状态；状态格里数上屏（running）", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.click(screen.getByTestId("comfyui-run-submit"));
    await waitFor(() => expect(client.runStatus).toHaveBeenCalledWith("t-1"));
    const card = await screen.findByTestId("comfyui-run-status");
    expect(card.textContent).toContain("running");
  });

  it("成功后出现「存为工作流」：填名 ⇒ saveRunWorkflow（copy）", async () => {
    const client = fakeClient({
      runStatus: vi.fn(async () =>
        statusBody({ status: "succeeded", terminal: true, succeeded_count: 1 }),
      ),
    });
    await pickWorkflow(client);
    fireEvent.click(screen.getByTestId("comfyui-run-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-save-run-name")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("comfyui-run-save-run-name"), {
      target: { value: "h3_t2v-copy" },
    });
    fireEvent.click(screen.getByTestId("comfyui-run-save-run"));
    await waitFor(() =>
      expect(client.saveRunWorkflow).toHaveBeenCalledWith("t-1", {
        mode: "copy",
        name: "h3_t2v-copy",
      }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-notice").textContent).toContain("h3_t2v-copy"),
    );
  });

  it("依赖：点「依赖」⇒ dependencies；空表也说人话（0 个模型依赖）", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.click(screen.getByTestId("comfyui-run-dependencies-btn"));
    await waitFor(() => expect(client.dependencies).toHaveBeenCalledWith("h3_t2v"));
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-dependencies").textContent).toContain("0 个模型依赖"),
    );
  });

  it("按节点查：填节点 id ⇒ nodeWorkflow；回体标题与绑定工作流 id 上屏", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.change(screen.getByTestId("comfyui-run-node-input"), { target: { value: "n-1" } });
    fireEvent.click(screen.getByTestId("comfyui-run-node-lookup"));
    await waitFor(() => expect(client.nodeWorkflow).toHaveBeenCalledWith("n-1"));
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-node-result").textContent).toContain("h3_t2v"),
    );
  });

  it("登记外部跑批：两格 ⇒ registerRun ⇒ 队列/运行计数上屏", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.change(screen.getByTestId("comfyui-run-register-prompt"), { target: { value: "p-1" } });
    fireEvent.change(screen.getByTestId("comfyui-run-register-node"), { target: { value: "n-1" } });
    fireEvent.click(screen.getByTestId("comfyui-run-register-btn"));
    await waitFor(() => expect(client.registerRun).toHaveBeenCalledWith("p-1", "n-1"));
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-register-result").textContent).toContain("排队 1"),
    );
  });

  it("改图：旋钮改动可生成 ops（按钮填进文本框）⇒ 提交带 expected_source_sha256", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.change(screen.getByTestId("comfyui-run-param-140:131-prompt"), {
      target: { value: "新词" },
    });
    fireEvent.click(screen.getByTestId("comfyui-run-build-ops"));
    const ops = screen.getByTestId("comfyui-run-ops") as HTMLTextAreaElement;
    expect(ops.value).toContain("set_node_parameter");
    expect(ops.value).toContain("140:131");
    fireEvent.click(screen.getByTestId("comfyui-run-edit-submit"));
    await waitFor(() =>
      expect(client.editWorkflow).toHaveBeenCalledWith("h3_t2v", {
        operations: [
          { type: "set_node_parameter", node_id: "140:131", parameter: "prompt", value: "新词" },
        ],
        expectedSourceSha256: "a".repeat(64),
      }),
    );
  });

  it("改图：ops 不是合法 JSON ⇒ role=alert，不发网", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.change(screen.getByTestId("comfyui-run-ops"), { target: { value: "{不是 JSON" } });
    fireEvent.click(screen.getByTestId("comfyui-run-edit-submit"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(client.editWorkflow).not.toHaveBeenCalled();
  });

  it("存件：节点 id＋save／save_as＋名字 ⇒ saveNodeWorkflow；回话带上落点", async () => {
    const client = fakeClient();
    await pickWorkflow(client);
    fireEvent.change(screen.getByTestId("comfyui-run-save-node-input"), { target: { value: "n-1" } });
    fireEvent.change(screen.getByTestId("comfyui-run-save-node-mode"), { target: { value: "save" } });
    fireEvent.click(screen.getByTestId("comfyui-run-save-node"));
    await waitFor(() =>
      expect(client.saveNodeWorkflow).toHaveBeenCalledWith("n-1", { mode: "save" }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-notice").textContent).toContain("h3_t2v"),
    );
  });

  it("失败面：提交运行 502 SUBMIT_FAILED ⇒ role=alert 出中文原因＋可重试标记", async () => {
    const client = fakeClient({
      runWorkflow: vi.fn(async () => {
        throw new ComfyUiRunApiError(502, "SUBMIT_FAILED", "cloud submit rejected", true);
      }),
    });
    await pickWorkflow(client);
    fireEvent.click(screen.getByTestId("comfyui-run-submit"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("生成服务没接这次任务");
    expect(alert.textContent).toContain("（可重试）");
    expect(alert.textContent).not.toContain("cloud submit rejected");
  });

  it("失败面：未知码保留原话（不编、不吞）", async () => {
    const client = fakeClient({
      runWorkflow: vi.fn(async () => {
        throw new ComfyUiRunApiError(502, "BRAND_NEW_CODE", "a brand new engine failure", false);
      }),
    });
    await pickWorkflow(client);
    fireEvent.click(screen.getByTestId("comfyui-run-submit"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain("a brand new engine failure");
  });

  it("自动轮询：任务在途时每 3 秒查一次状态", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const client = fakeClient();
      render(
        <ComfyUiRunConsolePanel client={client} profiles={profiles()} modelStatus={modelStatus(true)} />,
      );
      await vi.waitFor(() =>
        expect(screen.getByRole("option", { name: "H3 文生视频" })).toBeInTheDocument(),
      );
      openAdvanced();
      fireEvent.change(screen.getByTestId("comfyui-run-picker"), { target: { value: "h3_t2v" } });
      await vi.waitFor(() =>
        expect(screen.getByTestId("comfyui-run-params")).toBeInTheDocument(),
      );
      fireEvent.click(screen.getByTestId("comfyui-run-submit"));
      await vi.waitFor(() => expect(client.runStatus).toHaveBeenCalledTimes(1));
      await vi.advanceTimersByTimeAsync(3100);
      await vi.waitFor(() =>
        expect(
          (client.runStatus as ReturnType<typeof vi.fn>).mock.calls.length,
        ).toBeGreaterThanOrEqual(2),
      );
    } finally {
      vi.useRealTimers();
    }
  });
});


describe("ComfyUiRunConsolePanel：卡片参数带进试跑（2026-10-30）", () => {
  it("★ seedOverrides 进字段，提交时随 overrides 发出", async () => {
    const client = fakeClient();
    render(
      <ComfyUiRunConsolePanel
        client={client}
        profiles={profiles()}
        modelStatus={modelStatus(true)}
        seedOverrides={{ "140:131.prompt": "改过的词" }}
      />,
    );
    await waitFor(() => expect(screen.getByRole("option", { name: "H3 文生视频" })).toBeInTheDocument());
    openAdvanced();
    fireEvent.change(screen.getByTestId("comfyui-run-picker"), { target: { value: "h3_t2v" } });
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-run-param-140:131-prompt")).toHaveValue("改过的词"),
    );
    fireEvent.click(screen.getByTestId("comfyui-run-submit"));
    await waitFor(() =>
      expect(client.runWorkflow).toHaveBeenCalledWith("h3_t2v", {
        overrides: { "140:131.prompt": "改过的词" },
        imagePaths: undefined,
      }),
    );
  });
});
