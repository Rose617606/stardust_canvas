/** 媒体文件查看器／对话框 —— 「点一下就能看/播这个文件」的共用一件（P-451＋P-347）。
 *
 * ## 为什么要有它
 *
 * E99 第 22.1 节实读后端：`/api/assets` 200、缩略图 200/304、
 * `video-playback`/`video-stream` 206 ⇒ **后端全成功，缺陷在前端展示层**。两页的
 * 前端缺口各不相同（P-451 成片台缩略图**根本没有点击处理**；P-347 资产页预览把
 * **工作区相对路径**喂给了只吃**绝对路径**的 `/api/local-file`，后端 400），但
 * 「点开看文件」落到的界面是同一件事——所以查看器只写这一份：
 *
 * - 成片台：`generationOps/RecentOutputsPanel` 的产物卡点开 → 本对话框；
 * - 资产页：`assetSurface/ProjectFilesView` 的预览抽屉里直接内嵌 `MediaFileViewer`。
 *
 * ## 形态
 *
 * 取舍：否决「每页各写一个弹层」：两页会各自漂（P-347 已经漂过一次）。
 * 定稿：查看器（媒体元素＋失败出口）与对话框（标题／关闭／尺寸）分成两层，
 * 抽屉只借查看器、不嵌套第二层对话框；成片台借对话框。
 *
 * ## 失败不静默（工程底线 #7）
 *
 * 媒体元素 `onError` ⇒ 明确一句「文件加载失败」＋「在新窗口打开」的**可点出口**
 * （壳里新窗口走系统浏览器，`desktop/main.js` 的 `setWindowOpenHandler`，不是死路）。
 * 不支持内嵌的类型（文本/其它）同样给这句出口——**不画假播放器、不留空白**。
 *
 * ## 尺寸
 *
 * 图片/视频按 `object-contain` 收在 `min(70vh, ...)` 里；不引入第二套主题、
 * 不手搓播放控件——原生 `controls`（键盘/读屏免费，与 `MediaNode` 的播放器同一取舍）。
 */

import { useId, useState } from "react";
import { X } from "lucide-react";

import { Button } from "../components/ui/button";
import { Dialog, DialogContent } from "../components/ui/dialog";

/** 查看器认的媒体大类（与资产表/成片台的 kind 同词；其它归 `other`）。 */
export type MediaFileViewerKind = "image" | "video" | "audio" | "other";

/** 对话框与各媒体元素的测试锚（测试与真机脚本共用；改这里就是改契约）。 */
export const MEDIA_FILE_DIALOG_TESTID = "media-file-dialog";
export const MEDIA_FILE_VIEWER_TESTIDS = {
  image: "media-file-viewer-image",
  video: "media-file-viewer-video",
  audio: "media-file-viewer-audio",
  unsupported: "media-file-viewer-unsupported",
  failed: "media-file-viewer-failed",
} as const;

export const MEDIA_FILE_CLOSE_LABEL = "关闭";
export const MEDIA_FILE_OPEN_NEW_TAB_LABEL = "在新窗口打开";
export const MEDIA_FILE_UNSUPPORTED_TEXT = "这类文件不支持内嵌查看，可在新窗口打开。";
export const MEDIA_FILE_LOAD_FAILED_TEXT = "文件加载失败——可在新窗口打开重试。";

/** 「在新窗口打开」出口：壳里的新窗口被 `setWindowOpenHandler` 转系统浏览器，
 *  浏览器里就是新标签（与项目详情页「点资产取原件」同一形态）。
 *  `text-foreground no-underline` 两件不是装饰：本仓不引 preflight，裸 `<a>` 吃 UA 蓝字下划线。 */
export function MediaFileOpenLink({
  src,
  className,
}: {
  readonly src: string;
  readonly className?: string;
}) {
  return (
    <a
      href={src}
      target="_blank"
      rel="noopener noreferrer"
      className={`cursor-pointer text-xs text-accent-ink underline underline-offset-2 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none ${className ?? ""}`}
    >
      {MEDIA_FILE_OPEN_NEW_TAB_LABEL}
    </a>
  );
}

/** 失败/不支持态：一句人话＋出口（两者都不许只剩一片空白）。 */
function ViewerMessage({ text, src, testId }: { text: string; src: string; testId: string }) {
  return (
    <div
      data-testid={testId}
      role="alert"
      className="flex max-w-[420px] flex-col items-center gap-2 p-4 text-center text-xs text-muted-foreground"
    >
      <span>{text}</span>
      <MediaFileOpenLink src={src} />
    </div>
  );
}

function MediaFileViewerContent({
  kind,
  src,
  name,
  poster,
}: Required<Pick<MediaFileViewerProps, "kind" | "src" | "name">> &
  Pick<MediaFileViewerProps, "poster">) {
  const [failed, setFailed] = useState(false);

  if (kind === "other") {
    return (
      <ViewerMessage
        text={MEDIA_FILE_UNSUPPORTED_TEXT}
        src={src}
        testId={MEDIA_FILE_VIEWER_TESTIDS.unsupported}
      />
    );
  }
  if (failed) {
    return (
      <ViewerMessage
        text={MEDIA_FILE_LOAD_FAILED_TEXT}
        src={src}
        testId={MEDIA_FILE_VIEWER_TESTIDS.failed}
      />
    );
  }
  if (kind === "video") {
    return (
      <video
        data-testid={MEDIA_FILE_VIEWER_TESTIDS.video}
        src={src}
        poster={poster}
        controls
        playsInline
        preload="metadata"
        onError={() => setFailed(true)}
        className="max-h-full w-full rounded-sm bg-black object-contain"
      />
    );
  }
  if (kind === "audio") {
    return (
      <audio
        data-testid={MEDIA_FILE_VIEWER_TESTIDS.audio}
        src={src}
        controls
        preload="metadata"
        onError={() => setFailed(true)}
        className="w-full max-w-[560px]"
      />
    );
  }
  return (
    <img
      data-testid={MEDIA_FILE_VIEWER_TESTIDS.image}
      src={src}
      alt={name}
      onError={() => setFailed(true)}
      className="max-h-full max-w-full rounded-sm object-contain"
    />
  );
}

export interface MediaFileViewerProps {
  readonly kind: MediaFileViewerKind;
  /** 浏览器可直接取的原件 URL（相对路径走 `/files/…`，绝对路径走 `/api/local-file`）。 */
  readonly src: string;
  readonly name: string;
  /** 视频封面（可缺省；缩略图口出的 JPEG）。 */
  readonly poster?: string;
}

/** 媒体查看器本体：`<img>` / `<video controls>` / `<audio controls>` / 明确出口。
 *  `key` 挂在按 URL 分开的内件上：换文件＝重新挂载，失败态不会带到下一个文件
 *  （与 `components/preview-slot.tsx` 的 `PreviewImageContent` 同一理由）。 */
export function MediaFileViewer(props: MediaFileViewerProps) {
  return <MediaFileViewerContent key={`${props.kind}:${props.src}`} {...props} />;
}

export interface MediaFileDialogProps {
  readonly open: boolean;
  readonly onClose: () => void;
  readonly name: string;
  readonly kind: MediaFileViewerKind;
  readonly src: string;
  readonly poster?: string;
  /** 覆盖测试锚（默认 `MEDIA_FILE_DIALOG_TESTID`）。 */
  readonly testId?: string;
}

/** 文件查看对话框（受控；关闭三条路 ✕／Esc／点遮罩都汇到 `onClose`）。 */
export function MediaFileDialog({
  open,
  onClose,
  name,
  kind,
  src,
  poster,
  testId = MEDIA_FILE_DIALOG_TESTID,
}: MediaFileDialogProps) {
  // K10：可见标题必须同时是对话框的**可访问名**。
  // `components/ui/dialog.tsx` 刻意裁掉了官方 DialogTitle 的导出，所以这里不引第二套
  // 标题件，而是给可见标题一个 id、让 DialogContent 的 `aria-labelledby` 指过去
  // （Radix 的 Content 实现把 `...contentProps` 铺在自己的 aria 之后，能覆盖）。
  const titleId = useId();
  if (!open) return null;
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent
        aria-labelledby={titleId}
        aria-describedby={undefined}
        data-testid={testId}
        className="flex max-h-[86vh] w-[min(1080px,calc(100vw-2rem))] max-w-none flex-col gap-0 overflow-hidden p-0"
      >
        <div className="flex flex-none items-center gap-2 border-b border-border px-4 py-2.5">
          <span
            id={titleId}
            className="min-w-0 flex-1 truncate text-sm font-medium text-foreground"
            title={name}
          >
            {name}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-7 flex-none"
            aria-label={MEDIA_FILE_CLOSE_LABEL}
            onClick={onClose}
          >
            <X aria-hidden="true" />
          </Button>
        </div>
        {/* 媒体区给**确定高度**：`max-h-full` 才有解析对象（媒体框不能靠内容把窗撑爆）。 */}
        <div className="flex h-[min(70vh,620px)] w-full items-center justify-center overflow-auto bg-muted p-3">
          <MediaFileViewer kind={kind} src={src} name={name} poster={poster} />
        </div>
      </DialogContent>
    </Dialog>
  );
}
