/** FLUX3「全图像」lane：擦除提示词入口的 UI 契约（2026-10-23）。
 *
 * 契约：`tests/canvas/CONTRACT-flux3-all-image.md` C2.3。
 *
 * 判据（WIP `aba19713`；主键＝路径＋符号名，行号只是基线附注）：
 * - `RegionSelectOverlay.tsx` 的 `REGION_SELECT_ERASE_PROMPT_PLACEHOLDER`（明说「可不框，用文字描述要擦的对象」）；
 * - `RegionSelectOverlay.tsx` 的 `handleConfirm`：擦除 payload 带 `prompt`；
 * - `regionSelect.ts` 的 `regionConfirmBlocker`：有框时提示词可选；无框时必须用文字描述；
 * - `cardEdit.ts` 的 `buildEraseCardBody`：空/空白 `prompt` 不发键，非空原样发；无框时不产 `bboxes` 键；
 * - `mediaEditApi.ts` 的 `ERASE_KEYS`／`pickWireBody`：`prompt` 进擦除白名单（空串仍不发）。
 *
 * 形制照 `RegionSelectOverlay.test.tsx`：画布那一口从 `port` 注入（jsdom 没有真画布）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import {
  REGION_SELECT_ERASE_PROMPT_PLACEHOLDER,
  REGION_SELECT_PROMPT_PLACEHOLDER,
  RegionSelectOverlay,
  RegionSelectProvider,
  type RegionSelectConfirmPayload,
  type RegionSelectContextValue,
  type RegionSelectRequest,
} from "./RegionSelectOverlay";
import type { ImageCanvasPort } from "./imageCanvasPort";
import { buildEraseCardBody } from "./cardEdit";
import { regionConfirmBlocker } from "./regionSelect";
import { createMediaEditClient } from "./mediaEditApi";

afterEach(() => {
  cleanup();
  setViewport(1024, 768);
});

function setViewport(width: number, height: number): void {
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true });
  Object.defineProperty(window, "innerHeight", { value: height, configurable: true, writable: true });
}

// ── 脚手架（与既有 RegionSelectOverlay.test.tsx 同形）─────────────────

function fakePort(): ImageCanvasPort {
  return {
    async loadImage() {
      return { naturalWidth: 1024, naturalHeight: 768 };
    },
    createCanvas() {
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
}

function imageNode() {
  return [
    {
      id: "img-1",
      type: "image",
      position: { x: 0, y: 0 },
      width: 320,
      height: 240,
      data: { name: "一张图", path: "media/a.png" },
    },
  ];
}

function renderLayer(options: {
  kind: "erase" | "redraw";
  onSubmit?: (payload: RegionSelectConfirmPayload) => void;
}) {
  const onSubmit = options.onSubmit ?? vi.fn();
  const request: RegionSelectRequest = {
    kind: options.kind,
    nodeId: "img-1",
    sourcePath: "media/a.png",
    sourceName: "一张图",
    onSubmit,
  };
  const value: RegionSelectContextValue = {
    active: request,
    startRegionSelect: vi.fn(),
    cancelRegionSelect: vi.fn(),
  };
  const view = render(
    <ReactFlowProvider>
      <RegionSelectProvider value={value}>
        <ReactFlow nodes={imageNode()} edges={[]} onError={() => undefined} />
        <RegionSelectOverlay port={fakePort()} />
      </RegionSelectProvider>
    </ReactFlowProvider>,
  );
  return { ...view, onSubmit };
}

function find(container: HTMLElement, testId: string): HTMLElement | null {
  return container.querySelector(`[data-testid="${testId}"]`);
}

function confirmButton(container: HTMLElement): HTMLButtonElement {
  const element = find(container, "region-select-confirm");
  if (element === null) throw new Error("确认钮没画出来");
  return element as HTMLButtonElement;
}

async function open(kind: "erase" | "redraw", onSubmit?: (payload: RegionSelectConfirmPayload) => void) {
  const view = renderLayer({ kind, onSubmit });
  await waitFor(() => expect(find(view.container, "region-select-panel")).not.toBeNull());
  return view;
}

// ── C2.3：提示词格 ─────────────────────────────────────────────────────

describe("FLUX3 全图像：擦除层的提示词入口", () => {
  it("★ 擦除层画提示词格，且用擦除专用 placeholder（不再提框）", async () => {
    const erase = await open("erase");
    const textarea = find(erase.container, "region-select-prompt") as HTMLTextAreaElement | null;
    expect(textarea).not.toBeNull();
    expect(textarea?.placeholder).toBe(REGION_SELECT_ERASE_PROMPT_PLACEHOLDER);
    expect(textarea?.placeholder).not.toContain("框");

    const redraw = await open("redraw");
    const redrawTextarea = find(redraw.container, "region-select-prompt") as HTMLTextAreaElement | null;
    expect(redrawTextarea?.placeholder).toBe(REGION_SELECT_PROMPT_PLACEHOLDER);
  });

  it("★ 擦除/重绘都必须写提示词（框已收口，不再提供第二条路）", () => {
    expect(regionConfirmBlocker({ kind: "erase", boxCount: 0, prompt: "" })).not.toBeNull();
    expect(regionConfirmBlocker({ kind: "erase", boxCount: 0, prompt: "擦掉画面左侧的行人" })).toBeNull();
    expect(regionConfirmBlocker({ kind: "redraw", boxCount: 0, prompt: "" })).not.toBeNull();
    expect(regionConfirmBlocker({ kind: "redraw", boxCount: 0, prompt: "换成蓝天" })).toBeNull();
  });

  it("★ 擦除输入提示词 ⇒ 原样随 payload 交回卡片层（无 bboxes）", async () => {
    const onSubmit = vi.fn();
    const { container } = await open("erase", onSubmit);
    fireEvent.change(find(container, "region-select-prompt") as HTMLTextAreaElement, {
      target: { value: "擦掉画面左侧的行人" },
    });
    expect(confirmButton(container).disabled).toBe(false);
    fireEvent.click(confirmButton(container));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const payload = onSubmit.mock.calls[0][0] as RegionSelectConfirmPayload;
    if (payload.kind !== "erase") throw new Error("应当是擦除那一支");
    expect(payload.prompt).toBe("擦掉画面左侧的行人");
    expect(payload).not.toHaveProperty("bboxes");
  });
});

// ── C2.3：体构造与白名单 ──────────────────────────────────────────────

describe("FLUX3 全图像：擦除请求体里的 prompt（2026-11-11 框选/档位收口）", () => {
  const base = {
    nodeId: "img-1",
    imageDataUri: "data:image/png;base64,AAAA",
  };

  it("★ 空/未给/纯空白 ⇒ 当场报错（界面必填，构建层同判）", () => {
    for (const prompt of ["", "   "]) {
      expect(() => buildEraseCardBody({ ...base, prompt })).toThrow(/描述/);
    }
  });

  it("★ 只发协议必需＋prompt：无 bboxes、无 aspect_ratio；prompt trim", () => {
    const body = buildEraseCardBody({ ...base, prompt: "  擦掉左边的行人  " });
    expect(body.prompt).toBe("擦掉左边的行人");
    expect(body).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      prompt: "擦掉左边的行人",
      source_node_id: "img-1",
      filename: "erase-img-1",
    });
  });

  it("★ 传输白名单收 prompt；空串仍按 pickWireBody 不发", async () => {
    const calls: RequestInit[] = [];
    const fetchImpl = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      calls.push(init ?? {});
      return {
        ok: true,
        status: 201,
        json: async () => ({
          ok: true,
          path: "output_files/edit/x.png",
          width: 512,
          height: 512,
          applied_params: ["prompt"],
          ignored_params: {},
        }),
      } as Response;
    }) as unknown as typeof fetch;
    const client = createMediaEditClient({ baseUrl: "http://gw.test", fetchImpl });

    await client.eraseImage({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      bboxes: [{ x1: 1, y1: 2, x2: 30, y2: 40 }],
      prompt: "擦掉左边的人",
      filename: "erase-n1",
    });
    expect(JSON.parse(String(calls[0].body))).toMatchObject({ prompt: "擦掉左边的人" });

    await client.eraseImage({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      bboxes: [{ x1: 1, y1: 2, x2: 30, y2: 40 }],
      prompt: "",
      filename: "erase-n1",
    });
    expect("prompt" in JSON.parse(String(calls[1].body))).toBe(false);
  });
});
