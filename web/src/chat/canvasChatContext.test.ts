/** P-320 画布节点引用（聊天窗）——纯逻辑契约。
 *
 * 判据来源：
 * - **触发面**：`@` 触发式 `/@([^\s@]*)$/`（`buildAtTriggerExtension`）；
 *   选中后的正文标记文本＝`@[<path>]`（`serializeMentionToken`；
 *   chip 的 plain-text 序列化逐字同形，一带）；
 *   附件行形状 `{path, nodeId}`（`commitFiles` 的 `payloadFrom`）——
 *   本版帧字段按派单扩成 `{id,type,name,assetId,path}`。
 * - **本版形态**（派单）：A 画布选中节点＝默认引用；B `@` 精确追加；汇成一个
 *   `context.nodes`（id 去重、顺序稳定）；发送时拍快照。
 */

import { describe, expect, it } from "vitest";

import {
  findMentionTrigger,
  insertMentionAtTrigger,
  isReferenceEligible,
  mentionPathsInOrder,
  mergeContextNodes,
  nodesForMentionPaths,
  readCanvasChatNode,
  serializeMentionToken,
  toCanvasNodeAttachments,
  type CanvasChatNode,
} from "./canvasChatContext";

function node(overrides: Partial<CanvasChatNode> & { id: string }): CanvasChatNode {
  return {
    type: "image",
    name: overrides.id,
    path: `assets/${overrides.id}.png`,
    selected: false,
    ...overrides,
  };
}

describe("readCanvasChatNode：画布节点 → 聊天引用", () => {
  it("name/path 取 data 里的字符串，assetId 取节点顶层（与 useCanvasDocument 同源）", () => {
    const chatNode = readCanvasChatNode({
      id: "n-1",
      type: "image",
      selected: true,
      assetId: "a-1",
      data: { name: "封面", path: "images/a.png" },
    });
    expect(chatNode).toEqual({
      id: "n-1",
      type: "image",
      name: "封面",
      assetId: "a-1",
      path: "images/a.png",
      selected: true,
    });
  });

  it("name 缺失退到 type、再退到 id（气泡与选择器都要有可读的字）", () => {
    expect(readCanvasChatNode({ id: "n-1", type: "video" }).name).toBe("video");
    expect(readCanvasChatNode({ id: "n-1" }).name).toBe("n-1");
    expect(
      readCanvasChatNode({ id: "n-1", type: "video", data: { name: "   " } }).name,
    ).toBe("video");
  });

  it("path 空白/非字符串 ⇒ 没有 path（不拿空白骗网关）", () => {
    expect(
      readCanvasChatNode({ id: "n-1", data: { path: "   " } }).path,
    ).toBeUndefined();
    expect(
      readCanvasChatNode({ id: "n-1", data: { path: 42 } }).path,
    ).toBeUndefined();
  });

  it("assetId 空白串不收", () => {
    expect(readCanvasChatNode({ id: "n-1", assetId: "  " }).assetId).toBeUndefined();
  });
});

describe("isReferenceEligible：引用资格＝有非空 path", () => {
  it("有 path 才算；没 path 的（帧组／懒建空卡）不进引用", () => {
    expect(isReferenceEligible(node({ id: "a" }))).toBe(true);
    expect(isReferenceEligible(node({ id: "b", path: undefined }))).toBe(false);
    expect(isReferenceEligible(node({ id: "c", path: "" }))).toBe(false);
  });
});

describe("serializeMentionToken：正文里的标记文本形态", () => {
  it("序列化为 `@[<path>]`（逐字）", () => {
    expect(serializeMentionToken("images/a.png")).toBe("@[images/a.png]");
  });

  it("空 path ⇒ 空串（`if (!path2) return \"\";`）", () => {
    expect(serializeMentionToken("")).toBe("");
  });
});

describe("findMentionTrigger：`@` 触发（正则逐字）", () => {
  it("光标处的 `@query` 命中：query 是 @ 之后到光标之间的非空白串", () => {
    expect(findMentionTrigger("看 @封面", 5)).toEqual({
      query: "封面",
      start: 2,
      end: 5,
    });
  });

  it("只看光标之前的文字：光标后面的字不参与", () => {
    // `@封面 后面` 的码元：@=0 封=1 面=2 空=3 ⇒ 光标 2 时只看得到 "@封"
    expect(findMentionTrigger("@封面 后面", 2)).toEqual({
      query: "封",
      start: 0,
      end: 2,
    });
  });

  it("空白/换行/第二个 @ 都截断 query（`[^\\s@]*`）", () => {
    expect(findMentionTrigger("@a b", 4)).toBeNull();
    expect(findMentionTrigger("@a\nb", 4)).toBeNull();
    // "@@x"：只有最后一个 @ 起算（同一个正则）
    expect(findMentionTrigger("@@x", 3)).toEqual({ query: "x", start: 1, end: 3 });
  });

  it("没有 @ ⇒ null；@ 在光标之后也不命中", () => {
    expect(findMentionTrigger("普通文字", 4)).toBeNull();
    expect(findMentionTrigger("@x", 0)).toBeNull();
  });

  it("光标越界先夹回 [0, text.length]（外部调用防御）", () => {
    expect(findMentionTrigger("@ab", 99)).toEqual({ query: "ab", start: 0, end: 3 });
    expect(findMentionTrigger("@ab", -1)).toBeNull();
  });
});

describe("insertMentionAtTrigger：精确替换触发段 + 追加空格", () => {
  it("把 `@query` 整段换成 `@[path] `（chain deleteRange + insert + \" \"）", () => {
    const text = "看 @封面，谢谢";
    const trigger = findMentionTrigger("看 @封面", 5)!;
    const result = insertMentionAtTrigger(text, trigger, "images/封面.png");
    expect(result.text).toBe("看 @[images/封面.png] ，谢谢");
    expect(result.caret).toBe("看 @[images/封面.png] ".length);
  });

  it("只替换触发段：前后文字一字不动", () => {
    const text = "前 @a 后";
    const result = insertMentionAtTrigger(text, { query: "a", start: 2, end: 4 }, "p.png");
    expect(result.text).toBe("前 @[p.png]  后");
  });
});

describe("mentionPathsInOrder：从正文里读回标记", () => {
  it("按出现顺序读出所有 `@[path]`（重复也读出来，去重是合并那一步的事）", () => {
    expect(mentionPathsInOrder("@[a.png] 中间 @[b.png] 又来 @[a.png]")).toEqual([
      "a.png",
      "b.png",
      "a.png",
    ]);
  });

  it("普通 @ 文本不是标记，不读", () => {
    expect(mentionPathsInOrder("@封面 @[a.png]")).toEqual(["a.png"]);
  });

  it("标记不跨行（换行截断，防一个未闭合的方括号把后文全吞了）", () => {
    expect(mentionPathsInOrder("@[a.png\n]")).toEqual([]);
  });
});

describe("mergeContextNodes：同一个 context.nodes（id 去重、顺序稳定）", () => {
  it("选中在前、@ 追加在后；同 id 只留第一次出现的那条", () => {
    const selected = [node({ id: "n-1" }), node({ id: "n-2" })];
    const mentioned = [node({ id: "n-2", name: "重复" }), node({ id: "n-3" })];
    expect(mergeContextNodes(selected, mentioned).map((entry) => entry.id)).toEqual([
      "n-1",
      "n-2",
      "n-3",
    ]);
  });

  it("★ 同 id 两处出现且 name 不同 ⇒ 保留先来的那条（不是后来的覆盖）", () => {
    const selected = [node({ id: "n-1", name: "先来的", path: "a.png" })];
    const mentioned = [node({ id: "n-1", name: "后来的", path: "b.md" })];
    const merged = mergeContextNodes(selected, mentioned);

    expect(merged).toHaveLength(1);
    expect(merged[0]?.name).toBe("先来的");
    expect(merged[0]?.path).toBe("a.png");
  });

  it("空表随便给：顺序完全由输入顺序决定（不排序、不按字母重排）", () => {
    expect(mergeContextNodes([], [node({ id: "z" }), node({ id: "a" })])).toEqual([
      expect.objectContaining({ id: "z" }),
      expect.objectContaining({ id: "a" }),
    ]);
  });
});

describe("nodesForMentionPaths：正文标记 → 节点（按标记顺序）", () => {
  const nodes = [node({ id: "n-1", path: "a.png" }), node({ id: "n-2", path: "b.png" })];

  it("按标记顺序回节点；同一个 path 取画布顺序里的第一个", () => {
    expect(
      nodesForMentionPaths(nodes, ["b.png", "a.png"]).map((entry) => entry.id),
    ).toEqual(["n-2", "n-1"]);
  });

  it("找不到的 path 跳过（不造一个假节点）", () => {
    expect(nodesForMentionPaths(nodes, ["missing.png"])).toEqual([]);
  });
});

describe("toCanvasNodeAttachments：发帧体（`{id,type,name,assetId,path}`）", () => {
  it("只带有 path 的；可选字段缺就不出键（帧里不写 undefined）", () => {
    const attachments = toCanvasNodeAttachments([
      node({ id: "n-1", assetId: "a-1", type: "image", name: "封面" }),
      node({ id: "n-2", path: "" }),
      node({ id: "n-3", path: "tables/t.json", type: "table", name: "表" }),
    ]);
    expect(attachments).toEqual([
      {
        id: "n-1",
        type: "image",
        name: "封面",
        assetId: "a-1",
        path: "assets/n-1.png",
      },
      { id: "n-3", type: "table", name: "表", path: "tables/t.json" },
    ]);
    expect(Object.keys(attachments[1])).not.toContain("assetId");
  });
});
