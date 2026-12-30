/** `MediaAssetPicker` 的单测 —— 期望值来自实读坐标与语言包。
 *
 * 钉的四件事（每一件都是"改坏了会红"）：
 * ① 清单三态（还没列过 / 列回来是空的 / 有行）分得开；
 * ② 行上的两格就是 显示名 + assetPath（那是建卡时写进去的那一格）；
 * ③ `accept` 只是提示、选完再判一次类型（不在范围内当场报、不发起上传）；
 * ④ 忙时按钮禁用、文案换「上传中…」。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MediaAssetPicker } from "./MediaAssetPicker";
import type { MediaAssetOption } from "./mediaKinds";
import { MEDIA_IMPORT_FORM_LABELS } from "./mediaImport";
import { MEDIA_PICKER_CHOOSE_FILE } from "./uploadConstants";

const ROWS: MediaAssetOption[] = [
  { assetId: "a1", path: "image/alpha.png", name: "alpha.png" },
  { assetId: "a2", path: "image/zeta.png", name: "zeta.png" },
];

function renderPicker(overrides: Partial<React.ComponentProps<typeof MediaAssetPicker>> = {}) {
  const onPick = vi.fn();
  const onUploadFile = vi.fn();
  const onImport = vi.fn();
  const view = render(
    <MediaAssetPicker
      kind="image"
      assets={ROWS}
      busy={false}
      onPick={onPick}
      onUploadFile={onUploadFile}
      onImport={onImport}
      {...overrides}
    />,
  );
  return { onPick, onUploadFile, onImport, ...view };
}

afterEach(() => {
  cleanup();
});

describe("MediaAssetPicker", () => {
  it("头部：选择资源 · 图片（标题取语言包）", () => {
    renderPicker();
    expect(screen.getByText("选择资源")).toBeInTheDocument();
    expect(screen.getByText("· 图片")).toBeInTheDocument();
  });

  it("每行两格：显示名 + assetPath；assetPath 原样（建卡时用的就是它）", () => {
    const { container } = renderPicker();
    const list = container.querySelector(".add-node-menu-list") as HTMLElement;

    expect(Array.from(list.children).map((child) => child.tagName)).toEqual(["BUTTON", "BUTTON"]);
    const rows = Array.from(list.children) as HTMLElement[];
    expect(rows[0].textContent).toBe("alpha.pngimage/alpha.png");
    expect(rows[1].textContent).toBe("zeta.pngimage/zeta.png");
  });

  it("点一行 → onPick(那一行)；忙时点不动", () => {
    const { onPick } = renderPicker();

    fireEvent.click(screen.getByText("alpha.png"));
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onPick).toHaveBeenCalledWith(ROWS[0]);
  });

  it("还没列过 / 列回来是空的：两句不同的话（分得开）", () => {
    const { unmount } = renderPicker({ assets: null });
    expect(screen.getByText("正在读工作区的资产…")).toBeInTheDocument();
    unmount();

    renderPicker({ assets: [] });
    expect(screen.getByText("没有符合条件的资源")).toBeInTheDocument();
  });

  it("文件框：accept 按支取 `MEDIA_FILE_ACCEPT` 那一串", () => {
    const { container } = renderPicker({ kind: "video" });
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;

    expect(input.accept).toBe(".mp4,.mov,.avi,.mkv,.webm");
    expect(input.multiple).toBe(false);
  });

  it("选一个对得上的文件 → onUploadFile(那个文件)", () => {
    const { container, onUploadFile } = renderPicker();
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(["x"], "photo.png", { type: "image/png" });

    fireEvent.change(input, { target: { files: [file] } });

    expect(onUploadFile).toHaveBeenCalledTimes(1);
    expect(onUploadFile).toHaveBeenCalledWith(file);
  });

  it("★ 类型不在范围内：不发起上传，当场报「xx 类型不在允许范围内」", () => {
    const { container, onUploadFile } = renderPicker();
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;

    fireEvent.change(input, { target: { files: [new File(["x"], "clip.mp4", { type: "video/mp4" })] } });

    expect(onUploadFile).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toBe("clip.mp4 类型不在允许范围内");
  });

  it("忙：按钮禁用 + 文案换成「上传中…」；行也点不动", () => {
    const { onPick } = renderPicker({ busy: true });
    const button = document.querySelector('[data-action-ui-id="asset-picker.upload.pick"]');

    expect(button).not.toBeNull();
    expect(button!.closest("button")).toBeDisabled();
    expect(screen.getByText("上传中…")).toBeInTheDocument();
    expect(screen.queryByText("选择文件")).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("alpha.png"));
    expect(onPick).not.toHaveBeenCalled();
  });
});

// ── ★ P-162（2026-10-22 用户拍板）：两块导入入口已撤下 ───────────────────────
//
// 产品语义：这一屏只留「选择文件」＋资产行；「从磁盘路径导入」「从链接导入」两块
// 入口及其表单从渲染树里撤下（不是禁用）。底层链（`mediaImport.ts`、网关导入路由、
// MCP `import-url`）未动，`onImport` prop 仍留在可选契约上、本件不消费。

describe("MediaAssetPicker · P-162：导入入口已撤下", () => {
  it("两块入口不在（从磁盘路径导入 / 从链接导入），也没有导入表单（textarea）", () => {
    renderPicker();

    expect(screen.queryByText(MEDIA_IMPORT_FORM_LABELS.external)).not.toBeInTheDocument();
    expect(screen.queryByText(MEDIA_IMPORT_FORM_LABELS.url)).not.toBeInTheDocument();
    expect(document.querySelector('[data-action-ui-id="media-import-external"]')).toBeNull();
    expect(document.querySelector('[data-action-ui-id="media-import-url"]')).toBeNull();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("只剩「选择文件」＋资产行（入口不是被禁用，而是从渲染树里撤下）", () => {
    renderPicker();

    expect(screen.getByText(MEDIA_PICKER_CHOOSE_FILE)).toBeInTheDocument();
    expect(screen.getByText("alpha.png")).toBeInTheDocument();
    expect(screen.getByText("zeta.png")).toBeInTheDocument();
  });

  it("忙时同样不出现（没有可以连点的导入入口）", () => {
    renderPicker({ busy: true });

    expect(screen.queryByText(MEDIA_IMPORT_FORM_LABELS.external)).not.toBeInTheDocument();
    expect(screen.queryByText(MEDIA_IMPORT_FORM_LABELS.url)).not.toBeInTheDocument();
    expect(document.querySelector('[data-action-ui-id="media-import-external"]')).toBeNull();
  });

  it("传 onImport 与否都不影响渲染（prop 保留在契约上，本件不消费）", () => {
    const { unmount } = renderPicker({ onImport: vi.fn() });

    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByText(MEDIA_PICKER_CHOOSE_FILE)).toBeInTheDocument();
    unmount();

    renderPicker();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});

// ── ★ P-359（根 P-271）：两条路并存 —— 「新建空白卡」＋「选择文件」 ─────────
//
// 用户原话「我现在不选文件建立不了节点 懂了吗」；e1 判 P0。判据是 P-271 那条
// 「添加入口给出两条路（空节点／选文件），三类型一致」——空卡那一路不碰文件框、
// 不碰资产行，点击即回调；旧宿主不传这个 prop 时一个像素都不多（既有用例照旧）。

describe("MediaAssetPicker · P-359：新建空白卡（不选文件那一路）", () => {
  it("给了 onCreateBlankCard ⇒ 出现「新建空白卡」，点一下只回调、不打开文件框", () => {
    const onCreateBlankCard = vi.fn();
    renderPicker({ onCreateBlankCard });

    const button = document.querySelector('[data-action-ui-id="asset-picker.create-blank"]');
    expect(button).not.toBeNull();
    expect(button!.textContent).toContain("新建空白卡");
    // 两条路并存：选择文件仍在（不是二选一）。
    expect(screen.getByText(MEDIA_PICKER_CHOOSE_FILE)).toBeInTheDocument();

    fireEvent.click(button as HTMLElement);
    expect(onCreateBlankCard).toHaveBeenCalledTimes(1);
  });

  it("不传 onCreateBlankCard ⇒ 这一条不画（旧宿主/单测不受影响）", () => {
    renderPicker();
    expect(document.querySelector('[data-action-ui-id="asset-picker.create-blank"]')).toBeNull();
  });

  it("列清单失败（assets=null / 空表）时空白卡入口仍在——它不依赖资产清单", () => {
    const onCreateBlankCard = vi.fn();
    const { unmount } = renderPicker({ assets: null, onCreateBlankCard });
    fireEvent.click(
      document.querySelector('[data-action-ui-id="asset-picker.create-blank"]') as HTMLElement,
    );
    expect(onCreateBlankCard).toHaveBeenCalledTimes(1);
    unmount();

    renderPicker({ assets: [], onCreateBlankCard });
    expect(document.querySelector('[data-action-ui-id="asset-picker.create-blank"]')).not.toBeNull();
  });

  it("忙时点不动（与另两条入口同一道忙闸）", () => {
    const onCreateBlankCard = vi.fn();
    renderPicker({ busy: true, onCreateBlankCard });

    const button = document.querySelector('[data-action-ui-id="asset-picker.create-blank"]');
    expect(button!.closest("button")).toBeDisabled();
    fireEvent.click(button as HTMLElement);
    expect(onCreateBlankCard).not.toHaveBeenCalled();
  });
});
