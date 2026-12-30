/** 表格节点卡 —— `TableNodeInner`的对应实现。
 *
 * 记录在案：`registerDefaultNodes.ts` 文件头那段写着"将来做表格卡时**注册一张自己的卡**，
 * 不进 `MediaNode`"——**本文件就是那个"将来"**（B4 补位包定案）。
 *
 * ## `data` 只读三键（照后端口径）
 *
 * | 键 | 谁写 | 本仓怎么用 |
 * |---|---|---|
 * | `tablePath` | 建表那一支（`canvas/table_node.py` 的 `build_table_node` 里 `data = {"tablePath": …}`） | **正文的文件身份**：`.stardust/tables/<id>.htable`，读它才有列/行 |
 * | `title` | 同上（`build_table_node` 里 `trim_text` 真值判——空串/空白**不写这个键**） | 卡头标题；缺省＝`未命名表格`（`canvas.table.untitled`，zh 在） |
 * | `tableRevision` | 服务端广播（瞬时，`TRANSIENT_DATA_KEYS`，不落盘） | 进重读 effect 的依赖——外部改表后卡面刷新 |
 *
 * ⚠️ **表格没有资产行**（见 `table_node.py` 模块 docstring 的「表格与文本的结构性分野」段）：`data` 里**没有 `assetId`**，
 * 所以这张卡不走资产的图/名/大小那一套——它的正文在盘上那个 `.htable` 里。
 *
 * ⚠️ **产品边界（P-269 定案）**：表格是文档节点，不参与资产标签（无 `assetId`，不碰 vault）
 * ——卡头不挂 `NodeTagLabels`，标签链的读/写/摘以资产行为闸。
 *
 * ## 正文怎么读 / 怎么写（本仓的读写面）
 *
 * `.htable` 是 JSON（`{version, columns[], rows[]}`，`table_node.py` 的
 * `create_empty_document`）。读走 **I 族那条内容口** `GET /api/files/content?path=`
 * （`files_read.py` 的 `file_content`），写走同一族的 `PUT /api/files/content`（`file_writes.py:556`）
 * ——后者带 `{path, content}` 白名单 DTO，落盘字节按后端同形的
 * `JSON.stringify(doc, null, 2)`（`serialize_table_document`）。
 * Why 用这两条口而不是另封装一套读写：
 * 客户端在 `web/src/files/filesApi.ts`，与本卡共用。
 *
 * ## 对应的形态与未做的（P-269 改钉）
 *
 * | 形态 | 本仓 |
 * |---|---|
 * | 卡壳 + 卡头（田字格图标 + 标题） | ✅ 对应（`data-action-ui-id="canvas.table-node"` 不变） |
 * | 卡面预览＝表头 + 行 + 溢出小字 | ✅ 只读那一半（列标题 + 行；溢出提示） |
 * | 左右 `Handle`（可连线） | ✅ 已补（P-269「表格能被连线」） |
 * | 选中浮条「全屏编辑」 | ✅ 已补（「加入对话」没有宿主，记录未做） |
 * | 双击 → 大浮层编辑器 | ✅ 已补（`TableEditor.tsx`） |
 * | 全屏编辑器：列增删改、行增删、单元格编辑、列改名 | ✅ 最小可改面 |
 * | 筛选 / 行高 / 附件列 / 撤销重做 / 行拖拽 / 列宽拖拽 / 选中行批量删 | ❌ 未做（各自需要独立状态面/后端面），已记录在案 |
 * | 缩放下限＝默认尺寸 | ❌ 没做（画布侧的 resize 框另有归属） |
 *
 * ## P-321（e1 复核 P-268/269 时立）：外部 revision × 本地未落盘改动
 *
 * `tableRevision` 前进＝盘上被别处改过。若本地还有未落盘改动（`latestContentRef`
 * 与盘上基线不同），**既不套用盘上版本、也不发本地版本**：抓一份盘上快照挂冲突提示，
 * 由用户显式选「保留我的改动（覆盖盘上）」或「用盘上的版本（丢弃我的改动）」。
 * 冲突未决期间：防抖不排、`flushSave()` 不发（**关掉编辑器也不写**，提示留在卡面）——
 * 两边的改动都不被静默覆盖。重读即 `setDocument(server)` 并把
 * `latestContentRef` 清空的取法是**数据丢失**，已由 `TableNode.test.tsx` 的 P-321 组钉住
 * （含"关闭时也不写"那一格，并做过变异验证）。
 *
 * ⚠️ 这是**本仓加法**（重读行为没有冲突 UI 对应物）：数据安全优先，
 * 出处＝e1 的 P-321 判据（外部 revision 前进＋本地未落盘 ⇒ 不许静默覆盖）。
 * 未覆盖的一格：本地写盘**在飞**时外部 revision 前进——已发出的 PUT 撤不回，
 * 快照可能先于它到达；该窗口记录为未闭合，不谎称已解。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Maximize2 } from "lucide-react";

import { Button } from "../components/ui/button";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { createFilesClient } from "../files/filesApi";
import { TableEditor, type TableSaveState } from "./TableEditor";
import { NodeTitleRename } from "./NodeTitleRename";
import {
  cellTextOf,
  parseTableDocument,
  serializeTableDocument,
  visibleTableColumns,
  type TableDocument,
} from "./tableDocument";

// 纯件从本模块**直接转出**：`TableNode.test.tsx` 与消费方都从这里取，
// 实现搬进 `tableDocument.ts`（编辑器与卡面共用的同一份变换），导出面不变。
export {
  cellTextOf,
  parseTableDocument,
  serializeTableDocument,
  visibleTableColumns,
  type TableColumn,
  type TableDocument,
  type TableRow,
} from "./tableDocument";

/** 标题缺省（`canvas.table.untitled`，zh）。 */
export const TABLE_NODE_UNTITLED = "无标题表格";

/** 卡面默认尺寸（`TABLE_CARD_DEFAULT_SIZE = 350×200`）。 */
export const TABLE_CARD_DEFAULT_SIZE = { width: 350, height: 200 } as const;

/** 卡面最多画几行（按卡高算可见行数，超出在 footer 写"还有 N 行"，
 *）。本文件按**固定行数**近似——卡高在画布上可变，
 *  等真做按高度算时再改（记录）。 */
export const TABLE_PREVIEW_MAX_ROWS = 5;

/** 编辑后的落盘防抖。取值与文本草稿同档（`DRAFT_SAVE_DEBOUNCE_MS` 是 800ms 那套；
 *  表格改动是结构性的、频率更低，取稍短一档 600ms 让"改完就看到已保存"）。 */
export const TABLE_SAVE_DEBOUNCE_MS = 600;

/** 页面离开事件（P-418）。用 `pagehide` 而不是 `beforeunload`：硬刷新、关页、进 bfcache
 *  三条路它都发，且不需要返回值、不弹浏览器的"确认离开"提示。 */
const TABLE_EXIT_FLUSH_EVENT = "pagehide";

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** P-321：外部 revision 前进、而本地还有未落盘改动时抓到的**盘上快照**。
 *  不套用它、也不丢本地——挂提示让用户显式选出口（两边的改动都不静默覆盖）。 */
interface TableConflictSnapshot {
  serverDocument: TableDocument;
  serverSerialized: string;
}

export function tableNodeDataOf(data: Record<string, unknown> | undefined): {
  tablePath: string | null;
  title: string;
} {
  const rawPath = data?.tablePath;
  const tablePath = typeof rawPath === "string" && rawPath !== "" ? rawPath : null;
  // 卡头标题两级：用户改的名（`data.name`）优先；没改过才用建表时
  // 后端写的 `data.title`；都没有＝「未命名表格」。聊天窗与发帧体只读 `data.name`
  //（`chat/canvasChatContext.ts`），所以改名必须落在那一键上——标题跟着它走，
  // 而不是反过来往 `name` 里复制一份 `title`。
  const rawName = data?.name;
  const renamed = typeof rawName === "string" && rawName.trim() !== "" ? rawName.trim() : null;
  const rawTitle = data?.title;
  const title =
    renamed ??
    (typeof rawTitle === "string" && rawTitle.trim() !== "" ? rawTitle : TABLE_NODE_UNTITLED);
  return { tablePath, title };
}

export function TableNode({ id, data, selected, width }: NodeProps<CanvasFlowNode>): React.ReactElement {
  const { tablePath, title } = tableNodeDataOf(data as Record<string, unknown> | undefined);
  // `tableRevision` 是瞬时广播键（`TRANSIENT_DATA_KEYS`）：外部改表后它变，卡面重读。
  const tableRevision = (data as Record<string, unknown> | undefined)?.tableRevision;
  const files = useMemo(() => createFilesClient(), []);
  const [document, setDocument] = useState<TableDocument | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);

  // 落盘账本：`latestContentRef` 是"用户改到的最新那份"（序列化后），
  // `lastSavedContentRef` 是"盘上那份"。两者相等就不写（与 TextNode 的盘上比对同一条为什么）。
  const latestContentRef = useRef<string | null>(null);
  const lastSavedContentRef = useRef<string | null>(null);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 串行化写盘：一发在飞时不并第二发（并发 PUT 落盘次序不保证，后发先至会留旧内容）。
  const saveChainRef = useRef<Promise<void>>(Promise.resolve());
  const [saveState, setSaveState] = useState<TableSaveState>("idle");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [enrollWarning, setEnrollWarning] = useState<string | null>(null);
  // P-321：本地未落盘改动 × 外部 revision 前进时的冲突快照（见 `TableConflictSnapshot`）。
  const [conflict, setConflictState] = useState<TableConflictSnapshot | null>(null);
  const conflictRef = useRef<TableConflictSnapshot | null>(null);
  /** 本地这笔记账挂在哪个 tablePath 上——换节点时不许把上一个节点的未存改动算到新节点头上。 */
  const localEditPathRef = useRef<string | null>(null);
  /** P-418：已经由离开路径冲刷过的正文——`pagehide` 与组件卸载连着来时同一次只发一次。 */
  const exitFlushedContentRef = useRef<string | null>(null);

  const applyConflict = useCallback((next: TableConflictSnapshot | null): void => {
    conflictRef.current = next;
    setConflictState(next);
  }, []);

  const clearSaveTimer = useCallback((): void => {
    if (saveTimerRef.current !== null) {
      clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
  }, []);

  /** 真写一发：**取发车那一刻的最新正文**（排队期间用户又改了，写的就是最新那份）。
   *  P-321：冲突未决时**一发都不发**——发出去就是拿本地版静默盖掉别人的版本。 */
  const flushSave = useCallback((): Promise<void> => {
    if (tablePath === null || conflictRef.current !== null) return Promise.resolve();
    const run = saveChainRef.current.then(async () => {
      // 排队期间冒出冲突（或已换了节点）：这一发作废。判据在**发车时**再读一次。
      if (conflictRef.current !== null) return;
      const content = latestContentRef.current;
      if (content === null || content === lastSavedContentRef.current) return;
      setSaveState("saving");
      try {
        const result = await files.writeContent({ path: tablePath, content });
        lastSavedContentRef.current = content;
        setEnrollWarning(
          typeof result.enrollError === "string" && result.enrollError !== ""
            ? result.enrollError
            : null,
        );
        setSaveError(null);
        setSaveState("saved");
      } catch (error) {
        // 不静默：错误原句留在 state 上，卡面与浮层各挂一条 alert。
        setSaveError(messageOf(error));
        setSaveState("failed");
      }
    });
    saveChainRef.current = run;
    return run;
  }, [files, tablePath]);

  /** P-418：把防抖里**已排上队、还没到点**的最后一次，在离开页面/卸载组件时冲掉。
   *
   * 为什么不走 `flushSave` 那条串行链：
   * 1. 硬刷新由浏览器拆页面，链上任何一个 `await` 之后都可能已经没有页面了——等不到；
   * 2. 卸载回调不许阻塞（不 `await`、不 `preventDefault`），否则关页/刷新会被拖住；
   * 3. 常规 fetch 在 unload 时会被浏览器中止（P-269 核对的写入丢失正是这条），所以这一发
   *    带 `keepalive`——浏览器保证它在页面销毁后仍送达。
   *
   * 判据与 `flushSave` 同一套：**没改过不写**（本地正文 == 盘上基线）、**冲突未决不写**
   *（P-321：写出去就是拿本地版静默覆盖别人的）。`exitFlushedContentRef` 让 `pagehide`
   * 与组件卸载双触发时同一次只发一次。
   *
   * 失败不静默：`console.error` 留原句（关页时卡面已没有地方挂 alert）。
   * 这里**不碰 UI state**：真正的卸载路径上组件可能已经不在了。
   *
   * 边界（记录）：浏览器对 keepalive 请求体有 64KB 总量上限；超大表在关页时可能发不出去，
   * 只留日志——正常防抖路径（600ms 到点）不受这条上限影响。
   */
  const flushPendingOnExit = useCallback((): void => {
    if (tablePath === null || conflictRef.current !== null) return;
    if (localEditPathRef.current !== tablePath) return;
    const content = latestContentRef.current;
    if (content === null || content === lastSavedContentRef.current) return;
    if (exitFlushedContentRef.current === content) return;
    exitFlushedContentRef.current = content;
    // 这一次已由 keepalive 这一发接管：别让防抖到点后再发一遍（同一内容重复写盘）。
    clearSaveTimer();
    void files
      .writeContent({ path: tablePath, content, keepalive: true })
      .then(() => {
        // 页面可能还活着（bfcache 恢复）：把基线推到这一次，后续正常防抖不会重写它。
        lastSavedContentRef.current = content;
      })
      .catch((error: unknown) => {
        // 允许下一次离开事件重试（例如 bfcache 恢复后用户再次关页）。
        if (exitFlushedContentRef.current === content) exitFlushedContentRef.current = null;
        console.error("[table-node] 离开前冲刷表格失败（这一笔可能未落盘）：", error);
      });
  }, [clearSaveTimer, files, tablePath]);

  const scheduleSave = useCallback(
    (next: TableDocument): void => {
      latestContentRef.current = serializeTableDocument(next);
      localEditPathRef.current = tablePath;
      // P-321：冲突未决期间只记账、不排写盘（排了就是背着用户把本地版盖上去）。
      if (tablePath === null || conflictRef.current !== null) return;
      clearSaveTimer();
      saveTimerRef.current = setTimeout(() => {
        saveTimerRef.current = null;
        void flushSave();
      }, TABLE_SAVE_DEBOUNCE_MS);
    },
    [clearSaveTimer, flushSave, tablePath],
  );

  const applyDocumentChange = useCallback(
    (next: TableDocument): void => {
      setDocument(next);
      scheduleSave(next);
    },
    [scheduleSave],
  );

  useEffect(() => {
    if (tablePath === null) {
      clearSaveTimer();
      applyConflict(null);
      latestContentRef.current = null;
      localEditPathRef.current = null;
      setDocument(null);
      setFailure(null);
      setLoading(false);
      return;
    }
    let active = true;
    // 重读即换基线：先把还在防抖里的那一发收掉，免得它按旧文档的账去写新会话。
    clearSaveTimer();
    setLoading(true);
    setFailure(null);
    files
      .readContent(tablePath)
      .then((raw) => {
        if (!active) return;
        const parsed = parseTableDocument(raw);
        if (parsed === null) {
          // 出声不静默：盘上那个文件不是表格文档（或读回来是空的）——让人看得见。
          setFailure("表格内容读不出来（不是合法的 .htable）");
          setDocument(null);
          return;
        }
        const serialized = serializeTableDocument(parsed);
        const localContent = latestContentRef.current;
        // ★ P-321：本地有未落盘改动（且这笔记账属于当前 path）⇒ **不覆盖**。
        // 判据刻意用"本地值 ≠ 盘上基线"，不是"有没有改过"——已经落盘的同值不算脏。
        const localDirty =
          localEditPathRef.current === tablePath &&
          localContent !== null &&
          localContent !== lastSavedContentRef.current;
        if (localDirty) {
          applyConflict({ serverDocument: parsed, serverSerialized: serialized });
          setSaveState("idle"); // 别让"已保存"与冲突提示并列（这份本地改动其实没落盘）
          return;
        }
        applyConflict(null);
        setDocument(parsed);
        // 重读即重新对齐"盘上那份"的基线：之前的未保存账清零。
        lastSavedContentRef.current = serialized;
        latestContentRef.current = null;
        localEditPathRef.current = null;
        setSaveState("idle");
        setSaveError(null);
        setEnrollWarning(null);
      })
      .catch((error: unknown) => {
        if (!active) return;
        setFailure(messageOf(error));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applyConflict, clearSaveTimer, files, tablePath, tableRevision]);

  // P-418：离开页面（硬刷新/关页/跳走）与组件卸载（删节点/重载画布）时，把防抖里
  // 最后一次冲掉。`flushPendingOnExit` 走 ref——监听只装一次、卸载时摘掉，不随 tablePath
  // 重装（那会把"换节点"也当成离开）。
  const flushPendingOnExitRef = useRef(flushPendingOnExit);
  flushPendingOnExitRef.current = flushPendingOnExit;
  useEffect(() => {
    const handlePageHide = (): void => flushPendingOnExitRef.current();
    window.addEventListener(TABLE_EXIT_FLUSH_EVENT, handlePageHide);
    return () => {
      window.removeEventListener(TABLE_EXIT_FLUSH_EVENT, handlePageHide);
      // 卸载时把防抖里那一发收掉，不让计时器挂在已卸载组件上。
      clearSaveTimer();
      flushPendingOnExitRef.current();
    };
  }, [clearSaveTimer]);

  /** P-321 出口①：保留本地、明确覆盖盘上（选定）。 */
  const handleKeepLocal = useCallback((): void => {
    if (tablePath === null) return;
    if (document !== null) {
      latestContentRef.current = serializeTableDocument(document);
      localEditPathRef.current = tablePath;
    }
    // 先清冲突（`flushSave` 的闸读的是 ref），再冲刷——写出去的就是最新那份本地正文。
    applyConflict(null);
    void flushSave();
  }, [applyConflict, document, flushSave, tablePath]);

  /** P-321 出口②：用盘上的版本、丢弃本地（选定）。 */
  const handleUseServer = useCallback((): void => {
    const pending = conflictRef.current;
    if (pending === null) return;
    clearSaveTimer();
    applyConflict(null);
    setDocument(pending.serverDocument);
    lastSavedContentRef.current = pending.serverSerialized;
    latestContentRef.current = null;
    localEditPathRef.current = null;
    setSaveState("idle");
    setSaveError(null);
    setEnrollWarning(null);
  }, [applyConflict, clearSaveTimer]);

  const handleOpenEditor = useCallback((): void => {
    if (document === null) return; // `if (!loaded) return`
    setFullscreen(true);
  }, [document]);

  const handleDoubleClick = useCallback(
    (event: React.MouseEvent<HTMLDivElement>): void => {
      // 与 TextNode 同一条：不吞掉，双击会冒到画布上触发缩放。
      event.stopPropagation();
      handleOpenEditor();
    },
    [handleOpenEditor],
  );

  const handleCloseEditor = useCallback((): void => {
    setFullscreen(false);
    // 关闭即冲刷：防抖里还没到点的那一发改成立刻写（关掉浮层不丢改动）。
    clearSaveTimer();
    void flushSave();
  }, [clearSaveTimer, flushSave]);

  const columns = visibleTableColumns(document);
  const rows = document?.rows ?? [];
  const shownRows = rows.slice(0, TABLE_PREVIEW_MAX_ROWS);
  const hiddenRows = rows.length - shownRows.length;
  const editorDisabledReason = document === null ? (loading ? "表格还在读取中…" : "表格还没读出来，暂时不能编辑") : null;

  return (
    <div
      className="relative flex h-full min-w-0 flex-col"
      // 尺寸链②：RF 节点上的 `width`（盘上 `size` 投影而来）落到卡根**行内宽**——
      // 卡壳/卡框同形（`style: { width }`）。
      //
      // Why 拿掉 `w-full` 与 `minWidth:350`：没有显式宽时 `w-full` 会按画布容器铺满
      //（实例 1：盘上 350，屏幕 1055）；`minWidth` 是本仓补的临时替身，留着会把
      // 小于 350 的盘上尺寸又顶回去。都没有时回落表格默认尺寸
      //（`defaultNodeSizeForType("table")`＝350×200）。
      style={{
        width: width != null && width > 0 ? width : TABLE_CARD_DEFAULT_SIZE.width,
      }}
      data-testid="canvas-table-node"
      // 埋点不变（ui-id 按原值，约定 #67①）。
      data-action-ui-id="canvas.table-node"
      data-selected={selected ? "true" : "false"}
    >
      {/* 选中浮条：`NodeToolbar`的两项里本仓只做「全屏编辑」
          ——「加入对话」没有对话宿主，已记录在案（不摆一颗点不动的钮）。
          ⚠️ 一处实现取舍（记录，TextNode 同款）：不用 React Flow 的
          `<NodeToolbar>`，改用卡内绝对定位浮条（显隐/位置等价、不依赖 RF store）。 */}
      {selected && (
        <div
          className="nodrag nopan absolute -top-8 left-1/2 z-10 flex -translate-x-1/2 items-center gap-0.5 rounded-lg border border-border bg-popover p-0.5 shadow-pop"
          data-testid="canvas-table-node-toolbar"
        >
          <Button
            type="button"
            variant="ghost"
            size="sm"
            data-action-ui-id="canvas-table-edit"
            onClick={handleOpenEditor}
            disabled={document === null}
            title={editorDisabledReason ?? undefined}
          >
            <Maximize2 aria-hidden="true" />
            全屏编辑
          </Button>
        </div>
      )}

      {/* 卡壳（对样张 `.node`）：--card 底 + 发丝边 + 卡档圆角 + 节点微阴影。
          Why 把 `overflow-hidden` 从根挪到这一层：Handle 是 `.react-flow__node` 的
          居中半出圆点，根上裁掉一半就只剩个残角（TextNode 同款处置）。 */}
      <div
        className={
          "flex h-full min-h-0 flex-col overflow-hidden rounded-md border bg-card text-card-foreground " +
          (selected ? "border-ring" : "border-border")
        }
      >
        <div className="flex shrink-0 items-center gap-1.5 border-b border-border px-2 py-1">
          <span aria-hidden className="text-[13px] leading-none">▦</span>
          <NodeTitleRename
            nodeId={id}
            title={title}
            fallbackTitle={TABLE_NODE_UNTITLED}
            displayClassName="truncate text-[13px] font-medium"
          />
        </div>

        {/* 写失败在卡面上仍要看得见：关掉浮层不是"错误消失"的理由。 */}
        {saveError !== null && (
          <p
            role="alert"
            className="m-0 shrink-0 border-b border-destructive/30 bg-destructive/10 px-2 py-1 text-[11px] break-words text-destructive"
          >
            保存失败：{saveError}
          </p>
        )}

        {/* P-321：外部改过、本地又有未保存改动——两边都不静默覆盖，挂两条显式出口。
            浮层关掉后这条仍在（冲突没解决就不算收口）。 */}
        {conflict !== null && (
          <div
            role="alert"
            data-testid="canvas-table-node-conflict"
            className="m-0 shrink-0 border-b border-warning/40 bg-warning/10 px-2 py-1.5 text-[11px] text-foreground"
          >
            <p className="m-0 pb-1 leading-snug">
              盘上的表格在别处被修改了，你还有未保存的改动。已保留你的版本。
            </p>
            <div className="flex flex-wrap gap-1">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-action-ui-id="canvas.table-conflict-keep-local"
                onClick={handleKeepLocal}
              >
                保留我的改动（覆盖盘上）
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-action-ui-id="canvas.table-conflict-use-server"
                onClick={handleUseServer}
              >
                用盘上的版本（丢弃我的改动）
              </Button>
            </div>
          </div>
        )}

        <div
          className="min-h-0 flex-1 overflow-hidden px-2 py-1"
          data-testid="canvas-table-node-body"
          onDoubleClick={handleDoubleClick}
        >
          {loading && <p className="m-0 text-[12px] text-muted-foreground">加载中…</p>}
          {!loading && failure !== null && (
            <p className="m-0 text-[12px] break-words text-destructive" role="alert">
              {failure}
            </p>
          )}
          {!loading && failure === null && tablePath === null && (
            <p className="m-0 text-[12px] text-muted-foreground">没有表格文件（data.tablePath 缺席）</p>
          )}
          {!loading && failure === null && tablePath !== null && columns.length === 0 && (
            <p className="m-0 text-[12px] text-muted-foreground">没有可见的列</p>
          )}
          {!loading && failure === null && columns.length > 0 && (
            <table className="w-full table-fixed border-collapse text-[12px]">
              <thead>
                <tr>
                  {columns.map((column, index) => (
                    <th
                      key={column.id ?? `${column.title ?? "列"}-${index}`}
                      className="truncate border-b border-border px-1 py-0.5 text-left font-medium"
                      title={column.title ?? ""}
                    >
                      {column.title ?? ""}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shownRows.length === 0 && (
                  <tr>
                    <td
                      className="px-1 py-0.5 text-muted-foreground"
                      colSpan={Math.max(1, columns.length)}
                      data-testid="canvas-table-node-no-rows"
                    >
                      暂无行
                    </td>
                  </tr>
                )}
                {shownRows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {columns.map((column, columnIndex) => (
                      <td
                        key={column.id ?? `${column.title ?? "列"}-${columnIndex}`}
                        className="truncate border-b border-border/60 px-1 py-0.5"
                      >
                        {cellTextOf(row, column, columnIndex)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {hiddenRows > 0 && (
          <div className="shrink-0 px-2 pb-1 text-[11px] text-muted-foreground">
            还有 {hiddenRows} 行
          </div>
        )}
      </div>

      {/* 连线口：`NodeHandles`——表格卡左右各一。 */}
      <Handle type="target" position={Position.Left} />
      <Handle type="source" position={Position.Right} />

      {fullscreen && document !== null && (
        <TableEditor
          title={title}
          tableDocument={document}
          saveState={saveState}
          saveError={saveError}
          enrollWarning={enrollWarning}
          conflict={conflict !== null}
          onKeepLocal={handleKeepLocal}
          onUseServer={handleUseServer}
          onChange={applyDocumentChange}
          onClose={handleCloseEditor}
        />
      )}
    </div>
  );
}
