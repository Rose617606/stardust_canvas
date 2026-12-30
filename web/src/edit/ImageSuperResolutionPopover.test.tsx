import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  computeImageSuperResolutionSourceX4,
  computeImageSuperResolutionTarget,
  DEFAULT_IMAGE_SUPER_RESOLUTION_CHOICE,
  IMAGE_SUPER_RESOLUTION_OUTPUT_TESTID,
  IMAGE_SUPER_RESOLUTION_RESOLUTION_TESTID,
  IMAGE_SUPER_RESOLUTION_SUBMIT_TESTID,
  ImageSuperResolutionPopover,
} from "./ImageSuperResolutionPopover";

afterEach(cleanup);

function setup(options: {
  readonly width?: number;
  readonly height?: number;
  readonly failMeasure?: boolean;
} = {}) {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  const measureSourceSize = vi.fn(async () => {
    if (options.failMeasure === true) {
      throw new Error("超分：源图加载失败");
    }
    return { width: options.width ?? 1920, height: options.height ?? 1080 };
  });
  const view = render(
    <ImageSuperResolutionPopover
      running={false}
      sourcePath="media/p.png"
      measureSourceSize={measureSourceSize}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />,
  );
  return { ...view, onConfirm, onCancel, measureSourceSize };
}

function outputText(container: HTMLElement): string {
  return container.querySelector(`[data-testid="${IMAGE_SUPER_RESOLUTION_OUTPUT_TESTID}"]`)
    ?.textContent ?? "";
}

function submit(container: HTMLElement): HTMLButtonElement {
  return container.querySelector(
    `[data-testid="${IMAGE_SUPER_RESOLUTION_SUBMIT_TESTID}"]`,
  ) as HTMLButtonElement;
}

function choose(container: HTMLElement, value: string): void {
  fireEvent.change(
    container.querySelector(
      `[data-testid="${IMAGE_SUPER_RESOLUTION_RESOLUTION_TESTID}"]`,
    ) as HTMLSelectElement,
    { target: { value } },
  );
}

describe("computeImageSuperResolutionTarget：档位 → 目标像素", () => {
  it("横图 1920×1080：1080p 短边 1080、2K/4K 长边 2048/4096，比例不变", () => {
    expect(computeImageSuperResolutionTarget(1920, 1080, "1080p")).toEqual({
      targetWidth: 1920,
      targetHeight: 1080,
    });
    expect(computeImageSuperResolutionTarget(1920, 1080, "2K")).toEqual({
      targetWidth: 2048,
      targetHeight: 1152,
    });
    expect(computeImageSuperResolutionTarget(1920, 1080, "4K")).toEqual({
      targetWidth: 4096,
      targetHeight: 2304,
    });
  });

  it("竖图 1080×1920：1080p 短边 1080、2K/4K 长边 2048/4096，比例不变", () => {
    expect(computeImageSuperResolutionTarget(1080, 1920, "1080p")).toEqual({
      targetWidth: 1080,
      targetHeight: 1920,
    });
    expect(computeImageSuperResolutionTarget(1080, 1920, "2K")).toEqual({
      targetWidth: 1152,
      targetHeight: 2048,
    });
    expect(computeImageSuperResolutionTarget(1080, 1920, "4K")).toEqual({
      targetWidth: 2304,
      targetHeight: 4096,
    });
  });

  it("小于档位时按同一比例放大；源图宽高非法时本地抛错", () => {
    expect(computeImageSuperResolutionTarget(640, 480, "2K")).toEqual({
      targetWidth: 2048,
      targetHeight: 1536,
    });
    expect(() => computeImageSuperResolutionTarget(0, 480, "2K")).toThrow(/正整数/);
    expect(() => computeImageSuperResolutionTarget(640, Number.NaN, "2K")).toThrow(/正整数/);
  });

  it("源图大于档位时按比例缩到该档（档位＝输出目标，不是最小值）", () => {
    expect(computeImageSuperResolutionTarget(3000, 2000, "1080p")).toEqual({
      targetWidth: 1620,
      targetHeight: 1080,
    });
    expect(computeImageSuperResolutionTarget(3000, 2000, "2K")).toEqual({
      targetWidth: 2048,
      targetHeight: 1365,
    });
  });
});

describe("computeImageSuperResolutionSourceX4：原始×4 显示尺寸（与后端同式夹取）", () => {
  it("未超 8192：原样 ×4；超 8192：两维按同一因子等比夹取", () => {
    expect(computeImageSuperResolutionSourceX4(1920, 1080)).toEqual({
      targetWidth: 7680,
      targetHeight: 4320,
    });
    expect(computeImageSuperResolutionSourceX4(512, 512)).toEqual({
      targetWidth: 2048,
      targetHeight: 2048,
    });
    // P-449 实况：2736×1536 ×4＝10944×6144；与后端 _realesrgan_default_size 同得 8192×4599。
    expect(computeImageSuperResolutionSourceX4(2736, 1536)).toEqual({
      targetWidth: 8192,
      targetHeight: 4599,
    });
    // 半进位：构造夹取后短边恰好 2.5 的输入——Math.round(2.5)＝3（与后端
    // _round_half_up 的 floor(x+0.5) 同口径，不能退化成银行家舍入的 2）。
    expect(computeImageSuperResolutionSourceX4(16384, 5)).toEqual({
      targetWidth: 8192,
      targetHeight: 3,
    });
  });

  it("源图宽高非法时本地抛错（不编尺寸）", () => {
    expect(() => computeImageSuperResolutionSourceX4(0, 1080)).toThrow(/正整数/);
    expect(() => computeImageSuperResolutionSourceX4(1920, Number.NaN)).toThrow(/正整数/);
  });
});

describe("ImageSuperResolutionPopover：档位选择", () => {
  it("默认 2K；选 1080p/2K/4K 后 onConfirm 收到按原图比例算出的那组像素", async () => {
    const { container, onConfirm } = setup({ width: 1920, height: 1080 });
    await waitFor(() => expect(outputText(container)).toContain("2048×1152"));

    const select = container.querySelector(
      `[data-testid="${IMAGE_SUPER_RESOLUTION_RESOLUTION_TESTID}"]`,
    ) as HTMLSelectElement;
    expect(select.value).toBe(DEFAULT_IMAGE_SUPER_RESOLUTION_CHOICE);
    expect(DEFAULT_IMAGE_SUPER_RESOLUTION_CHOICE).toBe("2K");

    choose(container, "1080p");
    expect(outputText(container)).toContain("1920×1080");
    fireEvent.click(submit(container));
    expect(onConfirm).toHaveBeenNthCalledWith(1, {
      targetWidth: 1920,
      targetHeight: 1080,
    });

    choose(container, "4K");
    expect(outputText(container)).toContain("4096×2304");
    fireEvent.click(submit(container));
    expect(onConfirm).toHaveBeenNthCalledWith(2, {
      targetWidth: 4096,
      targetHeight: 2304,
    });
  });

  it("竖图 1080×1920：2K 档不拉伸，提交 1152×2048", async () => {
    const { container, onConfirm } = setup({ width: 1080, height: 1920 });
    await waitFor(() => expect(outputText(container)).toContain("1152×2048"));

    expect(outputText(container)).toContain("保持原图比例");
    fireEvent.click(submit(container));
    expect(onConfirm).toHaveBeenCalledWith({ targetWidth: 1152, targetHeight: 2048 });
  });

  it("显示的输出尺寸与提交参数同一份（640×480 → 2K＝2048×1536）", async () => {
    const { container, onConfirm } = setup({ width: 640, height: 480 });
    await waitFor(() => expect(outputText(container)).toContain("2048×1536"));

    const shown = outputText(container).match(/(\d+)×(\d+)/);
    fireEvent.click(submit(container));
    expect(onConfirm).toHaveBeenCalledWith({
      targetWidth: Number(shown?.[1]),
      targetHeight: Number(shown?.[2]),
    });
  });

  it("量不到原图尺寸：档位按钮禁用、不编尺寸；切「原始×4」可提交且不发 target 键", async () => {
    const { container, onConfirm } = setup({ failMeasure: true });
    await waitFor(() => expect(outputText(container)).toContain("量不到原图尺寸"));

    expect(submit(container).disabled).toBe(true);
    fireEvent.click(submit(container));
    expect(onConfirm).not.toHaveBeenCalled();

    choose(container, "source-x4");
    expect(submit(container).disabled).toBe(false);
    fireEvent.click(submit(container));
    expect(onConfirm).toHaveBeenCalledWith({
      targetWidth: undefined,
      targetHeight: undefined,
    });
  });

  it("「原始×4」档量到尺寸时显示 4 倍尺寸，但提交仍发空尺寸（由后端按源图×4）", async () => {
    const { container, onConfirm } = setup({ width: 1920, height: 1080 });
    await waitFor(() => expect(outputText(container)).toContain("2048×1152"));

    choose(container, "source-x4");
    expect(outputText(container)).toContain("7680×4320");
    // 未超限：保持原字面，不挂「等比夹取」尾巴（只有真夹取时才提示）。
    expect(outputText(container)).toContain("（源图×4）");
    expect(outputText(container)).not.toContain("等比夹取");
    fireEvent.click(submit(container));
    expect(onConfirm).toHaveBeenCalledWith({
      targetWidth: undefined,
      targetHeight: undefined,
    });
  });

  it("「原始×4」档源图超 8192：显示与后端同一公式等比夹取（2736×1536 ⇒ 8192×4599）", async () => {
    // P-449：后端缺省派生已改成"×4 后超 8192 等比夹取"；前端显示若还写
    // 10944×6144，用户看到的输出尺寸就是假的（真实执行走夹取后的值）。
    const { container, onConfirm } = setup({ width: 2736, height: 1536 });

    choose(container, "source-x4");
    await waitFor(() => expect(outputText(container)).toContain("8192×4599"));
    expect(outputText(container)).not.toContain("10944×6144");
    expect(outputText(container)).toContain("等比夹取");

    fireEvent.click(submit(container));
    expect(onConfirm).toHaveBeenCalledWith({
      targetWidth: undefined,
      targetHeight: undefined,
    });
  });

  it("取消只关层，不提交", async () => {
    const { container, onConfirm, onCancel } = setup();
    await waitFor(() => expect(outputText(container)).toContain("2048×1152"));
    fireEvent.click(container.querySelector("button[type='button']") as HTMLElement);
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});

describe("ImageSuperResolutionPopover：本地轨口径文案（P-292）", () => {
  it("说明里同时讲清「本地轨固定 ×4」「倍数设置仅云端轨生效」「输出尺寸」三层意思", async () => {
    const { container } = setup();
    await waitFor(() => expect(outputText(container)).toContain("2048×1152"));

    const text = container.textContent ?? "";
    expect(text).toContain("本地轨固定 ×4");
    expect(text).toContain("倍数设置仅云端轨生效");
    expect(text).toContain("输出尺寸");
  });

  it("不把分辨率档位说成可选倍数：文案要明说「不是放大倍数」", async () => {
    const { container } = setup();
    await waitFor(() => expect(outputText(container)).toContain("2048×1152"));

    // 正断言钉住口径句；负断言改咬「可选放大倍数」这一种词序（P-292 第 15 颗补牙，
    // 2026-11-06：原 `not.toContain("倍数可选")` 咬不到「可选放大倍数」）。
    expect(container.textContent ?? "").toContain("不是放大倍数");
    expect(container.textContent ?? "").not.toContain("可选放大倍数");
  });
});
