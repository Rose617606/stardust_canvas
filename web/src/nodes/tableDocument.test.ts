/** `.htable` 文档的纯编辑操作（P-269 表格编辑器的数据面）。
 *
 * 形状出处：后端 `src/canvas/table_node.py` 的 `create_empty_document`
 * （`{version, columns[], rows[]}`、列 `{id,title,type,visible,width}`、行 `{cells}`）
 * 与 `serialize_table_document`（`JSON.stringify(doc, null, 2)`）。
 *
 * 这些函数只做不可变数据变换，不碰 DOM / 网络——编辑器与大浮层都吃它。
 */

import { describe, expect, it } from "vitest";

import {
  cellTextOf,
  parseTableDocument,
  serializeTableDocument,
  tableDocumentWithCell,
  tableDocumentWithColumnAppended,
  tableDocumentWithColumnRemoved,
  tableDocumentWithColumnTitle,
  tableDocumentWithRowAppended,
  tableDocumentWithRowRemoved,
  type TableDocument,
} from "./tableDocument";

function emptyDocument(): TableDocument {
  return {
    version: 1,
    columns: [{ id: "c1", title: "文本", type: "text", visible: true, width: 200 }],
    rows: [],
  };
}

describe("tableDocumentWithCell", () => {
  it("写入指定行的单元格（不可变：原文档不动）", () => {
    const before: TableDocument = {
      columns: [{ id: "c1", title: "书名", type: "text" }],
      rows: [{ cells: { c1: "旧" } }],
    };
    const after = tableDocumentWithCell(before, 0, 0, "新");

    expect(cellTextOf(after.rows[0], after.columns[0], 0)).toBe("新");
    expect(cellTextOf(before.rows[0], before.columns[0], 0)).toBe("旧");
  });

  it("number 列：能无损转回就存数字，空串存空，输入中间态原样留着", () => {
    const doc: TableDocument = {
      columns: [
        { id: "c1", title: "评分", type: "number" },
        { id: "c2", title: "备注", type: "text" },
      ],
      rows: [{ cells: {} }],
    };

    const numeric = tableDocumentWithCell(doc, 0, 0, " 8.5 ");
    expect(numeric.rows[0].cells?.c1).toBe(8.5);

    const cleared = tableDocumentWithCell(doc, 0, 0, "   ");
    expect(cleared.rows[0].cells?.c1).toBe("");

    // `"1."` 不能转成 1：受控输入框靠这个可逆判据才打得出 `1.5`。
    const typing = tableDocumentWithCell(doc, 0, 0, "1.");
    expect(typing.rows[0].cells?.c1).toBe("1.");
    expect(String(typing.rows[0].cells?.c1)).toBe("1.");

    const text = tableDocumentWithCell(doc, 0, 0, "八点五");
    expect(text.rows[0].cells?.c1).toBe("八点五");

    const plain = tableDocumentWithCell(doc, 0, 1, " 留白 ");
    expect(plain.rows[0].cells?.c2).toBe(" 留白 ");
  });

  it("行/列下标越界：原样退回（防御，不造行）", () => {
    const doc = emptyDocument();
    expect(tableDocumentWithCell(doc, 3, 0, "x")).toBe(doc);
    expect(tableDocumentWithCell(doc, -1, 0, "x")).toBe(doc);
    expect(tableDocumentWithCell(doc, 0, 9, "x")).toBe(doc);
  });
});

describe("行操作", () => {
  it("追加行：末尾多一个空 cells 行", () => {
    const doc = tableDocumentWithRowAppended(emptyDocument());
    expect(doc.rows).toHaveLength(1);
    expect(doc.rows[0].cells).toEqual({});
  });

  it("删除行：按下标删；越界原样退回", () => {
    const doc: TableDocument = {
      columns: [{ id: "c1" }],
      rows: [{ cells: { c1: "a" } }, { cells: { c1: "b" } }],
    };
    const after = tableDocumentWithRowRemoved(doc, 0);
    expect(after.rows).toHaveLength(1);
    expect(after.rows[0].cells?.c1).toBe("b");
    expect(tableDocumentWithRowRemoved(doc, 9)).toBe(doc);
  });
});

describe("列操作", () => {
  it("追加列：id 不与已有列撞（c1 占用 ⇒ c2）", () => {
    const doc = tableDocumentWithColumnAppended(emptyDocument());
    expect(doc.columns).toHaveLength(2);
    expect(doc.columns[1].id).toBe("c2");
    expect(doc.columns[1].title).toBe("新列");
  });

  it("追加列：已有任意 id 时也取第一个空位", () => {
    const doc = tableDocumentWithColumnAppended({
      columns: [{ id: "c1" }, { id: "c3" }],
      rows: [],
    });
    expect(doc.columns[2].id).toBe("c2");
  });

  it("改列标题：只动那一列", () => {
    const doc = tableDocumentWithColumnTitle(emptyDocument(), 0, "书目");
    expect(doc.columns[0].title).toBe("书目");
    expect(tableDocumentWithColumnTitle(doc, 5, "x")).toBe(doc);
  });

  it("删列：列没了，行里那一格的键也一起清掉", () => {
    const doc: TableDocument = {
      columns: [{ id: "c1" }, { id: "c2" }],
      rows: [{ cells: { c1: "a", c2: "b" } }],
    };
    const after = tableDocumentWithColumnRemoved(doc, 0);
    expect(after.columns.map((column) => column.id)).toEqual(["c2"]);
    expect(after.rows[0].cells).toEqual({ c2: "b" });
    expect(tableDocumentWithColumnRemoved(doc, 5)).toBe(doc);
  });
});

describe("serializeTableDocument", () => {
  it("与后端同形：JSON.stringify(doc, null, 2)（中文不转义、空数组紧凑）", () => {
    const text = serializeTableDocument(emptyDocument());
    expect(text).toContain('"title": "文本"');
    expect(text).toContain('"rows": []');
    expect(JSON.parse(text)).toEqual(emptyDocument());
  });
});

describe("parseTableDocument", () => {
  it("往返：parse(serialize(doc)) 不丢列/行/列类型；空表也原样回来", () => {
    const doc: TableDocument = {
      version: 2,
      columns: [
        { id: "c1", title: "书名", type: "text", visible: true, width: 200 },
        { id: "c2", title: "评分", type: "number", visible: false, width: 120 },
      ],
      rows: [
        { cells: { c1: "思考快与慢", c2: 8.1 } },
        { cells: { c1: "", c2: "" } },
      ],
    };
    const serialized = serializeTableDocument(doc);
    const parsed = parseTableDocument(serialized);

    expect(parsed).toEqual(doc);
    expect(serializeTableDocument(parsed as TableDocument)).toBe(serialized);

    const empty: TableDocument = { version: 1, columns: [], rows: [] };
    expect(parseTableDocument(serializeTableDocument(empty))).toEqual(empty);
  });

  it("坏输入/缺字段/类型不对：不炸、按缺省兜底（空文件回 null）", () => {
    expect(parseTableDocument("")).toBeNull();

    // 缺 rows：空数组兜底（与缺 columns 的 null 区分开）。
    const missingRows = parseTableDocument('{"columns":[]}');
    expect(missingRows?.columns).toEqual([]);
    expect(missingRows?.rows).toEqual([]);
    expect(missingRows?.version).toBeUndefined();

    // 类型不对：version 不是数字 ⇒ undefined；rows 不是数组 ⇒ 空数组兜底。
    expect(parseTableDocument('{"version":"1","columns":[],"rows":[]}')?.version).toBeUndefined();
    expect(parseTableDocument('{"columns":[],"rows":"不是数组"}')?.rows).toEqual([]);
  });
});
