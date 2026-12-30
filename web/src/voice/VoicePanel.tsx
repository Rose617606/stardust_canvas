/** E 语音族面板（B12）—— 四条口的面板化对应实现。
 *
 * ## 各面的本仓落法（挂点差异已记录）
 *
 * | 面 | 本仓 |
 * |---|---|
 * | 音色搜索 | 面板第一节「音色库」——列表、搜索、四筛选复写；**"选中并写回节点参数"那一跳不存在**（本仓无 TTS 节点参数面）⇒ 行上的动作换成**复制 voice_id**（克隆/设计卡的 `复制 voice_id` 语义），自定义行同换（写回参数那一跳不做，记录） |
 * | 人声去噪 | 面板第三节：一个**路径输入**＋一颗钮；**无时长前置拦、无加钱数**（本面无节点元数据；300s/500MB 两闸仍在服务端，超限回报原句，记录）；★ **超限句位次**（k3b 更正）：超限文案在本文件是节尾**常驻说明**（`VOICE_ISOLATE_OVER_LIMIT` 一行，无任何条件包裹——本仓没有 `durationSec` 可条件显形），与上面那句本仓自造的节说明（`VOICE_ISOLATE_HINT`）**语义重叠** ⇒ 照实记录（**不改行为**：改成条件显形＝换行为，归下一轮定案） |
 * | 音色设计 | 面板第四节：两格（标签/占位/必填句/失败语逐项），动作钮「设计音色」（本面无"当前节点"可重设计，记录）；**「用这个音色生成 TTS」不做**（TTS 面属 C 族，且本仓无 TTS 节点） |
 * | 音色克隆 | **整节是本仓自建面**（`#31` 记录）：照 `VoiceCloneDto` 八键铺表单；结果照结果卡（voice_id＋复制＋usageHint／结果行 label） |
 *
 * ## 三处共同口径
 *
 * - 成功面：本仓无 toast 层 ⇒ 各节一行状态
 *   （标题＋服务端原句／结果路径，同例＝B10／B11）；
 * - 前端只拦"必填为空"（不越权猜服务端校验；同例＝ArchivePanel 两条加法）；
 * - 复制失败不许静默：就地回一句（服务端/浏览器原句，同例＝`files/FilePanel.tsx:430-438`）。
 *
 * ## P-36b/c：克隆样本的录制链（本仓自建面，记录 #31）
 *
 * 克隆节里加「录制样本」：`getUserMedia` ＋ `MediaRecorder` 录一段 → `<audio>` 试听 →
 * 「使用这段」经 `POST /api/upload`（复用 `createUploadClient`，不另造协议）落工作区并
 * 入库，相对路径写回 `audioPath` → 才允许提交声音克隆。手填 `audioPath` 仍是兜底，不被挤掉。
 * 权限拒绝/无设备/无 `MediaRecorder` 给中文人话错误、不自动重试；卸载停止 tracks 并回收
 * object URL。
 *
 * ★ **时长门槛（P-116，A 案，与 P-36 方案一致）**：
 * - **< 10 秒不许确认/保存**：预览态「使用这段」禁用，并显示「再录 X 秒（至少 10 秒）」；
 *   录制中同样显示倒计时，到 10 秒后改说「已够 10 秒，可停止并确认」；
 * - **到 60 秒自动停**：计时器到上限即 `recorder.stop()`，照常进预览/确认态（不继续录）；
 * - 失败/重录路径不变：转码失败、入库失败仍保留录制供重试；上传的永远不是 webm。
 *
 * ★ **转码（P-36c 补）**：云端声音克隆只收 **mp3/m4a/wav**
 * （`src/canvas/tts_cloud.py` 的 `CLOUD_TTS_VOICE_CLONE_EXT_TO_MIME`），而 Chromium 的
 * MediaRecorder 出 `audio/webm` ⇒ 确认时先用 `AudioContext.decodeAudioData` 解码，
 * 再经 `wavEncoder.ts` 的 `encodeWavFromAudioBuffer` 编成 **单声道 16-bit PCM WAV**，
 * 上传的永远是 `.wav`。试听仍播录制原容器（浏览器自己刚录的格式必然能播）；
 * 转码失败给中文人话错误并保留录制供重试，**绝不**静默上传 webm。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { PathPickButton, type PathPickSelection } from "../components/path-pick-button";
import { failureReasonCopy, failureReasonFromError } from "../canvas/errorCopy";
import { Button } from "../components/ui/button";
import { NativeSelect, NativeSelectOption } from "../components/ui/native-select";
import { createUploadClient, type UploadedFile } from "../upload/uploadApi";
import type { VoiceClient, VoiceCloneParams } from "./voiceApi";
import { convertRecordingToWav } from "./wavEncoder";
import {
  VOICE_AUDIO_PATH_LABEL,
  VOICE_AUDIO_PATH_PLACEHOLDER,
  VOICE_AUDIO_PATH_REQUIRED,
  VOICE_CLONE_ACTION_LABEL,
  VOICE_CLONE_DEMO_MODEL_LABEL,
  VOICE_CLONE_DEMO_MODEL_PLACEHOLDER,
  VOICE_CLONE_DEMO_TEXT_LABEL,
  VOICE_CLONE_FAILED_TITLE,
  VOICE_CLONE_FIELD_HINTS,
  VOICE_CLONE_PROMPT_AUDIO_LABEL,
  VOICE_CLONE_PROMPT_TEXT_LABEL,
  VOICE_CLONE_RECORD_AUTO_STOPPED,
  VOICE_CLONE_RECORD_CONFIRM_REQUIRED,
  VOICE_CLONE_RECORD_CONVERT_FAILED_TITLE,
  VOICE_CLONE_RECORD_EMPTY,
  VOICE_CLONE_RECORD_MAX_SECONDS,
  VOICE_CLONE_RECORD_MIN_SECONDS,
  VOICE_CLONE_RECORD_READY_HINT,
  voiceRecordingShortHint,
  VOICE_CLONE_RECORD_ENROLL_FAILED_PREFIX,
  VOICE_CLONE_RECORD_FALLBACK_MIME,
  VOICE_CLONE_RECORD_HINT,
  VOICE_CLONE_RECORD_REQUESTING,
  VOICE_CLONE_RECORD_RERECORD_LABEL,
  VOICE_CLONE_RECORD_SAVED,
  VOICE_CLONE_RECORD_SAVE_FAILED_TITLE,
  VOICE_CLONE_RECORD_SAVING,
  VOICE_CLONE_RECORD_START_LABEL,
  VOICE_CLONE_RECORD_STOP_LABEL,
  VOICE_CLONE_RECORD_TITLE,
  VOICE_CLONE_RECORD_UNSUPPORTED,
  VOICE_CLONE_RECORD_USE_LABEL,
  VOICE_CLONE_RECORD_WAV_MIME,
  VOICE_CLONE_RECORDING_LABEL,
  formatRecordingDuration,
  voiceRecordingErrorText,
  voiceRecordingFileName,
  VOICE_CLONE_RUNNING,
  VOICE_CLONE_SECTION_TITLE,
  VOICE_CLONE_USAGE_HINT,
  VOICE_COPIED_LABEL,
  VOICE_COPY_HINT,
  VOICE_COPY_LABEL,
  VOICE_DESIGN_ACTION_LABEL,
  VOICE_DESIGN_DESCRIPTION_LABEL,
  VOICE_DESIGN_DESCRIPTION_PLACEHOLDER,
  VOICE_DESIGN_FAILED_TITLE,
  VOICE_DESIGN_MISSING_FIELDS,
  VOICE_DESIGN_RUNNING,
  VOICE_DESIGN_SECTION_TITLE,
  VOICE_DESIGN_TRIAL_TEXT_LABEL,
  VOICE_DESIGN_TRIAL_TEXT_PLACEHOLDER,
  VOICE_EMPTY_TEXT,
  VOICE_FILTER_ALL_LABEL,
  VOICE_FILTER_LABELS,
  voiceFilterUnavailableText,
  VOICE_ISOLATE_FAILED_TITLE,
  VOICE_ISOLATE_HINT,
  VOICE_ISOLATE_LABEL,
  VOICE_ISOLATE_OVER_LIMIT,
  VOICE_ISOLATE_RUNNING,
  VOICE_LIBRARY_SECTION_TITLE,
  VOICE_LOAD_FAILED_TITLE,
  VOICE_LOADING_TEXT,
  VOICE_PANEL_SUBTITLE,
  VOICE_PANEL_TITLE,
  VOICE_RESULT_AUDIO_LABEL,
  VOICE_RESULT_VOICE_ID_LABEL,
  VOICE_SEARCH_PLACEHOLDER,
  VOICE_USE_CUSTOM_HINT,
  VOICE_USE_CUSTOM_PREFIX,
  voiceAudioUrl,
  type VoiceInfo,
} from "./voiceConstants";

export interface VoicePanelProps {
  client: VoiceClient;
  /** 网关基址（试听音频的 `/files/…` URL 用）。 */
  baseUrl: string;
  /** 录制样本的上传口（复用 `POST /api/upload`）；缺省按 baseUrl 自建，测试注入。 */
  uploadFile?: (file: File) => Promise<UploadedFile>;
  /** 录制容器 → WAV 的转换口；缺省走 `convertRecordingToWav`，测试注入。 */
  convertToWav?: (recording: Blob) => Promise<Blob>;
  /** 形态：
   * - `manage`（缺省，**资产页·音色页签**）：只做**管理**——列表/搜索/筛选/试听/
   *   复制 voice_id/克隆上传入库；**不画「音色设计」**（那是生成式入口，挪去音频卡）。
   * - `studio`（**音频卡·详细编辑**）：音色业务面——选音色（回写本卡）/试听/
   *   生成语音/音色设计；设计出的音色能直接给本卡用。
   * 两种形态是**同一个组件**，不复制第二套实现。 */
  mode?: "manage" | "studio";
  /** 当前卡上已选的音色（`studio` 用：列表行标「已选」）。 */
  selectedVoiceId?: string;
  /** 选中音色（`studio` 用：行上「用这个音色」／设计结果「用这个音色」）。 */
  onPickVoice?: (voiceId: string, name: string) => void;
  /** 嵌在别的分区里时关掉面板自己的标题（音频卡：外层已有「音色」分区标题，
   *  同一个词不画第二遍）。副标题保留（它说的是这一区能做什么，不是重复标题）。 */
  hideTitle?: boolean;
}

type RunState =
  | { kind: "idle" }
  | { kind: "running" }
  | { kind: "ok"; message: string; audioSrc?: string }
  | { kind: "failed"; message: string };

type LibraryState =
  | { kind: "loading" }
  | { kind: "ok"; voices: VoiceInfo[] }
  | { kind: "failed"; message: string };

/** 录制样本的保存（入库）分档——只挂在 preview 态上。 */
type RecordSaveState =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved"; relative: string; enrollError?: string }
  | { kind: "failed"; title: string; message: string };

/**
 * 录制样本状态机（P-36b/c）：
 * `idle → requesting → recording → preview(save) → saved/failed`，
 * `preview/error → requesting`（重录）；`error` 只由启动失败或空录音进入。
 */
type RecordState =
  | { kind: "idle" }
  | { kind: "requesting" }
  | { kind: "recording"; elapsedSeconds: number }
  | {
      kind: "preview";
      blob: Blob;
      url: string;
      save: RecordSaveState;
      /** ★ P-116：这段录制实际长度（秒）——<10s 不许确认/保存。 */
      durationSeconds: number;
    }
  | { kind: "error"; message: string };

/** 录制中的"波形"占位柱高（px）——静态示意，不读真实电平（不引入 AnalyserNode）。 */
const RECORDING_WAVE_BAR_HEIGHTS = [8, 14, 6, 18, 10, 16, 7, 12] as const;

/** ★ P-116：计时器每多少毫秒走一格（1 秒一格＝界面上看到的 mm:ss）。 */
const RECORD_TICK_INTERVAL_MS = 1000;

/** 四筛选的字段键（次序＝language→accent→gender→age）。 */
const FILTER_KEYS = ["language", "accent", "gender", "age"] as const;
type FilterKey = (typeof FILTER_KEYS)[number];

const FIELD_CLASS = "h-7 rounded-sm border border-border bg-background px-2 text-xs";
const LABEL_CLASS = "text-xs text-muted-foreground";
const SECTION_CLASS = "flex flex-col gap-2 rounded-sm border border-border p-3";
const TEXTAREA_CLASS =
  "resize-none rounded-sm border border-border bg-background px-2 py-1 text-xs leading-snug";

function errorText(error: unknown): string {
  // P-261：已知引擎码/已知原句 → 中文可行动句；未知原因保留原句（不编、不吞）。
  return failureReasonFromError(error);
}

/** P-140：单值路径输入的写回——只在运行环境给了绝对路径时改值（见 `PathPickButton` 头注）。 */
function applyPickedPath(
  selection: PathPickSelection,
  apply: (value: string) => void,
): void {
  const [picked] = selection.paths;
  if (picked !== undefined) apply(picked);
}

/** 筛选选项＝从数据收集＋排序（`Set` → 去空 → `sort`）。 */
function collectFilterOptions(voices: readonly VoiceInfo[], key: FilterKey): string[] {
  const seen = new Set<string>();
  for (const voice of voices) {
    const value = voice[key];
    if (typeof value === "string" && value !== "") seen.add(value);
  }
  return [...seen].sort();
}

/** 复制一颗（`复制`／`已复制` 两词不变；失败不静默——就地回原句）。 */
function CopyButton({
  value,
  testId,
  onResult,
}: {
  value: string;
  testId: string;
  onResult: (message: string | null) => void;
}) {
  const [copied, setCopied] = useState(false);
  const copy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      onResult(null);
    } catch (error) {
      // 剪贴板可能被浏览器策略拒（非安全上下文）——**不许静默**：把原句送回状态行。
      onResult(errorText(error));
    }
  }, [value, onResult]);
  return (
    <button
      type="button"
      data-testid={testId}
      title={VOICE_COPY_HINT}
      // hover 底走 `--secondary` 不走 `--accent`：规则禁止"橙色大面积
      // 底色（按钮/面板/横幅一律不许）"，`--accent`＝橙信号灯；`ui/button.tsx:15-16` 同做法。后续补四签名
      // （同 `ui/button.tsx:32` 家法）：静止底原吃 UA `#f0f0f0`，与 hover `#f2f0f0` 只差 1.0038:1（真机核对）⇒ 悬停反馈等于没有。
      className="flex h-6 shrink-0 cursor-pointer items-center rounded-sm border-0 bg-transparent px-2 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground"
      onClick={() => void copy()}
    >
      {copied ? VOICE_COPIED_LABEL : VOICE_COPY_LABEL}
    </button>
  );
}

/** voice_id 结果行（克隆/设计两节共用；标签与复制按钮照结果卡）。 */
function VoiceIdRow({
  voiceId,
  testId,
  copyTestId,
}: {
  voiceId: string;
  testId: string;
  copyTestId: string;
}) {
  const [copyError, setCopyError] = useState<string | null>(null);
  return (
    <div className="flex flex-col gap-1" data-testid={testId}>
      <span className={LABEL_CLASS}>{VOICE_RESULT_VOICE_ID_LABEL}</span>
      <div className="flex items-center justify-between gap-2 rounded-sm border border-border bg-muted px-2 py-1">
        <span className="flex-1 truncate font-mono text-xs" title={voiceId}>
          {voiceId}
        </span>
        <CopyButton value={voiceId} testId={copyTestId} onResult={setCopyError} />
      </div>
      {copyError !== null && (
        <span className="break-all text-xs text-destructive" role="alert">
          {copyError}
        </span>
      )}
    </div>
  );
}

export function VoicePanel({
  client,
  baseUrl,
  uploadFile,
  convertToWav,
  mode = "manage",
  selectedVoiceId,
  onPickVoice,
  hideTitle = false,
}: VoicePanelProps) {
  const studio = mode === "studio";
  // ── 音色库 ──────────────────────────────────────────────────────────
  const [library, setLibrary] = useState<LibraryState>({ kind: "loading" });
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Record<FilterKey, string>>({
    language: "",
    accent: "",
    gender: "",
    age: "",
  });
  const [libraryNotice, setLibraryNotice] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void client
      .listVoices()
      .then((voices) => {
        if (!cancelled) setLibrary({ kind: "ok", voices });
      })
      .catch((error: unknown) => {
        if (!cancelled) setLibrary({ kind: "failed", message: errorText(error) });
      });
    return () => {
      cancelled = true;
    };
  }, [client]);

  const voices = library.kind === "ok" ? library.voices : [];
  const filterOptions = useMemo(
    () =>
      FILTER_KEYS.map((key, index) => ({
        key,
        label: VOICE_FILTER_LABELS[index],
        options: collectFilterOptions(voices, key),
      })),
    [voices],
  );
  // P-35：筛选项一个可选值都没有 ⇒ 它只会长出一档「全部」，点了不会有任何变化。
  // 数据到手后把这颗控件收掉；加载中/失败时保持现状（数据未到，不能断言"源不提供"）。
  // Why 说明行按实际隐藏项列标签：只缺一个时说"口音/年龄都没有"是假话。
  const visibleFilterOptions =
    library.kind === "ok"
      ? filterOptions.filter((filter) => filter.options.length > 0)
      : filterOptions;
  const hiddenFilterLabels =
    library.kind === "ok"
      ? filterOptions
          .filter((filter) => filter.options.length === 0)
          .map((filter) => filter.label)
      : [];
  const filteredVoices = useMemo(() => {
    let list = voices;
    for (const key of FILTER_KEYS) {
      const value = filters[key];
      if (value !== "") list = list.filter((voice) => voice[key] === value);
    }
    const trimmed = query.trim().toLowerCase();
    if (trimmed !== "") {
      list = list.filter(
        (voice) =>
          voice.name.toLowerCase().includes(trimmed) ||
          voice.voice_id.toLowerCase().includes(trimmed),
      );
    }
    return list;
  }, [voices, filters, query]);

  // 自定义行（输入非空且与目录无精确匹配）。
  const trimmedQuery = query.trim();
  const queryMatchesCatalog = useMemo(() => {
    if (trimmedQuery === "") return true;
    const lowered = trimmedQuery.toLowerCase();
    return voices.some(
      (voice) =>
        voice.voice_id.toLowerCase() === lowered || voice.name.toLowerCase() === lowered,
    );
  }, [voices, trimmedQuery]);
  const showCustomRow = trimmedQuery !== "" && !queryMatchesCatalog;

  // ── 三节表单（共用一套"跑一次"的状态机）────────────────────────────
  const [isolatePath, setIsolatePath] = useState("");
  const [isolateState, setIsolateState] = useState<RunState>({ kind: "idle" });
  const [isolateHint, setIsolateHint] = useState<string | null>(null);

  const [cloneFields, setCloneFields] = useState({
    audioPath: "",
    promptAudioPath: "",
    promptText: "",
    demoText: "",
    demoModel: "",
    needNoiseReduction: false,
    needVolumeNormalization: false,
    aigcWatermark: false,
  });
  const [cloneState, setCloneState] = useState<RunState>({ kind: "idle" });
  const [cloneHint, setCloneHint] = useState<string | null>(null);

  // ── 录制样本（P-36b/c）────────────────────────────────────────────
  const [recordState, setRecordState] = useState<RecordState>({ kind: "idle" });
  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const recordTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  /** ★ P-116：录制秒数的**权威**（state 只负责显示）。`onstop` 与自动停都靠它——
   *  停止那一刻读 state 的闭包会落后一拍，预览需要的时长必须从这里取。 */
  const recordElapsedRef = useRef(0);
  const previewUrlRef = useRef<string | null>(null);
  const mountedRef = useRef(true);

  // Why 兜底自建：ModelsPage 只传 baseUrl；上传口仍复用 `createUploadClient`（不另造协议）。
  const uploadRecording = useMemo(
    () => uploadFile ?? createUploadClient({ baseUrl }).uploadFile,
    [uploadFile, baseUrl],
  );
  const convertRecording = useMemo(
    () => convertToWav ?? convertRecordingToWav,
    [convertToWav],
  );

  function clearRecordTimer(): void {
    if (recordTimerRef.current !== null) {
      clearInterval(recordTimerRef.current);
      recordTimerRef.current = null;
    }
  }

  function releaseRecordStream(): void {
    const stream = streamRef.current;
    streamRef.current = null;
    if (stream !== null) {
      // Why 逐条 stop：getUserMedia 交回的是"设备占用凭证"，不 stop 麦克风指示灯不灭。
      for (const track of stream.getTracks()) track.stop();
    }
  }

  function discardPreviewUrl(): void {
    if (previewUrlRef.current !== null) {
      URL.revokeObjectURL(previewUrlRef.current);
      previewUrlRef.current = null;
    }
  }

  function startRecordTimer(): void {
    clearRecordTimer();
    recordTimerRef.current = setInterval(() => {
      recordElapsedRef.current += 1;
      const elapsed = recordElapsedRef.current;
      // 显示封顶在上限：自动停那一拍之后不会再涨（也不会显示 60 以上的假数）。
      setRecordState((previous) =>
        previous.kind === "recording"
          ? { ...previous, elapsedSeconds: Math.min(elapsed, VOICE_CLONE_RECORD_MAX_SECONDS) }
          : previous,
      );
      // ★ P-116：到 60s 自动停止——与手动「停止」走同一条收尾（onstop 进预览/确认态）。
      // Why 在计时器里停而不是另起 setTimeout：只有一个时间源，重录/卸载只需清一个。
      if (elapsed >= VOICE_CLONE_RECORD_MAX_SECONDS) {
        clearRecordTimer();
        const recorder = recorderRef.current;
        if (recorder !== null && recorder.state !== "inactive") recorder.stop();
      }
    }, RECORD_TICK_INTERVAL_MS);
  }

  // Why 只跑一次：refs 是稳定容器；卸载清理只看它们（不依赖每次渲染的新闭包）。
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearRecordTimer();
      const recorder = recorderRef.current;
      recorderRef.current = null;
      if (recorder !== null) {
        // 卸载后不再收数据/改状态；先摘回调再停，避免 onstop 里 setState。
        recorder.ondataavailable = null;
        recorder.onstop = null;
        if (recorder.state !== "inactive") {
          try {
            recorder.stop();
          } catch {
            // 已停下的 recorder 再 stop 会抛；卸载清理不为它中断。
          }
        }
      }
      releaseRecordStream();
      discardPreviewUrl();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const startRecording = async (): Promise<void> => {
    if (recordState.kind === "requesting" || recordState.kind === "recording") return;
    // 重录：旧预览 URL 立刻回收；若音频路径正是这段录制的产物，一并清掉（手填路径不动）。
    if (recordState.kind === "preview" && recordState.save.kind === "saved") {
      const savedRelative = recordState.save.relative;
      setCloneFields((previous) =>
        previous.audioPath === savedRelative ? { ...previous, audioPath: "" } : previous,
      );
    }
    discardPreviewUrl();
    setRecordState({ kind: "requesting" });

    const mediaDevices = typeof navigator === "undefined" ? undefined : navigator.mediaDevices;
    if (
      mediaDevices === undefined ||
      typeof mediaDevices.getUserMedia !== "function" ||
      typeof MediaRecorder === "undefined"
    ) {
      setRecordState({ kind: "error", message: VOICE_CLONE_RECORD_UNSUPPORTED });
      return;
    }

    let stream: MediaStream;
    try {
      stream = await mediaDevices.getUserMedia({ audio: true });
    } catch (error) {
      if (!mountedRef.current) return;
      setRecordState({ kind: "error", message: voiceRecordingErrorText(error) });
      return;
    }

    if (!mountedRef.current) {
      for (const track of stream.getTracks()) track.stop();
      return;
    }

    let recorder: MediaRecorder;
    try {
      recorder = new MediaRecorder(stream);
    } catch (error) {
      for (const track of stream.getTracks()) track.stop();
      if (mountedRef.current) {
        setRecordState({ kind: "error", message: voiceRecordingErrorText(error) });
      }
      return;
    }

    const chunks: BlobPart[] = [];
    recorder.ondataavailable = (event: BlobEvent) => {
      if (event.data.size > 0) chunks.push(event.data);
    };
    recorder.onstop = () => {
      // Why 在这一跳释放麦克风：用户点「停止」只是让 recorder 收尾，onstop 才是录制真正结束。
      releaseRecordStream();
      clearRecordTimer();
      if (!mountedRef.current) return;
      const blob = new Blob(chunks, {
        type: recorder.mimeType || VOICE_CLONE_RECORD_FALLBACK_MIME,
      });
      if (blob.size === 0) {
        setRecordState({ kind: "error", message: VOICE_CLONE_RECORD_EMPTY });
        return;
      }
      const url = URL.createObjectURL(blob);
      previewUrlRef.current = url;
      // ★ P-116：时长从 ref 取（停止那一拍 state 闭包可能还落后）；<10s 由预览态拦确认。
      setRecordState({
        kind: "preview",
        blob,
        url,
        save: { kind: "idle" },
        durationSeconds: recordElapsedRef.current,
      });
    };
    streamRef.current = stream;
    recorderRef.current = recorder;
    // ★ P-116：新一段录制从 0 起算（重录不继承上一段的时长）。
    recordElapsedRef.current = 0;
    recorder.start();
    setRecordState({ kind: "recording", elapsedSeconds: 0 });
    startRecordTimer();
  };

  const stopRecording = (): void => {
    const recorder = recorderRef.current;
    if (recorder !== null && recorder.state !== "inactive") recorder.stop();
  };

  const confirmRecording = async (): Promise<void> => {
    if (recordState.kind !== "preview") return;
    if (recordState.save.kind === "saving" || recordState.save.kind === "saved") return;
    // ★ P-116：<10s 不许确认/保存。按钮已禁用；这里是第二道闸（防御：程序化点击、
    // 未来别处复用本 handler 都过不去）。
    if (recordState.durationSeconds < VOICE_CLONE_RECORD_MIN_SECONDS) return;
    const { blob, url, durationSeconds } = recordState;
    setRecordState({ kind: "preview", blob, url, save: { kind: "saving" }, durationSeconds });

    // Why 先转 WAV 再上传：云端声音克隆只收 mp3/m4a/wav；解码/编码失败时**不许**退回
    // 上传 webm（那会把服务端拒绝伪装成一次成功入库）。失败保留原录制供重试。
    let wavBlob: Blob;
    try {
      wavBlob = await convertRecording(blob);
    } catch (error) {
      if (!mountedRef.current) return;
      setRecordState({
        kind: "preview",
        blob,
        url,
        durationSeconds,
        save: {
          kind: "failed",
          title: VOICE_CLONE_RECORD_CONVERT_FAILED_TITLE,
          message: errorText(error),
        },
      });
      return;
    }

    try {
      const uploaded = await uploadRecording(
        new File([wavBlob], voiceRecordingFileName(wavBlob, Date.now()), {
          type: VOICE_CLONE_RECORD_WAV_MIME,
        }),
      );
      if (!mountedRef.current) return;
      setCloneFields((previous) => ({ ...previous, audioPath: uploaded.relative }));
      setRecordState({
        kind: "preview",
        blob,
        url,
        durationSeconds,
        save: {
          kind: "saved",
          relative: uploaded.relative,
          ...(uploaded.enrollError === undefined ? {} : { enrollError: uploaded.enrollError }),
        },
      });
    } catch (error) {
      if (!mountedRef.current) return;
      // 失败保留 blob＋url：用户可直接再点「使用这段」重试（会重新转码）。
      setRecordState({
        kind: "preview",
        blob,
        url,
        durationSeconds,
        save: {
          kind: "failed",
          title: VOICE_CLONE_RECORD_SAVE_FAILED_TITLE,
          message: errorText(error),
        },
      });
    }
  };

  const [designPrompt, setDesignPrompt] = useState("");
  const [designPreview, setDesignPreview] = useState("");
  const [designState, setDesignState] = useState<RunState>({ kind: "idle" });
  const [designHint, setDesignHint] = useState<string | null>(null);

  const runIsolate = async () => {
    const trimmed = isolatePath.trim();
    if (trimmed === "") {
      setIsolateHint(VOICE_AUDIO_PATH_REQUIRED);
      return;
    }
    setIsolateHint(null);
    setIsolateState({ kind: "running" });
    try {
      const result = await client.isolateVoice({ audioPath: trimmed });
      setIsolateState({
        kind: "ok",
        message: result.path,
        audioSrc: voiceAudioUrl(result.path, baseUrl),
      });
    } catch (error) {
      setIsolateState({ kind: "failed", message: errorText(error) });
    }
  };

  const runClone = async () => {
    // 录制中/未确认的录制不许提交：否则提交的是上一段路径或一段还没入库的录音。
    if (recordBusy || recordPending) {
      setCloneHint(VOICE_CLONE_RECORD_CONFIRM_REQUIRED);
      return;
    }
    const trimmed = cloneFields.audioPath.trim();
    if (trimmed === "") {
      setCloneHint(VOICE_AUDIO_PATH_REQUIRED);
      return;
    }
    setCloneHint(null);
    setCloneState({ kind: "running" });
    const params: VoiceCloneParams = {
      audioPath: trimmed,
      promptAudioPath: cloneFields.promptAudioPath,
      promptText: cloneFields.promptText,
      demoText: cloneFields.demoText,
      demoModel: cloneFields.demoModel,
      needNoiseReduction: cloneFields.needNoiseReduction,
      needVolumeNormalization: cloneFields.needVolumeNormalization,
      aigcWatermark: cloneFields.aigcWatermark,
    };
    try {
      const result = await client.cloneVoice(params);
      setCloneState({
        kind: "ok",
        message: result.voice_id,
        ...(result.demo_audio === undefined
          ? {}
          : { audioSrc: voiceAudioUrl(result.demo_audio, baseUrl) }),
      });
    } catch (error) {
      setCloneState({ kind: "failed", message: errorText(error) });
    }
  };

  const runDesign = async () => {
    if (designPrompt.trim() === "" || designPreview.trim() === "") {
      // 必填拦截在提交前（与设计流程的第一句一致）。
      setDesignHint(VOICE_DESIGN_MISSING_FIELDS);
      return;
    }
    setDesignHint(null);
    setDesignState({ kind: "running" });
    try {
      const result = await client.designVoice({
        prompt: designPrompt,
        previewText: designPreview,
      });
      setDesignState({
        kind: "ok",
        message: result.voice_id,
        audioSrc: voiceAudioUrl(result.trial_audio_url, baseUrl),
      });
    } catch (error) {
      setDesignState({ kind: "failed", message: errorText(error) });
    }
  };

  const isolateRunning = isolateState.kind === "running";
  const cloneRunning = cloneState.kind === "running";
  const designRunning = designState.kind === "running";

  const recordRequesting = recordState.kind === "requesting";
  const recordCapturing = recordState.kind === "recording";
  const recordSaving = recordState.kind === "preview" && recordState.save.kind === "saving";
  /** 有录制但还没入库成功（含正在保存/保存失败）——提交必须等「使用这段」。 */
  const recordPending = recordState.kind === "preview" && recordState.save.kind !== "saved";
  const recordBusy = recordRequesting || recordCapturing || recordSaving;
  const cloneSubmitDisabled = cloneRunning || recordBusy || recordPending;
  /** ★ P-116：这段录制还没到下限 ⇒ 「使用这段」禁用（只许重录）。 */
  const recordTooShort =
    recordState.kind === "preview" &&
    recordState.durationSeconds < VOICE_CLONE_RECORD_MIN_SECONDS;
  /** ★ P-116：到上限被自动停下的那一段（预览态给一句可见说明）。 */
  const recordAutoStopped =
    recordState.kind === "preview" &&
    recordState.durationSeconds >= VOICE_CLONE_RECORD_MAX_SECONDS;

  return (
    <div
      className={
        studio
          ? // 嵌在音频卡「详细编辑」的滚动区里：不自己再滚一层、不吃 flex-1。
            "flex min-h-0 flex-col gap-4"
          : "flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4"
      }
      data-testid="voice-panel"
      data-voice-panel-mode={mode}
      data-action-ui-id="voice.panel"
    >
      <div className="flex flex-col gap-1">
        {hideTitle ? null : (
          <div className="text-sm font-medium" data-testid="voice-panel-title">
            {VOICE_PANEL_TITLE}
          </div>
        )}
        <div className="text-xs text-muted-foreground" data-testid="voice-panel-subtitle">
          {VOICE_PANEL_SUBTITLE}
        </div>
      </div>

      {/* ── 音色库（本仓面板第一节）── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{VOICE_LIBRARY_SECTION_TITLE}</span>
        <div className="flex items-center gap-2">
          <input
            data-testid="voice-search"
            className={`${FIELD_CLASS} min-w-0 flex-1`}
            placeholder={VOICE_SEARCH_PLACEHOLDER}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          {visibleFilterOptions.map((filter) => (
            <NativeSelect
              key={filter.key}
              data-testid={`voice-filter-${filter.key}`}
              aria-label={filter.label}
              className="h-7 w-24 text-xs"
              value={filters[filter.key]}
              onChange={(event) =>
                setFilters((previous) => ({ ...previous, [filter.key]: event.target.value }))
              }
            >
              <NativeSelectOption value="">{VOICE_FILTER_ALL_LABEL}</NativeSelectOption>
              {filter.options.map((option) => (
                <NativeSelectOption key={option} value={option}>
                  {option}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          ))}
        </div>
        {library.kind === "ok" && hiddenFilterLabels.length > 0 && (
          <div
            className="text-[11px] text-muted-foreground"
            role="status"
            data-testid="voice-filter-unavailable"
          >
            {voiceFilterUnavailableText(hiddenFilterLabels)}
          </div>
        )}

        {library.kind === "loading" && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="voice-library-status">
            {VOICE_LOADING_TEXT}
          </div>
        )}
        {library.kind === "failed" && (
          <div className="flex flex-col gap-1 text-xs" role="alert" data-testid="voice-library-status">
            <span className="font-medium text-destructive">{VOICE_LOAD_FAILED_TITLE}</span>
            <span className="break-all text-muted-foreground">{library.message}</span>
          </div>
        )}
        {library.kind === "ok" && filteredVoices.length === 0 && !showCustomRow && (
          <div className="py-3 text-center text-xs italic text-muted-foreground" data-testid="voice-empty">
            {VOICE_EMPTY_TEXT}
          </div>
        )}
        {library.kind === "ok" && (filteredVoices.length > 0 || showCustomRow) && (
          <ul className="flex max-h-72 flex-col gap-1 overflow-y-auto">
            {filteredVoices.map((voice) => (
              <li
                key={voice.voice_id}
                data-testid="voice-row"
                // hover 底同复制钮：`--secondary`（规则禁橙作大面积底；理由见上面那颗钮）。
                className="flex items-center gap-2 rounded-sm px-1 py-1 text-xs hover:bg-secondary"
              >
                {voice.sample_audio !== undefined && (
                  // 行首那颗播放钮（试听 `sample_audio`）。
                  <audio
                    data-testid="voice-play-sample"
                    className="h-6 w-28"
                    controls
                    preload="metadata"
                    src={voiceAudioUrl(voice.sample_audio, baseUrl)}
                  />
                )}
                <span className="flex-1 truncate" data-testid="voice-row-name">
                  {voice.name}
                </span>
                <span
                  className="max-w-[46%] truncate font-mono text-[11px] text-muted-foreground"
                  data-testid="voice-row-id"
                  title={voice.voice_id}
                >
                  {voice.voice_id}
                </span>
                <span className="flex-none text-[11px] text-muted-foreground">
                  {[voice.language, voice.accent, voice.gender, voice.age]
                    .filter((value) => typeof value === "string" && value !== "")
                    .join(" / ")}
                </span>
                <CopyButton
                  value={voice.voice_id}
                  testId="voice-copy"
                  onResult={setLibraryNotice}
                />
                {/* 音频卡（studio）才有「用这个音色」——资产页（manage）只做管理。 */}
                {studio && typeof onPickVoice === "function" ? (
                  <Button
                    type="button"
                    variant={selectedVoiceId === voice.voice_id ? "default" : "secondary"}
                    size="sm"
                    className="flex-none"
                    data-testid={`voice-pick-${voice.voice_id}`}
                    aria-pressed={selectedVoiceId === voice.voice_id}
                    onClick={() => onPickVoice(voice.voice_id, voice.name)}
                  >
                    {selectedVoiceId === voice.voice_id ? "已选" : "用这个音色"}
                  </Button>
                ) : null}
              </li>
            ))}
            {showCustomRow && (
              <li
                data-testid="voice-custom-row"
                className="flex items-center gap-2 rounded-sm border-t border-border px-1 pt-2 text-xs"
              >
                <span className="flex-1 truncate" title={VOICE_USE_CUSTOM_HINT}>
                  {VOICE_USE_CUSTOM_PREFIX}
                  <span className="font-mono">{trimmedQuery}</span>
                </span>
                <CopyButton
                  value={trimmedQuery}
                  testId="voice-custom-copy"
                  onResult={setLibraryNotice}
                />
              </li>
            )}
          </ul>
        )}
        {libraryNotice !== null && (
          <div className="text-xs" role="alert" data-testid="voice-library-notice">
            {libraryNotice}
          </div>
        )}
      </section>

      {/* ── 人声去噪（本仓面板第三节）── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{VOICE_ISOLATE_LABEL}</span>
        <span className="text-xs text-muted-foreground">{VOICE_ISOLATE_HINT}</span>
        <div className="flex items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className="w-20 flex-none text-xs">{VOICE_AUDIO_PATH_LABEL}</span>
            <input
              data-testid="voice-isolate-path"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              placeholder={VOICE_AUDIO_PATH_PLACEHOLDER}
              value={isolatePath}
              disabled={isolateRunning}
              onChange={(event) => setIsolatePath(event.target.value)}
            />
          </label>
          <PathPickButton
            kind="file"
            accept="audio/*"
            testId="voice-isolate-path-pick"
            disabled={isolateRunning}
            onPicked={(selection) => applyPickedPath(selection, setIsolatePath)}
          />
          <Button
            type="button"
            size="sm"
            className="flex-none"
            data-testid="voice-isolate-run"
            disabled={isolateRunning}
            onClick={() => void runIsolate()}
          >
            {VOICE_ISOLATE_LABEL}
          </Button>
        </div>
        {isolateHint !== null && !isolateRunning && isolateState.kind !== "ok" && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="voice-isolate-status">
            {isolateHint}
          </div>
        )}
        {isolateRunning && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="voice-isolate-status">
            {VOICE_ISOLATE_RUNNING}
          </div>
        )}
        {isolateState.kind === "failed" && (
          <div className="flex flex-col gap-1 text-xs" role="alert" data-testid="voice-isolate-status">
            <span className="font-medium text-destructive">{VOICE_ISOLATE_FAILED_TITLE}</span>
            <span className="break-all text-muted-foreground">{isolateState.message}</span>
          </div>
        )}
        {isolateState.kind === "ok" && (
          <div className="flex flex-col gap-1 text-xs" role="status" data-testid="voice-isolate-status">
            <span className="break-all text-muted-foreground">{isolateState.message}</span>
            {isolateState.audioSrc !== undefined && (
              // 本面无画布落点（成功面不会在画布上长出新音频节点）⇒ 面板内给播放器。
              <audio
                data-testid="voice-isolate-result-audio"
                className="h-7 w-52"
                controls
                preload="metadata"
                src={isolateState.audioSrc}
              />
            )}
          </div>
        )}
        <span className="text-[11px] text-muted-foreground">{VOICE_ISOLATE_OVER_LIMIT}</span>
      </section>

      {/* ── 音色克隆（前端零消费者 —— 本节是本仓自建面，#31）── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{VOICE_CLONE_SECTION_TITLE}</span>

        {/* 录制样本（P-36b/c）：capture → preview → confirm/re-record → save。
            手填音频路径仍是兜底，不被录制流程挤掉。 */}
        <div
          className="flex flex-col gap-2 rounded-sm border border-dashed border-border p-2"
          data-testid="voice-clone-record"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="text-xs font-medium">{VOICE_CLONE_RECORD_TITLE}</span>
            <span className="text-[11px] text-muted-foreground">{VOICE_CLONE_RECORD_HINT}</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {(recordState.kind === "idle" || recordState.kind === "error") && (
              <Button
                type="button"
                size="sm"
                className="flex-none"
                data-testid="voice-clone-record-start"
                disabled={cloneRunning}
                onClick={() => void startRecording()}
              >
                {VOICE_CLONE_RECORD_START_LABEL}
              </Button>
            )}
            {recordRequesting && (
              <span
                className="text-xs text-muted-foreground"
                role="status"
                data-testid="voice-clone-record-status"
              >
                {VOICE_CLONE_RECORD_REQUESTING}
              </span>
            )}
            {recordCapturing && (
              <>
                <Button
                  type="button"
                  size="sm"
                  className="flex-none"
                  data-testid="voice-clone-record-stop"
                  onClick={stopRecording}
                >
                  {VOICE_CLONE_RECORD_STOP_LABEL}
                </Button>
                <span className="flex h-5 items-end gap-0.5" aria-hidden="true">
                  {RECORDING_WAVE_BAR_HEIGHTS.map((height, index) => (
                    <span
                      key={index}
                      className="w-0.5 rounded-full bg-foreground/40"
                      style={{ height: `${height}px` }}
                    />
                  ))}
                </span>
                <span
                  className="text-xs text-muted-foreground"
                  role="status"
                  data-testid="voice-clone-record-status"
                >
                  {VOICE_CLONE_RECORDING_LABEL} {formatRecordingDuration(recordState.elapsedSeconds)}
                  <span className="ml-2" data-testid="voice-clone-record-min-hint">
                    {recordState.elapsedSeconds < VOICE_CLONE_RECORD_MIN_SECONDS
                      ? voiceRecordingShortHint(
                          VOICE_CLONE_RECORD_MIN_SECONDS - recordState.elapsedSeconds,
                        )
                      : VOICE_CLONE_RECORD_READY_HINT}
                  </span>
                </span>
              </>
            )}
            {recordState.kind === "preview" && (
              <>
                <audio
                  data-testid="voice-clone-record-preview"
                  className="h-7 w-52"
                  controls
                  preload="metadata"
                  src={recordState.url}
                />
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="flex-none"
                  data-testid="voice-clone-record-rerecord"
                  disabled={recordSaving || cloneRunning}
                  onClick={() => void startRecording()}
                >
                  {VOICE_CLONE_RECORD_RERECORD_LABEL}
                </Button>
                {recordState.save.kind !== "saved" && (
                  <Button
                    type="button"
                    size="sm"
                    className="flex-none"
                    data-testid="voice-clone-record-use"
                    // ★ P-116：<10s 不许确认/保存（按钮禁用＋下面那行倒计时提示）。
                    disabled={recordSaving || cloneRunning || recordTooShort}
                    onClick={() => void confirmRecording()}
                  >
                    {VOICE_CLONE_RECORD_USE_LABEL}
                  </Button>
                )}
              </>
            )}
          </div>

          {/* ★ P-116：不足下限的可见出口——按钮禁用之外还要说清"还差几秒"。 */}
          {recordState.kind === "preview" && recordTooShort && (
            <div
              className="text-xs text-warning"
              role="status"
              data-testid="voice-clone-record-min-hint"
            >
              {voiceRecordingShortHint(
                VOICE_CLONE_RECORD_MIN_SECONDS - recordState.durationSeconds,
              )}
            </div>
          )}
          {/* ★ P-116：到上限自动停——告诉用户这一停是系统行为，不是故障。 */}
          {recordAutoStopped && (
            <div
              className="text-xs text-muted-foreground"
              role="status"
              data-testid="voice-clone-record-auto-stopped"
            >
              {VOICE_CLONE_RECORD_AUTO_STOPPED}
            </div>
          )}
          {recordState.kind === "error" && (
            <div
              className="text-xs text-destructive"
              role="alert"
              data-testid="voice-clone-record-status"
            >
              {recordState.message}
            </div>
          )}
          {recordState.kind === "preview" && recordState.save.kind === "idle" && (
            <div
              className="text-[11px] text-muted-foreground"
              role="status"
              data-testid="voice-clone-record-confirm"
            >
              {VOICE_CLONE_RECORD_CONFIRM_REQUIRED}
            </div>
          )}
          {recordState.kind === "preview" && recordState.save.kind === "saving" && (
            <div
              className="text-xs text-muted-foreground"
              role="status"
              data-testid="voice-clone-record-status"
            >
              {VOICE_CLONE_RECORD_SAVING}
            </div>
          )}
          {recordState.kind === "preview" && recordState.save.kind === "saved" && (
            <div
              className="flex flex-col gap-1 text-xs text-muted-foreground"
              role="status"
              data-testid="voice-clone-record-status"
            >
              <span>
                {VOICE_CLONE_RECORD_SAVED}：
                <span className="break-all font-mono">{recordState.save.relative}</span>
              </span>
              {recordState.save.enrollError !== undefined && (
                <span className="break-all text-destructive" role="alert">
                  {VOICE_CLONE_RECORD_ENROLL_FAILED_PREFIX}
                  {/* P-261：入册失败原因也过同一张表（已知原句 → 中文；未知保留原句）。 */}
                  {failureReasonCopy({ message: recordState.save.enrollError })}
                </span>
              )}
            </div>
          )}
          {recordState.kind === "preview" && recordState.save.kind === "failed" && (
            <div
              className="flex flex-col gap-1 text-xs"
              role="alert"
              data-testid="voice-clone-record-status"
            >
              <span className="font-medium text-destructive">{recordState.save.title}</span>
              <span className="break-all text-muted-foreground">{recordState.save.message}</span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className="w-20 flex-none text-xs">{VOICE_AUDIO_PATH_LABEL}</span>
            <input
              data-testid="voice-clone-audio"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              placeholder={VOICE_AUDIO_PATH_PLACEHOLDER}
              value={cloneFields.audioPath}
              disabled={cloneRunning}
              onChange={(event) =>
                setCloneFields((previous) => ({ ...previous, audioPath: event.target.value }))
              }
            />
          </label>
          <PathPickButton
            kind="file"
            accept="audio/*"
            testId="voice-clone-audio-pick"
            disabled={cloneRunning}
            onPicked={(selection) =>
              applyPickedPath(selection, (value) =>
                setCloneFields((previous) => ({ ...previous, audioPath: value })),
              )
            }
          />
          <Button
            type="button"
            size="sm"
            className="flex-none"
            data-testid="voice-clone-run"
            disabled={cloneSubmitDisabled}
            onClick={() => void runClone()}
          >
            {VOICE_CLONE_ACTION_LABEL}
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className="w-20 flex-none text-xs">{VOICE_CLONE_PROMPT_AUDIO_LABEL}</span>
            <input
              data-testid="voice-clone-prompt-audio"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              placeholder={VOICE_AUDIO_PATH_PLACEHOLDER}
              value={cloneFields.promptAudioPath}
              disabled={cloneRunning}
              onChange={(event) =>
                setCloneFields((previous) => ({ ...previous, promptAudioPath: event.target.value }))
              }
            />
          </label>
          <PathPickButton
            kind="file"
            accept="audio/*"
            testId="voice-clone-prompt-audio-pick"
            disabled={cloneRunning}
            onPicked={(selection) =>
              applyPickedPath(selection, (value) =>
                setCloneFields((previous) => ({ ...previous, promptAudioPath: value })),
              )
            }
          />
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className="w-20 flex-none text-xs">{VOICE_CLONE_PROMPT_TEXT_LABEL}</span>
            <input
              data-testid="voice-clone-prompt-text"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              value={cloneFields.promptText}
              disabled={cloneRunning}
              onChange={(event) =>
                setCloneFields((previous) => ({ ...previous, promptText: event.target.value }))
              }
            />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className="w-20 flex-none text-xs">{VOICE_CLONE_DEMO_TEXT_LABEL}</span>
            <input
              data-testid="voice-clone-demo-text"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              value={cloneFields.demoText}
              disabled={cloneRunning}
              onChange={(event) =>
                setCloneFields((previous) => ({ ...previous, demoText: event.target.value }))
              }
            />
          </label>
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className="w-20 flex-none text-xs">{VOICE_CLONE_DEMO_MODEL_LABEL}</span>
            <input
              data-testid="voice-clone-demo-model"
              className={`${FIELD_CLASS} min-w-0 flex-1`}
              placeholder={VOICE_CLONE_DEMO_MODEL_PLACEHOLDER}
              value={cloneFields.demoModel}
              disabled={cloneRunning}
              onChange={(event) =>
                setCloneFields((previous) => ({ ...previous, demoModel: event.target.value }))
              }
            />
          </label>
        </div>
        <div className="flex items-center gap-4">
          {(
            [
              ["needNoiseReduction", "voice-clone-noise"],
              ["needVolumeNormalization", "voice-clone-volume"],
              ["aigcWatermark", "voice-clone-watermark"],
            ] as const
          ).map(([field, testId], index) => (
            <label key={field} className="flex items-center gap-1.5 text-xs">
              <input
                type="checkbox"
                data-testid={testId}
                className="size-3.5 accent-foreground"
                checked={cloneFields[field]}
                disabled={cloneRunning}
                onChange={(event) =>
                  setCloneFields((previous) => ({ ...previous, [field]: event.target.checked }))
                }
              />
              {VOICE_CLONE_FIELD_HINTS[index]}
            </label>
          ))}
        </div>
        {cloneHint !== null && !cloneRunning && cloneState.kind === "idle" && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="voice-clone-status">
            {cloneHint}
          </div>
        )}
        {cloneRunning && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="voice-clone-status">
            {VOICE_CLONE_RUNNING}
          </div>
        )}
        {cloneState.kind === "failed" && (
          <div className="flex flex-col gap-1 text-xs" role="alert" data-testid="voice-clone-status">
            <span className="font-medium text-destructive">{VOICE_CLONE_FAILED_TITLE}</span>
            <span className="break-all text-muted-foreground">{cloneState.message}</span>
          </div>
        )}
        {cloneState.kind === "ok" && (
          <div className="flex flex-col gap-1" data-testid="voice-clone-result">
            <VoiceIdRow
              voiceId={cloneState.message}
              testId="voice-clone-result-id"
              copyTestId="voice-clone-copy"
            />
            {cloneState.audioSrc !== undefined && (
              <div className="flex items-center gap-2 text-xs">
                <span className={LABEL_CLASS}>{VOICE_RESULT_AUDIO_LABEL}</span>
                <audio
                  className="h-7 w-52"
                  controls
                  preload="metadata"
                  src={cloneState.audioSrc}
                />
              </div>
            )}
            <span className="text-xs text-muted-foreground">{VOICE_CLONE_USAGE_HINT}</span>
          </div>
        )}
      </section>

      {/* ── 音色设计（本仓面板第四节）──
          ★ 资产页（manage）**只做管理**，不画生成式入口；
          音频卡（studio）才是音色业务面 —— 同一组件两种形态，不复制第二套。 */}
      {studio ? (
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{VOICE_DESIGN_SECTION_TITLE}</span>
        <div className="flex flex-col gap-1">
          <span className="text-xs">{VOICE_DESIGN_DESCRIPTION_LABEL}</span>
          <textarea
            data-testid="voice-design-prompt"
            className={TEXTAREA_CLASS}
            rows={2}
            placeholder={VOICE_DESIGN_DESCRIPTION_PLACEHOLDER}
            value={designPrompt}
            disabled={designRunning}
            onChange={(event) => setDesignPrompt(event.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1">
          <span className="text-xs">{VOICE_DESIGN_TRIAL_TEXT_LABEL}</span>
          <textarea
            data-testid="voice-design-preview"
            className={TEXTAREA_CLASS}
            rows={2}
            placeholder={VOICE_DESIGN_TRIAL_TEXT_PLACEHOLDER}
            value={designPreview}
            disabled={designRunning}
            onChange={(event) => setDesignPreview(event.target.value)}
          />
        </div>
        <div className="flex items-center justify-between">
          <span className="text-[11px] text-muted-foreground">{VOICE_DESIGN_MISSING_FIELDS}</span>
          <Button
            type="button"
            size="sm"
            data-testid="voice-design-run"
            disabled={designRunning}
            onClick={() => void runDesign()}
          >
            {VOICE_DESIGN_ACTION_LABEL}
          </Button>
        </div>
        {designHint !== null && !designRunning && designState.kind === "idle" && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="voice-design-status">
            {designHint}
          </div>
        )}
        {designRunning && (
          <div className="text-xs text-muted-foreground" role="status" data-testid="voice-design-status">
            {VOICE_DESIGN_RUNNING}
          </div>
        )}
        {designState.kind === "failed" && (
          <div className="flex flex-col gap-1 text-xs" role="alert" data-testid="voice-design-status">
            <span className="font-medium text-destructive">{VOICE_DESIGN_FAILED_TITLE}</span>
            <span className="break-all text-muted-foreground">{designState.message}</span>
          </div>
        )}
        {designState.kind === "ok" && (
          <div className="flex flex-col gap-1" data-testid="voice-design-result">
            <VoiceIdRow
              voiceId={designState.message}
              testId="voice-design-result-id"
              copyTestId="voice-design-copy"
            />
            {designState.audioSrc !== undefined && (
              <div className="flex items-center gap-2 text-xs">
                <span className={LABEL_CLASS}>{VOICE_RESULT_AUDIO_LABEL}</span>
                <audio
                  data-testid="voice-design-result-audio"
                  className="h-7 w-52"
                  controls
                  preload="metadata"
                  src={designState.audioSrc}
                />
              </div>
            )}
            {/* 设计出的音色直接给本卡用（studio 才有 onPickVoice）。 */}
            {typeof onPickVoice === "function" ? (
              <Button
                type="button"
                variant={selectedVoiceId === designState.message ? "default" : "secondary"}
                size="sm"
                className="self-start"
                data-testid="voice-design-use"
                aria-pressed={selectedVoiceId === designState.message}
                onClick={() => onPickVoice(designState.message, "设计音色")}
              >
                {selectedVoiceId === designState.message ? "已选" : "用这个音色"}
              </Button>
            ) : null}
          </div>
        )}
      </section>
      ) : null}
    </div>
  );
}
