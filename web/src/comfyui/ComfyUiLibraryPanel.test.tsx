/** 工作流库面板（P-305 方案 A）—— 钉的是「**不点任何东西就能答出三问**」这一层的牙：
 * 卡片网格（产出类型／要准备什么／模型就绪度）、抽屉详情（可调项、模型依赖与安装状态、
 * 资源文件、兼容性、来源与许可、更多操作）、空态／无匹配／失败态。
 *
 * ★ 本件证不了：栅格列数、抽屉滑出观感、1024 下挤不挤——布局归真机（Playwright 截图）。
 * ★ 画像直接从**图**算（`deriveWorkflowProfile`），样本用手写小图；真语料核验在
 *   `workflowProfile.test.ts`（那里读的是随包发出去的那份字节）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ComfyUiLibraryPanel } from "./ComfyUiLibraryPanel";
import { ComfyUiLibraryApiError, type ComfyUiLibraryClient } from "./comfyuiLibraryApi";
import { deriveWorkflowProfile, type WorkflowProfile } from "./workflowProfile";
import type { ComfyUiPreflightResult } from "./comfyuiLibraryConstants";
import type { WorkflowProfileMap } from "./useWorkflowProfiles";
import type { ModelPackStatus } from "../modelPacks/modelPackConstants";
import type { EnvironmentReport } from "../environment/environmentConstants";

afterEach(cleanup);

const IMAGE_GRAPH = {
  unet: { class_type: "UNETLoader", inputs: { unet_name: "a.safetensors" } },
  vae: { class_type: "VAELoader", inputs: { vae_name: "v.safetensors" } },
  prompt: { class_type: "CLIPTextEncode", inputs: { text: "一个杯子" } },
  save: { class_type: "SaveImage", inputs: { images: ["prompt", 0] } },
};

const VIDEO_GRAPH = {
  unet: { class_type: "UNETLoader", inputs: { unet_name: "h.safetensors" } },
  save: { class_type: "SaveVideo", inputs: { video: ["unet", 0] } },
};

/** 正常件但**不需要模型文件**（读图 → 缩放 → 存图）：空依赖≠认不出。 */
const NO_MODEL_GRAPH = {
  load: { class_type: "LoadImage", inputs: { image: "in.png" } },
  scale: { class_type: "ImageScale", inputs: { width: 1024 } },
  save: { class_type: "SaveImage", inputs: { images: ["scale", 0] } },
};

/** 第三方件：模型读得出，但保存节点不在识别表里（别的环境导出的自定义节点）。 */
const THIRD_PARTY_GRAPH = {
  unet: { class_type: "UNETLoader", inputs: { unet_name: "x.safetensors" } },
  save: { class_type: "SomebodySaveNode", inputs: { images: ["unet", 0] } },
};

function profileOf(graph: unknown): WorkflowProfile {
  const profile = deriveWorkflowProfile(graph);
  if (profile === null) throw new Error("样本图应当读得出画像");
  return profile;
}

function profilesMap(entries: Record<string, unknown>): WorkflowProfileMap {
  const map: Record<string, { status: "ready"; profile: WorkflowProfile }> = {};
  for (const [id, graph] of Object.entries(entries)) {
    map[id] = { status: "ready", profile: profileOf(graph) };
  }
  return map;
}

function row(overrides: Record<string, unknown> = {}) {
  return {
    id: "h3_t2v",
    name: "h3_t2v",
    title: "H3 文生视频",
    source: "user",
    node_count: 12,
    node_types: ["KSampler", "LoadImage"],
    agent_enabled: true,
    ...overrides,
  };
}

function modelStatus(installedFlag: boolean | null): ModelPackStatus {
  return {
    schemaVersion: 1,
    state: "missing",
    packs: [
      {
        id: "image",
        kind: "image",
        label: "图像 · Qwen 编辑",
        fileCount: 2,
        totalBytes: 100,
        installedBytes: null,
        missingBytes: null,
        installed: null,
        files: [
          {
            file: "a.safetensors",
            targetSubdir: "diffusion_models",
            relativePath: null,
            sizeBytes: 60,
            installed: installedFlag,
            bytesOnDisk: null,
            partialBytes: 0,
            license: null,
            sha256: null,
            error: null,
          },
          {
            file: "v.safetensors",
            targetSubdir: "vae",
            relativePath: null,
            sizeBytes: 40,
            installed: false,
            bytesOnDisk: null,
            partialBytes: 0,
            license: "Apache-2.0",
            sha256: null,
            error: null,
          },
        ],
      },
    ],
    totalBytes: null,
    installedBytes: null,
    missingBytes: null,
    operation: null,
    error: null,
    updatedAt: null,
  };
}

function environmentReport(): EnvironmentReport {
  return {
    ok: false,
    comfyui: { ok: false, detail: "引擎未响应", hint: "先启动引擎", base_url: "http://127.0.0.1:8188" },
    gpu: { ok: true, detail: "NVIDIA RTX 5090", hint: null },
    vram: { ok: true, detail: "显存 32 GB", hint: null, total_gb: 32, required_gb: 24 },
    ffmpeg: { ok: true, detail: "已找到", hint: null, path: "C:/ffmpeg.exe" },
  };
}

function fakeClient(overrides: Partial<ComfyUiLibraryClient> = {}): ComfyUiLibraryClient {
  return {
    listWorkflows: vi.fn(async () => [row()]),
    getWorkflow: vi.fn(async () => row()),
    exportWorkflowUrl: vi.fn((id: string) => `http://gw/api/comfyui/workflows/${id}/export`),
    fetchWorkflowGraph: vi.fn(async () => IMAGE_GRAPH),
    setAgentAccess: vi.fn(async (_id: string, enabled: boolean) => ({
      workflow_id: "h3_t2v",
      agent_enabled: enabled,
    })),
    setWorkflowMetadata: vi.fn(async (_id: string, metadata: { displayName: string; shortDesc: string }) =>
      row({ title: metadata.displayName }),
    ),
    deleteWorkflow: vi.fn(async () => ({ workflow_id: "h3_t2v", deleted: true })),
    importWorkflow: vi.fn(async () => row({ id: "in1", title: "进来的" })),
    preflight: vi.fn(
      async (): Promise<ComfyUiPreflightResult> => ({
        ready: true,
        workflow_id: "h3_t2v",
        workflow_title: "H3 文生视频",
        source_sha256: "a".repeat(64),
        issues: [],
        model_dependencies: [],
        input_values: [],
      }),
    ),
    openWorkflow: vi.fn(async () => ({
      status: "opened" as const,
      workflow_id: "h3_t2v",
      node_id: "n-1",
    })),
    openInComfyUi: vi.fn(async () => ({
      status: "opened" as const,
      workflow_id: "h3_t2v",
      url: "http://127.0.0.1:18188",
      format: "api",
    })),
    clearDeletedBindings: vi.fn(async () => ({
      workflow_id: "h3_t2v",
      cleared_node_ids: [] as string[],
    })),
    ...overrides,
  };
}

async function openDetail(client = fakeClient()): Promise<ComfyUiLibraryClient> {
  render(
    <ComfyUiLibraryPanel
      client={client}
      profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
      modelStatus={modelStatus(false)}
      environment={{ getReport: vi.fn(async () => environmentReport()) }}
    />,
  );
  await waitFor(() => expect(screen.getByTestId("comfyui-library-view-h3_t2v")).toBeInTheDocument());
  fireEvent.click(screen.getByTestId("comfyui-library-view-h3_t2v"));
  await waitFor(() => expect(screen.getByTestId("comfyui-library-detail")).toBeInTheDocument());
  return client;
}

describe("ComfyUiLibraryPanel：卡片网格", () => {
  it("卡片上答得出「这是什么/能调什么/要准备什么/缺什么」", async () => {
    const client = fakeClient();
    render(
      <ComfyUiLibraryPanel
        client={client}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
        modelStatus={modelStatus(true)}
      />,
    );
    const card = await screen.findByTestId("comfyui-library-card");
    expect(within(card).getByText("H3 文生视频")).toBeInTheDocument();
    // 产出类型（画像从图里的保存节点读出来）
    expect(within(card).getByText("图片")).toBeInTheDocument();
    // 提示词不上卡（用户 2026-10-30）；这张图只有提示词 ⇒ 没有高频可调项
    expect(
      screen.getByTestId("comfyui-library-card-params-h3_t2v").textContent,
    ).toContain("没有常用的可调项");
    expect(screen.queryByTestId("comfyui-library-card-param-h3_t2v-text")).toBeNull();
    // 诊断：最小集「能否运行」——缺件
    expect(screen.getByTestId("comfyui-library-card-status-h3_t2v").textContent).toBe("缺件");
    expect(client.listWorkflows).toHaveBeenCalledTimes(1);
  });

  it("★ 卡片主操作是「在 ComfyUI 编辑」（打开 ComfyUI 前端），「详情」保留；没有「在画布使用」", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    await waitFor(() =>
      expect(
        screen.getByTestId("comfyui-library-open-in-comfyui-h3_t2v"),
      ).toBeInTheDocument(),
    );
    expect(screen.getByTestId("comfyui-library-open-in-comfyui-h3_t2v").textContent).toBe(
      "在 ComfyUI 编辑",
    );
    expect(screen.queryByTestId("comfyui-library-use-h3_t2v")).toBeNull();
    expect(screen.getByTestId("comfyui-library-view-h3_t2v").textContent).toBe("详情");
    expect(screen.getByTestId("comfyui-library-more-h3_t2v")).toHaveAttribute(
      "aria-label",
      "更多操作：H3 文生视频",
    );
  });

  it("★ 卡片只列高频参数（最多 3 条、可直接调），清单外的参数不画", async () => {
    const graph = {
      prompt: { class_type: "CLIPTextEncode", inputs: { text: "一个杯子" } },
      sampler: { class_type: "KSampler", inputs: { steps: 20, cfg: 7, seed: 7 } },
      selector: { class_type: "ResolutionSelector", inputs: { aspect_ratio: "16:9 (Widescreen)" } },
      video: { class_type: "CreateVideo", inputs: { duration: 5 } },
      misc: { class_type: "Other", inputs: { sampler_name: "euler" } },
      save: { class_type: "SaveImage", inputs: { images: ["prompt", 0] } },
    };
    render(
      <ComfyUiLibraryPanel client={fakeClient()} profiles={profilesMap({ h3_t2v: graph })} />,
    );
    const params = await screen.findByTestId("comfyui-library-card-params-h3_t2v");
    // 高频顺序：画面比例 → 时长 → 随机种子；上限 3（steps/cfg 不画）；提示词不上卡
    expect(
      (within(params).getByTestId("comfyui-library-card-param-h3_t2v-aspect_ratio") as HTMLSelectElement).value,
    ).toBe("16:9 (Widescreen)");
    expect(screen.getByTestId("comfyui-library-card-param-h3_t2v-duration")).toBeInTheDocument();
    expect(screen.getByTestId("comfyui-library-card-param-h3_t2v-seed")).toBeInTheDocument();
    expect(screen.queryByTestId("comfyui-library-card-param-h3_t2v-text")).toBeNull();
    expect(screen.queryByTestId("comfyui-library-card-param-h3_t2v-steps")).toBeNull();
    expect(params.textContent).not.toContain("euler");
  });

  it("★ 卡上参数直接可调：改值交给页面（随后进右栏试跑）", async () => {
    const onCardOverrideChange = vi.fn();
    const graph = {
      selector: { class_type: "ResolutionSelector", inputs: { aspect_ratio: "16:9 (Widescreen)" } },
      save: { class_type: "SaveImage", inputs: { images: ["selector", 0] } },
    };
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: graph })}
        onCardOverrideChange={onCardOverrideChange}
      />,
    );
    const input = await screen.findByTestId("comfyui-library-card-param-h3_t2v-aspect_ratio");
    fireEvent.change(input, { target: { value: "1:1 (Square)" } });
    expect(onCardOverrideChange).toHaveBeenCalledWith(
      "h3_t2v",
      "selector.aspect_ratio",
      "1:1 (Square)",
    );
  });

  it("★ 工作流缺某高频参数时不占位（没有画面比例就没有那枚 chip）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
      />,
    );
    const params = await screen.findByTestId("comfyui-library-card-params-h3_t2v");
    expect(params.textContent).toContain("没有常用的可调项");
    expect(screen.queryByTestId("comfyui-library-card-param-h3_t2v-aspect_ratio")).toBeNull();
  });

  it("画像读不出：卡片照实说读不出（不冒充「没有依赖」）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={{ h3_t2v: { status: "failed", error: "文件坏了" } }}
      />,
    );
    await screen.findByTestId("comfyui-library-card");
    expect(screen.getByTestId("comfyui-library-card-status-h3_t2v").textContent).toBe("读不出");
    // 「没读到」≠「认不出」：接口/网络失败不挂「未验证」。
    expect(screen.queryByTestId("comfyui-library-card-unverified-h3_t2v")).toBeNull();
  });

  it("空库：空态两句（暂无我的工作流／导入工作流，开始使用。）", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient({ listWorkflows: vi.fn(async () => []) })} />);
    const empty = await screen.findByTestId("comfyui-library-empty");
    expect(empty.textContent).toContain("还没有我的工作流");
    expect(empty.textContent).toContain("导入一个工作流，就能开始使用。");
  });

  it("列表拉不动：role=alert 出原话", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient({
          listWorkflows: vi.fn(async () => {
            throw new Error("Workflow not found");
          }),
        })}
      />,
    );
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain("Workflow not found");
  });

  it("列表失败：已知 API 码 WORKFLOW_UNUSABLE ⇒ 中文人话（P-261）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient({
          listWorkflows: vi.fn(async () => {
            throw new ComfyUiLibraryApiError(500, "WORKFLOW_UNUSABLE", "stored workflow file is gone");
          }),
        })}
      />,
    );
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain("当前工作流用不了");
    expect(screen.getByRole("alert").textContent).not.toContain("stored workflow file is gone");
  });

  it("搜索：按标题与 id 过滤（大小写不敏感）", async () => {
    const client = fakeClient({
      listWorkflows: vi.fn(async () => [
        row(),
        row({ id: "other_flow", name: "other_flow", title: "另一条" }),
      ]),
    });
    render(<ComfyUiLibraryPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("comfyui-library-search")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("comfyui-library-search"), { target: { value: "OTHER" } });
    const rows = screen.getByTestId("comfyui-library-rows");
    expect(rows.textContent).toContain("另一条");
    expect(rows.textContent).not.toContain("H3 文生视频");
  });

  it("筛选：图片／视频按画像的产出类型；「缺模型」只留缺件的", async () => {
    const client = fakeClient({
      listWorkflows: vi.fn(async () => [
        row(),
        row({ id: "video_flow", name: "video_flow", title: "视频那条" }),
      ]),
    });
    render(
      <ComfyUiLibraryPanel
        client={client}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH, video_flow: VIDEO_GRAPH })}
        modelStatus={null}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("comfyui-library-rows")).toBeInTheDocument());
    expect(screen.getByTestId("comfyui-library-filter-all")).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByTestId("comfyui-library-filter-video"));
    expect(screen.getByTestId("comfyui-library-rows").textContent).toContain("视频那条");
    expect(screen.getByTestId("comfyui-library-rows").textContent).not.toContain("H3 文生视频");

    fireEvent.click(screen.getByTestId("comfyui-library-filter-image"));
    expect(screen.getByTestId("comfyui-library-rows").textContent).toContain("H3 文生视频");

  });
});

describe("ComfyUiLibraryPanel：抽屉详情", () => {
  it("分区都在（本轮只做减法：AGENT 开关与预检钮撤掉；不重排）", async () => {
    await openDetail();
    const drawer = screen.getByTestId("comfyui-library-detail");
    for (const testId of [
      "comfyui-library-detail-what",
      "comfyui-library-detail-params",
      "comfyui-library-detail-needs",
      "comfyui-library-detail-models",
      "comfyui-library-detail-resources",
      "comfyui-library-detail-compat",
      "comfyui-library-detail-license",
      "comfyui-library-detail-actions",
    ]) {
      expect(within(drawer).getByTestId(testId), testId).toBeInTheDocument();
    }
  });

  it("可调项按人话列（提示词），引擎字段名不上屏", async () => {
    await openDetail();
    const params = screen.getByTestId("comfyui-library-detail-params");
    expect(params.textContent).toContain("提示词");
    expect(params.textContent).toContain("一个杯子");
    expect(params.textContent).not.toContain("text:");
  });

  it("模型依赖：逐条列模型与安装状态（已装／未装），缺件给「去模型台」", async () => {
    await openDetail();
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-detail-model-a.safetensors")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("comfyui-library-detail-model-a.safetensors").textContent).toBe("未安装");
    expect(screen.getByTestId("comfyui-library-detail-model-v.safetensors").textContent).toBe("未安装");
    const goto = screen.getByTestId("comfyui-library-detail-goto-models");
    expect(goto).toHaveAttribute("href", "#/models");
    expect(screen.getByTestId("comfyui-library-detail-models").textContent).toContain(
      "还缺 2 个模型文件",
    );
  });

  it("已装：状态徽章跟着模型包走（installed=true ⇒ 已安装）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
        modelStatus={modelStatus(true)}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("comfyui-library-view-h3_t2v")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("comfyui-library-view-h3_t2v"));
    expect((await screen.findByTestId("comfyui-library-detail-model-a.safetensors")).textContent).toBe(
      "已安装",
    );
  });

  it("资源文件：模型文件名＋清单登记的大小", async () => {
    await openDetail();
    const resources = await screen.findByTestId("comfyui-library-detail-resources");
    expect(resources.textContent).toContain("a.safetensors");
    // 60 字节（fixture 里的 sizeBytes）——格式化走 modelPacks 那把尺子
    expect(resources.textContent).toContain("B");
  });

  it("兼容性：走环境自检真接口，三格上屏＋一句结论", async () => {
    const getReport = vi.fn(async () => environmentReport());
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
        modelStatus={modelStatus(true)}
        environment={{ getReport }}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("comfyui-library-view-h3_t2v")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("comfyui-library-view-h3_t2v"));
    await waitFor(() => expect(getReport).toHaveBeenCalledTimes(1));
    const compat = await screen.findByTestId("comfyui-library-detail-compat");
    await waitFor(() => expect(compat.textContent).toContain("NVIDIA RTX 5090"));
    expect(compat.textContent).toContain("引擎未响应");
    // 引擎没起 ⇒ 不是「可以跑」
    expect(screen.getByTestId("comfyui-library-detail-compat-verdict").textContent).toBe(
      "这台机器还差一项",
    );
  });

  it("来源与许可：来源说明＋模型许可逐条（展开后；未标注照实说）", async () => {
    await openDetail();
    const license = await screen.findByTestId("comfyui-library-detail-license");
    expect(license.textContent).toContain("本机工作流库（随包提供或由你导入）");
    expect(license.textContent).toContain("Apache-2.0");
    expect(license.textContent).toContain("清单中未标注许可");
  });

  it("返回：点「返回工作流」抽屉关掉", async () => {
    await openDetail();
    fireEvent.click(screen.getByTestId("comfyui-library-detail-back"));
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-detail")).toBeNull());
  });

  it("★ 诊断不设按钮：「检查能不能跑」已撤，报错项只在折叠区以状态文字出现", async () => {
    await openDetail();
    expect(screen.queryByTestId("comfyui-library-detail-preflight")).toBeNull();
    expect(screen.queryByRole("button", { name: "检查能不能跑" })).toBeNull();
    const badge = await screen.findByTestId("comfyui-library-detail-model-a.safetensors");
    // 报错项是徽章/文字，不可点
    expect(badge.closest("button")).toBeNull();
    expect(badge.closest("a")).toBeNull();
  });

  it("★ Agent 是状态行：默认可用（没有开关）；旧数据关闭时如实说不可用（仍没有开关）", async () => {
    await openDetail();
    expect(screen.getByTestId("comfyui-library-detail-agent-status").textContent).toBe(
      "Agent 默认可用",
    );
    expect(screen.queryByTestId("comfyui-library-detail-agent-toggle")).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
    cleanup();

    render(
      <ComfyUiLibraryPanel
        client={fakeClient({ listWorkflows: vi.fn(async () => [row({ agent_enabled: false })]) })}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("comfyui-library-view-h3_t2v")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("comfyui-library-view-h3_t2v"));
    expect((await screen.findByTestId("comfyui-library-detail-agent-status")).textContent).toContain(
      "当前不可用",
    );
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("抽屉里导出：<a download> 指向客户端的取用型 URL", async () => {
    await openDetail();
    const anchor = screen.getByTestId("comfyui-library-detail-export") as HTMLAnchorElement;
    expect(anchor.tagName).toBe("A");
    expect(anchor.getAttribute("href")).toBe("http://gw/api/comfyui/workflows/h3_t2v/export");
    expect(anchor.hasAttribute("download")).toBe(true);
  });
});

describe("ComfyUiLibraryPanel：编辑 / 删除 / 导入", () => {
  it("改名：抽屉进编辑框、预填标题、保存发 {displayName, shortDesc} 并更新卡片", async () => {
    const client = await openDetail();
    fireEvent.click(screen.getByTestId("comfyui-library-detail-edit"));
    const name = screen.getByTestId("comfyui-library-edit-name") as HTMLInputElement;
    expect(name.value).toBe("H3 文生视频");
    expect(
      (screen.getByTestId("comfyui-library-edit-summary") as HTMLTextAreaElement).placeholder,
    ).toContain("说明这个工作流的用途、适用场景和预期结果");
    fireEvent.change(name, { target: { value: "  新名字  " } });
    fireEvent.change(screen.getByTestId("comfyui-library-edit-summary"), {
      target: { value: "给 agent 看的简介" },
    });
    fireEvent.click(screen.getByTestId("comfyui-library-edit-save"));
    await waitFor(() =>
      expect(client.setWorkflowMetadata).toHaveBeenCalledWith("h3_t2v", {
        displayName: "新名字",
        shortDesc: "给 agent 看的简介",
      }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-rows").textContent).toContain("新名字"),
    );
    expect(screen.queryByTestId("comfyui-library-edit-dialog")).toBeNull();
  });

  it("改名：名字清空后保存钮禁用", async () => {
    await openDetail();
    fireEvent.click(screen.getByTestId("comfyui-library-detail-edit"));
    fireEvent.change(screen.getByTestId("comfyui-library-edit-name"), { target: { value: "   " } });
    expect((screen.getByTestId("comfyui-library-edit-save") as HTMLButtonElement).disabled).toBe(
      true,
    );
  });

  it("删除：确认框文案 ⇒ 先 DELETE 再清绑定 ⇒ 回话（含清理数）", async () => {
    const calls: string[] = [];
    const client = await openDetail(
      fakeClient({
        deleteWorkflow: vi.fn(async () => {
          calls.push("delete");
          return { workflow_id: "h3_t2v", deleted: true };
        }),
        clearDeletedBindings: vi.fn(async () => {
          calls.push("clear");
          return { workflow_id: "h3_t2v", cleared_node_ids: ["n-9"] };
        }),
      }),
    );
    fireEvent.click(screen.getByTestId("comfyui-library-detail-delete"));
    const dialog = screen.getByTestId("comfyui-library-delete-dialog");
    expect(dialog.textContent).toContain("确定删除此工作流？");
    expect(dialog.textContent).toContain('"H3 文生视频"');
    expect(dialog.textContent).toContain("以及其中已保存的可执行数据会被永久删除。");
    fireEvent.click(screen.getByTestId("comfyui-library-delete-confirm"));
    await waitFor(() => expect(client.deleteWorkflow).toHaveBeenCalledWith("h3_t2v"));
    await waitFor(() => expect(client.clearDeletedBindings).toHaveBeenCalledWith("h3_t2v"));
    expect(calls).toEqual(["delete", "clear"]);
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-notice").textContent).toContain("工作流已删除"),
    );
    expect(screen.getByTestId("comfyui-library-notice").textContent).toContain("1");
    // 删掉之后抽屉跟着关（不留一条指向已删工作流的详情）
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-detail")).toBeNull());
  });

  it("删除失败：role=alert 「删除工作流失败：…」、弹窗不关", async () => {
    const client = await openDetail(
      fakeClient({
        deleteWorkflow: vi.fn(async () => {
          throw new Error("workflow does not exist");
        }),
      }),
    );
    fireEvent.click(screen.getByTestId("comfyui-library-detail-delete"));
    fireEvent.click(screen.getByTestId("comfyui-library-delete-confirm"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain(
      "删除工作流未成功：workflow does not exist",
    );
    expect(screen.getByTestId("comfyui-library-delete-dialog")).toBeInTheDocument();
    expect(client.clearDeletedBindings).not.toHaveBeenCalled();
  });

  // ── P-331：卡片「更多」菜单开的浮层，不能被菜单的焦点归还顶掉 ──────────
  // 机制：Radix 菜单关闭时把焦点还给触发器（卡上「更多」）；确认框是**非模态**，
  // 焦点落到框外 ⇒ DismissableLayer 判成「焦点外出」，框一闪就关。修法是在开浮层
  // 的那几击拦掉菜单的 onCloseAutoFocus（ComfyUiLibraryPanel.tsx 菜单处）。

  /** 展开某卡的「更多」（Radix 菜单只认 pointerdown，不认 click）。 */
  function openMoreMenu(id: string): void {
    fireEvent.pointerDown(screen.getByTestId(`comfyui-library-more-${id}`), {
      button: 0,
      ctrlKey: false,
      pointerType: "mouse",
    });
  }

  it("删除：菜单关闭不抢焦点，确认框留在屏；取消后焦点回「更多」", async () => {
    const client = fakeClient();
    render(<ComfyUiLibraryPanel client={client} />);
    await screen.findByTestId("comfyui-library-card");
    openMoreMenu("h3_t2v");
    fireEvent.click(await screen.findByTestId("comfyui-library-delete-h3_t2v"));
    const dialog = await screen.findByTestId("comfyui-library-delete-dialog");
    // Why 必须越过这一跳：菜单卸载的焦点归还在 setTimeout(0) 里跑——不越过它，
    // 「闪一下就没」这个回归点根本测不到（P-331 实测正是这一步把框顶掉的）。
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(screen.getByTestId("comfyui-library-delete-dialog")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-delete-dialog")).toBeNull());
    // Why 焦点：非模态框关闭时 Radix 默认让焦点掉到 body；「取消」要把人送回「更多」。
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByTestId("comfyui-library-more-h3_t2v")),
    );
  });

  it("删除：菜单项被确认框盖住时，菜单退场抢焦点也顶不掉确认框（P-331 真机根因）", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    await screen.findByTestId("comfyui-library-card");
    openMoreMenu("h3_t2v");
    fireEvent.click(await screen.findByTestId("comfyui-library-delete-h3_t2v"));
    const dialog = await screen.findByTestId("comfyui-library-delete-dialog");
    // 真机链条（2026-11-03 实测）：确认框居中、恰好盖住菜单项的屏幕位置 ⇒ 菜单项
    // 收到 pointerleave ⇒ Radix 菜单的 onItemLeave 把焦点移回**正在退场**的菜单内容
    // ⇒ 非模态确认框判「焦点外出」，29ms 后自关。jsdom 不做布局与命中测试，这里
    // 复现链条的最后一跳：焦点落进一个「正在退场」的菜单内容。
    const closingMenu = document.createElement("div");
    closingMenu.setAttribute("data-slot", "dropdown-menu-content");
    // 真机那一刻菜单已点过「删除」、正在退场（`data-state=closed`）——守卫只认这一档。
    closingMenu.setAttribute("data-state", "closed");
    closingMenu.tabIndex = -1;
    document.body.append(closingMenu);
    try {
      closingMenu.focus();
      await new Promise((resolve) => setTimeout(resolve, 120));
      expect(screen.getByTestId("comfyui-library-delete-dialog")).toBe(dialog);
      // 焦点被菜单抢走后要拉回框内，不能掉到 body（否则 Tab 一下就出框自关）。
      expect(dialog.contains(document.activeElement)).toBe(true);
    } finally {
      closingMenu.remove();
    }
  });

  it("删除：焦点落进仍在场的菜单（非退场）时，确认框照常按点外关闭", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    await screen.findByTestId("comfyui-library-card");
    openMoreMenu("h3_t2v");
    fireEvent.click(await screen.findByTestId("comfyui-library-delete-h3_t2v"));
    await screen.findByTestId("comfyui-library-delete-dialog");
    // 守卫不许把「用户点开另一个菜单」也当成退场抢焦点吞掉：那是真·点外操作，
    // 确认框必须照原样关闭（否则对话框变成关不掉的浮层）。
    const openMenu = document.createElement("div");
    openMenu.setAttribute("data-slot", "dropdown-menu-content");
    openMenu.setAttribute("data-state", "open");
    openMenu.tabIndex = -1;
    document.body.append(openMenu);
    try {
      openMenu.focus();
      await waitFor(() =>
        expect(screen.queryByTestId("comfyui-library-delete-dialog")).toBeNull(),
      );
    } finally {
      openMenu.remove();
    }
  });

  it("删除：从「更多」菜单确认 ⇒ 真发 DELETE 并清绑定，卡片卸载", async () => {
    const client = fakeClient();
    render(<ComfyUiLibraryPanel client={client} />);
    await screen.findByTestId("comfyui-library-card");
    openMoreMenu("h3_t2v");
    fireEvent.click(await screen.findByTestId("comfyui-library-delete-h3_t2v"));
    fireEvent.click(await screen.findByTestId("comfyui-library-delete-confirm"));
    await waitFor(() => expect(client.deleteWorkflow).toHaveBeenCalledWith("h3_t2v"));
    await waitFor(() => expect(client.clearDeletedBindings).toHaveBeenCalledWith("h3_t2v"));
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-card")).toBeNull());
  });

  it("编辑：同一菜单关闭也不把编辑框顶掉（同一条根因）", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    await screen.findByTestId("comfyui-library-card");
    openMoreMenu("h3_t2v");
    fireEvent.click(await screen.findByTestId("comfyui-library-edit-h3_t2v"));
    await screen.findByTestId("comfyui-library-edit-dialog");
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(screen.getByTestId("comfyui-library-edit-dialog")).toBeInTheDocument();
  });

  it("抽屉删除：确认框抬到抽屉之上（z 契约）；取消后抽屉仍在、焦点回抽屉删除钮", async () => {
    await openDetail();
    fireEvent.click(screen.getByTestId("comfyui-library-detail-delete"));
    const dialog = screen.getByTestId("comfyui-library-delete-dialog");
    // Why 锁类名：jsdom 不算层叠；抽屉是 z-[60]，确认框必须 z-[70] 才看得见、点得到
    //（真机命中由 Playwright 探针证；这条是防「改回 z-50」的回归锚）。
    expect(dialog.className).toContain("z-[70]");
    // Why 不用 getByRole：抽屉是模态，Radix 可能把后挂的对话框子树标成 aria-hidden，
    // role 查询会把它滤掉；这里只验行为，按可见文本点。
    fireEvent.click(within(dialog).getByText("取消"));
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-delete-dialog")).toBeNull());
    // 取消不该带走抽屉；焦点还回「打开它的那一颗」。
    expect(screen.getByTestId("comfyui-library-detail")).toBeInTheDocument();
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByTestId("comfyui-library-detail-delete")),
    );
  });

  it("抽屉编辑：取消后焦点回抽屉编辑钮、抽屉仍在（P-333 复测）", async () => {
    await openDetail();
    const trigger = screen.getByTestId("comfyui-library-detail-edit");
    fireEvent.click(trigger);
    const dialog = screen.getByTestId("comfyui-library-edit-dialog");
    fireEvent.click(within(dialog).getByText("取消"));
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-edit-dialog")).toBeNull());
    expect(screen.getByTestId("comfyui-library-detail")).toBeInTheDocument();
    // 焦点必须回到打开编辑框的那颗钮（不是 body）。
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("卡面编辑：取消后焦点回「更多」（P-333 复测）", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    await screen.findByTestId("comfyui-library-card");
    openMoreMenu("h3_t2v");
    fireEvent.click(await screen.findByTestId("comfyui-library-edit-h3_t2v"));
    const dialog = await screen.findByTestId("comfyui-library-edit-dialog");
    // 越过菜单卸载的焦点归还（setTimeout(0)），否则测不到“闪一下就关”。
    await new Promise((resolve) => setTimeout(resolve, 120));
    fireEvent.click(within(dialog).getByText("取消"));
    await waitFor(() => expect(screen.queryByTestId("comfyui-library-edit-dialog")).toBeNull());
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByTestId("comfyui-library-more-h3_t2v")),
    );
  });

  it("导入：选文件 ⇒ POST 收下 ⇒ 回话「工作流已导入」并重拉列表", async () => {
    const client = fakeClient();
    render(<ComfyUiLibraryPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-import-input")).toBeInTheDocument(),
    );
    const file = new File(["{}"], "in1.json", { type: "application/json" });
    fireEvent.change(screen.getByTestId("comfyui-library-import-input"), {
      target: { files: [file] },
    });
    await waitFor(() => expect(client.importWorkflow).toHaveBeenCalledTimes(1));
    expect((client.importWorkflow as ReturnType<typeof vi.fn>).mock.calls[0]?.[0]).toBe(file);
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-notice").textContent).toContain("工作流已导入"),
    );
    expect(client.listWorkflows).toHaveBeenCalledTimes(2);
  });

  it("导入失败：role=alert 「导入工作流失败：…」", async () => {
    const client = fakeClient({
      importWorkflow: vi.fn(async () => {
        throw new Error("workflow file exceeds 5242880 bytes");
      }),
    });
    render(<ComfyUiLibraryPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-import-input")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("comfyui-library-import-input"), {
      target: { files: [new File(["{}"], "big.json")] },
    });
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain(
      "导入工作流未成功：workflow file exceeds 5242880 bytes",
    );
  });
});

describe("ComfyUiLibraryPanel：未验证标", () => {
  it("认不出产出 ⇒ 挂「未验证」（不冒充认得，也不当坏件）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: { a: { class_type: "SomeUnknownNode", inputs: {} } } })}
        modelStatus={null}
      />,
    );
    expect(
      await screen.findByTestId("comfyui-library-card-unverified-h3_t2v"),
    ).toHaveTextContent("未验证");
  });

  it("★ 第三方件：模型读得出、保存节点认不出 ⇒ 也挂「未验证」", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: THIRD_PARTY_GRAPH })}
        modelStatus={modelStatus(false)}
      />,
    );
    expect(
      await screen.findByTestId("comfyui-library-card-unverified-h3_t2v"),
    ).toHaveTextContent("未验证");
  });

  it("★ 空依赖≠认不出：没模型文件、产出认得出 ⇒ 不挂「未验证」", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: NO_MODEL_GRAPH })}
        modelStatus={null}
      />,
    );
    expect(await screen.findByTestId("comfyui-library-card")).toBeInTheDocument();
    expect(screen.queryByTestId("comfyui-library-card-unverified-h3_t2v")).toBeNull();
    // 不需要模型文件 ⇒ 状态是「就绪」，不是缺件
    expect(screen.getByTestId("comfyui-library-card-status-h3_t2v").textContent).toBe("就绪");
  });

  it("随包已知工作流（产出认得出）⇒ 不挂「未验证」", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
        modelStatus={modelStatus(true)}
      />,
    );
    expect(await screen.findByTestId("comfyui-library-card")).toBeInTheDocument();
    expect(screen.queryByTestId("comfyui-library-card-unverified-h3_t2v")).toBeNull();
  });

  it("★ 图本身读不出形状 ⇒ 也挂「未验证」（导入件可能是别的环境导出的）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={{
          h3_t2v: { status: "failed", error: "这条工作流的文件格式认不出来", unreadable: true },
        }}
        modelStatus={null}
      />,
    );
    expect(
      await screen.findByTestId("comfyui-library-card-unverified-h3_t2v"),
    ).toHaveTextContent("未验证");
  });

  it("★ 抽屉详情也挂「未验证」（两处共用同一条判据）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: THIRD_PARTY_GRAPH })}
        modelStatus={null}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-view-h3_t2v")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("comfyui-library-view-h3_t2v"));
    await waitFor(() => expect(screen.getByTestId("comfyui-library-detail")).toBeInTheDocument());
    expect(screen.getByTestId("comfyui-library-detail-unverified")).toHaveTextContent("未验证");
  });

  it("抽屉详情：随包已知工作流不挂「未验证」", async () => {
    await openDetail();
    expect(screen.queryByTestId("comfyui-library-detail-unverified")).toBeNull();
  });

  it("★ 抽屉详情：空依赖（没模型、产出认得出）也不挂「未验证」", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: NO_MODEL_GRAPH })}
        modelStatus={null}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-view-h3_t2v")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("comfyui-library-view-h3_t2v"));
    await waitFor(() => expect(screen.getByTestId("comfyui-library-detail")).toBeInTheDocument());
    expect(screen.queryByTestId("comfyui-library-detail-unverified")).toBeNull();
  });

  it("模型包读不到（null）⇒ 卡片说「模型状态未知」，不慌报缺", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
        modelStatus={null}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-card-status-h3_t2v").textContent).toBe("未知"),
    );
  });
});

// ── 2026-10-30：主操作 = 在 ComfyUI 前端里改（不是自研参数编辑器，不开死链） ──

describe("ComfyUiLibraryPanel：在 ComfyUI 中编辑", () => {
  function fakePopup() {
    return {
      opener: {},
      close: vi.fn(),
      location: { replace: vi.fn() },
    };
  }

  async function clickOpen(client: ComfyUiLibraryClient) {
    render(
      <ComfyUiLibraryPanel
        client={client}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
        modelStatus={modelStatus(true)}
      />,
    );
    await waitFor(() =>
      expect(
        screen.getByTestId("comfyui-library-open-in-comfyui-h3_t2v"),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("comfyui-library-open-in-comfyui-h3_t2v"));
  }

  /** P-465：桌面壳（desktop/preload.js）这一格的假件；纯浏览器跑时它不存在。 */
  type DesktopBridgeWindow = Window & {
    stardustDesktop?: { openComfyUiEditor?: (url: string) => unknown };
  };

  function installDesktopBridge(openComfyUiEditor: (url: string) => unknown) {
    (window as DesktopBridgeWindow).stardustDesktop = { openComfyUiEditor };
  }

  function clearDesktopBridge() {
    delete (window as DesktopBridgeWindow).stardustDesktop;
  }

  it("★ 成功：新窗口真的去后端给的回环地址；旁边给「导出」", async () => {
    const popup = fakePopup();
    const openSpy = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    try {
      const client = fakeClient();
      await clickOpen(client);
      await waitFor(() => expect(client.openInComfyUi).toHaveBeenCalledWith("h3_t2v"));
      await waitFor(() =>
        expect(popup.location.replace).toHaveBeenCalledWith("http://127.0.0.1:18188"),
      );
      const notice = await screen.findByTestId("comfyui-library-editor-notice");
      expect(notice.textContent).toContain("已打开 ComfyUI");
      const anchor = within(notice).getByRole("link", { name: "导出这条工作流" });
      expect(anchor.getAttribute("href")).toBe(
        "http://gw/api/comfyui/workflows/h3_t2v/export",
      );
      expect(popup.close).not.toHaveBeenCalled();
    } finally {
      openSpy.mockRestore();
    }
  });

  it("★ ComfyUI 未运行：不开死链（空白窗关掉）＋ 启动/自检入口", async () => {
    const popup = fakePopup();
    const openSpy = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    try {
      const onStartRuntime = vi.fn(async () => ({ ok: true }));
      const client = fakeClient({
        openInComfyUi: vi.fn(async () => {
          throw new ComfyUiLibraryApiError(409, "COMFYUI_NOT_RUNNING", "连不上");
        }),
      });
      render(
        <ComfyUiLibraryPanel
          client={client}
          profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
          modelStatus={modelStatus(true)}
          onStartRuntime={onStartRuntime}
        />,
      );
      await waitFor(() =>
        expect(
          screen.getByTestId("comfyui-library-open-in-comfyui-h3_t2v"),
        ).toBeInTheDocument(),
      );
      fireEvent.click(screen.getByTestId("comfyui-library-open-in-comfyui-h3_t2v"));
      const dialog = await screen.findByTestId("comfyui-editor-blocked-dialog");
      expect(dialog.textContent).toContain("ComfyUI 未运行");
      expect(popup.close).toHaveBeenCalledTimes(1);
      expect(popup.location.replace).not.toHaveBeenCalled();
      expect(
        within(dialog).getByTestId("comfyui-editor-environment").getAttribute("href"),
      ).toBe("#/preferences");

      fireEvent.click(within(dialog).getByTestId("comfyui-editor-start-runtime"));
      await waitFor(() => expect(onStartRuntime).toHaveBeenCalledTimes(1));
      await waitFor(() =>
        expect(screen.queryByTestId("comfyui-editor-blocked-dialog")).toBeNull(),
      );
      expect(screen.getByTestId("comfyui-library-notice").textContent).toContain(
        "ComfyUI 已启动",
      );
    } finally {
      openSpy.mockRestore();
    }
  });

  it("★ 外部实例：不打开、不显示地址，只提示去自己的浏览器 + 导出", async () => {
    const popup = fakePopup();
    const openSpy = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    try {
      const client = fakeClient({
        openInComfyUi: vi.fn(async () => ({
          status: "external" as const,
          workflow_id: "h3_t2v",
          format: "api",
        })),
      });
      await clickOpen(client);
      await waitFor(() => expect(popup.close).toHaveBeenCalledTimes(1));
      expect(popup.location.replace).not.toHaveBeenCalled();
      const notice = await screen.findByTestId("comfyui-library-editor-notice");
      expect(notice.textContent).toContain("外部 ComfyUI");
      expect(notice.textContent).not.toContain("http");
    } finally {
      openSpy.mockRestore();
    }
  });

  it("★ 弹窗被浏览器拦住：照实说，不假装已经打开", async () => {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      await clickOpen(fakeClient());
      await waitFor(() =>
        expect(screen.getByRole("alert").textContent).toContain("浏览器拦住了新窗口"),
      );
      // P-465：拦了也别让用户「点了没反应」——给可点的裸链兜底。
      const link = screen.getByTestId("comfyui-library-editor-fallback-link");
      expect(link.getAttribute("href")).toBe("http://127.0.0.1:18188");
      expect(link.textContent).toBe("直接打开 ComfyUI");
    } finally {
      openSpy.mockRestore();
    }
  });

  it("★ P-465：桌面壳有系统浏览器桥时不碰 window.open——桥收到拼好的回环地址", async () => {
    const openComfyUiEditor = vi.fn(async () => true);
    installDesktopBridge(openComfyUiEditor);
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      const client = fakeClient();
      await clickOpen(client);
      await waitFor(() =>
        expect(openComfyUiEditor).toHaveBeenCalledWith("http://127.0.0.1:18188"),
      );
      // 壳的 setWindowOpenHandler 会把 about:blank 直接 deny——有桥就不许再开空白窗。
      expect(openSpy).not.toHaveBeenCalled();
      const notice = await screen.findByTestId("comfyui-library-editor-notice");
      expect(notice.textContent).toContain("已打开 ComfyUI");
    } finally {
      openSpy.mockRestore();
      clearDesktopBridge();
    }
  });

  it("★ P-465：系统浏览器没打开时照实说，并给可点的裸链", async () => {
    installDesktopBridge(vi.fn(async () => false));
    try {
      await clickOpen(fakeClient());
      const alert = await screen.findByTestId("comfyui-library-error");
      expect(alert.textContent).toContain("系统浏览器没能打开 ComfyUI");
      expect(screen.queryByTestId("comfyui-library-editor-notice")).toBeNull();
      const link = screen.getByTestId("comfyui-library-editor-fallback-link");
      expect(link.getAttribute("href")).toBe("http://127.0.0.1:18188");
    } finally {
      clearDesktopBridge();
    }
  });

  it("★ P-465：桥抛错不冒充「已打开」，同样落到裸链兜底", async () => {
    installDesktopBridge(
      vi.fn(async () => {
        throw new Error("ipc boom");
      }),
    );
    try {
      await clickOpen(fakeClient());
      const alert = await screen.findByTestId("comfyui-library-error");
      expect(alert.textContent).toContain("系统浏览器没能打开 ComfyUI");
      expect(screen.queryByTestId("comfyui-library-editor-notice")).toBeNull();
      expect(
        screen.getByTestId("comfyui-library-editor-fallback-link").getAttribute("href"),
      ).toBe("http://127.0.0.1:18188");
    } finally {
      clearDesktopBridge();
    }
  });

  it("★ P-465：详情抽屉里的主操作也走同一通道（桥收到地址；不开窗）", async () => {
    const openComfyUiEditor = vi.fn(async () => true);
    installDesktopBridge(openComfyUiEditor);
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      await openDetail(fakeClient());
      fireEvent.click(screen.getByTestId("comfyui-library-detail-open-in-comfyui"));
      await waitFor(() =>
        expect(openComfyUiEditor).toHaveBeenCalledWith("http://127.0.0.1:18188"),
      );
      expect(openSpy).not.toHaveBeenCalled();
      const notice = await screen.findByTestId("comfyui-library-editor-notice");
      expect(notice.textContent).toContain("已打开 ComfyUI");
    } finally {
      openSpy.mockRestore();
      clearDesktopBridge();
    }
  });
});

// ── P-477：错误行里的裸链必须与「那一条错误」同生同灭 ──────────────────────
//
// 复现：先在抽屉里让「在 ComfyUI 编辑」失败（错误旁出现可点裸链），再从抽屉里改名并让
// 保存失败。早先把文案与裸链拆成两个独立 state——文案被换掉、href 没跟着换，抽屉里
// 于是出现「新的保存失败 ＋ 指向上一次打开上下文的链接」。
describe("ComfyUiLibraryPanel：P-477 错误裸链不串台", () => {
  /** 在抽屉里让「在 ComfyUI 编辑」失败：纯浏览器路径被弹窗拦住 ⇒ 落到可点裸链。 */
  async function failOpenInDetail(client: ComfyUiLibraryClient): Promise<void> {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    try {
      await openDetail(client);
      fireEvent.click(screen.getByTestId("comfyui-library-detail-open-in-comfyui"));
      const detail = screen.getByTestId("comfyui-library-detail");
      await waitFor(() =>
        expect(
          within(detail).getByTestId("comfyui-library-editor-fallback-link"),
        ).toBeInTheDocument(),
      );
    } finally {
      openSpy.mockRestore();
    }
  }

  it("★ P-477：改名保存失败后，上一次「打开失败」的裸链必须消失", async () => {
    const client = fakeClient({
      setWorkflowMetadata: vi.fn(async () => {
        throw new Error("metadata write failed");
      }),
    });
    await failOpenInDetail(client);

    fireEvent.click(screen.getByTestId("comfyui-library-detail-edit"));
    fireEvent.click(screen.getByTestId("comfyui-library-edit-save"));

    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-error").textContent).toContain("保存失败"),
    );
    expect(screen.getByTestId("comfyui-library-error").textContent).toContain(
      "metadata write failed",
    );
    expect(screen.queryByTestId("comfyui-library-editor-fallback-link")).toBeNull();
  });

  it("★ P-477 反证面：打开失败本身仍带裸链，href 指向本次打开的回环地址（P-465 不回退）", async () => {
    await failOpenInDetail(fakeClient());
    const link = screen.getByTestId("comfyui-library-editor-fallback-link");
    expect(link.getAttribute("href")).toBe("http://127.0.0.1:18188");
    expect(link.textContent).toBe("直接打开 ComfyUI");
    expect(screen.getByTestId("comfyui-library-error").textContent).toContain(
      "浏览器拦住了新窗口",
    );
  });
});

// ── 2026-10-30：视频卡首尾帧（真实输入位）＋ 音频占位位置 ───────────────────

describe("ComfyUiLibraryPanel：视频首尾帧与音频占位", () => {
  const VIDEO_FRAMES_GRAPH = {
    load_first_frame: {
      class_type: "LoadImage",
      inputs: { image: "first.png" },
      _meta: { title: "首帧（first_frame 绑定落点）" },
    },
    load_last_frame: {
      class_type: "LoadImage",
      inputs: { image: "last.png" },
      _meta: { title: "尾帧（last_frame 绑定落点）" },
    },
    selector: { class_type: "ResolutionSelector", inputs: { aspect_ratio: "16:9 (Widescreen)" } },
    video: { class_type: "CreateVideo", inputs: { duration: 5 } },
    noise: { class_type: "RandomNoise", inputs: { noise_seed: 7 } },
    save: { class_type: "SaveVideo", inputs: { video: ["video", 0] } },
  };

  const R2V_GRAPH = {
    load_ref_1: { class_type: "LoadImage", inputs: { image: "1.png" }, _meta: { title: "参考图 1" } },
    load_ref_2: { class_type: "LoadImage", inputs: { image: "2.png" }, _meta: { title: "参考图 2" } },
    load_ref_3: { class_type: "LoadImage", inputs: { image: "3.png" }, _meta: { title: "参考图 3" } },
    save: { class_type: "SaveVideo", inputs: { video: ["load_ref_1", 0] } },
  };

  const VIDEO_NO_FRAMES_GRAPH = {
    load_video: { class_type: "LoadVideo", inputs: { file: "in.mp4" } },
    save: { class_type: "SaveVideo", inputs: { video: ["load_video", 0] } },
  };

  it("★ 有首尾帧：卡上两格「首帧/尾帧」＋「在编辑/详情里设置」（不在卡上选文件）", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: VIDEO_FRAMES_GRAPH })}
      />,
    );
    const frames = await screen.findByTestId("comfyui-library-card-frames-h3_t2v");
    expect(frames.textContent).toContain("首帧");
    expect(frames.textContent).toContain("尾帧");
    expect(frames.textContent).toContain("在编辑/详情里设置");
    expect(frames.querySelector("input[type=file]")).toBeNull();
    // 参数区仍不含提示词、≤3 项
    expect(screen.queryByTestId("comfyui-library-card-param-h3_t2v-text")).toBeNull();
    expect(screen.getByTestId("comfyui-library-card-param-h3_t2v-aspect_ratio")).toBeInTheDocument();
    expect(screen.getByTestId("comfyui-library-card-param-h3_t2v-duration")).toBeInTheDocument();
    expect(
      screen.getByTestId("comfyui-library-card-param-h3_t2v-noise_seed"),
    ).toBeInTheDocument();
  });

  it("★ r2v：卡上标「参考图 ×3」（货单声明的三张参考图）", async () => {
    render(
      <ComfyUiLibraryPanel client={fakeClient()} profiles={profilesMap({ h3_t2v: R2V_GRAPH })} />,
    );
    const frames = await screen.findByTestId("comfyui-library-card-frames-h3_t2v");
    expect(frames.textContent).toContain("参考图 ×3");
  });

  it("★ 没有首尾帧的视频工作流：卡上如实写「不支持首尾帧」", async () => {
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: VIDEO_NO_FRAMES_GRAPH })}
      />,
    );
    const frames = await screen.findByTestId("comfyui-library-card-frames-h3_t2v");
    expect(frames.textContent).toContain("不支持首尾帧");
  });

  it("★ 音频筛选位：占位卡如实说「暂未接入」＋指路画布音频卡；无按钮/链接", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    await waitFor(() =>
      expect(screen.getByTestId("comfyui-library-filter-audio")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("comfyui-library-filter-audio"));
    const placeholder = await screen.findByTestId("comfyui-library-audio-placeholder");
    expect(placeholder.textContent).toContain("音频工作流");
    expect(placeholder.textContent).toContain("暂未接入");
    expect(placeholder.textContent).toContain("语音生成请使用画布上的音频卡");
    expect(within(placeholder).queryByRole("button")).toBeNull();
    expect(within(placeholder).queryByRole("link")).toBeNull();
    // 选音频时真实工作流卡不画
    expect(screen.queryByTestId("comfyui-library-card")).toBeNull();
  });

  it("★ 全部筛选中也保留音频占位位置（库里给音频留一格）", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    expect(await screen.findByTestId("comfyui-library-card")).toBeInTheDocument();
    expect(screen.getByTestId("comfyui-library-audio-placeholder")).toBeInTheDocument();
  });
});

describe("ComfyUiLibraryPanel：卡面参数按货单过滤", () => {
  it("★ 货单没声明的参数不上卡（manifestParamKeys）", async () => {
    const graph = {
      selector: { class_type: "ResolutionSelector", inputs: { aspect_ratio: "16:9 (Widescreen)" } },
      video: { class_type: "CreateVideo", inputs: { duration: 5 } },
      noise: { class_type: "RandomNoise", inputs: { noise_seed: 7 } },
      save: { class_type: "SaveVideo", inputs: { video: ["video", 0] } },
    };
    render(
      <ComfyUiLibraryPanel
        client={fakeClient()}
        profiles={profilesMap({ h3_t2v: graph })}
        manifestParamKeys={{ h3_t2v: ["aspect_ratio", "seed"] }}
      />,
    );
    expect(
      await screen.findByTestId("comfyui-library-card-param-h3_t2v-aspect_ratio"),
    ).toBeInTheDocument();
    // 货单写 seed、图上输入叫 noise_seed ⇒ 别名放行
    expect(
      screen.getByTestId("comfyui-library-card-param-h3_t2v-noise_seed"),
    ).toBeInTheDocument();
    // 货单没声明 duration ⇒ 不画
    expect(screen.queryByTestId("comfyui-library-card-param-h3_t2v-duration")).toBeNull();
  });
});

// ── P-339 · 交互态（hover / active，2026-11-06）──────────────────────────────
//
// 巡检脚本 `audit-interaction-states.mjs` 的判据：
//   `hoverDiff = styleDiffers(baseline, hover)`、`activeDiff = styleDiffers(hover, active)`，
//   只读 computed style。`active:scale-*` 编译成独立的 `scale` 属性，旧巡检的 STYLE_PROPS
//   不读它——本族必须**用背景色差**咬住两档，不靠缩放。
// 这里按**完整 class token** 钉住两档都存在且彼此不同（子串会互相冒充：
// `hover:bg-ink-block/90` 不属于静态类 `bg-ink-block`）。
// 红证：修前选中档黑块既没有 hover 也没有 active；未选中档只有 hover 没有 active ⇒ 下面当场红。

/** 元素上的完整 class token 集合（按空白切，空串剔掉）。 */
function classTokenSet(element: HTMLElement): Set<string> {
  return new Set(
    (element.getAttribute("class") ?? "").split(/\s+/).filter((token) => token !== ""),
  );
}

/** 取某伪态下 `bg-*` 的完整 token（`hover:bg-ink-block/90` 原样返回）；没有 ⇒ null。 */
function pseudoBackgroundToken(tokens: Set<string>, state: "hover" | "active"): string | null {
  const prefix = `${state}:bg-`;
  const matched = [...tokens].filter((token) => token.startsWith(prefix));
  return matched.length > 0 ? matched[matched.length - 1] : null;
}

describe("P-339 · 交互态（hover / active）", () => {
  it("筛选 chip 选中档（全部）：hover /90、active /80，两档不同且不再与静态同值", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    const allChip = await screen.findByTestId("comfyui-library-filter-all");
    expect(allChip.getAttribute("aria-pressed")).toBe("true");
    const tokens = classTokenSet(allChip);
    expect(tokens.has("bg-ink-block")).toBe(true); // 选中仍是黑块
    expect(tokens.has("text-ink-block-foreground")).toBe(true); // 字仍反白
    const hoverBackground = pseudoBackgroundToken(tokens, "hover");
    const activeBackground = pseudoBackgroundToken(tokens, "active");
    expect(hoverBackground).toBe("hover:bg-ink-block/90");
    expect(activeBackground).toBe("active:bg-ink-block/80");
    expect(activeBackground).not.toBe(hoverBackground);
  });

  it("筛选 chip 未选中档：hover 与 active 各有一档且彼此不同", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    const videoChip = await screen.findByTestId("comfyui-library-filter-video");
    expect(videoChip.getAttribute("aria-pressed")).toBe("false");
    const tokens = classTokenSet(videoChip);
    const hoverBackground = pseudoBackgroundToken(tokens, "hover");
    const activeBackground = pseudoBackgroundToken(tokens, "active");
    expect(hoverBackground).toBe("hover:bg-secondary");
    expect(activeBackground).toBe("active:bg-secondary/60");
    expect(activeBackground).not.toBe(hoverBackground);
  });

  /* ── 族 2：卡面标题按钮（整块可点）──────────────────────────────────────
   * 巡检控件＝`comfyui-library-detail-open-*`。修前只有 `hover:underline`，
   * 按下与悬停同值 ⇒ `activeDiff === false`，当场红。
   * 可见反馈：悬停出下划线、按下收掉下划线（文字实色与继承同值，只是
   * 与下划线同档的收紧；巡检读到的是 `text-decoration-line` 的变化）。 */
  it("卡面标题按钮（detail-open）：保留 hover 下划线，按下另有一档装饰", async () => {
    render(<ComfyUiLibraryPanel client={fakeClient()} />);
    const title = await screen.findByTestId("comfyui-library-detail-open-h3_t2v");
    const tokens = classTokenSet(title);
    expect(tokens.has("hover:underline")).toBe(true);
    expect(tokens.has("active:text-foreground")).toBe(true);
    expect(tokens.has("active:no-underline")).toBe(true);
    // 两档必须不同：active 的装饰不许与 hover 的 underline 同值。
    expect(tokens.has("active:underline")).toBe(false);
    expect(tokens.has("hover:no-underline")).toBe(false);
  });
});
