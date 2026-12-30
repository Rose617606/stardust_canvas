/** 失败文案 · 说人话：把后端失败翻成用户能读懂的提示，是这类翻译的唯一落点。
 *
 * 两条口径（方向相反，别合并）：
 * - `plainFailureCopy`：组跑边界，**永远不端后端原始文案**——已知码给可行动句，其余一律
 *   回技术兜底句；
 * - `failureReasonCopy`：失败卡/生成块/占位卡的原因面——已知码或已知原始文案翻中文，
 *   **未知原因保留原始文案**。失败卡是用户唯一能看到原因的地方，把陌生新码吞成一句
 *   通用失败等于把可行动线索吞掉。
 *
 * 两张码表、槽位规则与文件读族表都由条目数组构建：查表走 Map（外部码不会命中原型
 * 属性），构建期即定型，匹配期不再逐项扫对象字面量。原始 code 与英文原始串不进入本
 * 模块的出参；它们仍留在错误对象、API 回体、服务端日志与网络面板里。
 */

/**
 * 引擎的后端不匹配机器码前缀（`src/engines/comfyui_engine.py` 的
 * `ERROR_CODE_UNSUPPORTED_BACKEND_PREFIX`）。
 *
 * ⚠️ 为什么按**消息里的标记**判而不是按 code 判：这一格在 HTTP 层被
 * `workflow_run.py` 的 `_FAILURE_TABLE` 归成 500 `INTERNAL_ERROR`（未记录码一律兜底），
 * 标记只留在 `message` 里——按 code 判会整格漏掉。
 */
const ENGINE_BACKEND_MISMATCH_MARKER = "unsupported-backend:";

/** 兜底：技术类失败。 */
export const TECHNICAL_FAILURE_COPY = "生成服务异常，请重试；如果仍失败，请反馈问题。";

/** 网络层失败（status 0：连都没连上）。 */
export const OFFLINE_FAILURE_COPY = "连不上本地服务——确认它还在运行，然后重试。";

/** 引擎不认这类活（后端不匹配）。 */
export const BACKEND_MISMATCH_COPY =
  "这个任务在当前引擎上跑不了（后端不匹配）——换一张卡再试；如果一直不行，请反馈问题。";

/** 卡绑的工作流在盘上没了。 */
export const WORKFLOW_GONE_COPY = "这张卡绑的工作流在盘上没有了——重新挑一条工作流再开卡。";

/** 提交给生成服务失败。 */
export const SUBMIT_FAILED_COPY = "提交给生成服务失败，请稍后重试。";

/** 本地记录这次任务时失败（预检/落盘两格共用）。 */
export const RECORD_FAILED_COPY = "本地记录这次任务时出了岔子——重试一次；仍不行请反馈问题。";

// ── 查表基建：条目数组 → Map ───────────────────────────────────────────

/** 一条「码 → 文案」条目。 */
type CopyEntry = readonly [code: string, copy: string];

/** 码表：构建期从条目数组定型；`get` 不会命中原型属性。 */
type CopyLookup = ReadonlyMap<string, string>;

function buildCopyLookup(entries: readonly CopyEntry[]): CopyLookup {
  const lookup = new Map<string, string>();
  let index = 0;
  while (index < entries.length) {
    const [code, copy] = entries[index];
    lookup.set(code, copy);
    index += 1;
  }
  return lookup;
}

function copyFrom(lookup: CopyLookup, code: string): string | undefined {
  return lookup.get(code);
}

/** 组跑边界只会回到这四张已知码。 */
const PLAIN_FAILURE_CODE_ENTRIES: readonly CopyEntry[] = [
  ["WORKFLOW_UNUSABLE", WORKFLOW_GONE_COPY],
  ["SUBMIT_FAILED", SUBMIT_FAILED_COPY],
  ["RECORD_PREFLIGHT_FAILED", RECORD_FAILED_COPY],
  ["RECORD_PERSIST_FAILED", RECORD_FAILED_COPY],
];
const PLAIN_FAILURE_CODE_LOOKUP = buildCopyLookup(PLAIN_FAILURE_CODE_ENTRIES);

function isOfflineStatus(status: number | undefined): boolean {
  return status === 0;
}

function hasBackendMismatchMarker(message: string | undefined): boolean {
  return (message ?? "").includes(ENGINE_BACKEND_MISMATCH_MARKER);
}

/**
 * 把一条失败翻成一句人话。**永远回一句非空文案**（调用方不再自己拼后端原始文案）。
 *
 * 判序（承重）：先离线（status 0，根本没到服务端）→ 再引擎不匹配（标记在 message 里）
 * → 再按 code 查表 → 最后技术兜底句。
 */
export function plainFailureCopy(source: {
  status?: number;
  code?: string | undefined;
  message?: string | undefined;
}): string {
  if (isOfflineStatus(source.status)) return OFFLINE_FAILURE_COPY;
  if (hasBackendMismatchMarker(source.message)) return BACKEND_MISMATCH_COPY;
  const code = typeof source.code === "string" ? source.code : undefined;
  const copy = code === undefined ? undefined : copyFrom(PLAIN_FAILURE_CODE_LOOKUP, code);
  return copy ?? TECHNICAL_FAILURE_COPY;
}

// ── P-261：失败卡上的「原因」翻译（已知说人话，未知保留原始文案）──────────────
//
// Why 与 `plainFailureCopy` 分两条而不是改那一条：两条口径方向相反——
// `plainFailureCopy` 是"跑这一组"的边界，永远给一句安全的人话（后端原始文案不上屏）；
// 本条是卡片失败面，用户手里只剩这一句原因，**未知原因必须完整保留**（新引擎码、
// 上游新判词都可能出现，前端不认识不等于可以把它吞掉）。

/** 后端没给原因时的既有口径（`MediaNode` 的「生成失败：后端未给原因。」共用）。 */
export const BACKEND_NO_REASON_COPY = "后端未给原因。";

/** `workflow-unusable` 且原因点名"没有图片输入位"。 */
export const WORKFLOW_IMAGE_SLOT_COPY =
  "当前工作流没有图片输入位——换一个支持图片输入的工作流，或去掉参考图再试。";

/** 同上，视频桶。 */
export const WORKFLOW_VIDEO_SLOT_COPY =
  "当前工作流没有视频输入位——换一个支持视频输入的工作流，或去掉参考视频再试。";

/** 同上，音频桶。 */
export const WORKFLOW_AUDIO_SLOT_COPY =
  "当前工作流没有音频输入位——换一个支持音频输入的工作流，或去掉参考音频再试。";

/** `workflow-unusable` 的兜底句（没带具体落点信息时）。 */
export const WORKFLOW_UNUSABLE_COPY =
  "当前工作流用不了——换一条工作流再试；如果一直不行，请反馈问题。";

/** 引擎侧连不上（httpx 原始报错 `All connection attempts failed`）——**不是**前端 fetch 失败。 */
export const ENGINE_OFFLINE_COPY = "连不上生成引擎——确认它已经启动，然后重试。";

/** 生成服务拒收这一类（`submit-rejected` 与 HTTP 层 `SUBMIT_FAILED` 共用）。 */
const SUBMIT_REJECTED_COPY =
  "生成服务没接这次任务（模型或参数没通过校验）——检查后重试。";

/** 参考素材没传上去（`reference-upload-failed` / HTTP `REFERENCE_UPLOAD_FAILED`）。 */
const REFERENCE_UPLOAD_FAILED_COPY =
  "参考素材没能传到生成服务——换一个素材或稍后重试。";

/** 引擎失败码 → 人话（条目数组，构建期转 Map 与正则交替项）。
 *
 * 只记录**真有的码**；表里没有的码一律回原始文案。文案只写"发生了什么＋下一步"，
 * 不掺执行号/内部路径。 */
const ENGINE_FAILURE_REASON_ENTRIES: readonly CopyEntry[] = [
  ["workflow-unusable", WORKFLOW_UNUSABLE_COPY],
  ["invalid-payload", "这次生成的参数不对——检查这张卡的设置后重试。"],
  ["model-id-missing", "这张卡没有绑定工作流——先选一条工作流再生成。"],
  ["reference-paths-unsupported", "参考素材的类型不支持——去掉这类参考素材后重试。"],
  ["reference-upload-failed", REFERENCE_UPLOAD_FAILED_COPY],
  ["submit-rejected", SUBMIT_REJECTED_COPY],
  ["submit-transport-failed", ENGINE_OFFLINE_COPY],
  ["submit-status-unknown", "任务可能已经发出去，但状态没拿回来——先查画布，确认没有再重试。"],
  ["bad-prompt-id", "任务发出去了，但没拿回任务号——查画布确认结果，必要时重试。"],
  ["execution-failed", "生成过程中失败——稍后重试；如果一直失败，请反馈问题。"],
  ["wait-lost-track", "生成中途失去跟踪——查画布确认结果，再决定是否重试。"],
  ["output-collision", "产物文件重名——重试一次；仍不行请反馈问题。"],
  ["output-too-large", "产物太大，没能保存——调小尺寸或时长后重试。"],
  ["download-failed", "产物下载失败——稍后重试；如果一直失败，请反馈问题。"],
  ["output-write-failed", "产物没能写进本地——检查磁盘空间后重试。"],
  ["canvas-write-failed", "产物没能写回画布——重试一次；仍不行请反馈问题。"],
  ["record-preflight-failed", RECORD_FAILED_COPY],
  ["record-persist-failed", RECORD_FAILED_COPY],
];
const ENGINE_FAILURE_REASON_LOOKUP = buildCopyLookup(ENGINE_FAILURE_REASON_ENTRIES);

/** P-395：源图读不出来——后端送来的本来就是这句中文；按码也能翻，
 *  前端不依赖后端文案永远不变。 */
const IMAGE_UNREADABLE_COPY =
  "这张图读不出来（文件可能已损坏、已被移动，或不是支持的图片格式）——换一张图片，或重新导出后再试。";

/** HTTP 层的码 → 同一套人话。
 *
 * Why 两张表：同一件事在引擎层叫小写码，HTTP 层折成大写码——只认一张会漏掉另一半
 * 调用链。`NODE_EXECUTING` 来自生成口的「同节点正在执行」闸；前端按码翻，不依赖
 * 后端文案永远不变。 */
const FAILURE_REASON_BY_API_CODE_ENTRIES: readonly CopyEntry[] = [
  ["WORKFLOW_UNUSABLE", WORKFLOW_UNUSABLE_COPY],
  ["SUBMIT_FAILED", SUBMIT_REJECTED_COPY],
  ["REFERENCE_UPLOAD_FAILED", REFERENCE_UPLOAD_FAILED_COPY],
  ["RECORD_PREFLIGHT_FAILED", RECORD_FAILED_COPY],
  ["RECORD_PERSIST_FAILED", RECORD_FAILED_COPY],
  ["ENGINE_NOT_WIRED", "这台机器还没接上生成引擎——检查安装或启动后再试。"],
  ["IMAGE_UNREADABLE", IMAGE_UNREADABLE_COPY],
  ["NODE_EXECUTING", "这张卡正在生成中，不能同时生成两次——等当前这次结束后再试。"],
];
const FAILURE_REASON_BY_API_CODE_LOOKUP = buildCopyLookup(
  FAILURE_REASON_BY_API_CODE_ENTRIES,
);

/** 原因句里点名"没有某种输入位"的英文标记 → 对应那句中文。
 *
 * 现场形状既可能是裸的 `workflow-unusable: no image_paths slot`，也可能被旧回体的
 * 组跑状态口包一层：`1 node(s) failed: card-7 (workflow-unusable: no image_paths slot)`
 * ——后者不是"前缀"，所以按**片段**认。新回体已是中文聚合句，这一族仍要认，历史
 * 快照里还会出现。 */
type SlotCopyRule = {
  readonly marker: string;
  readonly copy: string;
};

const WORKFLOW_SLOT_COPY_RULES: readonly SlotCopyRule[] = [
  { marker: "no image_paths slot", copy: WORKFLOW_IMAGE_SLOT_COPY },
  { marker: "no video_paths slot", copy: WORKFLOW_VIDEO_SLOT_COPY },
  { marker: "no audio_paths slot", copy: WORKFLOW_AUDIO_SLOT_COPY },
];

/** 组跑状态口旧回体把每个失败节点包成一句：`<n> node(s) failed: <id> (<原因>); …`。
 *
 * 新回体已改发用户面中文 `失败 N 个任务：<原因>；<原因>`；本剥壳保留作旧回体/历史
 * 状态快照的显示层。只认整句都合形状的聚合句：任一原因不带括号 ⇒ 按原串返回；
 * 多项之间按 `; ` 分。
 */
const GROUP_FAILURE_AGGREGATE_PATTERN = /^\d+ node\(s\) failed: ([\s\S]*)$/;
const GROUP_FAILURE_ITEM_PATTERN = /^[^()]+? \(([\s\S]*)\)$/;

function unwrapGroupFailureReason(message: string): string {
  const aggregate = GROUP_FAILURE_AGGREGATE_PATTERN.exec(message);
  if (aggregate === null) return message;
  const items = aggregate[1].split("; ");
  const reasons: string[] = [];
  let index = 0;
  while (index < items.length) {
    const match = GROUP_FAILURE_ITEM_PATTERN.exec(items[index]);
    if (match === null) return message;
    reasons.push(match[1]);
    index += 1;
  }
  return reasons.join("；");
}

// ── P-275 收尾：后端新中文聚合句的前缀 ─────────────────────────────────

/** 后端组跑失败聚合句的**固定前缀**。与
 *  `src/canvas/group_execution.py` 的 `GROUP_FAILED_USER_MESSAGE_TEMPLATE`
 *  （`"失败 {failed_count} 个任务：{reasons}"`）对齐——`{reasons}` 之前那截就是本正则。 */
export const GROUP_FAILURE_AGGREGATE_PREFIX_PATTERN = /^失败 \d+ 个任务：/;

/** 后端聚合句的原因分隔符。与 `src/canvas/group_execution.py` 的
 *  `GROUP_FAILED_REASON_SEPARATOR`（`"；"`）对齐；同一份契约测试钉住两侧同值。 */
export const GROUP_FAILURE_REASON_SEPARATOR = "；";

/** 正则元字符集合（转义表；逐个字符判断，命中即前缀反斜杠）。 */
const REGEXP_SPECIAL_CHARACTERS = ".*+?^${}()|[]\\";

/** 正则字面量转义（码表将来若加进正则元字符，不至于把整条匹配打坏）。 */
function escapeRegExp(value: string): string {
  let escaped = "";
  for (const character of value) {
    escaped += REGEXP_SPECIAL_CHARACTERS.includes(character) ? `\\${character}` : character;
  }
  return escaped;
}

/** 引擎码出现在原因句里：只认**句首/空白后/括号后**的完整码（后可跟 `:`、空白、
 *  括号收尾或句末）——避免把中文判词里引用的码误当开关，把前半句上下文一起吞掉；
 *  同时兼容组跑状态口的裸码（没有冒号与细节）。长码排前面：将来出现"一个码是另一个
 *  码前缀"时，先咬到更具体的那条。 */
const ENGINE_CODE_ALTERNATION = ENGINE_FAILURE_REASON_ENTRIES.map(([code]) => code)
  .sort((left, right) => right.length - left.length)
  .map(escapeRegExp)
  .join("|");
const ENGINE_CODE_MARKER = new RegExp(
  `(?:^|[\\s(（])(${ENGINE_CODE_ALTERNATION})(?=[:\\s)）]|$)`,
);

/** 前端 fetch 根本没到本地服务（浏览器原始报错）。 */
const LOCAL_SERVICE_UNREACHABLE_MARKERS: readonly string[] = ["failed to fetch", "fetch failed"];

/** 引擎侧连不上（httpx 原始报错）。 */
const ENGINE_UNREACHABLE_MARKERS: readonly string[] = [
  "all connection attempts failed",
  "econnrefused",
  "connect refused",
  "connection refused",
];

function workflowSlotCopyOf(message: string): string | null {
  const rule = WORKFLOW_SLOT_COPY_RULES.find(({ marker }) => message.includes(marker));
  return rule === undefined ? null : rule.copy;
}

function engineCodeIn(message: string): string | null {
  const match = ENGINE_CODE_MARKER.exec(message);
  return match === null ? null : match[1];
}

function mentionsAny(message: string, markers: readonly string[]): boolean {
  const lowered = message.toLowerCase();
  let index = 0;
  while (index < markers.length) {
    if (lowered.includes(markers[index])) return true;
    index += 1;
  }
  return false;
}

/** 原因翻译的一步：命中就回文案，未命中回 undefined 交给下一规则。 */
type ReasonRule = (context: { readonly code: string | undefined; readonly message: string }) => string | undefined;

const REASON_RULES: readonly ReasonRule[] = [
  ({ message }) =>
    message.includes(ENGINE_BACKEND_MISMATCH_MARKER) ? BACKEND_MISMATCH_COPY : undefined,
  ({ message }) => workflowSlotCopyOf(message) ?? undefined,
  ({ message }) =>
    mentionsAny(message, ENGINE_UNREACHABLE_MARKERS) ? ENGINE_OFFLINE_COPY : undefined,
  ({ message }) =>
    mentionsAny(message, LOCAL_SERVICE_UNREACHABLE_MARKERS) ? OFFLINE_FAILURE_COPY : undefined,
  ({ code }) => {
    if (code === undefined) return undefined;
    return (
      copyFrom(FAILURE_REASON_BY_API_CODE_LOOKUP, code) ??
      copyFrom(ENGINE_FAILURE_REASON_LOOKUP, code)
    );
  },
  ({ message }) => {
    const engineCode = engineCodeIn(message);
    if (engineCode === null) return undefined;
    return copyFrom(ENGINE_FAILURE_REASON_LOOKUP, engineCode);
  },
];

/** 从对象上读字符串字段（`code` / `message`）。没有或类型不对就 undefined——不猜。 */
function readStringField(value: object, key: string): string | undefined {
  const candidate = (value as Record<string, unknown>)[key];
  return typeof candidate === "string" ? candidate : undefined;
}

function isObjectLike(value: unknown): value is object {
  if (value === null) return false;
  return typeof value === "object";
}

/**
 * 把一条失败原因翻成**用户可行动**的一句中文。
 *
 * 判序（承重）：
 * 1. 空原因 → 「后端未给原因。」（既有口径，不编）；
 * 2. 后端不匹配标记（HTTP 层归成 500，标记只在 message 里）→ 换引擎那句；
 * 3. 点名"没有某种输入位"→ 具体句；
 * 4. 引擎/本地服务连不上（原始报错标记）→ 启动引擎/服务那句；
 * 5. 显式 code（先 HTTP 大写码，再引擎小写码）→ 查表；
 * 6. 原因句里的引擎码 → 查表；
 * 7. **以上都不认识 → 原串返回**（不编、不改写）。
 */
export function failureReasonCopy(source: {
  code?: string | undefined;
  message?: string | undefined;
}): string {
  const message = unwrapGroupFailureReason((source.message ?? "").trim());
  if (message === "") return BACKEND_NO_REASON_COPY;
  const context = {
    code: typeof source.code === "string" ? source.code : undefined,
    message,
  };
  let index = 0;
  while (index < REASON_RULES.length) {
    const copy = REASON_RULES[index](context);
    if (copy !== undefined) return copy;
    index += 1;
  }
  return message;
}

/**
 * 组跑失败聚合句 → **只留原因正文**，并逐条说人话。
 *
 * Why 逐条而不是整句过表：`failureReasonCopy` 命中第一条已知码就返回一句中文，
 * 整句过表会把其余兄弟原因一起换掉；逐条翻译才保得住"多原因一条都不丢"。
 * 边界：只认本仓后端聚合句形状；匹配不上就按原串返回，不拆、不翻、不猜。
 */
function aggregateReasons(message: string): string[] | null {
  const prefix = GROUP_FAILURE_AGGREGATE_PREFIX_PATTERN.exec(message);
  if (prefix === null) return null;
  return message
    .slice(prefix[0].length)
    .split(GROUP_FAILURE_REASON_SEPARATOR)
    .map((reason) => reason.trim())
    .filter((reason) => reason !== "");
}

export function groupFailureReasonCopy(message: string): string {
  const reasons = aggregateReasons(message);
  if (reasons === null) return message;
  return reasons
    .map((reason) => failureReasonCopy({ message: reason }))
    .join(GROUP_FAILURE_REASON_SEPARATOR);
}

/**
 * `failureReasonCopy` 的"错误对象"入口：`Error` 上的 `code` 一并带上（不丢码），
 * 非 `Error` 的抛出值按字符串原值处理（防御性退路，不丢信息）。
 */
export function failureReasonFromError(error: unknown): string {
  if (!(error instanceof Error)) {
    if (isObjectLike(error)) {
      const message = readStringField(error, "message");
      if (message !== undefined) {
        return failureReasonCopy({ code: readStringField(error, "code"), message });
      }
      return failureReasonCopy({ message: String(error) });
    }
    if (error === undefined || error === null) return BACKEND_NO_REASON_COPY;
    return failureReasonCopy({ message: String(error) });
  }
  return failureReasonCopy({
    code: readStringField(error, "code"),
    message: error.message,
  });
}

// ── UX-06：工程串不默认上屏，原始报错收进「查看详情」───────────────────────

/** 未知且像工程串时的主文案：承认没识别出来，把原始报错交给折叠（不编具体原因）。 */
export const UNRECOGNIZED_FAILURE_COPY =
  "生成失败，原因没能自动识别——点「查看详情」看原始信息。";

/** 工程串特征（命中任一即认为"不是给用户看的话"）：
 * 环境变量/大写码、URL、Windows 盘符路径、异常栈开头。**中文标点/中文叙述不命中**
 * ——正常人话不会误伤。 */
const ENGINEERING_TEXT_PATTERNS: readonly RegExp[] = [
  /\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/, // STARDUST_DATA_DIR / WORKFLOW_UNUSABLE / ENGINE_BOOT_FAILED
  /\bhttps?:\/\//i,
  /\b[A-Za-z]:\\/,
  /^\s*(Traceback \(most recent call last\)|Error\b)/,
];

/** 这句话像不像工程串（给上屏判据用；不判断业务语义）。 */
export function looksLikeEngineeringText(message: string): boolean {
  let index = 0;
  while (index < ENGINEERING_TEXT_PATTERNS.length) {
    if (ENGINEERING_TEXT_PATTERNS[index].test(message)) return true;
    index += 1;
  }
  return false;
}

/** 上屏结果：主文案＋可选的技术详情（详情默认折叠）。 */
export interface FailureDisplay {
  readonly text: string;
  /** 有值＝调用方渲染「查看详情」折叠；**不重复**主文案时才有意义。 */
  readonly detail?: string;
}

/**
 * 失败原因 → 「人话主文案＋折叠详情」。
 *
 * 判序：空原因 → 既有口径、无折叠；翻出了不同的话 → 人话上屏、原始报错进折叠；
 * 翻不出但原始报错像工程串 → 「未识别」上屏、原始报错进折叠；原始报错本身就是人话 → 直接上屏。
 */
export function failureCopyWithDetail(source: {
  code?: string | undefined;
  message?: string | undefined;
}): FailureDisplay {
  const raw = (source.message ?? "").trim();
  if (raw === "") return { text: failureReasonCopy(source) };
  const human = failureReasonCopy(source);
  if (human !== raw) return { text: human, detail: raw };
  return looksLikeEngineeringText(raw)
    ? { text: UNRECOGNIZED_FAILURE_COPY, detail: raw }
    : { text: raw };
}

// ── P-393：文件读族（scan-media / 文件预览）的码 → 中文 ──────────────────

/** `DIR_NOT_ABSOLUTE`：遍历目录是相对路径。不指不存在的设置项：产品里没有"改工作区
 *  目录"的控件，用户真正能做的是重启应用（桌面壳总是用绝对路径打开工作区）。 */
export const FILES_DIRECTORY_NOT_ABSOLUTE_COPY =
  "项目目录必须是绝对路径，当前无法扫描——请重新启动应用；如果仍出现，请反馈问题。";

/** 目录已不在（被移动/删除）。 */
export const FILES_DIRECTORY_MISSING_COPY =
  "这个项目目录找不到了——它可能被移动或删除，请重新选择或新建项目。";

/** 未知码与"认不出的 API 失败"共用这一句。 */
export const FILES_SCAN_FAILED_COPY = "读取目录失败——请重试；如果一直失败，请反馈问题。";

/** 文件读族码表（条目数组 → Map）。只记录后端真有的码；表外的码落兜底句。 */
const FILES_API_CODE_ENTRIES: readonly CopyEntry[] = [
  ["DIR_QUERY_REQUIRED", "没有指定要扫描的目录——请重新选择项目目录后重试。"],
  ["DIR_NOT_ABSOLUTE", FILES_DIRECTORY_NOT_ABSOLUTE_COPY],
  ["DIR_NOT_DIRECTORY", "这个路径不是文件夹——请重新选择项目目录。"],
  ["DIR_MUST_BE_DIRECTORY", "这个路径不是文件夹——请重新选择项目目录。"],
  ["DIR_NOT_FOUND", FILES_DIRECTORY_MISSING_COPY],
  ["WORKSPACE_NOT_ABSOLUTE", "工作区必须是绝对路径，当前无法读取——请重新启动应用；如果仍出现，请反馈问题。"],
  ["WORKSPACE_NOT_DIRECTORY", "工作区路径不是文件夹——请重新启动应用；如果仍出现，请反馈问题。"],
  ["WORKSPACE_NOT_FOUND", "工作区找不到了——它可能被移动或删除，请重新打开或新建项目。"],
  ["PATH_QUERY_REQUIRED", "没有指定要读取的文件——请重新选择文件。"],
  ["PATH_NOT_ABSOLUTE", "文件路径必须是绝对路径——请重新选择文件。"],
  ["PATH_TRAVERSAL", "这个文件不在当前项目里——请重新选择项目内的文件。"],
  ["STARDUST_PATH_RESTRICTED", "这个位置不允许读取——请选择项目文件夹里的文件。"],
  ["FILE_NOT_FOUND", "这个文件找不到了——它可能被移动或删除，请重新选择。"],
  ["PATH_OUT_OF_ROOT", "这个文件不在当前项目里——请重新选择项目内的文件。"],
  ["THUMBNAIL_UNSUPPORTED_TYPE", "这种文件不支持生成缩略图。"],
  ["THUMBNAIL_GENERATION_FAILED", "缩略图生成失败——重试一次；仍不行请反馈问题。"],
  ["THUMBNAIL_WIDTH_OUT_OF_RANGE", "缩略图宽度超出范围——重试一次；仍不行请反馈问题。"],
  ["INVALID_REQUEST", "请求参数有误——重试一次；仍不行请反馈问题。"],
  ["INTERNAL_ERROR", "读取目录时出错——重试一次；仍不行请反馈问题。"],
];
const FILES_API_CODE_LOOKUP = buildCopyLookup(FILES_API_CODE_ENTRIES);

/**
 * 文件读族失败 → 「中文主文案＋折叠详情」。
 *
 * `fromApi`＝这条错误来自 API 回体。为什么它承重：后端体可能没有 `code`（非 JSON 体/
 * 旧边界），此时 `message` 往往是英文兜底串——不能把它当"人话"直接上屏。非 API 错误
 * （注入替身、网络 TypeError）走既有的 `failureCopyWithDetail`。
 */
export function filesFailureCopyWithDetail(source: {
  code?: string | undefined;
  message?: string | undefined;
  fromApi?: boolean;
}): FailureDisplay {
  const raw = (source.message ?? "").trim();
  const code = typeof source.code === "string" ? source.code : undefined;
  if (code !== undefined) {
    const copy = copyFrom(FILES_API_CODE_LOOKUP, code) ?? FILES_SCAN_FAILED_COPY;
    return { text: copy, detail: raw === "" ? code : `${code}: ${raw}` };
  }
  if (source.fromApi === true) {
    return raw === ""
      ? { text: FILES_SCAN_FAILED_COPY }
      : { text: FILES_SCAN_FAILED_COPY, detail: raw };
  }
  return failureCopyWithDetail({ message: raw });
}
