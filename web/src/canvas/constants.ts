/** 前端画布常量。
 *
 * 本文件只放**跨模块共享且取值必须唯一**的协议常量与几何常量：协议头名字、
 * 网关路径、落盘口径、群组与生成任务的接口契约。凡是两处各写一份就会漂的值
 * 都收在这里，调用方一律从这里取，不许内联副本。
 */

// ── 画布协议头 ──────────────────────────────────────────────────────────────

/** 写入序列号头：整份保存时带上本客户端的单调序号，服务端据此识别写入者。 */
export const WRITER_REVISION_HEADER = "x-stardust-canvas-writer-revision";

/** 版本凭证的两根头（本仓扩展）：载入时从 `GET /api/canvas` 的响应头领一张
 *  （盘上内容的稳定哈希），每次整份保存作为请求头带回；不符或缺失时服务端
 *  以 `CANVAS_STALE_VERSION_REJECTED` 拒绝（409）。命名仍用 `x-stardust-canvas-*`
 *  的 house 风格，后端同名常量在 `server/app.py`。 */
export const CANVAS_VERSION_HEADER = "x-stardust-canvas-version";
export const CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version";

/** 写者栅栏的两根头：服务端未配置栅栏环境变量时整体不生效，但客户端照发——
 *  开不开栅栏是服务端的部署决定，请求形状不因此改变。 */
export const WORKSPACE_INSTANCE_HEADER = "x-stardust-workspace-instance";
export const WORKSPACE_GENERATION_HEADER = "x-stardust-workspace-generation";

/** 会话标签头：不透明字符串，服务端只记日志与 `task:completed`，不参与判定。 */
export const SESSION_ID_HEADER = "x-session-id";

// ── 网关与画布路由 ──────────────────────────────────────────────────────────

/** 画布文档的读/写路由根。 */
export const CANVAS_API_PATH = "/api/canvas";

/** 网关默认地址：本机单机部署的缺省端口。 */
export const DEFAULT_GATEWAY_URL = "http://127.0.0.1:8001";

/** 前端开发代理前缀（`vite.config.ts` 把 `/canvas-api` 转发到网关）。 */
export const GATEWAY_PROXY_PATH = "/canvas-api";

/** 画布 WebSocket 的同源根路径：网关自己伺服 `/ws`，页面打裸路径。
 *  ★ 契约闸拿这一格与 `vite.config.ts` 的 `^/ws` 代理键对表
 *  （`tests/contract/test_frontend_backend_routes.py`），两处必须同值。 */
export const CANVAS_SOCKET_PATH = "/ws";

/** 网关基址的唯一事实源：显式 `VITE_CANVAS_GATEWAY_URL` 优先，否则走同源代理。
 *
 *  Why 做成函数而不是常量：调用点各自保持原有的求值时机（模块级常量＝调用结果），
 *  `vi.stubEnv` 类测试的动态 import 时序才不会被提前求值破坏。 */
export function resolveGatewayBaseUrl(): string {
  return import.meta.env.VITE_CANVAS_GATEWAY_URL || GATEWAY_PROXY_PATH;
}

// ── 写入与落盘 ──────────────────────────────────────────────────────────────

/** 写入序号的毫秒换算系数：序号取 max(上次 + 1, 毫秒时间戳 × 本值)，
 *  既保证跨重启单调，又给同一毫秒内的连续保存留出余量。值冻结为 1000。 */
export const CANVAS_WRITER_REVISIONS_PER_MS = 1000;

/** 序列号允许的最大值：JS 安全整数上界（2^53−1），超出即失去精确表示。 */
export const MAX_SAFE_INTEGER = 2 ** 53 - 1;

/** 画布文件格式版本：落盘时写死，格式换代时前后端同步升级。 */
export const CANVAS_VERSION = 1;

/** 落盘防抖：dragStop / delete / connect 触发的保存合并到一次。 */
export const SAVE_DEBOUNCE_MS = 80;

/** 持久化时新边的兜底类型。 */
export const DEFAULT_EDGE_TYPE = "default";

/** 边 data 只保留的键，其余键不落盘（与后端 `src/canvas/constants.py` 的
 *  `EDGE_DATA_KEEP_KEYS` 同一份口径）。 */
export const EDGE_DATA_KEEP_KEYS = ["time"] as const;

/** 删除举证格式的版本号。 */
export const DELETION_INTENT_VERSION = 1;

/** 边键分隔符：`${source}->${target}`。 */
export const EDGE_KEY_SEPARATOR = "->";

// ── 文本节点 ────────────────────────────────────────────────────────────────

/** 建文本节点的路由：与编辑器「改正文」那条是同一资源的两支——
 *  这边带 `position` 走「建」，那边带 `nodeId` 走「改」。 */
export const TEXT_NODE_API_PATH = "/api/canvas/text-node";

/** 新建文本节点的初始正文。
 *
 *  Why "\n" 而不是 ""：建路由的 DTO 要求非空字符串，空串在传输层就被挡；
 *  只含换行的文件在预览与编辑器里看起来同样是空的，是一步建节点的等价物。 */
export const NEW_TEXT_NODE_CONTENT = "\n";

// ── 群组与节点几何 ──────────────────────────────────────────────────────────

/** 建组请求路由：`POST` 回 201，携带
 *  `{groupId, addedNodes, removedNodeIds, updatedNodes, skippedNodes?}`。 */
export const GROUP_API_PATH = "/api/canvas/group";

/** 组节点的类型名与 id 前缀。 */
export const GROUP_NODE_TYPE = "group";
export const GROUP_NODE_PREFIX = "group-";

/** 组节点的 z 序：负数，排在内容之后。 */
export const GROUP_Z_INDEX = -100;

/** 建组请求至少要有两个节点：DTO 层就挡，少于两个走不到服务层。 */
export const GROUP_MIN_NODE_IDS = 2;

/** 外层请求接受的布局值，只有这两个。
 *  ⚠️ 内层重排还认 `"horizontal"`，但那是内层口径、不是 DTO 收的值——别顺手统一。 */
export const GROUP_LAYOUT_KINDS = ["grid", "vertical"] as const;

/** 组框相对子节点包围盒的内边距：位置往里让 `(24, 48)`，
 *  尺寸两侧铺 `width + 2×24`、`height + 48 + 24`。 */
export const GROUP_NODE_PADDING_X = 24;
export const GROUP_NODE_PADDING_TOP = 48;
export const GROUP_NODE_PADDING_BOTTOM = 24;

/** 群组重跑的轮询上限（5 分钟）：够一次单机渲染回到画布，又不至于空等。
 *  使用方：`GroupNode.tsx` 的轮询 effect 到点收手、测试推假时钟。 */
export const GROUP_RUN_POLL_MAX_MS = 5 * 60 * 1_000;

/** 群组执行路由：异步接口，200 只表示「已开跑」或「没有可执行的」
 *  （`started` / `noop`），真活在后台跑；进度走只读状态口轮询。 */
export const EXECUTE_GROUP_API_PATH = "/api/canvas/execute-group";

/** 节点头部的隐藏阈值：视口缩放低于 0.15 时整排头部不再渲染。 */
export const HEADER_HIDE_ZOOM_THRESHOLD = 0.15;

/** 点亮节点头部隐藏的 CSS 类：容器挂上它，头部即被收起。 */
export const NODE_HEADERS_HIDDEN_CLASS = "canvas-node-headers-hidden";

/** 群组节点缺省尺寸：文档没带 size 时给一个能放下子节点的兜底框。 */
export const GROUP_FALLBACK_SIZE = { width: 480, height: 320 } as const;

/** 节点没有 `size` 时的兜底尺寸，按类型查表；查不到的类型落 `image` 档。
 *
 *  ⚠️ `text` 的 400×600 是产品定案（旧基准 350×500）——
 *  这是有意的差异，别改回去「对齐旧基准」。 */
export const NODE_DEFAULT_SIZE_BY_TYPE: Readonly<
  Record<string, { width: number; height: number }>
> = {
  audio: { width: 350, height: 150 },
  text: { width: 400, height: 600 },
  table: { width: 350, height: 200 },
  file: { width: 350, height: 76 },
  sticker: { width: 56, height: 56 },
  // 兜底档：image / video / group / 未知类型全走它。
  image: { width: 350, height: 350 },
};

// ── 生成任务 ────────────────────────────────────────────────────────────────

/** 列盘上有哪些工作流：200 + `{"workflows":[{"workflowId","displayName","mediaType"}]}`。
 *  ★ 与网关的 `/api/comfyui/workflows` 不是同一条：本条读的是本仓工作流目录。 */
export const WORKFLOW_LIST_API_PATH = "/api/canvas/workflows";

/** 开一张生成任务卡：`POST` 回 201 + `{"nodeId"}`；body 四个键
 *  `nodeType` / `modelId` / `position` / `aspectRatio`（后两个可选）。 */
export const GENERATION_TASK_API_PATH = "/api/canvas/generation-task";

/** 能开的四种节点类型：与后端那道闸同一套标准（`canvas/generation_task_card.py`
 *  的 `GENERATION_TASK_NODE_TYPES`，也是「能被跑这一组拾起」放行的四种）。
 *  两边漂开时，界面上会多出「点得动但过不了闸」的卡。 */
export const GENERATION_TASK_NODE_TYPES = ["image", "video", "audio", "text"] as const;
