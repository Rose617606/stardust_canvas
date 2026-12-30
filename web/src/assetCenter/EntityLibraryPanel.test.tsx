// [假绿降级 2026-10-18] 本文件为单元/桩层测试，断言 mock 调用/存在性，不证明端到端。
// 端到端真环境覆盖见：e2e/controls/assets-entity-edit.spec.ts:798/900（e1 已复核）。
// 具体条目：W-020（点卡片开编辑对话框）→ assets-entity-edit.spec.ts:900（真改名→PATCH 体逐字→entities 落库）；
//           W-016（确认之后才发删除）→ assets-entity-edit.spec.ts:798（真 DELETE→entities 软删＋blob 废纸篓＋notice/重拉）。
/** `EntityLibraryPanel` 的单测 —— 期望值只来自实读坐标（压缩归档 `B:`）。
 *
 * 查询用 `data-action-ui-id`（埋点锚，**就是契约红线**）：这些锚在真 UI 上是行为面
 * 的一部分，用它当查询键比"按文字找"更抗文案改动，也比加一堆 aria-label 更贴行为面。
 *
 * 钉的七件事（每一件都是"改坏了会红"）：
 * ① 三态分得开：还没回来 / 库里是空的 / 有行；
 * ② 行上是 name ＋ 类型中文；
 * ③ 检索词进 `listEntities({q})`（type 与 q **都走查询串**，sort 不走）；
 * ④ 点卡片开编辑对话框（`onCardClick: openEdit`）；
 * ⑤ 新建：名称空 ⇒ 提交钮禁用；填了 ⇒ 调 `createEntity`（的 `canSubmit`）；
 * ⑥ 删除：确认之后才调 `deleteEntity`（的 `EntityDeleteConfirm`）；
 * ⑦ 选中后的批量导出＝**一次 `<a href>` 导航**（设计理由见实现注释），一条没选时批量条不在；
 * ⑧ 落画布的收梢提示把出路指到**画布底部「画布工具」→「重载画布」**（包10 枪4 撤了顶栏
 *    那颗「重新加载」、改名归位，2026-10-13 包11 收口：防旧方位词/旧名回流）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { AssetCenterClient, AssetEntitySummary } from "./assetCenterApi";
import { EntityLibraryPanel } from "./EntityLibraryPanel";
import { ASSET_CENTER_TEXT } from "./entityLibrary";

const ROWS: AssetEntitySummary[] = [
  {
    id: "e1",
    name: "船长",
    type: "character",
    description: "海上的",
    updatedAt: 1_700_000_000_000,
    useCount: 3,
  },
  {
    id: "e2",
    name: "风格甲",
    type: "style_pack",
    description: "赛博",
    updatedAt: 1_700_000_100_000,
    useCount: 0,
  },
];

function makeClient(overrides: Partial<AssetCenterClient> = {}): AssetCenterClient {
  return {
    listEntities: vi.fn(async () => ROWS),
    getEntity: vi.fn(async () => ({
      id: "e1",
      type: "character" as const,
      name: "船长",
      description: "海上的",
      schema: {},
      metadata: {},
      useCount: 3,
      createdAt: 0,
      updatedAt: 1_700_000_000_000,
      deletedAt: null,
      recycledAt: null,
    })),
    createEntity: vi.fn(async (input) => ({ id: "new", ...input }) as never),
    updateEntity: vi.fn(async () => ({ id: "e1" }) as never),
    deleteEntity: vi.fn(async () => ({ trashedBlobs: 0, trashFailed: 0, cleanedWorkspaces: 0 })),
    search: vi.fn(async () => []),
    libraryStatus: vi.fn(async () => ({ initialized: true })),
    listWorkspaceRefs: vi.fn(async () => []),
    createEntityFromPaths: vi.fn(async () => ({ id: "new" }) as never),
    importEntity: vi.fn(async () => ({ entity: { id: "x" } as never, warnings: [] })),
    exportEntityUrl: (entityId: string) => `/canvas-api/api/asset-center/entities/${entityId}/export`,
    exportEntitiesBatchUrl: (entityIds: readonly string[]) =>
      entityIds.length === 0
        ? null
        : `/canvas-api/api/asset-center/entities-export?ids=${entityIds.join(",")}`,
    resolveUrl: (path: string) => `/canvas-api${path}`,
    uploadBlob: vi.fn(async (file: File) => ({
      blobPath: `blobs/${file.name}`,
      byteSize: 3,
      kind: "image" as const,
      originalFilename: file.name,
    })),
    appendAttachmentFromWorkspace: vi.fn(async () => ({ id: "att-new" }) as never),
    getAttachment: vi.fn(async () => ({ id: "att-1" }) as never),
    attachmentBlobUrl: (id: string) => `/canvas-api/api/asset-center/attachments/${id}/blob?`,
    attachmentPlaybackUrl: (id: string) =>
      `/canvas-api/api/asset-center/attachments/${id}/playback?`,
    blobPreviewUrl: (blobPath: string) =>
      `/canvas-api/api/asset-center/blobs/preview?blobPath=${blobPath}`,
    blobPlaybackUrl: (blobPath: string) =>
      `/canvas-api/api/asset-center/blobs/playback?blobPath=${blobPath}`,
    lookupAttachment: vi.fn(async () => ({ found: false })),
    patchAttachmentPrompt: vi.fn(async () => ({ id: "att-1" }) as never),
    materializeEntity: vi.fn(async () => ({ workspacePath: "/ws/x", agentPayload: {} })),
    unmaterializeEntity: vi.fn(async () => undefined),
    dropEntityToCanvas: vi.fn(async () => ({ ok: true, groupId: "g1", nodeIds: ["n1"] })),
    createSuggestion: vi.fn(async () => ({ id: "s1" }) as never),
    listPendingSuggestions: vi.fn(async () => []),
    approveSuggestion: vi.fn(async () => ({ entity: { id: "e1" }, suggestion: { id: "s1" } }) as never),
    rejectSuggestion: vi.fn(async () => ({ id: "s1" }) as never),
    ...overrides,
  };
}

/** 按埋点锚取一个元素（锚是行为面的一部分，见文件头注）；取不到当场红。 */
function ui(id: string, root: HTMLElement = document.body): HTMLElement {
  const element = root.querySelector<HTMLElement>(`[data-action-ui-id="${id}"]`);
  if (element === null) throw new Error(`找不到锚 ${id}`);
  return element;
}

function uiIn(scope: Element, id: string): HTMLElement {
  const element = scope.querySelector<HTMLElement>(`[data-action-ui-id="${id}"]`);
  if (element === null) throw new Error(`找不到锚 ${id}`);
  return element;
}

/** 按实体 id 取那张卡（卡片上就挂着 `data-entity-id`）。 */
function entityCard(entityId: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-entity-id="${entityId}"]`);
  if (element === null) throw new Error(`找不到卡片 ${entityId}`);
  return element;
}

function renderPanel(client: AssetCenterClient) {
  return render(<EntityLibraryPanel client={client} />);
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("列表三态", () => {
  it("拉回来了就把两行画出来（名字 ＋ 类型中文）", async () => {
    renderPanel(makeClient());
    expect(screen.getByText("主体加载中…")).toBeTruthy();
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    expect(entityCard("e1").textContent).toContain("角色");
    expect(entityCard("e2").textContent).toContain("风格包");
  });

  it("库里一条都没有时是「暂无主体」那一屏", async () => {
    renderPanel(makeClient({ listEntities: vi.fn(async () => []) }));
    await waitFor(() => expect(screen.getByText("还没有主体")).toBeTruthy());
    expect(
      screen.getByText("添加一个主体，或把画布文件保存为主体，方便以后复用。"),
    ).toBeTruthy();
  });

  it("拉失败时是「加载主体库失败」那一行，不静默", async () => {
    renderPanel(
      makeClient({
        listEntities: vi.fn(async () => {
          throw new Error("boom");
        }),
      }),
    );
    await waitFor(() => expect(screen.getByText("主体素材库加载失败")).toBeTruthy());
  });
});

describe("检索", () => {
  it("敲进搜索框的词会进查询串（type 与 q 都走查询串，sort 不走）", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.change(ui("asset-center-search"), { target: { value: "海" } });
    await waitFor(() =>
      expect(client.listEntities).toHaveBeenCalledWith({ type: undefined, q: "海" }),
    );
  });
});

describe("点卡片开编辑对话框", () => {
  it("点卡片 → 编辑对话框里就是那一条的名字", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(ui("asset-center-entity-card"));
    // A5 起编辑对话框读的是**画布投影**（`?fields=canvas`）——它比裸详情多一张附件表。
    await waitFor(() => expect(client.getEntity).toHaveBeenCalledWith("e1", { canvas: true }));
    await waitFor(() =>
      expect((ui("asset-center-entity-edit-name") as HTMLInputElement).value).toBe("船长"),
    );
  });
});

describe("新建主体", () => {
  it("名称空着时提交钮禁用；填了名字就调 createEntity", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(ui("asset-center-add-entity"));
    const submit = uiIn(document.body, "asset-center-add-entity-submit") as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(ui("asset-center-add-entity-name"), { target: { value: "灯塔" } });
    await waitFor(() => expect(submit.disabled).toBe(false));
    fireEvent.click(submit);
    await waitFor(() =>
      expect(client.createEntity).toHaveBeenCalledWith({
        type: "character",
        name: "灯塔",
        description: "",
      }),
    );
  });
});

describe("删除", () => {
  it("确认之后才发删除", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(ui("asset-center-entity-card"));
    // A5 起编辑对话框读的是**画布投影**（`?fields=canvas`）——它比裸详情多一张附件表。
    await waitFor(() => expect(client.getEntity).toHaveBeenCalledWith("e1", { canvas: true }));
    fireEvent.click(ui("asset-center-entity-edit-delete"));
    await waitFor(() => expect(screen.getByText("确定永久删除主体？")).toBeTruthy());
    expect(client.deleteEntity).not.toHaveBeenCalled();
    fireEvent.click(ui("asset-center-entity-delete-confirm"));
    await waitFor(() => expect(client.deleteEntity).toHaveBeenCalledWith("e1"));
  });
});

describe("放进画布", () => {
  it("落完的提示把出路指回画布底部「画布工具」→「重载画布」（旧的顶栏那颗已撤，防回流）", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(uiIn(entityCard("e1"), "asset-center-entity-card-drop"));
    await waitFor(() => expect(client.dropEntityToCanvas).toHaveBeenCalledWith("e1"));
    const notice = ui("asset-center-notice");
    expect(notice.textContent).toContain("已经放进画布");
    expect(notice.textContent).toContain("画布工具");
    expect(notice.textContent).toContain("重载画布");
    // 牙：旧方位词与旧名一个都不许回来（它们指向已撤的顶栏那颗钮）。
    expect(notice.textContent).not.toContain("顶栏");
    expect(notice.textContent).not.toContain("重新加载");
  });
});

describe("排序钮的可访问名（axe `label-content-name-mismatch`，serious）", () => {
  it("可访问名里带着**可见的那一档**（语音控制说「最近更新」才点得动它）", async () => {
    // 2026-10-17 a11y 首扫点名的那一条：可见文本是当前档（「最近更新」），而
    // `aria-label` 只有「排序方式」——两者对不上，axe 判 serious。
    // 判据（简报 §一③）：**可见文本要进可访问名**。这里按 testing-library 的
    // 可访问名计算（`getByRole` 的 name 走 dom-accessibility-api），不是自己拼串比对。
    // 牙：`aria-label` 改回只有 `ASSET_CENTER_TEXT.sortLabel` ⇒ 这条当场红。
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const trigger = ui("asset-center-sort");
    const visible = trigger.textContent ?? "";
    expect(visible.length).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: (name: string) => name.includes(visible) }),
    ).toBe(trigger);
  });
});

describe("批量删除（危险操作确认）", () => {
  it("点「删除 N 项」只弹确认框，不发任何删除请求", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(uiIn(entityCard("e1"), "asset-center-entity-card.select"));
    fireEvent.click(uiIn(entityCard("e2"), "asset-center-entity-card.select"));
    await waitFor(() => expect(screen.getByText("已选择 2 项")).toBeTruthy());

    fireEvent.click(ui("asset-center-batch-delete"));

    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    expect(screen.getByRole("dialog").textContent).toContain("2");
    expect(screen.getByRole("dialog").textContent).toContain("删了就不能恢复");
    expect(client.deleteEntity).not.toHaveBeenCalled();
  });

  it("确认后逐条删所选，参数与原来一致（选中次序、一次一条）", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(uiIn(entityCard("e1"), "asset-center-entity-card.select"));
    fireEvent.click(uiIn(entityCard("e2"), "asset-center-entity-card.select"));
    await waitFor(() => expect(screen.getByText("已选择 2 项")).toBeTruthy());

    fireEvent.click(ui("asset-center-batch-delete"));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    fireEvent.click(ui("asset-center-batch-delete-confirm"));

    await waitFor(() => expect(client.deleteEntity).toHaveBeenCalledTimes(2));
    expect((client.deleteEntity as unknown as { mock: { calls: [string][] } }).mock.calls).toEqual([
      ["e1"],
      ["e2"],
    ]);
  });

  it("取消后不发删除请求，确认框收起", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(uiIn(entityCard("e1"), "asset-center-entity-card.select"));
    await waitFor(() => expect(screen.getByText("已选择 1 项")).toBeTruthy());

    fireEvent.click(ui("asset-center-batch-delete"));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    fireEvent.click(ui("asset-center-batch-delete-cancel"));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(client.deleteEntity).not.toHaveBeenCalled();
  });
});

// ── P-192 · 视频卡出帧（2026-10-23，ff9c2480）────────────────────────────────
//
// 契约（控制者给，源头是后端真行为）：
// - 卡片的 `<img>` 只吃后端摘要里的 `thumbnailUrl`（＝附件 blob 口）＋ `w`；
//   `path` 由服务端按 attachment id 解析、`dir` 由路由解析（workspace_dir），
//   前端**不直调** `/api/local-video-thumbnail?path=&dir=`。
// - 分支：有 cover ⇒ 封面口；无 cover 有 thumbnailUrl ⇒ 附件 blob？w（视频由后端
//   ffmpeg 抽帧回 JPEG）；两者皆无 ⇒ 通用 Library 图标。
// - `w` ＝ `240 × min(DPR, 2)` 向上取桶（jsdom DPR=1 ⇒ 物理宽 240 ⇒ 桶 256）。
// - 抽帧/加载失败 ⇒ `PreviewImage` 卸载 `<img>`，回图标兜底，**不留破图**。

const VIDEO_ENTITY_ID = "e-video";
const COVER_ENTITY_ID = "e-cover";
const BARE_ENTITY_ID = "e-audio";
/** 后端摘要里的附件 blob 口（视频也走它——服务端 `?w=` 时 ffmpeg 抽帧）。 */
const ATTACHMENT_THUMBNAIL_URL = "/api/asset-center/attachments/att-video/blob";
/** 后端给的封面口（前端只拼基址）。 */
const ENTITY_COVER_URL = "/api/asset-center/entities/e-cover/cover?v=7";

/** 三种媒体来源各一条：视频无封面 / 有封面 / 两者皆无（音频）。 */
function mediaFixtures(): AssetEntitySummary[] {
  return [
    {
      id: VIDEO_ENTITY_ID,
      name: "视频主体",
      type: "character",
      description: "无封面视频",
      updatedAt: 3,
      useCount: 0,
      // 牙：老闸＝`primaryAttachmentKind === "video"` 时弃用 thumbnailUrl ⇒ 只剩图标。
      primaryAttachmentKind: "video",
      thumbnailUrl: ATTACHMENT_THUMBNAIL_URL,
    },
    {
      id: COVER_ENTITY_ID,
      name: "有封面主体",
      type: "style_pack",
      description: "封面优先",
      updatedAt: 2,
      useCount: 0,
      coverUrl: ENTITY_COVER_URL,
      thumbnailUrl: ATTACHMENT_THUMBNAIL_URL,
    },
    {
      id: BARE_ENTITY_ID,
      name: "音频主体",
      type: "scene",
      description: "封面与缩略图都没有",
      updatedAt: 1,
      useCount: 0,
      primaryAttachmentKind: "audio",
    },
  ];
}

function renderMediaPanel(): AssetCenterClient {
  const client = makeClient({ listEntities: vi.fn(async () => mediaFixtures()) });
  renderPanel(client);
  return client;
}

describe("P-192 · 视频卡走附件 blob?w=（服务端抽帧），不直调 local-video-thumbnail", () => {
  it("无 cover 的视频实体出 <img>：src＝thumbnailUrl ＋ w 桶（240×DPR1 ⇒ 256）", async () => {
    renderMediaPanel();
    await waitFor(() => expect(entityCard(VIDEO_ENTITY_ID)).toBeTruthy());

    const image = entityCard(VIDEO_ENTITY_ID).querySelector("img");
    expect(image).not.toBeNull();
    const src = image?.getAttribute("src") ?? "";

    // 契约：只给 attachmentId（藏在后端 thumbnailUrl）＋ w；不出现 path/dir 参数。
    expect(src).toBe(`/canvas-api${ATTACHMENT_THUMBNAIL_URL}?w=256`);
    expect(src).toContain(ATTACHMENT_THUMBNAIL_URL);
    expect(src).toContain("w=256");
    expect(src).not.toContain("path=");
    // 牙：老写法直调 `/api/local-video-thumbnail?path=&dir=`——绝不能回来。
    expect(src).not.toContain("local-video-thumbnail");
  });

  it("有 cover 走封面口：src 是 coverUrl（thumbnailUrl 只在没有封面时才上）", async () => {
    renderMediaPanel();
    await waitFor(() => expect(entityCard(COVER_ENTITY_ID)).toBeTruthy());

    const src = entityCard(COVER_ENTITY_ID).querySelector("img")?.getAttribute("src") ?? "";
    expect(src).toBe(`/canvas-api${ENTITY_COVER_URL}&w=256`);
    expect(src).not.toContain("attachments");
    expect(src).not.toContain("local-video-thumbnail");
  });

  it("两者皆无（如音频）⇒ 通用 Library 图标兜底：不出 <img>，出图标", async () => {
    renderMediaPanel();
    await waitFor(() => expect(entityCard(BARE_ENTITY_ID)).toBeTruthy());

    const card = entityCard(BARE_ENTITY_ID);
    expect(card.querySelector("img")).toBeNull();
    // `PreviewFallback` 没有 testid；图标是本卡里唯一的 `<svg>`（结构判据）。
    expect(card.querySelector("svg")).not.toBeNull();
  });

  it("抽帧/加载失败 ⇒ onError 卸载 <img>，回图标兜底（不留破图）", async () => {
    renderMediaPanel();
    await waitFor(() => expect(entityCard(VIDEO_ENTITY_ID).querySelector("img")).not.toBeNull());

    const image = entityCard(VIDEO_ENTITY_ID).querySelector("img") as HTMLImageElement;
    fireEvent.error(image);

    await waitFor(() => expect(entityCard(VIDEO_ENTITY_ID).querySelector("img")).toBeNull());
    expect(entityCard(VIDEO_ENTITY_ID).querySelector("svg")).not.toBeNull();
  });
});

// ── P-193 · 卡片 a11y 三类（2026-10-23，WAI-ARIA APG）───────────────────────
//
// 三条都是 axe 真栈扫出来的 serious（修前 3 类 × 3 节点）：
// ① `aria-toggle-field-name`：`role="checkbox"` 是 widget 角色，必须有可访问名；
// ② `label-content-name-mismatch`：可访问名必须包含可见文本（WCAG 2.5.3）；
// ③ `nested-interactive`：`role="button"` 里不许再嵌可聚焦件。
//
// ★ ③ 是**结构判据**：jsdom 不做 axe 的 nested-interactive 计算，这里只断言
//   "卡根不是按钮 ＋ 卡内交互件互不嵌套 ＋ 主操作按钮在场"；终判走真栈 axe
//   （ff9c2480 回执：assets axe violations 0）。

/** widget/可聚焦件的结构选择器（含 tabIndex 与两个交互 role）。 */
const INTERACTIVE_SELECTOR =
  'button, input, a[href], [tabindex], [role="button"], [role="checkbox"]';

/** 取一张卡里所有交互件；空集会让"互不嵌套"假通过，所以调用方必须先证非空。 */
function interactiveInside(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(INTERACTIVE_SELECTOR));
}

describe("P-193 · 素材库卡片 a11y 三类", () => {
  it("① SelectBox：可访问名非空且带实体名（两张卡分得清）", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    // 名字＝`选择「<实体名>」`（修前只有勾形、没有名字 ⇒ 修前这里抛"找不到"）。
    expect(screen.getByRole("checkbox", { name: "勾选「船长」" })).toBe(
      uiIn(entityCard("e1"), "asset-center-entity-card.select"),
    );
    expect(screen.getByRole("checkbox", { name: "勾选「风格甲」" })).toBe(
      uiIn(entityCard("e2"), "asset-center-entity-card.select"),
    );
    // 逐条证"非空"（不靠上面两条的字符串碰巧对上）。
    for (const checkbox of screen.getAllByRole("checkbox")) {
      expect((checkbox.getAttribute("aria-label") ?? "").trim().length).toBeGreaterThan(0);
    }
  });

  it("② DropButton：aria-label 包含可见文本「放进画布」（label-content-name-mismatch）", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const drop = uiIn(entityCard("e1"), "asset-center-entity-card-drop");
    const visible = (drop.textContent ?? "").trim();
    expect(visible).toBe("放进画布");
    // 判据＝可见文本必须进可访问名（语音控制说"点 放进画布"才点得动）。
    // 修前 aria-label="把主体落到画布"不含连续的"落画布" ⇒ 这两条当场红。
    expect(drop.getAttribute("aria-label")).toContain(visible);
    expect(drop).toHaveAccessibleName(/放进画布/);
  });

  it("②b UX-09 操作主次：「放进画布」主操作（墨黑实底），「导出」降为弱操作（无边框弱色）", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const drop = uiIn(entityCard("e1"), "asset-center-entity-card-drop");
    const exportButton = uiIn(entityCard("e1"), "asset-center-entity-card-export");
    // H26：按**完整类名**比，不用子串——`hover:bg-ink-block/90` 不该冒充基础类。
    const dropClasses = new Set(drop.className.split(/\s+/));
    const exportClasses = new Set(exportButton.className.split(/\s+/));
    // 主操作＝墨黑块反白（§2.6 分段/主操作档），与导出明显分层。
    expect(dropClasses.has("bg-ink-block")).toBe(true);
    expect(dropClasses.has("text-ink-block-foreground")).toBe(true);
    // 导出＝弱操作：base 类里不许有边框/底色（排他，不只是“没有 bg-ink-block”）。
    expect(exportClasses.has("bg-ink-block")).toBe(false);
    expect(exportClasses.has("bg-background")).toBe(false);
    expect(exportClasses.has("border")).toBe(false);
    expect(exportClasses.has("text-muted-foreground")).toBe(true);
  });

  it("③ 卡片：卡根不是按钮，主操作覆盖层与次操作平级、互不嵌套（结构判据）", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const card = entityCard("e1");
    // 修前：`<div role="button" tabIndex={0}>` 包着选择框/落画布/导出 ⇒ 两条都红。
    expect(card.getAttribute("role")).not.toBe("button");
    expect(card.hasAttribute("tabindex")).toBe(false);

    // 主操作没丢：覆盖层按钮在，且名字带实体名。
    expect(screen.getByRole("button", { name: "打开主体「船长」进行编辑" })).toBeInTheDocument();

    const interactive = interactiveInside(card);
    // 先证非空：覆盖层主操作 ＋ 选择框 ＋ 落画布 ＋ 导出（4 件）。
    expect(interactive.length).toBeGreaterThanOrEqual(4);
    for (const element of interactive) {
      // 任何交互件里都不许再嵌交互件（nested-interactive 的结构面）。
      expect(element.querySelector(INTERACTIVE_SELECTOR)).toBeNull();
    }
  });

  it("③b 列表行同结构（同一批 nested-interactive 的另一种形态）", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    fireEvent.click(ui("asset-center-toolbar-view-list"));
    await waitFor(() =>
      expect(
        document.querySelector(
          '[data-action-ui-id="asset-center-entity-list-row"][data-entity-id="e1"]',
        ),
      ).not.toBeNull(),
    );

    const row = document.querySelector<HTMLElement>(
      '[data-action-ui-id="asset-center-entity-list-row"][data-entity-id="e1"]',
    ) as HTMLElement;
    expect(row.getAttribute("role")).not.toBe("button");
    expect(row.hasAttribute("tabindex")).toBe(false);

    const interactive = interactiveInside(row);
    expect(interactive.length).toBeGreaterThanOrEqual(4);
    for (const element of interactive) {
      expect(element.querySelector(INTERACTIVE_SELECTOR)).toBeNull();
    }
  });
});

describe("批量导出", () => {
  it("选中两项 → 导出钮合成一次 <a href>（逗号串 ids，次序＝选中次序）", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(uiIn(entityCard("e1"), "asset-center-entity-card.select"));
    fireEvent.click(uiIn(entityCard("e2"), "asset-center-entity-card.select"));
    await waitFor(() => expect(screen.getByText("已选择 2 项")).toBeTruthy());
    const hrefs: string[] = [];
    const spy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        hrefs.push(this.getAttribute("href") ?? "");
      });
    fireEvent.click(ui("asset-center-batch-export"));
    spy.mockRestore();
    expect(hrefs).toEqual(["/canvas-api/api/asset-center/entities-export?ids=e1,e2"]);
  });

  it("一条都没选时批量条根本不在", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    expect(document.querySelector('[data-action-ui-id="asset-center-batch-action-bar"]')).toBeNull();
  });

  it("★ 批量条排在列表容器**之后**（页底），不在工具栏底下", async () => {
    // 出处：Ant `research-list.zh-CN.md`「设计建议 › 批量操作」——"页级的批量操作影响
    // 整个页面，可布置于页底。"（方案 §8.2 第一行与 §八 硬规矩 ① 都引了这一条。）
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());
    fireEvent.click(uiIn(entityCard("e1"), "asset-center-entity-card.select"));
    await waitFor(() => expect(screen.getByText("已选择 1 项")).toBeTruthy());

    const grid = ui("asset-center-grid");
    const bar = ui("asset-center-batch-action-bar");
    // 位序判据：`grid.compareDocumentPosition(bar)` 的 FOLLOWING 位被置起 ＝ bar 在 grid 之后。
    // 搬回工具栏底下 ⇒ 这一位没了 ⇒ 红。
    expect(
      grid.compareDocumentPosition(bar) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});

// ── P-339 · 交互态（hover / active，2026-11-06）──────────────────────────────
//
// 巡检脚本 `audit-interaction-states.mjs` 的判据：
//   `hoverDiff = styleDiffers(baseline, hover)`、`activeDiff = styleDiffers(hover, active)`。
// 这里按**完整 class token** 钉住两档都存在且彼此不同（H26 口径：子串会互相冒充，
// 例如 `hover:bg-ink-block/90` 不属于静态类 `bg-ink-block`）。
// 红证：修前排序钮只有静态 `bg-secondary`；视图钮选中态 `hover:bg-ink-block` 与静态同值、
// 且没有 active ⇒ 下面几条当场红。

/** 元素上的完整 class token 集合（按空白切，空串剔掉）。 */
function classTokenSet(element: HTMLElement): Set<string> {
  return new Set(
    (element.getAttribute("class") ?? "").split(/\s+/).filter((token) => token !== ""),
  );
}

/** 取某伪态下 `bg-*` 的取值（`hover:bg-secondary/80` → `bg-secondary/80`）；没有 ⇒ null。 */
function pseudoBackgroundValue(tokens: Set<string>, state: "hover" | "active"): string | null {
  const prefix = `${state}:bg-`;
  const matched = [...tokens].filter((token) => token.startsWith(prefix));
  return matched.length > 0 ? matched[matched.length - 1] : null;
}

describe("P-339 · 交互态（hover / active）", () => {
  it("排序触发器：hover 与静态不同、active 与 hover 不同", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const tokens = classTokenSet(ui("asset-center-sort"));
    // 先证静态底在场（红的理由只许是「缺两档」，不许是「控件换了形」）。
    expect(tokens.has("bg-secondary")).toBe(true);
    const hoverBackground = pseudoBackgroundValue(tokens, "hover");
    const activeBackground = pseudoBackgroundValue(tokens, "active");
    expect(hoverBackground).not.toBeNull();
    expect(activeBackground).not.toBeNull();
    expect(hoverBackground).not.toBe("bg-secondary");
    expect(activeBackground).not.toBe(hoverBackground);
  });

  it("视图切换钮（选中态）：hover /90、active /80 ＋ 按下缩放；grid 与 list 两枚同形", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const grid = ui("asset-center-toolbar-view-grid");
    expect(grid.getAttribute("aria-pressed")).toBe("true"); // 默认视图＝grid
    const gridTokens = classTokenSet(grid);
    expect(gridTokens.has("bg-ink-block")).toBe(true); // 选中仍是黑块反白
    expect(gridTokens.has("hover:bg-ink-block/90")).toBe(true);
    expect(gridTokens.has("active:bg-ink-block/80")).toBe(true);
    expect(gridTokens.has("active:scale-[0.98]")).toBe(true);
    // 旧守卫（与静态同值）不许回流——它正是巡检判「缺 hover」的那一条。
    expect(gridTokens.has("hover:bg-ink-block")).toBe(false);

    fireEvent.click(ui("asset-center-toolbar-view-list"));
    const list = ui("asset-center-toolbar-view-list");
    expect(list.getAttribute("aria-pressed")).toBe("true");
    const listTokens = classTokenSet(list);
    expect(listTokens.has("bg-ink-block")).toBe(true);
    expect(listTokens.has("hover:bg-ink-block/90")).toBe(true);
    expect(listTokens.has("active:bg-ink-block/80")).toBe(true);
    expect(listTokens.has("active:scale-[0.98]")).toBe(true);
    expect(listTokens.has("hover:bg-ink-block")).toBe(false);
  });

  /* ── 族 3：卡片动作钮（落画布 / 导出）────────────────────────────────────
   * 巡检判据：`activeDiff = styleDiffers(hover, active)`。修前落画布只有
   * `hover:bg-ink-block/90`、导出只有 `hover:bg-secondary`，两枚都没有 active
   * ⇒ 下面这条当场红。两张视图（网格/列表）共用同一对组件
   * （`DropButton` / `ExportButton`），故网格视图一处断言即覆盖两处渲染。 */
  it("卡片动作钮：落画布与导出各有 hover/active 两档底色，且 active 与 hover 不同", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const dropTokens = classTokenSet(
      uiIn(entityCard("e1"), "asset-center-entity-card-drop"),
    );
    // 主操作口径不动：静态仍是墨黑实底。
    expect(dropTokens.has("bg-ink-block")).toBe(true);
    expect(dropTokens.has("hover:bg-ink-block/90")).toBe(true);
    expect(dropTokens.has("active:bg-ink-block/80")).toBe(true);
    expect(pseudoBackgroundValue(dropTokens, "active")).not.toBe(
      pseudoBackgroundValue(dropTokens, "hover"),
    );

    const exportTokens = classTokenSet(
      uiIn(entityCard("e1"), "asset-center-entity-card-export"),
    );
    // 弱操作口径不动：静态仍是透明底。
    expect(exportTokens.has("bg-transparent")).toBe(true);
    expect(exportTokens.has("hover:bg-secondary")).toBe(true);
    expect(exportTokens.has("active:bg-secondary/60")).toBe(true);
    expect(pseudoBackgroundValue(exportTokens, "active")).not.toBe(
      pseudoBackgroundValue(exportTokens, "hover"),
    );
  });

  /* ── 族 2：可点卡片（整卡开编辑）──────────────────────────────────────────
   * 巡检控件＝覆盖层 `asset-center-entity-card-open`。修前它只有
   * `bg-transparent`，hover/active 两档都空 ⇒ 下面第一条当场红；卡根
   * （`<div data-entity-id>`，用户看得见的那一层）修前也没有任何 hover/active。
   * ★ 覆盖层是 `-z-10`（垫在内容后，a11y/点击分发所需，不动）：它自己的
   *   底色在真机上多半被卡面盖住，**可见反馈归卡根**；覆盖层的两档底色只为
   *   让巡检读到 computed 差（判据写明只读控件）。 */
  it("整卡卡片：覆盖层有 hover/active 底色差，卡根另有可见的 hover/active", async () => {
    renderPanel(makeClient());
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    const card = entityCard("e1");
    const rootTokens = classTokenSet(card);
    expect(rootTokens.has("hover:border-foreground/20")).toBe(true);
    expect(rootTokens.has("active:border-ink-block/40")).toBe(true);
    expect(rootTokens.has("active:bg-secondary/20")).toBe(true);

    const overlayTokens = classTokenSet(
      uiIn(card, "asset-center-entity-card-open"),
    );
    expect(overlayTokens.has("bg-transparent")).toBe(true);
    const hoverBackground = pseudoBackgroundValue(overlayTokens, "hover");
    const activeBackground = pseudoBackgroundValue(overlayTokens, "active");
    expect(hoverBackground).not.toBeNull();
    expect(activeBackground).not.toBeNull();
    expect(activeBackground).not.toBe(hoverBackground);
  });
});

describe("页级受控类型筛选（2026-10-30：资产页顶部 chips 驱动）", () => {
  it("showTypeFilterRow=false ⇒ 面板自带的筛选条不画；搜索/排序/视图仍在", async () => {
    render(<EntityLibraryPanel client={makeClient()} showTypeFilterRow={false} />);
    await waitFor(() => expect(entityCard("e1")).toBeTruthy());

    expect(
      screen.queryByRole("group", { name: ASSET_CENTER_TEXT.typeFilterLabel }),
    ).toBeNull();
    expect(
      screen.getByRole("textbox", { name: ASSET_CENTER_TEXT.searchPlaceholder }),
    ).toBeInTheDocument();
    expect(ui("asset-center-sort")).toBeTruthy();
    expect(ui("asset-center-toolbar-view-grid")).toBeTruthy();
  });

  it("受控 typeFilter ⇒ 列表查询用外部值；点内部 chip 只回调、不自己改值（受控）", async () => {
    const onTypeFilterChange = vi.fn();
    const client = makeClient();
    render(
      <EntityLibraryPanel
        client={client}
        typeFilter="scene"
        onTypeFilterChange={onTypeFilterChange}
      />,
    );
    await waitFor(() =>
      expect(client.listEntities).toHaveBeenCalledWith(
        expect.objectContaining({ type: "scene" }),
      ),
    );

    fireEvent.click(ui("asset-center-filter-character"));
    expect(onTypeFilterChange).toHaveBeenCalledWith("character");
    // 受控：外部没换值之前，面板不许自己切走。
    expect(client.listEntities).toHaveBeenLastCalledWith(
      expect.objectContaining({ type: "scene" }),
    );
  });
});
