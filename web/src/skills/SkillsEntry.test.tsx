/** 技能入口（P-308）—— agent 对话框里的「技能」钮 ＋ 弹层。
 *
 * 守的是**入口这一跳**（不是面板本身，面板由 `SkillsPanel.test.tsx` 管）：
 * ① 点开才挂面板（不白占聊天区）；② 弹层有名字与口径句（技能由 agent 侧提供、开关下次加载
 * 生效——2026-10-29 收窄后不再写目录/env/JSON）；③ 面板里的开关照走同一条 `toggleSkill`，
 * 回话带生效时机；④ 能关、焦点能回。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { SkillsEntry } from "./SkillsEntry";
import type { SkillsClient } from "./skillsApi";

afterEach(cleanup);

function row(overrides: Record<string, unknown> = {}) {
  return {
    name: "paper-collage",
    summary: "Paper collage explainers",
    summaryZh: "纸片拼贴讲解",
    description: "纯文本能力",
    enabled: true,
    source: "user",
    tools: [],
    tags: [],
    tagsCn: [],
    creator: "",
    triggerWords: ["拼贴"],
    guidePrompt: "guide",
    guidePromptEn: "guide",
    displayNameZh: "纸片拼贴",
    version: "1.0.0",
    updatedAt: 1760000000000,
    ...overrides,
  };
}

function fakeClient(overrides: Partial<SkillsClient> = {}): SkillsClient {
  return {
    listSkills: vi.fn(async () => [row()]),
    runtimeSkills: vi.fn(async () => [row()]),
    toggleSkill: vi.fn(async (_name: string, enabled: boolean) => ({
      ok: true,
      skill: row({ enabled }),
      userOverrides: enabled ? {} : { [row().name]: "deny" },
      restartRequired: true,
    })),
    skillFiles: vi.fn(async () => ({
      skillName: "paper-collage",
      skillPath: "/skills/paper-collage",
      tree: [],
    })),
    skillFileContent: vi.fn(async () => ({ content: "", mimeType: "text/markdown" })),
    reloadSkills: vi.fn(async () => ({ ok: true })),
    ...overrides,
  };
}

describe("SkillsEntry（P-308：agent 对话框里的技能入口）", () => {
  it("入口钮默认不展开；点开才挂面板，弹层有名字与口径句", async () => {
    const client = fakeClient();
    render(<SkillsEntry client={client} />);

    expect(screen.getByTestId("skills-entry")).toBeInTheDocument();
    expect(screen.queryByTestId("skills-panel")).toBeNull();

    fireEvent.click(screen.getByTestId("skills-entry"));

    const dialog = await screen.findByTestId("skills-entry-dialog");
    expect(dialog).toBeInTheDocument();
    // 无障碍名走 Radix Title（不是 aria-label 糊上去的）——读屏听到的就是「技能」。
    expect(screen.getByRole("dialog")).toHaveAccessibleName("技能");
    // 口径句（P-308，2026-11-04 订正）：技能由 agent 侧提供；开关要重启应用后生效。
    expect(dialog.textContent).toContain("agent 侧提供");
    expect(dialog.textContent).toContain("重启应用后生效");
    // 反话禁入：口径句不许写成「立即生效」或含糊的「下次加载」。
    expect(dialog.textContent).not.toContain("立即生效");
    expect(dialog.textContent).not.toContain("下次加载");
    // 反向（同一条收窄）：弹层含面板，都不许上屏目录／环境变量／JSON／文件名。
    for (const token of [
      "~/",
      "StardustCanvas",
      "STARDUST_SKILLS_DIR",
      "EXTRA_SKILLS_DIRS",
      "skill-permissions.json",
      ".json",
      "SKILL.md",
    ]) {
      expect(dialog.textContent, `弹层出现开发面字样：${token}`).not.toContain(token);
    }
    expect(screen.queryByRole("button", { name: "复制路径" })).toBeNull();
    await waitFor(() => expect(screen.getByTestId("skills-rows")).toBeInTheDocument());
  });

  it("弹层里的开关照走 toggleSkill；回话带生效时机", async () => {
    const client = fakeClient();
    render(<SkillsEntry client={client} />);
    fireEvent.click(screen.getByTestId("skills-entry"));
    await screen.findByTestId("skills-toggle-paper-collage");

    fireEvent.click(screen.getByTestId("skills-toggle-paper-collage"));

    await waitFor(() =>
      expect(client.toggleSkill).toHaveBeenCalledWith("paper-collage", false),
    );
    await waitFor(() => {
      const notice = screen.getByTestId("skills-notice").textContent ?? "";
      expect(notice).toContain("已切换");
      expect(notice).toContain("重启应用后生效");
      expect(notice).not.toContain("立即生效");
      expect(notice).not.toContain("下次加载");
    });
  });

  it("关闭钮收起弹层", async () => {
    render(<SkillsEntry client={fakeClient()} />);
    fireEvent.click(screen.getByTestId("skills-entry"));
    await screen.findByTestId("skills-entry-dialog");

    fireEvent.click(screen.getByTestId("skills-entry-close"));

    await waitFor(() => expect(screen.queryByTestId("skills-entry-dialog")).toBeNull());
  });

  it("受控开合：open=true 直接开；关闭只回调，不自行改 open", async () => {
    const onOpenChange = vi.fn();
    render(<SkillsEntry client={fakeClient()} open onOpenChange={onOpenChange} />);

    expect(screen.getByTestId("skills-entry-dialog")).toBeInTheDocument();
    // 等面板那一枪取数落定再点关闭：不留 act() 告警（回归里"绿但吵"是假绿的一种）。
    await screen.findByTestId("skills-rows");
    fireEvent.click(screen.getByTestId("skills-entry-close"));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    // 受控方没把 open 改掉 ⇒ 弹层仍在（受控语义，不偷改）。
    expect(screen.getByTestId("skills-entry-dialog")).toBeInTheDocument();
  });
});
