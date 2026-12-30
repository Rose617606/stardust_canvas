/** ComfyUI 编辑器与跑存半（B8）—— 运行台的路径常量、形状与文案。
 *
 * 路径照实来自四个路由 py 的逐条实读：
 *
 * | 前端这条 | 路由 | 出处（py 行号） |
 * |---|---|---|
 * | `COMFYUI_WORKFLOWS_DRAFT_PARAMETERS_API_PATH`（POST） | `/api/comfyui/workflows/draft-parameters` | `workflow_draft_params.py` 的 `DRAFT_PARAMETERS_PATH`／`draft_parameters_route`（路由处理函数） |
 * | `COMFYUI_INPUTS_IMPORT_API_PATH`（POST multipart `file`＋`media_kind`） | `/api/comfyui/inputs/import` | `comfyui_inputs.py` 的 `INPUT_IMPORT_PATH`／`import_comfyui_input`（路由） |
 * | `comfyuiWorkflowRunPath(id)`（POST） | `/api/comfyui/workflows/{id}/run` | `workflow_run.py` 的 `WORKFLOW_RUN_PATH` |
 * | `comfyuiRunStatusPath(id)`（GET） | `/api/comfyui/runs/{id}/status` | `src/server/routers/comfyui_workflows.py` 的 `RUN_STATUS_PATH` |
 * | `comfyuiWorkflowDependenciesPath(id)`（GET） | `…/dependencies` | `workflow_dependencies_route`（py） |
 * | `comfyuiNodeWorkflowPath(id)`（GET） | `/api/comfyui/node-workflows/{id}` | `NODE_WORKFLOWS_PATH`（py） |
 * | `COMFYUI_RUNS_API_PATH`（POST 注册） | `/api/comfyui/runs` | `RUNS_REGISTER_PATH`（py） |
 * | `COMFYUI_WORKFLOWS_EDIT_API_PATH`（POST） | `/api/comfyui/workflows/edit` | `WORKFLOWS_EDIT_PATH`（py） |
 * | `COMFYUI_WORKFLOWS_SAVE_NODE_API_PATH`（POST） | `/api/comfyui/workflows/save-node-workflow` | `WORKFLOWS_SAVE_NODE_PATH`（py） |
 * | `comfyuiRunSaveWorkflowPath(id)`（POST） | `/api/comfyui/runs/{id}/save-workflow` | `RUN_SAVE_WORKFLOW_PATH`（py） |
 *
 * ★ **executable／editable 两条不在本文件**（记录不做前端 UI）：它们是**编译器胶水面**
 * （`PUT …/executable|editable`），本仓无该生产者——
 * 全表 G 行原判「等价能力走 G-29 配方快照＋备货」／「轻档＝导出→G-10 导入闭环」照实。
 * 不造死客户端方法（同例：B5 复核的死构造器）。
 *
 * ## 文案出处
 *
 * 运行台是**本仓自造面**——各文案在注释里逐条标"本仓加法"；能对上语言词表的另行标。
 */

/** 参数草稿（`POST`，体 `{workflow_id}` 或 `{source_node_id}`；G-12）。 */
export const COMFYUI_WORKFLOWS_DRAFT_PARAMETERS_API_PATH =
  "/api/comfyui/workflows/draft-parameters";

/** 参考图上传（`POST` multipart：`file` ＋ `media_kind`；G-13）。 */
export const COMFYUI_INPUTS_IMPORT_API_PATH = "/api/comfyui/inputs/import";

/** 注册外部跑批（`POST`，体 `{prompt_id, source_node_id}`；G-01）。 */
export const COMFYUI_RUNS_API_PATH = "/api/comfyui/runs";

/** 改图（`POST`，体 `{workflow_id|source_node_id, operations, [expected_source_sha256], …}`；G-27）。 */
export const COMFYUI_WORKFLOWS_EDIT_API_PATH = "/api/comfyui/workflows/edit";

/** 存件（`POST`，体 `{source_node_id, mode, [name]}`；G-28）。 */
export const COMFYUI_WORKFLOWS_SAVE_NODE_API_PATH = "/api/comfyui/workflows/save-node-workflow";

// ── 带路径参数的构造器（住在客户端件里，同例＝comfyuiLibraryApi）────────────

// ── 形状（逐条对齐四个 py 的实读）────────────────────────────────────────

/** 草稿旋钮一项（`workflow_draft_params.py` 的 `KEY_NODE_ID` 一族，键序）。 */
export interface ComfyUiDraftParameter {
  node_id: string;
  parameter: string;
  label: string;
  control: string;
  value: unknown;
  values?: string[];
  min?: number;
  max?: number;
  step?: number;
  integer?: boolean;
  media_kind?: string;
}

/** `POST …/draft-parameters` 的 200 体（条件键：`source_node_id`／`object_info_stale`）。 */
export interface ComfyUiDraftParameters {
  workflow_id: string;
  workflow_title: string;
  source_node_id?: string;
  source_sha256: string;
  draft_parameters: ComfyUiDraftParameter[];
  object_info_stale?: boolean;
}

/** `POST …/inputs/import` 的 200 体（定名·媒种·工作区相对路径）。 */
export interface ComfyUiInputImportResult {
  filename: string;
  media_kind: string;
  workspace_path: string;
}

/** `POST …/run` 的 200 体（提交即回，进度走状态口）。 */
export interface ComfyUiRunResult {
  ok: boolean;
  task_id: string;
}

/** 批状态里一条 run（`src/server/routers/comfyui_workflows.py` 的 `run_status_route`）。 */
export interface ComfyUiRunStatusEntry {
  prompt_id: string;
  index: number;
  status: string;
  output_paths: string[];
  output_node_ids: string[];
  error_code?: string;
}

/** `GET …/runs/{id}/status` 的 200 体（批状态＋`runs[]`，键序照实）。 */
export interface ComfyUiRunStatus {
  batch_id: string;
  workflow_id: string;
  source_node_id: string;
  status: string;
  terminal: boolean;
  requested_count: number;
  submitted_count: number;
  queued_count: number;
  running_count: number;
  materializing_count: number;
  succeeded_count: number;
  failed_count: number;
  completed_count: number;
  workflow_title?: string;
  elapsed_ms: number;
  revision: number;
  has_temporary_inputs: boolean;
  requires_workflow_save: boolean;
  runs: ComfyUiRunStatusEntry[];
  output_paths: string[];
  output_node_ids: string[];
}

/** `GET …/dependencies` 的 200 体（`models` 对本仓语料恒空——记录过的偏组）。 */
export interface ComfyUiDependencies {
  workflow_id: string;
  models: { name: string; directory: string }[];
}

/** `GET /api/comfyui/node-workflows/{id}` 的 200 体（`detail` 键表，条件键按档出现）。 */
export interface ComfyUiNodeWorkflowDetail {
  id: string;
  name: string;
  title: string;
  source: string;
  node_count: number;
  node_types: string[];
  inputs: unknown[];
  outputs: unknown[];
  link_count: number;
  source_node_id: string;
  effective_source: string;
  source_sha256: string;
  current_workflow_id: string;
  source_template_id?: string;
  state: string;
  has_unsaved_changes: boolean;
}

/** `POST /api/comfyui/runs` 的 200 体（`summary` 是**全表** reduce）。 */
export interface ComfyUiRegisterRunResult {
  prompt_id: string;
  registered: boolean;
  summary: { queuedCount: number; runningCount: number };
}

/** `POST …/edit` 的 200 体（回体不带 `output`；`source_node_id` 条件键）。 */
export interface ComfyUiEditResult {
  saved: boolean;
  workflow_id: string;
  source_node_id?: string;
  source_sha256: string;
  operations_applied: number;
  issues: { node_id: string; parameter: string; media_kind: string }[];
}

/** `POST …/save-node-workflow` 的 200 体。 */
export interface ComfyUiSaveNodeResult {
  saved: boolean;
  mode: "save" | "save_as";
  workflow_id: string;
  source_node_id: string;
  source_sha256: string;
}

/** `POST …/runs/{id}/save-workflow` 的 200 体。 */
export interface ComfyUiSaveRunResult {
  saved: boolean;
  mode: "copy" | "overwrite";
  source_run_id: string;
  source_workflow_id: string;
  workflow_id: string;
}

// ── 文案（运行台＝本仓自造面；「」里是逐句正文）───────────────────────────

/** 面板标题（**本仓加法**）。
 *  ★ P-306 产品化：右栏从「引擎工具台」翻成**「使用工作流」**——先答「要什么／能不能用」，
 *  引擎那些旋钮进下面的「手动试跑（高级）」。 */
export const COMFYUI_RUN_CONSOLE_TITLE = "使用工作流";
/** 副标题（**改写**：按「选中的这条」说话，通用引导只留一句它真有的事——
 *  「工作流各种各样 传参考图？」）。 */
export const COMFYUI_RUN_CONSOLE_SUBTITLE = "先看这条工作流要什么、能不能用；要拧旋钮再展开高级";

/** 高级区的开合标题（`<details>` 的 summary）。 */
export const COMFYUI_RUN_ADVANCED_SUMMARY = "手动试跑（高级）";
export const COMFYUI_RUN_ADVANCED_HINT =
  "引擎层的参数、素材上传、提交与状态都在这一块；不用它也能把工作流放到画布。";

/** 没选中的引导（不再是那套五步流水线文案）。 */
/** UX-08（第 5.7 节）：未选择时明说"从左侧选择后可试跑"，并把执行（试跑）与编辑（在 ComfyUI 编辑）分开。 */
export const COMFYUI_RUN_NOTHING_SELECTED =
  "从左侧选择一条工作流后可在这里试跑（执行）；要改参数或结构，点卡片上的「在 ComfyUI 编辑」（编辑）。";

/** 产品层的「能调什么」小标题（画像里的可调项，不是引擎旋钮面）。 */
export const COMFYUI_RUN_PROFILE_TITLE = "这个工作流可以调整哪些参数";

export const COMFYUI_RUN_PICKER_LABEL = "工作流";
export const COMFYUI_RUN_PARAMS_LOADING = "正在拉参数草稿…";
export const COMFYUI_RUN_PARAMS_TITLE = "参数（改动才会随本次运行发出）";
/** 媒体输入格的说明（媒体不吃标量覆盖，走参考图绑定——已记录在案）。 */
export const COMFYUI_RUN_MEDIA_HINT = "媒体输入：走下方参考图上传";
export const COMFYUI_RUN_NO_PARAMS = "这条工作流没有可调旋钮";
export const COMFYUI_RUN_STALE_HINT = "说明书不全可信（降级来的）——参数范围可能缺";

export const COMFYUI_RUN_INPUT_TITLE = "素材上传（图片会自动挂进本次运行）";
export const COMFYUI_RUN_INPUT_UPLOAD_LABEL = "上传";
export const COMFYUI_RUN_INPUT_KIND_LABEL = "媒种";

export const COMFYUI_RUN_SUBMIT_LABEL = "提交运行";
export const COMFYUI_RUN_STATUS_LABEL = "运行状态";
export const COMFYUI_RUN_REFRESH_STATUS_LABEL = "查状态";
export const COMFYUI_RUN_TERMINAL_HINT = "已终态";
export const COMFYUI_RUN_RUNNING_HINT = "在途（每 3 秒自动查一次）";

export const COMFYUI_RUN_SAVE_RUN_LABEL = "存为工作流";
export const COMFYUI_RUN_SAVE_RUN_NAME_LABEL = "新名";

export const COMFYUI_RUN_DEPS_LABEL = "依赖";
export const COMFYUI_RUN_DEPS_HINT =
  "引擎没报模型依赖（本机库存的是可执行格式，不带界面格式的模型标注）；卡片上那份依赖是页面自己从图里读的。";

export const COMFYUI_RUN_NODE_LOOKUP_LABEL = "按节点查";
export const COMFYUI_RUN_NODE_INPUT_LABEL = "画布节点 id";

export const COMFYUI_RUN_REGISTER_LABEL = "登记外部跑批";
export const COMFYUI_RUN_REGISTER_PROMPT_LABEL = "prompt_id";
export const COMFYUI_RUN_REGISTER_NODE_LABEL = "source_node_id";

export const COMFYUI_RUN_EDIT_TITLE = "改图（ops）";
export const COMFYUI_RUN_EDIT_BUILD_LABEL = "用旋钮改动生成 ops";
export const COMFYUI_RUN_EDIT_SUBMIT_LABEL = "提交编辑";
export const COMFYUI_RUN_EDIT_HINT =
  "ops 是本仓的编辑语言（set_node_parameter 等五种；`<节点id>.<输入名>` 键约定照 inject 实读）";

export const COMFYUI_RUN_SAVE_NODE_LABEL = "存件";
export const COMFYUI_RUN_SAVE_NODE_MODE_LABEL = "模式";
export const COMFYUI_RUN_SAVE_NODE_NAME_LABEL = "新名（save_as）";

// ── 回话模板（本仓加法）───────────────────

export function comfyUiRunSubmittedNotice(taskId: string): string {
  return `已提交运行 · 任务 ${taskId}`;
}
export function comfyUiRunStatusLine(status: ComfyUiRunStatus): string {
  return `${status.status} · 排队 ${status.queued_count} / 运行 ${status.running_count} / 成功 ${status.succeeded_count} / 失败 ${status.failed_count}`;
}
export function comfyUiSavedWorkflowNotice(workflowId: string): string {
  return `已存为工作流 · ${workflowId}`;
}
export function comfyUiSavedNodeNotice(workflowId: string): string {
  return `已存件 · ${workflowId}`;
}
export function comfyUiRegisteredRunNotice(queued: number, running: number): string {
  return `已登记 · 排队 ${queued} / 运行 ${running}`;
}
export function comfyUiEditAppliedNotice(applied: number, issueCount: number): string {
  return `已保存 · 应用 ${applied} 条 · 缺输入 ${issueCount} 处`;
}
export function comfyUiDependenciesLine(count: number): string {
  return `${count} 个模型依赖`;
}
export function comfyUiRetryableSuffix(retryable: boolean): string {
  return retryable ? "（可重试）" : "";
}
