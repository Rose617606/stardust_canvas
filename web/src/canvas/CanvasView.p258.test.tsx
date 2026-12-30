/** ★ P-258（2026-10-25）：**产品树上**的"保存失败 × 卡面"矛盾不许再出现。
 *
 * E73 现场：生成完成后保存画布被 409 `CANVAS_STALE_VERSION_REJECTED` 拒，画布顶部已有
 * 红条（今文案「服务器上有新的修改…重新加载」），同一屏的媒体卡上仍写「已保存到节点上
 * （画布会自动落盘）」——两条互相打脸的实话。
 *
 * 本文件与 `MediaNode.prompt.test.tsx` 里那条的分工：
 * - 那条钉**卡片自己**的判据（provider 给了失败面就换句）；
 * - 本条钉**产品装配**（`CanvasView.tsx` 真的把 `controller.saveError` 接给了卡片）——
 *   漏接那一行 provider 时，卡片那条照样绿，产品却不修；这里会红。
 *
 * 同时钉 409 的兜底出口：横幅上必须有「重新加载」（不自动覆盖、不静默）。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, waitFor, within } from "@testing-library/react";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { CanvasSaveError } from "../api/canvasClient";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { MediaLibrary } from "../upload/mediaLibrary";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

const SAVE_ERROR_SELECTOR = '[data-testid="canvas-save-error"]';
const PROMPT_INPUT_SELECTOR = '[data-action-ui-id="popover.prompt-input"]';
const PROMPT_SAVE_SELECTOR = '[data-testid="media-node-prompt-save"]';
const PROMPT_NOTE_SELECTOR = '[data-testid="media-node-prompt-note"]';

function canvasWithPromptCard(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "media-1",
        type: "image",
        positions: { workflow: { x: 0, y: 0 } },
        data: { name: "生成卡", path: "media/card.png" },
      },
    ],
    edges: [],
  };
}

/** 保存一律被"陈旧凭证"拒（服务端真口径）：横幅该出现，卡面不该说已保存。 */
function makeStaleClient(): CanvasDocumentClient {
  return {
    getCanvas: vi.fn(async () => structuredClone(canvasWithPromptCard())),
    saveCanvas: vi.fn(async (): Promise<SaveResult> => {
      throw new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "base version is stale", {
        reason: "stale_version",
      });
    }),
  };
}

function makeMediaLibrary(): MediaLibrary {
  return {
    listAssets: vi.fn(async () => []),
    uploadFile: vi.fn(async () => ({ relative: "", path: "", staged: false, assetId: "" })),
    createMediaNode: vi.fn(async () => ({
      nodeId: "nobody",
      assetId: "nobody",
      assetType: "image" as const,
      reused: false,
    })),
    importExternal: vi.fn(async () => ({ imported: [], errors: [] })),
    importUrls: vi.fn(async () => ({ imported: [], errors: [] })),
  };
}

function noopCreateTextNode(): CreateTextNodeFn {
  return vi.fn<CreateTextNodeFn>(async () => ({
    nodeId: "nobody",
    assetId: "nobody",
    path: "nobody.md",
    contentLength: 1,
    created: true,
  }));
}

function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

afterEach(cleanup);

describe("P-258：409 保存失败时，卡面与横幅不许互相打脸", () => {
  it("保存被 409 STALE 拒 ⇒ 红条（带「重新加载」）出现，卡面不再说「已保存到节点上」", async () => {
    const registry = registerDefaultNodes(new NodeRegistry());
    const client = makeStaleClient();
    const { container } = render(
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={noopCreateTextNode()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={makeMediaLibrary()}
      />,
    );

    // ★ 用户令 2026-10-30：提示词块搬进「详细编辑」窗（Radix Portal 挂 body）。
    await waitFor(() =>
      expect(document.querySelector('[data-testid="media-node-detail-open"]')).not.toBeNull(),
    );
    fireEvent.click(
      document.querySelector('[data-testid="media-node-detail-open"]') as HTMLElement,
    );
    await waitFor(() => expect(document.querySelector(PROMPT_INPUT_SELECTOR)).not.toBeNull());
    const input = document.querySelector(PROMPT_INPUT_SELECTOR);
    if (!(input instanceof HTMLTextAreaElement)) throw new Error("没有找到提示词输入框");

    fireEvent.change(input, { target: { value: "这段还没落盘" } });
    fireEvent.click(document.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());

    // ① 红条与明确的「重新加载」出口（用户拍板：不自动覆盖、不静默）。
    await waitFor(() => expect(container.querySelector(SAVE_ERROR_SELECTOR)).not.toBeNull());
    const banner = container.querySelector(SAVE_ERROR_SELECTOR) as HTMLElement;
    expect(within(banner).getByText("重新加载")).not.toBeNull();

    // ★ P-440 第二笔：冲突横幅只说事实（来源三档缺判定字段，暂不做；
    // 不再凭 own-card 上下文猜"别的写入者/本页建卡"）。
    const bannerText = banner.textContent ?? "";
    expect(bannerText).toContain(
      "服务器上有新的修改，与你本地的改动冲突。你的修改还没有保存。",
    );
    expect(bannerText).toContain("重新加载会丢掉本地改动；想保留就先复制或截图。");
    // 「稍后处理」＝收起提示，不改队列封存态；后果必须写在横幅里，不能只藏在按钮里。
    expect(within(banner).getByText("稍后处理")).not.toBeNull();
    expect(within(banner).queryByText("知道了")).toBeNull();
    expect(bannerText).toContain("本地改动暂不保存");

    // ② 卡面：同一屏不许再写「已保存到节点上」（产品装配那条 provider 的判据）。
    await waitFor(() => {
      const note = document.querySelector(PROMPT_NOTE_SELECTOR)?.textContent ?? "";
      expect(note).not.toContain("已保存到节点上");
      expect(note).toContain("还没写进磁盘");
      // 卡面不许点名具体按钮（非冲突失败的横幅只有「知道了」）。
      expect(note).not.toContain("重新加载");
    });

    // ③ 「稍后处理」只收起横幅，**不表示存上了**——卡面不许因此倒回「已保存到节点上」，
    //    画面上还必须留一处常驻的「未保存」标记（否则就是静默失败）。
    fireEvent.click(within(banner).getByText("稍后处理"));
    await waitFor(() => expect(container.querySelector(SAVE_ERROR_SELECTOR)).toBeNull());
    const noteAfterDismiss = document.querySelector(PROMPT_NOTE_SELECTOR)?.textContent ?? "";
    expect(noteAfterDismiss).not.toContain("已保存到节点上");
    expect(noteAfterDismiss).toContain("还没写进磁盘");
    const unsaved = container.querySelector('[data-testid="canvas-unsaved-indicator"]');
    expect(unsaved?.textContent ?? "").toContain("未保存");

    // 清掉未处理的 act 噪声（queue 的 flush 可能还有一拍异步结算）。
    await act(async () => {
      await Promise.resolve();
    });
  }, 20_000);
});
