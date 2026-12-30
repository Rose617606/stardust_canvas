/**
 * 哨兵 · P-03 技能包：技能开关 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）P-03。
 * 路线（从入口走）：首页 → 侧栏「技能包」→ 行列表 → 开关一开一关（两档各一测）。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 行在（`skills-row`）＋开关钮在（`skills-toggle-<名>`）
 *   ② 请求对   —— `POST /api/skills/<名>/toggle`，体 `{enabled}`
 *   ③ 结果可见 —— 行内状态文案翻（已停用↔已启用）＋行上钮文案翻（说的是"按下去会做什么"
 *                 ——终态与钮名相反，两处都断）＋提示「已切换 · <名> → <已启用|已停用>」
 *
 * 覆盖面：开关**两个方向**（两档夹具：停用→启用／启用→停用；静态 mock——夹具即期望态）。
 * 不覆盖面：搜索／视图切换／文件树／复制（另立）；失败态；真机可达（真布局）归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`skills/skillsConstants.ts` 的 `SkillRow`／
 *      `skillsToggleNotice`；`SkillsPanel.tsx` 的 handleToggle。
 * 有牙：已演练——刀A（不点开关，两处同断）⇒ **2/2 必红**；刀B（把 it1 的体期望反断成
 *   `{enabled:false}`）⇒ it1🔴／**it2🟢**（体比较独立咬合——"expected { enabled: true }
 *   to deeply equal { enabled: false }"）。证据＝E 盘《桩层P03-对照-两刀.txt》（两跑同文件）。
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

/** 一行技能（形状照 `SkillRow` 十七格；测试只喂面板真读的几格＋补齐形状）。 */
function skillRow(enabled: boolean) {
  return {
    name: "哨兵技能",
    summary: "sentinel skill",
    summaryZh: "哨兵用技能",
    description: "",
    enabled,
    source: "local",
    tools: [],
    tags: [],
    tagsCn: [],
    creator: "",
    triggerWords: [],
    guidePrompt: "",
    guidePromptEn: "",
    displayNameZh: "哨兵技能",
    version: "1",
    updatedAt: 1,
  };
}

/** 起栈：列表＝裸数组（`GET /api/skills`）；开关回体＝`{ok, skill, userOverrides}`。 */
function boot(startEnabled: boolean, nextEnabled: boolean) {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/skills", respond: [skillRow(startEnabled)] },
    {
      method: "POST",
      path: "/toggle",
      respond: { ok: true, skill: skillRow(nextEnabled), userOverrides: {} },
    },
  ]);
  render(<App />);
  return backend;
}

/** 首页 → 侧栏「技能包」→ 行上屏。 */
async function enterSkills(): Promise<void> {
  const navItem = document.querySelector('[data-testid="shell-sidebar"] [data-shell-page-id="skills"]');
  if (navItem === null) throw new Error("侧栏「技能包」项不在");
  fireEvent.click(navItem);
  await waitFor(() =>
    expect(document.querySelector('[data-testid="skills-row"]')).not.toBeNull(),
  );
}

function statusText(): string {
  const row = document.querySelector('[data-testid="skills-row"]');
  return row?.textContent ?? "";
}

function noticeText(): string {
  return document.querySelector('[data-testid="skills-notice"]')?.textContent ?? "";
}

describe("哨兵 P-03 · 技能开关", () => {
  it("①③ 停用 → 启用：状态翻、钮名翻（说的是下一步）、提示上屏", async () => {
    const backend = boot(false, true);
    await enterSkills();
    expect(statusText()).toContain("已停用");
    expect(
      document.querySelector('[data-testid="skills-toggle-哨兵技能"]')?.textContent ?? "",
    ).toContain("已启用");

    fireEvent.click(
      document.querySelector('[data-testid="skills-toggle-哨兵技能"]') as HTMLElement,
    );
    await waitFor(() => expect(noticeText()).toContain("已切换 · 哨兵技能 → 已启用"));
    expect(statusText()).toContain("已启用");
    expect(
      document.querySelector('[data-testid="skills-toggle-哨兵技能"]')?.textContent ?? "",
    ).toContain("已停用");
    // ② 请求形状：体 {enabled:true}（URL 带编码后的名）
    const post = backend.callsTo("/toggle").find((call) => call.method === "POST");
    expect(post?.body).toEqual({ enabled: true });
    expect(post?.url).toContain(encodeURIComponent("哨兵技能"));
  });

  it("①③ 启用 → 停用：反向也翻（体 {enabled:false}）", async () => {
    const backend = boot(true, false);
    await enterSkills();
    expect(statusText()).toContain("已启用");

    fireEvent.click(
      document.querySelector('[data-testid="skills-toggle-哨兵技能"]') as HTMLElement,
    );
    await waitFor(() => expect(noticeText()).toContain("已切换 · 哨兵技能 → 已停用"));
    expect(statusText()).toContain("已停用");
    const post = backend.callsTo("/toggle").find((call) => call.method === "POST");
    expect(post?.body).toEqual({ enabled: false });
  });
});
