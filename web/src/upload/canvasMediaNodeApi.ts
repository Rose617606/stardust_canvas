/** 媒体资产 → 画布卡的传输面（`POST /api/canvas/media-node`）。
 *
 * 对外契约：
 * - 出网体：`assetPath` 必带；`position`／`sourceNodeIds` 只有调用方给了才出现，
 *   空的来源数组与缺席同义。
 * - 回执：`nodeId` 必须是非空文本，否则按契约破裂处理；`assetId`／`assetType`
 *   只收文本；`reused` 只在服务端明确给出布尔真值时为 true。
 * - 失败分三档：网络层（status 0）、非 2xx（尽量读 `{code, message}`，读不出用
 *   状态码兜底）、2xx 但体不可解析或形状不符。
 * - 幂等由服务端承担：同一资产再次入库会回既有节点并标 `reused`，调用方应把
 *   `reused: true` 理解为"画布可能没变"。
 */

import {
  MEDIA_NODE_API_PATH,
} from "./uploadConstants";

export interface MediaNodeInput {
  assetPath: string;
  /** 画布落点；缺省时由服务端决定。 */
  position?: { x: number; y: number };
  /** 来源节点；空数组与缺席同义。 */
  sourceNodeIds?: readonly string[];
}

export interface MediaNodeResult {
  nodeId: string;
  assetId: string | undefined;
  assetType: string | undefined;
  /** true＝服务端幂等命中，这次没有新增卡片。 */
  reused: boolean;
}

type FailureStatus = number;
type FailureCode = string | undefined;

interface ServerErrorFields {
  readonly code: string | undefined;
  readonly message: string | undefined;
}

type RequestBody = Record<string, unknown>;

interface MediaNodePayload {
  nodeId?: unknown;
  assetId?: unknown;
  assetType?: unknown;
  reused?: unknown;
}

const MEDIA_NODE_ERROR_NAME = "MediaNodeApiError";
const BASE_URL_REQUIRED_MESSAGE = "createMediaNodeClient: baseUrl is required";
const JSON_REQUEST_HEADERS: HeadersInit = { "Content-Type": "application/json" };

export class MediaNodeApiError extends Error {
  readonly status!: FailureStatus;
  readonly code!: FailureCode;

  constructor(status: FailureStatus, code: FailureCode, text: string) {
    super(text);
    Object.assign(this, { status, code });
    this.name = MEDIA_NODE_ERROR_NAME;
  }
}

export interface MediaNodeClient {
  createMediaNode(input: MediaNodeInput): Promise<MediaNodeResult>;
}

export interface MediaNodeClientOptions {
  baseUrl: string;
  /** 注入点：测试给假 fetch；缺省用调用时的全局 fetch。 */
  fetchImpl?: typeof fetch;
}

/** 只有字符串才算有效文本；其余（数字、对象、null）一律视为缺席。 */
function asText(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

function isNonEmptyText(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

function isExplicitReuse(value: unknown): boolean {
  return value === true;
}

function copySourceIds(ids: readonly string[]): string[] {
  return Array.from(ids);
}

/** 组出网体：必填格先求值，可选项按"给了才带"追加（键序＝assetPath → position → sourceNodeIds）。 */
function buildRequestBody(input: MediaNodeInput): RequestBody {
  const assetPath = input.assetPath;
  const optional: RequestBody = {};
  if (input.position !== undefined) {
    optional.position = input.position;
  }
  const sourceIds = input.sourceNodeIds;
  if (sourceIds !== undefined && sourceIds.length > 0) {
    optional.sourceNodeIds = copySourceIds(sourceIds);
  }
  return { assetPath, ...optional };
}

function serializeBody(body: RequestBody): string {
  return JSON.stringify(body);
}

/**
 * 网络层失败统一折成 status 0。
 * 放在独立工厂里，让"发请求"与"造错误"各自可读。
 */
function transportFailure(cause: unknown): MediaNodeApiError {
  const reason = cause instanceof Error ? cause.message : String(cause);
  return new MediaNodeApiError(0, undefined, `create media node failed: ${reason}`);
}

function httpFailure(status: FailureStatus, fields: ServerErrorFields): MediaNodeApiError {
  return new MediaNodeApiError(
    status,
    fields.code,
    fields.message ?? `create media node failed with status ${status}`,
  );
}

function unreadableBodyFailure(status: FailureStatus): MediaNodeApiError {
  return new MediaNodeApiError(
    status,
    undefined,
    `create media node response is not valid JSON (status ${status})`,
  );
}

function shapeFailure(status: FailureStatus): MediaNodeApiError {
  return new MediaNodeApiError(
    status,
    undefined,
    `create media node response shape mismatch (status ${status})`,
  );
}

/** 发创建请求。路径模板必须与 method 同在一个 fetch 表达式里（契约扫描的形状 B）。 */
async function postCreateRequest(
  fetchImpl: typeof fetch,
  baseUrl: string,
  body: RequestBody,
): Promise<Response> {
  try {
    return await fetchImpl(`${baseUrl}${MEDIA_NODE_API_PATH}`, {
      method: "POST" as const,
      body: serializeBody(body),
      headers: JSON_REQUEST_HEADERS,
    });
  } catch (cause) {
    throw transportFailure(cause);
  }
}

function isSuccessResponse(response: Response): boolean {
  return response.ok;
}

function readErrorEnvelope(raw: unknown): ServerErrorFields {
  const envelope = raw as { code?: unknown; message?: unknown };
  return { code: asText(envelope.code), message: asText(envelope.message) };
}

/** 非 2xx 的错误体读取：任何解析失败都归为"没有可用字段"，由调用方用状态码兜底。 */
function readFailureFields(response: Response): Promise<ServerErrorFields> {
  return Promise.resolve()
    .then(() => response.json())
    .then(readErrorEnvelope)
    .catch(() => ({ code: undefined, message: undefined }));
}

/** 2xx 回体必须是 JSON；解析失败按"回执不可读"报错。 */
function readSuccessPayload(response: Response): Promise<MediaNodePayload> {
  return Promise.resolve()
    .then(() => response.json())
    .then((raw: unknown) => raw as MediaNodePayload)
    .catch(() => {
      throw unreadableBodyFailure(response.status);
    });
}

function requiredNodeId(payload: MediaNodePayload, status: FailureStatus): string {
  const candidate = payload.nodeId;
  if (!isNonEmptyText(candidate)) {
    throw shapeFailure(status);
  }
  return candidate;
}

/** 把回体投影成结果；`nodeId` 先过闸，其余可选格逐格取文本。 */
function projectMediaNodeResult(
  payload: MediaNodePayload,
  status: FailureStatus,
): MediaNodeResult {
  const nodeId = requiredNodeId(payload, status);
  return {
    nodeId,
    assetId: asText(payload.assetId),
    assetType: asText(payload.assetType),
    reused: isExplicitReuse(payload.reused),
  };
}

const defaultFetch: typeof fetch = (...args) => fetch(...args);

export function createMediaNodeClient(
  options: MediaNodeClientOptions,
): MediaNodeClient {
  const providedBaseUrl = options.baseUrl;
  if (!providedBaseUrl) {
    throw new Error(BASE_URL_REQUIRED_MESSAGE);
  }
  const activeFetch: typeof fetch = options.fetchImpl ?? defaultFetch;

  return {
    async createMediaNode(input: MediaNodeInput): Promise<MediaNodeResult> {
      const requestBody = buildRequestBody(input);
      const response = await postCreateRequest(activeFetch, providedBaseUrl, requestBody);
      if (!isSuccessResponse(response)) {
        const fields = await readFailureFields(response);
        throw httpFailure(response.status, fields);
      }
      const payload = await readSuccessPayload(response);
      return projectMediaNodeResult(payload, response.status);
    },
  };
}
