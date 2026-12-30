/** 云端模型配置面板（P-412 lane 2）的行为契约。
 *
 * ## 钉住的东西
 *
 * ① 无桌面桥 ⇒ 只读「仅桌面端可用」，**不渲染保存钮**（浏览器 dev 不假装能存）；
 * ② 状态只显示「已配置／未配置」——不回声 key、不回声尾号；
 * ③ 两个表单的保存载荷逐字对 Lane 1 的 `createCredentialBroker` 契约；
 * ④ 密码框只切换**本次输入**的可见性；保存成功后输入框清空；
 * ⑤ 错误区永远不含刚输入的 key（桥若回声，包装层擦掉）；
 * ⑥ 保存助手 provider 后清掉 `CHAT_MODEL_STORAGE_KEYS.language` 的旧模型选择；
 * ⑦ 清除按 target 调桥，状态回到未配置；
 * ⑧ 已配置状态下**打开面板时** API Key 输入框初始为空（不回填磁盘上的 key），
 *    placeholder 只说明已保存／需重输，不回声值、不冒充「留空可保持」。
 *
 * ★ 本件证不了的：真 Electron IPC / safeStorage / 重启后生效。真机层归 playwright +
 *   打包包（Lane 1 的主进程契约不在本 lane）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { CHAT_MODEL_STORAGE_KEYS } from "../chat/chatModelPreference";
import { CloudModelConfigPanel } from "./CloudModelConfigPanel";
import {
  API_KEY_CONFIGURED_PLACEHOLDER,
  CLOUD_MODELS_DESKTOP_ONLY_TITLE,
} from "./cloudModelConstants";

type Broker = {
  status: (() => Promise<unknown>) | undefined;
  save: ((payload: unknown) => Promise<unknown>) | undefined;
  clear: ((target: unknown) => Promise<unknown>) | undefined;
};

type BridgeWindow = Window & {
  stardustDesktop?: { credentialBroker?: Broker };
};

const originalBridge = (window as BridgeWindow).stardustDesktop;

afterEach(() => {
  cleanup();
  if (originalBridge === undefined) delete (window as BridgeWindow).stardustDesktop;
  else (window as BridgeWindow).stardustDesktop = originalBridge;
  window.localStorage.clear();
  vi.restoreAllMocks();
});

function installBroker(overrides: Partial<Broker> = {}): Broker {
  const broker: Broker = {
    status: vi.fn(async () => ({
      assistant: { configured: false },
      minimax: { configured: false },
    })),
    save: vi.fn(async () => ({
      ok: true,
      persistent: true,
      restartRequired: true,
      notice: "重启应用后生效",
    })),
    clear: vi.fn(async () => ({
      ok: true,
      restartRequired: true,
      notice: "重启应用后生效",
    })),
    ...overrides,
  };
  (window as BridgeWindow).stardustDesktop = { credentialBroker: broker };
  return broker;
}

function assistantSection(): HTMLElement {
  return screen.getByTestId("assistant-section");
}

function minimaxSection(): HTMLElement {
  return screen.getByTestId("minimax-section");
}

async function waitForStatus(): Promise<void> {
  await waitFor(() => {
    expect(screen.getByTestId("assistant-status")).not.toHaveTextContent("正在读取");
  });
}

function fillAssistantForm(): void {
  fireEvent.change(within(assistantSection()).getByLabelText("Provider ID"), {
    target: { value: "my-provider" },
  });
  fireEvent.change(within(assistantSection()).getByLabelText("显示名"), {
    target: { value: "我的模型" },
  });
  fireEvent.change(within(assistantSection()).getByLabelText("协议"), {
    target: { value: "anthropic" },
  });
  fireEvent.change(within(assistantSection()).getByLabelText("Base URL"), {
    target: { value: "https://api.example.com/v1" },
  });
  fireEvent.change(within(assistantSection()).getByLabelText("模型 ID"), {
    target: { value: "model-a, model-b\nmodel-a" },
  });
  fireEvent.change(within(assistantSection()).getByLabelText("API Key"), {
    target: { value: "sk-test-secret-123" },
  });
}

describe("CloudModelConfigPanel", () => {
  it("无桥：只读「仅桌面端可用」，不渲染任何保存钮", async () => {
    delete (window as BridgeWindow).stardustDesktop;
    render(<CloudModelConfigPanel />);

    expect(await screen.findByText(CLOUD_MODELS_DESKTOP_ONLY_TITLE)).toBeInTheDocument();
    expect(screen.queryByTestId("assistant-save")).toBeNull();
    expect(screen.queryByTestId("minimax-save")).toBeNull();
  });

  it("状态只显示已配置／未配置，两区各读各的", async () => {
    installBroker({
      status: vi.fn(async () => ({
        assistant: { configured: true },
        minimax: { configured: false },
      })),
    });
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    expect(screen.getByTestId("assistant-status")).toHaveTextContent("已配置");
    expect(screen.getByTestId("minimax-status")).toHaveTextContent("未配置");
  });

  it("保存助手：载荷形状逐字正确（模型列表去重）、成功后清空 key 并清旧语言模型选择", async () => {
    const broker = installBroker();
    window.localStorage.setItem(CHAT_MODEL_STORAGE_KEYS.language, "old-provider/fake-model");
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    fillAssistantForm();
    fireEvent.click(screen.getByTestId("assistant-save"));

    await waitFor(() => expect(broker.save).toHaveBeenCalledTimes(1));
    expect(broker.save).toHaveBeenCalledWith({
      target: "assistant",
      value: {
        id: "my-provider",
        name: "我的模型",
        protocol: "anthropic",
        baseUrl: "https://api.example.com/v1",
        models: ["model-a", "model-b"],
        defaultModel: "model-a",
        apiKey: "sk-test-secret-123",
      },
    });
    expect((within(assistantSection()).getByLabelText("API Key") as HTMLInputElement).value).toBe("");
    expect(window.localStorage.getItem(CHAT_MODEL_STORAGE_KEYS.language)).toBeNull();
    const note = screen.getByTestId("assistant-note");
    expect(note).toHaveTextContent("已保存。重启应用后生效。");
    expect(note).toHaveTextContent("对话里的语言模型选择已重置");
  });

  it("已配置时 key 不回填；不重新输入就保存 ⇒ 拦下并说明，不调桥", async () => {
    const broker = installBroker({
      status: vi.fn(async () => ({
        assistant: { configured: true },
        minimax: { configured: false },
      })),
    });
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    fillAssistantForm();
    fireEvent.change(within(assistantSection()).getByLabelText("API Key"), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByTestId("assistant-save"));

    await waitFor(() => {
      expect(screen.getByTestId("assistant-note")).toHaveTextContent("不会回填");
    });
    expect(broker.save).not.toHaveBeenCalled();
  });

  it("已配置时打开面板：助手区 API Key 初始为空，placeholder 只说明已保存", async () => {
    installBroker({
      status: vi.fn(async () => ({
        assistant: { configured: true },
        minimax: { configured: false },
      })),
    });
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    // 两区各有一个 "API Key" 标签 ⇒ 必须 within 助手区定位，否则 getByLabelText 撞重。
    // 断言的是**打开面板时的初始值**，不是“填了再清空”。
    const input = within(assistantSection()).getByLabelText("API Key") as HTMLInputElement;
    expect(input.value).toBe("");

    const placeholder = input.getAttribute("placeholder") ?? "";
    expect(placeholder).toBe(API_KEY_CONFIGURED_PLACEHOLDER);
    // 不回声任何值，也不冒充「留空可保持」（Lane 1 没有读回口，留空必被拦）。
    expect(placeholder).not.toMatch(/sk-|prefilled|secret/i);
    expect(placeholder).not.toContain("留空");
    expect(placeholder).not.toContain("保持");
  });

  it("配置态打开：非密钥字段回填，只换 key 保存不会把 baseUrl／云轨打回默认", async () => {
    const broker = installBroker({
      status: vi.fn(async () => ({
        assistant: {
          configured: true,
          id: "old-provider",
          name: "旧网关",
          protocol: "anthropic",
          baseUrl: "https://old.example.com/v1",
          models: ["old-model", "old-model-2"],
          defaultModel: "old-model",
        },
        minimax: {
          configured: true,
          baseUrl: "https://old.minimax.example.com",
          asrProvider: "platform",
          ttsProvider: "cloud",
          mediaEditProvider: "cloud",
        },
      })),
    });
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    // 打开即回填非密钥字段；key 仍空。
    expect(
      (within(assistantSection()).getByLabelText("Provider ID") as HTMLInputElement).value,
    ).toBe("old-provider");
    expect(
      (within(assistantSection()).getByLabelText("显示名") as HTMLInputElement).value,
    ).toBe("旧网关");
    expect(
      (within(assistantSection()).getByLabelText("协议") as HTMLSelectElement).value,
    ).toBe("anthropic");
    expect(
      (within(assistantSection()).getByLabelText("Base URL") as HTMLInputElement).value,
    ).toBe("https://old.example.com/v1");
    expect(
      (within(assistantSection()).getByLabelText("模型 ID") as HTMLTextAreaElement).value,
    ).toBe("old-model, old-model-2");
    expect(
      (within(assistantSection()).getByLabelText("默认模型") as HTMLSelectElement).value,
    ).toBe("old-model");
    expect(
      (within(assistantSection()).getByLabelText("API Key") as HTMLInputElement).value,
    ).toBe("");
    expect(
      (within(minimaxSection()).getByLabelText("Base URL（可选）") as HTMLInputElement).value,
    ).toBe("https://old.minimax.example.com");
    expect(
      (within(minimaxSection()).getByLabelText("ASR 云轨") as HTMLSelectElement).value,
    ).toBe("platform");
    expect(
      (within(minimaxSection()).getByLabelText("TTS 云轨") as HTMLSelectElement).value,
    ).toBe("cloud");
    expect(
      (within(minimaxSection()).getByLabelText("媒体编辑云轨") as HTMLSelectElement).value,
    ).toBe("cloud");

    // 助手：只换 key 保存 ⇒ 载荷仍带旧 provider 元数据。
    fireEvent.change(within(assistantSection()).getByLabelText("API Key"), {
      target: { value: "sk-assistant-new" },
    });
    fireEvent.click(screen.getByTestId("assistant-save"));
    await waitFor(() => expect(broker.save).toHaveBeenCalledTimes(1));
    expect(broker.save).toHaveBeenNthCalledWith(1, {
      target: "assistant",
      value: {
        id: "old-provider",
        name: "旧网关",
        protocol: "anthropic",
        baseUrl: "https://old.example.com/v1",
        models: ["old-model", "old-model-2"],
        defaultModel: "old-model",
        apiKey: "sk-assistant-new",
      },
    });

    // MiniMax：只换 key 保存 ⇒ 载荷仍带旧 baseUrl 与三条云轨。
    fireEvent.change(within(minimaxSection()).getByLabelText("API Key"), {
      target: { value: "mm-new-key" },
    });
    fireEvent.click(screen.getByTestId("minimax-save"));
    await waitFor(() => expect(broker.save).toHaveBeenCalledTimes(2));
    expect(broker.save).toHaveBeenNthCalledWith(2, {
      target: "minimax",
      value: {
        apiKey: "mm-new-key",
        baseUrl: "https://old.minimax.example.com",
        asrProvider: "platform",
        ttsProvider: "cloud",
        mediaEditProvider: "cloud",
      },
    });
  });

  it("MiniMax 配置态只换 key 保存：载荷保留旧 baseUrl 与三条云轨（不回默认）", async () => {
    const broker = installBroker({
      status: vi.fn(async () => ({
        assistant: { configured: false },
        minimax: {
          configured: true,
          baseUrl: "https://old.minimax.example.com",
          asrProvider: "platform",
          ttsProvider: "cloud",
          mediaEditProvider: "cloud",
        },
      })),
    });
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    fireEvent.change(within(minimaxSection()).getByLabelText("API Key"), {
      target: { value: "mm-new-key" },
    });
    fireEvent.click(screen.getByTestId("minimax-save"));
    await waitFor(() => expect(broker.save).toHaveBeenCalledTimes(1));

    expect(broker.save).toHaveBeenCalledWith({
      target: "minimax",
      value: {
        apiKey: "mm-new-key",
        baseUrl: "https://old.minimax.example.com",
        asrProvider: "platform",
        ttsProvider: "cloud",
        mediaEditProvider: "cloud",
      },
    });
  });

  it("旧桥无元数据：字段退回空白／缺省轨，不崩", async () => {
    installBroker();
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    expect(
      (within(assistantSection()).getByLabelText("Provider ID") as HTMLInputElement).value,
    ).toBe("");
    expect(
      (within(assistantSection()).getByLabelText("Base URL") as HTMLInputElement).value,
    ).toBe("");
    expect(
      (within(minimaxSection()).getByLabelText("Base URL（可选）") as HTMLInputElement).value,
    ).toBe("");
    expect(
      (within(minimaxSection()).getByLabelText("ASR 云轨") as HTMLSelectElement).value,
    ).toBe("local");
    expect(
      (within(minimaxSection()).getByLabelText("TTS 云轨") as HTMLSelectElement).value,
    ).toBe("local");
    expect(
      (within(minimaxSection()).getByLabelText("媒体编辑云轨") as HTMLSelectElement).value,
    ).toBe("local");
  });

  it("保存 MiniMax：载荷含三条云轨；baseUrl 留空时不进载荷", async () => {
    const broker = installBroker();
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    fireEvent.change(within(minimaxSection()).getByLabelText("API Key"), {
      target: { value: "mm-secret-456" },
    });
    fireEvent.change(within(minimaxSection()).getByLabelText("ASR 云轨"), {
      target: { value: "platform" },
    });
    fireEvent.change(within(minimaxSection()).getByLabelText("TTS 云轨"), {
      target: { value: "cloud_worker" },
    });
    fireEvent.change(within(minimaxSection()).getByLabelText("媒体编辑云轨"), {
      target: { value: "cloud" },
    });
    fireEvent.click(screen.getByTestId("minimax-save"));

    await waitFor(() => expect(broker.save).toHaveBeenCalledTimes(1));
    expect(broker.save).toHaveBeenCalledWith({
      target: "minimax",
      value: {
        apiKey: "mm-secret-456",
        asrProvider: "platform",
        ttsProvider: "cloud_worker",
        mediaEditProvider: "cloud",
      },
    });
    expect((within(minimaxSection()).getByLabelText("API Key") as HTMLInputElement).value).toBe("");
    expect(screen.getByTestId("minimax-note")).toHaveTextContent("已保存。重启应用后生效。");
  });

  it("密码框只切换本次输入的可见性（眼睛）", async () => {
    installBroker();
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    const input = within(assistantSection()).getByLabelText("API Key") as HTMLInputElement;
    expect(input.type).toBe("password");
    fireEvent.click(within(assistantSection()).getByRole("button", { name: "显示 API Key" }));
    expect(input.type).toBe("text");
    fireEvent.click(within(assistantSection()).getByRole("button", { name: "隐藏 API Key" }));
    expect(input.type).toBe("password");
  });

  it("错误区不含 key（桥回声也被擦掉）", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    installBroker({
      save: vi.fn(async () => ({
        ok: false,
        code: "INVALID_PAYLOAD",
        message: "bad payload sk-leak-789",
      })),
    });
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    fillAssistantForm();
    fireEvent.change(within(assistantSection()).getByLabelText("API Key"), {
      target: { value: "sk-leak-789" },
    });
    fireEvent.click(screen.getByTestId("assistant-save"));

    const alert = await screen.findByTestId("assistant-note");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).not.toHaveTextContent("sk-leak-789");
    expect(alert).toHaveTextContent("••••");
    for (const call of warn.mock.calls) {
      expect(JSON.stringify(call)).not.toContain("sk-leak-789");
    }
  });

  it("清除：按 target 调桥，状态回到未配置并给清除提示", async () => {
    const broker = installBroker({
      status: vi.fn(async () => ({
        assistant: { configured: true },
        minimax: { configured: true },
      })),
    });
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    fireEvent.click(screen.getByTestId("assistant-clear"));
    await waitFor(() => expect(broker.clear).toHaveBeenCalledWith("assistant"));
    await waitFor(() => expect(screen.getByTestId("assistant-status")).toHaveTextContent("未配置"));
    expect(screen.getByTestId("assistant-note")).toHaveTextContent("已清除。重启应用后生效。");

    fireEvent.click(screen.getByTestId("minimax-clear"));
    await waitFor(() => expect(broker.clear).toHaveBeenCalledWith("minimax"));
    await waitFor(() => expect(screen.getByTestId("minimax-status")).toHaveTextContent("未配置"));
  });

  it("key 不写 localStorage／sessionStorage，也不进 console", async () => {
    // 两套 Web 存储共用 `Storage.prototype.setItem`；一次 spy 同时罩住两边。
    const storageSet = vi.spyOn(Storage.prototype, "setItem");
    const consoleSpies = [
      vi.spyOn(console, "log").mockImplementation(() => {}),
      vi.spyOn(console, "warn").mockImplementation(() => {}),
      vi.spyOn(console, "error").mockImplementation(() => {}),
    ];
    installBroker();
    render(<CloudModelConfigPanel />);
    await waitForStatus();

    fillAssistantForm();
    fireEvent.click(screen.getByTestId("assistant-save"));
    await waitFor(() => expect(screen.getByTestId("assistant-note")).toHaveTextContent("已保存"));

    for (const call of storageSet.mock.calls) {
      expect(JSON.stringify(call)).not.toContain("sk-test-secret-123");
    }
    for (const spy of consoleSpies) {
      for (const call of spy.mock.calls) {
        expect(JSON.stringify(call)).not.toContain("sk-test-secret-123");
      }
    }
    expect(document.body.textContent).not.toContain("sk-test-secret-123");
  });
});
