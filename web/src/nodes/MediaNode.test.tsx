/** 媒体节点（image / video / audio / file）——**真卡片**版。
 *
 * 从上一位的"占位卡"换过来：那时后端零文件服务、`data` 里没有 URL，所以只画占位框。
 * 现在 `/files/{*path}` 落了地（`src/server/routers/media_files.py`），节点要
 * **真把字节显示出来**，并且**失败要有失败态**（不许静默空白）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { useEffect } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { mediaFileUrl } from "../api/mediaUrl";
import { thumbnailUrl, videoPlaybackUrl } from "../preview/previewApi";
import { NodeDataWriteProvider, type UpdateNodeDataFn } from "../canvas/nodeDataWrite";
import { openMediaDetail } from "./detailTestkit";
import { WorkflowListProvider } from "./workflowListApi";
import { CARD_PARAMS_CHIP_TESTID } from "../canvas/CardParamsControl";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(cleanup);

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "m1",
    type: overrides.type ?? "image",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

/** Handle 要求 ReactFlowProvider 祖先——库的挂载环境，不是被测对象。
 *
 * ★ 2026-10-30 用户令：卡面只留媒体与入口，提示词/参数/生成等内容在「详细编辑」窗
 * （Radix Portal 挂 body）。旧用例仍按 `container.querySelector` 查这些块 ⇒ 这里
 * **自动打开窗**，并把 `container` 换成 `document.body`（窗与卡都在这一棵里）。 */
function renderNode(element: React.ReactElement) {
  const view = render(<ReactFlowProvider>{element}</ReactFlowProvider>);
  openMediaDetail();
  return { ...view, container: document.body };
}

/** 把节点塞进 React Flow store（`isEmpty` 是顶层字段，`NodeProps` 不传它——
 * 组件只能从 store 的 nodeLookup 读）。与 `MediaNode.generate.test.tsx` 的
 * `SeedGraph` 同款：`defaultNodes={[]}` 让 BatchProvider 的队列真的 flush。 */
function SeedNode({ node }: { node: CanvasFlowNode }) {
  const { setNodes } = useReactFlow<CanvasFlowNode>();
  useEffect(() => {
    setNodes([node]);
  }, [node, setNodes]);
  return null;
}

function renderNodeWithStoredNode(element: React.ReactElement, node: CanvasFlowNode) {
  const view = render(
    <ReactFlowProvider defaultNodes={[]}>
      <SeedNode node={node} />
      {element}
    </ReactFlowProvider>,
  );
  openMediaDetail();
  return { ...view, container: document.body };
}

/** 接上写入口的挂法：`NodeDataWriteProvider` 就是将来 `CanvasView` 要挂的那一格
 * （`canvas/nodeDataWrite.ts`）。本文件用它验节点的**这一头**，另一头（真文档）在
 * `MediaNode.prompt.test.tsx`。 */
function renderNodeWithWrite(element: React.ReactElement, updateNodeData: UpdateNodeDataFn) {
  const view = render(
    <NodeDataWriteProvider value={updateNodeData}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
  openMediaDetail();
  return { ...view, container: document.body };
}

/** 输入框的埋点名（**转述**，见 MediaNode.tsx 模块头）——照它自己的名字找。 */
const PROMPT_INPUT_SELECTOR = '[data-action-ui-id="popover.prompt-input"]';
const PROMPT_SAVE_SELECTOR = '[data-testid="media-node-prompt-save"]';
const PROMPT_NOTE_SELECTOR = '[data-testid="media-node-prompt-note"]';

function promptInput(container: HTMLElement): HTMLTextAreaElement {
  const element = container.querySelector(PROMPT_INPUT_SELECTOR);
  if (!(element instanceof HTMLTextAreaElement)) {
    throw new Error("没有找到提示词输入框");
  }
  return element;
}

/** 找那个真的去要字节的元素（img / video / audio）。 */
function mediaElement(container: HTMLElement): Element | null {
  return container.querySelector("img, video, audio");
}

describe("MediaNode：真卡片", () => {
  it("image 节点渲染 <img>，src 就是 /files/<编码路径>（serveFile 同款路径）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({ type: "image", data: { name: "一张图", path: "media/a b.png" } })}
      />,
    );
    const image = container.querySelector("img");
    expect(image).not.toBeNull();
    expect(image?.getAttribute("src")).toBe(mediaFileUrl("media/a b.png"));
    expect(screen.getByText("一张图")).toBeInTheDocument();
  });

  it("video 节点渲染 <video controls>，src 走**画布播放**那条口（A8 订正）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "一段视频", path: "media/b.mp4" } })} />,
    );
    const video = container.querySelector("video");
    expect(video).not.toBeNull();
    // ⚑ 2026-10-11 夜班 A8 订正（纪律 #35 划掉不删）：本行原断言 `mediaFileUrl("media/b.mp4")`
    // ——视频直接吃原始字节。现在视频卡与**画布视频卡**同路（`resolveVideoPlaybackUrl(slotUrl)`，
    //），于是长视频拿到转码流而不是原始文件。
    expect(video?.getAttribute("src")).toBe(videoPlaybackUrl("media/b.mp4"));
    expect(video?.getAttribute("src")).not.toBe(mediaFileUrl("media/b.mp4"));
    expect(video?.hasAttribute("controls")).toBe(true);
    // 封面走视频/音频缩略图口；宽度固定 480
    // （`MediaNode.tsx` 的 `VIDEO_POSTER_THUMBNAIL_WIDTH`，经 `thumbnailUrl` 第 4 参追加 `?w=`）。
    expect(video?.getAttribute("poster")).toBe(
      thumbnailUrl("media/b.mp4", undefined, null, 480),
    );
  });

  // ★ 用户令（2026-10-30）：「音频卡：波形撑满卡面＋**播放/暂停钮可直接听**」——
  // 播放机械换成卡面一枚真按钮切隐藏 `<audio>` 的 play/pause（不再是一排原生 controls
  // 压着波形）。真 element 与 src 仍钉住（按钮背后必须是真播放器）。
  it("audio 节点渲染隐藏的 <audio>（真 src）＋ 卡面播放/暂停钮", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "audio", data: { name: "一段音频", path: "media/c.mp3" } })} />,
    );
    const audio = container.querySelector("audio");
    expect(audio).not.toBeNull();
    expect(audio?.getAttribute("src")).toBe(mediaFileUrl("media/c.mp3"));
    // 原生 controls 撤掉（波形才是第一眼）；播放由卡面那枚钮驱动。
    expect(audio?.hasAttribute("controls")).toBe(false);
    const toggle = screen.getByTestId("media-node-audio-toggle");
    expect(toggle.getAttribute("aria-label")).toBe("播放");
    // jsdom 不实现 play（会抛）——本用例只钉"按钮真的打到播放器"。
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(async () => {});
    fireEvent.click(toggle);
    expect(play).toHaveBeenCalledTimes(1);
    play.mockRestore();
  });

  // ⚑ 2026-10-11 夜班 A8：本用例原题写「file 节点**不发请求**」——**那句话现在不成立**
  //（file 卡多了文本降级路径那一条请求，见 `MediaNode.preview.test.tsx`）。这里只留
  //「没有可内联的媒体元素」这半（标题随之改名，纪律 #35）。
  it("file 节点**没有可内联的媒体元素**——只显示 name / path", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "file", data: { name: "一个文件", path: "docs/a.pdf" } })} />,
    );
    expect(mediaElement(container)).toBeNull();
    expect(screen.getByText("一个文件")).toBeInTheDocument();
    expect(screen.getByText("docs/a.pdf")).toBeInTheDocument();
  });

  it("h3_t2v 视频任务卡上有参数 chip（aspect_ratio 第一笔）", async () => {
    // P-461-B：参数区等清单行（schema 可能就在行里）——这里注入空清单，
    // 行到后 schema 不可用 ⇒ 回落旧表（本用例钉的是那条兜底路径）。
    render(
      <NodeDataWriteProvider value={vi.fn(() => true)}>
        <WorkflowListProvider value={async () => []}>
          <ReactFlowProvider>
            <MediaNode
              {...nodeProps({
                id: "task-1",
                type: "video",
                data: { model_id: "h3_t2v", prompt: "x" },
              })}
            />
          </ReactFlowProvider>
        </WorkflowListProvider>
      </NodeDataWriteProvider>,
    );
    openMediaDetail();
    await waitFor(() =>
      expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toBeInTheDocument(),
    );
  });

  // ── P-319（2026-11-05 用户拍 B 案）：参数控件只进「详细编辑」，卡面不放 ──
  // seed／steps／cfg 全在窗里（seed 直接可见、steps/cfg 收「高级」）；卡面只展示。
  // 这条钉的是**宿主路径**：`CardParamsControl` 只能是 `MediaDetailDialog` 的
  // children，窗关着时连挂载都没有（不是 CSS 藏起来）。
  it("P-319：窗关着 ⇒ 卡面没有参数区；打开详细编辑 ⇒ 参数区在窗内容里", async () => {
    render(
      <NodeDataWriteProvider value={vi.fn(() => true)}>
        <WorkflowListProvider value={async () => []}>
          <ReactFlowProvider>
            <MediaNode
              {...nodeProps({
                id: "p319",
                type: "video",
                data: { model_id: "flashvsr_upscale", prompt: "x" },
              })}
            />
          </ReactFlowProvider>
        </WorkflowListProvider>
      </NodeDataWriteProvider>,
    );
    expect(screen.queryByTestId(CARD_PARAMS_CHIP_TESTID)).toBeNull();
    expect(openMediaDetail()).toBe(true);
    // P-461-B：行到之前是骨架（flashvsr 行没有 schema ⇒ 行到后回落旧表）。
    await waitFor(() =>
      expect(screen.getByTestId(CARD_PARAMS_CHIP_TESTID)).toBeInTheDocument(),
    );
  });
});

describe("MediaNode：加载态与失败态（不许静默空白）", () => {
  it("加载中显示占位文案，不是空白", () => {
    renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    expect(screen.getByText("加载中…")).toBeInTheDocument();
  });

  it("加载成功：占位文案退场", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.load(container.querySelector("img") as Element);
    expect(screen.queryByText("加载中…")).toBeNull();
    expect(screen.queryByText(/加载失败/)).toBeNull();
  });

  it("★ 失败态：onError 之后显示失败文案 + 路径（这条断言就是「别静默空白」本身）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/missing.png" } })} />,
    );
    fireEvent.error(container.querySelector("img") as Element);
    expect(screen.getByText(/加载失败/)).toBeInTheDocument();
    // 路径要留着——它就是排障的入口（文件服务没起、路径打错、越界被拒都靠它分辨）。
    expect(screen.getByText("media/missing.png")).toBeInTheDocument();
  });

  it("失败之后**不再**留着那个坏掉的 img（否则浏览器会一直重试/留破图）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    fireEvent.error(container.querySelector("video") as Element);
    expect(mediaElement(container)).toBeNull();
    expect(screen.getByText(/加载失败/)).toBeInTheDocument();
  });

  it("path 缺失：不发请求，直接说清缺什么（不是空白、也不是一个 src='' 的破图）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "没有路径" } })} />,
    );
    expect(mediaElement(container)).toBeNull();
    expect(screen.getByText("没有路径")).toBeInTheDocument();
    expect(screen.getByText(/路径缺失/)).toBeInTheDocument();
  });

  it("path 是空串与缺失同一格（`@IsNotEmpty` 那侧也放不过空）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "空路径", path: "" } })} />,
    );
    expect(mediaElement(container)).toBeNull();
    expect(screen.getByText(/路径缺失/)).toBeInTheDocument();
  });

  it("★ P-359：isEmpty 空白卡（用户故意建的空卡）⇒ 空卡脸，不画成「路径缺失」错误脸", () => {
    // 判据来自 P-359 的建卡模型：空卡是**用户建出来的**，不是"文件丢了"——
    // 画成"文件不在工作区里：重新导入"是假话。isEmpty 是节点顶层哨兵
    // （`generation_task_card.py` 的模块头第 3 条），不是 `data.isEmpty`；
    // NodeProps 不传自定义顶层字段 ⇒ 必须从 store 读（所以这里把节点种进 store）。
    const storedNode: CanvasFlowNode = {
      id: "m1",
      type: "image",
      position: { x: 0, y: 0 },
      positions: { workflow: { x: 0, y: 0 } },
      isEmpty: true,
      data: { name: "空白图片卡" },
    };
    const { container } = renderNodeWithStoredNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "空白图片卡" } })} />,
      storedNode,
    );
    expect(mediaElement(container)).toBeNull();
    expect(container.querySelector('[data-testid="media-node-face-empty"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="media-node-face-missing-path"]')).toBeNull();
    expect(screen.getByText("空白卡")).toBeInTheDocument();
    expect(screen.queryByText(/路径缺失/)).not.toBeInTheDocument();
  });

  it("★ P-359 边界：生成任务卡**也带** isEmpty ⇒ 仍是「还没生成」那张脸，不是「空白卡」", () => {
    // 后端的建卡构造器给任务卡写 `isEmpty: true`（`generation_task_card.py` 的
    // `{…, isEmpty: True}`）——所以"isEmpty"本身不足以认"用户建的空卡"；
    // 还要没有工作流身份（`model_id`/`currentWorkflow*` 全空）。认错就把 P-275 的
    // 空态指引（"写提示词后点生成"）换掉，是回归。
    const storedNode: CanvasFlowNode = {
      id: "m1",
      type: "video",
      position: { x: 0, y: 0 },
      positions: { workflow: { x: 0, y: 0 } },
      isEmpty: true,
      data: { name: "片卡", model_id: "h3_t2v" },
    };
    const { container } = renderNodeWithStoredNode(
      <MediaNode
        {...nodeProps({ type: "video", data: { name: "片卡", model_id: "h3_t2v" } })}
      />,
      storedNode,
    );
    const face = container.querySelector('[data-testid="media-node-face-idle"]');
    expect(face).not.toBeNull();
    expect(face?.textContent).toContain("还没生成");
    expect(container.querySelector('[data-testid="media-node-face-empty"]')).toBeNull();
    expect(screen.queryByText("空白卡")).not.toBeInTheDocument();
  });

  it("name 缺失时回落到该类型的默认名（图片/视频/音频；file 仍是「媒体」）", () => {
    const image = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { path: "media/a.png" } })} />,
    );
    expect(screen.getByText("图片")).toBeInTheDocument();
    image.unmount();
    const audio = renderNode(
      <MediaNode {...nodeProps({ id: "a1", type: "audio", data: { path: "media/a.mp3" } })} />,
    );
    expect(screen.getByText("音频")).toBeInTheDocument();
    audio.unmount();
    renderNode(
      <MediaNode {...nodeProps({ id: "f1", type: "file", data: { path: "media/a.bin" } })} />,
    );
    expect(screen.getByText("媒体")).toBeInTheDocument();
  });
});

// ── 提示词块（2026-09-29 前端两格·包二）───────────────────────────────
//
// 本仓是节点上的 popover：标题 `canvas.prompt`、控件 Tiptap `RichPromptInput`、
// 输入框埋点 `popover.prompt-input`（**全是转述**——`压缩归档` 是打包产物，
// 锚见 《前端两格-路线调研》（2026-09-29，内部文档） §一.2）。本版只做最小可用：
// 纯 `<textarea>` ＋ 「保存」，**不引 Tiptap、无 `@` 引用、无字数上限、无 copy / 字号**。
//
// 这一组钉的是**节点这一头**：块画不画、读回什么、点保存往那一口送什么、
// 没存上时出不出声。写的另一半（真文档 → 真落盘 file）在 `MediaNode.prompt.test.tsx`。

describe("MediaNode：提示词块（最小可用版）", () => {
  it("没接写入口 ⇒ 整个块不画（降级，不是撒谎：不做一个点不动的编辑框）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );

    expect(container.querySelector(PROMPT_INPUT_SELECTOR)).toBeNull();
    expect(container.querySelector(PROMPT_SAVE_SELECTOR)).toBeNull();
    // 分区小标题「提示词」是窗的骨架（用户令 2026-10-30 的分区），它照画；
    // 「降级不是撒谎」钉的是**编辑框与保存钮**不画（上面两条），不是标题不出现。
    expect(screen.getByText("提示词")).toBeInTheDocument();
  });

  it("接了写入口 ＋ 节点上有存过的 prompt ⇒ textarea 显示的是**存过**的那份（读回）", () => {
    const { container } = renderNodeWithWrite(
      <MediaNode
        {...nodeProps({
          type: "image",
          data: { name: "图", path: "media/a.png", prompt: "存过的提示词" },
        })}
      />,
      vi.fn<UpdateNodeDataFn>(() => true),
    );

    expect(promptInput(container).value).toBe("存过的提示词");
    expect(screen.getByText("提示词")).toBeInTheDocument();
    expect(screen.getByText("保存")).toBeInTheDocument();
  });

  it("文档里那一格变了（外面改了它）⇒ 草稿跟着走；**没变**的那次重渲染不许动草稿", () => {
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const card = (prompt: string) => (
      <NodeDataWriteProvider value={updateNodeData}>
        <ReactFlowProvider>
          <MediaNode
            {...nodeProps({
              id: "m7",
              type: "image",
              data: { name: "图", path: "media/a.png", prompt },
            })}
          />
        </ReactFlowProvider>
      </NodeDataWriteProvider>
    );
    const { rerender } = render(card("文档里那份"));
    // 提示词块在「详细编辑」窗里（Radix Portal 挂 body）——打开它再查。
    openMediaDetail();
    const container = document.body;
    expect(promptInput(container).value).toBe("文档里那份");

    // 用户动过笔（还没保存）——这时候别人来一次重渲染（数据没变），半截字不许被冲掉。
    fireEvent.change(promptInput(container), { target: { value: "我正在打的半截字" } });
    rerender(card("文档里那份"));
    expect(promptInput(container).value).toBe("我正在打的半截字");

    // 文档里那一格**真变了** ⇒ 草稿跟着走（"存过的那一份"要看得见，判据②同一族）。
    rerender(card("外面改过的"));
    expect(promptInput(container).value).toBe("外面改过的");

    // 对齐草稿不是一次写：那一口一次都不该被叫（落点只在「保存」那一下）。
    expect(updateNodeData).not.toHaveBeenCalled();
  });

  it("★ 打字 ＋ 点「保存」⇒ 那一口收到 (节点 id, { prompt: 打的字 })，并说出「内容已经写进节点」", () => {
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const { container } = renderNodeWithWrite(
      <MediaNode
        {...nodeProps({ id: "m7", type: "image", data: { name: "图", path: "media/a.png" } })}
      />,
      updateNodeData,
    );

    fireEvent.change(promptInput(container), { target: { value: "落日下的旧书店" } });
    // 只打字**不落盘**：落点在「保存」那一下（派发简报 §一.2 点的是 textarea ＋ 保存）。
    expect(updateNodeData).not.toHaveBeenCalled();

    fireEvent.click(container.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);

    expect(updateNodeData).toHaveBeenCalledTimes(1);
    expect(updateNodeData).toHaveBeenCalledWith("m7", { prompt: "落日下的旧书店" });
    const note = container.querySelector(PROMPT_NOTE_SELECTOR);
    expect(note?.getAttribute("role")).toBe("status");
    expect(note?.textContent).toContain("内容已经写进节点");
  });

  it("那一口回 false（画布上没这个节点）⇒ 出声：role=alert 且说没存上（不静默）", () => {
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => false);
    const { container } = renderNodeWithWrite(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
      updateNodeData,
    );

    fireEvent.change(promptInput(container), { target: { value: "写点什么" } });
    fireEvent.click(container.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);

    const note = container.querySelector(PROMPT_NOTE_SELECTOR);
    expect(note?.getAttribute("role")).toBe("alert");
    expect(note?.textContent).toContain("没能保存");
  });

  it("清空 ＋ 保存 ⇒ 空串照送（那是把提示词删干净，不是没改）", () => {
    const updateNodeData = vi.fn<UpdateNodeDataFn>(() => true);
    const { container } = renderNodeWithWrite(
      <MediaNode
        {...nodeProps({
          type: "image",
          data: { name: "图", path: "media/a.png", prompt: "原来有字" },
        })}
      />,
      updateNodeData,
    );

    fireEvent.change(promptInput(container), { target: { value: "" } });
    fireEvent.click(container.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);

    expect(updateNodeData).toHaveBeenCalledWith("m1", { prompt: "" });
  });

  it("又动笔 ⇒ 上一次那句「内容已经写进节点」退场（留着就是一句过期的实话）", () => {
    const { container } = renderNodeWithWrite(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
      vi.fn<UpdateNodeDataFn>(() => true),
    );

    fireEvent.change(promptInput(container), { target: { value: "第一稿" } });
    fireEvent.click(container.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);
    expect(container.querySelector(PROMPT_NOTE_SELECTOR)).not.toBeNull();

    fireEvent.change(promptInput(container), { target: { value: "第二稿" } });
    expect(container.querySelector(PROMPT_NOTE_SELECTOR)).toBeNull();
  });
});
