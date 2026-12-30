/** 技能清单面板（B9）—— 清单式：有什么・能干什么・快捷键；开关／文件／reload。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SkillsPanel } from "./SkillsPanel";
import type { SkillRow } from "./skillsConstants";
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

function treeBody() {
  return {
    skillName: "paper-collage",
    skillPath: "/skills/paper-collage",
    tree: [
      { name: "SKILL.md", path: "SKILL.md", isDirectory: false, size: 12 },
      {
        name: "assets",
        path: "assets",
        isDirectory: true,
        children: [{ name: "a.png", path: "assets/a.png", isDirectory: false, size: 3 }],
      },
    ],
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
    skillFiles: vi.fn(async () => treeBody()),
    skillFileContent: vi.fn(async () => ({
      content: "# 纸片拼贴\n说明",
      mimeType: "text/markdown",
    })),
    reloadSkills: vi.fn(async () => ({ ok: true })),
    ...overrides,
  };
}

describe("SkillsPanel", () => {
  it("挂载即列清单：显示名＋中文摘要＋快捷键 /name 上屏", async () => {
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("skills-rows")).toBeInTheDocument());
    const rows = screen.getByTestId("skills-rows");
    expect(rows.textContent).toContain("纸片拼贴");
    expect(rows.textContent).toContain("纸片拼贴讲解");
    expect(rows.textContent).toContain("/paper-collage");
    expect(client.listSkills).toHaveBeenCalledTimes(1);
  });

  it("★ 2026-10-29 收窄：面板不上屏目录／环境变量／JSON／文件名（开发面退回）", async () => {
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("skills-rows")).toBeInTheDocument());
    // P-308 那行 `skills-load-note`（三目录 ＋ SKILL.md ＋ skill-permissions.json）已撤。
    expect(screen.queryByTestId("skills-load-note")).toBeNull();
    const text = screen.getByTestId("skills-panel").textContent ?? "";
    for (const token of [
      "~/",
      "StardustCanvas",
      "STARDUST_SKILLS_DIR",
      "EXTRA_SKILLS_DIRS",
      "skill-permissions.json",
      ".json",
      "SKILL.md",
    ]) {
      expect(text, `面板出现开发面字样：${token}`).not.toContain(token);
    }
    // 也没有「复制路径」这类文件入口（面板只有 复制 /name）。
    expect(screen.queryByRole("button", { name: "复制路径" })).toBeNull();
  });

  it("弹层复用：hideTitle 不重复画标题，副题仍在（口径行已撤）", async () => {
    render(<SkillsPanel client={fakeClient()} hideTitle />);
    await waitFor(() => expect(screen.getByTestId("skills-rows")).toBeInTheDocument());
    // 弹层自己已有「技能」标题；面板只在独立成页时画 h2。
    expect(screen.queryByRole("heading", { name: "技能" })).toBeNull();
    expect(screen.getByTestId("skills-panel").textContent).toContain("agent 按需加载");
    expect(screen.queryByTestId("skills-load-note")).toBeNull();
  });

  it("★ 零条时面板不画空态（归页面说明卡）；筛到零条才画一行无路径的提示", async () => {
    // ① 真零条：面板不画 `skills-empty`——那是页面 `SkillsPage` 说明卡的活（消除重复）。
    const emptyClient = fakeClient({ listSkills: vi.fn(async () => []) });
    render(<SkillsPanel client={emptyClient} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-stat-value-total")).toHaveTextContent("0"),
    );
    expect(screen.queryByTestId("skills-empty")).toBeNull();
    expect(screen.queryByTestId("skills-rows")).toBeNull();

    cleanup();

    // ② 有技能、搜索把它滤空：面板给一行反馈（testid 沿用 `skills-empty`，
    //    真机走查 `e2e/controls/ops-skills.spec.ts` 的 skills-search 依赖它）。
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("skills-rows")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("skills-search"), {
      target: { value: "no-such-skill-xyz" },
    });
    expect(screen.getByTestId("skills-empty").textContent).toBe("没有匹配的技能");
  });

  it("列表拉不动：role=alert 显示原话", async () => {
    const client = fakeClient({
      listSkills: vi.fn(async () => {
        throw new Error("skills list failed");
      }),
    });
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain("skills list failed");
  });

  it("搜索：`/paper` 按快捷键过滤；普通词按中文摘要过滤", async () => {
    const client = fakeClient({
      listSkills: vi.fn(async () => [
        row(),
        row({ name: "other", displayNameZh: "别的", summaryZh: "另一个技能" }),
      ]),
    });
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("skills-search")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("skills-search"), { target: { value: "/paper" } });
    expect(screen.getByTestId("skills-rows").textContent).toContain("纸片拼贴");
    expect(screen.getByTestId("skills-rows").textContent).not.toContain("别的");
    fireEvent.change(screen.getByTestId("skills-search"), { target: { value: "另一个" } });
    expect(screen.getByTestId("skills-rows").textContent).toContain("别的");
  });

  it("运行时视图：点「运行时」⇒ runtimeSkills；口径句在", async () => {
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("skills-view-runtime")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("skills-view-runtime"));
    await waitFor(() => expect(client.runtimeSkills).toHaveBeenCalledTimes(1));
    expect(screen.getByTestId("skills-runtime-note").textContent).toContain("降级");
  });

  it("开关：点 ⇒ toggleSkill(name,false)；行回体更新＋回话", async () => {
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-toggle-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-toggle-paper-collage"));
    await waitFor(() => expect(client.toggleSkill).toHaveBeenCalledWith("paper-collage", false));
    await waitFor(() =>
      expect(screen.getByTestId("skills-notice").textContent).toContain("已切换"),
    );
    // P-308：回话必须带生效时机——opencode 实例级缓存，开关要重启应用（Agent 随应用
    // 重启）才生效；不许写成「下次加载」或「立即生效」这样的模糊/假即时说法。
    expect(screen.getByTestId("skills-notice").textContent).toContain("重启应用后生效");
    expect(screen.getByTestId("skills-notice").textContent).not.toContain("立即生效");
    expect(screen.getByTestId("skills-notice").textContent).not.toContain("下次加载");
    expect(screen.getByTestId("skills-rows").textContent).toContain("已停用");
  });

  it("文件：点「文件」⇒ skillFiles；树（目录＋文件）上屏", async () => {
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-files-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-files-paper-collage"));
    await waitFor(() => expect(client.skillFiles).toHaveBeenCalledWith("paper-collage"));
    const tree = await screen.findByTestId("skills-tree");
    expect(tree.textContent).toContain("SKILL.md");
    expect(tree.textContent).toContain("assets");
    expect(tree.textContent).toContain("a.png");
  });

  it("点文件 ⇒ file-content 上屏（文本走 pre）", async () => {
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-files-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-files-paper-collage"));
    const file = await screen.findByTestId("skills-tree-item-SKILL.md");
    fireEvent.click(file);
    await waitFor(() =>
      expect(client.skillFileContent).toHaveBeenCalledWith("paper-collage", "SKILL.md"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("skills-file-content").textContent).toContain("纸片拼贴"),
    );
  });

  it("超大文件：tooLarge ⇒ 「文件过大，未读取」", async () => {
    const client = fakeClient({
      skillFileContent: vi.fn(async () => ({
        content: "",
        mimeType: "text/plain",
        tooLarge: true,
      })),
    });
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-files-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-files-paper-collage"));
    fireEvent.click(await screen.findByTestId("skills-tree-item-SKILL.md"));
    await waitFor(() =>
      expect(screen.getByTestId("skills-file-content").textContent).toContain("文件过大，未读取"),
    );
  });

  it("图片文件：mimeType image/* ⇒ 渲染 data: img", async () => {
    const client = fakeClient({
      skillFileContent: vi.fn(async () => ({ content: "AAAA", mimeType: "image/png" })),
    });
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-files-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-files-paper-collage"));
    fireEvent.click(await screen.findByTestId("skills-tree-item-assets/a.png"));
    const image = await screen.findByTestId("skills-file-image");
    expect(image.getAttribute("src")).toBe("data:image/png;base64,AAAA");
  });

  it("重新加载：点 ⇒ reloadSkills；回话在", async () => {
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("skills-reload")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("skills-reload"));
    await waitFor(() => expect(client.reloadSkills).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByTestId("skills-notice").textContent).toContain("已重新加载"),
    );
  });

  it("★ P-16：重载成功后重新拉清单 ⇒ 盘上新放的技能上屏", async () => {
    // 第一次挂载只有一行；重载后的那一次 GET 带回盘上新放的技能。
    const listSkills = vi
      .fn(async () => [row()])
      .mockResolvedValueOnce([row()])
      .mockResolvedValueOnce([
        row(),
        row({ name: "late-skill", displayNameZh: "迟到技能", summaryZh: "重载后才在盘上" }),
      ]);
    const client = fakeClient({ listSkills });
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getAllByTestId("skills-row")).toHaveLength(1));

    fireEvent.click(screen.getByTestId("skills-reload"));

    // 重载后必须重拉（第二次 GET）——改动前只 setNotice、清单停在挂载时那份。
    await waitFor(() => expect(client.listSkills).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(
        screen.getByTestId("skills-rows").querySelector('[data-skill-name="late-skill"]'),
      ).not.toBeNull(),
    );
    expect(screen.getByTestId("skills-notice").textContent).toContain("已重新加载");
  });

  it("★ P-16：重载失败（后端重扫抛错）⇒ 错误面上屏、旧清单不清空、不出「已重新加载」", async () => {
    const client = fakeClient({
      reloadSkills: vi.fn(async () => {
        throw new Error("skills reload failed: disk gone");
      }),
    });
    render(<SkillsPanel client={client} />);
    await waitFor(() => expect(screen.getAllByTestId("skills-row")).toHaveLength(1));

    fireEvent.click(screen.getByTestId("skills-reload"));

    await waitFor(() => expect(screen.getByTestId("skills-error")).toBeInTheDocument());
    expect(screen.getByTestId("skills-error").textContent).toContain("disk gone");
    expect(screen.queryByTestId("skills-notice")).toBeNull();
    // 防御：失败不得把已上屏的旧清单清掉，也不得再发一次清单请求。
    expect(screen.getAllByTestId("skills-row")).toHaveLength(1);
    expect(screen.getByTestId("skills-rows").textContent).toContain("纸片拼贴");
    expect(client.listSkills).toHaveBeenCalledTimes(1);
  });

  it("复制调用键：写剪贴板 `/name`＋回话", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-copy-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-copy-paper-collage"));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("/paper-collage"));
    await waitFor(() =>
      expect(screen.getByTestId("skills-notice").textContent).toContain("已复制 /paper-collage"),
    );
  });

  it("★ P-17：剪贴板写失败 ⇒ role=alert 出错误、不出「已复制」", async () => {
    const failure = new Error("denied by permission");
    const writeText = vi.fn(async () => {
      throw failure;
    });
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-copy-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-copy-paper-collage"));
    await waitFor(() => expect(screen.getByTestId("skills-error")).toBeInTheDocument());
    expect(screen.getByTestId("skills-error").textContent).toContain("复制失败");
    expect(screen.getByTestId("skills-error").textContent).toContain("denied by permission");
    expect(screen.queryByTestId("skills-notice")).toBeNull();
    expect(errorSpy).toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it("★ P-17：剪贴板不存在 ⇒ 同样报错，不假装「已复制」", async () => {
    Object.defineProperty(navigator, "clipboard", {
      value: undefined,
      configurable: true,
    });
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const client = fakeClient();
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-copy-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-copy-paper-collage"));
    await waitFor(() => expect(screen.getByTestId("skills-error")).toBeInTheDocument());
    expect(screen.getByTestId("skills-error").textContent).toContain("复制失败");
    expect(screen.queryByTestId("skills-notice")).toBeNull();
    expect(errorSpy).toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it("文件拉不动：role=alert 出原话", async () => {
    const client = fakeClient({
      skillFiles: vi.fn(async () => {
        throw new Error('Skill "gone" not found');
      }),
    });
    render(<SkillsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("skills-files-paper-collage")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("skills-files-paper-collage"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain("Skill \"gone\" not found");
  });

  it("★ 加载中：清单未回来前不画假空态/假零统计（零条也不画空态——归页面说明卡）", async () => {
    let resolveList: (rows: SkillRow[]) => void = () => undefined;
    const pending = new Promise<SkillRow[]>((resolve) => {
      resolveList = resolve;
    });
    const client = fakeClient({ listSkills: vi.fn(() => pending) });
    render(<SkillsPanel client={client} />);

    // 首帧：请求已发、结果未回——这时候不能显示空态，也不能显示 0 的统计。
    await waitFor(() => expect(client.listSkills).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("skills-empty")).toBeNull();
    expect(screen.queryByTestId("skills-stats")).toBeNull();
    expect(screen.queryByTestId("skills-rows")).toBeNull();
    expect(screen.getByTestId("skills-panel")).toBeInTheDocument();

    await act(async () => {
      resolveList([]);
    });
    // 真零条：面板照旧不画空态（2026-10-29 收窄后归页面 `SkillsPage` 的说明卡），
    // 统计照实给 0（不是"没读到"）。
    await waitFor(() =>
      expect(screen.getByTestId("skills-stat-value-total")).toHaveTextContent("0"),
    );
    expect(screen.queryByTestId("skills-empty")).toBeNull();
    expect(screen.queryByTestId("skills-rows")).toBeNull();
  });

  it("★ 首拉失败：错误面上屏；点「重新加载」重试成功并换成新清单", async () => {
    const listSkills = vi
      .fn<() => Promise<SkillRow[]>>()
      .mockRejectedValueOnce(new Error("skills list failed: gateway down"))
      .mockResolvedValueOnce([
        row({ name: "retry-skill", displayNameZh: "重试技能", summaryZh: "第二次才回来" }),
      ]);
    const client = fakeClient({ listSkills });
    render(<SkillsPanel client={client} />);

    await waitFor(() => expect(screen.getByTestId("skills-error")).toBeInTheDocument());
    expect(screen.getByTestId("skills-error").textContent).toContain("gateway down");
    expect(screen.queryByTestId("skills-rows")).toBeNull();

    fireEvent.click(screen.getByTestId("skills-reload"));

    await waitFor(() => expect(client.listSkills).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.getByTestId("skills-rows").textContent).toContain("重试技能"),
    );
    expect(screen.queryByTestId("skills-error")).toBeNull();
    expect(screen.getByTestId("skills-notice").textContent).toContain("已重新加载");
  });
});
