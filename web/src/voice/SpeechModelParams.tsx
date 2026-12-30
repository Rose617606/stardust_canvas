/** 音频卡的「语音模型 ＋ 动态参数」。
 *
 * 「音频编辑卡片一样的 可以选模型 选音色 语速 情绪」。
 * 后端注册表（`src/canvas/model_registries.py` 的 `SPEECH_MODELS`）逐模型声明参数：
 * - `voice_id`（select）/`speed`（slider）/`emotion`（select, optional）/`volume`（slider）
 *   ——**档位逐模型不同**（speech-2.8-hd 有 voice_id＋speed+emotion；seed-audio 有
 *   speed/volume/pitch/sample_rate）。所以控件**照注册表动态画**，本文件不写第二份档位。
 * - 生成体只认 `SPEECH_PARAM_WIRE_KEYS` 里那几个（`sample_rate` 后端不消费 ⇒ 不画）。
 *
 * 换模型：已填且新模型也支持的值保留（`values` 按原值传）；新模型不支持的键**不画、
 * 也不提交**（提交由 `buildSpeechWireParams` 按当前模型白名单过滤）。
 *
 * 音色列表：「列表来自 `/api/speech/voices`，用真音色名」——宿主把
 * `voices` 拉好传进来；拉不到时退回注册表的 `voice_id.options`（裸 id，如实显示）。
 */

import { Button } from "../components/ui/button";
import { Slider } from "../components/ui/slider";
import {
  supportedSpeechParamKeys,
  type SpeechModelEntry,
  type SpeechParamSpec,
} from "./speechModelsApi";

export const SPEECH_MODEL_SELECT_TESTID = "speech-model-select";
export const SPEECH_MODEL_ERROR_TESTID = "speech-model-error";
export const SPEECH_MODEL_EMPTY_TESTID = "speech-model-empty";
export const SPEECH_MODEL_HINT_TESTID = "speech-model-hint";
export const speechParamTestId = (key: string): string => `speech-param-${key}`;

const FIELD_LABEL = "语音模型";
const EMPTY_TEXT = "没有可用的语音模型：语音模型注册表为空或请求失败。";
const HINT_TEXT = "选一个语音模型后显示音色 / 语速 / 情绪。";
const DEFAULT_OPTION_LABEL = "默认";

/** ★ 本地轨只消费 `voice_id`/`speed`（`tts_local.py::synthesize`
 * 的 payload 只有 text/voice_id/speed/output_path）；`emotion`/`volume`/`pitch`
 * 只有三条云轨转发（`tts_cloud`／`tts_cloud_platform`／`tts_cloud_worker`）。
 * ⇒ 这三格常驻注明「仅云端」，不删能力、不做轨探测。 */
const CLOUD_ONLY_SPEECH_PARAM_KEYS: ReadonlySet<string> = new Set([
  "emotion",
  "volume",
  "pitch",
]);
const CLOUD_ONLY_PARAM_NOTE = "仅云端音轨生效；本机版会忽略。";

export const speechParamCloudOnlyTestId = (key: string): string =>
  `speech-param-cloud-only-${key}`;

/** ★ `seedaudio` 不在 `SPEECH_BACKEND_TRACKS`（只 local／minimax_tts／
 * cloud_worker）⇒ 该后端未接，模型入口先做文案标注、不删除、不过滤。 */
const CLOUD_UNAVAILABLE_SPEECH_BACKENDS: ReadonlySet<string> = new Set(["seedaudio"]);
const CLOUD_UNAVAILABLE_OPTION_SUFFIX = "（暂不可用：仅云端未接）";
const CLOUD_UNAVAILABLE_NOTE = "该模型暂不可用：仅云端未接。";
export const SPEECH_MODEL_CLOUD_UNAVAILABLE_TESTID = "speech-model-cloud-unavailable";
const CONTROL_CLASS =
  "box-border h-7 w-full rounded-sm border border-input bg-background px-1.5 text-[11px] text-foreground focus:border-ring focus:outline-none";

export interface SpeechModelParamsProps {
  models: readonly SpeechModelEntry[];
  loadError: string | null;
  selectedModelId: string | null;
  /** 已填的值（键＝注册表参数名）。 */
  values: Readonly<Record<string, string>>;
  /** 真实音色清单（`GET /api/speech/voices`）；空则退回注册表 options。 */
  voices: readonly { voice_id: string; name: string }[];
  /** 不在本区画的参数键（音频卡：`voice_id` 归下方「音色」面板选，参数区不再出第二个
   *  选择器——用户复核「两个音色选择器打架」）。 */
  hiddenParamKeys?: readonly string[];
  onPickModel: (modelId: string) => void;
  onChange: (key: string, value: string) => void;
  onRetry?: () => void;
}

function effectiveValue(spec: SpeechParamSpec, values: Readonly<Record<string, string>>, key: string): string {
  const stored = values[key];
  if (typeof stored === "string") return stored;
  return spec.default ?? "";
}

export function SpeechModelParams({
  models,
  loadError,
  selectedModelId,
  values,
  voices,
  hiddenParamKeys = [],
  onPickModel,
  onChange,
  onRetry,
}: SpeechModelParamsProps) {
  const selected = models.find((model) => model.id === selectedModelId) ?? null;
  const hidden = new Set(hiddenParamKeys);
  const paramKeys = supportedSpeechParamKeys(selected).filter((key) => !hidden.has(key));
  const selectedCloudUnavailable =
    selected !== null &&
    typeof selected.backend === "string" &&
    CLOUD_UNAVAILABLE_SPEECH_BACKENDS.has(selected.backend);

  return (
    <div className="nodrag nopan nowheel flex flex-none flex-col gap-2">
      <label className="flex flex-col gap-1">
        <span className="text-[11px] font-semibold text-muted-foreground">{FIELD_LABEL}</span>
        <select
          className={CONTROL_CLASS}
          data-testid={SPEECH_MODEL_SELECT_TESTID}
          aria-label={FIELD_LABEL}
          value={selectedModelId ?? ""}
          onChange={(event) => onPickModel(event.target.value)}
          onPointerDown={(event) => event.stopPropagation()}
        >
          <option value="" disabled>
            未选模型
          </option>
          {models.map((model) => {
            const unavailable =
              typeof model.backend === "string" &&
              CLOUD_UNAVAILABLE_SPEECH_BACKENDS.has(model.backend);
            return (
              <option key={model.id} value={model.id}>
                {model.name}
                {unavailable ? CLOUD_UNAVAILABLE_OPTION_SUFFIX : ""}
              </option>
            );
          })}
        </select>
      </label>
      {selectedCloudUnavailable ? (
        <span
          className="text-[11px] leading-[1.4] text-muted-foreground"
          data-testid={SPEECH_MODEL_CLOUD_UNAVAILABLE_TESTID}
        >
          {CLOUD_UNAVAILABLE_NOTE}
        </span>
      ) : null}
      {loadError !== null ? (
        <span
          className="text-[11px] leading-[1.3] text-destructive"
          role="alert"
          data-testid={SPEECH_MODEL_ERROR_TESTID}
        >
          语音模型清单没拉到：{loadError}
        </span>
      ) : null}
      {models.length === 0 && loadError === null ? (
        <span
          className="text-[11px] leading-[1.4] text-muted-foreground"
          data-testid={SPEECH_MODEL_EMPTY_TESTID}
        >
          {EMPTY_TEXT}
        </span>
      ) : null}
      {(models.length === 0 || loadError !== null) && typeof onRetry === "function" ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="flex-none self-start border border-border bg-card"
          data-testid="speech-model-retry"
          onClick={onRetry}
        >
          重试
        </Button>
      ) : null}
      {selected === null ? (
        <span
          className="text-[11px] leading-[1.4] text-muted-foreground"
          data-testid={SPEECH_MODEL_HINT_TESTID}
        >
          {HINT_TEXT}
        </span>
      ) : (
        paramKeys.map((key) => {
          const spec = selected.params[key];
          if (spec === undefined) return null;
          const label = spec.label ?? key;
          const value = effectiveValue(spec, values, key);
          const cloudOnly = CLOUD_ONLY_SPEECH_PARAM_KEYS.has(key);
          if (spec.type === "slider") {
            const min = spec.min ?? 0;
            const max = spec.max ?? 1;
            const step = spec.step ?? 0.1;
            return (
              <label key={key} className="flex flex-col gap-0.5">
                <span className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>{label}</span>
                  <span className="font-mono text-[11px] text-foreground" data-testid={`${speechParamTestId(key)}-value`}>
                    {value}
                  </span>
                </span>
                {/* 用本仓现成的 shadcn Slider（Radix，与时长滑杆同一件），不手搓 range。 */}
                <Slider
                  className="w-full"
                  data-testid={speechParamTestId(key)}
                  aria-label={label}
                  min={min}
                  max={max}
                  step={step}
                  value={[Number(value)]}
                  onValueChange={(next) => {
                    const picked = next[0];
                    if (typeof picked === "number" && Number.isFinite(picked)) {
                      onChange(key, String(picked));
                    }
                  }}
                  onPointerDown={(event) => event.stopPropagation()}
                />
                <span className="flex justify-between text-[10px] text-muted-foreground">
                  <span>{String(min)}</span>
                  <span>{String(max)}</span>
                </span>
                {cloudOnly ? (
                  <span
                    className="text-[10px] leading-[1.3] text-muted-foreground"
                    data-testid={speechParamCloudOnlyTestId(key)}
                  >
                    {CLOUD_ONLY_PARAM_NOTE}
                  </span>
                ) : null}
              </label>
            );
          }
          // select：`voice_id` 用真音色名；其余用注册表 options。
          const options =
            key === "voice_id" && voices.length > 0
              ? voices.map((voice) => ({ value: voice.voice_id, label: voice.name }))
              : (spec.options ?? []).map((option) => ({
                  value: option,
                  label: option,
                }));
          return (
            <label key={key} className="flex flex-col gap-1">
              <span className="text-[11px] text-muted-foreground">{label}</span>
              <select
                className={CONTROL_CLASS}
                data-testid={speechParamTestId(key)}
                aria-label={label}
                value={value}
                onChange={(event) => onChange(key, event.target.value)}
                onPointerDown={(event) => event.stopPropagation()}
              >
                {spec.optional === true ? (
                  <option value="">{DEFAULT_OPTION_LABEL}</option>
                ) : null}
                {options.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              {cloudOnly ? (
                <span
                  className="text-[10px] leading-[1.3] text-muted-foreground"
                  data-testid={speechParamCloudOnlyTestId(key)}
                >
                  {CLOUD_ONLY_PARAM_NOTE}
                </span>
              ) : null}
            </label>
          );
        })
      )}
    </div>
  );
}
