/** Chat Box 的模型选择与文件附加（2026-10-30 用户令：真链、不做假按钮）。
 *
 * 判据只钉**真实行为**：
 * - 语言/音频清单来自注入的目录客户端（生产走 `GET /api/models`）；
 *   选中后写进 localStorage、并进下一次发送帧的 `model`；
 * - 图片/视频清单来自本地工作流客户端（生产走 `GET /api/canvas/workflows`，
 *   P-405），云端静态目录的媒体条目不进这两组；
 * - 没有模型时不画空下拉，给「去模型台」出口；
 * - 文件经上传客户端（生产 `POST /api/upload`）真拿到路径，才成为可发送的附件；
 *   上传失败**不**变成附件，错误上屏；发出去之后输入区清空。
 */

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { CanvasSocket } from "../canvas/canvasSocket";
import type { WorkflowOption } from "../canvas/generationTaskApi";
import type { ModelCatalogClient } from "../modelCatalog/modelCatalogApi";
import type { UploadClient } from "../upload/uploadApi";
import { AgentChatSidebar } from "./AgentChatSidebar";
import {
  CHAT_MODEL_CATEGORIES,
  CHAT_MODEL_CATEGORY_LABELS,
  CHAT_MODEL_STORAGE_KEYS,
} from "./chatModelPreference";
import type { ChatWorkflowListClient } from "./useChatModels";

interface FakeSocket {
  isConnected: boolean;
  sent: Record<string, unknown>[];
  send(frame: unknown): boolean;
  subscribe(listener: (message: unknown) => void): () => void;
  subscribeConnection(listener: (connected: boolean) => void): () => void;
}

function createFakeSocket(): FakeSocket {
  return {
    isConnected: true,
    sent: [],
    send(frame: unknown): boolean {
      this.sent.push(frame as Record<string, unknown>);
      return true;
    },
    subscribe: () => () => {},
    subscribeConnection: () => () => {},
  };
}

const CATALOG_BODY = {
  imageModels: [{ id: "banana-2", name: "General Image 2" }],
  videoModels: [{ id: "seedance/v1", name: "Seedance" }],
  audioModels: [{ id: "minimax/speech-1", name: "MiniMax Speech" }],
  textModels: [
    { id: "alpha/alpha_high", name: "Claude Opus 4.6" },
    { id: "gamma/gamma", name: "GPT 5.5" },
  ],
  defaultTextModelId: "alpha/alpha_high",
};

function createFakeCatalog(
  overrides: Partial<{
    textModels: unknown[];
    imageModels: unknown[];
    videoModels: unknown[];
    audioModels: unknown[];
    defaultTextModelId: string;
  }> = {},
): ModelCatalogClient {
  const body = {
    ...CATALOG_BODY,
    ...overrides,
  } as unknown as Awaited<ReturnType<ModelCatalogClient["catalog"]>>;
  return {
    catalog: () => Promise.resolve(body),
    catalogConfig: () => Promise.resolve(body),
    imageModels: () => Promise.resolve([]),
    videoModels: () => Promise.resolve([]),
    speechModels: () => Promise.resolve([]),
    mentionModels: () => Promise.resolve([]),
    concurrencyLimits: () => Promise.resolve({ items: [] }),
    concurrencyUsage: () => Promise.resolve({ items: [] }),
  };
}

/** 本地工作流清单：四条可生成项 ＋ 一条表外项（故意**倒序**给出：排序必须来自
 *  卡片白名单，不能跟着清单返回顺序走）。`erase_object` 盘上有、但卡片表列不出
 *  ⇒ 不该进聊天选择。 */
const LOCAL_WORKFLOW_ROWS: readonly WorkflowOption[] = [
  { workflowId: "qwen_image_edit", displayName: "图片编辑", mediaType: "image" },
  { workflowId: "h3_r2v", displayName: "全能参考生视频", mediaType: "video" },
  { workflowId: "flux3_klein_t2i", displayName: "文生图", mediaType: "image" },
  { workflowId: "h3_t2v", displayName: "文生视频", mediaType: "video" },
  { workflowId: "erase_object", displayName: "擦除", mediaType: "image" },
];

function createFakeWorkflows(
  rows: readonly WorkflowOption[] = [],
): ChatWorkflowListClient {
  return { listWorkflows: () => Promise.resolve([...rows]) };
}

function createFakeUpload(behaviour: { fail?: boolean } = {}): UploadClient {
  return {
    uploadFile: (file: File) =>
      behaviour.fail === true
        ? Promise.reject(new Error("upload exploded"))
        : Promise.resolve({
            relative: `uploads/${file.name}`,
            path: `/ws/uploads/${file.name}`,
            staged: false,
          }),
  } as unknown as UploadClient;
}

function mount(
  socket: FakeSocket,
  options: {
    catalog?: ModelCatalogClient;
    upload?: UploadClient;
    workflow?: ChatWorkflowListClient;
  } = {},
) {
  return render(
    <AgentChatSidebar
      socket={socket as unknown as CanvasSocket}
      canvasNodes={[]}
      modelCatalogClient={options.catalog ?? createFakeCatalog()}
      uploadClient={options.upload ?? createFakeUpload()}
      workflowClient={options.workflow ?? createFakeWorkflows()}
    />,
  );
}

async function openPanel(): Promise<void> {
  fireEvent.click(screen.getByTestId("canvas-chat-launcher"));
  await screen.findByTestId("agent-chat-input");
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("模型弹窗：四个子页面卡（语言→视频→图片→音频，中文全称）", () => {
  it("页签顺序与显示名逐字对应用户口径", async () => {
    mount(createFakeSocket());
    await openPanel();
    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      "语言模型",
      "视频模型",
      "图片模型",
      "音频模型",
    ]);
    // 常量本身也要与显示名一致（防两处各写一份）。
    expect(CHAT_MODEL_CATEGORIES.map((category) => CHAT_MODEL_CATEGORY_LABELS[category])).toEqual(
      ["语言模型", "视频模型", "图片模型", "音频模型"],
    );
  });

  it("每页列各自来源、显示条数；空页如实说空", async () => {
    mount(createFakeSocket(), {
      catalog: createFakeCatalog({
        textModels: [{ id: "alpha/alpha_high", name: "Claude Opus 4.6" }],
        // P-405：目录里的图片/视频条目**不再进**这两组（本 build 没有云端执行链）。
        videoModels: [{ id: "seedance/v1", name: "Seedance" }],
        imageModels: [{ id: "banana-2", name: "General Image 2" }],
        audioModels: [],
      }),
      workflow: createFakeWorkflows(LOCAL_WORKFLOW_ROWS),
    });
    await openPanel();
    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));

    // 语言页（默认）
    expect(screen.getByTestId("agent-chat-model-panel-language")).toHaveTextContent(
      "语言模型 · 1 个",
    );
    // 视频页＝本地卡片表（不是目录里的 Seedance）
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-video"));
    expect(screen.getByTestId("agent-chat-model-panel-video")).toHaveTextContent(
      "视频模型 · 2 个",
    );
    expect(screen.getByTestId("agent-chat-model-panel-video")).toHaveTextContent(
      "文生视频",
    );
    expect(screen.getByTestId("agent-chat-model-panel-video")).not.toHaveTextContent(
      "Seedance",
    );
    // 图片页＝本地卡片表（不是目录里的 General Image 2）
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-image"));
    expect(screen.getByTestId("agent-chat-model-panel-image")).toHaveTextContent(
      "图片模型 · 2 个",
    );
    expect(screen.getByTestId("agent-chat-model-panel-image")).toHaveTextContent(
      "文生图",
    );
    expect(screen.getByTestId("agent-chat-model-panel-image")).not.toHaveTextContent(
      "General Image 2",
    );
    // 音频页：空表 → 如实说空，不画空壳选项
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-audio"));
    expect(screen.getByTestId("agent-chat-model-panel-empty")).toHaveTextContent(
      "还没有音频模型",
    );
    expect(screen.queryAllByTestId("agent-chat-model-option")).toHaveLength(0);
  });
});

describe("P-405：图片/视频两组读本地实际支持的工作流", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("图片组恰好两条（白名单顺序）；云端 banana-2 不出现；选中写 workflowId 并进帧", async () => {
    const socket = createFakeSocket();
    mount(socket, { workflow: createFakeWorkflows(LOCAL_WORKFLOW_ROWS) });
    await openPanel();
    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-image"));

    const options = screen.getAllByTestId("agent-chat-model-option");
    expect(options.map((item) => item.getAttribute("data-model-id"))).toEqual([
      "flux3_klein_t2i",
      "qwen_image_edit",
    ]);
    // label＝displayName、provider 固定「本地」；目录里的云条目不在列表里。
    expect(options[0]).toHaveTextContent("文生图");
    expect(options[0]).toHaveTextContent("本地");
    expect(options[1]).toHaveTextContent("图片编辑");
    expect(screen.getByTestId("agent-chat-model-panel-image")).not.toHaveTextContent(
      "banana-2",
    );

    // 点选后写的是工作流 id（不是云 id）。
    fireEvent.click(options[0]!);
    expect(window.localStorage.getItem(CHAT_MODEL_STORAGE_KEYS.image)).toBe(
      "flux3_klein_t2i",
    );

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "画一张图" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(socket.sent[0]!.selected_media_models).toMatchObject({
      image: "flux3_klein_t2i",
    });
  });

  it("视频组按卡片表顺序列 h3_t2v / h3_r2v；云端 seedance 不出现", async () => {
    mount(createFakeSocket(), {
      workflow: createFakeWorkflows(LOCAL_WORKFLOW_ROWS),
    });
    await openPanel();
    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-video"));

    const options = screen.getAllByTestId("agent-chat-model-option");
    expect(options.map((item) => item.getAttribute("data-model-id"))).toEqual([
      "h3_t2v",
      "h3_r2v",
    ]);
    expect(options.map((item) => item.getAttribute("data-current"))).toEqual([
      "true",
      "false",
    ]);
    expect(screen.getByTestId("agent-chat-model-panel-video")).not.toHaveTextContent(
      "seedance/v1",
    );
  });

  it("已存的云 id 不在新列表时回落到白名单首项（不留死选项）", async () => {
    window.localStorage.setItem(CHAT_MODEL_STORAGE_KEYS.image, "banana-2");
    mount(createFakeSocket(), {
      workflow: createFakeWorkflows(LOCAL_WORKFLOW_ROWS),
    });
    await openPanel();
    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-image"));

    const current = screen
      .getAllByTestId("agent-chat-model-option")
      .filter((item) => item.getAttribute("data-current") === "true");
    expect(current).toHaveLength(1);
    expect(current[0]!.getAttribute("data-model-id")).toBe("flux3_klein_t2i");
  });

  it("清单拉取失败：图片/视频页给可执行错误（重试），语言页照常", async () => {
    let attempts = 0;
    const flakyWorkflows: ChatWorkflowListClient = {
      listWorkflows: () => {
        attempts += 1;
        return attempts === 1
          ? Promise.reject(new Error("workflow list exploded"))
          : Promise.resolve([...LOCAL_WORKFLOW_ROWS]);
      },
    };
    mount(createFakeSocket(), { workflow: flakyWorkflows });
    await openPanel();
    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));

    // 语言页仍是目录里的两条（媒体失败不牵连）。
    expect(screen.getByTestId("agent-chat-model-panel-language")).toHaveTextContent(
      "语言模型 · 2 个",
    );

    fireEvent.click(screen.getByTestId("agent-chat-model-tab-image"));
    expect(screen.getByTestId("agent-chat-model-panel-error")).toHaveTextContent(
      "本地工作流清单读取失败",
    );
    // 失败不能伪装成「还没有图片模型」。
    expect(screen.queryByTestId("agent-chat-model-panel-empty")).toBeNull();

    fireEvent.click(screen.getByTestId("agent-chat-model-tab-video"));
    expect(screen.getByTestId("agent-chat-model-panel-error")).toHaveTextContent(
      "本地工作流清单读取失败",
    );

    // 重试是真出口：第二次拉取成功 ⇒ 列回白名单顺序的两条。
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() =>
      expect(
        screen
          .getAllByTestId("agent-chat-model-option")
          .map((item) => item.getAttribute("data-model-id")),
      ).toEqual(["h3_t2v", "h3_r2v"]),
    );
  });
});

describe("模型选择（真实目录 / 持久化 / 进帧）", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("未主动选择时不把目录缺省冒充成用户选择", async () => {
    mount(createFakeSocket());
    await openPanel();

    const trigger = await screen.findByTestId("agent-chat-model-trigger");
    expect(trigger).toHaveTextContent("选择模型");

    fireEvent.click(trigger);
    const options = screen.getAllByTestId("agent-chat-model-option");
    expect(options.map((item) => item.getAttribute("data-model-id"))).toEqual([
      "alpha/alpha_high",
      "gamma/gamma",
    ]);
    expect(options.every((item) => item.getAttribute("aria-selected") === "false")).toBe(
      true,
    );
  });

  it("未主动选择语言模型时发送帧不带 model，跟随 OpenCode 已配置的默认模型", async () => {
    const socket = createFakeSocket();
    mount(socket);
    await openPanel();
    await screen.findByTestId("agent-chat-model-trigger");

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "你好" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(socket.sent).toHaveLength(1);
    expect(socket.sent[0]).not.toHaveProperty("model");
  });

  it("切换模型：上屏 + 落盘 + 下一次发送帧带 model", async () => {
    const socket = createFakeSocket();
    mount(socket);
    await openPanel();

    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));
    fireEvent.click(screen.getAllByTestId("agent-chat-model-option")[1]!);

    expect(screen.getByTestId("agent-chat-model-trigger")).toHaveTextContent(
      "GPT 5.5",
    );
    expect(window.localStorage.getItem(CHAT_MODEL_STORAGE_KEYS.language)).toBe(
      "gamma/gamma",
    );

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "你好" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(socket.sent).toHaveLength(1);
    expect(socket.sent[0]!.model).toEqual({
      providerID: "gamma",
      modelID: "gamma",
    });
  });

  it("重开面板仍记得上次选的模型", async () => {
    const socket = createFakeSocket();
    mount(socket);
    await openPanel();

    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));
    fireEvent.click(screen.getAllByTestId("agent-chat-model-option")[1]!);
    fireEvent.click(screen.getByRole("button", { name: "关闭" }));
    await waitFor(() =>
      expect(screen.queryByTestId("agent-chat-input")).toBeNull(),
    );

    await openPanel();
    expect(await screen.findByTestId("agent-chat-model-trigger")).toHaveTextContent(
      "GPT 5.5",
    );
  });

  it("四表全空：不画空下拉，给「去模型台」出口", async () => {
    mount(createFakeSocket(), {
      catalog: createFakeCatalog({
        textModels: [],
        imageModels: [],
        videoModels: [],
        audioModels: [],
        defaultTextModelId: "",
      }),
    });
    await openPanel();

    const empty = await screen.findByTestId("agent-chat-model-empty");
    expect(empty).toHaveTextContent("去模型台");
    expect(screen.queryByTestId("agent-chat-model-trigger")).toBeNull();
  });

  it("媒体分类各自落盘 + 进 selected_media_models（不共用一个 key）", async () => {
    const socket = createFakeSocket();
    mount(socket, { workflow: createFakeWorkflows(LOCAL_WORKFLOW_ROWS) });
    await openPanel();

    fireEvent.click(await screen.findByTestId("agent-chat-model-trigger"));
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-image"));
    fireEvent.click(screen.getAllByTestId("agent-chat-model-option")[0]!);

    expect(window.localStorage.getItem(CHAT_MODEL_STORAGE_KEYS.image)).toBe(
      "flux3_klein_t2i",
    );
    // 语言模型的键没被写脏（各管各的）。
    expect(window.localStorage.getItem(CHAT_MODEL_STORAGE_KEYS.language)).toBeNull();

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "画一张图" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    // 图片/视频缺省＝白名单首项；音频仍走目录（P-412 另做，本单不动）。
    expect(socket.sent[0]!.selected_media_models).toEqual({
      image: "flux3_klein_t2i",
      video: "h3_t2v",
      audio: "minimax/speech-1",
    });
  });
});

describe("文件附加（真上传 / 可删 / 进帧 / 失败出声）", () => {
  it("选中文件 → 走上传客户端 → 出现文件胶囊", async () => {
    const upload = createFakeUpload();
    const spy = vi.spyOn(upload, "uploadFile");
    mount(createFakeSocket(), { upload });
    await openPanel();

    const input = screen.getByTestId("agent-chat-file-input") as HTMLInputElement;
    const file = new File(["hello"], "brief.md", { type: "text/markdown" });
    await act(async () => {
      fireEvent.change(input, { target: { files: [file] } });
    });

    expect(spy).toHaveBeenCalledTimes(1);
    const chips = await screen.findAllByTestId("agent-chat-file-chip");
    expect(chips).toHaveLength(1);
    expect(chips[0]).toHaveTextContent("brief.md");
  });

  it("发送帧带 attachments（路径来自上传回执），发完清空胶囊", async () => {
    const socket = createFakeSocket();
    mount(socket);
    await openPanel();

    const input = screen.getByTestId("agent-chat-file-input") as HTMLInputElement;
    await act(async () => {
      fireEvent.change(input, {
        target: { files: [new File(["x"], "brief.md")] },
      });
    });

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "看这个文件" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(socket.sent).toHaveLength(1);
    expect(socket.sent[0]!.attachments).toEqual([
      { path: "uploads/brief.md", name: "brief.md" },
    ]);
    expect(screen.queryAllByTestId("agent-chat-file-chip")).toHaveLength(0);
  });

  it("只有文件、没有正文也允许发送", async () => {
    const socket = createFakeSocket();
    mount(socket);
    await openPanel();

    const input = screen.getByTestId("agent-chat-file-input") as HTMLInputElement;
    await act(async () => {
      fireEvent.change(input, {
        target: { files: [new File(["x"], "only.md")] },
      });
    });

    const send = screen.getByRole("button", { name: "发送消息" });
    expect(send).toBeEnabled();
    fireEvent.click(send);
    expect(socket.sent).toHaveLength(1);
  });

  it("上传失败：不出胶囊、错误上屏、没有可发的附件", async () => {
    const socket = createFakeSocket();
    mount(socket, { upload: createFakeUpload({ fail: true }) });
    await openPanel();

    const input = screen.getByTestId("agent-chat-file-input") as HTMLInputElement;
    await act(async () => {
      fireEvent.change(input, {
        target: { files: [new File(["x"], "broken.pdf")] },
      });
    });

    expect(await screen.findByTestId("agent-chat-file-error")).toHaveTextContent(
      "broken.pdf",
    );
    expect(screen.queryAllByTestId("agent-chat-file-chip")).toHaveLength(0);
  });

  it("点胶囊上的移除：文件不再随消息发出", async () => {
    const socket = createFakeSocket();
    mount(socket);
    await openPanel();

    const input = screen.getByTestId("agent-chat-file-input") as HTMLInputElement;
    await act(async () => {
      fireEvent.change(input, {
        target: { files: [new File(["x"], "drop-me.md")] },
      });
    });

    fireEvent.click(await screen.findByRole("button", { name: "移除 drop-me.md" }));
    expect(screen.queryAllByTestId("agent-chat-file-chip")).toHaveLength(0);

    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "只发正文" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(socket.sent[0]).not.toHaveProperty("attachments");
  });

  it("用户气泡上显示已发送的文件名", async () => {
    mount(createFakeSocket());
    await openPanel();

    const input = screen.getByTestId("agent-chat-file-input") as HTMLInputElement;
    await act(async () => {
      fireEvent.change(input, {
        target: { files: [new File(["x"], "shown.md")] },
      });
    });
    fireEvent.change(screen.getByTestId("agent-chat-input"), {
      target: { value: "带文件" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(screen.getByTestId("agent-chat-user-files")).toHaveTextContent("shown.md");
  });
});
