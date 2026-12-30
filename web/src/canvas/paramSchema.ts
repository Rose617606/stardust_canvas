/** 产品层参数 schema —— **客户端宽松解析**（P-461-B C5）。
 *
 * ## 这一层为什么存在
 *
 * 画布界面只认**产品层参数**（逻辑名 / 标签 / 控件类型 / 范围 / 默认 / 分组 / 顺序），
 * 不认 ComfyUI 的节点 id、输入名或节点类型。后端 `canvas/param_schema.py` 已经把这层
 * 视图剥好绑定再下发；本模块是**消费侧的唯一解析口**：清单行可选带
 * `paramSchema:{version,source,params}`，解析成功的行才把 `paramSchema` 挂到
 * `WorkflowOption` 上，非法/缺/null/版本≠1 一律**省略这个键**（降级到旧白名单，
 * 不抛、不拖垮整条清单）。
 *
 * ## 客户端口径
 *
 * - **宽松**：校验必需字段＋类型；未知**非绑定**键放行（不按“恰好 21 键”做门，
 *   以后加字段不会让今天的前端整条降级）。
 * - **拒收绑定键**：`node`/`input`/`spots`/`index`/`class_type`/`inputs` 出现在
 *   任意层级 ⇒ 整份视图不可用（绑定只活在 manifest/适配器，界面永不认它）。
 * - **版本降级**：`version !== 1`（包括字符串 `"1"`、布尔 `true`）⇒ 整份省略。
 * - **不造假控件**：未知 `control` 按原值放行，由渲染器只读展示（本模块不判“支持哪些”）。
 * - **`visibleWhen` 只隐藏**：本模块只回答“这一格此刻可不可见”，不阻止提交；
 *   执行边界仍只由 `min`/`max` 与 `options` 决定。
 *
 * 视图字段与 21 键顺序的权威在 `<repo>/src/canvas/param_schema.py`
 * （`PARAM_VIEW_KEYS`）；测试直接读后端夹具
 * `<repo>/tests/fixtures/param_schema_views.json`，不手抄字段。
 */

/** 视图版本：后端只发 1；非 1 一律降级。 */
export const PARAM_SCHEMA_VERSION = 1;

/** 绑定键（只活在 manifest/适配器）：出现在视图任意层级 ⇒ 整份不可用。 */
export const PARAM_SCHEMA_BINDING_KEYS: readonly string[] = [
  "node",
  "input",
  "spots",
  "index",
  "class_type",
  "inputs",
];

/** 控件族（后端 `param_schema.py` 的 CONTROL_*）。未知值按 `unknown` 只读处理。 */
export const SCHEMA_CONTROL_NUMBER = "number";
export const SCHEMA_CONTROL_ENUM = "enum";
export const SCHEMA_CONTROL_BOOLEAN = "boolean";
export const SCHEMA_CONTROL_TEXT = "text";
export const SCHEMA_CONTROL_SEED = "seed";
export const SCHEMA_CONTROL_MEDIA = "media";

export interface ParamSchemaOption {
  readonly value: string;
  readonly label: string;
  readonly disabled: boolean;
}

/** `visibleWhen` 的 v1 两种算子（二选一；只表达可见性）。 */
export type ParamSchemaVisibleWhen =
  | { readonly param: string; readonly equals: unknown }
  | { readonly param: string; readonly notEquals: unknown };

/** 声明式派生显示：v1 只认分辨率（`multiple` 来自 schema，组件不写死）。 */
export interface ParamSchemaResolutionDisplay {
  readonly kind: "resolution";
  readonly aspectRatioParam: string;
  readonly multiple: number;
}

/** 一格参数的视图（固定 21 键的语义；未知非绑定键已被忽略）。 */
export interface ParamSchemaParam {
  readonly label: string;
  readonly control: string;
  readonly default: unknown;
  readonly min: number | null;
  readonly max: number | null;
  readonly step: number | null;
  readonly integer: boolean;
  readonly options: readonly ParamSchemaOption[] | null;
  readonly group: string;
  readonly order: number;
  readonly advanced: boolean;
  readonly unit: string;
  readonly help: string;
  readonly required: boolean;
  readonly visibleWhen: ParamSchemaVisibleWhen | null;
  readonly verifiedMax: number | null;
  readonly unverifiedHint: string | null;
  readonly display: ParamSchemaResolutionDisplay | null;
  readonly randomizePerRun: boolean;
  readonly mediaKind: string | null;
  readonly maxItems: number | null;
}

/** API 行尾的 `paramSchema` 信封。 */
export interface ParamSchemaView {
  readonly version: typeof PARAM_SCHEMA_VERSION;
  readonly source: string;
  readonly params: Readonly<Record<string, ParamSchemaParam>>;
}

/** 卡上用到的 schema 行形状（`WorkflowOption` 结构上满足它；不反向依赖清单模块）。 */
export interface ParamSchemaWorkflowRow {
  readonly mediaType?: string | null;
  readonly paramSchema?: ParamSchemaView | null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonBlankString(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** 绑定键出现在任意层级都算违约（对象/数组都要走）。 */
function containsBindingKey(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(containsBindingKey);
  if (!isRecord(value)) return false;
  for (const [key, child] of Object.entries(value)) {
    if (PARAM_SCHEMA_BINDING_KEYS.includes(key)) return true;
    if (containsBindingKey(child)) return true;
  }
  return false;
}

/** 读取布尔字段：缺省回 `fallback`；给了非布尔 ⇒ `null`（调用方判整格非法）。 */
function readBooleanField(
  raw: Record<string, unknown>,
  key: string,
  fallback: boolean,
): boolean | null {
  const value = raw[key];
  if (value === undefined) return fallback;
  return typeof value === "boolean" ? value : null;
}

/** 读取字符串字段：缺省回 `fallback`；给了非字符串 ⇒ `null`。 */
function readStringField(
  raw: Record<string, unknown>,
  key: string,
  fallback: string,
): string | null {
  const value = raw[key];
  if (value === undefined) return fallback;
  return typeof value === "string" ? value : null;
}

/** 读取数字字段：缺省/null ⇒ `null`；给了非有限数字 ⇒ `undefined`（非法）。 */
function readNullableNumber(value: unknown): number | null | undefined {
  if (value === undefined || value === null) return null;
  return isFiniteNumber(value) ? value : undefined;
}

function readOrder(raw: Record<string, unknown>, fallback: number): number | null {
  const value = raw.order;
  if (value === undefined) return fallback;
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0) return null;
  return value;
}

function readOptions(raw: Record<string, unknown>): readonly ParamSchemaOption[] | null | undefined {
  const value = raw.options;
  if (value === undefined || value === null) return null;
  if (!Array.isArray(value) || value.length === 0) return undefined;
  const options: ParamSchemaOption[] = [];
  for (const item of value) {
    if (!isRecord(item)) return undefined;
    if (!isNonBlankString(item.value) || !isNonBlankString(item.label)) return undefined;
    const disabled = item.disabled;
    if (disabled !== undefined && typeof disabled !== "boolean") return undefined;
    options.push({ value: item.value, label: item.label, disabled: disabled === true });
  }
  return options;
}

function isScalarOperand(value: unknown): boolean {
  return (
    value === null ||
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  );
}

function readVisibleWhen(value: unknown): ParamSchemaVisibleWhen | null | undefined {
  if (value === undefined || value === null) return null;
  if (!isRecord(value)) return undefined;
  const keys = Object.keys(value).sort();
  const hasEquals = keys.length === 2 && keys[0] === "equals" && keys[1] === "param";
  const hasNotEquals = keys.length === 2 && keys[0] === "notEquals" && keys[1] === "param";
  if (!hasEquals && !hasNotEquals) return undefined;
  if (!isNonBlankString(value.param)) return undefined;
  const operand = hasEquals ? value.equals : value.notEquals;
  if (!isScalarOperand(operand)) return undefined;
  return hasEquals
    ? { param: value.param, equals: operand }
    : { param: value.param, notEquals: operand };
}

function readDisplay(
  value: unknown,
): ParamSchemaResolutionDisplay | null | undefined {
  if (value === undefined || value === null) return null;
  if (!isRecord(value)) return undefined;
  // 未知 kind：不认识的派生显示（未来版本）⇒ 不画派生行，但参数本身照常可用。
  if (value.kind !== "resolution") return null;
  if (!isNonBlankString(value.aspectRatioParam)) return undefined;
  if (!isFiniteNumber(value.multiple) || value.multiple <= 0) return undefined;
  return {
    kind: "resolution",
    aspectRatioParam: value.aspectRatioParam,
    multiple: value.multiple,
  };
}

/** `seed` 的视图缺省是十进制整数字符串（后端在视图边界换表示）。 */
const SEED_DEFAULT_PATTERN = /^\d+$/;

function readParamDefault(
  control: string,
  raw: Record<string, unknown>,
  options: readonly ParamSchemaOption[] | null,
): unknown | undefined {
  if (!("default" in raw)) return undefined;
  const value = raw.default;
  switch (control) {
    case SCHEMA_CONTROL_NUMBER:
      return isFiniteNumber(value) ? value : undefined;
    case SCHEMA_CONTROL_SEED:
      return typeof value === "string" && SEED_DEFAULT_PATTERN.test(value) ? value : undefined;
    case SCHEMA_CONTROL_ENUM:
      if (typeof value !== "string" || options === null) return undefined;
      return options.some((option) => option.value === value && !option.disabled)
        ? value
        : undefined;
    case SCHEMA_CONTROL_BOOLEAN:
      return typeof value === "boolean" ? value : undefined;
    case SCHEMA_CONTROL_TEXT:
      return typeof value === "string" ? value : undefined;
    case SCHEMA_CONTROL_MEDIA:
      if (value === null) return null;
      if (typeof value === "string" && value.trim() !== "") return value;
      if (
        Array.isArray(value) &&
        value.length > 0 &&
        value.every((item) => isNonBlankString(item))
      ) {
        return value;
      }
      return undefined;
    default:
      // 未知控件：不猜语义，缺省按原值携带（渲染器只读展示）。
      return value;
  }
}

function readParam(raw: unknown, fallbackOrder: number): ParamSchemaParam | null {
  if (!isRecord(raw)) return null;
  const label = isNonBlankString(raw.label) ? raw.label : null;
  const control = isNonBlankString(raw.control) ? raw.control : null;
  if (label === null || control === null) return null;

  const group = readStringField(raw, "group", "basic");
  const order = readOrder(raw, fallbackOrder);
  const advanced = readBooleanField(raw, "advanced", false);
  const required = readBooleanField(raw, "required", false);
  const randomizePerRun = readBooleanField(raw, "randomizePerRun", false);
  const integer = readBooleanField(raw, "integer", false);
  const unit = readStringField(raw, "unit", "");
  const help = readStringField(raw, "help", "");
  if (
    group === null ||
    order === null ||
    advanced === null ||
    required === null ||
    randomizePerRun === null ||
    integer === null ||
    unit === null ||
    help === null
  ) {
    return null;
  }

  const min = readNullableNumber(raw.min);
  const max = readNullableNumber(raw.max);
  const step = readNullableNumber(raw.step);
  const verifiedMax = readNullableNumber(raw.verifiedMax);
  if (min === undefined || max === undefined || step === undefined || verifiedMax === undefined) {
    return null;
  }

  const options = readOptions(raw);
  if (options === undefined) return null;

  const visibleWhen = readVisibleWhen(raw.visibleWhen);
  const display = readDisplay(raw.display);
  if (visibleWhen === undefined || display === undefined) return null;

  const unverifiedHint = raw.unverifiedHint;
  if (
    unverifiedHint !== undefined &&
    unverifiedHint !== null &&
    !isNonBlankString(unverifiedHint)
  ) {
    return null;
  }

  const mediaKind = raw.mediaKind;
  const maxItems = raw.maxItems;
  const normalizedMediaKind =
    mediaKind === undefined || mediaKind === null
      ? null
      : typeof mediaKind === "string"
        ? mediaKind
        : undefined;
  const normalizedMaxItems =
    maxItems === undefined || maxItems === null
      ? null
      : isFiniteNumber(maxItems)
        ? maxItems
        : undefined;
  if (normalizedMediaKind === undefined || normalizedMaxItems === undefined) return null;

  // `readParamDefault` 用 `undefined` 表示“不合法”，但 media 的合法缺省就是 `null`；
  // 只有“`default` 键显式写成 undefined”这一种情况会被放行（JSON 里不会出现，
  // 防御的是直接调用本函数的 JS 对象）。
  const defaultValue = readParamDefault(control, raw, options);
  if (defaultValue === undefined && !("default" in raw && raw.default === undefined)) {
    return null;
  }

  if (control === SCHEMA_CONTROL_NUMBER || control === SCHEMA_CONTROL_SEED) {
    if (min === null || max === null || step === null || step <= 0 || min > max) return null;
    if (control === SCHEMA_CONTROL_NUMBER) {
      if (integer && typeof defaultValue === "number" && !Number.isInteger(defaultValue)) {
        return null;
      }
      if (typeof defaultValue !== "number" || defaultValue < min || defaultValue > max) {
        return null;
      }
    } else {
      if (typeof defaultValue !== "string") return null;
      const numericDefault = Number(defaultValue);
      if (!Number.isFinite(numericDefault) || numericDefault < min || numericDefault > max) {
        return null;
      }
    }
    if (verifiedMax !== null && (verifiedMax < min || verifiedMax > max)) return null;
  }

  if (control === SCHEMA_CONTROL_ENUM && options === null) return null;

  return {
    label,
    control,
    default: defaultValue,
    min,
    max,
    step,
    integer,
    options,
    group,
    order,
    advanced,
    unit,
    help,
    required,
    visibleWhen,
    verifiedMax,
    unverifiedHint: typeof unverifiedHint === "string" ? unverifiedHint : null,
    display,
    randomizePerRun,
    mediaKind: normalizedMediaKind,
    maxItems: normalizedMaxItems,
  };
}

/**
 * 解析一段 `paramSchema` 原始值。**永不抛**：不可用就回 `null`（调用方省略这个键）。
 *
 * `null` 的三种情形都按同一口径处理：缺键、显式 null、形状/版本/绑定键不合格——
 * 前端只有“按 schema 渲染”与“回落旧表”两档，不区分内部原因。
 */
export function readParamSchema(raw: unknown): ParamSchemaView | null {
  if (!isRecord(raw)) return null;
  if (containsBindingKey(raw)) return null;
  if (raw.version !== PARAM_SCHEMA_VERSION) return null;
  if (!isNonBlankString(raw.source)) return null;
  if (!isRecord(raw.params)) return null;

  // Why Map：参数名是外部输入；用普通对象承载 `__proto__` 这类名字会写进原型链。
  const params = new Map<string, ParamSchemaParam>();
  let fallbackOrder = 0;
  for (const [name, paramRaw] of Object.entries(raw.params)) {
    if (!isNonBlankString(name)) return null;
    const param = readParam(paramRaw, fallbackOrder);
    if (param === null) return null;
    params.set(name, param);
    fallbackOrder += 1;
  }

  // 跨参数引用：view 是自足契约——引用了不存在的参数 ⇒ 整份不可用（否则控件会
  // 永远等不到条件/派生不出数值，属于静默错误）。
  for (const param of params.values()) {
    const condition = param.visibleWhen;
    if (condition !== null && !params.has(condition.param)) return null;
    const display = param.display;
    if (display !== null) {
      const target = params.get(display.aspectRatioParam);
      if (target === undefined || target.control !== SCHEMA_CONTROL_ENUM) return null;
    }
  }

  return {
    version: PARAM_SCHEMA_VERSION,
    source: raw.source,
    params: Object.fromEntries(params),
  };
}

function scalarText(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value === "boolean") return String(value);
  return null;
}

/**
 * 这一格此刻可不可见（`visibleWhen` 的 **v1 唯一语义**）。
 *
 * 只隐藏控件；**不阻止提交**，也不与目标参数的取值域做交叉校验（契约见
 * `param_schema.py` 的「visibleWhen 的边界」）。被引用参数没有值时：
 * `equals` 不成立、`notEquals` 成立。
 */
export function schemaParamIsVisible(
  param: ParamSchemaParam,
  values: ReadonlyMap<string, string>,
): boolean {
  const condition = param.visibleWhen;
  if (condition === null) return true;
  const current = values.get(condition.param);
  if ("equals" in condition) {
    const operand = scalarText(condition.equals);
    return operand !== null && current === operand;
  }
  const operand = scalarText(condition.notEquals);
  return operand === null || current !== operand;
}

/**
 * 旧原始键不注入请求的**最小安全机制**（P-461-B e1 第 6 条）。
 *
 * 旧卡上可能同时存在键约定拼写（`115.aspect_ratio`、`140:129.noise_seed`）与
 * schema 逻辑名（`aspect_ratio`、`seed`）。后端的 `inject` 按 dict 序写同一落点、
 * 后写者静默赢，所以 schema 路径生效时，**后缀命中 schema 逻辑名的点号键**不送进
 * 提交体（schema 值胜）。
 *
 * 收窄口径（e1 复核）：只剥 schema 覆盖到的旧键——`140:133.value`
 * （duration 旧键，schema 里没有 duration）**必须保留**，否则旧卡时长控件显示旧值、
 * 提交却回默认，等于静默丢用户设置。H3 的 seed 旧键输入名是 `noise_seed`，按
 * `noise_seed → seed` 映射命中。
 *
 * 本段不清理卡上旧数据——只在请求体出口过滤。`source_node_id`/`replace_node_id`/
 * `filename` 这类画布自己的键没有点号，按原值保留。
 */
export function stripSchemaBindingKeys(
  params: Record<string, string> | null | undefined,
  schema: ParamSchemaView | null | undefined,
): Record<string, string> | null | undefined {
  if (params === null || params === undefined || schema === null || schema === undefined) {
    return params;
  }
  const names = new Set(Object.keys(schema.params));
  let changed = false;
  const kept: Array<[string, string]> = [];
  for (const [key, value] of Object.entries(params)) {
    const dot = key.lastIndexOf(".");
    const suffix = dot > 0 ? key.slice(dot + 1) : "";
    const hitsSchema = suffix !== "" && schemaLogicalNameForInputSuffix(suffix, names) !== null;
    if (!names.has(key) && hitsSchema) {
      changed = true;
      continue;
    }
    kept.push([key, value]);
  }
  // `Object.fromEntries` 用 DefineOwnProperty 建键，`__proto__` 这类名字不会写上原型。
  return changed ? Object.fromEntries(kept) : params;
}

/** 输入名与逻辑名不同的已知旧拼写（只记录有真实旧数据的映射）。 */
const SCHEMA_INPUT_SUFFIX_ALIASES: Readonly<Record<string, string>> = {
  // H3 的 seed：manifest 逻辑名 `seed`，ComfyUI 输入名 `noise_seed`（旧键 `140:129.noise_seed`）。
  noise_seed: "seed",
};

function schemaLogicalNameForInputSuffix(
  suffix: string,
  names: ReadonlySet<string>,
): string | null {
  if (names.has(suffix)) return suffix;
  const alias = SCHEMA_INPUT_SUFFIX_ALIASES[suffix];
  return alias !== undefined && names.has(alias) ? alias : null;
}
