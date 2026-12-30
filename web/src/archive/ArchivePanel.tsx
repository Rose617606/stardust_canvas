/** 项目归档面板（B11 · N 族两条 zip 口）—— 两条流程的**面板化**实现。
 *
 * ## 本仓形态（记录）
 *
 * | 行为 | 本仓 |
 * |---|---|
 * | 触发 | 面板里两颗钮（文案见下） |
 * | 导出落点 | 一个可留空的路径输入（留空＝服务端缺省：工作区同级目录） |
 * | 导入来源 | 一个必填的路径输入 |
 * | 导入落点 | 可留空的路径输入（留空＝服务端缺省：工作区同级目录下按原名新建） |
 * | 进度 | 只一句「正在导出项目」／「正在导入项目」——**无进度、无取消**（后端无通道，记录） |
 * | 结果面 | 面板内状态行（标题＋路径）——本仓无 toast 层（B10 记录） |
 * | 导出成功的动作 | 新标签取归档原件（`/api/local-file?path=`；**浏览器等价动作**，同例＝`files/FilePanel.tsx` 的「打开」） |
 * | 导入成功后 | **不打开**——「不碰当前工作区，之后自己打开」（O-2 记录 2 差异 3）；`#10 多项目/切画布` 单独立项（状态表待处理项） |
 * | 「当前没有打开的工作区」 | **不存在**——本仓单工作区进程恒有工作区（记录） |
 *
 * ★ 死挂载者清理：`ArchiveEntry.tsx` **已随本次删除**（连同它的用例）——
 * 本面板的现役宿主＝`shell/pages/ProjectsPage.tsx`（「项目」页）。
 *
 * ## 两条本仓加法（记录 #31）
 *
 * 1. **两个路径输入**（浏览器层没有对话框 ⇒ 只能收路径字符串；
 *    O-2 记录第 4 节已记录「上传口后置」——zip 上传那条口没做，导入收的是文件系统路径）；
 * 2. **「必填为空」的前端拦截**（路径输入可能给空 ⇒ 拦下）。
 *    只拦这一格，其余校验一概交服务端（不越权猜）。
 */

import { useState } from "react";

import { PathPickButton, type PathPickSelection } from "../components/path-pick-button";
import { Button } from "../components/ui/button";
import { localFileUrl } from "../files/filesApi";
import { ArchiveApiError, type ArchiveClient } from "./archiveApi";
import {
  ARCHIVE_EXPORT_ACTION_LABEL,
  ARCHIVE_EXPORT_DEST_LABEL,
  ARCHIVE_EXPORT_DEST_NOT_ZIP,
  ARCHIVE_EXPORT_DEST_PLACEHOLDER,
  ARCHIVE_EXPORT_FAILED,
  ARCHIVE_EXPORT_IN_PROGRESS,
  ARCHIVE_EXPORT_OPEN_LABEL,
  ARCHIVE_EXPORT_SECTION_HINT,
  ARCHIVE_EXPORT_SUCCESS,
  ARCHIVE_IMPORT_ACTION_LABEL,
  ARCHIVE_IMPORT_SECTION_HINT,
  ARCHIVE_IMPORT_DEST_LABEL,
  ARCHIVE_IMPORT_DEST_PLACEHOLDER,
  ARCHIVE_IMPORT_FAILED,
  ARCHIVE_IMPORT_IN_PROGRESS,
  ARCHIVE_IMPORT_PARTIAL,
  ARCHIVE_IMPORT_SUCCESS,
  ARCHIVE_IMPORT_ZIP_LABEL,
  ARCHIVE_IMPORT_ZIP_PICK_LABEL,
  ARCHIVE_IMPORT_ZIP_PLACEHOLDER,
  ARCHIVE_IMPORT_ZIP_REQUIRED,
  ARCHIVE_PANEL_SUBTITLE,
  ARCHIVE_PANEL_TITLE,
  type ArchiveExportResult,
  type ArchiveImportResult,
} from "./archiveConstants";

export interface ArchivePanelProps {
  client: ArchiveClient;
  /** 网关基址（导出结果「打开归档文件」的 URL 用）。 */
  baseUrl: string;
}

type RunState<T> =
  | { kind: "idle" }
  | { kind: "running" }
  | { kind: "ok"; result: T }
  | { kind: "failed"; message: string };

const FIELD_CLASS =
  "h-7 rounded-sm border border-border bg-background px-2 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
/** 两节的说明行同时承担「备份／恢复」组标题：加权到正文色，让分组一眼可见。 */
const SECTION_HINT_CLASS = "text-xs font-medium text-foreground";
/** 标签列要容下「恢复到这个文件夹（可留空）」——172px 下仍在 1024 宽窗口留足输入框。 */
const FIELD_LABEL_CLASS = "w-44 flex-none text-xs leading-tight";

/**
 * ★ P-22：后端"解包目录落工作区内"的可识别码（`project_archive.py` 的
 * `IMPORT_DEST_INSIDE_WORKSPACE_CODE`）＋本地面向用户的中文提示。
 *
 * Why 按码映射、不匹配英文文案：文案是后端可改的展示文本，码才是契约
 * （`{code, message}` 边界；`archiveApi.ts` 已把 code 透传到 `ArchiveApiError`）。
 */
const ARCHIVE_IMPORT_DEST_INSIDE_WORKSPACE_CODE = "IMPORT_DEST_INSIDE_WORKSPACE";
const ARCHIVE_IMPORT_DEST_INSIDE_WORKSPACE_HINT =
  "恢复目录不能落在当前工作区内，请换一个工作区之外的目录。";

/** 失败消息：已知码给本地化提示，其余一律透传服务端 message（不改写）。 */
function importFailureMessage(error: unknown): string {
  if (
    error instanceof ArchiveApiError &&
    error.code === ARCHIVE_IMPORT_DEST_INSIDE_WORKSPACE_CODE
  ) {
    return ARCHIVE_IMPORT_DEST_INSIDE_WORKSPACE_HINT;
  }
  return error instanceof Error ? error.message : String(error);
}

/** 「部分未恢复」判据＝missing > 0。 */
function importMissingCount(result: ArchiveImportResult): number {
  const inserted = result.opencodeSessionCount ?? 0;
  const expected = result.expectedOpencodeSessionCount ?? 0;
  return Math.max(0, expected - inserted);
}

/** 详情行：错误在时拼 `targetDir（error）`。 */
function importDetail(result: ArchiveImportResult): string {
  return result.opencodeImportError
    ? `${result.targetDir}（${result.opencodeImportError}）`
    : result.targetDir;
}

/**
 * P-140：把点选回执写回路径输入。
 *
 * Why 只认 `paths` 非空：标准 File API 不暴露绝对路径（见 `PathPickButton` 头注）；
 * 拿不到时保留用户手打的值，**不拿文件名冒充路径**——宁可没变化，也不把错的
 * 路径发去后端。
 */
function applyPickedPath(
  selection: PathPickSelection,
  apply: (value: string) => void,
): void {
  const [picked] = selection.paths;
  if (picked !== undefined) apply(picked);
}

/** 导出落点必须是一个 .zip 文件路径（P-140b：目录会被后端判成「目标已存在」400）。 */
const ZIP_FILE_EXTENSION_SUFFIX = ".zip";

function isZipFilePath(candidate: string): boolean {
  return candidate.toLowerCase().endsWith(ZIP_FILE_EXTENSION_SUFFIX);
}

export function ArchivePanel({ client, baseUrl }: ArchivePanelProps) {
  const [destPath, setDestPath] = useState("");
  const [exportState, setExportState] = useState<RunState<ArchiveExportResult>>({ kind: "idle" });
  const [zipPath, setZipPath] = useState("");
  const [destDir, setDestDir] = useState("");
  const [importState, setImportState] = useState<RunState<ArchiveImportResult>>({ kind: "idle" });
  const [importHint, setImportHint] = useState<string | null>(null);

  const exportRunning = exportState.kind === "running";
  const importRunning = importState.kind === "running";

  const runExport = async () => {
    const trimmedDest = destPath.trim();
    // Why 本地先拦：目录路径会被后端当成"目标已存在"400（真机 C:\B59），
    // 但用户真正要表达的是"保存到这个目录里"，本地提示能直接告诉它缺什么。
    if (trimmedDest !== "" && !isZipFilePath(trimmedDest)) {
      setExportState({ kind: "failed", message: ARCHIVE_EXPORT_DEST_NOT_ZIP });
      return;
    }
    setExportState({ kind: "running" });
    try {
      const result = await client.exportProjectZip(trimmedDest === "" ? undefined : trimmedDest);
      setExportState({ kind: "ok", result });
    } catch (error) {
      setExportState({
        kind: "failed",
        message: error instanceof Error ? error.message : String(error),
      });
    }
  };

  const runImport = async () => {
    const trimmedZip = zipPath.trim();
    if (trimmedZip === "") {
      setImportHint(ARCHIVE_IMPORT_ZIP_REQUIRED);
      return;
    }
    setImportHint(null);
    setImportState({ kind: "running" });
    try {
      const result = await client.importProjectZip({
        zipPath: trimmedZip,
        ...(destDir.trim() === "" ? {} : { destDir: destDir.trim() }),
      });
      setImportState({ kind: "ok", result });
    } catch (error) {
      setImportState({
        kind: "failed",
        message: importFailureMessage(error),
      });
    }
  };

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4"
      data-testid="archive-panel"
      data-action-ui-id="archive.panel"
    >
      <div className="flex flex-col gap-1">
        <div className="text-sm font-medium">{ARCHIVE_PANEL_TITLE}</div>
        <div className="text-xs text-muted-foreground">{ARCHIVE_PANEL_SUBTITLE}</div>
      </div>

      {/* ── 导出（本仓：路径输入 → 面板内状态行）── */}
      <section className="flex flex-col gap-2 rounded-sm border border-border p-3">
        <span className={SECTION_HINT_CLASS}>{ARCHIVE_EXPORT_SECTION_HINT}</span>
        <div className="flex items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className={FIELD_LABEL_CLASS}>{ARCHIVE_EXPORT_DEST_LABEL}</span>
            <input
              data-testid="archive-export-dest"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              placeholder={ARCHIVE_EXPORT_DEST_PLACEHOLDER}
              value={destPath}
              onChange={(event) => setDestPath(event.target.value)}
            />
          </label>
          <PathPickButton
            kind="save"
            testId="archive-export-dest-pick"
            onPicked={(selection) => applyPickedPath(selection, setDestPath)}
          />
          <Button
            type="button"
            size="sm"
            className="flex-none"
            data-testid="archive-export-run"
            disabled={exportRunning}
            onClick={() => void runExport()}
          >
            {ARCHIVE_EXPORT_ACTION_LABEL}
          </Button>
        </div>
        {exportState.kind === "running" && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="archive-export-status">
            {ARCHIVE_EXPORT_IN_PROGRESS}
          </div>
        )}
        {exportState.kind === "failed" && (
          <div className="flex flex-col gap-1 text-xs" role="alert" data-testid="archive-export-status">
            <span className="font-medium text-destructive">{ARCHIVE_EXPORT_FAILED}</span>
            <span className="break-all text-muted-foreground">{exportState.message}</span>
          </div>
        )}
        {exportState.kind === "ok" && (
          <div className="flex flex-col gap-1 text-xs" role="status" data-testid="archive-export-status">
            <span className="font-medium">{ARCHIVE_EXPORT_SUCCESS}</span>
            <span className="break-all text-muted-foreground">{exportState.result.filePath}</span>
            <a
              data-testid="archive-export-open"
              className="w-fit underline underline-offset-2 hover:text-foreground"
              href={localFileUrl(exportState.result.filePath, baseUrl)}
              target="_blank"
              rel="noreferrer"
            >
              {ARCHIVE_EXPORT_OPEN_LABEL}
            </a>
          </div>
        )}
      </section>

      {/* ── 导入（本仓：路径输入 → 面板内状态行）── */}
      <section className="flex flex-col gap-2 rounded-sm border border-border p-3">
        <span className={SECTION_HINT_CLASS}>{ARCHIVE_IMPORT_SECTION_HINT}</span>
        <div className="flex items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className={FIELD_LABEL_CLASS}>{ARCHIVE_IMPORT_ZIP_LABEL}</span>
            <input
              data-testid="archive-import-zip"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              placeholder={ARCHIVE_IMPORT_ZIP_PLACEHOLDER}
              value={zipPath}
              onChange={(event) => setZipPath(event.target.value)}
            />
          </label>
          <PathPickButton
            kind="file"
            accept=".zip,application/zip"
            label={ARCHIVE_IMPORT_ZIP_PICK_LABEL}
            testId="archive-import-zip-pick"
            onPicked={(selection) => applyPickedPath(selection, setZipPath)}
          />
          <Button
            type="button"
            size="sm"
            className="flex-none"
            data-testid="archive-import-run"
            disabled={importRunning}
            onClick={() => void runImport()}
          >
            {ARCHIVE_IMPORT_ACTION_LABEL}
          </Button>
        </div>
        <div className="flex items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className={FIELD_LABEL_CLASS}>{ARCHIVE_IMPORT_DEST_LABEL}</span>
            <input
              data-testid="archive-import-dest"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              placeholder={ARCHIVE_IMPORT_DEST_PLACEHOLDER}
              value={destDir}
              onChange={(event) => setDestDir(event.target.value)}
            />
          </label>
          <PathPickButton
            kind="directory"
            testId="archive-import-dest-pick"
            onPicked={(selection) => applyPickedPath(selection, setDestDir)}
          />
        </div>
        {importHint !== null && importState.kind !== "running" && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="archive-import-status">
            {importHint}
          </div>
        )}
        {importState.kind === "running" && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="archive-import-status">
            {ARCHIVE_IMPORT_IN_PROGRESS}
          </div>
        )}
        {importState.kind === "failed" && (
          <div className="flex flex-col gap-1 text-xs" role="alert" data-testid="archive-import-status">
            <span className="font-medium text-destructive">{ARCHIVE_IMPORT_FAILED}</span>
            <span className="break-all text-muted-foreground">{importState.message}</span>
          </div>
        )}
        {importState.kind === "ok" && (
          <div className="flex flex-col gap-1 text-xs" role="status" data-testid="archive-import-status">
            <span className="font-medium">
              {importMissingCount(importState.result) > 0
                ? ARCHIVE_IMPORT_PARTIAL
                : ARCHIVE_IMPORT_SUCCESS}
            </span>
            <span className="break-all text-muted-foreground">
              {importDetail(importState.result)}
            </span>
          </div>
        )}
      </section>
    </div>
  );
}
