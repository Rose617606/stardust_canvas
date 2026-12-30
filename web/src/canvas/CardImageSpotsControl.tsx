/** 卡上「首帧 / 尾帧」两格图片落点 —— 生成块里的直接落点 UI（P-231）。
 *
 * ## 形态与出处
 *
 * 货单（`comfyui-workflows/h3_t2v.manifest.json`）声明了 `image_paths.spots` 两格，
 * 但卡上此前只有「上游连图」这一条路（`MediaNode.handleGenerate` 的 `imagePaths`），
 * 用户没法在卡上直接给首帧/尾帧。本组件补的就是这两个**直接落点**。
 *
 * 控件全部取项目现成件：
 * - 选择已有图片 ⇒ `components/ui/native-select`（shadcn registry `native-select` 的
 *   本仓拷贝，取回；同例＝文档选择/作用域过滤那几处）；
 * - 上传/清除 ⇒ `components/ui/button`；
 * - 上传口 ⇒ `upload/uploadApi.ts` 的 `createUploadClient`（`POST /api/upload` 那条
 *   **既有**链，与建卡菜单/录音上传同一个口；不另造协议）；
 * - 已有图片清单 ⇒ `tags/assetIndex` 的快照 ＋ `upload/mediaKinds.ts` 的
 *   `mediaAssetsForKind`（与建卡菜单同一份过滤判据，不从扩展名再猜一遍）。
 *
 * ## 三条硬口径
 *
 * 1. **位置就是契约**：第 1 行写 `image_paths[0]`、第 2 行写 `[1]`
 *    （见 `canvas/cardImageSpots.ts` 头注与执行器 `_select_indexed_item`）。
 * 2. **写回落空必须出声**：`updateNodeData` 回 false（节点已不在画布/没装写口）时
 *    亮 `role=alert`，不装作存上（与提示词块同一条）。
 * 3. **不静默提交**：只给尾帧时，卡上就地说明"前面空着会落错位置"；点击生成时
 *    `mergeImageSpotPaths` 还会再挡一道（`MediaNode.handleGenerate`）。
 *
 * ## 已知边界
 *
 * - 「选择已有图片」只列资产索引里 `type === "image"` 且 `path` 非空的行；刚上传、
 *   索引还没刷新的图不在清单里，但会以「当前」一项显示在选中行（不丢值）。
 * - 上传成功但入册失败（`UploadedFile.enrollError`）时，路径仍可用于生成——卡上
 *   提示这件事，不把它当上传失败。
 * - 画布外渲染 / 没装写入口时整件不画（降级不是撒谎）。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "../components/ui/button";
import {
  NativeSelect,
  NativeSelectOption,
} from "../components/ui/native-select";
import { GATEWAY_BASE_URL, mediaFileUrl } from "../api/mediaUrl";
import { getWorkspaceCacheTag } from "../api/workspaceTag";
import { fileNameFromPath } from "../components/media-slot/mediaSlotDisplay";
import { useUpdateNodeData } from "./nodeDataWrite";
import {
  imageSpotGapReason,
  resolveCardImageSpots,
  withImageSpotValue,
  type CardImageSpot,
  type CardImageSpotsNode,
} from "./cardImageSpots";
import {
  getDefaultAssetIndexClient,
  loadAssetIndex,
  useAssetIndexSnapshot,
} from "../tags/assetIndex";
import {
  MEDIA_KIND_ACCEPT,
  fileMatchesAccept,
  mediaAssetsForKind,
} from "../upload/mediaKinds";
import { createUploadClient, type UploadedFile } from "../upload/uploadApi";

export const CARD_IMAGE_SPOTS_BLOCK_TESTID = "canvas-card-image-spots";
export const CARD_IMAGE_SPOTS_NOTE_TESTID = "canvas-card-image-spots-note";

/** 每一格行与其内部控件的锚：`canvas-card-image-spot-0` / `…-0-upload` 一族。 */
export function imageSpotTestId(index: number): string {
  return `canvas-card-image-spot-${index}`;
}

const BLOCK_TITLE = "图片落点";
const UPLOAD_LABEL = "上传";
const UPLOADING_LABEL = "上传中…";
const PICK_PLACEHOLDER = "选择已有图片";
const CLEAR_LABEL = "清除";
const NO_ASSETS_LABEL = "没有可选的已有图片（刚上传的显示为「当前」）";
const WRITE_FAILED_TEXT = "画布上已经找不到这个节点，所以没能保存。";

/** 行提示 / 上传错误的显示档：错误走 alert，提示走 status。 */
interface SpotNotice {
  kind: "error" | "info";
  text: string;
}

export interface CardImageSpotsControlProps {
  /** 卡片给这一层的三格（与 `cardGeneration` / `cardParams` 同形）。 */
  node: CardImageSpotsNode;
  /** 上传口（`POST /api/upload`）；缺省按网关基址自建，测试可注入。 */
  uploadImage?: (file: File) => Promise<UploadedFile>;
}

/** 一格图片落点：预览 ＋ 上传 ＋ 选择已有 ＋ 清除。 */
function ImageSpotRow({
  spot,
  value,
  options,
  uploading,
  disabled,
  onUpload,
  onPick,
  onClear,
}: {
  spot: CardImageSpot;
  value: string;
  options: readonly { path: string; name: string }[];
  /** 这一行自己在上传：只换按钮文案。 */
  uploading: boolean;
  /** 任意一行在上传：**两行一起禁**（见 `handleUpload` 的并发 Why）。 */
  disabled: boolean;
  onUpload: (spot: CardImageSpot, file: File) => void;
  onPick: (spot: CardImageSpot, path: string) => void;
  onClear: (spot: CardImageSpot) => void;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const testId = imageSpotTestId(spot.index);
  const optionPaths = new Set(options.map((option) => option.path));
  // 刚上传的图可能还没进资产索引：它不在 options 里时补一条「当前」，避免 select
  // 的 value 与选项对不上（浏览器会显示成空白，用户以为图没了）。
  const showCurrentOption = value !== "" && !optionPaths.has(value);

  return (
    <div
      data-testid={testId}
      className="flex min-w-0 flex-col gap-1 rounded-sm border border-border bg-background/60 p-1.5"
    >
      <div className="flex min-w-0 items-center gap-1.5">
        <span className="flex-none text-[11px] leading-none font-medium text-foreground">
          {spot.label}
        </span>
        <span className="flex-none text-[10px] leading-none text-muted-foreground">
          第 {spot.index + 1} 张
        </span>
        {value !== "" ? (
          <>
            <img
              src={mediaFileUrl(value, GATEWAY_BASE_URL, getWorkspaceCacheTag())}
              alt=""
              className="size-7 flex-none rounded-sm bg-muted object-cover"
            />
            <span
              className="min-w-0 flex-1 truncate font-mono text-[10px] text-muted-foreground"
              title={value}
            >
              {fileNameFromPath(value)}
            </span>
          </>
        ) : (
          <span className="min-w-0 flex-1 text-[10px] leading-none text-muted-foreground">
            未选
          </span>
        )}
      </div>
      <div className="flex min-w-0 items-center gap-1.5">
        <input
          ref={inputRef}
          type="file"
          className="hidden"
          accept={MEDIA_KIND_ACCEPT.image}
          data-testid={`${testId}-upload-input`}
          onChange={(event) => {
            const file = event.target.files?.[0];
            // 清空 value：同一条文件连选两次也要再触发 change（照 `MediaAssetPicker`）。
            event.target.value = "";
            if (file !== undefined) onUpload(spot, file);
          }}
        />
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="flex-none border border-border bg-card hover:border-muted-foreground/40 hover:bg-secondary"
          data-testid={`${testId}-upload`}
          disabled={disabled}
          onClick={() => inputRef.current?.click()}
        >
          {uploading ? UPLOADING_LABEL : UPLOAD_LABEL}
        </Button>
        <div className="min-w-0 flex-1 [&>div]:w-full">
          <NativeSelect
            size="sm"
            className="h-7 rounded-sm border-input bg-background pr-7 pl-1.5 text-[11px]"
            data-testid={`${testId}-select`}
            aria-label={`${spot.label}：选择已有图片`}
            value={value}
            disabled={disabled}
            onChange={(event) => onPick(spot, event.target.value)}
          >
            <NativeSelectOption value="">{PICK_PLACEHOLDER}</NativeSelectOption>
            {showCurrentOption ? (
              <NativeSelectOption value={value}>
                {fileNameFromPath(value)}（当前）
              </NativeSelectOption>
            ) : null}
            {options.map((option) => (
              <NativeSelectOption key={option.path} value={option.path}>
                {option.name}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        {value !== "" ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="flex-none px-1.5 text-[10px] text-muted-foreground"
            data-testid={`${testId}-clear`}
            disabled={disabled}
            onClick={() => onClear(spot)}
          >
            {CLEAR_LABEL}
          </Button>
        ) : null}
      </div>
    </div>
  );
}

/**
 * 图片落点块。**不是图片落点卡 / 没接写入口时整件不画**——判据在
 * `resolveCardImageSpots` 那一份（两处各写一份会出现「画得出来却存不上」）。
 */
export function CardImageSpotsControl({ node, uploadImage }: CardImageSpotsControlProps) {
  const updateNodeData = useUpdateNodeData();
  const assetIndex = useAssetIndexSnapshot();
  const resolved = resolveCardImageSpots(node);
  /** 哪一行正在上传；`null` ＝ 空闲。
   *
   * ★ 只要不是 `null`，**两行一起禁用**（不只是上传那一行）：上传是异步的，
   * 另一格此刻的「选择/清除」会与上传返回后的写回抢同一份 `image_paths`。
   * 写回基准已经改成 ref（见下），但入口上也不许出现"边传边改"的两路写。 */
  const [busyIndex, setBusyIndex] = useState<number | null>(null);
  const [notice, setNotice] = useState<SpotNotice | null>(null);
  // ★ 上传是异步的：`handleUpload` 回来时，闭包里的 `node.data` 可能还是**发起上传那一拍**
  // 的快照。直接拿它写回会把这期间别人写进 `image_paths` 的值覆盖掉（e1 复核的并发写回）。
  // 所以写回基准放 ref：每次渲染跟文档对齐，写成功后也立即推进——上传返回时读的是
  // **最新**位置数组；两行在上传期间一起禁用，再从入口上堵掉这条竞态。
  const imagePathsRef = useRef<unknown>(node.data?.image_paths);
  const lastDocumentImagePaths = useRef<unknown>(node.data?.image_paths);
  if (lastDocumentImagePaths.current !== node.data?.image_paths) {
    lastDocumentImagePaths.current = node.data?.image_paths;
    imagePathsRef.current = node.data?.image_paths;
  }

  const upload = useMemo(
    () => uploadImage ?? createUploadClient({ baseUrl: GATEWAY_BASE_URL }).uploadFile,
    [uploadImage],
  );
  const options = useMemo(() => mediaAssetsForKind(assetIndex.assets, "image"), [assetIndex.assets]);
  // 资产索引是**附加数据**（`loadAssetIndex` 失败不抛；首屏由 `CanvasToolDock` 拉一次）。
  // 这一件要在「选择已有图片」里列出旧图，所以挂载时补拉一次：只挂在图片落点卡上，
  // 不在每张卡上发请求。客户端取**入口已灌进 store 的那一只**（没配就跳过——单测/
  // 画布外渲染不因此发真网络）。上传成功后再拉一次，让刚传的图进入可选行。
  const isSpotCard = resolved.state === "ready";
  useEffect(() => {
    if (!isSpotCard) return;
    const client = getDefaultAssetIndexClient();
    if (client !== null) void loadAssetIndex(client);
  }, [isSpotCard]);

  const writeSpot = useCallback(
    (spot: CardImageSpot, path: string): boolean => {
      if (updateNodeData === null) return false;
      // ★ 基准取 ref（最新文档值），不取闭包里的 `node.data`——上传返回时那一格可能已过期。
      const next = withImageSpotValue(imagePathsRef.current, spot.index, path);
      const landed = updateNodeData(node.id, { image_paths: next });
      if (landed) imagePathsRef.current = next;
      setNotice(landed ? null : { kind: "error", text: WRITE_FAILED_TEXT });
      return landed;
    },
    [node.id, updateNodeData],
  );

  const handlePick = useCallback(
    (spot: CardImageSpot, path: string): void => {
      writeSpot(spot, path);
    },
    [writeSpot],
  );

  const handleClear = useCallback(
    (spot: CardImageSpot): void => {
      writeSpot(spot, "");
    },
    [writeSpot],
  );

  const handleUpload = useCallback(
    async (spot: CardImageSpot, file: File): Promise<void> => {
      if (busyIndex !== null) return;
      if (!fileMatchesAccept(file, MEDIA_KIND_ACCEPT.image)) {
        setNotice({
          kind: "error",
          text: `${file.name} 类型不在允许范围内（要图片）。`,
        });
        return;
      }
      setBusyIndex(spot.index);
      setNotice(null);
      try {
        const uploaded = await upload(file);
        const landed = writeSpot(spot, uploaded.relative);
        // 刷新资产清单：让刚上传的图出现在「选择已有图片」里（失败不影响这次回填，
        // 当前值已经写进节点；`loadAssetIndex` 自己把错误记进 store）。
        const assetIndexClient = getDefaultAssetIndexClient();
        if (assetIndexClient !== null) void loadAssetIndex(assetIndexClient);
        // 文件已在工作区、路径可用于生成；入册失败只是资产清单里暂时看不到它。
        if (landed && uploaded.enrollError !== undefined && uploaded.enrollError !== "") {
          setNotice({
            kind: "info",
            text: `已上传到工作区，但没进资产库：${uploaded.enrollError}（路径已可用于生成）`,
          });
        }
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setNotice({ kind: "error", text: `上传失败：${message}` });
      } finally {
        setBusyIndex(null);
      }
    },
    [busyIndex, upload, writeSpot],
  );

  if (resolved.state !== "ready" || updateNodeData === null) return null;

  // 只给尾帧：就地说明（生成时 `mergeImageSpotPaths` 还会再挡一次）。
  const firstGap = resolved.spots.find((spot) => {
    const value = resolved.values[spot.index] ?? "";
    const hasLater = resolved.values
      .slice(spot.index + 1)
      .some((candidate) => candidate !== "");
    return value === "" && hasLater;
  });
  const gapNote = firstGap === undefined ? null : imageSpotGapReason(firstGap);
  const noticeIsError = notice?.kind === "error";

  return (
    // 三个 `nodrag nopan nowheel`：点/拖/滚不许穿到画布（与卡上其余控件同一条理由）。
    <div
      className="nodrag nopan nowheel mt-0.5 flex flex-none flex-col gap-1.5 border-t border-rule pt-[7px]"
      data-testid={CARD_IMAGE_SPOTS_BLOCK_TESTID}
    >
      <div className="flex items-center gap-1.5">
        <span className="text-[11px] font-semibold text-muted-foreground">{BLOCK_TITLE}</span>
        <span className="min-w-0 truncate text-[10px] leading-none text-muted-foreground">
          按位置进 image_paths
        </span>
      </div>
      {resolved.spots.map((spot) => (
        <ImageSpotRow
          key={spot.index}
          spot={spot}
          value={resolved.values[spot.index] ?? ""}
          options={options}
          uploading={busyIndex === spot.index}
          disabled={busyIndex !== null}
          onUpload={(target, file) => void handleUpload(target, file)}
          onPick={handlePick}
          onClear={handleClear}
        />
      ))}
      {options.length === 0 ? (
        <span className="text-[10px] leading-none text-muted-foreground">{NO_ASSETS_LABEL}</span>
      ) : null}
      {gapNote !== null ? (
        <span
          className="text-[10px] leading-[1.4] text-destructive"
          data-testid={CARD_IMAGE_SPOTS_NOTE_TESTID}
          role="alert"
        >
          {gapNote}
        </span>
      ) : null}
      {notice !== null ? (
        <span
          className={`min-w-0 break-words text-[10px] leading-[1.4] ${
            noticeIsError ? "text-destructive" : "text-muted-foreground"
          }`}
          data-testid={`${CARD_IMAGE_SPOTS_NOTE_TESTID}-${notice.kind}`}
          role={noticeIsError ? "alert" : "status"}
        >
          {notice.text}
        </span>
      ) : null}
    </div>
  );
}
