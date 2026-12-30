/** 依赖树（O 族三条读的上屏件）。
 *
 * 期望值出处＝bundle 逐行实读：
 * - 三段标题与空态：`lineage.upstreamTitle` / `downstreamTitle` / `inputsTitle` /
 *   `standaloneUpstream` / `standaloneDownstream` / `noInputs`（中文表）；
 * - 深度分层的标签：`lineage.depthLabel`与 `lineage.depthTruncated`；
 * - 断链两态：`lineage.brokenParent` / `brokenParentWithPath` / `brokenAttachment`；
 * - 角色胶囊：`assetRole.*`；
 * - 三段数据来自**三条独立请求**（`useAssetLineage` / `useAssetDescendants` / `useAssetInputs`，
 *）——一条炸不影响另外两条（每节各自 loading/error）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";

import { LineageTree } from "./LineageTree";
import type { DependencyLineage, DependenciesClient } from "./dependenciesApi";

afterEach(() => {
  cleanup();
});

function makeClient(overrides: Partial<DependenciesClient> = {}): DependenciesClient {
  return {
    getUpstream: vi.fn(async () => ({ asset_id: "a1", depth: 5, nodes: [] })),
    getDownstream: vi.fn(async () => ({ asset_id: "a1", depth: 5, nodes: [] })),
    getInputs: vi.fn(async () => ({ asset_id: "a1", inputs: [] })),
    addDependency: vi.fn(async () => ({ id: 1 })),
    removeDependency: vi.fn(async () => ({ ok: true, deleted: true })),
    ...overrides,
  };
}

describe("LineageTree：无选中", () => {
  it("assetId 为空 ⇒ 只出提示句，一条请求都不发", () => {
    const client = makeClient();
    render(<LineageTree assetId="" client={client} />);
    expect(screen.getByText("先选一个资产，才能查看它的依赖关系")).toBeDefined();
    expect(client.getUpstream).not.toHaveBeenCalled();
  });
});

describe("LineageTree：三段标题与空态", () => {
  it("三段标题齐出；三条空态各自成句", async () => {
    const client = makeClient();
    render(<LineageTree assetId="a1" client={client} />);
    expect(screen.getByText("上游来源")).toBeDefined();
    expect(screen.getByText("下游衍生")).toBeDefined();
    expect(screen.getByText("直接输入")).toBeDefined();
    await waitFor(() => {
      expect(screen.getByText("没有上游来源")).toBeDefined();
    });
    expect(screen.getByText("暂时没有任何下游使用它")).toBeDefined();
    expect(screen.getByText("没有非来源输入")).toBeDefined();
  });

  it("三条请求各发一次，depth 透传", async () => {
    const client = makeClient();
    render(<LineageTree assetId="a1" client={client} depth={3} />);
    await waitFor(() => {
      expect(client.getUpstream).toHaveBeenCalledWith("a1", 3);
    });
    expect(client.getDownstream).toHaveBeenCalledWith("a1", 3);
    expect(client.getInputs).toHaveBeenCalledWith("a1");
  });

  it("某一节报错 ⇒ 只那一节出「加载时出错：…」，其余两节照常", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => {
        throw new Error("boom");
      }),
    });
    render(<LineageTree assetId="a1" client={client} />);
    await waitFor(() => {
      expect(screen.getByText("加载时出错：boom")).toBeDefined();
    });
    // 另两节的空态还在 —— 一条炸不拖累别条
    expect(screen.getByText("暂时没有任何下游使用它")).toBeDefined();
    expect(screen.getByText("没有非来源输入")).toBeDefined();
  });
});

describe("LineageTree：上游按深度分层", () => {
  it("深度标签、角色胶囊、深度封顶提示三样齐出", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 2,
        nodes: [
          {
            id: 1,
            parent_id: "p1",
            parent_attachment_id: null,
            child_id: "a1",
            role: "source",
            depth: 1,
            parent_path: "in.png",
            parent_name: "in.png",
            parent_status: "active",
          },
          {
            id: 2,
            parent_id: "p2",
            parent_attachment_id: null,
            child_id: "a1",
            role: "style",
            depth: 2,
            parent_path: "style.png",
            parent_name: "style.png",
            parent_status: "missing",
          },
        ],
      })),
    });
    render(<LineageTree assetId="a1" client={client} depth={2} />);
    await waitFor(() => {
      expect(screen.getByText("1 层依赖 · 1 项")).toBeDefined();
    });
    expect(screen.getByText("2 层依赖 · 1 项")).toBeDefined();
    expect(screen.getByText("in.png")).toBeDefined();
    expect(screen.getByText("style.png")).toBeDefined();
    expect(screen.getByText("原始资产")).toBeDefined();
    expect(screen.getByText("风格图")).toBeDefined();
    // 有节点 depth >= maxDepth ⇒ 封顶提示
    expect(screen.getByText("深度上限是 2 层，更深的依赖没有展开")).toBeDefined();
  });

  it("附件边的两态：在册出「实体名 / 文件名」，不在册出断链句", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 5,
        nodes: [
          {
            id: 1,
            parent_id: null,
            parent_attachment_id: "att-1",
            child_id: "a1",
            role: "reference",
            depth: 1,
            parent_path: null,
            parent_name: null,
            parent_status: null,
            parent_attachment_filename: "face.png",
            parent_attachment_entity_id: "e1",
            parent_attachment_entity_name: "小明",
            parent_attachment_entity_type: "character",
          },
          {
            id: 2,
            parent_id: null,
            parent_attachment_id: "att-2",
            child_id: "a1",
            role: "reference",
            depth: 1,
            parent_path: null,
            parent_name: null,
            parent_status: null,
          },
        ],
      })),
    });
    render(<LineageTree assetId="a1" client={client} />);
    await waitFor(() => {
      expect(screen.getByText("小明 / face.png")).toBeDefined();
    });
    expect(screen.getByText("这个资产的附件已经不存在了")).toBeDefined();
  });

  it("name 与 path 都有且不同：行上屏 name（`name ?? path`），path 只作 title", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 5,
        nodes: [
          {
            id: 1,
            parent_id: "p1",
            parent_attachment_id: null,
            child_id: "a1",
            role: "source",
            depth: 1,
            parent_path: "files/real-path.png",
            parent_name: "展示名.png",
            parent_status: "active",
          },
        ],
      })),
    });
    render(<LineageTree assetId="a1" client={client} />);
    // 次序钉死：name 优先。若实现写成 `path ?? name`，这里按展示名就找不到。
    const row = await screen.findByRole("button", { name: /展示名\.png/ });
    expect(within(row).queryByText("files/real-path.png")).toBeNull();
    expect(screen.queryByText("files/real-path.png")).toBeNull();
    // path 仍保留在 title 上（悬停可见），不是被丢掉。
    expect(row.getAttribute("title")).toBe("files/real-path.png");
  });

  it("中间态：实体名有、文件名缺 ⇒ 仍按断链句上屏（两样缺一样就不算在册）", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 5,
        nodes: [
          {
            id: 1,
            parent_id: null,
            parent_attachment_id: "att-1",
            child_id: "a1",
            role: "reference",
            depth: 1,
            parent_path: null,
            parent_name: null,
            parent_status: null,
            parent_attachment_entity_id: "e1",
            parent_attachment_entity_name: "小明",
            parent_attachment_entity_type: "character",
            // parent_attachment_filename 缺席：名字读到了，文件名没读到。
          },
        ],
      })),
    });
    render(<LineageTree assetId="a1" client={client} />);
    await waitFor(() => {
      expect(screen.getByText("这个资产的附件已经不存在了")).toBeDefined();
    });
    // 不许拼出半截「小明 / …」的行。
    expect(screen.queryByText(/小明/)).toBeNull();
  });
});

describe("LineageTree：下游与直接输入", () => {
  it("下游行带「+N」深度提示，节点可点回传 assetId", async () => {
    const onSelectAsset = vi.fn();
    const client = makeClient({
      getDownstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 5,
        nodes: [
          {
            id: 9,
            parent_id: "a1",
            parent_attachment_id: null,
            child_id: "c1",
            role: "source",
            depth: 3,
            child_path: "out.png",
            child_name: "out.png",
            child_status: "active",
          },
        ],
      })),
    });
    render(<LineageTree assetId="a1" client={client} onSelectAsset={onSelectAsset} />);
    const row = await screen.findByRole("button", { name: /out\.png/ });
    expect(within(row).getByText("+2")).toBeDefined();
    row.click();
    expect(onSelectAsset).toHaveBeenCalledWith("c1");
  });

  it("直接输入：节点名与角色胶囊上屏（`inputs` 那支不带 depth、带 created_at）", async () => {
    const client = makeClient({
      getInputs: vi.fn(async () => ({
        asset_id: "a1",
        inputs: [
          {
            id: 3,
            parent_id: "p9",
            parent_attachment_id: null,
            child_id: "a1",
            role: "source",
            created_at: 1_700_000_000_000,
            parent_path: "first.png",
            parent_name: "first.png",
            parent_status: "active",
          },
        ],
      })),
    });
    render(<LineageTree assetId="a1" client={client} />);
    await waitFor(() => {
      expect(screen.getByText("first.png")).toBeDefined();
    });
    expect(screen.getByText("原始资产")).toBeDefined();
  });
});

describe("LineageTree：上下游同时触顶 / 同时报错", () => {
  it("上下游同时触顶：depth 封顶提示各出现一次", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 2,
        nodes: [
          {
            id: 1,
            parent_id: "p1",
            parent_attachment_id: null,
            child_id: "a1",
            role: "source",
            depth: 2,
            parent_path: "up.png",
            parent_name: "up.png",
            parent_status: "active",
          },
        ],
      })),
      getDownstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 2,
        nodes: [
          {
            id: 2,
            parent_id: "a1",
            parent_attachment_id: null,
            child_id: "c1",
            role: "source",
            depth: 2,
            child_path: "down.png",
            child_name: "down.png",
            child_status: "active",
          },
        ],
      })),
    });

    render(<LineageTree assetId="a1" client={client} depth={2} />);

    await waitFor(() => {
      expect(
        screen.getAllByText("深度上限是 2 层，更深的依赖没有展开"),
      ).toHaveLength(2);
    });
  });

  it("上下游同时报错：各自出「加载失败」，直接输入照常", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => {
        throw new Error("up boom");
      }),
      getDownstream: vi.fn(async () => {
        throw new Error("down boom");
      }),
    });

    render(<LineageTree assetId="a1" client={client} />);

    await waitFor(() => {
      expect(screen.getByText("加载时出错：up boom")).toBeDefined();
    });
    expect(screen.getByText("加载时出错：down boom")).toBeDefined();
    expect(screen.getByText("没有非来源输入")).toBeDefined();
  });
});

describe("LineageTree：缺失资产的可观察状态", () => {
  it("parent_status=missing 的行半透明，active 行保持常态", async () => {
    const client = makeClient({
      getUpstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 5,
        nodes: [
          {
            id: 1,
            parent_id: "gone",
            parent_attachment_id: null,
            child_id: "a1",
            role: "source",
            depth: 1,
            parent_path: "gone.png",
            parent_name: "gone.png",
            parent_status: "missing",
          },
          {
            id: 2,
            parent_id: "live",
            parent_attachment_id: null,
            child_id: "a1",
            role: "source",
            depth: 1,
            parent_path: "live.png",
            parent_name: "live.png",
            parent_status: "active",
          },
        ],
      })),
    });

    render(<LineageTree assetId="a1" client={client} />);

    const missingRow = await screen.findByRole("button", { name: /gone\.png/ });
    const activeRow = screen.getByRole("button", { name: /live\.png/ });
    expect(missingRow.classList.contains("opacity-50")).toBe(true);
    expect(activeRow.classList.contains("opacity-50")).toBe(false);
  });
});

describe("LineageTree：旧请求的 alive 守卫（切资产 / 切深度）", () => {
  /** 手控 resolve 的悬置请求。 */
  function deferred<T>() {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((settle) => {
      resolve = settle;
    });
    return { promise, resolve };
  }

  /** 上游一行（名字与路径同值，避免和 name/path 次序用例混淆）。 */
  function upstreamRow(name: string) {
    return {
      id: 1,
      parent_id: "p1",
      parent_attachment_id: null,
      child_id: "a1",
      role: "source",
      depth: 1,
      parent_path: name,
      parent_name: name,
      parent_status: "active",
    };
  }

  it("切资产：旧资产先发后到的回包不许覆盖新资产的视图", async () => {
    const staleForA1 = deferred<DependencyLineage>();
    const freshForA2 = deferred<DependencyLineage>();
    const client = makeClient({
      getUpstream: vi.fn((assetId: string) =>
        assetId === "a1" ? staleForA1.promise : freshForA2.promise,
      ),
    });
    const { rerender } = render(<LineageTree assetId="a1" client={client} />);
    await waitFor(() => {
      expect(client.getUpstream).toHaveBeenCalledWith("a1", 5);
    });

    rerender(<LineageTree assetId="a2" client={client} />);
    await waitFor(() => {
      expect(client.getUpstream).toHaveBeenCalledWith("a2", 5);
    });

    // 新资产先回：上屏它的行。
    await act(async () => {
      freshForA2.resolve({ asset_id: "a2", depth: 5, nodes: [upstreamRow("second.png")] });
      await freshForA2.promise;
    });
    expect(await screen.findByText("second.png")).toBeDefined();

    // 旧资产后回：alive 守卫必须丢掉它，屏幕不许被顶成 first.png。
    await act(async () => {
      staleForA1.resolve({ asset_id: "a1", depth: 5, nodes: [upstreamRow("first.png")] });
      await staleForA1.promise;
    });
    expect(screen.queryByText("first.png")).toBeNull();
    expect(screen.getByText("second.png")).toBeDefined();
  });

  it("切深度：旧深度的回包晚到，不许覆盖新深度的视图", async () => {
    const staleDepth2 = deferred<DependencyLineage>();
    const freshDepth5 = deferred<DependencyLineage>();
    const client = makeClient({
      getUpstream: vi.fn((_assetId: string, depth?: number) =>
        depth === 2 ? staleDepth2.promise : freshDepth5.promise,
      ),
    });
    const { rerender } = render(<LineageTree assetId="a1" client={client} depth={2} />);
    await waitFor(() => {
      expect(client.getUpstream).toHaveBeenCalledWith("a1", 2);
    });

    rerender(<LineageTree assetId="a1" client={client} depth={5} />);
    await waitFor(() => {
      expect(client.getUpstream).toHaveBeenCalledWith("a1", 5);
    });

    await act(async () => {
      freshDepth5.resolve({ asset_id: "a1", depth: 5, nodes: [upstreamRow("deep.png")] });
      await freshDepth5.promise;
    });
    expect(await screen.findByText("deep.png")).toBeDefined();

    await act(async () => {
      staleDepth2.resolve({ asset_id: "a1", depth: 2, nodes: [upstreamRow("shallow.png")] });
      await staleDepth2.promise;
    });
    expect(screen.queryByText("shallow.png")).toBeNull();
    expect(screen.getByText("deep.png")).toBeDefined();
  });
});
