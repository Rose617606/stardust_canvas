/** 文本版本脏值三件 · 基线对账的回归（P-506）。
 *
 * 为什么新建本文件，而不是追加到 `TextVersionEditorToolbar.test.tsx`：
 * 本缺陷在**钩子层**——`useVersionBaselineDirtySync` 的对账 effect 首次跑完就
 * 不再重跑。工具条测试是接线面（两件钮、保存链、下拉、命名框），用最小探针
 * （`useTextDocumentDirty` ＋ `useVersionBaselineDirtySync`）就能复现，既不需要
 * CodeMirror，也不必把已经 440 行的接线测试再撑大；工具条层的行为仍由既有两份
 * 测试守着。
 *
 * 缺陷形状（真机 A/B 已证）：基线 hash＝正文 A → 编辑 → 退格/撤销回到与最新版
 * **逐字相同**的 A → 保存钮仍可用、「当前」标回不来。盘上 sha256 与最新版
 * contentHash 一致，说明不是内容其实不同，而是对账没再跑。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useTextDocumentDirty, useVersionBaselineDirtySync } from "./textVersionDirty";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** 最新版的 contentHash（合法十六进制：stub 按 hex 解字节）。 */
const BASELINE_HASH = "ab".padEnd(64, "0");
/** 与最新版不同的那份正文字段。 */
const OTHER_HASH = "cd".padEnd(64, "0");

const TEXT_BASELINE = "正文";
const TEXT_EDITED = "正文（改过一笔）";

/** 静默对账窗口（生产 300ms）＋ 余量；waitFor 到点仍未拨回即判红。 */
const SETTLE_WAIT_MS = 1500;
/** 单个静默窗口的观察时长：覆盖一次「停手后对账」并留出 digest 的微任务余量。 */
const SETTLE_OBSERVE_MS = 450;

/** 装 sha256：正文 → 固定十六进制（与既有版本测试同法，digest 结果必须是合法 hex）。
 * ★ 用 TextDecoder 按 UTF-8 解码：`String.fromCharCode(...bytes)` 得到的是 mojibake，
 * 中文正文永远对不上（既有测试的 stub 不依赖精确映射，本件要按正文分档，必须解对）。 */
function stubDigestByText(digestOf: (text: string) => string): void {
  vi.stubGlobal("crypto", {
    subtle: {
      digest: async (_algorithm: string, data: ArrayBuffer) => {
        const text = new TextDecoder().decode(new Uint8Array(data));
        const hex = digestOf(text).padEnd(64, "0").slice(0, 64);
        return Uint8Array.from(hex.match(/.{2}/g)!.map((pair) => Number.parseInt(pair, 16)))
          .buffer;
      },
    },
  });
}

/** 等一个静默窗口过去：让对账的防抖定时器真正到点（不是断言等待）。 */
async function observeSettleWindow(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, SETTLE_OBSERVE_MS));
  });
}

function readDirtyFlag(): string {
  return screen.getByTestId("dirty-flag").textContent ?? "";
}

/** 最小探针：与生产同构——编辑器建脏值账本，版本钩子吃同一份账本。 */
function Probe({ readContent }: { readContent: () => string }) {
  const dirty = useTextDocumentDirty();
  useVersionBaselineDirtySync({
    latestVersionHash: BASELINE_HASH,
    getContent: readContent,
    dirty,
    loading: false,
    saving: false,
  });
  return (
    <div>
      <output data-testid="dirty-flag">{String(dirty.dirty)}</output>
      <button type="button" data-testid="mark-dirty" onClick={() => dirty.markDirty()}>
        模拟一次正文变更
      </button>
    </div>
  );
}

describe("useVersionBaselineDirtySync：正文回到最新版", () => {
  it("编辑后逐字退回最新版 ⇒ 对账重跑并清脏（P-506 回归）", async () => {
    stubDigestByText((text) => (text === TEXT_BASELINE ? BASELINE_HASH : OTHER_HASH));
    const holder = { text: TEXT_BASELINE };
    const readContent = (): string => holder.text;
    render(<Probe readContent={readContent} />);

    // 挂载首轮对账：正文＝最新版 ⇒ 不脏。
    await waitFor(() => expect(readDirtyFlag()).toBe("false"));

    // 编辑：正文改成 B（真实编辑器每次正文变更都会叫 markDirty）。
    holder.text = TEXT_EDITED;
    fireEvent.click(screen.getByTestId("mark-dirty"));
    expect(readDirtyFlag()).toBe("true");

    // 退格/撤销回到 A：正文逐字回到最新版，同样经一次正文变更信号。
    holder.text = TEXT_BASELINE;
    fireEvent.click(screen.getByTestId("mark-dirty"));

    await waitFor(
      () => expect(readDirtyFlag(), "回到基线后对账没有重跑，脏态留在原地").toBe("false"),
      { timeout: SETTLE_WAIT_MS },
    );
  });

  it("正文持续与最新版不同 ⇒ 静默窗口后仍为脏（不误清）", async () => {
    stubDigestByText((text) => (text === TEXT_BASELINE ? BASELINE_HASH : OTHER_HASH));
    const holder = { text: TEXT_BASELINE };
    const readContent = (): string => holder.text;
    render(<Probe readContent={readContent} />);
    await waitFor(() => expect(readDirtyFlag()).toBe("false"));

    holder.text = TEXT_EDITED;
    fireEvent.click(screen.getByTestId("mark-dirty"));
    expect(readDirtyFlag()).toBe("true");

    await observeSettleWindow();
    expect(readDirtyFlag(), "正文仍不同，对账不该清脏").toBe("true");
  });

  it("摘要算不出来（无 subtle）⇒ unknown 不拨状态，脏值保持", async () => {
    // 非安全上下文/环境缺 WebCrypto：sha256Hex 回 undefined ⇒ 对账必须什么都不拨。
    vi.stubGlobal("crypto", {});
    const holder = { text: TEXT_BASELINE };
    const readContent = (): string => holder.text;
    render(<Probe readContent={readContent} />);
    await waitFor(() => expect(screen.getByTestId("dirty-flag")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("mark-dirty"));
    expect(readDirtyFlag()).toBe("true");

    await observeSettleWindow();
    expect(readDirtyFlag(), "摘要未知不得当成「一致」而清脏").toBe("true");
  });
});
