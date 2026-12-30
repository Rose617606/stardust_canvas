/** 画布层级常量表（单一契约面）。
 *
 * 这些数字不是"随便挑的 z-index"，是画布上三种叠放关系各占一档：
 *
 * | 档 | 用途 | 既有消费者 |
 * |---|---|---|
 * | 57 | 提示栈 / 工具浮坞 | `CanvasView` 的提示栈、`OutpaintModeOverlay`、`FilePanel` 的浮坞 |
 * | 60 | 对话框 / 右键菜单 | 详细编辑框、`FilePanel` 确认框、`NodeTagLabels`、`TagManagerPanel` |
 * | 70 | 对话框之上再叠的浮层 | 媒体放大层（P-398：详情框内打开，必须压过 60 档） |
 *
 * Why 只收拢本次涉及的两层（详情框＋放大层）：P-398 的可断言契约是
 * 「放大层 > 详情框」；不改无关组件，57/60 档的既有消费者不变。
 * 表把三档都写在一处，后续迁移有唯一落点，不再散落成各文件里的字面量。
 *
 * ★ 边界：本表只定义**档位顺序契约**（单测 `layerStack.test.ts` 钉住）；
 * "放大图真的盖在详情窗上、没被裁/遮"是布局事实，必须由真浏览器截图证明——
 * 单测不能代替截图。
 */
export const CANVAS_LAYER_Z_CLASS = {
  /** 提示栈 / 画布工具浮坞。 */
  NOTICE: "z-[57]",
  /** 对话框 / 右键菜单（同一档：菜单不叠在对话框里）。 */
  DIALOG: "z-[60]",
  /** 对话框之上再叠的浮层（媒体放大层）。 */
  ABOVE_DIALOG: "z-[70]",
} as const;

/** 详细编辑框（`MediaDetailDialog`）的档位。 */
export const MEDIA_DETAIL_DIALOG_Z_CLASS = CANVAS_LAYER_Z_CLASS.DIALOG;

/** 媒体放大层（`MediaZoomLightbox`）的档位：必须高于详情框。 */
export const IMAGE_LIGHTBOX_Z_CLASS = CANVAS_LAYER_Z_CLASS.ABOVE_DIALOG;
