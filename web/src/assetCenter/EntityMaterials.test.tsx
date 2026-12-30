// [假绿降级 2026-10-18] 本文件为单元/桩层测试，断言 mock 调用/PATCH 体，不证明端到端。
// 端到端真环境覆盖见：e2e/controls/assets-attachments.spec.ts:408/513/672/768（e1 已复核）。
// 具体条目：W-038（传文件）→ assets-attachments.spec.ts:408（真 POST /blobs 写盘→PATCH 整表→库/UI/列表）；
//           W-034（移除一条）→ :672（真 PATCH→库行删/剩余行保留/blob 不删）；
//           W-035（设封面）→ :768（真 PATCH metadata→库 coverBlobPath→旧封面删盘）；
//           W-032（提示词单口）→ :513（真 PATCH→库 meta_json）。
/** `EntityMaterials` 的单测 —— 期望值只来自后端契约逐条实读。
 *
 * 钉六件事：① 传文件 → `POST blobs`（multipart，回执**无信封**四格）；
 * ② 挂接工作区文件 → `appendAttachmentFromWorkspace`；③ 附件表是**整表替换**
 * （移除一个 ⇒ PATCH 的 `attachments` 少一条、其余原样）；④ 设封面写 `metadata.coverBlobPath`；
 * ⑤ 提示词走**单口** `PATCH attachments/:aid/prompt`；⑥ 推荐面板：列表 → 采纳 → 重拉。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { AssetCenterClient, EntityAttachment } from "./assetCenterApi";
import { EntityAttachmentsEditor, SuggestionsPanel, type EntityWithAttachments } from "./EntityMaterials";

const ATTACHMENTS: EntityAttachment[] = [
  {
    id: "att-1",
    entityId: "e1",
    kind: "image",
    blobPath: "blobs/a.png",
    originalFilename: "a.png",
    byteSize: 2048,
    ord: 0,
  },
  {
    id: "att-2",
    entityId: "e1",
    kind: "text",
    blobPath: "blobs/b.txt",
    originalFilename: "b.txt",
    byteSize: 12,
    ord: 1,
  },
];

function makeClient(overrides: Partial<AssetCenterClient> = {}): AssetCenterClient {
  const notUsed = () => {
    throw new Error("未预期调用");
  };
  return {
    listEntities: notUsed as never,
    getEntity: notUsed as never,
    createEntity: notUsed as never,
    updateEntity: vi.fn(async () => ({ id: "e1" }) as never),
    deleteEntity: notUsed as never,
    search: notUsed as never,
    libraryStatus: notUsed as never,
    listWorkspaceRefs: notUsed as never,
    createEntityFromPaths: notUsed as never,
    importEntity: notUsed as never,
    exportEntityUrl: (entityId: string) => `/x/${entityId}`,
    exportEntitiesBatchUrl: () => null,
    resolveUrl: (path: string) => path,
    uploadBlob: vi.fn(async (file: File) => ({
      blobPath: `blobs/${file.name}`,
      byteSize: 3,
      kind: "image" as const,
      originalFilename: file.name,
    })),
    appendAttachmentFromWorkspace: vi.fn(async () => ({
      id: "att-9",
      originalFilename: "c.png",
    }) as never),
    getAttachment: notUsed as never,
    attachmentBlobUrl: (id: string) => `/blob/${id}`,
    attachmentPlaybackUrl: (id: string) => `/play/${id}`,
    blobPreviewUrl: (blobPath: string) => `/preview/${blobPath}`,
    blobPlaybackUrl: (blobPath: string) => `/blay/${blobPath}`,
    lookupAttachment: notUsed as never,
    patchAttachmentPrompt: vi.fn(async () => ({ id: "att-1" }) as never),
    materializeEntity: vi.fn(async () => ({ workspacePath: "/ws/x", agentPayload: {} })),
    unmaterializeEntity: notUsed as never,
    dropEntityToCanvas: notUsed as never,
    createSuggestion: notUsed as never,
    listPendingSuggestions: vi.fn(async () => []),
    approveSuggestion: vi.fn(async () => ({}) as never),
    rejectSuggestion: vi.fn(async () => ({}) as never),
    ...overrides,
  };
}

function entity(): EntityWithAttachments {
  return {
    id: "e1",
    type: "character",
    name: "船长",
    description: "",
    schema: {},
    metadata: {},
    useCount: 0,
    createdAt: 0,
    updatedAt: 0,
    deletedAt: null,
    recycledAt: null,
    attachments: ATTACHMENTS,
  };
}

function uiIn(scope: Element, id: string): HTMLElement {
  const element = scope.querySelector<HTMLElement>(`[data-action-ui-id="${id}"]`);
  if (element === null) throw new Error(`找不到锚 ${id}`);
  return element;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("附件编辑器", () => {
  it("传文件：先 POST blobs，再把整张附件表 PATCH 回去（多一条）", async () => {
    const client = makeClient();
    render(
      <EntityAttachmentsEditor client={client} entity={entity()} onChanged={() => {}} onFailed={() => {}} />,
    );
    const input = uiIn(document.body, "asset-center-attachments-upload-input") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["abc"], "c.png")] } });
    await waitFor(() => expect(client.uploadBlob).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(client.updateEntity).toHaveBeenCalledTimes(1));
    const patch = (client.updateEntity as unknown as { mock: { calls: [string, { attachments: unknown[] }][] } })
      .mock.calls[0];
    expect(patch[0]).toBe("e1");
    expect(patch[1].attachments).toHaveLength(3);
    expect(patch[1].attachments[2]).toMatchObject({ blobPath: "blobs/c.png", kind: "image" });
  });

  it("移除一条：先确认，确认后整表替换（只剩另一条）", async () => {
    const client = makeClient();
    render(
      <EntityAttachmentsEditor client={client} entity={entity()} onChanged={() => {}} onFailed={() => {}} />,
    );
    const rows = document.querySelectorAll('[data-action-ui-id="asset-center-attachment-row"]');
    expect(rows.length).toBe(2);
    fireEvent.click(uiIn(rows[0]!, "asset-center-attachment-remove"));

    // 点「移除」只弹确认：整表写回一次都不许发。
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    expect(screen.getByRole("dialog").textContent).toContain("删除后不可恢复");
    expect(client.updateEntity).not.toHaveBeenCalled();

    fireEvent.click(uiIn(document.body, "asset-center-attachment-remove-confirm"));
    await waitFor(() => expect(client.updateEntity).toHaveBeenCalledTimes(1));
    const patch = (client.updateEntity as unknown as { mock: { calls: [string, { attachments: { blobPath: string }[] }][] } })
      .mock.calls[0];
    expect(patch[1].attachments.map((row) => row.blobPath)).toEqual(["blobs/b.txt"]);
  });

  it("取消移除后不发整表替换，确认框收起", async () => {
    const client = makeClient();
    render(
      <EntityAttachmentsEditor client={client} entity={entity()} onChanged={() => {}} onFailed={() => {}} />,
    );
    const rows = document.querySelectorAll('[data-action-ui-id="asset-center-attachment-row"]');
    fireEvent.click(uiIn(rows[0]!, "asset-center-attachment-remove"));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());

    fireEvent.click(uiIn(document.body, "asset-center-attachment-remove-cancel"));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(client.updateEntity).not.toHaveBeenCalled();
  });

  it("设封面：写 metadata.coverBlobPath（不动 attachments）", async () => {
    const client = makeClient();
    render(
      <EntityAttachmentsEditor client={client} entity={entity()} onChanged={() => {}} onFailed={() => {}} />,
    );
    fireEvent.click(uiIn(document.body, "asset-center-attachment-set-cover"));
    await waitFor(() => expect(client.updateEntity).toHaveBeenCalledTimes(1));
    const patch = (client.updateEntity as unknown as { mock: { calls: [string, Record<string, unknown>][] } })
      .mock.calls[0];
    expect(patch[1]).toEqual({ metadata: { coverBlobPath: "blobs/a.png" } });
  });

  it("提示词走单口 PATCH，不走整表替换", async () => {
    const client = makeClient();
    render(
      <EntityAttachmentsEditor client={client} entity={entity()} onChanged={() => {}} onFailed={() => {}} />,
    );
    const rows = document.querySelectorAll('[data-action-ui-id="asset-center-attachment-row"]');
    fireEvent.click(uiIn(rows[0]!, "asset-center-attachment-prompt-toggle"));
    fireEvent.change(uiIn(rows[0]!, "asset-center-attachment-prompt"), {
      target: { value: "正面参考" },
    });
    fireEvent.click(uiIn(rows[0]!, "asset-center-attachment-prompt-save"));
    await waitFor(() =>
      expect(client.patchAttachmentPrompt).toHaveBeenCalledWith("att-1", "正面参考"),
    );
    expect(client.updateEntity).not.toHaveBeenCalled();
  });

  it("添加为附件：钮文案＝「添加为附件」，走 append 那条口，空输入不发网，成功回执＝「已添加为附件」", async () => {
    const client = makeClient();
    const onChanged = vi.fn();
    render(
      <EntityAttachmentsEditor client={client} entity={entity()} onChanged={onChanged} onFailed={() => {}} />,
    );
    const append = uiIn(document.body, "asset-center-attachments-append") as HTMLButtonElement;
    // 2026-10-23 用户用语改版：「挂接」→「添加为附件」（仅用户文案；内部术语不变）。
    expect(append.textContent).toBe("添加为附件");
    expect(append.disabled).toBe(true);
    fireEvent.change(uiIn(document.body, "asset-center-attachments-workspace-path"), {
      target: { value: "refs/c.png" },
    });
    await waitFor(() => expect(append.disabled).toBe(false));
    fireEvent.click(append);
    await waitFor(() =>
      expect(client.appendAttachmentFromWorkspace).toHaveBeenCalledWith("e1", {
        workspaceRelPath: "refs/c.png",
      }),
    );
    await waitFor(() =>
      expect(onChanged).toHaveBeenCalledWith("已添加为附件「c.png」"),
    );
  });
});

describe("agent 推荐面板", () => {
  it("零条时整块不画；有条时展开 → 采纳 → 重拉", async () => {
    const listPendingSuggestions = vi
      .fn()
      .mockResolvedValueOnce([{ id: "s1", suggested: { name: "灯塔", type: "scene" }, source: "chat" }])
      .mockResolvedValueOnce([]);
    const approveSuggestion = vi.fn(async () => ({}) as never);
    const client = makeClient({ listPendingSuggestions, approveSuggestion });
    const view = render(<SuggestionsPanel client={client} />);
    await waitFor(() => expect(screen.getByText(/agent 推荐了 1 个/)).toBeTruthy());
    fireEvent.click(uiIn(view.container, "asset-center-suggestions-toggle"));
    expect(screen.getByText(/灯塔/)).toBeTruthy();
    fireEvent.click(uiIn(view.container, "asset-center-suggestion-approve"));
    await waitFor(() => expect(approveSuggestion).toHaveBeenCalledWith("s1"));
    await waitFor(() => expect(listPendingSuggestions).toHaveBeenCalledTimes(2));
  });

  it("零条时整块不画", async () => {
    const view = render(<SuggestionsPanel client={makeClient()} />);
    await waitFor(() =>
      expect(view.container.querySelector('[data-action-ui-id="asset-center-suggestions"]')).toBeNull(),
    );
  });
});
