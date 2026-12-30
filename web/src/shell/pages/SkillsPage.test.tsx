/** 技能页（包 6 · 搬页；P-357 补「定位＋空态」）的行为契约。
 *
 * 背景：这一面在 `/_app/skills/`（**简化版**——方案 §四 该行自己写着），本仓此前落成
 * 顶栏钮＋浮层（`SkillsEntry`）。包 6 把浮层搬进页面主体。
 *
 * ★ **这一页与前四页都不一样**：§8.2 给它写的是「模板 - 标准列表」（**取简化形：列表＋开关，
 * 无详情**），**只有一个面** —— 不套页签、不分上下段、不分左右栏。
 *
 * ## P-357（2026-10-29）：零技能时，用户要看得懂这一页是干什么的
 *
 * 用户原话「技能页面 目前没有技能 我还不知道怎么测试」。已核事实：`GET /api/skills` 真回
 * `[]`、安装包不带技能、技能只对 **agent** 有意义（不是画布生成功能）。⇒ 本页零条时在面板
 * 上方挂一张说明卡，**只说两件事**：这是什么／本版为什么空。
 *
 * ★★ **2026-10-29 口径收窄（e1 定案）**：技能页只回答"你的 agent 会什么"，**不做文件管理面**
 * ——**不在用户页面显示技能目录路径、环境变量、JSON、"复制路径"按钮或任何安装/文件操作入口**。
 * 本件因此有一条**反向**断言（第 ⑤ 条）：空态里**不许出现**这些字样与按钮。以后谁想"顺手把
 * 目录贴上去"，这条会先红。
 *
 * 钉的几件事（每一件都是"改坏了会红"）：
 * ① 页头说明定位为「Agent 技能」（给 AI 助手用的技能包，不是画布生成功能）；h1 仍与侧栏
 *   导航同名「技能包」——那条由 `shell/AppShell.test.tsx` 的页名守卫钉着，本件不重复钉；
 * ② ★ **面板在页面主体里、不在对话框里**——这一条就是"搬页"本身；
 * ③ ★ **页里没有页签**——它只有一个面；
 * ④ ★ **空态可达**：零条时说明卡在面板上方（不需要先有技能才看得到说明）；
 * ⑤ ★ **空态说清两件事 ＋ 不出现路径/环境变量/复制按钮**；
 * ⑥ ★ **有技能时不显示空态**；读失败时也不显示（不把"没读到"装成"没有"）；
 * ⑦ ★ **面板重新取到技能后空态自己消失**——页面不自己重复发 GET，而是"听见"面板的取数
 *    （`SkillsPage.observeSkillsClient`）：否则用户在面板点「重新加载」把技能取回来了，
 *    顶上那张"还没有技能"还挂着，恰好骗在成功的当口。
 *
 * ## 本件证不了的三件（别把这几条记成本件跑绿的）
 *
 * - **真面板的锚**（`data-testid="skills-panel"`）与它自己的列表/开关/复制 `/name`——本件把
 *   面板**打了桩**，桩只模拟面板「挂载即取数」这一条契约；真身由 `skills/SkillsPanel.test.tsx` 管。
 * - **布局**——说明卡会不会把面板挤坏、滚动区好不好使，jsdom 不做布局；归真机走查。
 * - **agent 侧到底会不会加载技能**——那是另一条线（openCode 侧），本页只反映清单。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { SkillsClient } from "../../skills/skillsApi";
import type { SkillRow } from "../../skills/skillsConstants";
import { SkillsPage } from "./SkillsPage";

/** 面板桩：照真面板的两种契约——**挂载即取数**、取到才渲染。 */
vi.mock("../../skills/SkillsPanel", async () => {
  const { useEffect, useState } = await import("react");
  return {
    SkillsPanel: ({ client }: { client: SkillsClient }) => {
      const [state, setState] = useState<{ status: "pending" | "ok" | "failed"; count: number }>(
        { status: "pending", count: 0 },
      );
      const load = (): void => {
        void client
          .listSkills()
          .then((rows) => setState({ status: "ok", count: rows.length }))
          .catch(() => setState({ status: "failed", count: 0 }));
      };
      useEffect(() => {
        void client
          .listSkills()
          .then((rows) => setState({ status: "ok", count: rows.length }))
          .catch(() => setState({ status: "failed", count: 0 }));
      }, [client]);
      return (
        <div
          data-testid="skills-panel-stub"
          data-fetch-status={state.status}
          data-row-count={String(state.count)}
        >
          {/* 模拟面板的「重新加载」后再取一次：钉"页面跟着更新空态"。 */}
          <button type="button" data-testid="skills-panel-stub-refetch" onClick={load}>
            refetch
          </button>
        </div>
      );
    },
  };
});

afterEach(cleanup);

function skillRow(name: string): SkillRow {
  return {
    name,
    summary: `${name} summary`,
    summaryZh: `${name} 摘要`,
    description: `${name} description`,
    enabled: true,
    source: "user",
    tools: [],
    tags: [],
    tagsCn: [],
    creator: "test",
    triggerWords: [],
    guidePrompt: "",
    guidePromptEn: "",
    displayNameZh: name,
    version: "1.0.0",
    updatedAt: 0,
  };
}

interface FakeSkillsClient {
  readonly client: SkillsClient;
  readonly listSkills: ReturnType<typeof vi.fn>;
  setRows(next: SkillRow[]): void;
  setFailure(failing: boolean): void;
}

/** 假客户端：`rows` 是它的"盘"——读几次都算（面板会读两次：挂载 ＋ 重新加载）。 */
function createFakeSkillsClient(initialRows: SkillRow[]): FakeSkillsClient {
  let rows = initialRows;
  let failing = false;
  const listSkills = vi.fn(async () => {
    if (failing) throw new Error("skills request failed");
    return rows;
  });
  const notUsed = async (): Promise<never> => {
    throw new Error("本件不该调用这个方法");
  };
  return {
    client: {
      listSkills,
      runtimeSkills: listSkills,
      toggleSkill: notUsed,
      skillFiles: notUsed,
      skillFileContent: notUsed,
      reloadSkills: async () => ({ ok: true }),
    },
    listSkills,
    setRows: (next) => {
      rows = next;
    },
    setFailure: (next) => {
      failing = next;
    },
  };
}

function renderPage(rows: SkillRow[]): FakeSkillsClient {
  const fake = createFakeSkillsClient(rows);
  render(<SkillsPage clients={{ skills: fake.client }} />);
  return fake;
}

describe("SkillsPage", () => {
  it("页头写着「技能包」，说明里定位为「Agent 技能」＋给 AI 助手用", async () => {
    renderPage([]);
    // 等面板那一枪取数落定再断言：不留 act() 告警（回归里的"绿但吵"是假绿的一种）。
    await screen.findByTestId("skills-page-empty");
    const heading = screen.getByRole("heading", { level: 1 });
    // h1 与侧栏导航同名（`shell/AppShell.test.tsx`「每页的页头写着那一页的页名」钉着）。
    expect(heading).toHaveTextContent("技能包");
    const headerText = heading.closest("header")?.textContent ?? "";
    expect(headerText).toContain("Agent 技能");
    expect(headerText).toContain("AI 助手");
    expect(headerText).toContain("不是画布生成功能");
  });

  it("★ 面板在页面主体里、不在对话框里（「搬页」本身）", async () => {
    renderPage([]);
    await screen.findByTestId("skills-page-empty");
    const panel = screen.getByTestId("skills-panel-stub");
    expect(panel.closest('[data-shell-page="skills"]')).not.toBeNull();
    // 搬页＝把 `Dialog` 那层壳摘掉；壳还在 ⇒ 红。
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("★ 页里没有页签 —— 这一页只有一个面（不套前四页那几种形态）", async () => {
    renderPage([]);
    await screen.findByTestId("skills-page-empty");
    expect(screen.queryAllByRole("tab")).toHaveLength(0);
  });

  it("★ 空态可达：零条时说明卡就在面板上方（不要求先有技能）", async () => {
    renderPage([]);
    const guide = await screen.findByTestId("skills-page-empty");
    const panel = screen.getByTestId("skills-panel-stub");
    expect(guide.parentElement).toBe(panel.parentElement);
    // 说明卡在面板**上面**（顺序承重：先看到"这是什么/为什么空"，再看到面板）。
    expect(guide.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
  });

  it("★ 空态说清两件事：这是什么／本版为什么空", async () => {
    renderPage([]);
    const guide = await screen.findByTestId("skills-page-empty");
    expect(guide.textContent).toContain("这是什么：");
    expect(guide.textContent).toContain("为什么是空的：");
    // 定位：技能只对 agent 有意义，不是画布生成功能。
    expect(guide.textContent).toContain("不是画布生成功能");
    // 空的理由：不随包带技能，技能由 agent 侧提供；本页只反映 agent 当前会什么。
    expect(guide.textContent).toContain("不随包带技能");
    expect(guide.textContent).toContain("agent 侧提供");
    expect(guide.textContent).toContain("agent 当前会什么");
  });

  it("★ 空态不出现文件管理面：目录路径／环境变量／JSON／复制按钮一律不上屏（2026-10-29 收窄）", async () => {
    renderPage([]);
    const guide = await screen.findByTestId("skills-page-empty");
    const text = guide.textContent ?? "";
    expect(text).not.toContain("~/");
    expect(text).not.toContain("StardustCanvas");
    expect(text).not.toContain("STARDUST_SKILLS_DIR");
    expect(text).not.toContain("EXTRA_SKILLS_DIRS");
    expect(text).not.toContain(".json");
    expect(text).not.toContain("SKILL.md");
    // 整页同样干净（页头说明也不许夹带开发面信息；面板在本件是桩，
    // 面板自身的反向断言由 `skills/SkillsPanel.test.tsx`／`SkillsEntry.test.tsx` 管）。
    const pageText = document.body.textContent ?? "";
    for (const token of [
      "~/",
      "StardustCanvas",
      "STARDUST_SKILLS_DIR",
      "EXTRA_SKILLS_DIRS",
      "skill-permissions.json",
      ".json",
      "SKILL.md",
    ]) {
      expect(pageText, `页上出现开发面字样：${token}`).not.toContain(token);
    }
    // 任何安装/文件操作入口都不许有：说明卡里零个按钮，页面上也没有「复制路径」。
    expect(guide.querySelectorAll("button")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "复制路径" })).toBeNull();
  });

  it("★ 有技能时不显示空态（内容槽里只剩面板这一件）", async () => {
    renderPage([skillRow("paper-collage"), skillRow("another")]);
    const panel = screen.getByTestId("skills-panel-stub");
    await waitFor(() => {
      expect(panel).toHaveAttribute("data-fetch-status", "ok");
    });
    expect(screen.queryByTestId("skills-page-empty")).toBeNull();
    const slot = panel.parentElement;
    expect(slot?.children).toHaveLength(1);
  });

  it("★ 读失败时不显示空态（不把「没读到」装成「没有」）", async () => {
    const fake = createFakeSkillsClient([]);
    fake.setFailure(true);
    render(<SkillsPage clients={{ skills: fake.client }} />);
    const panel = screen.getByTestId("skills-panel-stub");
    await waitFor(() => {
      expect(panel).toHaveAttribute("data-fetch-status", "failed");
    });
    expect(screen.queryByTestId("skills-page-empty")).toBeNull();
  });

  it("★ 面板重新取到技能后，空态自己消失（页面「听见」面板的取数，不重复发 GET）", async () => {
    const fake = renderPage([]);
    await screen.findByTestId("skills-page-empty");

    fake.setRows([skillRow("paper-collage")]);
    fireEvent.click(screen.getByTestId("skills-panel-stub-refetch"));

    await waitFor(() => {
      expect(screen.queryByTestId("skills-page-empty")).toBeNull();
    });
    // 页面没有自己再发一条清单请求：两次读取全来自面板（挂载一次 ＋ 重新加载一次）。
    expect(fake.listSkills).toHaveBeenCalledTimes(2);
  });
});
