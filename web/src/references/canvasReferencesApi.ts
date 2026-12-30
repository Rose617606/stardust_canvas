/** 画布引用的 HTTP 客户端（搜索候选 / 解析可用性 / 读取文本），不含 React。
 *
 * 三个端点：
 * - 搜索：GET，回裸数组候选；
 * - 解析：POST，请求体就是引用数组本体，回裸数组，可选 `include_metadata`；
 * - 内容：GET，回原始字节（文本读取走同一个口）。
 *
 * 三道承重守卫：一次最多 `MAX_REFERENCES_PER_RESOLVE` 条；每条引用身份必须合法；
 * 解析回体必须与请求等长且逐条同序——少回、乱序都按失败处理，不静默当成可用。
 */

import {
  MAX_REFERENCES_PER_RESOLVE,
  canvasReferenceContentUrl,
  canvasReferenceResolvePath,
  canvasReferenceSearchPath,
  clampSearchQuery,
  type CanvasReference,
  type CanvasReferenceCandidate,
  type CanvasReferenceKind,
  type CanvasReferenceResolution,
  type CanvasReferenceStatus,
} from "./referencesConstants";

export type {
  CanvasReference,
  CanvasReferenceCandidate,
  CanvasReferenceKind,
  CanvasReferenceResolution,
  CanvasReferenceStatus,
} from "./referencesConstants";

/** 回体形状坏掉时的业务码；这类错误没有可继承的 HTTP 码。 */
export const INVALID_REFERENCE_RESPONSE_CODE = "INVALID_REFERENCE_RESPONSE";

/** 请求形状坏掉时的业务码。 */
const INVALID_REQUEST_CODE = "INVALID_REQUEST";

export class CanvasReferencesApiError extends Error {
  /** 构造器用 `Object.assign` 一次性写入；类型仍是必填 number。 */
  readonly status!: number;
  readonly code?: string;

  constructor(httpStatus: number, code: string | undefined, message: string) {
    super(message);
    this.name = "CanvasReferencesApiError";
    Object.assign(this, { status: httpStatus, code });
  }
}

export interface CanvasReferencesClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实来源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省用全局 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface CanvasReferencesClient {
  /** 搜可引用主体（主体库实体＋它们的附件）。 */
  searchReferences(query: string): Promise<CanvasReferenceCandidate[]>;
  /** 逐条查可用性；`includeMetadata` 时带探针元数据。 */
  resolveReferences(
    references: readonly CanvasReference[],
    options?: { includeMetadata?: boolean },
  ): Promise<CanvasReferenceResolution[]>;
  /** 读引用指向的**文本**内容。 */
  loadReferenceText(reference: string, width?: number): Promise<string>;
  /** 同一条 content 口的 URL 形态（`<img src>` / `<video src>` 直接吃）。 */
  referenceContentUrl(reference: string, width?: number): string;
}

// ── 取值集合 ──────────────────────────────────────────────────────────

/** 五类引用；引用本体与附件 kind 共用这一张集合。 */
const REFERENCE_KIND_SET: ReadonlySet<string> = new Set([
  "image",
  "video",
  "audio",
  "text",
  "other",
]);

/** 可用性四态。 */
const RESOLUTION_STATUS_SET: ReadonlySet<string> = new Set([
  "available",
  "deleted",
  "missing",
  "unavailable",
]);

// ── 通用判定 ──────────────────────────────────────────────────────────

/** 普通对象：非 null、非数组。 */
function isPlainRecord(value: unknown): value is Record<string, unknown> {
  if (value === null || Array.isArray(value)) return false;
  return typeof value === "object";
}

/** 把任意回体当成可按键取值的记录；非对象回空记录（读到的键一律 undefined）。 */
function toRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null
    ? (value as Record<string, unknown>)
    : {};
}

/** 键存在且不是 null/undefined（对齐 `??` 的判空口径）。 */
function hasValue(value: unknown): boolean {
  return value !== undefined && value !== null;
}

/** 回体形状坏掉：统一 200 ＋ `INVALID_REFERENCE_RESPONSE`。 */
function invalidResponse(message: string): CanvasReferencesApiError {
  return new CanvasReferencesApiError(200, INVALID_REFERENCE_RESPONSE_CODE, message);
}

/** 请求体形状坏掉：统一 400 ＋ `INVALID_REQUEST`。 */
function invalidRequest(message: string): CanvasReferencesApiError {
  return new CanvasReferencesApiError(400, INVALID_REQUEST_CODE, message);
}

/** 非 2xx：从后端 `{code, message}` 取错误信息，缺哪格补哪格。 */
function responseFailure(status: number, payload: unknown): CanvasReferencesApiError {
  const record = toRecord(payload);
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : `reference request failed with HTTP ${status}`;
  return new CanvasReferencesApiError(status, code, message);
}

/**
 * 规范化一条「直引用」身份；不合法回 `undefined`（不抛）。
 *
 * 调用点各自决定报哪句话：候选列表里是"逐条身份不合法"，请求前守卫也是同一判据。
 */
export function normalizeCanvasReference(value: unknown): CanvasReference | undefined {
  if (!isPlainRecord(value)) return undefined;

  const source = value.source;
  if (source !== "project" && source !== "subject") return undefined;
  const id = value.id;
  if (typeof id !== "string" || id === "") return undefined;
  const scope = value.scope;
  if (typeof scope !== "string" || scope === "") return undefined;
  if (typeof value.name !== "string") return undefined;
  const kind = value.kind;
  if (typeof kind !== "string" || !REFERENCE_KIND_SET.has(kind)) return undefined;

  const reference: CanvasReference = {
    source,
    id,
    scope,
    name: value.name,
    kind: kind as CanvasReferenceKind,
  };
  if (typeof value.subjectName === "string") reference.subjectName = value.subjectName;
  if (typeof value.entityType === "string") reference.entityType = value.entityType;

  // target 一旦出现就必须是 entity：来源是 subject，且 id 与 scope 相同。
  if (hasValue(value.target)) {
    if (value.target !== "entity" || source !== "subject" || id !== scope) return undefined;
    reference.target = "entity";
  }

  // attachmentKinds 只在 entity 引用上有意义；逐项都必须是已知 kind。
  if (hasValue(value.attachmentKinds)) {
    const attachmentKinds = value.attachmentKinds;
    if (
      reference.target !== "entity" ||
      !Array.isArray(attachmentKinds) ||
      !attachmentKinds.every(
        (item) => typeof item === "string" && REFERENCE_KIND_SET.has(item),
      )
    ) {
      return undefined;
    }
    reference.attachmentKinds = attachmentKinds as CanvasReferenceKind[];
  }

  return reference;
}

/** 把任意抛出物收成一句可拼进错误消息的文本。 */
function errorText(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/** 传输层失败（fetch 直接抛）：status 0；错误码由后端语境界定，这里不给。 */
function transportFailure(stage: "request" | "content", cause: unknown): CanvasReferencesApiError {
  const prefix = stage === "request" ? "引用请求没有成功" : "引用内容没有取到";
  return new CanvasReferencesApiError(0, undefined, `${prefix}: ${errorText(cause)}`);
}

/** 读 JSON 回体；解析失败按"没有回体"处理（错误码由调用方补）。 */
async function readJsonPayload(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

/** 读纯文本回体（content 口）。 */
function readTextPayload(response: Response): Promise<string> {
  return response.text();
}

/** resolve 请求体的媒体类型。 */
const JSON_BODY_CONTENT_TYPE = "application/json";

/** 每次新建头对象，避免调用方共享同一份可变记录。 */
function jsonBodyHeaders(): Record<string, string> {
  return { "Content-Type": JSON_BODY_CONTENT_TYPE };
}

/** resolve 的请求初始化：JSON 体就是引用数组本体，每次新建头对象。 */
function resolveRequestInit(references: readonly CanvasReference[]): RequestInit {
  return {
    method: "POST",
    headers: jsonBodyHeaders(),
    body: JSON.stringify(references),
  };
}

/** 引用身份键：source/scope/id（entity 再带 target）。 */
export function canvasReferenceIdentity(reference: CanvasReference): string {
  const identityParts = [reference.source, reference.scope, reference.id];
  if (reference.target) identityParts.push(reference.target);
  return JSON.stringify(identityParts);
}

// ── 回体映射 ──────────────────────────────────────────────────────────

/** 搜索回体：裸数组 → 候选表；任意一格坏了整发失败。 */
function toCandidates(payload: unknown): CanvasReferenceCandidate[] {
  if (!Array.isArray(payload)) {
    throw invalidResponse("搜索引用的返回格式不对");
  }
  const candidates: CanvasReferenceCandidate[] = [];
  for (const raw of payload) {
    if (!isPlainRecord(raw)) {
      throw invalidResponse("候选引用的格式不对");
    }
    const { id, name, source, references } = raw;
    const sourceIsKnown = source === "project" || source === "subject";
    if (
      typeof id !== "string" ||
      typeof name !== "string" ||
      !sourceIsKnown ||
      !Array.isArray(references)
    ) {
      throw invalidResponse("候选引用的格式不对");
    }

    const normalizedReferences: CanvasReference[] = [];
    for (const entry of references) {
      const reference = normalizeCanvasReference(entry);
      if (reference === undefined) {
        throw invalidResponse("引用身份不合法");
      }
      normalizedReferences.push(reference);
    }

    const candidate: CanvasReferenceCandidate = {
      id,
      name,
      source,
      references: normalizedReferences,
    };
    if (typeof raw.entityType === "string") {
      candidate.entityType = raw.entityType;
    }
    candidates.push(candidate);
  }
  return candidates;
}

/** 解析回体：裸数组 → 结果表；条数与逐条身份都必须和请求对得上。 */
function toResolutions(
  payload: unknown,
  expected: readonly CanvasReference[],
): CanvasReferenceResolution[] {
  if (!Array.isArray(payload)) {
    throw invalidResponse("解析引用的返回格式不对");
  }
  if (payload.length !== expected.length) {
    throw invalidResponse("解析结果的条数和请求对不上");
  }

  const resolutions: CanvasReferenceResolution[] = [];
  for (const [index, raw] of payload.entries()) {
    if (!isPlainRecord(raw)) {
      throw invalidResponse("单条解析结果不合法");
    }
    const reference = normalizeCanvasReference(raw.reference);
    const status = raw.status;
    if (
      reference === undefined ||
      typeof status !== "string" ||
      !RESOLUTION_STATUS_SET.has(status)
    ) {
      throw invalidResponse("单条解析结果不合法");
    }
    // 次序也必须对上：回体第 i 条说的必须是请求第 i 条。
    if (canvasReferenceIdentity(reference) !== canvasReferenceIdentity(expected[index])) {
      throw invalidResponse("解析结果的引用身份与请求不一致");
    }

    const resolution: CanvasReferenceResolution = {
      reference,
      status: status as CanvasReferenceStatus,
    };
    if (typeof raw.name === "string") resolution.name = raw.name;
    if (typeof raw.metadata === "object" && raw.metadata !== null) {
      resolution.metadata = raw.metadata as CanvasReferenceResolution["metadata"];
    }
    resolutions.push(resolution);
  }
  return resolutions;
}

/**
 * 请求前的形状守卫：先数组/长度、再逐条身份（与后端 400 的次序一致）。
 *
 * 前端也做一遍，是为了不把必然 400 的请求发出去白跑一趟网络；外部输入先校验。
 */
export function assertResolvableReferences(references: readonly CanvasReference[]): void {
  if (!Array.isArray(references) || references.length > MAX_REFERENCES_PER_RESOLVE) {
    throw invalidRequest("引用清单不合法");
  }
  for (const item of references) {
    if (normalizeCanvasReference(item) === undefined) {
      throw invalidRequest("引用身份不合法");
    }
  }
}

// ── 客户端 ────────────────────────────────────────────────────────────

export function createCanvasReferencesClient(
  options: CanvasReferencesClientOptions,
): CanvasReferencesClient {
  // 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("CanvasReferencesClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch =
    options.fetchImpl ?? ((input, init) => fetch(input, init));

  /**
   * 一次请求的公共流程：只把**传输失败**折成 status 0；映射阶段的错误直接上抛。
   * 非 2xx 时先读 JSON 回体，`code`/`message` 一律来自后端，不在前端写死。
   */
  const requestAndMap = async <T>(
    send: () => Promise<Response>,
    mapPayload: (payload: unknown) => T,
  ): Promise<T> => {
    let response: Response;
    try {
      response = await send();
    } catch (cause) {
      throw transportFailure("request", cause);
    }
    if (response.ok !== true) {
      throw responseFailure(response.status, await readJsonPayload(response));
    }
    return mapPayload(await readJsonPayload(response));
  };

  return {
    async searchReferences(query) {
      const clampedQuery = clampSearchQuery(query);
      return requestAndMap(
        () => fetchImpl(canvasReferenceSearchPath(clampedQuery, options.baseUrl), {
          method: "GET",
        }),
        toCandidates,
      );
    },

    // 形状守卫是同步抛的；包成 async 后统一成 rejected promise，调用方只处理一种失败形态。
    async resolveReferences(references, resolveOptions) {
      assertResolvableReferences(references);
      const includeMetadata = resolveOptions?.includeMetadata === true;
      return requestAndMap(
        () =>
          fetchImpl(
            canvasReferenceResolvePath(options.baseUrl, includeMetadata),
            resolveRequestInit(references),
          ),
        (payload) => toResolutions(payload, references),
      );
    },

    async loadReferenceText(reference, width) {
      let response: Response;
      try {
        response = await fetchImpl(canvasReferenceContentUrl(reference, options.baseUrl, width), {
          method: "GET",
        });
      } catch (cause) {
        throw transportFailure("content", cause);
      }
      if (response.ok !== true) {
        // 这一口的 code/message 不许写死，必须来自后端错误体。
        throw responseFailure(response.status, await readJsonPayload(response));
      }
      return readTextPayload(response);
    },

    referenceContentUrl(reference, width) {
      return canvasReferenceContentUrl(reference, options.baseUrl, width);
    },
  };
}
