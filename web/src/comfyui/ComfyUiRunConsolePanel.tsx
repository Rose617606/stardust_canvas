/** 使用工作流（P-306 产品化）——右栏从「引擎工具台」翻成**产品面**：
 *
 * ## 三问先行，引擎退后
 *
 * | 层 | 答什么 | 依赖 |
 * |---|---|---|
 * | **产品层**（常显） | 这条工作流要什么、能调什么、缺不缺模型、能不能用 | 工作流画像（导出那条口）＋ 模型包状态 ＋ 环境自检 |
 * | **手动试跑（高级）**（默认收起） | 引擎参数的现值、素材上传、提交、状态、存件、改图（ops）、记录外部跑批、按节点查、依赖 | 本地引擎（`draft-parameters` 等） |
 *
 * 三问（原始文案已记录在 P-306）：①「这几个参数能调整什么？」—
 * 产品层直接把可调项**按人话列出来**（引擎字段名不上屏）；②「工作流各种各样 传参考图？」
 * ——那条套所有工作流的五步引导删掉，改成「这条要准备什么」；③ `source_node_id` 两处上屏
 * ——两处都收进高级区。
 *
 * ## 为什么高级区默认收起，而不是删掉
 *
 * 定位是「做成产品功能」（不是"收进开发者工具"）——引擎这些口是**本机唯一能真跑
 * 的路**（对话式还在 P-228/P-308 那一批里）；收进折叠区既保住能力，也让它不再占着页面
 * 主内容。★ 折叠区展开前**不发任何引擎请求**（`draft-parameters` 要 ComfyUI 在线，
 * 页面打开时不该因此报错）。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";

import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import {
  COMFYUI_RUN_ADVANCED_HINT,
  COMFYUI_RUN_ADVANCED_SUMMARY,
  COMFYUI_RUN_CONSOLE_SUBTITLE,
  COMFYUI_RUN_CONSOLE_TITLE,
  COMFYUI_RUN_DEPS_HINT,
  COMFYUI_RUN_DEPS_LABEL,
  COMFYUI_RUN_EDIT_BUILD_LABEL,
  COMFYUI_RUN_EDIT_HINT,
  COMFYUI_RUN_EDIT_SUBMIT_LABEL,
  COMFYUI_RUN_EDIT_TITLE,
  COMFYUI_RUN_INPUT_KIND_LABEL,
  COMFYUI_RUN_INPUT_TITLE,
  COMFYUI_RUN_INPUT_UPLOAD_LABEL,
  COMFYUI_RUN_MEDIA_HINT,
  COMFYUI_RUN_NODE_INPUT_LABEL,
  COMFYUI_RUN_NODE_LOOKUP_LABEL,
  COMFYUI_RUN_NO_PARAMS,
  COMFYUI_RUN_NOTHING_SELECTED,
  COMFYUI_RUN_PARAMS_LOADING,
  COMFYUI_RUN_PARAMS_TITLE,
  COMFYUI_RUN_PICKER_LABEL,
  COMFYUI_RUN_PROFILE_TITLE,
  COMFYUI_RUN_REGISTER_LABEL,
  COMFYUI_RUN_REGISTER_NODE_LABEL,
  COMFYUI_RUN_REGISTER_PROMPT_LABEL,
  COMFYUI_RUN_REFRESH_STATUS_LABEL,
  COMFYUI_RUN_RUNNING_HINT,
  COMFYUI_RUN_SAVE_NODE_LABEL,
  COMFYUI_RUN_SAVE_NODE_MODE_LABEL,
  COMFYUI_RUN_SAVE_NODE_NAME_LABEL,
  COMFYUI_RUN_SAVE_RUN_LABEL,
  COMFYUI_RUN_SAVE_RUN_NAME_LABEL,
  COMFYUI_RUN_STALE_HINT,
  COMFYUI_RUN_STATUS_LABEL,
  COMFYUI_RUN_SUBMIT_LABEL,
  COMFYUI_RUN_TERMINAL_HINT,
  comfyUiDependenciesLine,
  comfyUiEditAppliedNotice,
  comfyUiRegisteredRunNotice,
  comfyUiRetryableSuffix,
  comfyUiRunStatusLine,
  comfyUiRunSubmittedNotice,
  comfyUiSavedNodeNotice,
  comfyUiSavedWorkflowNotice,
  type ComfyUiDependencies,
  type ComfyUiDraftParameter,
  type ComfyUiDraftParameters,
  type ComfyUiEditResult,
  type ComfyUiInputImportResult,
  type ComfyUiNodeWorkflowDetail,
  type ComfyUiRegisterRunResult,
  type ComfyUiRunStatus,
} from "./comfyuiRunConstants";
import {
  COMFYUI_LIBRARY_EXPORT_LABEL,
  COMFYUI_LIBRARY_GOTO_MODELS_LABEL,
  COMFYUI_LIBRARY_MODELS_HREF,
  COMFYUI_LIBRARY_NO_PARAMS,
  COMFYUI_LIBRARY_USE_LABEL,
  comfyUiMissingModelsHint,
  comfyUiModelReadyLabel,
} from "./comfyuiLibraryConstants";
import {
  summarizeModelReadiness,
  workflowMediaTypeLabel,
  workflowNeedsText,
} from "./workflowProfile";
import type { WorkflowProfileMap } from "./useWorkflowProfiles";
import type { ModelPackStatus } from "../modelPacks/modelPackConstants";
import { failureReasonFromError } from "../canvas/errorCopy";
import { ComfyUiRunApiError, type ComfyUiRunClient } from "./comfyuiRunApi";
import type { ComfyUiWorkflowRow } from "./comfyuiLibraryConstants";

export interface ComfyUiRunConsolePanelProps {
  readonly client: ComfyUiRunClient;
  /** 每条工作流的画像（页面统一取数）。 */
  readonly profiles?: WorkflowProfileMap;
  /** 模型包状态（缺件提示与「去模型台」用）。 */
  readonly modelStatus?: ModelPackStatus | null;
  /** 当前选中的工作流（受控）；缺省走内部状态。 */
  readonly selectedId?: string;
  /** 选中变化时通知页面（受控用法）。 */
  readonly onSelect?: (workflowId: string) => void;
  /** 「放到画布」：**页面**用库客户端实现（含喊画布重载）；返回 `null`＝成功，
   *  非空＝失败人话（面板照实上屏）。缺省不显示这颗钮。 */
  readonly onUse?: (workflowId: string) => Promise<string | null>;
  /** 导出链接（页面用库客户端拼；缺省不显示）。 */
  readonly exportHref?: (workflowId: string) => string;
  /** 卡片上改过的高频参数（键＝`<节点id>.<输入名>`）：草稿回来后带进对应字段，
   *  提交时随 `overrides` 发出（卡上参数直接可调）。 */
  readonly seedOverrides?: Readonly<Record<string, string | boolean>>;
}

/** 状态轮询间隔（本仓加法：给人看的 3s 节奏）。 */
const STATUS_POLL_INTERVAL_MS = 3000;

const MEDIA_KINDS = ["image", "audio", "video"] as const;

/** 失败原因上屏（P-261）：已知引擎码/已知原始报错 → 中文可行动句；未知原因保留原始文案。
 *  可重试标记不是原因、是下一步提示，翻译后仍照旧附在句尾。 */
function describeError(error: unknown): string {
  const reason = failureReasonFromError(error);
  return error instanceof ComfyUiRunApiError
    ? `${reason}${comfyUiRetryableSuffix(error.retryable)}`
    : reason;
}

/** 参数现值 → 编辑起点（number/int 用文本装，保住"没改"与"改成空"的区别）。 */
function initialFieldValue(parameter: ComfyUiDraftParameter): string | boolean {
  if (parameter.control === "boolean") return parameter.value === true;
  if (parameter.value === null || parameter.value === undefined) return "";
  return typeof parameter.value === "string" ? parameter.value : String(parameter.value);
}

export function ComfyUiRunConsolePanel({
  client,
  profiles = {},
  modelStatus = null,
  selectedId: controlledSelectedId,
  onSelect,
  onUse,
  exportHref,
  seedOverrides,
}: ComfyUiRunConsolePanelProps) {
  const [rows, setRows] = useState<ComfyUiWorkflowRow[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [innerSelectedId, setInnerSelectedId] = useState("");
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [draft, setDraft] = useState<ComfyUiDraftParameters | null>(null);
  const [draftLoading, setDraftLoading] = useState(false);
  const [draftError, setDraftError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string | boolean>>({});
  const [inputs, setInputs] = useState<ComfyUiInputImportResult[]>([]);
  const [uploading, setUploading] = useState(false);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [status, setStatus] = useState<ComfyUiRunStatus | null>(null);
  const [pollDone, setPollDone] = useState(false);
  const [dependencies, setDependencies] = useState<ComfyUiDependencies | null>(null);
  const [nodeLookup, setNodeLookup] = useState<ComfyUiNodeWorkflowDetail | null>(null);
  const [nodeInput, setNodeInput] = useState("");
  const [registerPrompt, setRegisterPrompt] = useState("");
  const [registerNode, setRegisterNode] = useState("");
  const [registerResult, setRegisterResult] = useState<ComfyUiRegisterRunResult | null>(null);
  const [opsText, setOpsText] = useState("");
  const [editResult, setEditResult] = useState<ComfyUiEditResult | null>(null);
  const [saveRunName, setSaveRunName] = useState("");
  const [saveRunMode, setSaveRunMode] = useState<"copy" | "overwrite">("copy");
  const [saveNodeInput, setSaveNodeInput] = useState("");
  const [saveNodeMode, setSaveNodeMode] = useState<"save" | "save_as">("save");
  const [saveNodeName, setSaveNodeName] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [errorText, setErrorText] = useState<string | null>(null);
  const inputFileRef = useRef<HTMLInputElement | null>(null);
  // seed 用 ref：草稿回来那一刻要读到**最新**的卡片参数（effect 的闭包可能落后一拍）。
  const seedRef = useRef(seedOverrides);
  seedRef.current = seedOverrides;

  const selectedId = controlledSelectedId ?? innerSelectedId;
  const setSelectedId = useCallback(
    (workflowId: string) => {
      setInnerSelectedId(workflowId);
      onSelect?.(workflowId);
    },
    [onSelect],
  );

  useEffect(() => {
    void (async () => {
      try {
        setRows(await client.listWorkflows());
      } catch (error) {
        setListError(describeError(error));
      }
    })();
  }, [client]);

  /** 选中变化：清掉上一条的引擎态（**不过期数据混下一条**）。 */
  const resetSelectionState = useCallback(() => {
    setDraft(null);
    setFields({});
    setInputs([]);
    setTaskId(null);
    setStatus(null);
    setDependencies(null);
    setEditResult(null);
    setOpsText("");
    setNotice(null);
    setErrorText(null);
  }, []);

  /** 拉参数草稿：**只在高级区展开时**发（页面打开不该因为引擎没起而报错）。 */
  const loadDraft = useCallback(
    async (workflowId: string) => {
      if (workflowId === "") return;
      setDraftLoading(true);
      setDraftError(null);
      try {
        const next = await client.draftParameters(workflowId);
        setDraft(next);
        const seeded: Record<string, string | boolean> = {};
        for (const parameter of next.draft_parameters) {
          const key = `${parameter.node_id}.${parameter.parameter}`;
          seeded[key] = seedRef.current?.[key] ?? initialFieldValue(parameter);
        }
        setFields(seeded);
      } catch (error) {
        setDraftError(describeError(error));
      } finally {
        setDraftLoading(false);
      }
    },
    [client],
  );

  // 卡片参数在草稿已回来后继续改：把改动并进字段（只并草稿里真有的键，不造幽灵参数）。
  // 依赖用对象的引用：页面只在真的改动时换新对象，故不会每渲染都重跑。
  useEffect(() => {
    if (seedOverrides === undefined) return;
    setFields((current) => {
      let changed = false;
      const next = { ...current };
      for (const [key, value] of Object.entries(seedOverrides)) {
        if (!(key in next) || next[key] === value) continue;
        next[key] = value;
        changed = true;
      }
      return changed ? next : current;
    });
  }, [seedOverrides]);

  /** 选件只落选中态；**清理与拉草稿都归下面那个 effect**（一处判据，别两处各拉一次）。 */
  const selectWorkflow = useCallback(
    (workflowId: string) => {
      setSelectedId(workflowId);
    },
    [setSelectedId],
  );

  // 受控换条（页面从左栏「使用」同步过来时走这条）与展开高级区时补拉草稿。
  const selectionRef = useRef<string>("");
  useEffect(() => {
    if (selectedId === selectionRef.current) {
      if (advancedOpen && selectedId !== "" && draft === null && !draftLoading && draftError === null) {
        void loadDraft(selectedId);
      }
      return;
    }
    selectionRef.current = selectedId;
    resetSelectionState();
    if (advancedOpen && selectedId !== "") void loadDraft(selectedId);
  }, [advancedOpen, draft, draftError, draftLoading, loadDraft, resetSelectionState, selectedId]);

  // 状态轮询：有 taskId 就先立即查一次，此后每 3 秒一次；终态停、出错停（不静默）。
  const stopRef = useRef(false);
  stopRef.current = pollDone;
  useEffect(() => {
    if (taskId === null) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const next = await client.runStatus(taskId);
        if (cancelled) return;
        setStatus(next);
        if (next.terminal) setPollDone(true);
      } catch (error) {
        if (!cancelled) {
          setErrorText(describeError(error));
          setPollDone(true);
        }
      }
    };
    void poll();
    const timer = window.setInterval(() => {
      if (stopRef.current) {
        window.clearInterval(timer);
        return;
      }
      void poll();
    }, STATUS_POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [client, taskId]);

  /** 改过的旋钮 → overrides（键＝`<节点id>.<输入名>`，inject 实读的键约定）。 */
  const collectOverrides = (): Record<string, unknown> | undefined => {
    if (draft === null) return undefined;
    const overrides: Record<string, unknown> = {};
    for (const parameter of draft.draft_parameters) {
      if (parameter.control === "media") continue;
      const key = `${parameter.node_id}.${parameter.parameter}`;
      const current = fields[key];
      const initial = initialFieldValue(parameter);
      if (current === undefined || current === initial) continue;
      if (parameter.control === "boolean") {
        overrides[key] = current === true;
        continue;
      }
      const text = String(current);
      if (parameter.control === "number" || parameter.control === "int") {
        const asNumber = Number(text);
        overrides[key] = Number.isFinite(asNumber) && text !== "" ? asNumber : text;
        continue;
      }
      overrides[key] = text;
    }
    return Object.keys(overrides).length > 0 ? overrides : undefined;
  };

  const uploadedImagePaths = (): string[] | undefined => {
    const images = inputs.filter((item) => item.media_kind === "image").map((item) => item.workspace_path);
    return images.length > 0 ? images : undefined;
  };

  const beginAction = () => {
    setNotice(null);
    setErrorText(null);
  };

  const handleUpload = async (file: File | undefined, mediaKind: string) => {
    if (file === undefined || uploading) return;
    beginAction();
    setUploading(true);
    try {
      const uploaded = await client.importInput(file, mediaKind);
      setInputs((current) => [...current, uploaded]);
    } catch (error) {
      setErrorText(describeError(error));
    } finally {
      setUploading(false);
    }
  };

  const handleSubmit = async () => {
    if (draft === null || selectedId === "") return;
    beginAction();
    setTaskId(null);
    setStatus(null);
    setPollDone(false);
    try {
      const result = await client.runWorkflow(selectedId, {
        overrides: collectOverrides(),
        imagePaths: uploadedImagePaths(),
      });
      setTaskId(result.task_id);
      setNotice(comfyUiRunSubmittedNotice(result.task_id));
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleRefreshStatus = async () => {
    if (taskId === null) return;
    beginAction();
    try {
      const next = await client.runStatus(taskId);
      setStatus(next);
      if (next.terminal) setPollDone(true);
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleSaveRun = async () => {
    if (taskId === null || saveRunName.trim() === "") return;
    beginAction();
    try {
      const result = await client.saveRunWorkflow(taskId, {
        mode: saveRunMode,
        name: saveRunName.trim(),
      });
      setNotice(comfyUiSavedWorkflowNotice(result.workflow_id));
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleDependencies = async () => {
    if (selectedId === "") return;
    beginAction();
    try {
      setDependencies(await client.dependencies(selectedId));
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleNodeLookup = async () => {
    if (nodeInput.trim() === "") return;
    beginAction();
    setNodeLookup(null);
    try {
      setNodeLookup(await client.nodeWorkflow(nodeInput.trim()));
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleRegisterRun = async () => {
    if (registerPrompt.trim() === "" || registerNode.trim() === "") return;
    beginAction();
    setRegisterResult(null);
    try {
      setRegisterResult(await client.registerRun(registerPrompt.trim(), registerNode.trim()));
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleBuildOps = () => {
    const overrides = collectOverrides() ?? {};
    const operations = Object.entries(overrides).map(([key, value]) => {
      const separator = key.indexOf(".");
      return {
        type: "set_node_parameter",
        node_id: key.slice(0, separator),
        parameter: key.slice(separator + 1),
        value,
      };
    });
    setOpsText(JSON.stringify(operations, null, 2));
  };

  const handleEditSubmit = async () => {
    if (selectedId === "" || opsText.trim() === "") return;
    beginAction();
    let operations: unknown;
    try {
      operations = JSON.parse(opsText);
    } catch (error) {
      setErrorText(`ops 不是合法 JSON：${describeError(error)}`);
      return;
    }
    if (!Array.isArray(operations)) {
      setErrorText("ops 必须是一个数组");
      return;
    }
    try {
      const result = await client.editWorkflow(selectedId, {
        operations,
        expectedSourceSha256: draft?.source_sha256,
      });
      setEditResult(result);
      setNotice(comfyUiEditAppliedNotice(result.operations_applied, result.issues.length));
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleSaveNode = async () => {
    if (saveNodeInput.trim() === "") return;
    beginAction();
    try {
      const result = await client.saveNodeWorkflow(saveNodeInput.trim(), {
        mode: saveNodeMode,
        ...(saveNodeMode === "save_as" ? { name: saveNodeName.trim() } : {}),
      });
      setNotice(comfyUiSavedNodeNotice(result.workflow_id));
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const params = draft?.draft_parameters ?? [];
  const selectedProfileState = selectedId === "" ? undefined : profiles[selectedId];
  const selectedProfile =
    selectedProfileState?.status === "ready" ? selectedProfileState.profile : null;
  const readiness =
    selectedProfile === null ? null : summarizeModelReadiness(selectedProfile.models, modelStatus);

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3"
      data-testid="comfyui-run-panel"
    >
      <header className="flex flex-col gap-0.5">
        <h2 className="m-0 text-sm font-medium">{COMFYUI_RUN_CONSOLE_TITLE}</h2>
        <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_RUN_CONSOLE_SUBTITLE}</p>
      </header>

      <label className="flex items-center gap-1.5 text-xs">
        {COMFYUI_RUN_PICKER_LABEL}
        <select
          value={selectedId}
          className="h-7 min-w-0 flex-1 rounded-sm border border-border bg-background px-1 text-xs"
          data-testid="comfyui-run-picker"
          onChange={(event) => selectWorkflow(event.target.value)}
        >
          <option value="">—</option>
          {(rows ?? []).map((row) => (
            <option key={row.id} value={row.id}>
              {row.title}
            </option>
          ))}
        </select>
      </label>

      {listError !== null ? (
        <p role="alert" className="text-xs text-destructive">
          {listError}
        </p>
      ) : null}
      {notice !== null ? (
        <p role="status" data-testid="comfyui-run-notice" className="text-xs">
          {notice}
        </p>
      ) : null}
      {errorText !== null ? (
        <p role="alert" data-testid="comfyui-run-error" className="text-xs text-destructive">
          {errorText}
        </p>
      ) : null}

      {selectedId === "" ? (
        <p className="m-0 text-[11px] text-muted-foreground" data-testid="comfyui-run-empty">
          {COMFYUI_RUN_NOTHING_SELECTED}
        </p>
      ) : (
        <section className="flex flex-col gap-2" data-testid="comfyui-run-profile">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <p className="m-0 min-w-0 truncate text-xs font-medium">
              {rows?.find((row) => row.id === selectedId)?.title ?? selectedId}
            </p>
            {selectedProfile?.mediaType != null ? (
              <Badge variant="secondary">{workflowMediaTypeLabel(selectedProfile.mediaType)}</Badge>
            ) : null}
          </div>

          <div className="flex flex-col gap-1">
            <p className="m-0 text-[11px] font-medium">{COMFYUI_RUN_PROFILE_TITLE}</p>
            {selectedProfile === null ? (
              <p className="m-0 text-[11px] text-muted-foreground">
                {selectedProfileState?.status === "failed"
                  ? selectedProfileState.error
                  : "正在读这条工作流的依赖…"}
              </p>
            ) : selectedProfile.params.length === 0 ? (
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_NO_PARAMS}</p>
            ) : (
              <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[11px]">
                {selectedProfile.params.map((param) => (
                  <div key={param.key} className="contents">
                    <dt className="m-0 text-muted-foreground">{param.label}</dt>
                    <dd className="m-0 truncate" title={param.value}>
                      {param.value}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </div>

          <p className="m-0 text-[11px] text-muted-foreground" data-testid="comfyui-run-profile-needs">
            要准备{selectedProfile === null ? "…" : workflowNeedsText(selectedProfile)}
          </p>

          {readiness !== null ? (
            <div className="flex flex-col gap-0.5">
              <p className="m-0 text-[11px] text-muted-foreground" data-testid="comfyui-run-profile-models">
                {comfyUiModelReadyLabel(readiness)}
              </p>
              {readiness.missing > 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  <p className="m-0 text-[11px] text-muted-foreground">
                    {comfyUiMissingModelsHint(readiness.missing)}
                  </p>
                  <a
                    href={COMFYUI_LIBRARY_MODELS_HREF}
                    className="text-[11px] text-accent-ink underline-offset-2 hover:underline"
                    data-testid="comfyui-run-profile-goto-models"
                  >
                    {COMFYUI_LIBRARY_GOTO_MODELS_LABEL}
                  </a>
                </div>
              ) : null}
            </div>
          ) : null}

          {onUse !== undefined || exportHref !== undefined ? (
            <div className="flex flex-wrap items-center gap-2">
              {onUse === undefined ? null : (
                <Button
                  type="button"
                  size="sm"
                  data-testid="comfyui-run-profile-use"
                  onClick={() => {
                    const run = onUse;
                    if (run === undefined) return;
                    beginAction();
                    void (async () => {
                      const failure = await run(selectedId);
                      if (failure !== null) setErrorText(failure);
                    })();
                  }}
                >
                  {COMFYUI_LIBRARY_USE_LABEL}
                </Button>
              )}
              {exportHref === undefined ? null : (
                <a
                  href={exportHref(selectedId)}
                  download
                  data-testid="comfyui-run-profile-export"
                  className="inline-flex h-7 cursor-pointer items-center justify-center rounded-sm border border-border bg-background px-2 text-xs hover:bg-secondary"
                >
                  {COMFYUI_LIBRARY_EXPORT_LABEL}
                </a>
              )}
            </div>
          ) : null}
        </section>
      )}

      <details
        className="group flex flex-col gap-2 rounded-sm border border-border"
        data-testid="comfyui-run-advanced"
        onToggle={(event) => setAdvancedOpen(event.currentTarget.open)}
      >
        <summary
          className="flex cursor-pointer list-none items-center gap-1.5 px-2 py-1.5 text-xs font-medium [&::-webkit-details-marker]:hidden"
          data-testid="comfyui-run-advanced-summary"
        >
          <ChevronRight
            aria-hidden="true"
            className="size-3.5 text-muted-foreground transition-transform group-open:rotate-90 motion-reduce:transition-none"
          />
          {COMFYUI_RUN_ADVANCED_SUMMARY}
        </summary>
        <div className="flex flex-col gap-3 px-2 pb-2" data-testid="comfyui-run-advanced-body">
          <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_RUN_ADVANCED_HINT}</p>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={selectedId === ""}
              data-testid="comfyui-run-dependencies-btn"
              onClick={() => void handleDependencies()}
            >
              {COMFYUI_RUN_DEPS_LABEL}
            </Button>
          </div>

          {draftError !== null ? (
            <p role="alert" className="text-xs text-destructive">
              {draftError}
            </p>
          ) : null}

          {dependencies !== null ? (
            <div
              data-testid="comfyui-run-dependencies"
              className="rounded-sm border border-border bg-secondary/40 px-2 py-1.5 text-[11px]"
            >
              <p>{comfyUiDependenciesLine(dependencies.models.length)}</p>
              {dependencies.models.length > 0 ? (
                <ul className="mt-1 list-disc pl-4 text-muted-foreground">
                  {dependencies.models.map((model) => (
                    <li key={`${model.directory}/${model.name}`}>
                      {model.name} · {model.directory}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="m-0 mt-1 text-muted-foreground">{COMFYUI_RUN_DEPS_HINT}</p>
              )}
            </div>
          ) : null}

          {draftLoading ? (
            <p className="m-0 text-xs text-muted-foreground">{COMFYUI_RUN_PARAMS_LOADING}</p>
          ) : null}

          {draft !== null ? (
            <section className="flex flex-col gap-2" data-testid="comfyui-run-params">
              <p className="m-0 text-xs font-medium">{COMFYUI_RUN_PARAMS_TITLE}</p>
              {draft.object_info_stale === true ? (
                <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_RUN_STALE_HINT}</p>
              ) : null}
              {params.length === 0 ? (
                <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_RUN_NO_PARAMS}</p>
              ) : null}
              {params.map((parameter) => {
                const key = `${parameter.node_id}.${parameter.parameter}`;
                const fieldValue = fields[key] ?? "";
                if (parameter.control === "media") {
                  return (
                    <p key={key} className="text-[11px] text-muted-foreground">
                      {parameter.label}（{parameter.node_id}.{parameter.parameter}）· {COMFYUI_RUN_MEDIA_HINT}
                    </p>
                  );
                }
                if (parameter.control === "boolean") {
                  return (
                    <label key={key} className="flex items-center gap-2 text-xs">
                      <input
                        type="checkbox"
                        checked={fieldValue === true}
                        data-testid={`comfyui-run-param-${parameter.node_id}-${parameter.parameter}`}
                        onChange={(event) =>
                          setFields((current) => ({ ...current, [key]: event.target.checked }))
                        }
                      />
                      {parameter.label}（{parameter.node_id}.{parameter.parameter}）
                    </label>
                  );
                }
                if (parameter.control === "enum" && Array.isArray(parameter.values)) {
                  return (
                    <label key={key} className="flex items-center gap-2 text-xs">
                      {parameter.label}
                      <select
                        value={String(fieldValue)}
                        className="h-7 rounded-sm border border-border bg-background px-1 text-xs"
                        data-testid={`comfyui-run-param-${parameter.node_id}-${parameter.parameter}`}
                        onChange={(event) =>
                          setFields((current) => ({ ...current, [key]: event.target.value }))
                        }
                      >
                        {parameter.values.map((value) => (
                          <option key={value} value={value}>
                            {value}
                          </option>
                        ))}
                      </select>
                    </label>
                  );
                }
                if (parameter.control === "textarea") {
                  return (
                    <label key={key} className="flex flex-col gap-1 text-xs">
                      {parameter.label}（{parameter.node_id}.{parameter.parameter}）
                      <textarea
                        value={String(fieldValue)}
                        rows={3}
                        className="rounded-sm border border-border bg-background px-2 py-1 text-xs"
                        data-testid={`comfyui-run-param-${parameter.node_id}-${parameter.parameter}`}
                        onChange={(event) =>
                          setFields((current) => ({ ...current, [key]: event.target.value }))
                        }
                      />
                    </label>
                  );
                }
                return (
                  <label key={key} className="flex items-center gap-2 text-xs">
                    {parameter.label}（{parameter.node_id}.{parameter.parameter}）
                    <input
                      type={parameter.control === "number" ? "number" : "text"}
                      value={String(fieldValue)}
                      className="h-7 w-40 rounded-sm border border-border bg-background px-2 text-xs"
                      data-testid={`comfyui-run-param-${parameter.node_id}-${parameter.parameter}`}
                      onChange={(event) =>
                        setFields((current) => ({ ...current, [key]: event.target.value }))
                      }
                    />
                  </label>
                );
              })}
            </section>
          ) : null}

          {draft !== null ? (
            <section className="flex flex-col gap-2" data-testid="comfyui-run-inputs">
              <p className="m-0 text-xs font-medium">{COMFYUI_RUN_INPUT_TITLE}</p>
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1.5 text-xs">
                  {COMFYUI_RUN_INPUT_KIND_LABEL}
                  <select
                    className="h-7 rounded-sm border border-border bg-background px-1 text-xs"
                    data-testid="comfyui-run-input-kind"
                    defaultValue="image"
                  >
                    {MEDIA_KINDS.map((kind) => (
                      <option key={kind} value={kind}>
                        {kind}
                      </option>
                    ))}
                  </select>
                </label>
                <input
                  ref={inputFileRef}
                  type="file"
                  className="hidden"
                  data-testid="comfyui-run-input-file"
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    const kindSelect = document.querySelector<HTMLSelectElement>(
                      '[data-testid="comfyui-run-input-kind"]',
                    );
                    event.target.value = "";
                    void handleUpload(file, kindSelect?.value ?? "image");
                  }}
                />
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={uploading}
                  data-testid="comfyui-run-input-upload"
                  onClick={() => inputFileRef.current?.click()}
                >
                  {COMFYUI_RUN_INPUT_UPLOAD_LABEL}
                </Button>
              </div>
              {inputs.length > 0 ? (
                <ul className="list-disc pl-4 text-[11px] text-muted-foreground">
                  {inputs.map((item) => (
                    <li key={item.filename}>
                      {item.filename} · {item.media_kind} · {item.workspace_path}
                    </li>
                  ))}
                </ul>
              ) : null}
            </section>
          ) : null}

          {draft !== null ? (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                data-testid="comfyui-run-submit"
                onClick={() => void handleSubmit()}
              >
                {COMFYUI_RUN_SUBMIT_LABEL}
              </Button>
            </div>
          ) : null}

          {taskId !== null ? (
            <section
              data-testid="comfyui-run-status"
              className="rounded-sm border border-border bg-secondary/40 px-2 py-1.5 text-[11px]"
            >
              <div className="flex flex-wrap items-center gap-2">
                <p className="m-0 font-medium">{COMFYUI_RUN_STATUS_LABEL}</p>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-testid="comfyui-run-status-refresh"
                  onClick={() => void handleRefreshStatus()}
                >
                  {COMFYUI_RUN_REFRESH_STATUS_LABEL}
                </Button>
                <span className="text-muted-foreground">
                  {status !== null && status.terminal ? COMFYUI_RUN_TERMINAL_HINT : COMFYUI_RUN_RUNNING_HINT}
                </span>
              </div>
              <p>{status === null ? "…" : comfyUiRunStatusLine(status)}</p>
              {status !== null && status.output_paths.length > 0 ? (
                <ul className="mt-1 list-disc pl-4 text-muted-foreground">
                  {status.output_paths.map((path) => (
                    <li key={path}>{path}</li>
                  ))}
                </ul>
              ) : null}
            </section>
          ) : null}

          {status !== null && status.succeeded_count > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex items-center gap-1.5 text-xs">
                {COMFYUI_RUN_SAVE_RUN_NAME_LABEL}
                <input
                  type="text"
                  value={saveRunName}
                  className="h-7 w-40 rounded-sm border border-border bg-background px-2 text-xs"
                  data-testid="comfyui-run-save-run-name"
                  onChange={(event) => setSaveRunName(event.target.value)}
                />
              </label>
              <select
                value={saveRunMode}
                className="h-7 rounded-sm border border-border bg-background px-1 text-xs"
                data-testid="comfyui-run-save-run-mode"
                onChange={(event) => setSaveRunMode(event.target.value as "copy" | "overwrite")}
              >
                <option value="copy">copy</option>
                <option value="overwrite">overwrite</option>
              </select>
              <Button
                type="button"
                size="sm"
                disabled={saveRunName.trim() === ""}
                data-testid="comfyui-run-save-run"
                onClick={() => void handleSaveRun()}
              >
                {COMFYUI_RUN_SAVE_RUN_LABEL}
              </Button>
            </div>
          ) : null}

          {draft !== null ? (
            <section className="flex flex-col gap-2" data-testid="comfyui-run-edit">
              <p className="m-0 text-xs font-medium">{COMFYUI_RUN_EDIT_TITLE}</p>
              <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_RUN_EDIT_HINT}</p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-testid="comfyui-run-build-ops"
                  onClick={handleBuildOps}
                >
                  {COMFYUI_RUN_EDIT_BUILD_LABEL}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  data-testid="comfyui-run-edit-submit"
                  onClick={() => void handleEditSubmit()}
                >
                  {COMFYUI_RUN_EDIT_SUBMIT_LABEL}
                </Button>
              </div>
              <textarea
                value={opsText}
                rows={4}
                placeholder="[]"
                className="rounded-sm border border-border bg-background px-2 py-1 font-mono text-[11px]"
                data-testid="comfyui-run-ops"
                onChange={(event) => setOpsText(event.target.value)}
              />
              {editResult !== null ? (
                <p data-testid="comfyui-run-edit-result" className="text-[11px] text-muted-foreground">
                  {comfyUiEditAppliedNotice(editResult.operations_applied, editResult.issues.length)}
                </p>
              ) : null}
            </section>
          ) : null}

          <section className="flex flex-col gap-2" data-testid="comfyui-run-side-tools">
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-xs">
                {COMFYUI_RUN_NODE_INPUT_LABEL}
                <input
                  type="text"
                  value={nodeInput}
                  className="h-7 w-40 rounded-sm border border-border bg-background px-2 text-xs"
                  data-testid="comfyui-run-node-input"
                  onChange={(event) => setNodeInput(event.target.value)}
                />
              </label>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="comfyui-run-node-lookup"
                onClick={() => void handleNodeLookup()}
              >
                {COMFYUI_RUN_NODE_LOOKUP_LABEL}
              </Button>
              {nodeLookup !== null ? (
                <p data-testid="comfyui-run-node-result" className="text-[11px] text-muted-foreground">
                  {nodeLookup.title} · {nodeLookup.current_workflow_id} · {nodeLookup.state}
                </p>
              ) : null}
            </div>

            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-xs">
                {COMFYUI_RUN_REGISTER_PROMPT_LABEL}
                <input
                  type="text"
                  value={registerPrompt}
                  className="h-7 w-40 rounded-sm border border-border bg-background px-2 text-xs"
                  data-testid="comfyui-run-register-prompt"
                  onChange={(event) => setRegisterPrompt(event.target.value)}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs">
                {COMFYUI_RUN_REGISTER_NODE_LABEL}
                <input
                  type="text"
                  value={registerNode}
                  className="h-7 w-40 rounded-sm border border-border bg-background px-2 text-xs"
                  data-testid="comfyui-run-register-node"
                  onChange={(event) => setRegisterNode(event.target.value)}
                />
              </label>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="comfyui-run-register-btn"
                onClick={() => void handleRegisterRun()}
              >
                {COMFYUI_RUN_REGISTER_LABEL}
              </Button>
              {registerResult !== null ? (
                <p data-testid="comfyui-run-register-result" className="text-[11px] text-muted-foreground">
                  {comfyUiRegisteredRunNotice(
                    registerResult.summary.queuedCount,
                    registerResult.summary.runningCount,
                  )}
                </p>
              ) : null}
            </div>

            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-xs">
                source_node_id
                <input
                  type="text"
                  value={saveNodeInput}
                  className="h-7 w-40 rounded-sm border border-border bg-background px-2 text-xs"
                  data-testid="comfyui-run-save-node-input"
                  onChange={(event) => setSaveNodeInput(event.target.value)}
                />
              </label>
              <label className="flex flex-col gap-1 text-xs">
                {COMFYUI_RUN_SAVE_NODE_MODE_LABEL}
                <select
                  value={saveNodeMode}
                  className="h-7 rounded-sm border border-border bg-background px-1 text-xs"
                  data-testid="comfyui-run-save-node-mode"
                  onChange={(event) => setSaveNodeMode(event.target.value as "save" | "save_as")}
                >
                  <option value="save">save</option>
                  <option value="save_as">save_as</option>
                </select>
              </label>
              {saveNodeMode === "save_as" ? (
                <label className="flex flex-col gap-1 text-xs">
                  {COMFYUI_RUN_SAVE_NODE_NAME_LABEL}
                  <input
                    type="text"
                    value={saveNodeName}
                    className="h-7 w-40 rounded-sm border border-border bg-background px-2 text-xs"
                    data-testid="comfyui-run-save-node-name"
                    onChange={(event) => setSaveNodeName(event.target.value)}
                  />
                </label>
              ) : null}
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="comfyui-run-save-node"
                onClick={() => void handleSaveNode()}
              >
                {COMFYUI_RUN_SAVE_NODE_LABEL}
              </Button>
            </div>
          </section>
        </div>
      </details>
    </div>
  );
}
