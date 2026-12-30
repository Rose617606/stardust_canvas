/** 建节点菜单（AddNodeMenu）的组件单测。
 *
 * 复现 `CanvasContextMenu` 的行为面（该组件在打包产物里按函数名可搜，转述）：
 * - 头部 `添加节点`（`canvas.addNode`），条目 `文本` / 描述 `剧本、广告词、品牌文案`
 *   （`canvas.text` / `canvas.textDesc`），埋点 id `canvas.menu-add-text`；
 * - 点条目 → 调用 onAddNode("text") 那一支 → 成功关菜单、失败留在菜单里报错；
 * - Escape / 点击菜单外 → 关菜单（`useDismissMenu`）。
 *
 * 关菜单的时机：本包建卡走 HTTP（建路由），所以**等创建成功才关**、
 * 失败显示错误——不然错误无处可看。
 *
 * ── 生成任务那一支（任务 9 第 2 段-b，2026-09-28 补）────────────────────────
 *
 * 「生成任务」不设独立条目：菜单条目是 文本/表格/图片/视频/音频 ＋ 插件，
 * 点图片/视频/音频建的是本地空节点、模型在节点上的 popover 里挑（那条链我方不复现，
 * 见 `CanvasView` 模块头）。我方把"挑模型"这一步换成**列盘上真有哪几条工作流**
 * （`GET /api/canvas/workflows`）——因为卡上的 `model_id` 就是工作流库里的 id
 * （`src/engines/comfyui_engine.py` 的 `ComfyUIGenerateEngine.generate_image`），挑一条**盘上不存在的**等于造一张跑不动的卡。
 *
 * 三条边界（派发简报第 2 段-b 点名"不做"，这里各钉一条）：
 * 1. **不做参数表单**：条目点了只列清单，没有任何输入框；
 * 2. **不做预览/缩略图**：每行只有 显示名 + 工作流 id（+ 声明的类型）；
 * 3. **不做分组/搜索**：清单原样渲染，一个筛选控件都没有（顺序由后端定）。
 *
 * ★ 没声明类型（`media_type` 为 null 或本包四种之外）的那一条：**不可点**，
 * 并写明为什么——`media_type` 不是闭集（`engines/workflow_library.py` 的
 * `WorkflowSummary`），替服务端猜一个类型就是拿一张猜的卡去换一次生成。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { AddNodeMenu, type AddNodeMenuProps } from "./AddNodeMenu";
import type { WorkflowOption } from "./generationTaskApi";
import { MEDIA_KIND_ACCEPT, type MediaAssetOption } from "../upload/mediaKinds";
import { MEDIA_IMPORT_FORM_LABELS } from "../upload/mediaImport";

const SCREEN_POSITION = { x: 400, y: 300 };
const FLOW_POSITION = { x: 120, y: 80 };

const WORKFLOWS: WorkflowOption[] = [
  { workflowId: "h3_t2v", displayName: "图生视频", mediaType: "video" },
  { workflowId: "no_type", displayName: "没写类型的一条", mediaType: null },
];

const MEDIA_ASSETS: MediaAssetOption[] = [
  { assetId: "a1", path: "image/alpha.png", name: "alpha.png" },
  { assetId: "a2", path: "image/zeta.png", name: "zeta.png" },
];

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void; reject: (reason?: unknown) => void } {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** 渲染菜单，只覆盖本次用例关心的那几个注入点（其余给"什么都不做"的假实现）。 */
function renderMenu(overrides: Partial<AddNodeMenuProps> = {}): {
  onClose: ReturnType<typeof vi.fn>;
  onCreateTextNode: ReturnType<typeof vi.fn>;
  listWorkflows: ReturnType<typeof vi.fn>;
  onCreateGenerationTask: ReturnType<typeof vi.fn>;
  listAssets: ReturnType<typeof vi.fn>;
  onPickAsset: ReturnType<typeof vi.fn>;
  onUploadFile: ReturnType<typeof vi.fn>;
  /** ★ P-359：空节点那一路（宿主建本地空白媒体卡）。 */
  onCreateBlankMediaNode: ReturnType<typeof vi.fn>;
  /** P-161：现场顺序是「菜单先卸载、change 后到」，那条用例要主动卸载菜单。 */
  unmount: () => void;
  /** 同一棵菜单再渲一次（用于钉"初始视图只列一次"）。 */
  rerender: (ui: React.ReactElement) => void;
} {
  const onClose = vi.fn();
  const onCreateTextNode = vi.fn(async () => {});
  const listWorkflows = vi.fn(async () => WORKFLOWS);
  const onCreateGenerationTask = vi.fn(async () => {});
  const listAssets = vi.fn(async () => MEDIA_ASSETS);
  const onPickAsset = vi.fn(async () => {});
  const onUploadFile = vi.fn(async () => {});
  const onCreateBlankMediaNode = vi.fn(async () => {});
  const { unmount, rerender } = render(
    <AddNodeMenu
      position={SCREEN_POSITION}
      flowPosition={FLOW_POSITION}
      onClose={onClose}
      onCreateTextNode={onCreateTextNode}
      listWorkflows={listWorkflows}
      onCreateGenerationTask={onCreateGenerationTask}
      listAssets={listAssets}
      onPickAsset={onPickAsset}
      onUploadFile={onUploadFile}
      onCreateBlankMediaNode={onCreateBlankMediaNode}
      {...overrides}
    />,
  );
  return {
    onClose,
    onCreateTextNode,
    listWorkflows,
    onCreateGenerationTask,
    listAssets,
    onPickAsset,
    onUploadFile,
    onCreateBlankMediaNode,
    unmount,
    rerender,
  };
}

describe("AddNodeMenu", () => {
  afterEach(() => {
    cleanup();
  });

  it("渲染：头部 添加节点 + 文本条目（标签与描述逐字）", () => {
    renderMenu();

    expect(screen.getByText("添加节点")).toBeInTheDocument();
    expect(screen.getByText("文本")).toBeInTheDocument();
    expect(screen.getByText("剧本、广告词、品牌文案")).toBeInTheDocument();
    const menu = document.querySelector('[data-action-ui-id="canvas.add-node-menu"]');
    expect(menu).not.toBeNull();
    const item = document.querySelector('[data-action-ui-id="canvas.menu-add-text"]');
    expect(item).not.toBeNull();
  });

  it("头部不是标题元素：`role=\"menu\"` 里只收 menuitem／group（axe `aria-required-children`，critical）", () => {
    // 2026-10-17 a11y 首扫（`web/e2e/overlays.spec.ts` 的弹层①）逮到的 critical：
    // **Radix 的 `DropdownMenuContent` 给这层挂了 `role="menu"`**，而头部这层是个
    // **无 role 的纯 `<div>`**（逐字 `"div",` … `"data-action-ui-id":
    // "canvas.add-node-menu",`），里面直接摆 `<h4>…添加节点</h4>`（逐字
    // `"h4",`／`className: "px-2 py-1.5 text-[12px] font-normal leading-5",`）——
    // 换壳之后那个 h4 就成了 menu 的非法子元素（axe 原句：`Element has children which
    // are not allowed: h4`），同源还带一条 moderate `heading-order`。
    // ⇒ 头部改非标题元素（文案与长相一字不动），把"标题语义"降级放在这里钉住。
    // 牙：改回 `<h4>`／加任何 heading ⇒ 这条当场红。
    // ★ 坐标写法订正（2026-10-17 复核点名）：早先按 UTF-16 码元偏移定位（会随扫描起点漂）
    // ⇒ 改为按函数名／片段定位（本件上引的那一族）。
    renderMenu();

    const menu = document.querySelector('[role="menu"]');
    expect(menu).not.toBeNull();
    // 先证那句话还在（红的理由只许是"它是标题"，不许是"文案没了"）。
    expect(menu?.textContent).toContain("添加节点");
    expect(menu?.querySelector("h4")).toBeNull();
    expect(within(menu as HTMLElement).queryByRole("heading")).toBeNull();
  });

  it("点 文本：以双击处的画布坐标调 onCreateTextNode，成功后关菜单", async () => {
    const { onClose, onCreateTextNode } = renderMenu();

    fireEvent.click(screen.getByText("文本"));

    await waitFor(() => {
      expect(onCreateTextNode).toHaveBeenCalledTimes(1);
      expect(onCreateTextNode).toHaveBeenCalledWith(FLOW_POSITION);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("点 表格：以双击处的画布坐标调 onCreateTableNode，成功后关菜单", async () => {
    const onCreateTableNode = vi.fn(async () => {});
    const { onClose } = renderMenu({ onCreateTableNode });

    fireEvent.click(screen.getByText("表格"));

    await waitFor(() => {
      expect(onCreateTableNode).toHaveBeenCalledTimes(1);
      expect(onCreateTableNode).toHaveBeenCalledWith(FLOW_POSITION);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("创建失败：错误显示在菜单里，菜单不关（不静默失败）", async () => {
    const { onClose } = renderMenu({
      onCreateTextNode: vi.fn(async () => {
        throw new Error("canvas request failed: connection refused");
      }),
    });

    fireEvent.click(screen.getByText("文本"));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("connection refused");
    expect(onClose).not.toHaveBeenCalled();
    // 菜单还在：头部仍在文档里。
    expect(screen.getByText("添加节点")).toBeInTheDocument();
  });

  it("创建进行中：按钮禁用，连点不会触发第二次创建", async () => {
    const onCreateTextNode = vi.fn(async () => {});
    const gate = deferred<void>();

    renderMenu({
      onCreateTextNode: () => {
        onCreateTextNode();
        return gate.promise;
      },
    });

    const item = screen.getByText("文本");
    fireEvent.click(item);
    fireEvent.click(item);
    gate.resolve();
    await gate.promise;

    await waitFor(() => {
      expect(onCreateTextNode).toHaveBeenCalledTimes(1);
    });
  });

  it("Escape 关菜单；点击菜单外也关菜单（useDismissMenu 的两条路）", async () => {
    const { onClose } = renderMenu();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);

    // 外点关闭归 Radix DismissableLayer，它把 pointerdown 监听挂在
    // setTimeout(0) 之后（防"打开菜单的那一下"自己触发关闭）。浏览器里两次
    // 事件间隔远大于 0ms；同步 fireEvent 快过定时器，先让一个宏任务跑完。
    await new Promise((resolve) => setTimeout(resolve, 0));
    fireEvent.pointerDown(document.body);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("点击菜单内部不触发「点击外部关菜单」", () => {
    const { onClose } = renderMenu();

    fireEvent.pointerDown(screen.getByText("添加节点"));
    expect(onClose).not.toHaveBeenCalled();
  });
});

// ── 生成任务那一支（任务 9 第 2 段-b）───────────────────────────────────────

describe("AddNodeMenu · 生成任务", () => {
  afterEach(() => {
    cleanup();
  });

  it("渲染：多一条 生成任务 条目（标签 + 说明 + 自己的埋点 id）", () => {
    renderMenu();

    expect(screen.getByText("生成任务")).toBeInTheDocument();
    expect(screen.getByText("挑一条工作流去开")).toBeInTheDocument();
    const item = document.querySelector('[data-action-ui-id="canvas.menu-add-generation-task"]');
    expect(item).not.toBeNull();
  });

  it("点 生成任务：列一次清单（进清单那一步才拉，不是挂载就拉）", async () => {
    const { listWorkflows } = renderMenu();
    expect(listWorkflows).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText("生成任务"));

    expect(await screen.findByText("图生视频")).toBeInTheDocument();
    expect(listWorkflows).toHaveBeenCalledTimes(1);
    // 清单是**另一屏**：类别条目退场，免得"点了到底进没进下一步"看不出来。
    expect(screen.queryByText("文本")).not.toBeInTheDocument();
  });

  it("清单每行：显示名 + 工作流 id（+ 它声明的类型）", async () => {
    renderMenu();
    fireEvent.click(screen.getByText("生成任务"));

    expect(await screen.findByText("图生视频")).toBeInTheDocument();
    expect(screen.getByText("h3_t2v · video")).toBeInTheDocument();
    expect(screen.getByText("没写类型的一条")).toBeInTheDocument();
    expect(screen.getByText("no_type")).toBeInTheDocument();
  });

  it("★ P-474：云行（track:cloud）与禁用行（enabled:false）不列；本地行照常", async () => {
    renderMenu({
      initialView: "workflows",
      listWorkflows: vi.fn(async () => [
        {
          workflowId: "local_on",
          displayName: "本地启用",
          mediaType: "video",
          track: "local",
          enabled: true,
        },
        {
          workflowId: "MiniMax-H3",
          displayName: "云 H3",
          mediaType: "video",
          track: "cloud",
          enabled: true,
        },
        {
          workflowId: "local_off",
          displayName: "本地禁用",
          mediaType: "video",
          track: "local",
          enabled: false,
        },
        // 旧后端没有 track/enabled：按本地/启用处理，必须仍然列出来。
        { workflowId: "legacy", displayName: "旧后端行", mediaType: "video" },
      ]),
    });

    expect(await screen.findByText("本地启用")).toBeInTheDocument();
    expect(screen.getByText("旧后端行")).toBeInTheDocument();
    expect(screen.queryByText("云 H3")).toBeNull();
    expect(screen.queryByText("本地禁用")).toBeNull();
    const list = document.querySelector(".add-node-menu-list") as HTMLElement;
    expect(Array.from(list.children).map((child) => child.tagName)).toEqual([
      "BUTTON",
      "BUTTON",
    ]);
  });

  it("★ P-474：只有云行/禁用行时，明说“没有可用的本地工作流”", async () => {
    renderMenu({
      initialView: "workflows",
      listWorkflows: vi.fn(async () => [
        {
          workflowId: "MiniMax-H3",
          displayName: "云 H3",
          mediaType: "video",
          track: "cloud",
          enabled: true,
        },
      ]),
    });

    expect(
      await screen.findByText("没有可用的本地工作流"),
    ).toBeInTheDocument();
    expect(screen.queryByText("云 H3")).toBeNull();
  });

  it("挑一条：以双击处的画布坐标调 onCreateGenerationTask，成功后关菜单", async () => {
    const { onClose, onCreateGenerationTask } = renderMenu();
    fireEvent.click(screen.getByText("生成任务"));

    fireEvent.click(await screen.findByText("图生视频"));

    await waitFor(() => {
      expect(onCreateGenerationTask).toHaveBeenCalledTimes(1);
      expect(onCreateGenerationTask).toHaveBeenCalledWith(WORKFLOWS[0], FLOW_POSITION);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("盘上一条工作流也没有：明说，不是一屏空白", async () => {
    renderMenu({ listWorkflows: vi.fn(async () => []) });
    fireEvent.click(screen.getByText("生成任务"));

    expect(await screen.findByText("盘上一条工作流也没有")).toBeInTheDocument();
  });

  it("列清单失败：错误留在菜单里，菜单不关（不静默、不假装空清单）", async () => {
    const { onClose } = renderMenu({
      listWorkflows: vi.fn(async () => {
        throw new Error("工作流目录不存在：/nope");
      }),
    });
    fireEvent.click(screen.getByText("生成任务"));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("/nope");
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("添加节点")).toBeInTheDocument();
  });

  it("列清单失败后能重试：再列一遍（不是只能关掉重来）", async () => {
    const listWorkflows = vi
      .fn<() => Promise<WorkflowOption[]>>()
      .mockRejectedValueOnce(new Error("connection refused"))
      .mockResolvedValueOnce(WORKFLOWS);
    renderMenu({ listWorkflows });
    fireEvent.click(screen.getByText("生成任务"));

    fireEvent.click(await screen.findByText("重试"));

    expect(await screen.findByText("图生视频")).toBeInTheDocument();
    expect(listWorkflows).toHaveBeenCalledTimes(2);
  });

  it("建卡失败：错误留在菜单里，菜单不关（清单还在，能再挑）", async () => {
    const { onClose } = renderMenu({
      onCreateGenerationTask: vi.fn(async () => {
        throw new Error("modelId must not be empty");
      }),
    });
    fireEvent.click(screen.getByText("生成任务"));
    fireEvent.click(await screen.findByText("图生视频"));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("modelId must not be empty");
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("没写类型的一条")).toBeInTheDocument();
  });

  it("★ 没声明类型的那一条：不可点，并写明为什么", async () => {
    renderMenu();
    fireEvent.click(screen.getByText("生成任务"));
    const row = (await screen.findByText("没写类型的一条")).closest("button");

    expect(row).not.toBeNull();
    expect(row).toBeDisabled();
    expect(screen.getByText("没声明能开的类型")).toBeInTheDocument();
  });

  it("★ 三条「不做」的边界：没有参数表单、没有缩略图、没有搜索/分组夹层", async () => {
    // 派发简报第 2 段-b 把这三样点名为"不做"（防范围蔓延）。钉在这里是为了让
    // "顺手加一个搜索框"这种改动**当场红**，而不是靠人记得。
    renderMenu();
    fireEvent.click(screen.getByText("生成任务"));
    await screen.findByText("图生视频");
    const menu = document.querySelector(
      '[data-action-ui-id="canvas.add-node-menu"]',
    ) as HTMLElement;

    // ① 参数表单：一个输入框都没有（这一屏只回答"挑哪条"，参数归工作流货单）。
    expect(menu.querySelectorAll("input, select, textarea")).toHaveLength(0);
    // ② 预览/缩略图：一个都没有——每行只有 显示名 + 工作流 id（+ 声明的类型）。
    expect(menu.querySelectorAll("img, video, canvas")).toHaveLength(0);
    // ③ 清单原样渲染：`.add-node-menu-list` 的直接子元素**就是**那几行按钮，
    //    没有分组头/搜索框这类夹层（加了夹层这里就红）。
    const list = menu.querySelector(".add-node-menu-list") as HTMLElement;
    expect(Array.from(list.children).map((child) => child.tagName)).toEqual(["BUTTON", "BUTTON"]);
    // 每行的文字就是那两格（+ 不可点那行的说明），一格不多。
    const rows = Array.from(list.children) as HTMLElement[];
    expect(rows[0].textContent).toBe("图生视频h3_t2v · video");
    expect(rows[1].textContent).toBe("没写类型的一条no_type没声明能开的类型");
  });

  it("挑选进行中：连点不会建第二张卡", async () => {
    let created = 0;
    const gate = deferred<void>();
    renderMenu({
      onCreateGenerationTask: () => {
        created += 1;
        return gate.promise;
      },
    });
    fireEvent.click(screen.getByText("生成任务"));
    const row = await screen.findByText("图生视频");

    fireEvent.click(row);
    fireEvent.click(row);
    gate.resolve();
    await gate.promise;

    await waitFor(() => {
      expect(created).toBe(1);
    });
  });
});

// ── 图片 / 视频 / 音频 三支（2026-10-10 夜班链A·包 A1）────────────────────────

describe("AddNodeMenu · 图片/视频/音频", () => {
  afterEach(() => {
    cleanup();
  });

  it("渲染：三条条目（标签 + 说明 + 埋点 id）", () => {
    renderMenu();

    expect(screen.getByText("图片")).toBeInTheDocument();
    expect(screen.getByText("海报、分镜、角色设计")).toBeInTheDocument();
    expect(screen.getByText("视频")).toBeInTheDocument();
    expect(screen.getByText("创意广告、动画、电影")).toBeInTheDocument();
    expect(screen.getByText("音频")).toBeInTheDocument();
    expect(screen.getByText("音效、配音、音乐")).toBeInTheDocument();
    expect(document.querySelector('[data-action-ui-id="canvas.menu-add-image"]')).not.toBeNull();
    expect(document.querySelector('[data-action-ui-id="canvas.menu-add-video"]')).not.toBeNull();
    expect(document.querySelector('[data-action-ui-id="canvas.menu-add-audio"]')).not.toBeNull();
  });

  it("点 图片：只列图片那一支（进那一屏才拉，不是挂载就拉）", async () => {
    const { listAssets } = renderMenu();
    expect(listAssets).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText("图片"));

    expect(await screen.findByText("alpha.png")).toBeInTheDocument();
    expect(listAssets).toHaveBeenCalledTimes(1);
    expect(listAssets).toHaveBeenCalledWith("image");
    // 清单是**另一屏**：类别条目退场。
    expect(screen.queryByText("文本")).not.toBeInTheDocument();
  });

  it("点 音频：同样一条口、换一支（kind 跟着条目走）", async () => {
    const { listAssets } = renderMenu();

    fireEvent.click(screen.getByText("音频"));

    await waitFor(() => {
      expect(listAssets).toHaveBeenCalledTimes(1);
      expect(listAssets).toHaveBeenCalledWith("audio");
    });
  });

  it("清单每行：显示名 + assetPath（建卡时用的就是 path）", async () => {
    renderMenu();
    fireEvent.click(screen.getByText("图片"));

    expect(await screen.findByText("alpha.png")).toBeInTheDocument();
    expect(screen.getByText("image/alpha.png")).toBeInTheDocument();
    expect(screen.getByText("zeta.png")).toBeInTheDocument();
    expect(screen.getByText("image/zeta.png")).toBeInTheDocument();
  });

  it("挑一个资产：以双击处的画布坐标调 onPickAsset，成功后关菜单", async () => {
    const { onClose, onPickAsset } = renderMenu();
    fireEvent.click(screen.getByText("图片"));

    fireEvent.click(await screen.findByText("alpha.png"));

    await waitFor(() => {
      expect(onPickAsset).toHaveBeenCalledTimes(1);
      expect(onPickAsset).toHaveBeenCalledWith(MEDIA_ASSETS[0], FLOW_POSITION);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("工作区里没有这一支的资产：明说，不是一屏空白", async () => {
    renderMenu({ listAssets: vi.fn(async () => []) });
    fireEvent.click(screen.getByText("图片"));

    expect(await screen.findByText("没有符合条件的资源")).toBeInTheDocument();
  });

  it("列清单失败：错误留在菜单里、菜单不关（不静默、不假装空清单）", async () => {
    const { onClose } = renderMenu({
      listAssets: vi.fn(async () => {
        throw new Error("assets route failed");
      }),
    });
    fireEvent.click(screen.getByText("图片"));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("assets route failed");
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("添加节点")).toBeInTheDocument();
  });

  it("列清单失败后能重试：同一支再列一遍", async () => {
    const listAssets = vi
      .fn<(kind: "image" | "video" | "audio") => Promise<MediaAssetOption[]>>()
      .mockRejectedValueOnce(new Error("connection refused"))
      .mockResolvedValueOnce(MEDIA_ASSETS);
    renderMenu({ listAssets });
    fireEvent.click(screen.getByText("图片"));

    fireEvent.click(await screen.findByText("重试"));

    expect(await screen.findByText("alpha.png")).toBeInTheDocument();
    expect(listAssets).toHaveBeenCalledTimes(2);
    expect(listAssets).toHaveBeenLastCalledWith("image");
  });

  it("建卡失败：错误留在菜单里，菜单不关（清单还在，能再挑）", async () => {
    const { onClose } = renderMenu({
      onPickAsset: vi.fn(async () => {
        throw new Error("asset not found: image/alpha.png");
      }),
    });
    fireEvent.click(screen.getByText("图片"));
    fireEvent.click(await screen.findByText("alpha.png"));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("asset not found");
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("zeta.png")).toBeInTheDocument();
  });

  it("选一个本地文件：以双击处的画布坐标调 onUploadFile，成功后关菜单", async () => {
    const { onClose, onUploadFile } = renderMenu();
    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(["x"], "photo.png", { type: "image/png" });
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => {
      expect(onUploadFile).toHaveBeenCalledTimes(1);
      expect(onUploadFile).toHaveBeenCalledWith(file, FLOW_POSITION);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("上传失败：错误留在菜单里（带「上传失败：」前缀），菜单不关", async () => {
    const { onClose } = renderMenu({
      onUploadFile: vi.fn(async () => {
        throw new Error("文件已经传进工作区（photo.png），但没放上画布：boom");
      }),
    });
    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "photo.png", { type: "image/png" })] } });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    const message = screen.getByRole("alert").textContent ?? "";
    // 前缀逐字取 `assetPicker.upload.failed`（的 toast 形状）。
    expect(message.startsWith("上传失败：")).toBe(true);
    expect(message).toContain("没放上画布");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("挑中之后进行中：连点不会建第二张卡", async () => {
    let created = 0;
    const gate = deferred<void>();
    renderMenu({
      onPickAsset: () => {
        created += 1;
        return gate.promise;
      },
    });
    fireEvent.click(screen.getByText("图片"));
    const row = await screen.findByText("alpha.png");

    fireEvent.click(row);
    fireEvent.click(row);
    gate.resolve();
    await gate.promise;

    await waitFor(() => {
      expect(created).toBe(1);
    });
  });
});

// ── ★ P-162（2026-10-22 用户拍板）：两块导入入口已撤下 ───────────────────────
//
// 产品语义：媒体那一屏只留资产行＋「选择文件」（★ P-359 起再加「新建空白卡」，见文末
// 那一组）；H2/H3 两块入口、导入表单与 `handleImport` 一并撤下。底层链保留
//（`mediaImport.runMediaImport`、网关导入路由、后端 `files_import.import_urls`、MCP `import-url`），
// `onImport` prop 留在可选契约上。

describe("AddNodeMenu · P-162：导入入口已撤下", () => {
  afterEach(() => {
    cleanup();
  });

  it("媒体那一屏只有资产行 ＋「选择文件」＋「新建空白卡」：两块导入入口与表单都不在", async () => {
    renderMenu();

    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    expect(screen.queryByText(MEDIA_IMPORT_FORM_LABELS.external)).not.toBeInTheDocument();
    expect(screen.queryByText(MEDIA_IMPORT_FORM_LABELS.url)).not.toBeInTheDocument();
    expect(document.querySelector('[data-action-ui-id="media-import-external"]')).toBeNull();
    expect(document.querySelector('[data-action-ui-id="media-import-url"]')).toBeNull();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByText("选择文件")).toBeInTheDocument();
  });

  it("传了 onImport 也不消费：拉完清单一次都不会调它（底层链保留、UI 不接）", async () => {
    const onImport = vi.fn(async () => {});
    renderMenu({ onImport });

    fireEvent.click(screen.getByText("视频"));
    await screen.findByText("alpha.png");

    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(onImport).not.toHaveBeenCalled();
    expect(screen.getByText("选择文件")).toBeInTheDocument();
  });

  it("★ 没有导入入口就不会再出现「没有接上画布刷新通道」那一档（旧缺省链不再可达）", async () => {
    renderMenu(); // 不传 onImport；测试里也没有 CanvasCreateRefreshProvider

    fireEvent.click(screen.getByText("音频"));
    await screen.findByText("alpha.png");

    expect(screen.queryByText(/没有接上画布刷新通道/)).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});

// ── ★ P-161（2026-10-22）：系统文件框打开时 Radix 会先把菜单卸载 ─────────────
//
// 现场：文件框一打开页面就失焦，Radix 走 `onOpenChange(false)` 把整棵菜单卸载；
// 隐藏 input 若还在菜单里，选完文件的 `change` 落不到 React 根——能选文件、但没有
// `POST /api/upload`、也没有媒体卡。宿主因此给 `MediaAssetPicker` 注入
// `openFilePicker={openStableFilePicker}`：input 挂在 `document.body`（见
// `stableFilePicker.ts` 模块头）。
//
// 这两条钉住"注入真的接上了"：把 `AddNodeMenu.tsx` 里那行注入去掉 ⇒ 两条都红
// （菜单回落到内建 input，文档上不再出现 `data-stable-file-input`）。

describe("AddNodeMenu · P-161：选择文件走菜单外的稳定输入口", () => {
  afterEach(() => {
    cleanup();
    // 模块级单例挂在 body 上；摘掉它，别让后续用例的 `input[type=file]` 查询串到它。
    document
      .querySelectorAll("input[data-stable-file-input]")
      .forEach((node) => node.remove());
  });

  it("点「选择文件」→ document.body 上出现稳定 input（真实属性名 data-stable-file-input，accept 按支取）", async () => {
    renderMenu();
    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    fireEvent.click(screen.getByText("选择文件"));

    const stableInput = document.querySelector<HTMLInputElement>(
      "input[data-stable-file-input]",
    );
    expect(stableInput).not.toBeNull();
    // "菜单外"的判据：它直接挂在 body 上，不随菜单浮层卸载。
    expect(stableInput!.parentElement).toBe(document.body);
    expect(stableInput!.type).toBe("file");
    expect(stableInput!.accept).toBe(MEDIA_KIND_ACCEPT.image);
  });

  it("从宿主 input 选文件：仍以双击处的画布坐标调 onUploadFile，成功后关菜单", async () => {
    const { onClose, onUploadFile } = renderMenu();
    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    fireEvent.click(screen.getByText("选择文件"));
    const stableInput = document.querySelector<HTMLInputElement>(
      "input[data-stable-file-input]",
    );
    expect(stableInput).not.toBeNull();

    const file = new File(["x"], "photo.png", { type: "image/png" });
    fireEvent.change(stableInput as HTMLInputElement, {
      target: { files: [file] },
    });

    await waitFor(() => {
      expect(onUploadFile).toHaveBeenCalledTimes(1);
      expect(onUploadFile).toHaveBeenCalledWith(file, FLOW_POSITION);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("★ 现场顺序：菜单先卸载、change 后到——稳定 input 仍以双击处的画布坐标调 onUploadFile", async () => {
    // P-161 现场的真实顺序是三步：点「选择文件」→ 系统文件框抢焦点，Radix 把菜单
    // 整棵卸载 → 用户点「打开」后 `change` 才落到 input 上。上一条用例是在菜单**仍
    // 挂着**时派发 change，盖不住"先卸载"这一步；这一条把菜单主动卸载掉再派发，
    // 钉死「回调登记在 body 的 input 上、与菜单生命周期无关」（`stableFilePicker.ts`
    // 的 `pendingRequest` + `input.onchange`）。
    // 牙：把 `AddNodeMenu.tsx` 的 `openFilePicker={openStableFilePicker}` 去掉
    // （菜单回落到内建 input）⇒「选择文件」后文档上没有稳定 input，第一处断言当场红。
    const { onUploadFile, unmount } = renderMenu();
    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    fireEvent.click(screen.getByText("选择文件"));

    const stableInput = document.querySelector<HTMLInputElement>(
      "input[data-stable-file-input]",
    );
    expect(stableInput).not.toBeNull();
    expect(stableInput!.parentElement).toBe(document.body);

    // 现场同形：菜单先没，input 还在（卸载的是菜单，不是文件输入口）。
    unmount();
    expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
    expect(document.body.contains(stableInput)).toBe(true);

    const file = new File(["x"], "photo.png", { type: "image/png" });
    fireEvent.change(stableInput as HTMLInputElement, {
      target: { files: [file] },
    });

    await waitFor(() => {
      expect(onUploadFile).toHaveBeenCalledTimes(1);
      expect(onUploadFile).toHaveBeenCalledWith(file, FLOW_POSITION);
    });
  });
});

describe("AddNodeMenu · 2026-10-27 底部工具栏直达屏", () => {
  afterEach(() => {
    cleanup();
  });

  it("initialView=media ＋ initialMediaKind=video：**挂载即**列视频资产，不列工作流、不露类型总览", async () => {
    const { listAssets, listWorkflows } = renderMenu({
      initialView: "media",
      initialMediaKind: "video",
    });

    await waitFor(() => expect(listAssets).toHaveBeenCalledTimes(1));
    expect(listAssets).toHaveBeenCalledWith("video");
    expect(listWorkflows).not.toHaveBeenCalled();
    expect(await screen.findByText("alpha.png")).toBeInTheDocument();
    // 类型总览屏（文本条目）不在——直达屏是"一开就在那一屏"，不是"开在总览再点一下"。
    expect(screen.queryByText("剧本、广告词、品牌文案")).toBeNull();
  });

  it("initialView=workflows：**挂载即**列盘上的工作流，不列资产、不露类型总览", async () => {
    const { listWorkflows, listAssets } = renderMenu({ initialView: "workflows" });

    await waitFor(() => expect(listWorkflows).toHaveBeenCalledTimes(1));
    expect(listAssets).not.toHaveBeenCalled();
    expect(await screen.findByText("图生视频")).toBeInTheDocument();
    expect(screen.queryByText("剧本、广告词、品牌文案")).toBeNull();
  });

  it("只列一次：挂载 effect 有闸（重渲不重复打 GET）", async () => {
    // 这两个 mock **带正确签名**（`renderMenu` 返回的是无签名泛型 mock，
    // 直接回传给 JSX prop 过不了 tsc）。
    const listAssets = vi.fn(async () => MEDIA_ASSETS);
    const listWorkflows = vi.fn(async () => WORKFLOWS);
    const { rerender } = renderMenu({
      initialView: "media",
      initialMediaKind: "image",
      listAssets,
    });
    await waitFor(() => expect(listAssets).toHaveBeenCalledTimes(1));

    // 用同一个组件再渲一次（父级重渲的形态）：`didInitRef` 闸挡住第二次列清单。
    rerender(
      <AddNodeMenu
        position={SCREEN_POSITION}
        flowPosition={FLOW_POSITION}
        initialView="media"
        initialMediaKind="image"
        onClose={vi.fn()}
        onCreateTextNode={vi.fn(async () => {})}
        listWorkflows={listWorkflows}
        onCreateGenerationTask={vi.fn(async () => {})}
        listAssets={listAssets}
        onPickAsset={vi.fn(async () => {})}
        onUploadFile={vi.fn(async () => {})}
      />,
    );
    expect(listAssets).toHaveBeenCalledTimes(1);
  });
});

// ── ★ P-359（根 P-271，2026-10-29）：不选文件也能建节点 ───────────────────
//
// 用户原话「我现在不选文件建立不了节点 懂了吗」；e1 判 P0。修法判据来自 P-271：
// 「添加入口给出两条路（空节点／选文件），三类型一致」——所以这一组按三支各钉一遍，
// 且每次都顺带钉住"选文件那一路一格没动"（不是二选一）。

describe("AddNodeMenu · P-359：空节点那一路", () => {
  afterEach(() => {
    cleanup();
  });

  const KINDS = [
    { label: "图片", kind: "image" },
    { label: "视频", kind: "video" },
    { label: "音频", kind: "audio" },
  ] as const;

  it.each(KINDS)(
    "$label：两条路并存（新建空白卡 ＋ 选择文件）——点空白卡 ⇒ 以双击处坐标建这一支的空卡、成功后关菜单",
    async ({ label, kind }) => {
      const { onClose, onCreateBlankMediaNode, onUploadFile, onPickAsset } = renderMenu();

      fireEvent.click(screen.getByText(label));
      await screen.findByText("alpha.png");

      // ① 两条路都在（P-271 的判据）。
      expect(screen.getByText("选择文件")).toBeInTheDocument();
      const blank = document.querySelector('[data-action-ui-id="asset-picker.create-blank"]');
      expect(blank).not.toBeNull();

      fireEvent.click(blank as HTMLElement);

      // ② 空卡这一路只调宿主那一个口，坐标就是双击处的画布坐标。
      await waitFor(() => {
        expect(onCreateBlankMediaNode).toHaveBeenCalledTimes(1);
        expect(onCreateBlankMediaNode).toHaveBeenCalledWith(kind, FLOW_POSITION);
        expect(onClose).toHaveBeenCalledTimes(1);
      });
      // ③ 选文件/挑资产那两条链一格没动（不是拿它们冒充建空卡）。
      expect(onUploadFile).not.toHaveBeenCalled();
      expect(onPickAsset).not.toHaveBeenCalled();
    },
  );

  it("宿主没给 onCreateBlankMediaNode ⇒ 这一条不画（旧宿主行为不变）", async () => {
    renderMenu({ onCreateBlankMediaNode: undefined });
    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    expect(document.querySelector('[data-action-ui-id="asset-picker.create-blank"]')).toBeNull();
    expect(screen.getByText("选择文件")).toBeInTheDocument();
  });

  it("建空卡失败：错误留在菜单里、菜单不关（清单还在，能再试或改选文件）", async () => {
    const { onClose } = renderMenu({
      onCreateBlankMediaNode: vi.fn(async () => {
        throw new Error("画布还没读完，先等一下再建卡。");
      }),
    });
    fireEvent.click(screen.getByText("图片"));
    await screen.findByText("alpha.png");

    fireEvent.click(
      document.querySelector('[data-action-ui-id="asset-picker.create-blank"]') as HTMLElement,
    );

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("画布还没读完");
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("alpha.png")).toBeInTheDocument();
  });
});
