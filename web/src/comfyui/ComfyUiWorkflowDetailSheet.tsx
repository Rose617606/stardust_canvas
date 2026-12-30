/** 工作流详情抽屉（P-305 方案 A 的「详情」那一半；早先只做两处减法）。
 *
 * ## 早先一轮的口径（b5 定案记录）
 *
 * - **Agent 开关删掉**：默认可用，不做按钮；旧数据 `agent_enabled=false` 在标题下一行
 *   如实说「当前不可用」，**仍不给开关**。
 * - **预检钮删掉**：诊断自动跑（卡片上的状态灯），不再是一颗手动按钮。
 * - 其余保持按原值（"保留、先不动"）：分区顺序、参数只读、模型/资源/兼容/许可都在。
 *   节点清单分组、折叠区是**下一轮**的事（已记录在案），本轮不重排。
 *
 * ## 数据从哪来
 *
 * 画像（参数/依赖/产出）由页面统一取数（`useWorkflowProfiles`，读导出口的图）；
 * 兼容性只在抽屉打开时查环境自检（最坏约 12 秒，不进首屏）。
 */

import { useEffect, useState, type ReactNode } from "react";

import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "../components/ui/sheet";
import { failureReasonFromError } from "../canvas/errorCopy";
import type { EnvironmentClient } from "../environment/environmentApi";
import type { EnvironmentReport } from "../environment/environmentConstants";
import type { ModelPackStatus } from "../modelPacks/modelPackConstants";
import { formatBytes } from "../modelPacks/modelPackConstants";
import {
  COMFYUI_CARD_CONFIGURE_LABEL,
  COMFYUI_EDITOR_DIRECT_LINK_LABEL,
  COMFYUI_LIBRARY_AGENT_DEFAULT_LABEL,
  COMFYUI_LIBRARY_AGENT_DISABLED_LABEL,
  COMFYUI_LIBRARY_COMPAT_ENGINE,
  COMFYUI_LIBRARY_COMPAT_GPU,
  COMFYUI_LIBRARY_COMPAT_LOADING,
  COMFYUI_LIBRARY_COMPAT_VERDICT_ATTENTION,
  COMFYUI_LIBRARY_COMPAT_VERDICT_OK,
  COMFYUI_LIBRARY_COMPAT_VERDICT_UNKNOWN,
  COMFYUI_LIBRARY_COMPAT_VRAM,
  COMFYUI_LIBRARY_DELETE_LABEL,
  COMFYUI_LIBRARY_DETAIL_BACK_LABEL,
  COMFYUI_LIBRARY_EDIT_LABEL,
  COMFYUI_LIBRARY_EXPORT_LABEL,
  COMFYUI_LIBRARY_GOTO_MODELS_LABEL,
  COMFYUI_LIBRARY_LICENSE_LABEL,
  COMFYUI_LIBRARY_LICENSE_MISSING,
  COMFYUI_LIBRARY_MODELS_HREF,
  COMFYUI_LIBRARY_NO_MODELS,
  COMFYUI_LIBRARY_NO_NEEDS,
  COMFYUI_LIBRARY_NO_PARAMS,
  COMFYUI_LIBRARY_PROFILE_LOADING,
  COMFYUI_LIBRARY_SECTION_ACTIONS,
  COMFYUI_LIBRARY_SECTION_COMPAT,
  COMFYUI_LIBRARY_SECTION_LICENSE,
  COMFYUI_LIBRARY_SECTION_MODELS,
  COMFYUI_LIBRARY_SECTION_NEEDS,
  COMFYUI_LIBRARY_SECTION_PARAMS,
  COMFYUI_LIBRARY_SECTION_RESOURCES,
  COMFYUI_LIBRARY_SECTION_WHAT,
  COMFYUI_LIBRARY_SOURCE_LABEL,
  COMFYUI_LIBRARY_SOURCE_LOCAL,
  COMFYUI_LIBRARY_UNVERIFIED_BADGE,
  COMFYUI_LIBRARY_UNVERIFIED_HINT,
  comfyUiMissingModelsHint,
  comfyUiModelReadyLabel,
  comfyUiNodeCountLabel,
  comfyUiProfileFailedMessage,
  type ComfyUiWorkflowRow,
} from "./comfyuiLibraryConstants";
import {
  MODEL_READINESS_LABELS,
  modelInstallState,
  summarizeModelReadiness,
  workflowMediaTypeLabel,
  workflowNeedsText,
  type ModelReadinessState,
  type WorkflowProfile,
} from "./workflowProfile";
import { isUnverifiedProfileState, type WorkflowProfileState } from "./useWorkflowProfiles";
import { ComfyUiSection } from "./ComfyUiSection";

/** 抽屉内容的锚（测试与 P-333 的「这一击落在谁身上」判定共用同一个串）。 */
const DETAIL_SHEET_TEST_ID = "comfyui-library-detail";

export interface ComfyUiDetailActions {
  /** 主操作：在 ComfyUI 前端里改这条工作流（今天编辑＝进 ComfyUI 前端）。 */
  readonly onOpenInComfyUi: (row: ComfyUiWorkflowRow, trigger: HTMLElement | null) => void;
  /** `trigger`＝点下去的那颗「重命名」钮（编辑框关闭时焦点要还回它；P-333 复测）。 */
  readonly onEdit: (row: ComfyUiWorkflowRow, trigger: HTMLElement | null) => void;
  /** `trigger`＝点下去的那颗删除钮（确认框关闭时焦点要还回它；P-333）。 */
  readonly onDelete: (row: ComfyUiWorkflowRow, trigger: HTMLElement | null) => void;
  readonly exportHref: (row: ComfyUiWorkflowRow) => string;
}

/** 错误行：文案 ＋ 可选裸链，**同一个对象**（P-477）。
 *
 * Why 不拆成两个 prop：两个独立入参允许「文案换了、链接还是旧的」——抽屉会把它渲染成
 * 「新错误 ＋ 旧链接」。合成一个对象后，调用方只能整条换，渲染侧也就只能整条对。
 */
export interface ComfyUiErrorNotice {
  readonly text: string;
  readonly fallbackHref: string | null;
}

export interface ComfyUiWorkflowDetailSheetProps {
  readonly row: ComfyUiWorkflowRow | null;
  readonly profileState: WorkflowProfileState | undefined;
  readonly modelStatus: ModelPackStatus | null;
  readonly environment: EnvironmentClient | null;
  /** 面板级的回话：抽屉开着时**渲染在抽屉里**（模态会把抽屉外的内容 aria-hidden）。 */
  readonly notice?: string | null;
  /** 面板级的错误行（P-465：打开失败时带可点裸链；其余错误不带）：同样渲染在抽屉里。 */
  readonly error?: ComfyUiErrorNotice | null;
  /** 打开 ComfyUI 之后的提示（含导出链接）；同样要渲染在抽屉里。 */
  readonly editorNotice?: { readonly text: string; readonly exportHref: string } | null;
  /** 面板级浮层（删除确认/编辑框/启动 ComfyUI）在屏时传 true：它们在抽屉树外，点它们的那一击
   *  会被 Radix 当成「点了抽屉外面」——不拦会把抽屉一起关掉，焦点也没处可还（P-333）。 */
  readonly suspendOutsideDismiss?: boolean;
  readonly actions: ComfyUiDetailActions;
  readonly onClose: () => void;
}

/** 就绪态 → 徽章色（**颜色不是唯一标识**：徽章上写着字，色只是第二重信号）。 */
const READINESS_BADGE_CLASS: Readonly<Record<ModelReadinessState, string>> = {
  installed: "border-transparent bg-secondary text-foreground",
  partial: "border-transparent bg-secondary text-warning",
  missing: "border-border bg-transparent text-muted-foreground",
  unknown: "border-border bg-transparent text-muted-foreground",
  untracked: "border-border bg-transparent text-muted-foreground",
};

/** 分区壳（小标题＋hairline）——与卡片共用 `ComfyUiSection` 的观感。 */
function Section({
  title,
  testId,
  children,
}: {
  readonly title: string;
  readonly testId: string;
  readonly children: ReactNode;
}) {
  return (
    <ComfyUiSection title={title} testId={testId}>
      {children}
    </ComfyUiSection>
  );
}

type CompatVerdict = "ok" | "attention" | "unknown";

function compatVerdict(report: EnvironmentReport | null): CompatVerdict {
  if (report === null) return "unknown";
  return report.comfyui.ok && report.gpu.ok && report.vram.ok ? "ok" : "attention";
}

const COMPAT_VERDICT_TEXT: Readonly<Record<CompatVerdict, string>> = {
  ok: COMFYUI_LIBRARY_COMPAT_VERDICT_OK,
  attention: COMFYUI_LIBRARY_COMPAT_VERDICT_ATTENTION,
  unknown: COMFYUI_LIBRARY_COMPAT_VERDICT_UNKNOWN,
};

export function ComfyUiWorkflowDetailSheet({
  row,
  profileState,
  modelStatus,
  environment,
  notice = null,
  error = null,
  editorNotice = null,
  suspendOutsideDismiss = false,
  actions,
  onClose,
}: ComfyUiWorkflowDetailSheetProps) {
  // 兼容性：只在抽屉里查，且**每次换条目重查**（机器状态会变，缓存没有意义）。
  const [report, setReport] = useState<EnvironmentReport | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);
  const rowId = row?.id ?? null;

  useEffect(() => {
    if (rowId === null || environment === null) return;
    let cancelled = false;
    setReport(null);
    setReportError(null);
    void (async () => {
      try {
        const next = await environment.getReport();
        if (!cancelled) setReport(next);
      } catch (error) {
        if (!cancelled) setReportError(failureReasonFromError(error));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [environment, rowId]);

  if (row === null) return null;

  const profile: WorkflowProfile | null =
    profileState?.status === "ready" ? profileState.profile : null;
  const profileLoading = profileState === undefined || profileState.status === "loading";
  const profileError = profileState?.status === "failed" ? profileState.error : null;
  const summary = profile === null ? null : summarizeModelReadiness(profile.models, modelStatus);
  // 与卡片共用同一条判据：认不出产出（或图本身读不出）才挂「未验证」，**空依赖不算**。
  const unverified = isUnverifiedProfileState(profileState);
  const verdict = compatVerdict(report);

  return (
    <Sheet open onOpenChange={(next) => (next ? undefined : onClose())}>
      <SheetContent
        side="right"
        className="w-full max-w-[440px] gap-0 p-0"
        data-testid={DETAIL_SHEET_TEST_ID}
        // Why（P-333）：面板级确认/编辑框（删除/编辑/启动）挂在抽屉树外。点它们时 Radix 会把
        // 这一击判成「点了抽屉外面」直接收抽屉——确认框的取消/确认都落在它们身上，
        // 抽屉一关，焦点也没处可还。两层判断：
        // ① 浮层还在屏：这一击只由浮层自己结算（它的 DismissableLayer 会关掉自己）；
        // ② 浮层就在这一击里关掉（React 的 click 先跑、Radix 的 outside 判定延到 click），
        //    此时 ① 的入参已翻回 false ⇒ 按**原始落点**认人：落在另一个 role=dialog
        //    （面板级浮层）上的那一击仍不算「点了抽屉外面」。Esc 不必拦——确认框在屏时
        //    它才是最高层（DismissableLayer 只给最高层装 Escape 监听）。
        onPointerDownOutside={(event) => {
          if (suspendOutsideDismiss) {
            event.preventDefault();
            return;
          }
          const target = event.detail?.originalEvent?.target;
          if (target instanceof Element) {
            const ownerDialog = target.closest('[role="dialog"]');
            if (
              ownerDialog !== null &&
              ownerDialog.getAttribute("data-testid") !== DETAIL_SHEET_TEST_ID
            ) {
              event.preventDefault();
            }
          }
        }}
      >
        <SheetHeader className="gap-1 border-b border-border pr-14">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <SheetTitle className="truncate text-sm font-medium">{row.title}</SheetTitle>
            {profile?.mediaType != null ? (
              // 认不出产出时不再挂一枚「未知产出」——「未验证」已经说了同一件事（与卡片同形）。
              <Badge variant="secondary" data-testid="comfyui-library-detail-media">
                {workflowMediaTypeLabel(profile.mediaType)}
              </Badge>
            ) : null}
            {unverified ? (
              <Badge
                variant="outline"
                title={COMFYUI_LIBRARY_UNVERIFIED_HINT}
                data-testid="comfyui-library-detail-unverified"
              >
                {COMFYUI_LIBRARY_UNVERIFIED_BADGE}
              </Badge>
            ) : null}
          </div>
          <SheetDescription className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
            <span>
              {row.id}
              {" · "}
              {comfyUiNodeCountLabel(row.node_count)}
            </span>
            {/* Agent 是**状态**，不是开关：默认可用；旧数据关了照实说，但仍不给开关。 */}
            <span data-testid="comfyui-library-detail-agent-status" className="text-muted-foreground">
              {row.agent_enabled
                ? COMFYUI_LIBRARY_AGENT_DEFAULT_LABEL
                : COMFYUI_LIBRARY_AGENT_DISABLED_LABEL}
            </span>
          </SheetDescription>
        </SheetHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-3">
          {notice !== null ? (
            <p role="status" data-testid="comfyui-library-notice" className="text-xs">
              {notice}
            </p>
          ) : null}
          {error !== null ? (
            <p role="alert" data-testid="comfyui-library-error" className="text-xs text-destructive">
              {error.text}
              {error.fallbackHref === null ? null : (
                <>
                  {" "}
                  <a
                    data-testid="comfyui-library-editor-fallback-link"
                    href={error.fallbackHref}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline underline-offset-2"
                  >
                    {/* 文案与面板同一处（P-465） */}
                    {COMFYUI_EDITOR_DIRECT_LINK_LABEL}
                  </a>
                </>
              )}
            </p>
          ) : null}
          {editorNotice !== null ? (
            <div role="status" data-testid="comfyui-library-editor-notice" className="flex flex-col gap-1">
              <p className="m-0 text-xs">{editorNotice.text}</p>
              <a
                href={editorNotice.exportHref}
                download
                className="w-fit text-[11px] text-accent-ink underline-offset-2 hover:underline"
              >
                {COMFYUI_LIBRARY_EXPORT_LABEL}
              </a>
            </div>
          ) : null}

          <Section title={COMFYUI_LIBRARY_SECTION_WHAT} testId="comfyui-library-detail-what">
            {profileLoading ? (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_PROFILE_LOADING}</p>
            ) : profileError !== null ? (
              <p className="m-0 text-[11px] text-destructive" data-testid="comfyui-library-detail-profile-error">
                {comfyUiProfileFailedMessage(profileError)}
              </p>
            ) : profile !== null ? (
              <p className="m-0 text-xs">
                产出{workflowMediaTypeLabel(profile.mediaType)}
                {" · "}
                要准备{workflowNeedsText(profile)}
                {" · "}
                {profile.models.length} 个模型文件
              </p>
            ) : (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_UNVERIFIED_HINT}</p>
            )}
          </Section>

          <Section title={COMFYUI_LIBRARY_SECTION_PARAMS} testId="comfyui-library-detail-params">
            {profile === null ? (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_NO_PARAMS}</p>
            ) : profile.params.length === 0 ? (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_NO_PARAMS}</p>
            ) : (
              <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                {profile.params.map((param) => (
                  <div key={param.key} className="contents">
                    <dt className="m-0 text-muted-foreground">{param.label}</dt>
                    <dd className="m-0 truncate" title={param.value}>
                      {param.value}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </Section>

          <Section title={COMFYUI_LIBRARY_SECTION_NEEDS} testId="comfyui-library-detail-needs">
            <p className="m-0 text-xs">
              {profile === null ? COMFYUI_LIBRARY_NO_NEEDS : workflowNeedsText(profile)}
            </p>
          </Section>

          <Section title={COMFYUI_LIBRARY_SECTION_MODELS} testId="comfyui-library-detail-models">
            {profile === null || profile.models.length === 0 ? (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_NO_MODELS}</p>
            ) : (
              <>
                {summary === null ? null : (
                  <p className="m-0 text-[11px] text-muted-foreground">{comfyUiModelReadyLabel(summary)}</p>
                )}
                <ul className="flex flex-col gap-1.5">
                  {profile.models.map((model) => {
                    const state = modelInstallState(model.name, modelStatus);
                    return (
                      <li key={model.name} className="flex min-w-0 items-center gap-2 text-xs">
                        <span className="min-w-0 flex-1 truncate" title={model.name}>
                          {model.name}
                        </span>
                        <Badge
                          variant="outline"
                          className={READINESS_BADGE_CLASS[state.state]}
                          data-testid={`comfyui-library-detail-model-${model.name}`}
                        >
                          {MODEL_READINESS_LABELS[state.state]}
                        </Badge>
                      </li>
                    );
                  })}
                </ul>
                {summary !== null && summary.missing > 0 ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="m-0 text-[11px] text-muted-foreground">
                      {comfyUiMissingModelsHint(summary.missing)}
                    </p>
                    <a
                      href={COMFYUI_LIBRARY_MODELS_HREF}
                      className="text-[11px] text-accent-ink underline-offset-2 hover:underline"
                      data-testid="comfyui-library-detail-goto-models"
                    >
                      {COMFYUI_LIBRARY_GOTO_MODELS_LABEL}
                    </a>
                  </div>
                ) : null}
              </>
            )}
          </Section>

          <Section title={COMFYUI_LIBRARY_SECTION_RESOURCES} testId="comfyui-library-detail-resources">
            {profile === null || profile.models.length === 0 ? (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_NO_MODELS}</p>
            ) : (
              <ul className="flex flex-col gap-1 text-[11px] text-muted-foreground">
                {profile.models.map((model) => {
                  const state = modelInstallState(model.name, modelStatus);
                  return (
                    <li key={model.name} className="flex min-w-0 justify-between gap-3">
                      <span className="min-w-0 truncate" title={model.name}>
                        {model.name}
                      </span>
                      <span className="shrink-0 tabular-nums">
                        {state.sizeBytes === null ? "大小未登记" : formatBytes(state.sizeBytes)}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
          </Section>

          <Section title={COMFYUI_LIBRARY_SECTION_COMPAT} testId="comfyui-library-detail-compat">
            {reportError !== null ? (
              <p className="m-0 text-[11px] text-muted-foreground">
                {COMFYUI_LIBRARY_COMPAT_VERDICT_UNKNOWN}（{reportError}）
              </p>
            ) : report === null ? (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_COMPAT_LOADING}</p>
            ) : (
              <>
                <p className="m-0 text-xs" data-testid="comfyui-library-detail-compat-verdict">
                  {COMPAT_VERDICT_TEXT[verdict]}
                </p>
                <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[11px]">
                  <dt className="m-0 text-muted-foreground">{COMFYUI_LIBRARY_COMPAT_ENGINE}</dt>
                  <dd>{report.comfyui.detail}</dd>
                  <dt className="m-0 text-muted-foreground">{COMFYUI_LIBRARY_COMPAT_GPU}</dt>
                  <dd>{report.gpu.detail}</dd>
                  <dt className="m-0 text-muted-foreground">{COMFYUI_LIBRARY_COMPAT_VRAM}</dt>
                  <dd>{report.vram.detail}</dd>
                </dl>
              </>
            )}
          </Section>

          <Section title={COMFYUI_LIBRARY_SECTION_LICENSE} testId="comfyui-library-detail-license">
            <p className="m-0 text-[11px]">
              <span className="text-muted-foreground">{COMFYUI_LIBRARY_SOURCE_LABEL}：</span>
              {COMFYUI_LIBRARY_SOURCE_LOCAL}
            </p>
            {profile === null || profile.models.length === 0 ? null : (
              <ul className="flex flex-col gap-0.5 text-[11px]">
                {[...new Set(
                  profile.models.map((model) => {
                    const state = modelInstallState(model.name, modelStatus);
                    return state.license ?? COMFYUI_LIBRARY_LICENSE_MISSING;
                  }),
                )].map((license) => (
                  <li key={license} className="truncate" title={license}>
                    <span className="text-muted-foreground">{COMFYUI_LIBRARY_LICENSE_LABEL}：</span>
                    {license}
                  </li>
                ))}
              </ul>
            )}
          </Section>

          <Section title={COMFYUI_LIBRARY_SECTION_ACTIONS} testId="comfyui-library-detail-actions">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                data-testid="comfyui-library-detail-open-in-comfyui"
                onClick={(event) => actions.onOpenInComfyUi(row, event.currentTarget)}
              >
                {COMFYUI_CARD_CONFIGURE_LABEL}
              </Button>
              <a
                data-testid="comfyui-library-detail-export"
                href={actions.exportHref(row)}
                download
                className="inline-flex h-7 cursor-pointer items-center justify-center rounded-sm border border-border bg-background px-2 text-xs hover:bg-secondary"
              >
                {COMFYUI_LIBRARY_EXPORT_LABEL}
              </a>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="comfyui-library-detail-edit"
                onClick={(event) => actions.onEdit(row, event.currentTarget)}
              >
                {COMFYUI_LIBRARY_EDIT_LABEL}
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="comfyui-library-detail-back"
                onClick={onClose}
              >
                {COMFYUI_LIBRARY_DETAIL_BACK_LABEL}
              </Button>
              <Button
                type="button"
                variant="destructive"
                size="sm"
                data-testid="comfyui-library-detail-delete"
                onClick={(event) => actions.onDelete(row, event.currentTarget)}
              >
                {COMFYUI_LIBRARY_DELETE_LABEL}
              </Button>
            </div>
          </Section>
        </div>
      </SheetContent>
    </Sheet>
  );
}
