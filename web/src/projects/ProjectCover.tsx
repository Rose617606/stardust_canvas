/** 项目卡封面 ——用**现成的** `scan-media` 派生，不加后端字段（笔记第 5 节修正 1）。
 *
 * ## 取图口径（本轮＝项目目录**含子目录**的首图）
 *
 * - 取图口径：对每个 workspace 调 `scanMedia`，取第一条媒体（笔记第 1.2 节）；
 * 本仓模型里一个项目只有一个 `dir` ⇒ 本轮只做**单图**；2–4 张拼贴是第二阶段。
 * P-197 起 `scan-media` 递归扫项目子目录，封面因此能看到 `assets/`
 * 这类子目录里的图（回体形状不变，仍是拍平的文件清单）。
 * - `scan-media` 的排序是**音频 → 视频 → 图片**（`src/canvas/files_read_service.py`
 * 的 `_media_priority`），所以不能直接取 `files[0]`；必须按扩展名筛出第一张图片。
 * - 取图上限 `PROJECT_COVER_SCAN_LIMIT = 200`：后端会先把目录扫全再切片，limit 只影响
 * 回体大小；给大一点，避免“视频多、图片被截在 200 之后”。
 * - **只取图片**：本仓不用 `<img>` 渲染 audio/video（笔记第 7-3 节记录的缺陷，不复制）。
 *
 * ## 加载与兜底
 *
 * - 可见性门控：96px `rootMargin` + 240ms 稳定延迟
 * （笔记第 1.2 节）；jsdom 没有 `IntersectionObserver` 时直接放行
 * （测试不传 media，不会真发请求）。
 * - 5 分钟模块缓存（笔记第 1.2 节）；成功/无图都缓存，
 * 读取**失败不缓存**（下次挂载重试），并 `console.warn` 留痕（工程规范 #7：不静默失败）。
 * - 0 张图：按**项目名**（不是 `dir`，见 `stableGradientOf` 的 Why）**稳定**选 5 组
 * token 渐变之一 + `FolderOpen`，不是灰块、不写「无预览」
 * （笔记第 1.2 节）。
 * - 图片加载中：`PreviewSkeleton`（大封面档）；加载失败：回到同一渐变兜底。
 *
 * ## 为什么图标用足色
 *
 * 笔记第 4.1 节 建议 `/40`–`/60`；本仓 `--muted-foreground` 对 `--muted` 约 4.9:1，
 * 叠到 60% 只剩约 2.3:1，过不了 ui-ux-pro-max 的非文字 3:1。⇒ 用足色，记录为
 * “对比度优先于笔记”。
 */

import { FolderOpen } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import {
  PreviewFrame,
  PreviewImage,
  PreviewSkeleton,
} from "../components/preview-slot";
import { FILE_TYPE_BY_EXTENSION } from "../files/filesConstants";
import { localFileUrl } from "../files/filesApi";
import { cn } from "../lib/utils";
import type { ProjectMediaClientLike } from "./ProjectDetailPanel";
import type { ProjectRow } from "./projectConstants";

/** 每项目一次目录读取的取图上限（见件头注：后端先读全再切片）。 */
const PROJECT_COVER_SCAN_LIMIT = 200;

/** 缩略图缓存 5 分钟（笔记第 1.2 节）。 */
const PROJECT_COVER_CACHE_TTL_MS = 5 * 60 * 1000;

/** 可见性门控：96px 预取 + 240ms 稳定。 */
const PROJECT_COVER_ROOT_MARGIN = "96px 0px";
const PROJECT_COVER_STABLE_DELAY_MS = 240;

/** 5 组 token 渐变（不写 hex；`--accent` 只作 10% 的染色，不违背“橙禁大底”）。 */
const PROJECT_COVER_GRADIENTS: readonly string[] = [
  "bg-linear-to-br from-secondary to-muted",
  "bg-linear-to-br from-accent/10 to-muted",
  "bg-linear-to-br from-info/10 to-muted",
  "bg-linear-to-br from-success/10 to-muted",
  "bg-linear-to-br from-warning/10 to-muted",
];

interface CoverCacheEntry {
  readonly absolutePath: string | null;
  readonly expiresAt: number;
}

/** 模块级缓存/去重：同一目录在多张卡/多次挂载之间只扫一次。 */
const coverCache = new Map<string, CoverCacheEntry>();
const coverInflight = new Map<string, Promise<string | null>>();

/** 按**项目稳定键**选一组渐变（稳定映射，不依赖随机数）。
 *
 * ## Why 键是项目名，不是 `dir`／时间戳（P-208）
 *
 * 修前传的是 `row.dir`（**项目绝对目录**）⇒ 换隔离根/机器后同一项目的哈希输入变了，
 * 渐变跟着换色，视觉基线必红。稳定键必须满足两点：换根不变、项目生命周期内不变。
 *
 * - `dir`／`canvasPath`：绝对路径，换根即变 ——排除。
 * - `updatedAt`／`createdAt`：前者是画布文件 mtime（编辑一次就变），后者是落盘
 * `.project.json` 的时间、存量项目读不出＝0 ——都不是身份，排除。
 * - `id`：`ProjectRow` 里**没有**（后端 `_entry_for` 只回
 * `name/dir/canvasPath/isCurrent/createdAt/updatedAt`，`src/server/projects.py` 的 `_entry_for`），
 * 组件 props 里也拿不到 ——当前不可得。
 * - `name`：后端取磁盘目录名（`"name": directory.name`），与根路径无关；本仓也没有
 * 重命名项目的接口（只有 list/create/switch）⇒ 项目生命周期内稳定。
 *
 * **结论**：当前唯一稳定且可得的身份就是 `name`。将来若回体补了稳定 `id`，
 * 应优先把这里的输入换成 `id`（名字理论上可被未来重命名功能改动）。
 */
function stableGradientOf(key: string): string {
  let hash = 0;
  for (const character of key) {
    hash = (hash * 31 + (character.codePointAt(0) ?? 0)) >>> 0;
  }
  return PROJECT_COVER_GRADIENTS[hash % PROJECT_COVER_GRADIENTS.length];
}

/** 扩展名 → 文件大类；没有扩展名 ⇒ undefined。 */
function fileKindOf(name: string): string | undefined {
  const dot = name.lastIndexOf(".");
  if (dot < 0) return undefined;
  return FILE_TYPE_BY_EXTENSION[name.slice(dot).toLowerCase()];
}

/** 扫一个目录，回第一张图片的绝对路径；失败/无图回 null。 */
async function loadProjectCover(
  directory: string,
  media: ProjectMediaClientLike,
): Promise<string | null> {
  const cached = coverCache.get(directory);
  if (cached !== undefined && cached.expiresAt > Date.now()) {
    return cached.absolutePath;
  }
  const pending = coverInflight.get(directory);
  if (pending !== undefined) return pending;

  // `Promise.resolve` 包一层：测试替身可能同步返回 undefined（`ProjectsPage.test`
  // 的 `media: { scanMedia: vi.fn() }`），直接 `.then` 会在这里同步炸掉。
  const task = Promise.resolve(media.scanMedia(directory, PROJECT_COVER_SCAN_LIMIT))
    .then((result) => {
      const firstImage = result.files.find(
        (file) => fileKindOf(file.name) === "image",
      );
      const absolutePath = firstImage?.absolutePath ?? null;
      coverCache.set(directory, {
        absolutePath,
        expiresAt: Date.now() + PROJECT_COVER_CACHE_TTL_MS,
      });
      return absolutePath;
    })
    .catch((error: unknown) => {
      // 扫不出来不是“项目坏了”：卡片继续画渐变兜底，但留下日志（不静默）。
      console.warn("[project-cover] scan-media failed", directory, error);
      return null;
    })
    .finally(() => {
      coverInflight.delete(directory);
    });

  coverInflight.set(directory, task);
  return task;
}

/** 无图兜底：稳定渐变 + 文件夹图标。
 *
 * `projectName` 是 `ProjectRow.name`（稳定键，见 `stableGradientOf` 的 Why）；
 * 这里**不再收 `dir`**，避免调用点又把绝对路径喂回哈希。
 */
function ProjectCoverPlaceholder({ projectName }: { projectName: string }) {
  return (
    <div
      data-testid="projects-cover-placeholder"
      data-action-ui-id="project.cover-placeholder"
      className={cn(
        "flex size-full items-center justify-center",
        stableGradientOf(projectName),
      )}
    >
      <FolderOpen
        size={28}
        strokeWidth={1.2}
        aria-hidden="true"
        className="text-muted-foreground"
      />
    </div>
  );
}

type CoverState =
  | { readonly kind: "idle" }
  | { readonly kind: "loading" }
  | { readonly kind: "done"; readonly absolutePath: string | null };

export interface ProjectCoverProps {
  readonly row: ProjectRow;
  /** 不传＝只画渐变兜底（面板单测/无媒体口的宿主）。 */
  readonly media?: ProjectMediaClientLike;
  /** `/api/local-file` 的基址；缺省走 `localFileUrl` 自己的网关基址。 */
  readonly baseUrl?: string;
}

/** 项目卡封面槽：4:3、单图、失败/无图回稳定渐变。 */
export function ProjectCover({ row, media, baseUrl }: ProjectCoverProps) {
  // jsdom 没有 IntersectionObserver：直接放行（只影响测试挂载，不改变真机门控）。
  const [visible, setVisible] = useState(
    () => typeof IntersectionObserver === "undefined",
  );
  const rootRef = useRef<HTMLDivElement | null>(null);
  const [state, setState] = useState<CoverState>({ kind: "idle" });

  useEffect(() => {
    if (visible) return;
    const node = rootRef.current;
    const Observer = globalThis.IntersectionObserver;
    if (node === null || Observer === undefined) {
      setVisible(true);
      return;
    }
    let timer: ReturnType<typeof setTimeout> | undefined;
    const observer = new Observer(
      (entries) => {
        const entry = entries[0];
        if (entry === undefined) return;
        if (entry.isIntersecting) {
          // 可见后稳定 240ms 再发（防快速滚动时乱发请求）。
          timer = setTimeout(() => setVisible(true), PROJECT_COVER_STABLE_DELAY_MS);
          observer.disconnect();
        } else if (timer !== undefined) {
          clearTimeout(timer);
          timer = undefined;
        }
      },
      { rootMargin: PROJECT_COVER_ROOT_MARGIN },
    );
    observer.observe(node);
    return () => {
      observer.disconnect();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [visible]);

  useEffect(() => {
    if (!visible || media === undefined) return;
    let cancelled = false;
    setState({ kind: "loading" });
    void loadProjectCover(row.dir, media).then((absolutePath) => {
      if (!cancelled) setState({ kind: "done", absolutePath });
    });
    return () => {
      cancelled = true;
    };
  }, [media, row.dir, visible]);

  const placeholder = <ProjectCoverPlaceholder projectName={row.name} />;
  // 行为锚（e1 P-179 判据）：让测试分得清「有图 ⇒ 出封面」与「无图 ⇒ 兜底」，
  // 不靠像素或 DOM 猜。
  //
  // ★ P-196：**idle 与 empty 必须分开**。原写法把 `idle`（还没开始
  //   读取：卡片未进可视区 / 夹具没给 `media`）也写成 `empty`，于是"等它离开
  //   loading"的判据在 idle 立刻通过——假绿（记录 661 核对：快照三张全兜底）。
  //   现在四态一一对应：idle（未读取）→ loading（读取中）→ image（有图）/
  //   empty（扫完且无图）。现有选择器不受影响：
  //   - `previewSettle` 等 `data-cover-state="image"`（未变）；
  //   - `projects-rest.spec` 等 `data-cover-state="empty"`（扫完无图仍是 empty）。
  const coverState =
    state.kind === "done"
      ? state.absolutePath !== null
        ? "image"
        : "empty"
      : state.kind;

  return (
    // P-432：封面是**纯展示层**（子树里没有可点控件），必须
    // `pointer-events-none` 让点击穿透到项目卡的整卡「打开」覆盖层；否则后渲染的
    // 封面（其 Radix 比例壳是 positioned，画在 z-0 覆盖层之上）会在真机上接住
    // 卡中心/左上的点击，整卡与双击打开失效（e1 核对：只有右下角 -6px 能命中
    // `projects-row-open`）。动作行两颗按钮不在本子树内，仍在 z-10 正常可点。
    <div ref={rootRef} className="w-full pointer-events-none">
      <PreviewFrame
        ratio="4/3"
        className="w-full"
        dataTestId="projects-cover"
        dataCoverState={coverState}
      >
        {state.kind === "loading" ? (
          <PreviewSkeleton />
        ) : state.kind === "done" && state.absolutePath !== null ? (
          <PreviewImage
            src={localFileUrl(state.absolutePath, baseUrl)}
            displayWidth={480}
            objectFit="cover"
            alt=""
            placeholder={<PreviewSkeleton />}
            fallback={placeholder}
          />
        ) : (
          placeholder
        )}
      </PreviewFrame>
    </div>
  );
}
