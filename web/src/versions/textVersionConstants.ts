/** 文本版本的协议层：路径与 URL 构造器、回体形状、上限常量、文案与视图判据。
 *
 * 本模块只有纯数据与纯函数，不碰 DOM/网络，供面板、编辑器工具条与 API 客户端共用。
 *
 * URL 构造器的最后一个形参固定是 `baseUrl`：契约抽取器按 `[Bb]aseUrl$` 识别基址、
 * 代换为空串后剩下的就是路由路径。调用点统一写成 `doFetch(构造器(...), { method })`。
 *
 * 写接口（存版本/补摘要/恢复/复制到画布）按创建语义回 201；清单、正文、差异、PATCH
 * 与 DELETE 回 200。客户端只按 `{code, message}` 读错误，不靠状态码猜语义。
 */

// ── 路径常量 ──────────────────────────────────────────────────────────

/** 版本清单（`GET ?path=|assetId=`）与存版本（`POST`）——同一路径两种方法。 */
export const TEXT_VERSIONS_API_PATH = "/api/files/versions";

/** 差异：`GET`，`from` 必填；缺 `to` 时对当前盘上内容。 */
export const TEXT_VERSIONS_DIFF_API_PATH = "/api/files/versions/diff";

/** 补摘要：`POST`，201。内容来源是机械统计＋已存声明，不上模型。 */
export const TEXT_VERSIONS_SUMMARIZE_API_PATH = "/api/files/versions/summarize";

// ── URL 构造器 ───────────────────────────────────────────────────────

/** 查询串构造：按给定顺序拼键值，undefined 跳过；返回不带 `?` 的查询串，空参数返回空串，由调用方拼 `?`。 */
function toQueryString(
  entries: readonly (readonly [string, string | number | undefined])[],
): string {
  const queryParams = new URLSearchParams();
  for (const [key, value] of entries) {
    if (value === undefined) continue;
    queryParams.set(key, String(value));
  }
  return queryParams.toString();
}

/** 清单：`GET /api/files/versions?assetId=&path=`（两个键都给了才都带）。 */
export function textVersionsListPath(
  ref: { assetId?: string; path?: string },
  baseUrl: string,
): string {
  const query = toQueryString([
    ["assetId", ref.assetId || undefined],
    ["path", ref.path || undefined],
  ]);
  return `${baseUrl}${TEXT_VERSIONS_API_PATH}?${query}`;
}

/** 存版本：`POST /api/files/versions`（201）。 */
export function textVersionsCollectionPath(baseUrl: string): string {
  return `${baseUrl}${TEXT_VERSIONS_API_PATH}`;
}

/** 补摘要：`POST /api/files/versions/summarize`（201）。 */
export function textVersionsSummarizePath(baseUrl: string): string {
  return `${baseUrl}${TEXT_VERSIONS_SUMMARIZE_API_PATH}`;
}

/** 单版本：`PATCH` 与 `DELETE /api/files/versions/{id}` 共用这一路径。 */
export function textVersionPath(versionId: string, baseUrl: string): string {
  return `${baseUrl}${TEXT_VERSIONS_API_PATH}/${encodeURIComponent(versionId)}`;
}

/** 正文窗口：`GET …/{id}/content?offset=&limit=`——offset 恒发，limit 给了才发。 */
export function textVersionContentPath(
  versionId: string,
  offset: number,
  limit: number | undefined,
  baseUrl: string,
): string {
  const query = toQueryString([
    ["offset", offset],
    ["limit", limit],
  ]);
  return `${baseUrl}${TEXT_VERSIONS_API_PATH}/${encodeURIComponent(versionId)}/content?${query}`;
}

/** 恢复：`POST …/{id}/restore`（体 `{autoSnapshotNote?, nodeId?}`，201）。 */
export function textVersionRestorePath(versionId: string, baseUrl: string): string {
  return `${baseUrl}${TEXT_VERSIONS_API_PATH}/${encodeURIComponent(versionId)}/restore`;
}

/** 复制到画布：`POST …/{id}/materialize`（无体语义，201）。 */
export function textVersionMaterializePath(versionId: string, baseUrl: string): string {
  return `${baseUrl}${TEXT_VERSIONS_API_PATH}/${encodeURIComponent(versionId)}/materialize`;
}

/** 差异：`GET …/diff?from=&to=&offset=&limit=`（`from` 必填，其余给了才带）。 */
export function textVersionsDiffPath(
  params: { from: string; to?: string; offset?: number; limit?: number },
  baseUrl: string,
): string {
  const query = toQueryString([
    ["from", params.from],
    ["to", params.to || undefined],
    ["offset", params.offset],
    ["limit", params.limit],
  ]);
  return `${baseUrl}${TEXT_VERSIONS_DIFF_API_PATH}?${query}`;
}

// ── 回体形状 ─────────────────────────────────────────────────────────

/** 版本行；可选键只在有值时出现。 */
export interface TextVersionRow {
  id: string;
  assetId: string;
  seq: number;
  title: string;
  note: string;
  noteSource: string;
  contentHash: string;
  contentBytes: number;
  storedBytes: number;
  codec: string;
  storageKind: string;
  objectState: string;
  baseVersionId?: string;
  origin: string;
  restoredFromVersionId?: string;
  nodeId?: string;
  relPath?: string;
  pinned: boolean;
  createdAt: number;
}

/** 容量读数。 */
export interface TextVersionQuota {
  documentStoredBytes: number;
  workspaceStoredBytes: number;
  workspaceQuotaExceeded: boolean;
  maxPerDocument: number;
}

export interface TextVersionListResult {
  versions: TextVersionRow[];
  quota: TextVersionQuota;
}

export interface TextVersionSaveResult {
  ok: boolean;
  version: TextVersionRow;
  deduped: boolean;
  prunedIds: string[];
  quota: TextVersionQuota;
}

/** 补摘要回体：标题、备注、是否覆盖全文。 */
export interface TextVersionSummary {
  title: string;
  note: string;
  wholeDocument: boolean;
}

/** 正文窗口。 */
export interface TextVersionContent {
  content: string;
  offset: number;
  length: number;
  totalBytes: number;
  eof: boolean;
  tier: string;
}

/** 差异行：`kind` 三值区分上下文/新增/删除。 */
export interface TextVersionDiffLine {
  kind: string;
  text: string;
  oldLine?: number;
  newLine?: number;
}

/** 差异块。 */
export interface TextVersionDiffHunk {
  oldStart: number;
  oldCount: number;
  newStart: number;
  newCount: number;
  lines: TextVersionDiffLine[];
}

export interface TextVersionDiff {
  hunks: TextVersionDiffHunk[];
  offset: number;
  total: number;
  truncated: boolean;
  coarse: boolean;
  addedLines: number;
  removedLines: number;
  tier: string;
}

export interface TextVersionRestoreResult {
  ok: boolean;
  path: string;
  autoSnapshot?: TextVersionRow;
}

export interface TextVersionMaterializeResult {
  ok: boolean;
  assetId: string;
  path: string;
  name: string;
}

// ── 上限与持久键 ─────────────────────────────────────────────────────

/** 正文分页一页的字节数＝256KB。 */
export const TEXT_VERSION_CONTENT_PAGE_BYTES = 256 * 1024;

/** 距底多少像素触发加载下一页。 */
export const TEXT_VERSION_SCROLL_LOAD_THRESHOLD_PX = 400;

/** 差异开关的持久键（值 `"0"`＝关，其余＝开）。 */
export const TEXT_VERSION_DIFF_PREF_KEY = "stardust:canvas:text-version:diff-enabled";

/** 标题输入上限（后端同一上限）。 */
export const TEXT_VERSION_TITLE_MAX_CHARS = 120;

/** 备注输入上限（后端同一上限）。 */
export const TEXT_VERSION_NOTE_MAX_CHARS = 2000;

/** 恢复前自动保存的旧格式备注（整串精确匹配）。
 * 第二项是早先版本落盘的词形（明文保留）：兼容既有落盘备注文本。 */
export const TEXT_VERSION_LEGACY_RESTORE_AUTO_NOTES: readonly string[] = [
  "恢复版本前自动保存",
  "还原版本前自动保存",
  "Saved automatically before restoring a version",
];

/** 恢复前自动保存的新格式备注（带目标版本标签的模板）。 */
export const TEXT_VERSION_TARGETED_RESTORE_AUTO_NOTE_PATTERNS: readonly RegExp[] = [
  // 遗留格式兼容：早先落盘的词形与现行词「恢复」都认——既有落盘备注文本仍可解析。
  /^(?:还原|恢复)(?:到)?「.+」(?:前|时)自动保存$/,
  /^Automatically saved before restoring to .+$/,
  /^Automatically saved when restoring .+$/,
];

// ── 视图判据 ─────────────────────────────────────────────────────────

/** 保存钮该不该禁用：脏值未知时不禁用；不脏且已有版本才禁用。 */
export function shouldDisableVersionSave(state: {
  dirty: boolean | undefined;
  hasVersions: boolean;
}): boolean {
  // 三态脏值收敛成一个表达式：未知（undefined）不可禁用；已知时只有「干净且有版本」才禁用。
  return typeof state.dirty === "boolean"
    ? !state.dirty && state.hasVersions
    : false;
}

/** 是否显示「当前」标：只有明确不脏时才显示。 */
export function shouldShowCurrentVersionTag(dirty: boolean | undefined): boolean {
  const explicitlyDirty = dirty === true;
  return !explicitlyDirty;
}

/** 版本标签：用户标题优先；否则按 origin 三档给固定标签；再没有就是「版本 N」。 */
export function resolveTextVersionLabel(
  version: Pick<TextVersionRow, "title" | "origin">,
  position: number,
): string {
  const title = version.title.trim();
  if (title.length > 0) return title;
  switch (version.origin) {
    case "initial":
      return TEXT_VERSION_INITIAL_LABEL;
    case "restore":
      return TEXT_VERSION_RESTORE_SNAPSHOT_LABEL;
    case "agent":
      return TEXT_VERSION_AGENT_SNAPSHOT_LABEL;
    default:
      return textVersionUnnamedLabel(position);
  }
}

/** 版本序号表：列表最新在前，所以位置 = 长度 − 下标（最早那条是「版本 1」）。 */
export function textVersionNumbers(versions: readonly { id: string }[]): Map<string, number> {
  const numbers = new Map<string, number>();
  let index = 0;
  while (index < versions.length) {
    numbers.set(versions[index].id, versions.length - index);
    index += 1;
  }
  return numbers;
}

/** `Intl` 两位数字选项（时/分共用）。 */
const TWO_DIGIT: "2-digit" = "2-digit";

/** 时间显示：zh-CN 的「月/日 时:分」；格式化异常时退回本地全格式。 */
export function formatVersionTimestamp(ms: number): string {
  const date = new Date(ms);
  const options: Intl.DateTimeFormatOptions = {
    month: "short",
    day: "numeric",
    hour: TWO_DIGIT,
    minute: TWO_DIGIT,
  };
  try {
    const formatter = new Intl.DateTimeFormat("zh-CN", options);
    return formatter.format(date);
  } catch {
    return date.toLocaleString();
  }
}

/** 这条备注是不是恢复前的自动保存标记：旧格式整串匹配或新格式模板匹配。 */
export function isRestoreOperationNote(note: string): boolean {
  if (TEXT_VERSION_LEGACY_RESTORE_AUTO_NOTES.includes(note)) return true;
  return TEXT_VERSION_TARGETED_RESTORE_AUTO_NOTE_PATTERNS.some((pattern) => pattern.test(note));
}

/** 恢复动作行写入的备注文案（模板见下）。 */
export function restoreTargetNote(label: string): string {
  return "恢复「" + label + "」时自动保存";
}

// ── 文案 ─────────────────────────────────────────────────────────────

export const TEXT_VERSION_PANEL_TITLE = "文本版本";
export const TEXT_VERSION_PANEL_SUBTITLE =
  "版本历史：查看内容与差异、保存、命名、恢复、复制到画布（接口为 /api/files/versions 的九条）";

export const TEXT_VERSION_DOCUMENT_LABEL = "文档";
export const TEXT_VERSION_DOCUMENT_EMPTY = "画布上找不到带文件的文本文档";
export const TEXT_VERSION_DOCUMENT_RELOAD = "重新加载文档";

export const TEXT_VERSION_HISTORY_TITLE = "历史版本";
export const TEXT_VERSION_EMPTY = "暂无历史版本";
export const TEXT_VERSION_CURRENT_TAG = "当前";
export const TEXT_VERSION_NAME_LABEL = "命名";
export const TEXT_VERSION_SAVE_TITLE = "保存版本";
export const TEXT_VERSION_SAVE_NO_CHANGES = "没有新的修改";
export const TEXT_VERSION_SAVE_FAILED = "保存版本失败";
export const TEXT_VERSION_SAVED = "已保存版本";
export const TEXT_VERSION_SAVING_LABEL = "保存中…";
export const TEXT_VERSION_SAVING_STATUS = "正在保存版本…";
export const TEXT_VERSION_CONFIRM_SAVE = "保存";
export const TEXT_VERSION_AI_NOTE_FAILED = "AI 生成失败，请手动填写";

export const TEXT_VERSION_NAME_DIALOG_TITLE = "命名版本";
export const TEXT_VERSION_TITLE_FIELD_LABEL = "标题";
export const TEXT_VERSION_NOTE_FIELD_LABEL = "备注";
export const TEXT_VERSION_NOTE_PLACEHOLDER = "这个版本改了什么？";
export const TEXT_VERSION_AI_NOTE = "AI 一键填写";
export const TEXT_VERSION_AI_NOTE_GENERATING = "生成中…";
export const TEXT_VERSION_SUMMARY_FAILED = "生成失败，请手动填写";

export const TEXT_VERSION_BACK_LABEL = "返回编辑";
export const TEXT_VERSION_PREVIOUS_LABEL = "上一个版本";
export const TEXT_VERSION_NEXT_LABEL = "下一个版本";
export const TEXT_VERSION_DIFF_TOGGLE_LABEL = "与当前对比";
export const TEXT_VERSION_COPY_TO_CANVAS_LABEL = "复制到画布";
export const TEXT_VERSION_RESTORE_LABEL = "恢复此版本";
export const TEXT_VERSION_RESTORE_NO_CHANGES = "现有内容就是这个版本";
export const TEXT_VERSION_NO_CHANGES = "与当前内容一致，没有差异。";
export const TEXT_VERSION_CONTENT_MISSING_HINT =
  "这个版本的内容没有随项目一起导出，只留下标题和备注。";
export const TEXT_VERSION_DIFF_COARSE = "改动量太大，只展示合并后的变更区。";

export const TEXT_VERSION_RESTORED = "已恢复该版本";
export const TEXT_VERSION_RESTORED_WITH_SNAPSHOT = "已恢复，恢复前的内容已存为新版本";
export const TEXT_VERSION_RESTORE_FAILED = "恢复失败";
export const TEXT_VERSION_COPIED_TO_CANVAS = "已复制到画布";
export const TEXT_VERSION_COPY_FAILED = "复制到画布失败";
export const TEXT_VERSION_LOADING = "加载中…";

/** 差异截断提示：仅显示前 count 处。 */
export function textVersionDiffTruncatedNotice(count: number): string {
  return "改动太多，这里只列出前 " + count + " 处。";
}

/** 无标题版本的序号标签：版本 N。 */
export function textVersionUnnamedLabel(position: number): string {
  return "版本 " + position;
}

export const TEXT_VERSION_INITIAL_LABEL = "初始版本";
export const TEXT_VERSION_RESTORE_SNAPSHOT_LABEL = "恢复前的内容";
export const TEXT_VERSION_AGENT_SNAPSHOT_LABEL = "Agent 动手修改之前自动存一份";
