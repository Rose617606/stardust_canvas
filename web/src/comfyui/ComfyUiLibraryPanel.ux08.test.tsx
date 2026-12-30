/** UX-08（2026-11-02）：工作流卡降密度、标题与参数可读、右栏空态明确。
 *
 * 依据＝《整体 UI 与交互优化审计》（2026-10-30） §5.7。
 * 本件钉的是**结构与文案契约**（类名级／文本级）；栅格实际像素归真机（Playwright 截图）。
 *
 * ★ 诚实边界（H5 族）：`lg:grid-cols-2`／`line-clamp-2` 是类名断言，jsdom 不做布局；
 *   「1440 下真的是两列」只能靠真机截图，本件证不了。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import { ComfyUiLibraryPanel } from "./ComfyUiLibraryPanel";
import { ComfyUiRunConsolePanel } from "./ComfyUiRunConsolePanel";
import { deriveWorkflowProfile, type WorkflowProfile } from "./workflowProfile";
import type { ComfyUiLibraryClient } from "./comfyuiLibraryApi";
import type { ComfyUiRunClient } from "./comfyuiRunApi";
import type { WorkflowProfileMap } from "./useWorkflowProfiles";

afterEach(cleanup);

const IMAGE_GRAPH = {
  unet: { class_type: "UNETLoader", inputs: { unet_name: "a.safetensors" } },
  prompt: { class_type: "CLIPTextEncode", inputs: { text: "一个杯子" } },
  save: { class_type: "SaveImage", inputs: { images: ["prompt", 0] } },
};

const VIDEO_GRAPH = {
  unet: { class_type: "UNETLoader", inputs: { unet_name: "h.safetensors" } },
  save: { class_type: "SaveVideo", inputs: { video: ["unet", 0] } },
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
    node_types: ["KSampler"],
    agent_enabled: true,
    ...overrides,
  };
}

function fakeClient(rows: unknown[]): ComfyUiLibraryClient {
  return {
    listWorkflows: vi.fn(async () => rows),
    getWorkflow: vi.fn(async () => row()),
    exportWorkflowUrl: vi.fn((id: string) => `http://gw/api/comfyui/workflows/${id}/export`),
    fetchWorkflowGraph: vi.fn(async () => IMAGE_GRAPH),
    setAgentAccess: vi.fn(async (_id: string, enabled: boolean) => ({
      workflow_id: "h3_t2v",
      agent_enabled: enabled,
    })),
    setWorkflowMetadata: vi.fn(async () => row()),
    deleteWorkflow: vi.fn(async () => ({ workflow_id: "h3_t2v", deleted: true })),
    importWorkflow: vi.fn(async () => row()),
    preflight: vi.fn(async () => ({
      ready: true,
      workflow_id: "h3_t2v",
      workflow_title: "H3 文生视频",
      source_sha256: "a".repeat(64),
      issues: [],
      model_dependencies: [],
      input_values: [],
    })),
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
    clearDeletedBindings: vi.fn(async () => ({ workflow_id: "h3_t2v", cleared_node_ids: [] })),
  } as unknown as ComfyUiLibraryClient;
}

function renderLibrary(rows: unknown[], profiles: WorkflowProfileMap) {
  render(<ComfyUiLibraryPanel client={fakeClient(rows)} profiles={profiles} />);
}

describe("UX-08 卡片栅格密度（§5.7：1440 两列、更宽三列）", () => {
  it("栅格不再 auto-fill 挤多列：lg 两列、2xl 三列", async () => {
    renderLibrary([row()], profilesMap({ h3_t2v: IMAGE_GRAPH }));
    const grid = await screen.findByTestId("comfyui-library-rows");
    expect(grid.className).toContain("lg:grid-cols-2");
    expect(grid.className).toContain("2xl:grid-cols-3");
    // 反向：旧的自动填充（1320 宽下会挤 5 列）不许回来。
    expect(grid.className).not.toContain("auto-fill");
  });
});

describe("UX-08 标题与次要行（§5.7：两行、技术 ID 次行、不靠截断）", () => {
  it("卡片标题允许两行（line-clamp-2），不再单行 truncate", async () => {
    renderLibrary([row()], profilesMap({ h3_t2v: IMAGE_GRAPH }));
    const title = await screen.findByTestId("comfyui-library-detail-open-h3_t2v");
    expect(title.className).toContain("line-clamp-2");
    expect(title.className).not.toContain("truncate");
    expect(title.getAttribute("title")).toBe("H3 文生视频");
  });

  it("标题≠id 时，技术 id 走次要行（小字、弱色、可悬停看全）", async () => {
    renderLibrary([row()], profilesMap({ h3_t2v: IMAGE_GRAPH }));
    const idLine = await screen.findByTestId("comfyui-library-card-id-h3_t2v");
    expect(idLine.textContent).toBe("h3_t2v");
    expect(idLine.className).toContain("text-[10px]");
    expect(idLine.className).toContain("text-muted-foreground");
    expect(idLine.getAttribute("title")).toBe("h3_t2v");
  });

  it("标题与 id 相同（默认命名）不画重复的次要行", async () => {
    renderLibrary([row({ title: "h3_t2v" })], profilesMap({ h3_t2v: IMAGE_GRAPH }));
    await screen.findByTestId("comfyui-library-detail-open-h3_t2v");
    expect(screen.queryByTestId("comfyui-library-card-id-h3_t2v")).toBeNull();
  });
});

describe("UX-08 媒体类型图标＋文字（§5.7：不只靠颜色/文字单一口径）", () => {
  it("视频卡的类型标同时有图标和文字", async () => {
    renderLibrary([row()], profilesMap({ h3_t2v: VIDEO_GRAPH }));
    const badge = await screen.findByTestId("comfyui-library-card-media-h3_t2v");
    expect(badge.textContent).toContain("视频");
    expect(badge.querySelector("svg")).not.toBeNull();
  });
});

describe("UX-08 主操作文案区分「编辑 vs 执行」（§5.7）", () => {
  it("卡片主操作明说是在 ComfyUI 里编辑", async () => {
    renderLibrary([row()], profilesMap({ h3_t2v: IMAGE_GRAPH }));
    const open = await screen.findByTestId("comfyui-library-open-in-comfyui-h3_t2v");
    expect(open.textContent).toBe("在 ComfyUI 编辑");
  });
});

describe("UX-08 右栏空态（§5.7：未选择时说明从左侧选后可试跑）", () => {
  function emptyRunConsole() {
    const client = {
      listWorkflows: vi.fn(async () => [row()]),
    } as unknown as ComfyUiRunClient;
    render(
      <ComfyUiRunConsolePanel
        client={client}
        profiles={profilesMap({ h3_t2v: IMAGE_GRAPH })}
        selectedId=""
        onSelect={() => {}}
      />,
    );
  }

  it("空态告诉用户从左侧选择后可试跑，并区分「编辑」与「执行」", () => {
    emptyRunConsole();
    const empty = screen.getByTestId("comfyui-run-empty");
    expect(empty.textContent).toContain("从左侧选择");
    expect(empty.textContent).toContain("试跑");
    // UX-08 起主操作改名「在 ComfyUI 编辑」——空态必须用同一个名字（文案同源，不另起叫法）。
    expect(empty.textContent).toContain("在 ComfyUI 编辑");
  });
});
