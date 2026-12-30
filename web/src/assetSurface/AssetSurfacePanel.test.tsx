// [假绿降级 2026-10-18] 本文件为单元/桩层测试，断言 mock 调用/上屏文案，不证明端到端。
// 端到端真环境覆盖见：e2e/controls/assets-suggestions-surface.spec.ts:970/1045/1113/1178（e1 已复核）。
// 具体条目：W-045（合并候选）→ assets-suggestions-surface.spec.ts:970（真 POST→missing 行接管＋候选行删除）；
//           W-046（手动定位）→ :1045（区内只写库）／:1113（区外拷文件进工作区＋改绑）；
//           W-047（移除缺失行）→ :1178（真 POST→assets 行硬删→列表行消失）。
/** G 资产面面板（B13）—— 四节行为逐条钉死（客户端注入，不装被测物）。
 *
 * 面板＝「资产表／元数据／资源标签（单条＋批量）／缺件三件＋对账」四节；本节
 * 断言的都是**发出去的那一条请求**与**上屏的那一句**（文案见各用例）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AssetSurfacePanel } from "./AssetSurfacePanel";
import {
  AssetSurfaceApiError,
  type AssetSurfaceClientLike,
  type AssetSurfaceRecord,
  type AssetReconcileResult,
  type AssetTagMutationOperation,
} from "./assetSurfaceApi";
import {
  ASSET_TAGS_BATCH_TAG_MISSING,
  ASSET_TAGS_MUTATION_ASSET_MISSING,
  ASSET_TAGS_NONE_LABEL,
} from "./assetSurfaceConstants";
import { publishTagRegistry, resetTagRegistrySnapshot } from "../tags/tagRegistryStore";
import { CANVAS_TAG_REGISTRY_VERSION } from "../tags/tagRegistry";
import { TAG_STRINGS } from "../tags/tagStrings";

afterEach(() => {
  cleanup();
  resetTagRegistrySnapshot();
});

const ROW_ACTIVE: AssetSurfaceRecord = {
  id: "a1",
  path: "media/a.png",
  type: "image",
  name: "a.png",
  time: "2026-10-11T00:00:00.000Z",
  fileSize: 12,
  tagIds: [],
  status: "active",
};

const ROW_MISSING_WITH_CANDIDATE: AssetSurfaceRecord = {
  id: "a2",
  path: "media/b.png",
  type: "image",
  name: "b.png",
  status: "active",
  candidate: { asset_id: "c9", path: "media/c.png" },
};

const ROW_MISSING_NO_CANDIDATE: AssetSurfaceRecord = {
  id: "a3",
  path: "media/c.png",
  type: "image",
  name: "c.png",
  status: "missing",
};

function fakeClient(overrides: Partial<AssetSurfaceClientLike> = {}): AssetSurfaceClientLike {
  return {
    listAssets: vi.fn(async () => [ROW_ACTIVE]),
    listAssetsByFolder: vi.fn(async () => []),
    createTextAsset: vi.fn(async () => ({ ok: true as const, assetId: "t1", path: "第一行.md" })),
    updateAssetMetadata: vi.fn(async () => ({ ok: true, metadata: { description: "改了" } })),
    updateAssetTags: vi.fn(async () => ({ ok: true, tagIds: ["color:red"] })),
    updateAssetTagsBatch: vi.fn(async () => ({ ok: true, updatedAssets: [] })),
    mergeCandidate: vi.fn(async () => ({ ok: true as const })),
    removeMissing: vi.fn(async () => ({ ok: true as const })),
    locateMissing: vi.fn(async () => ({ ok: true as const })),
    triggerReconcile: vi.fn(async (): Promise<AssetReconcileResult> => ({ status: "completed", duration_ms: 3 })),
    ...overrides,
  };
}

async function renderPanel(client: AssetSurfaceClientLike) {
  const view = render(<AssetSurfacePanel client={client} />);
  await screen.findByTestId("asset-surface-list-status");
  return view;
}

/** P-164：面板的筛选/批量选择读共享名册快照（生产由 `AssetsPage` 注入客户端灌入）。
 *  这里直接灌快照——测的仍是面板真身，替的只是外部名册网关。 */
function publishFilterRegistry(): void {
  publishTagRegistry({
    version: CANVAS_TAG_REGISTRY_VERSION,
    revision: 1,
    orderMode: "default",
    tags: [
      { id: "color:red", kind: "color", color: "#FF5F57", legacyNameKey: "canvasTags.preset.red" },
      { id: "keyword:hero", kind: "keyword", name: "英雄" },
    ],
  });
}

/** 批量贴标失败的统一装配：让 `mutateAssetTags` 抛出用例给的错误，走真面板的
 *  勾选→选标→贴标三下，**等失败态上屏**（`role=alert`）后返回那行状态。
 *  `error` 用 `unknown`：生产里 catch 到的既可能是 `AssetSurfaceApiError`，也可能是裸 Error。 */
async function runBatchTagFailure(error: unknown): Promise<HTMLElement> {
  const client = fakeClient({
    listAssets: vi.fn(async () => [ROW_ACTIVE]),
    mutateAssetTags: vi.fn(async () => {
      throw error;
    }),
  });
  await renderPanel(client);
  fireEvent.click((await screen.findAllByTestId("asset-surface-row-check"))[0] as HTMLElement);
  fireEvent.change(screen.getByTestId("asset-surface-batch-tag-select"), {
    target: { value: "color:red" },
  });
  fireEvent.click(screen.getByTestId("asset-surface-batch-apply"));
  // 先等 running 那一帧过去（`role=status`），再读失败态。
  await waitFor(() =>
    expect(screen.getByTestId("asset-surface-batch-status").getAttribute("role")).toBe("alert"),
  );
  return screen.getByTestId("asset-surface-batch-status");
}

/** 单行 toggle 失败的统一装配：选中唯一一行→点第一枚颜色 chip，**等失败态上屏**
 *  （`role=alert`）后返回标签节的状态行。与批量失败共用同一格 `tagMutationErrorMessage`。 */
async function runSingleTagToggleFailure(error: unknown): Promise<HTMLElement> {
  const client = fakeClient({
    mutateAssetTags: vi.fn(async () => {
      throw error;
    }),
  });
  await renderPanel(client);
  fireEvent.click(await screen.findByTestId("asset-surface-row"));
  const chip = (await screen.findAllByTestId("asset-surface-tag-chip")).find(
    (node) => node.getAttribute("data-tag-id") === "color:red",
  );
  fireEvent.click(chip as HTMLElement);
  await waitFor(() =>
    expect(screen.getByTestId("asset-surface-tags-status").getAttribute("role")).toBe("alert"),
  );
  return screen.getByTestId("asset-surface-tags-status");
}

describe("AssetSurfacePanel：第一节 资产表", () => {
  it("挂载即拉全表；行上屏（名称/路径/类型都在）", async () => {
    const client = fakeClient();
    await renderPanel(client);
    expect(client.listAssets).toHaveBeenCalledTimes(1);
    const row = await screen.findByTestId("asset-surface-row");
    expect(row.getAttribute("data-asset-id")).toBe("a1");
    expect(row.textContent).toContain("a.png");
    expect(row.textContent).toContain("media/a.png");
  });

  it("「按路径查」按钮 ⇒ listAssets({path})；「按目录列」按钮 ⇒ listAssetsByFolder(folder)", async () => {
    const client = fakeClient({ listAssetsByFolder: vi.fn(async () => [ROW_MISSING_NO_CANDIDATE]) });
    await renderPanel(client);
    fireEvent.change(screen.getByTestId("asset-surface-path-filter"), {
      target: { value: "media/a.png" },
    });
    fireEvent.click(screen.getByTestId("asset-surface-load"));
    await waitFor(() =>
      expect(client.listAssets).toHaveBeenLastCalledWith({ path: "media/a.png" }),
    );

    fireEvent.change(screen.getByTestId("asset-surface-folder-filter"), {
      target: { value: "media" },
    });
    fireEvent.click(screen.getByTestId("asset-surface-load-folder"));
    await waitFor(() => expect(client.listAssetsByFolder).toHaveBeenCalledWith("media"));
    await waitFor(() =>
      expect(screen.getAllByTestId("asset-surface-row")[0]?.getAttribute("data-asset-id")).toBe("a3"),
    );
  });

  it("取数失败 ⇒ role=alert 一句（服务端原话），不静默", async () => {
    const client = fakeClient({
      listAssets: vi.fn(async () => {
        throw new Error("assets response has no assets array");
      }),
    });
    await renderPanel(client);
    const alert = await screen.findByTestId("asset-surface-list-status");
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("assets response has no assets array");
  });

  it("按标签找：筛选弹层给**文字名**（不是数字胶囊），点选后结果正确（多选 OR）", async () => {
    publishFilterRegistry();
    const taggedColor: AssetSurfaceRecord = { ...ROW_ACTIVE, id: "a1", tagIds: ["color:red"] };
    const taggedKeyword: AssetSurfaceRecord = {
      ...ROW_ACTIVE,
      id: "a2",
      path: "media/k.png",
      name: "k.png",
      tagIds: ["keyword:hero"],
    };
    const untagged: AssetSurfaceRecord = {
      ...ROW_ACTIVE,
      id: "a3",
      path: "media/n.png",
      name: "n.png",
      tagIds: [],
    };
    const client = fakeClient({
      listAssets: vi.fn(async () => [taggedColor, taggedKeyword, untagged]),
    });
    await renderPanel(client);

    // 入口是文字按钮「标签」（有筛选时带计数），不是一列只可数的色点。
    const trigger = screen.getByTestId("asset-surface-tag-filter-trigger");
    expect(trigger.textContent).toContain("标签");
    fireEvent.keyDown(trigger, { key: "Enter" });

    const items = await screen.findAllByTestId("asset-surface-tag-filter-item");
    const colorItem = items.find((item) => item.getAttribute("data-tag-id") === "color:red");
    const keywordItem = items.find((item) => item.getAttribute("data-tag-id") === "keyword:hero");
    expect(colorItem?.textContent).toContain("人物");
    expect(keywordItem?.textContent).toContain("英雄");

    fireEvent.click(colorItem as HTMLElement);
    await waitFor(() => expect(screen.getAllByTestId("asset-surface-row")).toHaveLength(1));
    const onlyRow = screen.getAllByTestId("asset-surface-row")[0] as HTMLElement;
    expect(onlyRow.getAttribute("data-asset-id")).toBe("a1");
    // 行尾那一格也显示文字名（P-164 的"找标"另一半）。
    expect(onlyRow.textContent).toContain("人物");
    expect(trigger.textContent).toContain("标签 · 1");
    expect(screen.getByTestId("asset-surface-tag-filter-count").textContent).toContain("1条");

    // 多选＝OR：再加关键词，两行都在。
    fireEvent.click(keywordItem as HTMLElement);
    await waitFor(() => expect(screen.getAllByTestId("asset-surface-row")).toHaveLength(2));
    const ids = screen
      .getAllByTestId("asset-surface-row")
      .map((row) => row.getAttribute("data-asset-id"));
    expect(ids.sort()).toEqual(["a1", "a2"]);
    expect(trigger.textContent).toContain("标签 · 2");
    expect(screen.getByTestId("asset-surface-tag-filter-count").textContent).toContain("2条");
  });
});

describe("AssetSurfacePanel：第二节 元数据", () => {
  it("选中一行 ⇒ 拉一次带 metadata 的单查；metadata 的键值上屏", async () => {
    const withMeta: AssetSurfaceRecord = {
      ...ROW_ACTIVE,
      metadata: { description: "一段描述", model: "h3" },
    };
    const client = fakeClient({ listAssets: vi.fn(async () => [withMeta]) });
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    await waitFor(() =>
      expect(client.listAssets).toHaveBeenLastCalledWith({ path: "media/a.png", includeMetadata: true }),
    );
    const rows = await screen.findAllByTestId("asset-surface-metadata-row");
    const text = rows.map((row) => row.textContent).join("|");
    expect(text).toContain("description");
    expect(text).toContain("一段描述");
    expect(text).toContain("model");
  });

  it("应用补丁：JSON 解析后走 PATCH；回体 metadata 回灌到上屏", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    fireEvent.change(screen.getByTestId("asset-surface-metadata-patch"), {
      target: { value: '{"description":"改了","obsolete":null}' },
    });
    fireEvent.click(screen.getByTestId("asset-surface-metadata-apply"));
    await waitFor(() =>
      expect(client.updateAssetMetadata).toHaveBeenCalledWith("a1", {
        description: "改了",
        obsolete: null,
      }),
    );
    const status = await screen.findByTestId("asset-surface-metadata-status");
    expect(status.textContent).toContain("改了");
  });

  it("坏 JSON ⇒ 就地报一句、不发请求（前端只拦这一格）", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    fireEvent.change(screen.getByTestId("asset-surface-metadata-patch"), {
      target: { value: "{不是 JSON" },
    });
    fireEvent.click(screen.getByTestId("asset-surface-metadata-apply"));
    const status = await screen.findByTestId("asset-surface-metadata-status");
    expect(status.getAttribute("role")).toBe("alert");
    expect(client.updateAssetMetadata).not.toHaveBeenCalled();
  });
});

describe("AssetSurfacePanel：第三节 资源标签（单条＋批量）", () => {
  it("点名册标签 ⇒ 单条 PATCH（toggle：没贴的贴上）", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    const chip = (await screen.findAllByTestId("asset-surface-tag-chip")).find(
      (node) => node.getAttribute("data-tag-id") === "color:red",
    );
    expect(chip).toBeTruthy();
    fireEvent.click(chip as HTMLElement);
    await waitFor(() => expect(client.updateAssetTags).toHaveBeenCalledWith("a1", ["color:red"]));
    const status = await screen.findByTestId("asset-surface-tags-status");
    expect(status.textContent).toContain("color:red");
  });

  it("单行 toggle（生产客户端有突变格）⇒ 走 mutations/batch，不再整份覆写", async () => {
    const client = fakeClient({
      mutateAssetTags: vi.fn(
        async (request: {
          assetIds: readonly string[];
          tagId: string;
          operation: AssetTagMutationOperation;
        }) => ({
          ok: true,
          updatedAssets: request.assetIds.map((id) => ({ id, tagIds: [request.tagId] })),
        }),
      ),
    });
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    const chip = (await screen.findAllByTestId("asset-surface-tag-chip")).find(
      (node) => node.getAttribute("data-tag-id") === "color:red",
    );
    fireEvent.click(chip as HTMLElement);
    await waitFor(() =>
      expect(client.mutateAssetTags).toHaveBeenCalledWith({
        assetIds: ["a1"],
        tagId: "color:red",
        operation: "assign",
      }),
    );
    expect(client.updateAssetTags).not.toHaveBeenCalled();
    const status = await screen.findByTestId("asset-surface-tags-status");
    expect(status.textContent).toContain("color:red");
  });

  it.each([
    {
      // 生产真实形状：突变路由的 `CanvasTagNotFoundError` → 404 `CANVAS_TAG_NOT_FOUND`。
      label: "标签不存在（域内码＋原话）",
      failure: new AssetSurfaceApiError(
        404,
        "Canvas tag not found: keyword:missing",
        "CANVAS_TAG_NOT_FOUND",
      ),
      expected: ASSET_TAGS_BATCH_TAG_MISSING,
    },
    {
      // 生产真实形状：资产行已被删 → 404 `ASSET_NOT_FOUND`，原话带内部 asset id。
      label: "资产不存在（域内码＋原话）",
      failure: new AssetSurfaceApiError(404, "Asset not found: a1", "ASSET_NOT_FOUND"),
      expected: ASSET_TAGS_MUTATION_ASSET_MISSING,
    },
    {
      // 旧替身/旧路由形状：只有原话、没有 code。
      label: "资产不存在（旧原话，无域内码）",
      failure: new Error("Asset not found: a1"),
      expected: ASSET_TAGS_MUTATION_ASSET_MISSING,
    },
  ])(
    "单行 toggle 失败：$label ⇒ 状态行恰好是对应的可读文案",
    async ({ failure, expected }) => {
      const status = await runSingleTagToggleFailure(failure);
      // 单行与批量共用同一格映射：这里按**全等**钉住，不是"包含某句"。
      expect(status.textContent).toBe(expected);
      // 内部 id / 服务端原话一格都不许漏上屏。
      expect(status.textContent).not.toContain("Canvas tag not found");
      expect(status.textContent).not.toContain("Asset not found");
      expect(status.textContent).not.toContain("keyword:missing");
    },
  );

  it.each([
    {
      label: "AssetSurfaceApiError(500, IO_ERROR)",
      failure: new AssetSurfaceApiError(500, "磁盘写入失败", "IO_ERROR"),
      expected: "磁盘写入失败",
    },
    {
      label: "普通 Error",
      failure: new Error("network down"),
      expected: "network down",
    },
  ])(
    "单行 toggle 失败（负对照）：$label ⇒ 原话上屏，不被误映射成两类可读文案",
    async ({ failure, expected }) => {
      const status = await runSingleTagToggleFailure(failure);
      expect(status.textContent).toBe(expected);
      expect(status.textContent).not.toBe(ASSET_TAGS_BATCH_TAG_MISSING);
      expect(status.textContent).not.toBe(ASSET_TAGS_MUTATION_ASSET_MISSING);
    },
  );

  it("已贴的那条再点 ⇒ 摘掉（toggle 语义）", async () => {
    const tagged: AssetSurfaceRecord = { ...ROW_ACTIVE, tagIds: ["color:red"] };
    const client = fakeClient({ listAssets: vi.fn(async () => [tagged]) });
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    const chip = (await screen.findAllByTestId("asset-surface-tag-chip")).find(
      (node) => node.getAttribute("data-tag-id") === "color:red",
    );
    expect(chip?.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(chip as HTMLElement);
    await waitFor(() => expect(client.updateAssetTags).toHaveBeenCalledWith("a1", []));
  });

  it("批量贴标：勾两行 + 从名册选一条 ⇒ 一条 mutations/batch（`{assetIds, tagId, operation}`），不再有原始 tagIds 输入框", async () => {
    publishFilterRegistry();
    const client = fakeClient({
      listAssets: vi.fn(async () => [ROW_ACTIVE, ROW_MISSING_NO_CANDIDATE]),
      // P-164：批量写路由＝`PATCH /api/assets/tags/mutations/batch`
      // （出网体白名单三键 `{assetIds, tagId, operation}`）。
      mutateAssetTags: vi.fn(
        async (request: {
          assetIds: readonly string[];
          tagId: string;
          operation: AssetTagMutationOperation;
        }) => ({
          ok: true,
          updatedAssets: request.assetIds.map((id) => ({ id, tagIds: [request.tagId] })),
        }),
      ),
    });
    await renderPanel(client);
    const checks = await screen.findAllByTestId("asset-surface-row-check");
    fireEvent.click(checks[0] as HTMLElement);
    fireEvent.click(checks[1] as HTMLElement);

    // ★ 旧界面那一格是**自由文本**（`color:red, keyword:hero`）——正是它会把
    //   `Unknown tag id` 400 打给用户。P-164 起这里只允许从名册选。
    expect(screen.queryByTestId("asset-surface-batch-tags")).toBeNull();
    const select = screen.getByTestId("asset-surface-batch-tag-select");
    // 选项带**可读名字**，不是只有内部 id（optgroup 的 label 不进 textContent，
    // 所以按选项名断言：色标签「人物」＋关键词「英雄」）。
    expect(select.textContent).toContain("人物");
    expect(select.textContent).toContain("英雄");

    fireEvent.change(select, { target: { value: "color:red" } });
    fireEvent.click(screen.getByTestId("asset-surface-batch-apply"));
    await waitFor(() =>
      expect(client.mutateAssetTags).toHaveBeenCalledWith({
        assetIds: ["a1", "a3"],
        tagId: "color:red",
        operation: "assign",
      }),
    );
    // 旧覆写路由一条都不许再发（它没有对后端落地）。
    expect(client.updateAssetTagsBatch).not.toHaveBeenCalled();
    const status = await screen.findByTestId("asset-surface-batch-status");
    expect(status.textContent).toContain("已写入：2");
  });

  it.each([
    {
      label: "生产真实形状（原话带内部 tag id ＋ 域内码）",
      failure: new AssetSurfaceApiError(
        404,
        "Canvas tag not found: keyword:missing",
        "CANVAS_TAG_NOT_FOUND",
      ),
    },
    {
      // 生产原话本身也命中旧字符串分支——单测它区分不出"按 code 判"还是"按原话判"。
      // 这一格只留域内码：服务端改文案（或换语言）后，映射也不许漏。
      label: "只有域内码可判（原话不落入已知模式）",
      failure: new AssetSurfaceApiError(404, "tag vanished", "CANVAS_TAG_NOT_FOUND"),
    },
  ])(
    "批量失败（生产形状）：$label ⇒ 状态行恰好是「标签已不存在」文案",
    async ({ failure }) => {
      // 生产真实形状：非 2xx 信封 `{code, message}` 被 `assetSurfaceApi` 折成
      // `AssetSurfaceApiError(status, message, code)`——message 带内部 tag id，
      // code 才是可判的域内码（突变路由的 `CanvasTagNotFoundError` → 404 这一格）。
      const status = await runBatchTagFailure(failure);
      // 不只是"没有内部原话"：必须是常量里那**一句**（`toBe` 全等，多一个字都算破）。
      expect(status.textContent).toBe(ASSET_TAGS_BATCH_TAG_MISSING);
      // 附加：服务端原话与内部 tag id 一格都不许漏上屏。
      expect(status.textContent).not.toContain("Canvas tag not found");
      expect(status.textContent).not.toContain("keyword:missing");
    },
  );

  it("批量失败（旧覆写路由形状）：`Unknown tag id` 不直出，同样收成可读中文", async () => {
    const status = await runBatchTagFailure(new Error("Unknown tag id: keyword:missing"));
    // 旧形状也按全等钉住——两种服务端原话都归到同一句可读文案，而不是各写各的。
    expect(status.textContent).toBe(ASSET_TAGS_BATCH_TAG_MISSING);
    expect(status.textContent).not.toContain("Unknown tag id");
  });

  it.each([
    {
      label: "AssetSurfaceApiError(500, IO_ERROR)",
      failure: new AssetSurfaceApiError(500, "磁盘写入失败", "IO_ERROR"),
      expected: "磁盘写入失败",
    },
    {
      label: "普通 Error",
      failure: new Error("network down"),
      expected: "network down",
    },
  ])(
    "批量失败（负对照）：$label ⇒ 原话上屏，不被误映射成「标签不存在」文案",
    async ({ failure, expected }) => {
      const status = await runBatchTagFailure(failure);
      expect(status.textContent).toBe(expected);
      expect(status.textContent).not.toBe(ASSET_TAGS_BATCH_TAG_MISSING);
    },
  );

  it.each([
    {
      // 生产真实形状：批量突变路由资产 404 → `ASSET_NOT_FOUND`，原话带内部 asset id。
      label: "资产不存在（域内码＋原话）",
      failure: new AssetSurfaceApiError(404, "Asset not found: a1", "ASSET_NOT_FOUND"),
    },
    {
      // 只有域内码：服务端改文案后也不许漏（原话分支此时帮不上忙）。
      label: "资产不存在（只有域内码可判）",
      failure: new AssetSurfaceApiError(404, "asset vanished", "ASSET_NOT_FOUND"),
    },
    {
      // 旧替身/旧路由形状：只有原话、没有 code。
      label: "资产不存在（旧原话，无域内码）",
      failure: new Error("Asset not found: a1"),
    },
  ])(
    "批量失败：$label ⇒ 状态行恰好是「资产已不存在」文案",
    async ({ failure }) => {
      const status = await runBatchTagFailure(failure);
      expect(status.textContent).toBe(ASSET_TAGS_MUTATION_ASSET_MISSING);
      expect(status.textContent).not.toContain("Asset not found");
      expect(status.textContent).not.toContain("asset vanished");
    },
  );

  it("一行都没勾 ⇒ 就地报一句、不发请求", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.click(screen.getByTestId("asset-surface-batch-apply"));
    const status = await screen.findByTestId("asset-surface-batch-status");
    expect(status.getAttribute("role")).toBe("alert");
    expect(client.updateAssetTagsBatch).not.toHaveBeenCalled();
  });
});

describe("AssetSurfacePanel：第四节 缺件三件", () => {
  it("挂着 candidate 的行 ⇒ 合并候选（埋点 `missing-merge` 借用）＋候选路径上屏", async () => {
    const client = fakeClient({ listAssets: vi.fn(async () => [ROW_MISSING_WITH_CANDIDATE]) });
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    const merge = await screen.findByTestId("asset-surface-missing-merge");
    expect(merge.getAttribute("data-action-ui-id")).toBe("missing-merge");
    expect(screen.getByTestId("asset-surface-missing-candidate").textContent).toContain(
      "media/c.png",
    );
    fireEvent.click(merge);
    await waitFor(() => expect(client.mergeCandidate).toHaveBeenCalledWith("a2", "c9"));
  });

  it("status=missing 且无候选 ⇒ 手动定位（输入 newPath）＋移除记录", async () => {
    const client = fakeClient({ listAssets: vi.fn(async () => [ROW_MISSING_NO_CANDIDATE]) });
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    expect(screen.queryByTestId("asset-surface-missing-merge")).toBeNull();
    fireEvent.change(await screen.findByTestId("asset-surface-missing-new-path"), {
      target: { value: "D:\\ws\\media\\c.png" },
    });
    fireEvent.click(screen.getByTestId("asset-surface-missing-locate"));
    await waitFor(() =>
      expect(client.locateMissing).toHaveBeenCalledWith("a3", "D:\\ws\\media\\c.png"),
    );
    fireEvent.click(screen.getByTestId("asset-surface-missing-remove"));
    await waitFor(() => expect(client.removeMissing).toHaveBeenCalledWith("a3"));
  });

  it("普通行 ⇒ 缺件区不出现", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    expect(screen.queryByTestId("asset-surface-missing")).toBeNull();
  });

  it("定位失败 ⇒ 「定位失败」＋服务端原话（k1 订正：这一支的失败语是 `missing.locateFailed`，不是按钮文案「手动定位」）", async () => {
    const client = fakeClient({
      listAssets: vi.fn(async () => [ROW_MISSING_NO_CANDIDATE]),
      locateMissing: vi.fn(async () => {
        throw new Error("Missing asset not found: a3");
      }),
    });
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    fireEvent.change(await screen.findByTestId("asset-surface-missing-new-path"), {
      target: { value: "nope.txt" },
    });
    fireEvent.click(screen.getByTestId("asset-surface-missing-locate"));
    await waitFor(() =>
      expect(screen.getByTestId("asset-surface-missing-status").getAttribute("role")).toBe("alert"),
    );
    const status = screen.getByTestId("asset-surface-missing-status");
    expect(status.textContent).toContain("定位失败");
    expect(status.textContent).toContain("Missing asset not found: a3");
    expect(status.textContent).not.toContain("手动定位");
  });

  it("失败 ⇒ 失败语（`missing.mergeFailed` 一族）＋服务端原话", async () => {
    const client = fakeClient({
      listAssets: vi.fn(async () => [ROW_MISSING_WITH_CANDIDATE]),
      mergeCandidate: vi.fn(async () => {
        throw new Error("Missing asset not found: a2");
      }),
    });
    await renderPanel(client);
    fireEvent.click(await screen.findByTestId("asset-surface-row"));
    fireEvent.click(await screen.findByTestId("asset-surface-missing-merge"));
    await waitFor(() =>
      expect(screen.getByTestId("asset-surface-missing-status").getAttribute("role")).toBe("alert"),
    );
    const status = screen.getByTestId("asset-surface-missing-status");
    expect(status.textContent).toContain("合并到候选失败");
    expect(status.textContent).toContain("Missing asset not found: a2");
  });
});

describe("AssetSurfacePanel：第五节 对账与新建文本资产", () => {
  it("跑一轮对账 ⇒ 结果 status 上屏（原样）", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.click(screen.getByTestId("asset-surface-reconcile"));
    await waitFor(() =>
      expect(screen.getByTestId("asset-surface-reconcile-result").textContent).toContain("completed"),
    );
    expect(client.triggerReconcile).toHaveBeenCalledTimes(1);
  });

  it("新建文本资产：内容 ⇒ POST，回体路径上屏", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.change(screen.getByTestId("asset-surface-text-content"), {
      target: { value: "# 标题\n正文" },
    });
    fireEvent.click(screen.getByTestId("asset-surface-text-create"));
    await waitFor(() => expect(client.createTextAsset).toHaveBeenCalledWith("# 标题\n正文"));
    const status = await screen.findByTestId("asset-surface-text-status");
    expect(status.textContent).toContain("第一行.md");
  });

  it("空内容 ⇒ 就地报一句、不发请求", async () => {
    const client = fakeClient();
    await renderPanel(client);
    fireEvent.click(screen.getByTestId("asset-surface-text-create"));
    const status = await screen.findByTestId("asset-surface-text-status");
    expect(status.getAttribute("role")).toBe("alert");
    expect(client.createTextAsset).not.toHaveBeenCalled();
  });
});

describe("AssetSurfacePanel：找标筛选的清除（B14）", () => {
  it("有筛选才出「清除筛选」；点它 ⇒ 行全回来、计数与「标签 · N」一起撤掉", async () => {
    publishFilterRegistry();
    const colorRow: AssetSurfaceRecord = { ...ROW_ACTIVE, id: "a1", tagIds: ["color:red"] };
    const keywordRow: AssetSurfaceRecord = {
      ...ROW_ACTIVE,
      id: "a2",
      path: "media/k.png",
      name: "k.png",
      tagIds: ["keyword:hero"],
    };
    const plainRow: AssetSurfaceRecord = {
      ...ROW_ACTIVE,
      id: "a3",
      path: "media/n.png",
      name: "n.png",
      tagIds: [],
    };
    const client = fakeClient({
      listAssets: vi.fn(async () => [colorRow, keywordRow, plainRow]),
    });
    await renderPanel(client);

    const trigger = screen.getByTestId("asset-surface-tag-filter-trigger");
    fireEvent.keyDown(trigger, { key: "Enter" });
    const items = await screen.findAllByTestId("asset-surface-tag-filter-item");
    // 无筛选时清除项不存在（它不是常驻项）。
    expect(screen.queryByTestId("asset-surface-tag-filter-clear")).toBeNull();

    const colorItem = items.find((item) => item.getAttribute("data-tag-id") === "color:red");
    fireEvent.click(colorItem as HTMLElement);
    await waitFor(() => expect(screen.getAllByTestId("asset-surface-row")).toHaveLength(1));
    expect(trigger.textContent).toContain("标签 · 1");
    expect(screen.getByTestId("asset-surface-tag-filter-count").textContent).toContain("1条");

    const clear = await screen.findByTestId("asset-surface-tag-filter-clear");
    expect(clear.textContent).toContain(TAG_STRINGS.clearFilter);
    fireEvent.click(clear);

    // 筛选清掉 ⇒ 三行全回来；触发器回到「标签」（无计数后缀），计数徽标消失。
    await waitFor(() => expect(screen.getAllByTestId("asset-surface-row")).toHaveLength(3));
    expect(trigger.textContent).toContain("标签");
    expect(trigger.textContent).not.toContain("·");
    expect(screen.queryByTestId("asset-surface-tag-filter-count")).toBeNull();
    expect(screen.queryByTestId("asset-surface-tag-filter-clear")).toBeNull();
  });
});

describe("AssetSurfacePanel：行尾标签格（B16）", () => {
  it("彩色＋关键词：色点胶囊带名字、关键词名并排、title 汇总全名", async () => {
    publishFilterRegistry();
    const tagged: AssetSurfaceRecord = {
      ...ROW_ACTIVE,
      tagIds: ["color:red", "keyword:hero"],
    };
    const client = fakeClient({ listAssets: vi.fn(async () => [tagged]) });
    await renderPanel(client);

    const cell = await screen.findByTestId("asset-surface-row-tags");
    expect(cell.textContent).toContain("人物");
    expect(cell.textContent).toContain("英雄");

    const colorChip = cell.querySelector(
      '[data-action-ui-id="asset-surface-row-color-tag"]',
    ) as HTMLElement | null;
    expect(colorChip).not.toBeNull();
    expect(colorChip?.textContent).toBe("人物");
    // 胶囊底色走预置色的展示 token（不是随手一个 hex）。
    expect(colorChip?.getAttribute("style")).toContain("canvas-node-tag-red-surface");
    // 宽表里只保证名字看得见：完整名单进 title。
    expect(cell.querySelector("[title]")?.getAttribute("title")).toBe("人物、英雄");
  });

  it("无标签行 ⇒「（无）」；只有关键词 ⇒ 不画彩色胶囊、关键词名可见", async () => {
    publishFilterRegistry();
    const plain: AssetSurfaceRecord = { ...ROW_ACTIVE, id: "a1", tagIds: [] };
    const keywordOnly: AssetSurfaceRecord = {
      ...ROW_ACTIVE,
      id: "a2",
      path: "media/k.png",
      name: "k.png",
      tagIds: ["keyword:hero"],
    };
    const client = fakeClient({ listAssets: vi.fn(async () => [plain, keywordOnly]) });
    await renderPanel(client);

    const cells = await screen.findAllByTestId("asset-surface-row-tags");
    expect(cells[0].textContent).toBe(ASSET_TAGS_NONE_LABEL);
    expect(
      cells[0].querySelector('[data-action-ui-id="asset-surface-row-color-tag"]'),
    ).toBeNull();

    expect(cells[1].textContent).toContain("英雄");
    expect(cells[1].textContent).not.toContain(ASSET_TAGS_NONE_LABEL);
    expect(
      cells[1].querySelector('[data-action-ui-id="asset-surface-row-color-tag"]'),
    ).toBeNull();
    expect(cells[1].querySelector("[title]")?.getAttribute("title")).toBe("英雄");
  });
});
