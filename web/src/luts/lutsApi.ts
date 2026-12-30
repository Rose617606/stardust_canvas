/** LUT 库客户端——四条出网口：列表／导入／读内容／删除。
 *
 * 这一层只做三件事：把请求发对、按后端形状取回体、把失败统一成一种异常。
 *
 * - 基址在构造期校验（缺了当场炸，不等每个方法各自拼出坏 URL）；
 * - 非 2xx 读两键信封 `{code, message}`，转成 `LutsApiError`；信封缺 `message`
 *   时退到 `error`，再退到状态码兜底；
 * - fetch 本尊抛错（断网、DNS、连接被拒）包成 `status: 0`，绝不静默；
 * - 成功面：列表缺 `luts` 键当空数组；内容缺 `content` 键当空串；删除不看回体。
 *
 * 导入那一发用 `FormData`，字段名 `file`，第三参给文件名；**不写 Content-Type**——
 * multipart 的 boundary 必须交给浏览器生成，手写会把它丢掉。
 */

import {
  lutsContentUrl,
  lutsDeleteUrl,
  lutsImportUrl,
  lutsListUrl,
  type LutContentResult,
  type LutEntry,
  type LutImportResult,
  type LutListResult,
} from "./lutsConstants";

export type { LutEntry, LutImportResult } from "./lutsConstants";

/** 客户端名（构造期报错带上它，排障时知道是谁）。 */
const CLIENT_LABEL = "LutsClient";
/** 异常名（`instanceof` 之外在栈里也可读）。 */
const ERROR_LABEL = "LutsApiError";
const BASE_URL_REQUIRED_MESSAGE = `${CLIENT_LABEL}: baseUrl is required`;
const NETWORK_FAILURE_PREFIX = "LUT request failed: ";
const HTTP_FAILURE_PREFIX = "LUT request failed with HTTP ";
const NETWORK_STATUS_UNAVAILABLE = 0;
const UPLOAD_FIELD_NAME = "file";
const EMPTY_CONTENT = "";

const HTTP_METHOD = {
  GET: "GET",
  POST: "POST",
  DELETE: "DELETE",
} as const;

type HttpMethod = (typeof HTTP_METHOD)[keyof typeof HTTP_METHOD];

export class LutsApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = ERROR_LABEL;
    this.status = status;
    this.code = code;
  }
}

export interface LutsClientOptions {
  /** 网关基址。 */
  baseUrl: string;
  /** 网络出口；测试注入替身，缺省走全局 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface LutsClient {
  listLuts(): Promise<LutEntry[]>;
  importLut(file: File): Promise<LutImportResult>;
  loadLutContent(name: string): Promise<string>;
  deleteLut(name: string): Promise<void>;
}

type JsonRecord = Record<string, unknown>;

const isJsonRecord = (value: unknown): value is JsonRecord =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** 从信封里取一个字符串字段；类型不对就当缺席。 */
function stringField(record: JsonRecord, field: string): string | undefined {
  const value = record[field];
  return typeof value === "string" ? value : undefined;
}

/** 回体不是 JSON（或已读完）时按"没有信封"处理，交给状态码兜底文案。 */
async function parseJsonBody(response: Response): Promise<unknown> {
  return response.json().catch(() => undefined);
}

function failureFromResponse(status: number, payload: unknown): LutsApiError {
  const envelope = isJsonRecord(payload) ? payload : {};
  const message =
    stringField(envelope, "message") ??
    stringField(envelope, "error") ??
    `${HTTP_FAILURE_PREFIX}${status}`;
  return new LutsApiError(status, stringField(envelope, "code"), message);
}

const fetchThroughGlobal = (...args: Parameters<typeof fetch>): Promise<Response> =>
  fetch(...args);

class GatewayLutsClient implements LutsClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: LutsClientOptions) {
    // Why 构造期校验：缺基址时每个方法都会拼出坏 URL，错误晚一层到 fetch，
    // 会把排障方向引到网络上，而不是缺配置。
    if (!options.baseUrl) {
      throw new Error(BASE_URL_REQUIRED_MESSAGE);
    }
    this.baseUrl = options.baseUrl;
    this.fetchImpl = options.fetchImpl ?? fetchThroughGlobal;
  }

  async listLuts(): Promise<LutEntry[]> {
    const payload = await this.exchange<Partial<LutListResult>>(
      lutsListUrl(this.baseUrl),
      HTTP_METHOD.GET,
    );
    // 后端恒带 `luts`；缺键按空库，不当失败。
    return payload?.luts ?? [];
  }

  async importLut(file: File): Promise<LutImportResult> {
    const form = new FormData();
    // 第三参必须是文件名：少了它后端看到的名字就不是用户选的那个。
    form.append(UPLOAD_FIELD_NAME, file, file.name);
    return this.exchange<LutImportResult>(
      lutsImportUrl(this.baseUrl),
      HTTP_METHOD.POST,
      form,
    );
  }

  async loadLutContent(name: string): Promise<string> {
    const payload = await this.exchange<Partial<LutContentResult>>(
      lutsContentUrl(this.baseUrl, name),
      HTTP_METHOD.GET,
    );
    return payload?.content ?? EMPTY_CONTENT;
  }

  async deleteLut(name: string): Promise<void> {
    // 回体没有消费方：只等它成功，不解析。
    await this.exchange<unknown>(lutsDeleteUrl(this.baseUrl, name), HTTP_METHOD.DELETE);
  }

  private async exchange<T>(
    url: string,
    method: HttpMethod,
    body?: FormData,
  ): Promise<T> {
    let response: Response;
    try {
      response = await this.fetchImpl(url, body === undefined ? { method } : { method, body });
    } catch (error) {
      // fetch 直接抛 ⇒ 一个 HTTP 状态都没拿到，用 0 表示"网络层失败"。
      throw new LutsApiError(
        NETWORK_STATUS_UNAVAILABLE,
        undefined,
        `${NETWORK_FAILURE_PREFIX}${error instanceof Error ? error.message : String(error)}`,
      );
    }
    const payload = await parseJsonBody(response);
    if (!response.ok) {
      throw failureFromResponse(response.status, payload);
    }
    return payload as T;
  }
}

export function createLutsClient(options: LutsClientOptions): LutsClient {
  return new GatewayLutsClient(options);
}
