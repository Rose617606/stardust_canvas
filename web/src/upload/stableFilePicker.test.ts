/** `stableFilePicker` 的单测 —— ★ P-161：文件输入口挂在菜单之外（`document.body`）。
 *
 * Why 单列这一件：建节点菜单是 Radix DropdownMenu，系统文件框一打开页面就失焦，
 * Radix 会先把整棵菜单卸载；隐藏 input 若在菜单里，选完文件的 `change` 落不到
 * React 根（现场：能选、但没有 `POST /api/upload`、也没有媒体卡）。于是 input
 * 提到 `document.body` 做模块级单例——菜单开合只决定「谁登记回调」。
 *
 * 钉的四件事（每一件都是"改坏了会红"）：
 * ① 打开：input 真的挂在 `document.body` 上，带 `data-stable-file-input`，
 *    `accept` 按请求取，并触发一次 `click`（= 打开系统文件框）；
 * ② 选文件：`change` 调 `onFile(那个文件)`，处理完清空 value（同一文件可再选）；
 * ③ 取消选择（`change` 里没有文件）不回调，也不把登记留给下一次 `change`；
 * ④ 二次打开覆盖登记：单例复用同一个 input，只有最后一次的 `onFile` 收到文件。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent } from "@testing-library/react";

import { openStableFilePicker } from "./stableFilePicker";

/** 真实属性名（源码 `STABLE_INPUT_DATA_ATTRIBUTE`）；名字一改这里跟着红。 */
const STABLE_INPUT_SELECTOR = "input[data-stable-file-input]";
const HIDDEN_CLASS_NAME = "hidden";

function queryStableInput(): HTMLInputElement | null {
  return document.querySelector<HTMLInputElement>(STABLE_INPUT_SELECTOR);
}

function makeFile(name: string, type: string): File {
  return new File(["x"], name, { type });
}

afterEach(() => {
  // 模块级单例挂在 body 上：每例摘掉（模块内的 `stableInput` 会因 `isConnected=false`
  // 在下一例重新挂），用例之间不共享残留节点。
  document.querySelectorAll(STABLE_INPUT_SELECTOR).forEach((node) => node.remove());
  vi.restoreAllMocks();
});

describe("stableFilePicker（P-161：菜单外稳定文件输入口）", () => {
  it("打开：input 挂在 document.body，带 data-stable-file-input，accept 按请求取，并触发一次 click", () => {
    const clickSpy = vi.spyOn(HTMLInputElement.prototype, "click");

    openStableFilePicker({ accept: ".png,.jpg", onFile: vi.fn() });

    const input = queryStableInput();
    expect(input).not.toBeNull();
    // "菜单外"的判据：父节点就是 document.body，不在任何 React 根/浮层里。
    expect(input!.parentElement).toBe(document.body);
    expect(input!.type).toBe("file");
    expect(input!.multiple).toBe(false);
    expect(input!.accept).toBe(".png,.jpg");
    expect(input!.className).toBe(HIDDEN_CLASS_NAME);
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });

  it("选文件：change → onFile(那个文件)，处理完清空 value；登记只消费一次", () => {
    const onFile = vi.fn();
    openStableFilePicker({ accept: ".png", onFile });
    const input = queryStableInput()!;
    const file = makeFile("photo.png", "image/png");

    fireEvent.change(input, { target: { files: [file] } });

    expect(onFile).toHaveBeenCalledTimes(1);
    expect(onFile).toHaveBeenCalledWith(file);
    // 与 MediaAssetPicker 内建 input 同一条：清空 value，同一文件连选两次也能再触发。
    expect(input.value).toBe("");

    // 不重新打开时再来一个 change：登记已消费，不许重复交付。
    fireEvent.change(input, {
      target: { files: [makeFile("second.png", "image/png")] },
    });
    expect(onFile).toHaveBeenCalledTimes(1);
  });

  it("取消选择（change 里没有文件）：不回调；取消后也不会串到上一次调用方", () => {
    const onFile = vi.fn();
    openStableFilePicker({ accept: ".png", onFile });
    const input = queryStableInput()!;

    // 真实世界"取消"根本不发 change；这里用空 files 模拟收口路径（file === null）。
    fireEvent.change(input, { target: { files: [] } });
    expect(onFile).not.toHaveBeenCalled();

    // 取消已把登记清掉：此后（未重新打开）来的 change 不许串给上一次的调用方。
    fireEvent.change(input, {
      target: { files: [makeFile("later.png", "image/png")] },
    });
    expect(onFile).not.toHaveBeenCalled();
  });

  it("二次打开覆盖登记：单例复用同一个 input，只有最后一次的 onFile 收到文件", () => {
    const firstOnFile = vi.fn();
    const secondOnFile = vi.fn();

    openStableFilePicker({ accept: ".png", onFile: firstOnFile });
    const firstInput = queryStableInput()!;
    openStableFilePicker({ accept: ".mp4", onFile: secondOnFile });

    const reopenedInput = queryStableInput()!;
    expect(reopenedInput).toBe(firstInput);
    expect(document.querySelectorAll(STABLE_INPUT_SELECTOR)).toHaveLength(1);
    expect(reopenedInput.accept).toBe(".mp4");

    const file = makeFile("clip.mp4", "video/mp4");
    fireEvent.change(reopenedInput, { target: { files: [file] } });

    expect(secondOnFile).toHaveBeenCalledTimes(1);
    expect(secondOnFile).toHaveBeenCalledWith(file);
    // 前一次的调用方不许收到任何东西（"不会串到上一次"）。
    expect(firstOnFile).not.toHaveBeenCalled();
  });
});
