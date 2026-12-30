/** P-25：三条**现成**后端搜索接口的传输面 —— 只加前端腿，不改后端。
 * ★ P-309：**记忆那条腿撤下**（偏好页记忆节按产品决定撤除，记忆归 agent
 *   自治；后端路由与 MCP `memory` 工具未动）⇒ 本文件现只有两条搜索腿。
 * ★ P-25 另有**四条全量列表腿**在本文件末尾（`fetchWorkflowList` 等，见该节头注）。
 *
 * | 这一条 | 方法 + 路径 | 回体 | 出处（后端） |
 * |---|---|---|---|
 * | 素材实体 | `GET /api/asset-center/search?q=&limit=` | 200 `{entities}`（`AssetEntitySummary` 七格） | `src/server/routers/asset_center.py` 的 `search` 路由 ⇒ `controller_search`；行形状＝`src/canvas/asset_center/repo.py` 的 `row_to_entity_summary` |
 * | 项目资产 | `GET /api/files/project-asset-mention-search?q=&limit=` | 200 `{items, truncated}` | `src/server/routers/project_assets.py` 的 `project_asset_mention_search` ⇒ `mention_search.py` 的 `_search_entry` |
 *
 * ## 三条口径（与既有客户端同族）
 *
 * 1. **URL 组装一律用既有客户端常量**：素材实体走 `ASSET_CENTER_SEARCH_API_PATH`，
 *    项目资产走 `projectAssetsConstants.projectAssetMentionSearchPath`——本模块不抄第二份路径；
 * 2. **非 2xx 读本仓两键信封 `{code, message}`** ⇒ `SearchApiLegError(status, code, message)`，
 *    不静默吞成"没有结果"（同 `canvasSearchClient.ts` 头注那条记录）；
 * 3. **坏条目丢弃并记**：单条字段缺失/类型不对只丢那一条（`console.error`），不炸整轮；
 *    信封本身坏（`entities`/`items` 不是数组）才算整路契约破裂。
 *
 * ## 为什么不直接用现成客户端
 *
 * `createProjectAssetsClient` / `createAssetCenterClient` 的检索方法
 * **都不收 `AbortSignal`**（两件的签名如此），而搜索面换字必须撤上一发。本模块只补
 * "带取消信号的一发"，路径与错误体读法仍复用它们的常量／同族形状；不改那两个客户端
 * （本文件边界只到 `web/src/search/*`）。
 */

import {
  ASSET_CENTER_SEARCH_API_PATH,
  ENTITY_TYPES,
  type EntityType,
} from "../assetCenter/assetCenterConstants";
import type { AssetEntitySummary } from "../assetCenter/assetCenterApi";
import {
  COMFYUI_WORKFLOWS_API_PATH,
  type ComfyUiWorkflowRow,
} from "../comfyui/comfyuiLibraryConstants";
import { SKILLS_API_PATH, type SkillRow } from "../skills/skillsConstants";
import { voicesPath, type VoiceInfo } from "../voice/voiceConstants";
import { MENTION_MODELS_API_PATH } from "../modelCatalog/modelCatalogConstants";
import { isAbortError } from "./canvasSearchClient";
import {
  projectAssetMentionSearchPath,
  type ProjectAssetMentionItem,
} from "../projectAssets/projectAssetsConstants";
import { SEARCH_RESULT_LIMIT } from "./searchConstants";

/** 搜索请求失败（传输 / 非 2xx / 回体契约破裂）。
 * 与 `CanvasSearchError` 分开：那是画布搜索自己的契约名，这是三条现成接口共用的传输层。 */
export class SearchApiLegError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "SearchApiLegError";
    this.status = status;
    this.code = code;
  }
}

export interface SearchApiLegOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  readonly baseUrl: string;
  /** 取消信号（换查询时撤上一发）。 */
  readonly signal?: AbortSignal;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  readonly fetchImpl?: typeof fetch;
}

// ── URL 构造（测试与调用点共用；路径/参数名不在别处再写一遍）────────────

/** `GET /api/asset-center/search?q=&limit=`（`q` 必填；次序 q → limit，与现成客户端一致）。 */
export function buildAssetEntitySearchUrl(
  baseUrl: string,
  query: string,
  limit: number = SEARCH_RESULT_LIMIT,
): string {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  return `${baseUrl}${ASSET_CENTER_SEARCH_API_PATH}?${params.toString()}`;
}

/** `GET /api/files/project-asset-mention-search?q=&limit=`（**没有** workspace 参数）。 */
export function buildProjectAssetSearchUrl(
  baseUrl: string,
  query: string,
  limit: number = SEARCH_RESULT_LIMIT,
): string {
  return projectAssetMentionSearchPath(query, baseUrl, limit);
}

// ── 公共小件 ────────────────────────────────────────────────────────────

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readString(row: Record<string, unknown>, key: string): string | null {
  const value = row[key];
  return typeof value === "string" ? value : null;
}

function readNumber(row: Record<string, unknown>, key: string): number | null {
  const value = row[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** 单条坏数据：说清是哪条路的第几条、为什么——不静默（工程底线 7）。 */
function dropMalformed(leg: string, index: number, reason: string): void {
  console.error(`search-legs: ${leg} 第 ${index + 1} 条字段不合契约，已丢弃（${reason}）`);
}

function assertQuery(leg: string, query: string): void {
  if (query.trim() === "") {
    throw new SearchApiLegError(0, "invalid_request", `${leg}: query must not be empty`);
  }
}

function assertBaseUrl(leg: string, baseUrl: string): void {
  if (!baseUrl) {
    throw new SearchApiLegError(0, undefined, `${leg}: baseUrl is required`);
  }
}

/** 读 `{<key>: [...]}` 信封；信封坏了＝整路契约破裂（不拿半个回执当成功）。 */
function readArrayEnvelope(
  leg: string,
  payload: unknown,
  key: string,
): unknown[] {
  if (!isRecord(payload)) {
    throw new SearchApiLegError(200, "INVALID_SEARCH_RESPONSE", `${leg}: response is not an object`);
  }
  const value = payload[key];
  if (!Array.isArray(value)) {
    throw new SearchApiLegError(
      200,
      "INVALID_SEARCH_RESPONSE",
      `${leg}: response is missing ${key}[]`,
    );
  }
  return value;
}

interface ErrorBody {
  readonly code?: string;
  readonly message?: string;
}

function readErrorBody(payload: unknown): ErrorBody {
  if (!isRecord(payload)) return {};
  return {
    code: typeof payload.code === "string" ? payload.code : undefined,
    message: typeof payload.message === "string" ? payload.message : undefined,
  };
}

/** 一发 GET ＋ JSON；撤单按原值穿出（调用方靠 `AbortError` 认它）。 */
async function fetchJson(
  url: string,
  leg: string,
  options: SearchApiLegOptions,
): Promise<unknown> {
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  let response: Response;
  try {
    response = await doFetch(url, { method: "GET", signal: options.signal });
  } catch (error) {
    if (isAbortError(error)) throw error;
    const message = error instanceof Error ? error.message : String(error);
    throw new SearchApiLegError(0, undefined, `${leg} request failed: ${message}`);
  }

  let payload: unknown;
  try {
    payload = (await response.json()) as unknown;
  } catch (error) {
    if (isAbortError(error)) throw error;
    payload = undefined;
  }

  if (!response.ok) {
    const { code, message } = readErrorBody(payload);
    throw new SearchApiLegError(
      response.status,
      code,
      message ?? `${leg} failed with status ${response.status}`,
    );
  }
  return payload;
}

// ── 三条腿 ──────────────────────────────────────────────────────────────

/** 读 `entities[]`：七格齐全才收（`type` 必须在 `ENTITY_TYPES` 内）。 */
export function readAssetEntityItems(payload: unknown): AssetEntitySummary[] {
  const list = readArrayEnvelope("asset-center", payload, "entities");
  const entities: AssetEntitySummary[] = [];
  list.forEach((item, index) => {
    if (!isRecord(item)) {
      dropMalformed("asset-center", index, "不是对象");
      return;
    }
    const id = readString(item, "id");
    const name = readString(item, "name");
    const type = readString(item, "type");
    const description = readString(item, "description");
    const updatedAt = readNumber(item, "updatedAt");
    const useCount = readNumber(item, "useCount");
    if (!id || !name || !type || description === null || updatedAt === null || useCount === null) {
      dropMalformed("asset-center", index, "缺 id/name/type/description/updatedAt/useCount 或类型不对");
      return;
    }
    if (!(ENTITY_TYPES as readonly string[]).includes(type)) {
      dropMalformed("asset-center", index, `未知实体类型 ${type}`);
      return;
    }
    const entity: AssetEntitySummary = {
      id,
      name,
      type: type as EntityType,
      description,
      updatedAt,
      useCount,
    };
    for (const key of ["coverUrl", "thumbnailUrl", "primaryAttachmentKind"] as const) {
      const value = item[key];
      if (value === undefined) continue;
      if (typeof value !== "string") {
        dropMalformed("asset-center", index, `${key} 不是字符串`);
        return;
      }
      entity[key] = value;
    }
    entities.push(entity);
  });
  return entities;
}

/** 搜素材实体（`GET /api/asset-center/search`）。 */
export async function searchAssetEntities(
  query: string,
  options: SearchApiLegOptions,
): Promise<AssetEntitySummary[]> {
  assertBaseUrl("asset-center", options.baseUrl);
  assertQuery("asset-center", query);
  const payload = await fetchJson(
    buildAssetEntitySearchUrl(options.baseUrl, query),
    "asset-center",
    options,
  );
  return readAssetEntityItems(payload);
}

/** 读 `items[]`：name/path/kind 必备；score/mtimeMs 出现则必须是有限数。 */
export function readProjectAssetItems(payload: unknown): ProjectAssetMentionItem[] {
  const list = readArrayEnvelope("project-assets", payload, "items");
  const items: ProjectAssetMentionItem[] = [];
  list.forEach((item, index) => {
    if (!isRecord(item)) {
      dropMalformed("project-assets", index, "不是对象");
      return;
    }
    const name = readString(item, "name");
    const path = readString(item, "path");
    const kind = readString(item, "kind");
    if (!name || !path || !kind) {
      dropMalformed("project-assets", index, "缺 name/path/kind 或类型不对");
      return;
    }
    const entry: ProjectAssetMentionItem = { name, path, kind };
    for (const key of ["score", "mtimeMs"] as const) {
      const value = item[key];
      if (value === undefined) continue;
      const parsed = readNumber(item, key);
      if (parsed === null) {
        dropMalformed("project-assets", index, `${key} 不是有限数`);
        return;
      }
      entry[key] = parsed;
    }
    items.push(entry);
  });
  return items;
}

/** 搜项目资产（`GET /api/files/project-asset-mention-search`）。 */
export async function searchProjectAssetMentions(
  query: string,
  options: SearchApiLegOptions,
): Promise<ProjectAssetMentionItem[]> {
  assertBaseUrl("project-assets", options.baseUrl);
  assertQuery("project-assets", query);
  const payload = await fetchJson(
    buildProjectAssetSearchUrl(options.baseUrl, query),
    "project-assets",
    options,
  );
  return readProjectAssetItems(payload);
}

// ── P-25：四条「全量列表」腿 ───────────────────────────────────────────
//
// 四条都是**不带搜索参数**的列举口——拉全量一次，之后由 `searchResults.ts` 的四个
// `build*Results` 本地过滤（不进后端、不逐键重拉）。
//
// | 这条腿 | 方法 + 路径 | 回体 | 出处（后端） |
// |---|---|---|---|
// | 流程库 | `GET /api/comfyui/workflows` | 200 `{workflows}`（七键行） | `comfyui_workflows.py` 的列举路由（`COMFYUI_WORKFLOWS_API_PATH`） |
// | 技能包 | `GET /api/skills` | 200 **裸数组**（`SkillRow`） | `skills.py` 的清单路由（`SKILLS_API_PATH`） |
// | 音色 | `GET /api/speech/voices` | 200 **裸数组**（`VoiceInfo`） | `voice_isolation.py` 的 `speech_voices_route`（`voicesPath`） |
// | 模型目录 | `GET /api/mention-models` | 200 **裸数组**（九键条目） | `model_catalog.py` 的 `mention_models_route` |
//
// ★ **模型目录为什么选 `/api/mention-models`**：`ModelCatalogPanel` 实际用的是
// `/api/models/image`＋`/api/models/video`＋`/api/models/speech`＋`/api/mention-models`
// 四条（外加并发上限）。前三条是**分池媒体表**（含 `hideInModelPicker` 的隐藏条目），
// 而 `/api/mention-models` 是服务端把 image→video→audio 三个池**合成、且只留
// `hideInModelPicker !== true` 的用户可选条目**（`mention_entries`，即"用户可搜的那一份"：
// 它就是 @ 提及菜单的取数口）。一条口覆盖三张媒体表，且与用户实际能选的集合一致。

/** 模型目录条目（`/api/mention-models` 的九键里本腿用得上的子集）。
 * `display_name`/`description`/`icon_url`/`visibility` 在源条目缺名时可整键缺席
 * （`to_mention_entry` 过 `drop_undefined_keys`）⇒ 这几个按**可缺席**建模。 */
export interface SearchMentionModelRow {
  id: string;
  type: string;
  model_name: string;
  /** 缺省时回落 `model_name`（后端 `??` 链的最后一跳）。 */
  mention_name: string;
  display_name?: string;
  description?: string;
  icon_url?: string;
  visibility?: string;
  series_id?: string;
}

// ── URL 构造（复用各客户端常量，不手拼魔法串）──────────────────────────

/** `GET /api/comfyui/workflows`（无查询参数）。 */
export function buildWorkflowListUrl(baseUrl: string): string {
  return `${baseUrl}${COMFYUI_WORKFLOWS_API_PATH}`;
}

/** `GET /api/skills`（无查询参数；运行时清单 `/api/skills/runtime` 与本口同形，
 * 服务端恒走本地降级 ⇒ 本腿只拉这一条，不重复取同一批数据）。 */
export function buildSkillListUrl(baseUrl: string): string {
  return `${baseUrl}${SKILLS_API_PATH}`;
}

/** `GET /api/speech/voices`（走既有 `voicesPath`）。 */
export function buildVoiceListUrl(baseUrl: string): string {
  return voicesPath(baseUrl);
}

/** `GET /api/mention-models`（无查询参数）。 */
export function buildMentionModelListUrl(baseUrl: string): string {
  return `${baseUrl}${MENTION_MODELS_API_PATH}`;
}

// ── 逐条读与校验 ────────────────────────────────────────────────────────

/** 读**裸数组**信封（skills / voices / mention-models 三条）：不是数组＝整路契约破裂。 */
function readBareArray(leg: string, payload: unknown): unknown[] {
  if (!Array.isArray(payload)) {
    throw new SearchApiLegError(
      200,
      "INVALID_SEARCH_RESPONSE",
      `${leg}: response is not an array`,
    );
  }
  return payload;
}

/** 字符串数组字段：缺席回空数组（后端总会给，但坏形状不许炸整轮）。 */
function readStringArrayField(
  leg: string,
  row: Record<string, unknown>,
  key: string,
  index: number,
): string[] | null {
  const value = row[key];
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) {
    dropMalformed(leg, index, `${key} 不是字符串数组`);
    return null;
  }
  return value as string[];
}

/** 可选字符串字段：缺席放行，出现必须字符串。 */
function readOptionalString(
  leg: string,
  row: Record<string, unknown>,
  key: string,
  index: number,
): { present: boolean; value?: string } | null {
  const value = row[key];
  if (value === undefined) return { present: false };
  if (typeof value !== "string") {
    dropMalformed(leg, index, `${key} 不是字符串`);
    return null;
  }
  return { present: true, value };
}

/** 按 key 去重（保留首次出现＝源表序）。重复条目只丢后到的那条，不报错。 */
function dedupeBy<T>(rows: readonly T[], keyOf: (row: T) => string): T[] {
  const seen = new Set<string>();
  return rows.filter((row) => {
    const key = keyOf(row);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** 读 `{workflows}` 信封：七键齐全才收；`node_types` 必须是字符串数组。 */
export function readWorkflowRows(payload: unknown): ComfyUiWorkflowRow[] {
  const list = readArrayEnvelope("workflows", payload, "workflows");
  const rows: ComfyUiWorkflowRow[] = [];
  list.forEach((item, index) => {
    if (!isRecord(item)) {
      dropMalformed("workflows", index, "不是对象");
      return;
    }
    const id = readString(item, "id");
    const name = readString(item, "name");
    const title = readString(item, "title");
    const source = readString(item, "source");
    const nodeCount = readNumber(item, "node_count");
    const agentEnabled = item.agent_enabled;
    const nodeTypes = readStringArrayField("workflows", item, "node_types", index);
    if (
      !id ||
      !name ||
      title === null ||
      source === null ||
      nodeCount === null ||
      nodeTypes === null ||
      typeof agentEnabled !== "boolean"
    ) {
      if (nodeTypes !== null) {
        dropMalformed(
          "workflows",
          index,
          "缺 id/name/title/source/node_count/node_types/agent_enabled 或类型不对",
        );
      }
      return;
    }
    rows.push({
      id,
      name,
      title,
      source,
      node_count: nodeCount,
      node_types: nodeTypes,
      agent_enabled: agentEnabled,
    });
  });
  return dedupeBy(rows, (row) => row.id);
}

/** 读技能包裸数组：`SkillRow` 的必填格齐全才收（可选两格出现则必须是字符串）。 */
export function readSkillRows(payload: unknown): SkillRow[] {
  const list = readBareArray("skills", payload);
  const rows: SkillRow[] = [];
  list.forEach((item, index) => {
    if (!isRecord(item)) {
      dropMalformed("skills", index, "不是对象");
      return;
    }
    const name = readString(item, "name");
    const summary = readString(item, "summary");
    const summaryZh = readString(item, "summaryZh");
    const description = readString(item, "description");
    const enabled = item.enabled;
    const source = readString(item, "source");
    const creator = readString(item, "creator");
    const guidePrompt = readString(item, "guidePrompt");
    const guidePromptEn = readString(item, "guidePromptEn");
    const displayNameZh = readString(item, "displayNameZh");
    const version = readString(item, "version");
    const updatedAt = readNumber(item, "updatedAt");
    const tools = readStringArrayField("skills", item, "tools", index);
    const tags = readStringArrayField("skills", item, "tags", index);
    const tagsCn = readStringArrayField("skills", item, "tagsCn", index);
    const triggerWords = readStringArrayField("skills", item, "triggerWords", index);
    if (
      tools === null ||
      tags === null ||
      tagsCn === null ||
      triggerWords === null
    ) {
      // 四个数组字段已在 `readStringArrayField` 里逐条记过，不再重复记。
      return;
    }
    if (
      !name ||
      summary === null ||
      summaryZh === null ||
      description === null ||
      typeof enabled !== "boolean" ||
      source === null ||
      creator === null ||
      guidePrompt === null ||
      guidePromptEn === null ||
      displayNameZh === null ||
      version === null ||
      updatedAt === null
    ) {
      dropMalformed(
        "skills",
        index,
        "缺 name/summary/summaryZh/description/enabled/source/creator/guidePrompt/guidePromptEn/displayNameZh/version/updatedAt 或类型不对",
      );
      return;
    }
    const skill: SkillRow = {
      name,
      summary,
      summaryZh,
      description,
      enabled,
      source,
      tools,
      tags,
      tagsCn,
      creator,
      triggerWords,
      guidePrompt,
      guidePromptEn,
      displayNameZh,
      version,
      updatedAt,
    };
    for (const key of ["coverUrl", "authorCn"] as const) {
      const optional = readOptionalString("skills", item, key, index);
      if (optional === null) return;
      if (optional.present && optional.value !== undefined) skill[key] = optional.value;
    }
    rows.push(skill);
  });
  return dedupeBy(rows, (row) => row.name);
}

/** 读音色裸数组：`voice_id`/`name` 必备；其余可缺席、出现则必须是字符串。 */
export function readVoiceRows(payload: unknown): VoiceInfo[] {
  const list = readBareArray("voices", payload);
  const rows: VoiceInfo[] = [];
  list.forEach((item, index) => {
    if (!isRecord(item)) {
      dropMalformed("voices", index, "不是对象");
      return;
    }
    const voiceId = readString(item, "voice_id");
    const name = readString(item, "name");
    if (!voiceId || !name) {
      dropMalformed("voices", index, "缺 voice_id/name 或类型不对");
      return;
    }
    const voice: VoiceInfo = { voice_id: voiceId, name };
    for (const key of [
      "language",
      "gender",
      "age",
      "accent",
      "description",
      "sample_audio",
    ] as const) {
      const optional = readOptionalString("voices", item, key, index);
      if (optional === null) return;
      if (optional.present && optional.value !== undefined) voice[key] = optional.value;
    }
    rows.push(voice);
  });
  return dedupeBy(rows, (row) => row.voice_id);
}

/** 读模型目录裸数组：`id`/`type`/`model_name` 必备；其余可缺席、出现则必须是字符串。
 * `mention_name` 缺席时回落 `model_name`（与后端 `to_mention_entry` 的 `??` 链同口径）。 */
export function readMentionModelRows(payload: unknown): SearchMentionModelRow[] {
  const list = readBareArray("mention-models", payload);
  const rows: SearchMentionModelRow[] = [];
  list.forEach((item, index) => {
    if (!isRecord(item)) {
      dropMalformed("mention-models", index, "不是对象");
      return;
    }
    const id = readString(item, "id");
    const type = readString(item, "type");
    const modelName = readString(item, "model_name");
    if (!id || !type || !modelName) {
      dropMalformed("mention-models", index, "缺 id/type/model_name 或类型不对");
      return;
    }
    const mention = readOptionalString("mention-models", item, "mention_name", index);
    if (mention === null) return;
    const row: SearchMentionModelRow = {
      id,
      type,
      model_name: modelName,
      mention_name:
        mention.present && mention.value !== undefined && mention.value !== ""
          ? mention.value
          : modelName,
    };
    for (const key of [
      "display_name",
      "description",
      "icon_url",
      "visibility",
      "series_id",
    ] as const) {
      const optional = readOptionalString("mention-models", item, key, index);
      if (optional === null) return;
      if (optional.present && optional.value !== undefined) row[key] = optional.value;
    }
    rows.push(row);
  });
  return dedupeBy(rows, (row) => row.id);
}

// ── 四条拉取 ────────────────────────────────────────────────────────────

/** 拉流程库全量（`GET /api/comfyui/workflows`）。 */
export async function fetchWorkflowList(
  options: SearchApiLegOptions,
): Promise<ComfyUiWorkflowRow[]> {
  assertBaseUrl("workflows", options.baseUrl);
  const payload = await fetchJson(
    buildWorkflowListUrl(options.baseUrl),
    "workflows",
    options,
  );
  return readWorkflowRows(payload);
}

/** 拉技能包全量（`GET /api/skills`）。 */
export async function fetchSkillList(
  options: SearchApiLegOptions,
): Promise<SkillRow[]> {
  assertBaseUrl("skills", options.baseUrl);
  const payload = await fetchJson(buildSkillListUrl(options.baseUrl), "skills", options);
  return readSkillRows(payload);
}

/** 拉音色全量（`GET /api/speech/voices`）。 */
export async function fetchVoiceList(
  options: SearchApiLegOptions,
): Promise<VoiceInfo[]> {
  assertBaseUrl("voices", options.baseUrl);
  const payload = await fetchJson(buildVoiceListUrl(options.baseUrl), "voices", options);
  return readVoiceRows(payload);
}

/** 拉模型目录全量（`GET /api/mention-models`）。 */
export async function fetchMentionModelList(
  options: SearchApiLegOptions,
): Promise<SearchMentionModelRow[]> {
  assertBaseUrl("modelCatalog", options.baseUrl);
  const payload = await fetchJson(
    buildMentionModelListUrl(options.baseUrl),
    "modelCatalog",
    options,
  );
  return readMentionModelRows(payload);
}
