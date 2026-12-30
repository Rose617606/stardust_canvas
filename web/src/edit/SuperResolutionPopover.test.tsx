/** 超分那枚分辨率小浮层 —— 单元测（2026-10-14 包 D）。
 *
 * 钉的是**这一面自己**那几格（哪几行、只读那一支、轨名如实写、跑着时两颗钮都压住）；
 * 「点开层／生成才发／选轨」那一路在 `nodes/MediaNode.edit.test.tsx`，
 * 判据与体构造在 `edit/mediaEditOps.test.ts`。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import type { SuperResolutionPreviewResult } from "./mediaEditApi";
import { defaultSuperResolutionResolution } from "./mediaEditOps";
import {
  SuperResolutionPopover,
  SUPER_RESOLUTION_CANCEL_TESTID,
  SUPER_RESOLUTION_POPOVER_TESTID,
  SUPER_RESOLUTION_PREVIEW_RETRY_TESTID,
  SUPER_RESOLUTION_PREVIEW_TESTID,
  SUPER_RESOLUTION_RESOLUTION_TESTID,
  SUPER_RESOLUTION_SUBMIT_TESTID,
} from "./SuperResolutionPopover";

afterEach(cleanup);

function renderPopover(overrides: Partial<Parameters<typeof SuperResolutionPopover>[0]> = {}) {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  const onResolutionChange = vi.fn();
  const route = overrides.route ?? "local";
  const view = render(
    <SuperResolutionPopover
      route={route}
      resolution={defaultSuperResolutionResolution(route)}
      running={false}
      onConfirm={onConfirm}
      onCancel={onCancel}
      onResolutionChange={onResolutionChange}
      {...overrides}
    />,
  );
  return { ...view, onConfirm, onCancel, onResolutionChange };
}

describe("SuperResolutionPopover：逐格行为", () => {
  it("本地轨可选 1080p/2K；切换把选中值交给提交链", () => {
    const { container, onResolutionChange } = renderPopover();
    const panel = container.querySelector(`[data-testid="${SUPER_RESOLUTION_POPOVER_TESTID}"]`);
    expect(panel).not.toBeNull();
    expect(panel?.textContent).toContain("超分");
    expect(panel?.textContent).toContain("分辨率");
    const value = container.querySelector(
      `[data-testid="${SUPER_RESOLUTION_RESOLUTION_TESTID}"]`,
    ) as HTMLSelectElement | null;
    expect(value?.tagName).toBe("SELECT");
    expect(value?.value).toBe("1080p");
    expect(Array.from(value?.options ?? []).map((option) => option.value)).toEqual([
      "1080p",
      "2K",
    ]);
    fireEvent.change(value as HTMLSelectElement, { target: { value: "2K" } });
    expect(onResolutionChange).toHaveBeenCalledWith("2K");
    expect(panel?.textContent).toContain("取消");
    expect(panel?.textContent).toContain("生成");
  });

  it("★ 云轨仍锁「2K」（DTO 取值域恰一枚，不跟着本地轨改）", () => {
    const { container } = renderPopover({ route: "cloud" });
    const select = container.querySelector(
      `[data-testid="${SUPER_RESOLUTION_RESOLUTION_TESTID}"]`,
    ) as HTMLSelectElement | null;
    expect(select?.value).toBe("2K");
    expect(select?.disabled).toBe(true);
    // ★ H35：云轨的 options 域恰为 {2K}；只断 value/disabled 会漏掉“云轨也画本地档”。
    expect(Array.from(select?.options ?? []).map((option) => option.value)).toEqual(["2K"]);
  });

  it("★ 轨名如实写：云轨用那枚徽标的逐字文案，本地轨写本地轨", () => {
    const { container, unmount } = renderPopover({ route: "cloud" });
    expect(container.textContent).toContain("H3 原生超分");
    unmount();
    const second = renderPopover({ route: "local" });
    expect(second.container.textContent).toContain("本地轨（FlashVSR）");
    expect(second.container.textContent).not.toContain("H3 原生超分");
  });

  it("两钮各打各的那一跳（确认／取消＝关层）", () => {
    const { container, onConfirm, onCancel } = renderPopover();
    fireEvent.click(container.querySelector(`[data-testid="${SUPER_RESOLUTION_SUBMIT_TESTID}"]`) as HTMLElement);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onCancel).not.toHaveBeenCalled();
    fireEvent.click(container.querySelector(`[data-testid="${SUPER_RESOLUTION_CANCEL_TESTID}"]`) as HTMLElement);
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("★ 请求在跑 ⇒ 两颗钮都压住（不许连点两发）", () => {
    const { container } = renderPopover({ running: true });
    expect(
      (container.querySelector(`[data-testid="${SUPER_RESOLUTION_SUBMIT_TESTID}"]`) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(
      (container.querySelector(`[data-testid="${SUPER_RESOLUTION_CANCEL_TESTID}"]`) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("★ 卡上控件族共同的三个拖拽闸（点/拖/滚不许穿到画布）", () => {
    const { container } = renderPopover();
    const panel = container.querySelector(`[data-testid="${SUPER_RESOLUTION_POPOVER_TESTID}"]`);
    expect(panel?.className).toContain("nodrag");
    expect(panel?.className).toContain("nopan");
    expect(panel?.className).toContain("nowheel");
  });
});

// ══════════════════════════════════════════════════════════════════════
// P-94：只读预览（实际输出尺寸）
// ══════════════════════════════════════════════════════════════════════
//
// 这一层只有一支只读 Select，**没有**尺寸显示；
// 预览 GET 是我方新增（撤法＝删路由并去掉这一格显示，登记在报告栏）。

function previewPanel(container: HTMLElement): HTMLElement | null {
  return container.querySelector(`[data-testid="${SUPER_RESOLUTION_PREVIEW_TESTID}"]`);
}

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
} {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

describe("SuperResolutionPopover：P-94 只读预览（实际输出尺寸）", () => {
  it("★ 本地轨：开层就拉预览，回「实际输出 1152×2048」", async () => {
    const loadPreview = vi.fn(
      async (): Promise<SuperResolutionPreviewResult> => ({
        ok: true,
        output_width: 1152,
        output_height: 2048,
        params: { width: 576, height: 1024, scale: 2 },
      }),
    );
    const { container } = renderPopover({ loadPreview });
    expect(loadPreview).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(previewPanel(container)?.textContent).toContain("实际输出 1152×2048"),
    );
  });

  it("★ 拉取中显示 loading（不空着、不编造尺寸）", () => {
    const pending = deferred<SuperResolutionPreviewResult>();
    const { container } = renderPopover({ loadPreview: () => pending.promise });
    expect(previewPanel(container)?.textContent).toContain("正在探测输出尺寸");
    expect(previewPanel(container)?.textContent).not.toContain("×");
  });

  it("★ 探测失败 ⇒ 回落「输出尺寸以实际产物为准」＋可重试；重试成功就换成实际尺寸", async () => {
    const loadPreview = vi
      .fn<() => Promise<SuperResolutionPreviewResult>>()
      .mockResolvedValueOnce({ ok: false, error: "探测失败" })
      .mockResolvedValueOnce({
        ok: true,
        output_width: 1536,
        output_height: 1152,
        params: { width: 768, height: 576, scale: 2 },
      });
    const { container } = renderPopover({ loadPreview });
    await waitFor(() =>
      expect(previewPanel(container)?.textContent).toContain("输出尺寸以实际产物为准"),
    );
    const retry = container.querySelector(
      `[data-testid="${SUPER_RESOLUTION_PREVIEW_RETRY_TESTID}"]`,
    ) as HTMLElement;
    expect(retry).not.toBeNull();
    fireEvent.click(retry);
    await waitFor(() =>
      expect(previewPanel(container)?.textContent).toContain("实际输出 1536×1152"),
    );
    expect(loadPreview).toHaveBeenCalledTimes(2);
  });

  it("★ 网络层异常也走回落（不把弹层卡在 loading）", async () => {
    const { container } = renderPopover({
      loadPreview: vi.fn(async () => {
        throw new Error("请求超时");
      }),
    });
    await waitFor(() =>
      expect(previewPanel(container)?.textContent).toContain("输出尺寸以实际产物为准"),
    );
  });

  it("★ 云轨：不探测本地尺寸，亮「实际尺寸以产物为准」", () => {
    const loadPreview = vi.fn();
    const { container } = renderPopover({ route: "cloud", loadPreview });
    expect(loadPreview).not.toHaveBeenCalled();
    expect(previewPanel(container)?.textContent).toContain("实际尺寸以产物为准");
  });

  it("★ 本地轨默认 1080p，2K 旁注明输出与资源成本", () => {
    const { container } = renderPopover();
    expect(container.textContent).toContain("2K 输出更大，也更耗时、更吃显存");
  });
});
