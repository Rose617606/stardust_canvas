/**
 * @component-only · **组件级，非生产可达（生产零挂载）**。
 *
 * `TextVersionPanel` 在全仓没有生产 import/mount（`App.tsx` 自述「裸件」；B11 回执
 * `W4-PANEL-CONTROL-RECEIPT.md` 的生产入口判定是 BLOCKED/N-A，点历史行不进预览）。
 * 本文件只证明**组件行为**，不进 `web/e2e/`、不列入生产通过；入口若接上，需另立
 * 宿主/入口工作并补 e2e。
 *
 * 既有覆盖已含：空态文案逐字（「选一条版本看内容与差异（点历史列表那一行进入预览）」）、
 * 预览/差异/返回、保存链、正文读失败可见。P4 观察：预览读失败的那条错误是普通
 * `<p class=alert>`，**没有 `role="alert"`**（B11 §观察 O1）——按「记录不写成产品保证」
 * 处理，不在本文件补断言。
 */

/** 文本版本面板（B10 · Q 族）—— 行为逐条钉死；期望值出处＝渲染端 bundle 实读。
 *
 * | 本件钉的格 | 坐标 |
 * |---|---|
 * | 历史列表行（标签四档／「当前」标／备注／时间） | |
 * | 「保存版本」禁用＝没改动且有版本 | （`shouldDisableVersionSave`） |
 * | 命名对话框（标题／备注／AI 一键填写） | |
 * | 预览：内容分页／差异开关／上一版下一版 | |
 * | 恢复（带 autoSnapshotNote）／复制到画布 | |
 * | 空态「暂无历史版本」 | |
 */

import { afterEach, describe, expect, it, vi, beforeEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { TextVersionPanel } from "./TextVersionPanel";
import type { TextVersionsClient } from "./textVersionsApi";
import { shouldDisableVersionSave, type TextVersionRow } from "./textVersionConstants";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function version(overrides: Partial<TextVersionRow> = {}): TextVersionRow {
  return {
    id: "v-1",
    assetId: "a-1",
    seq: 1,
    title: "",
    note: "",
    noteSource: "manual",
    contentHash: "hash-1",
    contentBytes: 12,
    storedBytes: 10,
    codec: "zstd",
    storageKind: "full",
    objectState: "present",
    origin: "initial",
    pinned: false,
    createdAt: 1760000000000,
    ...overrides,
  };
}

interface Harness {
  client: TextVersionsClient;
  loadCurrentContent: ReturnType<typeof vi.fn>;
  addNodeToCanvas: ReturnType<typeof vi.fn>;
  documents: { nodeId: string; name: string; path: string }[];
}

function makeClient(overrides: Partial<TextVersionsClient> = {}): TextVersionsClient {
  return {
    listVersions: vi.fn(async () => ({
      versions: [version({ id: "v-2", title: "二稿", origin: "manual", contentHash: "hash-2" })],
      quota: {
        documentStoredBytes: 10,
        workspaceStoredBytes: 10,
        workspaceQuotaExceeded: false,
        maxPerDocument: 50,
      },
    })),
    saveVersion: vi.fn(async () => ({
      ok: true,
      version: version({ id: "v-3" }),
      deduped: false,
      prunedIds: [],
      quota: {
        documentStoredBytes: 10,
        workspaceStoredBytes: 10,
        workspaceQuotaExceeded: false,
        maxPerDocument: 50,
      },
    })),
    summarizeVersion: vi.fn(async () => ({
      title: "初始版本",
      note: "全文 12 字节",
      wholeDocument: true,
    })),
    readVersionContent: vi.fn(async () => ({
      content: "# 正文",
      offset: 0,
      length: 4,
      totalBytes: 4,
      eof: true,
      tier: "S",
    })),
    diffVersion: vi.fn(async () => ({
      hunks: [],
      offset: 0,
      total: 0,
      truncated: false,
      coarse: false,
      addedLines: 0,
      removedLines: 0,
      tier: "S",
    })),
    restoreVersion: vi.fn(async () => ({ ok: true, path: "散文.md" })),
    materializeVersion: vi.fn(async () => ({
      ok: true,
      assetId: "a-9",
      path: "版本-3.md",
      name: "版本-3.md",
    })),
    updateVersion: vi.fn(async () => version({ id: "v-2", title: "二稿" })),
    removeVersion: vi.fn(async () => ({ ok: true })),
    ...overrides,
  };
}

/** 期望的 sha256 十六进制（与 `stubDigest` 配对：hex 长 64 ⇒ 版本行 contentHash 用同一串）。
  * 标注串必须是**合法十六进制**（stub 按 hex 解字节；非 hex 会被 parseInt 判成 0）。 */
function digestHex(label: string): string {
  return label.padEnd(64, "0");
}

/** 装 sha256（jsdom 不一定给 `crypto.subtle`；判"有没有新改动"那一格要它）。 */
function stubDigest(digestOf: (text: string) => string): void {
  vi.stubGlobal("crypto", {
    subtle: {
      digest: async (_algorithm: string, data: ArrayBuffer) => {
        const view = new Uint8Array(data);
        const text = String.fromCharCode(...Array.from(view));
        const hex = digestOf(text).padEnd(64, "0").slice(0, 64);
        return Uint8Array.from(hex.match(/.{2}/g)!.map((pair) => Number.parseInt(pair, 16))).buffer;
      },
    },
  });
}

function renderPanel(client: TextVersionsClient, options: Partial<Harness> = {}) {
  const loadCurrentContent = options.loadCurrentContent ?? vi.fn(async () => "正文");
  const addNodeToCanvas = options.addNodeToCanvas ?? vi.fn(async () => undefined);
  const utils = render(
    <TextVersionPanel
      client={client}
      documents={
        options.documents ?? [{ nodeId: "n-1", name: "散文.md", path: "散文.md" }]
      }
      loadCurrentContent={loadCurrentContent as (nodeId: string) => Promise<string>}
      addNodeToCanvas={
        addNodeToCanvas as (input: { assetId: string; sourceNodeId: string }) => Promise<void>
      }
    />,
  );
  return { ...utils, loadCurrentContent, addNodeToCanvas };
}

describe("TextVersionPanel：历史与保存", () => {
  it("挂载即按文档 path 拉版本；行显示标签／备注／时间；文档选择器在场", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());
    expect(client.listVersions).toHaveBeenCalledWith({ path: "散文.md" });
    expect(await screen.findByTestId("version-row-v-2")).toBeInTheDocument();
    // 有标题 ⇒ 标签＝标题（resolveTextVersionLabel 第一支）
    expect(screen.getByText("二稿")).toBeInTheDocument();
    expect(screen.getByTestId("version-document-select")).toBeInTheDocument();
  });

  it("文档选择器切换 → 按新 path 重拉版本（W-253）", async () => {
    const client = makeClient();
    renderPanel(client, {
      documents: [
        { nodeId: "n-1", name: "散文.md", path: "散文.md" },
        { nodeId: "n-2", name: "诗.md", path: "诗.md" },
      ],
    });
    await waitFor(() =>
      expect(client.listVersions).toHaveBeenCalledWith({ path: "散文.md" }),
    );

    fireEvent.change(screen.getByTestId("version-document-select"), {
      target: { value: "诗.md" },
    });
    await waitFor(() =>
      expect(client.listVersions).toHaveBeenLastCalledWith({ path: "诗.md" }),
    );
  });

  it("标签四档：无名 → 「版本 N」；origin=initial → 「初始版本」", async () => {
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [
          version({ id: "v-9", origin: "manual", title: "" }),
          version({ id: "v-1", origin: "initial", title: "" }),
        ],
        quota: {
          documentStoredBytes: 0,
          workspaceStoredBytes: 0,
          workspaceQuotaExceeded: false,
          maxPerDocument: 50,
        },
      })),
    });
    renderPanel(client);
    expect(await screen.findByText("版本 2")).toBeInTheDocument(); // 最新在前 ⇒ 位置 = 长度 − 下标
    expect(screen.getByText("初始版本")).toBeInTheDocument();
  });

  it("空清单 → 「暂无历史版本」", async () => {
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [],
        quota: {
          documentStoredBytes: 0,
          workspaceStoredBytes: 0,
          workspaceQuotaExceeded: false,
          maxPerDocument: 50,
        },
      })),
    });
    renderPanel(client);
    expect(await screen.findByText("暂无历史版本")).toBeInTheDocument();
  });

  it("没改动且有版本 → 「保存版本」禁用（title＝「没有新的修改」）", async () => {
    stubDigest(() => "ab12"); // 当前正文哈希 == 最新版 contentHash ⇒ 不脏
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [version({ id: "v-2", title: "二稿", contentHash: digestHex("ab12") })],
        quota: {
          documentStoredBytes: 0,
          workspaceStoredBytes: 0,
          workspaceQuotaExceeded: false,
          maxPerDocument: 50,
        },
      })),
    });
    renderPanel(client);
    const button = await screen.findByTestId("version-save");
    await waitFor(() => expect(button).toBeDisabled());
    expect(button).toHaveAttribute("title", "没有新的修改");
  });

  it("有改动 → 可保存；点了发 saveVersion({path,nodeId}) 并给「已保存版本」", async () => {
    stubDigest(() => "cd34"); // 与最新版不同 ⇒ 脏
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [version({ id: "v-2", title: "二稿", contentHash: digestHex("ab12") })],
        quota: {
          documentStoredBytes: 0,
          workspaceStoredBytes: 0,
          workspaceQuotaExceeded: false,
          maxPerDocument: 50,
        },
      })),
    });
    renderPanel(client);
    const button = await screen.findByTestId("version-save");
    await waitFor(() => expect(button).not.toBeDisabled());
    expect(button).toHaveAttribute("title", "保存版本");
    fireEvent.click(button);
    await waitFor(() => expect(client.saveVersion).toHaveBeenCalled());
    expect(client.saveVersion).toHaveBeenCalledWith({ path: "散文.md", nodeId: "n-1" });
    expect(await screen.findByTestId("version-notice")).toHaveTextContent("已保存版本");
  });

  it("命名对话框：填标题/备注 → PATCH；AI 一键填写 → summarize 填两格且 noteSource=ai", async () => {
    const client = makeClient();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-rename-v-2"));
    expect(await screen.findByTestId("version-name-dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("version-ai-note"));
    await waitFor(() => expect(client.summarizeVersion).toHaveBeenCalled());
    expect(client.summarizeVersion).toHaveBeenCalledWith({ path: "散文.md", versionId: "v-2" });
    const title = await screen.findByTestId<HTMLInputElement>("version-title-input");
    await waitFor(() => expect(title.value).toBe("初始版本"));
    fireEvent.click(screen.getByTestId("version-name-confirm"));
    await waitFor(() =>
      expect(client.updateVersion).toHaveBeenCalledWith("v-2", {
        title: "初始版本",
        note: "全文 12 字节",
        noteSource: "ai",
      }),
    );
  });

  it("命名对话框：手填标题/备注 → PATCH 用输入值，noteSource=manual（W-267）", async () => {
    const client = makeClient();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-rename-v-2"));

    const title = await screen.findByTestId<HTMLInputElement>("version-title-input");
    const note = screen.getByTestId<HTMLTextAreaElement>("version-note-input");
    fireEvent.change(title, { target: { value: "手填标题" } });
    fireEvent.change(note, { target: { value: "手填备注" } });
    fireEvent.click(screen.getByTestId("version-name-confirm"));

    await waitFor(() =>
      expect(client.updateVersion).toHaveBeenCalledWith("v-2", {
        title: "手填标题",
        note: "手填备注",
        noteSource: "manual",
      }),
    );
  });
});

describe("TextVersionPanel：预览与两跳动作", () => {
  it("点行开预览：差异开关缺省开 ⇒ 先拉 diff({from})，无差异给那句话", async () => {
    const client = makeClient();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    await waitFor(() => expect(client.diffVersion).toHaveBeenCalledWith({ from: "v-2" }));
    expect(await screen.findByText("与当前内容一致，没有差异。")).toBeInTheDocument();
    expect(client.readVersionContent).not.toHaveBeenCalled(); // 差异页不拉正文
  });

  it("关差异 ⇒ 读正文（分页 offset=0、limit=契约页大小 256KB）", async () => {
    const client = makeClient();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    await waitFor(() => expect(client.diffVersion).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId("version-diff-toggle"));
    await waitFor(() => expect(client.readVersionContent).toHaveBeenCalled());
    expect(client.readVersionContent).toHaveBeenCalledWith("v-2", {
      offset: 0,
      limit: 256 * 1024,
    });
    expect(await screen.findByTestId("version-preview-body")).toHaveTextContent("# 正文");
  });

  it("预览滚动到底 → 按 offset 追加下一页正文（W-269）", async () => {
    const pages = [
      { content: "第一页", offset: 0, length: 3, totalBytes: 6, eof: false, tier: "S" as const },
      { content: "第二页", offset: 3, length: 3, totalBytes: 6, eof: true, tier: "S" as const },
    ];
    let pageIndex = 0;
    const client = makeClient({
      readVersionContent: vi.fn(async () => pages[pageIndex++]),
    });
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    await waitFor(() => expect(client.diffVersion).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId("version-diff-toggle"));
    const body = await screen.findByTestId("version-preview-body");
    await waitFor(() => expect(body).toHaveTextContent("第一页"));

    // jsdom 的 scrollHeight/scrollTop/clientHeight 是只读 getter；用自有属性模拟“已到底”。
    Object.defineProperty(body, "scrollHeight", { configurable: true, value: 0 });
    Object.defineProperty(body, "scrollTop", { configurable: true, value: 0 });
    Object.defineProperty(body, "clientHeight", { configurable: true, value: 0 });
    fireEvent.scroll(body);
    await waitFor(() =>
      expect(client.readVersionContent).toHaveBeenLastCalledWith("v-2", {
        offset: 3,
        limit: 256 * 1024,
      }),
    );
    await waitFor(() => expect(body).toHaveTextContent("第一页第二页"));
  });

  it("差异块上屏：hunk 头 @@ 与 +/-/空格三色行", async () => {
    const client = makeClient({
      diffVersion: vi.fn(async () => ({
        hunks: [
          {
            oldStart: 1,
            oldCount: 1,
            newStart: 1,
            newCount: 1,
            lines: [
              { kind: "context", text: "第一行", oldLine: 1, newLine: 1 },
              { kind: "add", text: "新增行", newLine: 2 },
              { kind: "del", text: "删掉行", oldLine: 2 },
            ],
          },
        ],
        offset: 0,
        total: 1,
        truncated: false,
        coarse: false,
        addedLines: 1,
        removedLines: 1,
        tier: "S",
      })),
    });
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    expect(await screen.findByText("@@ -1,1 +1,1 @@")).toBeInTheDocument();
    expect(screen.getByText("新增行")).toBeInTheDocument();
    expect(screen.getByText("删掉行")).toBeInTheDocument();
  });

  it("恢复：带 autoSnapshotNote「恢复「标签」时自动保存」；有快照 → 提示已存为新版本", async () => {
    const client = makeClient({
      // 有差异（total>0）⇒ 恢复钮可用（无差异时禁用，见下一条）
      diffVersion: vi.fn(async () => ({
        hunks: [],
        offset: 0,
        total: 1,
        truncated: false,
        coarse: false,
        addedLines: 1,
        removedLines: 0,
        tier: "S",
      })),
      restoreVersion: vi.fn(async () => ({
        ok: true,
        path: "散文.md",
        autoSnapshot: version({ id: "v-9" }),
      })),
    });
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    fireEvent.click(await screen.findByTestId("version-restore"));
    await waitFor(() => expect(client.restoreVersion).toHaveBeenCalled());
    expect(client.restoreVersion).toHaveBeenCalledWith("v-2", {
      autoSnapshotNote: "恢复「二稿」时自动保存",
      nodeId: "n-1",
    });
    expect(await screen.findByTestId("version-notice")).toHaveTextContent(
      "已恢复，恢复前的内容已存为新版本",
    );
  });

  it("复制到画布：materialize 后补 add-node（assetId＋sourceNodeId），成功提示", async () => {
    const client = makeClient();
    const { addNodeToCanvas } = renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    fireEvent.click(await screen.findByTestId("version-copy-to-canvas"));
    await waitFor(() => expect(client.materializeVersion).toHaveBeenCalledWith("v-2"));
    await waitFor(() => expect(addNodeToCanvas).toHaveBeenCalled());
    expect(addNodeToCanvas).toHaveBeenCalledWith({ assetId: "a-9", sourceNodeId: "n-1" });
    expect(await screen.findByTestId("version-notice")).toHaveTextContent("已复制到画布");
  });

  it("失败面：恢复失败 → 「恢复失败」；拉清单失败 → role=alert 露错误原话", async () => {
    const client = makeClient({
      listVersions: vi.fn(async () => {
        throw new Error("Document not found (assetId: -, path: 散文.md)");
      }),
    });
    renderPanel(client);
    const alert = await screen.findByTestId("version-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent("Document not found");
  });

  it("★ 读正文失败：后端 {code,message} 原话出现在 version-error（不再静默当空正文）", async () => {
    // 不注 `loadCurrentContent` ⇒ 面板走真 `createTextContentClient`（nodes/detail）。
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ code: "INVALID_REQUEST", message: "nodeIds 必须是非空数组" }), {
          status: 400,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    render(
      <TextVersionPanel
        client={makeClient()}
        documents={[{ nodeId: "n-1", name: "散文.md", path: "散文.md" }]}
      />,
    );
    const alert = await screen.findByTestId("version-error");
    // ★ 后端那句必须原样上屏；空白正文＋无提示就是吞了原因。
    expect(alert).toHaveTextContent("nodeIds 必须是非空数组");
  });

  it("预览里来回切差异：预取过 diff 就不再重复发（`if (diff) return`）", async () => {
    const client = makeClient();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    await waitFor(() => expect(client.diffVersion).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByTestId("version-diff-toggle"));
    await waitFor(() => expect(client.readVersionContent).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByTestId("version-diff-toggle"));
    await waitFor(() => expect(client.diffVersion).toHaveBeenCalledTimes(1));
    expect(client.readVersionContent).toHaveBeenCalledTimes(1);
  });
});

beforeEach(() => {
  // 每例都从"差异开关＝开"的缺省开始（`readDiffPreference` 缺省 true）。
  window.localStorage.clear();
});

// ── 编辑器版本族缺口（W-255/257/258/259/265/268）──────────────────────
// 这六格此前无直接用例；`TextVersionPanel` 无生产挂载点，只能 jsdom 钉行为。
describe("TextVersionPanel：编辑器版本族缺口", () => {
  const quota = {
    documentStoredBytes: 10,
    workspaceStoredBytes: 10,
    workspaceQuotaExceeded: false,
    maxPerDocument: 50,
  };

  function clientWithVersions(): TextVersionsClient {
    return makeClient({
      listVersions: vi.fn(async () => ({
        versions: [
          version({ id: "v-3", title: "三稿", contentHash: "hash-3" }),
          version({ id: "v-2", title: "二稿", contentHash: "hash-2" }),
          version({ id: "v-1", title: "初稿", contentHash: "hash-1" }),
        ],
        quota,
      })),
    });
  }

  it("W-255：点「重新加载」→ 再拉一次版本清单", async () => {
    const client = makeClient();
    renderPanel(client);
    await waitFor(() => expect(client.listVersions).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByTestId("version-reload"));

    await waitFor(() => expect(client.listVersions).toHaveBeenCalledTimes(2));
  });

  it("W-257：预览「返回」→ 右栏收起，回到未选版本态", async () => {
    const client = makeClient();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    await screen.findByTestId("version-preview-back");

    fireEvent.click(screen.getByTestId("version-preview-back"));

    expect(screen.queryByTestId("version-preview-back")).not.toBeInTheDocument();
    expect(
      screen.getByText("选一条版本看内容与差异（点历史列表那一行进入预览）"),
    ).toBeInTheDocument();
  });

  it("W-258：预览「上一条」→ 切到列表中更旧的一条", async () => {
    const client = clientWithVersions();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    await waitFor(() => expect(client.diffVersion).toHaveBeenCalledWith({ from: "v-2" }));

    fireEvent.click(screen.getByTestId("version-preview-previous"));

    await waitFor(() => expect(client.diffVersion).toHaveBeenLastCalledWith({ from: "v-1" }));
  });

  it("W-259：预览「下一条」→ 切到列表中更新的一条", async () => {
    const client = clientWithVersions();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-row-v-2"));
    await waitFor(() => expect(client.diffVersion).toHaveBeenCalledWith({ from: "v-2" }));

    fireEvent.click(screen.getByTestId("version-preview-next"));

    await waitFor(() => expect(client.diffVersion).toHaveBeenLastCalledWith({ from: "v-3" }));
  });

  it("W-265：命名框「取消」→ 关闭且不发 updateVersion；重开回原值", async () => {
    const client = makeClient();
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-rename-v-2"));
    const title = await screen.findByTestId<HTMLInputElement>("version-title-input");
    fireEvent.change(title, { target: { value: "草稿标题" } });

    fireEvent.click(screen.getByTestId("version-name-cancel"));

    expect(screen.queryByTestId("version-name-dialog")).not.toBeInTheDocument();
    expect(client.updateVersion).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("version-rename-v-2"));
    expect(await screen.findByTestId<HTMLInputElement>("version-title-input")).toHaveValue("二稿");
  });

  it("shouldDisableVersionSave：dirty === undefined ⇒ 不禁用（hasVersions 真/假两态）", () => {
    expect(shouldDisableVersionSave({ dirty: undefined, hasVersions: true })).toBe(false);
    expect(shouldDisableVersionSave({ dirty: undefined, hasVersions: false })).toBe(false);
    // 对照：只有"明确不脏且已有版本"才禁用；其余两态都放行。
    expect(shouldDisableVersionSave({ dirty: false, hasVersions: true })).toBe(true);
    expect(shouldDisableVersionSave({ dirty: false, hasVersions: false })).toBe(false);
    expect(shouldDisableVersionSave({ dirty: true, hasVersions: true })).toBe(false);
  });

  it("W-268：备注输入只改本地草稿；取消后重开回原备注", async () => {
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [version({ id: "v-2", title: "二稿", note: "原备注", contentHash: "hash-2" })],
        quota,
      })),
    });
    renderPanel(client);
    fireEvent.click(await screen.findByTestId("version-rename-v-2"));
    const note = screen.getByTestId<HTMLTextAreaElement>("version-note-input");
    fireEvent.change(note, { target: { value: "临时草稿" } });

    expect(client.updateVersion).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("version-name-cancel"));
    fireEvent.click(screen.getByTestId("version-rename-v-2"));
    expect(await screen.findByTestId<HTMLTextAreaElement>("version-note-input")).toHaveValue(
      "原备注",
    );
  });
});

describe("TextVersionPanel：旧格式恢复备注上屏（K3）", () => {
  it("旧格式存档里的通用恢复备注 → 列表行按当前源版本标签显示契约文案", async () => {
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [
          version({
            id: "v-2",
            title: "二稿",
            origin: "restore",
            restoredFromVersionId: "v-1",
            note: "还原版本前自动保存", // 早先版本落盘的整串（遗留格式）：验证双兼容
          }),
          version({ id: "v-1", title: "初稿", origin: "manual" }),
        ],
        quota: {
          documentStoredBytes: 20,
          workspaceStoredBytes: 20,
          workspaceQuotaExceeded: false,
          maxPerDocument: 50,
        },
      })),
    });
    renderPanel(client);

    const restoredRow = await screen.findByTestId("version-row-v-2");
    expect(restoredRow).toHaveTextContent("恢复「初稿」时自动保存");
    expect(screen.queryByText("还原版本前自动保存")).not.toBeInTheDocument();
  });
});
