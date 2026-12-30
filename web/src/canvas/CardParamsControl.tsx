/** 卡上「生成参数」——**平铺**的分段控件。
 *
 * 「尺寸与分辨率直接可见可点：选中后『尺寸』8 档、『分辨率』1K/2K/4K 用
 * **分段控件或选择框**平铺在参数区，不许藏在 chip 弹层里；点一下要真写进 `data.params`
 * （键仍走 manifest 名）。真机必须验证在 Dialog 里点得动。」
 *
 * 旧形态是 chip ＋ 卡内弹层；弹层在「详细编辑」Dialog 里会被滚区/层级挤，且用户
 * 看不见有哪些选项。现在改成：
 * - 每个参数一组：小标题 ＋ 一排分段按钮（枚举）／数字输入（数字参数）；
 * - 值立刻经 `mergeCardParam` 写回 `data.params`（字符串、清旧键，暗雷 #2）；
 * - 禁用档（flux3 的 4K＝16MP 本地轨未验证）画出来但不可点，写侧同一判据。
 *
 * ## P-461-B：按产品层 schema 渲染
 *
 * 传了 `workflow` 且带 `paramSchema` 时，参数区改由 schema 驱动：
 * - `enum` → 分段按钮；`number`/`seed` → 数字输入；`text` → 文本输入（可写）；
 * - `boolean`/`media`/未知 control → **只读**按原值展示（第一段不假装可编辑）；
 * - `display.kind === "resolution"` → 派生分辨率行（公式在 `cardParams.ts`，
 *   组件只把 schema 的 `multiple` 传进去，**这里没有任何分辨率公式/写死的 32**）；
 * - `verifiedMax` 及以上 → 亮 `unverifiedHint`（只提示，不夹取值）；
 * - `workflowLoading` ⇒ 骨架屏；**不先画旧两格再跳三格**（旧表只在 schema
 *   不可用/请求失败时兜底）。
 *
 * 判据仍只在 `cardParams.ts`（`resolveCardParams` 唯一一份）；本文件只做「画 / 改 / 说」。
 */

import { useCallback, useRef, useState } from "react";
import { Skeleton } from "../components/ui/skeleton";
import { useUpdateNodeData } from "./nodeDataWrite";
import {
  CARD_PARAM_ADVANCED_LABEL,
  CARD_PARAM_SEED_LABEL,
  CARD_PARAM_SEED_RANDOM_LABEL,
  CARD_PARAM_SEED_RANDOMIZE_LABEL,
  canonicalDecimalParamValue,
  canonicalNumberParamValue,
  canonicalSchemaNumberParamValue,
  canonicalSchemaSeedParamValue,
  canonicalSeedParamValue,
  deriveResolutionSize,
  isCardParamsCandidate,
  isSelectableParamOption,
  mergeCardParam,
  resolveCardParams,
  type CardParamOption,
  type CardParamWorkflowRow,
  type CardParamsNode,
  type ResolvedCardParam,
  type ResolvedSchemaCardParam,
} from "./cardParams";

/** 参数区的 testid（照用旧名，锚不迁；语义＝平铺容器）。 */
export const CARD_PARAMS_CHIP_TESTID = "canvas-card-params";
/** 兼容导出：旧弹层已不存在（平铺后没有「层」）。 */
export const CARD_PARAMS_POPOVER_TESTID = CARD_PARAMS_CHIP_TESTID;

/** P-461-B：schema 行未到时的骨架屏（不先画旧两格）。 */
export const CARD_PARAMS_SKELETON_TESTID = "canvas-card-params-skeleton";

/** P-319 控件锚（测试契约；`seed` 输入照用 `paramControlTestId`，仍是 `…-seed`）。 */
export const CARD_PARAMS_SEED_TESTID = "canvas-card-params-seed";
export const CARD_PARAMS_SEED_RANDOMIZE_TESTID = "canvas-card-params-seed-randomize";
export const CARD_PARAMS_SEED_RANDOM_TOGGLE_TESTID =
  "canvas-card-params-seed-random-toggle";
export const CARD_PARAMS_ADVANCED_TOGGLE_TESTID = "canvas-card-params-advanced-toggle";

const CARD_PARAMS_NODE_GONE_TEXT = "没记上：画布上已经没有这个节点了。";

/** schema 没给 `unverifiedHint` 时的兜底文案（产品口径，照实）。 */
const SCHEMA_UNVERIFIED_HINT_FALLBACK = "未验证：可能显存不足/更慢";

const SEED_RANDOM_LABEL = CARD_PARAM_SEED_RANDOM_LABEL;
const SEED_RANDOMIZE_LABEL = CARD_PARAM_SEED_RANDOMIZE_LABEL;
const SEED_LABEL = CARD_PARAM_SEED_LABEL;
const ADVANCED_LABEL = CARD_PARAM_ADVANCED_LABEL;

/** 每一格控件的 testid：参数名里的下划线换成连字符（`canvas-card-params-<名>`）。 */
function paramControlTestId(paramKey: string): string {
  return `canvas-card-params-${paramKey.replaceAll("_", "-")}`;
}

/** 分段按钮的 testid：`…-option-<下标>`（下标与 label 一起给自动化认）。 */
function paramOptionTestId(paramKey: string, index: number): string {
  return `${paramControlTestId(paramKey)}-option-${index}`;
}

// `tabular-nums`：与既有「时长」输入同一口径（`CardDurationControl` 的数值框
// 已用等宽数字）——0.92 / 2.07 / 1312×736 换值时列不会左右跳。
const PARAM_CONTROL_CLASS =
  "box-border h-7 w-full rounded-sm border border-input bg-background px-1.5 text-[11px] tabular-nums text-foreground focus:border-ring focus:outline-none";

/** 数字输入的最小模型（白名单 / schema 两型结构上都满足）。 */
interface NumberFieldModel {
  paramKey: string;
  label: string;
  value: string;
  min: number;
  max: number;
  step: number;
}

interface NumberParamFieldProps {
  param: NumberFieldModel;
  canonicalize: (raw: string) => string | null;
  onChange: (value: string) => void;
}

/** 数字参数输入框：本地草稿 + 合法才写回（详见模块头「两种控件」）。 */
function NumberParamField({ param, canonicalize, onChange }: NumberParamFieldProps) {
  const [draft, setDraft] = useState(param.value);
  const [lastValue, setLastValue] = useState(param.value);

  // 文档里那一格变了（外面改了它）⇒ 草稿跟着走；渲染期对齐，理由同 MediaNode 提示词块。
  if (lastValue !== param.value) {
    setLastValue(param.value);
    setDraft(param.value);
  }

  const handleInputChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    const raw = event.target.value;
    setDraft(raw);
    if (raw === "") {
      onChange("");
      return;
    }
    const canonical = canonicalize(raw);
    if (canonical !== null) onChange(canonical);
  };

  const handleBlur = (): void => {
    if (draft !== "" && canonicalize(draft) === null) {
      setDraft(param.value);
    }
  };

  return (
    <input
      type="number"
      className={`${PARAM_CONTROL_CLASS} w-28`}
      data-testid={paramControlTestId(param.paramKey)}
      aria-label={param.label}
      min={param.min}
      max={param.max}
      step={param.step}
      value={draft}
      onChange={handleInputChange}
      onBlur={handleBlur}
      onPointerDown={(event) => event.stopPropagation()}
      onKeyDown={(event) => event.stopPropagation()}
    />
  );
}

/** 生成一枚 [0, 2^53) 的种子（与后端 `apply_random_seed` 的 `randbelow(2**53)` 同界）。
 *
 * Why 用 `Number.MAX_SAFE_INTEGER` 当乘数：它就是 2^53−1，结果 `floor` 后仍落在安全
 * 整数内；用 `String` 收尾，绝不把 seed 当数值写回（P-319 C4 只要求整数字符串）。 */
function randomSeedValue(): string {
  return String(Math.floor(Math.random() * Number.MAX_SAFE_INTEGER));
}

interface SeedFieldModel {
  paramKey: string;
  label: string;
  value: string;
}

interface SeedParamFieldProps {
  param: SeedFieldModel;
  disabled: boolean;
  canonicalize: (raw: string) => string | null;
  onChange: (value: string) => void;
}

/** seed 输入框：字符串整数，合法才写回（大数按原值，不经 Number）。 */
function SeedParamField({ param, disabled, canonicalize, onChange }: SeedParamFieldProps) {
  const [draft, setDraft] = useState(param.value);
  const [lastValue, setLastValue] = useState(param.value);

  if (lastValue !== param.value) {
    setLastValue(param.value);
    setDraft(param.value);
  }

  const handleInputChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    const raw = event.target.value;
    setDraft(raw);
    if (raw === "") {
      onChange("");
      return;
    }
    const canonical = canonicalize(raw);
    if (canonical !== null) onChange(canonical);
  };

  const handleBlur = (): void => {
    if (draft !== "" && canonicalize(draft) === null) {
      setDraft(param.value);
    }
  };

  return (
    <input
      // 用 text 而不是 number：大 seed（16 位以上）在 number 框里会被浏览器按数值
      // 归一，且会出 spinner；契约是「原值字符串」。
      type="text"
      inputMode="numeric"
      className={`${PARAM_CONTROL_CLASS} w-36 disabled:cursor-not-allowed disabled:opacity-40`}
      data-testid={paramControlTestId(param.paramKey)}
      aria-label={param.label}
      value={draft}
      disabled={disabled}
      onChange={handleInputChange}
      onBlur={handleBlur}
      onPointerDown={(event) => event.stopPropagation()}
      onKeyDown={(event) => event.stopPropagation()}
    />
  );
}

/** 文本参数输入框（schema 的 `text` 控件；可写）。空串不写（与 `mergeCardParam` 的删键口径一致）。 */
function TextParamField({
  param,
  onChange,
}: {
  param: { paramKey: string; label: string; value: string };
  onChange: (value: string) => void;
}) {
  const [draft, setDraft] = useState(param.value);
  const [lastValue, setLastValue] = useState(param.value);

  if (lastValue !== param.value) {
    setLastValue(param.value);
    setDraft(param.value);
  }

  return (
    <input
      type="text"
      className={PARAM_CONTROL_CLASS}
      data-testid={paramControlTestId(param.paramKey)}
      aria-label={param.label}
      value={draft}
      onChange={(event) => {
        const raw = event.target.value;
        setDraft(raw);
        if (raw !== "") onChange(raw);
      }}
      onBlur={() => {
        if (draft.trim() === "") setDraft(param.value);
      }}
      onPointerDown={(event) => event.stopPropagation()}
      onKeyDown={(event) => event.stopPropagation()}
    />
  );
}

/** 卡上是否已经钉着一个**具体 seed**（canonical 名或旧键，非空字符串）。
 *
 * Why 需要它：h3 的「每轮随机」默认开，但一旦用户关掉并填了 seed，params 里就有值。
 * 关掉详情窗再打开会重挂本组件——若只看默认值，开关会显示「开」而 seed 仍在 params
 * 里 ⇒ 体里带着 seed、用户看到的却是「每轮随机」。有具体 seed ⇒ 初始态按「关」显示
 * （显式 seed 就是用户的复现意图；后端也只在没给 seed 时才随机）。
 */
function hasExplicitSeedParam(params: unknown, seedParam: ResolvedCardParam): boolean {
  if (typeof params !== "object" || params === null || Array.isArray(params)) return false;
  const record = params as Record<string, unknown>;
  return [seedParam.paramKey, ...seedParam.legacyParamKeys].some((key) => {
    const value = record[key];
    return typeof value === "string" && value.trim() !== "";
  });
}

/** 可写的枚举选项（白名单枚举 / schema 枚举）；其它控件回 null（不按选项校验）。 */
function writableParamOptions(param: ResolvedCardParam): readonly CardParamOption[] | null {
  // 旧白名单枚举的 `control` 是**可省略**的（`control?: "option"`）⇒ undefined 也是枚举。
  if (param.control === undefined || param.control === "option") return param.options;
  if (param.control === "enum") return param.options ?? [];
  return null;
}

function isSchemaParam(param: ResolvedCardParam): param is ResolvedSchemaCardParam {
  return "source" in param && param.source === "schema";
}


/** schema 数字格的派生分辨率行文案；不是 schema/无 display/坏值 ⇒ null。 */
function schemaResolutionText(
  param: ResolvedCardParam,
  allParams: readonly ResolvedCardParam[],
): string | null {
  if (!isSchemaParam(param) || param.control !== "number") return null;
  const display = param.display;
  if (display === undefined) return null;
  const aspectValue = allParams.find(
    (candidate) => candidate.paramKey === display.aspectRatioParam,
  )?.value;
  if (aspectValue === undefined) return null;
  const size = deriveResolutionSize(aspectValue, Number(param.value), display.multiple);
  return size === null ? null : `约 ${size.width}×${size.height}`;
}

/** schema 数字格的未验证提示文案；不高于 `verifiedMax` ⇒ null（不夹取，只提示）。 */
function schemaUnverifiedText(param: ResolvedCardParam): string | null {
  if (!isSchemaParam(param) || param.control !== "number") return null;
  const verifiedMax = param.verifiedMax;
  if (typeof verifiedMax !== "number") return null;
  const value = Number(param.value);
  if (!Number.isFinite(value) || value <= verifiedMax) return null;
  return param.unverifiedHint ?? SCHEMA_UNVERIFIED_HINT_FALLBACK;
}

interface ParamHintProps {
  param: ResolvedCardParam;
}

function ParamHint({ param }: ParamHintProps) {
  if (param.hint === undefined) return null;
  return (
    <span
      data-testid={`${paramControlTestId(param.paramKey)}-hint`}
      className="text-[10px] leading-[1.4] text-muted-foreground"
    >
      {param.hint}
    </span>
  );
}

interface OptionButtonGroupProps {
  param: ResolvedCardParam & { options: readonly CardParamOption[] };
  onChange: (param: ResolvedCardParam, value: string) => void;
}

/** 枚举一组分段按钮（白名单 / schema 共用；testid 与旧锚一致）。 */
function OptionButtonGroup({ param, onChange }: OptionButtonGroupProps) {
  return (
    <div
      className="grid grid-cols-4 gap-1"
      role="group"
      aria-label={param.label}
      data-testid={paramControlTestId(param.paramKey)}
    >
      {param.options.map((option, index) => {
        const selected = option.value === param.value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={selected}
            disabled={option.disabled === true}
            data-testid={paramOptionTestId(param.paramKey, index)}
            data-param-value={option.value}
            className={`h-7 cursor-pointer rounded-sm border px-1 text-[11px] leading-none transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-40 ${
              selected
                ? "border-primary bg-primary text-primary-foreground"
                : "border-border bg-card text-foreground hover:border-muted-foreground/40 hover:bg-secondary"
            }`}
            onClick={() => onChange(param, option.value)}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

interface ParamRowProps {
  param: ResolvedCardParam;
  allParams: readonly ResolvedCardParam[];
  randomizeOn: boolean;
  onChange: (param: ResolvedCardParam, value: string) => void;
  onToggleRandomize: (param: ResolvedCardParam) => void;
  onRandomize: (param: ResolvedCardParam) => void;
}

/** 参数行：标题 ＋ 控件（seed／数字／枚举／文本／只读）＋ 可选解释＋派生/警告。 */
function ParamRow({
  param,
  allParams,
  randomizeOn,
  onChange,
  onToggleRandomize,
  onRandomize,
}: ParamRowProps) {
  // 注意：这里不能写成返回类型谓词的 helper——`is` 会把 false 分支错误收窄成
  // 「只剩白名单枚举」，后面的 number 分支就变成 never。内联条件由 TS 按 `control` 收窄。
  if (param.seed === true && (param.control === "number" || param.control === "seed")) {
    const roundRandom = param.randomizeSeed === true;
    const bounds = { min: param.min ?? 0, max: param.max ?? Number.MAX_SAFE_INTEGER, step: 1 };
    return (
      <div className="flex flex-col gap-1">
        <span className="text-[11px] leading-[1.3] text-muted-foreground">{SEED_LABEL}</span>
        <div className="flex items-center gap-2">
          {roundRandom ? (
            <button
              type="button"
              role="switch"
              aria-checked={randomizeOn}
              data-testid={CARD_PARAMS_SEED_RANDOM_TOGGLE_TESTID}
              className={`h-7 flex-none cursor-pointer rounded-sm border px-2 text-[11px] leading-none transition-colors duration-150 ${
                randomizeOn
                  ? "border-primary bg-primary text-primary-foreground"
                  : "border-border bg-card text-foreground hover:border-muted-foreground/40 hover:bg-secondary"
              }`}
              onClick={() => onToggleRandomize(param)}
            >
              {SEED_RANDOM_LABEL}
            </button>
          ) : null}
          <SeedParamField
            param={param}
            disabled={roundRandom && randomizeOn}
            canonicalize={(raw) =>
              isSchemaParam(param)
                ? canonicalSchemaSeedParamValue(raw, bounds)
                : canonicalSeedParamValue(raw, bounds)
            }
            onChange={(value) => onChange(param, value)}
          />
          {roundRandom ? null : (
            <button
              type="button"
              data-testid={CARD_PARAMS_SEED_RANDOMIZE_TESTID}
              className="h-7 flex-none cursor-pointer rounded-sm border border-border bg-card px-2 text-[11px] leading-none text-foreground transition-colors duration-150 hover:border-muted-foreground/40 hover:bg-secondary"
              onClick={() => onRandomize(param)}
            >
              {SEED_RANDOMIZE_LABEL}
            </button>
          )}
        </div>
        <ParamHint param={param} />
      </div>
    );
  }

  if (param.control === "number") {
    const resolutionText = schemaResolutionText(param, allParams);
    const unverifiedText = schemaUnverifiedText(param);
    return (
      <div className="flex flex-col gap-1">
        <span className="text-[11px] leading-[1.3] text-muted-foreground">{param.label}</span>
        <NumberParamField
          param={{
            paramKey: param.paramKey,
            label: param.label,
            value: param.value,
            min: param.min ?? 0,
            max: param.max ?? 0,
            step: param.step ?? 1,
          }}
          canonicalize={(raw) => {
            if (isSchemaParam(param)) {
              return canonicalSchemaNumberParamValue(raw, {
                min: param.min ?? null,
                max: param.max ?? null,
                integer: param.integer === true,
              });
            }
            return param.allowDecimal === true
              ? canonicalDecimalParamValue(raw, param)
              : canonicalNumberParamValue(raw, param);
          }}
          onChange={(value) => onChange(param, value)}
        />
        {resolutionText !== null ? (
          <span
            data-testid={`${paramControlTestId(param.paramKey)}-resolution`}
            className="text-[10px] leading-[1.4] tabular-nums text-muted-foreground"
          >
            {resolutionText}
          </span>
        ) : null}
        {unverifiedText !== null ? (
          <span
            data-testid={`${paramControlTestId(param.paramKey)}-warning`}
            className="text-[10px] leading-[1.4] text-warning"
            role="status"
          >
            {unverifiedText}
          </span>
        ) : null}
        <ParamHint param={param} />
      </div>
    );
  }

  if (param.control === undefined || param.control === "option" || param.control === "enum") {
    return (
      <div className="flex flex-col gap-1">
        <span className="text-[11px] leading-[1.3] text-muted-foreground">{param.label}</span>
        <OptionButtonGroup
          param={{ ...param, options: param.options ?? [] }}
          onChange={onChange}
        />
        <ParamHint param={param} />
      </div>
    );
  }

  if (param.control === "text") {
    return (
      <div className="flex flex-col gap-1">
        <span className="text-[11px] leading-[1.3] text-muted-foreground">{param.label}</span>
        <TextParamField param={param} onChange={(value) => onChange(param, value)} />
        <ParamHint param={param} />
      </div>
    );
  }

  if (param.control === "boolean") {
    const checked = param.value === "true";
    return (
      <div className="flex flex-col gap-1">
        <span className="text-[11px] leading-[1.3] text-muted-foreground">{param.label}</span>
        <label className="flex h-7 items-center gap-2 text-[11px] leading-none text-muted-foreground">
          <input
            type="checkbox"
            className="size-3.5 cursor-not-allowed accent-muted-foreground"
            data-testid={paramControlTestId(param.paramKey)}
            aria-label={param.label}
            checked={checked}
            disabled
            readOnly
          />
          <span>{checked ? "开" : "关"}</span>
        </label>
        <ParamHint param={param} />
      </div>
    );
  }

  // media / 未知 control：只读按原值展示（不造假控件）。
  return (
    <div className="flex flex-col gap-1">
      <span className="text-[11px] leading-[1.3] text-muted-foreground">{param.label}</span>
      <span
        data-testid={paramControlTestId(param.paramKey)}
        className="box-border h-7 w-full truncate rounded-sm border border-border bg-secondary px-1.5 text-[11px] leading-7 text-muted-foreground"
        title={param.value}
      >
        {param.value}
      </span>
      <ParamHint param={param} />
    </div>
  );
}

/** schema 行未到时的骨架（只画形状，不画旧两格）。 */
function CardParamsSkeleton() {
  return (
    <div
      className="flex flex-none flex-col gap-2"
      data-testid={CARD_PARAMS_SKELETON_TESTID}
      aria-busy="true"
      role="status"
      aria-label="参数加载中"
    >
      <span className="sr-only">参数加载中…</span>
      {/* 复用 `components/ui/skeleton.tsx`（shadcn 官方件；不新增组件）。 */}
      <Skeleton className="h-3 w-16 rounded-sm motion-reduce:animate-none" />
      <Skeleton className="h-7 w-full rounded-sm motion-reduce:animate-none" />
      <Skeleton className="h-3 w-20 rounded-sm motion-reduce:animate-none" />
      <Skeleton className="h-7 w-28 rounded-sm motion-reduce:animate-none" />
    </div>
  );
}

interface CardParamsControlProps {
  node: CardParamsNode;
  /** P-461-B：当前工作流行（可选）。带 `paramSchema` ⇒ schema 渲染；否则旧表兜底。 */
  workflow?: CardParamWorkflowRow | null;
  /** P-461-B：工作流清单请求在途 ⇒ 骨架屏（不先画旧两格再跳三格）。 */
  workflowLoading?: boolean;
}

/**
 * 参数平铺区。**不是参数卡（或没接写入口）时整件不画**——判据在 `resolveCardParams`。
 */
export function CardParamsControl({
  node,
  workflow,
  workflowLoading = false,
}: CardParamsControlProps) {
  const updateNodeData = useUpdateNodeData();
  const resolved = resolveCardParams(node, workflow);
  const [writeFailed, setWriteFailed] = useState(false);
  // ★ 早先真机验证发现：同一帧里连点两个参数（如先点 9:16 再点 2K），第二次点击的
  // 闭包读到的还是**旧** `node.data.params`（React 尚未重渲），写回会覆盖第一次。
  // 与 `CardImageSpotsControl` 同法：写回基准放 ref，成功写回后立即推进。
  const paramsRef = useRef<unknown>(node.data?.params);
  const lastDocumentParams = useRef<unknown>(node.data?.params);
  if (lastDocumentParams.current !== node.data?.params) {
    lastDocumentParams.current = node.data?.params;
    paramsRef.current = node.data?.params;
  }

  const handleChange = useCallback(
    (param: ResolvedCardParam, value: string): void => {
      if (updateNodeData === null) return;
      const options = writableParamOptions(param);
      if (options !== null && !isSelectableParamOption(options, value)) return;
      const nextParams = mergeCardParam(
        paramsRef.current,
        param.paramKey,
        value,
        param.legacyParamKeys,
      );
      const landed = updateNodeData(node.id, { params: nextParams });
      if (landed) paramsRef.current = nextParams;
      setWriteFailed(!landed);
    },
    [node.id, updateNodeData],
  );

  // P-319：h3「每轮随机」默认开（货单顶层 `randomize_seed: true`）。
  // Why 用 `randomizeOff` 而不是直接存 on：默认值来自表（开），用户只在「关」上做选择；
  // 状态留在组件本地即可（不往 `data` 塞非 manifest 字段）。
  // ★ 初始态看 params：已经钉着具体 seed ⇒ 显示「关」（见 `hasExplicitSeedParam` 的 Why）。
  const roundRandomSeedParam =
    resolved.state === "ready"
      ? resolved.params.find((param) => param.seed === true && param.randomizeSeed === true)
      : undefined;
  const hasRoundRandomSeed = roundRandomSeedParam !== undefined;
  const [randomizeOff, setRandomizeOff] = useState(
    () =>
      roundRandomSeedParam !== undefined &&
      hasExplicitSeedParam(node.data?.params, roundRandomSeedParam),
  );
  const randomizeOn = hasRoundRandomSeed && !randomizeOff;
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const handleToggleRandomize = useCallback(
    (param: ResolvedCardParam): void => {
      const nextOn = !randomizeOn;
      setRandomizeOff(!nextOn);
      if (nextOn) {
        // 随机开 ⇒ 从 data.params 删掉 seed：提交体里不能带一个具体 seed（否则用户看到
        // 「每轮随机」、实际却被旧 seed 钉死，后端也不会再抽）。
        handleChange(param, "");
        return;
      }
      // 关 ⇒ 立刻钉一个具体 seed（当前显示值＝工作流现值）。不写的话 params 里没有
      // seed，后端仍会随机一次——「关」就成了假动作。
      handleChange(param, param.value);
    },
    [handleChange, randomizeOn],
  );

  const handleRandomizeSeed = useCallback(
    (param: ResolvedCardParam): void => {
      // 只写 data.params.seed；本组件没有生成回调（P-319 C4：不触发生成）。
      handleChange(param, randomSeedValue());
    },
    [handleChange],
  );

  // ★ P-461-B：loading 在**所有 hook 之后**判——骨架 ↔ 参数区切换不改变 hook 数量。
  if (workflowLoading && isCardParamsCandidate(node)) return <CardParamsSkeleton />;
  if (resolved.state !== "ready" || updateNodeData === null) return null;

  const mainParams = resolved.params.filter((param) => param.advanced !== true);
  const advancedParams = resolved.params.filter((param) => param.advanced === true);

  return (
    <div
      className="nodrag nopan nowheel flex flex-none flex-col gap-2"
      data-testid={CARD_PARAMS_CHIP_TESTID}
      data-params-summary={resolved.summary}
    >
      {mainParams.map((param) => (
        <ParamRow
          key={param.paramKey}
          param={param}
          allParams={resolved.params}
          randomizeOn={randomizeOn}
          onChange={handleChange}
          onToggleRandomize={handleToggleRandomize}
          onRandomize={handleRandomizeSeed}
        />
      ))}
      {advancedParams.length > 0 ? (
        <div className="flex flex-col gap-2 border-t border-rule pt-2">
          <button
            type="button"
            aria-expanded={advancedOpen}
            data-testid={CARD_PARAMS_ADVANCED_TOGGLE_TESTID}
            className="h-7 w-full cursor-pointer rounded-sm border border-border bg-card px-2 text-left text-[11px] leading-none text-foreground transition-colors duration-150 hover:border-muted-foreground/40 hover:bg-secondary"
            onClick={() => setAdvancedOpen((open) => !open)}
          >
            {ADVANCED_LABEL}
          </button>
          {/* 收起时**卸载**（条件渲染）——jsdom 不读 Tailwind 的 hidden 类；
              测试用「不在 DOM」判「不可见」（P-319 D1/D2）。 */}
          {advancedOpen
            ? advancedParams.map((param) => (
                <ParamRow
                  key={param.paramKey}
                  param={param}
                  allParams={resolved.params}
                  randomizeOn={randomizeOn}
                  onChange={handleChange}
                  onToggleRandomize={handleToggleRandomize}
                  onRandomize={handleRandomizeSeed}
                />
              ))
            : null}
        </div>
      ) : null}
      {writeFailed ? (
        <span className="text-[11px] leading-[1.3] text-destructive" role="alert">
          {CARD_PARAMS_NODE_GONE_TEXT}
        </span>
      ) : null}
    </div>
  );
}
