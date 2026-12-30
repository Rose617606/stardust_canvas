/** 音频卡里的紧凑音色选择器：拉清单、按名称/voice_id 搜索、把选中的 voice_id 交给调用方。
 *
 * 本组件只负责"选"，不写画布：选中回调由宿主决定写回哪里。列表拉取失败不阻断选择——
 * 默认项与当前值仍然可用，错误原始文案内联亮出（不静默）。
 *
 * 当前产品形态下音频卡的唯一音色选择面是 `VoicePanel`；本组件保留完整 API 与自测，
 * 供后续入口复用。
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type RefObject,
} from "react";
import { Check, ChevronDown, Search } from "lucide-react";

import { resolveGatewayBaseUrl } from "../canvas/constants";
import { failureReasonFromError } from "../canvas/errorCopy";
import { cn } from "../lib/utils";
import { createVoiceClient, type VoiceInfo } from "./voiceApi";

/** 选中空串＝不发 `params.voice_id`，由服务端缺省兜底（`Friendly_Person`）。 */
export const VOICE_SELECT_DEFAULT_LABEL = "服务端默认（Friendly_Person）";
const DEFAULT_VOICE_HINT = "不发送 voice_id";
const CURRENT_UNKNOWN_HINT = "当前值（不在列表里）";
const SEARCH_PLACEHOLDER = "搜索名称或 voice_id…";
const SEARCH_ARIA_LABEL = "搜索音色（名称或 voice_id）";
const LOADING_TEXT = "音色加载中…";
const LOAD_FAILED_TITLE = "音色列表拉取失败";
const EMPTY_TEXT = "没有匹配的音色";
const CUSTOM_PREFIX = "使用自定义 voice ID：";
const CUSTOM_HINT = "把输入作为自定义 voice ID（克隆的 hub_… 或设计的 ttv_…）";
const DEFAULT_LABEL = "音色";

/** 触发钮与选项的 testid（P-114 契约；e2e 从这里走）。 */
export const VOICE_SELECT_TESTID = "media-node-voice-select";
export const VOICE_OPTION_TESTID = "media-node-voice-option";
export const VOICE_OPTION_DEFAULT_TESTID = "media-node-voice-option-default";
export const VOICE_OPTION_CURRENT_TESTID = "media-node-voice-option-current";
export const VOICE_OPTION_CUSTOM_TESTID = "media-node-voice-option-custom";
export const VOICE_SEARCH_TESTID = "media-node-voice-search";
export const VOICE_LIST_ERROR_TESTID = "media-node-voice-list-error";
export const VOICE_WRITE_ERROR_TESTID = "media-node-voice-write-error";

type VoiceClient = ReturnType<typeof createVoiceClient>;

type VoiceListState =
  | { kind: "loading" }
  | { kind: "ok"; voices: VoiceInfo[] }
  | { kind: "failed"; message: string };

export interface VoiceSelectProps {
  /** 节点 id（label／控件 id 的命名空间；同一画布上多张音频卡不撞）。 */
  nodeId: string;
  /** 节点上当前的 voiceId；空串＝服务端默认。 */
  value: string;
  /** 选中回调：调用方负责写回节点。 */
  onSelect: (voiceId: string) => void;
  /** 写回失败的原始文案（调用方给；非空时内联亮出，不吞）。 */
  writeError?: string | null;
}

/** 查询串归一：去首尾空白 ＋ 小写。 */
function normalizeVoiceQuery(raw: string): string {
  return raw.trim().toLowerCase();
}

/** 搜索口径：名称或 voice_id **包含**归一后的查询串。 */
function voiceMatchesQuery(voice: VoiceInfo, normalizedQuery: string): boolean {
  const normalizedFields = [voice.name.toLowerCase(), voice.voice_id.toLowerCase()];
  return normalizedFields.some((field) => field.includes(normalizedQuery));
}

/** 精确匹配口径：名称或 voice_id 与归一后的查询串相等。 */
function voiceMatchesExactly(voice: VoiceInfo, normalizedQuery: string): boolean {
  return (
    voice.name.toLowerCase() === normalizedQuery ||
    voice.voice_id.toLowerCase() === normalizedQuery
  );
}

const OPTION_ACTIVATION_KEYS = new Set(["Enter", " "]);

/** 选项的 Enter/Space 键处理。 */
function handleOptionKeyDown(action: () => void) {
  return (event: ReactKeyboardEvent<HTMLLIElement>): void => {
    if (!OPTION_ACTIVATION_KEYS.has(event.key)) return;
    preventDefaultAction(event);
    action();
  };
}

function haltPropagation(keyboardEvent: { stopPropagation(): void }): void {
  keyboardEvent.stopPropagation();
}

function preventDefaultAction(keyboardEvent: { preventDefault(): void }): void {
  keyboardEvent.preventDefault();
}

const OUTSIDE_POINTER_EVENT = "mousedown";

function subscribeOutsidePointer(
  listener: (event: MouseEvent) => void,
): () => void {
  document.addEventListener(OUTSIDE_POINTER_EVENT, listener);
  return () => document.removeEventListener(OUTSIDE_POINTER_EVENT, listener);
}

function focusTriggerButton(
  buttonRef: RefObject<HTMLButtonElement | null>,
): void {
  buttonRef.current?.focus();
}

/** 构造音色客户端；基址缺失时降级成"清单不可用"，不让整张卡崩掉。 */
function createVoiceClientOrNull(): VoiceClient | null {
  try {
    return createVoiceClient({ baseUrl: resolveGatewayBaseUrl() });
  } catch {
    return null;
  }
}

/** 拉一次音色清单；组件卸载或客户端更换后忽略晚到结果。 */
function useVoiceCatalog(client: VoiceClient | null): VoiceListState {
  const [listState, setListState] = useState<VoiceListState>({ kind: "loading" });

  useEffect(() => {
    if (client === null) {
      setListState({ kind: "failed", message: "语音客户端没有可用的网关基址。" });
      return;
    }
    const activeClient = client;
    let stillCurrent = true;

    async function loadCatalog(): Promise<void> {
      try {
        const voices = await activeClient.listVoices();
        if (stillCurrent) setListState({ kind: "ok", voices });
      } catch (error) {
        // 失败不许静默：面板里亮原始文案，默认行与当前值仍可操作。
        if (stillCurrent) {
          setListState({ kind: "failed", message: failureReasonFromError(error) });
        }
      }
    }

    void loadCatalog();
    return () => {
      stillCurrent = false;
    };
  }, [client]);

  return listState;
}

function focusInputWhenOpen(
  opened: boolean,
  inputRef: RefObject<HTMLInputElement | null>,
): void {
  if (!opened) return;
  const focusTarget = inputRef.current;
  focusTarget?.focus();
}

/** 打开时把焦点送进搜索框。 */
function useFocusSearchOnOpen(
  open: boolean,
  searchRef: RefObject<HTMLInputElement | null>,
): void {
  useEffect(() => {
    focusInputWhenOpen(open, searchRef);
  }, [open, searchRef]);
}

/** 打开时点面板外关闭（卡内绝对定位，用文档级监听补这一跳）。 */
function useDismissOnOutsidePointer(
  open: boolean,
  rootRef: RefObject<HTMLDivElement | null>,
  dismissPicker: (open: boolean) => void,
): void {
  useEffect(() => {
    if (open === false) return;
    const listener = (event: MouseEvent): void => {
      const container = rootRef.current;
      if (container === null) return;
      if (!container.contains(event.target as Node)) dismissPicker(false);
    };
    return subscribeOutsidePointer(listener);
  }, [open, rootRef, dismissPicker]);
}

/** 一行选项的皮：选中走 `--secondary` 底 + ✓。 */
const OPTION_CLASS =
  "flex w-full cursor-pointer items-center gap-1.5 rounded-sm px-1.5 py-1 text-[11px] leading-[1.4] outline-none transition-colors hover:bg-secondary focus-visible:bg-secondary focus-visible:ring-1 focus-visible:ring-ring/50";
const OPTION_SELECTED_CLASS = "bg-secondary text-foreground";

export function VoiceSelect({ nodeId, value, onSelect, writeError = null }: VoiceSelectProps) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const client = useMemo(createVoiceClientOrNull, []);
  const listState = useVoiceCatalog(client);

  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerButtonRef = useRef<HTMLButtonElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);

  const labelId = `${nodeId}-voice-label`;
  const valueId = `${nodeId}-voice-current`;
  const listId = `${nodeId}-voice-list`;
  const triggerId = `${nodeId}-voice-trigger`;

  useFocusSearchOnOpen(open, searchRef);
  useDismissOnOutsidePointer(open, rootRef, setOpen);

  const voices = listState.kind === "ok" ? listState.voices : [];
  const trimmedQuery = query.trim();
  const normalizedQuery = normalizeVoiceQuery(query);

  const filteredVoices = useMemo(() => {
    if (normalizedQuery === "") return voices;
    return voices.filter((voice) => voiceMatchesQuery(voice, normalizedQuery));
  }, [voices, normalizedQuery]);

  const orderedVoices = useMemo(() => {
    // 选中项在列表里 ⇒ 提到最前，其余保持原序。
    if (value === "") return filteredVoices;
    const selectedIndex = filteredVoices.findIndex((voice) => voice.voice_id === value);
    if (selectedIndex <= 0) return filteredVoices;
    const selected = filteredVoices[selectedIndex];
    return [
      selected,
      ...filteredVoices.filter((_voice, index) => index !== selectedIndex),
    ];
  }, [filteredVoices, value]);

  const queryMatchesCatalog = useMemo(() => {
    if (trimmedQuery === "") return true;
    return voices.some((voice) => voiceMatchesExactly(voice, normalizedQuery));
  }, [voices, trimmedQuery, normalizedQuery]);
  const showCustomRow = trimmedQuery !== "" && !queryMatchesCatalog;

  const selectedVoice = voices.find((voice) => voice.voice_id === value);
  const currentLabel =
    value === "" ? VOICE_SELECT_DEFAULT_LABEL : (selectedVoice?.name ?? value);
  const showCurrentUnknown = value !== "" && selectedVoice === undefined;

  const closePicker = useCallback((): void => {
    setOpen(() => false);
  }, []);

  const focusTrigger = useCallback((): void => {
    focusTriggerButton(triggerButtonRef);
  }, []);

  const choose = useCallback(
    (voiceId: string): void => {
      onSelect(voiceId);
      closePicker();
      setQuery("");
      focusTrigger();
    },
    [onSelect, closePicker, focusTrigger],
  );

  const handleRootKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLDivElement>): void => {
      if (event.key !== "Escape" || !open) return;
      haltPropagation(event);
      closePicker();
      focusTrigger();
    },
    [open, closePicker, focusTrigger],
  );

  return (
    <div
      ref={rootRef}
      className="relative flex min-w-0 items-center gap-1.5"
      onKeyDown={handleRootKeyDown}
    >
      <span id={labelId} className="flex-none text-[11px] font-semibold text-muted-foreground">
        {DEFAULT_LABEL}
      </span>
      <button
        ref={triggerButtonRef}
        id={triggerId}
        type="button"
        data-testid={VOICE_SELECT_TESTID}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-labelledby={`${labelId} ${valueId}`}
        className={cn(
          "flex h-7 max-w-[168px] min-w-0 cursor-pointer items-center gap-1 rounded-sm border border-input bg-background px-1.5 text-[11px] text-foreground transition-colors outline-none hover:bg-secondary focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50",
          open && "border-ring",
        )}
        onClick={() => setOpen((previous) => !previous)}
      >
        <span id={valueId} className="min-w-0 truncate" data-testid="media-node-voice-current">
          {currentLabel}
        </span>
        <ChevronDown
          size={11}
          strokeWidth={1.75}
          aria-hidden="true"
          className={cn(
            "flex-none text-muted-foreground transition-transform duration-150 motion-reduce:transition-none",
            open && "rotate-180",
          )}
        />
      </button>
      {writeError !== null && writeError !== "" ? (
        <span
          role="alert"
          data-testid={VOICE_WRITE_ERROR_TESTID}
          className="min-w-0 break-all text-[11px] text-destructive"
        >
          {writeError}
        </span>
      ) : null}
      {open ? (
        <div
          className="absolute top-full left-0 z-50 mt-1 flex w-[264px] flex-col rounded-lg border border-border bg-popover p-1.5 text-popover-foreground shadow-md"
          data-testid="media-node-voice-popover"
          role="group"
          aria-label="选择音色"
        >
          <div className="relative">
            <Search
              size={12}
              strokeWidth={1.75}
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2 -translate-y-1/2 text-muted-foreground"
            />
            <input
              ref={searchRef}
              type="text"
              data-testid={VOICE_SEARCH_TESTID}
              aria-label={SEARCH_ARIA_LABEL}
              placeholder={SEARCH_PLACEHOLDER}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              className="h-7 w-full rounded-sm border border-input bg-background pr-2 pl-7 text-[11px] text-foreground outline-none focus:border-ring"
            />
          </div>
          {listState.kind === "loading" ? (
            <span
              role="status"
              data-testid="media-node-voice-list-status"
              className="px-1 py-2 text-[11px] text-muted-foreground"
            >
              {LOADING_TEXT}
            </span>
          ) : null}
          {listState.kind === "failed" ? (
            <div
              role="alert"
              data-testid={VOICE_LIST_ERROR_TESTID}
              className="mt-1 flex flex-col gap-0.5 rounded-sm bg-destructive/5 px-1.5 py-1 text-[11px]"
            >
              <span className="font-medium text-destructive">{LOAD_FAILED_TITLE}</span>
              <span className="break-all text-muted-foreground">{listState.message}</span>
            </div>
          ) : null}
          <ul
            id={listId}
            role="listbox"
            aria-label={DEFAULT_LABEL}
            aria-labelledby={`${labelId} ${valueId}`}
            className="mt-1 flex max-h-52 flex-col gap-0.5 overflow-y-auto"
          >
            <li
              role="option"
              aria-selected={value === ""}
              tabIndex={0}
              data-testid={VOICE_OPTION_DEFAULT_TESTID}
              className={cn(OPTION_CLASS, value === "" && OPTION_SELECTED_CLASS)}
              onClick={() => choose("")}
              onKeyDown={handleOptionKeyDown(() => choose(""))}
            >
              <span className="min-w-0 flex-1 truncate" title={VOICE_SELECT_DEFAULT_LABEL}>
                {VOICE_SELECT_DEFAULT_LABEL}
              </span>
              <span className="flex-none text-[10px] text-muted-foreground" title={DEFAULT_VOICE_HINT}>
                {DEFAULT_VOICE_HINT}
              </span>
              {value === "" ? <Check size={11} className="flex-none" aria-hidden="true" /> : null}
            </li>
            {showCurrentUnknown ? (
              <li
                role="option"
                aria-selected
                tabIndex={0}
                data-testid={VOICE_OPTION_CURRENT_TESTID}
                data-voice-id={value}
                className={cn(OPTION_CLASS, OPTION_SELECTED_CLASS)}
                onClick={() => choose(value)}
                onKeyDown={handleOptionKeyDown(() => choose(value))}
              >
                <span className="min-w-0 flex-1 truncate font-mono">{value}</span>
                <span className="flex-none text-[10px] text-muted-foreground">
                  {CURRENT_UNKNOWN_HINT}
                </span>
                <Check size={11} className="flex-none" aria-hidden="true" />
              </li>
            ) : null}
            {orderedVoices.map((voice) => {
              const selected = voice.voice_id === value;
              return (
                <li
                  key={voice.voice_id}
                  role="option"
                  aria-selected={selected}
                  tabIndex={0}
                  data-testid={VOICE_OPTION_TESTID}
                  data-voice-id={voice.voice_id}
                  className={cn(OPTION_CLASS, selected && OPTION_SELECTED_CLASS)}
                  onClick={() => choose(voice.voice_id)}
                  onKeyDown={handleOptionKeyDown(() => choose(voice.voice_id))}
                >
                  <span className="min-w-0 flex-1 truncate">{voice.name}</span>
                  <span
                    className="max-w-[45%] flex-none truncate font-mono text-[10px] text-muted-foreground"
                    title={voice.voice_id}
                  >
                    {voice.voice_id}
                  </span>
                  {selected ? <Check size={11} className="flex-none" aria-hidden="true" /> : null}
                </li>
              );
            })}
            {showCustomRow ? (
              <li
                role="option"
                aria-selected={false}
                tabIndex={0}
                data-testid={VOICE_OPTION_CUSTOM_TESTID}
                data-voice-id={trimmedQuery}
                title={CUSTOM_HINT}
                className={cn(
                  OPTION_CLASS,
                  "text-muted-foreground",
                  orderedVoices.length > 0 && "mt-0.5 border-t border-border pt-1.5",
                )}
                onClick={() => choose(trimmedQuery)}
                onKeyDown={handleOptionKeyDown(() => choose(trimmedQuery))}
              >
                <span className="flex-none text-[9px]" aria-hidden="true">
                  ↵
                </span>
                <span className="min-w-0 flex-1 truncate">
                  {CUSTOM_PREFIX}
                  <span className="font-mono text-foreground">{trimmedQuery}</span>
                </span>
              </li>
            ) : null}
          </ul>
          {listState.kind === "ok" &&
          orderedVoices.length === 0 &&
          !showCustomRow &&
          !showCurrentUnknown ? (
            <span
              role="status"
              data-testid="media-node-voice-empty"
              className="py-3 text-center text-[11px] text-muted-foreground italic"
            >
              {EMPTY_TEXT}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
