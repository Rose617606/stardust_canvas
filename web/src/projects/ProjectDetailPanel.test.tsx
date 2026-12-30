/** 项目详情面板 —— 面包屑 ／ 项目资产区 两块的行为契约。
 *
 * 客户端一律**注入假实现**（不装被测物、不发真请求；纪律 #32：夹具只能走被测那条路）。
 *
 * ## 2026-10-14 · 本包改了什么（用户亲口："去掉中间这层 把之前生成的资产显示出来不就好了"）
 *
 * 上一版做了「创作页」那一格——但我方**一个项目＝一块画布**，那一格装的
 * **就是它自己**（点一下原地转圈）。⇒ 整档去掉，页面**直接列这个项目里的资产**：
 * 页面本来就有「项目资产」这一档（`PROJECT_DETAIL_TABS` 之一），只是上一版
 * 按 `comingSoon` 禁用着——**本包＝把那一档点亮**。
 *
 * 本件钉的（每条都是"改坏了会红"）：
 * ① ★ **「创作页」那一档不在了**（没有 tab、那条标签行整条没了）——本包的核心；
 * ② ★ 资产区真的**列东西**：问的是这一格的目录，图片/视频/音频都上屏；
 * ③ ★ 每张卡**点得开**：新标签取原件（`/api/local-file`，`rel` 含 `noopener`）；
 * ④ ★ **空态/失败态/截断**三格都不静默；
 * ⑤ 面包屑与"取不到这一格就回项目库"两条**旧契约不许回退**（沿用旧用例）。
 *
 * ★ 本件证不了什么（jsdom 不做布局）：缩略图排成几列、四档宽度下会不会挤出屏幕、
 * 空态那块虚线框好不好看——全是**人眼**的活（真机截图归交付报告）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ProjectDetailPanel, toProjectAsset, type ProjectMediaClientLike } from "./ProjectDetailPanel";
import { ProjectsApiError, type ProjectsClientLike } from "./projectsApi";
import { LOCAL_FILE_API_PATH } from "../files/filesConstants";
import { localVideoThumbnailUrl } from "../preview/previewApi";
import { PROJECT_ASSETS_PAGE_SIZE } from "./projectDetailConstants";

afterEach(() => {
  cleanup();
});

/** 本项目那一格（详情页要认的就是它）。 */
const ROW = {
  name: "第一格",
  dir: "D:\\根\\第一格",
  canvasPath: "D:\\根\\第一格\\canvas.json",
  isCurrent: false,
  createdAt: 10,
  updatedAt: 2,
};

const ROWS = { root: "D:\\根", current: "D:\\根\\第二格", projects: [ROW] };

/** 这一格的盘上资产（四类各一：三张进列表、`.txt` 不在 scan-media 的口内）。 */
const SCANNED = {
  files: [
    { name: "封面.png", absolutePath: "D:\\根\\第一格\\封面.png" },
    { name: "片子.mp4", absolutePath: "D:\\根\\第一格\\片子.mp4" },
    { name: "配音.mp3", absolutePath: "D:\\根\\第一格\\配音.mp3" },
  ],
};

function fakeClient(overrides: Partial<ProjectsClientLike> = {}): ProjectsClientLike {
  return {
    listProjects: vi.fn(async () => ROWS),
    createProject: vi.fn(),
    switchProject: vi.fn(async (dir: string) => ({ ok: true as const, changed: true, dir, name: "第一格" })),
    ...overrides,
  } as unknown as ProjectsClientLike;
}

function fakeMedia(overrides: Partial<ProjectMediaClientLike> = {}): ProjectMediaClientLike {
  return { scanMedia: vi.fn(async () => SCANNED), ...overrides };
}

function renderPanel(props: Partial<Parameters<typeof ProjectDetailPanel>[0]> = {}) {
  const client = props.client ?? fakeClient();
  const media = props.media ?? fakeMedia();
  const onBackToProjects = props.onBackToProjects ?? vi.fn();
  render(
    <ProjectDetailPanel
      client={client}
      media={media}
      baseUrl="http://gateway.test"
      projectDir={props.projectDir ?? ROW.dir}
      onBackToProjects={onBackToProjects}
      onOpenCanvas={props.onOpenCanvas}
    />,
  );
  return { client, media, onBackToProjects };
}

/** 等面板落地（资产那一发是异步的）。 */
function ready() {
  return waitFor(() => expect(screen.getByTestId("project-detail-panel")).toBeInTheDocument());
}

/** 回体一行 ⇒ 上屏一件。**纯函数单独钉**：`other` 那一档与"没有扩展名"那一格
 * 在整页用例里走不到（`scan-media` 只回媒体三类、且盘上的文件名都带扩展名）。 */
describe("toProjectAsset", () => {
  it("图片/视频/音频按扩展名分档；地址＝`/api/local-file` 原件；次行＝扩展名大写", () => {
    const image = toProjectAsset({ name: "封面.png", absolutePath: "D:\\根\\a b\\封面.png" }, "http://gw");
    expect(image.kind).toBe("image");
    expect(image.extension).toBe("PNG");
    expect(image.href).toBe(
      `http://gw${LOCAL_FILE_API_PATH}?path=${encodeURIComponent("D:\\根\\a b\\封面.png")}`,
    );
    expect(toProjectAsset({ name: "片子.mp4", absolutePath: "x" }, "").kind).toBe("video");
    expect(toProjectAsset({ name: "配音.mp3", absolutePath: "x" }, "").kind).toBe("audio");
  });

  it("认不出的扩展名 ⇒ `other`（走通用图标，不是不渲染）", () => {
    expect(toProjectAsset({ name: "笔记.zzz", absolutePath: "x" }, "").kind).toBe("other");
  });

  it("没有扩展名 ⇒ 次行留空（不编占位串）", () => {
    const bare = toProjectAsset({ name: "无扩展名", absolutePath: "x" }, "");
    expect(bare.kind).toBe("other");
    expect(bare.extension).toBe("");
  });
});

describe("ProjectDetailPanel · 面包屑", () => {
  it("根钮＝「项目库」、当前＝这一格的名字；点根钮 ⇒ 回项目库", async () => {
    const { onBackToProjects } = renderPanel();
    await ready();
    const root = screen.getByRole("button", { name: "项目库" });
    expect(screen.getByTestId("project-detail-breadcrumb-current")).toHaveTextContent("第一格");
    fireEvent.click(root);
    expect(onBackToProjects).toHaveBeenCalledTimes(1);
  });
});

describe("ProjectDetailPanel · P-128 打开画布", () => {
  it("点「打开画布」⇒ switchProject(这一格) ＋ onOpenCanvas", async () => {
    const client = fakeClient();
    const onOpenCanvas = vi.fn();
    renderPanel({ client, onOpenCanvas });
    await ready();

    fireEvent.click(screen.getByRole("button", { name: "打开画布" }));

    await waitFor(() => expect(client.switchProject).toHaveBeenCalledWith(ROW.dir));
    await waitFor(() => expect(onOpenCanvas).toHaveBeenCalledTimes(1));
  });

  it("switchProject reject 409 busy ⇒ alert 原话上屏、不导航、按钮恢复可点", async () => {
    const client = fakeClient({
      switchProject: vi.fn(async () => {
        throw new ProjectsApiError(409, "busy");
      }),
    });
    const onOpenCanvas = vi.fn();
    renderPanel({ client, onOpenCanvas });
    await ready();

    const button = screen.getByRole("button", { name: "打开画布" });
    fireEvent.click(button);

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("busy"),
    );
    expect(onOpenCanvas).not.toHaveBeenCalled();
    await waitFor(() => expect(button).not.toBeDisabled());
  });
});

describe("ProjectDetailPanel · 「创作页」那一档已去掉", () => {
  it("★ 页面上没有 tab（那一档整档去掉）", async () => {
    renderPanel();
    await ready();
    // 这里曾有两格：创作页 ＋ 项目资产（后者禁用）。本包的判据＝**一格都不剩**。
    expect(screen.queryAllByRole("tab")).toHaveLength(0);
    expect(screen.queryByText("创作页")).toBeNull();
  });

  it("★ 标签行那一整条也去了（埋点锚 `project-detail.tabs` 不再出现）", async () => {
    renderPanel();
    await ready();
    // 只剩一格时留一条标签条＝只有一格的分段控件，没有可选项可做 ⇒ 整条不建。
    expect(document.querySelector('[data-action-ui-id="project-detail.tabs"]')).toBeNull();
  });
});

describe("ProjectDetailPanel · 项目资产区", () => {
  it("区头写着「项目资产」，右端一颗刷新钮", async () => {
    renderPanel();
    await ready();
    expect(screen.getByText("项目资产")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "刷新" })).toBeInTheDocument();
  });

  it("★ 列资产：问的是**这一格的目录**（带上限 ＝ 每页条数 ＋ 1），图/视频/音频各上一张卡", async () => {
    const media = fakeMedia();
    renderPanel({ media });
    await waitFor(() => expect(screen.getByTestId("project-assets-grid")).toBeInTheDocument());
    // ＋1 是"还看不看得出被截断"的哨（见下一条用例）——上限本身＝`LOCAL_ASSETS_PAGE_SIZE`。
    expect(media.scanMedia).toHaveBeenCalledWith(ROW.dir, PROJECT_ASSETS_PAGE_SIZE + 1);
    expect(screen.getAllByTestId("project-assets-card")).toHaveLength(3);
    expect(screen.getByText("封面.png")).toBeInTheDocument();
    expect(screen.getByText("片子.mp4")).toBeInTheDocument();
    expect(screen.getByText("配音.mp3")).toBeInTheDocument();
  });

  it("★ 图片走 `/api/local-file`、视频走 `local-video-thumbnail`——都带 `w`；音频仍是图标兜底", async () => {
    renderPanel();
    await waitFor(() => expect(screen.getByTestId("project-assets-grid")).toBeInTheDocument());
    // 判据（2026-10-23 卡片预览统一）：`THUMBNAIL_MEDIA_KINDS` 收 image/video 两类进
    // `PreviewImage`；`displayWidth=240` 在 jsdom（DPR=1）取桶 256 ⇒ 各自追加 `w=256`。
    // 音频不出图（给音频抽帧没有语义）——三类资产只有两张 <img>。
    const images = screen.getAllByRole("img");
    expect(images).toHaveLength(2);
    expect(images[0].getAttribute("src")).toBe(
      `http://gateway.test${LOCAL_FILE_API_PATH}?path=${encodeURIComponent("D:\\根\\第一格\\封面.png")}&w=256`,
    );
    expect(images[0].getAttribute("alt")).toBe("封面.png");
    // 视频绝对路径不能直接吃 `/api/thumbnail`（它只吃工作区相对路径）⇒ 走新口
    // `ProjectDetailPanel.tsx` 的 `localVideoThumbnailUrl(asset.absolutePath, projectDir)`。
    expect(images[1].getAttribute("src")).toBe(
      `${localVideoThumbnailUrl("D:\\根\\第一格\\片子.mp4", ROW.dir)}&w=256`,
    );
    expect(images[1].getAttribute("src")).toContain("/api/local-video-thumbnail?");
    expect(images[1].getAttribute("alt")).toBe("片子.mp4");
    expect(screen.queryByAltText("配音.mp3")).toBeNull();
  });

  it("★ 点得开：每张卡是新标签锚，href＝原件，`rel` 含 noopener", async () => {
    renderPanel();
    const grid = await screen.findByTestId("project-assets-grid");
    // 只在网格里数链接：面包屑当前格也带 `role="link"`（`ui/breadcrumb.tsx` 的
    // `BreadcrumbPage` 逐字对齐官方源码），数全页会把那一格一并数进来。
    const links = within(grid).getAllByRole("link");
    expect(links).toHaveLength(3);
    // 打开方式照搜索那包已立的先例（`CanvasSearchOverlay.tsx` 的 `handleNavigateFile`：
    // `window.open(url, "_blank", "noopener,noreferrer")`）——本页用锚＝键盘/中键右键都在。
    const mp4 = within(grid).getByRole("link", { name: /片子\.mp4/ });
    expect(mp4.getAttribute("href")).toBe(
      `http://gateway.test${LOCAL_FILE_API_PATH}?path=${encodeURIComponent("D:\\根\\第一格\\片子.mp4")}`,
    );
    expect(mp4.getAttribute("target")).toBe("_blank");
    expect(mp4.getAttribute("rel")).toContain("noopener");
  });

  it("★ 空态：这一格没有资产 ⇒ 空态上屏（空态文案的形制）", async () => {
    const media = fakeMedia({ scanMedia: vi.fn(async () => ({ files: [] })) });
    renderPanel({ media });
    await waitFor(() => expect(screen.getByTestId("project-assets-empty")).toBeInTheDocument());
    expect(screen.getByText("这个项目还没有资产")).toBeInTheDocument();
    expect(screen.queryByTestId("project-assets-grid")).toBeNull();
  });

  it("★ 拿不到资产 ⇒ 错误行 ＋ 重试（**不静默**）；点重试会重发那一发", async () => {
    let calls = 0;
    const media = fakeMedia({
      scanMedia: vi.fn(async () => {
        calls += 1;
        if (calls === 1) throw new Error("scan-media refused");
        return SCANNED;
      }),
    });
    renderPanel({ media });
    await waitFor(() => expect(screen.getByTestId("project-assets-error")).toBeInTheDocument());
    // 后端那句话要原样上屏（不是"加载失败"四个字了事）。
    expect(screen.getByTestId("project-assets-error")).toHaveTextContent("scan-media refused");
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => expect(screen.getByTestId("project-assets-grid")).toBeInTheDocument());
    expect(media.scanMedia).toHaveBeenCalledTimes(2);
  });

  it("★ 到上限 ⇒ 只渲染上限条数，并**明说被截断**（截断不许静默）", async () => {
    const many = Array.from({ length: PROJECT_ASSETS_PAGE_SIZE + 1 }, (_, index) => ({
      name: `第${index + 1}张.png`,
      absolutePath: `D:\\根\\第一格\\第${index + 1}张.png`,
    }));
    const media = fakeMedia({ scanMedia: vi.fn(async () => ({ files: many })) });
    renderPanel({ media });
    await waitFor(() => expect(screen.getByTestId("project-assets-grid")).toBeInTheDocument());
    expect(screen.getAllByTestId("project-assets-card")).toHaveLength(PROJECT_ASSETS_PAGE_SIZE);
    expect(screen.getByTestId("project-assets-truncated")).toHaveTextContent(
      `只显示前 ${PROJECT_ASSETS_PAGE_SIZE} 个文件`,
    );
  });

  it("刷新钮 ⇒ 重发那一发（区头那颗 `local-assets.refresh`）", async () => {
    const media = fakeMedia();
    renderPanel({ media });
    await waitFor(() => expect(screen.getByTestId("project-assets-grid")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await waitFor(() => expect(media.scanMedia).toHaveBeenCalledTimes(2));
  });
});

describe("ProjectDetailPanel · 旧契约不许回退", () => {
  it("★ 这一格不在名单里 ⇒ 回项目库（逐字 redirect：`project-detail redirect: project missing`），主体不渲染", async () => {
    const listProjects = vi.fn(async () => ({ ...ROWS, projects: [] }));
    const { onBackToProjects } = renderPanel({ client: fakeClient({ listProjects }) });
    await waitFor(() => expect(onBackToProjects).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("project-detail-panel")).toBeNull();
  });

  it("项目名单读不出来 ⇒ 错误行 ＋ 重试（与列表页同一把尺子）", async () => {
    const listProjects = vi.fn(async () => {
      throw new Error("projects refused");
    });
    renderPanel({ client: fakeClient({ listProjects }) });
    await waitFor(() => expect(screen.getByTestId("project-detail-error")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
  });
});
