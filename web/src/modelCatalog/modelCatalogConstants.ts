/** 模型目录（C 族收口件 · B6）—— 八条口的路径常量与形状。
 *
 * 路径照实取自 `src/server/routers/model_catalog.py`（模块头两张表 ＋ 各路由装饰器）：
 *
 * | 常量 | 路径 | 出处 |
 * |---|---|---|
 * | `MODEL_CATALOG_API_PATH` | `GET /api/models` | `src/server/routers/model_catalog.py` 的 `models_route`（E-02） |
 * | `MODEL_CATALOG_CONFIG_API_PATH` | `GET /api/v1/models/config` | `src/server/routers/model_catalog.py` 的 `models_config_route`（E-03） |
 * | `IMAGE_MODELS_API_PATH` | `GET /api/models/image` | `src/server/routers/model_catalog.py` 的 `image_models_route`（E-04） |
 * | `VIDEO_MODELS_API_PATH` | `GET /api/models/video` | `src/server/routers/model_catalog.py` 的 `video_models_route`（E-05） |
 * | `MENTION_MODELS_API_PATH` | `GET /api/mention-models` | `src/server/routers/model_catalog.py` 的 `mention_models_route`（E-06） |
 * | `SPEECH_MODELS_API_PATH` | `GET /api/models/speech` | `src/server/routers/model_catalog.py` 的 `speech_models_route`（E-⑦） |
 * | `MODEL_CONCURRENCY_LIMITS_API_PATH` | `GET /api/v1/models/concurrency/limits` | `src/server/routers/model_catalog.py` 的 `concurrency_limits_route`（E-07） |
 * | `MODEL_CONCURRENCY_USAGE_API_PATH` | `POST /api/v1/models/concurrency/usage`（**201**） | `src/server/routers/model_catalog.py` 的 `concurrency_usage_route`（E-08） |
 */

export const MODEL_CATALOG_API_PATH = "/api/models";
export const MODEL_CATALOG_CONFIG_API_PATH = "/api/v1/models/config";
export const IMAGE_MODELS_API_PATH = "/api/models/image";
export const VIDEO_MODELS_API_PATH = "/api/models/video";
export const MENTION_MODELS_API_PATH = "/api/mention-models";
export const SPEECH_MODELS_API_PATH = "/api/models/speech";
export const MODEL_CONCURRENCY_LIMITS_API_PATH = "/api/v1/models/concurrency/limits";
export const MODEL_CONCURRENCY_USAGE_API_PATH = "/api/v1/models/concurrency/usage";

// ── 形状（逐条对应 `src/server/routers/model_catalog.py` 的字段）─────────────────────

/** 一条媒体条目（B 组云条目形状的最必要几格；本地表字段缺失时按缺席）。 */
export interface ModelCatalogEntry {
  id: string;
  name?: string;
  display_name?: string;
  backend?: string;
  model_name?: string;
  type?: string;
  [key: string]: unknown;
}

/** `GET /api/models`（＝`/api/v1/models/config` 别名）的五键对象。 */
export interface ModelCatalogBody {
  imageModels: ModelCatalogEntry[];
  videoModels: ModelCatalogEntry[];
  audioModels: ModelCatalogEntry[];
  textModels: ModelCatalogEntry[];
  defaultTextModelId: string;
}

/** 提及表条目（`to_mention_entry` 的九键）。 */
export interface MentionModelEntry {
  id: string;
  type: string;
  display_name?: string;
  model_name: string;
  mention_name: string;
  description: string;
  icon_url: string;
  visibility: string;
  series_id: string;
}

export interface ConcurrencyLimitItem {
  model: string;
  total_concurrency: number;
}

export interface ConcurrencyUsageItem {
  model: string;
  used_concurrency: number;
}

/** 入口钮/页签上的字。
 * ★ 早先**写死在 `ModelCatalogEntry.tsx` 的钮里**，而外壳的「模型台」页签要用同一个字
 * ⇒ 提成常量，两处共用一份（同例＝`VOICE_ENTRY_LABEL` 本来就在 `voiceConstants.ts`）。
 * 它也是**撤顶栏**时要活着的那份（撤钮不撤字）。
 * `ModelCatalogEntry.tsx` 已删除，旧坐标失效、不再引。
 * `ModelCatalogPanel` 页签已从模型台移除（P-140b）⇒ **本常量今天没有上屏消费**
 * （面板源码保留、不再挂载）。保留常量只为将来若恢复模型目录时不必另造字。 */
export const MODEL_CATALOG_ENTRY_LABEL = "模型目录";
