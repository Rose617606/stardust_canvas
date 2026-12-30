/** 视频/音频卡「连线加工」（P-304）——拼接／合成音视频／对口型。
 *
 * ## 为什么这三条长在卡上、靠连线取输入
 *
 * P-304 定形（「不是可以通过节点相连的吗？」）：**一个输入的
 * 放卡上，两个输入的做节点**。抽音／转写单输入，早已是视频卡按钮
 * （`mediaEditOps.ts` 的 `CARD_VIDEO_EDIT_OPS`，本文件不动它）；这三条都是两输入，
 * 落法＝**卡自己是主输入，上游素材卡连线进来当辅输入**——画布本来就靠连线表达
 * "谁和谁一起"（P-297 的上游边解析），多输入用连线是画布原生做法，不必另造
 * "弹框选文件"，也不必新造一种后端节点类型（`src/canvas/constants.py` 的
 * `CANVAS_NODE_TYPES` 九类没有操作节点这一类）。
 *
 * ★ **音频⊕音频也走「拼接」**（P-304 e1 定案）：音频卡上只画「拼接」
 * 一条，主输入＝音频卡自己、上游音频卡连线进来。产物容器仍是 `.mp4`（后端落点
 * 口径不动），但**节点类型由输入桶决定**——两条输入全是音频 ⇒ 后端记录**音频卡**，
 * 扩展名不参与判定（后端最小改动：`MediaAssetRecorder.record(media_type=...)` ＋
 * `concatenate_videos` 按 ffprobe 认桶，见 `src/canvas/media_asset_record.py` /
 * `src/server/routers/media_edit.py`；HTTP 契约一个键没加）。
 * ⇒ 本模块判据按**卡的媒体类型**分桶，不按扩展名猜；`video_paths` 是后端协议的
 * 历史键名，音频也用它。
 *
 * ## 发什么、发到哪（全部复用既有客户端，本文件零新口）
 *
 * | op | 口 | 体 | 产物落位 |
 * |---|---|---|---|
 * | 拼接（视频⊕视频／音频⊕音频） | `CONCATENATE_VIDEOS_API_PATH` | `video_paths: [卡, ...同类型上游]`（**空卡：同类型上游整桶**，P-359 B）、`scale_mode:"first"`、`filename:"concat-<id>"`、`source_node_id` | 后端 `MediaAssetRecorder.record`（`media_edit.py` 的 `_recorder` 一跳）入册 ＋ 建新节点（视频卡／**音频卡按输入桶**）＋ 从 `source_node_id` 拉 derivation 边 |
 * | 合成音视频 | `EMBED_AUDIO_API_PATH` | `video_path:卡`、`audio_path:上游音频`、`filename:"embed-<id>"`、`replace:false`、`source_node_id` | 同上 |
 * | 对口型 | `LIP_SYNC_API_PATH`（**对话框收提示词**） | `buildLipSyncCardBody`（P-318 三条见下） | 同上 |
 *
 * 卡上不做第二套高级开关（尺寸对齐/替换原音轨）：连线操作是快动作，
 * `scale_mode` 走面板同款缺省 `first`、`replace` 固定 `false`（混音是安全侧）；
 * 要精细控制的场景留给后续批次定形（已记录在案，不是悄悄砍）。
 *
 * ## 输出名（P-304 增量验收）
 *
 * 三条加工发起前都能在卡上改输出名（`resolveConnectFilename`）：空/纯空白 ⇒ 回落
 * 默认名（`.3` 取 (b)，界面用占位「留空＝默认名」说明）；含
 * `/ \ : * ? " < > |` 或纯点号 ⇒ **前端拦下、不发请求**；其余按原值进体
 * （大小写/中文/空格保留，后端三条路由用 `preserve_spaces` 落盘）。
 *
 * ★★ **P-318 跨单依赖（硬性三条，缺一＝P-318 白做）**
 *
 * 1. **节点有 prompt 输入**：对口型的 plan 是 `opens-dialog`（同图层拆分同例，
 * `LayerDecomposeDialog`），宿主据它开 `LipSyncDialog` 收提示词；
 * 2. **空串不发键**：`buildLipSyncCardBody` 对空串/纯空白**不带 `prompt` 键**
 * （与成片台面板 P-318 那格同契约：`...(prompt === "" ? {} : { prompt })`）；
 * 3. **非空进请求体**：trim 后按原值进 `prompt`（内部空白一字不动；
 * 空白的口径＝trim 掉首尾——纯空白等于没写）。
 *
 * ## ★ P-359 B：空主卡 ⇒ 用同类型上游当输入
 *
 * 用户建的空白卡没有片子，但**拼接**并不需要"卡自己是一段"——上游连进来的两条视频
 * （或两条音频）本身就够拼。定形（负责人钉死的契约，前后端同一判据）：
 *
 * - 空主卡按**卡片类型取整桶**（视频卡取 `upstream.videoPaths`、音频卡取
 * `upstream.audioPaths`）；顺序＝连线顺序，**第一条即"主"**（`scale_mode:"first"`
 * 的基准），其余依序跟在后面 ⇒ 请求体 `video_paths` **就是整桶**（至少 2 条，不重复主）；
 * - 后端口径不动：`CONCATENATE_FIELDS` 不加字段；`source_node_id` = 空卡 id（后端只拿它
 * 定位新结果节点，不要求该节点有 path）；既有"`video_paths` 至少 2 条"校验不变；
 * - 空卡且同类型上游 **< 2** ⇒ blocked，原因说清"至少两条同类型上游"；
 * - **合音／对口型**在空主卡上仍 blocked，且各自有用户可读原因（不能只灰按钮）；
 * - 结果落法不变：后端按 `source_node_id` 建**新结果节点**，空卡本身不被填充
 * （concat 没有 `replace_node_id`，本次不扩）。
 *
 * 有主卡时行为**不变**（回归由 `connectOps.test.ts` 钉）。
 *
 * ## 为什么判据提成导出函数
 *
 * 卡片要拿它决定**画不画按钮／禁不禁用**，发请求要拿它决定**发什么体**——
 * 一处两份就会漂（同 `cardGeneration.resolveCardGeneration` 的 Why）。
 */

import {
  CONCATENATE_VIDEOS_API_PATH,
  EMBED_AUDIO_API_PATH,
  type ConcatenateVideosBody,
  type EmbedAudioBody,
  type LipSyncBody,
} from "./mediaEditApi";
import { DEFAULT_SCALE_MODE } from "./mediaEditOps";
import { isWorkspaceRelativeMediaPath } from "./workspaceMediaPath";

/** 三条连线加工的名字（按钮与用例共用一处；词复用成片台面板那三张卡，迁移不改口）。 */
export type CardConnectOp = "concat" | "embed-audio" | "lip-sync";

/** 视频卡渲染序：轻活在前，要写字的对话框压轴。 */
export const CARD_VIDEO_CONNECT_OPS: readonly CardConnectOp[] = [
  "concat",
  "embed-audio",
  "lip-sync",
];

/** 音频卡渲染序：音频只有**拼接**（合音/对口型的主输入是视频，不画在音频卡上）。 */
export const CARD_AUDIO_CONNECT_OPS: readonly CardConnectOp[] = ["concat"];

export const CARD_CONNECT_LABELS: Record<CardConnectOp, string> = {
  concat: "拼接",
  "embed-audio": "合成音视频",
  "lip-sync": "对口型",
};

// ── P-358：加工结果行标出「主／上游」 ────────────────────────
//
// 「无法验证节点之间能否传参」：加工确实吃了上游，但结果行只说
// "完成了"，没人看得出**谁进了体**。判据以 `resolveCardVideoConnect` 产出的
// `plan.body` 为准（那是**真实发出去的那份数据**）：拼接体的 `video_paths`
// 第一条就是「主」——有主卡时是卡自己，空主卡时是同类型上游第一条（P-359 B
// 的 `scale_mode:"first"` 基准），其余依序是上游。文件名只取基名，不显示全路径。
const CONNECT_INPUT_MAIN_LABEL = "主：";
const CONNECT_INPUT_UPSTREAM_LABEL = "；上游：";
const CONNECT_INPUT_NAME_SEPARATOR = "、";

/** 路径的基名（兼容 `/` 与 `\`；不猜工作区根，只取最后一段）。 */
function connectPathBasename(path: string): string {
  const trimmed = path.trim();
  const separator = Math.max(trimmed.lastIndexOf("/"), trimmed.lastIndexOf("\\"));
  return separator >= 0 ? trimmed.slice(separator + 1) : trimmed;
}

/** 「主：a.mp4；上游：b.mp4、c.mp4」——入参必须来自**实际发出去的体**。
 *
 * 防御口径：路径为空/取不出基名的一律跳过（不显示空名字）；主取不出名字时
 * 整句返回空串（调用方不拼这半句，而不是显示一个「主：」）。
 */
export function formatConnectInputSummary(input: {
  readonly mainPath: string;
  readonly upstreamPaths: readonly string[];
}): string {
  const mainName = connectPathBasename(input.mainPath);
  if (mainName === "") return "";
  const upstreamNames = input.upstreamPaths
    .map(connectPathBasename)
    .filter((name) => name !== "");
  return upstreamNames.length === 0
    ? `${CONNECT_INPUT_MAIN_LABEL}${mainName}`
    : `${CONNECT_INPUT_MAIN_LABEL}${mainName}${CONNECT_INPUT_UPSTREAM_LABEL}${upstreamNames.join(
        CONNECT_INPUT_NAME_SEPARATOR,
      )}`;
}

// ── 卡上那句原因（禁用要**说清缺什么**，不写"暂不支持"）────────────────────

/** 视频拼接缺上游视频（卡自己算一段，再连一段才凑成两段以上）。 */
export const CONNECT_CONCAT_NEEDS_UPSTREAM_VIDEO =
  "先把要接的另一段视频卡连线到本卡（本卡是第一段）。";
/** 音频拼接缺上游音频（同一把标准，词按音频说）。 */
export const CONNECT_CONCAT_NEEDS_UPSTREAM_AUDIO =
  "先把要接的另一段音频卡连线到本卡（本卡是第一段）。";
/** ★ P-359 B：**空主卡**拼接时同类型上游不足两条（空卡自己不是一段）。 */
export const CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_VIDEOS =
  "空卡拼接需要至少两条同类型（视频）上游：先把视频卡连线到本卡。";
export const CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_AUDIOS =
  "空卡拼接需要至少两条同类型（音频）上游：先把音频卡连线到本卡。";
/** ★ P-359 B：空主卡上的合音／对口型仍是 blocked——它们要一张**已有片子**的卡当主输入。 */
export const CONNECT_EMPTY_CARD_EMBED_AUDIO_NEEDS_VIDEO =
  "合成音视频需要一张已有视频的卡（空卡没有可加工的片子）。";
export const CONNECT_EMPTY_CARD_LIP_SYNC_NEEDS_VIDEO =
  "对口型需要一张已有视频的卡（空卡没有可加工的片子）。";
/** 合音／对口型缺上游音频。 */
export const CONNECT_NEEDS_UPSTREAM_AUDIO = "先把音频卡连线到本卡（一条）。";
/** 上游音频多于一条——只收一条，不静默挑第一条。 */
export const CONNECT_TOO_MANY_AUDIOS = "只收一条音频：先把多余的上游音频断开。";
/** 上游路径发不出去的两句（按素材类型点名，排障从面上就能开始）。 */
export const CONNECT_UPSTREAM_VIDEO_PATH_INVALID_REASON = "上游视频的路径不是工作区相对路径。";
export const CONNECT_UPSTREAM_AUDIO_PATH_INVALID_REASON = "上游音频的路径不是工作区相对路径。";
/** 卡自己那格（与 `mediaEditOps` 视频三条同一句口径）。 */
const OWN_PATH_INVALID_REASON = "路径不是工作区相对路径。";

// ── 输出文件名（P-304 增量验收）────────────────────────────
//
// 三条加工发起前都能改名：卡上那个「输出名」格是**三 op 共用**的一格（空＝默认名）。
// 这里只做**纯判据**，输入框与按钮在 `MediaNode`。

/** 非法字符的判词（与后端 `sanitize_filename` 那组一致：**前端先拦，不发请求**）。
 *
 * Why 必须前拦：后端会**静默删掉**这些字符（`a/b`→`ab`），用户输入与产物名不一致
 * 且不报错（修单第 1.4 节）。 */
export const CONNECT_FILENAME_FORBIDDEN_CHARS_REASON =
  '文件名不能含 / \\ : * ? " < > | 这些字符。';
/** 纯点号（`.`／`..`／`...`，以及更长的全点号）的判词：后端会把它们当空名回落随机名。 */
export const CONNECT_FILENAME_DOT_ONLY_REASON = "文件名不能只有点号（.、..、...）。";
/** 只写了已知扩展名（如 `.mp4`）⇒ 剥完没有名字；拦下而不是悄悄用默认名。 */
export const CONNECT_FILENAME_EMPTY_AFTER_EXTENSION_REASON = "去掉扩展名后名字为空。";

/** 已知音视频扩展名（e1 定案：前端按媒体类型表剥离，未知扩展名保留）。
 *
 * 与后端 `EXT_MAP`/`MEDIA_TYPE_EXTENSIONS` 的容器集合对齐，并补上常见输入格式；
 * 比较时**大小写不敏感**（`X.MP4` 也剥），只剥**末尾**、且可连续剥
 * （`x.mp4.mp4` → `x`），避免"用户带了扩展名 → 后端再追加一次"的双扩展。 */
export const CONNECT_FILENAME_KNOWN_MEDIA_EXTENSIONS: readonly string[] = [
  ".mp4",
  ".mov",
  ".mkv",
  ".webm",
  ".avi",
  ".m4v",
  ".flv",
  ".wmv",
  ".mpg",
  ".mpeg",
  ".mp3",
  ".wav",
  ".m4a",
  ".flac",
  ".aac",
  ".ogg",
  ".opus",
  ".wma",
];

/** 去掉末尾的已知媒体扩展名（不认识的扩展名**保持不变**）。
 *
 * 只动末尾：`a.b.mp4` → `a.b`（前面的点不动）；`x` → `x`；`x.xyz` → `x.xyz`。
 * 连续已知扩展名一起剥；剥到空串时返回空串（由判据拦下，不静默变默认名）。 */
export function stripKnownMediaExtension(raw: string): string {
  let current = raw;
  for (;;) {
    const trimmedEnd = current.trimEnd();
    const lower = trimmedEnd.toLowerCase();
    const extension = CONNECT_FILENAME_KNOWN_MEDIA_EXTENSIONS.find((item) =>
      lower.endsWith(item),
    );
    if (extension === undefined) return current;
    current = trimmedEnd.slice(0, -extension.length);
    if (current === "") return "";
  }
}

/** 对口型在卡面上的**常驻**标记（P-363，「UI上标记一下 未开放」）。
 *
 * Why 必须常驻、不能只放 `title`：hover 才显示 ≈ 等于没有——新用户不会去 hover，
 * 触控设备更没有 hover。本句与下面那句 `LIP_SYNC_CLOUD_ONLY_NOTICE` **两段并用**：
 * 本句是「未开放」标记（那四个字），那句是提交前的原因（需云端）；
 * 卡面徽标读本句，`title`／对话框读那句。 */
export const LIP_SYNC_UNAVAILABLE_LABEL = "未开放";

/** 本机版对口型的**前置告知**（修单第 2.1 节）：在对话框里先看到，不靠点完 500。
 *
 * Why 是静态文案：本机轨 `_reject_audio_inputs` 恒拒，后端只在提交后才会回
 * `LIP_SYNC_CLOUD_ONLY`；前端没有"云能力"探测口（本版无云端能力探测接口）。
 * ★ 债（e1 定案②）：0.3.3 本地包可接受；**云版落地必须改成能力探测/
 * 按构建切换**，不能把这句静态文案带进云端包。 */
export const LIP_SYNC_CLOUD_ONLY_NOTICE =
  "对口型需要云端版本：本机版提交会失败。";

const CONNECT_FILENAME_FORBIDDEN_RE = /[/\\:*?"<>|]/;
const CONNECT_FILENAME_ALL_DOTS_RE = /^\.+$/;

/** 输出名判据结果：`filename:null`＝用默认名；`ok:false` 带人话原因（卡片禁用）。 */
export type ConnectFilenameCheck =
  | { readonly ok: true; readonly filename: string | null }
  | { readonly ok: false; readonly reason: string };

/** 输入框里的原始值 → 判据。
 *
 * - 空串/纯空白：**二选一取 (b)**——回落默认名，界面用输入框占位「留空＝默认名」说明；
 * - 非法字符：拦下（前端不发请求）；
 * - **已知媒体扩展名**：剥掉（`x.mp4`→`x`、`a.b.mp4`→`a.b`；未知扩展名保留）；
 * - 只写扩展名（`.mp4`）：剥完为空 ⇒ 拦下说清；
 * - 纯点号：拦下（后端会回落随机名，用户拿到没输入过的名字）；
 * - 其余：返回**剥过扩展名**的原串（不 trim——大小写、中文、内部/首尾空格保留）。 */
export function resolveConnectFilename(raw: string): ConnectFilenameCheck {
  if (raw.trim() === "") return { ok: true, filename: null };
  if (CONNECT_FILENAME_FORBIDDEN_RE.test(raw)) {
    return { ok: false, reason: CONNECT_FILENAME_FORBIDDEN_CHARS_REASON };
  }
  const stripped = stripKnownMediaExtension(raw);
  if (stripped.trim() === "") {
    return { ok: false, reason: CONNECT_FILENAME_EMPTY_AFTER_EXTENSION_REASON };
  }
  if (CONNECT_FILENAME_ALL_DOTS_RE.test(stripped.trim())) {
    return { ok: false, reason: CONNECT_FILENAME_DOT_ONLY_REASON };
  }
  return { ok: true, filename: stripped };
}

/** 体里的 `filename`：给了非空名字就剥掉已知扩展名后用，否则回落该 op 的默认名。
 *
 * 判据层已经剥过一次；这里再剥一次是**防御**（直接调 builder 也不会带出双扩展）。 */
function outputFilenameOrDefault(value: string | null | undefined, fallback: string): string {
  if (value === null || value === undefined || value.trim() === "") return fallback;
  const stripped = stripKnownMediaExtension(value);
  return stripped.trim() === "" ? fallback : stripped;
}

/** 卡片给这一层的入参：节点 id／类型／data 三格（**不多要**——同 B1/B2/B14）。 */
export interface CardConnectNode {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

/** 上游连线解析出的素材路径（连线序＝数组序）。 */
export interface ConnectUpstreamInputs {
  readonly videoPaths: readonly string[];
  readonly audioPaths: readonly string[];
}

export const EMPTY_UPSTREAM_INPUTS: ConnectUpstreamInputs = {
  videoPaths: [],
  audioPaths: [],
};

/** 这张卡 + 这条连线加工现在什么处境（**本文件唯一的判据**，卡片与发请求两处共用）。
 *
 * `ready` 按 op 分裂成两支：宿主（`MediaNode`）按 `op` 收窄就能把 `body` 直接送进
 * 对应的 client 方法，不必 `as unknown as` 强转（同 B14 ready 支的教训）。
 *
 * `not-a-media-card` 的旧名是 `not-a-video-card`（P-304 音频拼接加入后统一）：含义是
 * "这张卡不是这条 op 能用的媒体卡"——图片/文本，以及**音频卡遇到合音/对口型**
 * （主输入必须是视频）都落这一格。
 *
 * ★ P-359 B 之后**空媒体卡不再落这一格**：空视频卡/空音频卡的拼接改走
 * "同类型上游整桶当输入"（见 `resolveCardVideoConnect` 的空主卡分支）；空视频卡的
 * 合音/对口型是 `blocked` ＋ 可读原因。`not-a-media-card` 从此只留给**非媒体卡**与
 * **音频卡＋合音/对口型**。
 */
export type CardConnectPlan =
  | { state: "not-a-media-card" }
  | { state: "blocked"; op: CardConnectOp; reason: string }
  | {
      state: "ready";
      op: "concat";
      path: typeof CONCATENATE_VIDEOS_API_PATH;
      body: ConcatenateVideosBody;
    }
  | {
      state: "ready";
      op: "embed-audio";
      path: typeof EMBED_AUDIO_API_PATH;
      body: EmbedAudioBody;
    }
  | {
      state: "opens-dialog";
      op: "lip-sync";
      /** 主输入（卡自己的片子）。 */
      videoPath: string;
      /** 辅输入（连线进来的那条音频）。 */
      audioPath: string;
      nodeId: string;
      /** 输出名（`null`＝默认 `lipsync-<id>`；非空已过非法字符判据，按原值进体）。 */
      filename: string | null;
    };

function readNonBlankString(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** 上游桶的公共形状检查：恰好一条音频才放行（合音/对口型都只收一条）。 */
function upstreamAudioGate(audioPaths: readonly string[]): { ok: true; audioPath: string } | { ok: false; reason: string } {
  if (audioPaths.length === 0) return { ok: false, reason: CONNECT_NEEDS_UPSTREAM_AUDIO };
  if (audioPaths.length > 1) return { ok: false, reason: CONNECT_TOO_MANY_AUDIOS };
  const audioPath = audioPaths[0];
  if (audioPath === undefined || !isWorkspaceRelativeMediaPath(audioPath)) {
    return { ok: false, reason: CONNECT_UPSTREAM_AUDIO_PATH_INVALID_REASON };
  }
  return { ok: true, audioPath };
}

/** 这张卡 + 这条 op 现在什么处境。`upstream` 是渲染期/点击期各自解析的上游素材；
 * `outputFilename` 是卡上「输出名」格的原始值（空/纯空白＝默认名）。 */
export function resolveCardVideoConnect(
  node: CardConnectNode,
  op: CardConnectOp,
  upstream: ConnectUpstreamInputs,
  outputFilename: string | null = null,
): CardConnectPlan {
  const mediaKind: "video" | "audio" | null =
    node.type === "video" ? "video" : node.type === "audio" ? "audio" : null;
  if (mediaKind === null) return { state: "not-a-media-card" };
  const mainPath = readNonBlankString(node.data?.path);
  // 有主卡时先验主卡路径（与改前同序：卡自己的路径发不出去 ⇒ 三条一起拦）。
  if (mainPath !== null && !isWorkspaceRelativeMediaPath(mainPath)) {
    return { state: "blocked", op, reason: OWN_PATH_INVALID_REASON };
  }
  // 输出名先过判据（非法/纯点号 ⇒ 三条加工一起禁用；空＝默认名）。
  const outputName = resolveConnectFilename(outputFilename ?? "");
  if (!outputName.ok) {
    return { state: "blocked", op, reason: outputName.reason };
  }

  // ★ P-359 B：**空主卡**不再一律 `not-a-media-card`——拼接允许把
  // 同类型上游**整桶**当输入（顺序＝连线序，第一条即"主"——`scale_mode:"first"`
  // 的基准）。合音／对口型仍要一张已有片子的卡当主输入 ⇒ blocked ＋ 可读原因
  //（不能只灰按钮）。
  if (mainPath === null) {
    if (op !== "concat") {
      // 音频卡本来不画这两条（`CARD_AUDIO_CONNECT_OPS`），判据再挡一道。
      if (mediaKind !== "video") return { state: "not-a-media-card" };
      return {
        state: "blocked",
        op,
        reason:
          op === "embed-audio"
            ? CONNECT_EMPTY_CARD_EMBED_AUDIO_NEEDS_VIDEO
            : CONNECT_EMPTY_CARD_LIP_SYNC_NEEDS_VIDEO,
      };
    }
    // 拼接按**卡片类型**取整桶（不按扩展名猜）：视频卡收视频、音频卡收音频。
    // 空卡自己不是一段 ⇒ 桶里**至少两条**才凑得成一次拼接；请求体就是整桶
    //（主＝桶内第一条，其余作 upstream ⇒ 体里不重复主）。
    const bucket = mediaKind === "video" ? upstream.videoPaths : upstream.audioPaths;
    if (bucket.length < CONNECT_CONCAT_MINIMUM_SEGMENTS) {
      return {
        state: "blocked",
        op,
        reason:
          mediaKind === "video"
            ? CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_VIDEOS
            : CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_AUDIOS,
      };
    }
    for (const path of bucket) {
      if (!isWorkspaceRelativeMediaPath(path)) {
        return {
          state: "blocked",
          op,
          reason:
            mediaKind === "video"
              ? CONNECT_UPSTREAM_VIDEO_PATH_INVALID_REASON
              : CONNECT_UPSTREAM_AUDIO_PATH_INVALID_REASON,
        };
      }
    }
    const mainUpstream = bucket[0];
    // 防御：`length >= 2` 已保证有首条，但 TS 的下标访问不随长度收窄，显式挡一次。
    if (mainUpstream === undefined) {
      return {
        state: "blocked",
        op,
        reason:
          mediaKind === "video"
            ? CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_VIDEOS
            : CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_AUDIOS,
      };
    }
    return {
      state: "ready",
      op,
      path: CONCATENATE_VIDEOS_API_PATH,
      body: buildConcatCardBody({
        nodeId: node.id,
        mainPath: mainUpstream,
        upstreamPaths: bucket.slice(1),
        filename: outputName.filename,
      }),
    };
  }

  if (op === "concat") {
    // 拼接按**主输入的媒体类型**取同类型上游：视频卡收视频、音频卡收音频
    //（P-304 e1 定案：音频⊕音频也属于拼接；产物节点类型由输入桶决定）。
    const upstreamPaths = mediaKind === "video" ? upstream.videoPaths : upstream.audioPaths;
    if (upstreamPaths.length === 0) {
      return {
        state: "blocked",
        op,
        reason:
          mediaKind === "video"
            ? CONNECT_CONCAT_NEEDS_UPSTREAM_VIDEO
            : CONNECT_CONCAT_NEEDS_UPSTREAM_AUDIO,
      };
    }
    for (const path of upstreamPaths) {
      if (!isWorkspaceRelativeMediaPath(path)) {
        return {
          state: "blocked",
          op,
          reason:
            mediaKind === "video"
              ? CONNECT_UPSTREAM_VIDEO_PATH_INVALID_REASON
              : CONNECT_UPSTREAM_AUDIO_PATH_INVALID_REASON,
        };
      }
    }
    return {
      state: "ready",
      op,
      path: CONCATENATE_VIDEOS_API_PATH,
      body: buildConcatCardBody({
        nodeId: node.id,
        mainPath,
        upstreamPaths,
        filename: outputName.filename,
      }),
    };
  }

  // 合音/对口型的主输入必须是视频：音频卡不画这两条（调用方按
  // `CARD_AUDIO_CONNECT_OPS` 已不会问，这里再挡一次——判据与渲染各守一道）。
  if (mediaKind !== "video") return { state: "not-a-media-card" };
  const audio = upstreamAudioGate(upstream.audioPaths);
  if (!audio.ok) return { state: "blocked", op, reason: audio.reason };

  if (op === "embed-audio") {
    return {
      state: "ready",
      op,
      path: EMBED_AUDIO_API_PATH,
      body: buildEmbedAudioCardBody({
        nodeId: node.id,
        videoPath: mainPath,
        audioPath: audio.audioPath,
        filename: outputName.filename,
      }),
    };
  }
  return {
    state: "opens-dialog",
    op: "lip-sync",
    videoPath: mainPath,
    audioPath: audio.audioPath,
    nodeId: node.id,
    filename: outputName.filename,
  };
}

// ── 请求体构造（三格一组，测试逐格钉）────────────────────────────────────

/** 拼接体：**卡是第一段**，上游素材按连线序接在后面。
 *
 * ★ 键名 `video_paths` 是**后端协议的历史名**（`ConcatenateVideosBody`），音频⊕音频
 * 也用它——HTTP 契约不动（e1 定案）。产物媒体类型由后端按输入桶判
 * （全音频 ⇒ 音频卡），前端不额外传类型键。
 *
 * `filename` 默认用卡上小件的命名同例 `<op>-<nodeId>`（`sr-`/`erase-`/`remove-bg-` 同款）；
 * 用户改过名（卡上「输出名」格）就**直接**用他的那串；后端
 * `MediaAssetRecorder` 拿 `source_node_id` 建产物节点并拉 derivation 边，
 * 产物会以新节点的身份回到画布（成功文案复用 `editDoneText` 那句"成品已入画布"）。
 */
export function buildConcatCardBody(input: {
  nodeId: string;
  mainPath: string;
  upstreamPaths: readonly string[];
  filename?: string | null;
}): ConcatenateVideosBody {
  return {
    video_paths: [input.mainPath, ...input.upstreamPaths],
    scale_mode: DEFAULT_SCALE_MODE,
    filename: outputFilenameOrDefault(input.filename, `concat-${input.nodeId}`),
    source_node_id: input.nodeId,
  };
}

/** 合成音视频体：`replace` 固定 `false`（混音是安全侧；见模块头"不做第二套开关"）。 */
export function buildEmbedAudioCardBody(input: {
  nodeId: string;
  videoPath: string;
  audioPath: string;
  filename?: string | null;
}): EmbedAudioBody {
  return {
    video_path: input.videoPath,
    audio_path: input.audioPath,
    filename: outputFilenameOrDefault(input.filename, `embed-${input.nodeId}`),
    replace: false,
    source_node_id: input.nodeId,
  };
}

/** 对口型体——**P-318 三条的执行点**：空串/纯空白不带 `prompt` 键；非空 trim 后按原值进体。
 *
 * 与成片台面板（`MediaEditPanel.tsx` P-318 那格）同一条规则，两层一致不各说各话；
 * `LIP_SYNC_KEYS` 出口白名单不变（前端 `*_KEYS` 不减格）。
 * `filename` 同拼接/合音：用户改名就直接用，空则默认 `lipsync-<id>`。
 */
export function buildLipSyncCardBody(input: {
  nodeId: string;
  videoPath: string;
  audioPath: string;
  prompt: string;
  filename?: string | null;
}): LipSyncBody {
  const prompt = input.prompt.trim();
  return {
    video_path: input.videoPath,
    audio_path: input.audioPath,
    filename: outputFilenameOrDefault(input.filename, `lipsync-${input.nodeId}`),
    source_node_id: input.nodeId,
    ...(prompt === "" ? {} : { prompt }),
  };
}

// ── 上游取数：边 → 按类型分桶（渲染期键化 + 点击期直取同一份纯函数）────────

/** 上游 source 节点的读取面（RF store 的 `nodeLookup` 条目与 `reactFlow.getNode`
 * 的返回都能满足——只读 `type` 与 `data.path` 两格）。 */
export interface ConnectSourceNode {
  type?: string | null;
  data?: Record<string, unknown> | null;
}

export type ConnectEdge = { source: string; target: string };
export type ConnectNodeLookup = (nodeId: string) => ConnectSourceNode | undefined;

/** 边 → 上游素材路径（连线序＝数组序；空 path/纯空白不算素材；图/文/查不到的跳过）。 */
export function collectUpstreamConnectInputs(
  edges: readonly ConnectEdge[],
  getNodeById: ConnectNodeLookup,
  nodeId: string,
): ConnectUpstreamInputs {
  const videoPaths: string[] = [];
  const audioPaths: string[] = [];
  for (let index = 0; index < edges.length; index += 1) {
    const edge = edges[index];
    if (edge.target !== nodeId) continue;
    const source = getNodeById(edge.source);
    if (source === undefined) continue;
    const path = source.data?.path;
    if (typeof path !== "string" || path.trim() === "") continue;
    if (source.type === "video") videoPaths.push(path);
    else if (source.type === "audio") audioPaths.push(path);
  }
  return { videoPaths, audioPaths };
}

/** 渲染期把上游桶压成一个 primitive 键（zustand `Object.is` 才稳定，不整拍重渲）。 */
export function upstreamConnectKeyOf(inputs: ConnectUpstreamInputs): string {
  const parts: string[] = [];
  for (const path of inputs.videoPaths) parts.push(`v\u0000${path}`);
  for (const path of inputs.audioPaths) parts.push(`a\u0000${path}`);
  return parts.join("\u0001");
}

/** 键 → 桶（与 `upstreamConnectKeyOf` 互逆；路径里的分隔符按先入先出配对，不猜类型）。 */
export function splitUpstreamConnectInputs(key: string): ConnectUpstreamInputs {
  const videoPaths: string[] = [];
  const audioPaths: string[] = [];
  if (key === "") return { videoPaths, audioPaths };
  for (const part of key.split("\u0001")) {
    const separator = part.indexOf("\u0000");
    if (separator < 0) continue;
    const kind = part.slice(0, separator);
    const path = part.slice(separator + 1);
    if (kind === "v") videoPaths.push(path);
    else if (kind === "a") audioPaths.push(path);
  }
  return { videoPaths, audioPaths };
}

// ── ★★ P-358 第二步：连线那一刻的即时反馈 ──────────────────
//
// 第一步只回答"生成那一刻吃了哪几路"；用户把一条线连到目标卡之后**仍看不出这条线
// 在起什么作用**（真机原句「无法验证节点之间能否传参」）。本段补的是**连上即见**：
// 不点生成、不点加工，目标卡上就有一句人话说明这条边干什么。
//
// ★ e1 口径：连线回显与生成回显是**两处显示、一件事**——名词必须
// 同源。所以名词表在本文件**只此一份**（`CONNECT_MEDIA_NOUNS`），`MediaNode` 的生成
// 回显（「本次参考：图片 2」）也读它；两处用同一词根（「视频参考」⇄「视频 1」），
// 不许一处叫"参考素材"、另一处叫"吃了哪几路"。
//
// 判据只吃**源卡类型 × 目标卡类型 × 上游有没有内容**三格：
// - 参考类（图/视频/音频/文本）按 `cardGeneration` 的四路参考走；
// - 拼接上游按 `resolveCardVideoConnect` 的同一把标准数（同类型 + 工作区相对路径）；
// - 其余类型**明说"不参与"**，不静默（静默＝用户以为连上了就会生效）。

/** 源卡/目标卡的名词（连线回显与生成回显**共用**；e1 钉死同源）。 */
export const CONNECT_MEDIA_NOUNS = {
  image: "图片",
  video: "视频",
  audio: "音频",
  text: "文本",
} as const;

export type ConnectMediaNoun = keyof typeof CONNECT_MEDIA_NOUNS;

/** 非媒体卡的名词（只用于「目标卡不吃 X」那句；这些类型不参与任何参考/加工）。 */
const CONNECT_OTHER_NOUNS: Record<string, string> = {
  table: "表格",
  sticker: "贴纸",
  group: "分组",
  file: "文件",
  placeholder: "占位卡",
};

/** 认不出的卡类型（防御：边可能指向库里已经没有的节点）。 */
const CONNECT_UNKNOWN_SOURCE_NOUN = "未知类型";

/** 「图片参考」「视频参考」——与生成回显「本次参考：图片 2」同一词根。 */
export const CONNECT_ROLE_IMAGE_REFERENCE = `${CONNECT_MEDIA_NOUNS.image}参考`;
export const CONNECT_ROLE_VIDEO_REFERENCE = `${CONNECT_MEDIA_NOUNS.video}参考`;
/** 视频卡收音频：既作参考、也是合音／对口型（P-304 三条加工）的辅输入。 */
export const CONNECT_ROLE_AUDIO_FOR_VIDEO = "合音/对口型的音频";
/** 文本源卡：正文拼进提示词（`cardGeneration` 的 `referenceTextContent` 那条路）。 */
export const CONNECT_ROLE_TEXT_PROMPT = `${CONNECT_MEDIA_NOUNS.text}会拼进提示词`;
/** 拼接（P-304 的 concat；视频卡与音频卡同一条，词不分裂）。 */
export const CONNECT_ROLE_CONCAT = "拼接上游";
/** 一次拼接至少要有几段（卡自己算一段；空卡则全靠上游）。 */
export const CONNECT_CONCAT_MINIMUM_SEGMENTS = 2;
/** 这句的前缀（与生成回显的「本次参考：」并列；同形不同前缀）。 */
export const CONNECT_FEEDBACK_PREFIX = "连线：";
/** 多行作用之间的分隔（汇总成一句可读清单）。 */
export const CONNECT_FEEDBACK_SEPARATOR = "；";
/** 同一作用出现多次时的计数后缀（多条同类边）。 */
function formatConnectFeedbackRepeat(text: string, count: number): string {
  return count > 1 ? `${text} ×${count}` : text;
}

/** 目标卡不吃这个源类型（点名的就是源卡那一类，不写"暂不支持"）。 */
export function formatConnectUnused(sourceNoun: string): string {
  return `这条线暂不参与（目标卡不吃${sourceNoun}）`;
}

/** 源卡类型对，但卡上还没有素材（`data.path` 空）——这条边此刻传不了东西。 */
export function formatConnectNoContent(sourceNoun: string): string {
  return `这条线暂不参与（上游${sourceNoun}还没有内容）`;
}

/** 拼接上游的账：已连 N 条同类型上游；卡自己有一段时它也算一段（P-359 B 的契约）。 */
export function formatConnectConcatSummary(input: {
  readonly upstreamCount: number;
  readonly hasMainSegment: boolean;
}): string {
  const segments = input.upstreamCount + (input.hasMainSegment ? 1 : 0);
  if (segments >= CONNECT_CONCAT_MINIMUM_SEGMENTS) {
    return `${CONNECT_ROLE_CONCAT}（已连 ${input.upstreamCount} 条，至少 ${CONNECT_CONCAT_MINIMUM_SEGMENTS} 条可拼）`;
  }
  return `${CONNECT_ROLE_CONCAT}（已连 ${input.upstreamCount} 条，还差 ${
    CONNECT_CONCAT_MINIMUM_SEGMENTS - segments
  } 条可拼）`;
}

/** 一条入边（渲染期从 store 键里拆出来的三格；`sourcePath` 只判"有没有内容"）。 */
export interface IncomingConnectEdge {
  readonly id: string;
  readonly sourceType: string | null | undefined;
  readonly sourcePath: string | null | undefined;
}

/** 一句反馈（`key` 稳定到**边**或汇总那一行——将来分行渲染/测试定位都靠它）。 */
export interface ConnectFeedbackLine {
  readonly key: string;
  readonly text: string;
}

/** 拼接汇总行的稳定键（边 id 是 `source->target`，不会撞上这个前缀）。 */
const CONNECT_CONCAT_LINE_KEY = "connect-feedback:concat";

/** 认得出媒体名词的类型才收窄（不用 `in`：`"toString" in obj` 会走原型链）。 */
function connectMediaNounOf(type: string | null | undefined): ConnectMediaNoun | null {
  switch (type) {
    case "image":
    case "video":
    case "audio":
    case "text":
      return type;
    default:
      return null;
  }
}

/** 源卡那句名词（媒体用共享表；其余卡类型点名，认不出给"未知类型"）。 */
function connectSourceNounOf(type: string | null | undefined): string {
  const mediaNoun = connectMediaNounOf(type);
  if (mediaNoun !== null) return CONNECT_MEDIA_NOUNS[mediaNoun];
  return CONNECT_OTHER_NOUNS[type ?? ""] ?? CONNECT_UNKNOWN_SOURCE_NOUN;
}

/** 这条边在目标卡上干什么（**纯函数**；卡片只负责画）。
 *
 * 目标卡不是 image/video/audio ⇒ 回空表（file/占位卡没有可解释的接收面，不添噪音）。
 * 顺序＝连线顺序，拼接汇总压最后一行（读起来是"各路参考 ⇒ 合计能拼几段"）。
 */
export function describeIncomingConnectFeedback(input: {
  readonly target: CardConnectNode;
  readonly edges: readonly IncomingConnectEdge[];
}): readonly ConnectFeedbackLine[] {
  const targetType = input.target.type;
  if (targetType !== "image" && targetType !== "video" && targetType !== "audio") return [];

  const lines: ConnectFeedbackLine[] = [];
  let concatUpstreamCount = 0;
  for (const edge of input.edges) {
    const sourceNoun = connectSourceNounOf(edge.sourceType);
    const sourceKind = connectMediaNounOf(edge.sourceType);
    // 类型就不吃：明说不参与（不静默）——先于"有没有内容"判，话才说得准。
    if (sourceKind === null) {
      lines.push({ key: edge.id, text: formatConnectUnused(sourceNoun) });
      continue;
    }
    // 类型对但卡上还没素材（空卡/任务卡未出片）：此刻传不了东西，也不冒充参考。
    const sourceHasContent = readNonBlankString(edge.sourcePath) !== null;
    if (!sourceHasContent) {
      lines.push({ key: edge.id, text: formatConnectNoContent(sourceNoun) });
      continue;
    }

    if (targetType === "image") {
      if (sourceKind === "image") {
        lines.push({ key: edge.id, text: CONNECT_ROLE_IMAGE_REFERENCE });
      } else if (sourceKind === "text") {
        lines.push({ key: edge.id, text: CONNECT_ROLE_TEXT_PROMPT });
      } else {
        lines.push({ key: edge.id, text: formatConnectUnused(sourceNoun) });
      }
      continue;
    }

    if (targetType === "video") {
      if (sourceKind === "image") {
        lines.push({ key: edge.id, text: CONNECT_ROLE_IMAGE_REFERENCE });
      } else if (sourceKind === "video") {
        lines.push({ key: edge.id, text: CONNECT_ROLE_VIDEO_REFERENCE });
        // 拼接只认**工作区相对路径**（`resolveCardVideoConnect` 的同一把标准）——
        // 参考那一句按"有内容"算，拼接这一段按"发得出去"算，两层不混。
        if (isWorkspaceRelativeMediaPath(edge.sourcePath)) concatUpstreamCount += 1;
      } else if (sourceKind === "audio") {
        lines.push({ key: edge.id, text: CONNECT_ROLE_AUDIO_FOR_VIDEO });
      } else {
        lines.push({ key: edge.id, text: CONNECT_ROLE_TEXT_PROMPT });
      }
      continue;
    }

    // 音频卡：只有拼接；音频上游那一路由下面的汇总行统一计数（不重复说两遍）。
    if (sourceKind === "audio") {
      if (isWorkspaceRelativeMediaPath(edge.sourcePath)) concatUpstreamCount += 1;
    } else {
      lines.push({ key: edge.id, text: formatConnectUnused(sourceNoun) });
    }
  }

  if ((targetType === "video" || targetType === "audio") && concatUpstreamCount > 0) {
    const mainPath = readNonBlankString(input.target.data?.path);
    lines.push({
      key: CONNECT_CONCAT_LINE_KEY,
      text: formatConnectConcatSummary({
        upstreamCount: concatUpstreamCount,
        hasMainSegment: isWorkspaceRelativeMediaPath(mainPath),
      }),
    });
  }
  return lines;
}

/** 多行 → 一句可读清单（同一条作用重复出现压成 `×N`；空表 ⇒ `null`，调用方整件不画）。 */
export function formatConnectFeedback(
  lines: readonly ConnectFeedbackLine[],
): string | null {
  if (lines.length > 0) {
    const counts = new Map<string, number>();
    for (const line of lines) counts.set(line.text, (counts.get(line.text) ?? 0) + 1);
    const parts: string[] = [];
    for (const [text, count] of counts) parts.push(formatConnectFeedbackRepeat(text, count));
    return `${CONNECT_FEEDBACK_PREFIX}${parts.join(CONNECT_FEEDBACK_SEPARATOR)}`;
  }
  return null;
}

/** 渲染期把**全部**入边压成 primitive 键（zustand `Object.is` 才稳定）。
 *
 * 与 `upstreamConnectKeyOf` 分开：那个只收加工能吃的视频/音频**桶**——图片/文本/
 * 表格的边它看不见，而「连线即见」恰恰要看见它们。键里带 `path`：上游卡从空到有片
 * （任务卡出片）时这句也要跟着变，否则会拿"还没有内容"冒充新状态。 */
export type ConnectEdgeWithId = { id: string; source: string; target: string };

export function incomingConnectKeyOf(
  edges: readonly ConnectEdgeWithId[],
  getNodeById: ConnectNodeLookup,
  nodeId: string,
): string {
  const parts = edges
    .filter((edge) => edge.target === nodeId)
    .map((edge) => {
      const source = getNodeById(edge.source);
      const sourceType = typeof source?.type === "string" ? source.type : "";
      const sourcePath = typeof source?.data?.path === "string" ? source.data.path : "";
      return `${edge.id}\u0000${sourceType}\u0000${sourcePath}`;
    });
  return parts.join("\u0001");
}

/** 键 → 入边三格（与 `incomingConnectKeyOf` 互逆；形状不对的片段跳过，不猜）。 */
export function splitIncomingConnectKey(key: string): readonly IncomingConnectEdge[] {
  if (key === "") return [];
  const edges: IncomingConnectEdge[] = [];
  for (const part of key.split("\u0001")) {
    const [id, sourceType, sourcePath] = part.split("\u0000");
    if (id === undefined || id === "") continue;
    edges.push({
      id,
      sourceType: sourceType ?? "",
      sourcePath: sourcePath ?? "",
    });
  }
  return edges;
}
