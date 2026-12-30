/** 卡上「选模型」选择框（2026-10-30 第三轮，用户令：chip → 真正的选择框）。
 *
 * 钉的是**控件这一头**：按状态列出谁、每项带能力说明、选中回调带什么、参考图能力
 * 那行说什么、空/失败/禁用三态说不说真话。
 * 判据（哪张卡能列谁）在 `standaloneWorkflows.ts`（读盘核验在那边的测试件）；
 * 本件只做「画 / 选 / 说」三件事——**不写 data**（写回由宿主 `updateNodeData` 做）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import {
  CARD_MODEL_CHIP_TESTID,
  CARD_MODEL_DISABLED_REASON_TESTID,
  CARD_MODEL_EMPTY_TESTID,
  CARD_MODEL_ERROR_TESTID,
  CARD_MODEL_LIST_TESTID,
  CARD_MODEL_LOADING_TESTID,
  CARD_MODEL_REFERENCE_HINT_TESTID,
  CardModelSelect,
  cardModelOptionTestId,
} from "./CardModelSelect";
import type { WorkflowOption } from "../canvas/generationTaskApi";

afterEach(cleanup);

/** 盘上真货单的 title（`workflow_library.list_workflows` 的 `display_name` 来源），
 * 逐字取自 `comfyui-workflows/*.manifest.json`。 */
const WORKFLOWS: readonly WorkflowOption[] = [
  {
    workflowId: "flux3_klein_t2i",
    displayName: "出图（FLUX3 Klein 本地轨——distilled 16 步）",
    mediaType: "image",
  },
  { workflowId: "h3_t2v", displayName: "H3 文生视频（h3_t2v）", mediaType: "video" },
  { workflowId: "h3_r2v", displayName: "H3 全能参考生视频（r2v）", mediaType: "video" },
  {
    workflowId: "qwen_image_edit",
    displayName: "重绘（Qwen-Image-Edit-2511 本地轨）",
    mediaType: "image",
  },
  {
    workflowId: "qwen_image_layered",
    displayName: "图层拆分（Qwen 本地轨）",
    mediaType: "image",
  },
];

interface RenderOptions {
  readonly kind?: "image" | "video";
  readonly hasSource?: boolean;
  readonly currentModelId?: string | null;
  readonly workflows?: readonly WorkflowOption[];
  readonly loadError?: string | null;
  readonly loading?: boolean;
  readonly disabled?: boolean;
  readonly disabledReason?: string;
  readonly onRetry?: () => void;
}

function renderSelect(
  onModelPick: (workflowId: string, displayName: string) => void = vi.fn(),
  options: RenderOptions = {},
): (workflowId: string, displayName: string) => void {
  render(
    <CardModelSelect
      kind={options.kind ?? "image"}
      hasSource={options.hasSource ?? false}
      currentModelId={options.currentModelId ?? null}
      workflows={options.workflows ?? WORKFLOWS}
      loadError={options.loadError ?? null}
      loading={options.loading ?? false}
      onModelPick={onModelPick}
      disabled={options.disabled ?? false}
      disabledReason={options.disabledReason}
      onRetry={options.onRetry}
    />,
  );
  return onModelPick;
}

function openList(): void {
  fireEvent.click(screen.getByTestId(CARD_MODEL_CHIP_TESTID));
}

/** 列表里真实可点的项（`canvas-card-model-option-*`）。 */
function optionIds(): string[] {
  return Array.from(document.querySelectorAll('[data-testid^="canvas-card-model-option-"]'))
    .map((element) => element.getAttribute("data-testid") ?? "")
    .map((testId) => testId.replace("canvas-card-model-option-", ""));
}

describe("按状态列出谁（真选择框）", () => {
  it("空白图片卡：只列 flux3_klein_t2i（编辑族／i2i／别家媒种都不出现）", () => {
    renderSelect(undefined, { kind: "image", hasSource: false });
    openList();
    expect(optionIds()).toEqual(["flux3_klein_t2i"]);
  });

  it("已放图的图片卡：只列 qwen_image_edit（编辑族被表挡在外面）", () => {
    renderSelect(undefined, { kind: "image", hasSource: true });
    openList();
    expect(optionIds()).toEqual(["qwen_image_edit"]);
  });

  it("空白视频卡：列出 h3_t2v 与 h3_r2v（r2v 与 t2v 同表，2026-10-30 用户令）", () => {
    renderSelect(undefined, { kind: "video", hasSource: false });
    openList();
    expect(optionIds()).toEqual(["h3_t2v", "h3_r2v"]);
  });

  it("每项带一句能力说明（文生图 / 图片编辑 / 支持参考图）", () => {
    renderSelect(undefined, { kind: "video", hasSource: false });
    openList();
    expect(screen.getByTestId(cardModelOptionTestId("h3_t2v")).textContent).toContain(
      "文生视频 · 首尾帧参考",
    );
    expect(screen.getByTestId(cardModelOptionTestId("h3_r2v")).textContent).toContain(
      "支持 3 张参考图",
    );
    cleanup();

    renderSelect(undefined, { kind: "image", hasSource: false });
    openList();
    expect(screen.getByTestId(cardModelOptionTestId("flux3_klein_t2i")).textContent).toContain(
      "文生图",
    );
    cleanup();

    renderSelect(undefined, { kind: "image", hasSource: true });
    openList();
    expect(screen.getByTestId(cardModelOptionTestId("qwen_image_edit")).textContent).toContain(
      "图片编辑",
    );
  });

  it("E96：通过文件创建的视频卡也能选 h3_t2v 与 h3_r2v", () => {
    renderSelect(undefined, { kind: "video", hasSource: true });
    openList();
    expect(optionIds()).toEqual(["h3_t2v", "h3_r2v"]);
  });

  it("清单为空：同样如实显示，不画假列表", () => {
    renderSelect(undefined, { workflows: [] });
    expect(screen.getByTestId(CARD_MODEL_EMPTY_TESTID).textContent).toContain("没有可选的工作流");
    expect(screen.queryByTestId(CARD_MODEL_LIST_TESTID)).toBeNull();
  });

  it("★ 加载中（空表＋无错误）：不显示空态、不给重试，只说「加载中」", () => {
    renderSelect(undefined, { workflows: [], loading: true, onRetry: vi.fn() });
    expect(screen.queryByTestId(CARD_MODEL_EMPTY_TESTID)).toBeNull();
    expect(screen.queryByTestId("canvas-card-model-retry")).toBeNull();
    expect(screen.getByTestId(CARD_MODEL_LOADING_TESTID).textContent).toContain("加载中");
  });

  it("加载结束且仍为空 ⇒ 才显示空态与重试（加载中的门不吞真空态）", () => {
    renderSelect(undefined, { workflows: [], loading: false, onRetry: vi.fn() });
    expect(screen.getByTestId(CARD_MODEL_EMPTY_TESTID)).toBeInTheDocument();
    expect(screen.getByTestId("canvas-card-model-retry")).toBeInTheDocument();
  });
});

describe("参考图能力（按模型说真话，不画假槽）", () => {
  it("flux3 ⇒ 该工作流不支持参考图", () => {
    renderSelect(undefined, { currentModelId: "flux3_klein_t2i" });
    expect(screen.getByTestId(CARD_MODEL_REFERENCE_HINT_TESTID).textContent).toBe(
      "该工作流不支持参考图。",
    );
  });

  it("qwen_image_edit ⇒ 原图：本卡素材（单图）", () => {
    renderSelect(undefined, { hasSource: true, currentModelId: "qwen_image_edit" });
    expect(screen.getByTestId(CARD_MODEL_REFERENCE_HINT_TESTID).textContent).toBe(
      "原图：本卡素材（单图）。",
    );
  });

  it("h3_t2v / h3_r2v ⇒ 支持参考图（在生成区选）", () => {
    renderSelect(undefined, { kind: "video", currentModelId: "h3_r2v" });
    expect(screen.getByTestId(CARD_MODEL_REFERENCE_HINT_TESTID).textContent).toContain(
      "支持参考图",
    );
  });

  it("未选 ⇒ 先说『选一个工作流后显示参考图能力』", () => {
    renderSelect(undefined, { kind: "video", currentModelId: null });
    expect(screen.getByTestId(CARD_MODEL_REFERENCE_HINT_TESTID).textContent).toContain(
      "选一个工作流",
    );
  });
});

describe("选中回调", () => {
  it("点列表项 ⇒ 回调 workflowId 与显示名；列表收起", () => {
    const onModelPick = renderSelect(undefined, { kind: "image", hasSource: false });
    openList();
    fireEvent.click(screen.getByTestId(cardModelOptionTestId("flux3_klein_t2i")));
    expect(onModelPick).toHaveBeenCalledWith(
      "flux3_klein_t2i",
      "出图（FLUX3 Klein 本地轨——distilled 16 步）",
    );
    expect(screen.queryByTestId(CARD_MODEL_LIST_TESTID)).toBeNull();
  });
});

describe("当前选择的显示", () => {
  it("已选且在清单里 ⇒ 触发框显示货单 title", () => {
    renderSelect(undefined, { currentModelId: "flux3_klein_t2i" });
    expect(screen.getByTestId(CARD_MODEL_CHIP_TESTID).textContent).toContain(
      "出图（FLUX3 Klein 本地轨——distilled 16 步）",
    );
  });

  it("已选但不在清单里（旧数据/手改）⇒ 如实显示原始 id", () => {
    renderSelect(undefined, { currentModelId: "gone_workflow" });
    expect(screen.getByTestId(CARD_MODEL_CHIP_TESTID).textContent).toContain("gone_workflow");
  });

  it("当前模型不在本状态可选列表 ⇒ 列表里以禁用项如实显示（不悄悄藏掉）", () => {
    renderSelect(undefined, { currentModelId: "qwen_image_layered" });
    openList();
    const current = document.querySelector(
      `[data-testid="${cardModelOptionTestId("qwen_image_layered")}"]`,
    );
    expect(current).not.toBeNull();
    expect(current?.textContent).toContain("本状态不可选");
  });

  it("未选 ⇒ 字段与触发框都叫「工作流」（不画假名字）", () => {
    renderSelect(undefined, { currentModelId: null });
    const chip = screen.getByTestId(CARD_MODEL_CHIP_TESTID);
    expect(chip.getAttribute("aria-label")).toBe("工作流");
    expect(chip.textContent).toContain("未选工作流");
  });
});

describe("三态说不说真话", () => {
  it("清单失败 ⇒ role=alert 原话", () => {
    renderSelect(undefined, { loadError: "workflows 503" });
    const error = screen.getByTestId(CARD_MODEL_ERROR_TESTID);
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("工作流清单没拉到");
    expect(error.textContent).toContain("workflows 503");
  });

  it("禁用 ⇒ 触发框不可点、原因常驻", () => {
    renderSelect(undefined, { disabled: true, disabledReason: "当前卡不能换模型" });
    expect((screen.getByTestId(CARD_MODEL_CHIP_TESTID) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId(CARD_MODEL_DISABLED_REASON_TESTID).textContent).toBe(
      "当前卡不能换模型",
    );
  });
});
