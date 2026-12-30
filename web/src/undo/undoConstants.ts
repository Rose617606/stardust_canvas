/** 撤销族的常量与上屏文案：端点、删除撤销窗口、zh 文案、快捷键签。
 *
 * 本文件只放值和纯函数（无 I/O）。`UNDO_API_PATH` 只由传输层 `undoApi.ts` 拿去拼
 * 请求，别处不要复制这一串——路径只有一个事实来源。
 */

import type { HistoryBlockReason } from "./canvasHistory";

/** undo/redo 两个方向的联合。 */
type HistoryDirection = "undo" | "redo";

/** 撤销端点。 */
export const UNDO_API_PATH = "/api/operations/undo";

/** 删除操作的撤销窗口（毫秒）。 */
export const DELETE_UNDO_TTL_MS = 10_000;

/** 删除成功 toast 的计数文案。 */
export function deleteUndoToastText(count: number): string {
  return `删除了 ${count} 个文件，点「撤销」可以恢复`;
}

/** toast 上那颗撤销钮的文字。 */
export const DELETE_UNDO_BUTTON_TEXT = "撤销";

/** 撤销整体失败时的标题。 */
export const UNDO_FAILED_TEXT = "撤销失败";

/** 目标路径已被占用时的说明（比通用失败多给出了下一步）。 */
export const UNDO_PATH_CONFLICT_TEXT = "这次撤销没成功，因为目标位置已经有同名文件";

/** 错误体代码：目标已过期（HTTP 410，消费者保持静默）。 */
export const UNDO_TARGET_EXPIRED_CODE = "UNDO_TARGET_EXPIRED";

/** 错误体代码：目标路径冲突（HTTP 409）。 */
export const UNDO_PATH_CONFLICT_CODE = "UNDO_PATH_CONFLICT";

/** 画布右键菜单的两条标签。 */
export const CANVAS_UNDO_LABEL = "撤销";
export const CANVAS_REDO_LABEL = "重做";

/** 可点态悬停说明：撤销＝退回上一步；重做＝撤销栈前进（不是重跑生成）。 */
export const CANVAS_UNDO_HINT = "撤销上一次操作";
export const CANVAS_REDO_HINT = "把刚才撤销的那一步再做一遍";

/** 灰态说明：为什么点不了。灰态必须在菜单里可见，不能只挂在原生 title 上。 */
export const CANVAS_UNDO_EMPTY_HINT = "当前没有可撤销的步骤";
export const CANVAS_REDO_EMPTY_HINT = "当前没有可重做的步骤";

interface DirectionTexts {
  readonly undo: string;
  readonly redo: string;
}

/** 回卷被挡的两类理由 × 两个方向：每格一句完整的话。 */
const HISTORY_BLOCKED_TEXTS: Record<HistoryBlockReason, DirectionTexts> = {
  generating: {
    undo: "正在生成，暂时不能撤销；等这次生成结束再试",
    redo: "正在生成，暂时不能重做；等这次生成结束再试",
  },
  task_retained: {
    undo: "这张卡还有未完成的生成任务，现在不能撤销。请先按卡片上的恢复提示处理",
    redo: "这张卡还有未完成的生成任务，现在不能重做。请先按卡片上的恢复提示处理",
  },
};

/**
 * 回卷被挡时给用户看的那句话。
 *
 * 只有 `"undo"` 是特殊向；理由只有 `"task_retained"` 是特殊档。未知值分别退回
 * redo 与 generating（与二值联合的全定义保持一致）。
 */
export function historyBlockedText(
  direction: HistoryDirection,
  reason: HistoryBlockReason,
): string {
  const directionSlot: HistoryDirection = direction === "undo" ? "undo" : "redo";
  const texts = HISTORY_BLOCKED_TEXTS[reason] ?? HISTORY_BLOCKED_TEXTS.generating;
  return texts[directionSlot];
}

type CanvasPlatform = "mac" | "windows" | "other";

interface PlatformProbe {
  readonly platform: Exclude<CanvasPlatform, "other">;
  readonly needle: string;
}

/** 顺序有意义：mac 先于 windows，命中即停。 */
const PLATFORM_PROBES: readonly PlatformProbe[] = [
  { platform: "mac", needle: "mac" },
  { platform: "windows", needle: "win" },
];

/** 没有 navigator（非浏览器环境）按空串处理，落到 other。 */
function detectCanvasPlatform(): CanvasPlatform {
  const raw =
    typeof navigator === "undefined" ? "" : navigator.platform || navigator.userAgent;
  const name = raw.toLowerCase();
  const hit = PLATFORM_PROBES.find((probe) => name.includes(probe.needle));
  return hit === undefined ? "other" : hit.platform;
}

interface ShortcutLabels {
  readonly undo: readonly string[];
  readonly redo: readonly string[];
}

/** 非 mac 桌面共用一套键位。 */
const DESKTOP_SHORTCUT_LABELS: ShortcutLabels = {
  undo: ["Ctrl", "Z"],
  redo: ["Ctrl", "Shift", "Z"],
};

const SHORTCUT_LABELS_BY_PLATFORM: Record<CanvasPlatform, ShortcutLabels> = {
  mac: { undo: ["⌘", "Z"], redo: ["⇧", "⌘", "Z"] },
  windows: DESKTOP_SHORTCUT_LABELS,
  other: DESKTOP_SHORTCUT_LABELS,
};

/** 撤销/重做的快捷键显示签。每次返回新数组，调用方可随意改。 */
export function resolveCanvasShortcutLabels(accelerator: HistoryDirection): string[] {
  const slot: HistoryDirection = accelerator === "redo" ? "redo" : "undo";
  return [...SHORTCUT_LABELS_BY_PLATFORM[detectCanvasPlatform()][slot]];
}
