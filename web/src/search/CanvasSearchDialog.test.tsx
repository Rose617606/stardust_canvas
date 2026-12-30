import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { CanvasSearchDialog, type SearchCloseMethod } from "./CanvasSearchDialog";
import {
  buildCanvasResult,
  buildDefaultGroups,
  buildFileResult,
  buildHubProjectResults,
  buildStaticResults,
  type ResultGroup,
  type SearchResult,
} from "./searchResults";
import { SearchLegError } from "./searchLegs";
import type { ProjectRow } from "../projects/projectConstants";

// jsdom 垫片：它没实现 `scrollIntoView`。这是**环境**缺失，不是被测对象的替身
// ——被测的对话框照走真代码，滚动那一刻真被调到（下面有一条断言钉它）。
const scrollIntoViewSpy = vi.fn();
Element.prototype.scrollIntoView = scrollIntoViewSpy;

const CANVAS_RESULTS: SearchResult[] = [
  buildCanvasResult({
    id: "n-alpha",
    type: "text",
    name: "甲笔记",
    promptSnippet: "有关量子计算",
    matchedField: "name",
  }),
  buildCanvasResult({ id: "n-beta", type: "image", name: "乙图片", matchedField: "name" }),
  buildCanvasResult({ id: "n-gamma", type: "group" }),
];

const FILE_RESULTS: SearchResult[] = [
  buildFileResult({ name: "素材图.png", path: "assets/素材图.png", kind: "image" }),
];

function projectRow(overrides: Partial<ProjectRow> = {}): ProjectRow {
  return {
    name: "海外带货",
    dir: "D:\proj\海外带货",
    canvasPath: "D:\proj\海外带货\canvas.json",
    isCurrent: false,
    updatedAt: 1_700_000_000_000,
    createdAt: 1_690_000_000_000,
    ...overrides,
  };
}

/** 一整套"项目 ＋ 快捷操作"夹具（本包两类的真结果，走真 `build*`，不是手搓形状）。 */
const LOCAL_RESULTS: SearchResult[] = [
  ...buildHubProjectResults([projectRow({ name: "海外带货" })], "海外"),
  ...buildStaticResults("设置"),
  // 再带一条**动作是 `query`** 的（`help:model`，搜索框会话族打包产物中逐字 `id: "help:model",` … `action: { type: "query", query: "model" }`（末行无逗号，沿用原文））——那一条的点击路径与其余全不同。
  ...buildStaticResults("模型"),
];

interface Harness {
  runSearch: ReturnType<typeof vi.fn>;
  close: ReturnType<typeof vi.fn>;
  navigate: ReturnType<typeof vi.fn>;
  openFile: ReturnType<typeof vi.fn>;
  execute: ReturnType<typeof vi.fn>;
  lastCloseMethod(): SearchCloseMethod | undefined;
}

/** `executeResult` ＝ 动作层那条回调的返回值（给 `false` 咬"别关面"那一格）。 */
function renderDialog(results: SearchResult[] = CANVAS_RESULTS, executeResult?: boolean): Harness {
  const runSearch = vi.fn(async () => results);
  const close = vi.fn();
  const navigate = vi.fn();
  const openFile = vi.fn();
  const execute = vi.fn((_result: SearchResult) => executeResult);
  render(
    <CanvasSearchDialog
      runSearch={runSearch}
      onClose={(method) => close(method)}
      onNavigateNode={(nodeId) => navigate(nodeId)}
      onNavigateFile={(result) => openFile(result)}
      onExecuteAction={(result) => execute(result)}
    />,
  );
  return {
    runSearch,
    close,
    navigate,
    openFile,
    execute,
    lastCloseMethod: () => close.mock.calls[0]?.[0],
  };
}

function input(): HTMLInputElement {
  return screen.getByLabelText("全局搜索") as HTMLInputElement;
}

async function type(text: string): Promise<void> {
  fireEvent.change(input(), { target: { value: text } });
  // 防抖 200ms（SEARCH_DEBOUNCE_MS），等它落地。
  await waitFor(() => expect(screen.queryByText("搜索中")).not.toBeInTheDocument());
}

/** P-313：点顶层分组页签（全部／内容／资产／动作）。 */
function clickGroup(name: string): void {
  fireEvent.click(screen.getByRole("button", { name }));
}

/** P-313：在分组内的下拉里换子筛。 */
function chooseScope(value: string): void {
  fireEvent.change(screen.getByLabelText("筛选范围"), { target: { value } });
}

describe("CanvasSearchDialog", () => {
  beforeEach(() => {
    scrollIntoViewSpy.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("刚打开：输入框有焦点、还没有结果、也没发过请求（搜索框会话族打包产物中逐字 `setQuery(\"\");` ／ `requestAnimationFrame(() => inputRef.current?.focus());`）", async () => {
    const harness = renderDialog();

    // 聚焦在 `requestAnimationFrame` 里（就是 `requestAnimationFrame(() => inputRef...focus())`，
    // 搜索框会话族打包产物中逐字 `requestAnimationFrame(() => inputRef.current?.focus());`），所以这一条要等一帧。
    await waitFor(() => expect(input()).toHaveFocus());
    expect(input().value).toBe("");
    expect(harness.runSearch).not.toHaveBeenCalled();
    expect(screen.getByRole("listbox", { name: "搜索结果" })).toBeInTheDocument();
  });

  it("敲字之后按目录出结果：标题用 name、副标题用 promptSnippet（搜索框会话族打包产物中逐字 `title: match.name ?? match.id,` ／ `subtitle: match.promptSnippet,`）", async () => {
    renderDialog();

    await type("甲");

    expect(await screen.findByText("甲笔记")).toBeInTheDocument();
    expect(screen.getByText("有关量子计算")).toBeInTheDocument();
    expect(screen.getByText("画布节点")).toBeInTheDocument();
  });

  it("空查询一个请求都不发（后端对空 query 回 400，客户端这道闸是契约的另一半）", async () => {
    const harness = renderDialog();

    fireEvent.change(input(), { target: { value: "   " } });
    await new Promise((resolve) => setTimeout(resolve, 300));

    expect(harness.runSearch).not.toHaveBeenCalled();
  });

  it("没有 name 的命中用 id 兜底（`match.name ?? match.id`，搜索框会话族打包产物中可搜）", async () => {
    renderDialog([buildCanvasResult({ id: "n-gamma", type: "group" })]);

    await type("丙");

    expect(await screen.findByText("n-gamma")).toBeInTheDocument();
  });

  it("↑↓ 移动选中项，下行夹到末条、上行夹到首条（搜索框会话族打包产物中逐字 `case \"ArrowDown\":` ／ `Math.min(index + 1, flatResults.length - 1)` ／ `Math.max(index - 1, 0)`）", async () => {
    renderDialog();
    await type("甲");
    await screen.findByText("甲笔记");

    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(3);
    expect(options[0]).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(input(), { key: "ArrowDown" });
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(input(), { key: "ArrowDown" });
    fireEvent.keyDown(input(), { key: "ArrowDown" });
    fireEvent.keyDown(input(), { key: "ArrowDown" });
    expect(screen.getAllByRole("option")[2]).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(input(), { key: "ArrowUp" });
    expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
  });

  it("选中项真的被滚进视野（搜索框会话族打包产物中逐字 `el?.scrollIntoView({ block: \"nearest\" });`）", async () => {
    renderDialog();
    await type("甲");
    await screen.findByText("甲笔记");

    scrollIntoViewSpy.mockClear();
    fireEvent.keyDown(input(), { key: "ArrowDown" });

    expect(scrollIntoViewSpy).toHaveBeenCalledWith({ block: "nearest" });
  });

  it("Enter 选中：先关（reason=select）、再导航到那个节点（搜索框会话族打包产物中逐字 `closeWithReason(\"select\");` ／ `onNavigateCanvasNode?.(result);`）", async () => {
    const harness = renderDialog();
    await type("甲");
    await screen.findByText("甲笔记");

    fireEvent.keyDown(input(), { key: "Enter" });

    expect(harness.navigate).toHaveBeenCalledWith("n-alpha");
    expect(harness.lastCloseMethod()).toBe("select");
  });

  it("点第二条就把第二条的 id 交出去（不是永远第一条）", async () => {
    const harness = renderDialog();
    await type("甲");
    await screen.findByText("甲笔记");

    fireEvent.click(screen.getAllByRole("option")[1]);

    expect(harness.navigate).toHaveBeenCalledWith("n-beta");
  });

  it("Esc 关，reason=keyboard（搜索框会话族打包产物中逐字 `case \"Escape\":` ／ `closeWithReason(\"keyboard\");`）", async () => {
    const harness = renderDialog();
    await type("甲");

    fireEvent.keyDown(input(), { key: "Escape" });

    expect(harness.lastCloseMethod()).toBe("keyboard");
    expect(harness.navigate).not.toHaveBeenCalled();
  });

  it("搜不到时给带关键词的空态（空态模板 `“{{query}}”没有搜到相关内容`）", async () => {
    renderDialog([]);

    await type("不存在的东西");

    expect(await screen.findByText("“不存在的东西”没有搜到相关内容")).toBeInTheDocument();
  });

  it("文件结果进「文件」组：标题＝name、副标题＝path（搜索框会话族打包产物中逐字拆开：`title: item.name,` ／ `subtitle: item.path,`）", async () => {
    renderDialog(FILE_RESULTS);

    await type("素材");

    expect(await screen.findByText("素材图.png")).toBeInTheDocument();
    expect(screen.getByText("assets/素材图.png")).toBeInTheDocument();
    // 组标题（cmdk 的 heading 锚）＋ 行尾类型标签各一枚「文件」——两处都从语言包取。
    expect(screen.getByText("文件", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
    expect(screen.getByText("文件", { selector: "span" })).toBeInTheDocument();
  });

  it("文件组排在画布节点组**之前**（CATEGORY_ORDER，搜索框会话族打包产物中逐字 `const CATEGORY_ORDER = [`）", async () => {
    renderDialog([...FILE_RESULTS, ...CANVAS_RESULTS]);

    await type("图");

    // 行尾序号是**平铺序**（搜索框会话族打包产物中逐字 `"data-action-ui-id": ` ＋ 模板串 `global-search.result.${result.category}.${currentIndex}`，本注简写作 `global-search.result.${category}.${currentIndex}` 的 rank），
    // 所以第二个 option 的 canvas 序号从 1 起——次序本身由 category 段的话说得清。
    const options = screen.getAllByRole("option");
    expect(options[0]).toHaveAttribute("data-action-ui-id", "global-search.result.file.0");
    expect(options[1]).toHaveAttribute("data-action-ui-id", "global-search.result.canvas.1");
  });

  it("★ 结果行显式选了 `box-border`（真机抓过的溢出：本仓无 preflight，见下方读数）", async () => {
    renderDialog(FILE_RESULTS);
    await type("素材");
    await screen.findByText("素材图.png");

    const row = screen.getAllByRole("option")[0];
    expect(row.className).toContain("box-border");
    // 证据是真机读数（2026-10-14，5330 真 Chrome，交付报告第 5/6 栏）：
    // 加 `box-border` 前 —— 行 border-box 642px（内容盒 616＋左右 padding 24＋左边条 2），
    // 比父级 `[cmdk-group-items]`（632px）宽 10px，行尾 meta 的右缘 1042 越过对话框内容盒右缘 1040
    // ⇒ **末尾 2px 被裁**（截图里「刚刚 · 文件」贴着边框）；加 `box-border` 后 —— 行 616px、
    // meta 右缘 1036，左右各留 16px。同类先例＝`canvas/CardDurationControl.tsx:239` 那条注释。
  });

  it("点文件结果：先关（reason=select）、再交给 onNavigateFile（搜索框会话族打包产物中逐字 `closeWithReason(\"select\");` ／ `onNavigateFile?.(result);`）", async () => {
    const harness = renderDialog(FILE_RESULTS);
    await type("素材");
    await screen.findByText("素材图.png");

    fireEvent.click(screen.getByRole("option"));

    expect(harness.openFile).toHaveBeenCalledWith(FILE_RESULTS[0]);
    expect(harness.navigate).not.toHaveBeenCalled();
    expect(harness.lastCloseMethod()).toBe("select");
  });

  it("Enter 落在文件结果上同样走 onNavigateFile（按 category 分派，搜索框会话族打包产物中逐字 `switch (result.category) {` ／ `case \"file\":`）", async () => {
    const harness = renderDialog([...FILE_RESULTS, ...CANVAS_RESULTS]);
    await type("素材");
    await screen.findByText("素材图.png");

    fireEvent.keyDown(input(), { key: "Enter" });

    expect(harness.openFile).toHaveBeenCalledWith(FILE_RESULTS[0]);
  });

  it("★ P-313 顶层只有 4 个分组页签（全部／内容／资产／动作），「快捷操作」页签已撤", async () => {
    renderDialog();
    await type("甲");
    await screen.findByText("甲笔记");

    for (const name of ["全部", "内容", "资产", "动作"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    expect(screen.queryByRole("button", { name: "快捷操作" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "图片" })).not.toBeInTheDocument();
    // 「全部」组没有子筛下拉。
    expect(screen.queryByLabelText("筛选范围")).not.toBeInTheDocument();
  });

  it("媒体子筛同时收画布与文件两类（内容组 → 图片；搜索框会话族打包产物中逐字 `return (result.category === \"canvas\" || result.category === \"file\") && inferResultMediaFilter(result) === filter;`）", async () => {
    renderDialog([...FILE_RESULTS, ...CANVAS_RESULTS]);
    await type("图");
    await screen.findByText("素材图.png");

    clickGroup("内容");
    chooseScope("image");

    expect(screen.getByText("素材图.png")).toBeInTheDocument();
    expect(screen.getByText("乙图片")).toBeInTheDocument();
    expect(screen.queryByText("甲笔记")).not.toBeInTheDocument();
  });

  it("「文件资产」子筛只留文件（资产组 → 文件资产；搜索框会话族打包产物中逐字 `case \"all\":` ／ `return true;` ／ `case \"file\":` ／ `return result.category === filter;`）", async () => {
    renderDialog([...FILE_RESULTS, ...CANVAS_RESULTS]);
    await type("素材");
    await screen.findByText("素材图.png");

    clickGroup("资产");
    chooseScope("file");

    expect(screen.getByText("素材图.png")).toBeInTheDocument();
    expect(screen.queryByText("甲笔记")).not.toBeInTheDocument();
  });

  it("子筛按媒体类型收窄，回「全部」组恢复（搜索框会话族打包产物中逐字 `function resultMatchesPrimaryFilter(result, filter) {`）", async () => {
    renderDialog();
    await type("甲");
    await screen.findByText("甲笔记");

    clickGroup("内容");
    chooseScope("image");

    expect(screen.queryByText("甲笔记")).not.toBeInTheDocument();
    expect(screen.getByText("乙图片")).toBeInTheDocument();

    clickGroup("全部");
    expect(screen.getByText("甲笔记")).toBeInTheDocument();
  });

  it("★ 选中分组页签走墨黑、不走橙（MASTER 五「橙只许小面积信号」＋ 同节「过滤 Tab 选中橙字作废」）", async () => {
    renderDialog();
    await type("甲");
    await screen.findByText("甲笔记");

    // 按整词比对（不用 `toContain` 包子串）：未选中那档带 `hover:text-foreground`，
    // 子串断言会在那一档上假过。
    const active = screen.getByRole("button", { name: "全部" }).className.split(/\s+/);
    const inactive = screen.getByRole("button", { name: "内容" }).className.split(/\s+/);

    expect(active).toContain("text-foreground");
    expect(active).toContain("border-foreground");
    expect(active).not.toContain("text-accent");
    expect(active).not.toContain("border-accent");
    // 未选中那档不动。
    expect(inactive).toContain("text-muted-foreground");
    expect(inactive).toContain("border-transparent");
  });

  it("搜索失败时报错而不是装作没结果（**登记偏离**，见 canvasSearchClient.ts 头部）", async () => {
    const runSearch = vi.fn(async () => {
      throw new Error("query must be a non-empty string");
    });
    render(
      <CanvasSearchDialog
        runSearch={runSearch}
        onClose={vi.fn()}
        onNavigateNode={vi.fn()}
        onNavigateFile={vi.fn()}
      />,
    );

    await type("甲");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "搜索失败：query must be a non-empty string",
    );
    // 错误态下不再画空态（"搜不到"与"搜坏了"是两件事）
    expect(screen.queryByText(/没有找到/)).not.toBeInTheDocument();
  });

  it("★ 某一路挂时点明是哪一路：错误条＝「搜索失败（文件搜索）：HTTP 500」（不然用户不知道修哪儿）", async () => {
    const runSearch = vi.fn(async () => {
      throw new SearchLegError("files", new Error("HTTP 500"));
    });
    render(
      <CanvasSearchDialog
        runSearch={runSearch}
        onClose={vi.fn()}
        onNavigateNode={vi.fn()}
        onNavigateFile={vi.fn()}
      />,
    );

    await type("甲");

    expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败（文件搜索）：HTTP 500");
  });

  it("底栏三个键位说明用语言包的词（逐字 `\"globalSearch.close\": \"关闭\",` ／ `\"globalSearch.navigate\": \"导航\",` ／ `\"globalSearch.open\": \"打开\",`）", () => {
    renderDialog();

    expect(screen.getByText("导航")).toBeInTheDocument();
    expect(screen.getByText("打开")).toBeInTheDocument();
    expect(screen.getByText("关闭")).toBeInTheDocument();
  });
});

// ── 本包：项目 ＋ 快捷操作两类（动作分派 ＋ 两个新页签）────────────────────

describe("CanvasSearchDialog · 动作分派（`handleSelect` 的三条路，搜索框会话族打包产物中可搜）", () => {
  beforeEach(() => {
    scrollIntoViewSpy.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("项目结果进「项目」组，行尾类型标签取语言包的「项目」", async () => {
    renderDialog(LOCAL_RESULTS);

    await type("海外");

    expect(await screen.findByText("海外带货")).toBeInTheDocument();
    expect(screen.getByText("项目", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
  });

  it("点项目结果 → 走**动作层**（不是画布/文件那两条出口），并带 action 原样过去", async () => {
    const harness = renderDialog(LOCAL_RESULTS);
    await type("海外");
    await screen.findByText("海外带货");

    fireEvent.click(screen.getByText("海外带货"));

    expect(harness.execute).toHaveBeenCalledTimes(1);
    expect(harness.execute.mock.calls[0][0].action).toEqual({
      type: "open-project",
      projectId: "D:\proj\海外带货",
    });
    expect(harness.navigate).not.toHaveBeenCalled();
    expect(harness.openFile).not.toHaveBeenCalled();
    expect(harness.lastCloseMethod()).toBe("select");
  });

  it("★ `{type:\"query\"}` 那一条：把词**回填输入框重搜**、**不关面**（搜索框会话族打包产物中逐字 `if (result.action?.type === \"query\") {` ／ `setQuery(result.action.query);`）", async () => {
    const harness = renderDialog(LOCAL_RESULTS);
    await type("模型");
    await screen.findByText("模型选择帮助");

    fireEvent.click(screen.getByText("模型选择帮助"));

    // ① 词回填（那一条的动作里写的就是 `model`）
    expect(input().value).toBe("model");
    // ② 面没关：close 一次都没被调（这条与其他所有点击路径的区别就在这）
    expect(harness.close).not.toHaveBeenCalled();
    // ③ 也没走动作层——`query` 在对话框里就被拦下了
    expect(harness.execute).not.toHaveBeenCalled();
  });

  it("动作层说 `false` ⇒ **不关面**（`shouldClose === false` 那条通道）", async () => {
    const harness = renderDialog(LOCAL_RESULTS, false);
    await type("海外");
    await screen.findByText("海外带货");

    fireEvent.click(screen.getByText("海外带货"));

    expect(harness.execute).toHaveBeenCalledTimes(1);
    expect(harness.close).not.toHaveBeenCalled();
  });

  it("不带 action 的画布结果**不走**动作层（两条出口不串门）", async () => {
    const harness = renderDialog(CANVAS_RESULTS);
    await type("甲");
    await screen.findByText("甲笔记");

    fireEvent.click(screen.getByText("甲笔记"));

    expect(harness.execute).not.toHaveBeenCalled();
    expect(harness.navigate).toHaveBeenCalledWith("n-alpha");
  });
});

describe("CanvasSearchDialog · 两个新页签", () => {
  beforeEach(() => {
    scrollIntoViewSpy.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("★ P-313 动作组：四类静态结果按原分组上屏，项目不进这一组（「快捷操作」合并组随页签一起撤）", async () => {
    renderDialog(LOCAL_RESULTS);
    await type("设置");
    await screen.findByText("打开设置");

    clickGroup("动作");
    chooseScope("actions");

    // 不再把四类揉成「快捷操作」一组：各自的分组标题还在。
    expect(screen.queryByText("快捷操作", { selector: "[cmdk-group-heading]" })).not.toBeInTheDocument();
    expect(screen.getByText("操作", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
    // 项目那条**不在**这一档里（动作组只收四类静态）。
    expect(screen.queryByText("海外带货")).not.toBeInTheDocument();
  });

  it("动作组可再细分到「操作」；「项目」子筛只留项目类（`case \"hubProject\"`，搜索框会话族打包产物中可搜）", async () => {
    renderDialog(LOCAL_RESULTS);
    await type("设置");
    await screen.findByText("打开设置");

    clickGroup("动作");
    chooseScope("command");
    expect(screen.getByText("打开设置")).toBeInTheDocument();
    expect(screen.queryByText("海外带货")).not.toBeInTheDocument();

    clickGroup("资产");
    chooseScope("hubProject");
    expect(screen.getByText("海外带货")).toBeInTheDocument();
    expect(screen.queryByText("打开设置")).not.toBeInTheDocument();
    expect(screen.getByText("项目", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
  });
});

// ── 搜索包 S1 件二：空查询默认组（`defaultGroups`，搜索框会话族打包产物中可搜）────────

/** 默认组那两枚 prop 的宿主写法：接线层（`CanvasSearchOverlay`）每开面取数后递进来的形状。 */
function renderDialogWithGroups(
  groups: readonly ResultGroup[] | null,
  defaultGroupsError: Error | null = null,
): { runSearch: ReturnType<typeof vi.fn> } {
  const runSearch = vi.fn(async () => [] as SearchResult[]);
  render(
    <CanvasSearchDialog
      runSearch={runSearch}
      onClose={() => undefined}
      onNavigateNode={() => undefined}
      onNavigateFile={() => undefined}
      onExecuteAction={() => undefined}
      defaultGroups={groups}
      defaultGroupsError={defaultGroupsError}
    />,
  );
  return { runSearch };
}

const EMPTY_MARKER = '[data-action-ui-id="global-search.empty"]';

const EMPTY_QUERY_GROUPS: ResultGroup[] = buildDefaultGroups([
  projectRow({ name: "海外带货" }),
]);

describe("CanvasSearchDialog · 空查询默认组（S1 件二）", () => {
  beforeEach(() => {
    scrollIntoViewSpy.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("★ 框空着就上屏默认组（整组替换 `groupResults`），且**一发搜索都不发**（搜索框会话族打包产物中逐字 `const sourceGroups = normalizedQuery ? searchGroups : defaultGroups;`）", async () => {
    const { runSearch } = renderDialogWithGroups(EMPTY_QUERY_GROUPS);
    await waitFor(() => expect(input()).toHaveFocus());

    // 项目组（真数据那一格）与推荐操作组都出得来——组序照数组序：项目在前。
    expect(await screen.findByText("海外带货")).toBeInTheDocument();
    expect(screen.getByText("推荐操作", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
    expect(
      screen
        .getAllByText(/^(项目|推荐操作)$/, { selector: "[cmdk-group-heading]" })
        .map((el) => el.textContent),
    ).toEqual(["项目", "推荐操作"]);
    expect(runSearch).not.toHaveBeenCalled();
    expect(document.querySelector(EMPTY_MARKER)).toBeNull();
  });

  it("★ `defaultGroups === null`（取数还没回来）⇒ **不出空态**（那一闪是假信息：此刻既不是「没有结果」）", async () => {
    renderDialogWithGroups(null);
    await waitFor(() => expect(input()).toHaveFocus());

    expect(document.querySelector(EMPTY_MARKER)).toBeNull();
    expect(
      screen.queryByText("推荐操作", { selector: "[cmdk-group-heading]" }),
    ).not.toBeInTheDocument();
  });

  it("★ 取数失败 ⇒ 空查询下也出错误条、点明「项目库」（不静默；空查询下 `runSearch` 一发都不发，错误只能从这条路来）", async () => {
    renderDialogWithGroups([], new SearchLegError("projects", new Error("后端炸了")));

    expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败（项目库）：后端炸了");
    expect(document.querySelector(EMPTY_MARKER)).toBeNull();
  });

  it("★ 缺省（不传这枚 prop）⇒ 空查询照旧走空态（老用法/其余调用点不受影响）", async () => {
    renderDialog();

    await waitFor(() => expect(document.querySelector(EMPTY_MARKER)).not.toBeNull());
  });

  it("★ 筛选对默认组同样生效（`displayGroups` 在 `sourceGroups` 之上做筛选）：资产组 → 项目 只留项目组", async () => {
    renderDialogWithGroups(EMPTY_QUERY_GROUPS);
    await screen.findByText("海外带货");

    clickGroup("资产");
    chooseScope("hubProject");

    expect(screen.getByText("海外带货")).toBeInTheDocument();
    expect(screen.queryByText("打开设置")).not.toBeInTheDocument();
    expect(
      screen.queryByText("推荐操作", { selector: "[cmdk-group-heading]" }),
    ).not.toBeInTheDocument();
  });

  it("★ 空查询里 Enter 选中第一条 ⇒ 走动作层（默认组条目全是真动作，不是摆看）", async () => {
    const execute = vi.fn();
    render(
      <CanvasSearchDialog
        runSearch={vi.fn(async () => [] as SearchResult[])}
        onClose={() => undefined}
        onNavigateNode={() => undefined}
        onNavigateFile={() => undefined}
        onExecuteAction={execute}
        defaultGroups={EMPTY_QUERY_GROUPS}
      />,
    );
    await screen.findByText("海外带货");

    fireEvent.keyDown(input(), { key: "Enter" });

    expect(execute).toHaveBeenCalledTimes(1);
    expect(execute.mock.calls[0][0].action).toEqual({
      type: "open-project",
      projectId: "D:\proj\海外带货",
    });
  });
});
