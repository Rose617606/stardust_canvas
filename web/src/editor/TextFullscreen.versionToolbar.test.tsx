/** 版本面板 ⎯ 全屏编辑器工具条的接线（包10 枪3）。
 *
 * 挂点（`SourceTextFullscreen` 的 `toolbarActions`）：
 *
 * ```
 *   CodeMirror 分支：〔撤销 重做〕│ 〔历史版本 ▾〕〔保存版本〕
 *   textarea 分支  ：              〔历史版本 ▾〕〔保存版本〕
 * ```
 *
 * 版本钩子的喂参：`path: documentPath`、`nodeId: sourceNodeId`、
 * `flushBeforeSave: flushForVersionSave`、`dirty`（编辑器账本）、`getContent: getCurrentValue`。
 * 命名对话框挂在编辑器 children 里（`versionPanel.dialog`）。
 *
 * 本件**只钉接线**（两件钮在场、无 path 不出现、保存带 path+nodeId）；钮的行为契约在
 * `versions/TextVersionEditorToolbar.test.tsx`，编辑/落盘链在 `TextNode.editor.test.tsx`。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { TextFullscreen } from "./TextFullscreen";
import { EditorView } from "@codemirror/view";

import type { TextVersionsClient } from "../versions/textVersionsApi";
import type { TextVersionRow } from "../versions/textVersionConstants";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const TRIGGER_SELECTOR = '[data-action-ui-id="canvas-text-version-history"]';
const SAVE_SELECTOR = '[data-action-ui-id="canvas-text-version-save"]';

function version(overrides: Partial<TextVersionRow> = {}): TextVersionRow {
  return {
    id: "v-1",
    assetId: "a-1",
    seq: 1,
    title: "",
    note: "",
    noteSource: "manual",
    contentHash: "hash-1",
    contentBytes: 12,
    storedBytes: 10,
    codec: "zstd",
    storageKind: "full",
    objectState: "present",
    origin: "initial",
    pinned: false,
    createdAt: 1760000000000,
    ...overrides,
  };
}

function quota() {
  return {
    documentStoredBytes: 10,
    workspaceStoredBytes: 10,
    workspaceQuotaExceeded: false,
    maxPerDocument: 50,
  };
}

function makeVersionClient(overrides: Partial<TextVersionsClient> = {}): TextVersionsClient {
  return {
    listVersions: vi.fn(async () => ({ versions: [version()], quota: quota() })),
    saveVersion: vi.fn(async () => ({
      ok: true,
      version: version({ id: "v-2", origin: "manual" }),
      deduped: false,
      prunedIds: [],
      quota: quota(),
    })),
    summarizeVersion: vi.fn(),
    readVersionContent: vi.fn(),
    diffVersion: vi.fn(),
    restoreVersion: vi.fn(),
    materializeVersion: vi.fn(),
    updateVersion: vi.fn(),
    removeVersion: vi.fn(),
    ...overrides,
  } as TextVersionsClient;
}

/** 装 sha256：让「有改动」那一格不被基线的幂等判据压成"没改"。 */
function stubDigest(): void {
  vi.stubGlobal("crypto", {
    subtle: {
      digest: async (_algorithm: string, data: ArrayBuffer) => {
        const view = new Uint8Array(data);
        const text = String.fromCharCode(...Array.from(view));
        const hex = (text === "正文" ? "cd" : "ab").padEnd(64, "0");
        return Uint8Array.from(hex.match(/.{2}/g)!.map((pair) => Number.parseInt(pair, 16))).buffer;
      },
    },
  });
}

function renderFullscreen(
  versionClient: TextVersionsClient,
  props: Partial<{ documentPath: string | undefined; nodeId: string | undefined }> = {},
) {
  return render(
    <TextFullscreen
      initialMarkdown="正文"
      onClose={() => undefined}
      plain={false}
      documentPath={"documentPath" in props ? props.documentPath : "text/alpha.md"}
      nodeId={"nodeId" in props ? props.nodeId : "n-text"}
      versionClient={versionClient}
    />,
  );
}

describe("TextFullscreen · 版本工具条接线", () => {
  it("有 documentPath ⇒ 工具条上出现「历史版本」「保存版本」两件钮", async () => {
    const versionClient = makeVersionClient();
    renderFullscreen(versionClient);

    expect(document.querySelector(TRIGGER_SELECTOR), "历史版本触发钮不在").not.toBeNull();
    expect(document.querySelector(SAVE_SELECTOR), "保存版本钮不在").not.toBeNull();
    // 版本钩子按编辑器给的 path 拉清单（useTextVersions 的 effect）。
    await waitFor(() =>
      expect(versionClient.listVersions).toHaveBeenCalledWith({ path: "text/alpha.md" }),
    );
  });

  it("无 documentPath ⇒ 版本面整体不出现（available 判据）", () => {
    const versionClient = makeVersionClient();
    renderFullscreen(versionClient, { documentPath: undefined });

    expect(document.querySelector(TRIGGER_SELECTOR)).toBeNull();
    expect(document.querySelector(SAVE_SELECTOR)).toBeNull();
    expect(versionClient.listVersions).not.toHaveBeenCalled();
  });

  it("保存走编辑器给的 path+nodeId，且先冲草稿落盘（flushForVersionSave）", async () => {
    stubDigest();
    const versionClient = makeVersionClient();
    const onDraftChange = vi.fn(async () => undefined);
    render(
      <TextFullscreen
        initialMarkdown="正文"
        onClose={() => undefined}
        onDraftChange={onDraftChange}
        plain={false}
        documentPath="text/alpha.md"
        nodeId="n-text"
        versionClient={versionClient}
      />,
    );

    // 先改一次正文：编辑器账本 markDirty → 保存钮放开。
    const view = await waitFor(() => {
      const content = document.querySelector(".cm-content");
      expect(content, "CodeMirror 没挂上").not.toBeNull();
      return content as HTMLElement;
    });
    void view;
    const { EditorView } = await import("@codemirror/view");
    const editor = EditorView.findFromDOM(view);
    if (!editor) throw new Error("EditorView.findFromDOM 没找到 view");
    fireEvent.focus(view);
    await waitFor(() => expect(versionClient.listVersions).toHaveBeenCalled());
    // 敲一个字（真事务，走编辑器的 onDocumentChange）
    editor.dispatch({
      changes: { from: editor.state.doc.length, insert: "！" },
      selection: { anchor: editor.state.doc.length + 1 },
    });

    const saveButton = await waitFor(() => {
      const el = document.querySelector(SAVE_SELECTOR) as HTMLButtonElement | null;
      expect(el).not.toBeNull();
      expect(el!.disabled, "动了笔，保存钮该放开").toBe(false);
      return el!;
    });
    fireEvent.click(saveButton);

    await waitFor(() => expect(versionClient.saveVersion).toHaveBeenCalled());
    expect(versionClient.saveVersion).toHaveBeenCalledWith({
      path: "text/alpha.md",
      nodeId: "n-text",
    });
    // 存版本前先冲草稿（onDraftChange 是编辑器的落盘口）。
    expect(onDraftChange).toHaveBeenCalled();
  });

  it("命名对话框挂在编辑器里（versionPanel.dialog）", async () => {
    stubDigest();
    const versionClient = makeVersionClient();
    renderFullscreen(versionClient);
    await waitFor(() => expect(versionClient.listVersions).toHaveBeenCalled());

    // 打开历史下拉 → 点行上的「命名」
    fireEvent.keyDown(
      screen.getByTestId("canvas-text-version-history-trigger"),
      { key: "Enter" },
    );
    const renameButton = await waitFor(() => {
      const el = document.querySelector('[data-action-ui-id="canvas-text-version-rename"]');
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    fireEvent.click(renameButton);
    expect(
      await screen.findByText("命名版本"),
      "命名对话框没挂进编辑器",
    ).toBeInTheDocument();
  });

  it("保存进行中 ⇒ 状态胶囊「正在保存版本…」；结束后让位（versionSaving 档）", async () => {
    stubDigest();
    let release: ((value: unknown) => void) | null = null;
    const versionClient = makeVersionClient({
      saveVersion: vi.fn(
        () =>
          new Promise((resolve) => {
            release = resolve;
          }),
      ) as unknown as TextVersionsClient["saveVersion"],
    });
    renderFullscreen(versionClient);
    await waitFor(() => expect(versionClient.listVersions).toHaveBeenCalled());
    // ★ 与 Toolbar.test 同款修法：让挂载后第一轮异步（清单+脏值对账）先 flush，
    // 否则点击落在 React 未提交的窗口里、onClick 不派发（家法见 toolbar.test 的 settle 注）。
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    const saveButton = document.querySelector(SAVE_SELECTOR) as HTMLButtonElement;
    expect(saveButton).not.toBeNull();
    expect(saveButton.disabled, "无版本 ⇒ shouldDisableVersionSave=false ⇒ 可点").toBe(false);
    fireEvent.click(saveButton);

    // 保存挂起期间：胶囊显示版本档文案（不走草稿态那 400ms 防闪烁——effect 首支即清）。
    expect(await screen.findByText("正在保存版本…")).toBeInTheDocument();

    // 放行（ok:false ⇒ 失败态）：版本档让位，换 `role=alert`。
    await act(async () => {
      release!({ ok: false, version: version(), deduped: false, prunedIds: [], quota: quota() });
    });
    await waitFor(() => expect(screen.queryByText("正在保存版本…")).toBeNull());
    expect(screen.getByRole("alert")).toHaveTextContent("保存版本失败");
  });
});

// jsdom 没有排版：CodeMirror 的测量会读 Range#getClientRects；这里补一个空实现，
// 避免 focus 之后在 rAF 里的异步测量抛未处理异常（只影响本测试文件的布局读数）。
if (typeof Range.prototype.getClientRects !== "function") {
  Range.prototype.getClientRects = () => [] as unknown as DOMRectList;
}

async function waitForEditorView(): Promise<EditorView> {
  const content = await waitFor(() => {
    const element = document.querySelector(".cm-content");
    expect(element, "CodeMirror 没挂上").not.toBeNull();
    return element as HTMLElement;
  });
  const view = EditorView.findFromDOM(content);
  if (!view) throw new Error("EditorView.findFromDOM 没找到 view");
  return view;
}

/** 补测（批次 10）：撤销/重做钮的可用判据与点击执行（先聚焦再动作）。 */
describe("TextFullscreen · 撤销/重做钮（补测）", () => {
  it("初始无历史 ⇒ 两钮都禁用", async () => {
    render(
      <TextFullscreen
        initialMarkdown="abc"
        onClose={() => undefined}
        plain={false}
        versionClient={makeVersionClient()}
      />,
    );
    await waitForEditorView();
    expect((screen.getByTitle("撤销") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTitle("重做") as HTMLButtonElement).disabled).toBe(true);
  });

  it("动笔后用撤销：先聚焦编辑面再回退；重做恢复正文", async () => {
    render(
      <TextFullscreen
        initialMarkdown="abc"
        onClose={() => undefined}
        plain={false}
        versionClient={makeVersionClient()}
      />,
    );
    const view = await waitForEditorView();

    act(() => {
      view.dispatch({ changes: { from: view.state.doc.length, insert: "!" } });
    });
    // 历史可用性由 CodeMirror 的 updateListener 异步落到 React 状态：两钮一起等。
    await waitFor(() => {
      expect((screen.getByTitle("撤销") as HTMLButtonElement).disabled).toBe(false);
      expect((screen.getByTitle("重做") as HTMLButtonElement).disabled).toBe(true);
    });

    // 挂载期的 rAF 聚焦先排空：否则它的 focus 调用可能落在点击之后，污染调用次序。
    await act(async () => {
      await new Promise<void>((resolve) => {
        requestAnimationFrame(() => resolve());
      });
    });

    const focusSpy = vi.spyOn(EditorView.prototype, "focus");
    const dispatchSpy = vi.spyOn(view, "dispatch");
    try {
      // 以点击前为基线，只看本次点击引起的**第一对**调用：即使有迟到的
      // focus 追加在后面，也不会把「先 focus 再动作」的判据带偏。
      const undoFocusBaseline = focusSpy.mock.invocationCallOrder.length;
      const undoDispatchBaseline = dispatchSpy.mock.invocationCallOrder.length;
      fireEvent.click(screen.getByTitle("撤销"));
      await waitFor(() => {
        expect(view.state.doc.toString()).toBe("abc");
        expect((screen.getByTitle("撤销") as HTMLButtonElement).disabled).toBe(true);
        expect((screen.getByTitle("重做") as HTMLButtonElement).disabled).toBe(false);
      });
      const undoFocusOrder = focusSpy.mock.invocationCallOrder.slice(undoFocusBaseline);
      const undoDispatchOrder = dispatchSpy.mock.invocationCallOrder.slice(undoDispatchBaseline);
      expect(undoFocusOrder[0]).toBeLessThan(undoDispatchOrder[0]);

      const redoFocusBaseline = focusSpy.mock.invocationCallOrder.length;
      const redoDispatchBaseline = dispatchSpy.mock.invocationCallOrder.length;
      fireEvent.click(screen.getByTitle("重做"));
      await waitFor(() => {
        expect(view.state.doc.toString()).toBe("abc!");
        expect((screen.getByTitle("撤销") as HTMLButtonElement).disabled).toBe(false);
        expect((screen.getByTitle("重做") as HTMLButtonElement).disabled).toBe(true);
      });
      const redoFocusOrder = focusSpy.mock.invocationCallOrder.slice(redoFocusBaseline);
      const redoDispatchOrder = dispatchSpy.mock.invocationCallOrder.slice(redoDispatchBaseline);
      expect(redoFocusOrder[0]).toBeLessThan(redoDispatchOrder[0]);
    } finally {
      focusSpy.mockRestore();
      dispatchSpy.mockRestore();
    }
  });
});

/** 补测（批次 10）：关闭闸——连续关闭只 finalize 一次、只 flush 一次。 */
describe("TextFullscreen · 关闭闸只执行一次（补测）", () => {
  it("连续点两次 ✕ ⇒ onClose 与 flush 各一次", async () => {
    const onClose = vi.fn();
    const onDraftChange = vi.fn(async () => undefined);
    render(
      <TextFullscreen
        initialMarkdown="abc"
        onClose={onClose}
        onDraftChange={onDraftChange}
        plain={false}
        versionClient={makeVersionClient()}
      />,
    );
    const view = await waitForEditorView();
    act(() => {
      view.dispatch({ changes: { from: view.state.doc.length, insert: "!" } });
    });

    const closeButton = screen.getByTitle("关闭");
    fireEvent.click(closeButton);
    fireEvent.click(closeButton);

    await waitFor(() => expect(onDraftChange).toHaveBeenCalledTimes(1));
    expect(onDraftChange).toHaveBeenCalledWith("abc!");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Escape 关一次后再点 ✕ ⇒ 仍只关一次、只冲一次", async () => {
    const onClose = vi.fn();
    const onDraftChange = vi.fn(async () => undefined);
    render(
      <TextFullscreen
        initialMarkdown="abc"
        onClose={onClose}
        onDraftChange={onDraftChange}
        plain={false}
        versionClient={makeVersionClient()}
      />,
    );
    const view = await waitForEditorView();
    act(() => {
      view.dispatch({ changes: { from: view.state.doc.length, insert: "!" } });
    });

    const dialog = screen.getByRole("dialog");
    await act(async () => {
      dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    fireEvent.click(screen.getByTitle("关闭"));

    await waitFor(() => expect(onDraftChange).toHaveBeenCalledTimes(1));
    expect(onDraftChange).toHaveBeenCalledWith("abc!");
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

/** 版本面板 Dialog（新增）：下拉入口 ⇒ Dialog 承载完整面板；Esc 只关面板、关闭回焦。 */
describe("TextFullscreen · 版本面板 Dialog（新增）", () => {
  const PANEL_OPEN_SELECTOR = '[data-testid="canvas-text-version-panel-open"]';
  const PANEL_DIALOG_SELECTOR = '[data-testid="canvas-text-version-panel-dialog"]';

  async function openPanel(versionClient: TextVersionsClient): Promise<HTMLElement> {
    await waitFor(() => expect(versionClient.listVersions).toHaveBeenCalled());
    fireEvent.keyDown(screen.getByTestId("canvas-text-version-history-trigger"), { key: "Enter" });
    const action = await waitFor(() => {
      const element = document.querySelector(PANEL_OPEN_SELECTOR);
      expect(element, "「打开版本面板」动作不在下拉里").not.toBeNull();
      return element as HTMLElement;
    });
    fireEvent.click(action);
    return waitFor(() => {
      const element = document.querySelector(PANEL_DIALOG_SELECTOR);
      expect(element, "版本面板 Dialog 没上屏").not.toBeNull();
      return element as HTMLElement;
    });
  }

  it("点「打开版本面板」⇒ 面板 Dialog 上屏（role/aria-label），承载当前文档", async () => {
    stubDigest();
    const versionClient = makeVersionClient();
    renderFullscreen(versionClient);

    const panel = await openPanel(versionClient);
    expect(panel).toHaveAttribute("role", "dialog");
    expect(panel).toHaveAttribute("aria-label", "版本面板");
    // 面板本体（TextVersionPanel 自带 testid）与文档选择器都在 Dialog 里。
    expect(await screen.findByTestId("version-panel")).toBeInTheDocument();
    const select = (await screen.findByTestId("version-document-select")) as HTMLSelectElement;
    const optionTexts = Array.from(select.options).map((option) => option.textContent ?? "");
    // 显示名＝path 的 basename，路径原样保留在选择器文案里。
    expect(optionTexts).toContain("alpha.md（text/alpha.md）");
  });

  it("面板 Esc/✕ 只关面板、不关全屏；关闭回焦版本历史触发钮；再开正常；全屏 Esc 照旧", async () => {
    stubDigest();
    const onClose = vi.fn();
    const versionClient = makeVersionClient();
    render(
      <TextFullscreen
        initialMarkdown="正文"
        onClose={onClose}
        plain={false}
        documentPath="text/alpha.md"
        nodeId="n-text"
        versionClient={versionClient}
      />,
    );

    const firstPanel = await openPanel(versionClient);
    const trigger = screen.getByTestId("canvas-text-version-history-trigger");
    // 焦点在面板里时按 Esc：由面板这一层接走（Radix 层栈只登记最顶层）。
    await act(async () => {
      firstPanel.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });

    await waitFor(() => expect(document.querySelector(PANEL_DIALOG_SELECTOR)).toBeNull());
    expect(screen.getByLabelText("文本编辑"), "面板 Esc 把全屏编辑器也关了").toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    await waitFor(() => expect(document.activeElement).toBe(trigger));

    // 卸干净后再开一次：面板正常上屏（无残留监听/状态）。
    await openPanel(versionClient);
    expect(document.querySelector(PANEL_DIALOG_SELECTOR)).not.toBeNull();

    // ✕ 关闭也走同一条归还：面板消失、焦点回触发钮、全屏仍在。
    await act(async () => {
      fireEvent.click(screen.getByTestId("canvas-text-version-panel-close"));
    });
    await waitFor(() => expect(document.querySelector(PANEL_DIALOG_SELECTOR)).toBeNull());
    expect(screen.getByLabelText("文本编辑")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    await waitFor(() => expect(document.activeElement).toBe(trigger));

    // 面板关掉后，全屏自己的 Escape 仍照旧落到关闭链。
    await act(async () => {
      screen.getByLabelText("文本编辑").dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      );
    });
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });
});
