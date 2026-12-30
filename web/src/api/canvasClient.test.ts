import { describe, expect, it, vi } from "vitest";
import { CanvasClient, CanvasSaveError } from "./canvasClient";
import {
  CANVAS_API_PATH,
  CANVAS_BASE_VERSION_HEADER,
  CANVAS_VERSION_HEADER,
  WRITER_REVISION_HEADER,
} from "../canvas/constants";
import type { CanvasFile, DeletionIntent } from "../types/canvas";

const FIXED_NOW_MS = 1_700_000_000_000; // 固定时钟，避免时间水位干扰断言
const TIME_FLOOR = FIXED_NOW_MS * 1000; // nextCanvasWriterRevision 的时间水位

// 版本凭证的两张假哈希（形状是 sha256 十六进制串；值本身不参与判据）。
const VERSION_A = "a".repeat(64);
const VERSION_B = "b".repeat(64);

function makeFetchMock(
  responses: Array<{ status: number; body: unknown; headers?: Record<string, string> }>,
): { fetchImpl: typeof fetch; calls: Array<{ input: RequestInfo | URL; init?: RequestInit }> } {
  const calls: Array<{ input: RequestInfo | URL; init?: RequestInit }> = [];
  const fetchImpl = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      calls.push({ input, init });
      const next = responses.shift();
      if (!next) {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      return new Response(JSON.stringify(next.body), {
        status: next.status,
        headers: next.headers,
      });
    },
  ) as unknown as typeof fetch;
  return { fetchImpl, calls };
}

function emptyCanvas(): CanvasFile {
  return { version: 1, mode: "workflow", nodes: [], edges: [] };
}

function headerOf(init: RequestInit | undefined, name: string): string | undefined {
  const headers = init?.headers;
  if (headers instanceof Headers) return headers.get(name) ?? undefined;
  if (Array.isArray(headers)) {
    const found = headers.find(([key]) => key.toLowerCase() === name.toLowerCase());
    return found?.[1];
  }
  if (headers && typeof headers === "object") {
    const record = headers as Record<string, string>;
    const key = Object.keys(record).find((k) => k.toLowerCase() === name.toLowerCase());
    return key ? record[key] : undefined;
  }
  return undefined;
}

describe("CanvasClient", () => {
  it("getCanvas 走 GET /api/canvas，不带写序号头，返回画布文档", async () => {
    const doc = emptyCanvas();
    const { fetchImpl, calls } = makeFetchMock([{ status: 200, body: doc }]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl });

    const result = await client.getCanvas();

    expect(result).toEqual(doc);
    expect(calls).toHaveLength(1);
    expect(calls[0].init?.method ?? "GET").toBe("GET");
    expect(String(calls[0].input)).toContain(CANVAS_API_PATH);
    expect(headerOf(calls[0].init, WRITER_REVISION_HEADER)).toBeUndefined();
  });

  it("saveCanvas 每次携带递增的 writer-revision 头，首值不低于时间水位", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({
      baseUrl: "http://x",
      fetchImpl,
      now: () => FIXED_NOW_MS,
    });

    // 真序列：先 GET 领版本凭证，再整份保存（没凭证的保存真服务会 409——旧夹具直接 201，
    // 让"保存成功"建立在一次真服务不会受理的请求上，B-3 假绿）。
    await client.getCanvas();
    await client.saveCanvas(emptyCanvas());
    await client.saveCanvas(emptyCanvas());

    expect(headerOf(calls[1].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_A);
    expect(headerOf(calls[1].init, WRITER_REVISION_HEADER)).toBe(String(TIME_FLOOR));
    expect(headerOf(calls[2].init, WRITER_REVISION_HEADER)).toBe(String(TIME_FLOOR + 1));
  });

  it("saveCanvas 把画布逐键放进 body，deletionIntent 只在其存在时出现", async () => {
    const doc = emptyCanvas();
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });
    const intent: DeletionIntent = {
      version: 1,
      operationId: "op-1",
      removedNodeIds: ["n1"],
      removedEdgeIds: [],
    };

    // 真序列：先领凭证再保存（同上一测；B-3 假绿）。
    await client.getCanvas();
    await client.saveCanvas(doc);
    await client.saveCanvas(doc, { deletionIntent: intent });

    expect(headerOf(calls[1].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_A);
    const firstBody = JSON.parse(String(calls[1].init?.body)) as Record<string, unknown>;
    expect(firstBody).toEqual(doc);
    expect("deletionIntent" in firstBody).toBe(false);

    const secondBody = JSON.parse(String(calls[2].init?.body)) as Record<string, unknown>;
    expect(secondBody.deletionIntent).toEqual(intent);
    expect(secondBody.nodes).toEqual(doc.nodes);
  });

  it("superseded 应答的 revision 被采纳为新的序号水位", async () => {
    const observed = TIME_FLOOR + 5000; // 服务端见过的更高序号
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true, superseded: true, revision: observed } },
      { status: 201, body: { ok: true } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    // 真序列：先领凭证再保存（同前两测；B-3 假绿）。
    await client.getCanvas();
    const first = await client.saveCanvas(emptyCanvas());
    await client.saveCanvas(emptyCanvas());

    expect(first.superseded).toBe(true);
    expect(headerOf(calls[2].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_A);
    expect(headerOf(calls[2].init, WRITER_REVISION_HEADER)).toBe(String(observed + 1));
  });

  it("非 2xx 应答抛 CanvasSaveError，带 status 与业务 code", async () => {
    const { fetchImpl } = makeFetchMock([
      { status: 428, body: { code: "CANVAS_WRITER_FENCE_REQUIRED", message: "fence" } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl });

    await expect(client.saveCanvas(emptyCanvas())).rejects.toMatchObject({
      name: "CanvasSaveError",
      status: 428,
      code: "CANVAS_WRITER_FENCE_REQUIRED",
    });
  });

  it("409 身份不匹配同样抛 CanvasSaveError（code 保留）", async () => {
    const { fetchImpl } = makeFetchMock([
      { status: 409, body: { code: "WORKSPACE_IDENTITY_MISMATCH", message: "mismatch" } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl });

    const promise = client.saveCanvas(emptyCanvas());
    await expect(promise).rejects.toBeInstanceOf(CanvasSaveError);
    await promise.catch((error: CanvasSaveError) => {
      expect(error.status).toBe(409);
      expect(error.code).toBe("WORKSPACE_IDENTITY_MISMATCH");
    });
  });

  it("破坏性保存 409：reason/currentNodeCount/incomingNodeCount 不许丢（P-45）", async () => {
    const { fetchImpl } = makeFetchMock([
      {
        status: 409,
        body: {
          code: "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
          message: "destructive save rejected",
          reason: "missing_deletion_evidence",
          currentNodeCount: 6,
          incomingNodeCount: 5,
        },
      },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl });

    await expect(client.saveCanvas(emptyCanvas())).rejects.toMatchObject({
      name: "CanvasSaveError",
      status: 409,
      code: "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
      reason: "missing_deletion_evidence",
      currentNodeCount: 6,
      incomingNodeCount: 5,
    });
  });

  it("错误 body 不是 JSON 时仍抛带状态码的 CanvasSaveError（不静默）", async () => {
    const fetchImpl = vi.fn(async () => new Response("<html>bad gateway</html>", { status: 500 })) as unknown as typeof fetch;
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl });

    await expect(client.getCanvas()).rejects.toMatchObject({ status: 500, code: undefined });
  });

  // ── 版本凭证（我方延伸，裁定 #18／#21①）──────────────────────────
  //
  // 载入领（GET 响应头 `x-stardust-canvas-version`）→ 整份保存带回
  // （请求头 `x-stardust-canvas-base-version`）→ 被受理/去重时换发响应头那张。

  it("getCanvas 领到版本凭证：随后的保存把它带回 x-stardust-canvas-base-version", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    await client.saveCanvas(emptyCanvas());

    expect(headerOf(calls[1].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_A);
  });

  it("保存成功后换发新凭证：第二次保存带的是响应头那张", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    await client.saveCanvas(emptyCanvas());
    await client.saveCanvas(emptyCanvas());

    expect(headerOf(calls[2].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_B);
  });

  it("没载入过就没有凭证：保存不带该头（由服务端按缺凭证拒，客户端不编值）", async () => {
    const { fetchImpl, calls } = makeFetchMock([{ status: 201, body: { ok: true } }]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl });

    await client.saveCanvas(emptyCanvas());

    expect(headerOf(calls[0].init, CANVAS_BASE_VERSION_HEADER)).toBeUndefined();
  });

  it("被拒（409 陈旧凭证）不换发凭证：下一次保存仍带手里那张", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      {
        status: 409,
        body: { code: "CANVAS_STALE_VERSION_REJECTED", message: "stale" },
      },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    await expect(client.saveCanvas(emptyCanvas())).rejects.toMatchObject({
      status: 409,
      code: "CANVAS_STALE_VERSION_REJECTED",
    });
    await client.saveCanvas(emptyCanvas());

    expect(headerOf(calls[2].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_A);
  });

  it("响应没带版本头（fence 去重那一格）时保持手里那张", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true, superseded: true, revision: TIME_FLOOR + 9 } },
      { status: 201, body: { ok: true } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    await client.saveCanvas(emptyCanvas());
    await client.saveCanvas(emptyCanvas());

    expect(headerOf(calls[2].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_A);
  });

  // ── ★ P-258：服务端写之后的凭证跟进（2026-10-25）─────────────────────
  //
  // 生成是**服务端写**：前端走增量合并、不整份重取。帧带 `version` ⇒ 直接采纳；
  // 帧没带（旧服务端/帧协议缺口，E73 现场）⇒ 标记过期，下一次保存前先取一次当前版本。
  // 两条腿都必须在**下一次保存**生效——否则带旧 base 必 409 STALE。

  it("帧带来的版本凭证可直接采纳：下一发保存带它，且不额外发刷新 GET", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    client.adoptCanvasVersion(VERSION_B);
    await client.saveCanvas(emptyCanvas());

    expect(calls).toHaveLength(2); // GET（载入）＋ POST（保存）：没有刷新那一发
    expect(headerOf(calls[1].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_B);
  });

  it("标记版本过期后：下一发保存先取当前版本再 POST（帧没带 version 的自愈路径）", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      // 保存前的那一发 GET：盘上已经是 VERSION_B（生成写已经落盘）
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    client.markCanvasVersionStale();
    await client.saveCanvas(emptyCanvas());

    expect(calls).toHaveLength(3);
    expect(calls[1].init?.method ?? "GET").toBe("GET");
    expect(calls[2].init?.method).toBe("POST");
    expect(headerOf(calls[2].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_B);
  });

  it("标记过期之后又整份载入（换发到 V2）⇒ 下一发保存直接用 V2，不再白跑刷新", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    client.markCanvasVersionStale();
    await client.getCanvas(); // 整份重读：这张凭证是服务端当下给的
    await client.saveCanvas(emptyCanvas());

    expect(calls).toHaveLength(3); // GET ＋ GET ＋ POST（没有第三发刷新）
    expect(headerOf(calls[2].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_B);
  });

  // ── ★ P-258 P1（2026-10-25 复核退回）：保存在飞期间的版本竞态 ─────────────
  //
  // 现场：GET V1 → POST 在飞 → 收到一帧 V2（服务端另一笔写）→ 我们的 POST 响应头
  // 仍是 V1（它被受理时盘上确实是 V1）⇒ 无条件采纳响应头会把 V2 盖回 V1，下一次
  // 保存又 409。守卫＝发送前快照 `(canvasVersion, canvasVersionStale)`，响应回来
  // 只有两者都没变才采纳响应头。

  /** 一发的 POST 由测试手动放行（用来精确制造"在飞期间收到帧"）。 */
  function makeInFlightFetch(getVersionFor: (getIndex: number) => string) {
    let getIndex = 0;
    let postCount = 0;
    let resolveFirstSave = (): void => {};
    const firstSaveGate = new Promise<Response>((resolve) => {
      resolveFirstSave = () => {
        resolve(
          new Response(JSON.stringify({ ok: true }), {
            status: 201,
            // 这一发的响应头是"它被受理时"的版本（旧值）。
            headers: { [CANVAS_VERSION_HEADER]: VERSION_A },
          }),
        );
      };
    });
    let signalPostStarted = (): void => {};
    const postStarted = new Promise<void>((resolve) => {
      signalPostStarted = resolve;
    });
    const posts: Array<string | undefined> = [];

    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const method = init?.method ?? "GET";
      if (!String(input).includes(CANVAS_API_PATH)) {
        return new Response("not found", { status: 404 });
      }
      if (method === "GET") {
        const version = getVersionFor(getIndex);
        getIndex += 1;
        return new Response(JSON.stringify(emptyCanvas()), {
          status: 200,
          headers: { [CANVAS_VERSION_HEADER]: version },
        });
      }
      postCount += 1;
      posts.push(headerOf(init, CANVAS_BASE_VERSION_HEADER));
      if (postCount === 1) {
        signalPostStarted();
        return firstSaveGate;
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 201,
        headers: { [CANVAS_VERSION_HEADER]: VERSION_B },
      });
    }) as unknown as typeof fetch;

    return { fetchImpl, posts, postStarted, resolveFirstSave: () => resolveFirstSave() };
  }

  it("★ P1：保存在飞期间收到更新版本 ⇒ 响应头不许把凭证盖回旧的", async () => {
    const server = makeInFlightFetch(() => VERSION_A);
    const client = new CanvasClient({
      baseUrl: "http://x",
      fetchImpl: server.fetchImpl,
      now: () => FIXED_NOW_MS,
    });
    await client.getCanvas();

    const firstSave = client.saveCanvas(emptyCanvas());
    await server.postStarted;
    // 在飞期间：服务端另一笔写完成，帧带来 VERSION_B
    client.adoptCanvasVersion(VERSION_B);
    server.resolveFirstSave();
    await firstSave;

    // 下一发保存必须带帧版本 V2（不是旧响应头 V1）
    await client.saveCanvas(emptyCanvas());
    expect(server.posts).toEqual([VERSION_A, VERSION_B]);
  });

  it("★ P1：保存在飞期间收到无版本帧（标过期）⇒ 响应成功也不许清掉过期位", async () => {
    // 第一发 GET 给 V1；第二发（保存前的刷新）给 V2。
    const server = makeInFlightFetch((getIndex) => (getIndex === 0 ? VERSION_A : VERSION_B));
    const client = new CanvasClient({
      baseUrl: "http://x",
      fetchImpl: server.fetchImpl,
      now: () => FIXED_NOW_MS,
    });
    await client.getCanvas();

    const firstSave = client.saveCanvas(emptyCanvas());
    await server.postStarted;
    // 在飞期间：帧没带 version ⇒ 标记过期（服务端可能已写过）
    client.markCanvasVersionStale();
    server.resolveFirstSave();
    await firstSave;

    // 过期位没被成功响应清掉 ⇒ 下一发保存必须先 GET 刷新，再带 V2 发 POST
    await client.saveCanvas(emptyCanvas());
    expect(server.posts).toEqual([VERSION_A, VERSION_B]);
  });

  it("标记过期之后收到帧版本 ⇒ 采纳它并清掉过期位（下一发保存不白跑刷新）", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 201, body: { ok: true }, headers: { [CANVAS_VERSION_HEADER]: VERSION_B } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    client.markCanvasVersionStale();
    // 帧带来的版本是"服务端当下那一版"——它比一次刷新 GET 更直接，过期位随之作废。
    client.adoptCanvasVersion(VERSION_B);
    await client.saveCanvas(emptyCanvas());

    expect(calls).toHaveLength(2); // GET（载入）＋ POST：没有刷新那一发
    expect(headerOf(calls[1].init, CANVAS_BASE_VERSION_HEADER)).toBe(VERSION_B);
  });

  it("刷新版本失败 ⇒ 保存不发 POST（不带着已知过期的凭证硬发），错误原样抛", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      { status: 500, body: { code: "CANVAS_UNREADABLE", message: "io" } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    client.markCanvasVersionStale();
    await expect(client.saveCanvas(emptyCanvas())).rejects.toMatchObject({
      status: 500,
      code: "CANVAS_UNREADABLE",
    });
    // 只有载入那一发 GET ＋ 刷新那一发 GET；POST 一次都没发。
    expect(calls).toHaveLength(2);
    expect(calls[1].init?.method ?? "GET").toBe("GET");
  });

  it("★ P-258 P2：刷新返回 200 但**没有版本头** ⇒ 按失败处理，不发 POST", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: emptyCanvas(), headers: { [CANVAS_VERSION_HEADER]: VERSION_A } },
      // 契约破裂：200 但没换发凭证——拿旧凭证硬发只会白吃 409。
      { status: 200, body: emptyCanvas() },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl, now: () => FIXED_NOW_MS });

    await client.getCanvas();
    client.markCanvasVersionStale();
    await expect(client.saveCanvas(emptyCanvas())).rejects.toMatchObject({
      status: 200,
    });
    expect(calls).toHaveLength(2);
    expect(calls[1].init?.method ?? "GET").toBe("GET");
  });

  it("getCanvas 也走错误映射（读失败不静默）", async () => {
    const { fetchImpl } = makeFetchMock([
      { status: 500, body: { code: "CANVAS_UNREADABLE", message: "io" } },
    ]);
    const client = new CanvasClient({ baseUrl: "http://x", fetchImpl });

    await expect(client.getCanvas()).rejects.toMatchObject({
      status: 500,
      code: "CANVAS_UNREADABLE",
    });
  });
});
