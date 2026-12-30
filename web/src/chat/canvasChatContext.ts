/** 画布节点引用（聊天窗）——纯逻辑：选中集 → 引用、`@` 触发器、正文标记、发帧体。
 *
 * ## 对位到哪几格
 *
 * | 行为 | 本仓 |
 * |---|---|
 * | `@` 触发 | `findMentionTrigger`：光标前文本跑 `/@([^\s@]*)$/`，命中就把 `{query, rect, triggerRange}` 交给宿主；本版没有 Tiptap，坐标只用于"替换哪一段"，弹层锚在输入区 |
 * | 选中后正文 | `insertMentionAtTrigger`：删触发段 → 插 chip → 补一个空格；光标落到插入之后 |
 * | 标记文本形态 | `serializeMentionToken`：`@[<path>]` |
 * | 发帧附件 | `toCanvasNodeAttachments`：帧字段按既定形状 `{id,type,name,assetId,path}` |
 * | 去重/顺序 | `mergeContextNodes` / `nodesForMentionPaths`：按节点 id 去重（Map，首见顺序） |
 *
 * ## 本版三条形态（既定形状）
 *
 * - **A**：画布选中节点＝默认引用（`selected === true` 且**有 path**）；
 * - **B**：输入框 `@` 唤起节点选择器，选中后按标记文本精确追加；
 * - 两者汇成同一个 `context.nodes`（id 去重、顺序稳定：选中在前、`@` 按正文出现顺序）；
 *   发送时**拍快照**（`toCanvasNodeAttachments`），不实时推。
 *
 * **没有 path 的节点不算引用**：`resolveAttachments` 对每条 `a.path` 做
 * `safeResolve`，失败即 `log.warn` + 丢——本版在 UI 这一层先筛掉，
 * 网关那一层再按同一判据挡一次（两侧同判据，不是两份口径）。
 */

/** 画布节点在聊天这一层的投影（React Flow 节点 / 注入面都用这个形状）。 */
export interface CanvasChatNode {
  id: string;
  type: string;
  name: string;
  /** 工作区相对路径；空/缺＝**不是可引用节点**（与后端 `safeResolve` 闸同一判据）。 */
  path?: string;
  assetId?: string;
  selected: boolean;
}

/** 发帧体的一条（任务书钉的形状）。`path` 恒在（不合格的条目进不来）。 */
export interface CanvasNodeAttachment {
  id: string;
  type: string;
  name: string;
  assetId?: string;
  path: string;
}

/** 画布节点在聊天这一层**可只读**的最小源形状（React Flow 节点满足它）。 */
export interface CanvasChatNodeSource {
  id: string;
  type?: string;
  selected?: boolean;
  assetId?: string;
  data?: Record<string, unknown>;
}

/** `@` 触发正则：`/@([^\s@]*)$/`。 */
const MENTION_TRIGGER_PATTERN = /@([^\s@]*)$/;

/** 正文标记的读取正则：`@[<path>]`，不跨行（未闭合方括号不许吞掉后文）。 */
const MENTION_TOKEN_PATTERN = /@\[([^\]\n]+)\]/g;

/** 一个 `@` 触发现场：`start`/`end` 是**待替换区间**（`@` 与 query 都在内）。 */
export interface MentionTrigger {
  query: string;
  start: number;
  end: number;
}

function readNonEmptyString(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return trimmed === "" ? undefined : trimmed;
}

/** 画布节点 → 聊天引用。`name` 退到 `type`、再退到 `id`：选择器与气泡都要有可读的字。 */
export function readCanvasChatNode(source: CanvasChatNodeSource): CanvasChatNode {
  const type = typeof source.type === "string" ? source.type : "";
  const data = source.data;
  const name =
    readNonEmptyString(data?.name) ?? (type !== "" ? type : source.id);
  const path = readNonEmptyString(data?.path);
  const assetId = readNonEmptyString(source.assetId);
  return {
    id: source.id,
    type,
    name,
    ...(path === undefined ? {} : { path }),
    ...(assetId === undefined ? {} : { assetId }),
    selected: source.selected === true,
  };
}

/** 引用资格：有非空 path。判据同网关 `_read_canvas_node_attachment`（一个口径两处用）。 */
export function isReferenceEligible(node: CanvasChatNode): boolean {
  return typeof node.path === "string" && node.path !== "";
}

/** `serializeMentionToken`取值：`@[<path>]`；空 path 回空串。 */
export function serializeMentionToken(path: string): string {
  if (!path) return "";
  return `@[${path}]`;
}

/** 光标处的 `@` 触发。只看**光标之前**（`slice(0, offset)`）的最后一个
 *  `@query`（query 不含空白与 `@`）。没有命中回 `null`。 */
export function findMentionTrigger(
  text: string,
  caret: number,
): MentionTrigger | null {
  const offset = Math.min(Math.max(caret, 0), text.length);
  const before = text.slice(0, offset);
  const match = MENTION_TRIGGER_PATTERN.exec(before);
  if (match === null) return null;
  return {
    query: match[1] ?? "",
    start: before.length - match[0].length,
    end: before.length,
  };
}

/** 选中一个节点：把触发段整段替换成 `@[path] `，光标落在插入之后。
 *  `replaceAtTriggerWithFileRef` 是"deleteRange(triggerRange) → insert chip →
 *  insert ' '"——纯文本外壳下这三步合成一次字符串拼接。 */
export function insertMentionAtTrigger(
  text: string,
  trigger: MentionTrigger,
  path: string,
): { text: string; caret: number } {
  const token = serializeMentionToken(path);
  const insert = `${token} `;
  const head = text.slice(0, trigger.start);
  const tail = text.slice(trigger.end);
  return { text: `${head}${insert}${tail}`, caret: head.length + insert.length };
}

/** 正文里所有 `@[path]`，按出现顺序（重复也返回；去重交给合并那一步）。 */
export function mentionPathsInOrder(text: string): string[] {
  const paths: string[] = [];
  for (const match of text.matchAll(MENTION_TOKEN_PATTERN)) {
    const path = match[1];
    if (path !== undefined && path !== "") paths.push(path);
  }
  return paths;
}

/** 标记 path → 节点：按标记顺序；同一个 path 取传入节点顺序里的第一个；
 *  找不到的 path **跳过**（不造一个假节点）。 */
export function nodesForMentionPaths(
  nodes: readonly CanvasChatNode[],
  paths: readonly string[],
): CanvasChatNode[] {
  const byPath = new Map<string, CanvasChatNode>();
  for (const node of nodes) {
    if (!isReferenceEligible(node)) continue;
    if (!byPath.has(node.path as string)) byPath.set(node.path as string, node);
  }
  const result: CanvasChatNode[] = [];
  for (const path of paths) {
    const node = byPath.get(path);
    if (node !== undefined) result.push(node);
  }
  return result;
}

/** 汇成同一个 `context.nodes`：id 去重、**保持传入顺序**（选中在前、`@` 在后）。 */
export function mergeContextNodes(
  selected: readonly CanvasChatNode[],
  mentioned: readonly CanvasChatNode[],
): CanvasChatNode[] {
  const seen = new Set<string>();
  const merged: CanvasChatNode[] = [];
  for (const node of [...selected, ...mentioned]) {
    if (seen.has(node.id)) continue;
    seen.add(node.id);
    merged.push(node);
  }
  return merged;
}

/** 发送前的快照：只收可引用的，且可选字段**缺就不出键**（帧里不写 undefined）。 */
export function toCanvasNodeAttachments(
  nodes: readonly CanvasChatNode[],
): CanvasNodeAttachment[] {
  const attachments: CanvasNodeAttachment[] = [];
  for (const node of nodes) {
    if (!isReferenceEligible(node)) continue;
    const path = node.path as string;
    attachments.push({
      id: node.id,
      type: node.type,
      name: node.name,
      ...(node.assetId === undefined ? {} : { assetId: node.assetId }),
      path,
    });
  }
  return attachments;
}

/** 当前引用集（A 选中 ＋ B `@` 标记），供 UI 画 chips、发送时拍快照。 */
export function resolveContextNodes(
  nodes: readonly CanvasChatNode[],
  input: string,
): CanvasChatNode[] {
  const selected = nodes.filter(
    (node) => node.selected && isReferenceEligible(node),
  );
  const mentioned = nodesForMentionPaths(nodes, mentionPathsInOrder(input));
  return mergeContextNodes(selected, mentioned);
}
