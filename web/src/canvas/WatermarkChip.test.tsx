/** 水印 chip（A11 · R 族第 5 条口的界面面）。期望值两条来源（不是照我们的实现反推）：
 *
 * ① **chip 与设置页那一节**（打包产物中按组件名可搜，转述）：
 *    - chip：`CanvasWatermarkChip`——`aria-label`／`title` 都是
 *      `canvas.watermark.settings`（zh「水印设置」），埋点
 *      `data-action-ui-id="canvas.watermark-settings"`；
 *    - 开关：`SettingRow` 一族——名「去除水印」、说明＝常量 `WATERMARK_REMOVE_DESC`
 *      的文本、开关值逐字 `checked = !(watermarkEnabled ?? true)`、
 *      埋点 `settings.remove-watermark-toggle`；
 *    - 状态行 `aria-live="polite"`＋「当前：有水印／无水印」。
 * ② **我方后端**：`POST /api/watermark/config` 回 `{ok, enabled}`（`watermark_config.py:122`）。
 *
 * ★ 本包**不做**「开关关掉就把 chip 整个隐藏」那条——
 * 见 `watermarkConstants.ts` 件头第 2 条；**最后一例**（本文件第 11 例，`describe「那条不抄的规则」`）把这条钉住
 *（不是漏抄，是有意不抄）。
 */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  WATERMARK_ENABLED_STORAGE_KEY,
  WATERMARK_REMOVE_DESC,
  WATERMARK_REMOVE_LABEL,
} from "./watermarkConstants";
import { WatermarkApiError, type WatermarkClient } from "./watermarkApi";
import { WatermarkChip, WatermarkDialog } from "./WatermarkChip";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

function makeClient(options: { fail?: boolean } = {}) {
  const setWatermarkEnabled = vi.fn(async (enabled: boolean) => {
    if (options.fail) {
      throw new WatermarkApiError(500, "INTERNAL_ERROR", "boom");
    }
    return { ok: true, enabled };
  });
  return { client: { setWatermarkEnabled } as WatermarkClient, setWatermarkEnabled };
}

describe("WatermarkChip：形态与埋点（逐字）", () => {
  it("chip 上屏：无障碍名／提示＝「水印设置」，埋点＝ canvas.watermark-settings", () => {
    const { client } = makeClient();
    render(<WatermarkChip client={client} />);

    const chip = screen.getByTestId("canvas-watermark-settings");
    expect(chip.getAttribute("aria-label")).toBe("水印设置");
    expect(chip.getAttribute("title")).toBe("水印设置");
    expect(chip.getAttribute("data-action-ui-id")).toBe("canvas.watermark-settings");
    expect(chip.textContent).toContain("水印设置");
  });

  it("挂载期**没存过值** ⇒ 一个请求都不发（不拿默认值去盖网关自己那份）", () => {
    const { client, setWatermarkEnabled } = makeClient();
    render(<WatermarkChip client={client} />);

    expect(setWatermarkEnabled).not.toHaveBeenCalled();
  });
});

describe("WatermarkChip：开关面（照设置页那一节逐字）", () => {
  it("点开 ⇒ 「去除水印」＋逐字说明＋role=switch（未选中＝有水印）＋状态行", async () => {
    const { client } = makeClient();
    render(<WatermarkChip client={client} />);

    fireEvent.click(screen.getByTestId("canvas-watermark-settings"));

    expect(await screen.findByText(WATERMARK_REMOVE_LABEL)).toBeTruthy();
    expect(screen.getByText(WATERMARK_REMOVE_DESC)).toBeTruthy();
    const toggle = screen.getByTestId("settings.remove-watermark-toggle");
    expect(toggle.getAttribute("role")).toBe("switch");
    // `checked = !(watermarkEnabled ?? true)`——默认开 ⇒ 这颗**未选中**。
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect(screen.getByTestId("watermark-status").textContent).toBe("当前：有水印");
  });

  it("拨开关 ⇒ POST 一次 false（那一跳是 `set(watermarkEnabled, !checked)`）；状态行翻转", async () => {
    const { client, setWatermarkEnabled } = makeClient();
    render(<WatermarkChip client={client} />);
    fireEvent.click(screen.getByTestId("canvas-watermark-settings"));

    fireEvent.click(screen.getByTestId("settings.remove-watermark-toggle"));

    await waitFor(() => expect(setWatermarkEnabled).toHaveBeenCalledWith(false));
    await waitFor(() =>
      expect(screen.getByTestId("watermark-status").textContent).toBe("当前：无水印"),
    );
    expect(screen.getByTestId("settings.remove-watermark-toggle").getAttribute("aria-checked")).toBe(
      "true",
    );
  });

  it("拨回去 ⇒ POST true（再点一次不该只发同一个值）", async () => {
    const { client, setWatermarkEnabled } = makeClient();
    render(<WatermarkChip client={client} />);
    fireEvent.click(screen.getByTestId("canvas-watermark-settings"));
    const toggle = screen.getByTestId("settings.remove-watermark-toggle");

    fireEvent.click(toggle);
    await waitFor(() => expect(setWatermarkEnabled).toHaveBeenCalledTimes(1));
    fireEvent.click(toggle);

    await waitFor(() => expect(setWatermarkEnabled).toHaveBeenLastCalledWith(true));
    await waitFor(() =>
      expect(screen.getByTestId("watermark-status").textContent).toBe("当前：有水印"),
    );
  });

  it("写失败 ⇒ role=alert ＋「水印设置更新失败」（不静默）", async () => {
    const { client } = makeClient({ fail: true });
    render(<WatermarkChip client={client} />);
    fireEvent.click(screen.getByTestId("canvas-watermark-settings"));

    fireEvent.click(screen.getByTestId("settings.remove-watermark-toggle"));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("水印设置更新未成功");
    expect(alert.textContent).toContain("boom");
  });
});

describe("WatermarkChip：那份「用户上次的选择」（落盘值）", () => {
  it("存过 false ⇒ 挂载时推一次（对位主进程「网关起来时把落盘值推一次」），开关初值选中", async () => {
    const { client, setWatermarkEnabled } = makeClient();
    window.localStorage.setItem(WATERMARK_ENABLED_STORAGE_KEY, "false");

    render(<WatermarkChip client={client} />);

    await waitFor(() => expect(setWatermarkEnabled).toHaveBeenCalledWith(false));
    fireEvent.click(screen.getByTestId("canvas-watermark-settings"));
    await waitFor(() =>
      expect(screen.getByTestId("settings.remove-watermark-toggle").getAttribute("aria-checked")).toBe(
        "true",
      ),
    );
    expect(screen.getByTestId("watermark-status").textContent).toBe("当前：无水印");
  });

  it("拨过一次就落盘（刷新后 UI 不再显示错的旧值）", async () => {
    const { client, setWatermarkEnabled } = makeClient();
    render(<WatermarkChip client={client} />);
    fireEvent.click(screen.getByTestId("canvas-watermark-settings"));

    fireEvent.click(screen.getByTestId("settings.remove-watermark-toggle"));

    await waitFor(() =>
      expect(window.localStorage.getItem(WATERMARK_ENABLED_STORAGE_KEY)).toBe("false"),
    );
    expect(setWatermarkEnabled).toHaveBeenCalledWith(false);
  });

  it("存过 true ⇒ 也推一次（推的判据是「存过没存过」，不是值本身）", async () => {
    const { client, setWatermarkEnabled } = makeClient();
    window.localStorage.setItem(WATERMARK_ENABLED_STORAGE_KEY, "true");

    render(<WatermarkChip client={client} />);

    await waitFor(() => expect(setWatermarkEnabled).toHaveBeenCalledWith(true));
  });

  it("存的值是垃圾 ⇒ 当没存过（不发请求、不炸）", () => {
    const { client, setWatermarkEnabled } = makeClient();
    window.localStorage.setItem(WATERMARK_ENABLED_STORAGE_KEY, "maybe");

    render(<WatermarkChip client={client} />);

    expect(setWatermarkEnabled).not.toHaveBeenCalled();
  });
});

describe("WatermarkChip：那条**不抄**的规则（登记在报告栏 4）", () => {
  it("水印关掉之后 chip 仍在——那条不做的规则会 return null（本仓没有设置页兜底）",
    async () => {
      const { client, setWatermarkEnabled } = makeClient();
      render(<WatermarkChip client={client} />);
      fireEvent.click(screen.getByTestId("canvas-watermark-settings"));

      fireEvent.click(screen.getByTestId("settings.remove-watermark-toggle"));
      await waitFor(() => expect(setWatermarkEnabled).toHaveBeenCalledWith(false));

      // 关掉之后：chip 还在（还能开回来），面板也还在（不把人锁在"关"上）。
      expect(screen.getByTestId("canvas-watermark-settings")).toBeInTheDocument();
      expect(screen.getByTestId("watermark-panel")).toBeInTheDocument();
    });
});

describe("WatermarkDialog（2026-10-30 拆出的浮面，供画布工具清单复用）", () => {
  it("open=false ⇒ 整件不画；open ⇒ 面板上屏；关闭钮只发 onClose（开合归宿主）", async () => {
    const { client } = makeClient();
    const onClose = vi.fn();
    const view = render(<WatermarkDialog open={false} onClose={onClose} client={client} />);
    expect(screen.queryByTestId("watermark-panel")).toBeNull();

    view.rerender(<WatermarkDialog open onClose={onClose} client={client} />);
    expect(screen.getByTestId("watermark-panel")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("watermark-close"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
