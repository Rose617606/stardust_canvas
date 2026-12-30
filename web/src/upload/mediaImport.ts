/** H2/H3 导入那一条链 —— 贴文本 → 调导入口 → 逐条建卡 → 拉一次画布。
 *
 * ## 为什么这一件住这里（而不是 `CanvasView`）
 *
 * A1 的"建卡 + 刷新"住在 `CanvasView.handleCreateMediaNode`；本仓**禁碰 `CanvasView.tsx`**
 * （B4 在写），而导入这一屏的宿主是菜单里的 `MediaAssetPicker`。所以这条链的宿主是
 * `AddNodeMenu`（它同样挂在 `CanvasRefreshProvider` 里面，拿得到那条刷新缝）。
 *
 * ★ 代价与收口（记录在案）：`CanvasView.handleCreateMediaNode` 与本文件
 * `createMediaNodeAndRefresh` 现在是**两条同形实现**（同样的取整、同样的两句话）。
 * 下包（B4 落定后）把 `CanvasView` 那一段换成调本函数即可收成一条——一行级改动。
 *
 * ★ P-124（Gate B 真机）：建卡之后那一拉**只许 GET**。早先的 `refresh`
 * 是 `refreshIfChanged`（先全量 POST 再 GET）——`media-node` 201 已把服务端版本推进，
 * 客户端手里还是旧凭证 ⇒ 那一发 POST 必被 409 `CANVAS_STALE_VERSION_REJECTED` 拒，
 * UI 误报「其他写入者」。现在宿主（`AddNodeMenu`）注入的是
 * `canvasRefresh.ts` 的 `CanvasCreateRefresh.pull`（GET-only），本文件认四档结局：
 * `true`（变了且已套上）／`false`（结构没变）／`"blocked-local-changes"`（**确属**本页
 * 有未保存改动 ⇒ 服务端版没套、本地照旧保留）／`"skipped"`（这一发没轮到：代次被抢先
 * 或动作窗口，**不是**本地改动）。收口次序是**先查 presence（`hasNode`）再出声**——
 * 广播先套上时按成功收口；其余按原因给不同文案（M1），不混成一档。
 *
 * ★ M3：`"blocked-local-changes"` 那一档没有 GET ⇒ 版本凭证仍停在建卡前，**保存此刻
 * 不可能成功**；唯一实际出口是重载（会丢本地改动）。文案如实这么写，菜单重载前二次确认。
 *
 * 409 文案分流也住这里：卡建成之后 refresh 抛出的冲突按**码**分档——`CANVAS_STALE_VERSION_
 * REJECTED`（我们自己的建卡推进出来的陈旧）说「已建卡，请重新加载」并带重载出口；
 * 其余（含真·别的写者的破坏性 409）照用既有的报错文案。判据是码，不是 message 子串。
 *
 * ## 入口的形态（H2）
 *
 * **浏览器侧拿不到绝对路径** ⇒ 本文件把入口做成"贴路径"（本仓自建，记录在案）。
 * H3（`import-url`）的消费方＝MCP 工具族（`src/mcp_server/client.py` 的
 * `canvas_write_node`／`web_media` 两行）⇒ 入口整体是本仓自建。
 */

import type { CanvasPullAfterCreateOutcome, CanvasRefreshFn } from "../canvas/canvasRefresh";
import { CANVAS_STALE_VERSION_REJECTED_CODE } from "../canvas/saveQueue";
import type { MediaLibrary } from "./mediaLibrary";
import { MAX_IMPORT_ENTRIES } from "./uploadConstants";

export type MediaImportMode = "external" | "url";

/** 两块入口的固定次序（渲染面按它排）。 */
export const MEDIA_IMPORT_MODES: readonly MediaImportMode[] = ["external", "url"];

/** 多张卡同一个落点时，逐张往右下让开一格（24px 阶梯落位，已记录在案）。 */
const MEDIA_IMPORT_CASCADE_STEP_PX = 24;

/** 上屏文案（**本仓自建**，逐条已记录在案）。 */
export const MEDIA_IMPORT_FORM_LABELS: Readonly<Record<MediaImportMode, string>> = {
  external: "从磁盘路径导入",
  url: "从链接导入",
};
export const MEDIA_IMPORT_PLACEHOLDERS: Readonly<Record<MediaImportMode, string>> = {
  external: "粘贴文件的绝对路径，一行一个",
  url: "粘贴图片 / 视频的网址，一行一个（http 或 https）",
};
export const MEDIA_IMPORT_SUBMIT_LABEL = "导入";
export const MEDIA_IMPORT_CANCEL_LABEL = "取消";
export const MEDIA_IMPORT_EMPTY_MESSAGE = "先贴内容：一行一个，再点「导入」。";

/**
 * 贴进来的文本 → 条目表：按行切、去首尾空白、丢空行、去重（**保持原序**）。
 *
 * 超上限当场挡（后端 DTO `@ArrayMaxSize(100)`，`files_import.py` 的 `MAX_BATCH_PATHS`）——
 * 省掉一次注定 400 的往返，报错里说得清怎么办。
 */
export function parseImportEntries(text: string): string[] {
  const seen = new Set<string>();
  const entries: string[] = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (line.length === 0) continue;
    if (seen.has(line)) continue;
    seen.add(line);
    entries.push(line);
    if (entries.length > MAX_IMPORT_ENTRIES) {
      throw new Error(`一次最多 ${MAX_IMPORT_ENTRIES} 条（后端上限）——分两批贴。`);
    }
  }
  return entries;
}

/** ★ P-124：卡**已经建好之后**才发生的"没套上／没读回来"，单立一个类型（菜单据此给
 *  重载出口）。卡已在盘上，每一种都要说「已建卡」，但**原因不许混**（M1）：
 *
 * - `"stale-version"`：刷新抛了 409 `CANVAS_STALE_VERSION_REJECTED`——服务端版本已被
 *   这次建卡推进，客户端手里还是旧凭证。**按码判**（不猜 message）；
 * - `"local-changes-blocked"`：**确属**本页有未保存改动 ⇒ 服务端版没套、本地照旧保留。
 *   这一档没有 GET ⇒ 凭证仍停在建卡前，**保存此刻不可能成功**（M3 文案如实说）；
 * - `"pull-skipped"`：这一发没轮到（更新的一发抢先／动作窗口），且卡不在屏上——
 *   中性文案，**不许**冒充"本页有未保存改动"；
 * - `"reused-not-on-screen"`：幂等命中、但本页画布上没有它（M2，降级不撒谎）；
 * - `"unreadable"`：建卡后这一拉失败（网络/5xx），卡在盘上、页面没读回来（L4）。
 *
 * 用 `instanceof` 判上下文（不是文案子串）；`kind` 只决定文案与是否要"会丢改动"确认。 */
export type MediaImportCardCreatedKind =
  | "stale-version"
  | "local-changes-blocked"
  | "pull-skipped"
  | "reused-not-on-screen"
  | "unreadable";

export class MediaImportCardCreatedError extends Error {
  readonly kind: MediaImportCardCreatedKind;
  readonly nodeIds: readonly string[];

  constructor(kind: MediaImportCardCreatedKind, nodeIds: readonly string[], message: string) {
    super(message);
    this.name = "MediaImportCardCreatedError";
    this.kind = kind;
    this.nodeIds = [...nodeIds];
  }
}

/** 建卡后这一拉失败（L4）：卡在盘上、页面没读回来 ⇒ 同样给重载出口。 */
function refreshNotReadableError(
  nodeIds: readonly string[],
  reason: string,
): MediaImportCardCreatedError {
  return new MediaImportCardCreatedError(
    "unreadable",
    nodeIds,
    `媒体卡已经在画布上（${nodeIds.join("、")}），但画布这次没读回来：${reason}` +
      "——别重复点，点「重新加载」或稍后刷新页面看一眼。",
  );
}

function nodeMissingAfterRefreshError(nodeIds: readonly string[]): Error {
  return new Error(
    `媒体卡已经建好（${nodeIds.join("、")}），但拉回来的画布里没有它` +
      "——别重复点，刷新页面看一眼；还没有的话再查后端那条建卡路由。",
  );
}

/** 本链 409（陈旧凭证，码判）⇒ 「已建卡，请重新加载」＋重载出口。 */
function staleVersionAfterCreateError(nodeIds: readonly string[]): MediaImportCardCreatedError {
  return new MediaImportCardCreatedError(
    "stale-version",
    nodeIds,
    `媒体卡已经建好（${nodeIds.join("、")}）——已建卡，请重新加载：` +
      "画布刚被这次建卡推进过版本（不是别的写入者）。重新加载即可看到新卡，未保存的修改将丢失。",
  );
}

/** 真·本地改动挡住套用（M3 如实写）：这一档**没有 GET ⇒ 凭证没换 ⇒ 保存必败**；
 *  唯一实际出口是重载，而重载会丢本地改动——文案与菜单确认都按这个说。 */
function localChangesBlockedError(nodeIds: readonly string[]): MediaImportCardCreatedError {
  return new MediaImportCardCreatedError(
    "local-changes-blocked",
    nodeIds,
    `媒体卡已经建好（${nodeIds.join("、")}）——已建卡，但本页还有未保存的改动，` +
      "这次没有套服务端的画布（本地改动原样保留）。注意：此刻保存不可能成功" +
      "（服务端版本已被建卡推进）；只能重新加载，而重载会丢弃本页未保存的改动。",
  );
}

/** 这一发没轮到（代次过期/动作窗口）且卡不在屏上：中性出声，不冒充本地改动。 */
function pullSkippedError(nodeIds: readonly string[]): MediaImportCardCreatedError {
  return new MediaImportCardCreatedError(
    "pull-skipped",
    nodeIds,
    `媒体卡已经建好（${nodeIds.join("、")}）——已建卡，但这次重读被另一发重读或正在进行的` +
      "动作抢先，本页画布还没套上。别重复导入；点「重新加载」把服务端画布读回来。",
  );
}

/** 幂等命中但本页没有这张卡（M2/L6，blocked 与 skipped 两档共用）：不能静默按成功关菜单。 */
function reusedNotOnScreenError(nodeIds: readonly string[]): MediaImportCardCreatedError {
  return new MediaImportCardCreatedError(
    "reused-not-on-screen",
    nodeIds,
    `媒体卡已经在盘上（${nodeIds.join("、")}，幂等命中），但本页画布上没有它` +
      "——这次没有重读成功。别重复导入；点「重新加载」再看。",
  );
}

/** 从错误对象上取业务码（`CanvasSaveError` / 同形错误都带 `code`）——判档用码，不猜 message。 */
function errorCodeOf(error: unknown): string | undefined {
  if (typeof error !== "object" || error === null) return undefined;
  const code = (error as { code?: unknown }).code;
  return typeof code === "string" ? code : undefined;
}

/** 建卡之后那一拉。`CanvasRefreshFn`（只回布尔）仍是合法注入；
 *  建卡专用口（`CanvasCreateRefresh.pull`）另有 `"blocked-local-changes"` / `"skipped"` 两档。 */
export type MediaImportRefreshFn =
  | CanvasRefreshFn
  | (() => Promise<CanvasPullAfterCreateOutcome>);

/** 四档归一：布尔与建卡专用口的字符串都折到同一套判据。 */
type NormalizedRefreshOutcome = "changed" | "unchanged" | "blocked-local-changes" | "skipped";

function normalizeRefreshOutcome(
  outcome: boolean | CanvasPullAfterCreateOutcome,
): NormalizedRefreshOutcome {
  if (outcome === true || outcome === "changed") return "changed";
  if (outcome === false || outcome === "unchanged") return "unchanged";
  return outcome;
}

interface CreatedCard {
  nodeId: string;
  reused: boolean;
}

/**
 * ★ P-124/M1/M2：建卡后那一拉的**唯一收口**（单张与多张共用，判据只有这一处）。
 *
 * 次序是承重的：**先查 presence，再按原因出声**——
 * - `hasNode` 为真 ⇒ 卡在屏上（WS 广播/另一发 GET 已套上），按成功收口，不许误报
 *   「拉回来的画布里没有它」；
 * - `"blocked-local-changes"`：新卡缺 ⇒ 如实说"保存必败、重载会丢本地改动"；
 * - `"skipped"`：新卡缺 ⇒ 中性「这次重读被抢先」；不冒充本地改动；
 * - 这两档里**幂等命中的卡不在屏**（全 reused 或 mixed）也要出声（M2/L6），文案中性
 *   「已经在盘上、但本页没有」——不能因为 `reused` 就静默按成功关菜单；
 * - `"unchanged"`：照用老口径——非 reused 缺了才算失败，reused 是幂等预期（不改）。
 *
 * 缺省 `hasNode`（旧注入方/单测）＝没有 presence 证据，按"缺"处理（老口径）。
 */
function settleCreatedCards(
  cards: readonly CreatedCard[],
  outcome: boolean | CanvasPullAfterCreateOutcome,
  hasNode: ((nodeId: string) => boolean) | undefined,
): void {
  const normalized = normalizeRefreshOutcome(outcome);
  if (normalized === "changed") return;

  const isOnScreen = (nodeId: string): boolean => hasNode?.(nodeId) ?? false;
  const freshMissing = cards
    .filter((card) => !card.reused && !isOnScreen(card.nodeId))
    .map((card) => card.nodeId);
  // M2/L6：幂等命中的卡不在本页——blocked/skipped 两档都要出声（mixed 也算）。
  const reusedMissing = cards
    .filter((card) => card.reused && !isOnScreen(card.nodeId))
    .map((card) => card.nodeId);

  if (normalized === "blocked-local-changes") {
    if (freshMissing.length > 0) throw localChangesBlockedError(freshMissing);
    if (reusedMissing.length > 0) throw reusedNotOnScreenError(reusedMissing);
    return;
  }
  if (normalized === "skipped") {
    if (freshMissing.length > 0) throw pullSkippedError(freshMissing);
    if (reusedMissing.length > 0) throw reusedNotOnScreenError(reusedMissing);
    return;
  }
  // unchanged（false）：非 reused 缺了才算失败；reused 是幂等预期（老口径，不动）。
  if (freshMissing.length > 0) throw nodeMissingAfterRefreshError(freshMissing);
}

export interface CreateMediaNodeAndRefreshOptions {
  library: MediaLibrary;
  refresh: MediaImportRefreshFn;
  /** 已入 vault 的资产路径（就是建卡要的那个 `assetPath`）。 */
  assetPath: string;
  /** 已取整的画布落点。 */
  position: { x: number; y: number };
  /** 同批里第几张（0 起）——用来错开落点（见 `MEDIA_IMPORT_CASCADE_STEP_PX`）。 */
  index?: number;
  /** presence 兜底（P-124）：`refresh` 回 `false` 时卡在不在屏上以它为准——广播先套上时
   *  "这一发没套"不等于"卡没建成"。缺省（旧注入方/单测）＝没有这个证据，按老口径报。 */
  hasNode?: (nodeId: string) => boolean;
  /** 卡已建成（服务端版本已推进）——宿主据此记 409 上下文（见 `noteCardCreated`）。
   *  幂等命中（`reused`）不推进版本，**不调**。 */
  onCardCreated?: (nodeId: string) => void;
}

/**
 * presence 实判（M1）：这些卡是不是**都在屏上**。
 *
 * Why 先判它再出声：广播（WS）可能已经把新卡套上，而本链这一发刷新恰好失败/被拒/
 * 没轮到——此时"这一发没成功"≠"卡没建成"。缺省 `hasNode`（旧注入方/单测）＝没有
 * 证据，回 false（按老口径出声，不假装看见）。
 */
function allCardsOnScreen(
  cards: readonly CreatedCard[],
  hasNode: ((nodeId: string) => boolean) | undefined,
): boolean {
  if (hasNode === undefined || cards.length === 0) return false;
  return cards.every((card) => hasNode(card.nodeId));
}

/**
 * 建一张媒体卡，然后拉一次画布让它上屏 —— 与 A1 的 `handleCreateMediaNode` **同一条判断**：
 * 幂等命中（`reused`）时画布本来就不会变，"没变化"在那条路上是预期结果；非 reused 才算失败。
 */
export async function createMediaNodeAndRefresh(
  options: CreateMediaNodeAndRefreshOptions,
): Promise<{ nodeId: string; reused: boolean }> {
  const step = options.index ?? 0;
  const created = await options.library.createMediaNode({
    assetPath: options.assetPath,
    position: {
      x: options.position.x + step * MEDIA_IMPORT_CASCADE_STEP_PX,
      y: options.position.y + step * MEDIA_IMPORT_CASCADE_STEP_PX,
    },
  });
  const card: CreatedCard = { nodeId: created.nodeId, reused: created.reused };
  // 只在**真新建**时记上下文：reused 不推进服务端版本，记了会把别的写者的 409 错标成自己。
  if (!created.reused) options.onCardCreated?.(created.nodeId);
  let outcome: boolean | CanvasPullAfterCreateOutcome | null = null;
  try {
    outcome = await options.refresh();
  } catch (error) {
    // ★ P-124/M1：卡已经由广播套上屏 ⇒ 这一发失败只是"没读回来"，按成功收口。
    if (allCardsOnScreen([card], options.hasNode)) {
      return { nodeId: created.nodeId, reused: created.reused };
    }
    // 卡已在盘上，这一发 409 是**我们自己建卡**推进版本推出来的（按码判）⇒
    // 「已建卡，请重新加载」＋重载出口；其余失败照用"没读回来"的既有文案（L4 也带出口）。
    if (errorCodeOf(error) === CANVAS_STALE_VERSION_REJECTED_CODE) {
      throw staleVersionAfterCreateError([created.nodeId]);
    }
    const reason = error instanceof Error ? error.message : String(error);
    throw refreshNotReadableError([created.nodeId], reason);
  }
  // ★ P-124/M1/M2：presence 先行、按原因出声（判据只在 `settleCreatedCards` 一处）。
  settleCreatedCards([card], outcome, options.hasNode);
  return { nodeId: created.nodeId, reused: created.reused };
}

export interface RunMediaImportOptions {
  mode: MediaImportMode;
  /** 表单贴进来的文本。 */
  text: string;
  library: MediaLibrary;
  refresh: MediaImportRefreshFn;
  position: { x: number; y: number };
  /** presence 兜底（P-124）：同 `CreateMediaNodeAndRefreshOptions.hasNode`。 */
  hasNode?: (nodeId: string) => boolean;
  /** 卡建成回调（P-124）：同 `CreateMediaNodeAndRefreshOptions.onCardCreated`。 */
  onCardCreated?: (nodeId: string) => void;
}

/**
 * 一整条：解析 → 导入口 → 逐条建卡 → **拉一次**画布。
 *
 * 三条出声规矩（每一条都有测试）：
 * ① 一条都没进来 ⇒ 抛（把后端第一条 `errors[]` 的报错文本带上，不吞）；
 * ② 进了一些、错了一些 ⇒ 卡先建好、画布先刷新，**再抛**"导入了 N 个、另有 M 个失败"——
 *    部分失败必须看得见（#7 不静默），但已导入的东西不许白丢；
 * ③ 建卡/刷新那两格照用 `createMediaNodeAndRefresh` 的报错文本（"已经建好…别重复点"）。
 */
export async function runMediaImport(options: RunMediaImportOptions): Promise<number> {
  const entries = parseImportEntries(options.text);
  if (entries.length === 0) throw new Error(MEDIA_IMPORT_EMPTY_MESSAGE);

  const result =
    options.mode === "external"
      ? await options.library.importExternal(entries)
      : await options.library.importUrls(entries);

  if (result.imported.length === 0) {
    const first = result.errors[0];
    throw new Error(
      first !== undefined
        ? `一条也没导进来：${first.path}——${first.error}`
        : "一条也没导进来（回执里既没有成功项、也没有失败项）。",
    );
  }

  // 先逐条建卡（落点级联错开），**全部建完只拉一次**画布——N 张卡拉 N 次是白烧往返。
  const created: CreatedCard[] = [];
  for (const [index, row] of result.imported.entries()) {
    const node = await options.library.createMediaNode({
      assetPath: row.path,
      position: {
        x: options.position.x + index * MEDIA_IMPORT_CASCADE_STEP_PX,
        y: options.position.y + index * MEDIA_IMPORT_CASCADE_STEP_PX,
      },
    });
    if (!node.reused) options.onCardCreated?.(node.nodeId);
    created.push({ nodeId: node.nodeId, reused: node.reused });
  }
  const nodeIds = created.map((node) => node.nodeId);
  let outcome: boolean | CanvasPullAfterCreateOutcome | null = null;
  try {
    outcome = await options.refresh();
  } catch (error) {
    // ★ P-124/M1：卡已经由广播套上屏 ⇒ 这一发失败只是"没读回来"，按成功收口
    //（落到下面处理"部分导入失败"那一句，不把它吞掉）。
    if (!allCardsOnScreen(created, options.hasNode)) {
      // ★ P-124：同 `createMediaNodeAndRefresh`——陈旧凭证 409 按**码**分档。
      if (errorCodeOf(error) === CANVAS_STALE_VERSION_REJECTED_CODE) {
        throw staleVersionAfterCreateError(nodeIds);
      }
      const reason = error instanceof Error ? error.message : String(error);
      throw refreshNotReadableError(nodeIds, reason);
    }
  }
  // ★ P-124/M1/M2：presence 先行、按原因出声（判据只在 `settleCreatedCards` 一处）。
  if (outcome !== null) settleCreatedCards(created, outcome, options.hasNode);

  if (result.errors.length > 0) {
    const first = result.errors[0];
    throw new Error(
      `导入了 ${created.length} 个，另有 ${result.errors.length} 个失败：` +
        (first !== undefined ? `${first.path}——${first.error}` : "看服务端日志。"),
    );
  }
  return created.length;
}
