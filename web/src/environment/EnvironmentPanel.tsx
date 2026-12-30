/** R3「环境」面板 —— 把后端 `GET /api/environment` 的四格报告搬上屏。
 *
 * ## 这一面是什么
 *
 * 后端（`server/environment_report.py` 的 `build_environment_report`）按四个探针给
 * 「现在缺什么」：`comfyui`（ComfyUI `/system_stats` 2 秒探活）、`gpu`（ComfyUI 报的
 * CUDA 设备 > 本机 `nvidia-smi`）、`vram`（≥24 GB 才够本地轨）、`ffmpeg`（四档解析到盘上文件）。
 * **它不是闸**：缺项也回 200，缺的那一格带 `hint`（可直接照做的指路）。
 *
 * ## 三态（第 8.1 节）
 *
 * - 加载：最坏约 12 秒（ComfyUI 2s ＋ nvidia-smi 10s，串行）——写清等待上限，别让用户以为卡死；
 * - 成功：总况一行 ＋ 四格；缺项格显示 `hint`；
 * - 失败：`role="alert"` ＋ 服务端/网络原始报错 ＋ 重试（顶部「重新检查」同一支）。
 *
 * ## 本地诊断边界（B65，既定口径）
 *
 * `base_url`/`path`/GPU 型号/驱动只作本机屏幕上的诊断值：**不写日志、不发往任何第三方**。
 * 面板只按**字段白名单**上屏（`ok`/`detail`/`hint`/`base_url`/`base_url_configured`/`path`），
 * 不整段 JSON 上屏、不显示任何 token/key 字段。所有动态串（含 `hint`——后端模板会把 `base_url` 拼进指路句、
 * 失败的 `message` 是 `str(error)` 按原值）上屏前都过同一支 `redactDiagnosticValue`：
 * URL 用 `new URL` 拆（userinfo 遮、**search/hash 整段去**），解析失败整段隐藏；
 * 无 scheme 的 `user:pass@host`、`token:`／JSON 键值、`\Users\<名>` 与 UNC 前缀一并打码。
 * `base_url` 先走 `redactBaseUrl`（已知是地址；整段去 search/hash，解析失败直接隐藏）。
 * ★ P-362：`base_url_configured === false`（默认兜底 6006）时**不画地址行**——那个地址不是
 * 用户配置的，hint 已讲托管 18188；`undefined`（旧回体）按 `!== false` 保留原行为。
 * 长值居中截短，完整（已脱敏）值留在 `title`。
 * 边界：非 URL 文本里非敏感键名的 `foo=…` 不打码；不在 `\Users\`/`home|Users`/UNC 前缀
 * 位置的不透明路径段若本身是密钥，无法与正常路径区分。
 *
 * ## 支持宽度（已记录）
 *
 * 最小支持宽度 **520 px**（真机量过 520×900 两小节）；**小于 520（含 390）不支持、未验**——
 * 四格标签与诊断值会挤压。本面板不重排版式；要支持窄屏另立工作项。
 *
 * ## 样式为什么这么排
 *
 * 版式取自 Ant Design `Descriptions`（四格并列、标签+值）的形制，但**零件全部用本仓**：
 * `Button`（shadcn，`components/ui/button.tsx`）＋ MASTER 的 token 工具类。
 * 四格用发丝边、零阴影、无入场动效（MASTER 第四节「静态样张零入场动效」）；状态同时给
 * 圆点与文字（颜色不是唯一指示）；诊断值用 mono（MASTER 第三节「文件路径」合法出场位）。
 * 与 Ant 的差异：Ant 的 `Descriptions` 是表格化标签值，本仓是工作台卡片语境，落成四块
 * 等宽小节；项目契约（MASTER ＋ 现有 PreferencesPage）优先。
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "../components/ui/button";
import { cn } from "../lib/utils";
import {
  ENVIRONMENT_COMFYUI_ADDRESS_LABEL,
  ENVIRONMENT_FFMPEG_PATH_LABEL,
  ENVIRONMENT_LOAD_FAILED,
  ENVIRONMENT_LOADING_HINT,
  ENVIRONMENT_LOADING_LABEL,
  ENVIRONMENT_PANEL_SUBTITLE,
  ENVIRONMENT_PANEL_TITLE,
  ENVIRONMENT_RETRY_LABEL,
  ENVIRONMENT_REFRESH_LABEL,
  ENVIRONMENT_STATUS_MISSING,
  ENVIRONMENT_STATUS_OK,
  ENVIRONMENT_LABEL_COMFYUI,
  ENVIRONMENT_LABEL_FFMPEG,
  ENVIRONMENT_LABEL_GPU,
  ENVIRONMENT_LABEL_VRAM,
  ENVIRONMENT_HINT_PREFIX,
  environmentSummaryText,
  redactBaseUrl,
  redactDiagnosticValue,
  truncateDiagnosticValue,
  type EnvironmentCheck,
  type EnvironmentReport,
} from "./environmentConstants";
import type { EnvironmentClient } from "./environmentApi";
import { failureReasonFromError } from "../canvas/errorCopy";

export interface EnvironmentPanelProps {
  client: EnvironmentClient;
}

type PanelState =
  | { status: "loading" }
  | { status: "ready"; report: EnvironmentReport }
  | { status: "error"; message: string };

const HINT_CLASS = "text-[11px] leading-snug text-muted-foreground";
const CELL_CLASS = "flex flex-col gap-1.5 rounded-sm border border-border p-3";

/** 错误文案也要脱敏：fetch 的原始报错可能带整条 URL（B65 的缝就在这）。
 *  P-261：已知引擎码/已知原始报错 → 中文可行动句；未知原因保留原始报错（再脱敏）。 */
function describeError(error: unknown): string {
  return redactDiagnosticValue(failureReasonFromError(error));
}

function CheckCard({
  id,
  title,
  check,
  diagnostic,
}: {
  readonly id: string;
  readonly title: string;
  readonly check: EnvironmentCheck;
  readonly diagnostic?: { readonly label: string; readonly value: string };
}) {
  // 上屏前统一脱敏；截短只作用于可见文本，完整（已脱敏）值在 title 上。
  const diagnosticValue =
    diagnostic === undefined ? "" : redactDiagnosticValue(diagnostic.value).trim();
  return (
    <section data-testid={`environment-check-${id}`} className={CELL_CLASS}>
      <header className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-foreground">{title}</h3>
        {/* 状态＝圆点＋文字（颜色不是唯一指示）。 */}
        <span
          data-testid={`environment-status-${id}`}
          className={cn(
            "inline-flex items-center gap-1 text-[11px]",
            check.ok ? "text-success" : "text-destructive",
          )}
        >
          <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />
          {check.ok ? ENVIRONMENT_STATUS_OK : ENVIRONMENT_STATUS_MISSING}
        </span>
      </header>
      <p className="break-words text-xs leading-snug text-foreground tabular-nums">
        {redactDiagnosticValue(check.detail)}
      </p>
      {diagnosticValue !== "" && (
        <p className="flex flex-wrap items-baseline gap-1.5 text-[11px] text-muted-foreground">
          <span>{diagnostic?.label}</span>
          <span
            data-testid={`environment-diagnostic-${id}`}
            className="break-all font-mono"
            title={diagnosticValue}
          >
            {truncateDiagnosticValue(diagnosticValue)}
          </span>
        </p>
      )}
      {check.hint !== null && (
        <div
          data-testid={`environment-hint-${id}`}
          className="break-words rounded-sm bg-muted px-2 py-1.5 text-[11px] leading-snug text-foreground"
        >
          <span className="block text-muted-foreground">{ENVIRONMENT_HINT_PREFIX}</span>
          {redactDiagnosticValue(check.hint)}
        </div>
      )}
    </section>
  );
}

function ReportView({ report }: { readonly report: EnvironmentReport }) {
  const checks = [report.comfyui, report.gpu, report.vram, report.ffmpeg];
  const failedCount = checks.filter((check) => !check.ok).length;
  return (
    <>
      <p
        data-testid="environment-summary"
        role="status"
        className={cn(
          "flex items-center gap-1.5 text-xs font-medium",
          failedCount === 0 ? "text-success" : "text-destructive",
        )}
      >
        <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />
        {environmentSummaryText(checks.length, failedCount)}
      </p>
      <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
        <CheckCard
          id="comfyui"
          title={ENVIRONMENT_LABEL_COMFYUI}
          check={report.comfyui}
          diagnostic={
            // P-362：默认兜底的 6006 不是用户配置的地址，不画；缺键（旧回体）仍画。
            report.comfyui.base_url_configured === false
              ? undefined
              : {
                  label: ENVIRONMENT_COMFYUI_ADDRESS_LABEL,
                  value: redactBaseUrl(report.comfyui.base_url),
                }
          }
        />
        <CheckCard id="gpu" title={ENVIRONMENT_LABEL_GPU} check={report.gpu} />
        <CheckCard id="vram" title={ENVIRONMENT_LABEL_VRAM} check={report.vram} />
        <CheckCard
          id="ffmpeg"
          title={ENVIRONMENT_LABEL_FFMPEG}
          check={report.ffmpeg}
          diagnostic={
            report.ffmpeg.path === null
              ? undefined
              : { label: ENVIRONMENT_FFMPEG_PATH_LABEL, value: report.ffmpeg.path }
          }
        />
      </div>
    </>
  );
}

export function EnvironmentPanel({ client }: EnvironmentPanelProps) {
  const [state, setState] = useState<PanelState>({ status: "loading" });
  // 连点「重新检查」时只认最后一次的回体（同 `versions/TextVersionEditorToolbar` 的 requestSeq 口径）。
  const requestSeqRef = useRef(0);

  const load = useCallback(async () => {
    const seq = requestSeqRef.current + 1;
    requestSeqRef.current = seq;
    setState({ status: "loading" });
    try {
      const report = await client.getReport();
      if (requestSeqRef.current !== seq) return;
      setState({ status: "ready", report });
    } catch (error) {
      if (requestSeqRef.current !== seq) return;
      setState({ status: "error", message: describeError(error) });
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const loading = state.status === "loading";

  return (
    // 真实件锚＝`environment-panel`（家规：面板根用 `<名>-panel`，如 `voice-panel`）；
    // 偏好页测试里的**桩**用槽位名 `panel-environment`（明确的两套锚，别混用）。
    <div data-testid="environment-panel" className="flex h-full min-h-0 flex-col gap-3 p-4">
      <header className="flex flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-foreground">{ENVIRONMENT_PANEL_TITLE}</h2>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="environment-refresh"
            disabled={loading}
            onClick={() => void load()}
          >
            {ENVIRONMENT_REFRESH_LABEL}
          </Button>
        </div>
        <p className={HINT_CLASS}>{ENVIRONMENT_PANEL_SUBTITLE}</p>
      </header>

      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
        {state.status === "loading" && (
          <div
            data-testid="environment-loading"
            role="status"
            aria-live="polite"
            className="flex flex-col gap-1 rounded-sm border border-border p-3"
          >
            <p className="text-xs font-medium text-foreground">{ENVIRONMENT_LOADING_LABEL}</p>
            <p className={HINT_CLASS}>{ENVIRONMENT_LOADING_HINT}</p>
          </div>
        )}

        {state.status === "error" && (
          <div
            data-testid="environment-error"
            role="alert"
            className="flex flex-col items-start gap-2 rounded-sm border border-border p-3"
          >
            <p className="text-xs font-medium text-destructive">{ENVIRONMENT_LOAD_FAILED}</p>
            <p className="break-all text-xs leading-snug text-foreground">{state.message}</p>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              data-testid="environment-retry"
              onClick={() => void load()}
            >
              {ENVIRONMENT_RETRY_LABEL}
            </Button>
          </div>
        )}

        {state.status === "ready" && <ReportView report={state.report} />}
      </div>
    </div>
  );
}
