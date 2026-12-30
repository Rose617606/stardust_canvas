import { createRef } from "react";
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EditorView } from "@codemirror/view";
import { CodeMirrorSourceEditor, type SourceEditorHandle } from "./CodeMirrorSourceEditor";
import { SOURCE_EDITOR_UI_ID } from "./constants";

// 夹具装的是"一个 ref 与若干 spy"（观测面），编辑器组件照走真代码、真 CodeMirror。

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function mountEditor(props: Partial<React.ComponentProps<typeof CodeMirrorSourceEditor>> = {}) {
  const ref = createRef<SourceEditorHandle>();
  const onDocumentChange = vi.fn();
  const onSelectionChange = vi.fn();
  const onHistoryAvailabilityChange = vi.fn();
  const view = render(
    <CodeMirrorSourceEditor
      ref={ref}
      initialValue={"# 标题\n\n正文第一句。"}
      onDocumentChange={onDocumentChange}
      onSelectionChange={onSelectionChange}
      onHistoryAvailabilityChange={onHistoryAvailabilityChange}
      {...props}
    />,
  );
  return { ref, onDocumentChange, onSelectionChange, onHistoryAvailabilityChange, view };
}

describe("CodeMirrorSourceEditor", () => {
  it("挂进宿主 div：带 UI id，CodeMirror 的 contenteditable 在里面", () => {
    const { view } = mountEditor();
    const host = view.container.querySelector(`[data-action-ui-id="${SOURCE_EDITOR_UI_ID}"]`);
    expect(host).not.toBeNull();
    expect(host?.querySelector(".cm-content")).not.toBeNull();
  });

  it("EditorView.editable 跟着 readOnly 走：默认 true、readOnly 时 false、切回再 true", () => {
    const ref = createRef<SourceEditorHandle>();
    const readEditable = (container: HTMLElement): boolean | undefined => {
      const editorDom = container.querySelector(".cm-editor");
      const editorView =
        editorDom instanceof HTMLElement ? EditorView.findFromDOM(editorDom) : null;
      return editorView?.state.facet(EditorView.editable);
    };

    const { rerender, container } = render(<CodeMirrorSourceEditor ref={ref} initialValue="abc" />);
    expect(readEditable(container)).toBe(true);

    rerender(<CodeMirrorSourceEditor ref={ref} initialValue="abc" readOnly />);
    expect(readEditable(container)).toBe(false);

    rerender(<CodeMirrorSourceEditor ref={ref} initialValue="abc" />);
    expect(readEditable(container)).toBe(true);
  });

  it("getValue() 从 view 的文档里读（不是从 props 里回显）", () => {
    const { ref } = mountEditor();
    expect(ref.current?.getValue()).toBe("# 标题\n\n正文第一句。");
  });

  it("改文档走 updateListener：onDocumentChange 收到的是**读文档的闭包**，调用它才拿到新正文", () => {
    const { ref, onDocumentChange } = mountEditor();

    act(() => {
      ref.current?.replaceRange(0, 0, "前缀 ");
    });

    expect(onDocumentChange).toHaveBeenCalledTimes(1);
    const reader = onDocumentChange.mock.calls[0][0] as () => string;
    expect(typeof reader).toBe("function");
    // ★ 牙齿：闭包必须是"读当前文档"，不是把当时的字符串包一层。
    // 改成调度时取值，这条断言就红。
    expect(reader()).toBe("前缀 # 标题\n\n正文第一句。");
    expect(ref.current?.getValue()).toBe("前缀 # 标题\n\n正文第一句。");
  });

  it("历史可用性跟着文档变（撤销/重做按钮的 disabled 就吃这个）", () => {
    const { ref, onHistoryAvailabilityChange } = mountEditor();
    expect(onHistoryAvailabilityChange).toHaveBeenLastCalledWith({ canUndo: false, canRedo: false });

    act(() => {
      ref.current?.replaceRange(0, 0, "x");
    });
    expect(onHistoryAvailabilityChange).toHaveBeenLastCalledWith({ canUndo: true, canRedo: false });

    act(() => {
      ref.current?.undo();
    });
    expect(ref.current?.getValue()).toBe("# 标题\n\n正文第一句。");
    expect(onHistoryAvailabilityChange).toHaveBeenLastCalledWith({ canUndo: false, canRedo: true });

    act(() => {
      ref.current?.redo();
    });
    expect(ref.current?.getValue()).toBe("x# 标题\n\n正文第一句。");
  });

  it("setValue 重建 state：正文换掉，**历史跟着清空**（同一语义）", () => {
    const { ref, onHistoryAvailabilityChange } = mountEditor();
    act(() => {
      ref.current?.replaceRange(0, 0, "x");
    });
    expect(onHistoryAvailabilityChange).toHaveBeenLastCalledWith({ canUndo: true, canRedo: false });

    act(() => {
      ref.current?.setValue("全新正文");
    });
    expect(ref.current?.getValue()).toBe("全新正文");
    expect(onHistoryAvailabilityChange).toHaveBeenLastCalledWith({ canUndo: false, canRedo: false });
    // 重建 state = 历史归零：撤销不动了
    act(() => {
      expect(ref.current?.undo()).toBe(false);
    });
    expect(ref.current?.getValue()).toBe("全新正文");
  });

  it("同值 setValue 是空操作（不重建 state、不丢历史）", () => {
    const { ref } = mountEditor();
    act(() => {
      ref.current?.replaceRange(0, 0, "x");
    });
    act(() => {
      ref.current?.setValue(ref.current.getValue());
    });
    act(() => {
      expect(ref.current?.undo()).toBe(true);
    });
    expect(ref.current?.getValue()).toBe("# 标题\n\n正文第一句。");
  });

  it("选区与取文：getText/getSelectedText/getCaretPosition 按文档偏移算", () => {
    const { ref } = mountEditor();
    act(() => {
      ref.current?.setSelection(0, 4);
    });
    // "# 标题" 是 4 个 UTF-16 码元（`#`、空格、标、题）——偏移是码元数不是字数
    expect(ref.current?.getSelectedText()).toBe("# 标题");
    expect(ref.current?.getCaretPosition()).toBe(4);
    expect(ref.current?.getText(0, 4)).toBe("# 标题");
    // 越界夹住，不抛
    expect(ref.current?.getText(-5, 10_000)).toBe("# 标题\n\n正文第一句。");

    act(() => {
      ref.current?.clearSelection();
    });
    expect(ref.current?.getSelectedText()).toBe("");
  });

  it("replaceDocument 整篇换掉并把光标放回开头", () => {
    const { ref } = mountEditor();
    act(() => {
      ref.current?.replaceDocument("短");
    });
    expect(ref.current?.getValue()).toBe("短");
    expect(ref.current?.getCaretPosition()).toBe(0);
  });

  it("readOnly 走 Compartment：切只读不重挂组件（同一个 view 节点），历史原封不动地留着", () => {
    const ref = createRef<SourceEditorHandle>();
    const { rerender } = render(<CodeMirrorSourceEditor ref={ref} initialValue="abc" />);
    act(() => {
      ref.current?.replaceRange(0, 0, "x");
    });
    const hostBefore = document.querySelector(".cm-content");
    expect(ref.current?.getValue()).toBe("xabc");

    rerender(<CodeMirrorSourceEditor ref={ref} initialValue="abc" readOnly />);

    // 同一个 view：DOM 节点没换、正文还在
    expect(document.querySelector(".cm-content")).toBe(hostBefore);
    expect(ref.current?.getValue()).toBe("xabc");
    // 只读期间 `undo` 由 CodeMirror 自己拒绝（`@codemirror/commands` 的
    // `cmd()`：`if (!selection && state.readOnly) return false`）——这是库的判据，
    // 宿主同样吃它。所以这里断言"拒绝"，不是"能撤销"。
    act(() => {
      expect(ref.current?.undo()).toBe(false);
    });
    expect(ref.current?.getValue()).toBe("xabc");

    // ★ 关键那一格：把只读切回去，历史**还在**（这就是用 Compartment 而不是重建 view 的意义）。
    // 改成 `setValue` / 重建 view 来切只读，这条就红。
    rerender(<CodeMirrorSourceEditor ref={ref} initialValue="abc" />);
    act(() => {
      expect(ref.current?.undo()).toBe(true);
    });
    expect(ref.current?.getValue()).toBe("abc");
  });

  it("没有初始正文也能挂（空文档不是错误路径）", () => {
    const { ref, view } = mountEditor({ initialValue: "" });
    expect(ref.current?.getValue()).toBe("");
    expect(view.container.querySelector(".cm-content")).not.toBeNull();
  });
});
