/** 首页（P-408：照 《Stardust 视觉系统》（2026-10-30） 的首页样张）。
 *
 * 钉七件事：
 * ① **Hero 文案逐字**：日常返回「接着，把想法做成作品。」／首次启动「从一张画布，开始第一部作品。」；
 * ② **Hero 右侧「从素材到作品」视觉**：一个标签、一条信号线、三张场景卡（提示词／图片／成片），
 *    图片与成片**只用真实项目媒材**（没有就只留提示词卡，不画假图）；
 * ③ **最近作品是「标题／时间／操作」的卡**，不是缩略图墙；项目卡在前，媒材卡按扫描序；
 * ④ **没有「快捷开始」**（设计稿没有那四钮）；
 * ⑤ **主按钮只有一个**（`bg-primary` 的按钮数 === 1）；
 * ⑥ 三态：加载中 / 读失败（上屏＋可重试）/ 无项目（首次启动 Hero）；
 * ⑦ 居中栏 `box-sizing` 那条钉子照旧（2026-10-15 真机 375 溢出事故的防线）。
 *
 * ★ 数据面全部注入假实现——本页的契约是"读回体怎么摆"，不是"后端答什么"。
 */

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CANVAS_RELOAD_EVENT_NAME } from "../../comfyui/comfyuiLibraryConstants";
import type { ScannedMediaFile } from "../../files/filesApi";
import {
  PROJECTS_LOADING_LABEL,
  PROJECTS_RETRY_LABEL,
  type ProjectRow,
  type ProjectsListResult,
} from "../../projects/projectConstants";
import type { ProjectMediaClientLike } from "../../projects/ProjectDetailPanel";
import { ProjectMediaApiError } from "../../projects/projectMediaApi";
import type { ProjectsClientLike } from "../../projects/projectsApi";
import { HomePage, type HomePageClients } from "./HomePage";

/** 本页测试的"现在"：2026-11-04 15:00（本地时区）。用 `Date.now` 替身钉死，
 *  卡上的「今天／昨天」才不会随跑测试的时刻漂。 */
const NOW = new Date(2026, 10, 4, 15, 0, 0).getTime();
const TODAY_1429 = new Date(2026, 10, 4, 14, 29, 0).getTime();
const TODAY_1418 = new Date(2026, 10, 4, 14, 18, 0).getTime();
const YESTERDAY_2016 = new Date(2026, 10, 3, 20, 16, 0).getTime();
const HERO_UPDATED_AT = new Date(2026, 9, 30, 14, 29, 0).getTime();

beforeEach(() => {
  vi.spyOn(Date, "now").mockReturnValue(NOW);
});

afterEach(() => {
  window.location.hash = "";
  cleanup();
  vi.restoreAllMocks();
});

function row(overrides: Partial<ProjectRow> = {}): ProjectRow {
  return {
    name: "画布一号",
    dir: "D:/ws/画布一号",
    canvasPath: "D:/ws/画布一号/canvas.json",
    isCurrent: false,
    updatedAt: HERO_UPDATED_AT,
    createdAt: 1_750_000_000_000,
    ...overrides,
  };
}

function listResult(projects: ProjectRow[]): ProjectsListResult {
  return { root: "D:/ws", current: projects.find((item) => item.isCurrent)?.dir ?? "", projects };
}

function mediaFile(name: string, mtimeMs?: number): ScannedMediaFile {
  return {
    name,
    absolutePath: `D:/ws/${name}`,
    ...(mtimeMs === undefined ? {} : { mtimeMs }),
  };
}

/** 假客户端：`listProjects` 走队列（失败/成功各一次都能造），`switchProject` 记调用。 */
function makeClients(overrides: {
  list?: () => Promise<ProjectsListResult>;
  switch?: (dir: string) => Promise<{ changed: boolean }>;
  scan?: (dir: string, limit?: number) => Promise<{ files: ScannedMediaFile[] }>;
} = {}) {
  const switchCalls: string[] = [];
  const scanCalls: string[] = [];
  const listProjects = vi.fn(overrides.list ?? (async () => listResult([row()])));
  const media: ProjectMediaClientLike = {
    scanMedia: async (dir: string, limit?: number) => {
      scanCalls.push(dir);
      return overrides.scan ? overrides.scan(dir, limit) : { files: [] };
    },
  };
  const clients: HomePageClients = {
    projects: {
      listProjects,
      createProject: vi.fn(async () => row()),
      switchProject: async (dir: string) => {
        switchCalls.push(dir);
        const result = overrides.switch ? await overrides.switch(dir) : { changed: true };
        return {
          ok: true,
          changed: result.changed,
          dir,
          name: "画布一号",
        } satisfies Awaited<ReturnType<ProjectsClientLike["switchProject"]>>;
      },
    },
    media,
    baseUrl: "http://gateway.test",
  };
  return { clients, listProjects, switchCalls, scanCalls };
}

function renderHome(clients: HomePageClients) {
  return render(<HomePage clients={clients} />);
}

function primaryButtons(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>("button.bg-primary"));
}

describe("首页 · Hero（日常返回）", () => {
  it("★ 主标题／说明／当前项目／上次打开逐字照设计稿", async () => {
    renderHome(
      makeClients({
        list: async () =>
          listResult([row({ name: "ws", isCurrent: true, updatedAt: HERO_UPDATED_AT })]),
      }).clients,
    );

    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());
    // 两行是设计稿的硬要求（主标题最多两行）；文本合起来逐字等于设计稿。
    expect(screen.getByTestId("home-hero-title").textContent).toBe("接着，把想法做成作品。");
    expect(screen.getByTestId("home-hero-description")).toHaveTextContent(
      "回到上次的创作现场，接着连接素材、模型与结果。",
    );
    expect(screen.getByTestId("home-hero-eyebrow")).toHaveTextContent("当前项目 · ws");
    expect(screen.getByTestId("home-hero-meta")).toHaveTextContent(
      "上次打开：10 月 30 日 14:29 · 已保存到本地",
    );
    expect(screen.getByRole("button", { name: "继续创作" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "查看项目" })).toBeInTheDocument();
  });

  it("★ 主按钮只有一个（设计稿「不可偏离」）", async () => {
    renderHome(
      makeClients({
        list: async () => listResult([row({ name: "ws", isCurrent: true })]),
        scan: async () => ({ files: [mediaFile("a.webp", TODAY_1418)] }),
      }).clients,
    );
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());
    expect(primaryButtons()).toHaveLength(1);
    expect(primaryButtons()[0]).toHaveTextContent("继续创作");
  });

  it("updatedAt=0 ⇒ 不显示 1970", async () => {
    renderHome(makeClients({ list: async () => listResult([row({ updatedAt: 0 })]) }).clients);
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());
    expect(screen.getByTestId("home-hero")).not.toHaveTextContent("1970");
  });

  it("★ 已在当前项目 ⇒ 继续创作直接去工作台（不切、不派重读）", async () => {
    const { clients, switchCalls } = makeClients({
      list: async () => listResult([row({ isCurrent: true })]),
    });
    renderHome(clients);
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());

    const reloads = vi.fn();
    window.addEventListener(CANVAS_RELOAD_EVENT_NAME, reloads);
    try {
      fireEvent.click(screen.getByRole("button", { name: "继续创作" }));
      expect(window.location.hash).toBe("#/workspace");
      expect(switchCalls).toEqual([]);
      expect(reloads).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener(CANVAS_RELOAD_EVENT_NAME, reloads);
    }
  });

  it("★ 当前格没标记 isCurrent ⇒ 继续创作走切换（switch ＋ 派重读 ＋ 去工作台）", async () => {
    const { clients, switchCalls } = makeClients({
      list: async () => listResult([row({ name: "画布一号", dir: "D:/ws/one" })]),
      switch: async () => ({ changed: true }),
    });
    renderHome(clients);
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());

    const reloads: Event[] = [];
    const onReload = (event: Event) => reloads.push(event);
    window.addEventListener(CANVAS_RELOAD_EVENT_NAME, onReload);
    try {
      fireEvent.click(screen.getByRole("button", { name: "继续创作" }));
      await waitFor(() => expect(switchCalls).toEqual(["D:/ws/one"]));
      await waitFor(() => expect(reloads).toHaveLength(1));
      expect(window.location.hash).toBe("#/workspace");
    } finally {
      window.removeEventListener(CANVAS_RELOAD_EVENT_NAME, onReload);
    }
  });

  it("切换失败 ⇒ 后端那句话上屏、不静默、不换页", async () => {
    const { clients } = makeClients({
      list: async () => listResult([row()]),
      switch: async () => {
        throw new Error("PROJECT_SWITCH_BUSY");
      },
    });
    renderHome(clients);
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "继续创作" }));
    await waitFor(() =>
      expect(screen.getByTestId("home-notice")).toHaveTextContent("PROJECT_SWITCH_BUSY"),
    );
    expect(window.location.hash).not.toBe("#/workspace");
  });

  it("★ 「查看项目」⇒ 去项目页", async () => {
    renderHome(
      makeClients({
        list: async () => listResult([row({ name: "正在做的", isCurrent: true })]),
      }).clients,
    );
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "查看项目" }));
    expect(window.location.hash).toBe("#/projects");
  });

});

describe("首页 · Hero（首次启动）", () => {
  it("★ 无项目 ⇒ 首次启动文案，主按钮「新建项目」", async () => {
    renderHome(makeClients({ list: async () => listResult([]) }).clients);

    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());
    expect(screen.getByTestId("home-hero-title")).toHaveTextContent("从一张画布，开始第一部作品。");
    expect(screen.getByTestId("home-hero-description")).toHaveTextContent(
      "把素材放到画布上，让 AI 帮你串起每一步，直到想法变成看得见的作品。",
    );
    expect(screen.getByTestId("home-hero-eyebrow")).toHaveTextContent("欢迎来到 Stardust Canvas");
    expect(screen.getByTestId("home-hero-meta")).toHaveTextContent(
      "素材与作品都保存在你自己的机器上",
    );
    // 首启主操作是 Hero 里那一颗（页头不在 P-408 五处台账内，本笔未动页头）。
    const hero = within(screen.getByTestId("home-hero"));
    expect(hero.getByRole("button", { name: "新建项目" })).toBeInTheDocument();
    expect(hero.getByRole("button", { name: "先看看画布" })).toBeInTheDocument();
    expect(primaryButtons()).toHaveLength(1);
  });

  it("★ 「先看看画布」⇒ 去工作台", async () => {
    renderHome(makeClients({ list: async () => listResult([]) }).clients);
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "先看看画布" }));
    expect(window.location.hash).toBe("#/workspace");
  });
});

describe("首页 · 右侧「从素材到作品」", () => {
  it("★ 有真实媒材 ⇒ 标签／提示词／真实图片／真实成片（不画通用插画）", async () => {
    const { clients } = makeClients({
      list: async () => listResult([row({ isCurrent: true, dir: "D:/ws/one" })]),
      scan: async () => ({
        files: [mediaFile("a.webp", TODAY_1418), mediaFile("b.mp4", TODAY_1418)],
      }),
    });
    renderHome(clients);

    await waitFor(() => expect(screen.getByTestId("home-hero-scene")).toBeInTheDocument());
    const scene = screen.getByTestId("home-hero-scene");
    // a11y（P-427）：这块是静态示意图（内部 Card 无交互）——aria-label 必须落到
    // 有效角色上，否则 axe 报 serious「aria-label 不允许挂在这个元素上」。
    expect(scene).toHaveAttribute("role", "img");
    expect(scene).toHaveAttribute("aria-label", "素材经画布连接成作品的示意");
    expect(scene).toHaveTextContent("从素材到作品");
    expect(scene).toHaveTextContent("创意与提示词");
    expect(scene).toHaveTextContent("一只白色咖啡杯，柔和的自然光，安静的清晨。");
    expect(scene).toHaveTextContent("图片 · 已生成");
    expect(scene).toHaveTextContent("已完成");

    const image = screen.getByTestId("home-hero-scene-image").querySelector("img");
    expect(image?.getAttribute("src") ?? "").toContain("/api/local-file");

    const output = screen.getByTestId("home-hero-scene-output").querySelector("img");
    expect(output?.getAttribute("src") ?? "").toContain("/api/local-video-thumbnail");
  });

  it("★ 没有媒材 ⇒ 只留提示词卡与标签，不画假图", async () => {
    renderHome(
      makeClients({
        list: async () => listResult([row({ isCurrent: true })]),
        scan: async () => ({ files: [] }),
      }).clients,
    );
    await waitFor(() => expect(screen.getByTestId("home-hero-scene")).toBeInTheDocument());
    expect(screen.getByTestId("home-hero-scene")).toHaveTextContent("从素材到作品");
    expect(screen.queryByTestId("home-hero-scene-image")).toBeNull();
    expect(screen.queryByTestId("home-hero-scene-output")).toBeNull();
  });
});

describe("首页 · 最近作品（标题／时间／操作）", () => {
  it("★ 项目卡在前，媒材卡按扫描序；每张都有标题、时间、操作", async () => {
    const { clients } = makeClients({
      list: async () =>
        listResult([row({ name: "ws", isCurrent: true, dir: "D:/ws/one", updatedAt: TODAY_1429 })]),
      scan: async () => ({
        files: [
          mediaFile("a.webp", TODAY_1418),
          mediaFile("c.wav", YESTERDAY_2016),
        ],
      }),
    });
    renderHome(clients);

    await waitFor(() => expect(screen.getByTestId("home-recent-works")).toBeInTheDocument());
    const cards = screen.getAllByTestId("home-recent-work-card");
    expect(cards).toHaveLength(3);

    const projectCard = within(cards[0]);
    expect(projectCard.getByText("ws · 当前画布")).toBeInTheDocument();
    expect(projectCard.getByText("项目 · 今天 14:29")).toBeInTheDocument();
    expect(projectCard.getByRole("button", { name: "回到画布" })).toBeInTheDocument();

    const imageCard = within(cards[1]);
    expect(imageCard.getByText("a")).toBeInTheDocument();
    expect(imageCard.getByText("图片 · 今天 14:18")).toBeInTheDocument();
    expect(imageCard.getByRole("button", { name: "继续编辑" })).toBeInTheDocument();

    const audioCard = within(cards[2]);
    expect(audioCard.getByText("c")).toBeInTheDocument();
    expect(audioCard.getByText("音频 · 昨天 20:16")).toBeInTheDocument();
    expect(audioCard.getByRole("button", { name: "播放" })).toBeInTheDocument();
  });

  it("★ P-339：卡内操作保留 hover 下划线，按下（active）改走前景色＋去下划线，与 hover 有差", async () => {
    // 判据照 `audit-interaction-states.mjs`：hover 必须与默认态有差、
    // active 必须与 hover 有差（`activeDiff = styleDiffers(hover, active)`）。
    // jsdom 不算外部 CSS，故这里钉住产生差异的类名；颜色与文字装饰都是纯绘制属性，
    // 不碰 padding／字号／边框宽度，不引发布局位移。
    renderHome(
      makeClients({ list: async () => listResult([row({ name: "ws", isCurrent: true })]) }).clients,
    );
    await waitFor(() => expect(screen.getByTestId("home-recent-works")).toBeInTheDocument());

    const action = screen.getByRole("button", { name: "回到画布" });
    expect(action.getAttribute("data-action-ui-id")).toBe("home-recent-project-action");
    expect(action.classList.contains("hover:underline")).toBe(true);
    expect(action.classList.contains("active:text-foreground")).toBe(true);
    expect(action.classList.contains("active:no-underline")).toBe(true);
  });

  it("没有媒材 ⇒ 只画项目卡（真实产物），不画空槽、不造假统计", async () => {
    renderHome(
      makeClients({
        list: async () => listResult([row({ name: "ws", isCurrent: true })]),
        scan: async () => ({ files: [] }),
      }).clients,
    );
    await waitFor(() => expect(screen.getByTestId("home-recent-works")).toBeInTheDocument());
    expect(screen.getAllByTestId("home-recent-work-card")).toHaveLength(1);
    expect(screen.getByTestId("home-recent-works")).toHaveTextContent("ws · 当前画布");
  });

  it("★ 点项目卡的「回到画布」⇒ 去工作台", async () => {
    const { clients, switchCalls } = makeClients({
      list: async () => listResult([row({ name: "ws", isCurrent: true })]),
    });
    renderHome(clients);
    await waitFor(() => expect(screen.getByTestId("home-recent-works")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "回到画布" }));
    expect(window.location.hash).toBe("#/workspace");
    expect(switchCalls).toEqual([]);
  });

  it("★ 点音频卡的「播放」⇒ 用 local-file 地址在新窗口打开", async () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    const { clients } = makeClients({
      list: async () => listResult([row({ isCurrent: true, dir: "D:/ws/one" })]),
      scan: async () => ({ files: [mediaFile("c.wav", YESTERDAY_2016)] }),
    });
    renderHome(clients);
    await waitFor(() => expect(screen.getByTestId("home-recent-works")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    expect(open).toHaveBeenCalledTimes(1);
    expect(String(open.mock.calls[0][0])).toContain("/api/local-file");
    expect(String(open.mock.calls[0][0])).toContain("c.wav");
  });

  it("扫描失败 ⇒ 不静默（提示可见），项目卡仍在，不伪造作品", async () => {
    renderHome(
      makeClients({
        list: async () => listResult([row({ name: "ws", isCurrent: true })]),
        scan: async () => {
          throw new Error("scan 挂了");
        },
      }).clients,
    );
    await waitFor(() =>
      expect(screen.getByTestId("home-recent-works-error")).toHaveTextContent("scan 挂了"),
    );
    expect(screen.getByTestId("home-recent-works")).toHaveTextContent("ws · 当前画布");
  });

  it("★ P-393：scan-media 回 DIR_NOT_ABSOLUTE ⇒ 中文主文案，英文原串只在详情折叠里", async () => {
    renderHome(
      makeClients({
        list: async () => listResult([row({ isCurrent: true })]),
        scan: async () => {
          throw new ProjectMediaApiError(400, "DIR_NOT_ABSOLUTE", "dir must be an absolute path");
        },
      }).clients,
    );

    const alert = await screen.findByTestId("home-recent-works-error");
    const mainMessage = alert.querySelector("span");
    expect(mainMessage?.textContent).toContain("绝对路径");
    expect(mainMessage?.textContent).not.toContain("dir must be an absolute path");

    const detail = screen.getByTestId("home-recent-works-error-detail");
    expect(detail.tagName).toBe("DETAILS");
    expect(detail.hasAttribute("open")).toBe(false);
    expect(detail).toHaveTextContent("DIR_NOT_ABSOLUTE");
    expect(detail).toHaveTextContent("dir must be an absolute path");
  });

  it("★ 「查看全部」⇒ 去资产页", async () => {
    renderHome(
      makeClients({
        list: async () => listResult([row({ isCurrent: true })]),
      }).clients,
    );
    await waitFor(() => expect(screen.getByTestId("home-recent-works")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "查看全部" }));
    expect(window.location.hash).toBe("#/assets");
  });
});

describe("首页 · 快捷开始已撤下", () => {
  it("★ 没有「快捷开始」小节，也没有四个入口钮", async () => {
    renderHome(makeClients({ list: async () => listResult([row({ isCurrent: true })]) }).clients);
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());
    expect(screen.queryByText("快捷开始")).toBeNull();
    for (const label of ["新建图片", "新建视频", "写文本", "导入素材"]) {
      expect(screen.queryByRole("button", { name: label })).toBeNull();
    }
  });
});

describe("首页 · 三态", () => {
  it("读失败 ⇒ 上屏 ＋ 重试能救回来（不静默失败）", async () => {
    let attempt = 0;
    const { clients } = makeClients({
      list: async () => {
        attempt += 1;
        if (attempt === 1) throw new Error("后端没起来");
        return listResult([row({ name: "救回来的", isCurrent: true })]);
      },
    });
    renderHome(clients);

    await waitFor(() =>
      expect(screen.getByTestId("home-recent-error")).toHaveTextContent("后端没起来"),
    );
    fireEvent.click(screen.getByRole("button", { name: PROJECTS_RETRY_LABEL }));
    await waitFor(() =>
      expect(screen.getByTestId("home-hero-eyebrow")).toHaveTextContent("救回来的"),
    );
    expect(screen.queryByTestId("home-recent-error")).toBeNull();
  });

  it("无项目 ⇒ 首次启动 Hero，不画「最近作品」空段", async () => {
    renderHome(makeClients({ list: async () => listResult([]) }).clients);
    await waitFor(() => expect(screen.getByTestId("home-hero")).toBeInTheDocument());
    expect(screen.queryByTestId("home-recent-works")).toBeNull();
  });

  it("还没回来 ⇒ 显示加载中（不是空白）", () => {
    renderHome(makeClients({ list: () => new Promise<ProjectsListResult>(() => {}) }).clients);
    expect(screen.getByTestId("home-recent-loading")).toHaveTextContent(PROJECTS_LOADING_LABEL);
  });
});

describe("首页：居中栏的 `box-sizing`（2026-10-15 独立复核逮到：375 视口横向撑出容器）", () => {
  it("★ 居中栏**不许带 `w-full`**——带了就＝100% ＋ 内边距", () => {
    // Why 在局部上钉这一条：本仓刻意不引 Tailwind preflight（`theme.css` 的 `:root` 头注有
    // Why）⇒ **全局没有 `box-sizing: border-box`**。这一层是**块级**盒：`width:auto` 时
    // 浏览器把 `px-*` 的两侧内边距**算在里面**（可用宽度 − 内边距）；一旦写上 `w-full`
    // 就变成显式 `width:100%`，content-box 下**实宽＝容器宽 ＋ 内边距** ⇒ 横向撑出容器。
    // 真机读数（375×700）：改前本层 183 宽、入口右缘 384＞375、本页可横滚 **87px**；
    // 删掉 `w-full` 后同一视口 0 溢出（截图 `home-verify/09-home-375-final.png`（本机取证，不入本仓））。
    // ⚠️ **jsdom 没有排版，量不出宽/裁切**——这条只钉"这一格没写 w-full"这个**决定**
    //（与 `projectAssets/ProjectAssetsPanel.test.tsx` 的 box-sizing 钉法同一条纪律、
    //  同族另两处＝`editor/TextFullscreen.tsx`／`canvas/CardDurationControl.tsx`）；
    //  真正的证据是真机读数。把 `w-full` 加回来这条会红，溢出会回来。
    const { container } = render(<HomePage clients={makeClients().clients} />);
    const column = container.querySelector('[data-testid="home-column"]');
    expect(column).not.toBeNull();
    const classes = String(column?.className).split(/\s+/);
    // ★ 钉的是**组合**，不是某一种写法：两条路都合规——
    //   ① 不写宽度（`width:auto`，内边距算在里面）；② `w-full` ＋ `box-border`（同族三处先例）。
    // 唯一不合规的是「**显式 100% 宽 而 `box-sizing` 仍走 content-box`」那一格——撑出容器就是它。
    const hasExplicitFullWidth = classes.includes("w-full");
    const hasBorderBox = classes.includes("box-border");
    expect(
      hasExplicitFullWidth && !hasBorderBox,
      `w-full=${hasExplicitFullWidth} box-border=${hasBorderBox}`,
    ).toBe(false);
    // 它靠什么定住居中与上限：`mx-auto` ＋ `max-w-[1280px]`（auto 宽 ＋ 上限，不是显式 100%）。
    expect(classes).toContain("mx-auto");
    expect(classes).toContain("max-w-[1280px]");
  });
});
