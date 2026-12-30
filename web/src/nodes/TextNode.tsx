/** 文本节点卡片。
 *
 * 卡面只渲染标题与正文的只读预览；编辑在独立的居中对话框里进行。三个入口——
 * 双击卡体、空态里的「自己编写内容」、选中后的「编辑文本」——共用同一条动作链：
 * 先确认有可编辑的正文且已读完，再开窗。
 *
 * 正文读写经由注入的 `TextContentClient`：
 * - 进卡按节点 id 读盘；读完之前编辑入口关闭，避免以空正文覆盖盘上的文件；
 * - 编辑中的正文先进组件 state，卡片预览实时跟随；
 * - 落盘前与最近一次读到的盘上正文比对，同值不重发；
 * - 关窗时补写最后一次未落盘的正文，写失败被吞掉（关窗不是重试面）。
 *
 * 节点 `data` 只读：`path` 是正文的文件身份，`textRevision` 参与重读依赖，
 * `name` 供卡头标题与预览兜底。正文本身不写回 `data`。
 *
 * 未命名文本资产会带 `untitled.md` 形态的盘上占位名；占位名不是用户起的标题，
 * 卡头统一回落为「文本」，且只在显示层判断，`data.name` 不动。
 */

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { FileText, PencilLine } from "lucide-react";
import { Button } from "../components/ui/button";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { isPlainTextPath } from "../editor/textEditorMode";
import { useTextContentClient, type TextContentClient } from "../editor/textContentApi";
import { TextFullscreen } from "../editor/TextFullscreen";
import { TextPreview } from "./TextPreview";
import { NodeTagLabels, useNodeTags } from "../tags/NodeTagLabels";
import { NodeTitleRename } from "./NodeTitleRename";

/** 卡头缺省标题。 */
export const TEXT_NODE_FALLBACK_TITLE = "文本";

/** 后端给未命名文本资产派生的盘上名形态（含撞名追加的 `(1)`、`(2)`…）。 */
const PLACEHOLDER_ASSET_STEM = /^untitled(\s*\(\d+\))?$/i;
const MARKDOWN_SUFFIX = ".md";

/** 编辑入口不可用时的两个原因（按钮 title 用）。 */
const EDIT_BLOCKED_NO_FILE = "这段文本还没有盘上文件，暂时不能编辑";
const EDIT_BLOCKED_READING = "正文还在读取中，稍后再试";

function withoutMarkdownSuffix(name: string): string {
  if (!name.toLowerCase().endsWith(MARKDOWN_SUFFIX)) return name;
  return name.slice(0, name.length - MARKDOWN_SUFFIX.length);
}

/** 卡头标题：无名或占位盘上名 → 「文本」，其余按修剪后的名字显示。 */
export function textNodeTitleOf(rawName: unknown): string {
  if (typeof rawName !== "string") return TEXT_NODE_FALLBACK_TITLE;
  const displayName = rawName.trim();
  if (displayName.length === 0) return TEXT_NODE_FALLBACK_TITLE;
  const stem = withoutMarkdownSuffix(displayName).trim();
  return PLACEHOLDER_ASSET_STEM.test(stem) ? TEXT_NODE_FALLBACK_TITLE : displayName;
}

/** 正文是否为空：空白与换行都算空（新建节点的正文就是换行）。 */
export function isBlankTextContent(markdown: string): boolean {
  return markdown.trim().length === 0;
}

/** 编辑内容是否就绪。
 *
 * 有 `path` 时要求已读完且读的就是当前文件；没有 `path` 时要求确认过"没有文件"
 * （`loadedPath === null`）。读盘途中放行会让编辑器以空正文为初始值。
 */
export function isTextEditorContentReady(
  loaded: boolean,
  currentPath: string | undefined,
  loadedPath: string | null,
): boolean {
  if (!loaded) return false;
  return currentPath === undefined ? loadedPath === null : loadedPath === currentPath;
}

interface TextNodeDataView {
  textPath: string | undefined;
  textRevision: unknown;
}

/** 从节点数据里取正文身份：空串与缺席同义。 */
function readTextNodeData(data: Record<string, unknown> | undefined): TextNodeDataView {
  const pathCandidate = data?.path;
  const textPath =
    typeof pathCandidate === "string" && pathCandidate.length > 0 ? pathCandidate : undefined;
  return { textPath, textRevision: data?.textRevision };
}

// ── 读盘状态机 ────────────────────────────────────────────────────────
// `waiting`：首帧，尚未开始读（等价于"未加载"）；`reading`：请求在途；
// `settled`：已给出结论（读成功或失败都算），`sourcePath` 记录读的是哪份文件。

type ContentPhase = "waiting" | "reading" | "settled";

interface ContentLoadState {
  phase: ContentPhase;
  sourcePath: string | null;
}

type ContentLoadEvent =
  | { kind: "begin" }
  | { kind: "no-source" }
  | { kind: "finish"; sourcePath: string };

const INITIAL_CONTENT_LOAD: ContentLoadState = { phase: "waiting", sourcePath: null };

function reduceContentLoad(state: ContentLoadState, event: ContentLoadEvent): ContentLoadState {
  switch (event.kind) {
    case "begin":
      return { phase: "reading", sourcePath: null };
    case "no-source":
      return { phase: "settled", sourcePath: null };
    case "finish":
      return { phase: "settled", sourcePath: event.sourcePath };
    default:
      return state;
  }
}

interface TextNodeContentState {
  markdown: string;
  loaded: boolean;
  contentReady: boolean;
  persistDraft: (nextMarkdown: string) => Promise<void>;
}

function hasNoBackingFile(textPath: string | undefined): boolean {
  return textPath === undefined;
}

function matchesServerBaseline(baseline: string | null, content: string): boolean {
  return baseline !== null && content === baseline;
}

/** 正文的读盘与草稿落盘。 */
function useBackedTextContent(
  nodeId: string,
  textPath: string | undefined,
  textRevision: unknown,
  client: TextContentClient,
): TextNodeContentState {
  const [markdown, setMarkdown] = useState("");
  const [loadState, dispatchLoad] = useReducer(reduceContentLoad, INITIAL_CONTENT_LOAD);
  // 最近一次读到的盘上正文；写盘前用来跳过同值写入。
  const baselineRef = useRef<string | null>(null);
  // 请求序号：每次读盘领一个号，只有最新的号能把结果写回 state。
  const requestSequenceRef = useRef(0);

  useEffect(() => {
    const requestId = requestSequenceRef.current + 1;
    requestSequenceRef.current = requestId;
    const requestIsCurrent = (): boolean => requestSequenceRef.current === requestId;

    if (textPath === undefined) {
      dispatchLoad({ kind: "no-source" });
    } else {
      dispatchLoad({ kind: "begin" });
      const finishLoading = (): void => {
        dispatchLoad({ kind: "finish", sourcePath: textPath });
      };
      client.loadTextContent(nodeId).then(
        (content) => {
          if (!requestIsCurrent()) return;
          baselineRef.current = content;
          setMarkdown(content);
          finishLoading();
        },
        () => {
          // 读失败也结束等待，避免卡在"读取中"；正文按空预览显示。
          if (requestIsCurrent()) finishLoading();
        },
      );
    }

    return () => {
      // 卸载或依赖变更时让在途结果过期。
      if (requestIsCurrent()) requestSequenceRef.current += 1;
    };
  }, [client, nodeId, textPath, textRevision]);

  const saveToServer = useCallback(
    (content: string): Promise<void> => {
      const pendingWrite = client.saveTextContent(nodeId, content);
      return pendingWrite.then(() => {
        baselineRef.current = content;
      });
    },
    [client, nodeId],
  );

  const persistDraft = useCallback(
    (nextMarkdown: string): Promise<void> => {
      // 先更新组件 state，卡片预览不用等落盘。
      setMarkdown((previous) => (previous === nextMarkdown ? previous : nextMarkdown));
      const baseline = baselineRef.current;
      if (hasNoBackingFile(textPath) || matchesServerBaseline(baseline, nextMarkdown)) {
        return Promise.resolve();
      }
      return saveToServer(nextMarkdown);
    },
    [saveToServer, textPath],
  );

  const loaded = loadState.phase === "settled";
  return {
    markdown,
    loaded,
    contentReady: isTextEditorContentReady(loaded, textPath, loadState.sourcePath),
    persistDraft,
  };
}

/** 编辑入口被什么挡住；没有阻塞时返回 null。 */
function editBlockedReason(textPath: string | undefined, contentReady: boolean): string | null {
  if (textPath === undefined) return EDIT_BLOCKED_NO_FILE;
  if (!contentReady) return EDIT_BLOCKED_READING;
  return null;
}

/** 双击卡体时先拦下画布的缩放手势。 */
function swallowCanvasDoubleClick(event: React.MouseEvent<HTMLDivElement>): void {
  event.stopPropagation();
}

interface TextNodeEditorActions {
  editorOpen: boolean;
  blockedReason: string | null;
  requestEdit(): void;
  handleDoubleClick(event: React.MouseEvent<HTMLDivElement>): void;
  finishEditing(nextMarkdown?: string): void;
}

/** 编辑窗的开关与入口动作。 */
function useTextNodeEditor(
  textPath: string | undefined,
  contentReady: boolean,
  persistDraft: (nextMarkdown: string) => Promise<void>,
): TextNodeEditorActions {
  const [editorOpen, setEditorOpen] = useState(false);

  const requestEdit = useCallback((): void => {
    // 两个闸：没有盘上文件，或正文还没读完，都不开窗。
    if (textPath === undefined || !contentReady) return;
    setEditorOpen(true);
  }, [contentReady, textPath]);

  const handleDoubleClick = useCallback(
    (event: React.MouseEvent<HTMLDivElement>): void => {
      swallowCanvasDoubleClick(event);
      requestEdit();
    },
    [requestEdit],
  );

  const finishEditing = useCallback(
    (nextMarkdown?: string): void => {
      setEditorOpen(false);
      if (nextMarkdown === undefined) return;
      const pendingSave = persistDraft(nextMarkdown);
      // 关窗路径的写失败被吞掉：编辑态已退出，不回滚、不弹错。
      pendingSave.catch(() => undefined);
    },
    [persistDraft],
  );

  return {
    editorOpen,
    blockedReason: editBlockedReason(textPath, contentReady),
    requestEdit,
    handleDoubleClick,
    finishEditing,
  };
}

const CARD_BASE_CLASS =
  "relative flex h-full w-full min-w-[140px] flex-col rounded-xl border bg-card text-card-foreground shadow-sm transition-[border-color,box-shadow] duration-150";
const CARD_SELECTED_CLASS = "border-accent ring-1 ring-accent";
const CARD_IDLE_CLASS = "border-border hover:border-muted-foreground/40";

function cardClassName(selected: boolean): string {
  return `${CARD_BASE_CLASS} ${selected ? CARD_SELECTED_CLASS : CARD_IDLE_CLASS}`;
}

/** 选中后的浮动工具条：贴卡顶居中，只承担「编辑文本」一个入口。 */
function TextNodeEditToolbar({
  blockedReason,
  onEdit,
}: {
  blockedReason: string | null;
  onEdit(): void;
}) {
  return (
    <div
      className="nodrag nopan absolute -top-8 left-1/2 z-10 flex -translate-x-1/2 items-center gap-0.5 rounded-lg border border-border bg-popover p-0.5 shadow-pop"
      data-testid="canvas-text-node-toolbar"
    >
      <Button
        type="button"
        variant="ghost"
        size="sm"
        data-action-ui-id="canvas-text-edit"
        onClick={onEdit}
        disabled={blockedReason !== null}
        title={blockedReason ?? undefined}
      >
        <PencilLine aria-hidden="true" />
        编辑文本
      </Button>
    </div>
  );
}

/** 空正文引导：说明可以自己写，也说明助手能读写这段文本。 */
function TextNodeEmptyState({
  blockedReason,
  onWriteOwn,
}: {
  blockedReason: string | null;
  onWriteOwn(): void;
}) {
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-3"
      data-testid="canvas-text-node-empty"
    >
      <FileText aria-hidden="true" className="size-6 text-muted-foreground/50" />
      <div className="flex w-full max-w-[220px] flex-col gap-1.5">
        <p className="m-0 px-1 text-[11px] text-muted-foreground">试试：</p>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-action-ui-id="canvas.text-quick-write"
          onClick={onWriteOwn}
          disabled={blockedReason !== null}
          title={blockedReason ?? undefined}
          className="h-auto w-full justify-start gap-2 px-2 py-1.5 text-left text-[12px] font-normal"
        >
          <PencilLine aria-hidden="true" />
          自己编写内容
        </Button>
        <p className="m-0 px-1 pt-0.5 text-[11px] leading-snug text-muted-foreground">
          画布助手可以读取并改写这段文本。
        </p>
      </div>
    </div>
  );
}

export function TextNode({ id, data, selected }: NodeProps<CanvasFlowNode>) {
  const client = useTextContentClient();
  // 标签胶囊：资产标签经节点 id 解析，与媒体卡共用同一条链。
  const tags = useNodeTags(id, data as Record<string, unknown> | undefined);
  const title = textNodeTitleOf(data?.name);
  const { textPath, textRevision } = readTextNodeData(data);
  const plain = isPlainTextPath(textPath);

  const content = useBackedTextContent(id, textPath, textRevision, client);
  const editor = useTextNodeEditor(textPath, content.contentReady, content.persistDraft);

  const body =
    content.loaded && isBlankTextContent(content.markdown) ? (
      <TextNodeEmptyState blockedReason={editor.blockedReason} onWriteOwn={editor.requestEdit} />
    ) : (
      <TextPreview markdown={content.markdown} plain={plain} fallback={title} />
    );

  return (
    // 卡片皮：卡底 + 发丝边 + 卡片圆角 + 微阴影；选中态用橙色信号（边框 + ring）。
    // 不裁切（overflow-hidden）：节点两侧的连接点是半出圆点，裁掉只会剩残角。
    // `relative` 给选中浮条提供定位包含块。
    <div className={cardClassName(selected)} data-testid="canvas-text-node">
      {selected ? (
        <TextNodeEditToolbar blockedReason={editor.blockedReason} onEdit={editor.requestEdit} />
      ) : null}
      {/* 头部：标题（可双击改名）＋ 标签槽；`data-has-color-tag` 是低倍隐藏头部的样式钩子。 */}
      <div
        className="flex flex-none items-center gap-[7px] px-[11px] pt-[9px] pb-[7px]"
        data-has-color-tag={tags.length > 0 ? "true" : "false"}
      >
        <NodeTitleRename nodeId={id} title={title} fallbackTitle={TEXT_NODE_FALLBACK_TITLE} />
        <NodeTagLabels tags={tags} />
      </div>
      <div
        className="min-h-0 flex-1 overflow-hidden px-[11px] pb-[10px]"
        data-testid="canvas-text-node-body"
        onDoubleClick={editor.handleDoubleClick}
      >
        {body}
      </div>
      <Handle type="target" position={Position.Left} />
      <Handle type="source" position={Position.Right} />
      {editor.editorOpen ? (
        <TextFullscreen
          initialMarkdown={content.markdown}
          onClose={editor.finishEditing}
          onDraftChange={content.persistDraft}
          plain={plain}
          // 版本面板的身份：文件路径与节点 id 透传给编辑器，本层不做版本逻辑。
          documentPath={textPath}
          nodeId={id}
        />
      ) : null}
    </div>
  );
}
