/** `.htable` 文档的形状与纯编辑操作（无 React、无网络）。
 *
 * 形状与序列化口径**逐条照后端**（`src/canvas/table_node.py`）：
 * - `create_empty_document`：`{version, columns[], rows[]}`；
 *   列 `{id, title, type, visible, width}`，行 `{cells}`（cells 按列 id 存值）；
 * - `serialize_table_document`：`JSON.stringify(doc, null, 2)`——
 *   中文不转义、空数组/空对象紧凑（Python `json.dumps(indent=2)` 在这三处与 JS 同形）。
 *
 * Why 把纯函数单独放一个文件：大浮层编辑器（`TableEditor.tsx`）与卡面
 * （`TableNode.tsx`）都要用同一套变换；放在任一侧都会让另一侧反向依赖。
 * 这里只做**不可变**变换：每次返回新文档，调用方拿旧文档与新文档直接比。
 */

/** 列（后端 `TableColumn` 的形状；缺键按缺省语义处理）。 */
export interface TableColumn {
  id?: string;
  title?: string;
  type?: string;
  visible?: boolean;
  width?: number;
}

/** 一行：`cells` 是「列 id → 值」的字典。 */
export interface TableRow {
  cells?: Record<string, unknown>;
}

/** `.htable` 文档。 */
export interface TableDocument {
  version?: number;
  columns: TableColumn[];
  rows: TableRow[];
}

/** 数字列的类型名（后端 `NUMBER_FIELD_TYPE`）。 */
export const TABLE_NUMBER_COLUMN_TYPE = "number";
/** 新列的类型（后端 `DEFAULT_FIELD_TYPE`）。 */
export const TABLE_TEXT_COLUMN_TYPE = "text";
/** 新列的默认标题（本仓加法：后端建空表那列叫 `Text`，编辑器新增列用中文提示词）。 */
export const NEW_TABLE_COLUMN_TITLE = "新列";
/** 新列默认宽（后端 `DEFAULT_COLUMN_WIDTH` = 200，`table_node.py` 的量）。 */
export const NEW_TABLE_COLUMN_WIDTH = 200;
/** 列 id 前缀（后端 `new_column_id` 的 `c` 前缀；这里只在新增列时避撞用）。 */
const COLUMN_ID_PREFIX = "c";

/** `.htable` 正文 → 文档。**形状不对不抛**：回 `null` 让调用方出声
 *（`parseTableDocument` 同族；这里把"坏文档"与"空文档"分开报，卡片上可辨）。
 *
 * 判据逐条：非对象 / `columns` 不是数组 → 坏文档（回 `null`）；列里非对象的项丢掉；
 * 行里非对象的项丢掉——**丢掉要数出来**，别让"少画了几行"变成静默。 */
export function parseTableDocument(raw: string): TableDocument | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null) return null;
  const record = parsed as Record<string, unknown>;
  if (!Array.isArray(record.columns)) return null;
  const columns = record.columns.filter(
    (column): column is TableColumn => typeof column === "object" && column !== null,
  );
  const rows = Array.isArray(record.rows)
    ? record.rows.filter((row): row is TableRow => typeof row === "object" && row !== null)
    : [];
  return { version: typeof record.version === "number" ? record.version : undefined, columns, rows };
}

/** 可见列（本文件按 `visible !== false` 筛）。 */
export function visibleTableColumns(document: TableDocument | null): TableColumn[] {
  if (document === null) return [];
  return document.columns.filter((column) => column.visible !== false);
}

/** 一个单元格的显示值（`cells` 是按列 id 存的；取不到就空串）。 */
export function cellTextOf(row: TableRow, column: TableColumn, index: number): string {
  const cells = row.cells ?? {};
  const key = column.id ?? String(index);
  const value = cells[key];
  if (value === undefined || value === null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

/** 文档 → 落盘字节。**与后端 `serialize_table_document` 同形**（`JSON.stringify(doc, null, 2)`）。 */
export function serializeTableDocument(document: TableDocument): string {
  return JSON.stringify(document, null, 2);
}

/** 拷贝成可安全改的新文档（行列浅拷贝；cells 深一层就够——值是标量）。 */
function cloneDocument(document: TableDocument): TableDocument {
  return {
    version: document.version,
    columns: document.columns.map((column) => ({ ...column })),
    rows: document.rows.map((row) => ({ cells: { ...(row.cells ?? {}) } })),
  };
}

/** 单元格输入的归一化：数字列**只在能无损转回同一个字符串时**存数字
 *  （后端 `type: "number"` 的语义；`"8.5"` → `8.5`）。
 *
 *  Why 要求 `String(parsed) === trimmed`：输入框是受控的。`"1."` 若被转成 `1`，
 *  光标下那一点当场消失，`"1.5"` 就永远打不出来；`"01"` 也会被改写。
 *  无损判据同时保住"数字列存数字"与"正在输入的中间态照旧留着"。
 *  空串仍存空串（清空一个数字单元格不该变成 `0`）。 */
export function normalizeTableCellValue(column: TableColumn, raw: string): unknown {
  if (column.type !== TABLE_NUMBER_COLUMN_TYPE) return raw;
  const trimmed = raw.trim();
  if (trimmed === "") return "";
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) && String(parsed) === trimmed ? parsed : raw;
}

/** 写一个单元格。形状不对 → 原值返回（防御：不凭空造行/列）。
 *
 *  参数用**下标**而不是列对象：调用方（编辑器）按下标迭代，列对象可能是深拷贝出来的
 *  另一份，用对象身份找行键会落空。 */
export function tableDocumentWithCell(
  document: TableDocument,
  rowIndex: number,
  columnIndex: number,
  rawValue: string,
): TableDocument {
  if (!Number.isInteger(rowIndex) || rowIndex < 0 || rowIndex >= document.rows.length) {
    return document;
  }
  if (!Number.isInteger(columnIndex) || columnIndex < 0 || columnIndex >= document.columns.length) {
    return document;
  }
  const column = document.columns[columnIndex];
  const key = column.id ?? String(columnIndex);
  const next = cloneDocument(document);
  next.rows[rowIndex].cells = {
    ...(next.rows[rowIndex].cells ?? {}),
    [key]: normalizeTableCellValue(column, rawValue),
  };
  return next;
}

/** 末尾追加一个空行。 */
export function tableDocumentWithRowAppended(document: TableDocument): TableDocument {
  const next = cloneDocument(document);
  next.rows.push({ cells: {} });
  return next;
}

/** 删一行。越界 → 原值返回。 */
export function tableDocumentWithRowRemoved(
  document: TableDocument,
  rowIndex: number,
): TableDocument {
  if (!Number.isInteger(rowIndex) || rowIndex < 0 || rowIndex >= document.rows.length) {
    return document;
  }
  const next = cloneDocument(document);
  next.rows.splice(rowIndex, 1);
  return next;
}

/** 取第一个没被占用的列 id（`c1`、`c2`…）。 */
function nextColumnId(columns: readonly TableColumn[]): string {
  const taken = new Set(columns.map((column) => column.id).filter((id): id is string => typeof id === "string"));
  let counter = 1;
  while (taken.has(`${COLUMN_ID_PREFIX}${counter}`)) counter += 1;
  return `${COLUMN_ID_PREFIX}${counter}`;
}

/** 追加一列（text 类型、默认宽）。 */
export function tableDocumentWithColumnAppended(document: TableDocument): TableDocument {
  const next = cloneDocument(document);
  next.columns.push({
    id: nextColumnId(document.columns),
    title: NEW_TABLE_COLUMN_TITLE,
    type: TABLE_TEXT_COLUMN_TYPE,
    visible: true,
    width: NEW_TABLE_COLUMN_WIDTH,
  });
  return next;
}

/** 改列标题。越界 → 原值返回。 */
export function tableDocumentWithColumnTitle(
  document: TableDocument,
  columnIndex: number,
  title: string,
): TableDocument {
  if (!Number.isInteger(columnIndex) || columnIndex < 0 || columnIndex >= document.columns.length) {
    return document;
  }
  const next = cloneDocument(document);
  next.columns[columnIndex].title = title;
  return next;
}

/** 删一列：列没掉，行里那一格的键也清掉（不留孤儿数据）。越界 → 原值返回。 */
export function tableDocumentWithColumnRemoved(
  document: TableDocument,
  columnIndex: number,
): TableDocument {
  if (!Number.isInteger(columnIndex) || columnIndex < 0 || columnIndex >= document.columns.length) {
    return document;
  }
  const removedId = document.columns[columnIndex].id;
  const next = cloneDocument(document);
  next.columns.splice(columnIndex, 1);
  if (removedId !== undefined) {
    for (const row of next.rows) {
      if (row.cells !== undefined) delete row.cells[removedId];
    }
  }
  return next;
}
