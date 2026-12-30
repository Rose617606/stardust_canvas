/** 项目卡封面四态（P-196，2026-10-23）—— `idle` / `loading` / `image` / `empty`。
 *
 * 为什么单列一个文件：四态是 e1 的行为锚判据（`[data-testid="projects-cover"]` 的
 * `data-cover-state`），桩层要能把每一档**分别**钉住——尤其 `idle` 与 `empty`：
 * 修前两者同写 `empty`，于是"等它离开 loading"的判据在**还没开始扫描**时就假通过
 * （记录 661 实测：快照三张全兜底）。本文件按契约逐态给触发条件与期望锚值：
 *
 * | 态 | 触发（契约） | 本文件怎么造 |
 * |---|---|---|
 * | `idle` | 宿主未给 media（未进可视带 / 未过 240ms 稳定窗同理） | 不传 `media` |
 * | `loading` | `scan-media` 在途 | 传一个永不落地的 scan |
 * | `image` | 扫到第一张图 | scan 回音频＋图片，取图片 |
 * | `empty` | 扫描完成但无可用源图（含 reject→null） | scan 回只有音频 / scan reject |
 *
 * ★ 判据只读锚值，不看像素（jsdom 不做布局）。真机上的封面观感归交付报告截图。
 *
 * ★ 模块级缓存（`ProjectCover.tsx` 的 `coverCache`）按目录缓存 5 分钟 ⇒ 每个用例
 *   **必须用互不相同的 `dir`**，否则后一条会读到前一条的缓存、`loading` 那一格
 *   根本不会出现。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

import { localFileUrl } from "../files/filesApi";
import { ProjectCover } from "./ProjectCover";
import type { ProjectMediaClientLike } from "./ProjectDetailPanel";
import type { ProjectRow } from "./projectConstants";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

/** 状态锚所在元素（`PreviewFrame` 的 `dataTestId`）。 */
const COVER_ANCHOR = "projects-cover";

function rowOf(dir: string): ProjectRow {
  return {
    name: dir.slice(dir.lastIndexOf("\\") + 1),
    dir,
    canvasPath: `${dir}\\canvas.json`,
    isCurrent: false,
    createdAt: 0,
    updatedAt: 0,
  };
}

/** 带显式名字的行 —— P-208 的稳定键是 `name`，而 `rowOf` 从目录尾段取名 ⇒ 造不出
 * 「同名不同目录」「同目录不同名」这两格。 */
function rowOfNamed(dir: string, name: string): ProjectRow {
  return { ...rowOf(dir), name };
}

function mediaOf(scanMedia: ProjectMediaClientLike["scanMedia"]): ProjectMediaClientLike {
  return { scanMedia };
}

/** 当前上屏的封面态锚值；元素不在场时 `getAttribute` 之前就会抛。 */
function coverState(): string | null {
  return screen.getByTestId(COVER_ANCHOR).getAttribute("data-cover-state");
}

/** 一个永不落地的 `scan-media`：把"在途"这一刻钉住（不落地 ⇒ 无 act 警告）。 */
const NEVER_SETTLES = new Promise<{ files: { name: string; absolutePath: string }[] }>(
  () => {},
);

describe("P-196 · ProjectCover 四态", () => {
  it("idle：宿主未给 media（还没开始扫描）⇒ `idle`，不是 `empty`", () => {
    render(<ProjectCover row={rowOf("D:\\根\\四态-idle")} />);

    // 牙：修前这一格写 `empty` ⇒ 本行当场红（idle 冒充 empty 是 661 假绿的根）。
    expect(coverState()).toBe("idle");
    // 视觉同为兜底，但锚值必须分开——这正是本包要区分的那一格。
    expect(screen.getByTestId("projects-cover-placeholder")).toBeInTheDocument();
  });

  it("loading：`scan-media` 在途 ⇒ `loading`（已离开 idle、尚无结果）", async () => {
    render(
      <ProjectCover
        row={rowOf("D:\\根\\四态-loading")}
        media={mediaOf(() => NEVER_SETTLES)}
      />,
    );

    await waitFor(() => expect(coverState()).toBe("loading"));
    expect(screen.queryByTestId("projects-cover-placeholder")).toBeNull();
  });

  it("image：扫到第一张图 ⇒ `image` ＋ `<img>` 出图（480×DPR1 ⇒ w=512 桶）", async () => {
    const dir = "D:\\根\\四态-image";
    const imagePath = `${dir}\\封面.png`;
    const media = mediaOf(async () => ({
      // 音频排在前面：证明取的是"第一张图"，不是 files[0]（scan-media 的排序是音频→视频→图片）。
      files: [
        { name: "配音.mp3", absolutePath: `${dir}\\配音.mp3` },
        { name: "封面.png", absolutePath: imagePath },
      ],
    }));
    render(<ProjectCover row={rowOf(dir)} media={media} baseUrl="http://gw.test" />);

    await waitFor(() => expect(coverState()).toBe("image"));
    const image = screen.getByTestId(COVER_ANCHOR).querySelector("img");
    expect(image).not.toBeNull();
    // `PreviewImage` 的 `displayWidth=480`；jsdom DPR=1 ⇒ 物理宽 480 ⇒ 向上取桶 512。
    expect(image?.getAttribute("src")).toBe(
      `${localFileUrl(imagePath, "http://gw.test")}&w=512`,
    );
  });

  it("empty：扫描完成但没有可用源图（只有音频）⇒ `empty` ＋ 兜底", async () => {
    const dir = "D:\\根\\四态-empty";
    const media = mediaOf(async () => ({
      files: [{ name: "配音.mp3", absolutePath: `${dir}\\配音.mp3` }],
    }));
    render(<ProjectCover row={rowOf(dir)} media={media} />);

    await waitFor(() => expect(coverState()).toBe("empty"));
    expect(screen.getByTestId("projects-cover-placeholder")).toBeInTheDocument();
  });

  it("empty：`scan-media` reject ⇒ 同样 `empty`（catch→null），且留 warning（不静默）", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const media = mediaOf(async () => {
      throw new Error("scan-media refused");
    });
    render(<ProjectCover row={rowOf("D:\\根\\四态-reject")} media={media} />);

    await waitFor(() => expect(coverState()).toBe("empty"));
    expect(screen.getByTestId("projects-cover-placeholder")).toBeInTheDocument();
    // 工程规范 #7：失败必须留日志，别把"扫不出来"吞成静默。
    expect(warn).toHaveBeenCalled();
  });
});

// ── P-208（2026-10-23）：兜底渐变按**项目名**（稳定键）而非 `dir` ──────────────
//
// 产品笔 `20881897` 把 `stableGradientOf` 的哈希输入由 `row.dir` 改成 `row.name`。
// 为什么算缺陷：`dir` 是**绝对路径**，换隔离根/机器后同一项目的输入变了、渐变换色，
// 视觉基线跟着红（记录 664 §7.1 实测 663 root→粉、664 root→绿，同卡差 44,932 像素）。
//
// 本块三条判据对应派单三问：换根同色 / 连渲染确定 / 结果来自名字而非路径。

/** 产品调色板的**独立参考副本**（与 `ProjectCover.tsx` 的 `PROJECT_COVER_GRADIENTS`
 * 同序同值）。测试侧自己抄一份，才能钉住「名字 → 第几档」，而不是拿实现自证。 */
const REFERENCE_GRADIENTS: readonly string[] = [
  "from-secondary to-muted",
  "from-accent/10 to-muted",
  "from-info/10 to-muted",
  "from-success/10 to-muted",
  "from-warning/10 to-muted",
];

/** `stableGradientOf` 的 31 进制哈希独立重算（测试侧独立重写）。
 *
 * **不是**给断言抄答案用的：它的用途是**选样本并留依据**——写明"这几个目录/名字在
 * 早先的实现下确实分属不同档"，从而证明本块用例在 `20881897^` 上会红（有牙），而不是
 * 换根后碰巧同色。 */
function referenceBucketOf(key: string): number {
  let hash = 0;
  for (const character of key) {
    hash = (hash * 31 + (character.codePointAt(0) ?? 0)) >>> 0;
  }
  return hash % REFERENCE_GRADIENTS.length;
}

/** 兜底块的可比快照：类名（渐变就以 class token 承载）、内联样式、类名列表。
 * jsdom 不做布局、也不跑 Tailwind ⇒ 没有 computed background；**class token 就是
 * 背景值的载体**，逐字比它等价于"渐变档相同"。 */
interface PlaceholderSnapshot {
  readonly className: string;
  readonly styleAttribute: string | null;
  readonly classList: readonly string[];
}

function placeholderSnapshotOf(row: ProjectRow): PlaceholderSnapshot {
  const { unmount } = render(<ProjectCover row={row} />);
  const node = screen.getByTestId("projects-cover-placeholder");
  const snapshot: PlaceholderSnapshot = {
    className: node.className,
    styleAttribute: node.getAttribute("style"),
    classList: [...node.classList],
  };
  unmount();
  return snapshot;
}

describe("P-208 · 兜底渐变按项目名（换根同色）", () => {
  it("同项目名、不同绝对目录 ⇒ 兜底块逐字相同", () => {
    const projectName = "alpha";
    // 样本依据（实算 31 进制哈希）：这两个**目录**分属档 3（success）/ 档 4（warning），
    // 而名字 `alpha` 固定档 3 ⇒ 早先的实现（键＝dir）在两根上必然异色，本用例必红。
    const directoryA = "D:\\根甲\\alpha";
    const directoryB = "D:\\另一个根\\alpha";
    expect(referenceBucketOf(directoryA)).toBe(3);
    expect(referenceBucketOf(directoryB)).toBe(4);

    const fromRootA = placeholderSnapshotOf(rowOfNamed(directoryA, projectName));
    const fromRootB = placeholderSnapshotOf(rowOfNamed(directoryB, projectName));

    expect(fromRootB).toEqual(fromRootA);
    // 补刀：不是"两端都空/都没写档"式的假相等——它必须是名字那一档。
    expect(fromRootA.className).toContain(
      REFERENCE_GRADIENTS[referenceBucketOf(projectName)],
    );
  });

  it("确定性：同名同目录连渲染两次 ⇒ 逐字一致（不依赖随机数/时间）", () => {
    const row = rowOfNamed("D:\\根甲\\alpha", "alpha");

    const firstRun = placeholderSnapshotOf(row);
    const secondRun = placeholderSnapshotOf(row);

    expect(secondRun).toEqual(firstRun);
  });

  it("结果来自名字而非路径：同一目录换名字 ⇒ 换档", () => {
    // 样本依据：名字 `alpha` → 档 3（success）、`beta` → 档 2（info）；
    // 目录固定为 `D:\\x\\alpha` ⇒ 若键仍是 dir，两端必然同色。
    const sharedDirectory = "D:\\x\\alpha";
    expect(referenceBucketOf("alpha")).toBe(3);
    expect(referenceBucketOf("beta")).toBe(2);

    const alphaCover = placeholderSnapshotOf(rowOfNamed(sharedDirectory, "alpha"));
    const betaCover = placeholderSnapshotOf(rowOfNamed(sharedDirectory, "beta"));

    expect(betaCover.className).not.toBe(alphaCover.className);
    expect(alphaCover.className).toContain(REFERENCE_GRADIENTS[3]);
    expect(betaCover.className).toContain(REFERENCE_GRADIENTS[2]);
  });
});

// ── P-432（2026-11-06）：封面是纯展示层，不许截整卡点击 ─────────────────────
//
// 修前封面子树（Radix 比例壳是 positioned，画在 z-0 整卡覆盖层之上）接住了卡中心/
// 左上的点击 ⇒ 整卡单击与双击都不开项目（e1 实测：只有卡片右下角 -6px 能命中
// `projects-row-open`）。修法＝封面**根容器** `pointer-events-none`；封面子树里
// 没有可点控件（`preview-slot` 纯展示，无 button/a/onClick/tabIndex）。
//
// 牙：把 `pointer-events-auto` 加回**任意**封面后代（例如 P-432 事故里那一层
// `projects-cover-placeholder`），本用例当场红——封面子树一旦重新接管指针，
// 整卡点击又被截走。jsdom 不跑 Tailwind ⇒ 没有 computed pointer-events，
// class token 才是载体；另查 inline style，兜住 `style={{ pointerEvents: "auto" }}`
// 这条同样会截点击的路。

describe("P-432 · 封面纯展示，不许截整卡点击", () => {
  it("封面根容器 pointer-events-none，子树内不存在任何 pointer-events-auto", () => {
    const { container } = render(<ProjectCover row={rowOf("D:\\根\\P432-穿透")} />);

    // 根容器＝`ProjectCover` 渲染的最外层 div（`container` 的唯一直系子节点）。
    // 不从 `projects-cover` 锚往上数层：Radix 比例壳会在中间插一层
    // `data-radix-aspect-ratio-wrapper`，固定层数会数错。
    const root = container.firstElementChild;
    expect(root).not.toBeNull();
    if (!(root instanceof HTMLElement)) return;
    expect(root.contains(screen.getByTestId(COVER_ANCHOR))).toBe(true);

    expect([...root.classList]).toContain("pointer-events-none");

    const offenders = [root, ...root.querySelectorAll<HTMLElement>("*")].filter(
      (element) =>
        [...element.classList].includes("pointer-events-auto") ||
        element.style.pointerEvents === "auto",
    );
    expect(offenders).toEqual([]);
  });
});
