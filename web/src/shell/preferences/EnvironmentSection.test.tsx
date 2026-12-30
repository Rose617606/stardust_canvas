/** 「环境」小节的行为契约（P-310：运行环境＋环境自检**合并成一节**）。
 *
 * 钉三件事：
 * ① 两件面板在**同一个**小节里同时挂载（不再各占一个导航项）；
 * ② 注入的 runtime/environment client 原样传下去；
 * ③ 「关于」的版本号落在这一节（P-312「关于归环境页」），版本读 `package.json` 真值。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import type { EnvironmentClient } from "../../environment/environmentApi";
import type { RuntimeClient } from "../../runtime/runtimeApi";
import pkg from "../../../package.json";
import { EnvironmentSection } from "./EnvironmentSection";

const captured = vi.hoisted(() => ({
  runtimeClient: undefined as unknown,
  environmentClient: undefined as unknown,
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

afterEach(() => {
  cleanup();
  captured.runtimeClient = undefined;
  captured.environmentClient = undefined;
});

describe("EnvironmentSection", () => {
  it("★ 运行环境＋环境自检在同一节里同时挂载", () => {
    render(
      <EnvironmentSection
        runtime={{} as RuntimeClient}
        environment={{} as EnvironmentClient}
      />,
    );

    const section = screen.getByTestId("panel-environment");
    expect(section).toContainElement(screen.getByTestId("runtime-panel-mock"));
    expect(section).toContainElement(screen.getByTestId("environment-panel-mock"));
  });

  it("注入的两个 client 原样传到各自面板", () => {
    const runtime = { getStatus: vi.fn() } as unknown as RuntimeClient;
    const environment = { getReport: vi.fn() } as unknown as EnvironmentClient;
    render(<EnvironmentSection runtime={runtime} environment={environment} />);

    expect(captured.runtimeClient).toBe(runtime);
    expect(captured.environmentClient).toBe(environment);
  });

  it("★ 「关于」版本落在环境节，且是 package.json 真值", () => {
    render(
      <EnvironmentSection
        runtime={{} as RuntimeClient}
        environment={{} as EnvironmentClient}
      />,
    );

    const version = screen.getByTestId("preferences-about-version");
    expect(version.textContent ?? "").toContain("Stardust");
    expect(version.textContent ?? "").toContain(`v${pkg.version}`);
    // 宣传语（2026-10-28 品牌定稿）：关于行用主句，逐字。
    expect(version.textContent ?? "").toContain("AI 视频，告别按秒计费。");
    // 「关于」行的品牌图形（2026-10-30 改渲染原图提取 PNG）：纯装饰，不改变文字名。
    expect(
      version.querySelector('img[src="/brand/stardust-mark.png"][aria-hidden="true"]'),
    ).not.toBeNull();
  });
});
