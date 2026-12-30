/** 应用内说明书 —— 页内面板 ＋ 它的入口钮（链A·包A9，体验 #4）。
 *
 * ## 这一面的形态（本仓）
 *
 * - **生产宿主＝顶栏「支持」菜单的「使用说明」一项**（`shell/TopbarSupportMenu.tsx`，
 *   以 `instanceId="topbar"` 挂同一份 `HelpPanel`，面板 id 带 `.topbar` 后缀）。
 * - 画布那颗入口钮（`HelpButton`／`canvas.help.trigger`）已于 2026-10-30 撤除
 *   （`canvas/CanvasView.help.test.tsx` 钉着反方向：画布上不再有它）——组件与单测保留，
 *   缺省档（不传 `instanceId`）的出 id 行为留给将来宿主。
 *
 * | 项 | 本仓的落法 |
 * |---|---|
 * | 入口 | 顶栏「支持」→「使用说明」（同一份面板，`instanceId="topbar"`） |
 * | 面板＝**常驻挂载 ＋ portal ＋ 底部浮层 ＋ 分类 Tab ＋ 关闭钮 ＋ Escape** | `createPortal(` ＋ `data-action-ui-id="shortcuts.panel"` |
 * | 面板几何（宽高受视口约束、贴底 64px） | `bottom-16 left-1/2 … w-[min(680px,calc(100vw-24px))] h-[min(320px,calc(100vh-96px))]` |
 * | 关着时下移隐藏 ＋ `pointer-events-none`（**非模态**，不拦底层画布） | `open ? "translate-y-0" : "pointer-events-none translate-y-[calc(100%+80px)]"` |
 * | 入口钮组件（保留件） | `HelpButton`；`data-action-ui-id="canvas.help.trigger"` |
 *
 * ## ★ 两处取舍（#31 判据逐条，理由已记录在案）
 *
 * 1. **入口一下直达面板**：教程（**外链 PDF**）／反馈／功能许愿
 *    （后两个是**提交弹窗**，要服务端）这三样本仓都没有
 *    ⇒ 逐条对齐会得到三个点不动的入口。本文件把"那一项"换成**页内说明书**（判词点名
 *    的形态就是"页内组件"），入口一下直达——**行为面（入口 → 页内浮层 → 关得掉）
 *    照做，画布那一套四项目菜单不做**（它是本仓做不出的三条外链/弹窗）。
 * 2. **`F1` / `?` 快捷键不做**：本仓未做快捷键统一解析层（`F1`／`?`→开帮助）；
 *    画布现有键盘处理只在 `CanvasView` 内联管撤销/重做与交互模式（`resolveCanvasShortcutLabels` 只是显示签）——为它单造一层就是半个快捷键系统，留给快捷键。
 *    已记录在案。
 *
 * ## 文案不在这里
 *
 * 正文在 `helpContent.ts`（本仓自研、带"只写今天做得到的事"的规矩）；
 * 本文件只管**行为面**：开合、Escape、portal、埋点名。
 *
 * ## 诊断包（前端按钮包）
 *
 * 面板底部常驻一条操作区（**Tabs 之外的页脚**，切分类也一直在）：点「导出诊断包」
 * ⇒ 确认弹窗 ⇒ `POST /api/diagnostics/bundle`（传输面与错误形状在
 * `web/src/api/diagnosticsApi.ts`，本文件只管三态：加载 / 成功 / 失败，以及复制路径）。
 *
 * **边界：只给路径，不代开文件夹。** 后端没有"打开文件夹"端点，本文件也不造——
 * 路径做成可选中复制，用户自己去资源管理器里找。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CircleHelp, X } from "lucide-react";

import {
  DiagnosticsApiError,
  requestDiagnosticsBundle,
  type DiagnosticsBundleResult,
} from "../api/diagnosticsApi";
import { Button } from "../components/ui/button";
import { Dialog, DialogContent } from "../components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { HELP_CATEGORIES } from "./helpContent";
import { floatingPanelClass, floatingPanelHiddenProps, useFloatingPanelShell, usePanelFocusRelease } from "./panelShell";

/** 面板的两串埋点名（`"data-action-ui-id": "shortcuts.panel"` ／ `"shortcuts.panel.close"`）——**按这两串名字来**，别另起。
 * ★ 加了 `instanceId`（见 `HelpPanelProps`）——这份面板曾有**两个宿主**
 * （画布 ＋ 顶栏「支持」）；画布那颗钮撤除后生产只剩顶栏一个，缺省档留给将来宿主。
 * 埋点名不带实例后缀就会在 DOM 里撞成两份同 id。 */
const PANEL_UI_ID = "shortcuts.panel";
const PANEL_TAB_UI_ID_PREFIX = "shortcuts.panel.tab.";
const PANEL_CLOSE_UI_ID = "shortcuts.panel.close";

/** 入口钮那颗图标与它的 `aria-label`（中文资源 `canvas.help.tooltip` = 帮助指南）。 */
const TRIGGER_UI_ID = "canvas.help.trigger";
const TRIGGER_LABEL = "帮助指南";

/** 诊断包操作区——**本仓自造口**（这一格是本仓新增，后端路由见
 * `src/server/routers/diagnostics.py`）。埋点另起一族 `help.diagnostics.*`；
 * 与 `shortcuts.panel*` 同一条规矩：两份常驻面板都带实例后缀，不带就会在 DOM 里撞。 */
const DIAGNOSTICS_EXPORT_UI_ID = "help.diagnostics.export";
const DIAGNOSTICS_DIALOG_UI_ID = "help.diagnostics.dialog";
const DIAGNOSTICS_CONFIRM_UI_ID = "help.diagnostics.confirm";
const DIAGNOSTICS_CANCEL_UI_ID = "help.diagnostics.cancel";
const DIAGNOSTICS_COPY_UI_ID = "help.diagnostics.copy";
const DIAGNOSTICS_CLOSE_UI_ID = "help.diagnostics.close";
/** 弹窗标题的元素 id（`aria-labelledby` 指它；与埋点名分开——一个是语义、一个是埋点）。 */
const DIAGNOSTICS_TITLE_ID_PREFIX = "help-diagnostics-title";

const DIAGNOSTICS_EXPORT_LABEL = "导出诊断包";
const DIAGNOSTICS_FOOTER_HINT = "遇到问题时，可以打一个包给支持人员。";
const DIAGNOSTICS_SCOPE_TEXT =
  "会把日志、崩溃记录和环境信息打成一个 zip，不含画布内容和素材。";
const DIAGNOSTICS_DONE_NOTE = "诊断包已生成（没有上传，也没有自动上报）。";
const DIAGNOSTICS_PATH_LABEL = "文件路径";
const DIAGNOSTICS_SIZE_LABEL = "文件大小";
const DIAGNOSTICS_TIME_LABEL = "生成时间";
const DIAGNOSTICS_CONFIRM_LABEL = "导出";
const DIAGNOSTICS_CONFIRMING_LABEL = "导出中…";
const DIAGNOSTICS_CANCEL_LABEL = "取消";
const DIAGNOSTICS_CLOSE_LABEL = "关闭";
const DIAGNOSTICS_COPY_LABEL = "复制路径";
const DIAGNOSTICS_COPIED_LABEL = "已复制";
const DIAGNOSTICS_COPY_FAILED_LABEL = "复制失败";
const DIAGNOSTICS_COPY_FALLBACK = "复制失败，请手动选中上面的路径复制。";
const DIAGNOSTICS_FAILED_PREFIX = "导出失败：";
const DIAGNOSTICS_NETWORK_FAILED_LABEL = "网络失败";

const BYTES_PER_KILOBYTE = 1024;
const BYTES_PER_MEGABYTE = 1024 * 1024;
const SIZE_LABEL_DIGITS = 1;

type DiagnosticsExportState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; result: DiagnosticsBundleResult }
  | { status: "failed"; code: string | undefined; httpStatus: number; message: string };

type CopyState = "idle" | "ok" | "fail";

/** 失败归一：传输面的错带 `{status, code}`；其余（编程错误）兜底成 status 0，不吞。 */
function readDiagnosticsFailure(error: unknown): {
  code: string | undefined;
  httpStatus: number;
  message: string;
} {
  if (error instanceof DiagnosticsApiError) {
    return { code: error.code, httpStatus: error.status, message: error.message };
  }
  return {
    code: undefined,
    httpStatus: 0,
    message: error instanceof Error ? error.message : String(error),
  };
}

/** 失败抬头：有后端业务码就用它；没有就如实说「网络失败 / HTTP 状态码」（不编 code）。 */
function diagnosticsFailureHeadline(code: string | undefined, httpStatus: number): string {
  if (code !== undefined) return code;
  return httpStatus === 0 ? DIAGNOSTICS_NETWORK_FAILED_LABEL : `HTTP ${httpStatus}`;
}

/** 文件大小：人看得懂的单位 ＋ 精确字节数（精确值给反馈问题时对账用）。 */
function formatDiagnosticsBundleSize(bytes: number): string {
  if (bytes < BYTES_PER_KILOBYTE) return `${bytes} 字节`;
  if (bytes < BYTES_PER_MEGABYTE) {
    return `${(bytes / BYTES_PER_KILOBYTE).toFixed(SIZE_LABEL_DIGITS)} KB（${bytes} 字节）`;
  }
  return `${(bytes / BYTES_PER_MEGABYTE).toFixed(SIZE_LABEL_DIGITS)} MB（${bytes} 字节）`;
}

/** 埋点名后缀：画布那份不给后缀，顶栏那份带 `.topbar`。 */
function suffix(instanceId: string | undefined): string {
  return instanceId ? `.${instanceId}` : "";
}

export interface HelpPanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 多宿主消歧（可选，缺省＝不给后缀）。 */
  instanceId?: string;
}

/**
 * 说明书正文面板。**常驻挂载**（关着时也在 DOM 里，只是下移隐藏＋不可点）——
 * 关着时 `pointer-events-none`，完全不拦底层画布的鼠标/键盘
 * （非模态），滑动动效因此不重挂。
 */
export function HelpPanel({ open, onOpenChange, instanceId }: HelpPanelProps) {
  const sfx = suffix(instanceId);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [exportState, setExportState] = useState<DiagnosticsExportState>({ status: "idle" });
  const [copyState, setCopyState] = useState<CopyState>("idle");

  /** Escape **归弹窗**：面板的 Escape 监听在 window（`panelShell.ts`），Radix 弹窗的监听在
   *  document —— 一次按键两边都会响。弹窗开着时吞掉面板这一发，否则会连整块说明书
   *  一起收掉（用户只想关确认框）。 */
  const handlePanelOpenChange = useCallback(
    (next: boolean): void => {
      if (!next && confirmOpen) return;
      onOpenChange(next);
    },
    [confirmOpen, onOpenChange],
  );

  // 外壳（常驻挂载 ＋ portal 门 ＋ Escape）与更新日志面板共用——
  // 一条几何、一条开合逻辑，见 `panelShell.ts`（该文件头注记录了几何来源）。
  const mounted = useFloatingPanelShell(open, handlePanelOpenChange);
  const panelRef = useRef<HTMLDivElement | null>(null);
  // 关的时候焦点若还在面板里，Chromium 会拒掉 `aria-hidden`（真机逮到的）——见
  // `panelShell.ts` 的 `usePanelFocusRelease`。两块弹出位共用这一条。
  usePanelFocusRelease(open, panelRef);

  // 面板被外部收起时，确认弹窗不能留在屏幕上：它是另开的模态层，不跟面板一起隐藏。
  useEffect(() => {
    if (!open) setConfirmOpen(false);
  }, [open]);

  const openExportDialog = (): void => {
    // 每次打开都从"确认"那一屏起：上次的结果不该冒充这次的结果。
    setExportState({ status: "idle" });
    setCopyState("idle");
    setConfirmOpen(true);
  };

  const runExport = async (): Promise<void> => {
    setCopyState("idle");
    setExportState({ status: "loading" });
    try {
      const result = await requestDiagnosticsBundle();
      setExportState({ status: "ready", result });
    } catch (error) {
      setExportState({ status: "failed", ...readDiagnosticsFailure(error) });
    }
  };

  const copyBundlePath = async (bundlePath: string): Promise<void> => {
    try {
      await navigator.clipboard.writeText(bundlePath);
      setCopyState("ok");
    } catch {
      // 不许静默失败（工程底线 7）：非安全上下文里 `navigator.clipboard` 可能根本不存在。
      setCopyState("fail");
    }
  };

  if (!mounted) return null;

  return createPortal(
    <>
      <div
        ref={panelRef}
        className={floatingPanelClass(open)}
        data-action-ui-id={`${PANEL_UI_ID}${sfx}`}
        data-open={open ? "" : undefined}
        // 关着时的 `aria-hidden` ＋ `inert`：一处取（两块弹出位共用），Why 见 `panelShell.ts` 头注。
        {...floatingPanelHiddenProps(open)}
      >
        <div className="flex h-full min-h-0 w-full flex-col">
          <Tabs defaultValue={HELP_CATEGORIES[0]?.id} className="min-h-0 w-full flex-1 gap-0">
            <div className="relative flex h-9 shrink-0 items-center justify-center border-b border-border">
              <TabsList className="h-full gap-4 bg-transparent p-0">
                {HELP_CATEGORIES.map((category) => (
                  <TabsTrigger
                    key={category.id}
                    value={category.id}
                    data-action-ui-id={`${PANEL_TAB_UI_ID_PREFIX}${category.id}${sfx}`}
                    className="h-full rounded-none border-b border-transparent bg-transparent px-1 py-0 text-xs text-muted-foreground shadow-none data-[state=active]:border-foreground data-[state=active]:bg-transparent data-[state=active]:font-medium data-[state=active]:text-foreground"
                  >
                    {category.label}
                  </TabsTrigger>
                ))}
              </TabsList>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="关闭"
                data-action-ui-id={`${PANEL_CLOSE_UI_ID}${sfx}`}
                className="absolute inset-y-0 right-2 my-auto size-7"
                onClick={() => onOpenChange(false)}
              >
                <X aria-hidden="true" />
              </Button>
            </div>
            {HELP_CATEGORIES.map((category) => (
              <TabsContent
                key={category.id}
                value={category.id}
                className="min-h-0 flex-1 overflow-y-auto px-4 py-3"
              >
                <div className="flex flex-col gap-3">
                  {category.sections.map((section) => (
                    <section key={section.title} className="flex flex-col gap-1">
                      <h3 className="m-0 text-[13px] leading-tight font-semibold text-foreground">
                        {section.title}
                      </h3>
                      <ul className="m-0 flex list-none flex-col gap-1 p-0">
                        {section.items.map((item) => (
                          <li
                            key={item}
                            className="text-[12px] leading-[1.6] text-muted-foreground"
                          >
                            {item}
                          </li>
                        ))}
                      </ul>
                    </section>
                  ))}
                </div>
              </TabsContent>
            ))}
          </Tabs>
          {/* 面板底部常驻操作区——**Tabs 之外**：切到哪个分类它都在（诊断包是全局操作，
              不属于某一类说明）。 */}
          <div className="flex shrink-0 items-center justify-between gap-3 border-t border-border px-3 py-1.5">
            <p className="m-0 text-[11px] leading-tight text-muted-foreground">
              {DIAGNOSTICS_FOOTER_HINT}
            </p>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              data-action-ui-id={`${DIAGNOSTICS_EXPORT_UI_ID}${sfx}`}
              onClick={openExportDialog}
            >
              {DIAGNOSTICS_EXPORT_LABEL}
            </Button>
          </div>
        </div>
      </div>

      {/* 确认 / 结果弹窗。`DialogContent` 自带 portal（挂 document.body）——它不在上面
          那块面板的 DOM 子树里，所以面板关着时的 `inert` 不会罩住它。 */}
      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent
          aria-labelledby={`${DIAGNOSTICS_TITLE_ID_PREFIX}${sfx}`}
          data-action-ui-id={`${DIAGNOSTICS_DIALOG_UI_ID}${sfx}`}
          className="max-w-[440px] gap-3"
        >
          <h2
            id={`${DIAGNOSTICS_TITLE_ID_PREFIX}${sfx}`}
            className="m-0 text-[14px] font-semibold text-foreground"
          >
            {DIAGNOSTICS_EXPORT_LABEL}
          </h2>

          {exportState.status === "ready" ? (
            <div className="flex flex-col gap-2">
              <p className="m-0 text-[12px] leading-[1.7] text-muted-foreground">
                {DIAGNOSTICS_DONE_NOTE}
              </p>
              <dl className="m-0 flex flex-col gap-2">
                <div className="flex flex-col gap-0.5">
                  <dt className="text-[11px] text-muted-foreground">{DIAGNOSTICS_PATH_LABEL}</dt>
                  <dd className="m-0">
                    {/* 路径是给用户**选中复制**的；break-all：Windows 长路径没有空格，
                        不折行会把弹窗撑破。 */}
                    <code className="block rounded-sm border border-border bg-muted px-2 py-1 font-mono text-[11px] break-all text-foreground select-text">
                      {exportState.result.bundlePath}
                    </code>
                  </dd>
                </div>
                <div className="flex gap-6">
                  <div className="flex flex-col gap-0.5">
                    <dt className="text-[11px] text-muted-foreground">
                      {DIAGNOSTICS_SIZE_LABEL}
                    </dt>
                    <dd className="m-0 text-[12px] text-foreground">
                      {formatDiagnosticsBundleSize(exportState.result.bytes)}
                    </dd>
                  </div>
                  <div className="flex flex-col gap-0.5">
                    <dt className="text-[11px] text-muted-foreground">
                      {DIAGNOSTICS_TIME_LABEL}
                    </dt>
                    <dd className="m-0 text-[12px] text-foreground">
                      {exportState.result.createdAt}
                    </dd>
                  </div>
                </div>
              </dl>
              {copyState === "fail" && (
                <p role="alert" className="m-0 text-[12px] leading-[1.7] text-destructive">
                  {DIAGNOSTICS_COPY_FALLBACK}
                </p>
              )}
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-action-ui-id={`${DIAGNOSTICS_COPY_UI_ID}${sfx}`}
                  onClick={() => void copyBundlePath(exportState.result.bundlePath)}
                >
                  {copyState === "ok"
                    ? DIAGNOSTICS_COPIED_LABEL
                    : copyState === "fail"
                      ? DIAGNOSTICS_COPY_FAILED_LABEL
                      : DIAGNOSTICS_COPY_LABEL}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-action-ui-id={`${DIAGNOSTICS_CLOSE_UI_ID}${sfx}`}
                  onClick={() => setConfirmOpen(false)}
                >
                  {DIAGNOSTICS_CLOSE_LABEL}
                </Button>
              </div>
            </div>
          ) : (
            <>
              <p className="m-0 text-[12px] leading-[1.7] text-muted-foreground">
                {DIAGNOSTICS_SCOPE_TEXT}
              </p>
              {exportState.status === "failed" && (
                <p role="alert" className="m-0 text-[12px] leading-[1.7] text-destructive">
                  {`${DIAGNOSTICS_FAILED_PREFIX}${diagnosticsFailureHeadline(
                    exportState.code,
                    exportState.httpStatus,
                  )} — ${exportState.message}`}
                </p>
              )}
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-action-ui-id={`${DIAGNOSTICS_CANCEL_UI_ID}${sfx}`}
                  disabled={exportState.status === "loading"}
                  onClick={() => setConfirmOpen(false)}
                >
                  {DIAGNOSTICS_CANCEL_LABEL}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  data-action-ui-id={`${DIAGNOSTICS_CONFIRM_UI_ID}${sfx}`}
                  disabled={exportState.status === "loading"}
                  onClick={() => void runExport()}
                >
                  {exportState.status === "loading"
                    ? DIAGNOSTICS_CONFIRMING_LABEL
                    : DIAGNOSTICS_CONFIRM_LABEL}
                </Button>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>
    </>,
    document.body,
  );
}

/**
 * 入口钮 ＋ 它自己那个面板（钮与面板是同一个件，
 * 面板由它内部渲染）。
 *
 * 开合状态住在这一件里（`shortcutsOpen` 是本组件自己的 state）。
 */
export function HelpButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        aria-label={TRIGGER_LABEL}
        aria-expanded={open}
        data-action-ui-id={TRIGGER_UI_ID}
        onClick={() => setOpen((current) => !current)}
      >
        <CircleHelp aria-hidden="true" />
      </Button>
      <HelpPanel open={open} onOpenChange={setOpen} />
    </>
  );
}
