/**
 * 哨兵 · P-04 项目：新建／打开／进详情 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）P-04。
 * 路线（从入口走）：首页 → 侧栏「项目」（`shell-nav-item`）→ 列表页 → 三条链各一走。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 新建钮／卡上「打开」／整卡覆盖钮（打开）／卡片「详情」钮 都在、可点
 *   ② 请求对   —— 新建＝`POST /api/projects`（体 `{name}`）；打开＝`POST /api/projects/switch`
 *                 （体 `{dir}`）；进详情＝`GET /api/files/scan-media`（`dir=`＋
 *                 `limit=101`＝PAGE_SIZE+1 的下限哨，逐字取自 `ProjectDetailPanel` 实读）
 *   ③ 结果可见 —— 新建 ⇒ 对话框关＋提示「已创建：<名>」＋列表重拉（第二次 GET）；
 *                 打开 ⇒ **自动进 `#/workspace`**（P-128：打开是显式导航）＋**派重读画布事件**
 *                 （`CANVAS_RELOAD_EVENT_NAME`——列表页「打开」这一跳派；详情页「打开画布」不接 `onSwitched`，
 *                 见 `ProjectsPage.tsx` 的 P-128 订正）；进详情 ⇒ hash 落 `#/projects/<编码目录>`
 *                 ＋详情页上屏（面包屑当前＝名；资产区空态「暂无项目资产」）
 *
 * 覆盖面：三条主链（有数据档）。
 * 不覆盖面：搜索／排序／归档段（另立）；「已在：」已当前分支／失败态（另立）；
 *           真机可达（真布局）归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`ProjectsPanel.tsx` 的 handleCreate／
 *      handleSwitch ＋ `ProjectsPage.tsx` 的接线（`navigate("projects", row.dir)`——
 *      第二段参数就是**完整目录**）。
 * 有牙：已演练——刀A（不点提交）⇒ 新建链必红；刀B（不点「详情」钮）⇒ 进详情必红。
 *   证据＝E 盘《桩层P04-对照-刀A刀B.txt》。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { CANVAS_RELOAD_EVENT_NAME } from "@/comfyui/comfyuiLibraryConstants";
import { byAnchor } from "../helpers/anchors";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const PROJECT_DIR = "D:\\根\\哨兵项目";

/** 列表回体（`{root, current, projects[]}`；行形状照 `projectConstants.ProjectRow`）。 */
const LIST_BODY = {
  root: "D:\\根",
  current: "D:\\根",
  projects: [
    {
      name: "哨兵项目",
      dir: PROJECT_DIR,
      canvasPath: `${PROJECT_DIR}\\canvas.json`,
      isCurrent: false,
      updatedAt: 1000,
      createdAt: 900,
    },
  ],
};

function boot() {
  window.location.hash = "#/home";
  // ★ 路由匹配是 `url.includes(path)` 的**首个命中** ⇒ `/switch` 必须排在
  //   `/api/projects` 前面，否则 switch 的 POST 会被上面那条吃掉（同款坑记在案）。
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    {
      method: "POST",
      path: "/api/projects/switch",
      respond: { ok: true, changed: true, dir: PROJECT_DIR, name: "哨兵项目" },
    },
    {
      method: "POST",
      path: "/api/projects",
      status: 201,
      respond: { root: "D:\\根", project: { name: "新项目", dir: "D:\\根\\新项目" } },
    },
    { method: "GET", path: "/api/projects", respond: LIST_BODY },
    { method: "GET", path: "/api/files/scan-media", respond: { files: [] } },
  ]);
  render(<App />);
  return backend;
}

/** 首页 → 侧栏「项目」→ 列表页上屏（三条链共用的前段）。 */
async function enterProjects(): Promise<void> {
  const navItem = document.querySelector('[data-testid="shell-sidebar"] [data-shell-page-id="projects"]');
  if (navItem === null) throw new Error("侧栏「项目」项不在");
  fireEvent.click(navItem);
  await waitFor(() =>
    expect(document.querySelector('[data-testid="projects-panel"]')).not.toBeNull(),
  );
}

function noticeText(): string {
  return document.querySelector('[data-testid="projects-notice"]')?.textContent ?? "";
}

describe("哨兵 P-04 · 项目三条链", () => {
  it("①③ 新建 ⇒ 对话框 → 填名 → 提交 ⇒ 提示「已创建」＋列表重拉", async () => {
    const backend = boot();
    await enterProjects();
    fireEvent.click(byAnchor("projects-create-open"));
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="create-project-dialog"]')).not.toBeNull(),
    );
    fireEvent.change(byAnchor("create-project-name-input"), { target: { value: "新项目" } });
    fireEvent.click(byAnchor("create-project-submit"));

    await waitFor(() => expect(noticeText()).toContain("已创建：新项目"));
    // 对话框关
    expect(document.querySelector('[data-action-ui-id="create-project-dialog"]')).toBeNull();
    // ② 请求形状：POST /api/projects，体 {name}
    const post = backend.callsTo("/api/projects").find((call) => call.method === "POST");
    expect(post?.body).toEqual({ name: "新项目" });
    // 列表重拉（load() ⇒ 第二次 GET）
    const gets = backend
      .callsTo("/api/projects")
      .filter((call) => call.method === "GET");
    expect(gets.length).toBeGreaterThanOrEqual(2);
  });

  it("①③ 打开 ⇒ 自动进工作台＋派重读画布事件（P-128：显式导航）", async () => {
    const backend = boot();
    await enterProjects();
    let reloadEvents = 0;
    const listener = (): void => {
      reloadEvents += 1;
    };
    window.addEventListener(CANVAS_RELOAD_EVENT_NAME, listener);
    try {
      fireEvent.click(byAnchor("projects-open"));
      // P-128：打开即导航——切完画布进工作台，列表连同「已切换」提示一起卸载。
      await waitFor(() => expect(window.location.hash).toBe("#/workspace"));
      await waitFor(() =>
        expect(document.querySelector('[data-shell-page="workspace"]')).not.toBeNull(),
      );
      expect(document.querySelector('[data-testid="projects-notice"]')).toBeNull();
      // ② 请求形状：POST /api/projects/switch，体 {dir}
      const post = backend.callsTo("/api/projects/switch").find((call) => call.method === "POST");
      expect(post?.body).toEqual({ dir: PROJECT_DIR });
      // ③ 换画布那一跳（App 收听，画布重建）
      expect(reloadEvents).toBeGreaterThanOrEqual(1);
    } finally {
      window.removeEventListener(CANVAS_RELOAD_EVENT_NAME, listener);
    }
  });

  it("①③ 进详情 ⇒ hash 落第二段＋详情页上屏＋资产区空态", async () => {
    const backend = boot();
    await enterProjects();
    fireEvent.click(byAnchor("projects-row-detail"));

    await waitFor(() =>
      expect(window.location.hash).toBe(`#/projects/${encodeURIComponent(PROJECT_DIR)}`),
    );
    await waitFor(() =>
      expect(document.querySelector('[data-testid="project-detail-panel"]')).not.toBeNull(),
    );
    expect(
      document.querySelector('[data-testid="project-detail-breadcrumb-current"]')?.textContent ?? "",
    ).toContain("哨兵项目");
    // ② 请求形状：scan-media 现在有两次调用——首页「最近作品」limit=6（UX-07）
    // 与项目详情资产区 limit=PAGE_SIZE+1=101。原 `find` 取第一个调用，UX-07 加首页
    // 扫描后拿到的是首页那次，断言变歧义；改为两次各自钉住（不断言字符串缩写，
    // 只精确化"取哪一个"，不是削弱）。
    const scans = backend.calls.filter((call) => call.url.includes("/api/files/scan-media"));
    const homeScan = scans.find((call) => call.url.includes("limit=6"));
    expect(homeScan, "首页最近作品扫描 limit=6").toBeTruthy();
    const detailScan = scans.find((call) => call.url.includes("limit=101"));
    expect(detailScan?.url).toContain(`dir=${encodeURIComponent(PROJECT_DIR)}`);
    expect(detailScan?.url).toContain("limit=101");
    // ③ 资产区（空数据档）＝诚实空态
    await waitFor(() =>
      expect(document.querySelector('[data-testid="project-assets-empty"]')).not.toBeNull(),
    );
  });
});
