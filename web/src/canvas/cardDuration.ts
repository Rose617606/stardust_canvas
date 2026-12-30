/** 生成任务卡上的「时长」那一格 —— **唯一的判据**（体验 #3）。
 *
 * ## 这一格的取值与落点
 *
 * | 事实 | 本仓落点 |
 * |---|---|
 * | 时长由货单声明（`params.duration`；没有该声明的货单没有这一格） | `comfyui-workflows/h3_t2v.manifest.json` |
 * | MiniMax-H3 的取值集与缺省（`options`／`default`） | 十二档 `4..15`，缺省 `"5"`（`H3_DURATION_OPTIONS_SECONDS`／`H3_DURATION_DEFAULT_SECONDS`） |
 * | 渲染：一条滑杆 ＋ 一个数字框 | `CardDurationControl.tsx` |
 * | 控件与埋点 | 容器 `data-action-ui-id: "canvas.params.duration-control"`；`-min` / `-slider` / `-max` / `-input` 四颗 |
 * | "落点吸附"的语义 | 按与目标值的最近距离取档（`nearestDurationOption`） |
 * | 值进参数的渠道 | `withDurationParam` → `useUpdateNodeData`（浅合并写回 `data.params`） |
 *
 * ⇒ MiniMax-H3 有 12 档（`4..15`）且连号 ⇒ 这一格画的是**滑杆**。
 *
 * ## 本仓这一格落在哪、值怎么走（链路逐跳，逐条核对）
 *
 * 本仓没有"模型目录"这一层，卡的 `model_id` **就是工作流 id**（`generationTaskApi.ts`
 * 模块头）。所以这一格按**工作流 id 建表**，表里两条：落点键、取值集。
 *
 * ```
 * 卡 data.params.duration = "10"              ← 本模块写（值必须是**字符串**，见下）
 *   → cardGeneration.ts:159  body.params = data.params
 *   → POST /api/generate/video {params:{…}}   （同步口；DTO 的 params 是对象）
 *   → `src/server/routers/generation.py` 的 `_handle_generate` 建卡 → 卡 data.params
 *   → `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.read_string_record` read_string_record(data["params"])   ★ 只收字符串，其余静默丢
 *   → run_generator(params) → `src/engines/comfyui_engine.py` 的 `_load_injected_workflow` 的 `library.inject`
 *   → `workflow_library.py` 的 `_resolve_landings`：货单声明 `duration` ⇒ 落 `140:133.value`
 *   → 写进 140:133（PrimitiveFloat）的 inputs.value → 提交云端
 * ```
 *
 * **键＝manifest 名 `duration`**（切名后）：`comfyui-workflows/h3_t2v.manifest.json`
 * 的 `params.duration = {node: "140:133", input: "value"}`。卡上 `data.params.duration`
 * 存的就是这个逻辑参数名，提交体是 `params: { ...data.params }`——
 * 键就是**逻辑参数名**，不是落点坐标。
 *
 * 旧键 `140:133.value`（切名前的键约定 `<节点id>.<输入名>`）**只读回落、写时清零、
 * 不做载入迁移**：打开画布就改文件会和保存队列/撤销/冲突检测抢写。读时新键优先——
 * 新键存在但坏 ⇒ 回缺省，**不回落旧键**（否则坏新值会复活旧值）；新键缺席才读旧键。
 * 写时把旧键一并删掉：同一落点两个键时，`inject` 按 dict 序后写的静默赢（暗雷 #2）。
 *
 * **值必须是字符串**：`read_string_record`（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.read_string_record`）逐值判
 * `isinstance(item, str)`，数字会被**静默丢掉**——那正是"用户以为改了、其实没改"。
 * 而字符串并不会挡住云端：ComfyUI 收载荷时会按输入类型强转
 * （`execution.py:995-997`：`if input_type == "FLOAT": val = float(val)`，本机 ComfyUI 0.34.0
 * 上核对过；云端那份**未做字节级核对**）。
 *
 * ## 为什么按工作流 id 建表、而不是"凡是视频卡都给"
 *
 * manifest 的 `duration` 声明只对 `h3_t2v` 这一条工作流成立。给别的视频工作流画上这一格，
 * 用户一拧就等于往一个没有那个输入的图上写值——`inject` 会**响亮地**抛
 * （`workflow_library.py` 的 `_resolve_landings`，"参数注入不许静默丢弃"），但那已经是一次跑不起来的
 * 生成了。所以这一步不猜：**表里没有的工作流，就没有这一格**。
 */

import {
  mergeCardParam,
  readNonBlankString,
  readParamsObject,
} from "./cardParamCore";

/** 取值集与落点：一条工作流一条记录。 */
export interface CardDurationSpec {
  /** 参数名＝**manifest 名**（`h3_t2v.manifest.json` 的 `params` 键）。 */
  paramKey: string;
  /** 同一落点被旧键约定写过的名字——读时回落、写时删掉（暗雷 #2）。 */
  legacyParamKeys: readonly string[];
  /** **字符串**取值集（`options` 就是字符串："4" 与 4 不是一回事）。 */
  options: readonly string[];
  defaultValue: string;
}

/** MiniMax-H3 声明的那十二档（`options: ["4", "5", … "15"]`）。 */
export const H3_DURATION_OPTIONS_SECONDS: readonly string[] = [
  "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15",
];

/** 那一条 `default`。 */
export const H3_DURATION_DEFAULT_SECONDS = "5";

/**
 * `h3_t2v` 的时长参数名：**manifest 名 `duration`**。
 *
 * 货单声明在 `comfyui-workflows/h3_t2v.manifest.json`：
 * `"duration": {"node": "140:133", "input": "value"}`。落点仍是 `140:133`
 * （`PrimitiveFloat`）的输入 `value`——出处是**盘上工作流文件核对**：
 * `<repo>/comfyui-workflows/h3_t2v.json` 里
 * `"140:133": {"class_type": "PrimitiveFloat", "inputs": {"value": 5}}`，它经
 * `140:132`（`ComfyMathExpression`，把秒换成 H3 要的 `17k+5` 帧）进 `140:131` 的
 * 第二路输入。取值集取 H3 档（上表）——**不许自创档位**。
 */
export const H3_DURATION_PARAM_KEY = "duration";

/** 切 manifest 名前卡上写的旧键（键约定 `<节点id>.<输入名>`）：读时回落、写时清零。 */
export const H3_DURATION_LEGACY_PARAM_KEYS = ["140:133.value"] as const;

/** 工作流 id → 时长那一格。**表里没有的，就没有这一格。**
 *
 * ★ `h3_r2v` 与 `h3_t2v` 的货单声明的是**同一个落点**
 * （`duration → 140:133.value`，`comfyui-workflows/h3_r2v.manifest.json`），
 * 所以共用同一份 spec（档位/缺省/旧键都不另写一份）。 */
export const CARD_DURATION_SPECS: Readonly<Record<string, CardDurationSpec>> = {
  h3_t2v: {
    paramKey: H3_DURATION_PARAM_KEY,
    legacyParamKeys: H3_DURATION_LEGACY_PARAM_KEYS,
    options: H3_DURATION_OPTIONS_SECONDS,
    defaultValue: H3_DURATION_DEFAULT_SECONDS,
  },
  h3_r2v: {
    paramKey: H3_DURATION_PARAM_KEY,
    legacyParamKeys: H3_DURATION_LEGACY_PARAM_KEYS,
    options: H3_DURATION_OPTIONS_SECONDS,
    defaultValue: H3_DURATION_DEFAULT_SECONDS,
  },
};

/** 卡片给这一层的入参：id／type／data 三格（与 `cardGeneration` / `cardEdit` 同形）。 */
export interface CardDurationNode {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

export type CardDuration =
  | { state: "not-a-duration-card" }
  | {
      state: "ready";
      paramKey: string;
      /** 同一落点的旧键（写回时删掉；读时只在新键缺席时回落）。 */
      legacyParamKeys: readonly string[];
      options: readonly string[];
      /** 当前值（**字符串**；缺省或坏值都归一到这里，见 `resolveCardDuration`）。 */
      seconds: string;
    };

/**
 * 读这一格的原始值：**新键优先**；新键缺席（`undefined` 与缺席同义）才回落旧键。
 *
 * Why 新键坏了也不回落旧键：旧键是新键的前身；新键一旦被写过就代表链路已经切到它。
 * 让坏新值回落旧键，等于把一条本应被清掉的历史值"复活"——用户看到的与卡上写着的
 * 不是同一格，是静默错。所以坏新值一律回缺省（由调用方归一）。
 */
function readDurationRawValue(
  stored: Record<string, unknown>,
  spec: CardDurationSpec,
): unknown {
  if (stored[spec.paramKey] !== undefined) return stored[spec.paramKey];
  for (const legacyKey of spec.legacyParamKeys) {
    if (stored[legacyKey] !== undefined) return stored[legacyKey];
  }
  return undefined;
}

/**
 * 这张卡现在能不能选时长、选的是哪一档。**判据只有这一份**（卡片与写值两处共用）。
 *
 * 三个"不是这一格"的格（都不猜、都不画控件）：
 * 1. 不是视频任务卡（媒体卡没有 `model_id`；图/音/文/表各支也没有这一格）；
 * 2. `model_id` 全空白／非字符串（与建卡同一套标准）；
 * 3. `model_id` 不在 `CARD_DURATION_SPECS` 里（落点键只对表内工作流成立）。
 *
 * 卡上那一格的**坏值**（不在取值集、或不是字符串）一律归一成**缺省**，而不是按原值
 * 送出去：执行口只认字符串，数字会被静默丢掉；送一个不在取值集里的档位，云端那次
 * 生成是什么样没人知道（`allowed` 也是**按原值**比对，不做隐式转换）。
 */
export function resolveCardDuration(node: CardDurationNode): CardDuration {
  if (node.type !== "video") return { state: "not-a-duration-card" };
  const modelId = readNonBlankString(node.data?.model_id);
  if (modelId === null) return { state: "not-a-duration-card" };
  const spec = CARD_DURATION_SPECS[modelId];
  if (spec === undefined) return { state: "not-a-duration-card" };

  const stored = readParamsObject(node.data?.params);
  const raw = readDurationRawValue(stored, spec);
  const seconds =
    typeof raw === "string" && spec.options.includes(raw) ? raw : spec.defaultValue;
  return {
    state: "ready",
    paramKey: spec.paramKey,
    legacyParamKeys: spec.legacyParamKeys,
    options: spec.options,
    seconds,
  };
}

/**
 * 写回卡上 `data.params`：**合并**，不动别的键；**写新键时删旧键**。
 *
 * Why 合并而不是覆盖：`updateNodeData` 那一口是 `data` 的**浅合并**
 * （`useCanvasDocument.ts:396`），传 `{params}` 进去会把整张参数表换掉——卡上别的
 * 参数（比如 `140:131.prompt`）会连同这一次改动一起消失。这里是那一层前面唯一的
 * 闸。
 *
 * Why 值写成字符串：见模块头（`read_string_record` 只收字符串）。
 *
 * Why 传 `legacyParamKeys`：旧键与新键落同一处（`140:133.value`），`inject` 按 dict
 * 序先后写、**后写的静默赢**；不删旧键就可能让一次新写入被旧值覆盖（暗雷 #2）。
 */
export function withDurationParam(
  params: unknown,
  paramKey: string,
  seconds: string,
  legacyParamKeys: readonly string[],
): Record<string, unknown> {
  // 合并 / 字符串值 / 空串删键 / 旧键清零四条闸都在 `mergeCardParam` 那一份
  // （与参数 chip 共用）。
  return mergeCardParam(params, paramKey, seconds, legacyParamKeys);
}

/**
 * 秒数 → 最近的那一档（按"最近距离"取档）。
 *
 * 非有限数回 `null`——"没给"由调用方按缺省办；这里同样**不编一个档**，
 * 让调用方把这一下丢掉（滑杆在拖拽中会给出小数，非有限数只可能是外面塞进来的坏值）。
 */
export function nearestDurationOption(
  seconds: number,
  options: readonly string[],
): string | null {
  if (!Number.isFinite(seconds) || options.length === 0) return null;
  let nearest = options[0];
  for (const option of options) {
    if (Math.abs(Number(option) - seconds) < Math.abs(Number(nearest) - seconds)) {
      nearest = option;
    }
  }
  return nearest;
}
