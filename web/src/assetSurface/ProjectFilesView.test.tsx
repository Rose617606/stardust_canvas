/** 项目文件视图（账本列表）—— 2026-10-30 用户令：
 *
 * 「文件账本 也不用单列 放到项目文件中就好」「项目文件这个子页面里面优先采用列表 表单式
 * 详细信息 的这样一眼看的信息多」。
 *
 * ## 钉的事
 *
 * ① 主体是**一张表**（原生 table 语义）：文件名/路径/类型/大小/时间/标签/操作，
 *    长名 truncate ＋ title；行高 36px，一屏能看 8–10 行（真机截图另证）；
 * ② 「只看项目资产」是**工具条上的一枚筛选 chip**：同一张表、同一行结构，切换数据源
 *    （两份数据无共同主键，见 `ProjectFilesView.tsx` 头注）；默认＝账本全量；
 * ③ 空态/加载/失败都照实说；失败行给重试；
 * ④ 行内动作：打开（详情弹层，标签/值排布照 antd Descriptions）/ 关系（有资产 id 时）/
 *    复制（复制路径，失败不静默）；
 * ⑤ 账本维护（AssetSurfacePanel）与锚定项目资产（ProjectAssetsPanel）收进工具条次级弹层，
 *    不占视图、不叠放；
 * ⑥ 列表区自己滚（overflow-auto），页面不整体横滚。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState, type ReactElement } from "react";

import type { AssetSurfaceClientLike, AssetSurfaceRecord } from "./assetSurfaceApi";
import { ASSET_LIST_EMPTY_TEXT } from "./assetSurfaceConstants";
import { PROJECT_ASSETS_EMPTY } from "../projectAssets/projectAssetsConstants";
import type { ProjectAssetsClient, ProjectAssetMentionItem } from "../projectAssets/projectAssetsApi";
import type { CanvasTagsClientLike } from "../tags/canvasTagsClient";
import type { CanvasTagRegistry } from "../tags/tagRegistry";
import {
  MEDIA_FILE_OPEN_NEW_TAB_LABEL,
  MEDIA_FILE_VIEWER_TESTIDS,
} from "../preview/MediaFileDialog";
import { ProjectFilesView } from "./ProjectFilesView";
import {
  PROJECT_FILES_ANCHOR_LABEL,
  PROJECT_FILES_COLUMN_LABELS,
  PROJECT_FILES_COPY_FAILED_LABEL,
  PROJECT_FILES_COPIED_LABEL,
  PROJECT_FILES_COPY_LABEL,
  PROJECT_FILES_DETAIL_TITLE,
  PROJECT_FILES_LOADING_TEXT,
  PROJECT_FILES_LOAD_FAILED_TITLE,
  PROJECT_FILES_MAINTENANCE_LABEL,
  PROJECT_FILES_ONLY_PROJECT_ASSETS_LABEL,
  PROJECT_FILES_OPEN_LABEL,
  PROJECT_FILES_PLACEHOLDER,
  PROJECT_FILES_RELATIONS_LABEL,
  PROJECT_FILES_SEARCH_LABEL,
  PROJECT_FILES_SORT_LABEL,
  PROJECT_FILES_TABLE_ARIA_LABEL,
  PROJECT_FILES_TYPE_FILTER_LABEL,
} from "./projectFilesConstants";

vi.mock("./AssetSurfacePanel", () => ({
  AssetSurfacePanel: () => <div data-testid="maintenance-panel" />,
}));
vi.mock("../projectAssets/ProjectAssetsPanel", () => ({
  ProjectAssetsPanel: () => <div data-testid="anchor-panel" />,
}));

const LEDGER_ROWS: AssetSurfaceRecord[] = [
  {
    id: "a1",
    path: "output_files/comfyui/4592235c/flux3_klein_t2i_00013_.png",
    type: "image",
    name: "flux3_klein_t2i_00013_.png",
    time: "2026-10-29T01:45:36.000Z",
    fileSize: 1_385_768,
    tagIds: ["color:red"],
    status: "active",
  },
  {
    id: "a2",
    path: "output_files/comfyui/d94e8e56/MiniMax_H3_00007_.mp4",
    type: "video",
    name: "MiniMax_H3_00007_.mp4",
    time: "2026-10-29T02:38:30.000Z",
    fileSize: 832_769,
    tagIds: [],
    status: "active",
  },
  {
    id: "a3",
    path: "untitled.md",
    type: "text",
    name: "untitled.md",
    time: "2026-10-29T00:47:32.619Z",
    fileSize: 1,
    tagIds: [],
    status: "active",
  },
];

const PROJECT_ITEMS: ProjectAssetMentionItem[] = [
  { name: "角色设定.png", path: "projects/demo/角色设定.png", kind: "image", mtimeMs: Date.UTC(2026, 9, 30, 1, 0) },
  { name: "剧本草稿.md", path: "projects/demo/剧本草稿.md", kind: "text", mtimeMs: Date.UTC(2026, 9, 30, 2, 30) },
];

const TAG_REGISTRY: CanvasTagRegistry = {
  version: 2,
  revision: 0,
  orderMode: "default",
  tags: [{ id: "color:red", kind: "color", color: "#FF5F57", name: "重点" }],
};

function fakeSurfaceClient(rows: readonly AssetSurfaceRecord[]): AssetSurfaceClientLike {
  return {
    listAssets: vi.fn(async () => [...rows]),
    listAssetsByFolder: vi.fn(async () => []),
    createTextAsset: vi.fn(async () => ({ ok: true as const, assetId: "t", path: "t.md" })),
    updateAssetMetadata: vi.fn(async () => ({ ok: true, metadata: {} })),
    updateAssetTags: vi.fn(async () => ({ ok: true, tagIds: [] })),
    updateAssetTagsBatch: vi.fn(async () => ({ ok: true, updatedAssets: [] })),
    mergeCandidate: vi.fn(async () => ({ ok: true as const })),
    removeMissing: vi.fn(async () => ({ ok: true as const })),
    locateMissing: vi.fn(async () => ({ ok: true as const })),
    triggerReconcile: vi.fn(async () => ({ status: "completed" })),
  };
}

function fakeProjectClient(items: readonly ProjectAssetMentionItem[]): ProjectAssetsClient {
  return {
    searchProjectAssetMentions: vi.fn(async () => ({ items: [...items], truncated: false })),
    anchorProjectAssets: vi.fn(async () => ({ ok: true, anchored: [] })),
    propagateProjectAssetEvents: vi.fn(async () => ({
      ok: true,
      relinked: 0,
      rekeyed: 0,
      removed: 0,
      noop: 0,
      failed: 0,
    })),
    trackFile: vi.fn(async () => ({ ok: true, id: "f1", path: "p", type: "text", metadata: {} })),
  };
}

function fakeTagClient(): CanvasTagsClientLike {
  return { getTagRegistry: vi.fn(async () => TAG_REGISTRY) } as unknown as CanvasTagsClientLike;
}

interface HarnessOptions {
  readonly onlyProjectAssets?: boolean;
  readonly surface?: AssetSurfaceClientLike;
  readonly project?: ProjectAssetsClient;
}

function renderView(options: HarnessOptions = {}) {
  const surface = options.surface ?? fakeSurfaceClient(LEDGER_ROWS);
  const project = options.project ?? fakeProjectClient(PROJECT_ITEMS);
  // Why 只建一次：`tagRegistry` 是 effect 的依赖，每次渲染新建一个对象会把名册
  // 重复发布成环（真页的 `clients.tagRegistry` 是稳定引用）。
  const tags = fakeTagClient();
  const onOpenRelations = vi.fn();
  const onOnlyChange = vi.fn();

  function Harness(): ReactElement {
    const [only, setOnly] = useState(options.onlyProjectAssets ?? false);
    return (
      <ProjectFilesView
        assetSurface={surface}
        projectAssets={project}
        tagRegistry={tags}
        onlyProjectAssets={only}
        onOnlyProjectAssetsChange={(next) => {
          onOnlyChange(next);
          setOnly(next);
        }}
        onOpenRelations={onOpenRelations}
      />
    );
  }

  render(<Harness />);
  return { surface, project, onOpenRelations, onOnlyChange };
}

/** 等账本首屏落地（默认数据源）。 */
async function waitForLedger(): Promise<void> {
  await screen.findByText("flux3_klein_t2i_00013_.png");
}

function rowFor(name: string): HTMLElement {
  const rows = screen.getAllByTestId("project-files-row");
  const row = rows.find((item) =>
    (item.querySelector('[data-column="name"]')?.textContent ?? "").includes(name),
  );
  if (row === undefined) throw new Error(`找不到行 ${name}`);
  return row;
}

function cell(row: HTMLElement, column: string): HTMLElement {
  const found = row.querySelector<HTMLElement>(`[data-column="${column}"]`);
  if (found === null) throw new Error(`行里找不到列 ${column}`);
  return found;
}

beforeEach(() => {
  // 复制路径走浏览器剪贴板；jsdom 默认没有，逐条测试自己装。
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: undefined,
  });
});

afterEach(() => {
  cleanup();
});

describe("项目文件 · 列表主体", () => {
  it("默认渲染账本表：表头七列、行数＝回体、大小/类型/时间上屏", async () => {
    renderView();
    await waitForLedger();

    expect(
      screen.getByRole("table", { name: PROJECT_FILES_TABLE_ARIA_LABEL }),
    ).toBeInTheDocument();
    for (const label of Object.values(PROJECT_FILES_COLUMN_LABELS)) {
      expect(screen.getByRole("columnheader", { name: label }), label).toBeInTheDocument();
    }
    expect(screen.getAllByTestId("project-files-row")).toHaveLength(3);

    const imageRow = rowFor("flux3_klein_t2i_00013_.png");
    // UX-09：大小人话化（KB/MB/GB），原始字节留 title。
    expect(cell(imageRow, "size").textContent).toContain("1.3 MB");
    // H25：前缀＋数字＋单位整串精确比对——只断数字会放过前缀/单位被改。
    expect(
      cell(imageRow, "size").querySelector<HTMLElement>("[title]")?.getAttribute("title"),
    ).toBe("原始字节：1385768 B");
    // UX-09：类型人话化（不再裸上 image/video/text）。
    expect(cell(imageRow, "type").textContent).toBe("图片");
    expect(cell(imageRow, "time").textContent).toBe("2026-10-29 01:45");
    // 标签列走名册解析出人话（不显示原始 id）。
    await waitFor(() => expect(cell(imageRow, "tags").textContent).toContain("重点"));
  });

  it("★ 长名/长路径 truncate ＋ title（不撑破列）", async () => {
    renderView();
    await waitForLedger();
    const imageRow = rowFor("flux3_klein_t2i_00013_.png");
    const nameNode = cell(imageRow, "name").querySelector<HTMLElement>("[title]");
    expect(nameNode?.getAttribute("title")).toBe("flux3_klein_t2i_00013_.png");
    expect(nameNode?.className).toContain("truncate");
    const pathNode = cell(imageRow, "path").querySelector<HTMLElement>("[title]");
    expect(pathNode?.getAttribute("title")).toBe(
      "output_files/comfyui/4592235c/flux3_klein_t2i_00013_.png",
    );
    expect(pathNode?.className).toContain("truncate");
  });

  it("列表区自己滚：滚动容器是 min-h-0 flex-1 overflow-auto（页面不整体横滚）", async () => {
    renderView();
    await waitForLedger();
    const scroller = screen.getByTestId("project-files-table-scroll");
    for (const token of ["min-h-0", "flex-1", "overflow-auto"]) {
      expect(scroller.classList.contains(token), token).toBe(true);
    }
  });

  it("加载中照实说（不白屏）；失败行 role=alert ＋ 重试", async () => {
    let reject!: (error: Error) => void;
    const pending = new Promise<AssetSurfaceRecord[]>((_resolve, rejectPromise) => {
      reject = rejectPromise;
    });
    const surface = {
      ...fakeSurfaceClient([]),
      listAssets: vi.fn(() => pending),
    } as unknown as AssetSurfaceClientLike;

    renderView({ surface });
    expect(screen.getByText(PROJECT_FILES_LOADING_TEXT)).toBeInTheDocument();

    reject(new Error("网关没起来"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByRole("alert").textContent).toContain(PROJECT_FILES_LOAD_FAILED_TITLE);
    expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
  });

  it("空账本 ⇒ 「没有资产行」（不是白屏）", async () => {
    renderView({ surface: fakeSurfaceClient([]) });
    expect(await screen.findByText(ASSET_LIST_EMPTY_TEXT)).toBeInTheDocument();
  });

  it("本地筛选：按文件名或路径过滤（不重新发请求）", async () => {
    const { surface } = renderView();
    await waitForLedger();
    const callsBefore = (surface.listAssets as ReturnType<typeof vi.fn>).mock.calls.length;

    fireEvent.change(screen.getByRole("textbox", { name: PROJECT_FILES_SEARCH_LABEL }), {
      target: { value: "MiniMax" },
    });
    expect(screen.getAllByTestId("project-files-row")).toHaveLength(1);
    expect(screen.getByText("MiniMax_H3_00007_.mp4")).toBeInTheDocument();
    expect((surface.listAssets as ReturnType<typeof vi.fn>).mock.calls.length).toBe(callsBefore);
  });
});

describe("项目文件 · 只看项目资产（同一张表切数据源）", () => {
  it("★ 点 chip ⇒ 同一张表换成项目资产行；账本行退场、缺的格子显示「—」、无 id 行不显示「关系」", async () => {
    const { project, onOnlyChange } = renderView();
    await waitForLedger();

    fireEvent.click(
      screen.getByRole("button", { name: PROJECT_FILES_ONLY_PROJECT_ASSETS_LABEL }),
    );
    expect(onOnlyChange).toHaveBeenCalledWith(true);
    await screen.findByText("角色设定.png");

    expect(project.searchProjectAssetMentions).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("flux3_klein_t2i_00013_.png")).toBeNull();
    // 表还是同一张，行结构也是同一套。
    expect(
      screen.getByRole("table", { name: PROJECT_FILES_TABLE_ARIA_LABEL }),
    ).toBeInTheDocument();
    expect(screen.getAllByTestId("project-files-row")).toHaveLength(2);

    const projectRow = rowFor("角色设定.png");
    expect(cell(projectRow, "size").textContent).toBe(PROJECT_FILES_PLACEHOLDER);
    expect(cell(projectRow, "type").textContent).toBe("图片");
    expect(
      within(projectRow).queryByRole("button", { name: PROJECT_FILES_RELATIONS_LABEL }),
    ).toBeNull();
  });

  it("★ 关掉 chip ⇒ 账本回来；项目资产数据不重拉（缓存住，不循环发网）", async () => {
    const { project } = renderView();
    await waitForLedger();

    const chip = screen.getByRole("button", {
      name: PROJECT_FILES_ONLY_PROJECT_ASSETS_LABEL,
    });
    fireEvent.click(chip);
    await screen.findByText("角色设定.png");
    fireEvent.click(chip);
    await waitForLedger();
    expect(project.searchProjectAssetMentions).toHaveBeenCalledTimes(1);
  });

  it("项目资产空表 ⇒ 「暂无项目资产」", async () => {
    renderView({ project: fakeProjectClient([]) });
    await waitForLedger();
    fireEvent.click(
      screen.getByRole("button", { name: PROJECT_FILES_ONLY_PROJECT_ASSETS_LABEL }),
    );
    expect(await screen.findByText(PROJECT_ASSETS_EMPTY)).toBeInTheDocument();
  });

  it("★ 深链直接落在筛选态：首帧是加载（不闪「暂无项目资产」）", () => {
    const pending = new Promise<never>(() => undefined);
    const project = {
      ...fakeProjectClient([]),
      searchProjectAssetMentions: vi.fn(() => pending),
    } as unknown as ProjectAssetsClient;

    renderView({ project, onlyProjectAssets: true });
    expect(screen.getByText(PROJECT_FILES_LOADING_TEXT)).toBeInTheDocument();
    expect(screen.queryByText(PROJECT_ASSETS_EMPTY)).toBeNull();
  });
});

describe("项目文件 · 行内动作", () => {
  it("打开 ⇒ 详情弹层（名称/路径/大小/标签，标签/值两列照 Descriptions）", async () => {
    renderView();
    await waitForLedger();
    const row = rowFor("MiniMax_H3_00007_.mp4");
    fireEvent.click(within(row).getByRole("button", { name: PROJECT_FILES_OPEN_LABEL }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(PROJECT_FILES_DETAIL_TITLE)).toBeInTheDocument();
    expect(within(dialog).getByText("MiniMax_H3_00007_.mp4")).toBeInTheDocument();
    expect(
      within(dialog).getByText("output_files/comfyui/d94e8e56/MiniMax_H3_00007_.mp4"),
    ).toBeInTheDocument();
    // UX-09：详情里也是人话大小；原始字节放 title。
    expect(within(dialog).getByText("813.3 KB")).toBeInTheDocument();

    // SheetContent 自带一枚「关闭」（X）；按数据锚点取本抽屉自己那枚。
    const closeButton = dialog.querySelector<HTMLElement>(
      '[data-action-ui-id="project-files-detail-close"]',
    );
    expect(closeButton).not.toBeNull();
    fireEvent.click(closeButton as HTMLElement);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("★ 详情弹层补 关系／复制（窄屏行内动作列收起时功能不丢）", async () => {
    const { onOpenRelations } = renderView();
    await waitForLedger();
    const row = rowFor("flux3_klein_t2i_00013_.png");
    fireEvent.click(within(row).getByRole("button", { name: PROJECT_FILES_OPEN_LABEL }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: PROJECT_FILES_COPY_LABEL })).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: PROJECT_FILES_RELATIONS_LABEL }));

    expect(onOpenRelations).toHaveBeenCalledWith({
      id: "a1",
      name: "flux3_klein_t2i_00013_.png",
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("关系 ⇒ 把资产 id 与名字交给页（页再开 ReferencesPanel）", async () => {
    const { onOpenRelations } = renderView();
    await waitForLedger();
    const row = rowFor("flux3_klein_t2i_00013_.png");
    fireEvent.click(within(row).getByRole("button", { name: PROJECT_FILES_RELATIONS_LABEL }));
    expect(onOpenRelations).toHaveBeenCalledWith({
      id: "a1",
      name: "flux3_klein_t2i_00013_.png",
    });
  });

  it("复制 ⇒ 写剪贴板并回一句「已复制路径」", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    renderView();
    await waitForLedger();
    const row = rowFor("untitled.md");
    fireEvent.click(within(row).getByRole("button", { name: PROJECT_FILES_COPY_LABEL }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("untitled.md"));
    expect(await screen.findByRole("status")).toHaveTextContent(PROJECT_FILES_COPIED_LABEL);
  });

  it("复制失败 ⇒ 不静默（回一句人话）", async () => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn(async () => Promise.reject(new Error("denied"))) },
    });
    renderView();
    await waitForLedger();
    const row = rowFor("untitled.md");
    fireEvent.click(within(row).getByRole("button", { name: PROJECT_FILES_COPY_LABEL }));
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent(PROJECT_FILES_COPY_FAILED_LABEL),
    );
  });
});

describe("项目文件 · 次级工具（不占视图）", () => {
  it("账本维护 ⇒ 弹层里挂 AssetSurfacePanel（既有维护面原样复用）", async () => {
    renderView();
    await waitForLedger();
    fireEvent.click(screen.getByRole("button", { name: PROJECT_FILES_MAINTENANCE_LABEL }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("maintenance-panel")).toBeInTheDocument();
  });

  it("锚定项目资产 ⇒ 弹层里挂 ProjectAssetsPanel（搜索＋锚定原样复用）", async () => {
    renderView();
    await waitForLedger();
    fireEvent.click(screen.getByRole("button", { name: PROJECT_FILES_ANCHOR_LABEL }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("anchor-panel")).toBeInTheDocument();
  });
});

describe("UX-09 · 缩略图与行点击预览抽屉", () => {
  it("★ P-347：图片缩略图走 /files?w=、视频缩略图走 /api/thumbnail；文本行用一致图标兜底、不拉图", async () => {
    renderView();
    await waitForLedger();

    const imageRow = rowFor("flux3_klein_t2i_00013_.png");
    const imageThumb = cell(imageRow, "name").querySelector<HTMLImageElement>("img");
    expect(imageThumb).not.toBeNull();
    // H24：精确等于完整 URL（含查询串）——子串断言会放过 `?broken` 这类尾巴。
    // 2026-11-10 P-347 真栈订正：`/api/local-file` 要求绝对路径（相对路径回 400），
    // 而图片也不能走 `/api/thumbnail`（件头：图片走 `/files/?w=`）⇒ 图片缩略图
    // 走 `/files/{path}`＋`?w=`（`PreviewImage` 追加），视频才走 `/api/thumbnail`。
    expect(imageThumb?.getAttribute("src")).toBe(
      "/canvas-api/files/output_files/comfyui/4592235c/flux3_klein_t2i_00013_.png?w=64",
    );

    const videoRow = rowFor("MiniMax_H3_00007_.mp4");
    const videoThumb = cell(videoRow, "name").querySelector<HTMLImageElement>("img");
    expect(videoThumb).not.toBeNull();
    expect(videoThumb?.getAttribute("src")).toBe(
      "/canvas-api/api/thumbnail/output_files/comfyui/d94e8e56/MiniMax_H3_00007_.mp4?w=64",
    );

    const textRow = rowFor("untitled.md");
    expect(cell(textRow, "name").querySelector("img")).toBeNull();
    const textIcon = cell(textRow, "name").querySelector(
      '[data-testid="project-file-kind-icon"] svg',
    );
    expect(textIcon).not.toBeNull();
    // H24：断具体图标身份（text→FileText），不是只断“有个图标”。
    expect(textIcon?.getAttribute("class") ?? "").toContain("lucide-file-text");
  });

  it("★ 行点击 ⇒ 预览抽屉：图片行有预览位、详情人话", async () => {
    renderView();
    await waitForLedger();
    fireEvent.click(rowFor("flux3_klein_t2i_00013_.png"));

    const drawer = await screen.findByRole("dialog");
    expect(within(drawer).getByText(PROJECT_FILES_DETAIL_TITLE)).toBeInTheDocument();
    expect(within(drawer).getByTestId("project-file-preview")).toBeInTheDocument();
    const drawerSize = within(drawer).getByText("1.3 MB");
    expect(drawerSize).toBeInTheDocument();
    // H25：抽屉的原始字节 title 也要有（删掉 title 必须红），且整串精确。
    expect(drawerSize.getAttribute("title")).toBe("原始字节：1385768 B");
    expect(within(drawer).getByText("图片")).toBeInTheDocument();
  });

  it("★ P-384：行键盘可达——tabIndex=0＋aria-haspopup，Enter 开抽屉", async () => {
    renderView();
    await waitForLedger();
    const row = rowFor("flux3_klein_t2i_00013_.png");
    expect(row.getAttribute("tabindex")).toBe("0");
    expect(row.getAttribute("aria-haspopup")).toBe("dialog");

    fireEvent.keyDown(row, { key: "Enter" });
    const drawer = await screen.findByRole("dialog");
    expect(within(drawer).getByTestId("project-file-preview")).toBeInTheDocument();
  });

  it("★ P-384：Space 也开抽屉（行键盘可达的另一键）", async () => {
    renderView();
    await waitForLedger();
    fireEvent.keyDown(rowFor("untitled.md"), { key: " " });
    const drawer = await screen.findByRole("dialog");
    expect(within(drawer).getByTestId("project-file-preview")).toBeInTheDocument();
  });

  it("文本行抽屉：无图片预览，回一致图标（不留破图）", async () => {    renderView();
    await waitForLedger();
    fireEvent.click(rowFor("untitled.md"));

    const drawer = await screen.findByRole("dialog");
    const preview = within(drawer).getByTestId("project-file-preview");
    expect(preview.querySelector("img")).toBeNull();
    const icon = preview.querySelector('[data-testid="project-file-kind-icon"] svg');
    expect(icon).not.toBeNull();
    // H24：抽屉里的文本图标同样是 FileText，不是随便哪个图标。
    expect(icon?.getAttribute("class") ?? "").toContain("lucide-file-text");
  });

  it("★ P-347：图片行点开 ⇒ 抽屉里显示原图（/files/{path}），不是坏掉的 local-file", async () => {
    renderView();
    await waitForLedger();
    fireEvent.click(rowFor("flux3_klein_t2i_00013_.png"));

    const drawer = await screen.findByRole("dialog");
    const image = within(drawer).getByTestId(MEDIA_FILE_VIEWER_TESTIDS.image);
    expect(image.tagName).toBe("IMG");
    expect(image.getAttribute("src")).toBe(
      "/canvas-api/files/output_files/comfyui/4592235c/flux3_klein_t2i_00013_.png",
    );
  });

  it("★ P-347：视频行点开 ⇒ 抽屉里是可播的 <video controls>（原件走 /files），封面貌走 thumbnail", async () => {
    renderView();
    await waitForLedger();
    fireEvent.click(rowFor("MiniMax_H3_00007_.mp4"));

    const drawer = await screen.findByRole("dialog");
    const video = within(drawer).getByTestId(MEDIA_FILE_VIEWER_TESTIDS.video);
    expect(video.tagName).toBe("VIDEO");
    expect(video).toHaveAttribute("controls");
    expect(video.getAttribute("src")).toBe(
      "/canvas-api/files/output_files/comfyui/d94e8e56/MiniMax_H3_00007_.mp4",
    );
    expect(video.getAttribute("poster")).toBe(
      "/canvas-api/api/thumbnail/output_files/comfyui/d94e8e56/MiniMax_H3_00007_.mp4",
    );
  });

  it("★ P-347：音频行点开 ⇒ 抽屉里是 <audio controls>", async () => {
    const audioRow: AssetSurfaceRecord = {
      id: "a4",
      path: "output_files/audio/voice 01.wav",
      type: "audio",
      name: "voice 01.wav",
      time: "2026-10-29T03:00:00.000Z",
      fileSize: 2048,
      tagIds: [],
      status: "active",
    };
    renderView({ surface: fakeSurfaceClient([audioRow]) });
    await screen.findByText("voice 01.wav");
    fireEvent.click(rowFor("voice 01.wav"));

    const drawer = await screen.findByRole("dialog");
    const audio = within(drawer).getByTestId(MEDIA_FILE_VIEWER_TESTIDS.audio);
    expect(audio.tagName).toBe("AUDIO");
    expect(audio).toHaveAttribute("controls");
    expect(audio.getAttribute("src")).toBe(
      "/canvas-api/files/output_files/audio/voice%2001.wav",
    );
  });

  it("★ P-347：文本/其它不能内嵌时给可见出口（在新窗口打开，指原件）", async () => {
    renderView();
    await waitForLedger();
    fireEvent.click(rowFor("untitled.md"));

    const drawer = await screen.findByRole("dialog");
    const link = within(drawer).getByRole("link", { name: MEDIA_FILE_OPEN_NEW_TAB_LABEL });
    expect(link.getAttribute("href")).toBe("/canvas-api/files/untitled.md");
    expect(link.getAttribute("target")).toBe("_blank");
  });
});

describe("UX-09 · 类型筛选与排序（真实数据能力，不做假控件）", () => {
  it("类型筛选：选「图片」⇒ 只剩图片行；选回「全部类型」⇒ 三行回来", async () => {
    renderView();
    await waitForLedger();

    fireEvent.change(screen.getByRole("combobox", { name: PROJECT_FILES_TYPE_FILTER_LABEL }), {
      target: { value: "image" },
    });
    await waitFor(() => expect(screen.getAllByTestId("project-files-row")).toHaveLength(1));
    expect(rowFor("flux3_klein_t2i_00013_.png")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox", { name: PROJECT_FILES_TYPE_FILTER_LABEL }), {
      target: { value: "all" },
    });
    await waitFor(() => expect(screen.getAllByTestId("project-files-row")).toHaveLength(3));
  });

  it("排序：按名称 ⇒ 行序按 localeCompare（乱序 fixture）", async () => {
    // H23：fixture 必须与排序结果不同——否则删掉排序实现也全绿。
    renderView({ surface: fakeSurfaceClient([...LEDGER_ROWS].reverse()) });
    await waitForLedger();
    const names = () =>
      screen
        .getAllByTestId("project-files-row")
        .map((row) => row.querySelector('[data-column="name"]')?.textContent ?? "");

    fireEvent.change(screen.getByRole("combobox", { name: PROJECT_FILES_SORT_LABEL }), {
      target: { value: "name" },
    });
    await waitFor(() => expect(names()[0]).toContain("flux3_klein_t2i_00013_.png"));
    expect(names()[1]).toContain("MiniMax_H3_00007_.mp4");
    expect(names()[2]).toContain("untitled.md");
  });

  it("排序：按时间 ⇒ 新到旧、无时间沉底（乱序 fixture）", async () => {
    // 乱序：[text 00:47, image 01:45, video 02:38] ⇒ 时间新到旧应为 video/image/text。
    renderView({
      surface: fakeSurfaceClient([LEDGER_ROWS[2]!, LEDGER_ROWS[0]!, LEDGER_ROWS[1]!]),
    });
    await waitForLedger();
    const names = () =>
      screen
        .getAllByTestId("project-files-row")
        .map((row) => row.querySelector('[data-column="name"]')?.textContent ?? "");

    fireEvent.change(screen.getByRole("combobox", { name: PROJECT_FILES_SORT_LABEL }), {
      target: { value: "time" },
    });
    await waitFor(() => expect(names()[0]).toContain("MiniMax_H3_00007_.mp4"));
    expect(names()[1]).toContain("flux3_klein_t2i_00013_.png");
    expect(names()[2]).toContain("untitled.md");
  });

  it("批量条只在有选中时出现；本视图无多选 ⇒ 不画（审计条件句）", async () => {
    renderView();
    await waitForLedger();
    expect(screen.queryByTestId("project-files-batch-bar")).toBeNull();
  });
});
