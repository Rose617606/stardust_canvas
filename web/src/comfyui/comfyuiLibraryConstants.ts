/** ComfyUI 库管理面（B7 · 库管理页半）—— 十条口的路径常量、形状与文案。
 *
 * 路径取自 `src/server/routers/comfyui_workflows.py` 的逐条实读（常量与装饰器一一对应）：
 *
 * | 前端这条 | 路由 | 出处（py 符号） |
 * |---|---|---|
 * | `COMFYUI_WORKFLOWS_API_PATH`（列举，GET） | `/api/comfyui/workflows` | `list_workflows_route` |
 * | `comfyuiWorkflowPath(id)`（详情 GET／删除 DELETE 共用） | `/api/comfyui/workflows/{workflow_id}` | `get_workflow_route`／`delete_workflow_route` |
 * | `comfyUiWorkflowExportPath(id)`（**浏览器取用型**） | `/api/comfyui/workflows/{workflow_id}/export` | `export_workflow_route`（**本仓自造口**） |
 * | `comfyuiWorkflowAgentAccessPath(id)`（PATCH） | `…/agent-access` | `set_agent_access_route` |
 * | `comfyuiWorkflowMetadataPath(id)`（PATCH） | `…/metadata` | `set_workflow_metadata_route` |
 * | `COMFYUI_WORKFLOWS_IMPORT_API_PATH`（POST multipart `file`） | `/api/comfyui/workflows/import` | `import_workflow_route` |
 * | `COMFYUI_WORKFLOWS_PREFLIGHT_API_PATH`（POST `{workflow_id}`） | `/api/comfyui/workflows/preflight` | `preflight_route` |
 * | `comfyuiWorkflowOpenPath(id)`（POST `{target,open_editor}`） | `…/open` | `open_workflow_route` |
 * | `comfyuiWorkflowClearDeletedBindingsPath(id)`（POST） | `…/clear-deleted-bindings` | `clear_deleted_bindings_route` |
 *
 * ## 文案出处
 *
 * 标注 `workflows.*` 的键沿用既有中文词表（键与句一一对应）。
 * 本仓自造的那几句（既有词表没有对位的动作，如「预检」「刷新」）在各自注释里
 * 明写"本仓加法"。
 */

/** 画布重载请求事件 —— 打开工作流成功后由面板喊、App 收听（见 `ComfyUiLibraryPanel` 的说明）。 */
export const CANVAS_RELOAD_EVENT_NAME = "flowforge:canvas-reload";

// ── 三条直用路径（无路径参数）──────────────────────────────────────────

/** 工作流清单（`GET`）。 */
export const COMFYUI_WORKFLOWS_API_PATH = "/api/comfyui/workflows";

/** 每条工作流货单声明的参数名（`GET`，批量；新增，给卡片按"manifest 真有的"
 *  过滤高频参数用）。 */
export const COMFYUI_WORKFLOWS_PARAM_KEYS_API_PATH = "/api/comfyui/workflows/param-keys";
export interface ComfyUiManifestParamKeysRow {
  id: string;
  params: string[];
}
export interface ComfyUiManifestParamKeys {
  workflows: ComfyUiManifestParamKeysRow[];
}

/** 工作流进货口（`POST` multipart 字段名 `file`）。 */
export const COMFYUI_WORKFLOWS_IMPORT_API_PATH = "/api/comfyui/workflows/import";

/** 跑前预检（`POST`，body `{workflow_id}`）。 */
export const COMFYUI_WORKFLOWS_PREFLIGHT_API_PATH = "/api/comfyui/workflows/preflight";

// ── 带路径参数的构造器不在这里（既有做法＝`assetCenterApi.ts`）────────────────
//
// 参数化路径的具名构造器（详情/agent-access/元数据/打开/清绑定/导出）**住在
// `comfyuiLibraryApi.ts`**：本仓对账的符号表是"全仓一张、同名不同值当场炸"，
// 同一族函数只许有一份声明。本文件只放**无参数的路径常量**＋形状＋文案。

// ── 形状（逐条对齐 `comfyui_workflows.py` 的实读）────────────────────────

/** 清单/详情共用的那一行（七个键，键序＝后端组装序，py 的 `_row`）。 */
export interface ComfyUiWorkflowRow {
  id: string;
  name: string;
  title: string;
  source: string;
  node_count: number;
  node_types: string[];
  agent_enabled: boolean;
}

/** `GET /api/comfyui/workflows` 的 200 体（外层信封 `{workflows}`，无分页）。 */
export interface ComfyUiWorkflowList {
  workflows: ComfyUiWorkflowRow[];
}

/** `PATCH …/agent-access` 的 200 体（`{workflow_id, agent_enabled}`）。 */
export interface ComfyUiAgentAccessResult {
  workflow_id: string;
  agent_enabled: boolean;
}

/** `DELETE …/{id}` 的 200 体（200＋两键；不是 204）。 */
export interface ComfyUiDeleteResult {
  workflow_id: string;
  deleted: boolean;
}

/** 预检 `issues` 的每项（`missing_input` 那一种；由 py 的 `_inspect_executable_inputs` 产出）。 */
export interface ComfyUiPreflightIssue {
  type: string;
  node_id: string;
  node_type: string;
  parameter: string;
  media_kind: string;
  current_value?: string;
}

/** `POST …/preflight` 的 200 体（键序＝原句书写序，py 的 `preflight_route` 回体）。 */
export interface ComfyUiPreflightResult {
  ready: boolean;
  workflow_id: string;
  workflow_title: string;
  source_node_id?: string;
  source_sha256: string;
  issues: ComfyUiPreflightIssue[];
  /** 界面格式派生字段恒空（本仓运行库只有提交格式；已记录差异）。 */
  model_dependencies: unknown[];
  input_values: unknown[];
}

/** `POST …/open-in-comfyui` 的 200 体（新口）。
 *
 *  - `opened`：`url` 是**回环**地址（只回 127.0.0.1/localhost；外部实例不给 URL）；
 *  - `external`：ComfyUI 可达但配置的是外部实例 ⇒ 前端不显示/不打开地址（P-364）。
 *
 *  不可达时不是这个体：409 `{code:"COMFYUI_NOT_RUNNING", message, retryable:true}`。 */
export interface ComfyUiEditorOpenResult {
  status: "opened" | "external" | string;
  workflow_id: string;
  url?: string;
  format?: string;
}

/** `POST …/open` 的 200 体（四档 status；`node_id`/`error` 按档出现，py 的 `open_workflow_route` 回体）。 */
export interface ComfyUiOpenResult {
  status: "workflow_not_found" | "failed" | "opened" | string;
  workflow_id: string;
  node_id?: string;
  error?: string;
}

/** `POST …/clear-deleted-bindings` 的 200 体（含"一条也没清"＝空表）。 */
export interface ComfyUiClearBindingsResult {
  workflow_id: string;
  cleared_node_ids: string[];
}

// ── 文案（P-305：**页面上不出现开源项目名**）────────────────────────────
//
// ★ 口径：页面文案不暴露开源项目名称。带项目名的句子（如 `ComfyUI Workflows`、
// 「从本地导入 ComfyUI JSON 文件」…）**逐句改写**，其余沿用既有中文词表的措辞与语气。
// 改写处的原句留在各自注释里，便于逐项对照。

/** 库面板的内容标题（`workflows.title` 原句带项目名——**去掉项目名**）。 */
export const COMFYUI_LIBRARY_TITLE = "工作流";
/** 副题（`workflows.subtitle` 原句侧重部署与调用方式）。
 *  改写理由：本页现在先答「要什么／能不能用」，部署与调用方式退到次要（见 P-305）。 */
export const COMFYUI_LIBRARY_SUBTITLE = "先把依赖看明白，再放进画布；导入、导出同样可用";

/** `workflows.search`（zh）。 */
export const COMFYUI_LIBRARY_SEARCH_PLACEHOLDER = "搜索工作流名称";
/** 刷新钮（**本仓加法**）。 */
export const COMFYUI_LIBRARY_REFRESH_LABEL = "刷新";
/** `workflows.importShort`（zh）。 */
export const COMFYUI_LIBRARY_IMPORT_LABEL = "导入";
/** 导入钮的 title（`workflows.importCardHint` 原句带项目名——去项目名）。 */
export const COMFYUI_LIBRARY_IMPORT_HINT = "挑一个本地的 JSON 工作流文件，装进本机的工作流库";
/** `workflows.loading`（zh）。 */
export const COMFYUI_LIBRARY_LOADING_LABEL = "正在加载工作流…";
/** `workflows.empty.mine`（zh）。 */
export const COMFYUI_LIBRARY_EMPTY_TITLE = "还没有我的工作流";
/** `workflows.empty.mineDescription`（zh）。 */
export const COMFYUI_LIBRARY_EMPTY_DESCRIPTION = "导入一个工作流，就能开始使用。";
/** `workflows.noMatch`（zh）。 */
export const COMFYUI_LIBRARY_NO_MATCH_TITLE = "没有符合条件的工作流";
/** `workflows.searchEmptyDescription`（zh）。 */
export const COMFYUI_LIBRARY_NO_MATCH_DESCRIPTION = "不妨换个关键词，或者把搜索条件清掉。";

/** 卡片**次操作**：整条工作流落到画布（既有能力保留，但不再是卡片的唯一价值）。 */
export const COMFYUI_LIBRARY_USE_LABEL = "在画布使用";
/** 详情（**本仓加法**：「查看」入口，抽屉里看全貌）。 */
export const COMFYUI_LIBRARY_DETAIL_LABEL = "详情";
/** 卡片上的「更多」菜单钮（aria 文案；现在只放导出／重命名／删除）。 */
export function comfyUiMoreActionsLabel(title: string): string {
  return `更多操作：${title}`;
}
/** `workflows.detail.back`（zh）——抽屉的返回/关闭语义。 */
export const COMFYUI_LIBRARY_DETAIL_BACK_LABEL = "返回工作流";
/** 改名/改简介（**本仓加法**）。卡片「更多」里叫「重命名」——
 *  与主操作「在 ComfyUI 中编辑」区分：那颗进 ComfyUI，这颗只改展示名。 */
export const COMFYUI_LIBRARY_EDIT_LABEL = "重命名";
/** `workflows.delete`（zh）。 */
export const COMFYUI_LIBRARY_DELETE_LABEL = "删除工作流";
/** 导出钮（**本仓加法**：导出路由本身即本仓自造口）。 */
export const COMFYUI_LIBRARY_EXPORT_LABEL = "导出";
/** @deprecated：诊断改为自动跑，按钮已撤。保留导出只为旧消费点/中间态不炸；
 *  新代码不要引用。 */
export const COMFYUI_LIBRARY_PREFLIGHT_LABEL = "检查能不能跑";
/** 预检通过（**本仓加法**，判据＝回体 `ready === true`）。现由加工面**自动跑**，
 *  不再是一颗按钮（诊断/排错项自动运行）。 */
export const COMFYUI_LIBRARY_PREFLIGHT_READY_LABEL = "输入都齐了，检查通过";
/** 预检报缺的前缀（**本仓加法**；逐条 issue 另行上屏——**不上屏节点 id 之外的字段名**）。 */
export const COMFYUI_LIBRARY_PREFLIGHT_ISSUES_LABEL = "还缺少这些输入";

// ── 卡片／抽屉的分区标题（本组件新增；每句只回答一个问题）────────────────────

export const COMFYUI_LIBRARY_TOOLBAR_FILTER_LABEL = "筛选";
export const COMFYUI_LIBRARY_FILTER_ALL = "全部";
export const COMFYUI_LIBRARY_FILTER_IMAGE = "图片";
export const COMFYUI_LIBRARY_FILTER_VIDEO = "视频";
/** 音频筛选位（「还有一个音频工作流 先放一个位置在那」）。
 *  本仓没有音频类 ComfyUI 工作流（语音走 TTS 接口）——这里只留位置，**不造假链路**。 */
export const COMFYUI_LIBRARY_FILTER_AUDIO = "音频";
export const COMFYUI_AUDIO_PLACEHOLDER_TITLE = "音频工作流";
export const COMFYUI_AUDIO_PLACEHOLDER_BODY =
  "语音生成请使用画布上的音频卡（生成语音）。";

/** 视频卡的首尾帧/参考图标识（从图里的输入位读；不是前端编的）。 */
export const COMFYUI_CARD_FRAME_FIRST = "首帧";
export const COMFYUI_CARD_FRAME_LAST = "尾帧";
export const COMFYUI_CARD_FRAME_BADGE = "首尾帧";
export function comfyUiCardReferenceBadge(count: number): string {
  return `参考图 ×${count}`;
}
export const COMFYUI_CARD_FRAME_HINT = "在编辑/详情里设置";
export const COMFYUI_CARD_NO_FRAME = "不支持首尾帧";

/** 卡片/抽屉里的一句话分区名。 */
export const COMFYUI_LIBRARY_SECTION_WHAT = "这个工作流用来做什么";
export const COMFYUI_LIBRARY_SECTION_PARAMS = "可以调整哪些参数";
export const COMFYUI_LIBRARY_SECTION_NEEDS = "需要准备什么";
export const COMFYUI_LIBRARY_SECTION_MODELS = "模型依赖";
export const COMFYUI_LIBRARY_SECTION_RESOURCES = "资源文件";
export const COMFYUI_LIBRARY_SECTION_COMPAT = "兼容性";
export const COMFYUI_LIBRARY_SECTION_LICENSE = "来源与许可";
export const COMFYUI_LIBRARY_SECTION_ACTIONS = "更多操作";
// ── Agent 可见性：**状态行，不是开关** ──────────────────────
//
// 「agent 默认可以用 这不要做成一个按钮」。旧数据里 `agent_enabled=false`
// 的条目照实说「当前不可用」，但**不给开关**——不把默认行为退化成配置项。

export const COMFYUI_LIBRARY_AGENT_DEFAULT_LABEL = "Agent 默认可用";
export const COMFYUI_LIBRARY_AGENT_DISABLED_LABEL = "当前不可用（旧数据中关闭了 Agent 调用）";

// ── 卡片状态（b5 第 10 节：**尚未确定**，本轮先放最小集「能否运行」）──────────────
//
// 「状态具体指哪几个」尚未确定；这里只落最小集：就绪 / 缺件，另加三种
// 不能运行的可辨识原因（读不出 / 认不出 / 不可用）。判据全部自动算，不是按钮。

export const COMFYUI_CARD_STATUS_READY = "就绪";
export const COMFYUI_CARD_STATUS_MISSING = "缺件";
export const COMFYUI_CARD_STATUS_CHECKING = "检查中…";
export const COMFYUI_CARD_STATUS_UNREADABLE = "读不出";
export const COMFYUI_CARD_STATUS_UNVERIFIED = "认不出";
export const COMFYUI_CARD_STATUS_UNKNOWN = "未知";
export const COMFYUI_CARD_STATUS_UNAVAILABLE = "不可用";

// ── 卡片高频参数的两句文案（键/上限的判据在 `workflowProfile.pickHighFrequencyParams`）──

export const COMFYUI_LIBRARY_NO_HIGH_FREQUENCY = "没有常用的可调项";
export function comfyUiMoreParamsLabel(hidden: number): string {
  return `其余 ${hidden} 项可在详情或 ComfyUI 中查看`;
}

// ── ComfyUI 前端编辑（「工作流编辑 是进入comfy ui 的前端界面进行修改」）────────
//
// 主操作不是自研参数编辑器：探活 → 安全打开地址 → 新窗口进 ComfyUI 前端。
// 本机库存的是提交（API）格式；ComfyUI 的 user workflows 目录要界面格式，故**不冒充**
// “带着工作流进去”——打开后提示用导出文件拖入加载（前端对 API 格式有 loadApiJson）。

/** 卡片/详情主操作（UX-08 第 5.7 节：与「试跑＝执行」在文案上区分——这颗是**编辑**）。 */
export const COMFYUI_CARD_CONFIGURE_LABEL = "在 ComfyUI 编辑";
/** 打开成功的回话：核对 ComfyUI 的工作流列表**不认 API 格式**（点开会报错），所以不写破文件，
 *  而是明说用导出文件拖入（前端对拖入的 API 格式走 `loadApiJson`）。 */
export const COMFYUI_EDITOR_OPENED_NOTE =
  "已打开 ComfyUI。这条工作流是提交（API）格式，无法直接加载到 ComfyUI 的工作流列表——请用下面的「导出这条工作流」，把 JSON 拖入 ComfyUI 窗口即可。";
export const COMFYUI_EDITOR_EXTERNAL_NOTE =
  "当前连接的是外部 ComfyUI 实例：地址不在此页显示，请在你自己的浏览器中打开；导出后拖入即可加载。";
export const COMFYUI_EDITOR_POPUP_BLOCKED =
  "浏览器拦住了新窗口——允许弹窗后再点一次「在 ComfyUI 编辑」。";
/** P-465：桌面桥的 `shell.openExternal` 没成功（IPC 拒绝/系统无默认浏览器）。
 *  不冒充「已打开」；页面同时给下面那条可点裸链。 */
export const COMFYUI_EDITOR_SYSTEM_BROWSER_FAILED =
  "系统浏览器没能打开 ComfyUI——点下面的链接直接打开。";
/** 打不开新窗口/系统浏览器时给用户的可点裸链（用户手势内的普通链接，不受弹窗限制）。 */
export const COMFYUI_EDITOR_DIRECT_LINK_LABEL = "直接打开 ComfyUI";
export const COMFYUI_EDITOR_NOT_RUNNING_TITLE = "ComfyUI 未运行";
export const COMFYUI_EDITOR_NOT_RUNNING_HINT =
  "若它尚未启动，新窗口只会连到一个打不开的页面。请先去「运行环境」里启动，再回到这里重新点击。";
export const COMFYUI_EDITOR_START_RUNTIME_LABEL = "启动 ComfyUI";
export const COMFYUI_EDITOR_STARTING_LABEL = "ComfyUI 正在启动…（冷启动大约需要 3 分钟）";
export const COMFYUI_EDITOR_RETRY_LABEL = "再试一次";
export const COMFYUI_EDITOR_ENV_LABEL = "前往环境自检";
/** 偏好页（环境自检就在那一页）。 */
export const COMFYUI_EDITOR_ENV_HREF = "#/preferences";
export const COMFYUI_EDITOR_EXPORT_LABEL = "导出这条工作流";
export function comfyUiEditorStartFailed(message: string): string {
  return `没能启动起来：${message}`;
}
export const COMFYUI_EDITOR_STARTED_NOTICE = "ComfyUI 已启动，可以再点一次「在 ComfyUI 编辑」。";

// ── 详情里的结构摘要（只读；不冒充编辑器）──────────────────────────────

export const COMFYUI_LIBRARY_SECTION_STRUCTURE = "结构";
export const COMFYUI_LIBRARY_STRUCTURE_NODE_TYPES_LABEL = "节点类型";
export const COMFYUI_LIBRARY_STRUCTURE_INPUTS_LABEL = "输入落点";
export const COMFYUI_LIBRARY_STRUCTURE_OUTPUT_LABEL = "产出";
export const COMFYUI_LIBRARY_STRUCTURE_NODE_TYPES_MAX = 10;

/** 「未验证」标（第三方/导入的工作流**认不出产出**时挂它，不当成坏件；空依赖不算）。
 *  判据只有一处：`useWorkflowProfiles` 的 `isUnverifiedProfileState`。 */
export const COMFYUI_LIBRARY_UNVERIFIED_BADGE = "未验证";
export const COMFYUI_LIBRARY_UNVERIFIED_HINT =
  "这条工作流的产出识别不出来（可能是从其他环境导出的），建议先打开详情查对。";

/** 画像读取中的一行（卡片/抽屉共用）。 */
export const COMFYUI_LIBRARY_PROFILE_LOADING = "正在读这条工作流的依赖…";
/** 画像读不出（**不冒充「没有依赖」**）。 */
export function comfyUiProfileFailedMessage(message: string): string {
  return `这条工作流的依赖读不出来：${message}`;
}

/** 模型就绪度那一行的说法（卡片上「模型 2/4 已装」）。
 *  ★ 三档别混：没模型 ≠ 全未知 ≠ 部分已装——「读不到模型包状态」时**不许**说成 0/4 已装
 *    （那是「缺 4 个」的谎）。 */
export function comfyUiModelReadyLabel(summary: {
  readonly total: number;
  readonly installed: number;
  readonly unknown: number;
}): string {
  if (summary.total === 0) return "不需要模型文件";
  if (summary.unknown === summary.total) return "模型状态未知";
  return `模型 ${summary.installed}/${summary.total} 已装`;
}
/** 缺件提示（抽屉里那句可行动的）。 */
export function comfyUiMissingModelsHint(missing: number): string {
  return `还缺 ${missing} 个模型文件，去模型台安装后即可使用。`;
}
export const COMFYUI_LIBRARY_GOTO_MODELS_LABEL = "去模型台";
/** 模型包页面在壳里的 hash 路由（`shellConstants` 的页 id；链接直接用，不绕一层导航 API）。 */
export const COMFYUI_LIBRARY_MODELS_HREF = "#/models";

/** 卡片最后一行：可调项数 ＋ 节点数（**不写「节点类型数」**——那是引擎词汇，P-306 口径）。 */
export function comfyUiCardMetaLabel(paramCount: number | null, nodeCount: number): string {
  return paramCount === null
    ? `节点数 ${nodeCount}`
    : `可调 ${paramCount} 项 · 总计 ${nodeCount} 个节点`;
}

/** 没有可调项时的说法（不是错误，是事实）。 */
export const COMFYUI_LIBRARY_NO_PARAMS = "此工作流没有可调的参数";
export const COMFYUI_LIBRARY_NO_NEEDS = "只要一段文字提示";
export const COMFYUI_LIBRARY_NO_MODELS = "不需要模型文件";

/** 兼容性三格（环境自检的那三条，逐格给一句人话结论）。 */
export const COMFYUI_LIBRARY_COMPAT_ENGINE = "本地引擎";
export const COMFYUI_LIBRARY_COMPAT_GPU = "显卡";
export const COMFYUI_LIBRARY_COMPAT_VRAM = "显存";
export const COMFYUI_LIBRARY_COMPAT_LOADING = "正在检查这台机器的环境…";
export const COMFYUI_LIBRARY_COMPAT_VERDICT_OK = "当前机器满足运行条件";
export const COMFYUI_LIBRARY_COMPAT_VERDICT_ATTENTION = "这台机器还差一项";
export const COMFYUI_LIBRARY_COMPAT_VERDICT_UNKNOWN = "这台机器的信息暂时取不到";

/** 来源一行的两种来源（**本仓加法**：清单口不区分随包/导入，这里照实说一半）。 */
export const COMFYUI_LIBRARY_SOURCE_LABEL = "来源";
export const COMFYUI_LIBRARY_SOURCE_LOCAL = "本机工作流库（随包提供或由你导入）";
export const COMFYUI_LIBRARY_LICENSE_LABEL = "模型许可";
export const COMFYUI_LIBRARY_LICENSE_MISSING = "清单中未标注许可";

/** `workflows.edit.title`（zh）。 */
export const COMFYUI_LIBRARY_EDIT_DIALOG_TITLE = "重命名工作流";
/** `workflows.edit.description`（zh）。 */
export const COMFYUI_LIBRARY_EDIT_DIALOG_DESCRIPTION = "修改工作流在 Hub 中显示的名称与简介。";
/** `workflows.edit.nameLabel`（zh）。 */
export const COMFYUI_LIBRARY_EDIT_NAME_LABEL = "工作流名称";
/** `workflows.edit.summaryLabel`（zh）。 */
export const COMFYUI_LIBRARY_EDIT_SUMMARY_LABEL = "工作流简介";
/** `workflows.edit.summaryPlaceholder`（zh，长句）。 */
export const COMFYUI_LIBRARY_EDIT_SUMMARY_PLACEHOLDER =
  "说明这个工作流的用途、适用场景和预期结果，便于 Agent 判断何时调用。例如：把产品图生成多角度展示图，用于电商商品展示。";
/** `workflows.edit.nameLabel` 那一格的上界（80）。 */
export const COMFYUI_LIBRARY_NAME_MAX_LENGTH = 80;
/** 简介上界（300）。 */
export const COMFYUI_LIBRARY_SUMMARY_MAX_LENGTH = 300;
/** 通用保存/取消（中文即这两词）。 */
export const COMFYUI_LIBRARY_SAVE_LABEL = "保存";
export const COMFYUI_LIBRARY_CANCEL_LABEL = "取消";

/** `workflows.delete.title`（zh）。 */
export const COMFYUI_LIBRARY_DELETE_DIALOG_TITLE = "确定删除此工作流？";
/** `workflows.delete.description`（zh 模板，`{{name}}` 换成行标题；引号是**原句的 ASCII 引号**）。 */
export function comfyUiDeleteConfirmDescription(name: string): string {
  return `"${name}" 以及其中已保存的可执行数据会被永久删除。`;
}
/** `workflows.delete.confirm`（zh）。 */
export const COMFYUI_LIBRARY_DELETE_CONFIRM_LABEL = "删除";

/** `workflows.importSuccess`（zh）。 */
export const COMFYUI_LIBRARY_IMPORT_SUCCESS_NOTICE = "工作流已导入";
/** `workflows.importFailed`（zh 模板）。 */
export function comfyUiImportFailedMessage(message: string): string {
  return `导入工作流未成功：${message}`;
}
/** `workflows.delete.success`（zh）。 */
export const COMFYUI_LIBRARY_DELETE_SUCCESS_NOTICE = "工作流已删除";
/** `workflows.delete.failed`（zh 模板）。 */
export function comfyUiDeleteFailedMessage(message: string): string {
  return `删除工作流未成功：${message}`;
}
/** `workflows.addedToCanvas`（zh）——原句「ComfyUI 工作流已添加到画布」去项目名。 */
export const COMFYUI_LIBRARY_OPENED_NOTICE = "已添加到画布";
/** `workflows.addFailed`（zh 模板）——同上。 */
export function comfyUiAddFailedMessage(message: string): string {
  return `添加工作流失败：${message}`;
}
/** 保存失败（**本仓加法**：把服务端原句接在稳定前缀后）。 */
export function comfyUiSaveFailedMessage(message: string): string {
  return `保存失败：${message}`;
}
/** `home.comfyWorkflows.agentAccessLabel`（zh 模板）——开关的 aria 文案。 */
export function comfyUiAgentAccessLabel(name: string): string {
  return `Agent 可调用「${name}」`;
}
/** 本仓加法的两枚徽章（Agent 可见性）。 */
export const COMFYUI_LIBRARY_AGENT_VISIBLE_LABEL = "Agent 可见";
export const COMFYUI_LIBRARY_AGENT_HIDDEN_LABEL = "Agent 看不到";
/** 计数文案（`workflows.nodes`／`workflows.nodeTypes`（zh）＋数字，形制同卡片摘要行）。 */
export function comfyUiNodeCountLabel(count: number): string {
  return `${count} 节点`;
}
export function comfyUiNodeTypeCountLabel(count: number): string {
  return `节点类型数：${count}`;
}
/** 清绑定回话（**本仓加法**：「已清理 N 处画布绑定」是本仓的说法）。 */
export function comfyUiClearedBindingsLabel(count: number): string {
  return `已清理 ${count} 处画布绑定`;
}
