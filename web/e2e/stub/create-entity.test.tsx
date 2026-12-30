/**
 * 哨兵 · M-01 创建主体 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B M-01「创建主体」→ 期望「主体出现在列表」；现状「无（未验）」。
 * 路线（从入口走）：首页 → 侧栏「资产」→ 创作资产 → 「新建」→ 对话框 → 填名 → 提交。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— `asset-center-add-entity` 可点；点了对话框出现（name 输入框在位）
 *   ② 请求对   —— `POST /api/asset-center/entities`，body `{type, name, description}`
 *   ③ 结果可见 —— 提示「主体「新主体甲」创建成功」上屏（`onDone` 的文案）
 *
 * 覆盖面：新建链（默认 `type=character`；填名提交；**成功档**）。
 * 不覆盖面：类型切换与 `style_pack` 必填描述那支（另立）；失败档；真机可达（真布局）归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；回体形状照 `assetCenter/assetCenterApi.ts`。
 * 有牙：**已演练**（2026-10-17 补记——原写"待演练"是**漏更**：演练已跑、头注没跟上）。
 *   阴性对照（临时 `probe-neg.test.tsx`）：提交失效 ⇒ ①③ 提示断言必红、② 请求形状仍绿
 *   （两格独立）；证据＝E 盘《桩层M01-对照-提交必红.txt》（2 测：1 failed／1 passed）。
 *   ★ 2026-11-02 入口重写后复演：提交钮 no-op ⇒ it1＋it2 红；body 键 `description`→`desc`
 *     ⇒ 仅 it2 红（`p389b-knife-m01-submit.log`／`p389b-knife-m01-body.log`）。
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

/** 已有的一条（非空列表 ⇒ toolbar 的「新建」钮在）。 */
const EXISTING_SUMMARY = {
  id: "ent-0001",
  name: "既有主体",
  type: "character",
  description: "",
  updatedAt: 1,
  useCount: 0,
};

/** 建实体回体（形状照 `assetCenterApi.ts` 的 `AssetEntity` 十二格）。 */
const CREATED_ENTITY = {
  id: "ent-0002",
  type: "character",
  name: "新主体甲",
  description: "",
  schema: {},
  metadata: {},
  useCount: 0,
  createdAt: 1,
  updatedAt: 1,
  deletedAt: null,
  recycledAt: null,
};

function boot() {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/asset-center/library-status", respond: { initialized: true } },
    { method: "GET", path: "/api/asset-center/entities", respond: { entities: [EXISTING_SUMMARY] } },
    {
      method: "POST",
      path: "/api/asset-center/entities",
      status: 201,
      respond: { entity: CREATED_ENTITY },
    },
  ]);
  render(<App />);
  return backend;
}

/** 走到「已打开新建对话框、名字已填」这一步（两条用例共用的前段）。 */
async function openDialogAndFillName(): Promise<void> {
  enterCreativeAssets();
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="asset-center-add-entity"]')).not.toBeNull(),
  );
  fireEvent.click(byAnchor("asset-center-add-entity"));
  await waitFor(() =>
    expect(
      document.querySelector('[data-action-ui-id="asset-center-add-entity-name"]'),
    ).not.toBeNull(),
  );
  fireEvent.change(byAnchor("asset-center-add-entity-name"), { target: { value: "新主体甲" } });
}

describe("哨兵 M-01 · 创建主体", () => {
  it("①③ 新建 ⇒ 对话框 → 填名 → 提交 ⇒ 提示上屏", async () => {
    boot();
    await openDialogAndFillName();
    fireEvent.click(byAnchor("asset-center-add-entity-submit"));
    await waitFor(() =>
      expect(document.body.textContent ?? "").toContain("主体「新主体甲」创建成功"),
    );
  });

  it("② 请求形状：POST body = {type,name,description}", async () => {
    const backend = boot();
    await openDialogAndFillName();
    fireEvent.click(byAnchor("asset-center-add-entity-submit"));
    await waitFor(() => {
      const post = backend
        .callsTo("/api/asset-center/entities")
        .find((call) => call.method === "POST");
      expect(post).toBeTruthy();
    });
    const post = backend
      .callsTo("/api/asset-center/entities")
      .find((call) => call.method === "POST");
    expect(post?.body).toEqual({ type: "character", name: "新主体甲", description: "" });
  });
});
