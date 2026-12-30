/** LUT 库管理面（A11 · R 族四条口的前端面）。
 *
 * ## 这一面是什么、不是什么（先说清楚，免后面的人拿它当"调色"）
 *
 * **是**：LUT 文件库的增删查面——`GET /api/luts`（列表）／`POST /api/luts/import`（导入）／
 * `GET /api/luts/content`（读 .cube 文本）／`DELETE /api/luts/{name}`（删）。
 *
 * **不是**：把 LUT 套到图/视频上。套色的那一跳是**纯前端 WebGL**（加载 `.cube` 文本 →
 * 设强度 → 导出 blob 的一族调用）；
 * 本仓没有那套渲染端引擎
 * ⇒ 这一面**只到库**；缺口逐条已记录在案。
 *
 * ## 三处本仓加法（本仓自建的库管理面，记录在案）
 *
 * 1. **整个面**（标题／副题／分组小标题／空态）——本仓自建的完整一面；
 * 2. **「看内容」展开**——套色消费方把 `.cube` 文本直接喂给 WebGL，用户看不到它；
 *    本仓没有那个消费者，`GET /api/luts/content` 会变成零界面消费点。按 #31 判据
 *    「行为表达得出来、且有意义 → 做」，把内容**读出来给人看**（这也是"导入落对了没"
 *    唯一的自查手段）。已记录在案。
 * 3. **`data-testid`**（`lut-*`）——本仓测试锚；埋点是
 *    `data-action-ui-id="image-color-adjust.lut-import"`，沿用不变。
 *
 * ## 行为面（别改）
 *
 * - 导入四步：点钮 → 隐藏 `input[accept=".cube"]` → `importLut(file)` → **再 `listLuts()`**；
 *   重拉是必须的——落盘名可能被 `sanitizeName`／`writeUnique` 改过，
 *   拿上传时的 `file.name` 上屏会显示一个**盘上不存在**的名字。
 * - 删除：`window.confirm("删除该 LUT？")` 先挡 → `deleteLut(name)` → **再重拉**。
 * - 删除钮**只对"我的 LUT"渲染**：预设那一支从不发，后端也会 403。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Trash2, Upload } from "lucide-react";

import { Button } from "../components/ui/button";
import {
  CANVAS_COLOR_ADJUST_LABEL,
  LUT_DELETE_CONFIRM,
  LUT_DELETE_FAILED,
  LUT_DELETE_LABEL,
  LUT_FILE_ACCEPT,
  LUT_GROUP_LABEL,
  LUT_GROUP_MINE_LABEL,
  LUT_GROUP_PRESETS_LABEL,
  LUT_IMPORT_FAILED,
  LUT_IMPORT_LABEL,
  LUT_LIBRARY_EMPTY,
  LUT_LIBRARY_LOAD_FAILED,
  LUT_LIBRARY_SUBTITLE,
  LUT_LIBRARY_TITLE,
  type LutEntry,
  lutPresetDisplayName,
} from "./lutsConstants";
import type { LutsClient } from "./lutsApi";
import { createUndoClient } from "../undo/undoApi";

const LABEL_CLASS = "text-xs text-muted-foreground";

/** 失败面的一句话（本仓没有 toast 层——B10 已记录同一条 ⇒ 面板内 role=alert）。 */
interface Failure {
  /** 动作名不变（`导入 LUT 失败` / `删除 LUT 失败` / 拉列表失败）。 */
  readonly label: string;
  /** 后端那句（`{code,message}` 的 message；网络层失败则是 fetch 的报错文本）。 */
  readonly detail: string;
}

export interface LutLibraryPanelProps {
  client: LutsClient;
}

export function LutLibraryPanel({ client }: LutLibraryPanelProps) {
  const [entries, setEntries] = useState<LutEntry[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [busy, setBusy] = useState(false);
  const [openContent, setOpenContent] = useState<{ name: string; text: string } | null>(null);
  // P-23：删除后给一条可撤销的提示（后端已把文件移进 `.stardust/trash` 并压栈）。
  const [undoName, setUndoName] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const describe = (error: unknown): string =>
    error instanceof Error ? error.message : String(error);

  const refresh = useCallback(async (): Promise<void> => {
    try {
      const fresh = await client.listLuts();
      setEntries(fresh);
      setFailure(null);
    } catch (error) {
      // ★ 失败**不**把 entries 清成空数组——清掉就等于把"拉不到"画成"库里没有"。
      setFailure({ label: LUT_LIBRARY_LOAD_FAILED, detail: describe(error) });
    }
  }, [client]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const runImport = async (file: File): Promise<void> => {
    setBusy(true);
    try {
      await client.importLut(file);
      // 导入成功后重拉——落盘名可能被改过。
      await refresh();
    } catch (error) {
      setFailure({ label: LUT_IMPORT_FAILED, detail: describe(error) });
    } finally {
      setBusy(false);
    }
  };

  const runDelete = async (name: string): Promise<void> => {
    // 不另做自绘确认框，走 `window.confirm`。
    if (!window.confirm(LUT_DELETE_CONFIRM)) return;
    setBusy(true);
    try {
      await client.deleteLut(name);
      if (openContent?.name === name) setOpenContent(null);
      setUndoName(name);
      await refresh();
    } catch (error) {
      setFailure({ label: LUT_DELETE_FAILED, detail: describe(error) });
    } finally {
      setBusy(false);
    }
  };

  /** P-23：撤销上一次 LUT 删除（后端把文件搬回原位）。 */
  const runUndoDelete = async (): Promise<void> => {
    setBusy(true);
    try {
      const result = await createUndoClient().undo();
      if (!result.responseOk) {
        setFailure({
          label: LUT_DELETE_FAILED,
          detail: result.statusText || String(result.status),
        });
        return;
      }
      setUndoName(null);
      await refresh();
    } catch (error) {
      setFailure({ label: LUT_DELETE_FAILED, detail: describe(error) });
    } finally {
      setBusy(false);
    }
  };

  const toggleContent = async (name: string): Promise<void> => {
    if (openContent?.name === name) {
      setOpenContent(null);
      return;
    }
    setBusy(true);
    try {
      const text = await client.loadLutContent(name);
      setOpenContent({ name, text });
      setFailure(null);
    } catch (error) {
      setFailure({ label: LUT_LIBRARY_LOAD_FAILED, detail: describe(error) });
    } finally {
      setBusy(false);
    }
  };

  // 预设排前——与后端 `list_luts` 的排序同向（`isPreset` 真在前）。
  const presets = (entries ?? []).filter((entry) => entry.isPreset === true);
  const mine = (entries ?? []).filter((entry) => entry.isPreset !== true);
  const isEmpty = entries !== null && entries.length === 0;

  const renderRow = (entry: LutEntry, isPreset: boolean) => (
    <div
      key={entry.name}
      data-lut-row={entry.name}
      className="flex flex-col gap-1 border-b border-border/60 py-1.5 last:border-b-0"
    >
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-xs">
          {isPreset ? lutPresetDisplayName(entry.name) : entry.name}
        </span>
        <span className="flex-none text-[11px] text-muted-foreground">
          {formatSizeBytes(entry.sizeBytes)}
        </span>
        {/* 裸 <button> 吃 UA **三签名**——底 `#f0f0f0`／边 `2px outset`／
            光标 `default`（字族那一格另由 theme.css 的 base 规则接回 ⇒ 本处 `font-sans` 是防御性冗余）。
            按 `ui/button.tsx` 的 `Button` 基类家法补齐 reset。 */}
        <button
          type="button"
          className="flex-none border-0 bg-transparent cursor-pointer font-sans text-[11px] text-muted-foreground underline underline-offset-2 hover:text-foreground"
          data-testid={`lut-content-${entry.name}`}
          disabled={busy}
          onClick={() => void toggleContent(entry.name)}
        >
          {LUT_CONTENT_LABEL}
        </button>
        {/* 删除钮**只给"我的 LUT"**——预设那一支不发。 */}
        {!isPreset && (
          <button
            type="button"
            aria-label={LUT_DELETE_LABEL}
            data-testid={`lut-delete-${entry.name}`}
            disabled={busy}
            className="flex size-5 shrink-0 items-center justify-center text-muted-foreground hover:bg-foreground/10 hover:text-foreground"
            onClick={() => void runDelete(entry.name)}
          >
            <Trash2 className="size-3.5" aria-hidden="true" />
          </button>
        )}
      </div>
      {openContent?.name === entry.name && (
        <pre
          data-testid={`lut-content-text-${entry.name}`}
          className="m-0 max-h-40 overflow-auto rounded-sm bg-muted/40 p-2 text-[11px] leading-[1.45] break-all whitespace-pre-wrap"
        >
          {openContent.text}
        </pre>
      )}
    </div>
  );

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4"
      data-testid="lut-library-panel"
      data-action-ui-id="color-adjust.lut-library"
    >
      <div className="flex flex-col gap-1">
        <div className="text-sm font-medium">{LUT_LIBRARY_TITLE}</div>
        <div className="text-xs text-muted-foreground">{LUT_LIBRARY_SUBTITLE}</div>
      </div>

      {undoName !== null && (
        <div
          role="status"
          data-testid="lut-delete-undo"
          className="flex items-center gap-2 rounded-sm border border-border bg-muted/40 px-2 py-1 text-xs"
        >
          <span className="min-w-0 flex-1 truncate">已删除 {undoName}</span>
          <button
            type="button"
            data-testid="lut-delete-undo-button"
            className="flex-none underline underline-offset-2 disabled:opacity-50"
            disabled={busy}
            onClick={() => void runUndoDelete()}
          >
            撤销
          </button>
        </div>
      )}

      <div className="flex items-center gap-2">
        <span className="flex-none text-xs font-medium tracking-wider uppercase">
          {LUT_GROUP_LABEL}
        </span>
        <span className={LABEL_CLASS}>
          {CANVAS_COLOR_ADJUST_LABEL}
          {/* 这一句是"调色"那支的落点说明：库在这儿，套色不在（见件头）。 */}
        </span>
        {/* 这颗钮取 secondary——本仓 Button 只有
            default／secondary／ghost／destructive 四档（`ui/button.tsx` 头注第 2 条）
            ⇒ 取最近的 secondary。已记录在案。 */}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="ml-auto flex-none"
          data-testid="image-color-adjust.lut-import"
          data-action-ui-id="image-color-adjust.lut-import"
          disabled={busy}
          onClick={() => fileInputRef.current?.click()}
        >
          <Upload className="size-3.5" aria-hidden="true" />
          {LUT_IMPORT_LABEL}
        </Button>
        {/* `accept: ".cube"`。样式隐藏、靠上面的钮唤起。 */}
        <input
          ref={fileInputRef}
          data-testid="lut-file-input"
          type="file"
          accept={LUT_FILE_ACCEPT}
          className="hidden"
          onChange={(event) => {
            const file = event.target.files?.[0];
            // 选完**立刻清空 value**——不清的话第二次选同一个文件
            // 不会触发 change，用户会以为"点了没反应"。
            event.target.value = "";
            if (file) void runImport(file);
          }}
        />
      </div>

      {failure !== null && (
        <div className="flex flex-col gap-1 text-xs" role="alert" data-testid="lut-failure">
          <span className="font-medium text-destructive">{failure.label}</span>
          <span className="break-all text-muted-foreground">{failure.detail}</span>
        </div>
      )}

      {entries === null && <div className={LABEL_CLASS}>…</div>}

      {isEmpty && <div className={LABEL_CLASS}>{LUT_LIBRARY_EMPTY}</div>}

      {presets.length > 0 && (
        <section className="flex flex-col gap-1 rounded-sm border border-border p-3">
          <span className={LABEL_CLASS}>{LUT_GROUP_PRESETS_LABEL}</span>
          {presets.map((entry) => renderRow(entry, true))}
        </section>
      )}

      {mine.length > 0 && (
        <section className="flex flex-col gap-1 rounded-sm border border-border p-3">
          <span className={LABEL_CLASS}>{LUT_GROUP_MINE_LABEL}</span>
          {mine.map((entry) => renderRow(entry, false))}
        </section>
      )}
    </div>
  );
}

/** 「看内容」的钮名——本仓加法（见件头第 2 条）。 */
const LUT_CONTENT_LABEL = "看内容";

/** 字节数的显示口径（这一栏是本仓加法，已记录在案）。 */
function formatSizeBytes(sizeBytes: number): string {
  if (sizeBytes < 1024) return `${sizeBytes} B`;
  if (sizeBytes < 1024 * 1024) return `${(sizeBytes / 1024).toFixed(1)} KB`;
  return `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`;
}
