/**
 * 哨兵 · M-02 给主体挂附件（从工作区一路）—— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）M-02，期望「**附件行出现**」。
 * 路线（从入口走）：首页 → 侧栏「资产」→ 创作资产 → 点卡片（开编辑对话框）→ 附件区 → 填工作区路径 → 挂接。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 附件区在（`asset-center-attachments`）＋空态在＋挂接钮可点
 *   ② 请求对   —— `POST /api/asset-center/entities/<id>/attachments-from-workspace`
 *                 （体 `{workspaceRelPath}`；回 `{attachment}` 信封，201）
 *   ③ 结果可见 —— 添加为附件 ⇒ 提示「已添加为附件「<名>」」＋对话框关；**重开**（重拉实体）⇒
 *                 **附件行出现**（`asset-center-attachment-row`）——后端自落库、面板靠重拉
 *                 才见（编辑器头注逐字），所以判据也走"重开"这一跳
 *
 * 覆盖面：从工作区挂接（有数据档：先空后满；状态式 mock＝POST 回体翻 GET 标志）。
 * 不覆盖面：**上传一路**（`uploadBlob`＋整表替换——另立）；移除／设封面／提示词（另立）；
 *           失败态；真机可达归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`EntityMaterials.tsx` 的
 *      `EntityAttachmentsEditor.handleAppendFromWorkspace`（"后端自己就落了库……要重拉一次"）。
 * 有牙：已演练——刀A（不点挂接钮，两处同断）⇒ **2/2 必红**；刀B（挂接口**不翻标志**——
 *   模拟"落了库但重拉仍无行"）⇒ it2🔴／**it1🟢**（"行出现"断言读的是**重拉结果**，不是
 *   提示）。证据＝E 盘《桩层M02-对照-两刀.txt》（两跑同文件）。
 *   ★ 2026-11-02 入口重写后复演：挂接钮 no-op ⇒ it1＋it2 红；附件行锚改名 ⇒ 仅 it2 红
 *     （`p389b-knife-m02-append.log`／`p389b-knife-m02-row.log`）。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { byAnchor } from "../helpers/anchors";
import { enterCreativeAssets } from "../helpers/assetsNavigation";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const ENTITY_ID = "ent-0001";

const SUMMARY = {
  id: ENTITY_ID,
  name: "哨兵测试主体",
  type: "character",
  description: "",
  updatedAt: 1,
  useCount: 0,
};

const ATTACHMENT_ROW = {
  id: "att-0001",
  entityId: ENTITY_ID,
  kind: "image",
  blobPath: "blobs/素材图.png",
  originalFilename: "素材图.png",
  byteSize: 1234,
  ord: 0,
};

function boot(options: { breakFlag?: boolean } = {}) {
  // ★ 状态式 mock：挂接口被调过之后，by-id 口才回带附件的实体（＝"后端落了库、重拉才见"）。
  let appended = false;
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/asset-center/library-status", respond: { initialized: true } },
    // ★ by-id 口必须排在**列表口前面**（url.includes 首个命中）。
    {
      method: "GET",
      path: `/api/asset-center/entities/${ENTITY_ID}`,
      respond: () => ({
        entity: {
          ...SUMMARY,
          schema: {},
          metadata: {},
          createdAt: 1,
          deletedAt: null,
          recycledAt: null,
          attachments: appended ? [ATTACHMENT_ROW] : [],
        },
      }),
    },
    {
      method: "POST",
      path: "/attachments-from-workspace",
      status: 201,
      respond: () => {
        if (options.breakFlag !== true) appended = true;
        return { attachment: ATTACHMENT_ROW };
      },
    },
    { method: "GET", path: "/api/asset-center/entities", respond: { entities: [SUMMARY] } },
  ]);
  render(<App />);
  return backend;
}

/** 点卡片开编辑对话框 → 等附件区上屏。
 * ★ 先等卡片回到位：关框（onDone）会触发列表重拉，那一拍卡片短暂不在 DOM——重开前必须等。 */
async function openEditDialog(): Promise<void> {
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="asset-center-entity-card"]')).not.toBeNull(),
  );
  fireEvent.click(byAnchor("asset-center-entity-card"));
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="asset-center-attachments"]')).not.toBeNull(),
  );
}

async function enterLibrary(): Promise<void> {
  enterCreativeAssets();
  await waitFor(() =>
    expect(document.querySelectorAll('[data-action-ui-id="asset-center-entity-card"]').length).toBe(1),
  );
}

describe("哨兵 M-02 · 给主体挂附件（从工作区）", () => {
  it("①③ 空态 → 填路径 → 挂接 ⇒ 提示上屏＋对话框关", async () => {
    const backend = boot();
    await enterLibrary();
    await openEditDialog();
    // 先空：一行附件都没有
    expect(document.querySelector('[data-action-ui-id="asset-center-attachments-empty"]')).not.toBeNull();
    expect(document.querySelector('[data-action-ui-id="asset-center-attachment-row"]')).toBeNull();

    fireEvent.change(byAnchor("asset-center-attachments-workspace-path"), {
      target: { value: "assets/素材图.png" },
    });
    fireEvent.click(byAnchor("asset-center-attachments-append"));

    await waitFor(() =>
      expect(
        document.querySelector('[data-action-ui-id="asset-center-notice"]')?.textContent ?? "",
      ).toContain("已添加为附件「素材图.png」"),
    );
    // ② 请求形状：POST ＋ 体 {workspaceRelPath}
    const post = backend
      .callsTo("/attachments-from-workspace")
      .find((call) => call.method === "POST");
    expect(post?.body).toEqual({ workspaceRelPath: "assets/素材图.png" });
  });

  it("③ 挂完重开 ⇒ 附件行出现（重拉才见——编辑器头注逐字）", async () => {
    boot();
    await enterLibrary();
    await openEditDialog();
    fireEvent.change(byAnchor("asset-center-attachments-workspace-path"), {
      target: { value: "assets/素材图.png" },
    });
    fireEvent.click(byAnchor("asset-center-attachments-append"));
    await waitFor(() =>
      expect(
        document.querySelector('[data-action-ui-id="asset-center-notice"]')?.textContent ?? "",
      ).toContain("已添加为附件"),
    );

    // 重开（点卡片 ⇒ 重拉实体）——这一跳才是"附件行出现"的判据面。
    await openEditDialog();
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="asset-center-attachment-row"]')).not.toBeNull(),
    );
    expect(
      document.querySelector('[data-action-ui-id="asset-center-attachment-row"]')?.textContent ?? "",
    ).toContain("素材图.png");
  });
});
