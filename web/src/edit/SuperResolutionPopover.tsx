/** 视频超分那枚分辨率小浮层 —— 卡片上那颗「超分」点了之后**上屏的那一面**
 *（「双轨 双路由（API ＋ 自己的卡）」）。
 *
 * 面归属：本文件住在**媒体编辑域**（`web/src/edit/`）——它是超分这条 op 的界面那一半，
 * 判据与体构造在 `mediaEditOps.ts`（`resolveCardVideoEdit`／
 * `buildSuperResolutionCardBody`），传输面在 `mediaEditApi.ts`。
 *
 * ## 这一面的形态与文案键
 *
 * 本文件是卡上那颗「超分」点了之后上屏的浮层，里三行：
 * - 标题行：标题文案 `SUPER_RESOLUTION_TITLE`（上屏「超分」）与
 *   徽标文案（云轨「H3 原生超分」，见 `SUPER_RESOLUTION_ROUTE_LABELS`）；
 * - 分辨率行：文案 `SUPER_RESOLUTION_RESOLUTION_LABEL`（上屏「分辨率」）＋只读值
 *   ＋轨名徽标（`SUPER_RESOLUTION_ROUTE_LABELS`；本地轨徽标是本仓自定文案）；
 * - 操作行：取消（`SUPER_RESOLUTION_CANCEL_LABEL`）／生成（`SUPER_RESOLUTION_SUBMIT_LABEL`）。
 *
 * 分辨率**按轨给默认**（本地 1080p／云轨 2K），见 `defaultSuperResolutionResolution`。
 * 开层时先关同排其它浮层再开自己；关层＝收起浮层（只记埋点，不发请求）；提交前校验
 * 回执里的路径与 `providerTaskId`（缺一直接 return）。
 *
 * ★ 这一面落在**节点卡上**（B14 同一条落法：视频工具条那两条也在卡上）：
 * 面板宽度吃满卡宽（`w-full`），不另造一层 portal。
 *
 * ★ 五条形态决定（逐条记录，别当成抄错）：
 * 1. **宽度**：`w-full min-w-0`，跟着卡宽走——节点卡最窄 140px
 *    （`MediaNode` 的 `min-w-[140px]`），写死宽度会把卡撑变形、也可能把小窗口下的
 *    钮挤出可视区。
 * 2. **轨名一行**：这枚钮**可能打本地轨**（FlashVSR）⇒ 标题取通用那句「超分」；
 *    **这一次打哪条轨**由下面那枚轨名徽标如实说明（云轨徽标「H3 原生超分」，
 *    本地轨是本仓自定文案）。
 * 3. **计价角标**：本仓没有计价层 ⇒ 不挂角标，也不自造一个近义物。
 * 4. **入场动效**：零入场动效——MASTER 第 4 节立的是「静态零入场动效，全站过渡
 *    只有 hover/focus 0.15s」，且那条契约写明**与项目契约冲突时按项目办**
 *    （同 `OutpaintModeOverlay` 的处置）。
 * 5. **自动关层**（未选中节点／拖动中／多选／框选中 ⇒ 自动关）本文件**不做**：
 *    这一面落在卡上（卡本来就跟节点走）⇒ 没有可关的时机差（记在这里，别当漏做）。
 * 6. ★ **P-94 本仓新增：只读预览那一行**（「实际输出 W×H」＋loading／回落＋重试）。
 *    预览走 `GET /api/edit/super-resolution/preview`，与提交**同源**（后端同一
 *    `probe_media`＋`_super_resolution_target_params`）。**撤法**＝删后端路由并去掉
 *    这一行显示（`SUPER_RESOLUTION_PREVIEW_*` 文案一并退役）；不撤就按下面四条约束：
 *    ① 失败只说「输出尺寸以实际产物为准」，不许编造尺寸；② 拉取中短超时（客户端 5s）
 *    ＋loading，不许卡层；③ 失败可重试，不静默；④ 云轨不探测本地尺寸（实际尺寸由
 *    云端产物定，亮「实际尺寸以产物为准」）。本地轨 2K 今天不可选，面上标
 *    「2K 仅云轨/API」——档位边界，不是"忘了做下拉"。
 *
 * ## 两遍自查（反默认自检，逐条对 设计规范 MASTER）
 *
 * **第一遍（计划）**：一个视觉对象——一块浮层卡，里三行，别的什么都不加：
 * ① 标题行「超分」；② 一行「标签 ＋ 只读值 ＋ 轨名徽标」（本地轨 1080p／云轨 2K）；③ 操作行两颗钮
 * （取消＝次级／生成＝主 CTA 静止即墨黑，MASTER 第 2.6 节规则）。
 *
 * **第二遍（拿 MASTER 第 6 节「反 AI 味自审」逐条过）**：
 * ① 无奶油底/陶土橘——只用 token 表里的灰阶 ＋ 墨黑，橙一次都不用
 *（MASTER 第 5 节：橙是画布过程信号，这里没有过程态）；② 无全大写眉标；
 * ③ 无 `A · B · C` 中点 meta 串——那一行是"标签 ｜ 值 ｜ 徽标"三格并列，不是中点串；
 * ④ 无 `→` 结尾文案；⑤ **不用等宽字体**（本面没有路径/ID/键帽那三类合法出场位）；
 * ⑥ 圆角分档：浮层 12px（`rounded-lg`）／钮与值框 4px（`rounded-sm`，Button 基类档）
 *（MASTER 第 4 节"三档有别"）；⑦ **零入场动效**（见上面"形态决定"第 4 条）。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "../components/ui/button";
import type { SuperResolutionPreviewResult } from "./mediaEditApi";
import {
  formatSuperResolutionOutputSize,
  SUPER_RESOLUTION_CANCEL_LABEL,
  SUPER_RESOLUTION_CLOUD_SIZE_NOTE,
  SUPER_RESOLUTION_LOCAL_2K_NOTE,
  SUPER_RESOLUTION_LOCAL_RESOLUTIONS,
  SUPER_RESOLUTION_OUTPUT_SIZE_PREFIX,
  SUPER_RESOLUTION_PREVIEW_FALLBACK_TEXT,
  SUPER_RESOLUTION_PREVIEW_LOADING_TEXT,
  SUPER_RESOLUTION_PREVIEW_RETRY_LABEL,
  SUPER_RESOLUTION_RESOLUTION_LABEL,
  SUPER_RESOLUTION_ROUTE_LABELS,
  SUPER_RESOLUTION_SUBMIT_LABEL,
  SUPER_RESOLUTION_TITLE,
  type SuperResolutionLocalResolution,
  type SuperResolutionRoute,
} from "./mediaEditOps";

/** 卡上那枚浮层的 testid（用例按它认"层开着"）。 */
export const SUPER_RESOLUTION_POPOVER_TESTID = "media-node-edit-super-resolution-popover";
export const SUPER_RESOLUTION_SUBMIT_TESTID = "media-node-edit-super-resolution-submit";
export const SUPER_RESOLUTION_CANCEL_TESTID = "media-node-edit-super-resolution-cancel";
export const SUPER_RESOLUTION_RESOLUTION_TESTID =
  "media-node-edit-super-resolution-resolution";
/** P-94：只读预览那一格（loading／实际输出／回落三态都写在它里面）。 */
export const SUPER_RESOLUTION_PREVIEW_TESTID =
  "media-node-edit-super-resolution-preview";
/** P-94：失败可重试（只在本地轨失败态出现）。 */
export const SUPER_RESOLUTION_PREVIEW_RETRY_TESTID =
  "media-node-edit-super-resolution-preview-retry";

export interface SuperResolutionPopoverProps {
  /** 这一发打哪条轨（判据在 `resolveCardVideoEdit`，本文件只负责如实画出来）。 */
  readonly route: SuperResolutionRoute;
  /** 当前选中的分辨率；本地轨 1080p/2K，云轨固定 2K。 */
  readonly resolution: SuperResolutionLocalResolution;
  /** 选中值变化；预览与提交必须跟随同一个值。 */
  readonly onResolutionChange: (resolution: SuperResolutionLocalResolution) => void;
  /** 「生成」（提交那一跳）。 */
  readonly onConfirm: () => void;
  /** 「取消」＝收起浮层（只记埋点，不发请求）。 */
  readonly onCancel: () => void;
  /** 请求在跑：两颗钮都压住（同卡上其余 op 的重入闸口径）。 */
  readonly running: boolean;
  /** P-94：只读预览的拉取口（**本地轨才用**；云轨的实际尺寸由云端产物定，不探测）。
   *
   * 缺省不传 ⇒ 直接亮回落文案——预览是增强，
   * 不许成为"没接上就空着／卡在 loading"的新缺口。
   */
  readonly loadPreview?: (() => Promise<SuperResolutionPreviewResult>) | undefined;
}

/** 预览那一格的三态：拉取中／拿到实际尺寸／回落（失败、超时、云轨、没接上）。 */
type PreviewState =
  | { status: "loading" }
  | { status: "ready"; width: number; height: number }
  | { status: "fallback" };

export function SuperResolutionPopover({
  route,
  resolution,
  onResolutionChange,
  onConfirm,
  onCancel,
  running,
  loadPreview,
}: SuperResolutionPopoverProps): React.ReactElement {
  const canPreview = route === "local" && loadPreview !== undefined;
  const [previewState, setPreviewState] = useState<PreviewState>(() =>
    canPreview ? { status: "loading" } : { status: "fallback" },
  );
  // Why 用代际号：关层／重试之后，上一发迟到的回体不许再 setState（否则旧尺寸会晚到
  // 一步盖掉新结果，React 还会对已卸载组件告警）。
  const previewGeneration = useRef(0);

  const runPreview = useCallback((): void => {
    // 云轨与"没接上拉取口"都不探测：本地探测对它们不是事实，亮回落文案即可。
    if (route !== "local" || loadPreview === undefined) {
      setPreviewState({ status: "fallback" });
      return;
    }
    const generation = previewGeneration.current + 1;
    previewGeneration.current = generation;
    setPreviewState({ status: "loading" });
    // Why 包一层：拉取口若**同步**抛（不是返回 rejected promise），不包就会从 effect
    // 里炸出去、整层渲染崩掉；这里把它也折进回落态（失败可重试，不静默）。
    let pending: Promise<SuperResolutionPreviewResult>;
    try {
      pending = Promise.resolve(loadPreview());
    } catch {
      setPreviewState({ status: "fallback" });
      return;
    }
    void pending
      .then((result) => {
        if (previewGeneration.current !== generation) return;
        if (result.ok) {
          setPreviewState({
            status: "ready",
            width: result.output_width,
            height: result.output_height,
          });
          return;
        }
        // ★ 失败**不编造尺寸**：后端说算不出，就照后面那句回落文案上屏。
        setPreviewState({ status: "fallback" });
      })
      .catch(() => {
        if (previewGeneration.current !== generation) return;
        setPreviewState({ status: "fallback" });
      });
  }, [loadPreview, route]);

  useEffect(() => {
    runPreview();
    return () => {
      previewGeneration.current += 1;
    };
  }, [runPreview]);

  const previewText =
    previewState.status === "loading"
      ? SUPER_RESOLUTION_PREVIEW_LOADING_TEXT
      : previewState.status === "ready"
        ? `${SUPER_RESOLUTION_OUTPUT_SIZE_PREFIX} ${formatSuperResolutionOutputSize(
            previewState.width,
            previewState.height,
          )}`
        : route === "cloud"
          ? SUPER_RESOLUTION_CLOUD_SIZE_NOTE
          : SUPER_RESOLUTION_PREVIEW_FALLBACK_TEXT;

  return (
    <div
      data-testid={SUPER_RESOLUTION_POPOVER_TESTID}
      // `nodrag nopan nowheel`＝卡上所有控件族共同的三个类（点/拖/滚不许穿到画布）。
      className="nodrag nopan nowheel flex w-full min-w-0 flex-col gap-2 rounded-lg border border-border bg-card p-2.5 shadow-sm"
    >
      <div className="text-[13px] leading-[1.3] font-medium text-foreground">
        {SUPER_RESOLUTION_TITLE}
      </div>
      <div className="flex flex-col gap-1">
        <span className="text-[11px] text-muted-foreground">
          {SUPER_RESOLUTION_RESOLUTION_LABEL}
        </span>
        {/* 本地轨开放 1080p/2K；云轨 DTO 只收 2K，仍锁单值。
            选中值由父级持有，预览与提交共用，禁止只换显示不换请求。 */}
        <div className="flex min-w-0 items-center gap-1.5">
          <select
            data-testid={SUPER_RESOLUTION_RESOLUTION_TESTID}
            aria-label={SUPER_RESOLUTION_RESOLUTION_LABEL}
            className="h-6 min-w-0 flex-1 cursor-pointer rounded-sm border border-input bg-background px-2 text-[12px] text-foreground disabled:cursor-not-allowed disabled:opacity-60"
            value={resolution}
            disabled={route === "cloud" || running}
            onChange={(event) =>
              onResolutionChange(event.target.value as SuperResolutionLocalResolution)
            }
          >
            {route === "cloud" ? (
              <option value="2K">2K</option>
            ) : (
              SUPER_RESOLUTION_LOCAL_RESOLUTIONS.map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))
            )}
          </select>
          <span className="flex-none rounded-full border border-border px-1.5 py-px text-[10px] leading-[14px] text-muted-foreground">
            {SUPER_RESOLUTION_ROUTE_LABELS[route]}
          </span>
        </div>
        {/* 默认仍是 1080p；2K 可选，但成本要写在选择旁边。 */}
        {route === "local" ? (
          <span className="text-[10px] leading-[14px] text-muted-foreground">
            {SUPER_RESOLUTION_LOCAL_2K_NOTE}
          </span>
        ) : null}
      </div>
      <div className="flex items-center justify-between gap-1.5">
        <span
          data-testid={SUPER_RESOLUTION_PREVIEW_TESTID}
          className="min-w-0 text-[11px] leading-[1.3] text-muted-foreground"
        >
          {previewText}
        </span>
        {/* 失败可重试：只在"本地轨＋真接了拉取口"时出现；云轨没有可重试的本地探测。 */}
        {previewState.status === "fallback" && canPreview ? (
          <button
            type="button"
            data-testid={SUPER_RESOLUTION_PREVIEW_RETRY_TESTID}
            onClick={runPreview}
            className="flex-none cursor-pointer border-0 bg-transparent p-0 text-[11px] leading-[1.3] text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {SUPER_RESOLUTION_PREVIEW_RETRY_LABEL}
          </button>
        ) : null}
      </div>
      <div className="flex items-center justify-end gap-2">
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid={SUPER_RESOLUTION_CANCEL_TESTID}
          onClick={onCancel}
          disabled={running}
        >
          {SUPER_RESOLUTION_CANCEL_LABEL}
        </Button>
        <Button
          type="button"
          variant="default"
          size="sm"
          data-testid={SUPER_RESOLUTION_SUBMIT_TESTID}
          onClick={onConfirm}
          disabled={running}
        >
          {SUPER_RESOLUTION_SUBMIT_LABEL}
        </Button>
      </div>
    </div>
  );
}
