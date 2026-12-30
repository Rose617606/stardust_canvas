/** Chat 的 Skill **选择页**（2026-10-30 用户终稿）。
 *
 * 守四件事：
 * ① 列**真实**清单（`SkillsClient.listSkills()`），禁用项如实标「已停用」且不可选；
 * ② 点选 = 输入框插入 `/<name> ` **＋** 一枚 chip；
 * ③ 发送帧带 `selected_skills`；chip 移除后帧里不再有它；
 * ④ 弹层是选择页不是管理页：没有开关/重载/文件/统计。
 */

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CanvasSocket } from "../canvas/canvasSocket";
import type { ModelCatalogClient } from "../modelCatalog/modelCatalogApi";
import type { SkillsClient } from "../skills/skillsApi";
import type { SkillRow } from "../skills/skillsConstants";
import type { UploadClient } from "../upload/uploadApi";
import { AgentChatSidebar } from "./AgentChatSidebar";
import type { ChatWorkflowListClient } from "./useChatModels";

interface FakeSocket {
  isConnected: boolean;
  sent: Record<string, unknown>[];
  send(frame: unknown): boolean;
  subscribe(listener: (message: unknown) => void): () => void;
  subscribeConnection(listener: (connected: boolean) => void): () => void;
  emit(frame: unknown): void;
}

function createFakeSocket(): FakeSocket {
  const listeners = new Set<(message: unknown) => void>();
  return {
    isConnected: true,
    sent: [],
    send(frame: unknown): boolean {
      this.sent.push(frame as Record<string, unknown>);
      return true;
    },
    subscribe(listener: (message: unknown) => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    subscribeConnection: () => () => {},
    emit(frame: unknown): void {
      for (const listener of listeners) listener(frame);
    },
  };
}

function skillRow(overrides: Partial<SkillRow> = {}): SkillRow {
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
    triggerWords: [],
    guidePrompt: "",
    guidePromptEn: "",
    displayNameZh: "纸片拼贴",
    version: "1.0.0",
    updatedAt: 1760000000000,
    ...overrides,
  };
}

function createFakeSkills(rows: SkillRow[]): SkillsClient {
  return {
    listSkills: vi.fn(async () => rows),
    runtimeSkills: vi.fn(async () => rows),
    toggleSkill: vi.fn(),
    skillFiles: vi.fn(),
    skillFileContent: vi.fn(),
    reloadSkills: vi.fn(),
  } as unknown as SkillsClient;
}

const CATALOG: ModelCatalogClient = {
  catalog: async () => ({
    imageModels: [],
    videoModels: [],
    audioModels: [],
    textModels: [{ id: "alpha/alpha_high", name: "Claude Opus 4.6" }],
    defaultTextModelId: "alpha/alpha_high",
  }),
  catalogConfig: async () => {
    throw new Error("unused");
  },
  imageModels: async () => [],
  videoModels: async () => [],
  speechModels: async () => [],
  mentionModels: async () => [],
  concurrencyLimits: async () => ({ items: [] }),
  concurrencyUsage: async () => ({ items: [] }),
} as unknown as ModelCatalogClient;

const UPLOAD: UploadClient = { uploadFile: vi.fn() } as unknown as UploadClient;
/** P-405：空工作流清单（单测不拨真网关；本文件不验图片/视频组）。 */
const WORKFLOW_CLIENT: ChatWorkflowListClient = {
  listWorkflows: () => Promise.resolve([]),
};

function mount(socket: FakeSocket, skills: SkillsClient) {
  return render(
    <AgentChatSidebar
      socket={socket as unknown as CanvasSocket}
      canvasNodes={[]}
      modelCatalogClient={CATALOG}
      workflowClient={WORKFLOW_CLIENT}
      uploadClient={UPLOAD}
      skillsClient={skills}
    />,
  );
}

async function openPanel(): Promise<void> {
  fireEvent.click(screen.getByTestId("canvas-chat-launcher"));
  await screen.findByTestId("agent-chat-input");
}

async function openPicker(): Promise<void> {
  fireEvent.click(screen.getByTestId("skill-picker"));
  await screen.findByTestId("skill-picker-dialog");
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Skill 选择页", () => {
  it("列真实清单：名字＋描述；禁用项标「已停用」且不可点", async () => {
    mount(
      createFakeSocket(),
      createFakeSkills([
        skillRow(),
        skillRow({ name: "old-skill", summaryZh: "旧的", enabled: false }),
      ]),
    );
    await openPanel();
    await openPicker();

    const rows = await screen.findAllByTestId("skill-picker-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("/paper-collage");
    expect(rows[0]).toHaveTextContent("纸片拼贴讲解");
    expect(rows[1]).toBeDisabled();
    expect(rows[1]).toHaveTextContent("已停用");
  });

  it("是选择页不是管理页：没有开关/重载/统计", async () => {
    mount(createFakeSocket(), createFakeSkills([skillRow()]));
    await openPanel();
    await openPicker();

    await screen.findAllByTestId("skill-picker-row");
    expect(screen.queryByTestId("skills-toggle-paper-collage")).toBeNull();
    expect(screen.queryByText("重新加载")).toBeNull();
    expect(screen.queryByTestId("skills-rows")).toBeNull();
  });

  it("搜索能筛", async () => {
    mount(
      createFakeSocket(),
      createFakeSkills([skillRow(), skillRow({ name: "video-h3", summaryZh: "H3 视频" })]),
    );
    await openPanel();
    await openPicker();

    fireEvent.change(await screen.findByTestId("skill-picker-search"), {
      target: { value: "h3" },
    });
    const rows = screen.getAllByTestId("skill-picker-row");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("/video-h3");
  });

  it("点选：插入 `/<name> ` 到草稿、出 chip、关弹层、焦点回输入框", async () => {
    mount(createFakeSocket(), createFakeSkills([skillRow()]));
    await openPanel();

    const input = screen.getByTestId("agent-chat-input") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "帮我做：" } });
    // 光标放末尾
    input.setSelectionRange(4, 4);

    await openPicker();
    fireEvent.click((await screen.findAllByTestId("skill-picker-row"))[0]!);

    await waitFor(() =>
      expect(screen.queryByTestId("skill-picker-dialog")).toBeNull(),
    );
    expect((screen.getByTestId("agent-chat-input") as HTMLTextAreaElement).value).toBe(
      "帮我做：/paper-collage ",
    );
    const chip = screen.getByTestId("agent-chat-skill-chip");
    expect(chip).toHaveTextContent("/paper-collage");
    expect(document.activeElement).toBe(screen.getByTestId("agent-chat-input"));
  });

  it("发送帧带 selected_skills；移除 chip 后帧里没有", async () => {
    const socket = createFakeSocket();
    mount(socket, createFakeSkills([skillRow()]));
    await openPanel();

    await openPicker();
    fireEvent.click((await screen.findAllByTestId("skill-picker-row"))[0]!);
    await screen.findByTestId("agent-chat-skill-chip");

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "用这个技能" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(socket.sent).toHaveLength(1);
    expect(socket.sent[0]!.selected_skills).toEqual(["paper-collage"]);

    // 收口这一轮（不然输入框仍禁用、发送钮已被停止钮替代）。
    act(() => {
      socket.emit({
        type: "session_idle",
        session_id: socket.sent[0]!.session_id,
      });
    });

    // 第二条：选了再移除 ⇒ 帧里没有这个键
    await openPicker();
    fireEvent.click((await screen.findAllByTestId("skill-picker-row"))[0]!);
    await screen.findByTestId("agent-chat-skill-chip");
    fireEvent.click(screen.getByRole("button", { name: "移除技能 paper-collage" }));
    expect(screen.queryByTestId("agent-chat-skill-chip")).toBeNull();

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "不要技能" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(socket.sent).toHaveLength(2);
    expect(socket.sent[1]).not.toHaveProperty("selected_skills");
  });

  it("空清单：如实说没有，不画空壳行", async () => {
    mount(createFakeSocket(), createFakeSkills([]));
    await openPanel();
    await openPicker();

    expect(await screen.findByTestId("skill-picker-empty")).toHaveTextContent(
      "还没有可用的技能",
    );
    expect(screen.queryAllByTestId("skill-picker-row")).toHaveLength(0);
  });
});
