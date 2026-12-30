/** 项目页（包 7 · 搬页）的行为契约。
 *
 * 背景：方案 §四 组三「归档」——本页装**项目库**（`projects/ProjectsEntry.tsx`，顶栏钮＋浮层）
 * 与**项目归档**（`archive/ArchiveEntry.tsx`，顶栏钮＋浮层）。本包把两个浮层**搬进页面主体**
 * （`ShellContent.tsx:36` 那处挂载不变），面板件本身一行未动。
 * ★ 2026-10-14 订正（死挂载清理；**本条由控制者拍「标」**——超读岗断言范围）：上句点名的
 * `projects/ProjectsEntry.tsx` 与 `archive/ArchiveEntry.tsx`（连同各自用例）**都已随
 * `0d7e05e0` 删除**——原坐标失效，仅作历史出处。
 *
 * ## ★ 先量后改的量结果（纪律 #53；量的是**搬家前**那两个件的真实形态，逐条带行号）
 *
 * | 问题 | 量出来的 |
 * |---|---|
 * | 谁负责「列表」 | `projects/ProjectsPanel.tsx` —— 页头（`项目库`＋刷新＋新建，`:149-167`）→ 项目根一行＋**搜索**（`:169-184`）→ `<ul>` 行列表（`:209-243`）。三态齐（加载 `:193`／失败＋重试 `:194-201`／空 `:202-208`），新建对话框在件内（`:246-293`） |
 * | 谁负责「详情」 | **没有任何件**。`archive/ArchivePanel.tsx` 是**导出/导入两张表单**（`:144-195`／`:198-262`），与"单项目"那一级无关 |
 * | §8.2 的"两级"有没有现成承载 | **第一级（列表）有**＝`ProjectsPanel`；**第二级（详情）没有**——四条判据（**每条读者照原样跑，能拿到同一个数**）：① `cd web && grep -rin creation src --include=*.ts --include=*.tsx \| grep -v "shell/pages/ProjectsPage"` ⇒ **0 命中**（★ 必须带那条 `-v`：排除前实测 **3 处**，本包两件的注释里就写着 "creation"，**不排除就是命中自己**）；② `ls src/components/ui/` ⇒ 无面包屑原件（只有 button/command/context-menu/dialog/dropdown-menu/native-select/slider/tabs/tooltip）；③ `grep -rn "新建创作页\|项目素材" src/ \| grep -v "shell/pages/ProjectsPage"` ⇒ **0 命中**（**这一条同样不能省 `-v`**：那两串现在命中 **2 处**——**本件第 13 行这条判据自己**＋**第 19 行引的 §8.2 原句**。初稿写"0 命中"是**判据落盘前**量的，读者照原样跑会拿到 2 ⇒ 2026-10-12 窄复查逮到，已与①统一成"排除自身"口径）；④ 后端项目面只有三条路由（`src/server/routers/projects.py:111` 的 `list_projects_route`／`:126/142`＝列表/新建/切换），**没有"列某项目的创作页或资产"那条口** ⇒ 详情级既**无件**也**无数据面** ⇒ 本包**不造**（"新建界面不是搬页"） |
 * | 「页签（本地/共创）」有没有 | **没有**。全仓「本地/共创」只出现在文案与头注里（`web/src/projects/projectConstants.ts` 的 `ProjectRow` 字段注释、`web/src/projects/ProjectsPanel.tsx` 头注）；`web/src/projects/ProjectsPanel.tsx` 的 `CreateProjectDialog` 行（`:10`，逐字「本地/共创两个 kind」）自述曾有 local/team 两个 kind，**本仓只做本地——云判死** |
 *
 * ## ★ 与 §8.2 字面的差异（登记，不藏；照 `AssetsPage`／`OutputsPage`／`WorkflowsPage` 的写法办）
 *
 * §8.2:183 那一行写的是"列表：页头（标题＋新建）→ 页签（本地/共创）＋搜索＋排序 → **卡片网格（叠封面）**；
 * 详情：面包屑 → 标签行（创作页/项目素材）＋右端「新建创作页」→ 内容网格"。对着现有件逐条核：
 *
 * > **外部出处的量具**（2026-10-12 复核后补写，为的是别再把"文档行号"当"产物坐标"）：
 * > 出处＝压缩归档分包，量具＝`grep -n`（**1-based**），按可搜符号名／字符串定位。
 * > 校准：`function ProjectListPage()` 在压缩归档分包中按函数名可搜到同名声明。
 * > ★ **本表初稿把排序那条的出处写成了调研文档的行号、不是产物坐标**——
 * > 该处实读是 `renameAfterMenuCloseRef.current = false;`（ProjectCard 那一族里的一行）。
 * > 复核岗逮到，本条已按实读订正（见下表）。
 * | §8.2 写的 | 实际拿到的 | 差在哪 |
 * |---|---|---|
 * | 列表＝卡片网格**叠封面** | `ProjectsPanel`＝`<ul>` **行列表**（名＋路径＋「打开」钮） | 不是卡片网格、没有封面（叠封面那条＝`ProjectCard` 一族；"两层错位"实读在 `-rotate-3` ／ `rotate-2` 两处类名——**2026-10-12 复核后我自己重读的**，非转录调研文档） |
 * | 页签（本地/共创） | **不存在** | 云判死，件只做本地 |
 * | 页头带**排序** | **没有排序**（只有搜索） | `project-list.sort-trigger` 一族（`project-list-toolbar`／`project-list.kind-tabs`／`project-list.search`／`SORT_MODES`，打包产物中按这些名可搜）未复现 |
 * | 页头的**新建** | **有**，但落在**面板自己的页头**里（`:155-166`） | **位置差**：不在页壳页头（＝ §8.4 具名例外二 同一口径） |
 * | 点一条 → **进详情** | 行上那颗是「**打开**」＝`POST /api/projects/switch` **换画布**（`:230-239`；件头注 `:12` 登记） | 不是"进详情"——本仓**有** hash 路由层（`shell/useHashRoute.ts`，`#/<页 id>`），但**只有八页这一形态、没有带参路由**（`readPageIdFromHash` 认不出一律回默认页）；且单工作区，项目详情那一跳在壳外（`/_home/projects/$projectId`） |
 * | 详情整级 | **无件无数据面**（见上表） | **本包不造**；交用户/控制者裁（是否另立一包） |
 * ⇒ **本页照"先让它在这一页上、面板件不动"办**：装得下的只有两件——列表（主体）＋归档（页底一段）。
 * ★ **归档的落点是我方取舍**：§8.2 那一行**没写归档**（导出/导入住**原生文件菜单**，
 * 主进程打包产物中的两处文件菜单项——§四:93 把它归进本页），故"放页底"借的是
 * §8.2 硬规矩① 的位序思路（该节原句管的是"页级批量操作"，措辞是"**可**"），**不是"历史如此"**。
 *
 * 钉五件事（每一件都是"改坏了会红"）：
 * ① 页头是「项目」（页名，`shellConstants.ts:72`）；
 * ② ★ **两段都挂在页面主体里、都不在对话框里**——这一条就是"搬页"本身；
 * ③ ★ **列表是主体、排在归档之前**（DOM 序，不是样式）——本页最关键的那条结构契约；
 * ④ ★ **注入的 client 原样传下去**（两段各拿各的那一份，页不自建——测试才敢打桩）；
 * ⑤ ★ **列表切成功 ⇒ 派 `CANVAS_RELOAD_EVENT_NAME`**（与入口那一跳**同一条通道**：
 *    `ProjectsEntry.tsx:42-44`，别发明第二条），搬家不许把这条行为丢了。
 *    ★ 2026-10-14 订正（死挂载清理）：`projects/ProjectsEntry.tsx` **已随 `0d7e05e0` 删除**
 *    （坐标仅作历史出处）；「同一条通道」的**现役锚点**＝常量
 *    `comfyui/comfyuiLibraryConstants.ts` 的 `CANVAS_RELOAD_EVENT_NAME` ＋ 派发者
 *    `comfyui/ComfyUiLibraryPanel.tsx`（「使用」成功）与 `canvas/CanvasToolDock.tsx`
 *    （「重载画布」），收听者 `App.tsx` 的监听 effect——别发明第二条。
 *
 * ★ 本件**证不了**的（jsdom 不做布局）：两段各占多高、归档那一段够不够放、面板自带滚动区
 * 好不好使、叠封面/卡片网格该不该补——全是**人眼**的活，归包 11 收口与用户判。
 *
 * ## ★ 两处**松牙**（**转述**复核件实测 + 我复核后登记，**不补假牙**——写清它咬不住什么）
 *
 * 1. **① 那条是子串匹配**：`toHaveTextContent("项目")` 是 **substring** 判定，把页头标题
 *    改成任何**含**「项目」的串（如「项目库」）**仍然绿** ⇒ 它咬得住"页头里没有『项目』**这两个字**"，
 *    **咬不住"标题被改宽/改错"**。（**转述**复核件 A5 那条：改 `title` 为别串仍绿。）
 *    （同族四页的页头断言是同一写法 ⇒ 本包不单独收紧，保持一致；要真牙得改成正则全串匹配。）
 * 2. **④ 那条哨数的是"桩名"，不是"真件"**：`getAllByTestId(/^panel-/)` 匹配的是本文件
 *    `vi.mock` 桩的 `panel-projects`／`panel-archive`；**真件**的 testid 是
 *    `projects-panel`（`projects/ProjectsPanel.tsx:148`）与 `archive-panel`
 *    （`archive/ArchivePanel.tsx:135`）——**都不匹配** `/^panel-/`。⇒ 这条哨证的是
 *    "页上挂了几个桩"，**不等于"真件也被数着了"**（真件 × 页的合体渲染本件根本没跑，见下）。
 *
 * 面板一律打桩：本件测的是**页**（谁在哪儿、什么时候挂、拿到了什么）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { ArchiveClient } from "../../archive/archiveApi";
import { CANVAS_RELOAD_EVENT_NAME } from "../../comfyui/comfyuiLibraryConstants";
import type { ProjectsClientLike } from "../../projects/projectsApi";
import { shellRouteHash } from "../useHashRoute";
import { ProjectsPage, type ProjectsPageClients } from "./ProjectsPage";

/** 打桩件**抓一手**收到的 props——④ 靠它证"注入的原样传下去"。
 * 用 `vi.hoisted`（`vi.mock` 的工厂被提升，普通顶层 `let` 会撞 TDZ）。 */
const captured = vi.hoisted(() => ({
  projectsClient: undefined as unknown,
  archiveClient: undefined as unknown,
  archiveBaseUrl: undefined as string | undefined,
  detailDir: undefined as string | undefined,
  detailMedia: undefined as unknown,
}));

vi.mock("../../projects/ProjectsPanel", () => ({
  ProjectsPanel: (props: {
    client: unknown;
    onSwitched?: (result: { dir: string; name: string }) => void;
    onOpenDetail?: (row: { dir: string; name: string }) => void;
  }) => {
    captured.projectsClient = props.client;
    return (
      <div data-testid="panel-projects">
        {/* ⑤ 的把手：替身在页内按一下"切成功"，看页有没有把那条事件派出去 */}
        <button
          type="button"
          data-testid="stub-projects-switched"
          onClick={() => props.onSwitched?.({ dir: "/root/one", name: "one" })}
        />
        {/* 进详情那一跳的把手：替身在页内按一下，看页有没有把路由推到第二段 */}
        <button
          type="button"
          data-testid="stub-projects-open-detail"
          onClick={() => props.onOpenDetail?.({ dir: "D:\\根\\第二格", name: "第二格" })}
        />
      </div>
    );
  },
}));

vi.mock("../../projects/ProjectDetailPanel", () => ({
  ProjectDetailPanel: (props: {
    projectDir: string;
    media: unknown;
    onBackToProjects: () => void;
  }) => {
    captured.detailDir = props.projectDir;
    captured.detailMedia = props.media;
    return (
      <div data-testid="panel-detail">
        <button
          type="button"
          data-testid="stub-back-to-projects"
          onClick={props.onBackToProjects}
        />
      </div>
    );
  },
}));

vi.mock("../../archive/ArchivePanel", () => ({
  ArchivePanel: (props: { client: unknown; baseUrl: string }) => {
    captured.archiveClient = props.client;
    captured.archiveBaseUrl = props.baseUrl;
    return <div data-testid="panel-archive" />;
  },
}));

/** 注入用的假件：本页只把它们**传下去**，不自己调（调法归两件各自的测试钉）。 */
function makeClients(): ProjectsPageClients {
  return {
    projects: {
      listProjects: vi.fn(),
      createProject: vi.fn(),
      switchProject: vi.fn(),
    } as unknown as ProjectsClientLike,
    archive: {
      exportProjectZip: vi.fn(),
      importProjectZip: vi.fn(),
    } as unknown as ArchiveClient,
    media: { scanMedia: vi.fn() },
    baseUrl: "http://gateway.test",
  };
}

afterEach(() => {
  cleanup();
  // 路由那一跳改的是**真 hash**；不清掉会漏给下一条用例（jsdom 的 location 是全局的）。
  window.location.hash = "";
});

describe("ProjectsPage", () => {
  it("页头写着「项目」", () => {
    render(<ProjectsPage />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("项目");
  });

  it("★ 两段都在页面主体里、都不在对话框里（「搬页」本身）", () => {
    render(<ProjectsPage clients={makeClients()} />);
    for (const testId of ["panel-projects", "panel-archive"]) {
      const panel = screen.getByTestId(testId);
      // 在项目页这一屏里，而不是挂到别处去了。
      expect(panel.closest('[data-shell-page="projects"]'), testId).not.toBeNull();
    }
    // 搬页＝把 `Dialog` 那层壳摘掉；壳还在 ⇒ 红。
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("★ 列表是主体、排在归档之前（DOM 序）", () => {
    render(<ProjectsPage clients={makeClients()} />);
    const list = screen.getByTestId("panel-projects");
    const archive = screen.getByTestId("panel-archive");
    // FOLLOWING 位被置起 ＝ 归档排在列表之后。两段对调 ⇒ 这一位没了 ⇒ 红。
    expect(
      list.compareDocumentPosition(archive) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("★ 列表路由上只有这两段：不出现第二级（详情）的假面", () => {
    render(<ProjectsPage clients={makeClients()} />);
    // 量出来的底：详情级**无件、也无数据面**（见文件头注那张表）⇒ 本页不造。
    // ★ 2026-10-14 订正：详情级**已由本项目详情页那一包做出来**（`#/projects/<目录>`），
    // 这条哨因此收窄成"**列表路由上**不出现详情"——它在详情路由上当然要出现（见下一组用例）。
    expect(screen.getAllByTestId(/^panel-/)).toHaveLength(2);
  });

  it("★ 注入的 client 原样传下去（两段各拿各的那一份，页不自建）", () => {
    const clients = makeClients();
    render(<ProjectsPage clients={clients} />);
    expect(captured.projectsClient).toBe(clients.projects);
    expect(captured.archiveClient).toBe(clients.archive);
    // 归档件拼「打开备份包」的 URL 要用基址（`ArchivePanel.tsx:187`）——同源那一份。
    expect(captured.archiveBaseUrl).toBe(clients.baseUrl);
  });

  it("★ 列表切成功 ⇒ 派画布重载事件（与入口那一跳同一条通道）", () => {
    const reload = vi.fn();
    window.addEventListener(CANVAS_RELOAD_EVENT_NAME, reload);
    try {
      render(<ProjectsPage clients={makeClients()} />);
      fireEvent.click(screen.getByTestId("stub-projects-switched"));
      // 搬家前这条在 `ProjectsEntry.tsx:42-44`；页上丢了它 ⇒ 换完画布不会重读 ⇒ 红。
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(CANVAS_RELOAD_EVENT_NAME, reload);
    }
  });

  it("P-128：列表切成功（含 changed=false 回调）⇒ hash 到 #/workspace", () => {
    window.location.hash = "#/projects";
    render(<ProjectsPage clients={makeClients()} />);
    // 替身按的是页传下去的 `onSwitched`；真实 changed=false 由 ProjectsPanel 那条用例钉。
    fireEvent.click(screen.getByTestId("stub-projects-switched"));
    expect(window.location.hash).toBe(shellRouteHash("workspace"));
  });
});

// ── 详情那一级的路由（2026-10-14 · 项目详情页包）───────────────────────────
//
// 形态＝`#/projects/<encodeURIComponent(目录)>`（`/projects/$projectId`，打包产物中按路由名可搜）。**独立平铺页**（用户 2026-10-13 裁：别做成栏内翻）。
describe("ProjectsPage · 详情路由", () => {
  it("★ 第二段＝详情：只挂详情面板（列表与归档都不在），目录原样传下去", async () => {
    window.location.hash = shellRouteHash("projects", "D:\\根\\第二格");
    render(<ProjectsPage clients={makeClients()} />);
    await waitFor(() => expect(screen.getByTestId("panel-detail")).toBeInTheDocument());
    expect(screen.queryByTestId("panel-projects")).toBeNull();
    expect(screen.queryByTestId("panel-archive")).toBeNull();
    expect(captured.detailDir).toBe("D:\\根\\第二格");
  });

  it("★ 详情面板拿到的 media 口＝注入的那一份（缩略图那条口同源）", async () => {
    const clients = makeClients();
    window.location.hash = shellRouteHash("projects", "D:\\根\\第二格");
    render(<ProjectsPage clients={clients} />);
    await waitFor(() => expect(screen.getByTestId("panel-detail")).toBeInTheDocument());
    expect(captured.detailMedia).toBe(clients.media);
  });

  it("列表卡点进详情 ⇒ hash 长出第二段（`navigate({ to: … })` 那一跳）", async () => {
    window.location.hash = "#/projects";
    render(<ProjectsPage clients={makeClients()} />);
    fireEvent.click(screen.getByTestId("stub-projects-open-detail"));
    expect(window.location.hash).toBe(shellRouteHash("projects", "D:\\根\\第二格"));
  });

  it("面包屑根 ⇒ 回列表路由（第二段清掉）", async () => {
    window.location.hash = shellRouteHash("projects", "D:\\根\\第二格");
    render(<ProjectsPage clients={makeClients()} />);
    await waitFor(() => expect(screen.getByTestId("panel-detail")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-back-to-projects"));
    expect(window.location.hash).toBe("#/projects");
  });
});

// ── UX-12（2026-11-02）：备份与恢复退到次级 ────────────────────────────────
// 审计 §5.10：「备份与恢复收进『项目工具』或高级分区；恢复属于高风险操作，
// 不应与日常打开同级」。现状＝归档占页面下半部 45%，改＝折叠的「项目工具」。
describe("UX-12 · 项目工具（备份与恢复）收进折叠区", () => {
  it("默认收起：项目工具是 <details> 且未展开", () => {
    render(<ProjectsPage clients={makeClients()} />);
    const tools = screen.getByTestId("projects-tools");
    expect(tools.tagName).toBe("DETAILS");
    expect(tools).not.toHaveAttribute("open");
  });

  it("摘要写明主文案「备份当前项目 / 从备份恢复」", () => {
    render(<ProjectsPage clients={makeClients()} />);
    const tools = screen.getByTestId("projects-tools");
    const summary = tools.querySelector("summary");
    expect(summary).not.toBeNull();
    expect(summary?.textContent).toContain("项目工具");
    expect(summary?.textContent).toContain("备份当前项目");
    expect(summary?.textContent).toContain("从备份包恢复");
  });

  it("归档件仍在折叠区内（展开就能用，不是被拿掉）", () => {
    render(<ProjectsPage clients={makeClients()} />);
    const tools = screen.getByTestId("projects-tools");
    expect(screen.getByTestId("panel-archive").closest('[data-testid="projects-tools"]')).toBe(tools);
  });
});
