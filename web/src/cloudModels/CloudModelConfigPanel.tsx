/** 云端模型配置面板（P-412 lane 2）—— 模型台第三页签。
 *
 * ## 两个表单区
 *
 * 1. **助手语言模型**：provider id／显示名／协议／Base URL／模型 ID 列表／默认模型／
 *    API Key。保存成功 ⇒ 清掉 `CHAT_MODEL_STORAGE_KEYS.language` 的旧选择，避免旧假
 *    provider id 继续进 `message.model`。
 * 2. **MiniMax 平台**：API Key／可选 Base URL／ASR／TTS／媒体编辑三条云轨
 *    （取值域＝主进程侧的 `MINIMAX_TRACK_VALUES`，缺省 local）。
 *
 * 云端图片／视频模型当前没有生成引擎 ⇒ **不收集它们的 key**（页脚只读说明）。
 *
 * ## key 的处理（两条硬规则）
 *
 * - **key 不回填**：主进程侧的 `status()` 只回**非密钥元数据**（配置态据此预填
 *   provider／baseUrl／轨名），但 `apiKey` 永不出主进程，`save()` 又要求非空
 *   `apiKey`，且**没有 getKey/读回口** ⇒ “保持原 key”开关无法实现。本面板选
 *   “保存必须重新输入 key”这一支：已保存时 placeholder 只说明状态，不冒充“留空可保持”。
 * - **不落 Web 存储**：key 只在本次输入的 React state + 密码框里；保存/清除成功后
 *   立即清空；不进 localStorage/sessionStorage、不进 console、不进错误文案。
 *
 * ## 状态与布局
 *
 * - 无桌面桥（浏览器 dev）⇒ 整页只读「仅桌面端可用」，不渲染保存钮；
 * - 状态读取失败 ⇒ `FailureState` 人话＋重试；
 * - 根是 `flex min-h-0 flex-1 flex-col overflow-y-auto`：复用模型台既有的高度链，
 *   矮窗下滚的必须是本面板这一层（真机判据见 ModelsPage 头注）。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Eye, EyeOff } from "lucide-react";

import { CHAT_MODEL_STORAGE_KEYS } from "../chat/chatModelPreference";
import { FailureState } from "../components/state-panel";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "../components/ui/field";
import { Input } from "../components/ui/input";
import { NativeSelect } from "../components/ui/native-select";
import { Textarea } from "../components/ui/textarea";
import {
  API_KEY_CONFIGURED_PLACEHOLDER,
  API_KEY_DESCRIPTION,
  API_KEY_HIDE_LABEL,
  API_KEY_LABEL,
  API_KEY_PLACEHOLDER,
  API_KEY_SHOW_LABEL,
  ASSISTANT_BASE_URL_LABEL,
  ASSISTANT_BASE_URL_PLACEHOLDER,
  ASSISTANT_BASE_URL_REQUIRED,
  ASSISTANT_DEFAULT_MODEL_LABEL,
  ASSISTANT_DEFAULT_MODEL_PLACEHOLDER,
  ASSISTANT_DEFAULT_MODEL_REQUIRED,
  ASSISTANT_MODELS_DESCRIPTION,
  ASSISTANT_MODELS_LABEL,
  ASSISTANT_MODELS_PLACEHOLDER,
  ASSISTANT_MODELS_REQUIRED,
  ASSISTANT_NAME_LABEL,
  ASSISTANT_NAME_PLACEHOLDER,
  ASSISTANT_NAME_REQUIRED,
  ASSISTANT_PROTOCOL_LABEL,
  ASSISTANT_PROTOCOL_OPTIONS,
  ASSISTANT_PROVIDER_ID_DESCRIPTION,
  ASSISTANT_PROVIDER_ID_INVALID,
  ASSISTANT_PROVIDER_ID_LABEL,
  ASSISTANT_PROVIDER_ID_PLACEHOLDER,
  ASSISTANT_PROVIDER_ID_REQUIRED,
  ASSISTANT_SECTION_INTRO,
  ASSISTANT_SECTION_TITLE,
  CLOUD_MODELS_CLEAR_LABEL,
  CLOUD_MODELS_CLEAR_NOTICE,
  CLOUD_MODELS_CONFIGURED_REENTRY_HINT,
  CLOUD_MODELS_DESKTOP_ONLY_HINT,
  CLOUD_MODELS_DESKTOP_ONLY_PREVIEW,
  CLOUD_MODELS_DESKTOP_ONLY_TITLE,
  CLOUD_MODELS_IMAGE_VIDEO_NOTE,
  CLOUD_MODELS_KEY_REENTRY_REQUIRED,
  CLOUD_MODELS_KEY_REQUIRED,
  CLOUD_MODELS_LANGUAGE_RESET_NOTICE,
  CLOUD_MODELS_MEMORY_ONLY_NOTICE,
  CLOUD_MODELS_PANEL_INTRO,
  CLOUD_MODELS_PANEL_TITLE,
  CLOUD_MODELS_SAVE_BUSY_LABEL,
  CLOUD_MODELS_SAVE_LABEL,
  CLOUD_MODELS_SAVE_NOTICE,
  CLOUD_MODELS_STATUS_CONFIGURED,
  CLOUD_MODELS_STATUS_LOAD_FAILED,
  CLOUD_MODELS_STATUS_LOADING,
  CLOUD_MODELS_STATUS_RETRY,
  CLOUD_MODELS_STATUS_UNCONFIGURED,
  DEFAULT_ASSISTANT_PROTOCOL,
  DEFAULT_MINIMAX_ASR_TRACK,
  DEFAULT_MINIMAX_MEDIA_EDIT_TRACK,
  DEFAULT_MINIMAX_TTS_TRACK,
  MINIMAX_ASR_TRACK_LABEL,
  MINIMAX_ASR_TRACK_OPTIONS,
  MINIMAX_BASE_URL_DESCRIPTION,
  MINIMAX_BASE_URL_LABEL,
  MINIMAX_BASE_URL_PLACEHOLDER,
  MINIMAX_MEDIA_EDIT_TRACK_LABEL,
  MINIMAX_MEDIA_EDIT_TRACK_OPTIONS,
  MINIMAX_SECTION_INTRO,
  MINIMAX_SECTION_TITLE,
  MINIMAX_TTS_TRACK_LABEL,
  MINIMAX_TTS_TRACK_OPTIONS,
  PROVIDER_ID_PATTERN,
  isAssistantProtocol,
  isMinimaxTrackValue,
  parseModelIds,
  type AssistantProtocol,
  type MinimaxTrackValue,
} from "./cloudModelConstants";
import {
  clearCredential,
  readCredentialStatus,
  saveCredential,
  type CredentialBridgeStatus,
  type CredentialSavePayload,
  type CredentialTarget,
} from "./credentialBridge";

type StatusState =
  | { readonly status: "loading" }
  | { readonly status: "ready"; readonly configured: CredentialBridgeStatus }
  | { readonly status: "unavailable" }
  | { readonly status: "error"; readonly message: string };

interface Note {
  readonly tone: "success" | "error";
  readonly text: string;
}

interface AssistantDraft {
  readonly id: string;
  readonly name: string;
  readonly protocol: AssistantProtocol;
  readonly baseUrl: string;
  readonly models: string;
  readonly defaultModel: string;
  readonly apiKey: string;
}

interface MinimaxDraft {
  readonly apiKey: string;
  readonly baseUrl: string;
  readonly asrProvider: MinimaxTrackValue;
  readonly ttsProvider: MinimaxTrackValue;
  readonly mediaEditProvider: MinimaxTrackValue;
}

const EMPTY_ASSISTANT_DRAFT: AssistantDraft = {
  id: "",
  name: "",
  protocol: DEFAULT_ASSISTANT_PROTOCOL,
  baseUrl: "",
  models: "",
  defaultModel: "",
  apiKey: "",
};

const EMPTY_MINIMAX_DRAFT: MinimaxDraft = {
  apiKey: "",
  baseUrl: "",
  asrProvider: DEFAULT_MINIMAX_ASR_TRACK,
  ttsProvider: DEFAULT_MINIMAX_TTS_TRACK,
  mediaEditProvider: DEFAULT_MINIMAX_MEDIA_EDIT_TRACK,
};

/** 元数据轨名 → 合法值；不认识/缺失回缺省（主进程侧的轨名域）。 */
function trackOrDefault(
  value: MinimaxTrackValue | null,
  options: readonly { readonly value: MinimaxTrackValue }[],
  fallback: MinimaxTrackValue,
): MinimaxTrackValue {
  return value !== null && isMinimaxTrackValue(options, value) ? value : fallback;
}

/**
 * status 元数据 → 助手草稿。旧桥/字段缺失回空白与缺省协议。
 * ★ apiKey 不在这里写：草稿 key 永远来自用户本次输入（`EMPTY_ASSISTANT_DRAFT`
 *   的 apiKey 是空串）；这条由“初始为空”用例的变异守卫钉住。
 */
function assistantDraftFromStatus(status: CredentialBridgeStatus): AssistantDraft {
  const protocol = status.assistant.protocol;
  return {
    ...EMPTY_ASSISTANT_DRAFT,
    id: status.assistant.id ?? "",
    name: status.assistant.name ?? "",
    protocol:
      protocol !== null && isAssistantProtocol(protocol)
        ? protocol
        : DEFAULT_ASSISTANT_PROTOCOL,
    baseUrl: status.assistant.baseUrl ?? "",
    models: status.assistant.models === null ? "" : status.assistant.models.join(", "),
    defaultModel: status.assistant.defaultModel ?? "",
  };
}

/** status 元数据 → MiniMax 草稿；缺字段用空串／local 缺省（与未配置态同形）。 */
function minimaxDraftFromStatus(status: CredentialBridgeStatus): MinimaxDraft {
  return {
    ...EMPTY_MINIMAX_DRAFT,
    baseUrl: status.minimax.baseUrl ?? "",
    asrProvider: trackOrDefault(
      status.minimax.asrProvider,
      MINIMAX_ASR_TRACK_OPTIONS,
      DEFAULT_MINIMAX_ASR_TRACK,
    ),
    ttsProvider: trackOrDefault(
      status.minimax.ttsProvider,
      MINIMAX_TTS_TRACK_OPTIONS,
      DEFAULT_MINIMAX_TTS_TRACK,
    ),
    mediaEditProvider: trackOrDefault(
      status.minimax.mediaEditProvider,
      MINIMAX_MEDIA_EDIT_TRACK_OPTIONS,
      DEFAULT_MINIMAX_MEDIA_EDIT_TRACK,
    ),
  };
}

const ASSISTANT_PROVIDER_ID_INPUT_ID = "assistant-provider-id";
const ASSISTANT_NAME_INPUT_ID = "assistant-provider-name";
const ASSISTANT_PROTOCOL_INPUT_ID = "assistant-protocol";
const ASSISTANT_BASE_URL_INPUT_ID = "assistant-base-url";
const ASSISTANT_MODELS_INPUT_ID = "assistant-models";
const ASSISTANT_DEFAULT_MODEL_INPUT_ID = "assistant-default-model";
const ASSISTANT_KEY_INPUT_ID = "assistant-api-key";
const MINIMAX_KEY_INPUT_ID = "minimax-api-key";
const MINIMAX_BASE_URL_INPUT_ID = "minimax-base-url";
const MINIMAX_ASR_INPUT_ID = "minimax-asr-track";
const MINIMAX_TTS_INPUT_ID = "minimax-tts-track";
const MINIMAX_MEDIA_EDIT_INPUT_ID = "minimax-media-edit-track";

const CARD_CLASS = "flex flex-col gap-3 rounded-xl border border-border p-3";
const SECTION_TITLE_CLASS = "text-[12px] font-semibold text-foreground";
const HINT_CLASS = "m-0 text-[11px] leading-[1.5] text-muted-foreground";
const ERROR_CLASS = "m-0 text-[11px] leading-[1.5] text-destructive";
const SUCCESS_CLASS = "m-0 text-[11px] leading-[1.5] text-success";
/* 官方 Input 带 `text-base md:text-sm`；`text-xs` 只能压住基础档，≥768px 时
   `md:text-sm` 会赢 => 输入框 14px、下拉 12px（真机按计算值逮到）。
   同时写 `md:text-xs` 让 tailwind-merge 把官方那格 md 档一并换掉。 */
const INPUT_CLASS = "h-7 text-xs md:text-xs";
const SELECT_WRAPPER_CLASS = "w-full [&>div]:w-full";
/* 原生 select 官方基类是 `h-9/py-2`；本面板行高 28px（与 Input 对齐）。
   ★ 不要用 `size="sm"`：它带 `data-[size=sm]:h-8/py-1`，变体特异度高于 `.h-7`
   和 `.py-0`，28px 会被顶回 32px（真机实测）。保持 default 档，
   用 tailwind-merge 把 `h-9→h-7`、`py-2→py-0` 冲掉；只留 `py-2` 会裁字
   （真机截图逮到，jsdom 看不见）。 */
const SELECT_CLASS = "h-7 rounded-sm border-input bg-background py-0 pr-7 pl-2 text-xs";

/** 保存成功后清掉旧语言模型选择；失败只留痕，不阻断“保存已成功”的上屏。 */
function clearStoredLanguageModel(): void {
  try {
    window.localStorage.removeItem(CHAT_MODEL_STORAGE_KEYS.language);
  } catch (error) {
    console.warn("[cloud-models] 清理旧语言模型选择失败", error);
  }
}

function validateAssistantDraft(
  draft: AssistantDraft,
  configured: boolean,
): string | null {
  const id = draft.id.trim();
  if (id === "") return ASSISTANT_PROVIDER_ID_REQUIRED;
  if (!PROVIDER_ID_PATTERN.test(id)) return ASSISTANT_PROVIDER_ID_INVALID;
  if (draft.name.trim() === "") return ASSISTANT_NAME_REQUIRED;
  if (draft.baseUrl.trim() === "") return ASSISTANT_BASE_URL_REQUIRED;
  const models = parseModelIds(draft.models);
  if (models.length === 0) return ASSISTANT_MODELS_REQUIRED;
  const defaultModel = draft.defaultModel.trim();
  if (defaultModel === "" || !models.includes(defaultModel)) {
    return ASSISTANT_DEFAULT_MODEL_REQUIRED;
  }
  if (draft.apiKey.trim() === "") {
    return configured ? CLOUD_MODELS_KEY_REENTRY_REQUIRED : CLOUD_MODELS_KEY_REQUIRED;
  }
  return null;
}

function validateMinimaxDraft(draft: MinimaxDraft, configured: boolean): string | null {
  if (draft.apiKey.trim() === "") {
    return configured ? CLOUD_MODELS_KEY_REENTRY_REQUIRED : CLOUD_MODELS_KEY_REQUIRED;
  }
  return null;
}

function noteClass(note: Note): string {
  return note.tone === "success" ? SUCCESS_CLASS : ERROR_CLASS;
}

interface SectionHeaderProps {
  readonly id: string;
  readonly title: string;
  readonly intro: string;
  readonly configured: boolean;
  readonly statusTestId: string;
}

function SectionHeader({
  id,
  title,
  intro,
  configured,
  statusTestId,
}: SectionHeaderProps) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-2">
      <div className="flex min-w-0 flex-col gap-0.5">
        <h3 id={id} className={SECTION_TITLE_CLASS}>
          {title}
        </h3>
        <p className={HINT_CLASS}>{intro}</p>
        {configured ? (
          <p className={HINT_CLASS}>{CLOUD_MODELS_CONFIGURED_REENTRY_HINT}</p>
        ) : null}
      </div>
      <Badge
        data-testid={statusTestId}
        variant={configured ? "secondary" : "outline"}
      >
        {configured ? CLOUD_MODELS_STATUS_CONFIGURED : CLOUD_MODELS_STATUS_UNCONFIGURED}
      </Badge>
    </header>
  );
}

interface SecretKeyFieldProps {
  readonly inputId: string;
  readonly describedById: string;
  readonly configured: boolean;
  readonly visible: boolean;
  readonly value: string;
  readonly onChange: (value: string) => void;
  readonly onToggleVisibility: () => void;
}

/** 两区共用的 API Key 输入：密码框只显示本次输入，眼睛只切可见性。 */
function SecretKeyField({
  inputId,
  describedById,
  configured,
  visible,
  value,
  onChange,
  onToggleVisibility,
}: SecretKeyFieldProps) {
  return (
    <Field>
      <FieldLabel htmlFor={inputId}>{API_KEY_LABEL}</FieldLabel>
      <div className="relative">
        <Input
          id={inputId}
          className={`${INPUT_CLASS} pr-10`}
          type={visible ? "text" : "password"}
          value={value}
          placeholder={
            configured ? API_KEY_CONFIGURED_PLACEHOLDER : API_KEY_PLACEHOLDER
          }
          autoComplete="off"
          spellCheck={false}
          aria-describedby={describedById}
          onChange={(event) => onChange(event.target.value)}
        />
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="absolute top-1/2 right-1 h-6 w-6 -translate-y-1/2"
          aria-label={visible ? API_KEY_HIDE_LABEL : API_KEY_SHOW_LABEL}
          aria-pressed={visible}
          onClick={onToggleVisibility}
        >
          {visible ? <EyeOff /> : <Eye />}
        </Button>
      </div>
      <FieldDescription id={describedById}>{API_KEY_DESCRIPTION}</FieldDescription>
    </Field>
  );
}

interface TrackSelectFieldProps {
  readonly inputId: string;
  readonly label: string;
  readonly value: MinimaxTrackValue;
  readonly fallback: MinimaxTrackValue;
  readonly options: readonly {
    readonly value: MinimaxTrackValue;
    readonly label: string;
  }[];
  readonly onChange: (value: MinimaxTrackValue) => void;
}

/** 三条云轨共用一格：取值域来自主进程侧，非法值（DOM 被改）回缺省。 */
function TrackSelectField({
  inputId,
  label,
  value,
  fallback,
  options,
  onChange,
}: TrackSelectFieldProps) {
  return (
    <Field>
      <FieldLabel htmlFor={inputId}>{label}</FieldLabel>
      <div className={SELECT_WRAPPER_CLASS}>
        <NativeSelect
          id={inputId}
          className={SELECT_CLASS}
          value={value}
          onChange={(event) => {
            const raw = event.target.value;
            onChange(isMinimaxTrackValue(options, raw) ? raw : fallback);
          }}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </NativeSelect>
      </div>
    </Field>
  );
}

interface FormActionsProps {
  readonly clearTestId: string;
  readonly saveTestId: string;
  readonly clearDisabled: boolean;
  readonly saveDisabled: boolean;
  readonly saving: boolean;
  readonly onClear: () => void;
}

function FormActions({
  clearTestId,
  saveTestId,
  clearDisabled,
  saveDisabled,
  saving,
  onClear,
}: FormActionsProps) {
  return (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <Button
        type="button"
        variant="secondary"
        size="sm"
        data-testid={clearTestId}
        disabled={clearDisabled}
        onClick={onClear}
      >
        {CLOUD_MODELS_CLEAR_LABEL}
      </Button>
      <Button type="submit" size="sm" data-testid={saveTestId} disabled={saveDisabled}>
        {saving ? CLOUD_MODELS_SAVE_BUSY_LABEL : CLOUD_MODELS_SAVE_LABEL}
      </Button>
    </div>
  );
}

export function CloudModelConfigPanel() {
  const [statusState, setStatusState] = useState<StatusState>({ status: "loading" });
  const [assistantDraft, setAssistantDraft] =
    useState<AssistantDraft>(EMPTY_ASSISTANT_DRAFT);
  const [minimaxDraft, setMinimaxDraft] =
    useState<MinimaxDraft>(EMPTY_MINIMAX_DRAFT);
  const [assistantKeyVisible, setAssistantKeyVisible] = useState(false);
  const [minimaxKeyVisible, setMinimaxKeyVisible] = useState(false);
  const [assistantNote, setAssistantNote] = useState<Note | null>(null);
  const [minimaxNote, setMinimaxNote] = useState<Note | null>(null);
  const [busyTarget, setBusyTarget] = useState<CredentialTarget | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadStatus = useCallback(async (): Promise<void> => {
    setStatusState({ status: "loading" });
    const result = await readCredentialStatus();
    if (!mountedRef.current) return;
    if (!result.available) {
      setStatusState({ status: "unavailable" });
      return;
    }
    if (!result.ok) {
      setStatusState({ status: "error", message: result.error.message });
      return;
    }
    // 配置态打开即预填非密钥字段：否则“只换 key 保存”会把 baseUrl／云轨整条覆盖回默认。
    setAssistantDraft(assistantDraftFromStatus(result.value));
    setMinimaxDraft(minimaxDraftFromStatus(result.value));
    setStatusState({ status: "ready", configured: result.value });
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const assistantConfigured =
    statusState.status === "ready" && statusState.configured.assistant.configured;
  const minimaxConfigured =
    statusState.status === "ready" && statusState.configured.minimax.configured;
  const busy = busyTarget !== null;

  function markConfigured(target: CredentialTarget, configured: boolean): void {
    setStatusState((previous) => {
      if (previous.status !== "ready") return previous;
      // 元数据保持不变：保存后草稿即本次提交的值；清除后草稿已回空，
      // 下次打开面板仍会以主进程回体为准（预填只发生在 loadStatus）。
      if (target === "assistant") {
        return {
          status: "ready",
          configured: {
            ...previous.configured,
            assistant: { ...previous.configured.assistant, configured },
          },
        };
      }
      return {
        status: "ready",
        configured: {
          ...previous.configured,
          minimax: { ...previous.configured.minimax, configured },
        },
      };
    });
  }

  function updateAssistant(patch: Partial<AssistantDraft>): void {
    setAssistantDraft((draft) => ({ ...draft, ...patch }));
  }

  function updateMinimax(patch: Partial<MinimaxDraft>): void {
    setMinimaxDraft((draft) => ({ ...draft, ...patch }));
  }

  function handleModelsChange(value: string): void {
    const models = parseModelIds(value);
    setAssistantDraft((draft) => ({
      ...draft,
      models: value,
      // 列表变了且旧默认项已不在列表里 ⇒ 自动落到第一项（不把用户钉在死选项上）。
      defaultModel: models.includes(draft.defaultModel)
        ? draft.defaultModel
        : (models[0] ?? ""),
    }));
  }

  async function handleSaveAssistant(): Promise<void> {
    if (busy) return;
    const problem = validateAssistantDraft(assistantDraft, assistantConfigured);
    if (problem !== null) {
      setAssistantNote({ tone: "error", text: problem });
      return;
    }
    const models = parseModelIds(assistantDraft.models);
    const payload: CredentialSavePayload = {
      target: "assistant",
      value: {
        id: assistantDraft.id.trim(),
        name: assistantDraft.name.trim(),
        protocol: assistantDraft.protocol,
        baseUrl: assistantDraft.baseUrl.trim(),
        models,
        defaultModel: assistantDraft.defaultModel.trim(),
        apiKey: assistantDraft.apiKey.trim(),
      },
    };

    setBusyTarget("assistant");
    setAssistantNote(null);
    try {
      const result = await saveCredential(payload);
      if (!mountedRef.current) return;
      if (!result.available) {
        setStatusState({ status: "unavailable" });
        return;
      }
      if (!result.ok) {
        setAssistantNote({ tone: "error", text: result.error.message });
        return;
      }
      setAssistantDraft((draft) => ({ ...draft, apiKey: "" }));
      setAssistantKeyVisible(false);
      markConfigured("assistant", true);
      clearStoredLanguageModel();
      const memoryNote =
        result.value.persistent === false ? ` ${CLOUD_MODELS_MEMORY_ONLY_NOTICE}` : "";
      setAssistantNote({
        tone: "success",
        text: `${CLOUD_MODELS_SAVE_NOTICE}${memoryNote} ${CLOUD_MODELS_LANGUAGE_RESET_NOTICE}`,
      });
    } finally {
      if (mountedRef.current) setBusyTarget(null);
    }
  }

  async function handleClearAssistant(): Promise<void> {
    if (busy) return;
    setBusyTarget("assistant");
    setAssistantNote(null);
    try {
      const result = await clearCredential("assistant");
      if (!mountedRef.current) return;
      if (!result.available) {
        setStatusState({ status: "unavailable" });
        return;
      }
      if (!result.ok) {
        setAssistantNote({ tone: "error", text: result.error.message });
        return;
      }
      setAssistantDraft(EMPTY_ASSISTANT_DRAFT);
      setAssistantKeyVisible(false);
      markConfigured("assistant", false);
      clearStoredLanguageModel();
      setAssistantNote({ tone: "success", text: CLOUD_MODELS_CLEAR_NOTICE });
    } finally {
      if (mountedRef.current) setBusyTarget(null);
    }
  }

  async function handleSaveMinimax(): Promise<void> {
    if (busy) return;
    const problem = validateMinimaxDraft(minimaxDraft, minimaxConfigured);
    if (problem !== null) {
      setMinimaxNote({ tone: "error", text: problem });
      return;
    }
    const baseUrl = minimaxDraft.baseUrl.trim();
    const payload: CredentialSavePayload = {
      target: "minimax",
      value: {
        apiKey: minimaxDraft.apiKey.trim(),
        ...(baseUrl === "" ? {} : { baseUrl }),
        asrProvider: minimaxDraft.asrProvider,
        ttsProvider: minimaxDraft.ttsProvider,
        mediaEditProvider: minimaxDraft.mediaEditProvider,
      },
    };

    setBusyTarget("minimax");
    setMinimaxNote(null);
    try {
      const result = await saveCredential(payload);
      if (!mountedRef.current) return;
      if (!result.available) {
        setStatusState({ status: "unavailable" });
        return;
      }
      if (!result.ok) {
        setMinimaxNote({ tone: "error", text: result.error.message });
        return;
      }
      setMinimaxDraft((draft) => ({ ...draft, apiKey: "" }));
      setMinimaxKeyVisible(false);
      markConfigured("minimax", true);
      const memoryNote =
        result.value.persistent === false ? ` ${CLOUD_MODELS_MEMORY_ONLY_NOTICE}` : "";
      setMinimaxNote({
        tone: "success",
        text: `${CLOUD_MODELS_SAVE_NOTICE}${memoryNote}`,
      });
    } finally {
      if (mountedRef.current) setBusyTarget(null);
    }
  }

  async function handleClearMinimax(): Promise<void> {
    if (busy) return;
    setBusyTarget("minimax");
    setMinimaxNote(null);
    try {
      const result = await clearCredential("minimax");
      if (!mountedRef.current) return;
      if (!result.available) {
        setStatusState({ status: "unavailable" });
        return;
      }
      if (!result.ok) {
        setMinimaxNote({ tone: "error", text: result.error.message });
        return;
      }
      setMinimaxDraft(EMPTY_MINIMAX_DRAFT);
      setMinimaxKeyVisible(false);
      markConfigured("minimax", false);
      setMinimaxNote({ tone: "success", text: CLOUD_MODELS_CLEAR_NOTICE });
    } finally {
      if (mountedRef.current) setBusyTarget(null);
    }
  }

  const assistantModels = parseModelIds(assistantDraft.models);
  const defaultModelValue = assistantModels.includes(assistantDraft.defaultModel)
    ? assistantDraft.defaultModel
    : "";

  return (
    <div
      data-testid="cloud-model-config-panel"
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4"
    >
      <header className="flex flex-col gap-1">
        <h2 className="text-sm font-semibold text-foreground">{CLOUD_MODELS_PANEL_TITLE}</h2>
        <p className={HINT_CLASS}>{CLOUD_MODELS_PANEL_INTRO}</p>
      </header>

      {statusState.status === "loading" ? (
        <div role="status" aria-live="polite" className={CARD_CLASS}>
          <span className={SECTION_TITLE_CLASS}>{CLOUD_MODELS_STATUS_LOADING}</span>
        </div>
      ) : null}

      {statusState.status === "error" ? (
        <FailureState
          message={CLOUD_MODELS_STATUS_LOAD_FAILED}
          detail={statusState.message}
          retryLabel={CLOUD_MODELS_STATUS_RETRY}
          onRetry={() => {
            void loadStatus();
          }}
          testId="cloud-models-status-error"
        />
      ) : null}

      {statusState.status === "unavailable" ? (
        <section data-testid="cloud-models-unavailable" className={CARD_CLASS}>
          <h3 className={SECTION_TITLE_CLASS}>{CLOUD_MODELS_DESKTOP_ONLY_TITLE}</h3>
          <p className={HINT_CLASS}>{CLOUD_MODELS_DESKTOP_ONLY_HINT}</p>
          <p className={HINT_CLASS}>{CLOUD_MODELS_DESKTOP_ONLY_PREVIEW}</p>
        </section>
      ) : null}

      {statusState.status === "ready" ? (
        <>
          <section
            data-testid="assistant-section"
            aria-labelledby="assistant-section-title"
            className={CARD_CLASS}
          >
            <SectionHeader
              id="assistant-section-title"
              title={ASSISTANT_SECTION_TITLE}
              intro={ASSISTANT_SECTION_INTRO}
              configured={assistantConfigured}
              statusTestId="assistant-status"
            />
            <form
              noValidate
              className="flex flex-col gap-3"
              onSubmit={(event) => {
                event.preventDefault();
                void handleSaveAssistant();
              }}
            >
              <FieldGroup>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field>
                    <FieldLabel htmlFor={ASSISTANT_PROVIDER_ID_INPUT_ID}>
                      {ASSISTANT_PROVIDER_ID_LABEL}
                    </FieldLabel>
                    <Input
                      id={ASSISTANT_PROVIDER_ID_INPUT_ID}
                      className={INPUT_CLASS}
                      value={assistantDraft.id}
                      placeholder={ASSISTANT_PROVIDER_ID_PLACEHOLDER}
                      spellCheck={false}
                      autoComplete="off"
                      aria-describedby="assistant-provider-id-description"
                      onChange={(event) => updateAssistant({ id: event.target.value })}
                    />
                    <FieldDescription id="assistant-provider-id-description">
                      {ASSISTANT_PROVIDER_ID_DESCRIPTION}
                    </FieldDescription>
                  </Field>

                  <Field>
                    <FieldLabel htmlFor={ASSISTANT_NAME_INPUT_ID}>
                      {ASSISTANT_NAME_LABEL}
                    </FieldLabel>
                    <Input
                      id={ASSISTANT_NAME_INPUT_ID}
                      className={INPUT_CLASS}
                      value={assistantDraft.name}
                      placeholder={ASSISTANT_NAME_PLACEHOLDER}
                      autoComplete="off"
                      onChange={(event) => updateAssistant({ name: event.target.value })}
                    />
                  </Field>

                  <Field>
                    <FieldLabel htmlFor={ASSISTANT_PROTOCOL_INPUT_ID}>
                      {ASSISTANT_PROTOCOL_LABEL}
                    </FieldLabel>
                    <div className={SELECT_WRAPPER_CLASS}>
                      <NativeSelect
                        id={ASSISTANT_PROTOCOL_INPUT_ID}
                        className={SELECT_CLASS}
                        value={assistantDraft.protocol}
                        onChange={(event) => {
                          const raw = event.target.value;
                          updateAssistant({
                            protocol: isAssistantProtocol(raw)
                              ? raw
                              : DEFAULT_ASSISTANT_PROTOCOL,
                          });
                        }}
                      >
                        {ASSISTANT_PROTOCOL_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </NativeSelect>
                    </div>
                  </Field>

                  <Field>
                    <FieldLabel htmlFor={ASSISTANT_BASE_URL_INPUT_ID}>
                      {ASSISTANT_BASE_URL_LABEL}
                    </FieldLabel>
                    <Input
                      id={ASSISTANT_BASE_URL_INPUT_ID}
                      className={INPUT_CLASS}
                      value={assistantDraft.baseUrl}
                      placeholder={ASSISTANT_BASE_URL_PLACEHOLDER}
                      spellCheck={false}
                      autoComplete="off"
                      onChange={(event) => updateAssistant({ baseUrl: event.target.value })}
                    />
                  </Field>
                </div>

                <Field>
                  <FieldLabel htmlFor={ASSISTANT_MODELS_INPUT_ID}>
                    {ASSISTANT_MODELS_LABEL}
                  </FieldLabel>
                  <Textarea
                    id={ASSISTANT_MODELS_INPUT_ID}
                    className="min-h-14 text-xs"
                    rows={2}
                    value={assistantDraft.models}
                    placeholder={ASSISTANT_MODELS_PLACEHOLDER}
                    spellCheck={false}
                    aria-describedby="assistant-models-description"
                    onChange={(event) => handleModelsChange(event.target.value)}
                  />
                  <FieldDescription id="assistant-models-description">
                    {ASSISTANT_MODELS_DESCRIPTION}
                  </FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor={ASSISTANT_DEFAULT_MODEL_INPUT_ID}>
                    {ASSISTANT_DEFAULT_MODEL_LABEL}
                  </FieldLabel>
                  <div className={SELECT_WRAPPER_CLASS}>
                    <NativeSelect
                      id={ASSISTANT_DEFAULT_MODEL_INPUT_ID}
                      className={SELECT_CLASS}
                      value={defaultModelValue}
                      onChange={(event) =>
                        updateAssistant({ defaultModel: event.target.value })
                      }
                    >
                      <option value="" disabled>
                        {ASSISTANT_DEFAULT_MODEL_PLACEHOLDER}
                      </option>
                      {assistantModels.map((model) => (
                        <option key={model} value={model}>
                          {model}
                        </option>
                      ))}
                    </NativeSelect>
                  </div>
                </Field>

                <SecretKeyField
                  inputId={ASSISTANT_KEY_INPUT_ID}
                  describedById="assistant-api-key-description"
                  configured={assistantConfigured}
                  visible={assistantKeyVisible}
                  value={assistantDraft.apiKey}
                  onChange={(apiKey) => updateAssistant({ apiKey })}
                  onToggleVisibility={() =>
                    setAssistantKeyVisible((visible) => !visible)
                  }
                />
              </FieldGroup>

              <FormActions
                clearTestId="assistant-clear"
                saveTestId="assistant-save"
                clearDisabled={busy || !assistantConfigured}
                saveDisabled={busy}
                saving={busyTarget === "assistant"}
                onClear={() => {
                  void handleClearAssistant();
                }}
              />
            </form>
            {assistantNote !== null ? (
              <p
                data-testid="assistant-note"
                role={assistantNote.tone === "error" ? "alert" : "status"}
                className={noteClass(assistantNote)}
              >
                {assistantNote.text}
              </p>
            ) : null}
          </section>

          <section
            data-testid="minimax-section"
            aria-labelledby="minimax-section-title"
            className={CARD_CLASS}
          >
            <SectionHeader
              id="minimax-section-title"
              title={MINIMAX_SECTION_TITLE}
              intro={MINIMAX_SECTION_INTRO}
              configured={minimaxConfigured}
              statusTestId="minimax-status"
            />
            <form
              noValidate
              className="flex flex-col gap-3"
              onSubmit={(event) => {
                event.preventDefault();
                void handleSaveMinimax();
              }}
            >
              <FieldGroup>
                <SecretKeyField
                  inputId={MINIMAX_KEY_INPUT_ID}
                  describedById="minimax-api-key-description"
                  configured={minimaxConfigured}
                  visible={minimaxKeyVisible}
                  value={minimaxDraft.apiKey}
                  onChange={(apiKey) => updateMinimax({ apiKey })}
                  onToggleVisibility={() =>
                    setMinimaxKeyVisible((visible) => !visible)
                  }
                />

                <Field>
                  <FieldLabel htmlFor={MINIMAX_BASE_URL_INPUT_ID}>
                    {MINIMAX_BASE_URL_LABEL}
                  </FieldLabel>
                  <Input
                    id={MINIMAX_BASE_URL_INPUT_ID}
                    className={INPUT_CLASS}
                    value={minimaxDraft.baseUrl}
                    placeholder={MINIMAX_BASE_URL_PLACEHOLDER}
                    spellCheck={false}
                    autoComplete="off"
                    aria-describedby="minimax-base-url-description"
                    onChange={(event) => updateMinimax({ baseUrl: event.target.value })}
                  />
                  <FieldDescription id="minimax-base-url-description">
                    {MINIMAX_BASE_URL_DESCRIPTION}
                  </FieldDescription>
                </Field>

                <div className="grid gap-3 sm:grid-cols-3">
                  <TrackSelectField
                    inputId={MINIMAX_ASR_INPUT_ID}
                    label={MINIMAX_ASR_TRACK_LABEL}
                    value={minimaxDraft.asrProvider}
                    fallback={DEFAULT_MINIMAX_ASR_TRACK}
                    options={MINIMAX_ASR_TRACK_OPTIONS}
                    onChange={(asrProvider) => updateMinimax({ asrProvider })}
                  />
                  <TrackSelectField
                    inputId={MINIMAX_TTS_INPUT_ID}
                    label={MINIMAX_TTS_TRACK_LABEL}
                    value={minimaxDraft.ttsProvider}
                    fallback={DEFAULT_MINIMAX_TTS_TRACK}
                    options={MINIMAX_TTS_TRACK_OPTIONS}
                    onChange={(ttsProvider) => updateMinimax({ ttsProvider })}
                  />
                  <TrackSelectField
                    inputId={MINIMAX_MEDIA_EDIT_INPUT_ID}
                    label={MINIMAX_MEDIA_EDIT_TRACK_LABEL}
                    value={minimaxDraft.mediaEditProvider}
                    fallback={DEFAULT_MINIMAX_MEDIA_EDIT_TRACK}
                    options={MINIMAX_MEDIA_EDIT_TRACK_OPTIONS}
                    onChange={(mediaEditProvider) => updateMinimax({ mediaEditProvider })}
                  />
                </div>
              </FieldGroup>

              <FormActions
                clearTestId="minimax-clear"
                saveTestId="minimax-save"
                clearDisabled={busy || !minimaxConfigured}
                saveDisabled={busy}
                saving={busyTarget === "minimax"}
                onClear={() => {
                  void handleClearMinimax();
                }}
              />
            </form>
            {minimaxNote !== null ? (
              <p
                data-testid="minimax-note"
                role={minimaxNote.tone === "error" ? "alert" : "status"}
                className={noteClass(minimaxNote)}
              >
                {minimaxNote.text}
              </p>
            ) : null}
          </section>
        </>
      ) : null}

      <p className={HINT_CLASS}>{CLOUD_MODELS_IMAGE_VIDEO_NOTE}</p>
    </div>
  );
}
