/** 卡面状态面 —— #1 失败跳脸 ＋ #7 卡面信息（2026-10-10 夜班 B4）。
 *
 * 三条判据各有出处：
 * - **失败面**照卡内失败面（打包产物中按组件名可搜：32px `TriangleAlert`（团）＋ 18px
 *   「生成失败」＋描述句（line-clamp-2 ＋ Tooltip 全文）——`canvas.generationFailed` 逐字）；
 * - **在途三句**照**卡面槽位**的取值序（打包产物中按语言键可搜）：`multiImage/multiVideo.slotLoading`
 *   ＝「生成中…」（U+2026）／`canvas.pending`＝「排队中...」／`canvas.queuePaused`＝「已暂停排队」；
 *   （订正：先前写的「`canvas.generating`＝生成中...」是出处错位——那句的现场是 popover 按钮）
 * - **空卡面**照 Toonflow（空卡中央一个占位图标）＋补身份行（#7 的现场：卡面只见
 *   「媒体＋file＋路径缺失」、`currentWorkflowId/Name` 前端零消费 ⇒ 看不到 h3_t2v）。
 *
 * ## ⚑ 补位轮（2026-10-10 21:1x）——测试形状改成**生产形状**
 *
 * 复核的极窄复查用真机钉出一条：失败/在途态**只住在 `type="placeholder"` 的卡上**
 *（`placeholder_lifecycle.add_placeholder` 建卡／`fail_placeholder` 翻错）——而先前本文件
 * 手挂 `type:"image"` ＋ `data.status`（生产 media 卡**不带** `status`）⇒ 全绿是绿在假
 * 形状上：真机上这些卡**根本没有组件**（`placeholder` 不在 nodeTypes 注册表，落 React Flow
 * 默认空白框；复核 §⑥ 实锤 `9e3c45a5`）。改法两条：
 * ①失败/在途各例改挂 `type:"placeholder"` ＋ 生产键（prompt/model/status/createdAt/
 *   mediaType/errorMessage/errorReason——键面见 `placeholder_lifecycle.py` 的 `add_placeholder` 的 `placeholder_data` 构造）；
 * ②补一组「经**真注册表**取组件再渲染」的接线用例（同类再犯时它先红）。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { createBlankMediaNode } from "../canvas/blankMediaNode";
import { MediaNode } from "./MediaNode";
import { registerDefaultNodes } from "./registerDefaultNodes";
import { NodeRegistry } from "../canvas/NodeRegistry";
import { WORKFLOW_IMAGE_SLOT_COPY } from "../canvas/errorCopy";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(cleanup);

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "n1",
    type: overrides.type ?? "image",
    data: overrides.data ?? {},
    selected: false,
    positionAbsoluteX: 0,
    positionAbsoluteY: 0,
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

/** 占位卡的**生产数据形状**（补位轮的钉子）：建卡键＝`prompt`/`model`/`status`/
 * `createdAt`/`mediaType`（`add_placeholder` `:2127-2165` 那几支循环写的就是它们），
 * 失败由 `fail_placeholder` 再补 `errorMessage`（`errorReason` 只在并发那道闸上出现）。 */
function placeholderProps(data: Record<string, unknown>): NodeProps<CanvasFlowNode> {
  return nodeProps({
    id: "ph-1",
    type: "placeholder",
    data: {
      prompt: "",
      model: "Remove Background",
      status: "generating",
      createdAt: "2026-10-10T20:30:00.000Z",
      mediaType: "image",
      ...data,
    },
  });
}

function renderNode(element: React.ReactElement) {
  return render(<ReactFlowProvider>{element}</ReactFlowProvider>);
}

describe("生产接线（补位轮）：placeholder 经真注册表 ⇒ MediaNode", () => {
  it("★ registerDefaultNodes 把 placeholder 接到 MediaNode（真机空白框那条的钉子）", () => {
    const registry = registerDefaultNodes(new NodeRegistry());
    expect(registry.getNodeComponent("placeholder")).toBe(MediaNode);
  });

  it("★ 经注册表取到的组件＋生产形状（status=error）⇒ 失败面（不是空白）", () => {
    const registry = registerDefaultNodes(new NodeRegistry());
    const Registered = registry.getNodeComponent("placeholder");
    if (!Registered) {
      throw new Error("registry.getNodeComponent('placeholder') 返回空——注册表没装上");
    }
    const { container } = render(
      <ReactFlowProvider>
        <Registered
          {...placeholderProps({
            status: "error",
            errorMessage: "本地轨的工作流 'birefnet_remove_bg' 取不到：…",
          })}
        />
      </ReactFlowProvider>,
    );
    const face = container.querySelector('[data-testid="media-node-face-failed"]');
    expect(face).not.toBeNull();
    expect(face?.textContent).toContain("生成失败");
    expect(container.textContent).toContain("birefnet_remove_bg");
  });
});

describe("MediaNode：失败跳脸（#1，卡内失败面）——生产形状＝placeholder 卡", () => {
  it("★ status=error ⇒ 卡内整幅失败面：告警图标（aria-label 生成失败）＋「生成失败」＋错误句", () => {
    const { container } = renderNode(
      <MediaNode
        {...placeholderProps({
          status: "error",
          errorMessage: "本地轨的工作流 'birefnet_remove_bg' 取不到：…",
        })}
      />,
    );
    const face = container.querySelector('[data-testid="media-node-face-failed"]');
    expect(face).not.toBeNull();
    expect(screen.getByText("生成失败")).toBeInTheDocument();
    // 32px 告警图标带 aria-label（`role="img"` ＋ aria-label 那两格）。
    expect(face?.querySelector('[role="img"][aria-label="生成失败"]')).not.toBeNull();
    expect(face?.textContent).toContain("birefnet_remove_bg");
    // 失败面里**不再有**普通徽标行那套（整幅换脸，不是加一行小字）。
    expect(container.textContent).not.toContain("路径缺失");
  });

  it("★ P-261：errorMessage 是引擎英文原因 ⇒ 卡面翻成中文可行动句，英文不上屏", () => {
    const { container } = renderNode(
      <MediaNode
        {...placeholderProps({
          status: "error",
          errorMessage: "workflow-unusable: no image_paths slot",
        })}
      />,
    );
    const description = screen.getByTestId("media-node-failure-description");
    expect(description.textContent).toBe(WORKFLOW_IMAGE_SLOT_COPY);
    // 失败面是 role=alert（原有无障碍口径保持不变）。
    expect(container.querySelector('[data-testid="media-node-face-failed"]')?.getAttribute("role")).toBe(
      "alert",
    );
    // UX-06（2026-11-02）：原话不再直接露在描述句里，但**不丢线索**——收进「查看详情」折叠。
    expect(description.textContent).not.toContain("workflow-unusable");
    expect(description.textContent).not.toContain("no image_paths slot");
    const detail = screen.getByTestId("media-node-failure-detail");
    expect(detail.tagName).toBe("DETAILS");
    expect(detail).not.toHaveAttribute("open");
    expect(detail.textContent).toContain("workflow-unusable: no image_paths slot");
    // H18：details 之外也不许出现原话——取卡面文本、减掉 details 子树再断。
    const face = container.querySelector('[data-testid="media-node-face-failed"]') as HTMLElement;
    const outside = face.cloneNode(true) as HTMLElement;
    outside.querySelector('[data-testid="media-node-failure-detail"]')?.remove();
    expect(outside.textContent).not.toContain("workflow-unusable: no image_paths slot");
  });

  it("★ UX-06：未知工程串（STARDUST_DATA_DIR 一族）⇒ 主文案不露工程串，原文进折叠", () => {
    const raw = "ENGINE_BOOT_FAILED: STARDUST_DATA_DIR not writable";
    const { container } = renderNode(
      <MediaNode
        {...placeholderProps({ status: "error", errorMessage: raw })}
      />,
    );
    const description = screen.getByTestId("media-node-failure-description");
    expect(description.textContent).not.toContain("STARDUST_DATA_DIR");
    const detail = screen.getByTestId("media-node-failure-detail");
    expect(detail.textContent).toContain(raw);
    expect(container.querySelector('[data-testid="media-node-face-failed"]')?.getAttribute("role")).toBe(
      "alert",
    );
  });

  it("status=recoverable_error ⇒ 「结果待恢复」＋固定描述句（`displayError` 链：描述句盖过原话）", () => {
    const { container } = renderNode(
      <MediaNode
        {...placeholderProps({
          status: "recoverable_error",
          errorMessage: "后端原话：连接被重置",
        })}
      />,
    );
    expect(screen.getByText("结果待恢复")).toBeInTheDocument();
    expect(screen.queryByText("生成失败")).toBeNull();
    // 描述句＝固定那句（`canvas.generationRecovery.description`；判定处
    // `displayError = stateDescription ?? …` —— recoverable 档显示固定句，**不显示**后端原话）。
    expect(container.textContent).toContain("系统没有丢掉原任务，会自动核查并补回结果。");
    expect(container.textContent).not.toContain("后端原话：连接被重置");
  });

  it("★ status=error ＋ errorReason=concurrency_limit ⇒ 并发上限档：「已达并发上限」＋CircleAlert（muted）", () => {
    const { container } = renderNode(
      <MediaNode
        {...placeholderProps({
          status: "error",
          errorMessage: "模型并发已满",
          errorReason: "concurrency_limit",
        })}
      />,
    );
    const face = container.querySelector('[data-testid="media-node-face-failed"]');
    expect(face).not.toBeNull();
    expect(face?.textContent).toContain("已达并发上限");
    expect(screen.queryByText("生成失败")).toBeNull();
    // 图标档：CircleAlert 32px 1.75 **muted**（不是红色告警团）。
    const icon = face?.querySelector('[role="img"][aria-label="已达并发上限"]');
    expect(icon).not.toBeNull();
    expect(icon?.getAttribute("class")).toContain("text-muted-foreground");
    // 标题分色：并发/恢复档走 `text-foreground`，不是 destructive。
    const title = screen.getByText("已达并发上限");
    expect(title.className).toContain("text-foreground");
    expect(title.className).not.toContain("text-destructive");
    // 错误句仍是后端原话（并发档 displayError 不到固定描述那一支）。
    expect(face?.textContent).toContain("模型并发已满");
  });
});

describe("MediaNode：生成中/排队中（#7 的 loading 半，i18n 逐字）——生产形状＝placeholder 卡", () => {
  it("status=generating ⇒ 转圈＋「生成中…」（卡面槽位 `multiImage.slotLoading`，U+2026）", () => {
    const { container } = renderNode(
      <MediaNode {...placeholderProps({ status: "generating" })} />,
    );
    const face = container.querySelector('[data-testid="media-node-face-generating"]');
    expect(face).not.toBeNull();
    // 订正（B4 复核 §3-1）按新证据改钉：卡面槽位真身＝「生成中…」（U+2026），
    // 不是 popover 按钮那句「生成中...」（ASCII 三点，`canvas.generating`）。
    expect(face?.textContent).toContain("生成中…");
    expect(face?.querySelector("svg")).not.toBeNull();
  });

  it("status=pending ⇒ 「排队中...」（槽位取 `canvas.pending`，ASCII 三点）", () => {
    renderNode(<MediaNode {...placeholderProps({ status: "pending" })} />);
    expect(screen.getByText("排队中...")).toBeInTheDocument();
  });

  it("status=queue_paused ⇒ 「已暂停排队」（槽位取 `canvas.queuePaused`）", () => {
    renderNode(<MediaNode {...placeholderProps({ status: "queue_paused" })} />);
    expect(screen.getByText("已暂停排队")).toBeInTheDocument();
    // 暂停档不许再落到「排队中...」（先前测试与注释把它锁成排队了——复核 §3-2 点的同名坑）。
    expect(screen.queryByText("排队中...")).toBeNull();
  });
});

describe("MediaNode：空卡面（#7 卡面信息）", () => {
  it("E96：空白视频卡的空态只占剩余高度，不挤掉「详细编辑」入口", () => {
    const blank = createBlankMediaNode({
      kind: "video",
      position: { x: 0, y: 0 },
      mode: "workflow",
      newNodeId: () => "blank-video",
    });
    render(
      <ReactFlowProvider defaultNodes={[blank]}>
        <MediaNode
          {...nodeProps({ id: blank.id, type: "video", data: blank.data })}
        />
      </ReactFlowProvider>,
    );

    const face = screen.getByTestId("media-node-face-empty");
    // Why 钉 class：卡体现在禁止滚动；`min-h-full flex-none` 会独占卡体，
    // DOM 里虽仍有入口，真浏览器却把它裁在卡外——jsdom 的存在性断言抓不到。
    expect(face).toHaveClass("min-h-0", "flex-1");
    expect(face).not.toHaveClass("min-h-full", "flex-none");
    expect(screen.getByTestId("media-node-detail-open")).toBeInTheDocument();
  });

  it("★ 插件卡（pluginId＋currentWorkflowId/Name、无 path）⇒ 占位图标＋身份行＋「还没生成」，不见「路径缺失」", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          type: "file",
          data: {
            pluginId: "comfyui",
            viewMode: "preview",
            model: "plugin",
            currentWorkflowId: "h3_t2v",
            currentWorkflowName: "H3 文生视频（h3_t2v）",
          },
        })}
      />,
    );
    const face = container.querySelector('[data-testid="media-node-face-idle"]');
    expect(face).not.toBeNull();
    // ★ 用户令（2026-10-30）：「空白媒体卡：卡面只保留简洁空态」——身份长串不再堆在
    // 空卡脸上（模型名/选模型都在卡面工具条摘要与「详细编辑」里）。
    expect(face?.textContent).toContain("还没生成");
    expect(face?.querySelector("svg")).not.toBeNull();
    expect(container.textContent).not.toContain("路径缺失");
    // 身份仍可见：卡面工具条摘要是工作流显示名（`currentWorkflowName`）。
    expect(container.textContent).toContain("H3 文生视频（h3_t2v）");
  });

  it("生成任务卡（只有 model_id）⇒ 卡面摘要显示 model_id（空卡脸不再堆身份行）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ data: { name: "卡", model_id: "wf-1" } })} />,
    );
    const face = container.querySelector('[data-testid="media-node-face-idle"]');
    expect(face?.textContent).toContain("还没生成");
    expect(container.textContent).toContain("wf-1");
  });

  it("既无绑定也无 model_id 的无 path 卡 ⇒ 保持「路径缺失」（那是排障入口，不误伤）", () => {
    renderNode(<MediaNode {...nodeProps({ data: { name: "没有路径" } })} />);
    expect(screen.getByText(/路径缺失/)).toBeInTheDocument();
    expect(screen.queryByText("还没生成")).toBeNull();
  });
});
