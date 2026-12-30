/** 项目资产面板（P 族四条口的上屏件）——行为逐条钉死。
 *
 * | 本件钉的格 | 实读坐标 |
 * |---|---|
 * | @ 提及候选列表（名字／路径／类型／时间） | `useMention`＋ 列表行埋点 `asset-mention-row-${idx}` |
 * | 搜索框埋点 | `asset-mention-list.search` |
 * | 空态两分（无资产／无命中） | `localAssets.empty`／`mention.popover.empty` |
 * | 截断提示 | `mention.popover.truncated` |
 * | 锚定（「添加到 agent」那一跳） | `useAnchorProjectAssets`（动作文案） |
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ProjectAssetsPanel } from "./ProjectAssetsPanel";
import type { ProjectAssetsClient } from "./projectAssetsApi";

afterEach(() => {
  cleanup();
});

function makeClient(overrides: Partial<ProjectAssetsClient> = {}): ProjectAssetsClient {
  return {
    searchProjectAssetMentions: vi.fn(async () => ({
      items: [{ name: "face.png", path: ".stardust/project-assets/face.png", kind: "image", mtimeMs: 1 }],
      truncated: false,
    })),
    anchorProjectAssets: vi.fn(async () => ({
      ok: true,
      anchored: [{ path: ".stardust/project-assets/a.png", filename: "a.png" }],
    })),
    propagateProjectAssetEvents: vi.fn(async () => ({
      ok: true,
      relinked: 0,
      rekeyed: 0,
      removed: 0,
      noop: 0,
      failed: 0,
    })),
    trackFile: vi.fn(async () => ({
      ok: true,
      id: "as-1",
      path: "x.png",
      type: "image",
      metadata: {},
    })),
    ...overrides,
  };
}

describe("ProjectAssetsPanel：@ 提及候选", () => {
  it("提交查询 ⇒ 调 searchProjectAssetMentions（带 limit）；候选行上屏", async () => {
    const client = makeClient();
    render(<ProjectAssetsPanel client={client} />);
    fireEvent.change(screen.getByLabelText("在项目资产中搜索"), { target: { value: "face" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    await waitFor(() => {
      expect(client.searchProjectAssetMentions).toHaveBeenCalledWith("face", 50);
    });
    expect(await screen.findByText("face.png")).toBeDefined();
    expect(screen.getByText(".stardust/project-assets/face.png")).toBeDefined();
  });

  it("空查询无资产 ⇒ 「暂无项目资产」；有关键词无命中 ⇒ 「没有匹配的文件」", async () => {
    const client = makeClient({
      searchProjectAssetMentions: vi.fn(async () => ({ items: [], truncated: false })),
    });
    render(<ProjectAssetsPanel client={client} />);
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("当前项目还没有资产")).toBeDefined();

    fireEvent.change(screen.getByLabelText("在项目资产中搜索"), { target: { value: "zzz" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("没有搜到相关的文件")).toBeDefined();
  });

  it("truncated ⇒ 出截断提示", async () => {
    const client = makeClient({
      searchProjectAssetMentions: vi.fn(async () => ({
        items: [{ name: "a.png", path: "a.png", kind: "image" }],
        truncated: true,
      })),
    });
    render(<ProjectAssetsPanel client={client} />);
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("结果太多，这里只列出了一部分；请把搜索范围收窄些")).toBeDefined();
  });

  it("搜索失败 ⇒ 出错误句（不静默）", async () => {
    const client = makeClient({
      searchProjectAssetMentions: vi.fn(async () => {
        throw new Error("boom");
      }),
    });
    render(<ProjectAssetsPanel client={client} />);
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("项目资产搜索失败，请重试")).toBeDefined();
  });

  it("埋点：列表容器与搜索框用固定 id，行按序编号", async () => {
    const client = makeClient();
    render(<ProjectAssetsPanel client={client} />);
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    await screen.findByText("face.png");
    expect(document.querySelector('[data-action-ui-id="asset-mention-list"]')).not.toBeNull();
    expect(document.querySelector('[data-action-ui-id="asset-mention-list.search"]')).not.toBeNull();
    expect(document.querySelector('[data-action-ui-id="asset-mention-row-0"]')).not.toBeNull();
  });
});

describe("ProjectAssetsPanel：锚定（添加到 agent）", () => {
  it("贴路径点锚定 ⇒ 发 items 支，回执行上屏", async () => {
    const client = makeClient();
    render(<ProjectAssetsPanel client={client} />);
    fireEvent.change(screen.getByLabelText("文件绝对路径"), {
      target: { value: "D:/ws/face.png" },
    });
    fireEvent.click(screen.getByRole("button", { name: "锚定" }));
    await waitFor(() => {
      expect(client.anchorProjectAssets).toHaveBeenCalledWith([{ path: "D:/ws/face.png" }]);
    });
    expect(await screen.findByText("a.png")).toBeDefined();
  });

  it("空白路径 ⇒ 锚定钮禁用（不发空请求）", () => {
    const client = makeClient();
    render(<ProjectAssetsPanel client={client} />);
    expect((screen.getByRole("button", { name: "锚定" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });

  it("逐条失败 ⇒ 那一行的错误句上屏", async () => {
    const client = makeClient({
      anchorProjectAssets: vi.fn(async () => ({
        ok: true,
        anchored: [],
        errors: [{ path: "rel/x.png", error: "Path must be absolute" }],
      })),
    });
    render(<ProjectAssetsPanel client={client} />);
    fireEvent.change(screen.getByLabelText("文件绝对路径"), { target: { value: "rel/x.png" } });
    fireEvent.click(screen.getByRole("button", { name: "锚定" }));
    expect(await screen.findByText(/Path must be absolute/)).toBeDefined();
  });
});

describe("ProjectAssetsPanel：面板根的 box-sizing（2026-10-13 真机抓到的底部被裁）", () => {
  it("★ 面板根显式选了 `box-border`", () => {
    // Why 在局部上这一条：本仓刻意不引 Tailwind preflight（`theme.css:8-12` 有 Why）
    // ⇒ 全局没有 `box-sizing: border-box`。面板根是 `h-full` ＋ `p-4`，在 content-box 下
    // **总高＝容器高 ＋ 32px**；素材库页签的容器是 `overflow-hidden` 的 TabsContent
    // （`AssetsPage.tsx` 的内容层）⇒ 多出来的那一截被祖先裁掉 ⇒ **列表下方那一行「添加到 agent
    // / 锚定」滚到底也够不到**（列表是列表自己的滚动区，这一行是它的兄弟，滚它救不了）。
    // 真机读数（复量岗 probe-9413f，三档全中）：越出元素恒 5 个，
    // `INPUT`（锚定路径）可见 16/32、`BUTTON 锚定` 12/24；给根注入 border-box 后当场归 0
    // （`probe-9413g` 反事实）。
    // ⚠️ **jsdom 没有排版，这条量不出高度/裁切**——它只钉"这一格选了 border-box"这个决定
    // （与 `canvas/CardDurationControl.test.tsx:59-71` 同一条纪律）；真正的证据是真机三档读数
    // （写岗交付报告·真机复验）。删掉 `box-border` 这条会红，裁切会回来。
    const { container } = render(<ProjectAssetsPanel client={makeClient()} />);
    const root = container.firstElementChild;
    expect(root).not.toBeNull();
    expect(String(root?.className).split(/\s+/)).toContain("box-border");
  });
});
