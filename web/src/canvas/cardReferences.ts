/** 跨类型传参的纯函数层：边 → 上游 source id → 上游素材路径（图/视频/音频/文本）。
 *
 * 本模块不接线、不读 store、不发请求；调用方把 `edges`、节点查找与资产表查找传进来。
 * 资产表用 `lookupAssetMeta(key)` 表示——它等价于按 key 查一张 Map，**key 可以是资产 id
 * 也可以是节点 id**；视频/音频/文本的入边分支按节点 id 查，因此调用方的 lookup 必须
 * 是节点 id 感知的（按 `node.assetId` / `data.assetId` 等换算），本层不做别名映射。
 *
 * 各支的既有行为：
 * - **图片**：每个上游 source 四级回落——节点 `data.path` → 节点 assetId（`data.assetId`
 *   优先、节点层兜底）→ 资产表按 assetId → 资产表按 sourceId；按路径去重。持久化的
 *   `referenceImageIds` 追加在入边之后；中间有空洞时走位置对齐分支（返回值含空串占位）。
 * - **视频/音频**：入边只查资产表（没有节点 `data.path` 那一跳）；持久化 id 追加时
 *   **不查 type**——混进别的媒体 id 也照收（这是产品口径，不是漏判）。
 * - **文本**：入边先查资产表（type=text 命中就收），未命中才回落读文本节点的
 *   `data.path`；持久化 id 只收 type=text。
 *
 * 防御口径：`path` 必须是**非空字符串**；持久化 id 非数组按缺席处理；`lookupAssetMeta`
 * 可缺省（资产索引未就绪＝查表落空）；节点 `data` 可缺席。
 *
 * 结构：所有分支共用一只 `ReferencePathCollector`（按路径去重、保持首次出现顺序）；
 * 视频/音频/文本把「入边读者＋持久化读者」装进一个通道对象，图片支在收集之后多一步
 * 位置对账（`reconcilePositionalPaths`，返回带标签的三种结果）。
 */

import type { CanvasNodeType } from "../types/canvas";

/** 边的最小结构：只读 source/target。 */
export interface CardReferenceEdge {
  source: string;
  target: string;
}

/** 节点读取面的最小结构（本模块只读 id/type/assetId/data）。 */
export interface CardReferenceNode {
  id?: string;
  type?: string;
  /** 节点层 assetId（`data.assetId` 缺席时的兜底）。 */
  assetId?: string;
  data?: Record<string, unknown>;
}

/** 资产行里本模块读得着的两格。 */
export interface CardReferenceAssetMeta {
  path?: unknown;
  type?: unknown;
}

/** 资产表查找的纯函数形：key（资产 id 或节点 id）→ 资产行。 */
export type CardReferenceAssetLookup = (key: string) => CardReferenceAssetMeta | undefined;

/** 节点查找。 */
export type CardReferenceNodeLookup = (nodeId: string) => CardReferenceNode | undefined;

/** 四支节点类型值（与 `CanvasNodeType` 枚举同值）。 */
const IMAGE_NODE_TYPE: CanvasNodeType = "image";
const VIDEO_NODE_TYPE: CanvasNodeType = "video";
const AUDIO_NODE_TYPE: CanvasNodeType = "audio";
const TEXT_NODE_TYPE: CanvasNodeType = "text";

/** 非空字符串才算有效路径。 */
function nonEmptyString(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  return value.length > 0 ? value : undefined;
}

/** 从候选里取第一个非空字符串（用于 `data.assetId` → 节点层 `assetId` 的次序）。 */
function firstNonEmptyString(...values: unknown[]): string | undefined {
  let index = 0;
  while (index < values.length) {
    const text = nonEmptyString(values[index]);
    if (text !== undefined) return text;
    index += 1;
  }
  return undefined;
}

/** 持久化 id 列表的形状闸：非数组按缺席处理。 */
function asReferenceIds(
  value: readonly (string | null | undefined)[] | null | undefined,
): readonly (string | null | undefined)[] | undefined {
  return Array.isArray(value) ? value : undefined;
}

/** 资产行是目标类型且带非空路径时给出路径。 */
function typedAssetPath(
  meta: CardReferenceAssetMeta | undefined,
  expectedType: CanvasNodeType,
): string | undefined {
  if (meta?.type !== expectedType) return undefined;
  return nonEmptyString(meta.path);
}

/** 图片资产行 → 路径（类型必须是 image）。 */
function imageAssetPath(meta: CardReferenceAssetMeta | undefined): string | undefined {
  return typedAssetPath(meta, IMAGE_NODE_TYPE);
}

/**
 * 唯一路径收集器。
 *
 * 空路径与重复路径都不收；顺序＝首次出现顺序。四条素材支共用这一只收集器，
 * 去重规则只在这里定义一次。
 */
class ReferencePathCollector {
  private readonly seen = new Set<string>();
  readonly paths: string[] = [];

  add(path: string | undefined): void {
    if (path === undefined || path === "") return;
    if (this.seen.has(path)) return;
    this.seen.add(path);
    this.paths.push(path);
  }

  /** 按给定顺序逐个读入边。 */
  collectFrom(ids: readonly string[], read: (id: string) => string | undefined): void {
    for (const id of ids) {
      this.add(read(id));
    }
  }

  /** 按给定顺序追加持久化 id；空/falsy id 跳过。 */
  collectPersisted(
    ids: readonly (string | null | undefined)[] | undefined,
    read: (id: string) => string | undefined,
  ): void {
    if (ids === undefined) return;
    for (const id of ids) {
      if (id) this.add(read(id));
    }
  }

  /** 当前结果的一份拷贝（图片支要在追加持久化 id 之前留入边快照）。 */
  snapshot(): string[] {
    return [...this.paths];
  }
}

/** 一条素材引用通道：入边读者与持久化读者各自知道该查什么。 */
interface ReferenceChannel {
  readonly incomingIds: readonly string[];
  readIncoming(sourceId: string): string | undefined;
  readonly persistedIds: readonly (string | null | undefined)[] | undefined;
  readPersisted(refId: string): string | undefined;
}

/** 通用收集：入边在前、持久化在后，去重与顺序由收集器统一负责。 */
function collectChannelPaths(channel: ReferenceChannel): string[] {
  const collector = new ReferencePathCollector();
  collector.collectFrom(channel.incomingIds, channel.readIncoming);
  collector.collectPersisted(channel.persistedIds, channel.readPersisted);
  return collector.paths;
}

/** 持久化 id 里是否有"空位后面还跟着非空 id"的中间空洞（末尾空洞不算）。 */
function hasInteriorGap(ids: readonly (string | null | undefined)[]): boolean {
  let sawEmpty = false;
  for (const id of ids) {
    if (id) {
      if (sawEmpty) return true;
      continue;
    }
    sawEmpty = true;
  }
  return false;
}

/** 位置对账的三种结果：接管（含占位）、退回入边路径、不接管（走普通收集结果）。 */
type PositionalOutcome =
  | { readonly kind: "positional"; readonly paths: string[] }
  | { readonly kind: "edges"; readonly paths: string[] }
  | { readonly kind: "none" };

/**
 * 位置对齐对账。
 *
 * 持久化 id 逐位解析成路径，缺失处留空串占位；只有「每个声明 id 都解析出来」且
 * 「没有入边路径，或入边路径与持久化路径逐项一致」时才接管。否则有入边路径就退回
 * 入边路径，两者皆无则不接管。
 */
function reconcilePositionalPaths(
  ids: readonly (string | null | undefined)[],
  imagePathForAsset: (assetId: string | null | undefined) => string | undefined,
  edgePaths: readonly string[],
): PositionalOutcome {
  const positionalPaths: string[] = [];
  const persistedPaths: string[] = [];
  let declaredCount = 0;
  for (const id of ids) {
    if (id) declaredCount += 1;
    const path = imagePathForAsset(id) ?? "";
    positionalPaths.push(path);
    if (path) persistedPaths.push(path);
  }

  const everyDeclaredIdResolved = persistedPaths.length === declaredCount;
  const persistedSet = new Set(persistedPaths);
  const incomingMatchesPersisted =
    edgePaths.length === persistedPaths.length &&
    edgePaths.every((path) => persistedSet.has(path));

  if (everyDeclaredIdResolved && (edgePaths.length === 0 || incomingMatchesPersisted)) {
    return { kind: "positional", paths: positionalPaths };
  }
  return edgePaths.length > 0
    ? { kind: "edges", paths: [...edgePaths] }
    : { kind: "none" };
}

/**
 * 边 → 上游 source id：目标匹配即收，顺序＝`edges` 顺序，**不去重**。
 */
export function getIncomingSourceIds(
  edges: readonly CardReferenceEdge[],
  nodeId: string,
): string[] {
  return edges
    .filter((edge) => edge.target === nodeId)
    .map((edge) => edge.source);
}

/**
 * 上游图片路径。
 *
 * @param incomingSourceIds 入边 source（顺序即优先级）。
 * @param referenceImageIds 持久化参考图 id；中间有空洞（`!id` 且后面还有非空）时
 *   走位置对齐分支，返回值含空串占位。
 * @param lookupAssetMeta 资产表查找；缺省＝查表落空。
 * @param getNodeById 节点查找；缺省时只走资产表。
 */
export function resolveReferenceImages(
  incomingSourceIds: readonly string[],
  referenceImageIds: readonly (string | null | undefined)[] | null | undefined,
  lookupAssetMeta: CardReferenceAssetLookup | undefined,
  getNodeById?: CardReferenceNodeLookup,
): string[] {
  const imagePathForAsset = (
    assetId: string | null | undefined,
  ): string | undefined => {
    if (!assetId) return undefined;
    return imageAssetPath(lookupAssetMeta?.(assetId));
  };

  /** 单个上游 source 的四级回落；非图片节点仍可按 sourceId 查资产表。 */
  const readIncomingImagePath = (sourceId: string): string | undefined => {
    const node = getNodeById?.(sourceId);
    if (node?.type !== IMAGE_NODE_TYPE) {
      return imageAssetPath(lookupAssetMeta?.(sourceId));
    }
    const nodeAssetId = firstNonEmptyString(node.data?.assetId, node.assetId);
    return (
      nonEmptyString(node.data?.path) ??
      imagePathForAsset(nodeAssetId) ??
      imageAssetPath(lookupAssetMeta?.(sourceId))
    );
  };

  const collector = new ReferencePathCollector();
  collector.collectFrom(incomingSourceIds, readIncomingImagePath);
  const edgePaths = collector.snapshot();

  const referenceIds = asReferenceIds(referenceImageIds);
  if (referenceIds === undefined) return collector.paths;

  collector.collectPersisted(referenceIds, (refId) =>
    imageAssetPath(lookupAssetMeta?.(refId)),
  );

  if (hasInteriorGap(referenceIds)) {
    const outcome = reconcilePositionalPaths(
      referenceIds,
      imagePathForAsset,
      edgePaths,
    );
    if (outcome.kind !== "none") return outcome.paths;
  }
  return collector.paths;
}

/**
 * 视频/音频共用的通道：入边要求 type 命中；持久化 id 只要求路径存在（不查 type）。
 */
function resolveTypedAssetReferences(
  incomingSourceIds: readonly string[],
  persistedIds: readonly (string | null | undefined)[] | null | undefined,
  lookupAssetMeta: CardReferenceAssetLookup | undefined,
  expectedType: CanvasNodeType,
): string[] {
  return collectChannelPaths({
    incomingIds: incomingSourceIds,
    readIncoming: (sourceId) =>
      typedAssetPath(lookupAssetMeta?.(sourceId), expectedType),
    persistedIds: asReferenceIds(persistedIds),
    // 持久化分支刻意不查 type：既有产品口径，混进别的媒体 id 也收。
    readPersisted: (refId) => nonEmptyString(lookupAssetMeta?.(refId)?.path),
  });
}

/**
 * 上游视频路径。入边只查资产表（无节点 `data.path` 回落）；持久化 id 不查 type。
 */
export function resolveReferenceVideos(
  incomingSourceIds: readonly string[],
  referenceVideoIds: readonly (string | null | undefined)[] | null | undefined,
  lookupAssetMeta: CardReferenceAssetLookup | undefined,
): string[] {
  return resolveTypedAssetReferences(
    incomingSourceIds,
    referenceVideoIds,
    lookupAssetMeta,
    VIDEO_NODE_TYPE,
  );
}

/**
 * 上游音频路径。与视频版同构：入边只查资产表；持久化 id 不查 type。
 */
export function resolveReferenceAudios(
  incomingSourceIds: readonly string[],
  referenceAudioIds: readonly (string | null | undefined)[] | null | undefined,
  lookupAssetMeta: CardReferenceAssetLookup | undefined,
): string[] {
  return resolveTypedAssetReferences(
    incomingSourceIds,
    referenceAudioIds,
    lookupAssetMeta,
    AUDIO_NODE_TYPE,
  );
}

/**
 * 上游文本路径。入边先查资产表（type=text 命中就收），未命中才回落读文本节点的
 * `data.path`；持久化 id 只收 type=text。
 *
 * @param lookupAssetMeta 资产表查找；缺省＝查表落空。
 * @param getNodeById 节点查找；缺省时只走资产表。
 */
export function resolveReferenceTexts(
  incomingSourceIds: readonly string[],
  referenceTextIds: readonly (string | null | undefined)[] | null | undefined,
  lookupAssetMeta: CardReferenceAssetLookup | undefined,
  getNodeById?: CardReferenceNodeLookup,
): string[] {
  return collectChannelPaths({
    incomingIds: incomingSourceIds,
    readIncoming: (sourceId) => {
      const assetPath = typedAssetPath(lookupAssetMeta?.(sourceId), TEXT_NODE_TYPE);
      if (assetPath !== undefined) return assetPath;
      const node = getNodeById?.(sourceId);
      return node?.type === TEXT_NODE_TYPE ? nonEmptyString(node.data?.path) : undefined;
    },
    persistedIds: asReferenceIds(referenceTextIds),
    readPersisted: (refId) =>
      typedAssetPath(lookupAssetMeta?.(refId), TEXT_NODE_TYPE),
  });
}
