/** 项目库客户端（A14 · 三条口）—— 形制照 `assetSurface/assetSurfaceApi.ts`
 * （类 ＋ 位置式 `this.requestJson(路径, { method })`；契约对账的**形状 E**）。
 *
 * ## 三条口的后端坐标（逐条实读，见 `projectConstants.ts` 那张表）
 *
 * 三条**全部是本仓自造口** ⇒ 后端码表是本边界的
 * 契约：`PROJECT_NAME_INVALID` / `PROJECT_NOT_FOUND` / `PROJECT_EXISTS` /
 * `PROJECT_SWITCH_BUSY` / `PROJECT_SWITCH_FAILED`（`src/server/projects.py`），
 * 另有两条通用码 `INVALID_JSON` / `INVALID_BODY`（与 `files_read.py` 同形）。
 *
 * ## 两条全局口径（与 `AssetSurfaceClient` 同一判据）
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `ProjectsApiError(status, code?, message?)`。
 *
 * ## 回体清洗（外部输入防御；工程规范 #5/#6）
 *
 * 信封/数组/行三级都在**运行时**判形状，判不出就抛（不 cast、不静默回空）：
 * "读不出来"与"一条都没有"必须分得开（`assetIndex.ts:226-231` 同一句 Why）。
 */

import {
  PROJECTS_API_PATH,
  PROJECTS_SWITCH_API_PATH,
  PROJECT_CREATE_NAME_KEY,
  PROJECT_SWITCH_DIR_KEY,
  type ProjectRow,
  type ProjectSwitchResult,
  type ProjectsListResult,
} from "./projectConstants";

export type { ProjectRow, ProjectSwitchResult, ProjectsListResult } from "./projectConstants";

export class ProjectsApiError extends Error {
  readonly status: number;
  /** 后端 `{code, message}` 里的那一格；读不到就是 `undefined`（不编一个默认值）。 */
  readonly code: string | undefined;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "ProjectsApiError";
    this.status = status;
    this.code = code;
  }
}

export interface ProjectsClientLike {
  /** `GET /api/projects`——列项目根下每一格画布。 */
  listProjects(): Promise<ProjectsListResult>;
  /** `POST /api/projects`——201；建一格新画布目录。 */
  createProject(name: string): Promise<ProjectRow>;
  /** `POST /api/projects/switch`——同进程换画布。 */
  switchProject(dir: string): Promise<ProjectSwitchResult>;
}

export interface ProjectsClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

/** 对象闸（数组/原始类型/null 都不算）。 */
function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

/** 行级清洗：**名字/路径都得是字符串**才收（认不出的行丢掉——外来的行可能是任何值）。 */
function readProjectRows(value: unknown): ProjectRow[] {
  if (!Array.isArray(value)) {
    throw new ProjectsApiError(200, "projects response has no projects array");
  }
  return value.flatMap((entry) => {
    const record = asRecord(entry);
    if (!record) return [];
    const name = record.name;
    const dir = record.dir;
    if (typeof name !== "string" || typeof dir !== "string") return [];
    return [
      {
        name,
        dir,
        canvasPath: typeof record.canvasPath === "string" ? record.canvasPath : "",
        isCurrent: record.isCurrent === true,
        // P-270：后端 `_entry_for` 一直给这一格（契约测试钉着键集），前端早先丢了 ⇒
        // 界面分不清「根画布」与「一个叫根目录名的项目」。只认真 `true`（坏值当 false）。
        isRoot: record.isRoot === true,
        updatedAt: typeof record.updatedAt === "number" ? record.updatedAt : 0,
        // 存量项目回体里没有这一格（P7-6 批·后端段起才落盘）⇒ 兜底 0；数值降序里
        // 0 自然垫底，与后端 `_stored_created_at` 的读回兜底同口径。
        createdAt: typeof record.createdAt === "number" ? record.createdAt : 0,
      },
    ];
  });
}

export class ProjectsClient implements ProjectsClientLike {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: ProjectsClientOptions) {
    // Why 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，fetch 的报错会把排障引向网络。
    if (!options.baseUrl) throw new Error("ProjectsClient: baseUrl is required");
    this.baseUrl = options.baseUrl;
    this.fetchImpl = options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  }

  async listProjects(): Promise<ProjectsListResult> {
    const body = asRecord(await this.requestJson<unknown>(PROJECTS_API_PATH, { method: "GET" }));
    if (!body) {
      throw new ProjectsApiError(200, "projects response is not a JSON object");
    }
    return {
      root: typeof body.root === "string" ? body.root : "",
      current: typeof body.current === "string" ? body.current : "",
      projects: readProjectRows(body.projects),
    };
  }

  async createProject(name: string): Promise<ProjectRow> {
    const body = asRecord(
      await this.requestJson<unknown>(PROJECTS_API_PATH, {
        method: "POST",
        payload: { [PROJECT_CREATE_NAME_KEY]: name },
      }),
    );
    const project = asRecord(body?.project);
    if (!project || typeof project.name !== "string" || typeof project.dir !== "string") {
      throw new ProjectsApiError(201, "create project response has no project row");
    }
    return {
      name: project.name,
      dir: project.dir,
      canvasPath: typeof project.canvasPath === "string" ? project.canvasPath : "",
      isCurrent: project.isCurrent === true,
      // 建出来的是根底下的子目录 ⇒ 不可能是根画布；仍读回体，不为这一个字段特判。
      isRoot: project.isRoot === true,
      updatedAt: typeof project.updatedAt === "number" ? project.updatedAt : 0,
      createdAt: typeof project.createdAt === "number" ? project.createdAt : 0,
    };
  }

  async switchProject(dir: string): Promise<ProjectSwitchResult> {
    const body = asRecord(
      await this.requestJson<unknown>(PROJECTS_SWITCH_API_PATH, {
        method: "POST",
        payload: { [PROJECT_SWITCH_DIR_KEY]: dir },
      }),
    );
    if (!body || typeof body.dir !== "string") {
      throw new ProjectsApiError(200, "switch response has no dir");
    }
    return {
      ok: body.ok === true,
      changed: body.changed === true,
      dir: body.dir,
      name: typeof body.name === "string" ? body.name : "",
      previousDir: typeof body.previousDir === "string" ? body.previousDir : undefined,
    };
  }

  /** 两键错误信封的读取（形状闸＋非空串闸；与 `assetIndex.readErrorBody` 同一判据）。 */
  private async readErrorBody(response: Response): Promise<{ code?: string; message?: string }> {
    try {
      const record = asRecord(await response.json());
      if (!record) return {};
      const code =
        typeof record.code === "string" && record.code.length > 0 ? record.code : undefined;
      const message =
        typeof record.message === "string" && record.message.length > 0 ? record.message : undefined;
      return { code, message };
    } catch {
      return {};
    }
  }

  /**
   * 位式请求点（形状 E 的助手）：`path` 是路径常量，`payload` 非空即带 JSON 体。
   *
   * ⚠️ 缺省方法写在签名里（`= { method: "GET" }`）——契约抽取器**从这里读**缺省值
   * （`test_frontend_backend_routes.py` 那条 Why），不是从它记忆里的"缺省就是 GET"。
   */
  private async requestJson<T>(
    path: string,
    init: { method: string; payload?: unknown } = { method: "GET" },
  ): Promise<T> {
    const requestInit: RequestInit = { method: init.method };
    if (init.payload !== undefined) {
      requestInit.headers = { "Content-Type": "application/json" };
      requestInit.body = JSON.stringify(init.payload);
    }
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}`, requestInit);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new ProjectsApiError(0, `projects request failed: ${message}`);
    }
    if (!response.ok) {
      const { code, message } = await this.readErrorBody(response);
      throw new ProjectsApiError(
        response.status,
        message ?? `projects request failed with status ${response.status}`,
        code,
      );
    }
    try {
      return (await response.json()) as T;
    } catch {
      throw new ProjectsApiError(
        response.status,
        `projects response is not valid JSON (status ${response.status})`,
      );
    }
  }
}

/** 工厂（与 `createAssetSurfaceClient`／`createArchiveClient` 同形）。 */
export function createProjectsClient(options: ProjectsClientOptions): ProjectsClientLike {
  return new ProjectsClient(options);
}
