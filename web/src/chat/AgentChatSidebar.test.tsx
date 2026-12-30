/** 契约测试：`AgentChatSidebar.tsx`（右栏开合 + 六类里的四类现场路径 + busy/错误/停止的界面态）。
 *
 * 依据＝`CONTRACT-chat-sidebar.md`。`thinking` / `file_added` / 未知类型降级没有推帧入口，
 * 在 `chatMessageRows.test.tsx` 里直接验展示件。
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { CanvasSocket } from "../canvas/canvasSocket";
import { AgentChatSidebar } from "./AgentChatSidebar";
import { CHAT_LAUNCHER_STORAGE_KEY } from "./chatLauncherPosition";
import {
  CHAT_ACCEPTED_BY_PENDING_BRAIN,
  CHAT_FRAME_TYPES,
} from "./chatMessages";
import type { ChatWorkflowListClient } from "./useChatModels";

/** P-405：图片/视频组会拉本地工作流清单——单测喂空清单，别让 jsdom 去拨真网关。 */
const EMPTY_WORKFLOW_CLIENT: ChatWorkflowListClient = {
  listWorkflows: () => Promise.resolve([]),
};

interface FakeCanvasSocket {
  isConnected: boolean;
  sent: Record<string, unknown>[];
  sendResult: boolean;
  send(frame: unknown): boolean;
  subscribe(listener: (message: unknown) => void): () => void;
  subscribeConnection(listener: (connected: boolean) => void): () => void;
  emit(frame: unknown): void;
  setConnected(connected: boolean): void;
}

function createFakeSocket(initialConnected = true): FakeCanvasSocket {
  const messageListeners = new Set<(message: unknown) => void>();
  const connectionListeners = new Set<(connected: boolean) => void>();
  const fake: FakeCanvasSocket = {
    isConnected: initialConnected,
    sent: [],
    sendResult: true,
    send(frame: unknown): boolean {
      if (!fake.sendResult) return false;
      fake.sent.push(frame as Record<string, unknown>);
      return true;
    },
    subscribe(listener: (message: unknown) => void): () => void {
      messageListeners.add(listener);
      return () => messageListeners.delete(listener);
    },
    subscribeConnection(listener: (connected: boolean) => void): () => void {
      connectionListeners.add(listener);
      return () => connectionListeners.delete(listener);
    },
    emit(frame: unknown): void {
      for (const listener of messageListeners) listener(frame);
    },
    setConnected(connected: boolean): void {
      fake.isConnected = connected;
      for (const listener of connectionListeners) listener(connected);
    },
  };
  return fake;
}

function mount(fake: FakeCanvasSocket) {
  return render(
    <AgentChatSidebar
      socket={fake as unknown as CanvasSocket}
      workflowClient={EMPTY_WORKFLOW_CLIENT}
    />,
  );
}

async function openPanel(): Promise<HTMLElement> {
  fireEvent.click(screen.getByTestId("canvas-chat-launcher"));
  return screen.findByTestId("agent-chat-input");
}

async function typeAndSend(text: string): Promise<void> {
  const input = await screen.findByTestId("agent-chat-input");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
}

function emit(fake: FakeCanvasSocket, frame: unknown): void {
  act(() => {
    fake.emit(frame);
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("契约 CB-1：右栏开合", () => {
  it("CB-1.1 初始关闭：无面板、aria-expanded=false", () => {
    mount(createFakeSocket());

    expect(screen.queryByTestId("agent-chat-input")).toBeNull();
    expect(screen.getByTestId("canvas-chat-launcher")).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("CB-1.2 点触发钮打开右侧面板", async () => {
    mount(createFakeSocket());

    await openPanel();

    const panel = document.getElementById("agent-chat-panel");
    expect(panel).not.toBeNull();
    expect(panel).toHaveAttribute("data-slot", "sheet-content");
    expect(screen.getByTestId("canvas-chat-launcher")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("CB-1.3 关闭钮关闭面板", async () => {
    mount(createFakeSocket());
    await openPanel();

    fireEvent.click(screen.getByRole("button", { name: "关闭" }));

    await waitFor(() =>
      expect(screen.queryByTestId("agent-chat-input")).toBeNull(),
    );
    expect(screen.getByTestId("canvas-chat-launcher")).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("CB-1.4 关闭不丢消息；重开续发用同一 session_id", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("持久消息");

    fireEvent.click(screen.getByRole("button", { name: "关闭" }));
    await waitFor(() =>
      expect(screen.queryByTestId("agent-chat-input")).toBeNull(),
    );

    await openPanel();
    expect(screen.getByTestId("agent-chat-user-message")).toHaveTextContent(
      "持久消息",
    );

    emit(fake, {
      type: CHAT_FRAME_TYPES.SESSION_IDLE,
      session_id: fake.sent[0]!.session_id,
    });
    await typeAndSend("第二条");

    expect(fake.sent).toHaveLength(2);
    expect(fake.sent[1]!.session_id).toBe(fake.sent[0]!.session_id);
  });

  it("CB-1.5 非模态：打开时没有遮罩", async () => {
    mount(createFakeSocket());
    await openPanel();

    expect(document.querySelector('[data-slot="sheet-overlay"]')).toBeNull();
  });

  it("P-242：关闭态不挂 aria-controls（面板未挂载），打开态指向真实面板", async () => {
    mount(createFakeSocket());
    const launcher = screen.getByTestId("canvas-chat-launcher");

    expect(launcher).toHaveAttribute("aria-expanded", "false");
    expect(launcher).not.toHaveAttribute("aria-controls");

    fireEvent.click(launcher);
    await screen.findByTestId("agent-chat-input");

    expect(launcher).toHaveAttribute("aria-expanded", "true");
    expect(launcher).toHaveAttribute("aria-controls", "agent-chat-panel");
    expect(document.getElementById("agent-chat-panel")).not.toBeNull();
  });
});

describe("契约 CB-3（现场路径）：用户/助手文本、错误、已停止", () => {
  it("CB-3.1 用户文本上屏", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();

    await typeAndSend("帮我画一只猫");

    expect(screen.getByTestId("agent-chat-user-message")).toHaveTextContent(
      "帮我画一只猫",
    );
  });

  it("CB-3.2 助手流式文本：内容上屏，流式时带 data-streaming=true", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");

    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: fake.sent[0]!.session_id,
      part: { id: "part-1", type: "text", text: "" },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      partId: "part-1",
      delta: "好的，正在画",
    });

    const assistant = screen.getByTestId("agent-chat-assistant-message");
    expect(assistant).toHaveTextContent("好的，正在画");
    expect(assistant).toHaveAttribute("data-streaming", "true");
  });

  it("CB-3.4 错误帧：role=alert、显示错误码、可重试提示与重试钮", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");

    emit(fake, {
      type: CHAT_FRAME_TYPES.ERROR,
      content: "模型过载",
      session_id: fake.sent[0]!.session_id,
      error: {
        error_code: "MODEL_PROVIDER_ERROR",
        user_message: "模型过载",
        retryable: true,
      },
    });

    const alert = screen.getByTestId("agent-chat-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent("模型过载");
    expect(alert).toHaveTextContent("MODEL_PROVIDER_ERROR");
    expect(alert).toHaveTextContent("可重试");
    expect(
      screen.getByRole("button", { name: "重试" }),
    ).toBeInTheDocument();
  });

  // P-241 前，本用例断言"点停止后立刻出现已停止、输入恢复"——那正是 bug：
  // 点击时没有服务端终态。新契约（CB-4.3/4.4）把终态行推迟到首个终态帧。
  it("CN-1/R13 点停止后（终态前）：无已停止、停止钮仍在、输入禁用、提示正在停止", async () => {
    const fake = createFakeSocket();
    mount(fake);
    const input = await openPanel();
    await typeAndSend("你好");

    fireEvent.click(screen.getByRole("button", { name: "停止" }));

    expect(screen.queryByTestId("agent-chat-cancelled")).toBeNull();
    expect(input).toBeDisabled();
    const stopButton = screen.getByRole("button", { name: "停止" });
    expect(stopButton).toBeInTheDocument();
    // 已发出停止请求、等终态：钮在但禁用（重复帧由 hook 的 ref 再挡一道）。
    expect(stopButton).toBeDisabled();
    expect(screen.queryByTestId("agent-chat-busy")).toBeNull();
    expect(screen.getByTestId("agent-chat-notice")).toHaveTextContent(
      "正在停止",
    );
  });

  it("CN-3/R13 session_cancelled 终态：恰好一条已停止、输入恢复、发送钮出现", async () => {
    const fake = createFakeSocket();
    mount(fake);
    const input = await openPanel();
    await typeAndSend("你好");
    fireEvent.click(screen.getByRole("button", { name: "停止" }));

    emit(fake, {
      type: CHAT_FRAME_TYPES.SESSION_CANCELLED,
      session_id: fake.sent[0]!.session_id,
    });

    expect(screen.getByTestId("agent-chat-cancelled")).toHaveTextContent(
      "已停止",
    );
    expect(screen.queryAllByTestId("agent-chat-cancelled")).toHaveLength(1);
    expect(input).not.toBeDisabled();
    expect(
      screen.getByRole("button", { name: "发送消息" }),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("agent-chat-notice")).toBeNull();
  });

  it("CN-4 完成赢：停止后 root idle 先到 ⇒ 无已停止、显示完成提示、输入恢复", async () => {
    const fake = createFakeSocket();
    mount(fake);
    const input = await openPanel();
    await typeAndSend("你好");
    fireEvent.click(screen.getByRole("button", { name: "停止" }));

    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: fake.sent[0]!.session_id,
      part: { id: "step-1", type: "step-finish", reason: "stop" },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.SESSION_IDLE,
      session_id: fake.sent[0]!.session_id,
    });

    expect(screen.queryByTestId("agent-chat-cancelled")).toBeNull();
    expect(screen.getByTestId("agent-chat-notice")).toHaveTextContent(
      "停止生效前已经完成",
    );
    expect(input).not.toBeDisabled();
  });
});

describe("契约 CB-4.1 / CB-4.5：停止钮与失败态", () => {
  it("CB-4.1 空闲显示发送钮；忙时显示停止钮", async () => {
    mount(createFakeSocket());
    await openPanel();
    expect(
      screen.getByRole("button", { name: "发送消息" }),
    ).toBeInTheDocument();

    await typeAndSend("你好");

    expect(screen.getByRole("button", { name: "停止" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "发送消息" }),
    ).toBeNull();
  });

  it("CB-4.5 cancel 发不出去：错误气泡出现，停止钮仍在（保持忙碌）", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");
    fake.sendResult = false;

    fireEvent.click(screen.getByRole("button", { name: "停止" }));

    expect(screen.getByTestId("agent-chat-error")).toHaveTextContent(
      "停止请求",
    );
    expect(screen.getByRole("button", { name: "停止" })).toBeInTheDocument();
  });
});

describe("契约 CB-5：busy / 错误 / 连接态的界面", () => {
  it("CB-5.1 busy：输入禁用、提示忙、状态条可见", async () => {
    const fake = createFakeSocket();
    mount(fake);
    const input = await openPanel();
    await typeAndSend("你好");

    expect(input).toBeDisabled();
    expect(input).toHaveAttribute(
      "placeholder",
      expect.stringContaining("agent 正在处理"),
    );
    expect(screen.getByTestId("agent-chat-busy")).toBeInTheDocument();
  });

  it("CB-5.2 错误后恢复：输入可用、可再次发送", async () => {
    const fake = createFakeSocket();
    mount(fake);
    const input = await openPanel();
    await typeAndSend("你好");

    emit(fake, {
      type: CHAT_FRAME_TYPES.ERROR,
      content: "过载",
      error: {
        error_code: "MODEL_PROVIDER_ERROR",
        user_message: "过载",
        retryable: false,
      },
    });

    expect(input).not.toBeDisabled();
    fireEvent.change(input, { target: { value: "再试一条" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(fake.sent).toHaveLength(2);
  });

  it("CB-5.4 未连接：占位提示、发送钮禁用", async () => {
    const fake = createFakeSocket();
    mount(fake);
    const input = await openPanel();

    act(() => fake.setConnected(false));
    fireEvent.change(input, { target: { value: "你好" } });

    expect(input).toHaveAttribute(
      "placeholder",
      expect.stringContaining("未连接"),
    );
    expect(
      screen.getByRole("button", { name: "发送消息" }),
    ).toBeDisabled();
  });

  it("CB-5.5 发送失败：没有用户气泡，错误气泡含“没有发出去”", async () => {
    const fake = createFakeSocket();
    fake.sendResult = false;
    mount(fake);
    await openPanel();

    await typeAndSend("发不出去");

    expect(screen.queryByTestId("agent-chat-user-message")).toBeNull();
    expect(screen.getByTestId("agent-chat-error")).toHaveTextContent(
      "没有发出去",
    );
  });

  it("CB-5.6 pending_brain：说明条出现，不假装有回复", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");

    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: fake.sent[0]!.session_id,
      client_message_id: fake.sent[0]!.client_message_id,
      accepted_by: CHAT_ACCEPTED_BY_PENDING_BRAIN,
    });

    expect(screen.getByTestId("agent-chat-notice")).toHaveTextContent("回复");
    expect(screen.queryByTestId("agent-chat-assistant-message")).toBeNull();
  });
});

describe("入口改造（2026-10-30 GAIA 参照）：空态/composer 层次/忙碌波形", () => {
  it("空态身份标与诚实口径保留；示例已改为真实可发送（UX-11 改写本条）", async () => {
    mount(createFakeSocket());
    await openPanel();

    const empty = screen.getByTestId("agent-chat-empty");
    expect(empty).toHaveTextContent("和画布助手说点什么");
    // 空态不再无条件宣称"回复模型还没有接入"——模型选择已经能用了，那句话与现状矛盾；
    // 真有没有脑由网关的 pending_brain 提示在发送后如实说。
    expect(empty).not.toHaveTextContent("回复模型还没有接入");
    expect(empty).toHaveTextContent("都在下面选好再发");
    // ★ UX-11（2026-11-02）点名改写：原断言「无建议入口」作废。
    //   旧口径反对的是**没接线的动作**（点了尴尬）；新示例走普通发送路径
    //   ——点击只把话填进输入框（可改可发），一定有结果，不属于"未接线"。
    //   有示例（无上下文＝两条通用句），且有正向断言兜住"示例真能填进去"。
    expect(screen.getAllByTestId("agent-chat-suggestion").length).toBeGreaterThan(0);
  });

  it("面板打开时入口钮隐藏（避免被抽屉压住半截）", async () => {
    mount(createFakeSocket());
    const launcher = screen.getByTestId("canvas-chat-launcher");
    // 按类名**整串**比对：`overflow-hidden` 也含 "hidden"，子串判据会自骗。
    const classList = (): string[] => launcher.className.split(/\s+/);
    expect(classList()).not.toContain("hidden");

    await openPanel();

    expect(classList()).toContain("hidden");
  });

  it("输入框与发送钮住在同一 composer 容器里", async () => {
    mount(createFakeSocket());
    await openPanel();

    const composer = screen.getByTestId("agent-chat-composer");
    expect(composer).toContainElement(screen.getByTestId("agent-chat-input"));
    expect(composer).toContainElement(
      screen.getByRole("button", { name: "发送消息" }),
    );
  });

  it("忙碌提示是波形点（三枚，配 role=status 文案）", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");

    const busy = screen.getByTestId("agent-chat-busy");
    expect(busy.querySelectorAll('[data-testid="agent-chat-wave-dot"]')).toHaveLength(3);
  });
});

describe("品牌标识两处（2026-10-30 用户令：入口＝机器人头像圆钮；箱内顶部＝品牌标）", () => {
  it("入口是圆形头像钮：机器人头像、无可见文字、有无障碍名", () => {
    mount(createFakeSocket());
    const launcher = screen.getByTestId("canvas-chat-launcher");

    // 头像即入口：一张 img，指向 Chat Box 机器人资产。
    const avatar = launcher.querySelector("img");
    expect(avatar).not.toBeNull();
    expect(avatar).toHaveAttribute("src", "/brand/chatbox-avatar.png");
    // 圆形钮不挂可见文字（用户终稿），名字只走无障碍名。
    expect(launcher).not.toHaveTextContent("助手");
    expect(launcher).toHaveAttribute("aria-label", "助手");
    expect(launcher).toHaveAttribute("title", "助手");
  });

  it("面板头部（顶部）有品牌标", async () => {
    mount(createFakeSocket());
    await openPanel();
    const brand = screen.getByTestId("agent-chat-brand");
    // BrandMark 当前实现是 <img>（品牌线 2026-10-30 换位图路线），不是内联 svg。
    expect(brand.querySelector("img")).not.toBeNull();
  });
});

describe("入口钮拖动（2026-10-30 用户令：拖≠点，限定位容器内，落 localStorage）", () => {
  // jsdom 不做布局：offsetParent/clientWidth/getBoundingClientRect 全部手工模拟；
  // 钳制纯函数在 `chatLauncherPosition.ts` 另件单测。
  function mockLayout(launcher: HTMLElement, parent: HTMLElement): void {
    Object.defineProperty(launcher, "offsetParent", {
      configurable: true,
      value: parent,
    });
    Object.defineProperty(parent, "clientWidth", {
      configurable: true,
      value: 1200,
    });
    Object.defineProperty(parent, "clientHeight", {
      configurable: true,
      value: 800,
    });
    launcher.getBoundingClientRect = () =>
      ({
        left: 1108,
        top: 12,
        width: 80,
        height: 28,
        right: 1188,
        bottom: 40,
        x: 1108,
        y: 12,
        toJSON: () => ({}),
      }) as DOMRect;
    parent.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 1200,
        height: 800,
        right: 1200,
        bottom: 800,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      }) as DOMRect;
  }

  beforeEach(() => {
    window.localStorage.clear();
  });

  it("拖动改位置、不打开面板、落盘；拖拽尾巴的 click 被吞，再点才开", () => {
    mount(createFakeSocket());
    const launcher = screen.getByTestId("canvas-chat-launcher");
    mockLayout(launcher, document.createElement("div"));

    fireEvent.pointerDown(launcher, { button: 0, clientX: 1108, clientY: 12 });
    fireEvent.pointerMove(window, { clientX: 900, clientY: 300 });
    fireEvent.pointerUp(window, { clientX: 900, clientY: 300 });

    // 原点(1108,12)+位移(-208,288)，未越界 ⇒ 原样落座。
    expect(launcher.style.left).toBe("900px");
    expect(launcher.style.top).toBe("300px");
    expect(launcher).toHaveAttribute("aria-expanded", "false");
    expect(window.localStorage.getItem(CHAT_LAUNCHER_STORAGE_KEY)).toBe(
      JSON.stringify({ left: 900, top: 300 }),
    );

    // 拖拽尾巴上的 click 不许开面板；再点一次才开（点击语义没丢）。
    fireEvent.click(launcher);
    expect(launcher).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(launcher);
    expect(launcher).toHaveAttribute("aria-expanded", "true");
  });

  it("位移小于阈值＝点击：不挪位置、正常打开、不落盘", async () => {
    mount(createFakeSocket());
    const launcher = screen.getByTestId("canvas-chat-launcher");
    mockLayout(launcher, document.createElement("div"));

    fireEvent.pointerDown(launcher, { button: 0, clientX: 1108, clientY: 12 });
    fireEvent.pointerMove(window, { clientX: 1110, clientY: 13 });
    fireEvent.pointerUp(window, { clientX: 1110, clientY: 13 });
    fireEvent.click(launcher);

    expect(launcher.style.left).toBe("");
    await screen.findByTestId("agent-chat-input");
    expect(launcher).toHaveAttribute("aria-expanded", "true");
    expect(window.localStorage.getItem(CHAT_LAUNCHER_STORAGE_KEY)).toBeNull();
  });

  it("重挂载从 localStorage 读回位置", () => {
    window.localStorage.setItem(
      CHAT_LAUNCHER_STORAGE_KEY,
      JSON.stringify({ left: 42, top: 24 }),
    );
    mount(createFakeSocket());
    const launcher = screen.getByTestId("canvas-chat-launcher");
    expect(launcher.style.left).toBe("42px");
    expect(launcher.style.top).toBe("24px");
  });

  it("★ H14：ResizeObserver 回调 → 真 clampToContainer 重新夹进新边界", () => {
    const callbacks: ResizeObserverCallback[] = [];
    class ControlledResizeObserver {
      constructor(callback: ResizeObserverCallback) {
        callbacks.push(callback);
      }
      observe(): void {}
      unobserve(): void {}
      disconnect(): void {}
    }

    // effect 在 mount 时读 offsetParent；jsdom 没有布局，先给它一个受控父容器。
    const parent = document.createElement("div");
    const parentRect = (width: number, height: number): DOMRect =>
      ({
        x: 0,
        y: 0,
        top: 0,
        left: 0,
        right: width,
        bottom: height,
        width,
        height,
        toJSON: () => ({}),
      }) as DOMRect;
    Object.defineProperty(parent, "clientWidth", { configurable: true, value: 1200 });
    Object.defineProperty(parent, "clientHeight", { configurable: true, value: 800 });
    parent.getBoundingClientRect = () => parentRect(1200, 800);

    const originalOffsetParent = Object.getOwnPropertyDescriptor(
      HTMLElement.prototype,
      "offsetParent",
    );
    Object.defineProperty(HTMLElement.prototype, "offsetParent", {
      configurable: true,
      get(this: HTMLElement) {
        return this.getAttribute("data-testid") === "canvas-chat-launcher" ? parent : null;
      },
    });
    const originalResizeObserver = globalThis.ResizeObserver;
    vi.stubGlobal("ResizeObserver", ControlledResizeObserver);

    try {
      window.localStorage.setItem(
        CHAT_LAUNCHER_STORAGE_KEY,
        JSON.stringify({ left: 500, top: 400 }),
      );
      mount(createFakeSocket());
      const launcher = screen.getByTestId("canvas-chat-launcher");
      mockLayout(launcher, parent);
      expect(callbacks).toHaveLength(1);

      // 窗口/容器缩小：500/400 仍在旧边界内，但超出新边界 400×300。
      Object.defineProperty(parent, "clientWidth", { configurable: true, value: 400 });
      Object.defineProperty(parent, "clientHeight", { configurable: true, value: 300 });
      parent.getBoundingClientRect = () => parentRect(400, 300);
      act(() => {
        callbacks[0]!([], {} as ResizeObserver);
      });

      expect(launcher.style.left).toBe("320px");
      expect(launcher.style.top).toBe("272px");
    } finally {
      if (originalOffsetParent === undefined) {
        delete (HTMLElement.prototype as { offsetParent?: unknown }).offsetParent;
      } else {
        Object.defineProperty(HTMLElement.prototype, "offsetParent", originalOffsetParent);
      }
      vi.stubGlobal("ResizeObserver", originalResizeObserver);
      window.localStorage.clear();
    }
  });

  it("★ H14：拖过才有「复位入口」；点击清存储并回 CSS 缺省位", async () => {
    window.localStorage.setItem(
      CHAT_LAUNCHER_STORAGE_KEY,
      JSON.stringify({ left: 42, top: 24 }),
    );
    mount(createFakeSocket());
    const launcher = screen.getByTestId("canvas-chat-launcher");
    expect(launcher.style.left).toBe("42px");

    await openPanel();
    fireEvent.click(screen.getByRole("button", { name: "复位入口" }));

    expect(window.localStorage.getItem(CHAT_LAUNCHER_STORAGE_KEY)).toBeNull();
    expect(launcher.style.left).toBe("");
    expect(launcher.style.top).toBe("");
  });

  it("★ H14：没拖过（无 stored）⇒ 面板里没有复位入口", async () => {
    mount(createFakeSocket());
    await openPanel();
    expect(screen.queryByRole("button", { name: "复位入口" })).toBeNull();
  });
});

describe("P-237 错误气泡：产品话标题＋可折叠技术详情", () => {
  function emitGatewayError(
    fake: FakeCanvasSocket,
    options: {
      readonly content?: string;
      readonly code?: string;
      readonly retryable?: boolean;
    } = {},
  ): void {
    const content = options.content ?? "Failed to process message.";
    emit(fake, {
      type: CHAT_FRAME_TYPES.ERROR,
      content,
      session_id: fake.sent[0]!.session_id,
      error: {
        error_code: options.code ?? "RUNTIME_STREAM_ERROR",
        user_message: content,
        retryable: options.retryable ?? true,
      },
    });
  }

  it("① 网关错误：标题是产品话，英文原文与原始码不直出", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");
    emitGatewayError(fake);

    const title = screen.getByTestId("agent-chat-error-title");
    expect(title).toHaveTextContent("消息没有处理完成，请重试");
    expect(title).not.toHaveTextContent("Failed to process message");
    expect(title).not.toHaveTextContent("RUNTIME_STREAM_ERROR");

    const details = screen.getByTestId("agent-chat-error-details");
    expect(details).not.toHaveAttribute("open");
    expect(details).toHaveTextContent("Failed to process message.");
    expect(details).toHaveTextContent("RUNTIME_STREAM_ERROR");
  });

  it("② 展开技术详情：可见错误码与英文原文", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");
    emitGatewayError(fake);

    const details = screen.getByTestId("agent-chat-error-details");
    expect(details).not.toHaveAttribute("open");
    fireEvent.click(screen.getByText("技术详情"));
    expect(details).toHaveAttribute("open");
    expect(details).toHaveTextContent("RUNTIME_STREAM_ERROR");
    expect(details).toHaveTextContent("Failed to process message.");
  });

  it("③ 重试钮仍可用：点击后发第二条消息，内容＝原消息", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("重试我");
    emitGatewayError(fake);

    expect(fake.sent).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "重试" }));

    expect(fake.sent).toHaveLength(2);
    expect(fake.sent[1]!.content).toBe("重试我");
  });

  it("④ 本地发送失败：标题用「消息没有发出去」", async () => {
    const fake = createFakeSocket();
    fake.sendResult = false;
    mount(fake);
    await openPanel();
    await typeAndSend("发不出去");

    expect(screen.getByTestId("agent-chat-error-title")).toHaveTextContent(
      "消息没有发出去",
    );
  });
});

describe("P-225 过程步骤汇总（现场路径）", () => {
  it("reasoning/工具快照默认收成一行摘要；点开后逐条可见", async () => {
    const fake = createFakeSocket();
    mount(fake);
    await openPanel();
    await typeAndSend("你好");
    const sessionId = fake.sent[0]!.session_id;

    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: sessionId,
      part: { id: "reasoning-1", type: "reasoning", text: "先想一步" },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: sessionId,
      part: {
        id: "tool-1",
        type: "tool",
        tool: "bash",
        state: { status: "completed", title: "列出文件", output: "a.txt" },
      },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: sessionId,
      part: {
        id: "tool-2",
        type: "tool",
        tool: "bash",
        state: { status: "error", title: "读取文件", error: "命令失败" },
      },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: sessionId,
      part: { id: "text-1", type: "text", text: "最终回答" },
    });

    const group = screen.getByTestId("agent-chat-process-group");
    expect(group).toHaveTextContent("3 个步骤");
    expect(group).toHaveTextContent("失败 1");
    expect(screen.queryAllByTestId("agent-chat-tool-step")).toHaveLength(0);
    expect(screen.queryAllByTestId("agent-chat-thinking")).toHaveLength(0);
    expect(
      screen.getByTestId("agent-chat-assistant-message"),
    ).toHaveTextContent("最终回答");

    fireEvent.click(within(group).getByRole("button"));
    expect(group.querySelector("button")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getAllByTestId("agent-chat-tool-step")).toHaveLength(2);
    expect(screen.getAllByTestId("agent-chat-thinking")).toHaveLength(1);
  });
});
