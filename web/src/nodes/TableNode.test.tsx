/** 表格卡的**上屏行为** —— 期望值出处：`TableNodeInner`＋
 * `TablePreviewInner`；后端 `data` 两键见 `TableNode.tsx` 头注。
 *
 * 假传输面走 `vi.mock("../files/filesApi")`——卡片自己在组件里建客户端（React Flow 给的
 * props 是固定的，塞不进 client），所以这里从**模块**那一层换掉它（先例＝
 * `MediaNode` 一族用 provider 注入；本件没有 provider 宿主，故用模块级替身）。
 *
 * P-269 起本卡带 `<Handle>`（左右各一），所以渲染要挂 `ReactFlowProvider`
 * ——那是 Handle 的挂载环境（库的要求），不是被测物。
 */

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const readContent = vi.fn<(path: string) => Promise<string>>();
const writeContent = vi.fn<
  (request: { path: string; content: string; keepalive?: boolean }) => Promise<{
    ok: true;
    path: string;
  }>
>();
vi.mock("../files/filesApi", () => ({
  createFilesClient: () => ({ readContent, writeContent }),
}));

import {
  TableNode,
  TABLE_SAVE_DEBOUNCE_MS,
  parseTableDocument,
  cellTextOf,
  visibleTableColumns,
  type TableDocument,
} from "./TableNode";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

function nodeProps(
  data: Record<string, unknown>,
  options: { selected?: boolean; width?: number; height?: number } = {},
): NodeProps<CanvasFlowNode> {
  return {
    id: "t1",
    data,
    selected: options.selected ?? false,
    ...(options.width === undefined ? {} : { width: options.width, height: options.height }),
  } as unknown as NodeProps<CanvasFlowNode>;
}

function tableElement(
  data: Record<string, unknown>,
  options: { selected?: boolean; width?: number; height?: number } = {},
): React.ReactElement {
  return (
    <ReactFlowProvider>
      <TableNode {...nodeProps(data, options)} />
    </ReactFlowProvider>
  );
}

function renderTableNode(
  data: Record<string, unknown>,
  options: { selected?: boolean; width?: number; height?: number } = {},
): ReturnType<typeof render> {
  return render(tableElement(data, options));
}

const EMPTY_DOC = JSON.stringify({
  version: 1,
  columns: [{ id: "c1", title: "文本", type: "text", visible: true, width: 200 }],
  rows: [],
});

const DOC_WITH_ROWS = JSON.stringify({
  version: 1,
  columns: [
    { id: "c1", title: "书名", type: "text", visible: true },
    { id: "c2", title: "评分", type: "number", visible: true },
    { id: "c3", title: "隐藏列", type: "text", visible: false },
  ],
  rows: [
    { cells: { c1: "思考快与慢", c2: 8.1 } },
    { cells: { c1: "原则", c2: 7.7 } },
  ],
});

const TABLE_PATH = ".stardust/tables/a.htable";

/** 外部写者改过之后盘上那份（P-321 用：与 `DOC_WITH_ROWS` 形状同、内容不同）。 */
const EXTERNAL_DOC = JSON.stringify({
  version: 1,
  columns: [
    { id: "c1", title: "书名", type: "text", visible: true },
    { id: "c2", title: "评分", type: "number", visible: true },
    { id: "c3", title: "隐藏列", type: "text", visible: false },
  ],
  rows: [
    { cells: { c1: "盘上外部改动", c2: 9.9 } },
    { cells: { c1: "原则", c2: 7.7 } },
  ],
});

beforeEach(() => {
  writeContent.mockResolvedValue({ ok: true, path: TABLE_PATH });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function flushAsync(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

/** 假时钟下的推进（P-321 那组用假时钟：防抖取消/触发都要精确到毫秒）。 */
async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function openEditorByButton(): Promise<void> {
  await act(async () => {
    screen.getByRole("button", { name: "全屏编辑" }).click();
    await Promise.resolve();
  });
}

async function closeEditor(): Promise<void> {
  await act(async () => {
    screen.getByTitle("关闭").click();
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("表格卡", () => {
  it("按 data.tablePath 读 `.htable`（走 I 族内容口），把列标题与行画上屏", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    renderTableNode({ tablePath: TABLE_PATH, title: "选品表" });

    expect(await screen.findByText("选品表")).toBeTruthy();
    await waitFor(() => expect(readContent).toHaveBeenCalledWith(TABLE_PATH));
    expect(await screen.findByText("书名")).toBeTruthy();
    expect(screen.getByText("思考快与慢")).toBeTruthy();
    expect(screen.getByText("原则")).toBeTruthy();
    // `visible: false` 的列不画（按可见性/宽度裁剪）。
    expect(screen.queryByText("隐藏列")).toBeNull();
  });

  it("空表：画表头 + 「暂无行」（`canvas.table.noRows` 那一格）", async () => {
    readContent.mockResolvedValue(EMPTY_DOC);
    renderTableNode({ tablePath: ".stardust/tables/b.htable" });
    expect(await screen.findByText("文本")).toBeTruthy();
    expect(screen.getByTestId("canvas-table-node-no-rows")).toBeTruthy();
  });

  it("没给 title：卡头用「未命名表格」（`canvas.table.untitled`）", async () => {
    readContent.mockResolvedValue(EMPTY_DOC);
    renderTableNode({ tablePath: ".stardust/tables/c.htable" });
    expect(await screen.findByText("无标题表格")).toBeTruthy();
  });

  it("data 里没有 tablePath：明说（不是静默空卡）", async () => {
    renderTableNode({ title: "空壳" });
    expect(await screen.findByText("没有表格文件（data.tablePath 缺席）")).toBeTruthy();
    expect(readContent).not.toHaveBeenCalled();
  });

  it("正文不是合法 .htable：**出声**（不静默、不当空表）", async () => {
    readContent.mockResolvedValue("{ 这不是 json");
    renderTableNode({ tablePath: ".stardust/tables/d.htable" });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("表格内容读不出来");
  });

  it("读失败：把后端 message 带上屏", async () => {
    readContent.mockRejectedValue(new Error("File not found: .stardust/tables/e.htable"));
    renderTableNode({ tablePath: ".stardust/tables/e.htable" });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("File not found");
  });

  it("★ 尺寸链②：RF 给的 width 落到卡根行内 style（不再 w-full＋minWidth）", () => {
    // 取一个**不等于** 350 的宽度：卡根若写死默认值也会绿，就钉不住"尺寸来自节点"。
    const CARD_WIDTH = 420;
    renderTableNode({ title: "选品表" }, { width: CARD_WIDTH, height: 240 });

    const root = screen.getByTestId("canvas-table-node");
    expect(root.style.width).toBe(`${CARD_WIDTH}px`);
    // 卡壳/卡框都是显式行内宽，**没有** w-full、
    // 也没有 min-width —— 留着 minWidth 会把小于 350 的盘上尺寸顶回去。
    expect(root.className).not.toMatch(/(?:^|\s)w-full(?:\s|$)/);
    expect(root.style.minWidth).toBe("");
  });

  it("行超出卡面：写「还有 N 行」（footer 溢出提示）", async () => {
    const many = JSON.stringify({
      version: 1,
      columns: [{ id: "c1", title: "列", type: "text", visible: true }],
      rows: Array.from({ length: 8 }, (_, index) => ({ cells: { c1: `行${index}` } })),
    });
    readContent.mockResolvedValue(many);
    renderTableNode({ tablePath: ".stardust/tables/f.htable" });
    expect(await screen.findByText("还有 3 行")).toBeTruthy();
  });
});

describe("表格卡 · P-269 连线与选中浮条", () => {
  it("★ 左右各一个 Handle（左 target / 右 source）——表格节点能被连线", async () => {
    readContent.mockResolvedValue(EMPTY_DOC);
    const { container } = renderTableNode({ tablePath: TABLE_PATH });
    await screen.findByText("文本");

    const handles = container.querySelectorAll(".react-flow__handle");
    expect(handles).toHaveLength(2);
    const left = container.querySelector(".react-flow__handle-left");
    const right = container.querySelector(".react-flow__handle-right");
    expect(left).toHaveClass("target");
    expect(right).toHaveClass("source");
  });

  it("选中后浮条有「全屏编辑」（`canvas.fullscreenEdit`）", async () => {
    readContent.mockResolvedValue(EMPTY_DOC);
    renderTableNode({ tablePath: TABLE_PATH }, { selected: true });
    await screen.findByText("文本");

    expect(screen.getByTestId("canvas-table-node-toolbar")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "全屏编辑" })).toBeEnabled();
  });

  it("没选中 ⇒ 浮条不露出", async () => {
    readContent.mockResolvedValue(EMPTY_DOC);
    renderTableNode({ tablePath: TABLE_PATH }, { selected: false });
    await screen.findByText("文本");

    expect(screen.queryByTestId("canvas-table-node-toolbar")).toBeNull();
    expect(screen.queryByRole("button", { name: "全屏编辑" })).toBeNull();
  });

  it("读取没完成时浮条钮不可点（双击闸 `if (!loaded) return`）", async () => {
    readContent.mockReturnValue(new Promise<string>(() => {}));
    renderTableNode({ tablePath: TABLE_PATH }, { selected: true });

    expect(screen.getByRole("button", { name: "全屏编辑" })).toBeDisabled();
  });
});

describe("表格卡 · P-269 大浮层编辑器", () => {
  it("双击卡面开编辑器：role=dialog、标题栏有 ×（关闭）", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    renderTableNode({ tablePath: TABLE_PATH, title: "选品表" });
    await screen.findByText("思考快与慢");

    await act(async () => {
      screen
        .getByTestId("canvas-table-node-body")
        .dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
      await Promise.resolve();
    });

    expect(screen.getByRole("dialog")).toHaveAttribute("aria-label", "表格编辑");
    expect(screen.getByTestId("canvas-table-editor")).toBeInTheDocument();
    expect(screen.getByTitle("关闭")).toBeInTheDocument();
    // 打开时焦点必须在编辑器内（TableEditor 的焦点陷阱已给 initialFocus）。
    await waitFor(() =>
      expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(true),
    );
  });

  it("★ 单元格能改：改一格 → 关闭即落盘，卡面预览跟着变", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
    await screen.findByText("思考快与慢");

    await openEditorByButton();
    await act(async () => {
      fireEvent.change(screen.getByLabelText("书名 第 1 行"), {
        target: { value: "思考，快与慢" },
      });
    });
    await closeEditor();

    expect(writeContent).toHaveBeenCalledTimes(1);
    const request = writeContent.mock.calls[0][0];
    expect(request.path).toBe(TABLE_PATH);
    const saved = JSON.parse(request.content) as TableDocument;
    expect(saved.rows[0].cells?.c1).toBe("思考，快与慢");
    // 卡面预览读的是同一份 document state，不用等重读。
    expect(screen.getByText("思考，快与慢")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("添加行 / 添加列：保存正文里各多一行一列", async () => {
    readContent.mockResolvedValue(EMPTY_DOC);
    renderTableNode({ tablePath: TABLE_PATH }, { selected: true });
    await screen.findByText("文本");

    await openEditorByButton();
    await act(async () => {
      screen.getByRole("button", { name: "添加行" }).click();
    });
    await act(async () => {
      screen.getByRole("button", { name: "添加列" }).click();
    });
    await closeEditor();

    const saved = JSON.parse(writeContent.mock.calls[0][0].content) as TableDocument;
    expect(saved.rows).toHaveLength(1);
    expect(saved.columns).toHaveLength(2);
  });

  it("改列标题：保存正文里列标题跟着变", async () => {
    readContent.mockResolvedValue(EMPTY_DOC);
    renderTableNode({ tablePath: TABLE_PATH }, { selected: true });
    await screen.findByText("文本");

    await openEditorByButton();
    await act(async () => {
      fireEvent.change(screen.getByLabelText("第 1 列标题"), {
        target: { value: "书目" },
      });
    });
    await closeEditor();

    const saved = JSON.parse(writeContent.mock.calls[0][0].content) as TableDocument;
    expect(saved.columns[0].title).toBe("书目");
  });

  it("打开就关、一个字都没改 ⇒ 不写盘（不做无意义的覆盖）", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    renderTableNode({ tablePath: TABLE_PATH }, { selected: true });
    await screen.findByText("思考快与慢");

    await openEditorByButton();
    await closeEditor();

    expect(writeContent).not.toHaveBeenCalled();
  });

  it("写失败：编辑器里出声；关掉编辑器后卡面仍挂 alert（不静默）", async () => {
    writeContent.mockRejectedValueOnce(new Error("磁盘满了"));
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    renderTableNode({ tablePath: TABLE_PATH }, { selected: true });
    await screen.findByText("思考快与慢");

    await openEditorByButton();
    await act(async () => {
      fireEvent.change(screen.getByLabelText("书名 第 1 行"), {
        target: { value: "改不动" },
      });
    });
    await closeEditor();
    await flushAsync();

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("保存失败");
    expect(alert.textContent).toContain("磁盘满了");
  });

  it("★ 删行 / 删列：点行尾/表头删除钮 ⇒ 保存正文各少一条，孤儿键清掉", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
    await screen.findByText("思考快与慢");

    await openEditorByButton();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "删除第 1 行" }));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "删除第 1 列" }));
    });
    await closeEditor();

    expect(writeContent).toHaveBeenCalledTimes(1);
    const saved = JSON.parse(writeContent.mock.calls[0][0].content) as TableDocument;
    expect(saved.rows).toHaveLength(1);
    expect(saved.rows[0].cells?.c2).toBe(7.7);
    expect(saved.rows[0].cells?.c1).toBeUndefined();
    expect(saved.columns.map((column) => column.id)).toEqual(["c2", "c3"]);
  });

  it("★ 防抖落盘：窗口内不写、窗口后只写一次（写的是最新值）", async () => {
    vi.useFakeTimers();
    try {
      readContent.mockResolvedValue(DOC_WITH_ROWS);
      renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
      await flushAsync();

      await openEditorByButton();
      await act(async () => {
        fireEvent.change(screen.getByLabelText("书名 第 1 行"), {
          target: { value: "第一笔" },
        });
      });
      await act(async () => {
        fireEvent.change(screen.getByLabelText("书名 第 1 行"), {
          target: { value: "第二笔" },
        });
      });

      await advance(TABLE_SAVE_DEBOUNCE_MS - 1);
      expect(writeContent).not.toHaveBeenCalled();

      await advance(1);
      await flushAsync();
      expect(writeContent).toHaveBeenCalledTimes(1);
      const saved = JSON.parse(writeContent.mock.calls[0][0].content) as TableDocument;
      expect(saved.rows[0].cells?.c1).toBe("第二笔");
    } finally {
      vi.useRealTimers();
    }
  });
});

/** P-321（e1 复核 P-268/269 时立）：`tableRevision` 前进触发重读时，**不许静默覆盖**
 *  本地未落盘改动。判据两条：① 有未保存改动 ⇒ 非覆盖分支（保留本地＋明确冲突提示）；
 *  ② 用例证明走了这条分支（不是"当前行为看起来对"）。
 *
 *  Why 用假时钟：冲突分支要钉"防抖被取消 / 冲突期间再改也不自动写盘"，
 *  真时钟要么等 600ms、要么在 CI 上抖。 */
describe("表格卡 · P-321 外部 revision 前进时不覆盖本地未保存改动", () => {
  /** 建 → 开编辑器 → 改一格 → 外部 revision 前进（重读回 EXTERNAL_DOC）。 */
  async function arrangeConflict(): Promise<{
    view: ReturnType<typeof render>;
    editorBanner: () => HTMLElement;
  }> {
    readContent.mockReset();
    readContent.mockResolvedValueOnce(DOC_WITH_ROWS).mockResolvedValueOnce(EXTERNAL_DOC);
    const view = renderTableNode(
      { tablePath: TABLE_PATH, title: "选品表", tableRevision: 1 },
      { selected: true },
    );
    await flushAsync();

    await openEditorByButton();
    await act(async () => {
      fireEvent.change(screen.getByLabelText("书名 第 1 行"), {
        target: { value: "本地改动" },
      });
    });

    view.rerender(
      tableElement({ tablePath: TABLE_PATH, title: "选品表", tableRevision: 2 }, { selected: true }),
    );
    await flushAsync();

    return {
      view,
      editorBanner: () => screen.getByTestId("canvas-table-editor-conflict"),
    };
  }

  it("★ ① 不覆盖：冲突提示上屏、编辑器里仍是本地值、盘上值不出现；防抖那一发也不许写", async () => {
    vi.useFakeTimers();
    try {
      const { editorBanner } = await arrangeConflict();

      expect(editorBanner().textContent).toContain("在别处被修改");
      expect(screen.getByLabelText("书名 第 1 行")).toHaveValue("本地改动");
      expect(screen.queryByText("盘上外部改动")).toBeNull();

      // 若实现仍按旧路重读覆盖，这里会写出一发"盘上那份"或"本地那份"——两种都算静默。
      await advance(TABLE_SAVE_DEBOUNCE_MS + 100);
      expect(writeContent).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("★ 冲突期间继续改也不自动写盘；选「保留我的改动」⇒ 只写一次、写的是最新本地值", async () => {
    vi.useFakeTimers();
    try {
      const { editorBanner } = await arrangeConflict();

      await act(async () => {
        fireEvent.change(screen.getByLabelText("书名 第 1 行"), {
          target: { value: "冲突中的第二笔" },
        });
      });
      await advance(TABLE_SAVE_DEBOUNCE_MS * 2);
      expect(writeContent).not.toHaveBeenCalled();

      await act(async () => {
        within(editorBanner())
          .getByRole("button", { name: "保留我的改动（覆盖盘上）" })
          .click();
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(writeContent).toHaveBeenCalledTimes(1);
      const saved = JSON.parse(writeContent.mock.calls[0][0].content) as TableDocument;
      expect(saved.rows[0].cells?.c1).toBe("冲突中的第二笔");
      expect(screen.queryByTestId("canvas-table-editor-conflict")).toBeNull();
      expect(screen.getByText("冲突中的第二笔")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("★ 选「用盘上的版本」⇒ 丢掉本地改动、套用盘上那份，且不写盘", async () => {
    vi.useFakeTimers();
    try {
      const { editorBanner } = await arrangeConflict();

      await act(async () => {
        within(editorBanner())
          .getByRole("button", { name: "用盘上的版本（丢弃我的改动）" })
          .click();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(screen.getByLabelText("书名 第 1 行")).toHaveValue("盘上外部改动");
      expect(screen.queryByTestId("canvas-table-editor-conflict")).toBeNull();
      expect(screen.getByText("盘上外部改动")).toBeInTheDocument();
      expect(writeContent).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("★ 冲突未决时直接关编辑器 ⇒ 也不写盘；冲突提示留在卡面上等显式处理", async () => {
    vi.useFakeTimers();
    try {
      await arrangeConflict();

      await closeEditor();

      // 关闭路径会 `flushSave()`——冲突闸必须在那一层也挡住（只挡防抖不够）。
      expect(writeContent).not.toHaveBeenCalled();
      expect(screen.queryByTestId("canvas-table-editor-conflict")).toBeNull();
      expect(screen.getByTestId("canvas-table-node-conflict")).toBeInTheDocument();
      await advance(TABLE_SAVE_DEBOUNCE_MS * 2);
      expect(writeContent).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("对照：外部 revision 前进但本地**没有**未保存改动 ⇒ 正常套用盘上版本（不误报冲突）", async () => {
    vi.useFakeTimers();
    try {
      readContent.mockReset();
      readContent.mockResolvedValueOnce(DOC_WITH_ROWS).mockResolvedValueOnce(EXTERNAL_DOC);
      const view = renderTableNode({ tablePath: TABLE_PATH, tableRevision: 1 });
      await flushAsync();

      view.rerender(tableElement({ tablePath: TABLE_PATH, tableRevision: 2 }));
      await flushAsync();

      expect(screen.queryByTestId("canvas-table-node-conflict")).toBeNull();
      expect(screen.getByText("盘上外部改动")).toBeInTheDocument();
      expect(writeContent).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

/** P-418（2026-11-04）：防抖窗口内的**最后一笔**不能被硬刷新/关页/组件卸载吞掉。
 *
 * 实测缺陷（P-269 回执）：编辑单元格后**不关浮层**、600ms 内硬刷新——最后一笔
 *（含刚加的行）不落盘；卸载只 `clearSaveTimer` 不冲刷，全文也没有 `pagehide` 出口。
 *
 * 判据四条：
 * ① 防抖没到点就 `pagehide` ⇒ 同一保存出口上必须看到这一发，内容是最后一笔；
 * ② 防抖没到点就卸载组件（删节点/重载画布）⇒ 同上；
 * ③ 没有未保存改动 ⇒ `pagehide`/卸载都不写（不把干净表写脏）；
 * ④ `pagehide` 与卸载连着来（同一次离开）⇒ 同一笔只写一次（不重复保存）。
 */
describe("表格卡 · P-418 离开页面/卸载时冲刷防抖里的最后一笔", () => {
  async function editFirstCellWithoutClosing(value: string): Promise<void> {
    await openEditorByButton();
    await act(async () => {
      fireEvent.change(screen.getByLabelText("书名 第 1 行"), { target: { value } });
    });
  }

  it("★ ① 防抖未到点就 pagehide ⇒ 立刻写一发（内容是最后一笔）", async () => {
    vi.useFakeTimers();
    try {
      readContent.mockResolvedValue(DOC_WITH_ROWS);
      renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
      await flushAsync();
      await editFirstCellWithoutClosing("最后一笔");

      // 先证明"防抖没到点、正常路径确实还没写"——否则下面那一发分不清是谁发的。
      await advance(TABLE_SAVE_DEBOUNCE_MS - 1);
      expect(writeContent).not.toHaveBeenCalled();

      await act(async () => {
        window.dispatchEvent(new Event("pagehide"));
        await Promise.resolve();
      });
      await flushAsync();

      expect(writeContent).toHaveBeenCalledTimes(1);
      const saved = JSON.parse(writeContent.mock.calls[0][0].content) as TableDocument;
      expect(saved.rows[0].cells?.c1).toBe("最后一笔");
    } finally {
      vi.useRealTimers();
    }
  });

  it("★ ② 防抖未到点就卸载组件（删节点/重载画布）⇒ 立刻写一发", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    const view = renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
    await screen.findByText("思考快与慢");
    await editFirstCellWithoutClosing("卸载前最后一笔");

    expect(writeContent).not.toHaveBeenCalled();
    view.unmount();
    await flushAsync();

    expect(writeContent).toHaveBeenCalledTimes(1);
    const saved = JSON.parse(writeContent.mock.calls[0][0].content) as TableDocument;
    expect(saved.rows[0].cells?.c1).toBe("卸载前最后一笔");
  });

  it("★ ③ 对照：没有未保存改动就 pagehide/卸载 ⇒ 不写（不把干净表写脏）", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    const view = renderTableNode({ tablePath: TABLE_PATH }, { selected: true });
    await screen.findByText("思考快与慢");

    await act(async () => {
      window.dispatchEvent(new Event("pagehide"));
      await Promise.resolve();
    });
    view.unmount();
    await flushAsync();

    expect(writeContent).not.toHaveBeenCalled();
  });

  it("★ ④ 同一次离开：pagehide 之后组件卸载 ⇒ 同一笔只写一次（不重复保存）", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    const view = renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
    await screen.findByText("思考快与慢");
    await editFirstCellWithoutClosing("只该写一次");

    await act(async () => {
      window.dispatchEvent(new Event("pagehide"));
      await Promise.resolve();
    });
    await flushAsync();
    view.unmount();
    await flushAsync();

    expect(writeContent).toHaveBeenCalledTimes(1);
  });

  it("★ ⑤ 离开页面那一发必须带 keepalive:true（普通 fetch 在 unload 会被中止）", async () => {
    vi.useFakeTimers();
    try {
      readContent.mockResolvedValue(DOC_WITH_ROWS);
      renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
      await flushAsync();
      await editFirstCellWithoutClosing("keepalive 末笔");

      await advance(TABLE_SAVE_DEBOUNCE_MS - 1);
      expect(writeContent).not.toHaveBeenCalled();

      await act(async () => {
        window.dispatchEvent(new Event("pagehide"));
        await Promise.resolve();
      });
      await flushAsync();

      expect(writeContent).toHaveBeenCalledTimes(1);
      expect(writeContent.mock.calls[0][0].keepalive).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("★ ⑥ pagehide 后不 await、立刻卸载 ⇒ 同一笔只写一次", async () => {
    readContent.mockResolvedValue(DOC_WITH_ROWS);
    let releaseWrite: (() => void) | null = null;
    writeContent.mockImplementation(
      () =>
        new Promise((resolve) => {
          releaseWrite = () => resolve({ ok: true, path: TABLE_PATH });
        }),
    );
    try {
      const view = renderTableNode({ tablePath: TABLE_PATH, title: "选品表" }, { selected: true });
      await screen.findByText("思考快与慢");
      await editFirstCellWithoutClosing("去重次序末笔");

      // 关键次序：pagehide 的 writeContent 还悬着（.then 没推基线），立刻卸载。
      act(() => {
        window.dispatchEvent(new Event("pagehide"));
      });
      view.unmount();
      await flushAsync();

      expect(writeContent).toHaveBeenCalledTimes(1);
      // Why 显式断言：赋值发生在 Promise 构造器的闭包里，TS 控制流看不见，
      // 调用点会把 `releaseWrite` 收窄成 `null`（进而 `.?.()` 成了 `never`）。
      // 收窄回声明类型后调用，测试语义不变（有 pending 写入才放行）。
      const releasePendingWrite = releaseWrite as (() => void) | null;
      releasePendingWrite?.();
      await flushAsync();
    } finally {
      writeContent.mockReset();
      writeContent.mockResolvedValue({ ok: true, path: TABLE_PATH });
    }
  });
});

describe("纯件", () => {
  it("parseTableDocument：坏形状回 null（非对象 / columns 不是数组）", () => {
    expect(parseTableDocument("[]")).toBeNull();
    expect(parseTableDocument('{"rows":[]}')).toBeNull();
    expect(parseTableDocument("不是 json")).toBeNull();
  });

  it("parseTableDocument：列/行里非对象的项丢掉，其余保留", () => {
    const doc = parseTableDocument('{"columns":[{"id":"c1"},null,3],"rows":[{},null]}');
    expect(doc?.columns).toHaveLength(1);
    expect(doc?.rows).toHaveLength(1);
  });

  it("cellTextOf：字符串/数字/布尔给出文本，对象与缺席给空串", () => {
    const row = { cells: { c1: "x", c2: 2, c3: true, c4: { a: 1 } } };
    expect(cellTextOf(row, { id: "c1" }, 0)).toBe("x");
    expect(cellTextOf(row, { id: "c2" }, 1)).toBe("2");
    expect(cellTextOf(row, { id: "c3" }, 2)).toBe("true");
    expect(cellTextOf(row, { id: "c4" }, 3)).toBe("");
    expect(cellTextOf(row, { id: "nope" }, 4)).toBe("");
  });

  it("visibleTableColumns：`visible: false` 不进来；没有该键的默认可见", () => {
    const columns = visibleTableColumns({
      columns: [{ id: "a" }, { id: "b", visible: false }, { id: "c", visible: true }],
      rows: [],
    });
    expect(columns.map((column) => column.id)).toEqual(["a", "c"]);
  });
});
