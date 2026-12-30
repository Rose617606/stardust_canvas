/** 项目资产挂接客户端（P 族四条口）——路径/方法/体/状态码逐条钉死。
 *
 * 期望值出处＝`src/server/routers/project_assets.py` 逐条实读：
 * - `GET /api/files/project-asset-mention-search?q=&limit=` → 200 `{items, truncated}`
 *   （`project_asset_mention_search`；**没有** workspace 查询参数，工作区＝服务自己的）；
 * - `POST /api/files/anchor-project-asset` → **201** `{ok, anchored[], errors?}`
 *   （`anchor_project_asset_route`；`errors` 只在有错时出现）；
 * - `POST /api/files/project-asset-propagate` → **201** `{ok, relinked, rekeyed, removed, noop, failed}`
 *   （`project_asset_propagate_route`）；
 * - `POST /api/files/track` → **201** `{ok, id, path, type, metadata}`
 *   （`track_route`；404 `{code:"FILE_NOT_FOUND"}`、400 `{code:"PATH_TRAVERSAL"}`、
 *   500 `{code:"PROJECT_ASSET_ANCHOR_UNAVAILABLE"}`／`INTERNAL_ERROR`）。
 */

import {
  PROJECT_ASSETS_MAX_BATCH_PATHS,
  PROPAGATE_EVENT_TYPES,
  anchorProjectAssetPath,
  projectAssetMentionSearchPath,
  projectAssetPropagatePath,
  trackFilePath,
  type AnchorProjectAssetItem,
  type AnchorProjectAssetResult,
  type ProjectAssetMentionResult,
  type ProjectAssetMutationEvent,
  type ProjectAssetPropagateResult,
  type TrackFileResult,
} from "./projectAssetsConstants";

export type {
  AnchorProjectAssetItem,
  AnchorProjectAssetResult,
  AnchoredProjectAsset,
  ProjectAssetMentionItem,
  ProjectAssetMentionResult,
  ProjectAssetMutationEvent,
  ProjectAssetPropagateResult,
  TrackFileResult,
} from "./projectAssetsConstants";

export class ProjectAssetsApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "ProjectAssetsApiError";
    this.status = status;
    this.code = code;
  }
}

export interface ProjectAssetsClientOptions {
  baseUrl: string;
  fetchImpl?: typeof fetch;
}

export interface ProjectAssetsClient {
  /** `GET …/project-asset-mention-search` —— @ 提及候选。 */
  searchProjectAssetMentions(
    query: string,
    limit?: number,
  ): Promise<ProjectAssetMentionResult>;
  /** `POST …/anchor-project-asset` —— 把盘上文件锚进项目资产目录。 */
  anchorProjectAssets(items: readonly AnchorProjectAssetItem[]): Promise<AnchorProjectAssetResult>;
  /** `POST …/project-asset-propagate` —— **界面零消费者**（见文件头），客户端补齐。 */
  propagateProjectAssetEvents(
    events: readonly ProjectAssetMutationEvent[],
  ): Promise<ProjectAssetPropagateResult>;
  /** `POST …/track` —— **界面零消费者**（由 headless worker 调，见文件头）。 */
  trackFile(path: string, description?: string): Promise<TrackFileResult>;
}

function readFailure(status: number, payload: unknown): ProjectAssetsApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : `project asset request failed with HTTP ${status}`;
  return new ProjectAssetsApiError(status, code, message);
}

function expectRecord(payload: unknown, what: string): Record<string, unknown> {
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new ProjectAssetsApiError(
      200,
      "INVALID_PROJECT_ASSET_RESPONSE",
      `Invalid ${what} response`,
    );
  }
  return payload as Record<string, unknown>;
}

/** 锚定那种「一批里逐条成败」的回体 —— `errors` 缺席时补 `[]`（后端只在有错时出这个键）。 */
function readAnchored(payload: unknown): AnchorProjectAssetResult {
  const row = expectRecord(payload, "anchor project asset");
  const anchored = Array.isArray(row.anchored) ? row.anchored : [];
  const result: AnchorProjectAssetResult = {
    ok: row.ok === true,
    anchored: anchored.filter(
      (item): item is { path: string; filename: string } =>
        typeof item === "object" &&
        item !== null &&
        typeof (item as Record<string, unknown>).path === "string" &&
        typeof (item as Record<string, unknown>).filename === "string",
    ),
  };
  if (Array.isArray(row.errors)) {
    result.errors = row.errors as { path: string; error: string }[];
  }
  return result;
}

export function createProjectAssetsClient(
  options: ProjectAssetsClientOptions,
): ProjectAssetsClient {
  if (!options.baseUrl) {
    throw new Error("ProjectAssetsClient: baseUrl is required");
  }
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  const call = async <T>(run: () => Promise<Response>, map: (payload: unknown) => T): Promise<T> => {
    let response: Response;
    try {
      response = await run();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new ProjectAssetsApiError(0, undefined, `project asset request failed: ${message}`);
    }
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return map(payload);
  };

  return {
    searchProjectAssetMentions(query, limit) {
      return call(
        () =>
          doFetch(projectAssetMentionSearchPath(query, options.baseUrl, limit), {
            method: "GET",
          }),
        (payload) => {
          const row = expectRecord(payload, "project asset mention search");
          return {
            items: Array.isArray(row.items) ? row.items : [],
            truncated: row.truncated === true,
          } as ProjectAssetMentionResult;
        },
      );
    },

    async anchorProjectAssets(items) {
      // 批上限＝`MAX_BATCH_PATHS`（后端 DTO 的 `MaxSize`，`src/server/routers/project_assets.py` 的 `_anchor_dto_first_message` L173-176）——本地先拦，
      // 免得发一批出去只换回一句 400（同族同例：`references` 的 100 条闸）。
      if (items.length > PROJECT_ASSETS_MAX_BATCH_PATHS) {
        throw new ProjectAssetsApiError(
          400,
          "INVALID_REQUEST",
          `items must contain no more than ${PROJECT_ASSETS_MAX_BATCH_PATHS} elements`,
        );
      }
      // `items ?? paths.map(p => ({path: p}))`（`anchor_project_asset_route`，`src/server/routers/project_assets.py` L297-300）——本客户端发的是 **items 支**，
      // 因为锚定要能带 `assetId`／`projectFolderName`（账本身份）；只给路径时后端两支等价。
      const body = { items: items.map((item) => ({ ...item })) };
      return call(
        () =>
          doFetch(anchorProjectAssetPath(options.baseUrl), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }),
        readAnchored,
      );
    },

    async propagateProjectAssetEvents(events) {
      for (const event of events) {
        if (!PROPAGATE_EVENT_TYPES.includes(event.type)) {
          throw new ProjectAssetsApiError(
            400,
            "INVALID_REQUEST",
            "type must be one of the following values: content-replaced, deleted, rekeyed",
          );
        }
      }
      return call(
        () =>
          doFetch(projectAssetPropagatePath(options.baseUrl), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ events: events.map((event) => ({ ...event })) }),
          }),
        (payload) => {
          const row = expectRecord(payload, "project asset propagate");
          const count = (key: string): number => (typeof row[key] === "number" ? row[key] : 0);
          return {
            ok: row.ok === true,
            relinked: count("relinked"),
            rekeyed: count("rekeyed"),
            removed: count("removed"),
            noop: count("noop"),
            failed: count("failed"),
          } as ProjectAssetPropagateResult;
        },
      );
    },

    async trackFile(path, description) {
      if (path === "") {
        throw new ProjectAssetsApiError(
          400,
          "INVALID_REQUEST",
          "path should not be empty",
        );
      }
      const body: Record<string, unknown> = { path };
      if (description !== undefined) body.description = description;
      return call(
        () =>
          doFetch(trackFilePath(options.baseUrl), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }),
        (payload) => {
          const row = expectRecord(payload, "track file");
          return {
            ok: row.ok === true,
            id: typeof row.id === "string" ? row.id : "",
            path: typeof row.path === "string" ? row.path : "",
            type: typeof row.type === "string" ? row.type : "file",
            metadata:
              typeof row.metadata === "object" && row.metadata !== null
                ? (row.metadata as Record<string, unknown>)
                : {},
          } as TrackFileResult;
        },
      );
    },
  };
}
