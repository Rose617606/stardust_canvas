/** 画布标签协议层：常量、默认名册、名字宽度规则、名册规范化与查询助手。
 *
 * 承重约定：
 * - 调色板的数组顺序就是默认展示序，其余颜色映射都由它派生。
 * - 预置色的显示名是 i18n 键（`legacyNameKey`）；用户改过名才会有字面 `name`。
 * - 名字宽度按字素计：CJK/全角/emoji 记 2，其余记 1；截断只能整字素进出。
 * - 名册只认 v2。更老的 v1 形状（colors/transparents 两张表）不做前端迁移：
 *   后端读侧遇到非 v2 名册直接报损坏错误，前端拿不到 v1 数据，兼容分支没有入口。
 */

export const CANVAS_TAG_REGISTRY_VERSION = 2;
export const CANVAS_TAG_NAME_MAX_LENGTH = 12;

/** 七色。数组顺序就是 `orderMode: "default"` 的排序依据。 */
export const CANVAS_TAG_COLOR_PALETTE = [
  "#0A84FF",
  "#BF5AF2",
  "#FF9F0A",
  "#5E3DF5",
  "#FF5F57",
  "#30D158",
  "#FFD60A",
] as const;

export type CanvasTagColor = (typeof CANVAS_TAG_COLOR_PALETTE)[number];
export type CanvasTagKind = "color" | "keyword";
export type CanvasTagOrderMode = "default" | "custom";

export const PRESET_COLOR_TAG_IDS = {
  red: "color:red",
  orange: "color:orange",
  yellow: "color:yellow",
  green: "color:green",
  blue: "color:blue",
  purple: "color:purple",
  deepPurple: "color:deep-purple",
} as const;

/** 预置色的显示名是 i18n 键，不是字面名字——界面按当前语言解析。 */
export const PRESET_COLOR_NAME_KEYS: Readonly<Record<string, string>> = {
  [PRESET_COLOR_TAG_IDS.red]: "canvasTags.preset.red",
  [PRESET_COLOR_TAG_IDS.orange]: "canvasTags.preset.orange",
  [PRESET_COLOR_TAG_IDS.yellow]: "canvasTags.preset.yellow",
  [PRESET_COLOR_TAG_IDS.green]: "canvasTags.preset.green",
  [PRESET_COLOR_TAG_IDS.blue]: "canvasTags.preset.blue",
  [PRESET_COLOR_TAG_IDS.purple]: "canvasTags.preset.purple",
  [PRESET_COLOR_TAG_IDS.deepPurple]: "canvasTags.preset.deepPurple",
};

export const PRESET_COLOR_TAG_ID_BY_COLOR: Readonly<Record<string, string>> = {
  "#FF5F57": PRESET_COLOR_TAG_IDS.red,
  "#FF9F0A": PRESET_COLOR_TAG_IDS.orange,
  "#FFD60A": PRESET_COLOR_TAG_IDS.yellow,
  "#30D158": PRESET_COLOR_TAG_IDS.green,
  "#0A84FF": PRESET_COLOR_TAG_IDS.blue,
  "#BF5AF2": PRESET_COLOR_TAG_IDS.purple,
  "#5E3DF5": PRESET_COLOR_TAG_IDS.deepPurple,
};

export interface CanvasTag {
  id: string;
  kind: CanvasTagKind;
  color?: string;
  /** 用户改过的名字；预置色没改过时没有这个键（显示名走 `legacyNameKey`）。 */
  name?: string;
  /** 保留（在役）：预置色的显示名解析键（`tags/tagStrings.ts` 的 `resolveTagName`
   *  消费）；后端改名逻辑同样依赖该字段，协议字段，不做移除。 */
  legacyNameKey?: string;
}

export interface CanvasTagRegistry {
  version: number;
  revision: number;
  orderMode: CanvasTagOrderMode;
  tags: CanvasTag[];
}

/** 七条预置色标签。键序固定为 id/kind/color/legacyNameKey，且**不带 `name`**：
 * 未改名时显示名由 `legacyNameKey` 指向的 i18n 键解析。 */
export const PRESET_COLOR_TAGS: readonly CanvasTag[] = CANVAS_TAG_COLOR_PALETTE.map((color) => {
  const id = PRESET_COLOR_TAG_ID_BY_COLOR[color];
  return { id, kind: "color" as const, color, legacyNameKey: PRESET_COLOR_NAME_KEYS[id] };
});

/** 组装名册对象（协议版本固定为当前值）。 */
function buildRegistry(
  revision: number,
  orderMode: CanvasTagOrderMode,
  tags: CanvasTag[],
): CanvasTagRegistry {
  return { version: CANVAS_TAG_REGISTRY_VERSION, revision, orderMode, tags };
}

/** 逐条浅拷贝预置色标签；种子名册不能把内部对象交出去。 */
function clonePresetTags(): CanvasTag[] {
  const copies: CanvasTag[] = [];
  for (const presetTag of PRESET_COLOR_TAGS) {
    copies.push({ ...presetTag });
  }
  return copies;
}

/** 空工作区的种子名册：用户尚未建标签时，调色板里的七色就是全部标签。 */
export function seedTagRegistry(): CanvasTagRegistry {
  return buildRegistry(0, "default", clonePresetTags());
}

/** 宽字素的 Unicode 属性判据：每条只看一个码位。 */
const WIDE_CODEPOINT_PROPERTIES: readonly RegExp[] = [
  /\p{Script=Han}/u,
  /\p{Script=Hiragana}/u,
  /\p{Script=Katakana}/u,
  /\p{Script=Hangul}/u,
  /\p{Extended_Pictographic}/u,
  /\p{Regional_Indicator}/u,
];

/** 宽字素的固定区段：CJK 标点、全角 ASCII 变体、全角符号。 */
const WIDE_CODEPOINT_RANGES: ReadonlyArray<readonly [number, number]> = [
  [0x3000, 0x303f],
  [0xff01, 0xff60],
  [0xffe0, 0xffe6],
];

/** 组合记号：键帽与变体选择符单独出现时也按宽格计。 */
const WIDE_COMBINING_MARKS: ReadonlySet<number> = new Set([0x20e3, 0xfe0f]);

/** 单个码位是否占两格。 */
function isWideCodepoint(codepoint: number): boolean {
  if (WIDE_COMBINING_MARKS.has(codepoint)) return true;
  const inFixedRange = WIDE_CODEPOINT_RANGES.some(
    ([low, high]) => codepoint >= low && codepoint <= high,
  );
  if (inFixedRange) return true;
  const character = String.fromCodePoint(codepoint);
  return WIDE_CODEPOINT_PROPERTIES.some((property) => property.test(character));
}

/** 运行时能建字素分段器就建一个；没有就交回 null，由调用方走码位退化。 */
function createGraphemeSegmenter() {
  return typeof Intl.Segmenter === "function"
    ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
    : null;
}

/** 按字素切分名字。运行时不支持 `Intl.Segmenter` 时退化为按码位切分——
 * 切分会更碎（ZWJ 序列被拆开），但仍保证调用方拿到可迭代的段。 */
export function segmentCanvasTagName(name: string): string[] {
  const segmenter = createGraphemeSegmenter();
  if (segmenter === null) {
    return [...name];
  }
  const graphemes: string[] = [];
  for (const part of segmenter.segment(name)) {
    graphemes.push(part.segment);
  }
  return graphemes;
}

/** 一个字素占几格：**任一码位**命中宽判据即整块记 2，其余记 1。
 * 逐个码位查而不是整串正则——组合序列（emoji ZWJ、键帽）里只要有一个宽码位，
 * 整块就按两格排版；这也让判据由三张可读表驱动，而不是一条长字符类。 */
export function getCanvasTagNameGraphemeWidth(grapheme: string): number {
  for (const character of grapheme) {
    const codepoint = character.codePointAt(0);
    if (codepoint !== undefined && isWideCodepoint(codepoint)) {
      return 2;
    }
  }
  return 1;
}

/** 名字总宽度（不是 `length`）：中文一字 2 格、英文一字母 1 格。 */
export function countCanvasTagNameUnits(name: string): number {
  const graphemes = segmentCanvasTagName(name);
  let consumed = 0;
  let width = 0;
  while (consumed < graphemes.length) {
    width += getCanvasTagNameGraphemeWidth(graphemes[consumed]);
    consumed += 1;
  }
  return width;
}

/** 按宽度截断到上限；字素整块进或整块出，绝不切出半个组合字符/emoji。 */
export function truncateCanvasTagName(name: string): string {
  let usedUnits = 0;
  const kept: string[] = [];
  for (const grapheme of segmentCanvasTagName(name)) {
    const graphemeWidth = getCanvasTagNameGraphemeWidth(grapheme);
    const wouldOverflow = usedUnits + graphemeWidth > CANVAS_TAG_NAME_MAX_LENGTH;
    if (wouldOverflow) {
      break;
    }
    usedUnits += graphemeWidth;
    kept.push(grapheme);
  }
  return kept.join("");
}

export type CanvasTagNameValidation = "required" | "too-long" | null;

/** 名字校验：先 trim 再判空与宽度。空白名字与超长各给一个可翻译的错误码。 */
export function validateCanvasTagName(name: string): CanvasTagNameValidation {
  const trimmed = name.trim();
  const hasContent = trimmed.length > 0;
  if (!hasContent) return "required";
  const withinLimit = countCanvasTagNameUnits(trimmed) <= CANVAS_TAG_NAME_MAX_LENGTH;
  return withinLimit ? null : "too-long";
}

export function isCanvasTagColor(color: string): color is CanvasTagColor {
  return (CANVAS_TAG_COLOR_PALETTE as readonly string[]).includes(color);
}

const PRESET_COLOR_TAG_ID_LOOKUP = new Set<string>(Object.values(PRESET_COLOR_TAG_IDS));

/** 只有那七个预置 id 算颜色标签。kind 一律由 id 推断，不信任输入里的 `kind` 字段。 */
export function isPresetCanvasColorTagId(id: string): boolean {
  return PRESET_COLOR_TAG_ID_LOOKUP.has(id);
}

/** 两种标签种类（kind 的取值）。 */
const TAG_KIND_COLOR: CanvasTagKind = "color";
const TAG_KIND_KEYWORD: CanvasTagKind = "keyword";

/** 颜色标签 = kind 为 color 且带字符串 color；缺色不算（不造半条）。 */
export function isCanvasColorTag(tag: CanvasTag): boolean {
  const hasStringColor = typeof tag.color === "string";
  return hasStringColor && tag.kind === TAG_KIND_COLOR;
}

export function isCanvasKeywordTag(tag: CanvasTag): boolean {
  return tag.kind === TAG_KIND_KEYWORD;
}

/** 按调色板顺序排颜色标签；调色板之外的色与关键字排在后面，
 * 同档保持输入顺序（稳定排序用原下标兜底）。 */
export function orderCanvasTagsByDefaultColor(tags: readonly CanvasTag[]): CanvasTag[] {
  const paletteRank = new Map<string, number>();
  CANVAS_TAG_COLOR_PALETTE.forEach((color, index) => {
    paletteRank.set(color, index);
  });

  const ranked: Array<{ tag: CanvasTag; index: number }> = [];
  tags.forEach((tag, index) => {
    ranked.push({ tag, index });
  });
  const rankOf = (entry: { tag: CanvasTag }): number =>
    paletteRank.get(entry.tag.color ?? "") ?? Number.MAX_SAFE_INTEGER;
  ranked.sort((left, right) => {
    const leftRank = rankOf(left);
    const rightRank = rankOf(right);
    if (leftRank !== rightRank) {
      return leftRank - rightRank;
    }
    return left.index - right.index;
  });

  const ordered: CanvasTag[] = [];
  for (const entry of ranked) {
    ordered.push(entry.tag);
  }
  return ordered;
}

/** 取 trim 后的字符串；非字符串按空串。 */
function readTrimmedString(value: unknown): string {
  if (typeof value !== "string") return "";
  return value.trim();
}

/** 取可选字符串；非字符串按缺失。 */
function readOptionalString(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  return value;
}

/** 单条原始条目的规范化；不可用或重复 id 返回 null。
 * `seenIds` 由调用方持有——只有通过全部检查的条目才会登记，重复 id 只留第一条。 */
function normalizeTagEntry(candidate: unknown, seenIds: Set<string>): CanvasTag | null {
  if (!candidate || typeof candidate !== "object") return null;
  const raw = candidate as Record<string, unknown>;
  const id = readTrimmedString(raw.id);
  const name = readTrimmedString(raw.name);
  const legacyNameKey = readOptionalString(raw.legacyNameKey);
  const color = typeof raw.color === "string" && isCanvasTagColor(raw.color) ? raw.color : undefined;
  const kind: CanvasTagKind = isPresetCanvasColorTagId(id) ? "color" : "keyword";
  if (!id || seenIds.has(id) || (kind === "color" && !color)) return null;
  if (!name && !legacyNameKey) return null;
  seenIds.add(id);
  return {
    id,
    kind,
    ...(kind === "color" && color ? { color } : {}),
    name: name || undefined,
    legacyNameKey,
  };
}

/** revision 只接受非负安全整数，其余一律归零——负数/小数/超界值无法参与递增。 */
function normalizeRevision(value: unknown): number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : 0;
}

/** 排序模式只认 `custom`，其余（含缺失）都按默认序。 */
function normalizeOrderMode(value: unknown): CanvasTagOrderMode {
  return value === "custom" ? "custom" : "default";
}

/**
 * v2 名册规范化。返回 `null` 表示形状不可用，由调用方决定兜底（总入口会给种子）。
 *
 * 四条承重判据：
 * 1. `version` 必须等于 2、`tags` 必须是数组，否则整份不可用；
 * 2. `kind` 由 id 推断——id 是预置色之一才算 color，其余一律 keyword；
 * 3. `name` 与 `legacyNameKey` 都空的条目丢弃（没有可显示的名字）；
 * 4. `custom` 序读回时重新归组为「颜色 → 补回的预置色 → 关键字」。
 *
 * 第 4 条是"排序接口回显顺序 ≠ 下次读到的顺序"的客户端一侧：写接口按入参回包，
 * 读接口会在这里重新归组，调用方不能把写回包当成持久顺序。
 */
export function normalizeV2Registry(raw: unknown): CanvasTagRegistry | null {
  if (!raw || typeof raw !== "object") return null;
  const input = raw as { version?: unknown; tags?: unknown; revision?: unknown; orderMode?: unknown };
  if (input.version !== CANVAS_TAG_REGISTRY_VERSION || !Array.isArray(input.tags)) return null;

  const seenIds = new Set<string>();
  const tags: CanvasTag[] = [];
  for (const candidate of input.tags) {
    const tag = normalizeTagEntry(candidate, seenIds);
    if (tag) tags.push(tag);
  }

  const orderMode = normalizeOrderMode(input.orderMode);
  const presentIds = new Set<string>();
  for (const tag of tags) {
    presentIds.add(tag.id);
  }
  const missingPresetTags: CanvasTag[] = [];
  for (const presetTag of PRESET_COLOR_TAGS) {
    if (!presentIds.has(presetTag.id)) {
      missingPresetTags.push({ ...presetTag });
    }
  }

  // 补回缺失的预置色：七色是产品固定的调色板，名册里少了也要重新出现。
  const customOrder = ([] as CanvasTag[]).concat(
    tags.filter((tag) => tag.kind === TAG_KIND_COLOR),
    missingPresetTags,
    tags.filter((tag) => tag.kind === TAG_KIND_KEYWORD),
  );
  const defaultOrder = orderCanvasTagsByDefaultColor([...tags, ...missingPresetTags]);
  const completeTags = orderMode === "custom" ? customOrder : defaultOrder;

  return buildRegistry(normalizeRevision(input.revision), orderMode, completeTags);
}

/** 规范化总入口：v2 成功就用 v2，否则给种子（v1 不迁移，见文件头）。 */
export function normalizeTagRegistry(input: unknown): CanvasTagRegistry {
  const isObjectInput = input !== null && typeof input === "object";
  const normalizedV2 = isObjectInput ? normalizeV2Registry(input) : null;
  return normalizedV2 ?? seedTagRegistry();
}

export function buildTagIndex(registry: CanvasTagRegistry): Map<string, CanvasTag> {
  const index = new Map<string, CanvasTag>();
  for (const tag of registry.tags) {
    index.set(tag.id, tag);
  }
  return index;
}

/** id 列表 → 标签对象；不认识的 id 直接跳过，不返回占位壳。 */
export function resolveTagIds(
  tagIds: readonly string[] | undefined,
  registry: CanvasTagRegistry,
): CanvasTag[] {
  const index = buildTagIndex(registry);
  const resolved = (tagIds ?? []).map((id) => index.get(id));
  return resolved.filter((tag): tag is CanvasTag => tag !== undefined);
}

/** 重名判定按显示名（trim 后比较）；`excludeId` 用来排除正在改名的标签自己。 */
export function isTagNameTaken(
  name: string,
  resolvedNames: ReadonlyMap<string, string>,
  excludeId?: string,
): boolean {
  const needle = name.trim();
  const matchesEntry = ([id, display]: [string, string]): boolean =>
    id !== excludeId && display.trim() === needle;
  return needle.length > 0 && Array.from(resolvedNames).some(matchesEntry);
}

/** 预置色在各主题下的展示色（CSS 变量 + 兜底色）。 */
const PRESET_PRESENTATION_COLORS: Readonly<Record<string, string>> = {
  "#0A84FF": "var(--canvas-node-tag-blue-surface, #54A9FF)",
  "#BF5AF2": "var(--canvas-node-tag-purple-surface, #D28CF6)",
  "#FF9F0A": "var(--canvas-node-tag-orange-surface, #FFBC54)",
  "#5E3DF5": "var(--canvas-node-tag-deep-purple-surface, #8E77F8)",
  "#FF5F57": "var(--canvas-node-tag-red-surface, #FF8F89)",
  "#30D158": "var(--canvas-node-tag-green-surface, #6EDF8A)",
  "#FFD60A": "var(--canvas-node-tag-yellow-surface, #FFE254)",
};

/**
 * 标签展示色：预置色走主题 token，让深浅主题下的对比度由主题控制；
 * 非预置色没有对应 token，按固定强度混到白底上。
 * 查表前统一大写，调用方传小写十六进制也能命中。
 */
export function getCanvasTagPresentationColor(color: string | undefined): string | undefined {
  if (!color) return undefined;
  return (
    PRESET_PRESENTATION_COLORS[color.toUpperCase()] ??
    `color-mix(in srgb, ${color} var(--canvas-tag-presentation-strength, 70%), var(--canvas-tag-presentation-base, #ffffff))`
  );
}
