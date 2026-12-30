/** 项目库面板（A14）—— 列表/空态/失败/搜索/新建/切换 六格。
 *
 * 客户端一律**注入假实现**（不装被测物、不发真请求；纪律 #32：夹具只能走被测那条路）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ProjectsPanel } from "./ProjectsPanel";
import { ProjectsApiError, type ProjectsClientLike } from "./projectsApi";
import {
  PROJECTS_EMPTY_DESCRIPTION,
  PROJECTS_EMPTY_TITLE,
  PROJECTS_SEARCH_EMPTY_LABEL,
} from "./projectConstants";

afterEach(() => {
  cleanup();
});

const ROWS = {
  root: "D:\\根",
  current: "D:\\根\\第一格",
  projects: [
    { name: "第一格", dir: "D:\\根\\第一格", canvasPath: "D:\\根\\第一格\\canvas.json", isCurrent: true, createdAt: 10, updatedAt: 2 },
    { name: "第二格", dir: "D:\\根\\第二格", canvasPath: "D:\\根\\第二格\\canvas.json", isCurrent: false, createdAt: 20, updatedAt: 1 },
  ],
};

function fakeClient(overrides: Partial<ProjectsClientLike> = {}): ProjectsClientLike {
  return {
    listProjects: vi.fn(async () => ROWS),
    createProject: vi.fn(async (name: string) => ({
      name,
      dir: `D:\\根\\${name}`,
      canvasPath: `D:\\根\\${name}\\canvas.json`,
      isCurrent: false,
      createdAt: 0,
      updatedAt: 0,
    })),
    switchProject: vi.fn(async (dir: string) => ({ ok: true as const, changed: true, dir, name: "第二格" })),
    ...overrides,
  };
}

async function renderAndOpenCreateDialog(): Promise<{
  trigger: HTMLElement;
  input: HTMLInputElement;
}> {
  render(<ProjectsPanel client={fakeClient()} />);
  await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
  const trigger = screen.getByRole("button", { name: "新建项目" });
  trigger.focus();
  fireEvent.click(trigger);
  const input = document.querySelector(
    '[data-action-ui-id="create-project-name-input"]',
  ) as HTMLInputElement;
  await waitFor(() => expect(input).not.toBeNull());
  return { trigger, input };
}

describe("ProjectsPanel", () => {
  it("挂载即列项目：两行上屏、当前那行带标记", async () => {
    const client = fakeClient();
    render(<ProjectsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    expect(client.listProjects).toHaveBeenCalledTimes(1);
    expect(screen.getByText("第一格")).toBeInTheDocument();
    expect(screen.getByText("第二格")).toBeInTheDocument();
    expect(screen.getByText("当前")).toBeInTheDocument();
  });

  it("空态：两句**逐字**（`project.listEmptyLocalTitle` / `…Description`）", async () => {
    render(<ProjectsPanel client={fakeClient({ listProjects: vi.fn(async () => ({ ...ROWS, projects: [] })) })} />);
    await waitFor(() => expect(screen.getByTestId("projects-empty")).toBeInTheDocument());
    expect(screen.getByText(PROJECTS_EMPTY_TITLE)).toBeInTheDocument();
    expect(screen.getByText(PROJECTS_EMPTY_DESCRIPTION)).toBeInTheDocument();
  });

  it("读不出来 ≠ 一条都没有：失败出错误行＋重试钮，点了再拉一次", async () => {
    const listProjects = vi
      .fn<ProjectsClientLike["listProjects"]>()
      .mockRejectedValueOnce(new ProjectsApiError(0, "projects request failed: boom"))
      .mockResolvedValueOnce(ROWS);
    render(<ProjectsPanel client={fakeClient({ listProjects })} />);
    await waitFor(() => expect(screen.getByTestId("projects-error")).toBeInTheDocument());
    expect(screen.queryByTestId("projects-empty")).toBeNull();
    fireEvent.click(screen.getByText("重试"));
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    expect(listProjects).toHaveBeenCalledTimes(2);
  });

  it("搜索：过滤名字；无命中时给「没有匹配的项目」而不是空态那两句", async () => {
    render(<ProjectsPanel client={fakeClient()} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    const search = screen.getByLabelText("搜索项目");
    fireEvent.change(search, { target: { value: "第二" } });
    expect(screen.queryByText("第一格")).toBeNull();
    expect(screen.getByText("第二格")).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "不存在的名字" } });
    expect(screen.getByText(PROJECTS_SEARCH_EMPTY_LABEL)).toBeInTheDocument();
  });

  it("新建：对话框三处埋点；提交走 createProject ＋ 刷新 ＋ 结果行", async () => {
    const client = fakeClient();
    render(<ProjectsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());

    fireEvent.click(screen.getByText("新建项目"));
    expect(document.querySelector('[data-action-ui-id="create-project-dialog"]')).not.toBeNull();
    const input = document.querySelector('[data-action-ui-id="create-project-name-input"]') as HTMLInputElement;
    expect(input).not.toBeNull();
    // 名字为空 ⇒ 提交钮禁用（`disabled: !trimmed`）
    const submit = document.querySelector('[data-action-ui-id="create-project-submit"]') as HTMLButtonElement;
    expect(submit.disabled).toBe(true);

    fireEvent.change(input, { target: { value: "  第三格  " } });
    expect(submit.disabled).toBe(false);
    fireEvent.click(submit);
    await waitFor(() => expect(client.createProject).toHaveBeenCalledWith("第三格")); // trim 由 truncateProjectName 做
    await waitFor(() => expect(screen.getByTestId("projects-notice").textContent).toContain("已创建：第三格"));
    expect(client.listProjects).toHaveBeenCalledTimes(2); // 建完刷新
  });

  it("U8：打开新建对话框后，初始焦点在名称输入", async () => {
    const { input } = await renderAndOpenCreateDialog();

    expect(document.activeElement).toBe(input);
  });

  // U8：焦点陷阱/返还已实现，按普通 it 钉行为（与 MoveObjectDialog 同口径）。
  it("U8：焦点在提交钮时按 Tab 不逃出对话框，回到名称输入", async () => {
    const { input } = await renderAndOpenCreateDialog();
    // 空名字时提交钮 disabled，`focus()` 等于没聚焦（焦点仍在 autoFocus 的 input）；
    // 先填名解锁，红色才是「Tab 逃出」，不是「焦点根本没在提交钮」。
    fireEvent.change(input, { target: { value: "focus-check" } });
    const submit = document.querySelector(
      '[data-action-ui-id="create-project-submit"]',
    ) as HTMLButtonElement;
    expect(submit.disabled).toBe(false);
    submit.focus();

    const notPrevented = fireEvent.keyDown(submit, { key: "Tab", code: "Tab" });

    expect(notPrevented).toBe(false);
    expect(document.activeElement).toBe(input);
  });

  it("U8：Escape 关闭新建对话框并把焦点还给触发钮", async () => {
    const { trigger, input } = await renderAndOpenCreateDialog();

    fireEvent.keyDown(input, { key: "Escape", code: "Escape" });

    expect(document.querySelector('[data-action-ui-id="create-project-dialog"]')).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it("新建被拒：后端那句话上屏（不吞错）", async () => {
    const client = fakeClient({
      createProject: vi.fn(async () => {
        throw new ProjectsApiError(409, "A project named 第一格 already exists.", "PROJECT_EXISTS");
      }),
    });
    render(<ProjectsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    fireEvent.click(screen.getByText("新建项目"));
    fireEvent.change(document.querySelector('[data-action-ui-id="create-project-name-input"]') as HTMLInputElement, {
      target: { value: "第一格" },
    });
    fireEvent.click(document.querySelector('[data-action-ui-id="create-project-submit"]') as HTMLButtonElement);
    await waitFor(() => expect(screen.getByTestId("projects-notice").textContent).toContain("already exists"));
  });

  it("打开：调 switchProject ＋ 通知外面 ＋ 刷新列表", async () => {
    const onSwitched = vi.fn();
    const client = fakeClient();
    render(<ProjectsPanel client={client} onSwitched={onSwitched} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    // 第二行那颗「打开」（第一行是当前那格）
    const openButtons = screen.getAllByText("打开");
    fireEvent.click(openButtons[1]);
    await waitFor(() => expect(client.switchProject).toHaveBeenCalledWith("D:\\根\\第二格"));
    await waitFor(() => expect(onSwitched).toHaveBeenCalledWith({ dir: "D:\\根\\第二格", name: "第二格" }));
    expect(screen.getByTestId("projects-notice").textContent).toContain("已切换到：第二格");
  });

  it("P-128：当前项目 changed=false 也通知外面（打开是显式导航）", async () => {
    const onSwitched = vi.fn();
    const client = fakeClient({
      switchProject: vi.fn(async (dir: string) => ({
        ok: true as const,
        changed: false,
        dir,
        name: "第一格",
      })),
    });
    render(<ProjectsPanel client={client} onSwitched={onSwitched} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    // 第一行是当前那格；点它的「打开」也必须回调（后端 changed=false 不挡导航）。
    fireEvent.click(screen.getAllByText("打开")[0]);
    await waitFor(() =>
      expect(onSwitched).toHaveBeenCalledWith({
        dir: "D:\\根\\第一格",
        name: "第一格",
      }),
    );
  });

  it("打开被拒（有群组在跑）：后端那句上屏，且**不**通知外面", async () => {
    const onSwitched = vi.fn();
    const client = fakeClient({
      switchProject: vi.fn(async () => {
        throw new ProjectsApiError(
          409,
          "This project still has a running task; wait for it to finish before switching.",
          "PROJECT_SWITCH_BUSY",
        );
      }),
    });
    render(<ProjectsPanel client={client} onSwitched={onSwitched} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    fireEvent.click(screen.getAllByText("打开")[1]);
    await waitFor(() => expect(screen.getByTestId("projects-notice").textContent).toContain("running task"));
    expect(onSwitched).not.toHaveBeenCalled();
  });

  it("P-270：当前在子项目 ⇒ 列顶有「回到根画布」，点了切到项目根并通知外面", async () => {
    // 背景：列表只列项目根底下的**子目录**；根画布自己（`<root>/canvas.json`）只有
    // 在它正是当前工作区时才作为兜底条目出现 ⇒ 从子项目里没有回头路。这一颗是那条路。
    const onSwitched = vi.fn();
    const client = fakeClient({
      switchProject: vi.fn(async (dir: string) => ({
        ok: true as const,
        changed: true,
        dir,
        name: "根",
      })),
    });
    render(<ProjectsPanel client={client} onSwitched={onSwitched} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "回到根画布" }));

    await waitFor(() => expect(client.switchProject).toHaveBeenCalledWith("D:\\根"));
    await waitFor(() => expect(onSwitched).toHaveBeenCalledWith({ dir: "D:\\根", name: "根" }));
  });

  it("P-270：当前就在根画布 ⇒ 不摆「回到根画布」（不造一个已经在的位置）", async () => {
    // `_entry_for` 把「当前这一格就是项目根」标在 `isRoot`（后端一直给；契约测试钉键集）。
    const ROOT_ROWS = {
      root: "D:\\根",
      current: "D:\\根",
      projects: [
        {
          name: "根",
          dir: "D:\\根",
          canvasPath: "D:\\根\\canvas.json",
          isCurrent: true,
          isRoot: true,
          createdAt: 1,
          updatedAt: 3,
        },
        {
          name: "第一格",
          dir: "D:\\根\\第一格",
          canvasPath: "D:\\根\\第一格\\canvas.json",
          isCurrent: false,
          isRoot: false,
          createdAt: 2,
          updatedAt: 2,
        },
      ],
    };
    render(<ProjectsPanel client={fakeClient({ listProjects: vi.fn(async () => ROOT_ROWS) })} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "回到根画布" })).toBeNull();
  });

  it("★ 卡片「详情」钮 ⇒ 进详情（P-128：整卡现在＝打开）；「打开」没被吞、仍是它自己那一跳", async () => {
    const onOpenDetail = vi.fn();
    const client = fakeClient();
    render(<ProjectsPanel client={client} onOpenDetail={onOpenDetail} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    // 无障碍名＝动作名 ＋ 这一格的名字（一屏多卡时读屏才分得清哪张是哪张）
    fireEvent.click(screen.getByRole("button", { name: "打开项目详情：第二格" }));
    expect(onOpenDetail).toHaveBeenCalledWith(expect.objectContaining({ dir: "D:\\根\\第二格" }));
    // 进详情**不是**换画布：两条路各走各的
    expect(client.switchProject).not.toHaveBeenCalled();
  });

  it("P-128：点整卡覆盖层 ⇒ switchProject 被调，onOpenDetail 0 次", async () => {
    const onOpenDetail = vi.fn();
    const client = fakeClient();
    render(<ProjectsPanel client={client} onOpenDetail={onOpenDetail} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "打开：第二格" }));

    await waitFor(() =>
      expect(client.switchProject).toHaveBeenCalledWith("D:\\根\\第二格"),
    );
    expect(onOpenDetail).not.toHaveBeenCalled();
  });

  it("不给 onOpenDetail ⇒ 卡上不留详情把手（页没接这一跳时不摆假控件）", async () => {
    render(<ProjectsPanel client={fakeClient()} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /打开项目详情/ })).toBeNull();
  });
});

// ── 排列顺序三档（P7-6 批·前端段，2026-10-13）───────────────────────────────
//
// 「最近创建」＝第三档（`SORT_MODES = ["updated","created","name"]`，打包产物中按该表可搜），
// 算式＝**纯数值降序**（`sortProjects` 的 `case "created"`：
// `sorted.sort((a, b) => b.createdAt - a.createdAt)`）——存量兜底值 0
// 靠数值大小自然垫底，**不加特判**。
//
// ★ 夹具设计（三处都是**故意的**，改夹具前先读这段）：
// ① 三档排出的行序**两两不同**——入库序／按创建／按拼音，三串里任意一档写错都咬得动，
//    不会出现"三档同一个序"那种什么都不钉的假绿；
// ② 入库序（甲乙丙丁…）**故意不按 `updatedAt` 大小排**（全六格的 updatedAt 是 1/4/2/3/5/6）——
//    这样「最近更新」档钉的是"**原样照后端给的序上屏**"，而不是碰巧等于"再按 updatedAt 排一遍"。
//    （若前端自己重排 updatedAt 倒序，会得到「第10期第2期乙丁丙甲」，与本夹具三条序都不撞 ⇒ 咬得动。）
// ③ 序号名一对「第2期／第10期」（2026-10-13 控制者裁定 #1 的咬点）——「字母顺序」**认数字**的
//    唯一检验面：不认数字时 ICU 按**字符**比，"第10期"（首字符 1）排到 "第2期"（首字符 2）前；
//    认数字（`numeric: true`）后 2 ＜ 10 ⇒ 第2期 在前。两行都同时在 `name` 期望序里挂着。

const SORT_ROWS = {
  root: "D:\\根",
  current: "D:\\根\\甲",
  projects: [
    { name: "甲", dir: "D:\\根\\甲", canvasPath: "D:\\根\\甲\\canvas.json", isCurrent: true, createdAt: 100, updatedAt: 1 },
    { name: "乙", dir: "D:\\根\\乙", canvasPath: "D:\\根\\乙\\canvas.json", isCurrent: false, createdAt: 300, updatedAt: 4 },
    { name: "丙", dir: "D:\\根\\丙", canvasPath: "D:\\根\\丙\\canvas.json", isCurrent: false, createdAt: 0, updatedAt: 2 },
    { name: "丁", dir: "D:\\根\\丁", canvasPath: "D:\\根\\丁\\canvas.json", isCurrent: false, createdAt: 200, updatedAt: 3 },
    { name: "第2期", dir: "D:\\根\\第2期", canvasPath: "D:\\根\\第2期\\canvas.json", isCurrent: false, createdAt: 150, updatedAt: 5 },
    { name: "第10期", dir: "D:\\根\\第10期", canvasPath: "D:\\根\\第10期\\canvas.json", isCurrent: false, createdAt: 50, updatedAt: 6 },
  ],
};

/** 三档各自的期望行序（三串两两不同，见上注）。 */
const EXPECTED_ROW_ORDERS = {
  /** 后端给的序**原样**（不按 `updatedAt` 重排）——「最近更新」档。 */
  updated: ["甲", "乙", "丙", "丁", "第2期", "第10期"],
  /** `createdAt` 降序：乙 300 ＞ 丁 200 ＞ 第2期 150 ＞ 甲 100 ＞ 第10期 50 ＞ 丙 0（兜底的 0 垫底）。 */
  created: ["乙", "丁", "第2期", "甲", "第10期", "丙"],
  /** `localeCompare` zh-Hans-CN ＋ 认数字 的拼音序：丙(bing)＜第2期(di+2)＜第10期(di+10)＜
   *  丁(ding)＜甲(jia)＜乙(yi)。`numeric` 只管**数字段之间**的比较（2＜10）；「第X期」排在
   *  「丁」前与它无关——那是**首字拼音**比出来的（第 di ＜ 丁 ding；实测把数字去掉结果不变，
   *  `'第期' vs '丁' = -1`）。（ICU 照排实测：node v24.12.0 / ICU 77.1，本机跑出即此串。） */
  name: ["丙", "第2期", "第10期", "丁", "甲", "乙"],
};

const SORT_TRIGGER_SELECTOR = '[data-action-ui-id="projects-sort"]';

/** 等浮层里的某个挂载点出现（Radix 走 Portal，不在 render 的容器里）。 */
async function findInDocument(selector: string): Promise<HTMLElement> {
  return waitFor(() => {
    const element = document.querySelector(selector);
    expect(element, selector).not.toBeNull();
    return element as HTMLElement;
  });
}

/** 开排序菜单——Radix 触发器认 Enter（与 `shell/TopbarAccountMenu.test.tsx` 同一手法）。 */
async function openSortMenu(): Promise<void> {
  fireEvent.keyDown(document.querySelector(SORT_TRIGGER_SELECTOR) as HTMLElement, { key: "Enter" });
  await findInDocument('[data-slot="dropdown-menu-content"]');
}

/** 开菜单 → 点某一档（控件到行为的完整一跳，不绕过 UI 直接改 state）。 */
async function pickSortMode(mode: string): Promise<void> {
  await openSortMenu();
  fireEvent.click(await findInDocument(`[data-action-ui-id="projects-sort-${mode}"]`));
}

/** 屏幕上卡片名的行序（`projects-row-name` 的 DOM 序＝视觉序）。 */
function rowNames(): (string | null)[] {
  return screen.getAllByTestId("projects-row-name").map((element) => element.textContent);
}

function sortItem(mode: string): HTMLElement {
  return document.querySelector(`[data-action-ui-id="projects-sort-${mode}"]`) as HTMLElement;
}

async function renderSortPanel(): Promise<void> {
  render(<ProjectsPanel client={fakeClient({ listProjects: vi.fn(async () => SORT_ROWS) })} />);
  await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
}

describe("ProjectsPanel · 排列顺序（三档）", () => {
  it("「最近创建」：行序＝createdAt 降序，兜底 0 垫底（case \"created\" 逐字）", async () => {
    await renderSortPanel();
    expect(rowNames()).toEqual(EXPECTED_ROW_ORDERS.updated); // 起点＝后端序（未动排序时）
    await pickSortMode("created");
    await waitFor(() => expect(rowNames()).toEqual(EXPECTED_ROW_ORDERS.created));
  });

  it("「最近更新」：不重排——切走再切回，行序回到后端给的那一串", async () => {
    await renderSortPanel();
    await pickSortMode("created");
    await waitFor(() => expect(rowNames()).toEqual(EXPECTED_ROW_ORDERS.created));
    await pickSortMode("updated");
    await waitFor(() => expect(rowNames()).toEqual(EXPECTED_ROW_ORDERS.updated));
  });

  it("「字母顺序」：按名 localeCompare（zh-Hans-CN）——整串行序，两档老档不回归", async () => {
    await renderSortPanel();
    await pickSortMode("name");
    await waitFor(() => expect(rowNames()).toEqual(EXPECTED_ROW_ORDERS.name));
  });

  it("「字母顺序」认数字：第2期 排在 第10期 前（numeric: true；不认数字会倒过来）", async () => {
    // Why 单列一条（`EXPECTED_ROW_ORDERS.name` 里其实已含这对名）：把「认数字」这**一个行为**
    // 摆成能单独咬红的用例——将来谁动 `localeCompare` 的参数，红的理由直接落这一句上。
    // 依据＝2026-10-13 控制者裁定 #1（认数字）；坐标＝`sortProjects` 的 `case "name"`：
    // `a.name.localeCompare(b.name, void 0, { numeric: true })`（打包产物中按该调用点可搜）。
    await renderSortPanel();
    await pickSortMode("name");
    await waitFor(() => {
      const names = rowNames();
      // 先证两行都在场：红的理由只许是"顺序不对"，不许是"找不到元素"。
      expect(names).toContain("第2期");
      expect(names).toContain("第10期");
      expect(names.indexOf("第2期")).toBeLessThan(names.indexOf("第10期"));
    });
  });

  it("控件：三档都列出来、当前档打 ✓（换档后 ✓ 跟着走）", async () => {
    await renderSortPanel();
    const trigger = document.querySelector(SORT_TRIGGER_SELECTOR) as HTMLElement;
    expect(trigger.textContent).toBe("最近更新"); // 触发钮显示当前档

    await openSortMenu();
    await findInDocument('[data-action-ui-id="projects-sort-created"]');
    expect(sortItem("updated").textContent).toBe("✓最近更新");
    expect(sortItem("created").textContent).toBe("最近创建");
    expect(sortItem("name").textContent).toBe("字母顺序");

    fireEvent.click(sortItem("created"));
    await waitFor(() => expect(trigger.textContent).toBe("最近创建"));
    await openSortMenu();
    await waitFor(() => expect(sortItem("created").textContent).toBe("✓最近创建"));
    expect(sortItem("updated").textContent).toBe("最近更新");
  });

  it("排序钮的可访问名里带着可见的那一档（axe `label-content-name-mismatch`）", async () => {
    // 2026-10-17 a11y 首扫：本钮与素材库那颗同形——可见文本是当前档，而 `aria-label`
    // 只有「排列顺序」（`project.sortLabel` 一带的
    // `"aria-label": t("project.sortLabel")` ＋ 可见 `t(\`project.sort.${sortMode}\`)`
    // ——**同样有这个病**）。判据同简报 §一③：可见文本必须进可访问名。
    // 牙：`aria-label` 改回只有 `PROJECTS_SORT_LABEL` ⇒ 这条当场红。
    await renderSortPanel();
    const trigger = document.querySelector(SORT_TRIGGER_SELECTOR) as HTMLElement;
    const visible = trigger.textContent ?? "";
    expect(visible.length).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: (name: string) => name.includes(visible) }),
    ).toBe(trigger);
  });
});

// ── P-339 · 交互态（hover / active，2026-11-06）──────────────────────────────
//
// 巡检脚本 `audit-interaction-states.mjs` 的判据：
//   `hoverDiff = styleDiffers(baseline, hover)`、`activeDiff = styleDiffers(hover, active)`。
// 这里按**完整 class token** 钉住两档都存在且彼此不同（H26 口径：子串会互相冒充，
// 例如 `hover:bg-secondary/80` 不属于静态类 `bg-secondary`）。
// 红证：本轮修前触发钮只有静态 `bg-secondary` ⇒ 下面两条当场红。

/** 元素上的完整 class token 集合（按空白切，空串剔掉）。 */
function classTokenSet(element: HTMLElement): Set<string> {
  return new Set(
    (element.getAttribute("class") ?? "").split(/\s+/).filter((token) => token !== ""),
  );
}

/** 取某伪态下 `bg-*` 的取值（`hover:bg-secondary/80` → `bg-secondary/80`）；没有 ⇒ null。 */
function pseudoBackgroundValue(tokens: Set<string>, state: "hover" | "active"): string | null {
  const prefix = `${state}:bg-`;
  const matched = [...tokens].filter((token) => token.startsWith(prefix));
  return matched.length > 0 ? matched[matched.length - 1] : null;
}

describe("P-339 · 交互态（hover / active）", () => {
  it("排序触发器：hover 与静态不同、active 与 hover 不同", async () => {
    await renderSortPanel();
    const tokens = classTokenSet(document.querySelector(SORT_TRIGGER_SELECTOR) as HTMLElement);

    // 先证静态底在场（红的理由只许是「缺两档」，不许是「控件换了形」）。
    expect(tokens.has("bg-secondary")).toBe(true);
    const hoverBackground = pseudoBackgroundValue(tokens, "hover");
    const activeBackground = pseudoBackgroundValue(tokens, "active");
    expect(hoverBackground).not.toBeNull();
    expect(activeBackground).not.toBeNull();
    // hover 必须与静态不同（同值 ⇒ 巡检 `hoverDiff === false`）。
    expect(hoverBackground).not.toBe("bg-secondary");
    // active 必须与 hover 不同（同值 ⇒ 巡检 `activeDiff === false`）。
    expect(activeBackground).not.toBe(hoverBackground);
  });
});

// ── UX-12（2026-11-02）：项目卡「作品身份」——最近更新时间真实上屏 ─────────────
// 本地项目卡渲染 `updatedLabel`（打包产物中按字段名可搜，取 `project.updatedAt`）
// ⇒ 卡片补这一行不是加戏，是补回信息位；存量项目 updatedAt=0 不画（不造假）。
describe("UX-12 · 卡片最近更新时间", () => {
  it("有真实 updatedAt ⇒ 显示「最近更新：<本地时间>」", async () => {
    const updatedAt = new Date(2026, 10, 2, 19, 45).getTime();
    const client = fakeClient({
      listProjects: vi.fn(async () => ({
        root: "D:\根",
        current: "D:\根\第一格",
        projects: [
          { name: "第一格", dir: "D:\根\第一格", canvasPath: "D:\根\第一格\canvas.json", isCurrent: true, createdAt: 10, updatedAt },
        ],
      })),
    });
    render(<ProjectsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    const row = screen.getByTestId("projects-row-updated");
    expect(row.textContent).toContain("最近更新");
    expect(row.textContent).toContain("2026-11-02");
    expect(row.textContent).toContain("19:45");
  });

  it("updatedAt=0（存量项目读不出）⇒ 不画时间行（不造假）", async () => {
    const client = fakeClient({
      listProjects: vi.fn(async () => ({
        root: "D:\根",
        current: "D:\根\第一格",
        projects: [
          { name: "第一格", dir: "D:\根\第一格", canvasPath: "D:\根\第一格\canvas.json", isCurrent: true, createdAt: 10, updatedAt: 0 },
        ],
      })),
    });
    render(<ProjectsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("projects-list")).toBeInTheDocument());
    expect(screen.queryByTestId("projects-row-updated")).toBeNull();
  });
});
