/** 项目详情页的缩略图口 —— `GET /api/files/scan-media?dir=&limit=`。
 *
 * ## 为什么不借 `files/filesApi.ts` 那件（**实际踩过，别改回去**）
 *
 * ~~`FilesClient.scanMedia` 走的是**相对路径**（构造器里的 `doFetch(filesScanMediaPath(…))`
 * **不拼基址**）~~——**★ 这两句已不成立**（包 C 给 `filesApi.ts` 四条 GET 补齐了
 * 基址，`scanMedia` 调用点现传 `baseUrl`；据复核更正，规矩 #35 划掉不删）。
 * 下文当时属实，照旧留档——生产里网关与 SPA 同源，够用；**vite dev（5330）上它会命中 vite 自己**，
 * 回的是一份 `index.html`（HTTP **200 假绿**），`JSON.parse` 当场炸（那条坑 `filesApi.ts`
 * 自己记录过：`filesMentionSearchPath` 的头注第 3 段）。
 * 详情页这一条的目录是**任意一格**、又非在生产里跑不可 ⇒ 照本仓「**带基址的具名构造器**」
 * 一族的形制（`createArchiveClient`／`createLutsClient`／`createProjectAssetsClient`）自建一条：
 * **基址拼在路径前面**，端点常量仍住客户端模块（规矩 #67②：组件里不写死路径）。
 *
 * ★ 早先真机记录（截图为证）：借 `FilesClient` 那一版在 5330 上 7 次请求全落
 * `[project-detail] thumbnails failed: FilesApiError: Unexpected token '<', "<!doctype "…`；
 * 换成这条之后同一个项目（`e2e-ws-1009`，盘上两张媒体）当场出图。
 */

import type { ProjectMediaClientLike } from "./ProjectDetailPanel";
import type { ScannedMediaFile } from "../files/filesApi";
import { filesScanMediaDetailsPath } from "../files/filesApi";

/** `scan-media` 失败（带后端 `{code,message}` 原始报错）。
 *
 * Why 不再只抛 `failed with status N`：消费者 `ProjectDetailPanel` 把 `error.message`
 * 原值上屏——只给状态码等于让用户看着"读不出来"却不知道原因（早先 A 档）。 */
export class ProjectMediaApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "ProjectMediaApiError";
    this.status = status;
    this.code = code;
  }
}

/** 错误体解析：body 不是 JSON 时只有状态码——不掩盖状态。 */
async function readErrorBody(
  response: Response,
): Promise<{ code?: string; message?: string }> {
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    return {
      code: typeof body.code === "string" ? body.code : undefined,
      message: typeof body.message === "string" ? body.message : undefined,
    };
  } catch {
    return {};
  }
}

export interface ProjectMediaClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  readonly baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  readonly fetchImpl?: typeof fetch;
}

/** 回体不是对象／`files` 不是数组 ⇒ 抛（**不静默回空**：那会把"读不出来"伪装成"没有图"）。 */
function readScannedFiles(body: unknown): ScannedMediaFile[] {
  if (body === null || typeof body !== "object" || Array.isArray(body)) {
    throw new Error("scan-media response is not a JSON object");
  }
  const files = (body as { files?: unknown }).files;
  if (!Array.isArray(files)) {
    throw new Error("scan-media response has no files array");
  }
  // 行级清洗：`name` 与 `absolutePath` **都得是字符串**才收（外来的行可能是任何值）。
  // `mtimeMs` 是 P-408 的 opt-in 附加格：只有有限数字才收，缺席/坏值不编一个假时间。
  return files.flatMap((entry) => {
    if (entry === null || typeof entry !== "object") return [];
    const { name, absolutePath, mtimeMs } = entry as {
      name?: unknown;
      absolutePath?: unknown;
      mtimeMs?: unknown;
    };
    if (typeof name !== "string" || typeof absolutePath !== "string") return [];
    return [
      {
        name,
        absolutePath,
        ...(typeof mtimeMs === "number" && Number.isFinite(mtimeMs) ? { mtimeMs } : {}),
      },
    ];
  });
}

/** 带基址的 `scan-media` 口（只这一条 —— 详情页的缩略图要它）。 */
export function createProjectMediaClient(
  options: ProjectMediaClientOptions,
): ProjectMediaClientLike {
  // Why 构造期校验：baseUrl 缺失时拼出来的就是相对路径，报错会指向"JSON 解析失败"（见件头注）。
  if (!options.baseUrl) throw new Error("ProjectMediaClient: baseUrl is required");
  const fetchImpl = options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  return {
    async scanMedia(directory, limit, signal) {
      // `includeMtime=1` 是 P-408 的 opt-in（后端默认回体只回 `name`/`absolutePath`）：
      // 本客户端是**本仓自有**的缩略图口，消费方（项目详情/成片台/首页）都统一多收一个
      // `mtimeMs`；不认这一格的消费方忽略即可。
      // ★ 构造器必须留在 fetch URL 的模板里：契约抽取器按函数返回值认「这一处打的是
      //   /api/files/scan-media」。opt-in 已放进构造器的查询串（见 filesApi），这里
      //   不再拼后缀——拼后缀会被抽取器读成路径（实际验证红）。
      const response = await fetchImpl(
        `${options.baseUrl}${filesScanMediaDetailsPath(directory, limit)}`,
        {
          method: "GET",
          signal,
        },
      );
      if (!response.ok) {
        const { code, message } = await readErrorBody(response);
        throw new ProjectMediaApiError(
          response.status,
          code,
          message ?? `scan-media failed with status ${response.status}`,
        );
      }
      return { files: readScannedFiles(await response.json()) };
    },
  };
}
