/**
 * P-124/M3：`local-changes-blocked` 那一档的「重载二次确认」。
 *
 * ★ P-162（2026-10-22）：两块导入入口已从 UI 撤下，驱动入口改为剩下的**资产行**
 * （`onPickAsset` 抛真实形状的 `MediaImportCardCreatedError`）；底层链与 reload
 * 覆盖保留，断言面不动。
 *
 * 背景（e1 2026-10-20）：
 * - 本页有未保存改动时导入 ⇒ `pullAfterCreate` 回 `blocked-local-changes`，**没有 GET**；
 * - 版本凭证仍停在建卡前 ⇒ **保存此刻不可能成功**；唯一实际出口是重载，而重载会丢本地改动；
 * - 所以 `AddNodeMenu` 的重载钮必须先「上膛」，第二次点击才真重载，文案改成
 *   「确认重载（会丢弃未保存改动）」——不许一键无声丢。
 *
 * 本件是 **v3 专测**：当前未修产品没有 `CanvasCreateRefreshProvider`／重载出口，
 * 红证按规则只能是「找不到按钮」，不收；所以用运行时探测，当前 skip、v3 上运行。
 * 当前产品的红证保留在 P-124 红证记录（2026-10-20，不入本仓）（v2），本件不冒充红证。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ComponentType, ReactNode } from "react";

import { AddNodeMenu } from "./AddNodeMenu";
import * as refreshModule from "./canvasRefresh";
import { MediaImportCardCreatedError } from "../upload/mediaImport";
import type { MediaAssetOption } from "../upload/mediaKinds";

const createRefreshModule = refreshModule as unknown as {
  CanvasCreateRefreshProvider?: ComponentType<{ value: unknown; children: ReactNode }>;
};

const hasCreateRefresh =
  createRefreshModule.CanvasCreateRefreshProvider !== undefined;

const SCREEN_POSITION = { x: 400, y: 300 };
const FLOW_POSITION = { x: 120, y: 80 };

const BLOCKED_ASSET: MediaAssetOption = {
  assetId: "a1",
  path: "image/alpha.png",
  name: "alpha.png",
};

function noopProps() {
  return {
    position: SCREEN_POSITION,
    flowPosition: FLOW_POSITION,
    onClose: vi.fn(),
    onCreateTextNode: vi.fn(async () => {}),
    listWorkflows: vi.fn(async () => []),
    onCreateGenerationTask: vi.fn(async () => {}),
    listAssets: vi.fn(async () => [BLOCKED_ASSET]),
    onPickAsset: vi.fn(async () => {}),
    onUploadFile: vi.fn(async () => {}),
  };
}

/**
 * ★ P-162：驱动入口从已撤下的「从磁盘路径导入」改成剩下的资产行。
 *
 * 菜单的重载出口判据是 `MediaImportCardCreatedError`（类型判，不看文案）；P-162 之后
 * 导入 UI 不再可达，但**底层链与 reload 覆盖保留**——这里由宿主 `onPickAsset` 抛出
 * 真实形状的 `local-changes-blocked` 错误，把那一档的 UI 面钉住。
 */
async function openBlockedAssetPick(): Promise<{
  reload: ReturnType<typeof vi.fn>;
  onClose: ReturnType<typeof vi.fn>;
}> {
  const reload = vi.fn(async () => {});
  const onClose = vi.fn();
  const createRefresh = {
    pull: vi.fn(async () => "blocked-local-changes"),
    hasNode: vi.fn(() => false),
    noteCardCreated: vi.fn(),
    reload,
  };
  const props = {
    ...noopProps(),
    onClose,
    onPickAsset: vi.fn(async () => {
      throw new MediaImportCardCreatedError(
        "local-changes-blocked",
        ["media-1"],
        "媒体卡已经建好（media-1）——已建卡，但本页还有未保存的改动，" +
          "这次没有套服务端的画布（本地改动原样保留）。注意：此刻保存不可能成功" +
          "（服务端版本已被建卡推进）；只能重新加载，而重载会丢弃本页未保存的改动。",
      );
    }),
  };
  const Provider = createRefreshModule.CanvasCreateRefreshProvider;

  render(
    Provider === undefined ? (
      <AddNodeMenu {...props} />
    ) : (
      <Provider value={createRefresh}>
        <AddNodeMenu {...props} />
      </Provider>
    ),
  );

  fireEvent.click(screen.getByText("图片"));
  const menu = document.querySelector('[data-action-ui-id="canvas.add-node-menu"]');
  if (!(menu instanceof HTMLElement)) throw new Error("添加节点菜单没出现");
  fireEvent.click(await screen.findByText(BLOCKED_ASSET.name));

  await waitFor(() =>
    expect(screen.getByText(/保存不可能成功/)).toBeInTheDocument(),
  );
  return { reload, onClose };
}

describe.skipIf(!hasCreateRefresh)("P-124/M3：blocked-local-changes 的重载二次确认", () => {
  afterEach(() => cleanup());

  it("第一次点只上膛、第二次才真重载；按钮文案写明会丢弃未保存改动", async () => {
    const { reload, onClose } = await openBlockedAssetPick();
    const button = screen.getByRole("button", { name: "重新加载" });
    expect(button).not.toBeNull();

    fireEvent.click(button);
    expect(reload).not.toHaveBeenCalled();
    const armed = screen.getByRole("button", { name: "确认重载（会丢弃未保存改动）" });
    expect(armed).not.toBeNull();

    fireEvent.click(armed);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });
});
