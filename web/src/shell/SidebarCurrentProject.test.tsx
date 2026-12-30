/** 侧栏「当前项目」那一格（P-270）。
 *
 * 判据四件：① 子项目显示项目名；② 根画布显示「根画布」——**不拿根目录的文件夹名
 * 冒充项目名**；③ 读不出来时不摆假名字（整格不渲染，且不是静默失败：留一条 warn）；
 * ④ 点它去项目页；切画布事件（`CANVAS_RELOAD_EVENT_NAME`）后重读。
 *
 * 客户端一律注入假实现（不发真请求）。
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CANVAS_RELOAD_EVENT_NAME } from "../comfyui/comfyuiLibraryConstants";
import type { ProjectRow, ProjectsClientLike } from "../projects/projectsApi";
import { SidebarCurrentProject } from "./SidebarCurrentProject";

afterEach(() => {
  vi.restoreAllMocks();
});

function row(overrides: Partial<ProjectRow> & Pick<ProjectRow, "name" | "dir">): ProjectRow {
  return {
    canvasPath: `${overrides.dir}\\canvas.json`,
    isCurrent: false,
    createdAt: 0,
    updatedAt: 0,
    ...overrides,
  };
}

function listResult(root: string, current: string, projects: ProjectRow[]) {
  return { root, current, projects };
}

/** 完整 class token 集（按空白切分）。★ 必须整颗比、不能子串比：
 * `hover:bg-secondary` 里含有 `bg-secondary` 子串，子串比会把「只有 hover 档」
 * 误判成「有静态底」（H26 口径）。 */
function classTokens(element: HTMLElement): Set<string> {
  return new Set(
    (element.getAttribute("class") ?? "").split(/\s+/).filter(Boolean),
  );
}

/** 某伪态下的底色 token（`hover:bg-secondary` / `active:bg-secondary/60`）。
 * P-339 的判据是 computed style 层「active≠hover」；类名层的等价物＝每个伪类
 * 恰好带一颗底色 token（同伪类叠两颗时最终哪颗赢取决于生成顺序，不可静态断言），
 * 且 hover 与 active 两颗不相同。没有 ⇒ null。 */
function backgroundTokenUnder(
  tokens: Set<string>,
  state: "hover" | "active",
): string | null {
  const prefix = `${state}:bg-`;
  const matches = [...tokens].filter((token) => token.startsWith(prefix));
  return matches.length === 1 ? matches[0] : null;
}

function fakeClient(overrides: Partial<ProjectsClientLike> = {}): ProjectsClientLike {
  return {
    listProjects: vi.fn(async () =>
      listResult("D:\\根", "D:\\根\\第一格", [
        row({ name: "第一格", dir: "D:\\根\\第一格", isCurrent: true }),
        row({ name: "第二格", dir: "D:\\根\\第二格" }),
      ]),
    ),
    createProject: vi.fn(async (name: string) => row({ name, dir: `D:\\根\\${name}` })),
    switchProject: vi.fn(async (dir: string) => ({
      ok: true as const,
      changed: true,
      dir,
      name: "第一格",
    })),
    ...overrides,
  };
}

describe("SidebarCurrentProject", () => {
  it("子项目：显示当前项目名（按 isCurrent 找，不靠第一条）", async () => {
    // 列表顺序是后端按最近更新给的——当前那格不一定排第一。这里当前是第一条，
    // 另有一条用例把它挪到第二条，钉住"按 isCurrent 找"。
    render(<SidebarCurrentProject client={fakeClient()} onOpenProjects={() => {}} />);
    await waitFor(() =>
      expect(screen.getByTestId("sidebar-current-project").textContent).toContain("第一格"),
    );
    expect(screen.queryByText("根画布")).toBeNull();
  });

  it("当前那格排在第二条 ⇒ 仍按 isCurrent 找（不拿列表首项冒充）", async () => {
    const client = fakeClient({
      listProjects: vi.fn(async () =>
        listResult("D:\\根", "D:\\根\\第二格", [
          row({ name: "第一格", dir: "D:\\根\\第一格" }),
          row({ name: "第二格", dir: "D:\\根\\第二格", isCurrent: true }),
        ]),
      ),
    });
    render(<SidebarCurrentProject client={client} onOpenProjects={() => {}} />);
    await waitFor(() =>
      expect(screen.getByTestId("sidebar-current-project").textContent).toContain("第二格"),
    );
  });

  it("根画布：显示「根画布」，不拿根目录的文件夹名冒充项目名", async () => {
    const client = fakeClient({
      listProjects: vi.fn(async () =>
        listResult("D:\\测试数据", "D:\\测试数据", [
          // 根目录自己的 basename 是「测试数据」——后端 `_entry_for` 的 name 就是它。
          row({ name: "测试数据", dir: "D:\\测试数据", isCurrent: true, isRoot: true }),
        ]),
      ),
    });
    render(<SidebarCurrentProject client={client} onOpenProjects={() => {}} />);
    await waitFor(() =>
      expect(screen.getByTestId("sidebar-current-project").textContent).toContain("根画布"),
    );
    expect(screen.queryByText("测试数据")).toBeNull();
  });

  it("读不出来 ⇒ 整格不渲染（不摆假名字），并留一条 warn（不静默失败）", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const client = fakeClient({
      listProjects: vi.fn(async () => {
        throw new Error("网关不可达");
      }),
    });
    render(<SidebarCurrentProject client={client} onOpenProjects={() => {}} />);
    await waitFor(() => expect(warn).toHaveBeenCalled());
    expect(screen.queryByTestId("sidebar-current-project")).toBeNull();
  });

  it("没有 isCurrent 那一行（契约破裂）⇒ 同样不摆假名字", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const client = fakeClient({
      listProjects: vi.fn(async () =>
        listResult("D:\\根", "D:\\根\\第一格", [row({ name: "第一格", dir: "D:\\根\\第一格" })]),
      ),
    });
    render(<SidebarCurrentProject client={client} onOpenProjects={() => {}} />);
    await waitFor(() => expect(warn).toHaveBeenCalled());
    expect(screen.queryByTestId("sidebar-current-project")).toBeNull();
  });

  it("点它 ⇒ 去项目页（项目切换与回根入口都在那一页）", async () => {
    const onOpenProjects = vi.fn();
    render(<SidebarCurrentProject client={fakeClient()} onOpenProjects={onOpenProjects} />);
    await waitFor(() => expect(screen.getByTestId("sidebar-current-project")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("sidebar-current-project"));
    expect(onOpenProjects).toHaveBeenCalledTimes(1);
  });

  it("切画布事件（CANVAS_RELOAD_EVENT_NAME）后重读 —— 换项目不回壳也跟手", async () => {
    const client = fakeClient();
    render(<SidebarCurrentProject client={client} onOpenProjects={() => {}} />);
    await waitFor(() => expect(client.listProjects).toHaveBeenCalledTimes(1));
    window.dispatchEvent(new Event(CANVAS_RELOAD_EVENT_NAME));
    await waitFor(() => expect(client.listProjects).toHaveBeenCalledTimes(2));
  });

  it("换页（hashchange）也重读 —— 首读失败后换页即自愈（真机验收撞到的那一格）", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const listProjects = vi
      .fn<ProjectsClientLike["listProjects"]>()
      .mockRejectedValueOnce(new Error("网关刚起，还没就绪"))
      .mockResolvedValueOnce(
        listResult("D:\\根", "D:\\根\\第一格", [
          row({ name: "第一格", dir: "D:\\根\\第一格", isCurrent: true }),
        ]),
      );
    render(
      <SidebarCurrentProject
        client={fakeClient({ listProjects })}
        onOpenProjects={() => {}}
      />,
    );
    await waitFor(() => expect(warn).toHaveBeenCalled());
    expect(screen.queryByTestId("sidebar-current-project")).toBeNull();

    window.dispatchEvent(new Event("hashchange"));

    await waitFor(() =>
      expect(screen.getByTestId("sidebar-current-project").textContent).toContain("第一格"),
    );
  });

  /* ── P-339 族 3：图标/功能按钮（当前项目格）────────────────────────────────
   * 巡检判据（`audit-interaction-states.mjs`）：`activeDiff =
   * styleDiffers(hover, active)`——active 必须与 hover 有 computed style 差。
   * 修前这一格只有 `hover:bg-secondary`，没有 active ⇒ 下面这条当场红。 */
  it("★ P-339：当前项目格有 hover 与 active 两档底色，且两档不是同一颗 token", async () => {
    render(<SidebarCurrentProject client={fakeClient()} onOpenProjects={() => {}} />);
    await waitFor(() =>
      expect(screen.getByTestId("sidebar-current-project")).toBeInTheDocument(),
    );

    const tokens = classTokens(screen.getByTestId("sidebar-current-project"));
    const hoverBackground = backgroundTokenUnder(tokens, "hover");
    const activeBackground = backgroundTokenUnder(tokens, "active");
    expect(hoverBackground, "缺 hover 底色 token").not.toBeNull();
    expect(activeBackground, "缺 active 底色 token").not.toBeNull();
    expect(
      activeBackground,
      "active 与 hover 同一颗底色 token ⇒ 巡检判「缺 active」",
    ).not.toBe(hoverBackground);
  });
});
