/** 成片台下半 · 二次加工五卡。
 *
 * ## ★ P-304：本文件**已无生产挂载者**
 *
 * 「看任务进度没有问题，但是二次加工，应该在画布中进行」
 * ⇒ 成片台只留生成观测（`OutputsPage` 已摘掉本文件），二次加工迁回画布：
 * 抽音/转写＝视频卡按钮（本来就有）；拼接/合成音视频/对口型＝视频卡的**连线加工**
 * （`edit/connectOps.ts`，对口型提示词在 `edit/LipSyncDialog.tsx`，P-318 三条随迁）。
 * 本文件保留的原因：`pathPicking.p140*.test.tsx` 仍直接渲染它做路径选择契约；
 * 删件（连同那两份用例的重写）属后续一项，记录在 P-304 的未闭合项里。
 * 下面这段是改版前的历史说明，读它前先读本节。
 *
 * ## 为什么重写成卡
 *
 * 「二次加工 从 UI 上只能看到文件选择，第一反应不知道这里是对素材的再次加工」。
 * 旧面板第一眼是一串路径输入框，动作没有主语。改版照计划第 5.2 节／第 6 节：
 *
 * - 五张卡：拼接视频 / 合成音视频 / 抽出音轨 / 转写文本 / 对口型；
 * - 每张＝图标 + 动词标题 + 一句“把 X 变成 Y” + **素材槽** + 动词主按钮 + 出料行；
 * - 输入一律以槽位示人（视频首帧缩略图 / 音频波形 + 文件名 + 类型角标），
 *   路径退到槽下的“路径”高级区（**默认收起**），但输入框可编辑、手打一直可用
 *   （P-140 契约 3；P-178 的反面教材是只读）。
 *
 * ## 五个口的落点（计划第 2.2 节）
 *
 * | 卡 | 本仓的取舍 |
 * |---|---|
 * | 抽音 | “一键即发 + 失败报错文本”；页面卡形态自定 |
 * | 转写 | 用卡骨架＋素材槽；产出落纯文本 |
 * | 拼接/合音/对口型 | 按 G 节自定卡形态 |
 *
 * ## 三条共同口径（照 B14）
 *
 * - 前端只拦“必填为空”（拼接多拦“至少两条”），其余交服务端；
 * - 失败面两档：抛出来的走 `role=alert`；**in-band 的**（抽音 201 + `ok:false`）
 *   是返回值，也要当失败亮出来；
 * - 成功结果保留到下次提交（计划第 8 节）；不造假进度/耗时。
 *
 * ## P-318 对口型提示词——两遍自查
 *
 * **第一遍**：只在对口型卡「文件名」下面加一行「标签＋控件」——11px muted label
 * ＋ 2 行 Textarea（min 52px、4px 圆角、占位「描述口型或表演要求，留空用默认」）。
 * 不与另四卡抢视觉：不加图标、不加说明段。
 * **第二遍（反 AI 味自检）**：①不引入新色/新动效，主按钮仍是唯一墨黑实心；
 * ②"留空＝默认"写在占位里，不另加一行说明；③窄屏 375 下与文件名同列，
 * `min-w-0`＋`box-border` 保证框体不撑出卡片（真机截图 05）。
 */

import { useRef, useState } from "react";
import { AudioLines, Languages, Link, Mic, Scissors } from "lucide-react";

import { MediaSlot } from "../components/media-slot/MediaSlot";
import { PathPickButton, type PathPickSelection } from "../components/path-pick-button";
import { failureReasonFromError } from "../canvas/errorCopy";
// P-267：显存提示只做展示（判据/文案来自后端 `GET /api/environment`）。
import { useEnvironmentReport } from "../environment/environmentReport";
import { VramHint } from "../environment/VramHint";
import { Button } from "../components/ui/button";
import { NativeSelect, NativeSelectOption } from "../components/ui/native-select";
import { Textarea } from "../components/ui/textarea";
import { MediaEditApiError, type MediaEditClient } from "./mediaEditApi";
import { MediaEditOperationCard, MediaEditOutputRow } from "./MediaEditOperationCard";
import {
  ASR_TEXT_LANGUAGES,
  ASR_TEXT_LANGUAGE_LABELS,
  DEFAULT_ASR_TEXT_LANGUAGE,
  DEFAULT_SCALE_MODE,
  MEDIA_EDIT_ASR_LANGUAGE_LABEL,
  MEDIA_EDIT_ASR_SUBMIT_LABEL,
  MEDIA_EDIT_ASR_TEXT_DESCRIPTION,
  MEDIA_EDIT_ASR_TEXT_SECTION_TITLE,
  MEDIA_EDIT_CONCAT_DESCRIPTION,
  MEDIA_EDIT_CONCAT_NEEDS_TWO,
  MEDIA_EDIT_CONCAT_SECTION_TITLE,
  MEDIA_EDIT_CONCAT_SUBMIT_LABEL,
  MEDIA_EDIT_EMBED_DESCRIPTION,
  MEDIA_EDIT_EMBED_SECTION_TITLE,
  MEDIA_EDIT_EMBED_SUBMIT_LABEL,
  MEDIA_EDIT_EXTRACT_DESCRIPTION,
  MEDIA_EDIT_EXTRACT_SECTION_TITLE,
  MEDIA_EDIT_EXTRACT_SUBMIT_LABEL,
  MEDIA_EDIT_FAILED_PREFIX,
  MEDIA_EDIT_FILENAME_LABEL,
  MEDIA_EDIT_FILENAME_OPTIONAL_PLACEHOLDER,
  MEDIA_EDIT_FILENAME_REQUIRED_LABEL,
  MEDIA_EDIT_LIPSYNC_DESCRIPTION,
  MEDIA_EDIT_LIPSYNC_PROMPT_LABEL,
  MEDIA_EDIT_LIPSYNC_PROMPT_PLACEHOLDER,
  MEDIA_EDIT_LIPSYNC_SECTION_TITLE,
  MEDIA_EDIT_LIPSYNC_SUBMIT_LABEL,
  LIP_SYNC_CLOUD_ONLY_CODE,
  MEDIA_EDIT_PANEL_SUBTITLE,
  MEDIA_EDIT_PANEL_TITLE,
  MEDIA_EDIT_PATHS_LABEL,
  MEDIA_EDIT_REPLACE_LABEL,
  MEDIA_EDIT_REQUIRED_EMPTY,
  MEDIA_EDIT_RUNNING_LABEL,
  MEDIA_EDIT_SCALE_MODE_LABEL,
  SCALE_MODE_OPTIONS,
  appendMediaPaths,
  defaultExtractAudioFilename,
  defaultLipSyncFilename,
  moveMediaPathAt,
  removeMediaPathAt,
  replaceMediaPathAt,
  splitMediaPaths,
  type AsrTextLanguage,
  type ScaleModeOption,
} from "./mediaEditOps";

export interface MediaEditPanelProps {
  client: MediaEditClient;
}

const FIELD_CLASS =
  "h-7 w-full rounded-sm border border-border bg-background px-2 text-xs focus:border-ring focus:outline-none focus-visible:ring-1 focus-visible:ring-ring";
const LABEL_CLASS = "text-[11px] leading-none text-muted-foreground";
const NOTE_CLASS = "text-[11px] leading-[1.5] text-muted-foreground";

/** 失败原因上屏（P-261）：已知引擎码/已知报错 → 中文可行动句；未知原因保留报错文本
 *  （新引擎码前端不认识，不等于可以把它吞成一句通用话）。 */
function errorText(error: unknown): string {
  return failureReasonFromError(error);
}

/** 一节的发送态（重入闸走 ref：同一拍连点两下时 state 还是旧值）。 */
type ActionOutcome =
  | { readonly kind: "path"; readonly path: string }
  | { readonly kind: "text"; readonly text: string };

function useSectionAction() {
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<ActionOutcome | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inflight = useRef(false);

  const run = async (action: () => Promise<ActionOutcome>): Promise<void> => {
    if (inflight.current) return;
    inflight.current = true;
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      setResult(await action());
    } catch (caught: unknown) {
      setError(`${MEDIA_EDIT_FAILED_PREFIX}：${errorText(caught)}`);
    } finally {
      inflight.current = false;
      setRunning(false);
    }
  };

  /** 出口只拦“必填为空”这一类（本地判词走同一条失败行，也是 role=alert）。 */
  const reject = (message: string): void => {
    setError(`${MEDIA_EDIT_FAILED_PREFIX}：${message}`);
    setResult(null);
  };

  return { running, result, error, run, reject };
}

function resultPath(result: ActionOutcome | null): string | null {
  return result?.kind === "path" ? result.path : null;
}

function resultText(result: ActionOutcome | null): string | null {
  return result?.kind === "text" ? result.text : null;
}

/** P-140：单值路径的写回——只在运行环境给了绝对路径时改值（见 `PathPickButton` 头注）。 */
function applyPickedPath(
  selection: PathPickSelection,
  apply: (value: string) => void,
): void {
  const [picked] = selection.paths;
  if (picked !== undefined) apply(picked);
}

export function MediaEditPanel({ client }: MediaEditPanelProps) {
  // P-267：面板入口的显存提示（同一份环境报告；ok=false 才显示后端 hint）。
  const environmentReport = useEnvironmentReport();
  // ── 拼接视频 ─────────────────────────────────────────────────────
  const concat = useSectionAction();
  const [concatPathText, setConcatPathText] = useState("");
  const [concatFilename, setConcatFilename] = useState("");
  const [concatScale, setConcatScale] = useState<ScaleModeOption>(DEFAULT_SCALE_MODE);
  const concatPaths = splitMediaPaths(concatPathText);

  const appendConcatPicked = (selection: PathPickSelection): void => {
    setConcatPathText((current) => appendMediaPaths(current, selection.paths));
  };

  const submitConcat = (): void => {
    const paths = splitMediaPaths(concatPathText);
    if (paths.length < 2) {
      concat.reject(MEDIA_EDIT_CONCAT_NEEDS_TWO);
      return;
    }
    void concat.run(async () => {
      const result = await client.concatenateVideos({
        video_paths: paths,
        ...(concatFilename.trim() === "" ? {} : { filename: concatFilename.trim() }),
        scale_mode: concatScale,
      });
      return { kind: "path", path: result.path };
    });
  };

  // ── 合成音视频 ───────────────────────────────────────────────────
  const embed = useSectionAction();
  const [embedVideo, setEmbedVideo] = useState("");
  const [embedAudio, setEmbedAudio] = useState("");
  const [embedFilename, setEmbedFilename] = useState("");
  const [embedReplace, setEmbedReplace] = useState(false);

  const submitEmbed = (): void => {
    const video = embedVideo.trim();
    const audio = embedAudio.trim();
    const filename = embedFilename.trim();
    if (video === "" || audio === "" || filename === "") {
      embed.reject(MEDIA_EDIT_REQUIRED_EMPTY);
      return;
    }
    void embed.run(async () => {
      const result = await client.embedAudio({
        video_path: video,
        audio_path: audio,
        filename,
        replace: embedReplace,
      });
      return { kind: "path", path: result.path };
    });
  };

  // ── 抽出音轨 ─────────────────────────────────────────────────────
  const extract = useSectionAction();
  const [extractVideo, setExtractVideo] = useState("");

  const submitExtract = (): void => {
    const video = extractVideo.trim();
    if (video === "") {
      extract.reject(MEDIA_EDIT_REQUIRED_EMPTY);
      return;
    }
    void extract.run(async () => {
      const result = await client.extractAudio({
        video_path: video,
        filename: defaultExtractAudioFilename(video),
      });
      // F-03 的失败是 201 + `{ok:false,error}`（in-band），不是异常。
      if (!result.ok) throw new Error(result.error);
      return { kind: "path", path: result.path };
    });
  };

  // ── 转写文本（F-05，不落盘、回 text）────────────────────────────
  const asr = useSectionAction();
  const [asrAudio, setAsrAudio] = useState("");
  const [asrLanguage, setAsrLanguage] = useState<AsrTextLanguage>(DEFAULT_ASR_TEXT_LANGUAGE);

  const submitAsr = (): void => {
    const audio = asrAudio.trim();
    if (audio === "") {
      asr.reject(MEDIA_EDIT_REQUIRED_EMPTY);
      return;
    }
    void asr.run(async () => {
      const result = await client.asr({ audio_path: audio, language: asrLanguage });
      return { kind: "text", text: result.text };
    });
  };

  // ── 对口型 ───────────────────────────────────────────────────────
  const lipSync = useSectionAction();
  const [lipVideo, setLipVideo] = useState("");
  const [lipAudio, setLipAudio] = useState("");
  const [lipFilename, setLipFilename] = useState("");
  // P-318：口型/表演指令（`h3_lipsync` 货单的 `prompt`）；留空不带键。
  const [lipPrompt, setLipPrompt] = useState("");
  // 本地轨缺能力：只按后端 code 认出这一格；用户句直接用响应体 message（唯一出处）。
  const [lipCloudMessage, setLipCloudMessage] = useState<string | null>(null);

  const submitLipSync = (): void => {
    // 每次点击先清旧提示；下面按 code 决定是否重新亮起。
    setLipCloudMessage(null);
    const video = lipVideo.trim();
    const audio = lipAudio.trim();
    if (video === "" || audio === "") {
      lipSync.reject(MEDIA_EDIT_REQUIRED_EMPTY);
      return;
    }
    // W-300 方案②：filename 留空 ⇒ 前端补「源名＋时间戳」的默认名。
    const filename = lipFilename.trim() === "" ? defaultLipSyncFilename(video) : lipFilename.trim();
    // P-318：提示词留空**不带这个键**（旧四格请求一字不动）。
    const prompt = lipPrompt.trim();
    void lipSync.run(async () => {
      try {
        const result = await client.lipSync({
          video_path: video,
          audio_path: audio,
          filename,
          ...(prompt === "" ? {} : { prompt }),
        });
        return { kind: "path", path: result.path };
      } catch (error) {
        if (error instanceof MediaEditApiError && error.code === LIP_SYNC_CLOUD_ONLY_CODE) {
          setLipCloudMessage(error.message);
          // 空路径＝不让通用成功行出现；专用通知行由下面 output 分支渲染。
          return { kind: "path", path: "" };
        }
        throw error;
      }
    });
  };

  return (
    <div className="flex flex-col gap-4 p-4 pb-8" data-testid="media-edit-panel">
      <div className="flex flex-col gap-1">
        <h2 className="font-sans text-[13px] font-medium text-foreground">
          {MEDIA_EDIT_PANEL_TITLE}
        </h2>
        <p className={NOTE_CLASS}>{MEDIA_EDIT_PANEL_SUBTITLE}</p>
      </div>

      <VramHint report={environmentReport} />

      <div className="grid grid-cols-1 items-start gap-3 lg:grid-cols-12">
        {/* ── 拼接视频（7 列）────────────────────────────────────── */}
        <MediaEditOperationCard
          className="lg:col-span-7"
          title={MEDIA_EDIT_CONCAT_SECTION_TITLE}
          description={MEDIA_EDIT_CONCAT_DESCRIPTION}
          icon={Scissors}
          testId="media-edit-card-concat"
          footer={
            <Button
              type="button"
              size="sm"
              data-testid="media-edit-submit-concat"
              disabled={concat.running}
              onClick={submitConcat}
            >
              {concat.running ? MEDIA_EDIT_RUNNING_LABEL : MEDIA_EDIT_CONCAT_SUBMIT_LABEL}
            </Button>
          }
          output={
            <MediaEditOutputRow
              testId="media-edit-status-concat"
              error={concat.error}
              path={resultPath(concat.result)}
              kind="video"
            />
          }
        >
          {concatPaths.length === 0 ? (
            <div className="flex min-h-[72px] flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border bg-background/40 px-3 py-3 text-center">
              <Scissors aria-hidden="true" className="size-4 text-muted-foreground" />
              <span className={NOTE_CLASS}>还没有素材，先添加第一段视频。</span>
              <PathPickButton
                kind="file"
                multiple
                accept="video/*"
                testId="media-edit-concat-paths-pick"
                disabled={concat.running}
                onPicked={appendConcatPicked}
              />
            </div>
          ) : (
            <>
              {concatPaths.map((path, index) => (
                <MediaSlot
                  key={`${path}\u0000${index}`}
                  kind="video"
                  path={path}
                  label="视频"
                  testId={`media-edit-concat-path-${index}`}
                  pickTestId={`media-edit-concat-path-${index}-pick`}
                  disabled={concat.running}
                  onPathChange={(next) =>
                    setConcatPathText((current) =>
                      replaceMediaPathAt(current, index, next),
                    )
                  }
                  onPicked={(selection) =>
                    applyPickedPath(selection, (picked) =>
                      setConcatPathText((current) =>
                        replaceMediaPathAt(current, index, picked),
                      ),
                    )
                  }
                  onRemove={() =>
                    setConcatPathText((current) => removeMediaPathAt(current, index))
                  }
                  onMoveUp={
                    index === 0
                      ? undefined
                      : () =>
                          setConcatPathText((current) =>
                            moveMediaPathAt(current, index, -1),
                          )
                  }
                  onMoveDown={
                    index === concatPaths.length - 1
                      ? undefined
                      : () =>
                          setConcatPathText((current) =>
                            moveMediaPathAt(current, index, 1),
                          )
                  }
                  canMoveUp={index > 0}
                  canMoveDown={index < concatPaths.length - 1}
                />
              ))}
              <div className="flex flex-wrap items-center gap-2">
                <span className={NOTE_CLASS}>添加一段：</span>
                <PathPickButton
                  kind="file"
                  multiple
                  accept="video/*"
                  testId="media-edit-concat-paths-pick"
                  disabled={concat.running}
                  onPicked={appendConcatPicked}
                />
                <span className={NOTE_CLASS}>按选择顺序拼接；用上移/下移改顺序。</span>
              </div>
            </>
          )}

          <details className="rounded-md border border-border/70 bg-background/30 px-2 py-1">
            <summary className="cursor-pointer select-none text-[10px] leading-none text-muted-foreground">
              路径
            </summary>
            <div className="mt-1.5 flex flex-col gap-1">
              <label className="text-[10px] leading-none text-muted-foreground" htmlFor="media-edit-concat-paths">
                {MEDIA_EDIT_PATHS_LABEL}
              </label>
              <textarea
                id="media-edit-concat-paths"
                className="min-h-[56px] w-full resize-y rounded-sm border border-input bg-background px-1.5 py-1 font-mono text-[10px] text-foreground focus:border-ring focus:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
                data-testid="media-edit-concat-paths"
                value={concatPathText}
                disabled={concat.running}
                onChange={(event) => setConcatPathText(event.target.value)}
              />
            </div>
          </details>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="flex min-w-0 flex-col gap-1">
              <label className={LABEL_CLASS} htmlFor="media-edit-concat-scale">
                {MEDIA_EDIT_SCALE_MODE_LABEL}
              </label>
              <div className="min-w-0 [&>div]:w-full">
                <NativeSelect
                  id="media-edit-concat-scale"
                  className={FIELD_CLASS}
                  data-testid="media-edit-concat-scale"
                  value={concatScale}
                  onChange={(event) => setConcatScale(event.target.value as ScaleModeOption)}
                >
                  {SCALE_MODE_OPTIONS.map((mode) => (
                    <NativeSelectOption key={mode} value={mode}>
                      {mode}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </div>
            </div>
            <div className="flex min-w-0 flex-col gap-1">
              <label className={LABEL_CLASS} htmlFor="media-edit-concat-filename">
                {MEDIA_EDIT_FILENAME_LABEL}
              </label>
              <input
                id="media-edit-concat-filename"
                className={FIELD_CLASS}
                data-testid="media-edit-concat-filename"
                value={concatFilename}
                onChange={(event) => setConcatFilename(event.target.value)}
              />
            </div>
          </div>
        </MediaEditOperationCard>

        {/* ── 合成音视频（5 列）──────────────────────────────────── */}
        <MediaEditOperationCard
          className="lg:col-span-5"
          title={MEDIA_EDIT_EMBED_SECTION_TITLE}
          description={MEDIA_EDIT_EMBED_DESCRIPTION}
          icon={Link}
          testId="media-edit-card-embed"
          footer={
            <Button
              type="button"
              size="sm"
              data-testid="media-edit-submit-embed"
              disabled={embed.running}
              onClick={submitEmbed}
            >
              {embed.running ? MEDIA_EDIT_RUNNING_LABEL : MEDIA_EDIT_EMBED_SUBMIT_LABEL}
            </Button>
          }
          output={
            <MediaEditOutputRow
              testId="media-edit-status-embed"
              error={embed.error}
              path={resultPath(embed.result)}
              kind="video"
            />
          }
        >
          <MediaSlot
            kind="video"
            path={embedVideo}
            label="视频"
            testId="media-edit-embed-video"
            pickTestId="media-edit-embed-video-pick"
            disabled={embed.running}
            onPathChange={setEmbedVideo}
            onPicked={(selection) => applyPickedPath(selection, setEmbedVideo)}
          />
          <MediaSlot
            kind="audio"
            path={embedAudio}
            label="音频"
            testId="media-edit-embed-audio"
            pickTestId="media-edit-embed-audio-pick"
            disabled={embed.running}
            onPathChange={setEmbedAudio}
            onPicked={(selection) => applyPickedPath(selection, setEmbedAudio)}
          />
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="flex min-w-0 flex-col gap-1">
              <label className={LABEL_CLASS} htmlFor="media-edit-embed-filename">
                {MEDIA_EDIT_FILENAME_REQUIRED_LABEL}
              </label>
              <input
                id="media-edit-embed-filename"
                className={FIELD_CLASS}
                data-testid="media-edit-embed-filename"
                value={embedFilename}
                onChange={(event) => setEmbedFilename(event.target.value)}
              />
            </div>
            <label
              className="flex items-center gap-1.5 self-end pb-1 text-[11px] leading-[1.4] text-muted-foreground"
              htmlFor="media-edit-embed-replace"
            >
              <input
                id="media-edit-embed-replace"
                type="checkbox"
                data-testid="media-edit-embed-replace"
                checked={embedReplace}
                onChange={(event) => setEmbedReplace(event.target.checked)}
              />
              {MEDIA_EDIT_REPLACE_LABEL}
            </label>
          </div>
        </MediaEditOperationCard>

        {/* ── 抽出音轨（4 列）────────────────────────────────────── */}
        <MediaEditOperationCard
          className="lg:col-span-4"
          title={MEDIA_EDIT_EXTRACT_SECTION_TITLE}
          description={MEDIA_EDIT_EXTRACT_DESCRIPTION}
          icon={AudioLines}
          testId="media-edit-card-extract"
          footer={
            <Button
              type="button"
              size="sm"
              data-testid="media-edit-submit-extract"
              disabled={extract.running}
              onClick={submitExtract}
            >
              {extract.running ? MEDIA_EDIT_RUNNING_LABEL : MEDIA_EDIT_EXTRACT_SUBMIT_LABEL}
            </Button>
          }
          output={
            <MediaEditOutputRow
              testId="media-edit-status-extract"
              error={extract.error}
              path={resultPath(extract.result)}
              kind="audio"
            />
          }
        >
          <MediaSlot
            kind="video"
            path={extractVideo}
            label="视频"
            testId="media-edit-extract-video"
            pickTestId="media-edit-extract-video-pick"
            disabled={extract.running}
            onPathChange={setExtractVideo}
            onPicked={(selection) => applyPickedPath(selection, setExtractVideo)}
          />
          <span className={NOTE_CLASS}>产物文件名默认取「源名-audio」。</span>
        </MediaEditOperationCard>

        {/* ── 转写文本（4 列）────────────────────────────────────── */}
        <MediaEditOperationCard
          className="lg:col-span-4"
          title={MEDIA_EDIT_ASR_TEXT_SECTION_TITLE}
          description={MEDIA_EDIT_ASR_TEXT_DESCRIPTION}
          icon={Languages}
          testId="media-edit-card-asr"
          footer={
            <Button
              type="button"
              size="sm"
              data-testid="media-edit-submit-asr"
              disabled={asr.running}
              onClick={submitAsr}
            >
              {asr.running ? MEDIA_EDIT_RUNNING_LABEL : MEDIA_EDIT_ASR_SUBMIT_LABEL}
            </Button>
          }
          output={
            <MediaEditOutputRow
              testId="media-edit-status-asr"
              error={asr.error}
              text={resultText(asr.result)}
            />
          }
        >
          <MediaSlot
            kind="audio"
            path={asrAudio}
            label="音频"
            testId="media-edit-asr-audio"
            pickTestId="media-edit-asr-audio-pick"
            disabled={asr.running}
            onPathChange={setAsrAudio}
            onPicked={(selection) => applyPickedPath(selection, setAsrAudio)}
          />
          <div className="flex min-w-0 flex-col gap-1">
            <label className={LABEL_CLASS} htmlFor="media-edit-asr-language">
              {MEDIA_EDIT_ASR_LANGUAGE_LABEL}
            </label>
            <div className="min-w-0 [&>div]:w-full">
              <NativeSelect
                id="media-edit-asr-language"
                className={FIELD_CLASS}
                data-testid="media-edit-asr-language"
                value={asrLanguage}
                onChange={(event) => setAsrLanguage(event.target.value as AsrTextLanguage)}
              >
                {ASR_TEXT_LANGUAGES.map((language) => (
                  <NativeSelectOption key={language} value={language}>
                    {ASR_TEXT_LANGUAGE_LABELS[language]}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </div>
          </div>
        </MediaEditOperationCard>

        {/* ── 对口型（4 列）──────────────────────────────────────── */}
        <MediaEditOperationCard
          className="lg:col-span-4"
          title={MEDIA_EDIT_LIPSYNC_SECTION_TITLE}
          description={MEDIA_EDIT_LIPSYNC_DESCRIPTION}
          icon={Mic}
          testId="media-edit-card-lipsync"
          footer={
            <Button
              type="button"
              size="sm"
              data-testid="media-edit-submit-lipsync"
              disabled={lipSync.running}
              onClick={submitLipSync}
            >
              {lipSync.running ? MEDIA_EDIT_RUNNING_LABEL : MEDIA_EDIT_LIPSYNC_SUBMIT_LABEL}
            </Button>
          }
          output={
            lipCloudMessage !== null ? (
              <p
                className={NOTE_CLASS}
                data-testid="media-edit-status-lipsync"
                role="status"
              >
                {lipCloudMessage}
              </p>
            ) : (
              <MediaEditOutputRow
                testId="media-edit-status-lipsync"
                error={lipSync.error}
                path={resultPath(lipSync.result)}
                kind="video"
              />
            )
          }
        >
          <MediaSlot
            kind="video"
            path={lipVideo}
            label="视频"
            testId="media-edit-lipsync-video"
            pickTestId="media-edit-lipsync-video-pick"
            disabled={lipSync.running}
            onPathChange={setLipVideo}
            onPicked={(selection) => applyPickedPath(selection, setLipVideo)}
          />
          <MediaSlot
            kind="audio"
            path={lipAudio}
            label="音频"
            testId="media-edit-lipsync-audio"
            pickTestId="media-edit-lipsync-audio-pick"
            disabled={lipSync.running}
            onPathChange={setLipAudio}
            onPicked={(selection) => applyPickedPath(selection, setLipAudio)}
          />
          <div className="flex min-w-0 flex-col gap-1">
            <label className={LABEL_CLASS} htmlFor="media-edit-lipsync-filename">
              {MEDIA_EDIT_FILENAME_LABEL}
            </label>
            <input
              id="media-edit-lipsync-filename"
              className={FIELD_CLASS}
              data-testid="media-edit-lipsync-filename"
              placeholder={MEDIA_EDIT_FILENAME_OPTIONAL_PLACEHOLDER}
              value={lipFilename}
              onChange={(event) => setLipFilename(event.target.value)}
            />
          </div>
          {/* P-318：口型/表演指令——`h3_lipsync` 货单的 `prompt`
              落点是 `140:131.prompt`；留空不发键（旧四格请求不变）。 */}
          <div className="flex min-w-0 flex-col gap-1">
            <label className={LABEL_CLASS} htmlFor="media-edit-lipsync-prompt">
              {MEDIA_EDIT_LIPSYNC_PROMPT_LABEL}
            </label>
            <Textarea
              id="media-edit-lipsync-prompt"
              data-testid="media-edit-lipsync-prompt"
              className="box-border max-h-24 min-h-[52px] min-w-0 resize-none overflow-y-auto text-[13px]"
              placeholder={MEDIA_EDIT_LIPSYNC_PROMPT_PLACEHOLDER}
              value={lipPrompt}
              onChange={(event) => setLipPrompt(event.target.value)}
              disabled={lipSync.running}
              rows={2}
            />
          </div>
        </MediaEditOperationCard>
      </div>
    </div>
  );
}
