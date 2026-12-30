/** LUT 库入口（A11）—— 画布上的一颗钮＋浮层；挂载期不发请求（点开才用客户端）。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { LutLibraryEntry } from "./LutLibraryEntry";
import type { LutsClient } from "./lutsApi";

afterEach(cleanup);

function makeClient(): LutsClient {
  return {
    listLuts: vi.fn(async () => []),
    importLut: vi.fn(async () => ({ name: "x.cube" })),
    loadLutContent: vi.fn(async () => ""),
    deleteLut: vi.fn(async () => undefined),
  };
}

describe("LutLibraryEntry", () => {
  it("钮上屏；挂载期一个请求都不发", () => {
    const client = makeClient();
    render(<LutLibraryEntry client={client} />);

    expect(screen.getByTestId("lut-library-entry")).toBeInTheDocument();
    expect(client.listLuts).not.toHaveBeenCalled();
    expect(screen.queryByTestId("lut-library-panel")).toBeNull();
  });

  it("点开 ⇒ 浮层里是库管理面（注入的客户端进面板，拉列表才开始）", async () => {
    const client = makeClient();
    render(<LutLibraryEntry client={client} />);

    fireEvent.click(screen.getByTestId("lut-library-entry"));

    expect(screen.getByTestId("lut-library-panel")).toBeInTheDocument();
    expect(await screen.findByText("这个库现在是空的（既没有预设，也没有导入的）。")).toBeTruthy();
  });

  it("再点「关闭」⇒ 浮层收起", async () => {
    const client = makeClient();
    render(<LutLibraryEntry client={client} />);
    fireEvent.click(screen.getByTestId("lut-library-entry"));
    await screen.findByTestId("lut-library-panel");

    fireEvent.click(screen.getByTestId("lut-library-close"));

    expect(screen.queryByTestId("lut-library-panel")).toBeNull();
  });
});
