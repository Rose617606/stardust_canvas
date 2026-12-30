/** 模型目录面（B6）—— 三张媒体表 ＋ 提及表 ＋ 并发（上限／占用）。
 *
 * ## 口径句（台账第 2 节·类四）
 *
 * "我们虽然以本地为主，但上午商量的**也支持接入云端大模型作为补充**"＋"这条线保留，
 * 最好能体现在前端上" —— 本仓映射**本地四表**（`model_catalog.py` 模块头记录）；面板里那句 `model-catalog-cloud-note` 就是这条口径的
 * 前端落点：**明说今天列的是本地目录、云端将来接回**，不把本地表冒充成云目录。
 *
 * ## 并发那条半
 *
 * 上限（E-07）＝本仓链上限 `MAX_LAYER_CONCURRENCY`（每条都给 10，`model_catalog.py:200`）；
 * 占用（E-08）＝队列表聚合（**未知名一律 0**）——所以占用查询要**先把模型名填进去**
 *（逗号分隔），空名单回空表是正常语义，不是没查。
 *
 * 配色零 hex 全走 token（同既有件）。
 */

import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

import { Button } from "../components/ui/button";
import type {
  ConcurrencyLimitItem,
  MentionModelEntry,
  ModelCatalogClient,
  ModelCatalogEntry,
} from "./modelCatalogApi";

export interface ModelCatalogPanelProps {
  client: ModelCatalogClient;
}

const NOTE_CLASS = "text-[11px] leading-[1.5] text-muted-foreground";
const SECTION_TITLE_CLASS = "text-[12px] font-semibold text-foreground";
const ERROR_CLASS = "text-[11px] leading-[1.5] text-destructive";

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function entryLabel(entry: ModelCatalogEntry): string {
  const name = entry.display_name ?? entry.name;
  return typeof name === "string" && name !== "" ? `${name}（${String(entry.id)}）` : String(entry.id);
}

/** 一段行的通用渲染（空表给一句"没有条目"——不静默空着）。 */
function Rows({
  testId,
  entries,
  label,
}: {
  testId: string;
  entries: ModelCatalogEntry[];
  label: (entry: ModelCatalogEntry) => string;
}) {
  return (
    <div className="flex flex-col gap-0.5" data-testid={testId}>
      {entries.length === 0 ? <span className={NOTE_CLASS}>没有条目。</span> : null}
      {entries.map((entry) => (
        <span key={String(entry.id)} className={NOTE_CLASS}>
          {label(entry)}
        </span>
      ))}
    </div>
  );
}

export function ModelCatalogPanel({ client }: ModelCatalogPanelProps) {
  const [imageEntries, setImageEntries] = useState<ModelCatalogEntry[]>([]);
  const [videoEntries, setVideoEntries] = useState<ModelCatalogEntry[]>([]);
  const [speechEntries, setSpeechEntries] = useState<ModelCatalogEntry[]>([]);
  const [mentionEntries, setMentionEntries] = useState<MentionModelEntry[]>([]);
  const [limits, setLimits] = useState<ConcurrencyLimitItem[]>([]);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const [usageInput, setUsageInput] = useState("");
  const [usageNote, setUsageNote] = useState<string | null>(null);
  const [usageFailed, setUsageFailed] = useState(false);
  const [usageBusy, setUsageBusy] = useState(false);

  const loadCatalog = useCallback(async (): Promise<void> => {
    setLoading(true);
    const results = await Promise.allSettled([
      client.imageModels(),
      client.videoModels(),
      client.speechModels(),
      client.mentionModels(),
      client.concurrencyLimits(),
    ]);
    const failure = results.find((result) => result.status === "rejected");
    if (failure !== undefined && failure.status === "rejected") {
      setCatalogError(errorText(failure.reason));
    } else {
      setCatalogError(null);
    }
    const [image, video, speech, mention, limit] = results;
    if (image.status === "fulfilled") setImageEntries(image.value);
    if (video.status === "fulfilled") setVideoEntries(video.value);
    if (speech.status === "fulfilled") setSpeechEntries(speech.value);
    if (mention.status === "fulfilled") setMentionEntries(mention.value);
    if (limit.status === "fulfilled") setLimits(limit.value.items);
    setLoading(false);
  }, [client]);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  const handleUsage = useCallback(async (): Promise<void> => {
    if (usageBusy) return;
    setUsageBusy(true);
    setUsageNote(null);
    setUsageFailed(false);
    // 逗号分隔 → trim → 去空（与后端 `normalizeModelList` 同判据；去重交给后端）。
    const models = usageInput
      .split(",")
      .map((value) => value.trim())
      .filter((value) => value !== "");
    try {
      const result = await client.concurrencyUsage(models);
      setUsageNote(
        result.items.length === 0
          ? "占用：名单为空（空名单回空表）。"
          : `占用：${result.items.map((item) => `${item.model}＝${item.used_concurrency}`).join("　")}`,
      );
    } catch (error) {
      setUsageFailed(true);
      setUsageNote(errorText(error));
    } finally {
      setUsageBusy(false);
    }
  }, [client, usageBusy, usageInput]);

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4"
      data-testid="model-catalog-panel"
    >
      <section className="flex items-center gap-2">
        <span className={SECTION_TITLE_CLASS}>模型目录</span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          data-testid="model-catalog-refresh"
          onClick={() => void loadCatalog()}
        >
          <RefreshCw aria-hidden="true" />
          刷新
        </Button>
        {loading ? <span className={NOTE_CLASS}>读取中…</span> : null}
      </section>
      {catalogError !== null ? (
        <span className={ERROR_CLASS} role="alert">
          {catalogError}
        </span>
      ) : null}

      {/* 口径句：本地为主＋云端补充（台账第 2 节·类四）——不把本地表冒充成云目录。 */}
      <span className={NOTE_CLASS} data-testid="model-catalog-cloud-note">
        当前列的是**本地目录**（四张名册）；云端大模型目录将来接回——届时此处同时可列云端
        （本地为主，云端大模型 API 作补充）。
      </span>

      <section className="flex flex-col gap-1 rounded-lg border border-border bg-card p-3">
        <span className={SECTION_TITLE_CLASS}>图像（{imageEntries.length}）</span>
        <Rows testId="model-catalog-image-rows" entries={imageEntries} label={entryLabel} />
      </section>
      <section className="flex flex-col gap-1 rounded-lg border border-border bg-card p-3">
        <span className={SECTION_TITLE_CLASS}>视频（{videoEntries.length}）</span>
        <Rows testId="model-catalog-video-rows" entries={videoEntries} label={entryLabel} />
      </section>
      <section className="flex flex-col gap-1 rounded-lg border border-border bg-card p-3">
        <span className={SECTION_TITLE_CLASS}>语音（{speechEntries.length}）</span>
        <Rows testId="model-catalog-speech-rows" entries={speechEntries} label={entryLabel} />
      </section>

      <section className="flex flex-col gap-1 rounded-lg border border-border bg-card p-3">
        <span className={SECTION_TITLE_CLASS}>提及表（{mentionEntries.length}）</span>
        <div className="flex flex-col gap-0.5" data-testid="model-catalog-mention-rows">
          {mentionEntries.length === 0 ? <span className={NOTE_CLASS}>没有条目。</span> : null}
          {mentionEntries.map((entry) => (
            <span key={`${entry.type}-${entry.id}`} className={NOTE_CLASS}>
              {entry.display_name ?? entry.id}（@{entry.mention_name} · {entry.type}）
            </span>
          ))}
        </div>
      </section>

      <section className="flex flex-col gap-1.5 rounded-lg border border-border bg-card p-3">
        <span className={SECTION_TITLE_CLASS}>并发</span>
        <div className="flex flex-col gap-0.5" data-testid="model-catalog-limits">
          {limits.length === 0 ? <span className={NOTE_CLASS}>没有条目。</span> : null}
          {limits.map((item) => (
            <span key={item.model} className={NOTE_CLASS}>
              {item.model}：上限 {item.total_concurrency}
            </span>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <input
            className="w-72 rounded-sm border border-input bg-background px-1.5 py-1 font-mono text-[12px] text-foreground focus:border-ring focus:outline-none"
            data-testid="model-catalog-usage-input"
            placeholder="模型名（逗号分隔）"
            value={usageInput}
            onChange={(event) => setUsageInput(event.target.value)}
          />
          <Button
            type="button"
            variant="ghost"
            size="sm"
            data-testid="model-catalog-usage-submit"
            disabled={usageBusy}
            onClick={() => void handleUsage()}
          >
            查占用
          </Button>
        </div>
        {usageNote !== null ? (
          <span
            className={usageFailed ? ERROR_CLASS : NOTE_CLASS}
            data-testid="model-catalog-usage-note"
            role={usageFailed ? "alert" : "status"}
          >
            {usageNote}
          </span>
        ) : null}
      </section>
    </div>
  );
}
