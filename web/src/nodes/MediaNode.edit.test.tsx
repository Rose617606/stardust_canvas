/** 媒体节点上的「图片小件」三条入口 —— 单元测（2026-10-10 夜班 B2）。
 *
 * 钉的是**卡片这一头**：哪张卡上有入口、点了往那一口送什么、成功了/失败了说什么、
 * 擦除为什么禁用。传输面在 `edit/mediaEditApi.test.ts`；发什么体的判据在
 * `edit/cardEdit.test.ts` 与 `cardEdit.ts`。
 *
 * 形制照 B1 的「生成」用例（`MediaNode.generate.test.tsx`）：假 client 从
 * `MediaEditClientProvider` 注入——**不装被测物**。
 *
 * ## ★ 2026-11-11 再订正：框与 `<bbox>` token 均已收口
 * 用户令「类似参数扫描干净」：默认轨 `flux3_klein_redraw` 的货单把 `bbox/model/
 * resolution/aspect_ratio` 全列进 `ignored_params`，框没有消费方 ⇒ 界面不画框、
 * 不拼 `<bbox>` token。重绘体只保留 DTO 必填的**协议默认**：
 * `bbox {0,0,999,999}`、`resolution "2K"`，`prompt` 逐字不带 token。
 * 旧口径（框序列化进 prompt）随 `serializeRedrawBboxPrompt` 一并退役。
 */

import { useEffect, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { openMediaDetail } from "./detailTestkit";
import { ReactFlow, ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import type { CanvasFlowEdge, CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
  IMAGE_SUPER_RESOLUTION_OUTPUT_TESTID,
  IMAGE_SUPER_RESOLUTION_RESOLUTION_TESTID,
  IMAGE_SUPER_RESOLUTION_SOURCE_X4,
  IMAGE_SUPER_RESOLUTION_SUBMIT_TESTID,
} from "../edit/ImageSuperResolutionPopover";
import { LIPSYNC_DIALOG_TESTID } from "../edit/LipSyncDialog";
import { LIP_SYNC_CLOUD_ONLY_NOTICE } from "../edit/connectOps";
import {
  MediaEditClientProvider,
  type MediaEditClient,
  type MediaEditResult,
} from "../edit/mediaEditApi";
import {
  GenerateClientProvider,
  type GenerateSyncResult,
  type GenerationClient,
} from "../generation/generationApi";
import {
  OutpaintModeProvider,
  type OutpaintModeContextValue,
  type OutpaintModeRequest,
} from "../edit/OutpaintModeOverlay";
import {
  RegionSelectOverlay,
  RegionSelectProvider,
  type RegionSelectContextValue,
  type RegionSelectRequest,
} from "../edit/RegionSelectOverlay";
import type { ImageCanvasPort } from "../edit/imageCanvasPort";

afterEach(() => {
  cleanup();
  // 图片超分那一组给 `new Image()` 装了假件（量原图尺寸用）；别把它漏给下一组。
  vi.unstubAllGlobals();
});

const EDIT_PREFIX = "media-node-edit-";
const NOTE_SELECTOR = '[data-testid="media-node-edit-note"]';

/** B2 立的三条 ＋ B14 补的四条（图片）＋ E96-Ⅶ-18 的文字编辑 ＋ 三条（视频）
 *  ＋ 连线加工的「对口型」（P-484 那条判据要按它开框）。 */
type AnyEditOp =
  | "remove-bg"
  | "erase"
  | "sr"
  | "layer-decompose"
  | "redraw"
  | "outpaint"
  | "move-object"
  | "text-edit"
  | "super-resolution"
  | "extract-audio"
  | "asr"
  | "lip-sync";

function button(container: HTMLElement, op: AnyEditOp): HTMLButtonElement | null {
  return container.querySelector(`[data-testid="${EDIT_PREFIX}${op}"]`);
}

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "img-1",
    type: overrides.type ?? "image",
    data: overrides.data ?? { name: "一张图", path: "media/商品图.png" },
    selected: false,
    positionAbsoluteX: 100,
    positionAbsoluteY: 200,
    positions: overrides.positions ?? { workflow: { x: 100, y: 200 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

const OK: MediaEditResult = {
  ok: true,
  path: "output_files/edit/out.png",
  width: 512,
  height: 512,
  // P-53：成功体自报真生效／被忽略的参数（卡面提示要带上被忽略的原因）。
  applied_params: [],
  ignored_params: {},
};

function fakeClient(overrides: Partial<MediaEditClient> = {}): MediaEditClient {
  return {
    removeBackground: vi.fn(async () => OK),
    eraseImage: vi.fn(async () => OK),
    enhanceImage: vi.fn(async () => OK),
    // B14 补的 11 条：卡上真会打到的是 layer-decompose／extract-audio／asr*，
    // 其余（拼接／嵌音／唇形／重绘／扩图／移物）只走面板与「blocked」那条路——
    // 这里一并给上，免得被测件拿到 undefined 只能说"没装"。
    concatenateVideos: vi.fn(async () => ({ ok: true as const, path: "out.mp4" })),
    embedAudio: vi.fn(async () => ({ ok: true as const, path: "out.mp4" })),
    extractAudio: vi.fn(async () => ({
      ok: true as const,
      path: "output_files/edit/clip-audio.mp3",
    })),
    asr: vi.fn(async () => ({ ok: true as const, text: "", segments: [] })),
    asrMediaKit: vi.fn(async () => ({
      ok: true as const,
      path: "output_files/edit/asr-x.srt",
    })),
    asrWhisper: vi.fn(async () => ({
      ok: true as const,
      path: "output_files/edit/asr-x.srt",
    })),
    lipSync: vi.fn(async () => ({ ok: true as const, path: "out.mp4" })),
    redrawImage: vi.fn(async () => OK),
    outpaintImage: vi.fn(async () => OK),
    moveObjectImage: vi.fn(async () => OK),
    textEditImage: vi.fn(async () => OK),
    layerDecompose: vi.fn(async () => ({
      ok: true as const,
      asset_ids: ["a1", "a2"],
      node_ids: ["n1", "n2"],
      group_id: "g1",
    })),
    // 视频超分两条轨（2026-10-14 包 D）：两条都是 201 ＋ in-band 那一族
    // （`{ok:true,path}`／`{ok:false,error[,error_code]}`）。
    superResolution: vi.fn(async () => ({
      ok: true as const,
      path: "output_files/edit/sr-vid.mp4",
    })),
    // P-94：只读预览（本地轨开层时拉一次；云轨不探测）。
    superResolutionPreview: vi.fn(async () => ({
      ok: true as const,
      output_width: 1152,
      output_height: 2048,
      params: { width: 576, height: 1024, scale: 2 },
    })),
    videoUpscale: vi.fn(async () => ({
      ok: true as const,
      path: "output_files/edit/sr-vid.mp4",
    })),
    ...overrides,
  };
}

/** P-484：底栏生成口的最小假件——本组只钉「它有没有被误触发」。 */
function fakeGenerationClient(): GenerationClient {
  const ok: GenerateSyncResult = {
    ok: true,
    nodeId: "card-run",
    executionId: "exec-484",
    plan: {},
  };
  return {
    generateImage: vi.fn(async () => ok),
    submitImage: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "image",
    })),
    generateVideo: vi.fn(async () => ok),
    submitVideo: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "video",
    })),
    generateSpeech: vi.fn(async () => ({ ok: true as const, path: "a.mp3", duration: 1 })),
    submitSpeech: vi.fn(async () => ({
      ok: true as const,
      task_id: "t",
      status: "processing",
      media_type: "speech",
    })),
  };
}

/** 图片超分的档位换算要先量原图；jsdom 不会真加载图片 ⇒ 给 `new Image()` 一个
 * 立刻 `onload` 的假件（只在本组用例里装，`afterEach` 统一卸）。 */
function stubSourceImageSize(width: number, height: number): void {
  class FakeImage {
    naturalWidth = width;
    naturalHeight = height;
    crossOrigin = "";
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    set src(_value: string) {
      queueMicrotask(() => this.onload?.());
    }
  }
  vi.stubGlobal("Image", FakeImage);
}

function renderNode(
  element: React.ReactElement,
  client: MediaEditClient,
  generationClient?: GenerationClient,
) {
  // 用户令 2026-10-30：编辑块搬进「详细编辑」窗（Portal 挂 body）——
  // 旧用例仍按 `container` 查按钮，这里统一开窗 + 把查询根换成 body。
  const tree = (
    <MediaEditClientProvider value={client}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </MediaEditClientProvider>
  );
  const view = render(
    generationClient === undefined ? (
      tree
    ) : (
      <GenerateClientProvider value={generationClient}>{tree}</GenerateClientProvider>
    ),
  );
  openMediaDetail();
  return { ...view, container: document.body };
}

/** 图层拆分那组要**真打得到卡面「提示词」框**（P-370：拆分用它那一份）——
 *  提示词块只在装了 `NodeDataWriteProvider` 时才画（`nodeDataWrite.ts` 的降级口径）。
 *  写口用空实现：本组只读草稿，不验落盘（落盘在 `MediaNode.prompt.test.tsx`）。 */
function promptWriteTree(
  element: React.ReactElement,
  client: MediaEditClient,
  onWrite: (nodeId: string, patch: Record<string, unknown>) => boolean = () => true,
) {
  return (
    <MediaEditClientProvider value={client}>
      <NodeDataWriteProvider value={onWrite}>
        <ReactFlowProvider>{element}</ReactFlowProvider>
      </NodeDataWriteProvider>
    </MediaEditClientProvider>
  );
}

function renderNodeWithPromptWrites(
  element: React.ReactElement,
  client: MediaEditClient,
  onWrite?: (nodeId: string, patch: Record<string, unknown>) => boolean,
) {
  const view = render(promptWriteTree(element, client, onWrite));
  openMediaDetail();
  return { ...view, container: document.body };
}

describe("MediaNode：图片卡上的三条小件入口", () => {
  it("图片产品卡 ⇒ 三个按钮都在；擦除不再禁用（框选层落地，2026-10-14 框选包）", () => {
    const { container } = renderNode(<MediaNode {...nodeProps({})} />, fakeClient());
    expect(button(container, "remove-bg")).not.toBeNull();
    expect(button(container, "sr")).not.toBeNull();
    const erase = button(container, "erase") as HTMLButtonElement;
    expect(erase).not.toBeNull();
    // ⚑ 2026-10-14 订正（纪律 #35 划掉不删）：本行原断言 erase 恒 disabled 且卡上写着
    // 「框选工具还没做」——那条钉的是**缺口**；框选层（`edit/RegionSelectOverlay.tsx`）
    // 补上之后，擦除**可点**（开框选层），判词 `ERASE_NEEDS_REGION_REASON` 退役。
    expect(erase.disabled).toBe(false);
  });

  it("★ 点「去背景」⇒ removeBackground 收到卡上那份（path／节点 id／文件名）", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ id: "img-7", data: { name: "商品图", path: "media/p.png" } })}
      />,
      client,
    );

    fireEvent.click(button(container, "remove-bg") as HTMLElement);

    await waitFor(() => expect(client.removeBackground).toHaveBeenCalledTimes(1));
    expect(client.removeBackground).toHaveBeenCalledWith({
      image_path: "media/p.png",
      source_node_id: "img-7",
      filename: "remove-bg-img-7",
    });
    const note = container.querySelector(NOTE_SELECTOR);
    await waitFor(() => expect(note?.textContent).toContain("已经跑完"));
    expect(note?.getAttribute("role")).toBe("status");
    // 同步口：跑完才回 ⇒ 成品已入画布，提示里带"刷新可见"（同 B1 的登记）。
    expect(note?.textContent).toContain("刷新");
  });

  it("点「超分」先开尺寸层；默认 2K 按原图比例换算出目标宽高再发", async () => {
    // E96-Ⅵ-13：浮层要量原图尺寸才能按档位换算（节点 data 没有宽高）。
    stubSourceImageSize(1920, 1080);
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...nodeProps({ id: "img-3" })} />, client);
    fireEvent.click(button(container, "sr") as HTMLElement);
    expect(client.enhanceImage).not.toHaveBeenCalled();
    expect(
      container.querySelector('[data-testid="image-super-resolution-popover"]'),
    ).not.toBeNull();

    await waitFor(() =>
      expect(
        container.querySelector(`[data-testid="${IMAGE_SUPER_RESOLUTION_OUTPUT_TESTID}"]`)
          ?.textContent,
      ).toContain("2048×1152"),
    );
    fireEvent.click(
      container.querySelector(
        `[data-testid="${IMAGE_SUPER_RESOLUTION_SUBMIT_TESTID}"]`,
      ) as HTMLElement,
    );

    await waitFor(() => expect(client.enhanceImage).toHaveBeenCalledTimes(1));
    expect(client.enhanceImage).toHaveBeenCalledWith({
      image_path: "media/商品图.png",
      source_node_id: "img-3",
      filename: "sr-img-3",
      target_width: 2048,
      target_height: 1152,
    });
  });

  it("P-53：成功回体带 ignored_params ⇒ 卡面把「没生效」和原因亮出来", async () => {
    const reason = "分辨率档位设置不生效（输出尺寸跟随源图）";
    const client = fakeClient({
      enhanceImage: vi.fn(async () => ({
        ...OK,
        ignored_params: { resolution: reason },
      })),
    });
    const { container } = renderNode(<MediaNode {...nodeProps({ id: "img-3" })} />, client);
    fireEvent.click(button(container, "sr") as HTMLElement);
    // 本组只验 ignored_params 上屏：选「原始×4」免掉量原图尺寸那一跳，
    // 请求体也保持旧的"不发 target 键"形状。
    fireEvent.change(
      container.querySelector(
        `[data-testid="${IMAGE_SUPER_RESOLUTION_RESOLUTION_TESTID}"]`,
      ) as HTMLSelectElement,
      { target: { value: IMAGE_SUPER_RESOLUTION_SOURCE_X4 } },
    );
    fireEvent.click(
      container.querySelector(
        `[data-testid="${IMAGE_SUPER_RESOLUTION_SUBMIT_TESTID}"]`,
      ) as HTMLElement,
    );
    await waitFor(() => expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"));
    const note = container.querySelector(NOTE_SELECTOR)?.textContent ?? "";
    expect(note).toContain("没起作用");
    expect(note).toContain("resolution");
    expect(note).toContain(reason);
    // 仍是成功态（不是 alert）：参数被忽略不等于操作失败。
    expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("status");
  });

  it("★ 失败出声不静默：role=alert ＋ 后端 user_message 那句原话", async () => {
    const client = fakeClient({
      removeBackground: vi.fn(async () => {
        throw new Error("本地轨的工作流 'birefnet_remove_bg' 取不到：…要落在那个目录下。");
      }),
    });
    const { container } = renderNode(<MediaNode {...nodeProps({})} />, client);
    fireEvent.click(button(container, "remove-bg") as HTMLElement);
    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("birefnet_remove_bg");
  });

  it("开着的时候连点两下 ⇒ 只发一次（重入闸在卡片这一层，三个按钮一起禁用）", async () => {
    const deferred: { release: (() => void) | null } = { release: null };
    const client = fakeClient({
      removeBackground: vi.fn(
        () =>
          new Promise<MediaEditResult>((resolve) => {
            deferred.release = () => resolve(OK);
          }),
      ),
    });
    const { container } = renderNode(<MediaNode {...nodeProps({})} />, client);

    const first = button(container, "remove-bg") as HTMLButtonElement;
    fireEvent.click(first);
    fireEvent.click(first);
    expect(client.removeBackground).toHaveBeenCalledTimes(1);
    expect(first.disabled).toBe(true);
    expect((button(container, "sr") as HTMLButtonElement).disabled).toBe(true);

    deferred.release?.();
    await waitFor(() => expect(container.querySelector(NOTE_SELECTOR)).not.toBeNull());
  });

  it("没有 path 的任务卡 ⇒ 三条都不画（编辑要有图可编）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ data: { name: "卡", model_id: "wf-1" } })} />,
      fakeClient(),
    );
    expect(button(container, "remove-bg")).toBeNull();
    expect(button(container, "sr")).toBeNull();
    expect(button(container, "erase")).toBeNull();
  });

  it("★ P-458：空白媒体卡 ⇒ 详细编辑里没有选文件入口，也不画「本卡素材」区", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ data: { name: "空白图" } })} />,
      fakeClient(),
    );
    // 先钉「窗真的开了」：否则下面两条 null 断言在关着窗时也会假绿。
    expect(container.querySelector('[data-testid="media-node-detail-dialog"]')).not.toBeNull();
    expect(
      container.querySelector('[data-testid="media-node-detail-preview-empty"]'),
    ).not.toBeNull();
    // P-458（用户 2026-11-07）：「选择文件」是重复入口，已移除；空素材区不许留空行。
    expect(container.querySelector('[data-testid="media-node-file-picker"]')).toBeNull();
    expect(
      container.querySelector('[data-testid="media-node-detail-section-asset"]'),
    ).toBeNull();
  });

  it("video 卡 ⇒ 不画（这三条是图片小件）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ type: "video", data: { name: "片", path: "media/v.mp4" } })}
      />,
      fakeClient(),
    );
    expect(button(container, "remove-bg")).toBeNull();
  });
});

// ══════════════════════════════════════════════════════════════════════
// B14（2026-10-11）：图片卡补四条（图片工具条那一排）、视频卡新开一块
// （视频工具条那两条）。形态偏离与缺口逐条登记在报告栏 4。
// ══════════════════════════════════════════════════════════════════════

const VIDEO_NOTE_SELECTOR = '[data-testid="media-node-edit-video-note"]';

function videoNote(container: HTMLElement): HTMLElement | null {
  return container.querySelector(VIDEO_NOTE_SELECTOR);
}

describe("MediaNode：图片卡补的五条（图层拆分＋重绘／扩图／移动对象／文字编辑）", () => {
  it("八颗钮都在；移动对象灰度禁用（P-453），其余七颗可点", () => {
    const { container } = renderNode(<MediaNode {...nodeProps({})} />, fakeClient());
    for (const op of [
      "remove-bg",
      "sr",
      "erase",
      "layer-decompose",
      "redraw",
      "outpaint",
      "move-object",
      "text-edit",
    ] as const) {
      expect(button(container, op), `缺了 ${op}`).not.toBeNull();
    }
    // ⚑ 2026-10-14 订正（纪律 #35 划掉不删）：本行原把 outpaint 与另两条一起断言 disabled
    // ——那条钉的是缺口（合成件没做）；合成件与模式层补上之后，扩图**可点**（开模式层）。
    // 同一天（框选包）redraw 也从那条里摘出来——框选层落地 ⇒ 它同样**可点**。
    // ⚑ 2026-10-19 再订正：move-object 从 blocked 摘出——不再需要选区示意图，
    // 改成点开对话框写位置描述（见 `edit/MoveObjectDialog.tsx`）。
    // ⚑ P-453（2026-11-08 用户拍板）：移动对象先**灰度禁用、不隐藏**——入口还在，
    // 调好工作流后把 `MOVE_OBJECT_ENABLED` 改回 true 即恢复；其余七颗不受影响。
    expect((button(container, "move-object") as HTMLButtonElement).disabled).toBe(true);
    expect(container.textContent).toContain("暂不可用：指令跟随优化中");
    expect((button(container, "redraw") as HTMLButtonElement).disabled).toBe(false);
    expect((button(container, "outpaint") as HTMLButtonElement).disabled).toBe(false);
    expect((button(container, "text-edit") as HTMLButtonElement).disabled).toBe(false);
    expect((button(container, "layer-decompose") as HTMLButtonElement).disabled).toBe(false);
    // 旧判词（选区示意图）不在卡面上。
    expect(container.textContent).not.toContain("选区示意图");
  });

  it("★ E96：对话框可编辑拆分描述，提交时写回卡面并进入请求体", async () => {
    const client = fakeClient();
    const write = vi.fn(() => true);
    const { container } = renderNodeWithPromptWrites(
      <MediaNode
        {...nodeProps({ id: "img-7", data: { name: "图", path: "media/p.png" } })}
      />,
      client,
      write,
    );
    const cardPrompt = container.querySelector("#img-7-prompt-input") as HTMLTextAreaElement;
    expect(cardPrompt).not.toBeNull();
    fireEvent.change(cardPrompt, { target: { value: "  把人物和背景分开  " } });
    fireEvent.click(button(container, "layer-decompose") as HTMLElement);
    const dialog = await waitFor(() => {
      const element = container.querySelector('[data-testid="layer-decompose-dialog"]');
      expect(element).not.toBeNull();
      return element as HTMLElement;
    });
    expect(client.layerDecompose).not.toHaveBeenCalled();
    const editor = dialog.querySelector(
      '[data-testid="layer-decompose-prompt-preview"]',
    ) as HTMLTextAreaElement;
    expect(editor.value).toBe("把人物和背景分开");
    fireEvent.change(editor, { target: { value: "把商品、文字和背景分开" } });
    fireEvent.click(
      container.querySelector('[data-testid="layer-decompose-submit"]') as HTMLElement,
    );
    await waitFor(() => expect(client.layerDecompose).toHaveBeenCalledTimes(1));
    expect(write).toHaveBeenCalledWith("img-7", { prompt: "把商品、文字和背景分开" });
    expect(client.layerDecompose).toHaveBeenCalledWith({
      image_path: "media/p.png",
      prompt: "把商品、文字和背景分开",
      largest_size: 640,
      layers: 2,
      source_node_id: "img-7",
      filename: "layer-decompose-img-7",
    });
    const note = container.querySelector(NOTE_SELECTOR);
    await waitFor(() => expect(note?.textContent).toContain("2 个图层"));
    expect(note?.textContent).toContain("刷新");
  });

  it("★ P-314：对话框里换「长边尺寸」档位 ⇒ 请求体逐值带上（不是只能吃 640）", async () => {
    const client = fakeClient();
    const { container } = renderNodeWithPromptWrites(
      <MediaNode
        {...nodeProps({ id: "img-7", data: { name: "图", path: "media/p.png" } })}
      />,
      client,
    );
    fireEvent.change(container.querySelector("#img-7-prompt-input") as HTMLElement, {
      target: { value: "拆人物和背景" },
    });
    fireEvent.click(button(container, "layer-decompose") as HTMLElement);
    await waitFor(() =>
      expect(container.querySelector('[data-testid="layer-decompose-dialog"]')).not.toBeNull(),
    );
    fireEvent.change(
      container.querySelector('[data-testid="layer-decompose-largest-size"]') as HTMLElement,
      { target: { value: "1024" } },
    );
    fireEvent.click(
      container.querySelector('[data-testid="layer-decompose-submit"]') as HTMLElement,
    );
    await waitFor(() => expect(client.layerDecompose).toHaveBeenCalledTimes(1));
    expect(client.layerDecompose).toHaveBeenCalledWith({
      image_path: "media/p.png",
      prompt: "拆人物和背景",
      largest_size: 1024,
      layers: 2,
      source_node_id: "img-7",
      filename: "layer-decompose-img-7",
    });
  });

  it("★ P-372：对话框里换「图层数」⇒ 请求体带 layers（不再只能吃工作流默认 2）", async () => {
    const client = fakeClient();
    const { container } = renderNodeWithPromptWrites(
      <MediaNode
        {...nodeProps({ id: "img-7", data: { name: "图", path: "media/p.png" } })}
      />,
      client,
    );
    fireEvent.change(container.querySelector("#img-7-prompt-input") as HTMLElement, {
      target: { value: "拆人物和背景" },
    });
    fireEvent.click(button(container, "layer-decompose") as HTMLElement);
    await waitFor(() =>
      expect(container.querySelector('[data-testid="layer-decompose-dialog"]')).not.toBeNull(),
    );
    fireEvent.change(
      container.querySelector('[data-testid="layer-decompose-layers"]') as HTMLElement,
      { target: { value: "3" } },
    );
    fireEvent.click(
      container.querySelector('[data-testid="layer-decompose-submit"]') as HTMLElement,
    );
    await waitFor(() => expect(client.layerDecompose).toHaveBeenCalledTimes(1));
    expect(client.layerDecompose).toHaveBeenCalledWith({
      image_path: "media/p.png",
      prompt: "拆人物和背景",
      largest_size: 640,
      layers: 3,
      source_node_id: "img-7",
      filename: "layer-decompose-img-7",
    });
  });

  it("★ P-371：卡面提示词为空 ⇒ 提交禁用、指路去写、一个请求都不发", async () => {
    const client = fakeClient();
    const { container } = renderNodeWithPromptWrites(
      <MediaNode
        {...nodeProps({ id: "img-7", data: { name: "图", path: "media/p.png" } })}
      />,
      client,
    );
    fireEvent.click(button(container, "layer-decompose") as HTMLElement);
    const dialog = await waitFor(() => {
      const element = container.querySelector('[data-testid="layer-decompose-dialog"]');
      expect(element).not.toBeNull();
      return element as HTMLElement;
    });
    const submit = container.querySelector(
      '[data-testid="layer-decompose-submit"]',
    ) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    expect(dialog.textContent).toContain("先在本框写清图里有什么");
    fireEvent.click(submit);
    expect(client.layerDecompose).not.toHaveBeenCalled();
  });

  // ── e1 四刀补测（2026-10-29）：把 P-370 从「没有 textarea」升级为「数据源唯一」 ──
  //
  // 14 的变体 B（对话框里加一枚可见 `<input type="text">` ＋ 本地 state）能让旧的
  // 127 条全绿——它没证明"对话框只读卡面这一份"。下面两条钉的正是这一格：
  // ① 卡面 `data.prompt` 从 A 改成 B ⇒ 对话框预览**跟着**变 B（不是只在开框时抄一份）；
  // ② 在卡面提示词框里改字 ⇒ 预览跟着变（草稿就是提交的那一份）。
  // 对话框内"零可写控件"的静态判据在 `edit/LayerDecomposeDialog.test.tsx`。

  function cardWithPrompt(prompt: string): React.ReactElement {
    return (
      <MediaNode
        {...nodeProps({ id: "img-7", data: { name: "图", path: "media/p.png", prompt } })}
      />
    );
  }

  function previewText(container: HTMLElement): string | null {
    return (
      container.querySelector('[data-testid="layer-decompose-prompt-preview"]')?.textContent ??
      null
    );
  }

  it("★ P-370 数据源唯一：卡面 data.prompt 改成 B ⇒ 对话框预览跟着变 B", async () => {
    const client = fakeClient();
    const view = renderNodeWithPromptWrites(cardWithPrompt("A：先把人物抠出来"), client);
    fireEvent.click(button(view.container, "layer-decompose") as HTMLElement);
    await waitFor(() => {
      expect(view.container.querySelector('[data-testid="layer-decompose-dialog"]')).not.toBeNull();
    });
    await waitFor(() => expect(previewText(view.container)).toBe("A：先把人物抠出来"));

    // 画布文档里那一格变了（重读画布／外面改了它）⇒ 对话框预览必须跟着走。
    view.rerender(promptWriteTree(cardWithPrompt("B：把背景换成海边"), client));
    await waitFor(() => expect(previewText(view.container)).toBe("B：把背景换成海边"));
  });

  it("★ P-370 数据源唯一：在卡面提示词框改字 ⇒ 对话框预览跟着变（草稿就是提交的那份）", async () => {
    const client = fakeClient();
    const view = renderNodeWithPromptWrites(cardWithPrompt("初始那句"), client);
    fireEvent.click(button(view.container, "layer-decompose") as HTMLElement);
    await waitFor(() => {
      expect(view.container.querySelector('[data-testid="layer-decompose-dialog"]')).not.toBeNull();
    });
    const cardPrompt = view.container.querySelector("#img-7-prompt-input") as HTMLTextAreaElement;
    expect(cardPrompt).not.toBeNull();
    fireEvent.change(cardPrompt, { target: { value: "  改成这一句  " } });
    await waitFor(() => expect(previewText(view.container)).toBe("改成这一句"));
  });
});

// ══════════════════════════════════════════════════════════════════════
// 扩图接前端（2026-10-14）：从「点不到」到「点得到 · 发得出 · 拿得回」。
// 卡片这一头做两件事——**开模式层** ＋ 收到整图之后**产出请求体发出去**。
// 层本体的用例在 `edit/OutpaintModeOverlay.test.tsx`；几何/合成/预设各自有带测。
// ══════════════════════════════════════════════════════════════════════

const OUTPAINT_NODE_DATA = { name: "商品图", path: "media/p.png", width: 1024, height: 768 };

/** 记下"卡开了什么层"的假 provider（真实现挂在 `CanvasView` 上）。 */
function fakeOutpaintMode(): {
  value: OutpaintModeContextValue;
  request: { current: OutpaintModeRequest | null };
} {
  const request: { current: OutpaintModeRequest | null } = { current: null };
  const value: OutpaintModeContextValue = {
    active: null,
    startOutpaint: (next) => {
      request.current = next;
    },
    cancelOutpaint: vi.fn(),
  };
  return { value, request };
}

function renderNodeWithOutpaint(
  element: React.ReactElement,
  client: MediaEditClient,
  mode: OutpaintModeContextValue,
) {
  const view = render(
    <MediaEditClientProvider value={client}>
      <OutpaintModeProvider value={mode}>
        <ReactFlowProvider>{element}</ReactFlowProvider>
      </OutpaintModeProvider>
    </MediaEditClientProvider>,
  );
  openMediaDetail();
  return { ...view, container: document.body };
}

describe("MediaNode：扩图（点 ⇒ 开模式层 ⇒ 层交回整图 ⇒ 发）", () => {
  it("★ 点「扩图」⇒ 开层，请求里是**这张卡的那几格**（不在这里发请求）", () => {
    const client = fakeClient();
    const mode = fakeOutpaintMode();
    const { container } = renderNodeWithOutpaint(
      <MediaNode {...nodeProps({ id: "img-9", data: OUTPAINT_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "outpaint") as HTMLElement);

    expect(mode.request.current).not.toBeNull();
    expect(mode.request.current?.nodeId).toBe("img-9");
    expect(mode.request.current?.sourcePath).toBe("media/p.png");
    expect(mode.request.current?.sourceName).toBe("商品图");
    // ★ 点的那一下**不发**——体要等层里合成出来的那张整图。
    expect(client.outpaintImage).not.toHaveBeenCalled();
    // 也没把状态改成"跑着"（那是按下层里「生成」之后的事）。
    expect(container.querySelector(NOTE_SELECTOR)).toBeNull();
  });

  it("★ 层交回原图＋offsets ⇒ 产出**九格**的请求体（aspect_ratio＝最终画布宽高比）", async () => {
    const client = fakeClient();
    const mode = fakeOutpaintMode();
    const { container } = renderNodeWithOutpaint(
      <MediaNode {...nodeProps({ id: "img-9", data: OUTPAINT_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "outpaint") as HTMLElement);
    mode.request.current?.onSubmit({
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: { left: 64, top: 16, right: 128, bottom: 32 },
      targetWidth: 1536,
      targetHeight: 1152,
    });

    await waitFor(() => expect(client.outpaintImage).toHaveBeenCalledTimes(1));
    expect(client.outpaintImage).toHaveBeenCalledWith({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      aspect_ratio: 1536 / 1152,
      source_node_id: "img-9",
      filename: "outpaint-img-9",
      offset_left: 64,
      offset_top: 16,
      offset_right: 128,
      offset_bottom: 32,
    });
    // 「拿得回结果」：完成态与另几条同一口径（成品已入画布，刷新可见）。
    const note = container.querySelector(NOTE_SELECTOR);
    await waitFor(() => expect(note?.textContent).toContain("已经跑完"));
    expect(note?.textContent).toContain("扩图");
    expect(note?.textContent).toContain("刷新");
    expect(note?.getAttribute("role")).toBe("status");
  });

  it("★ P-452：层交回 2736×1536 / 零 offsets ⇒ 九格请求体照发（不被本地单维 1536 上限拒）", async () => {
    const client = fakeClient();
    const mode = fakeOutpaintMode();
    const { container } = renderNodeWithOutpaint(
      <MediaNode {...nodeProps({ id: "img-9", data: OUTPAINT_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "outpaint") as HTMLElement);
    mode.request.current?.onSubmit({
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: { left: 0, top: 0, right: 0, bottom: 0 },
      targetWidth: 2736,
      targetHeight: 1536,
    });

    await waitFor(() => expect(client.outpaintImage).toHaveBeenCalledTimes(1));
    expect(client.outpaintImage).toHaveBeenCalledWith({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      aspect_ratio: 2736 / 1536,
      source_node_id: "img-9",
      filename: "outpaint-img-9",
      offset_left: 0,
      offset_top: 0,
      offset_right: 0,
      offset_bottom: 0,
    });
    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"),
    );
  });

  it("★ 发失败不静默：role=alert ＋ 后端那一句原话", async () => {
    const client = fakeClient({
      outpaintImage: vi.fn(async () => {
        throw new Error("扩图失败：图片尺寸超出模型上限。");
      }),
    });
    const mode = fakeOutpaintMode();
    const { container } = renderNodeWithOutpaint(
      <MediaNode {...nodeProps({ id: "img-9", data: OUTPAINT_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "outpaint") as HTMLElement);
    mode.request.current?.onSubmit({
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: { left: 0, top: 0, right: 0, bottom: 0 },
      targetWidth: 1024,
      targetHeight: 768,
    });

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("超出模型上限");
  });

  it("★ 画布外（没有那一层）⇒ 降级说清，不装作开了", () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "img-9", data: OUTPAINT_NODE_DATA })} />,
      client,
    );
    fireEvent.click(button(container, "outpaint") as HTMLElement);
    expect(client.outpaintImage).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert");
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("模式层");
  });
});

// ══════════════════════════════════════════════════════════════════════
// 擦除／重绘接框选（2026-10-14 框选包）：从「点不到」到「点得到 · 发得出 · 拿得回」。
// 卡片这一头做两件事——**开框选层** ＋ 收到「源图换的 PNG ＋ 千分框」之后
// **产出请求体发出去**。层本体的用例在 `edit/RegionSelectOverlay.test.tsx`；
// 几何/判词/体构造各自有带测。
// ══════════════════════════════════════════════════════════════════════

const REGION_NODE_DATA = { name: "商品图", path: "media/p.png" };

/** 记下"卡开了哪一层、开的什么口"的假 provider（真实现挂在 `CanvasView` 上）。 */
function fakeRegionSelect(): {
  value: RegionSelectContextValue;
  request: { current: RegionSelectRequest | null };
} {
  const request: { current: RegionSelectRequest | null } = { current: null };
  const value: RegionSelectContextValue = {
    active: null,
    startRegionSelect: (next) => {
      request.current = next;
    },
    cancelRegionSelect: vi.fn(),
  };
  return { value, request };
}

function renderNodeWithRegion(
  element: React.ReactElement,
  client: MediaEditClient,
  mode: RegionSelectContextValue,
) {
  const view = render(
    <MediaEditClientProvider value={client}>
      <RegionSelectProvider value={mode}>
        <ReactFlowProvider>{element}</ReactFlowProvider>
      </RegionSelectProvider>
    </MediaEditClientProvider>,
  );
  openMediaDetail();
  return { ...view, container: document.body };
}

describe("MediaNode：擦除／重绘（点 ⇒ 开框选层 ⇒ 层交回料 ⇒ 发）", () => {
  it("★ 点「擦除」⇒ 开层，请求里是**这张卡的那几格**（不在这里发请求，也不改成跑着）", () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "erase") as HTMLElement);

    expect(mode.request.current).not.toBeNull();
    expect(mode.request.current?.kind).toBe("erase");
    expect(mode.request.current?.nodeId).toBe("img-9");
    expect(mode.request.current?.sourcePath).toBe("media/p.png");
    expect(mode.request.current?.sourceName).toBe("商品图");
    // ★ 点的那一下**不发**——体要等层里框出来 ＋ 源图换壳。
    expect(client.eraseImage).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)).toBeNull();
  });

  it("★ 点「重绘」⇒ 开的是**同一层**的另一个口（kind=redraw）", () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "redraw") as HTMLElement);

    expect(mode.request.current?.kind).toBe("redraw");
    expect(client.redrawImage).not.toHaveBeenCalled();
  });

  it("★ 擦除：层交回提示词 ⇒ 请求体固定 2K、无 bboxes/aspect（文件名 `erase-<nodeId>`）", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "erase") as HTMLElement);
    mode.request.current?.onSubmit({
      kind: "erase",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "擦掉画面左侧的行人",
    });

    await waitFor(() => expect(client.eraseImage).toHaveBeenCalledTimes(1));
    expect(client.eraseImage).toHaveBeenCalledWith({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      prompt: "擦掉画面左侧的行人",
      source_node_id: "img-9",
      filename: "erase-img-9",
    });
    const note = container.querySelector(NOTE_SELECTOR);
    await waitFor(() => expect(note?.textContent).toContain("已经跑完"));
    expect(note?.textContent).toContain("擦除");
    expect(note?.textContent).toContain("刷新");
    expect(note?.getAttribute("role")).toBe("status");
  });

  it("★ 擦除：提示词前后空白 trim；空提示词在构建层当场拒绝、不发请求", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "erase") as HTMLElement);
    mode.request.current?.onSubmit({
      kind: "erase",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "  擦掉画面左侧的行人  ",
    });
    await waitFor(() => expect(client.eraseImage).toHaveBeenCalledTimes(1));
    expect((client.eraseImage as ReturnType<typeof vi.fn>).mock.calls[0][0]).toMatchObject({
      prompt: "擦掉画面左侧的行人",
    });
  });

  it("★ 重绘：层交回提示词 ⇒ 整图 bbox＋固定 2K；无 model、无 <bbox> token", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "redraw") as HTMLElement);
    mode.request.current?.onSubmit({
      kind: "redraw",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "换成蓝天",
    });

    await waitFor(() => expect(client.redrawImage).toHaveBeenCalledTimes(1));
    expect(client.redrawImage).toHaveBeenCalledWith({
      image_data_uri: "data:image/png;base64,AAAA",
      bbox: { x1: 0, y1: 0, x2: 999, y2: 999 },
      resolution: "2K",
      prompt: "换成蓝天",
      source_node_id: "img-9",
      filename: "redraw-img-9",
    });
    const note = container.querySelector(NOTE_SELECTOR);
    await waitFor(() => expect(note?.textContent).toContain("重绘"));
    expect(note?.textContent).toContain("刷新");
  });

  it("★ 文字编辑：点 ⇒ 开框选层（kind=text-edit），不在点的那一下发", () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "text-edit") as HTMLElement);

    expect(mode.request.current?.kind).toBe("text-edit");
    expect(mode.request.current?.sourcePath).toBe("media/p.png");
    expect(client.textEditImage).not.toHaveBeenCalled();
  });

  it("★ 文字编辑（有框）：层交回 bbox ＋ prompt ⇒ 请求体带 bbox", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "text-edit") as HTMLElement);
    mode.request.current?.onSubmit({
      kind: "text-edit",
      imageDataUri: "data:image/png;base64,AAAA",
      bbox: { x1: 100, y1: 100, x2: 500, y2: 500 },
      prompt: "把英文改成中文",
    });

    await waitFor(() => expect(client.textEditImage).toHaveBeenCalledTimes(1));
    expect(client.textEditImage).toHaveBeenCalledWith({
      image_data_uri: "data:image/png;base64,AAAA",
      bbox: { x1: 100, y1: 100, x2: 500, y2: 500 },
      prompt: "把英文改成中文",
      source_node_id: "img-9",
      filename: "text-edit-img-9",
    });
    const note = container.querySelector(NOTE_SELECTOR);
    await waitFor(() => expect(note?.textContent).toContain("文字编辑"));
    expect(note?.textContent).toContain("刷新");
  });

  it("★ 文字编辑（无框）：只交 prompt ⇒ 请求体**没有 bbox 键**（不造假框）", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "text-edit") as HTMLElement);
    mode.request.current?.onSubmit({
      kind: "text-edit",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "把包装上的英文改成中文",
    });

    await waitFor(() => expect(client.textEditImage).toHaveBeenCalledTimes(1));
    const body = (client.textEditImage as unknown as { mock: { calls: unknown[][] } })
      .mock.calls[0][0] as Record<string, unknown>;
    expect(body).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      prompt: "把包装上的英文改成中文",
      source_node_id: "img-9",
      filename: "text-edit-img-9",
    });
    expect("bbox" in body).toBe(false);
  });

  it("★ 发失败不静默：role=alert ＋ 后端那一句原话", async () => {
    const client = fakeClient({
      eraseImage: vi.fn(async () => {
        throw new Error("擦除失败：这张图太大了。");
      }),
    });
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );

    fireEvent.click(button(container, "erase") as HTMLElement);
    mode.request.current?.onSubmit({
      kind: "erase",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "擦掉行人",
    });

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("太大了");
  });

  it("★ 画布外（没有那一层）⇒ 降级说清，不装作开了", () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
    );
    fireEvent.click(button(container, "erase") as HTMLElement);
    expect(client.eraseImage).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert");
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("框选");
  });
});

// ══════════════════════════════════════════════════════════════════════
// P-447：重绘前按长边尺寸 2048 预缩放（方案 1a）——卡面要说清"已缩放"。
// 层那一头的缩放/交料在 `edit/RegionSelectOverlay.test.tsx`；这里钉卡片收到
// `sourceScale` 之后的上屏：执行中、完成、≤2048 不提、失败不被覆盖、请求体旧字段不变。
// ══════════════════════════════════════════════════════════════════════

describe("MediaNode：P-447 重绘预缩放的卡面提示", () => {
  const DOWNSCALE = {
    fromWidth: 8192,
    fromHeight: 4416,
    toWidth: 2048,
    toHeight: 1104,
  } as const;

  function submitRedraw(
    mode: ReturnType<typeof fakeRegionSelect>,
    payload: {
      resolution?: "1K" | "2K" | "4K";
      sourceScale?: typeof DOWNSCALE;
      prompt?: string;
    } = {},
  ): void {
    mode.request.current?.onSubmit({
      kind: "redraw",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: payload.prompt ?? "换成蓝天",
      ...(payload.sourceScale === undefined ? {} : { sourceScale: payload.sourceScale }),
    });
  }

  it("★ 执行中 note 说清缩放（长边尺寸 2048、原图 8192×4416、缩后 2048×1104）", async () => {
    let release!: (result: MediaEditResult) => void;
    const pending = new Promise<MediaEditResult>((resolve) => {
      release = resolve;
    });
    const client = fakeClient({ redrawImage: vi.fn(() => pending) });
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );
    fireEvent.click(button(container, "redraw") as HTMLElement);
    submitRedraw(mode, { sourceScale: DOWNSCALE });

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("正在处理"),
    );
    const note = container.querySelector(NOTE_SELECTOR)?.textContent ?? "";
    expect(note).toContain("长边尺寸 2048");
    expect(note).toContain("8192×4416");
    expect(note).toContain("2048×1104");
    expect(note).not.toContain("最长边");

    release(OK);
    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"),
    );
  });

  it("★ 完成 note 同时给「已缩」与「成品尺寸」", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );
    fireEvent.click(button(container, "redraw") as HTMLElement);
    submitRedraw(mode, { sourceScale: DOWNSCALE });

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"),
    );
    const note = container.querySelector(NOTE_SELECTOR)?.textContent ?? "";
    expect(note).toContain("长边尺寸 2048");
    expect(note).toContain("8192×4416");
    expect(note).toContain("2048×1104");
    // 成品尺寸取回体那两格（fakeClient 的 OK 是 512×512）。
    expect(note).toContain("成品 512×512");
    expect(note).not.toContain("最长边");
  });

  it("★ ≤2048（未缩放）⇒ 卡面一句缩放提示都不出现", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );
    fireEvent.click(button(container, "redraw") as HTMLElement);
    submitRedraw(mode);

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"),
    );
    const note = container.querySelector(NOTE_SELECTOR)?.textContent ?? "";
    expect(note).not.toContain("长边尺寸");
    expect(note).not.toContain("已缩");
  });

  it("★ 旧货单 ignored「跟随源图」在缩放场景被替换成真话（不再说跟随未缩放源图）", async () => {
    const client = fakeClient({
      redrawImage: vi.fn(async () => ({
        ...OK,
        ignored_params: {
          resolution: "FLUX3 本地轨输出尺寸跟随源图，分辨率设置暂不生效",
          aspect_ratio: "FLUX3 本地轨输出宽高比跟随源图比例，比例设置暂不生效",
        },
      })),
    });
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );
    fireEvent.click(button(container, "redraw") as HTMLElement);
    submitRedraw(mode, { sourceScale: DOWNSCALE });

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"),
    );
    const note = container.querySelector(NOTE_SELECTOR)?.textContent ?? "";
    expect(note).toContain("长边尺寸 2048");
    expect(note).toContain("分辨率档位设置不生效");
    expect(note).toContain("宽高比设置不生效");
    expect(note).not.toContain("跟随源图");
  });

  it("★ ≤2048 ＋ 新货单 ignored 文案 ⇒ 不出「已缩到…」句；限定句「不超过 2048 保持原样」在", async () => {
    // 新货单两句与 `flux3_klein_redraw.manifest.json` 同一句（python 契约另钉货单原始内容）。
    // 这一格防的是验收 grep「长边尺寸」误命中：≤2048 时只该出现货单的限定句，
    // 不该出现本笔的「已缩到…再重绘」句。
    const client = fakeClient({
      redrawImage: vi.fn(async () => ({
        ...OK,
        width: 2048,
        height: 1152,
        ignored_params: {
          resolution:
            "画布重绘 UI 会在送模型前把源图长边尺寸缩到 2048（不超过 2048 保持原样）；FLUX3 本地轨输出尺寸跟随源图，分辨率档位设置不生效",
          aspect_ratio:
            "画布重绘 UI 会把源图按长边尺寸缩到 2048（不超过 2048 保持原样）；FLUX3 本地轨输出宽高比跟随源图比例，宽高比设置不生效",
        },
      })),
    });
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );
    fireEvent.click(button(container, "redraw") as HTMLElement);
    // 2048×1152 ⇒ 不缩放（payload 不带 sourceScale）；比例不再随 payload 发。
    submitRedraw(mode);

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"),
    );
    const note = container.querySelector(NOTE_SELECTOR)?.textContent ?? "";
    expect(note).toContain("画布重绘 UI");
    expect(note).toContain("不超过 2048 保持原样");
    expect(note).toContain("分辨率档位设置不生效");
    expect(note).toContain("宽高比设置不生效");
    // 本笔的缩放提示一个字都不该出现（含「缩放」这个词——新货单句已改成「缩到」）。
    expect(note).not.toContain("已缩到");
    expect(note).not.toContain("再重绘");
    expect(note).not.toContain("缩放");
    expect(note).not.toContain("源图 2048×1152 的长边超过");
    expect(note).not.toContain("成品 2048×1152");
  });

  it("★ 失败文案不被缩放提示覆盖（只说失败原因）", async () => {
    const client = fakeClient({
      redrawImage: vi.fn(async () => {
        throw new Error("重绘失败：显存不足。");
      }),
    });
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );
    fireEvent.click(button(container, "redraw") as HTMLElement);
    submitRedraw(mode, { sourceScale: DOWNSCALE });

    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert"),
    );
    const note = container.querySelector(NOTE_SELECTOR)?.textContent ?? "";
    expect(note).toContain("显存不足");
    expect(note).not.toContain("长边尺寸");
  });

  it("★ 请求体旧字段逐字不变（sourceScale 只上屏，不进请求体）", async () => {
    const client = fakeClient();
    const mode = fakeRegionSelect();
    const { container } = renderNodeWithRegion(
      <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />,
      client,
      mode.value,
    );
    fireEvent.click(button(container, "redraw") as HTMLElement);
    submitRedraw(mode, { sourceScale: DOWNSCALE });

    await waitFor(() => expect(client.redrawImage).toHaveBeenCalledTimes(1));
    const body = (client.redrawImage as unknown as { mock: { calls: unknown[][] } })
      .mock.calls[0][0] as Record<string, unknown>;
    expect(body).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      bbox: { x1: 0, y1: 0, x2: 999, y2: 999 },
      resolution: "2K",
      prompt: "换成蓝天",
      source_node_id: "img-9",
      filename: "redraw-img-9",
    });
    expect("sourceScale" in body).toBe(false);
  });
});

// ══════════════════════════════════════════════════════════════════════
// 移物改「单图＋位置描述」（2026-10-19 定稿）：点 ⇒ 开对话框 ⇒ 填描述 ⇒ 发。
// 两图（选区示意图＋源图）语义作废。对话框本体的用例在
// `edit/MoveObjectDialog.test.tsx`；体构造在 `edit/mediaEditOps.test.ts`。
// ══════════════════════════════════════════════════════════════════════

const MOVE_OBJECT_DIALOG_SELECTOR = '[data-testid="move-object-dialog"]';
const MOVE_OBJECT_INPUT_SELECTOR = '[data-testid="move-object-position-input"]';
const MOVE_OBJECT_SUBMIT_SELECTOR = '[data-testid="move-object-submit"]';
const MOVE_OBJECT_CANCEL_SELECTOR = '[data-testid="move-object-cancel"]';
const MOVE_OBJECT_ERROR_SELECTOR = '[data-testid="move-object-error"]';

function moveInput(container: HTMLElement): HTMLTextAreaElement {
  return container.querySelector(MOVE_OBJECT_INPUT_SELECTOR) as HTMLTextAreaElement;
}

function typeMovePrompt(container: HTMLElement, value: string): void {
  fireEvent.change(moveInput(container), { target: { value } });
}

describe("MediaNode：移动对象灰度（P-453，默认关闭）", () => {
  const grayMoveNode = () =>
    nodeProps({ id: "img-7", data: { name: "商品图", path: "media/p.png" } });

  it("★ 默认禁用但可见；原因可读（aria-describedby 指到可见小字）；点击不开框、不发单", () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...grayMoveNode()} />, client);
    const moveButton = button(container, "move-object") as HTMLButtonElement;
    expect(moveButton).not.toBeNull();
    expect(moveButton.disabled).toBe(true);
    // 禁用理由走**可见小字**＋aria-describedby（disabled 元素的 title 常不触发）。
    expect(moveButton.getAttribute("aria-describedby")).toBe(
      "media-node-edit-move-object-note",
    );
    const reason = container.querySelector("#media-node-edit-move-object-note");
    expect(reason?.textContent).toBe("暂不可用：指令跟随优化中");
    expect(moveButton.title).toBe("暂不可用：指令跟随优化中");
    // 原生 disabled 挡住点击：不开对话框、不发请求、卡上不留状态。
    fireEvent.click(moveButton);
    expect(container.querySelector(MOVE_OBJECT_DIALOG_SELECTOR)).toBeNull();
    expect(client.moveObjectImage).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)).toBeNull();
  });

  it("★ 开关打开（注入 moveObjectEnabled=true）⇒ 点开对话框（发单链路一行未删）", () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode {...grayMoveNode()} moveObjectEnabled />,
      client,
    );
    fireEvent.click(button(container, "move-object") as HTMLElement);
    expect(container.querySelector(MOVE_OBJECT_DIALOG_SELECTOR)).not.toBeNull();
    expect(client.moveObjectImage).not.toHaveBeenCalled();
    // 开关开回时，顶部帮助句不能还挂着「暂不可用」（两处同源，不各说各话）。
    expect(container.textContent).not.toContain("移动对象暂不可用");
  });
});

describe("MediaNode：移动对象（点 ⇒ 对话框 ⇒ 位置描述 ⇒ 发）", () => {
  const moveNode = () => (
    <MediaNode
      {...nodeProps({ id: "img-7", data: { name: "商品图", path: "media/p.png" } })}
      moveObjectEnabled
    />
  );

  it("★ 点「移动对象」⇒ 开对话框（不是框选层），一跳都不发", () => {
    const client = fakeClient();
    const { container } = renderNode(moveNode(), client);
    fireEvent.click(button(container, "move-object") as HTMLElement);

    const dialog = container.querySelector(MOVE_OBJECT_DIALOG_SELECTOR);
    expect(dialog).not.toBeNull();
    expect(dialog?.textContent).toContain("位置描述");
    expect(moveInput(container).placeholder).toBe("例如：把画面里的红方块移到右上角");
    expect(client.moveObjectImage).not.toHaveBeenCalled();
    // 点的那一下也不把卡变成"跑着"。
    expect(container.querySelector(NOTE_SELECTOR)).toBeNull();
  });

  it("★ 空/纯空白 ⇒ 对话框内联报错、不发请求、输入保留", () => {
    const client = fakeClient();
    const { container } = renderNode(moveNode(), client);
    fireEvent.click(button(container, "move-object") as HTMLElement);

    fireEvent.click(container.querySelector(MOVE_OBJECT_SUBMIT_SELECTOR) as HTMLElement);
    const emptyError = container.querySelector(MOVE_OBJECT_ERROR_SELECTOR);
    expect(emptyError).not.toBeNull();
    expect(emptyError?.getAttribute("role")).toBe("alert");

    typeMovePrompt(container, "   ");
    fireEvent.click(container.querySelector(MOVE_OBJECT_SUBMIT_SELECTOR) as HTMLElement);
    expect(container.querySelector(MOVE_OBJECT_ERROR_SELECTOR)).not.toBeNull();
    expect(moveInput(container).value).toBe("   ");
    expect(client.moveObjectImage).not.toHaveBeenCalled();
  });

  it("★ 超长（>500）⇒ 同一格本地挡住，输入保留", () => {
    const client = fakeClient();
    const { container } = renderNode(moveNode(), client);
    fireEvent.click(button(container, "move-object") as HTMLElement);

    const longPrompt = "长".repeat(501);
    typeMovePrompt(container, longPrompt);
    fireEvent.click(container.querySelector(MOVE_OBJECT_SUBMIT_SELECTOR) as HTMLElement);

    expect(container.querySelector(MOVE_OBJECT_ERROR_SELECTOR)?.textContent).toContain("500");
    expect(moveInput(container).value).toBe(longPrompt);
    expect(client.moveObjectImage).not.toHaveBeenCalled();
  });

  it("★ 提交成功 ⇒ 体恰一条源图＋prompt（resolution 默认 2K）；对话框关闭、卡上说完成", async () => {
    const client = fakeClient();
    const { container } = renderNode(moveNode(), client);
    fireEvent.click(button(container, "move-object") as HTMLElement);

    typeMovePrompt(container, "把画面里的红方块移到右上角");
    fireEvent.click(container.querySelector(MOVE_OBJECT_SUBMIT_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.moveObjectImage).toHaveBeenCalledTimes(1));
    expect(client.moveObjectImage).toHaveBeenCalledWith({
      image_paths: ["media/p.png"],
      prompt: "把画面里的红方块移到右上角",
      resolution: "2K",
      source_node_id: "img-7",
      filename: "move-object-img-7",
    });
    await waitFor(() =>
      expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("已经跑完"),
    );
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("移动对象");
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("刷新");
    expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("status");
    // 成功后收对话框。
    expect(container.querySelector(MOVE_OBJECT_DIALOG_SELECTOR)).toBeNull();
  });

  it("★ 移物选 1K ⇒ 提交体带 1K，不再被固定 2K 覆盖", async () => {
    const client = fakeClient();
    const { container } = renderNode(moveNode(), client);
    fireEvent.click(button(container, "move-object") as HTMLElement);
    fireEvent.change(
      container.querySelector('[data-testid="move-object-resolution"]') as HTMLSelectElement,
      { target: { value: "1K" } },
    );
    typeMovePrompt(container, "移到左上角");
    fireEvent.click(container.querySelector(MOVE_OBJECT_SUBMIT_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.moveObjectImage).toHaveBeenCalledTimes(1));
    expect(client.moveObjectImage).toHaveBeenCalledWith({
      image_paths: ["media/p.png"],
      prompt: "移到左上角",
      resolution: "1K",
      source_node_id: "img-7",
      filename: "move-object-img-7",
    });
  });

  it("★ 服务端失败 ⇒ 对话框留着、亮原话、输入保留、没有假成功", async () => {
    const client = fakeClient({
      moveObjectImage: vi.fn(async () => {
        throw new Error("移动对象失败：位置描述与画面不符。");
      }),
    });
    const { container } = renderNode(moveNode(), client);
    fireEvent.click(button(container, "move-object") as HTMLElement);

    typeMovePrompt(container, "把红方块移到右上角");
    fireEvent.click(container.querySelector(MOVE_OBJECT_SUBMIT_SELECTOR) as HTMLElement);

    await waitFor(() =>
      expect(container.querySelector(MOVE_OBJECT_ERROR_SELECTOR)?.textContent).toContain(
        "位置描述与画面不符",
      ),
    );
    // 对话框还在、输入还是原来那句；卡面把失败亮出来（不是"完成"）。
    expect(container.querySelector(MOVE_OBJECT_DIALOG_SELECTOR)).not.toBeNull();
    expect(moveInput(container).value).toBe("把红方块移到右上角");
    expect(container.querySelector(NOTE_SELECTOR)?.getAttribute("role")).toBe("alert");
    expect(container.querySelector(NOTE_SELECTOR)?.textContent).toContain("位置描述与画面不符");
  });

  it("★ 「取消」⇒ 关对话框、不发请求、卡上不留状态", () => {
    const client = fakeClient();
    const { container } = renderNode(moveNode(), client);
    fireEvent.click(button(container, "move-object") as HTMLElement);
    typeMovePrompt(container, "把红方块移到右上角");
    fireEvent.click(container.querySelector(MOVE_OBJECT_CANCEL_SELECTOR) as HTMLElement);

    expect(container.querySelector(MOVE_OBJECT_DIALOG_SELECTOR)).toBeNull();
    expect(client.moveObjectImage).not.toHaveBeenCalled();
    expect(container.querySelector(NOTE_SELECTOR)).toBeNull();
  });
});

describe("MediaNode：视频卡上的一块（音频分离／字幕生成）", () => {  const videoProps = () =>
    nodeProps({ id: "vid-5", type: "video", data: { name: "片", path: "media/clip.mp4" } });

  it("两颗钮＋语言四档都在；图片那几条不画", () => {
    const { container } = renderNode(<MediaNode {...videoProps()} />, fakeClient());
    expect(button(container, "extract-audio")).not.toBeNull();
    expect(button(container, "asr")).not.toBeNull();
    expect(button(container, "remove-bg")).toBeNull();
    const select = container.querySelector(
      '[data-testid="media-node-edit-asr-language"]',
    ) as HTMLSelectElement;
    expect(select).not.toBeNull();
    // P-51：新增 auto 档（对三档口径的故意偏离，登记在 `mediaEditOps.ts`）。
    expect(Array.from(select.options).map((option) => option.value)).toEqual([
      "auto",
      "zh",
      "en",
      "other",
    ]);
    // P-51：UI 缺省＝`auto`（曾取 `en`）。
    expect(select.value).toBe("auto");
  });

  it("★ 点「音频分离」⇒ extractAudio 收到卡上那份（文件名＝源名去扩展名＋-audio）", async () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "extract-audio") as HTMLElement);
    await waitFor(() => expect(client.extractAudio).toHaveBeenCalledTimes(1));
    expect(client.extractAudio).toHaveBeenCalledWith({
      video_path: "media/clip.mp4",
      source_node_id: "vid-5",
      filename: "clip-audio",
    });
    await waitFor(() => expect(videoNote(container)?.textContent).toContain("clip-audio.mp3"));
  });

  it("★ 抽音的 in-band 失败（201 ＋ ok:false）⇒ 按失败亮原话，不许当成功", async () => {
    const client = fakeClient({
      extractAudio: vi.fn(async () => ({ ok: false as const, error: "Video has no audio track" })),
    });
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "extract-audio") as HTMLElement);
    await waitFor(() => expect(videoNote(container)?.getAttribute("role")).toBe("alert"));
    expect(videoNote(container)?.textContent).toContain("Video has no audio track");
  });

  it("★ 缺省（auto）点「字幕生成」⇒ asrMediaKit 收到 language=auto", async () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "asr") as HTMLElement);
    await waitFor(() => expect(client.asrMediaKit).toHaveBeenCalledTimes(1));
    expect(client.asrMediaKit).toHaveBeenCalledWith({
      filename: "asr-vid-5",
      source_node_id: "vid-5",
      video_path: "media/clip.mp4",
      language: "auto",
    });
    expect(client.asrWhisper).not.toHaveBeenCalled();
  });

  it("★ 语言切到「其他」⇒ 换 whisper 支（体里没有 language 键）", async () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.change(container.querySelector('[data-testid="media-node-edit-asr-language"]') as HTMLElement, {
      target: { value: "other" },
    });
    fireEvent.click(button(container, "asr") as HTMLElement);
    await waitFor(() => expect(client.asrWhisper).toHaveBeenCalledTimes(1));
    expect(client.asrWhisper).toHaveBeenCalledWith({
      filename: "asr-vid-5",
      source_node_id: "vid-5",
      video_path: "media/clip.mp4",
    });
    expect(client.asrMediaKit).not.toHaveBeenCalled();
  });

  it("字幕生成的 in-band 失败 ⇒ 同样按失败亮原话", async () => {
    const client = fakeClient({
      asrMediaKit: vi.fn(async () => ({
        ok: false as const,
        error: "MediaKit ASR failed: upstream 503",
        error_code: "backend_error",
      })),
    });
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "asr") as HTMLElement);
    await waitFor(() => expect(videoNote(container)?.getAttribute("role")).toBe("alert"));
    expect(videoNote(container)?.textContent).toContain("upstream 503");
  });

  it("没有 path 的任务卡 ⇒ 视频那一块也不画", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ type: "video", data: { name: "卡", model_id: "wf-1" } })}
      />,
      fakeClient(),
    );
    expect(button(container, "extract-audio")).toBeNull();
    expect(button(container, "asr")).toBeNull();
  });
});

// ══════════════════════════════════════════════════════════════════════
// 视频超分（2026-10-14 包 D）：一枚钮 ＋ 选轨口 ＋ 那枚分辨率小浮层。
// 钮形态＝`opens_mode`（点了先开层）；选轨口见 `mediaEditOps.ts`。
// ══════════════════════════════════════════════════════════════════════

const SR_POPOVER_SELECTOR = '[data-testid="media-node-edit-super-resolution-popover"]';
/** 详情窗固定底栏那颗生成主钮（P-484 误触发的入口）。 */
const DETAIL_GENERATE_SELECTOR = '[data-testid="media-node-generate"]';
/** 四条判据全中：够格走云轨。 */
const H3_768P_DATA = {
  name: "H3 片",
  path: "media/h3.mp4",
  providerTaskId: "pt-abc",
  backend: "minimax_v3",
  model_id: "MiniMax-H3",
  params: { resolution: "768P" },
};

function srPopover(container: HTMLElement): HTMLElement | null {
  return container.querySelector(SR_POPOVER_SELECTOR);
}

/** P-484 对口型那一条：`lipSyncConnectPlan` 只有在上游音频边存在时才是
 *  `opens-dialog`（`edit/connectOps.ts` 的判据）——单节点渲染没有图，
 *  对话框开不出来。夹具照 `MediaNode.connectOps.test.tsx` 的 SeedAll。 */
function SeedGraph({
  nodes,
  edges,
}: {
  nodes: CanvasFlowNode[];
  edges: CanvasFlowEdge[];
}) {
  const { setNodes, setEdges } = useReactFlow<CanvasFlowNode, CanvasFlowEdge>();
  useEffect(() => {
    setNodes(nodes);
    setEdges(edges);
  }, [nodes, edges, setNodes, setEdges]);
  return null;
}

/** 与 `renderNode` 同形，多一张最小图（上游边）。被测卡**自己也要种进 nodes**：
 *  点对口型那一刻的上游现取（`handleConnectOp` 的 `collectUpstreamConnectInputs`）
 *  读的就是 store，不在 props 里。 */
function renderNodeWithGraph(
  element: React.ReactElement,
  client: MediaEditClient,
  generationClient: GenerationClient,
  nodes: CanvasFlowNode[],
  edges: CanvasFlowEdge[],
) {
  const view = render(
    <GenerateClientProvider value={generationClient}>
      <MediaEditClientProvider value={client}>
        <ReactFlowProvider defaultNodes={[]} defaultEdges={[]}>
          <SeedGraph nodes={nodes} edges={edges} />
          {element}
        </ReactFlowProvider>
      </MediaEditClientProvider>
    </GenerateClientProvider>,
  );
  openMediaDetail();
  return { ...view, container: document.body };
}

describe("MediaNode：视频超分（点 ⇒ 开分辨率小浮层 ⇒ 生成才发）", () => {
  const videoProps = () =>
    nodeProps({ id: "vid-5", type: "video", data: { name: "片", path: "media/clip.mp4" } });

  it("★ 「超分」钮在视频块里（工具条第 1 项）；点开浮层但**一跳都不发**", () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    const srButton = button(container, "super-resolution") as HTMLButtonElement;
    expect(srButton).not.toBeNull();
    expect(srButton.disabled).toBe(false);
    expect(srPopover(container)).toBeNull();

    fireEvent.click(srButton);
    expect(srPopover(container)).not.toBeNull();
    // 浮层那几格：标题／分辨率行／只读那一支「1080p」／两钮（取消＋生成）
    expect(srPopover(container)?.textContent).toContain("超分");
    expect(srPopover(container)?.textContent).toContain("分辨率");
    expect(srPopover(container)?.textContent).toContain("1080p");
    expect(srPopover(container)?.textContent).toContain("取消");
    expect(srPopover(container)?.textContent).toContain("生成");
    // opens_mode：**开了层还没发**
    expect(client.superResolution).not.toHaveBeenCalled();
    expect(client.videoUpscale).not.toHaveBeenCalled();
  });

  it("★ P-484：超分浮层开着 ⇒ 底栏「生成」被压住并说明原因，点了也不走 generateVideo", async () => {
    const client = fakeClient();
    const generation = fakeGenerationClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "vid-484",
          type: "video",
          // 任务卡（有 model_id）且提示词非空 ⇒ 底栏生成钮本来是**可点**的，
          // 复现的正是「浮层已开、底栏主钮也亮着」那一刻。
          data: { name: "片", path: "media/clip.mp4", model_id: "h3_r2v", prompt: "ship" },
        })}
      />,
      client,
      generation,
    );
    const generateBefore = container.querySelector(
      DETAIL_GENERATE_SELECTOR,
    ) as HTMLButtonElement;
    expect(generateBefore.disabled).toBe(false);

    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    expect(srPopover(container)).not.toBeNull();
    await waitFor(() =>
      expect(
        (container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement).disabled,
      ).toBe(true),
    );
    expect(
      container.querySelector(
        '[data-testid="media-node-generate-blocked-by-edit"]',
      )?.textContent,
    ).toBe("底栏「生成」暂时用不了：请先完成或取消「超分」。");

    // 真用户点击被 disabled 吞掉（React 按 fiber 的 props.disabled 判）⇒ 零请求。
    fireEvent.click(container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLElement);
    expect(generation.generateVideo).not.toHaveBeenCalled();
    expect(generation.generateImage).not.toHaveBeenCalled();

    // 浮层自己的「生成」照旧走视频超分那条口。
    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-submit"]',
      ) as HTMLElement,
    );
    await waitFor(() => expect(client.superResolution).toHaveBeenCalledTimes(1));
    expect(client.superResolution).toHaveBeenCalledWith({
      video_path: "media/clip.mp4",
      resolution: "1080p",
      source_node_id: "vid-484",
      filename: "sr-vid-484",
    });
    expect(generation.generateVideo).not.toHaveBeenCalled();
  });

  it("★ P-484 同族：图片超分浮层开着 ⇒ 底栏「生成」同样被压住（不止视频轨）", async () => {
    stubSourceImageSize(1024, 1024);
    const client = fakeClient();
    const generation = fakeGenerationClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "img-484",
          type: "image",
          data: {
            name: "图",
            path: "media/p.png",
            model_id: "qwen_image_edit",
            prompt: "商品图",
          },
        })}
      />,
      client,
      generation,
    );
    expect(
      (container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement).disabled,
    ).toBe(false);

    fireEvent.click(button(container, "sr") as HTMLElement);
    expect(
      container.querySelector('[data-testid="image-super-resolution-popover"]'),
    ).not.toBeNull();
    await waitFor(() =>
      expect(
        (container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement).disabled,
      ).toBe(true),
    );
    expect(
      container.querySelector(
        '[data-testid="media-node-generate-blocked-by-edit"]',
      )?.textContent,
    ).toBe("底栏「生成」暂时用不了：请先完成或取消「超分」。");
    expect(generation.generateImage).not.toHaveBeenCalled();
    expect(generation.generateVideo).not.toHaveBeenCalled();
  });

  it("★ P-484 同族：图层拆分对话框开着 ⇒ 底栏「生成」被压住并说明原因", async () => {
    const client = fakeClient();
    const generation = fakeGenerationClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "img-layer",
          type: "image",
          data: {
            name: "图",
            path: "media/p.png",
            model_id: "qwen_image_edit",
            prompt: "拆图",
          },
        })}
      />,
      client,
      generation,
    );
    expect(
      (container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement).disabled,
    ).toBe(false);

    fireEvent.click(button(container, "layer-decompose") as HTMLElement);
    await waitFor(() =>
      expect(
        container.querySelector('[data-testid="layer-decompose-dialog"]'),
      ).not.toBeNull(),
    );
    expect(
      (container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(
      container.querySelector(
        '[data-testid="media-node-generate-blocked-by-edit"]',
      )?.textContent,
    ).toBe("底栏「生成」暂时用不了：请先完成或取消「图层拆分」。");
    fireEvent.click(container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLElement);
    expect(generation.generateImage).not.toHaveBeenCalled();
    expect(generation.generateVideo).not.toHaveBeenCalled();

    // 取消对话框 ⇒ 底栏恢复可点、原因行撤掉。
    fireEvent.click(
      container.querySelector('[data-testid="layer-decompose-cancel"]') as HTMLElement,
    );
    await waitFor(() =>
      expect(
        (container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    expect(
      container.querySelector('[data-testid="media-node-generate-blocked-by-edit"]'),
    ).toBeNull();
  });

  it("★ P-484 灰度边界：移物关闭时不硬造入口，底栏也不被误挡", () => {
    const client = fakeClient();
    const generation = fakeGenerationClient();
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          id: "img-move",
          type: "image",
          data: {
            name: "图",
            path: "media/p.png",
            model_id: "qwen_image_edit",
            prompt: "移动红方块",
          },
        })}
      />,
      client,
      generation,
    );
    const moveObject = button(container, "move-object") as HTMLButtonElement;
    expect(moveObject.disabled).toBe(true);
    fireEvent.click(moveObject);
    expect(container.querySelector('[data-testid="move-object-dialog"]')).toBeNull();
    // 灰度面没开 ⇒ 底栏生成不该被它挡住（P-484 的判据只看真正上屏的编辑面）。
    expect(
      (container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement).disabled,
    ).toBe(false);
    expect(
      container.querySelector('[data-testid="media-node-generate-blocked-by-edit"]'),
    ).toBeNull();
  });

  it("★ 对口型入口已禁用（本机必 500）：点不开对话框、底栏生成不被误压、原因常驻", async () => {
    const client = fakeClient();
    const generation = fakeGenerationClient();
    // 视频卡（非 H3、模型不要求提示词）⇒ 底栏生成本来是 ready 的。
    const cardData = { name: "片", path: "media/face.mp4", model_id: "wan2_t2v" };
    const { container } = renderNodeWithGraph(
      <MediaNode {...nodeProps({ id: "v-lip", type: "video", data: cardData })} />,
      client,
      generation,
      [
        // 被测卡自己也种进 store（上游 lookup 与点击现取都从 store 读）。
        {
          id: "v-lip",
          type: "video",
          data: cardData,
          position: { x: 0, y: 0 },
          positions: {},
        } as CanvasFlowNode,
        {
          id: "a1",
          type: "audio",
          data: { path: "media/voice.mp3" },
          position: { x: 0, y: 0 },
          positions: {},
        } as CanvasFlowNode,
      ],
      [
        {
          id: "a1->v-lip",
          source: "a1",
          target: "v-lip",
          type: "default",
          data: {},
        } as CanvasFlowEdge,
      ],
    );
    const generateButton = () =>
      container.querySelector(DETAIL_GENERATE_SELECTOR) as HTMLButtonElement;

    // ★ 2026-11-11：入口禁用，原因常驻（不靠 hover / 点完 500）。
    const lipButton = button(container, "lip-sync") as HTMLButtonElement;
    expect(lipButton.disabled).toBe(true);
    expect(container.textContent).toContain(LIP_SYNC_CLOUD_ONLY_NOTICE);
    fireEvent.click(lipButton);
    expect(
      container.querySelector(`[data-testid="${LIPSYNC_DIALOG_TESTID}"]`),
    ).toBeNull();

    // 禁用的编辑面不压底栏「生成」；点击也不发请求。
    expect(generateButton().disabled).toBe(false);
    fireEvent.click(generateButton());
    expect(generation.generateVideo).not.toHaveBeenCalled();
    expect(generation.generateImage).not.toHaveBeenCalled();
  });

  it("★ 普通卡（不够格走云轨）⇒ 轨名亮「本地轨」；生成 ⇒ superResolution 收四格体", async () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    expect(srPopover(container)?.textContent).toContain("本地轨");
    expect(srPopover(container)?.textContent).not.toContain("H3 原生超分");

    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-submit"]',
      ) as HTMLElement,
    );
    await waitFor(() => expect(client.superResolution).toHaveBeenCalledTimes(1));
    expect(client.superResolution).toHaveBeenCalledWith({
      video_path: "media/clip.mp4",
      resolution: "1080p",
      source_node_id: "vid-5",
      filename: "sr-vid-5",
    });
    expect(client.videoUpscale).not.toHaveBeenCalled();
    await waitFor(() => expect(videoNote(container)?.textContent).toContain("sr-vid.mp4"));
    expect(videoNote(container)?.getAttribute("data-edit-status")).toBe("done");
    // 发完就收层
    expect(srPopover(container)).toBeNull();
  });

  it("★ P-94：本地轨开层就拉只读预览，亮「实际输出 W×H」；提交体一个键没变", async () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    await waitFor(() =>
      expect(client.superResolutionPreview).toHaveBeenCalledWith({
        video_path: "media/clip.mp4",
        resolution: "1080p",
      }),
    );
    await waitFor(() =>
      expect(srPopover(container)?.textContent).toContain("实际输出 1152×2048"),
    );
    // 预览只是只读：开了层不等于发了提交
    expect(client.superResolution).not.toHaveBeenCalled();

    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-submit"]',
      ) as HTMLElement,
    );
    await waitFor(() => expect(client.superResolution).toHaveBeenCalledTimes(1));
    expect(client.superResolution).toHaveBeenCalledWith({
      video_path: "media/clip.mp4",
      resolution: "1080p",
      source_node_id: "vid-5",
      filename: "sr-vid-5",
    });
  });

  it("★ 选 2K ⇒ 预览与提交都带 2K，不再静默回 1080p", async () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    await waitFor(() =>
      expect(client.superResolutionPreview).toHaveBeenCalledWith({
        video_path: "media/clip.mp4",
        resolution: "1080p",
      }),
    );

    fireEvent.change(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-resolution"]',
      ) as HTMLSelectElement,
      { target: { value: "2K" } },
    );
    await waitFor(() =>
      expect(client.superResolutionPreview).toHaveBeenCalledWith({
        video_path: "media/clip.mp4",
        resolution: "2K",
      }),
    );

    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-submit"]',
      ) as HTMLElement,
    );
    await waitFor(() => expect(client.superResolution).toHaveBeenCalledTimes(1));
    expect(client.superResolution).toHaveBeenCalledWith({
      video_path: "media/clip.mp4",
      resolution: "2K",
      source_node_id: "vid-5",
      filename: "sr-vid-5",
    });
  });

  it("★ P-94：云轨不探测本地尺寸（亮「实际尺寸以产物为准」），预览口一跳不发", () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "vid-h3", type: "video", data: H3_768P_DATA })} />,
      client,
    );
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    expect(srPopover(container)?.textContent).toContain("实际尺寸以产物为准");
    expect(client.superResolutionPreview).not.toHaveBeenCalled();
  });

  it("★ P-94：预览失败 ⇒ 弹层回落（不编造尺寸），生成钮仍可用", async () => {
    const client = fakeClient({
      superResolutionPreview: vi.fn(async () => ({
        ok: false as const,
        error: "探测失败",
      })),
    });
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    await waitFor(() =>
      expect(srPopover(container)?.textContent).toContain("输出尺寸以实际产物为准"),
    );
    expect(srPopover(container)?.textContent).not.toContain("×");
    const submit = container.querySelector(
      '[data-testid="media-node-edit-super-resolution-submit"]',
    ) as HTMLButtonElement;
    expect(submit.disabled).toBe(false);
  });

  it("★ 够格的 H3 768P 卡 ⇒ 亮「H3 原生超分」；生成 ⇒ 打云轨那条（多一格 provider_task_id）", async () => {
    const client = fakeClient();
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "vid-h3", type: "video", data: H3_768P_DATA })} />,
      client,
    );
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    // 云轨那枚徽标＝逐字引述（打包产物中按文案可搜）；分辨率仍是 2K（DTO 取值域恰一枚）
    expect(srPopover(container)?.textContent).toContain("H3 原生超分");
    expect(srPopover(container)?.textContent).toContain("2K");

    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-submit"]',
      ) as HTMLElement,
    );
    await waitFor(() => expect(client.videoUpscale).toHaveBeenCalledTimes(1));
    expect(client.videoUpscale).toHaveBeenCalledWith({
      video_path: "media/h3.mp4",
      provider_task_id: "pt-abc",
      resolution: "2K",
      source_node_id: "vid-h3",
      filename: "sr-vid-h3",
    });
    expect(client.superResolution).not.toHaveBeenCalled();
  });

  it("★ 「取消」⇒ 只收层，不发（关层＝ abandon）", () => {
    const client = fakeClient();
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-cancel"]',
      ) as HTMLElement,
    );
    expect(srPopover(container)).toBeNull();
    expect(client.superResolution).not.toHaveBeenCalled();
    expect(videoNote(container)).toBeNull();
  });

  it("★ 云轨无 key ⇒ 后端响亮拒绝那句**原样亮在卡上**（in-band ok:false 也是失败）", async () => {
    const client = fakeClient({
      videoUpscale: vi.fn(async () => ({
        ok: false as const,
        error: "Video upscale failed: 云端编辑未配置：请设置 MINIMAX_API_KEY",
        error_code: "backend_error",
      })),
    });
    const { container } = renderNode(
      <MediaNode {...nodeProps({ id: "vid-h3", type: "video", data: H3_768P_DATA })} />,
      client,
    );
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-submit"]',
      ) as HTMLElement,
    );
    await waitFor(() => expect(videoNote(container)?.getAttribute("role")).toBe("alert"));
    expect(videoNote(container)?.textContent).toContain("MINIMAX_API_KEY");
  });

  it("★ 本地轨抛出来（工作流没录／显卡没起）⇒ 同样亮原话，不静默", async () => {
    const client = fakeClient({
      superResolution: vi.fn(async () => {
        throw new Error("本地轨没有 flashvsr_upscale 这条工作流");
      }),
    });
    const { container } = renderNode(<MediaNode {...videoProps()} />, client);
    fireEvent.click(button(container, "super-resolution") as HTMLElement);
    fireEvent.click(
      container.querySelector(
        '[data-testid="media-node-edit-super-resolution-submit"]',
      ) as HTMLElement,
    );
    await waitFor(() => expect(videoNote(container)?.getAttribute("role")).toBe("alert"));
    expect(videoNote(container)?.textContent).toContain("flashvsr_upscale");
  });

  it("没有 path 的任务卡 ⇒ 超分那颗钮也不画", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "卡", model_id: "wf-1" } })} />,
      fakeClient(),
    );
    expect(button(container, "super-resolution")).toBeNull();
  });
});

// ── H3 跨层 seam：真实框选层 → 卡片组体 ────────────────────────────────
// 现有两半各自有牙（层交料 / 卡片组体）；这里把两半**串成一条**：
// 真层确认交出的 aspectRatio，必须原样进到 eraseImage 的请求体。

function setSeamViewport(width: number, height: number): void {
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true });
  Object.defineProperty(window, "innerHeight", { value: height, configurable: true, writable: true });
}

describe("H3 seam：真实框选层 → 卡片擦除请求体（2026-11-11 无框收口）", () => {
  it("真实层确认 ⇒ 卡片请求体固定 2K、无 bboxes/aspect；源图仍按原图像素建画布", async () => {
    setSeamViewport(1024, 768);
    const drawn: { size: { width: number; height: number } | null } = { size: null };
    const port: ImageCanvasPort = {
      async loadImage() {
        return { naturalWidth: 1024, naturalHeight: 768 };
      },
      createCanvas(width, height) {
        drawn.size = { width, height };
        return {
          getContext() {
            return { fillStyle: "", fillRect() {}, drawImage() {} };
          },
          async toPngBlob() {
            return new Blob(["png"], { type: "image/png" });
          },
        };
      },
    };
    const client = fakeClient();

    function Harness() {
      const [active, setActive] = useState<RegionSelectRequest | null>(null);
      const value: RegionSelectContextValue = {
        active,
        startRegionSelect: (next) => setActive(next),
        cancelRegionSelect: () => setActive(null),
      };
      return (
        <MediaEditClientProvider value={client}>
          <RegionSelectProvider value={value}>
            <ReactFlowProvider>
              <ReactFlow
                nodes={[
                  {
                    id: "img-9",
                    type: "default",
                    position: { x: 0, y: 0 },
                    width: 320,
                    height: 240,
                    data: { name: "商品图", path: "media/p.png" },
                  },
                ]}
                edges={[]}
                onError={() => undefined}
              />
              <MediaNode {...nodeProps({ id: "img-9", data: REGION_NODE_DATA })} />
              <RegionSelectOverlay port={port} />
            </ReactFlowProvider>
          </RegionSelectProvider>
        </MediaEditClientProvider>
      );
    }

    render(<Harness />);
    openMediaDetail();
    fireEvent.click(button(document.body, "erase") as HTMLElement);
    await waitFor(() => expect(document.querySelector('[data-testid="region-select-panel"]')).not.toBeNull());

    // ★ 2026-11-11：擦除层不再画框，只收提示词。
    fireEvent.change(
      document.querySelector('[data-testid="region-select-prompt"]') as HTMLTextAreaElement,
      { target: { value: "擦掉画面左侧的行人" } },
    );
    fireEvent.click(document.querySelector('[data-testid="region-select-confirm"]') as HTMLElement);

    await waitFor(() => expect(client.eraseImage).toHaveBeenCalledTimes(1));
    const body = (client.eraseImage as unknown as { mock: { calls: Array<[Record<string, unknown>]> } })
      .mock.calls[0]![0]!;
    expect(body).not.toHaveProperty("aspect_ratio");
    expect(body).not.toHaveProperty("bboxes");
    expect(body.resolution).toBe("2K");
    expect(body.prompt).toBe("擦掉画面左侧的行人");
    expect(body.image_data_uri).toContain("data:");
    // 真实层确实按原图像素建画布，不是节点卡尺寸。
    expect(drawn.size).toEqual({ width: 1024, height: 768 });
  });
});

describe("H34 · 静态图片卡 fill 档", () => {
  it("★ 静态图片卡的媒体元素走 fill 档（min-h-0；不是固定高度档）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ id: "img-fill", data: { name: "填充图", path: "media/p.png" } })}
      />,
      fakeClient(),
    );
    const media = container.querySelector('[data-testid="media-node-element"]');
    expect(media).not.toBeNull();
    // jsdom 不做布局：这里只能断类名契约；fill 档的真布局仍归真机。
    const classes = Array.from((media as HTMLElement).classList);
    expect(classes).toContain("min-h-0");
    expect(classes).toContain("flex-1");
    expect(classes).not.toContain("min-h-[120px]");
  });
});
