/** 外壳（侧边栏 ＋ 内容区）的行为契约。
 *
 * 钉两件事：① **八页都切得到**——每个 hash 都落出一个自己的页壳，不许白屏；
 * ② **画布只住在工作台那一页**——它是"落地页"，不是"到处都在"。
 *
 * ★ 本包**不动顶栏**（方案 §6 包 1：顶栏 19 钮先原样留着，保证随时可回退）——
 * 所以这里也**不断言顶栏**，那是 App.tsx 的事。
 */

import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ProjectsClientLike } from "../projects/projectsApi";

import { AppShell } from "./AppShell";
import { SHELL_PAGES } from "./shellConstants";
import { pageHash } from "./useHashRoute";

function renderShell(projectsClient?: ProjectsClientLike) {
  return render(
    <AppShell
      workspace={<div data-testid="canvas-slot" />}
      projectsClient={projectsClient}
    />,
  );
}

afterEach(() => {
  window.location.hash = "";
});

describe("AppShell", () => {
  it("★ 八个页各自切得到，且落出属于自己 id 的页壳", () => {
    for (const page of SHELL_PAGES) {
      window.location.hash = pageHash(page.id);
      const view = renderShell();
      const shells = document.querySelectorAll(
        `[data-shell-page="${page.id}"]`,
      );
      expect(shells, page.id).toHaveLength(1);
      // 同一时刻只应有一页在屏上（切页是替换，不是叠加）。
      expect(document.querySelectorAll("[data-shell-page]"), page.id).toHaveLength(1);
      view.unmount();
    }
  });

  it("每页的页头写着那一页的页名", () => {
    for (const page of SHELL_PAGES) {
      window.location.hash = pageHash(page.id);
      const view = renderShell();
      expect(
        screen.getByRole("heading", { name: page.label }),
        page.id,
      ).toBeInTheDocument();
      view.unmount();
    }
  });

  it("画布槽位只住在工作台页；切到别页就没了", () => {
    window.location.hash = pageHash("workspace");
    const view = renderShell();
    expect(screen.getByTestId("canvas-slot")).toBeInTheDocument();
    view.unmount();

    window.location.hash = pageHash("assets");
    const other = renderShell();
    expect(screen.queryByTestId("canvas-slot")).toBeNull();
    other.unmount();
  });

  it("空 hash ⇒ 落在默认页（工作台），不是白屏", () => {
    window.location.hash = "";
    renderShell();
    expect(document.querySelector('[data-shell-page="workspace"]')).toBeTruthy();
  });

  it("认不出的 hash ⇒ 也落默认页，不白屏（兜底口径见 useHashRoute 头注）", () => {
    window.location.hash = "#/nope";
    renderShell();
    expect(document.querySelector('[data-shell-page="workspace"]')).toBeTruthy();
  });

  it("侧边栏与内容区同框（外壳＝两栏）", () => {
    renderShell();
    expect(screen.getByTestId("shell-sidebar")).toBeInTheDocument();
    expect(screen.getByTestId("shell-content")).toBeInTheDocument();
  });

  it("P-270：壳层把项目客户端交给侧栏 ⇒ 当前项目名上屏（不只在项目页看得见）", async () => {
    // 牙：AppShell 不把 `projectsClient` 传给 `AppSidebar` ⇒ 本格没有名字 ⇒ 红。
    const projectsClient: ProjectsClientLike = {
      listProjects: vi.fn(async () => ({
        root: "D:\\根",
        current: "D:\\根\\第一格",
        projects: [
          {
            name: "第一格",
            dir: "D:\\根\\第一格",
            canvasPath: "D:\\根\\第一格\\canvas.json",
            isCurrent: true,
            createdAt: 0,
            updatedAt: 0,
          },
        ],
      })),
      createProject: vi.fn(),
      switchProject: vi.fn(),
    };
    window.location.hash = pageHash("workspace");
    renderShell(projectsClient);

    await waitFor(() =>
      expect(screen.getByTestId("sidebar-current-project")).toHaveTextContent("第一格"),
    );
  });
});
