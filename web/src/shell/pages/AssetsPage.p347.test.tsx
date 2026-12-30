/** 资产页 · P-347 的**页级**验收：开页（不点任何入口）就能看见在册生成物。
 *
 * ## 为什么要单独一份、且**不桩**项目文件列表
 *
 * `AssetsPage.test.tsx` 把顶层两块全部打桩，测的是"页"（谁在哪儿、什么时候挂）；
 * P-347 的判据在**真列表 + 真客户端契约**这一层：`GET /api/assets` 回来的行必须真的
 * 长在首屏上。所以这里注入假客户端、让真 `ProjectFilesView` 挂着跑。
 *
 * ★ 2026-10-30 重排后：项目文件视图＝一张表（`ProjectFilesView`），默认落点仍是项目文件，
 *   所以"开页即见在册文件"这条用户验收继续成立（`AssetsPage.tsx` 的
 *   `DEFAULT_ASSETS_SECTION_ID`）。
 *
 * ## 钉的三件（对应 P-347 交付要求）
 *
 * ① **正常列表**：两条生成物（图 `1,385,768 B` / 视频 `832,769 B`）开页可见——
 *    真机读数见问题总表 P-347（`GET /api/assets` 3 条，其中生成物 2 条）；
 * ② **空列表**：一条都没有 ⇒ 「没有资产行」（空态不是白屏）；
 * ③ **字段缺失/异常值不炸**：`name` / `fileSize` / `tagIds` 缺或类型不对的行照常渲染
 *    （回退到 `path`，大小格显示「—」），不抛异常——外部回体按不可信输入处置。
 *
 * ★ 数据源与形状：`AssetSurfaceRecord`（`assetSurface/assetSurfaceConstants.ts`）；
 *   后端 `GET /api/assets` 的 30 键投影（`src/canvas/asset_info.py`）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";

import type { AssetSurfaceClientLike, AssetSurfaceRecord } from "../../assetSurface/assetSurfaceApi";
import { ASSET_LIST_EMPTY_TEXT } from "../../assetSurface/assetSurfaceConstants";
import {
  PROJECT_FILES_PLACEHOLDER,
} from "../../assetSurface/projectFilesConstants";
import { AssetsPage, type AssetsPageClients } from "./AssetsPage";

afterEach(cleanup);

/** 真机那两条生成物的形状（P-347 证据表，字节数逐字）。 */
const IMAGE_ROW: AssetSurfaceRecord = {
  id: "e38523a3-0000-0000-0000-000000000000",
  path: "output_files/comfyui/4592235c-0000-0000-0000-000000000000/flux3_klein_t2i_00013_.png",
  type: "image",
  name: "flux3_klein_t2i_00013_.png",
  time: "2026-10-29T01:45:36.000Z",
  fileSize: 1_385_768,
  tagIds: [],
  status: "active",
};

const VIDEO_ROW: AssetSurfaceRecord = {
  id: "9dea2204-0000-0000-0000-000000000000",
  path: "output_files/comfyui/d94e8e56-0000-0000-0000-000000000000/MiniMax_H3_00007_.mp4",
  type: "video",
  name: "MiniMax_H3_00007_.mp4",
  time: "2026-10-29T02:38:30.000Z",
  fileSize: 832_769,
  tagIds: [],
  status: "active",
};

const PROJECT_ROW: AssetSurfaceRecord = {
  id: "0f0f0f0f-0000-0000-0000-000000000000",
  path: "output_files/comfyui/.project.json",
  type: "text",
  name: ".project.json",
  time: "2026-10-29T01:00:00.000Z",
  fileSize: 128,
  tagIds: [],
  status: "active",
};

function fakeSurfaceClient(rows: readonly AssetSurfaceRecord[]): AssetSurfaceClientLike {
  return {
    listAssets: vi.fn(async () => [...rows]),
    listAssetsByFolder: vi.fn(async () => []),
    createTextAsset: vi.fn(async () => ({ ok: true as const, assetId: "t", path: "t.md" })),
    updateAssetMetadata: vi.fn(async () => ({ ok: true, metadata: {} })),
    updateAssetTags: vi.fn(async () => ({ ok: true, tagIds: [] })),
    updateAssetTagsBatch: vi.fn(async () => ({ ok: true, updatedAssets: [] })),
    mergeCandidate: vi.fn(async () => ({ ok: true as const })),
    removeMissing: vi.fn(async () => ({ ok: true as const })),
    locateMissing: vi.fn(async () => ({ ok: true as const })),
    triggerReconcile: vi.fn(async () => ({ status: "completed" })),
  };
}

/** 只注入本页要用到的账本客户端：项目文件列表默认只用它；项目资产筛选不在本件点。 */
function renderPageWith(rows: readonly AssetSurfaceRecord[]) {
  const clients = {
    assetSurface: fakeSurfaceClient(rows),
  } as unknown as AssetsPageClients;
  return render(<AssetsPage clients={clients} />);
}

describe("资产页 · P-347：在册生成物开页可见（2026-10-30 重排后仍成立）", () => {
  it("★ 开页即见两条生成物（图 1,385,768 B ／ 视频 832,769 B）——不用先切入口", async () => {
    renderPageWith([IMAGE_ROW, VIDEO_ROW, PROJECT_ROW]);

    const rows = await screen.findAllByTestId("project-files-row");
    expect(rows).toHaveLength(3);

    const imageRow = screen
      .getByText("flux3_klein_t2i_00013_.png")
      .closest('[data-testid="project-files-row"]');
    expect(imageRow).not.toBeNull();
    // UX-09（点名改写）：大小/类型改人话上屏（原始字节留 title）。
    expect(imageRow?.textContent).toContain("1.3 MB");
    expect(imageRow?.textContent).toContain("图片");

    const videoRow = screen
      .getByText("MiniMax_H3_00007_.mp4")
      .closest('[data-testid="project-files-row"]');
    expect(videoRow).not.toBeNull();
    expect(videoRow?.textContent).toContain("813.3 KB");
    expect(videoRow?.textContent).toContain("视频");
  });

  it("空列表 ⇒ 「没有资产行」空态（不是白屏、不是错误）", async () => {
    renderPageWith([]);

    expect(await screen.findByText(ASSET_LIST_EMPTY_TEXT)).toBeInTheDocument();
    expect(screen.queryAllByTestId("project-files-row")).toHaveLength(0);
  });

  it("★ 字段缺失/异常值不炸：缺 name/fileSize/tagIds、大小是字符串的行照常上屏", async () => {
    const brokenRows = [
      // 缺 name：回退显示 path
      { id: "b1", path: "output_files/raw/no-name.bin", type: "file", fileSize: 10 },
      // 大小是字符串（外部回体不可信）：该格显示「—」，不抛
      { id: "b2", path: "output_files/raw/bad-size.png", type: "image", name: "bad-size.png", fileSize: "not-a-number" as unknown as number },
      // 连 type/status/tagIds 都没有
      { id: "b3", path: "output_files/raw/bare.dat" },
    ] as unknown as AssetSurfaceRecord[];

    renderPageWith(brokenRows);

    await waitFor(() => expect(screen.getAllByTestId("project-files-row")).toHaveLength(3));
    const rows = screen.getAllByTestId("project-files-row");
    // 缺 name ⇒ 名字格回退到 path（path 那一列同样显示它，所以这里用 textContent 判）
    expect(within(rows[0]).getAllByText("output_files/raw/no-name.bin").length).toBeGreaterThan(0);
    // 异常大小不上屏（格式器只认有限数）⇒ 回退「—」
    expect(rows[1].textContent ?? "").not.toContain("not-a-number");
    expect(rows[1].querySelector('[data-column="size"]')?.textContent).toBe(
      PROJECT_FILES_PLACEHOLDER,
    );
    expect(rows[2].textContent).toContain("output_files/raw/bare.dat");
  });
});
