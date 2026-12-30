/** 偏好页（P-310，2026-10-27；P-309 记忆节收口，2026-10-28）的行为契约。
 *
 * ## 这一版装什么（用户 2026-10-27 手测后的正面形态）
 * - **外观**：主题亮/暗（真偏好，P-310 用户补）；
 * - **环境**：运行环境＋环境自检**合并成一节**（P-310「环境双节重叠」）；
 * - **帮助与支持**：使用说明/更新日志（P-310「聚帮助文档」）。
 * - **记忆节已按 P-309 撤出本页**（2026-10-28）：用户拍板「记忆是 agent 自治数据，
 *   agent 自己存、自己查」；能力在 MCP 工具 `memory`，不在人肉界面。
 * - **杂项撤出本页**：语言＝顶栏已有（P-01 摆设）、HEIC＝应在选图现场、下载＝agent 工具
 *   （P-310 撤四聚二的其中三件）。
 *
 * ## 钉什么（每一件改坏了会红）
 * ① 页头「偏好」；
 * ② 左小节导航条目与顺序＝三件既有/新定常量，**不再出现「杂项」与「记忆」**；
 * ③ 导航是左栏形状（竖向＋DOM 在前）；
 * ④ 默认落「外观」，且这一下只挂它自己（其余不发网）；
 * ⑤ 每段都在页面主体里、不在对话框里；
 * ⑥ 切到「环境」时**运行环境＋环境自检同时挂载**（合并那一节），且「关于」版本在这节；
 * ⑦ 注入的 client 原样传下去；
 * ⑧ 内容层 flex 链与 `TabsContent` 不许带 `flex` 的结构牙原样保留；
 * ⑨ ★ P-309 收口：**页面上没有任何「记忆」入口/面板**（小节表与 DOM 双向否定）。
 *
 * ★ 不证：面板自身行为（各件自己的用例）；真机几何（截图栏）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import type { EnvironmentClient } from "../../environment/environmentApi";
import { ENVIRONMENT_ENTRY_LABEL } from "../../environment/environmentConstants";
import type { RuntimeClient } from "../../runtime/runtimeApi";
import {
  APPEARANCE_SECTION_LABEL,
  HELP_SECTION_LABEL,
} from "../preferences/preferencesConstants";
import {
  DEFAULT_PREFERENCES_SECTION_ID,
  PREFERENCES_PAGE_SECTIONS,
  PreferencesPage,
  type PreferencesPageClients,
} from "./PreferencesPage";

/** 打桩件**抓一手**收到的 props——⑦ 靠它证"注入的原样传下去"。 */
const captured = vi.hoisted(() => ({
  runtimeClient: undefined as unknown,
  environmentClient: undefined as unknown,
}));

vi.mock("../preferences/ThemePreferencePanel", () => ({
  ThemePreferencePanel: () => <div data-testid="panel-appearance" />,
}));
vi.mock("../preferences/PreferencesHelpSection", () => ({
  PreferencesHelpSection: () => <div data-testid="panel-help" />,
}));
vi.mock("../../runtime/RuntimeEnvironmentPanel", () => ({
  RuntimeEnvironmentPanel: (props: { client: unknown }) => {
    captured.runtimeClient = props.client;
    return <div data-testid="runtime-panel-mock" />;
  },
}));
vi.mock("../../environment/EnvironmentPanel", () => ({
  EnvironmentPanel: (props: { client: unknown }) => {
    captured.environmentClient = props.client;
    return <div data-testid="environment-panel-mock" />;
  },
}));

/** 小节标签的**期望值**——逐条指向各件已有的常量（本页不新造字串）。
 *  ★ 「杂项」不在表里：P-310 已把它撤出本页（语言/HEIC/下载三件各有去处）。
 *  ★ 「记忆」不在表里：P-309 已把它撤出本页（记忆归 agent 自治，见文件头）。 */
const EXPECTED_SECTION_LABELS = [
  APPEARANCE_SECTION_LABEL, // 外观
  ENVIRONMENT_ENTRY_LABEL, // 环境（运行环境＋环境自检合并）
  HELP_SECTION_LABEL, // 帮助与支持
];

/** 切小节 —— **必须走 `mouseDown`**：Radix 的 `TabsTrigger` 在 mousedown 上换值。 */
function switchSection(label: string): void {
  fireEvent.mouseDown(screen.getByRole("tab", { name: label }));
}

/** 注入用的假件：本页只把它们**传下去**，不自己调（调法归各件自己的测试钉）。 */
function makeClients(): PreferencesPageClients {
  return {
    runtime: {
      getStatus: vi.fn(),
      install: vi.fn(),
      start: vi.fn(),
      stop: vi.fn(),
    } as unknown as RuntimeClient,
    environment: {
      getReport: vi.fn(),
    } as unknown as EnvironmentClient,
    baseUrl: "http://gateway.test",
  };
}

afterEach(cleanup);

beforeEach(() => {
  captured.runtimeClient = undefined;
  captured.environmentClient = undefined;
});

describe("PreferencesPage", () => {
  it("页头写着「偏好」", () => {
    render(<PreferencesPage />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("偏好");
  });

  it("★ 左小节导航＝三件常量（外观/环境/帮助与支持），杂项与记忆都已撤出", () => {
    render(<PreferencesPage />);
    expect(PREFERENCES_PAGE_SECTIONS.map((section) => section.label)).toEqual(
      EXPECTED_SECTION_LABELS,
    );
    expect(screen.getAllByRole("tab").map((node) => node.textContent)).toEqual(
      EXPECTED_SECTION_LABELS,
    );
    // 反面钉：杂项不再是一节（三件各有去处，见文件头）。
    expect(screen.queryByRole("tab", { name: "杂项" })).toBeNull();
    // ★ P-309：记忆不再是一节（记忆归 agent 自治；下面的 ⑨ 再把整页否定一遍）。
    expect(screen.queryByRole("tab", { name: "记忆" })).toBeNull();
  });

  it("★ P-309：记忆人肉管理面已收口——小节表无 memory，页面上也不挂记忆面板", () => {
    // 双向否定：表（唯一事实源）与 DOM 都不许把记忆节带回来。这条不是"改断言迁就"——
    // 用户 2026-10-27 拍板撤掉人肉界面；谁把 `MemoryPanel` 重新挂上，这条会红。
    expect(PREFERENCES_PAGE_SECTIONS.map((section) => section.id)).not.toContain("memory");
    render(<PreferencesPage clients={makeClients()} />);
    for (const section of PREFERENCES_PAGE_SECTIONS) {
      switchSection(section.label);
      expect(screen.queryByTestId("memory-panel")).toBeNull();
    }
    expect(screen.queryByText("记忆")).toBeNull();
  });

  it("★ 导航是左栏形状：竖向 ＋ 排在内容之前（DOM 序）", () => {
    render(<PreferencesPage clients={makeClients()} />);
    expect(screen.getByRole("tablist")).toHaveAttribute("aria-orientation", "vertical");
    const nav = screen.getByRole("tablist");
    const content = screen.getByTestId("panel-appearance");
    expect(nav.compareDocumentPosition(content) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("★ 默认落「外观」，且这一下只挂它自己（其余小节不发网）", () => {
    render(<PreferencesPage clients={makeClients()} />);
    expect(DEFAULT_PREFERENCES_SECTION_ID).toBe(PREFERENCES_PAGE_SECTIONS[0].id);
    expect(screen.getByTestId("panel-appearance")).toBeInTheDocument();
    expect(screen.queryByTestId("panel-account")).toBeNull();
    expect(screen.queryByTestId("panel-environment")).toBeNull();
    expect(screen.queryByTestId("panel-help")).toBeNull();
    expect(captured.runtimeClient).toBeUndefined();
    expect(captured.environmentClient).toBeUndefined();
  });

  it("★ 各小节面板都在页面主体里、都不在对话框里", () => {
    render(<PreferencesPage clients={makeClients()} />);
    expect(
      screen.getByTestId("panel-appearance").closest('[data-shell-page="preferences"]'),
    ).not.toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();

    switchSection(ENVIRONMENT_ENTRY_LABEL);
    expect(
      screen.getByTestId("panel-environment").closest('[data-shell-page="preferences"]'),
    ).not.toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("★ 每个小节都能切到，且切到后只挂它自己（换，不是叠）", () => {
    render(<PreferencesPage clients={makeClients()} />);
    for (const section of PREFERENCES_PAGE_SECTIONS) {
      switchSection(section.label);
      // 当前节可辨：用户切到哪一节，该页签就带 aria-selected=true，其余全 false。
      expect(screen.getByRole("tab", { name: section.label })).toHaveAttribute(
        "aria-selected",
        "true",
      );
      for (const other of PREFERENCES_PAGE_SECTIONS) {
        if (other.id !== section.id) {
          expect(screen.getByRole("tab", { name: other.label })).toHaveAttribute(
            "aria-selected",
            "false",
          );
        }
        const node = screen.queryByTestId(`panel-${other.id}`);
        if (other.id === section.id) {
          expect(node, `${section.label} 应该挂着`).not.toBeNull();
        } else {
          expect(node, `在 ${section.label} 上不该还挂着 ${other.label}`).toBeNull();
        }
      }
    }
  });

  it("★ 环境双节合并：运行环境＋环境自检同节挂载，关于版本也在这节", () => {
    render(<PreferencesPage clients={makeClients()} />);
    switchSection(ENVIRONMENT_ENTRY_LABEL);

    expect(screen.getByTestId("panel-environment")).toBeInTheDocument();
    expect(screen.getByTestId("runtime-panel-mock")).toBeInTheDocument();
    expect(screen.getByTestId("environment-panel-mock")).toBeInTheDocument();
    expect(screen.getByTestId("preferences-about-version")).toBeInTheDocument();
  });

  it("★ 每段的内容层是 flex 列、`TabsContent` 自己**不许带 `flex`**（真机半宽那条的牙）", () => {
    render(<PreferencesPage clients={makeClients()} />);
    for (const section of PREFERENCES_PAGE_SECTIONS) {
      switchSection(section.label);
      const panel = screen.getByTestId(`panel-${section.id}`);
      const layer = panel.parentElement;
      expect(layer, `${section.label}：面板外那层内容层不见了`).not.toBeNull();
      expect(
        layer?.parentElement?.getAttribute("data-slot"),
        `${section.label}：垫层应当是 TabsContent 的唯一子件`,
      ).toBe("tabs-content");
      for (const token of ["flex", "flex-col", "h-full", "min-h-0"]) {
        expect(layer?.classList.contains(token), `${section.label}：内容层缺 ${token}`).toBe(true);
      }
      const content = layer?.parentElement ?? null;
      expect(
        content?.classList.contains("flex"),
        `${section.label}：TabsContent 被加了 flex（隐藏压不住它 ⇒ 空盒子抢半行）`,
      ).toBe(false);
      expect(content?.classList.contains("min-h-0"), `${section.label}：TabsContent 缺 min-h-0`).toBe(true);
      expect(
        content?.classList.contains("overflow-hidden"),
        `${section.label}：TabsContent 缺 overflow-hidden`,
      ).toBe(true);
      expect(
        content?.parentElement?.getAttribute("data-slot"),
        `${section.label}：TabsContent 的父级不是 Tabs 根（外面被包了一层）`,
      ).toBe("tabs");
    }
  });

  it("★ 注入的两个 client 原样传下去", () => {
    const clients = makeClients();
    render(<PreferencesPage clients={clients} />);

    switchSection(ENVIRONMENT_ENTRY_LABEL);
    expect(captured.runtimeClient).toBe(clients.runtime);
    expect(captured.environmentClient).toBe(clients.environment);
  });
});
