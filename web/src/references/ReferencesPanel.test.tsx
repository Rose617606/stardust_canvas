/** 引用面板（O 族六条口的上屏件）—— 行为逐条钉死。
 *
 * | 本件钉的格 | 坐标 |
 * |---|---|
 * | 候选列表（主体 ＋ 它的附件一起列出） | `useCanvasReferenceBridge.searchCandidates` |
 * | 可用性检查（POST resolve，只对选中项） | `checkAvailability` |
 * | 状态三态上屏（available 无标签） | `canvas.reference.deleted` / `missing` / `checkFailed`（中文表） |
 * | 文本引用预览 | `useCanvasResourceResolvers.handleLoadTextContent` |
 * | 依赖树（三条读） | `LineageTree` |
 * | 检查中加载文案 | `canvas.reference.checking`「检查中」（pending 态＝`status ?? "checking"`） |
 * | 整批可用完成反馈「全部可用」（**自建文案**） | `available` 回空标签，`canvas.reference.` 无 available 键 ⇒ 本面板自建动作入口补状态行（P-20） |
 * | 依赖树资产行点击（选中/定位） | `onSelectAsset`；唯一生产挂载未传⇒ 按派单取最保守行为「点击＝选中该资产」（P-19） |
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ReferencesPanel } from "./ReferencesPanel";
import type { CanvasReferencesClient } from "./canvasReferencesApi";
import type { DependenciesClient } from "./dependenciesApi";
import type {
  CanvasReference,
  CanvasReferenceCandidate,
  CanvasReferenceResolution,
} from "./referencesConstants";
import { REFERENCES_ASSET_ID_LABEL } from "./referencesConstants";

afterEach(() => {
  cleanup();
});

/**
 * 切页签 —— ⚠️ **必须派 `mouseDown` 不是 `click`**：Radix 的 Tabs 触发器在
 * `onMouseDown` 里切值（同 `help/HelpPanel.test.tsx:34-46` 记的那条）。
 */
function switchTab(id: string): void {
  fireEvent.mouseDown(
    document.querySelector(`[data-action-ui-id="${id}"]`) as HTMLElement,
  );
}

const REFERENCE: CanvasReference = {
  source: "subject",
  scope: "ent-1",
  id: "att-1",
  name: "face.png",
  subjectName: "小明",
  kind: "image",
};

const CANDIDATE: CanvasReferenceCandidate = {
  id: "ent-1",
  name: "小明",
  source: "subject",
  entityType: "character",
  references: [REFERENCE],
};

function makeReferencesClient(
  overrides: Partial<CanvasReferencesClient> = {},
): CanvasReferencesClient {
  return {
    searchReferences: vi.fn(async () => [CANDIDATE]),
    resolveReferences: vi.fn(async () => [{ reference: REFERENCE, status: "available" as const }]),
    loadReferenceText: vi.fn(async () => "正文"),
    referenceContentUrl: vi.fn(() => "http://gw/api/canvas-references/content?ref=x"),
    ...overrides,
  };
}

function makeDependenciesClient(
  overrides: Partial<DependenciesClient> = {},
): DependenciesClient {
  return {
    getUpstream: vi.fn(async () => ({ asset_id: "a1", depth: 5, nodes: [] })),
    getDownstream: vi.fn(async () => ({ asset_id: "a1", depth: 5, nodes: [] })),
    getInputs: vi.fn(async () => ({ asset_id: "a1", inputs: [] })),
    addDependency: vi.fn(async () => ({ id: 1 })),
    removeDependency: vi.fn(async () => ({ ok: true, deleted: true })),
    ...overrides,
  };
}

describe("ReferencesPanel：引用搜索", () => {
  it("提交查询 ⇒ 调 searchReferences；候选与它的附件一起上屏", async () => {
    const referencesClient = makeReferencesClient();
    render(
      <ReferencesPanel
        referencesClient={referencesClient}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    const input = screen.getByLabelText("搜索引用");
    fireEvent.change(input, { target: { value: "小明" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    await waitFor(() => {
      expect(referencesClient.searchReferences).toHaveBeenCalledWith("小明");
    });
    expect(await screen.findByText("face.png")).toBeDefined();
    expect(screen.getByText("character")).toBeDefined();
  });

  it("搜索失败 ⇒ 出「引用加载失败，请重试」（不静默）", async () => {
    const referencesClient = makeReferencesClient({
      searchReferences: vi.fn(async () => {
        throw new Error("boom");
      }),
    });
    render(
      <ReferencesPanel
        referencesClient={referencesClient}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    fireEvent.change(screen.getByLabelText("搜索引用"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("加载引用时出了问题，请稍后再试一次")).toBeDefined();
  });

  it("空结果 ⇒ 出「没有搜到相关的文件」", async () => {
    const referencesClient = makeReferencesClient({ searchReferences: vi.fn(async () => []) });
    render(
      <ReferencesPanel
        referencesClient={referencesClient}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    fireEvent.change(screen.getByLabelText("搜索引用"), { target: { value: "没有的" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("没有搜到相关的文件")).toBeDefined();
  });
});

describe("ReferencesPanel：可用性检查", () => {
  it("勾一条再检查 ⇒ resolveReferences 收到**那一条**；available 不上标签", async () => {
    const referencesClient = makeReferencesClient();
    render(
      <ReferencesPanel
        referencesClient={referencesClient}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    fireEvent.change(screen.getByLabelText("搜索引用"), { target: { value: "小明" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /face\.png/ }));
    fireEvent.click(screen.getByRole("button", { name: "检查是否可用" }));
    await waitFor(() => {
      expect(referencesClient.resolveReferences).toHaveBeenCalledWith([REFERENCE]);
    });
    // `available` 没有文案 ⇒ 不挂标签（这一格是"没有标签"，不是"标签是空的"）
    await waitFor(() => {
      expect(screen.queryByText("已删除")).toBeNull();
    });
  });

  it("检查中 ⇒ 出「检查中」；整批都可用 ⇒ 出「全部可用」", async () => {
    // 依据：pending 时 `status = resolution?.status ?? "checking"`，
    // 芯片按 `canvas.reference.checking` 上屏「检查中」（中文表）。
    // 整批都可用这一格**没有文案**（`available` 走得是空标签），本面板是自建动作入口，
    // 按 P-20 补一行状态文案（登记：测试文件头那张表）。
    let resolveCheck: ((rows: CanvasReferenceResolution[]) => void) | undefined;
    const referencesClient = makeReferencesClient({
      resolveReferences: vi.fn(
        () =>
          new Promise<CanvasReferenceResolution[]>((resolve) => {
            resolveCheck = resolve;
          }),
      ),
    });
    render(
      <ReferencesPanel
        referencesClient={referencesClient}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    fireEvent.change(screen.getByLabelText("搜索引用"), { target: { value: "小明" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /face\.png/ }));
    fireEvent.click(screen.getByRole("button", { name: "检查是否可用" }));

    // 加载态必须可见（请求悬着，用户要知道"在查"）
    expect(await screen.findByText("检查中")).toBeDefined();

    resolveCheck?.([{ reference: REFERENCE, status: "available" }]);
    // 整批都可用 ⇒ 明确的完成反馈，而不是"屏幕上什么都没变"
    expect(await screen.findByText("全部可用")).toBeDefined();
  });

  it("`deleted` 状态上屏「已删除」、且**不出**「全部可用」", async () => {
    const referencesClient = makeReferencesClient({
      resolveReferences: vi.fn(async () => [{ reference: REFERENCE, status: "deleted" as const }]),
    });
    render(
      <ReferencesPanel
        referencesClient={referencesClient}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    fireEvent.change(screen.getByLabelText("搜索引用"), { target: { value: "小明" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /face\.png/ }));
    fireEvent.click(screen.getByRole("button", { name: "检查是否可用" }));
    expect(await screen.findByText("已删除")).toBeDefined();
    // 问题态不是"全部可用"——这句只在整批都没有问题标签时出现
    expect(screen.queryByText("全部可用")).toBeNull();
  });

  it("没勾任何一条 ⇒ 检查按钮禁用（不发空请求）", async () => {
    const referencesClient = makeReferencesClient();
    render(
      <ReferencesPanel
        referencesClient={referencesClient}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    fireEvent.change(screen.getByLabelText("搜索引用"), { target: { value: "小明" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    await screen.findByText("face.png");
    expect(
      (screen.getByRole("button", { name: "检查是否可用" }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });
});

describe("ReferencesPanel：页签容器的显示语义（8102 真机踩到的坑）", () => {
  it("两个 TabsContent 的 className **都不含 `flex`**（含了会把非活动页签撑出来占半屏）", () => {
    // Why 这条有牙：Radix 把非活动页签收起来靠的是 `hidden` 属性（UA 的
    // `[hidden]{display:none}`）；容器类里再写一个 `flex`（`display:flex`）会**盖掉**那条，
    // 于是两个页签各占一半高度——2026-10-11 在 8102 真机截图上就是这么露的
    // （修复前 `a10-references-lineage-8102.png` 第一版：输入框掉到面板中线）。
    // 谁再把 `flex` 加回 TabsContent，这条当场红。
    render(
      <ReferencesPanel
        referencesClient={makeReferencesClient()}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    const panels = screen.getAllByRole("tabpanel", { hidden: true });
    expect(panels).toHaveLength(2);
    for (const panel of panels) {
      expect(panel.className.split(/\s+/)).not.toContain("flex");
    }
  });
});

describe("ReferencesPanel：依赖段", () => {
  it("切到依赖段、给资产 id ⇒ 三条读各发一次，三段标题上屏", async () => {
    const dependenciesClient = makeDependenciesClient();
    render(
      <ReferencesPanel
        referencesClient={makeReferencesClient()}
        dependenciesClient={dependenciesClient}
      />,
    );
    switchTab("mention-tab-lineage");
    fireEvent.change(screen.getByLabelText("资产 ID"), { target: { value: "a1" } });
    await waitFor(() => {
      expect(dependenciesClient.getUpstream).toHaveBeenCalledWith("a1", 5);
    });
    expect(dependenciesClient.getDownstream).toHaveBeenCalledWith("a1", 5);
    expect(dependenciesClient.getInputs).toHaveBeenCalledWith("a1");
    expect(screen.getByText("上游来源")).toBeDefined();
    expect(screen.getByText("下游衍生")).toBeDefined();
    expect(screen.getByText("直接输入")).toBeDefined();
  });

  it("生产挂载：上游资产行可点 ⇒ 资产 ID 切成该资产、血缘随之重查（选中/定位）", async () => {
    // 依据（实读）：`LineageTree` 接受 `onSelectAsset`，`AssetRow` 在
    // 有回调时 `disabled: !onSelectAsset` 为假、点击回传 `assetId`；
    // 但唯一生产挂载 `AssetHoverPopupInner` 没传它（逐字
    // `<LineageTree assetId: asset.id />`）⇒ 这一格在生产上也是 disabled。
    // 本仓无"画布定位"宿主，按派单要求取最保守行为：点击＝选中该资产（资产 ID 输入框
    // 切到它，血缘树以它为根重查）。登记：测试文件头那张表。
    const dependenciesClient = makeDependenciesClient({
      getUpstream: vi.fn(async () => ({
        asset_id: "a1",
        depth: 5,
        nodes: [
          {
            id: 1,
            parent_id: "parent-a",
            parent_attachment_id: null,
            child_id: "a1",
            role: "source",
            depth: 1,
            parent_path: "parent-a.txt",
            parent_name: "parent-a.txt",
            parent_status: "active",
          },
        ],
      })),
    });
    render(
      <ReferencesPanel
        referencesClient={makeReferencesClient()}
        dependenciesClient={dependenciesClient}
      />,
    );
    switchTab("mention-tab-lineage");
    fireEvent.change(screen.getByLabelText("资产 ID"), { target: { value: "a1" } });

    const assetRow = await screen.findByRole("button", { name: /parent-a\.txt/ });
    // 生产挂载传了 onSelectAsset ⇒ 行不再是 disabled（红：修前为 true）
    expect((assetRow as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(assetRow);
    expect((screen.getByLabelText("资产 ID") as HTMLInputElement).value).toBe("parent-a");
    await waitFor(() => {
      expect(dependenciesClient.getUpstream).toHaveBeenCalledWith("parent-a", 5);
    });
  });

  it("未给资产 id ⇒ 依赖段只出提示句、一条请求都不发", () => {
    const dependenciesClient = makeDependenciesClient();
    render(
      <ReferencesPanel
        referencesClient={makeReferencesClient()}
        dependenciesClient={dependenciesClient}
      />,
    );
    switchTab("mention-tab-lineage");
    expect(screen.getByText("先选一个资产，才能查看它的依赖关系")).toBeDefined();
    expect(dependenciesClient.getUpstream).not.toHaveBeenCalled();
  });
});

describe("ReferencesPanel：面板根的 box-sizing（2026-10-13 真机抓到的底部被裁）", () => {
  it("★ 面板根显式选了 `box-border`", () => {
    // Why 在局部上这一条：本仓刻意不引 Tailwind preflight（`theme.css:8-12` 有 Why）
    // ⇒ 全局没有 `box-sizing: border-box`。面板根是 `h-full` ＋ `p-4`，在 content-box 下
    // **总高＝容器高 ＋ 32px**，比容器整整高出一截；而素材库页签的容器是 `overflow-hidden`
    // 的 TabsContent（`AssetsPage.tsx` 的内容层）⇒ 多出来的那一截被祖先裁掉，面板内滚动区的
    // "可视口"因此少 16px——**滚到底也够不到**最下面那一行（行动行）。
    // 真机读数（复量岗 probe-9413f，三档全中）：越出元素恒 7 个，
    // `检查可用性` 按钮可见 8/24、"已选 0" 4/16；给根注入 border-box 后当场归 0
    // （`probe-9413g` 反事实）。
    // ⚠️ **jsdom 没有排版，这条量不出高度/裁切**——它只钉"这一格选了 border-box"这个决定
    // （与 `canvas/CardDurationControl.test.tsx:59-71` 同一条纪律）；真正的证据是真机三档读数
    // （写岗交付报告·真机复验）。删掉 `box-border` 这条会红，裁切会回来。
    const { container } = render(
      <ReferencesPanel
        referencesClient={makeReferencesClient()}
        dependenciesClient={makeDependenciesClient()}
      />,
    );
    const root = container.firstElementChild;
    expect(root).not.toBeNull();
    expect(String(root?.className).split(/\s+/)).toContain("box-border");
  });
});

describe("ReferencesPanel：initialAssetId（资产页行内「关系」的预填）", () => {
  it("★ 给了初值 ⇒ 切到「依赖」页签，资产 ID 输入框就是它", () => {
    render(
      <ReferencesPanel
        referencesClient={makeReferencesClient()}
        dependenciesClient={makeDependenciesClient()}
        initialAssetId="asset-1"
      />,
    );
    switchTab("mention-tab-lineage");
    expect(screen.getByRole("textbox", { name: REFERENCES_ASSET_ID_LABEL })).toHaveValue(
      "asset-1",
    );
  });
});
