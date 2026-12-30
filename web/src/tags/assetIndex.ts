/** 资产索引层：读取资产表与画布资产集合，计算画布标签的资产计数，并提供跨子树的订阅 store。
 *
 * 几条承重约定：
 * - **计数单位是资产**：同一资产挂多个标签时，每条标签各 +1；同一 id 的资产只计一次。
 * - **认识的标签才计**：名册里不存在的 id 不参与计数，也不让资产进"已打标"计数——
 *   资产行上可能残留已删标签的悬空 id。
 * - **画布资产集合从节点取**：节点层 `assetId` 优先，`data.assetId` 副本兜底；空串不算。
 * - **store 是模块级单例**：读点跨"顶栏面板"与"画布节点"两棵子树，props 传不过去。
 * - **写标签要同时喂三路**：快照已有行、节点同步事件、启动后新建卡片的补数据。
 */

import { useSyncExternalStore } from "react";
import { CANVAS_API_PATH } from "../canvas/constants";
import { requestAssetTagSync } from "./assetTagSync";

export const ASSETS_API_PATH = "/api/assets";

/** 唯一被"可下载"判据拒掉的状态值。 */
const MISSING_STATUS = "missing";

/** 批量突变走 PATCH。 */
const ASSET_TAG_MUTATION_METHOD = "PATCH";

/** 快照就绪状态值。 */
const STATUS_READY = "ready";

/** 非空字符串才有意义；其它类型与空串都按"没有"。 */
function readNonEmptyString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  return value.length > 0 ? value : null;
}

/** 资产表里本模块消费的字段；其余键透传不读。 */
export interface AssetIndexEntry {
  id: string;
  path: string;
  type?: string;
  name?: string;
  /** 后端对非数组输入不下发这个键；缺省与空数组合义相近，都按"没有标签"处理。 */
  tagIds?: string[];
  /** 资产状态；`"missing"` 表示源文件已丢失。 */
  status?: string;
}

/** 画布侧只知道"哪些资产在画布上"时用的窄形状。 */
export interface CanvasAssetLike {
  assetId?: string;
  data?: Record<string, unknown>;
}

/**
 * 从画布节点算出"在画布上的资产 id"集合。
 *
 * 节点层 `assetId` 是首选；它缺席或为空时读 `data.assetId` 副本。两者都只认非空
 * 字符串——空串不是有效资产 id，放进来会让后续"在画布上"的判据误放行。
 */
export function canvasAssetIdsFromNodes(nodes: readonly CanvasAssetLike[]): Set<string> {
  const ids = new Set<string>();
  for (const node of nodes) {
    const direct = readNonEmptyString(node.assetId);
    if (direct !== null) {
      ids.add(direct);
      continue;
    }
    const mirrored = readNonEmptyString(node.data?.assetId);
    if (mirrored !== null) ids.add(mirrored);
  }
  return ids;
}

/**
 * 可参与计数的画布资产：先过四道闸，再按 id 去重（同一 id 只保留第一条）。
 *
 * 四道闸：① 在画布集合里；② `status` 不是 `missing`；③ `path` 是非空字符串；
 * ④ 至少有一个 `tagId`。
 *
 * `path` 判据写成 `typeof === "string"` 而不是直接读 `.length`：后端契约里 path
 * 必出，但外部数据坏掉时应当"筛掉"而不是让整个面板抛异常；空串仍按原判据拒绝。
 */
export function selectCanvasTaggedAssets(
  assets: readonly AssetIndexEntry[],
  canvasAssetIds: ReadonlySet<string>,
): AssetIndexEntry[] {
  const picked: AssetIndexEntry[] = [];
  const seenIds = new Set<string>();
  let cursor = 0;
  while (cursor < assets.length) {
    const asset = assets[cursor];
    cursor += 1;
    const onCanvas = canvasAssetIds.has(asset.id);
    const isMissing = asset.status === MISSING_STATUS;
    const hasUsablePath = typeof asset.path === "string" && asset.path.length > 0;
    const hasTags = (asset.tagIds?.length ?? 0) > 0;
    if (!onCanvas || isMissing || !hasUsablePath || !hasTags) continue;
    if (seenIds.has(asset.id)) continue;
    seenIds.add(asset.id);
    picked.push(asset);
  }
  return picked;
}

export interface CanvasTagSummary {
  /** tagId → **在画布上、打了这个标签的资产数**。 */
  assetCountsByTag: Map<string, number>;
  /** 打了至少一个"名册里认识的"标签的画布资产数。 */
  taggedAssetCount: number;
}

/**
 * 汇总画布标签的资产计数。
 *
 * 两个承重判据：
 * 1. 名册里不认识的 tagId 不计，也不算"它打了标签"——资产行上的悬空 id 不该
 *    在面板上占一格；
 * 2. 计数单位是资产：每个资产对每个标签只 +1，靠 `selectCanvasTaggedAssets`
 *    的按 id 去重保证。
 */
export function summarizeCanvasTagDownloads(
  assets: readonly AssetIndexEntry[],
  canvasAssetIds: ReadonlySet<string>,
  knownTagIds: Iterable<string>,
): CanvasTagSummary {
  const knownTags = new Set(knownTagIds);
  const countsByTag = new Map<string, number>();
  let taggedCount = 0;
  const downloadable = selectCanvasTaggedAssets(assets, canvasAssetIds);
  let assetCursor = 0;
  while (assetCursor < downloadable.length) {
    const asset = downloadable[assetCursor];
    assetCursor += 1;
    const assetTagIds = asset.tagIds ?? [];
    let tagCursor = 0;
    let assetHasKnownTag = false;
    while (tagCursor < assetTagIds.length) {
      const tagId = assetTagIds[tagCursor];
      tagCursor += 1;
      if (!knownTags.has(tagId)) continue;
      assetHasKnownTag = true;
      const previousCount = countsByTag.get(tagId) ?? 0;
      countsByTag.set(tagId, previousCount + 1);
    }
    if (assetHasKnownTag) taggedCount += 1;
  }
  const summary: CanvasTagSummary = {
    taggedAssetCount: taggedCount,
    assetCountsByTag: countsByTag,
  };
  return summary;
}

/** 按标签筛出**在画布上的**资产；筛选与计数共用同一套入选判据。 */
export function filterCanvasAssetsByTag(
  assets: readonly AssetIndexEntry[],
  canvasAssetIds: ReadonlySet<string>,
  tagId: string,
): AssetIndexEntry[] {
  const matching: AssetIndexEntry[] = [];
  const candidates = selectCanvasTaggedAssets(assets, canvasAssetIds);
  let cursor = 0;
  while (cursor < candidates.length) {
    const asset = candidates[cursor];
    cursor += 1;
    const assetTagIds = asset.tagIds ?? [];
    if (assetTagIds.includes(tagId)) matching.push(asset);
  }
  return matching;
}

/** 批量突变那条路由的路径。 */
export const ASSET_TAG_MUTATIONS_BATCH_PATH = "/api/assets/tags/mutations/batch";

/** 标签突变方向。 */
export type AssetTagOperation = "assign" | "remove";

/** 资产索引需要的三条能力：两条取数 + 一条写。 */
export interface AssetIndexClientLike {
  getAssets(): Promise<AssetIndexEntry[]>;
  getCanvasAssetIds(): Promise<Set<string>>;
  /**
   * 给一组资产贴/摘一个标签。出网体 `{assetIds, tagId, operation}`（白名单就这三个
   * 键），回 `updatedAssets: [{id, tagIds}]`——两个下游都吃这个形状。
   */
  mutateAssetTags(request: {
    assetIds: readonly string[];
    tagId: string;
    operation: AssetTagOperation;
  }): Promise<{ id: string; tagIds: string[] }[]>;
}

/** 资产索引请求失败。除状态码与文案外，还带后端错误体里的 `code`。
 *
 * 参数序是 `(status, message, code?)`：前两格保持既有读法，`code` 追加在后且可选
 * ——形状破裂那几处（2xx 但信封不对）本来就没有 `code`。
 */
export class AssetIndexError extends Error {
  readonly status: number;
  /** 后端 `{code, message}` 里的那一格；读不到就是 `undefined`（不编默认值）。 */
  readonly code: string | undefined;

  constructor(statusCode: number, message: string, errorCode?: string) {
    super(message);
    this.name = "AssetIndexError";
    this.code = errorCode;
    this.status = statusCode;
  }
}

/** 对象且不是数组——错误体形状闸。 */
function isRecord(value: unknown): value is Record<string, unknown> {
  if (value === null) return false;
  if (typeof value !== "object") return false;
  return !Array.isArray(value);
}

/** 未知抛错 → 文案：Error 取 message，其余 String()。 */
function asErrorMessage(cause: unknown): string {
  if (cause instanceof Error) return cause.message;
  return String(cause);
}

/** 未知抛错 → Error：保留原对象，非 Error 才包一层。 */
function asError(cause: unknown): Error {
  if (cause instanceof Error) return cause;
  return new Error(String(cause));
}

/**
 * 默认的资产索引客户端。网络层失败统一成 `status: 0`；非 2xx 读错误体，把
 * `code` 与 `message` 两格带出来——两处都不静默。
 */
export class AssetIndexClient implements AssetIndexClientLike {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: { baseUrl: string; fetchImpl?: typeof fetch }) {
    if (!options.baseUrl) throw new Error("AssetIndexClient: baseUrl is required");
    this.baseUrl = options.baseUrl;
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
  }

  async getAssets(): Promise<AssetIndexEntry[]> {
    const body = await this.requestJson<{ assets?: unknown }>(ASSETS_API_PATH);
    // 信封形状不对就抛，不静默回空表——"读不出来"与"一个资产都没有"必须分得开。
    if (!Array.isArray(body.assets)) {
      throw new AssetIndexError(200, "assets response has no assets array");
    }
    return body.assets as AssetIndexEntry[];
  }

  async getCanvasAssetIds(): Promise<Set<string>> {
    const body = await this.requestJson<{ nodes?: unknown }>(CANVAS_API_PATH);
    if (!Array.isArray(body.nodes)) {
      throw new AssetIndexError(200, "canvas response has no nodes array");
    }
    return canvasAssetIdsFromNodes(body.nodes as CanvasAssetLike[]);
  }

  async mutateAssetTags(request: {
    assetIds: readonly string[];
    tagId: string;
    operation: AssetTagOperation;
  }): Promise<{ id: string; tagIds: string[] }[]> {
    const body = await this.requestJson<{ updatedAssets?: unknown }>(
      ASSET_TAG_MUTATIONS_BATCH_PATH,
      {
        method: ASSET_TAG_MUTATION_METHOD,
        // 恰好三个键：后端这条路由的 DTO 白名单就是它们，多一个键回 400。
        payload: {
          assetIds: [...request.assetIds],
          tagId: request.tagId,
          operation: request.operation,
        },
      },
    );
    if (!Array.isArray(body.updatedAssets)) {
      throw new AssetIndexError(200, "asset tag mutation response has no updatedAssets array");
    }
    return body.updatedAssets as { id: string; tagIds: string[] }[];
  }

  private async requestJson<T>(
    path: string,
    init: { method: string; payload?: unknown } = { method: "GET" },
  ): Promise<T> {
    const requestInit: RequestInit = { method: init.method };
    if (init.payload !== undefined) {
      requestInit.headers = { "Content-Type": "application/json" };
      requestInit.body = JSON.stringify(init.payload);
    }
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}`, requestInit);
    } catch (error) {
      const reason = asErrorMessage(error);
      const transportMessage = `asset index request failed: ${reason}`;
      throw new AssetIndexError(0, transportMessage);
    }
    const responseSucceeded = response.ok === true;
    if (!responseSucceeded) {
      // 非 2xx 必须读错误体：后端把机器可读的 code 放在体里，丢了调用方就没法分流。
      const { code, message } = await this.readErrorBody(response);
      throw new AssetIndexError(
        response.status,
        message ?? `asset index request failed with status ${response.status}`,
        code,
      );
    }
    try {
      return (await response.json()) as T;
    } catch {
      throw new AssetIndexError(
        response.status,
        `asset index response is not valid JSON (status ${response.status})`,
      );
    }
  }

  /** 错误体只取 `{code, message}` 两格；形状不符（非对象 / 数组 / 非非空字符串）
   * 一律当"没有"，读不到就是 `undefined`。非 JSON 体也落回"没有"。 */
  private async readErrorBody(response: Response): Promise<{ code?: string; message?: string }> {
    try {
      const raw: unknown = await response.json();
      const record = isRecord(raw) ? raw : {};
      const code =
        typeof record.code === "string" && record.code.length > 0 ? record.code : undefined;
      const message =
        typeof record.message === "string" && record.message.length > 0
          ? record.message
          : undefined;
      return { code, message };
    } catch {
      return {};
    }
  }
}

export interface AssetIndexSnapshot {
  assets: readonly AssetIndexEntry[];
  canvasAssetIds: ReadonlySet<string>;
  status: "idle" | "loading" | "ready" | "error";
  error: Error | null;
}

const EMPTY_SNAPSHOT: AssetIndexSnapshot = {
  assets: [],
  canvasAssetIds: new Set(),
  status: "idle",
  error: null,
};

export interface AssetIndexStore {
  subscribe(listener: () => void): () => void;
  getSnapshot(): AssetIndexSnapshot;
  setLoading(): void;
  setReady(assets: readonly AssetIndexEntry[], canvasAssetIds: ReadonlySet<string>): void;
  setError(error: Error): void;
  /**
   * 把几条资产的 `tagIds` 合并进快照。**没有对应资产就不动**（不是"补一条新行"）；
   * 补行的责任在 `applyIndexRefresh`（启动后才建的卡）。
   */
  mergeAssetTagIds(updates: readonly { id: string; tagIds: string[] }[]): void;
  /**
   * 把打标之后重新拉到的索引并进快照。
   *
   * - `assets`：服务端资产表 —— **只追加本地没有的行**。已有行的 `tagIds` 由写回执
   *   维护；一次 GET 的旧快照不许把刚写的值盖回去。
   * - `canvasAssetIds`：服务端画布上的资产集合 —— 它是完整集合，直接换。
   *
   * 两格都是 `null`（没有新信息）时不动快照，也不叫醒订阅者。
   */
  applyIndexRefresh(
    assets: readonly AssetIndexEntry[] | null,
    canvasAssetIds: ReadonlySet<string> | null,
  ): void;
  reset(): void;
}

export function createAssetIndexStore(): AssetIndexStore {
  let snapshot: AssetIndexSnapshot = EMPTY_SNAPSHOT;
  const subscribers = new Set<() => void>();
  const notify = (): void => {
    subscribers.forEach((subscriber) => {
      subscriber();
    });
  };
  const commit = (next: AssetIndexSnapshot): void => {
    snapshot = next;
    notify();
  };

  return {
    subscribe(onChange) {
      subscribers.add(onChange);
      return (): boolean => subscribers.delete(onChange);
    },
    getSnapshot: () => snapshot,
    setLoading: () => commit({ ...snapshot, status: "loading", error: null }),
    setReady: (assets, canvasAssetIds) =>
      commit({
        assets: [...assets],
        canvasAssetIds: new Set(canvasAssetIds),
        status: STATUS_READY,
        error: null,
      }),
    setError: (error) => commit({ ...snapshot, status: "error", error }),
    mergeAssetTagIds(updates) {
      const hasUpdates = updates.length > 0;
      if (!hasUpdates) return;
      const tagIdsByAssetId = new Map<string, string[]>();
      for (const update of updates) {
        tagIdsByAssetId.set(update.id, update.tagIds);
      }
      let changedAny = false;
      const nextAssets: AssetIndexEntry[] = [];
      for (const asset of snapshot.assets) {
        const nextTagIds = tagIdsByAssetId.get(asset.id);
        if (!nextTagIds) {
          nextAssets.push(asset);
          continue;
        }
        changedAny = true;
        nextAssets.push({ ...asset, tagIds: [...nextTagIds] });
      }
      if (!changedAny) return; // 一条都没命中 → 不动、也不吵醒订阅者
      commit({ ...snapshot, assets: nextAssets });
    },
    applyIndexRefresh(assets, canvasAssetIds) {
      const knownIds = new Set<string>();
      for (const asset of snapshot.assets) {
        knownIds.add(asset.id);
      }
      const appended: AssetIndexEntry[] = [];
      for (const asset of assets ?? []) {
        if (knownIds.has(asset.id)) continue;
        knownIds.add(asset.id); // 同一张表里重复 id 也不补第二行
        appended.push(asset);
      }
      // 没有新行、也没有画布集合 ⇒ 没有新信息：不换引用（订阅者不被白叫一次）。
      if (appended.length === 0 && canvasAssetIds === null) return;
      commit({
        ...snapshot,
        assets:
          appended.length === 0 ? snapshot.assets : [...snapshot.assets, ...appended],
        canvasAssetIds:
          canvasAssetIds === null ? snapshot.canvasAssetIds : new Set(canvasAssetIds),
      });
    },
    reset: () => commit(EMPTY_SNAPSHOT),
  };
}

/**
 * 默认客户端。节点上的胶囊要**自己**发摘除请求，而节点组件那一层拿不到面板的
 * client；与 store 同一个理由：读点在另一棵子树里。
 */
let defaultClient: AssetIndexClientLike | null = null;

/** 入口组件建好 client 之后灌进来（生产路径）。 */
export function setDefaultAssetIndexClient(client: AssetIndexClientLike): void {
  defaultClient = client;
}

/** 节点胶囊那边取它。没配就回 null（不画一个按不动的叉）。 */
export function getDefaultAssetIndexClient(): AssetIndexClientLike | null {
  return defaultClient;
}

/** 测试用：清掉默认客户端。 */
export function resetDefaultAssetIndexClient(): void {
  defaultClient = null;
}

/**
 * 打标之后把索引补齐：启动**之后**才建的卡，打标回执里是它第一次出现。
 *
 * 为什么必须补：`loadAssetIndex` 只在入口挂载时拉一次，快照里的资产表与画布集合
 * 都是启动那一刻的。新卡的行不在资产表 ⇒ 合并语义"没有就不补"会让面板计数读不到；
 * 新卡的 id 不在画布集合 ⇒ 入选判据第一道闸就把它筛掉。缺哪样补哪样：两样都不缺
 * 就一发请求都不发（打标只花那一发 PATCH）。
 *
 * 失败**不抛**：PATCH 已经落地，这里只是显示层的补数据；抛出去会让调用方把一次
 * 成功的打标当成失败。错误进日志。
 */
async function refreshAssetIndexAfterMutation(
  client: AssetIndexClientLike,
  store: AssetIndexStore,
  updatedAssets: readonly { id: string; tagIds: string[] }[],
): Promise<void> {
  const snapshot = store.getSnapshot();
  const knownAssetIds = new Set<string>();
  for (const asset of snapshot.assets) {
    knownAssetIds.add(asset.id);
  }
  const needsAssetRows = updatedAssets.some((asset) => !knownAssetIds.has(asset.id));
  const needsCanvasIds = updatedAssets.some((asset) => !snapshot.canvasAssetIds.has(asset.id));
  if (!needsAssetRows && !needsCanvasIds) return;
  try {
    const [assets, canvasAssetIds] = await Promise.all([
      needsAssetRows ? client.getAssets() : null,
      needsCanvasIds ? client.getCanvasAssetIds() : null,
    ]);
    store.applyIndexRefresh(assets ?? null, canvasAssetIds ?? null);
  } catch (refreshFailure) {
    console.error("[tags] 打标后刷新资产索引失败:", refreshFailure);
  }
}

/**
 * 改一条资产上的标签：胶囊上的叉（remove）与节点上的打标入口（assign）共用。
 *
 * 三路下游都要喂，少一个就有一半是旧的：
 * ① `mergeAssetTagIds` —— 快照里已有的行（面板计数/筛选读它）；
 * ② `requestAssetTagSync` —— 节点的 `data.tagIds` 副本（画布侧收听并落盘）；
 * ③ `refreshAssetIndexAfterMutation` —— 启动后才建的卡：补行 + 刷新画布集合。
 *
 * 抽成函数而不是在组件里内联：这是"几半都要喂"唯一可断言的地方。
 */
export async function mutateAssetTag(
  client: AssetIndexClientLike,
  assetId: string,
  tagId: string,
  operation: AssetTagOperation,
  store = getAssetIndexStore(),
): Promise<void> {
  const updatedAssets = await client.mutateAssetTags({
    assetIds: [assetId],
    tagId,
    operation,
  });
  // ① 快照：已有行就地换 tagIds。
  store.mergeAssetTagIds(updatedAssets);
  // ② 节点同步：不等补数据，胶囊上的标签立刻变。
  requestAssetTagSync(updatedAssets);
  // ③ 补行 + 刷新画布集合（启动后才建的卡，两样快照里都没有它）。
  await refreshAssetIndexAfterMutation(client, store, updatedAssets);
}

/** 摘掉一条资产上的一个标签。 */
export function removeAssetTag(
  client: AssetIndexClientLike,
  assetId: string,
  tagId: string,
  store = getAssetIndexStore(),
): Promise<void> {
  return mutateAssetTag(client, assetId, tagId, "remove", store);
}

/** 给一条资产贴上一个标签。 */
export function assignAssetTag(
  client: AssetIndexClientLike,
  assetId: string,
  tagId: string,
  store = getAssetIndexStore(),
): Promise<void> {
  return mutateAssetTag(client, assetId, tagId, "assign", store);
}

let activeStore: AssetIndexStore = createAssetIndexStore();

export function getAssetIndexStore(): AssetIndexStore {
  return activeStore;
}

/** 测试用：换一个干净 store（生产路径不调）。 */
export function setAssetIndexStore(store: AssetIndexStore): void {
  activeStore = store;
}

/** 订阅当前快照（`useSyncExternalStore` 需要稳定的 subscribe/getSnapshot，故直传方法）。 */
export function useAssetIndexSnapshot(): AssetIndexSnapshot {
  const store = getAssetIndexStore();
  const subscribeToStore = store.subscribe;
  const readSnapshot = store.getSnapshot;
  return useSyncExternalStore(subscribeToStore, readSnapshot, readSnapshot);
}

/**
 * 拉一次资产表 + 画布资产集合，灌进 store。两条请求并发（不在循环里发 I/O）。
 *
 * 失败**不抛**：这一层是显示用的附加数据，画布本身还能用；错误进 store 供界面显示。
 */
export async function loadAssetIndex(
  client: AssetIndexClientLike,
  store = getAssetIndexStore(),
): Promise<void> {
  store.setLoading();
  try {
    const [assets, canvasAssetIds] = await Promise.all([
      client.getAssets(),
      client.getCanvasAssetIds(),
    ]);
    store.setReady(assets, canvasAssetIds);
  } catch (cause) {
    store.setError(asError(cause));
  }
}
