/**
 * 哨兵 · T-05 侧栏收起／展开 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）T-05。
 * ★ 寻址说明：该钮**没有 `data-action-ui-id`**（台账「缺锚」在案；`shell-sidebar`／
 *   `shell-nav-item` 是 testid 套）——本哨兵走 **testid ＋ 可访问名**寻址；补锚冻结中
 *   （本线不碰 `web/src/**`），**不为此开口**。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 收起钮在（可访问名「收起侧边栏」）、可点
 *   ② 请求对   —— N/A：纯前端组件态；整页挂载的画布 GET 由 mock 后端兜底
 *   ③ 结果可见 —— 点 ⇒ `data-collapsed="true"`＋页名**文本隐**；★ 文档钉的硬规矩
 *                 「**收起不等于失名**」：每项 `aria-label` 仍在（外加 `title` 补悬停）；
 *                 钮的可访问名**随态翻**成「展开侧边栏」且 `aria-expanded=false`；
 *                 再点 ⇒ 复原（文本回、名回）
 *
 * 覆盖面：收起↔展开一整轮 ＋ 收起态的"不失名"契约。
 * 不覆盖面：组头隐藏的视觉（jsdom 不做布局——真机层的事）；页面导航本身（各链自有哨兵）。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`shell/AppSidebar.tsx` 头注（"收起态的一条
 *      硬规矩"与"可访问名随态翻"两节）。
 * 有牙：已演练——刀A（不点收起钮）⇒ 必红（`data-collapsed` 等待超时）；刀B（把"不失名"
 *   期望改错——断 aria-label 为空）⇒ 必红（"expected '偏好' to be ''"＝该断言读的是
 *   真值、能咬）。证据＝E 盘《桩层T05-对照-刀A不点必红.txt》《桩层T05-对照-刀B不失名反证.txt》。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

function boot(): void {
  window.location.hash = "#/home";
  installMockBackend([{ method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY }]);
  render(<App />);
}

function sidebar(): HTMLElement {
  const nav = document.querySelector('[data-testid="shell-sidebar"]');
  if (nav === null) throw new Error("侧栏不在（shell-sidebar）");
  return nav as HTMLElement;
}

/** 按可访问名取钮（收起态名会翻——这正是要断的契约之一）。 */
function collapseButton(name: string): HTMLElement {
  const button = sidebar().querySelector(`button[aria-label="${name}"]`);
  if (button === null) throw new Error(`收起/展开钮不在（aria-label=${name}）`);
  return button as HTMLElement;
}

/** 「偏好」那一项（nav 项带 `data-shell-page-id`，按 id 定位不看文案）。 */
function preferencesItem(): HTMLElement {
  const item = sidebar().querySelector('[data-shell-page-id="preferences"]');
  if (item === null) throw new Error("侧栏项不在（preferences）");
  return item as HTMLElement;
}

describe("哨兵 T-05 · 侧栏收起／展开", () => {
  it("③ 收起 ⇒ data-collapsed＋文本隐；「不失名」＋名随态翻；再点复原", async () => {
    boot();
    await waitFor(() => expect(sidebar().getAttribute("data-collapsed")).toBe("false"));
    expect(preferencesItem().textContent ?? "").toContain("偏好");
    expect(preferencesItem().getAttribute("aria-label")).toBe("偏好");

    fireEvent.click(collapseButton("收起侧边栏"));
    await waitFor(() => expect(sidebar().getAttribute("data-collapsed")).toBe("true"));
    // 文本隐（收起后页名不渲染）——
    expect(preferencesItem().textContent ?? "").toBe("");
    // ★ 硬规矩：收起不等于失名（外加 title 补悬停）。
    expect(preferencesItem().getAttribute("aria-label")).toBe("偏好");
    expect(preferencesItem().getAttribute("title")).toBe("偏好");
    // 钮的可访问名随态翻（说的是"按下去会发生什么"）。
    expect(collapseButton("展开侧边栏").getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(collapseButton("展开侧边栏"));
    await waitFor(() => expect(sidebar().getAttribute("data-collapsed")).toBe("false"));
    expect(preferencesItem().textContent ?? "").toContain("偏好");
    expect(collapseButton("收起侧边栏").getAttribute("aria-expanded")).toBe("true");
  });
});
