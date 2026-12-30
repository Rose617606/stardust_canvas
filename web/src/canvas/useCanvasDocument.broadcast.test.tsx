/** ★ 2026-10-17 夜班链 1b「甲」· **收到广播之后那一跳**的牙（派发简报判据 ①／e1 追加判据）。
 *
 * 被测件＝`useCanvasDocument.ts` 的 `realignAfterServerChange()`——`/ws` 收到
 * 「画布变了」帧之后落地的那一跳。判据**只有 1a 那一份**（`hasUnsavedLocalChanges`）：
 *
 * - **本页没有未保存改动** ⇒ 走 `realignFromServer()`（只拉不落盘）；
 * - **有** ⇒ `"skipped"`、**连拉都不拉**（用户的改动优先，等他自己保存撞 409 走 1a 分档）。
 *
 * ## 四条牙（每条都写清"改坏了会怎么红"，#57①）
 *
 * | 牙 | 咬什么 | 改坏了会红成 |
 * |---|---|---|
 * | ① 变了就套上 | 服务端那份与手里这份**不同** ⇒ GET 恰好一发 ＋ 节点真上屏 ＋ 回 `"changed"` | 摘掉 `applyCanvasFile` ⇒ 节点数不涨 |
 * | ② **自触发回环不发生** | 收帧这一跳**只 GET、一次 save 都不发**（`saveCanvas` 调用数恒 0） | 把 `realignFromServer` 换成 `refreshIfChanged`（它开头会 `buildAndEnqueue`＋`flushAsync`）⇒ `saveCanvas` 当场被调 |
 * | ③ 幂等 | 盘上那份与手里这份**一样** ⇒ 回 `"unchanged"`、不套用（同一条帧反复到也不抖） | 去掉结构指纹比较 ⇒ 每次都 `applyCanvasFile`（撤销栈被顶掉、节点对象重排） |
 * | ④ 有未保存改动 ⇒ 按兵不动 | 回 `"skipped"` 且 **GET 一发都不发** | 摘掉 `hasUnsavedLocalChanges` 那一判 ⇒ 立刻多一发 GET（且那一发会把用户的改动冲掉——1a 那档的现场） |
 *
 * ⚠️ **不覆盖面**（照实写）：`CanvasView.tsx` 里那条 `useEffect`（建 socket → `connect()` →
 * 收帧转 `realignAfterServerChange`）**没有专门用例**——本仓单测环境的 WebSocket 是惰性的
 * （`vitest.setup.ts` 的垫片，一个事件都不触发），要驱动它得给 `CanvasView` 开一个注入口，
 * 那是为本条用例加一层产品面。它由**真机双窗**那一遍覆盖（见交付报告 §判据 3）。
 * 本文件钉的是**那一跳本身**（帧到了之后按什么规矩动手）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor, act } from "@testing-library/react";
import { useEffect } from "react";
import { useCanvasDocument, type CanvasDocumentClient, type CanvasDocumentController } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";

/** 手上这份：一张文本卡（与 1a 那件同一形状的文档，够 `toFlowNode` 用）。 */
function canvasWithTextNode(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
    ],
    edges: [],
  };
}

/** 服务端自己写完之后盘上那份：多了一张媒体卡（`POST /api/canvas/media-node` 的产物）。 */
function canvasWithServerCard(): CanvasFile {
  const doc = canvasWithTextNode();
  doc.nodes.push({
    id: "media-1",
    type: "image",
    positions: { workflow: { x: 300, y: 300 } },
    assetId: "a1",
    data: { path: "image/alpha.png", name: "alpha.png" },
  });
  return doc;
}

function makeClient(initial: CanvasFile) {
  let current = initial;
  const getCanvas = vi.fn(async (): Promise<CanvasFile> => structuredClone(current));
  const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
  return {
    client: { getCanvas, saveCanvas } as CanvasDocumentClient,
    getCanvas,
    saveCanvas,
    setServerCanvas: (next: CanvasFile): void => {
      current = next;
    },
  };
}

/** 把 controller 交出来（`useCanvasDocument` 是 hook，只能在组件里跑）。 */
function HookHarness({
  client,
  onController,
}: {
  client: CanvasDocumentClient;
  onController: (controller: CanvasDocumentController) => void;
}) {
  const controller = useCanvasDocument({ client });
  useEffect(() => {
    onController(controller);
  });
  return null;
}

const harness: { controller: CanvasDocumentController | null } = { controller: null };

/** ★ **每次调用都要重取**：`useCanvasDocument` 每渲染回一个新对象，`nodes`/`status`
 *  都是那一份快照——抓住首屏那个对象读，会永远读到 `"idle"`/空表（本件第一版就栽在这）。 */
function current(): CanvasDocumentController {
  if (harness.controller === null) throw new Error("controller 还没挂上");
  return harness.controller;
}

async function mountController(client: CanvasDocumentClient): Promise<void> {
  harness.controller = null;
  render(<HookHarness client={client} onController={(controller) => (harness.controller = controller)} />);
  await waitFor(() => expect(harness.controller).not.toBeNull());
  await current().load();
  await waitFor(() => expect(current().status).toBe("ready"));
}

beforeEach(() => {
  harness.controller = null;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("收到「画布变了」帧之后那一跳（realignAfterServerChange）", () => {
  it("① 服务端那份变了 ⇒ 恰好一发 GET ＋ 套上 ＋ 回 changed", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    expect(current().nodes.map((node) => node.id)).toEqual(["t1"]);

    fake.getCanvas.mockClear();
    fake.setServerCanvas(canvasWithServerCard()); // 服务端自己写完了

    await expect(current().realignAfterServerChange()).resolves.toBe("changed");

    expect(fake.getCanvas).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1"]),
    );
  });

  it("② ★ 自触发回环不发生：收帧这一跳**只 GET，一次 save 都不发**（含「手里那份已分叉」那一档）", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.saveCanvas.mockClear();
    fake.getCanvas.mockClear(); // 上面那一发是首屏 load 的

    // ★★ 先把"手里那份与落盘基线已经分叉"造出来——**这是本条的承重前提**，不能省：
    // React Flow 量到尺寸之后会回写 `size`（`onNodesChange` 的 `dimensions` 支），
    // 而那一支**不调 `scheduleSave()`**（1a 的承重前提，见该支的注释）⇒
    // 此刻 `hasUnsavedLocalChanges()` 仍为 **false**，但内存里那份与基线已经不同。
    // 少了这一格，本条与 `refreshIfChanged` 那种"先落盘再拉"的实现**分不开**：
    // 基线一致时队列按内容哈希去重（noop、不出网），两种实现在这个用例里都绿
    // ——2026-10-17 本岗实测（把实现换成 `refreshIfChanged`：不加这一格 5 例全过，
    // 加了这一格当场红）。真机上的"分叉"就是这一格（记录-16 那条链的前提）。
    current().onNodesChange([
      { type: "dimensions", id: "t1", dimensions: { width: 160, height: 80 }, resizing: false },
    ]);
    expect(current().status).toBe("ready"); // 分叉归分叉，判据仍是"没有未保存改动"

    // 连收三帧（真机上就是服务端连写三笔）：GET 三发、save 恒 0。
    fake.setServerCanvas(canvasWithServerCard());
    await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    await expect(current().realignAfterServerChange()).resolves.toBe("unchanged");
    await expect(current().realignAfterServerChange()).resolves.toBe("unchanged");

    expect(fake.saveCanvas).not.toHaveBeenCalled();
    expect(fake.getCanvas).toHaveBeenCalledTimes(3);
  });

  it("③ 幂等：盘上那份与手里这份一样 ⇒ 回 unchanged、不套用、不 save", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    const before = current().nodes;
    fake.getCanvas.mockClear(); // 上面那一发是首屏 load 的，不算"收帧之后的拉"


    await expect(current().realignAfterServerChange()).resolves.toBe("unchanged");

    // ★ 节点数组对象**引用不变**：证明没进 `applyCanvasFile`（它每次都会重造数组）。
    expect(current().nodes).toBe(before);
    expect(fake.saveCanvas).not.toHaveBeenCalled();
  });

  it("④ 有未保存的本地改动 ⇒ 回 skipped、**连拉都不拉**（用户的改动优先）", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();

    // 本地动一下（走真漏斗：`updateNodeData` ⇒ `applyNodesLocally` ⇒ `scheduleSave`）
    expect(current().updateNodeData("t1", { name: "改了" })).toBe(true);

    fake.setServerCanvas(canvasWithServerCard());
    await expect(current().realignAfterServerChange()).resolves.toBe("skipped");
    expect(fake.getCanvas).not.toHaveBeenCalled();

    // 本地那一份**还在**（没有被服务端版冲掉）。走 waitFor：`current()` 读的是
    // **最近一次渲染**交出来的那份快照，本地那一笔要等 React 回灌一次才看得见。
    await waitFor(() =>
      expect(current().nodes.map((node) => node.data?.name)).toEqual(["改了"]),
    );
  });

  it("④′ 再动一笔仍然是 skipped——判据是「有没有未落盘」，不是「动没动过」", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear(); // 上面那一发是首屏 load 的

    current().updateNodeData("t1", { name: "第一笔" });
    await expect(current().realignAfterServerChange()).resolves.toBe("skipped");

    // 第二笔仍然压在防抖窗里 ⇒ 仍然按兵不动（两笔都还没落盘）。
    current().updateNodeData("t1", { name: "第二笔" });
    await expect(current().realignAfterServerChange()).resolves.toBe("skipped");
    expect(fake.getCanvas).not.toHaveBeenCalled();
  });
});

/** ★ S1／P-28（2026-10-19）：广播帧与**本地用户动作/本地改动**的先后。
 *
 * ## 为什么要有这一组（e1 见证的读数 → 回源后的真实机制）
 *
 * e1 的读数是"帧先于提交（frameAt < commitAt）＋ Ctrl+Z 后节点仍在 DOM"。回源复核
 * 发现那两次红是**跑测窗口内开发线在动树**：Vite 对非 HMR-able 文件发全页 reload
 * （`11:13:03 [vite] page reload p94-harness.html`，与建卡同一秒）——页面重挂载、
 * 撤销栈（纯内存）清零，随后页面重新载入含新卡的服务端版 ⇒ Ctrl+Z 无事可做。
 * 那是**dev-server 假红**，不是产品时序缺陷。但接缝本身的两条不变量仍然值得钉死：
 *
 * 1. **动作窗口内的帧按兵不动**（窗口结束才补发）——这是 `0ec28f80` 的第一修；
 * 2. **帧的重取在飞时，本地动了一笔 ⇒ 这一发不套用**——这是原注释里登记的
 *    "残留竞态"的另一半：`0ec28f80` 只补了动作窗口，**没有**补本地改动这一半。
 *    真机形态：窗口结束补发的那一发 GET（本地往返毫秒级，负载下可拉长）在飞时，
 *    用户按了 Ctrl+Z／拖了一下——那一发回来把服务端版整套上，用户的动作被冲掉。
 */
describe("★ S1/P-28：帧 × 本地动作的先后（动作窗口／在飞重取）", () => {
  it("⑤ 重取在飞时本地动了一笔 ⇒ 回 skipped、本地那一笔不丢", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();

    // 让收帧那一发的 GET 卡在飞行中（真机＝一次本地往返；负载下会变长）。
    let resolveGet!: (file: CanvasFile) => void;
    fake.getCanvas.mockImplementationOnce(
      () =>
        new Promise<CanvasFile>((resolve) => {
          resolveGet = resolve;
        }),
    );

    fake.setServerCanvas(canvasWithServerCard());
    // 发起时没有未保存改动 ⇒ 第一判据放行（真正要咬的是"在飞这一小段里动了手"）。
    const realign = current().realignAfterServerChange();

    // 在飞这一小段里用户动了一笔（真漏斗：`updateNodeData` ⇒ `scheduleSave`）。
    expect(current().updateNodeData("t1", { name: "刚改的" })).toBe(true);

    resolveGet(canvasWithServerCard());
    await expect(realign).resolves.toBe("skipped");

    // 本地那一笔还在（服务端版没有套上来）。
    await waitFor(() =>
      expect(current().nodes.map((node) => node.data?.name)).toEqual(["刚改的"]),
    );
    // 也不能把服务端版登记成"已落盘基线"——否则下一发真保存会被判 noop、本地改动永远上不去。
    expect(fake.saveCanvas.mock.calls.length).toBeLessThanOrEqual(1);
  });

  it("⑥ 动作窗口内的帧：不拉不套；窗口结束才补发一发（动作自己的拉取说了算）", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();

    current().beginUserAction();
    fake.setServerCanvas(canvasWithServerCard());

    // 帧到（服务端写盘 → 广播先于回执）：窗口内 ⇒ 按兵不动、连拉都不拉。
    await expect(current().realignAfterServerChange()).resolves.toBe("skipped");
    expect(fake.getCanvas).not.toHaveBeenCalled();
    expect(current().nodes.map((node) => node.id)).toEqual(["t1"]);

    // 动作自己的只拉不落盘重读（D-13）——这一发才把新卡套上。
    await expect(current().pullForUserAction()).resolves.toBe(true);

    // 提交进撤销栈（带动作基线），关窗 ⇒ 补发一发重对齐（服务端版与手里这份相同 ⇒ unchanged）。
    current().commitUserAction();
    current().endUserAction();
    await waitFor(() => expect(fake.getCanvas).toHaveBeenCalledTimes(2)); // pull ＋ 补发
  });

  it("⑦ P-28 末跳：帧在窗口内到达时，提交仍进撤销栈（undo 能把新卡撤掉）", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();

    current().beginUserAction();
    fake.setServerCanvas(canvasWithServerCard());
    await expect(current().realignAfterServerChange()).resolves.toBe("skipped"); // 帧先到，被按下
    await expect(current().pullForUserAction()).resolves.toBe(true); // 动作自己的重读
    current().commitUserAction(); // 带动作基线提交
    current().endUserAction();

    // ★ 这一格就是 spec 的末跳：撤销栈里必须有"建卡前"那一条。
    expect(current().undo()).toBe("applied");
    await waitFor(() => expect(current().nodes.map((node) => node.id)).toEqual(["t1"]));
  });
});

/** ★ S2（2026-10-19）：**旧快照晚到**的牙（派发判据：旧 GET 响应不许覆盖更新的状态）。
 *
 * 现场（`seam-ws-order-idempotency.spec.ts` S2）：帧触发的第一发 GET 被网络/持锁拖慢，
 * 第二发帧的 GET 先回来并把 A+B 套上；随后旧体（只有 A）晚到。没有代次闸时
 * `fetchAndApplyServerCanvas` 的签名比较会把"旧≠当前"当成"变了"⇒ 套上 ⇒ **B 从页面消失**
 *（盘上还在）。修法＝每发 GET 领一个递增代次，回来时已不是最新一发就丢弃、回 `"skipped"`。
 *
 * ## 改坏了会怎么红
 * - 去掉代次判断 ⇒ 本用例最后一步 `nodes` 从 `["t1","media-1"]` 退回 `["t1"]`；
 * - 把代次判断挪到 `applyCanvasFile` 之后 ⇒ 同上（旧体已经套上）。
 */
describe("★ S2：拉取代次——旧响应晚到不许覆盖新状态", () => {
  it("第一发 GET 被拖慢、第二发先套上 ⇒ 旧体晚到回 skipped，更新状态保留", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear(); // 首屏 load 那一发不算

    // 旧快照的体＝调用那一刻盘上的内容（只有 t1）——与 spec 的 `route.fetch()` 同义。
    const staleBody = canvasWithTextNode();
    let resolveFirst!: (file: CanvasFile) => void;
    fake.getCanvas.mockImplementationOnce(
      () =>
        new Promise<CanvasFile>((resolve) => {
          resolveFirst = resolve;
        }),
    );

    // 第一发帧的 GET：在飞（真机＝被网络/持锁拖慢）。
    const firstFetch = current().realignAfterServerChange();

    // 第二发帧：服务端已经又写了一笔（t1 + media-1）；这一发 GET 正常放行并套上。
    fake.setServerCanvas(canvasWithServerCard());
    await expect(current().realignAfterServerChange()).resolves.toBe("changed");
    await waitFor(() =>
      expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1"]),
    );

    // 旧体晚到：必须丢弃（skipped），不许 apply——否则 media-1 会被这张旧图抹掉。
    resolveFirst(staleBody);
    await expect(firstFetch).resolves.toBe("skipped");
    await waitFor(() =>
      expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1"]),
    );

    // 闸不误伤后续拉取：盘上那份与手里这份相同 ⇒ unchanged（仍然不套用）。
    await expect(current().realignAfterServerChange()).resolves.toBe("unchanged");
  });
});

/** ★ ②（2026-10-19 控制者追单）：`load()` / `refreshIfChanged()` 也纳入**同一代次序列**。
 *
 * 此前只有 `fetchAndApplyServerCanvas`（广播/409 重取那条路）领代次；`load()`（首屏/重试/
 * 建卡重读）与 `refreshIfChanged()`（盯画布）自己的 GET 是裸的——先发后到时，晚到的旧体
 * 照样 `applyCanvasFile`，会把更新的状态顶回去。修法＝三个口共用 `fetchGenerationRef`
 * 这一个递增序列，回来时不是最新一发 ⇒ 丢弃。
 *
 * 每条用例都钉两格：**新响应正常应用**（闸不误伤）＋**旧响应晚到被丢弃**（闸有牙）。
 */
/** ★ S2/S3 后续复核残余①（2026-10-19 复核追单）：**过期 `load()` 收口出的"假就绪"窗口**。
 *
 * 现场（派单原话的那一串）：
 * 1. `load()` 先发出（`status="loading"`；领代次 g1）；
 * 2. 广播触发更新那一发 `realignAfterServerChange()`（领**更大**代次 g2）——它只
 *    `applyCanvasFile`、**一个 status 字段都不碰**；
 * 3. 过期 `load()` 的成功体先回来：代次闸（`isLatestServerFetch`）判它过期 ⇒ 不许 apply，
 *    但为了不让 status 死在 loading，**把 loading 收口成 `ready`**；
 * 4. 更新那一发随后**失败**：`realignFromServer` 只 `console.error` ＋ 回 `"failed"`，
 *    status 仍然不动。
 *
 * ⇒ 页面停在 **`ready` ＋ 旧内容**：UI 看起来"已就绪"，而它恰好是没能追平广播的那一版。
 * 本条的判据就是**如实钉住这一格**（不是期望的理想行为；产品今天如此，改产品不归测试线）：
 * ① status 是 `ready`、error 仍为 `null`；② 内容停在旧的那一份；
 * ③ 过期体里的新卡**不许**被套上（代次闸照旧有牙）。
 *
 * ## 改坏了会怎么红
 * - 去掉过期 load 的"收口 ready"分支 ⇒ status 永远停在 `loading`（第 1 条断言红）；
 * - 把代次闸挪到 apply 之后 ⇒ 过期体里的 media-1 上屏（第 3 条断言红）。
 */
describe("★ S2/S3 残余①：过期 load 的假就绪窗口（更新那一发失败）", () => {
  it("过期 load 成功收口 ready ＋ 更新那一发失败 ⇒ ready＋旧内容；过期体的新卡不套用", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear(); // 首屏 load 那一发不算
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    // 过期那一发 load：体里带 media-1（相对"我们要追平的那一版"是**新卡**，
    // 但它这一发是**先发出**的旧快照）。挂起，等更新那一发先领到更大代次。
    let resolveStaleLoad!: (file: CanvasFile) => void;
    fake.getCanvas.mockImplementationOnce(
      () => new Promise<CanvasFile>((resolve) => { resolveStaleLoad = resolve; }),
    );
    const staleLoad = current().load();
    await waitFor(() => expect(current().status).toBe("loading"));

    // 更新那一发（广播 realign）：领更大代次、也挂起——它的失败要晚于旧 load 的收口。
    let rejectRealign!: (error: Error) => void;
    fake.getCanvas.mockImplementationOnce(
      () => new Promise<CanvasFile>((_resolve, reject) => { rejectRealign = reject; }),
    );
    const realign = current().realignAfterServerChange();

    // 3) 过期 load 的成功体先回来：代次闸丢弃它，但把 loading 收口到 ready。
    await act(async () => {
      resolveStaleLoad(canvasWithServerCard());
      await staleLoad;
    });
    expect(current().status).toBe("ready");
    // 过期体没套上：手上仍是旧内容（只有 t1），media-1 不许出现。
    expect(current().nodes.map((node) => node.id)).toEqual(["t1"]);

    // 4) 更新那一发晚一步失败：只留痕、不改 status —— 页面就是 ready＋旧内容。
    rejectRealign(new Error("广播重取失败"));
    await expect(realign).resolves.toBe("failed");
    expect(current().status).toBe("ready");
    expect(current().error).toBeNull();
    expect(current().nodes.map((node) => node.id)).toEqual(["t1"]);
    // 不许静默失败（工程底线第 7 条）：这一发失败必须留痕。
    expect(consoleError).toHaveBeenCalled();
  });
});

/** ★ 4-A（2026-10-21）：**脏页面上的生成增量回填**。
 *
 * 现场：服务端生成完成（新卡 + 血缘边 + 占位卡状态）时页面正压着一笔未保存改动。
 * 改动前的 `realignAfterServerChange` 直接回 `"skipped"`（P-112 的既定行为）⇒ 生成结果
 * 永远不上屏，直到用户保存/重载。本条钉的新契约（`applyIncremental` 的对位）：
 *
 * - 带桶的帧**不给用户改动让路**：新增节点/边与状态更新就地合并，本地草稿一格不动；
 * - 合并**不建撤销条目**（`serverSetState`），也不触发保存（不产生自触发回环）；
 * - 序号单调：过期帧（`sequence <= 已见最大值`）丢弃——通知在服务端锁外发出，可能乱序。
 *
 * ## 改坏了会怎么红
 * - 把带桶的帧仍走 `realignAfterServerChange` ⇒ 脏页面回 `"skipped"`、media-1 不上屏（①）；
 * - 合并后顺手 `scheduleSave` ⇒ `saveCanvas` 被调（①的"不发保存"断言）；
 * - 合并走 `applyCanvasFile`（整份换）⇒ 本地草稿被服务端那份冲掉（①的名字断言）；
 * - 合并顺手 `commitHistory` ⇒ 撤销先撤掉合并、再撤本地编辑（①的 undo 名字断言）；
 * - 去掉序号闸 ⇒ ②里旧帧把新状态顶回去（status 退回 generating）。
 */

function mediaNodeEntry(nodeId = "media-1", assetId = "a1") {
  return {
    id: nodeId,
    type: "image" as const,
    positions: { workflow: { x: 300, y: 300 } },
    assetId,
    data: { path: "image/alpha.png", name: "alpha.png" },
  };
}

function placeholderEntry(nodeId = "ph1", status = "error") {
  return {
    id: nodeId,
    type: "placeholder" as const,
    positions: { workflow: { x: 40, y: 60 } },
    data: { status, model_id: "h3_t2v" },
  };
}

function derivationEdge(source = "t1", target = "media-1") {
  return {
    id: `${source}->${target}`,
    source,
    target,
    type: "derivation",
    data: { time: "2026-10-21T00:00:00Z" },
  };
}

describe("★ 4-A：脏页面上的生成增量回填（applyServerCanvasUpdate）", () => {
  it("① 脏页面＋生成完成 ⇒ 新节点/新边/新状态上屏；本地草稿不丢；不发 GET、不建撤销条目", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);

    // 本地草稿（走真漏斗：`updateNodeData` ⇒ scheduleSave；这一笔会进撤销栈）。
    expect(current().updateNodeData("t1", { name: "本地草稿" })).toBe(true);
    fake.getCanvas.mockClear();
    fake.saveCanvas.mockClear();
    await waitFor(() => expect(current().canUndo).toBe(true));

    await expect(
      current().applyServerCanvasUpdate({
        sequence: 5,
        addedNodes: [mediaNodeEntry()],
        addedEdges: [derivationEdge()],
        updatedNodes: [placeholderEntry("ph1", "error")],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("changed");

    // 收帧这一跳自己**不重取、不落盘**（自触发回环不发生）——在 `waitFor` 之前断言：
    // 上面那笔本地编辑自己的 80ms 防抖保存仍会照常发生，那是用户的路、不是合并触发的。
    expect(fake.getCanvas).not.toHaveBeenCalled();
    expect(fake.saveCanvas).not.toHaveBeenCalled();

    await waitFor(() =>
      expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1", "ph1"]),
    );
    // 本地草稿原样保留（服务端版没有把 t1 冲掉）。
    expect(current().nodes.find((node) => node.id === "t1")?.data?.name).toBe("本地草稿");
    // 生成状态可见。
    expect(current().nodes.find((node) => node.id === "ph1")?.data?.status).toBe("error");
    // 新边可见。
    expect(current().edges.map((edge) => edge.id)).toEqual(["t1->media-1"]);

    // ★ 不建撤销条目：这一手撤销退到"本地编辑之前"（名字回到甲、没有 media-1）。
    //   若合并顺手 commit，撤销会先退成"本地编辑后、合并前"（名字仍是本地草稿）。
    expect(current().undo()).toBe("applied");
    await waitFor(() => expect(current().nodes.find((node) => node.id === "t1")?.data?.name).toBe("甲"));
  });

  it("② 序号闸：旧帧（sequence 更小）晚到 ⇒ 丢弃，新状态不被顶回去", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    // 脏页面才会走"就地合并"那一档（干净页面按老路整份重取）。
    current().updateNodeData("t1", { name: "草稿" });

    await expect(
      current().applyServerCanvasUpdate({
        sequence: 9,
        addedNodes: [],
        addedEdges: [],
        updatedNodes: [placeholderEntry("ph1", "error")],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("changed");
    await waitFor(() =>
      expect(current().nodes.find((node) => node.id === "ph1")?.data?.status).toBe("error"),
    );

    // 旧帧（服务端锁外通知交错的现场）：同一节点退回 generating。
    await expect(
      current().applyServerCanvasUpdate({
        sequence: 8,
        addedNodes: [],
        addedEdges: [],
        updatedNodes: [placeholderEntry("ph1", "generating")],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("skipped");
    expect(current().nodes.find((node) => node.id === "ph1")?.data?.status).toBe("error");
  });

  it("③ 非生成帧（无桶）仍走原路径：脏页面 skipped（连拉都不拉）", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    current().updateNodeData("t1", { name: "改了" });
    fake.getCanvas.mockClear();

    // 无桶 ⇒ 老的 `realignAfterServerChange` 判据（脏 ⇒ 不拉）。
    await expect(current().applyServerCanvasUpdate(null)).resolves.toBe("skipped");
    expect(fake.getCanvas).not.toHaveBeenCalled();
  });

  it("③′ 非生成帧（无桶）仍走原路径：干净页面整份重取并套上", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();
    fake.setServerCanvas(canvasWithServerCard());
    await expect(current().applyServerCanvasUpdate(null)).resolves.toBe("changed");
    expect(fake.getCanvas).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1"]));
  });

  it("④ 干净页面收到带桶的帧：仍走整份重取（行为不变，不拿局部桶去赌一份可能陈旧的全量）", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();
    fake.saveCanvas.mockClear();
    fake.setServerCanvas(canvasWithServerCard()); // 服务端真写完了（GET 会带回它）

    await expect(
      current().applyServerCanvasUpdate({
        sequence: 1,
        addedNodes: [mediaNodeEntry()],
        addedEdges: [derivationEdge()],
        updatedNodes: [],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("changed");

    // 干净页面的语义不变：一发 GET、整份套上（不按桶就地合并）。
    expect(fake.getCanvas).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1"]));
    expect(fake.saveCanvas).not.toHaveBeenCalled();
  });

  it("⑥ 回执写入触发的帧（无桶）⇒ 脏页面按兵不动，草稿一格不动", async () => {
    // 交叉提醒（回执写岗）：`generationTaskReceipt` 落盘经同一写漏斗会触发一帧广播。
    // 服务端判定"不是生成证据"（状态没变）⇒ 帧退化成 `{type, origin}`（无桶）。
    // 这里钉接收侧：这一帧**不许**让脏页面做任何合并，草稿必须原样在。
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    expect(current().updateNodeData("t1", { name: "回执到达时还没保存的草稿" })).toBe(true);
    fake.getCanvas.mockClear();
    fake.saveCanvas.mockClear();

    await expect(current().applyServerCanvasUpdate(null)).resolves.toBe("skipped");

    // 这一跳按兵不动：不拉、也不会有合并落盘（本地那笔自己的防抖保存是另一条路）。
    expect(fake.getCanvas).not.toHaveBeenCalled();
    expect(fake.saveCanvas).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(current().nodes.find((node) => node.id === "t1")?.data?.name).toBe(
        "回执到达时还没保存的草稿",
      ),
    );
    expect(current().nodes.map((node) => node.id)).toEqual(["t1"]);
  });

  it("⑦ 状态更新只并服务端真改过的 data 键：本地 prompt/params/位置草稿一格不动", async () => {
    const initial: CanvasFile = {
      version: 1,
      mode: "workflow",
      nodes: [
        {
          id: "ph1",
          type: "placeholder",
          positions: { workflow: { x: 40, y: 60 } },
          data: {
            status: "generating",
            prompt: "服务端旧提示词",
            params: { seconds: 5 },
            popoverDraft: { prompt: "弹层里没提交的草稿" },
          },
        },
      ],
      edges: [],
    };
    const fake = makeClient(initial);
    await mountController(fake.client);

    // 本地未保存改动：提示词/参数改了、卡也拖了一下（拖动只有松手才进保存）。
    current().updateNodeData("ph1", { prompt: "本地新提示词", params: { seconds: 10 } });
    current().onNodesChange([
      { type: "position", id: "ph1", position: { x: 999, y: 888 }, dragging: false },
    ]);

    await expect(
      current().applyServerCanvasUpdate({
        sequence: 3,
        addedNodes: [],
        addedEdges: [],
        updatedNodes: [
          {
            id: "ph1",
            type: "placeholder",
            positions: { workflow: { x: 40, y: 60 } },
            data: {
              status: "error",
              prompt: "服务端旧提示词",
              params: { seconds: 5 },
              popoverDraft: { prompt: "服务端不该有的值" },
            },
          },
        ],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("changed");

    await waitFor(() =>
      expect(current().nodes.find((entry) => entry.id === "ph1")?.data?.status).toBe("error"),
    );
    const node = current().nodes.find((entry) => entry.id === "ph1");
    // 服务端真改了的那一格：状态上屏。
    expect(node?.data?.status).toBe("error");
    // 服务端没碰的键：本地未保存值保留（提示词/参数）。
    expect(node?.data?.prompt).toBe("本地新提示词");
    expect(node?.data?.params).toEqual({ seconds: 10 });
    // 弹层草稿恒本地（mergeServerNodeDataPreservingPopoverDraft 的契约）。
    expect(node?.data?.popoverDraft).toEqual({ prompt: "弹层里没提交的草稿" });
    // 未保存的拖动位置不被状态帧带回服务端旧坐标。
    expect(node?.position).toEqual({ x: 999, y: 888 });
  });

  it("⑤ 用户动作窗口内的带桶帧：与广播同一处置——按兵不动、记一笔待补", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();

    current().beginUserAction();
    await expect(
      current().applyServerCanvasUpdate({
        sequence: 2,
        addedNodes: [mediaNodeEntry()],
        addedEdges: [derivationEdge()],
        updatedNodes: [],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("skipped");
    expect(current().nodes.map((node) => node.id)).toEqual(["t1"]);

    // 窗口结束 ⇒ 补发一发重对齐（老路径，拉最新）。
    fake.setServerCanvas(canvasWithServerCard());
    current().endUserAction();
    await waitFor(() => expect(fake.getCanvas).toHaveBeenCalledTimes(1));
  });
});

/** ★ P-253（2026-10-25，2c 红件）：**只有 addedEdges、端点节点不在 UI** 的增量帧。
 *
 * d8 现场（Electron 候选）：生成成功后 UI 画布保存连续三次 409；盘上 `canvas.json`
 * 有任务卡节点 `5f9969cb…` 与 derivation 边 `5f9969cb… -> 75cc74b1…`，而 UI 保存
 * 载荷 14 节点里没有该卡、却留着那条边 ⇒ 悬空边；reload 拉全量后同一保存 201。
 * 夹具形状取自 E66-P253 取证记录（2026-10-25，不入本仓） 的
 * `ui-save-payload.json`（14 节点/7 边）与 `canvas-on-disk.json`（15/7，重载后版），
 * 本组只截取相关三节点＋一条边，id/字段逐字。
 *
 * 读码结论（与 e1 的线索一致）：`service.py::_canvas_change_set` 按
 * `_cached → disk` 的 id 差算桶；任务卡节点在更早一次 `notify=False` 的写里已落盘
 * 到 `_cached`，随后 derivation 边落盘并广播 ⇒ 桶里**只有 addedEdges**。
 * `applyServerCanvasUpdate` 对 addedEdges 不做端点存在性防护 ⇒ 边进了 UI/下一次
 * 保存载荷，源卡没进来。
 *
 * 本组**只钉悬空边这一种**：e1 已核对 3 份 14 节点载荷都只有 `dangling-edge-endpoint`；
 * 2 份 15 节点载荷未抓到同错误码，不并入本组。
 *
 * 两条牙（按可观察契约写，不指定修法）：
 * - ① 合并后 UI 不得出现悬空边，端点节点必须补上（不能靠丢边糊过去）；
 * - ② 合并后的下一次保存载荷每条边两端都在 nodes 里，节点与边都在。
 *
 * ⚠️ 不覆盖面（照实写）：不钉"本地未保存草稿必须原样保留"——e1 给的可接受修法
 * 包含"整份重拉"，草稿去留由控制者拍；本组只钉悬空边与两端存在。
 */
describe("★ P-253：只有 addedEdges、端点节点不在 UI（d8 现场）", () => {
  /** d8 盘上任务卡节点（`canvas-on-disk.json` 逐字，仅截取本组用到的字段）。 */
  const TASK_CARD_ID = "5f9969cb-a213-4cbc-b7c4-7fc638086aab";
  /** derivation 边的靶节点（盘上与 UI 都有的既有图片卡）。 */
  const TARGET_ID = "75cc74b1-813c-4d56-8f9a-d023140b0d1a";
  /** 本页本地草稿所在的既有卡（d8 UI 载荷里 prompt 被改过的那一类）。 */
  const SOURCE_ID = "44513a33-eba0-401a-9b49-19152b59987b";
  const DERIVATION_EDGE_ID = `${TASK_CARD_ID}->${TARGET_ID}`;

  /** UI 手里那份（脏页之前）：盘上 15 节点里去掉任务卡与那条边后的形状。 */
  function canvasBeforeTaskCard(): CanvasFile {
    return {
      version: 1,
      mode: "workflow",
      nodes: [
        {
          id: SOURCE_ID,
          type: "image",
          positions: { workflow: { x: 100, y: 100 } },
          size: { width: 350, height: 350 },
          isEmpty: true,
          data: {
            model_id: "flux3_klein_t2i",
            backend: "comfyui",
            prompt: "B success path 1792895283 red apple on white table",
            aspectRatio: "1:1",
          },
        },
        {
          id: TARGET_ID,
          type: "image",
          positions: { workflow: { x: 1000, y: 1100 } },
          size: { width: 700, height: 474 },
          assetId: "cdcb72c6-d69f-43b6-b232-d500c93cea34",
          data: {
            name: "flux3_klein_t2i_00004_.png",
            path: "output_files/comfyui/27d0cd91-d1c4-485c-ae5d-7cb2dade4d92/7582273eb90b/flux3_klein_t2i_00004_.png",
          },
        },
      ],
      edges: [],
    };
  }

  /** 任务卡节点本体（`canvas-on-disk.json` 的 `5f9969cb…` 逐字段）。 */
  function taskCardNode(): CanvasFile["nodes"][number] {
    return {
      id: TASK_CARD_ID,
      type: "image",
      positions: { workflow: { x: 100, y: 100 } },
      size: { width: 350, height: 350 },
      isEmpty: true,
      data: {
        model_id: "flux3_klein_t2i",
        backend: "comfyui",
        prompt: "UI P232 fresh 1792926100 a green pear on a blue ceramic plate, soft daylight",
        aspectRatio: "1:1",
      },
    };
  }

  /** 任务卡 → 产物卡的 derivation 边（`canvas-on-disk.json` 逐字段）。 */
  function derivationEdge(): CanvasFile["edges"][number] {
    return {
      id: DERIVATION_EDGE_ID,
      source: TASK_CARD_ID,
      target: TARGET_ID,
      type: "derivation",
      data: { time: "2026-10-25T02:56:25.003Z" },
    };
  }

  /** 服务端盘上那份（任务卡与边都已落盘）——若实现选择"整份重拉"，GET 会带回它。 */
  function canvasOnDisk(): CanvasFile {
    const doc = canvasBeforeTaskCard();
    return {
      ...doc,
      nodes: [...doc.nodes, taskCardNode()],
      edges: [derivationEdge()],
    };
  }

  /** 本组的公共现场：脏页面 ＋ 一帧只带 addedEdges 的增量。 */
  async function setupDirtyPageWithEdgesOnlyBucket(): Promise<{
    fake: ReturnType<typeof makeClient>;
  }> {
    const fake = makeClient(canvasBeforeTaskCard());
    await mountController(fake.client);

    // 脏页面（4-A 增量只对脏页生效）：本地改提示词 ⇒ 防抖保存还压着。
    expect(
      current().updateNodeData(SOURCE_ID, {
        prompt: "P232 save probe3 1792927000 red apple on a steel tray",
      }),
    ).toBe(true);

    // 服务端此时盘上已有任务卡＋边（更早一次 notify=False 的写留下的）。
    fake.setServerCanvas(canvasOnDisk());

    await expect(
      current().applyServerCanvasUpdate({
        sequence: 42,
        // ★ d8 的桶形：节点在更早的写里已进 _cached，这一帧只广播新增的 derivation 边。
        addedNodes: [],
        addedEdges: [derivationEdge()],
        updatedNodes: [],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("changed");
    return { fake };
  }

  it("① 合并后 UI 不得出现悬空边，端点节点必须补上", async () => {
    await setupDirtyPageWithEdgesOnlyBucket();
    // 合并走 setNodes/setEdges；读 controller 快照前先把这一轮 React 更新冲干净
    // （否则读到的是合并前的旧快照，断言会"假过"）。
    await act(async () => {});

    const nodeIds = new Set(current().nodes.map((node) => node.id));
    const danglingEdgeIds = current()
      .edges.filter((edge) => !nodeIds.has(edge.source) || !nodeIds.has(edge.target))
      .map((edge) => edge.id);

    // 当前树的红句：边并进来了，源卡没有 ⇒ [DERIVATION_EDGE_ID]。
    expect(
      danglingEdgeIds,
      "P-253：增量合并后 UI 出现悬空边（边在、端点节点不在）",
    ).toEqual([]);
    // 修法若是"把边丢掉"也要红：d8 要求节点与边都在，不许用丢边糊过去。
    expect(
      nodeIds.has(TASK_CARD_ID),
      `P-253：端点节点 ${TASK_CARD_ID} 未被补进 UI`,
    ).toBe(true);
    expect(current().edges.map((edge) => edge.id)).toContain(DERIVATION_EDGE_ID);
  });

  it("② 合并后的下一次保存载荷不得带悬空边，节点与边都在", async () => {
    const { fake } = await setupDirtyPageWithEdgesOnlyBucket();

    // 脏页面那笔本地编辑自己的防抖保存——就是 d8 里被 409 拒掉的那一发。
    await waitFor(() => expect(fake.saveCanvas).toHaveBeenCalled(), { timeout: 5_000 });
    const [payload] = fake.saveCanvas.mock.calls[0] as unknown as [CanvasFile];
    const payloadNodeIds = new Set(payload.nodes.map((node) => node.id));
    const payloadDanglingEdgeIds = payload.edges
      .filter((edge) => !payloadNodeIds.has(edge.source) || !payloadNodeIds.has(edge.target))
      .map((edge) => edge.id);

    // 当前树的红句：保存载荷里边在、源卡不在 ⇒ [DERIVATION_EDGE_ID]（409 的直接形状）。
    expect(
      payloadDanglingEdgeIds,
      "P-253：保存载荷出现悬空边（服务端 CANVAS_INVALID_SAVE_REJECTED 的直接形状）",
    ).toEqual([]);
    expect(payloadNodeIds.has(TASK_CARD_ID), `P-253：保存载荷缺端点节点 ${TASK_CARD_ID}`).toBe(
      true,
    );
    expect(payload.edges.map((edge) => edge.id)).toContain(DERIVATION_EDGE_ID);
  });

  it("③ 补端点 GET 失败 ⇒ 该边不并、同批其它桶照常、console.error 留痕（G1）", async () => {
    const fake = makeClient(canvasBeforeTaskCard());
    await mountController(fake.client);

    // 脏页面：与 ①② 同一现场（防抖保存压着）。
    expect(
      current().updateNodeData(SOURCE_ID, {
        prompt: "P232 save probe3 1792927000 red apple on a steel tray",
      }),
    ).toBe(true);

    // 补端点那一发全量 GET 失败（网络/服务端不可用的那一档）。
    fake.getCanvas.mockClear();
    fake.getCanvas.mockRejectedValueOnce(new Error("P-253 G1：补端点 GET 失败"));
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    await expect(
      current().applyServerCanvasUpdate({
        sequence: 43,
        addedNodes: [],
        addedEdges: [derivationEdge()],
        // 同一批里还有一条不依赖缺失端点的更新：它必须照常合并（不许整帧丢掉）。
        updatedNodes: [
          {
            id: TARGET_ID,
            type: "image",
            positions: { workflow: { x: 1000, y: 1100 } },
            size: { width: 700, height: 474 },
            assetId: "cdcb72c6-d69f-43b6-b232-d500c93cea34",
            data: {
              name: "flux3_klein_t2i_00004_.png",
              path: "output_files/comfyui/27d0cd91-d1c4-485c-ae5d-7cb2dade4d92/7582273eb90b/flux3_klein_t2i_00004_.png",
              serverG1Marker: "merged-without-endpoint",
            },
          },
        ],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("changed");
    await act(async () => {});

    // 前提：这一帧确实走了"补端点"那一发（否则下面的断言测不到失败支）。
    expect(fake.getCanvas).toHaveBeenCalledTimes(1);

    // ① 那条边不并；UI 里没有任何悬空边。
    const nodeIds = new Set(current().nodes.map((node) => node.id));
    const danglingEdgeIds = current()
      .edges.filter((edge) => !nodeIds.has(edge.source) || !nodeIds.has(edge.target))
      .map((edge) => edge.id);
    expect(current().edges.map((edge) => edge.id)).not.toContain(DERIVATION_EDGE_ID);
    expect(danglingEdgeIds, "P-253/G1：补端点失败后 UI 仍出现悬空边").toEqual([]);

    // ② 失败留痕：console.error 的原始文案里必须有 "endpoint"（实现两条留痕都带这个词）。
    const loggedEndpointFailure = consoleError.mock.calls.some((args) =>
      args.map(String).join(" ").includes("endpoint"),
    );
    expect(
      loggedEndpointFailure,
      "P-253/G1：补端点失败/丢边必须 console.error 留痕（含 endpoint 原文）",
    ).toBe(true);

    // ③ 同批其它桶照常合并：不依赖缺失端点的 updatedNodes 必须上屏。
    expect(
      current().nodes.find((node) => node.id === TARGET_ID)?.data?.serverG1Marker,
      "P-253/G1：其余桶不许被整帧丢掉",
    ).toBe("merged-without-endpoint");
  });
});

describe("★ ②：load / refreshIfChanged 纳入同一代次序列", () => {  it("load：新响应正常应用（ready）；旧响应晚到被丢弃、不覆盖更新的状态", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();

    // 新响应正常应用：服务端多一张卡 ⇒ load 套上、status=ready。
    fake.setServerCanvas(canvasWithServerCard());
    await current().load();
    await waitFor(() => expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1"]));
    expect(current().status).toBe("ready");

    // 旧响应晚到：第一发 load 在飞（体＝只有 t1），第二发 load 领更大代次并套上新内容。
    const staleBody = canvasWithTextNode();
    let resolveFirst!: (file: CanvasFile) => void;
    let deferredConsumed = false;
    fake.getCanvas.mockImplementationOnce(
      () =>
        new Promise<CanvasFile>((resolve) => {
          deferredConsumed = true;
          resolveFirst = resolve;
        }),
    );
    const firstLoad = current().load();
    // 前提钉住：第一发 load 同步就吃到那发 deferred（async 函数在首个 await 前同步执行）。
    expect(deferredConsumed).toBe(true);
    await waitFor(() => expect(current().status).toBe("loading"));

    const newer = canvasWithServerCard();
    newer.nodes.push({
      id: "media-2",
      type: "image",
      positions: { workflow: { x: 500, y: 500 } },
      assetId: "a2",
      data: { path: "image/beta.png", name: "beta.png" },
    });
    fake.setServerCanvas(newer);
    await current().load();
    await waitFor(() =>
      expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1", "media-2"]),
    );

    // 旧体晚到：它已不是最新一发 ⇒ 丢弃（节点表原样、status 收口到 ready）。
    // ★ 用 `act` 包住"放行旧体 + 等这一发收口"：React 会把异步续体里的 setState
    //   攒到下一拍——不包 act 的裸断言会**在冲刷之前**读到旧快照，把"旧体已套上"
    //   误判成"没套"（本条首版就栽在这，假绿一次）。
    await act(async () => {
      resolveFirst(staleBody);
      await firstLoad;
    });
    expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1", "media-2"]);
    expect(current().status).toBe("ready");
  });

  it("refreshIfChanged：新响应正常应用（true）；旧响应晚到回 false、不覆盖更新的状态", async () => {
    const fake = makeClient(canvasWithTextNode());
    await mountController(fake.client);
    fake.getCanvas.mockClear();

    // 新响应正常应用：有变化 ⇒ true ＋ 新节点进状态。
    fake.setServerCanvas(canvasWithServerCard());
    await expect(current().refreshIfChanged()).resolves.toBe(true);
    await waitFor(() => expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1"]));

    // 旧响应晚到：第一发 refresh 在飞（体＝只有 t1），第二发 refresh 套上更新的内容。
    const staleBody = canvasWithTextNode();
    let resolveFirst!: (file: CanvasFile) => void;
    let markFirstFetchStarted!: () => void;
    const firstFetchStarted = new Promise<void>((resolve) => {
      markFirstFetchStarted = resolve;
    });
    fake.getCanvas.mockImplementationOnce(
      () =>
        new Promise<CanvasFile>((resolve) => {
          resolveFirst = resolve;
          markFirstFetchStarted();
        }),
    );
    const staleRefresh = current().refreshIfChanged();
    // refresh 先 flush 再 GET（异步两跳）⇒ 等它的 GET 真的发出，再发第二发。
    await firstFetchStarted;

    const newer = canvasWithServerCard();
    newer.nodes.push({
      id: "media-2",
      type: "image",
      positions: { workflow: { x: 500, y: 500 } },
      assetId: "a2",
      data: { path: "image/beta.png", name: "beta.png" },
    });
    fake.setServerCanvas(newer);
    await expect(current().refreshIfChanged()).resolves.toBe(true);
    await waitFor(() =>
      expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1", "media-2"]),
    );

    // 旧体晚到：过期的这一发回 false（没有套用），节点表保持更新后的那份。
    resolveFirst(staleBody);
    await expect(staleRefresh).resolves.toBe(false);
    await waitFor(() =>
      expect(current().nodes.map((node) => node.id)).toEqual(["t1", "media-1", "media-2"]),
    );
  });
});

// ── 批次 12 补测：merge 的本地几何/归属保留（既有广播用例只覆盖了 position）──

describe("批次 12 补测：服务端更新节点时的本地 size/parentId 保留", () => {
  function mergeDoc(): CanvasFile {
    return {
      version: 1,
      mode: "workflow",
      nodes: [
        {
          id: "n1",
          type: "image",
          positions: { workflow: { x: 10, y: 20 } },
          size: { width: 100, height: 80 },
          data: { name: "甲" },
        },
      ],
      edges: [],
    };
  }

  it("本地未保存的 size/parentId/位置不被服务端更新顶掉；服务端真改的 data 键上屏", async () => {
    const fake = makeClient(mergeDoc());
    await mountController(fake.client);

    const local = current().nodes.map((node) =>
      node.id === "n1"
        ? {
            ...node,
            size: { width: 222, height: 111 },
            width: 222,
            height: 111,
            parentId: "local-group",
            data: { ...node.data, name: "本地" },
          }
        : node,
    );
    current().applyLocalNodes(local);
    await waitFor(() =>
      expect(current().nodes.find((node) => node.id === "n1")?.size).toEqual({
        width: 222,
        height: 111,
      }),
    );

    await expect(
      current().applyServerCanvasUpdate({
        sequence: 77,
        addedNodes: [],
        addedEdges: [],
        updatedNodes: [
          {
            id: "n1",
            type: "image",
            positions: { workflow: { x: 999, y: 888 } },
            parentId: "server-group",
            size: { width: 500, height: 400 },
            data: { name: "甲", status: "error" },
          },
        ],
        removedEdgeIds: [],
      }),
    ).resolves.toBe("changed");

    await waitFor(() =>
      expect(current().nodes.find((node) => node.id === "n1")?.data?.status).toBe("error"),
    );
    const merged = current().nodes.find((node) => node.id === "n1");
    // 本地未保存的几何/归属保留。
    expect(merged?.size).toEqual({ width: 222, height: 111 });
    expect(merged?.parentId).toBe("local-group");
    expect(merged?.position).toEqual({ x: 10, y: 20 });
    // 服务端真改的 data 键上屏；服务端没碰的本地键保留。
    expect(merged?.data?.status).toBe("error");
    expect(merged?.data?.name).toBe("本地");
  });
});
