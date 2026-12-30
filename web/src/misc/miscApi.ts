/** 杂项三件（界面语言 / HEIC 预览 / 网页媒体下载）的网关客户端。
 *
 * 这一层只做三件事：把请求发对、按后端形状取回体、把失败统一成一种异常。
 *
 * ## 三个口
 *
 * - `POST /api/i18n/lang`：体 `{lang}`，2xx 回 `{ok, lang}`；只认字符串 `lang`，其余落空串。
 * - `POST /api/media/heic-preview`：请求体是原始字节（`application/octet-stream`），
 *   成功回 JPEG 字节，这里转成对象 URL 供上屏。
 * - `POST /api/web-media/yt-dlp`：体是请求对象本身，2xx 回 `{ok, type, metadata|error}`。
 *   服务端把"下载失败"也放在 2xx 里回（`ok:false`）——判断成败要看回体，只有非 2xx
 *   （体积超限、请求体解不开等）才走异常。
 *
 * ## 失败模型
 *
 * - fetch 本尊抛错（断网、DNS、连接被拒）⇒ `status: 0` 的 `MiscApiError`；
 * - 非 2xx ⇒ 读两键信封 `{code, message}`，缺 `message` 时退到状态码兜底；
 * - 2xx 但回体不是对象 ⇒ 视为协议破坏，同样抛，不静默给空壳。
 *
 * HEIC 预览是唯一不抛的口：调用方拿到的是"有没有预览"，不是异常。本地先按扩展名挡掉
 * 非 HEIC 文件（一个字节都不发），失败时把服务端给的说明放进 `{ok:false, message}`，
 * 好让界面能把原因显示出来，而不是只剩"没反应"。
 */

import {
  ONLY_HEIC_MESSAGE,
  heicPreviewPath,
  i18nLangPath,
  isHeicFilename,
  webMediaPath,
  type PlaylistMode,
  type WebMediaOperation,
} from "./miscConstants";

/** 客户端标识：构造期报错带上它，排障时知道是谁。 */
const CLIENT_LABEL = "MiscClient";
/** 异常名（`instanceof` 之外在栈里也可读）。 */
const ERROR_LABEL = "MiscApiError";
const BASE_URL_REQUIRED_MESSAGE = `${CLIENT_LABEL}: baseUrl is required`;
/** fetch 直接抛错时没有 HTTP 状态可报，用 0 表示网络层失败。 */
const NETWORK_FAILURE_STATUS = 0;
const HTTP_POST = "POST";
const JSON_CONTENT_TYPE = "application/json";
const BINARY_CONTENT_TYPE = "application/octet-stream";
/** 各口的错误文案前缀；后缀由状态码或底层异常说明拼上。 */
const I18N_SCOPE = "i18n";
const WEB_MEDIA_SCOPE = "web media";
const HEIC_SCOPE = "heic preview";

export class MiscApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = ERROR_LABEL;
    this.status = status;
    this.code = code;
  }
}

export interface MiscClientOptions {
  /** 网关基址（调用方给，客户端不猜）。 */
  baseUrl: string;
  /** 网络出口；测试注入替身，缺省走全局 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface LanguageSetResult {
  /** 服务端回体的 `ok`；只有严格的 `true` 才算成功。 */
  ok: boolean;
  /** 服务端回体的 `lang`；缺键或非字符串落空串。 */
  lang: string;
}

/** HEIC 预览结果：成功给可上屏的对象 URL；失败给服务端说明（或本地门、网络层的说明）。 */
export type HeicPreviewOutcome = { ok: true; url: string } | { ok: false; message: string };

export interface WebMediaFormat {
  id: string;
  width?: number;
  height?: number;
  fps?: number;
  resolution?: string;
  video_codec?: string;
  audio_codec?: string;
  extension?: string;
  filesize?: number;
}

export interface WebMediaMetadata {
  id?: string;
  title?: string;
  webpage_url?: string;
  uploader?: string;
  duration?: number;
  upload_date?: string;
  is_live?: boolean;
  playlist_count?: number;
  formats?: WebMediaFormat[];
  thumbnails?: string[];
  subtitle_languages?: string[];
  automatic_caption_languages?: string[];
}

export interface WebMediaAsset {
  kind: string;
  path: string;
}

export interface WebMediaRequest {
  type: WebMediaOperation;
  url: string;
  /** 与 `format_id` 互斥；冲突由服务端校验并说明，客户端不替它拦。 */
  quality?: string;
  format_id?: string;
  container?: string;
  subtitle_languages?: string[];
  subtitle_format?: string;
  include_auto_subtitles?: boolean;
  playlist_mode?: PlaylistMode;
  max_items?: number;
}

export interface WebMediaResult {
  ok: boolean;
  type?: string;
  error?: string;
  metadata?: WebMediaMetadata;
  assets?: WebMediaAsset[];
}

export interface MiscClient {
  /** `POST /api/i18n/lang`：写界面语言偏好，回写入结果。 */
  setLanguage(locale: string): Promise<LanguageSetResult>;
  /** `POST /api/media/heic-preview`：原始字节进、JPEG 字节出；失败回 `{ok:false}`，不抛。 */
  previewHeic(filename: string, bytes: ArrayBuffer | Blob): Promise<HeicPreviewOutcome>;
  /** `POST /api/web-media/yt-dlp`：检看与下载同口；业务失败藏在 2xx 回体里。 */
  webMedia(request: WebMediaRequest): Promise<WebMediaResult>;
}

/** 对象（含数组）判定：回体的"是对象"一格按 `typeof === "object"` 收，数组也算对象。 */
function isObjectLike(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** 读不到具名键的值一律给空记录，省去每个调用点重复判空。 */
function asRecord(value: unknown): Record<string, unknown> {
  return isObjectLike(value) ? value : {};
}

/** 从记录里取字符串字段；类型不对就当缺席。 */
function stringField(record: Record<string, unknown>, field: string): string | undefined {
  const value = record[field];
  return typeof value === "string" ? value : undefined;
}

/** 底层异常的说明文本：Error 用 message，其余值直接转串。 */
function describeError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** JSON 读不出来（空体、非 JSON）时按"没有回体"处理，交给状态码兜底。 */
async function readJsonQuietly(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

function failedWithStatus(scope: string, status: number): string {
  return `${scope} failed with HTTP ${status}`;
}

function errorFromResponse(status: number, payload: unknown, scope: string): MiscApiError {
  const envelope = asRecord(payload);
  return new MiscApiError(
    status,
    stringField(envelope, "code"),
    stringField(envelope, "message") ?? failedWithStatus(scope, status),
  );
}

/** 2xx 的 JSON 口：回体必须是对象，否则视为协议破坏。 */
async function requireJsonRecord(
  response: Response,
  scope: string,
): Promise<Record<string, unknown>> {
  const payload = await readJsonQuietly(response);
  if (!response.ok) {
    throw errorFromResponse(response.status, payload, scope);
  }
  if (!isObjectLike(payload)) {
    throw new MiscApiError(response.status, undefined, `${scope} response is not an object`);
  }
  return payload;
}

/** 资产列表只收两键都是字符串的条目；残缺条目丢掉，不替服务端补。 */
function collectAssets(entries: unknown[]): WebMediaAsset[] {
  const assets: WebMediaAsset[] = [];
  for (const entry of entries) {
    const candidate = asRecord(entry);
    const kind = stringField(candidate, "kind");
    const path = stringField(candidate, "path");
    if (kind !== undefined && path !== undefined) {
      assets.push({ kind, path });
    }
  }
  return assets;
}

function toLanguageResult(payload: Record<string, unknown>): LanguageSetResult {
  const lang = stringField(payload, "lang");
  return { ok: payload.ok === true, lang: lang ?? "" };
}

function toWebMediaResult(payload: Record<string, unknown>): WebMediaResult {
  const result: WebMediaResult = { ok: payload.ok === true };
  const type = stringField(payload, "type");
  if (type !== undefined) {
    result.type = type;
  }
  const error = stringField(payload, "error");
  if (error !== undefined) {
    result.error = error;
  }
  const metadata = payload.metadata;
  if (isObjectLike(metadata)) {
    // 整块透传：元数据字段多且随媒体源变化，这一层不做筛选。
    result.metadata = metadata as unknown as WebMediaMetadata;
  }
  const assets = payload.assets;
  if (Array.isArray(assets)) {
    result.assets = collectAssets(assets);
  }
  return result;
}

const fetchThroughGlobal = (...args: Parameters<typeof fetch>): Promise<Response> =>
  fetch(...args);

class GatewayMiscClient implements MiscClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: MiscClientOptions) {
    // Why 构造期校验：缺基址时每个方法都会拼出坏 URL，错误晚一层到 fetch，
    // 会把排障引向网络，而不是缺配置。
    if (!options.baseUrl) {
      throw new Error(BASE_URL_REQUIRED_MESSAGE);
    }
    this.baseUrl = options.baseUrl;
    this.fetchImpl = options.fetchImpl ?? fetchThroughGlobal;
  }

  // 方法写成实例上的箭头函数：调用方会把 `previewHeic` 解构出来单独传走
  // （上传管线就把它当可注入的口），原型方法在这种用法下会丢 `this`。
  setLanguage = async (locale: string): Promise<LanguageSetResult> => {
    const payload = await this.postJson(
      () => i18nLangPath(this.baseUrl),
      { lang: locale },
      I18N_SCOPE,
    );
    return toLanguageResult(payload);
  };

  previewHeic = async (
    filename: string,
    bytes: ArrayBuffer | Blob,
  ): Promise<HeicPreviewOutcome> => {
    // 本地门：非 HEIC 扩展名一个字节都不发，文案与服务端拒绝时同句。
    if (!isHeicFilename(filename)) {
      return { ok: false, message: ONLY_HEIC_MESSAGE };
    }
    let response: Response;
    try {
      response = await this.fetchImpl(heicPreviewPath(this.baseUrl, filename), {
        method: HTTP_POST,
        headers: { "Content-Type": BINARY_CONTENT_TYPE },
        body: bytes,
      });
    } catch (error) {
      return { ok: false, message: `${HEIC_SCOPE} request failed: ${describeError(error)}` };
    }
    if (!response.ok) {
      const envelope = asRecord(await readJsonQuietly(response));
      return {
        ok: false,
        message: stringField(envelope, "message") ?? failedWithStatus(HEIC_SCOPE, response.status),
      };
    }
    try {
      const image = await response.blob();
      return { ok: true, url: URL.createObjectURL(image) };
    } catch (error) {
      return { ok: false, message: `${HEIC_SCOPE} blob failed: ${describeError(error)}` };
    }
  };

  webMedia = async (request: WebMediaRequest): Promise<WebMediaResult> => {
    const payload = await this.postJson(
      () => webMediaPath(this.baseUrl),
      request,
      WEB_MEDIA_SCOPE,
    );
    return toWebMediaResult(payload);
  };

  /** JSON 出网口：URL 构造也留在 try 里，发请求前任何一步炸掉都归网络层兜底。 */
  private async postJson(
    buildUrl: () => string,
    body: unknown,
    scope: string,
  ): Promise<Record<string, unknown>> {
    let response: Response;
    try {
      response = await this.fetchImpl(buildUrl(), {
        method: HTTP_POST,
        headers: { "Content-Type": JSON_CONTENT_TYPE },
        body: JSON.stringify(body),
      });
    } catch (error) {
      throw new MiscApiError(
        NETWORK_FAILURE_STATUS,
        undefined,
        `${scope} request failed: ${describeError(error)}`,
      );
    }
    return requireJsonRecord(response, scope);
  }
}

export function createMiscClient(options: MiscClientOptions): MiscClient {
  return new GatewayMiscClient(options);
}
