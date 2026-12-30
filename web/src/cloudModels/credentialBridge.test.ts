/** 凭据桥包装层（P-412 lane 2）：只测「桥缺失／异常归一／不回显 key」三件事。
 *
 * 这一层是渲染层唯一碰 `window.stardustDesktop.credentialBroker` 的地方：
 * - 桥不在（浏览器 dev）⇒ `{available:false}`，面板据此出只读态；
 * - 主进程回的失败体是 `{ok:false, code, message}`——message 原样可信，但要再过一遍
 *   密钥擦除（防御"桥被换形/被注入"时把刚输入的 key 回声到界面）；
 * - 抛异常（IPC 断、桥是异步拒绝）⇒ 固定文案，不把 error.message 上屏（它可能带载荷）。
 *
 * ★ 本件证不了的：Electron 真 IPC 通道（Lane 1 的主进程契约）+ 真保险箱落盘。
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  CREDENTIAL_BRIDGE_ERROR_CODE,
  CREDENTIAL_BRIDGE_INVALID_RESPONSE_CODE,
  CREDENTIAL_BRIDGE_REDACTION,
  clearCredential,
  readCredentialStatus,
  saveCredential,
  type CredentialSavePayload,
} from "./credentialBridge";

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
  if (originalBridge === undefined) delete (window as BridgeWindow).stardustDesktop;
  else (window as BridgeWindow).stardustDesktop = originalBridge;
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

const ASSISTANT_PAYLOAD: CredentialSavePayload = {
  target: "assistant",
  value: {
    id: "my-provider",
    name: "我的模型",
    protocol: "openai-compatible",
    baseUrl: "https://api.example.com/v1",
    models: ["model-a"],
    defaultModel: "model-a",
    apiKey: "sk-secret-123456",
  },
};

describe("credentialBridge", () => {
  it("无桥：三个动作都回 {available:false}，不假装成功", async () => {
    delete (window as BridgeWindow).stardustDesktop;

    await expect(readCredentialStatus()).resolves.toEqual({ available: false });
    await expect(saveCredential(ASSISTANT_PAYLOAD)).resolves.toEqual({ available: false });
    await expect(clearCredential("assistant")).resolves.toEqual({ available: false });
  });

  it("status：桥回布尔配置态（旧桥无元数据）⇒ 元数据归 null，configured 照常", async () => {
    installBroker({
      status: vi.fn(async () => ({
        assistant: { configured: true },
        minimax: { configured: false },
      })),
    });

    await expect(readCredentialStatus()).resolves.toEqual({
      available: true,
      ok: true,
      value: {
        assistant: {
          configured: true,
          id: null,
          name: null,
          protocol: null,
          baseUrl: null,
          models: null,
          defaultModel: null,
        },
        minimax: {
          configured: false,
          baseUrl: null,
          asrProvider: null,
          ttsProvider: null,
          mediaEditProvider: null,
        },
      },
    });
  });

  it("status：只挑非密钥元数据（显式白名单），多余键与 apiKey 一律丢弃", async () => {
    installBroker({
      status: vi.fn(async () => ({
        assistant: {
          configured: true,
          id: "old-provider",
          name: "旧网关",
          protocol: "anthropic",
          baseUrl: "https://old.example.com/v1",
          models: ["old-model", "old-model-2"],
          defaultModel: "old-model",
          apiKey: "sk-must-not-pass",
          unexpectedAssistantField: "drop-me",
        },
        minimax: {
          configured: true,
          baseUrl: "https://old.minimax.example.com",
          asrProvider: "platform",
          ttsProvider: "cloud",
          mediaEditProvider: "cloud",
          apiKey: "mm-must-not-pass",
          unexpectedMinimaxField: 42,
        },
      })),
    });

    const result = await readCredentialStatus();
    expect(result).toEqual({
      available: true,
      ok: true,
      value: {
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
      },
    });
    const serialized = JSON.stringify(result);
    expect(serialized).not.toContain("sk-must-not-pass");
    expect(serialized).not.toContain("mm-must-not-pass");
    expect(serialized).not.toContain("unexpected");
  });

  it("status：元数据取值不认识 ⇒ 该字段归 null，不整体失败", async () => {
    installBroker({
      status: vi.fn(async () => ({
        assistant: {
          configured: true,
          id: 42,
          name: "",
          protocol: "not-a-protocol",
          baseUrl: null,
          models: "not-a-list",
          defaultModel: false,
        },
        minimax: {
          configured: true,
          baseUrl: 7,
          asrProvider: "cloud",
          ttsProvider: "bogus",
          mediaEditProvider: "local",
        },
      })),
    });

    const result = await readCredentialStatus();
    expect(result).toEqual({
      available: true,
      ok: true,
      value: {
        assistant: {
          configured: true,
          id: null,
          name: null,
          protocol: null,
          baseUrl: null,
          models: null,
          defaultModel: null,
        },
        minimax: {
          configured: true,
          baseUrl: null,
          asrProvider: null,
          ttsProvider: null,
          mediaEditProvider: "local",
        },
      },
    });
  });

  it("status：形状不对 ⇒ 响亮失败（不把坏形状当成未配置）", async () => {
    installBroker({
      status: vi.fn(async () => ({ assistant: {}, minimax: { configured: false } })),
    });

    const result = await readCredentialStatus();
    expect(result.available).toBe(true);
    if (!result.available) throw new Error("unreachable");
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error("unreachable");
    expect(result.error.code).toBe(CREDENTIAL_BRIDGE_INVALID_RESPONSE_CODE);
  });

  it("save：载荷原样交给主进程，成功体归一", async () => {
    const broker = installBroker();

    const result = await saveCredential(ASSISTANT_PAYLOAD);

    expect(broker.save).toHaveBeenCalledWith(ASSISTANT_PAYLOAD);
    expect(result).toEqual({
      available: true,
      ok: true,
      value: { persistent: true, restartRequired: true, notice: "重启应用后生效" },
    });
  });

  it("save 失败：错误文案里的 key 必须被擦掉", async () => {
    installBroker({
      save: vi.fn(async () => ({
        ok: false,
        code: "INVALID_PAYLOAD",
        message: "bad payload: sk-secret-123456",
      })),
    });

    const result = await saveCredential(ASSISTANT_PAYLOAD);
    expect(result.available).toBe(true);
    if (!result.available) throw new Error("unreachable");
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error("unreachable");
    expect(result.error.code).toBe("INVALID_PAYLOAD");
    expect(result.error.message).not.toContain("sk-secret-123456");
    expect(result.error.message).toContain(CREDENTIAL_BRIDGE_REDACTION);
  });

  it("save 抛异常：固定文案上屏；异常原文（可能带载荷）不进错误区/日志", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    installBroker({
      save: vi.fn(async () => {
        throw new Error("ipc failed with sk-secret-123456");
      }),
    });

    const result = await saveCredential(ASSISTANT_PAYLOAD);
    expect(result.available).toBe(true);
    if (!result.available) throw new Error("unreachable");
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error("unreachable");
    expect(result.error.code).toBe(CREDENTIAL_BRIDGE_ERROR_CODE);
    expect(result.error.message).not.toContain("sk-secret-123456");
    for (const call of warn.mock.calls) {
      expect(JSON.stringify(call)).not.toContain("sk-secret-123456");
    }
  });

  it("clear：target 原样转发", async () => {
    const broker = installBroker();

    await expect(clearCredential("minimax")).resolves.toEqual({
      available: true,
      ok: true,
      value: { persistent: null, restartRequired: true, notice: "重启应用后生效" },
    });
    expect(broker.clear).toHaveBeenCalledWith("minimax");
  });
});
