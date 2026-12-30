/** J 族「文件预览与播放」七条口的消费端（**不带 React**）。
 *
 * 这七条口在客户端层统一收口——本模块把它们落成
 * **四种解析口 + 三种浏览器取用型 URL 构造器**：
 *
 * | 方法 | 形状 | 路径 | 出网体 | 后端 |
 * |---|---|---|---|---|
 * | `textPreview` | fetch（JSON） | `GET /api/asset/text-preview?path=&chars=` | `{ok:true,text,truncated,totalChars}`／`{ok:false,reason}` | `routers/asset_preview.py` 的 `text_preview_route` |
 * | `documentRead` | fetch（JSON） | `GET /api/internal/document/read?path=&offset=&limit=` | `{ok:true,lines,offset,totalLines,more}`／`{ok:false,reason[,message]}` | `routers/asset_preview.py` 的 `document_read_route` |
 * | `assetMetadata` | fetch（JSON） | `GET /api/asset/{asset_id}/metadata` | `{ok:true,metadata}`／`{ok:false,reason}` | `routers/asset_preview.py` 的 `asset_metadata_route` |
 * | `audioPeaks` | fetch（JSON） | `GET /api/asset/peaks?path=&buckets=` | `{peaks,duration}` | `routers/audio_peaks.py` 的 `serve_audio_peaks` |
 * | `thumbnailUrl` | 浏览器取用 | `GET /api/thumbnail/{path}` | JPEG 字节 | `routers/thumbnail.py` 的 `serve_thumbnail`（GET/HEAD 装饰器） |
 * | `localVideoThumbnailUrl` | 浏览器取用 | `GET /api/local-video-thumbnail?path=&dir=` | JPEG 字节 | `routers/files_read.py` 的 `serve_local_video_thumbnail`（**本仓新增**） |
 * | `videoStreamUrl` | 浏览器取用 | `GET /api/asset/video-stream?path=&maxHeight=` | MP4 字节（含 206） | `routers/video_stream.py` 的 `serve_video_stream`（GET/HEAD 路由） |
 * | `videoPlaybackUrl` | 浏览器取用 | `GET /api/asset/video-playback?source=&maxHeight=` | MP4 字节（含 206） | `routers/video_playback.py` 的 `serve_video_playback`（GET/HEAD 路由） |
 *
 * ## ★ 三条资产预览口**从不回 4xx/5xx**（`asset_preview.py` 模块头第 3 节）
 *
 * 它们失败一律 **200 + `{ok:false, reason}`**（`reason`：`unsupported` / `not-found` /
 * `too-large` / `parse-error` / `invalid-offset` / `asset-not-found` / `asset-unavailable`，
 * 外加"库读不出来"那一类**直接把异常消息当 reason**）。
 * 所以这三条**不许**把 `ok:false` 当异常抛——调用方要按 `reason` 说话
 * （`unsupported` 与 `not-found` 在屏幕上必须是两句不同的话，混成一句等于把
 * 排障入口关掉）。抛的只有"连响应都没拿到/非 2xx"这一类传输层失败。
 *
 * ## ★ `videoPlaybackUrl` 的 `source` 是**路由串**，不是带网关前缀的完整 URL
 *
 * 源 URL 整条塞进 `source` 的前提是网关**同源**（`/files/…` 就是那条路线上的
 * pathname）。本仓网关挂在 `/canvas-api` 代理前缀下
 * （`canvas/constants.ts` 的 `resolveGatewayBaseUrl`），`mediaFileUrl()` 拼出来的
 * pathname 是 `/canvas-api/files/…` —— 服务端 `resolve_playback_source`
 * （`canvas/video_playback_service.py`）只认 pathname 前缀 `/files/` 与 `/files/id/`，
 * **拿 `/canvas-api/…` 去会落 400 `NOT_LOCAL_FILE_ROUTE`**。
 * 所以这里传 `${FILES_ROUTE_PREFIX}${encodePath(path)}`（同上那条 `serveFile` 的形状）。
 * 服务端解出来的相对路径与直接打 `/files/` 那条**完全同源**。
 *
 * ## ★ 双重编码是**有意为之**，不是手滑
 *
 * `source` 先被 `encodePath` 编码一次（`/files/a b.mp4` → `/files/a%20b.mp4`），
 * 再被 `URLSearchParams` 编码第二次（`%` → `%25`）。服务端解两次（上游服务解查询串
 * → `decodeURIComponent` 解路径段）正好解回原路径。若用 `encodeURIComponent` 代 `URLSearchParams`
 * 会在 `!'()*~` 这几个字符上分叉（`encodeURIComponent` 放过 `!'()*`、
 * `URLSearchParams` 把它们编掉），所以用 `URLSearchParams`。
 */

import {
  appendQueryParam,
  appendWorkspaceCacheTag,
  FILES_ROUTE_PREFIX,
  encodePath,
  isMissingWorkspaceTag,
} from "../api/mediaUrl";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import {
  ASSET_TEXT_PREVIEW_API_PATH,
  AUDIO_PEAKS_API_PATH,
  DEFAULT_AUDIO_PEAKS_BUCKETS,
  DEFAULT_DOCUMENT_READ_LIMIT,
  DEFAULT_DOCUMENT_READ_OFFSET,
  DEFAULT_TEXT_PREVIEW_CHARS,
  DEFAULT_VIDEO_PLAYBACK_MAX_HEIGHT,
  DEFAULT_VIDEO_STREAM_MAX_HEIGHT,
  DOCUMENT_READ_API_PATH,
  LOCAL_VIDEO_THUMBNAIL_API_PATH,
  THUMBNAIL_ROUTE_PREFIX,
  VIDEO_PLAYBACK_API_PATH,
  VIDEO_STREAM_API_PATH,
} from "./previewConstants";

/** 网关基址（与 `api/mediaUrl.ts` / `files/filesApi.ts` 同源：`resolveGatewayBaseUrl`）。 */
const GATEWAY_BASE_URL: string = resolveGatewayBaseUrl();

/** 缩略图宽度查询键（四条 `?w=` 口与 `/api/thumbnail` 共用）。 */
export const THUMBNAIL_WIDTH_PARAM = "w";

/** 无 workspace 标记那一支的宽度后缀；`width` 缺省时是空串。
 *
 * ⚠️ 它故意**拼在模板串外面**（`... + widthQuerySuffix(width)`）：契约抽取器
 * （`tests/contract/test_frontend_backend_routes.py` 的形状 F）只读函数体里
 * **第一条 return 的模板串**；把宽度塞进模板插值会让它把三元表达式当成路径段。
 * 别“顺手整理”成 `const url = ...; return url`——那条绳子会当场抽不到路由。
 */
function widthQuerySuffix(width?: number): string {
  return width === undefined ? "" : `?${THUMBNAIL_WIDTH_PARAM}=${width}`;
}

// ── 出网体形状（键名照后端，禁改名）────────────────────────────────

/** 三条资产预览口共用的失败面。`reason` 的取值域见 `asset_preview.py` 的 `REASON_*`。 */
export interface AssetPreviewFailure {
  ok: false;
  reason: string;
  /** 只有 `invalid-offset` 那一格带（`src/canvas/asset_preview.py` 的 `paginate_document`）。 */
  message?: string;
}

export interface TextPreviewSuccess {
  ok: true;
  text: string;
  truncated: boolean;
  totalChars: number;
}

export type TextPreviewResult = TextPreviewSuccess | AssetPreviewFailure;

export interface DocumentReadSuccess {
  ok: true;
  lines: string[];
  offset: number;
  totalLines: number;
  more: boolean;
}

export type DocumentReadResult = DocumentReadSuccess | AssetPreviewFailure;

export interface AssetMetadataSuccess {
  ok: true;
  metadata: Record<string, unknown>;
}

export type AssetMetadataResult = AssetMetadataSuccess | AssetPreviewFailure;

/** 波形载荷：`{peaks: [每声道一条（本条路由恒发一条）], duration}`（的 `peaks: [peaks]`）。 */
export interface AudioPeaksPayload {
  peaks: number[][];
  duration: number;
}

// ── 失败面（只有传输层失败走它）────────────────────────────────────────

export class PreviewApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "PreviewApiError";
    this.status = status;
    this.code = code;
  }
}

async function readErrorBody(response: Response): Promise<{ code?: string; message?: string }> {
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    return {
      code: typeof body.code === "string" ? body.code : undefined,
      message: typeof body.message === "string" ? body.message : undefined,
    };
  } catch {
    // 空体/非 JSON（缩略图那条路的 416 是 JSON、裸 500 可能不是）——回空对象让调用方按状态码说话。
    return {};
  }
}

// ── 路径构造器 ────────────────────────────────────────────────────────
//
// ⚠️ 下面**三个 fetch 用**的构造器与**三个浏览器取用型**的构造器形状不同：
// 前三个不带基址（调用点统一 `doFetch`）、后三个自带 `baseUrl` 形参
// （契约抽取器按 `[Bb]aseUrl$` 认"源"，见 `test_frontend_backend_routes.py` 的 `_ORIGIN_SYMBOL`）。

/** `GET /api/asset/text-preview?path=&chars=`。 */
export function assetTextPreviewPath(
  relativePath: string,
  chars: number = DEFAULT_TEXT_PREVIEW_CHARS,
  baseUrl: string = GATEWAY_BASE_URL,
): string {
  return `${baseUrl}${ASSET_TEXT_PREVIEW_API_PATH}?path=${encodeURIComponent(relativePath)}&chars=${chars}`;
}

/** `GET /api/internal/document/read?path=&offset=&limit=`。 */
export function documentReadPath(
  relativePath: string,
  offset: number = DEFAULT_DOCUMENT_READ_OFFSET,
  limit: number = DEFAULT_DOCUMENT_READ_LIMIT,
  baseUrl: string = GATEWAY_BASE_URL,
): string {
  return `${baseUrl}${DOCUMENT_READ_API_PATH}?path=${encodeURIComponent(relativePath)}&offset=${offset}&limit=${limit}`;
}

/** `GET /api/asset/{id}/metadata`——id 走路径段。 */
export function assetMetadataPath(assetId: string, baseUrl: string = GATEWAY_BASE_URL): string {
  return `${baseUrl}/api/asset/${encodeURIComponent(assetId)}/metadata`;
}

/** `GET /api/asset/peaks?path=&buckets=`。 */
export function audioPeaksPath(
  relativePath: string,
  buckets: number = DEFAULT_AUDIO_PEAKS_BUCKETS,
  baseUrl: string = GATEWAY_BASE_URL,
): string {
  return `${baseUrl}${AUDIO_PEAKS_API_PATH}?path=${encodeURIComponent(relativePath)}&buckets=${buckets}`;
}

// ── 浏览器取用型 URL（形状 F：`<img src>` / `<video src>` 直接吃）────────

/** 工作区相对路径 → 缩略图 URL。
 *
 * `width`（第 4 参）非缺省时追加 `?w=`；服务端 `/api/thumbnail` 本来就认这个参数
 * （视频/音频抽帧的宽度）。⚠️ 图片不要用本口（图片走 `/files/?w=`）。 */
export function thumbnailUrl(
  relativePath: string,
  baseUrl: string = GATEWAY_BASE_URL,
  workspaceTag: string | null | undefined = null,
  width?: number,
): string {
  // P-131b + 宽度链：无标记时走第一条 return 的模板形状（前三个实参的调用完全不变）；
  // `width` 只在真给值时追加，默认调用与不带宽度的 URL 完全一致。
  if (isMissingWorkspaceTag(workspaceTag)) {
    // Why 不加括号把模板包起来：契约抽取器的 `return\s+` 模板正则要求 return
    // **后面紧跟**反引号；`return (` 会让它抽不到 `/api/thumbnail/{}`（核对时抛
    // `ContractExtractionError`）。宽度后缀拼在模板外面即可。
    return `${baseUrl}${THUMBNAIL_ROUTE_PREFIX}${encodePath(relativePath)}` +
      widthQuerySuffix(width);
  }
  return appendQueryParam(
    appendWorkspaceCacheTag(
      `${baseUrl}${THUMBNAIL_ROUTE_PREFIX}${encodePath(relativePath)}`,
      workspaceTag,
    ),
    THUMBNAIL_WIDTH_PARAM,
    width,
  );
}

/** 本地绝对文件路径 → 视频抽帧 URL（**本仓新增**）。
 *
 * `dir` 是服务端的允许根：`path` 必须在 `dir` 内（realpath/commonpath），
 * 越界 400 `PATH_OUT_OF_ROOT`。图片不要用它——图片走 `/api/local-file?w=`。
 */
export function localVideoThumbnailUrl(
  absolutePath: string,
  dir: string,
  baseUrl: string = GATEWAY_BASE_URL,
): string {
  return `${baseUrl}${LOCAL_VIDEO_THUMBNAIL_API_PATH}?path=${encodeURIComponent(absolutePath)}&dir=${encodeURIComponent(dir)}`;
}

/** 工作区相对路径 → 悬停预览流 URL。
 *
 * 悬停预览流：只给悬停用、按高度封顶；兼容的 H.264 MP4 源直通，
 * 其他容器/编码为 Chromium 重封装或转码。 */
export function videoStreamUrl(
  relativePath: string,
  maxHeight: number = DEFAULT_VIDEO_STREAM_MAX_HEIGHT,
  baseUrl: string = GATEWAY_BASE_URL,
  workspaceTag: string | null | undefined = null,
): string {
  // P-131b：同 thumbnailUrl——第一条 return 是契约形状 F 取用的模板；
  // 服务端只读 `path` / `maxHeight`，额外的 `workspace` 查询键被忽略。
  if (isMissingWorkspaceTag(workspaceTag)) {
    return `${baseUrl}${VIDEO_STREAM_API_PATH}?path=${encodeURIComponent(relativePath)}&maxHeight=${maxHeight}`;
  }
  return appendWorkspaceCacheTag(
    `${baseUrl}${VIDEO_STREAM_API_PATH}?path=${encodeURIComponent(relativePath)}&maxHeight=${maxHeight}`,
    workspaceTag,
  );
}

/** 工作区相对路径 → 画布播放 URL。
 *
 * `source` 的取法与"双重编码"的理由见本模块头两段。源 URL 上的
 * `VIDEO_PLAYBACK_IDENTITY_QUERY_KEYS`（三枚工作区身份查询键）**搬**进
 * 这条 URL——本仓工作区身份走**请求头**（`canvas/constants.ts` 的
 * `WORKSPACE_INSTANCE_HEADER` 一族），查询键那一套不存在，**记录不复写**（已记录在案）。 */
export function videoPlaybackUrl(
  relativePath: string,
  maxHeight: number = DEFAULT_VIDEO_PLAYBACK_MAX_HEIGHT,
  baseUrl: string = GATEWAY_BASE_URL,
  workspaceTag: string | null | undefined = null,
): string {
  const source = `${FILES_ROUTE_PREFIX}${encodePath(relativePath)}`;
  const params = new URLSearchParams({ source, maxHeight: String(maxHeight) });
  // P-131b：无标记时走第一条 return 模板（交给契约形状 F）；服务端只读
  // `source` / `maxHeight`，额外的 `workspace` 查询键被忽略。把工作区
  // 身份查询键的那条链（`VIDEO_PLAYBACK_IDENTITY_QUERY_KEYS` 的）本仓仍不复写——身份走缓存键 + 请求头。
  if (isMissingWorkspaceTag(workspaceTag)) {
    return `${baseUrl}${VIDEO_PLAYBACK_API_PATH}?${params.toString()}`;
  }
  return appendWorkspaceCacheTag(
    `${baseUrl}${VIDEO_PLAYBACK_API_PATH}?${params.toString()}`,
    workspaceTag,
  );
}

// ── 客户端 ────────────────────────────────────────────────────────────

export interface PreviewClientOptions {
  /** 网关基址（缺省＝`resolveGatewayBaseUrl()`）。 */
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

export interface PreviewClient {
  textPreview(
    relativePath: string,
    chars?: number,
    signal?: AbortSignal,
  ): Promise<TextPreviewResult>;
  documentRead(
    relativePath: string,
    offset?: number,
    limit?: number,
    signal?: AbortSignal,
  ): Promise<DocumentReadResult>;
  assetMetadata(assetId: string, signal?: AbortSignal): Promise<AssetMetadataResult>;
  audioPeaks(
    relativePath: string,
    buckets?: number,
    signal?: AbortSignal,
  ): Promise<AudioPeaksPayload>;
}

export function createPreviewClient(options: PreviewClientOptions = {}): PreviewClient {
  const baseUrl = options.baseUrl ?? GATEWAY_BASE_URL;
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function handle<T>(response: Response): Promise<T> {
    if (!response.ok) {
      const { code, message } = await readErrorBody(response);
      throw new PreviewApiError(
        response.status,
        code,
        message ?? `预览请求失败（HTTP ${response.status}）`,
      );
    }
    return (await response.json()) as T;
  }

  return {
    // 形状 C 的**外壳**：真正那一发写在调用点（`doFetch(构造器(...), { method: "GET" })`），
    // 与 `files/filesApi.ts` 的 `getViaBuilder` 同形——契约抽取器认的就是这个形状。
    async textPreview(relativePath, chars, signal) {
      return handle<TextPreviewResult>(
        await doFetch(assetTextPreviewPath(relativePath, chars, baseUrl), {
          method: "GET",
          signal,
        }),
      );
    },
    async documentRead(relativePath, offset, limit, signal) {
      return handle<DocumentReadResult>(
        await doFetch(documentReadPath(relativePath, offset, limit, baseUrl), {
          method: "GET",
          signal,
        }),
      );
    },
    async assetMetadata(assetId, signal) {
      return handle<AssetMetadataResult>(
        await doFetch(assetMetadataPath(assetId, baseUrl), { method: "GET", signal }),
      );
    },
    async audioPeaks(relativePath, buckets, signal) {
      return handle<AudioPeaksPayload>(
        await doFetch(audioPeaksPath(relativePath, buckets, baseUrl), {
          method: "GET",
          signal,
        }),
      );
    },
  };
}
