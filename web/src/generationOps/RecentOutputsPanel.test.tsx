/** UX-10（审计 §5.6）：「最近完成」面板的行为契约。
 *
 * 钉四件事（每件改坏了会红）：
 * ① 有真实产物 ⇒ 逐个渲染（图片走 `/api/local-file`、视频走抽帧口、音频不造假图）；
 * ② 无产物 ⇒ 只给真实空态（不画假统计），注入了「回到工作台」才画该钮；
 * ③ 读取失败 ⇒ 失败态带重试（不静默、不与空态并存）；
 * ④ 扫描的目录＝当前项目 dir、条数＝常量上限（不扫全盘）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { ProjectMediaClientLike } from "../projects/ProjectDetailPanel";
import { ProjectMediaApiError } from "../projects/projectMediaApi";
import type { ProjectsClientLike } from "../projects/projectsApi";
import { localFileUrl } from "../files/filesApi";
import { localVideoThumbnailUrl } from "../preview/previewApi";
import {
  MEDIA_FILE_CLOSE_LABEL,
  MEDIA_FILE_DIALOG_TESTID,
  MEDIA_FILE_VIEWER_TESTIDS,
} from "../preview/MediaFileDialog";
import { RecentOutputsPanel } from "./RecentOutputsPanel";
import { RECENT_OUTPUTS_LIMIT } from "./recentOutputsConstants";

afterEach(cleanup);

const BASE_URL = "http://gw.test";

function projectsOf(dir: string): ProjectsClientLike {
  const row = {
    name: "当前项目",
    dir,
    canvasPath: `${dir}/canvas.json`,
    isCurrent: true,
    updatedAt: 1,
    createdAt: 0,
  };
  return {
    listProjects: async () => ({ projects: [row] }),
  } as unknown as ProjectsClientLike;
}

function mediaOf(files: { name: string; absolutePath: string }[]): ProjectMediaClientLike & {
  readonly calls: { dir: string; limit: number | undefined }[];
} {
  const calls: { dir: string; limit: number | undefined }[] = [];
  return {
    calls,
    scanMedia: async (dir: string, limit?: number) => {
      calls.push({ dir, limit });
      return { files };
    },
  };
}

describe("RecentOutputsPanel", () => {
  it("有真实产物：逐个渲染，图片走 local-file、视频走抽帧口、音频不造假图", async () => {
    const media = mediaOf([
      { name: "a.png", absolutePath: "D:/ws/a.png" },
      { name: "b.mp4", absolutePath: "D:/ws/b.mp4" },
      { name: "c.wav", absolutePath: "D:/ws/c.wav" },
    ]);
    render(
      <RecentOutputsPanel
        projects={projectsOf("D:/ws")}
        media={media}
        baseUrl={BASE_URL}
      />,
    );

    await waitFor(() => {
      expect(screen.getAllByTestId("recent-output-item")).toHaveLength(3);
    });

    const image = screen
      .getAllByTestId("recent-output-item")
      .find((item) => item.getAttribute("data-media-kind") === "image");
    expect(image?.querySelector("img")?.getAttribute("src")).toContain("/api/local-file?path=");

    const video = screen
      .getAllByTestId("recent-output-item")
      .find((item) => item.getAttribute("data-media-kind") === "video");
    expect(video?.querySelector("img")?.getAttribute("src")).toContain("thumbnail");

    const audio = screen
      .getAllByTestId("recent-output-item")
      .find((item) => item.getAttribute("data-media-kind") === "audio");
    expect(audio?.querySelector("img")).toBeNull();
    expect(audio?.textContent).toContain("音频");

    // ④ 扫当前项目目录、条数＝常量上限
    expect(media.calls[0]).toEqual({ dir: "D:/ws", limit: RECENT_OUTPUTS_LIMIT });
  });

  it("无产物：只给真实空态；注入了「回到工作台」才画该钮", async () => {
    const onGoToWorkspace = vi.fn();
    render(
      <RecentOutputsPanel
        projects={projectsOf("D:/ws")}
        media={mediaOf([])}
        baseUrl={BASE_URL}
        onGoToWorkspace={onGoToWorkspace}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("recent-outputs-empty")).toBeInTheDocument();
    });
    expect(screen.queryAllByTestId("recent-output-item")).toHaveLength(0);

    fireEvent.click(screen.getByRole("button", { name: "回到工作台" }));
    expect(onGoToWorkspace).toHaveBeenCalledTimes(1);
  });

  it("未注入「回到工作台」：空态不画该钮", async () => {
    render(
      <RecentOutputsPanel projects={projectsOf("D:/ws")} media={mediaOf([])} baseUrl={BASE_URL} />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("recent-outputs-empty")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "回到工作台" })).toBeNull();
  });

  it("读取失败：失败态带重试，重试会重新拉取", async () => {
    let attempts = 0;
    const media: ProjectMediaClientLike = {
      scanMedia: async () => {
        attempts += 1;
        if (attempts === 1) throw new Error("scan boom");
        return { files: [{ name: "a.png", absolutePath: "D:/ws/a.png" }] };
      },
    };
    render(<RecentOutputsPanel projects={projectsOf("D:/ws")} media={media} baseUrl={BASE_URL} />);

    await waitFor(() => {
      expect(screen.getByTestId("recent-outputs-error")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("recent-outputs-empty")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => {
      expect(screen.getAllByTestId("recent-output-item")).toHaveLength(1);
    });
  });

  it("★ P-393：scan-media 回 DIR_NOT_ABSOLUTE ⇒ 主文案中文可执行，英文原串只进详情折叠", async () => {
    const media: ProjectMediaClientLike = {
      scanMedia: async () => {
        throw new ProjectMediaApiError(400, "DIR_NOT_ABSOLUTE", "dir must be an absolute path");
      },
    };
    render(<RecentOutputsPanel projects={projectsOf("relative/ws")} media={media} baseUrl={BASE_URL} />);

    const alert = await screen.findByTestId("recent-outputs-error");
    // 主文案：中文、说清下一步；**不许**是后端英文原串。
    const mainMessage = alert.querySelector("span");
    expect(mainMessage?.textContent).toContain("绝对路径");
    expect(mainMessage?.textContent).not.toContain("dir must be an absolute path");
    // 原码与原串保留在折叠详情里（可排障、默认收起）。
    const detail = screen.getByTestId("recent-outputs-error-detail");
    expect(detail.tagName).toBe("DETAILS");
    expect(detail.hasAttribute("open")).toBe(false);
    expect(detail).toHaveTextContent("DIR_NOT_ABSOLUTE");
    expect(detail).toHaveTextContent("dir must be an absolute path");
  });

  it("★ P-393：未知错误码 ⇒ 中文兜底主文案（英文原串仍只进详情）", async () => {
    const media: ProjectMediaClientLike = {
      scanMedia: async () => {
        throw new ProjectMediaApiError(500, "SOMETHING_NEW", "unexpected english failure");
      },
    };
    render(<RecentOutputsPanel projects={projectsOf("D:/ws")} media={media} baseUrl={BASE_URL} />);

    const alert = await screen.findByTestId("recent-outputs-error");
    const mainMessage = alert.querySelector("span");
    expect(mainMessage?.textContent).toBe("读取目录失败——请重试；如果一直失败，请反馈问题。");
    expect(mainMessage?.textContent).not.toContain("unexpected english failure");
    const detail = screen.getByTestId("recent-outputs-error-detail");
    expect(detail).toHaveTextContent("SOMETHING_NEW");
    expect(detail).toHaveTextContent("unexpected english failure");
  });

  it("没有当前项目：回真实空态（不扫、不编）", async () => {
    const media = mediaOf([]);
    render(
      <RecentOutputsPanel
        projects={{ listProjects: async () => ({ projects: [] }) } as unknown as ProjectsClientLike}
        media={media}
        baseUrl={BASE_URL}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("recent-outputs-empty")).toBeInTheDocument();
    });
    expect(media.calls).toHaveLength(0);
  });

  it("★ H32：多项目时选 isCurrent 那个（不是列表第一个）", async () => {
    const media = mediaOf([{ name: "a.png", absolutePath: "D:/current/a.png" }]);
    const projects = {
      listProjects: async () => ({
        projects: [
          {
            name: "旧项目",
            dir: "D:/old",
            canvasPath: "D:/old/canvas.json",
            isCurrent: false,
            updatedAt: 2,
            createdAt: 0,
          },
          {
            name: "当前项目",
            dir: "D:/current",
            canvasPath: "D:/current/canvas.json",
            isCurrent: true,
            updatedAt: 1,
            createdAt: 0,
          },
        ],
      }),
    } as unknown as ProjectsClientLike;

    render(<RecentOutputsPanel projects={projects} media={media} baseUrl={BASE_URL} />);
    await waitFor(() => {
      expect(screen.getAllByTestId("recent-output-item")).toHaveLength(1);
    });
    // ★ 夹具故意把「当前」放在第二位；若实现退回 projects[0]，这里会扫 D:/old。
    expect(media.calls[0]).toEqual({ dir: "D:/current", limit: RECENT_OUTPUTS_LIMIT });
  });

  it("★ H32：加载中显示 loading 骨架，不冒充空态或产物", async () => {
    // Why 用对象持有 resolve：`let x = null` 在回调里赋值时，TS 的控制流分析仍把
    // 调用点窄化成 null（TS2349）；属性赋值不触发这种窄化。
    const scanDeferred: {
      resolve?: (value: { files: { name: string; absolutePath: string }[] }) => void;
    } = {};
    const media = {
      scanMedia: () =>
        new Promise<{ files: { name: string; absolutePath: string }[] }>((resolve) => {
          scanDeferred.resolve = resolve;
        }),
    } as unknown as ProjectMediaClientLike;

    render(<RecentOutputsPanel projects={projectsOf("D:/ws")} media={media} baseUrl={BASE_URL} />);
    expect(await screen.findByTestId("recent-outputs-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("recent-outputs-empty")).toBeNull();
    expect(screen.queryAllByTestId("recent-output-item")).toHaveLength(0);

    scanDeferred.resolve?.({ files: [] });
    await waitFor(() => {
      expect(screen.getByTestId("recent-outputs-empty")).toBeInTheDocument();
    });
  });
});

describe("P-451 · 点击产物查看文件", () => {
  async function renderWith(files: { name: string; absolutePath: string }[]) {
    render(
      <RecentOutputsPanel
        projects={projectsOf("D:/ws")}
        media={mediaOf(files)}
        baseUrl={BASE_URL}
      />,
    );
    await waitFor(() => {
      expect(screen.getAllByTestId("recent-output-item")).toHaveLength(files.length);
    });
  }

  function itemNamed(name: string): HTMLElement {
    const item = screen
      .getAllByTestId("recent-output-item")
      .find((node) => node.textContent?.includes(name));
    if (item === undefined) throw new Error(`找不到产物卡 ${name}`);
    return item;
  }

  it("★ 图片产物可点：点开查看器，原图走 /api/local-file 的绝对路径", async () => {
    await renderWith([{ name: "a.png", absolutePath: "D:/ws/a.png" }]);

    fireEvent.click(within(itemNamed("a.png")).getByRole("button", { name: "查看 a.png" }));

    const dialog = await screen.findByTestId(MEDIA_FILE_DIALOG_TESTID);
    const image = within(dialog).getByTestId(MEDIA_FILE_VIEWER_TESTIDS.image);
    expect(image.tagName).toBe("IMG");
    expect(image.getAttribute("src")).toBe(localFileUrl("D:/ws/a.png", BASE_URL));
  });

  it("★ 视频产物可点：查看器里是 <video controls>，src 走 local-file、poster 走抽帧口", async () => {
    await renderWith([{ name: "b.mp4", absolutePath: "D:/ws/b.mp4" }]);

    fireEvent.click(within(itemNamed("b.mp4")).getByRole("button", { name: "查看 b.mp4" }));

    const dialog = await screen.findByTestId(MEDIA_FILE_DIALOG_TESTID);
    const video = within(dialog).getByTestId(MEDIA_FILE_VIEWER_TESTIDS.video);
    expect(video.tagName).toBe("VIDEO");
    expect(video).toHaveAttribute("controls");
    expect(video.getAttribute("src")).toBe(localFileUrl("D:/ws/b.mp4", BASE_URL));
    expect(video.getAttribute("poster")).toBe(
      localVideoThumbnailUrl("D:/ws/b.mp4", "D:/ws", BASE_URL),
    );
  });

  it("★ 音频产物可点：查看器里是 <audio controls>（原字节直出）", async () => {
    await renderWith([{ name: "c.wav", absolutePath: "D:/ws/c.wav" }]);

    fireEvent.click(within(itemNamed("c.wav")).getByRole("button", { name: "查看 c.wav" }));

    const dialog = await screen.findByTestId(MEDIA_FILE_DIALOG_TESTID);
    const audio = within(dialog).getByTestId(MEDIA_FILE_VIEWER_TESTIDS.audio);
    expect(audio.tagName).toBe("AUDIO");
    expect(audio).toHaveAttribute("controls");
    expect(audio.getAttribute("src")).toBe(localFileUrl("D:/ws/c.wav", BASE_URL));
  });

  it("★ 关闭查看器：对话框收起，列表还在", async () => {
    await renderWith([{ name: "a.png", absolutePath: "D:/ws/a.png" }]);
    fireEvent.click(within(itemNamed("a.png")).getByRole("button", { name: "查看 a.png" }));
    const dialog = await screen.findByTestId(MEDIA_FILE_DIALOG_TESTID);

    fireEvent.click(within(dialog).getByRole("button", { name: MEDIA_FILE_CLOSE_LABEL }));

    await waitFor(() => {
      expect(screen.queryByTestId(MEDIA_FILE_DIALOG_TESTID)).toBeNull();
    });
    expect(screen.getAllByTestId("recent-output-item")).toHaveLength(1);
  });

  it("★ 缩略图网格自适应：auto-fit 列宽（窄容器自动换行，不靠固定列数硬撑）", async () => {
    await renderWith([{ name: "a.png", absolutePath: "D:/ws/a.png" }]);

    const grid = screen.getByTestId("recent-outputs");
    expect(grid.className).toContain("grid-cols-[repeat(auto-fit,minmax(160px,1fr))]");
  });
});
