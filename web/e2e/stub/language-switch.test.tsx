/**
 * 哨兵 · T-03 顶栏「语言切换」—— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B T-03「顶栏：语言切换」→ 期望「界面换语言」（★ **期望保留、不缩水**——
 *   e1 裁定 2026-10-17：那是**用户视角的判据**，差记「现状」列）。
 * ★ **现状与缺口（读源登记，`TopbarLanguageMenu.tsx` 头注逐字）**：本仓**没有 i18n
 *   字符串层**——该设置落的是**后端侧语言**，**界面文案不翻转**（P-01 诚实化后菜单报
 *   「已经记下：English（界面仍为中文）」，不再暗示界面会翻）。⇒ 台账现状列＝「部分：
 *   后端侧语言已落＋界面文案不翻转（i18n 字符串层未建，偏离登记在案）」。本哨兵钉
 *   **实际契约**：请求打到后端语言口 ＋ 状态行如实回执；
 *   **不**断言"界面文案变了"（那是 i18n 层未建的缺口，非本功能行为）。
 * ★ **到来信号**：**i18n 字符串层落地那天**，本条改钉「通」——加"切换后界面文案真翻转"
 *   的断言（届时按新契约复走，同钉缺哨兵的复走流程）。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— trigger 在 DOM；点开菜单两档（中文／English）在位
 *   ② 请求对   —— `POST /api/i18n/lang`（结尾锚定，防后缀漂移）
 *   ③ 结果可见 —— 状态行「已经记下：English（界面仍为中文）」
 *
 * 覆盖面：切换链（点 English 档；**成功档**）。
 * 不覆盖面：中文档／失败档（`setLanguage` 抛 ⇒「设置失败：…」那句，另立）；"界面文案
 *           翻转"＝**i18n 层未建的缺口**（非漏测；见上「现状与缺口」）；真机可达归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`misc/miscApi.ts` 的端点注释逐字
 *      （「`POST /api/i18n/lang`——200 `{ok, lang}`」）。
 * 有牙：已演练（2026-10-17）——阴性对照：断开 i18n 口 ⇒「已应用：English」必红、
 *   请求层仍绿；证据＝E 盘《桩层T03-对照-断i18n口必红.txt》。P-01 诚实化后断言改为
 *   「已经记下：English（界面仍为中文）」；牙仍是同一颗（断开 i18n 口即无状态行）。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { byAnchor } from "../helpers/anchors";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

function boot() {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "POST", path: "/api/i18n/lang", respond: { ok: true, lang: "en" } },
  ]);
  render(<App />);
  return backend;
}

async function openMenuAndPickEnglish(): Promise<void> {
  // 键盘触发（Enter）＝与既有测试同款（避 jsdom 下 Radix 的 pointer 差异——
  // T-02 的同一形态；`fireEvent.click` 开不了 Radix 菜单）。
  fireEvent.keyDown(byAnchor("topbar.language-trigger"), { key: "Enter" });
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="topbar.language-en"]')).not.toBeNull(),
  );
  fireEvent.click(byAnchor("topbar.language-en"));
}

describe("哨兵 T-03 · 顶栏语言切换", () => {
  it("①③ 点开菜单 → 选 English ⇒ 状态行「已经记下：English（界面仍为中文）」", async () => {
    boot();
    await openMenuAndPickEnglish();
    await waitFor(() =>
      expect(document.body.textContent ?? "").toContain("已经记下：English（界面仍为中文）"),
    );
  });

  it("② 请求形状：POST /api/i18n/lang（结尾锚定）", async () => {
    const backend = boot();
    await openMenuAndPickEnglish();
    const i18nPath = (call: { url: string }): string =>
      new URL(call.url, "http://sentinel.local").pathname;
    await waitFor(() =>
      expect(
        backend.calls.filter((call) => i18nPath(call).endsWith("/api/i18n/lang")).length,
      ).toBeGreaterThan(0),
    );
    const call = backend.calls.find((candidate) => i18nPath(candidate).endsWith("/api/i18n/lang"));
    expect(call?.method).toBe("POST");
  });
});
