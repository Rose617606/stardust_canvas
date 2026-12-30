/**
 * 画布读写客户端：`GET /api/canvas` 载入、整份 `POST /api/canvas` 保存。
 *
 * 保存请求带两根线：
 * - **写序号**（`x-stardust-canvas-writer-revision`）：每次保存前认领一个更大的序号，
 *   服务端只受理不低于它已见水位的那一发；被去重时回传它见过的水位，由客户端抬高。
 * - **版本凭证**（`x-stardust-canvas-base-version` / `x-stardust-canvas-version`）：载入时从
 *   响应头领一张（盘上内容的稳定哈希），每次整份保存带回；服务端不符或缺失即拒
 *   （409 `CANVAS_STALE_VERSION_REJECTED`）。没有它，停在旧包上的页面会把旧图整份
 *   写回，把服务端已删的节点"复活"。凭证是这条传输边界的事；上层只看见"保存被拒"。
 *
 * 可选 `deletionIntent` 进请求体，接上后端破坏性保存的举证栅栏。
 */

import {
  CANVAS_API_PATH,
  CANVAS_BASE_VERSION_HEADER,
  CANVAS_VERSION_HEADER,
  CANVAS_WRITER_REVISIONS_PER_MS,
  WORKSPACE_GENERATION_HEADER,
  WORKSPACE_INSTANCE_HEADER,
  WRITER_REVISION_HEADER,
} from "../canvas/constants";
import type { CanvasFile, SaveOptions, SaveResult } from "../types/canvas";

/** 画布保存/读取失败。带 HTTP 状态码与后端业务码（`{code, message}` 错误体）。 */
export class CanvasSaveError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  /** 破坏性保存 409 的结构化字段。 */
  readonly reason: string | undefined;
  readonly currentNodeCount: number | undefined;
  readonly incomingNodeCount: number | undefined;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    details: {
      reason?: string;
      currentNodeCount?: number;
      incomingNodeCount?: number;
    } = {},
  ) {
    super(message);
    this.name = "CanvasSaveError";
    this.status = status;
    this.code = code;
    this.reason = details.reason;
    this.currentNodeCount = details.currentNodeCount;
    this.incomingNodeCount = details.incomingNodeCount;
  }
}

export interface CanvasClientOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
  /** 写者栅栏的两根身份头；服务端未配环境变量时整体不生效，但照发。 */
  workspaceInstance?: string;
  workspaceGeneration?: string;
  /** 时钟注入（测试）。缺省读系统时钟。 */
  now?: () => number;
}

/** 生产缺省的 fetch：每次调用都读全局实现，便于环境替换。 */
const defaultFetch: typeof fetch = (...args) => fetch(...args);

/** 生产缺省的时钟：每次调用读当前毫秒。 */
function readClock(): number {
  return Date.now();
}

/** 响应头上的版本凭证；缺席与空串都按"没有"处理。 */
function readIssuedCanvasVersion(response: Response): string | null {
  return response.headers.get(CANVAS_VERSION_HEADER);
}

/** 可采纳的帧版本：必须是非空字符串——空串会把下一发保存建立在错误 base 上。 */
function isUsableCanvasVersion(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/** 写序号的时间水位：当前毫秒 × 每毫秒档位，保证跨重启不回退。 */
function writerRevisionFloor(nowMs: number): number {
  return nowMs * CANVAS_WRITER_REVISIONS_PER_MS;
}

/** 服务端观测到的序号只有"安全整数且 ≥ 1"才有资格抬水位。 */
function isAcceptableWriterRevision(value: number): boolean {
  return Number.isSafeInteger(value) && value >= 1;
}

/** 删除举证只在其存在时并入请求体；否则按原值发送画布。 */
function withDeletionIntent(
  canvas: CanvasFile,
  intent: SaveOptions["deletionIntent"],
): unknown {
  if (!intent) return canvas;
  return { ...canvas, deletionIntent: intent };
}

function readStringField(source: Record<string, unknown>, key: string): string | undefined {
  const value = source[key];
  return typeof value === "string" ? value : undefined;
}

function readNumberField(source: Record<string, unknown>, key: string): number | undefined {
  const value = source[key];
  return typeof value === "number" ? value : undefined;
}

/** 版本凭证的本地状态：手里那张 + "可能已过期"标记。 */
interface CanvasVersionState {
  issued: string | null;
  stale: boolean;
}

/** 错误体里可读出的字段（破坏性保存 409 带后三格）。 */
interface CanvasErrorFields {
  code?: string;
  message?: string;
  reason?: string;
  currentNodeCount?: number;
  incomingNodeCount?: number;
}

export class CanvasClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly workspaceInstance?: string;
  private readonly workspaceGeneration?: string;
  private readonly now: () => number;
  private writerRevision = 0;
  /** 手里这张版本凭证（载入时领到、被受理的保存随响应换发）与它的过期嫌疑位。
   *
   * `issued === null` ＝ 还没领到（没载入过，或载入时服务端没给这个头）。此时保存
   * **不带**该头——由服务端按"缺凭证"拒；客户端不替它编一个看起来合法的值。
   *
   * `stale` 置真只有一处：服务端自己写过画布而这一发没拿到新凭证（帧没带版本）。
   * 消费在保存：下一次 `saveCanvas` **发请求之前**先取一次当前版本再发，否则必带
   * 旧 base 撞 409。置假：采纳到新凭证（帧带来的 / 刷新取回的 / 保存响应头换发的）。
   */
  private versionState: CanvasVersionState = { issued: null, stale: false };

  constructor(options: CanvasClientOptions) {
    // Why 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，
    // 而 fetch 的报错会把排障引向网络而不是配置。
    if (!options.baseUrl) {
      throw new Error("CanvasClient: baseUrl is required");
    }
    this.baseUrl = options.baseUrl;
    this.fetchImpl = options.fetchImpl ?? defaultFetch;
    this.workspaceInstance = options.workspaceInstance;
    this.workspaceGeneration = options.workspaceGeneration;
    this.now = options.now ?? readClock;
  }

  async getCanvas(): Promise<CanvasFile> {
    const { data, response } = await this.requestJson<CanvasFile>({ method: "GET" });
    // 载入即领凭证：此后每次整份保存都把它带回（换页/重载 = 重新领一张）。
    this.adoptCanvasVersionFromResponse(response);
    return data;
  }

  /** 直接采纳一张**帧带来的**版本凭证（服务端画布写入后的当前版本）。
   *
   * 调用方＝`useCanvasDocument.applyServerCanvasUpdate`（增量合并完成后）。Why 认可它而
   * 不是再发一次 GET：帧里的 `version` 与这一帧的内容同源（同一段临界区算出），比
   * "合并后再拉一次"更贴合"我手里这份内容基于哪一版"。
   *
   * 形状防御：空串/非字符串是假凭证（会把下一次保存建立在错误 base 上）⇒ 忽略并留痕，
   * 不静默改成"有效值"。
   */
  adoptCanvasVersion(version: string): void {
    if (!isUsableCanvasVersion(version)) {
      console.warn("[canvas] ignored invalid canvas version from server update frame:", version);
      return;
    }
    this.versionState = { issued: version, stale: false };
  }

  /** 标记手里这张凭证**可能已过期**——下一次保存前先取一次当前版本。
   *
   * 调用方＝接收侧**每一次**增量合并之后（`useCanvasDocument.applyServerCanvasUpdate`）。
   * Why 无条件：帧上的版本只等于"服务端那一笔写完之后"，而一笔生成完成会写两次画布
   * （物化发帧 → 清回执推进版本），帧版本发出去就已旧。为什么不立刻 GET：合并这一跳
   * 的契约是"不重取、不发请求"；把刷新推迟到**真的保存**那一刻，只在最需要时付一次。
   */
  markCanvasVersionStale(): void {
    this.versionState.stale = true;
  }

  async saveCanvas(canvas: CanvasFile, options: SaveOptions = {}): Promise<SaveResult> {
    // 凭证可能过期 ⇒ **发保存之前**先取一次当前版本（GET 响应头换发）。这里失败就让
    // 保存失败（抛出、不静默）：拿不到当前版本还硬发，只会白吃一个 409。
    await this.refreshVersionIfStale();
    // **发送前快照**手里的凭证与"可能过期"位：保存请求在飞期间，服务端可能又写了一次
    // 盘，前端会从 `canvas_updated` 帧里采纳一张**更新**的版本；而这一发的响应头写的
    // 是"它被受理时"那一版（更旧）。无条件采纳响应头就会把帧版本盖回去 ⇒ 下一发又 409。
    // 守卫：只有两者都没变，才说明在飞期间没有帧改过凭证，响应头才是"最新已知"。
    const sentState = this.snapshotVersionState();
    // 序号在**发起前**认领；失败重试会再认领一个更大的——这是"跨重启不回退"之外的第
    // 二层防回退。
    this.writerRevision = this.nextWriterRevision();
    const headers = this.buildSaveHeaders();
    const body = withDeletionIntent(canvas, options.deletionIntent);

    const { data: result, response } = await this.requestJson<SaveResult>({
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    // 换发：被受理（201）与被去重（superseded）都采纳响应头那张；响应没带头时保持
    // 手里那张（"没有新凭证"不等于"凭证作废"）。被拒（非 2xx）走不到这里——请求抛了，
    // 手里那张保持不动：下一次保存要么仍然对，要么被正当拒（走冲突路径）。
    // 在飞期间帧改过凭证就不采纳响应头（见上方的发送前快照）。
    this.adoptResponseVersionIfUnchanged(response, sentState);
    // 被 fence 去重时采纳服务端见过的更高序号。
    if (result.superseded) {
      this.advanceWriterRevision(result.revision);
    }
    return result;
  }

  /** 过期嫌疑为真时，发保存前先取一次当前版本；否则零请求。 */
  private async refreshVersionIfStale(): Promise<void> {
    if (!this.versionState.stale) return;
    await this.refreshCanvasVersion();
  }

  /** 复制一份凭证状态，用作"发送前"的对照基线。 */
  private snapshotVersionState(): CanvasVersionState {
    return { issued: this.versionState.issued, stale: this.versionState.stale };
  }

  /** 组保存请求头：内容类型、写序号、凭证（有才带）、两根身份头（有才带）。 */
  private buildSaveHeaders(): Record<string, string> {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      [WRITER_REVISION_HEADER]: String(this.writerRevision),
    };
    // 手里有凭证就必须带回——服务端拿它判"这份图基于盘上哪一版"；没有就不带。
    if (this.versionState.issued !== null) {
      headers[CANVAS_BASE_VERSION_HEADER] = this.versionState.issued;
    }
    if (this.workspaceInstance) {
      headers[WORKSPACE_INSTANCE_HEADER] = this.workspaceInstance;
    }
    if (this.workspaceGeneration) {
      headers[WORKSPACE_GENERATION_HEADER] = this.workspaceGeneration;
    }
    return headers;
  }

  /** 只有在飞期间凭证状态没变过，才采纳响应头里的新凭证。 */
  private adoptResponseVersionIfUnchanged(
    response: Response,
    sentState: CanvasVersionState,
  ): void {
    if (this.versionState.issued !== sentState.issued) return;
    if (this.versionState.stale !== sentState.stale) return;
    this.adoptCanvasVersionFromResponse(response);
  }

  /** 在保存之前主动取一次**当前版本**（帧没带 version 时的自愈腿）。
   *
   * 只消费响应头，**不套用响应体**——这是凭证刷新，不是"把服务端版拉回来覆盖本地
   * 草稿"（增量合并那一跳的不变量：收帧/刷新永不冲掉用户未保存的编辑）。
   *
   * 服务端 200 但没给版本头（契约破裂/极老服务端）⇒ **按失败处理、不发明文重发**：
   * 拿旧凭证硬发只会白吃一个 409，还会让排障分不清"凭证旧"还是"内容冲突"。
   */
  private async refreshCanvasVersion(): Promise<void> {
    const { response } = await this.requestJson<CanvasFile>({ method: "GET" });
    if (!readIssuedCanvasVersion(response)) {
      throw new CanvasSaveError(
        response.status,
        undefined,
        "canvas version refresh returned no x-stardust-canvas-version header",
      );
    }
    this.adoptCanvasVersionFromResponse(response);
  }

  /** 采纳响应头里的版本凭证：**缺席 / 空串 ⇒ 保持原值**。
   *
   * 缺席的意思是"这一格服务端没给"（被 fence 去重那一支连盘都没读），不是"盘上没有
   * 版本"——把缺席读成"清空"，下一次保存就会裸发、白吃一个 409。
   */
  private adoptCanvasVersionFromResponse(response: Response): void {
    const issued = readIssuedCanvasVersion(response);
    if (!issued) return;
    this.versionState = { issued, stale: false };
  }

  /** 认领下一个写序号：max(上次 + 1, 当前毫秒 × 每毫秒档位)。 */
  private nextWriterRevision(): number {
    const previousPlusOne = this.writerRevision + 1;
    return Math.max(previousPlusOne, writerRevisionFloor(this.now()));
  }

  /** 采纳服务端观测到的序号：只认更大的安全整数，其余不动水位。 */
  private advanceWriterRevision(observedRevision: number): void {
    if (!isAcceptableWriterRevision(observedRevision)) return;
    if (observedRevision <= this.writerRevision) return;
    this.writerRevision = observedRevision;
  }

  /** 发一次请求：成功解析 body，失败按 `{code, message}` 映射成 CanvasSaveError。
   * **把 Response 一起交回**：版本凭证住在响应头上（`x-stardust-canvas-version`），body
   * 里没有它。 */
  private async requestJson<T>(init: RequestInit): Promise<{ data: T; response: Response }> {
    const response = await this.fetchCanvas(init);
    if (!response.ok) {
      throw await this.toCanvasSaveError(response);
    }
    return { data: await this.parseCanvasBody<T>(response), response };
  }

  private async fetchCanvas(init: RequestInit): Promise<Response> {
    try {
      return await this.fetchImpl(`${this.baseUrl}${CANVAS_API_PATH}`, init);
    } catch (error) {
      // 网络层失败（fetch 直接抛）：包成 status 0 的 CanvasSaveError，不静默。
      const message = error instanceof Error ? error.message : String(error);
      throw new CanvasSaveError(0, undefined, `canvas request failed: ${message}`);
    }
  }

  private async parseCanvasBody<T>(response: Response): Promise<T> {
    try {
      return (await response.json()) as T;
    } catch {
      // 2xx 但 body 不是 JSON：契约破裂，诚实报错而不是返回半个对象。
      throw new CanvasSaveError(
        response.status,
        undefined,
        `canvas response is not valid JSON (status ${response.status})`,
      );
    }
  }

  private async toCanvasSaveError(response: Response): Promise<CanvasSaveError> {
    const { code, message, reason, currentNodeCount, incomingNodeCount } =
      await this.readErrorBody(response);
    return new CanvasSaveError(
      response.status,
      code,
      message ?? `canvas request failed with status ${response.status}`,
      { reason, currentNodeCount, incomingNodeCount },
    );
  }

  /** 错误体解析：`{code, message}` 加破坏性保存 409 的三字段。 */
  private async readErrorBody(response: Response): Promise<CanvasErrorFields> {
    try {
      const body = (await response.json()) as Record<string, unknown>;
      return {
        code: readStringField(body, "code"),
        message: readStringField(body, "message"),
        reason: readStringField(body, "reason"),
        currentNodeCount: readNumberField(body, "currentNodeCount"),
        incomingNodeCount: readNumberField(body, "incomingNodeCount"),
      };
    } catch {
      return {};
    }
  }
}
