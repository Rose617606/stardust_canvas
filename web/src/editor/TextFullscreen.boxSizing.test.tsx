/** 纯文本分支编辑面（`<textarea>`）的 `box-sizing` —— 2026-10-13 真机抓到的「末行滚不到」。
 *
 * Why 病灶在这一格：本仓刻意不引 Tailwind preflight（`theme.css:8-12` 有 Why）⇒
 * 全局没有 `box-sizing: border-box`；而 `<textarea>` 的 **UA 出厂 box-sizing 是
 * content-box**（2026-10-13 真机新造元素实测：`button`／`select` 才是 border-box）。
 * 于是 `h-full` ＋ `py-4` 的实盒高＝容器高 ＋ 32px，被祖先 `[data-diff-scroll-root]`
 * （`FullscreenShell.tsx:245` 支，`overflow-hidden`）裁掉 ⇒ 内容一长要滚时，**滚到底
 * 最后一行够不到**（真机三档同形：末行行盒 20px 里底 16px 越出交集；盒越下 32px、
 * 右 34px；给本元素注入 border-box 后当场归 0）。同一把尺子另判「末行整行可见」：
 * 改前 false、改后 true（写岗 probe-lastline）。
 * 先例＝`canvas/CardDurationControl.tsx:239-244`（同一处根因、同一种局部收口）。
 *
 * ⚠️ **jsdom 没有排版，这条量不出高度／裁切**——它只钉「这一格选了 border-box」这个
 * 决定（与本仓先例 `canvas/CardDurationControl.test.tsx:59-71` 同一条纪律）；真正的
 * 证据是真机三档读数（写岗交付报告·真机复验）。删掉 `box-border` 这条会红，裁切会回来。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { TextFullscreen } from "./TextFullscreen";
import { decideFullscreenCloseAction } from "./TextFullscreen";


afterEach(() => {
  cleanup();
});

describe("TextFullscreen：纯文本分支编辑面的 box-sizing（2026-10-13 真机抓到的末行被裁）", () => {
  it("★ `<textarea>` 显式选了 `box-border`", () => {
    // `plain` ⇒ `resolveTextEditorMode` 回 `plain-text` ⇒ 走 textarea 这一支（.txt 的路）。
    render(<TextFullscreen initialMarkdown="正文" onClose={() => undefined} plain />);
    const textarea = document.querySelector("textarea");
    expect(textarea, "纯文本分支的 textarea 没画出来").not.toBeNull();
    expect(String(textarea?.className).split(/\s+/)).toContain("box-border");
  });
});

/** 补测（批次 10）：关闭决策三态的纯函数契约。
 *
 * show-conflict 的组件路径不可达（外部修订同步未接，externalUpdate 恒 false），
 * 因此按导出纯函数直测记；不硬造组件入口。
 */
describe("decideFullscreenCloseAction：关闭决策三态", () => {
  it("没动笔 ⇒ close-without-save（优先于外部更新）", () => {
    expect(
      decideFullscreenCloseAction({ userEdited: false, externalUpdatedWhileEditing: false }),
    ).toBe("close-without-save");
    expect(
      decideFullscreenCloseAction({ userEdited: false, externalUpdatedWhileEditing: true }),
    ).toBe("close-without-save");
  });

  it("动过笔 + 编辑期间外部更新 ⇒ show-conflict", () => {
    expect(
      decideFullscreenCloseAction({ userEdited: true, externalUpdatedWhileEditing: true }),
    ).toBe("show-conflict");
  });

  it("动过笔且无外部更新 ⇒ flush-and-close", () => {
    expect(
      decideFullscreenCloseAction({ userEdited: true, externalUpdatedWhileEditing: false }),
    ).toBe("flush-and-close");
  });
});
