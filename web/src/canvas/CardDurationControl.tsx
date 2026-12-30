/** 生成任务卡上的「时长」控件：一条滑杆 ＋ 一个数字框，共用一个提交口径。
 *
 * 交互原则：
 * - **拖拽中只预览、松手才提交**：滑杆的受控值跟着预览走；提交只在
 *   `onValueCommit`（松手/键盘落档）发生，避免拖一次写十几遍。
 * - **数字框里的字是草稿**：合法档位当场提交；失焦或回车时把草稿吸附到最近档；
 *   Escape 丢弃草稿。
 * - **写失败要出声**：写入口返回 `false`（画布上已无该节点）时显示红字提示，
 *   不把"没存上"伪装成"存上了"。
 *
 * 值形态：卡上 `data.params` 的键是 manifest 参数名（`duration`），值必须是
 * **字符串**——执行口只收字符串，数字会被静默丢弃。旧键（`<节点id>.<输入名>`）
 * 只读回落、写时清零，避免同一落点两个键互相覆盖。
 */

import { useCallback, useReducer, useRef, type ChangeEvent, type KeyboardEvent } from "react";
import { Slider } from "../components/ui/slider";
import {
  nearestDurationOption,
  resolveCardDuration,
  withDurationParam,
  type CardDurationNode,
} from "./cardDuration";
import { useUpdateNodeData } from "./nodeDataWrite";

const DURATION_LABEL = "时长";

const CONTROL_UI_ID = "canvas.params.duration-control";
const MIN_UI_ID = "canvas.params.duration-min";
const MAX_UI_ID = "canvas.params.duration-max";
const SLIDER_UI_ID = "canvas.params.duration-slider";
const INPUT_UI_ID = "canvas.params.duration-input";

const DURATION_NODE_GONE_TEXT = "没记上：画布上已经没有这个节点了。";

/** 稳定空表：非就绪态也保持引用不变，避免依赖数组每拍换新。 */
const NO_OPTIONS: readonly string[] = [];
const NO_LEGACY_PARAM_KEYS: readonly string[] = [];

interface CardDurationControlProps {
  /** 卡片交给这一层的三格：id / type / data。 */
  node: CardDurationNode;
}

/** 一个"就绪的时长卡"在渲染时需要的那几格。 */
interface DurationView {
  paramKey: string;
  legacyParamKeys: readonly string[];
  options: readonly string[];
  seconds: string;
  min: number;
  max: number;
  current: number;
}

/**
 * 把卡片归一成渲染模型；不是时长卡（或表里没有该工作流）时回 `null`。
 * 判据只来自 `resolveCardDuration`，本文件不另立一份——两处各写一份会出现
 * "画得出来却存不上"的组合。
 */
function describeDuration(node: CardDurationNode): DurationView | null {
  const duration = resolveCardDuration(node);
  if (duration.state !== "ready") return null;
  const firstOption = duration.options[0];
  const lastOption = duration.options[duration.options.length - 1];
  return {
    paramKey: duration.paramKey,
    legacyParamKeys: duration.legacyParamKeys,
    options: duration.options,
    seconds: duration.seconds,
    min: Number(firstOption),
    max: Number(lastOption),
    current: Number(duration.seconds),
  };
}

/** 控件内部的交互态（与"卡上已存的值"分开）。 */
interface DurationInteraction {
  draft: string | null;
  preview: number | null;
  dragging: boolean;
  writeFailed: boolean;
}

const INITIAL_INTERACTION: DurationInteraction = {
  draft: null,
  preview: null,
  dragging: false,
  writeFailed: false,
};

type InteractionAction =
  | { kind: "draft"; value: string | null }
  | { kind: "preview"; value: number | null }
  | { kind: "dragging"; value: boolean }
  | { kind: "write-result"; landed: boolean }
  | { kind: "settle" }
  | { kind: "cancel-preview" };

function reduceInteraction(
  state: DurationInteraction,
  action: InteractionAction,
): DurationInteraction {
  switch (action.kind) {
    case "draft":
      return { ...state, draft: action.value };
    case "preview":
      return { ...state, preview: action.value };
    case "dragging":
      return { ...state, dragging: action.value };
    case "write-result":
      return { ...state, writeFailed: !action.landed };
    case "settle":
      return { ...state, draft: null, preview: null, dragging: false };
    case "cancel-preview":
      return { ...state, preview: null, dragging: false };
    default:
      return state;
  }
}

/**
 * 交互态的读写口。草稿同时留 state 与 ref 两份：state 决定屏幕显示，
 * ref 供"提交那一刻"读取——`change` 与紧随其后的 `focusout` 之间不保证
 * 有一次重渲染落地，读闭包里的 state 会拿旧值去提交。
 */
function useDurationInteraction() {
  const [state, dispatch] = useReducer(reduceInteraction, INITIAL_INTERACTION);
  const draftRef = useRef<string | null>(null);

  const writeDraft = useCallback((value: string | null): void => {
    draftRef.current = value;
    dispatch({ kind: "draft", value });
  }, []);

  const readDraft = useCallback((): string | null => draftRef.current, []);

  const setPreview = useCallback((value: number | null): void => {
    dispatch({ kind: "preview", value });
  }, []);

  const setDragging = useCallback((value: boolean): void => {
    dispatch({ kind: "dragging", value });
  }, []);

  const settle = useCallback((): void => {
    writeDraft(null);
    dispatch({ kind: "settle" });
  }, [writeDraft]);

  const cancelPreview = useCallback((): void => {
    dispatch({ kind: "cancel-preview" });
  }, []);

  const reportWrite = useCallback((landed: boolean): void => {
    dispatch({ kind: "write-result", landed });
  }, []);

  return {
    draft: state.draft,
    preview: state.preview,
    dragging: state.dragging,
    writeFailed: state.writeFailed,
    writeDraft,
    readDraft,
    setPreview,
    setDragging,
    settle,
    cancelPreview,
    reportWrite,
  };
}

/** 滑杆两端各一颗灰色档位标（`4s` / `15s`）。 */
interface RangeEndpointProps {
  uiId: string;
  seconds: number;
}

function RangeEndpoint({ uiId, seconds }: RangeEndpointProps) {
  return (
    <span
      aria-hidden="true"
      data-action-ui-id={uiId}
      className="shrink-0 text-[11px] leading-none tabular-nums text-muted-foreground"
    >
      {`${seconds}s`}
    </span>
  );
}

/** 数字框：草稿显示、合法档即时提交、失焦/回车收尾、Escape 丢弃。 */
interface DurationNumberFieldProps {
  min: number;
  max: number;
  value: string;
  onValueChange: (next: string) => void;
  onCommit: () => void;
  onDiscard: () => void;
}

type InputKeyAction = (event: KeyboardEvent<HTMLInputElement>) => void;

/** 按键先截住，再交给动作表；不让画布抢方向键/空格等。 */
const suppressBubbling = (event: KeyboardEvent<HTMLInputElement>): void => event.stopPropagation();

/** 指针按下同样不让画布接管。 */
const suppressPointerBubbling = (event: { stopPropagation(): void }): void => event.stopPropagation();

const preventDefaultAndRun = (
  event: KeyboardEvent<HTMLInputElement>,
  run: () => void,
): void => {
  event.preventDefault.call(event);
  run();
};

function DurationNumberField({
  min,
  max,
  value,
  onValueChange,
  onCommit,
  onDiscard,
}: DurationNumberFieldProps) {
  const handleChange = (event: ChangeEvent<HTMLInputElement>): void =>
    onValueChange(event.target.value);

  const keyActions: Record<string, InputKeyAction | undefined> = {
    Enter: (event) => {
      event.currentTarget.blur();
    },
    Escape: (event) => {
      preventDefaultAndRun(event, onDiscard);
    },
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>): void => {
    // 卡上的输入别让画布抢键（方向键、空格等）。
    suppressBubbling(event);
    const action = keyActions[event.key];
    if (action === undefined) return;
    action(event);
  };

  return (
    <div className="relative w-16 shrink-0">
      <input
        type="number"
        data-action-ui-id={INPUT_UI_ID}
        aria-label={DURATION_LABEL}
        value={value}
        min={min}
        max={max}
        step={1}
        onBlur={onCommit}
        onKeyDown={handleKeyDown}
        onChange={handleChange}
        onPointerDown={suppressPointerBubbling}
        // `box-border` 是宽度契约的一部分：本仓没有全局 border-box 重置，
        // 输入框按 content-box 计算时 `w-full` 会连内边距一起溢出父格。
        className="box-border h-7 w-full rounded-sm border border-input bg-background pr-5 pl-2 text-center text-[12px] tabular-nums text-foreground outline-none [appearance:textfield] focus:border-ring [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
      />
      <span
        aria-hidden="true"
        className="pointer-events-none absolute inset-y-0 right-2 flex items-center text-[11px] text-muted-foreground"
      >
        s
      </span>
    </div>
  );
}

/** 取单值滑杆的第一个值（Radix 的 `onValueChange` 回数组）。 */
function toSingleNumber(value: number | readonly number[]): number {
  return typeof value === "number" ? value : (value[0] ?? Number.NaN);
}

/**
 * 时长控件。不是时长卡（或没接写入口）时整件不画——写不进去的控件画出来是骗人。
 */
export function CardDurationControl({ node }: CardDurationControlProps) {
  const updateNodeData = useUpdateNodeData();
  const view = describeDuration(node);
  const {
    draft,
    preview,
    dragging,
    writeFailed,
    writeDraft,
    readDraft,
    setPreview,
    setDragging,
    settle,
    cancelPreview,
    reportWrite,
  } = useDurationInteraction();

  const paramKey = view?.paramKey ?? "";
  const legacyParamKeys = view?.legacyParamKeys ?? NO_LEGACY_PARAM_KEYS;
  const options = view?.options ?? NO_OPTIONS;

  /** 合并写回：`withDurationParam` 负责"不动别的参数 / 值转字符串 / 旧键清零"。 */
  const commit = useCallback(
    (seconds: string): void => {
      if (updateNodeData === null) return;
      const landed = updateNodeData(node.id, {
        params: withDurationParam(node.data?.params, paramKey, seconds, legacyParamKeys),
      });
      reportWrite(landed);
    },
    [legacyParamKeys, node.data, node.id, paramKey, reportWrite, updateNodeData],
  );

  /** 秒数吸附到最近一档再提交；非有限数/空表则这一下作废。 */
  const commitSeconds = useCallback(
    (value: number): void => {
      const nearest = nearestDurationOption(value, options);
      if (nearest !== null) commit(nearest);
    },
    [commit, options],
  );

  const commitDraft = useCallback((): void => {
    const raw = readDraft();
    const shouldCommit = raw !== null && raw.trim() !== "";
    if (shouldCommit) commitSeconds(Number(raw));
    writeDraft(null);
  }, [commitSeconds, readDraft, writeDraft]);

  const commitSlide = useCallback(
    (next: number | readonly number[]): void => {
      settle();
      commitSeconds(toSingleNumber(next));
    },
    [commitSeconds, settle],
  );

  const previewSlide = useCallback(
    (next: number | readonly number[]): void => {
      writeDraft(null);
      setPreview(toSingleNumber(next));
    },
    [setPreview, writeDraft],
  );

  const handleInputChange = useCallback(
    (next: string): void => {
      writeDraft(next);
      const isKnownOption = options.includes(next);
      if (!isKnownOption) return;
      // 合法档位当场提交（等价于"改完即生效"）。
      commit(next);
    },
    [commit, options, writeDraft],
  );

  const discardDraft = useCallback((): void => {
    writeDraft(null);
  }, [writeDraft]);

  if (view === null || updateNodeData === null) return null;

  // 拖动中数字框跟着预览走；预览值吸附到最近档后显示。
  const displayValue =
    preview === null ? view.seconds : (nearestDurationOption(preview, view.options) ?? view.seconds);
  const inputValue = draft ?? displayValue;

  return (
    // 三个类名 `nodrag nopan nowheel`：不让 React Flow 把控件手势当成画布拖拽/平移。
    // 顶部装饰线长在本组件自己身上：非时长卡时整件不画，宿主机不必包一层，
    // 也就不会在别的卡上留下一条空分隔线。
    <div
      className="nodrag nopan nowheel mt-0.5 flex flex-none flex-col gap-1 border-t border-rule pt-[7px]"
      data-action-ui-id={CONTROL_UI_ID}
    >
      <span className="text-[11px] font-semibold text-muted-foreground">{DURATION_LABEL}</span>
      <div className="flex h-8 items-center gap-2">
        <RangeEndpoint uiId={MIN_UI_ID} seconds={view.min} />
        <Slider
          className="box-border min-w-0 flex-1 px-1.5"
          // 受控值必须跟着预览走：Radix 判定"这次拖拽改没改"用的是 `value` prop；
          // 不接预览会让每次松手都被判成"没改"，`onValueCommit` 一次都不响。
          value={[preview ?? view.current]}
          min={view.min}
          max={view.max}
          // 拖拽时用细步长（顺滑），松手后落回整档。
          step={dragging ? 0.01 : 1}
          disabled={view.options.length < 2}
          onValueChange={previewSlide}
          onValueCommit={commitSlide}
          onPointerDownCapture={() => setDragging(true)}
          onPointerCancel={cancelPreview}
          onPointerDown={(event) => event.stopPropagation()}
          thumbProps={{
            "aria-label": DURATION_LABEL,
            "data-action-ui-id": SLIDER_UI_ID,
          }}
        />
        <RangeEndpoint uiId={MAX_UI_ID} seconds={view.max} />
        <DurationNumberField
          min={view.min}
          max={view.max}
          value={inputValue}
          onValueChange={handleInputChange}
          onCommit={commitDraft}
          onDiscard={discardDraft}
        />
      </div>
      {writeFailed ? (
        // 失败不许静默：红字 ＋ `role=alert`，屏幕阅读器也能收到。
        <span className="text-[11px] leading-[1.3] text-destructive" role="alert">
          {DURATION_NODE_GONE_TEXT}
        </span>
      ) : null}
    </div>
  );
}
