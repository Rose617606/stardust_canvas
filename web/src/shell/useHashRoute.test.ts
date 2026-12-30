/** 极简 hash 路由的契约。
 *
 * 为什么是 hash 而不是 history：**产品最终跑在 Electron 里**（`file://` 装载），
 * `history.pushState` 那条路在 `file://` 下刷新即 404；hash 不吃服务器路由。
 * 为什么自研而不是引路由库：全仓零路由依赖，八页不需要嵌套/守卫/loader——
 * 引一个库进包（`package.json` 是打包面）换不来什么。
 */

import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  pageHash,
  readPageIdFromHash,
  readShellRouteFromHash,
  shellRouteHash,
  useHashRoute,
} from "./useHashRoute";
import { DEFAULT_SHELL_PAGE_ID } from "./shellConstants";

describe("readPageIdFromHash（纯函数）", () => {
  it("空 hash ⇒ 默认页", () => {
    expect(readPageIdFromHash("")).toBe(DEFAULT_SHELL_PAGE_ID);
  });

  it("空串以外的空写法也 ⇒ 默认页", () => {
    expect(readPageIdFromHash("#")).toBe(DEFAULT_SHELL_PAGE_ID);
    expect(readPageIdFromHash("#/")).toBe(DEFAULT_SHELL_PAGE_ID);
    expect(readPageIdFromHash("#/   ")).toBe(DEFAULT_SHELL_PAGE_ID);
  });

  it("认得出的页 ⇒ 那一页", () => {
    expect(readPageIdFromHash("#/assets")).toBe("assets");
    expect(readPageIdFromHash("#/preferences")).toBe("preferences");
  });

  it("★ 认不出的 hash 一律兜底到默认页（不许白屏、不许抛）", () => {
    expect(readPageIdFromHash("#/nope")).toBe(DEFAULT_SHELL_PAGE_ID);
    expect(readPageIdFromHash("#nonsense")).toBe(DEFAULT_SHELL_PAGE_ID);
    expect(readPageIdFromHash("#/workspace/extra")).toBe(DEFAULT_SHELL_PAGE_ID);
  });

  it("大小写不敏感、两侧留白不算数（粘贴来的 hash 花样多）", () => {
    expect(readPageIdFromHash("#/Assets")).toBe("assets");
    expect(readPageIdFromHash("  #/assets  ")).toBe("assets");
  });
});

describe("readShellRouteFromHash（带参形态 —— 项目详情那一跳）", () => {
  it("项目页的第二段＝路径参数（按百分号解码回来）", () => {
    expect(readShellRouteFromHash("#/projects/D%3A%5Croot%5Cone")).toEqual({
      pageId: "projects",
      param: "D:\\root\\one",
    });
  });

  it("没有第二段 ⇒ param 为 null（八页的旧形态一字未变）", () => {
    expect(readShellRouteFromHash("#/projects")).toEqual({ pageId: "projects", param: null });
    expect(readShellRouteFromHash("#/assets")).toEqual({ pageId: "assets", param: null });
  });

  it("★ 只有项目页吃参数：**别的页**第二段一律当没写（回默认页）", () => {
    // Why 收窄到一张白名单：否则 `#/workspace/extra` 会变成"工作台带参数"——
    // 那是给不存在的第二级开门（旧契约的判据是"多段一律当没写"，见 readPageIdFromHash）。
    expect(readShellRouteFromHash("#/workspace/extra")).toEqual({
      pageId: DEFAULT_SHELL_PAGE_ID,
      param: null,
    });
    expect(readShellRouteFromHash("#/nope/extra")).toEqual({
      pageId: DEFAULT_SHELL_PAGE_ID,
      param: null,
    });
  });

  it("第三段、空参数、坏编码、纯空白参数 ⇒ 一律当没写（认不出不抛、不白屏）", () => {
    for (const hash of ["#/projects/a/b", "#/projects/", "#/projects/%E0%A4%A", "#/projects/%20"]) {
      expect(readShellRouteFromHash(hash), hash).toEqual({
        pageId: DEFAULT_SHELL_PAGE_ID,
        param: null,
      });
    }
  });

  it("大小写：页名不敏感、参数**原样**（路径大小写归平台判）", () => {
    expect(readShellRouteFromHash("#/Projects/D%3A%5CRoot")).toEqual({
      pageId: "projects",
      param: "D:\\Root",
    });
  });
});

describe("shellRouteHash", () => {
  it("不带参＝旧形态；带参＝第二段走 encodeURIComponent", () => {
    expect(shellRouteHash("projects")).toBe("#/projects");
    expect(shellRouteHash("projects", "D:\\根\\一格")).toBe(
      `#/projects/${encodeURIComponent("D:\\根\\一格")}`,
    );
  });

  it("round-trip：带参 hash 喂回去还是同一格", () => {
    const hash = shellRouteHash("projects", "D:\\根 一格\\x");
    expect(readShellRouteFromHash(hash)).toEqual({ pageId: "projects", param: "D:\\根 一格\\x" });
  });
});

describe("pageHash", () => {
  it("页 id ⇒ 规范 hash", () => {
    expect(pageHash("workspace")).toBe("#/workspace");
    expect(pageHash("assets")).toBe("#/assets");
  });

  it("round-trip：pageHash 喂回 readPageIdFromHash 还是同一页", () => {
    expect(readPageIdFromHash(pageHash("projects"))).toBe("projects");
  });
});

describe("useHashRoute（hook）", () => {
  it("起手读当前 hash", () => {
    window.location.hash = "#/assets";
    const { result } = renderHook(() => useHashRoute());
    expect(result.current.pageId).toBe("assets");
    window.location.hash = "";
  });

  it("hashchange 会推动页切换", () => {
    window.location.hash = "";
    const { result } = renderHook(() => useHashRoute());
    expect(result.current.pageId).toBe(DEFAULT_SHELL_PAGE_ID);

    act(() => {
      window.location.hash = pageHash("models");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(result.current.pageId).toBe("models");
    window.location.hash = "";
  });

  it("navigate 改的是 hash（浏览器前进后退因此天然可用）", () => {
    window.location.hash = "";
    const { result } = renderHook(() => useHashRoute());
    act(() => {
      result.current.navigate("skills");
    });
    expect(window.location.hash).toBe(pageHash("skills"));
    expect(result.current.pageId).toBe("skills");
    window.location.hash = "";
  });

  it("navigate 带参 ⇒ hash 带第二段；不带参 ⇒ 第二段被清掉（回列表）", () => {
    window.location.hash = "";
    const { result } = renderHook(() => useHashRoute());
    act(() => {
      result.current.navigate("projects", "D:\\根\\一格");
    });
    expect(window.location.hash).toBe(shellRouteHash("projects", "D:\\根\\一格"));
    expect(result.current.pageId).toBe("projects");
    expect(result.current.param).toBe("D:\\根\\一格");
    act(() => {
      result.current.navigate("projects");
    });
    expect(window.location.hash).toBe("#/projects");
    expect(result.current.param).toBeNull();
    window.location.hash = "";
  });

  it("起手读带参 hash（刷新/直链进详情页那一跳）", () => {
    window.location.hash = shellRouteHash("projects", "D:\\根\\一格");
    const { result } = renderHook(() => useHashRoute());
    expect(result.current.pageId).toBe("projects");
    expect(result.current.param).toBe("D:\\根\\一格");
    window.location.hash = "";
  });
});

describe("隐藏页（只进路由，不进侧栏）", () => {
  it("★ 三页都能从 hash 认出", () => {
    expect(readPageIdFromHash("#/login")).toBe("login");
    expect(readPageIdFromHash("#/account")).toBe("account");
    expect(readPageIdFromHash("#/subscription")).toBe("subscription");
  });

  it("★ 隐藏页不吃第二段：#/login/x 按老口径回落默认页", () => {
    for (const hash of ["#/login/x", "#/account/x", "#/subscription/x", "#/login/"]) {
      expect(readShellRouteFromHash(hash), hash).toEqual({
        pageId: DEFAULT_SHELL_PAGE_ID,
        param: null,
      });
    }
  });

  it("pageHash 与 navigate 都支持隐藏页", () => {
    expect(pageHash("login")).toBe("#/login");
    expect(pageHash("subscription")).toBe("#/subscription");

    window.location.hash = "";
    const { result } = renderHook(() => useHashRoute());
    // ★ 两个方向都要能走：`navigate` 的入参类型含隐藏页（页面里点得进登录页），
    //   而侧栏渲染不读这张表（隐藏页不出现）——后者由 AppSidebar/shellConstants 的用例钉。
    act(() => {
      result.current.navigate("account");
    });
    expect(window.location.hash).toBe("#/account");
    expect(result.current.pageId).toBe("account");

    act(() => {
      result.current.navigate("login");
    });
    expect(window.location.hash).toBe("#/login");
    expect(result.current.pageId).toBe("login");
    window.location.hash = "";
  });
});
