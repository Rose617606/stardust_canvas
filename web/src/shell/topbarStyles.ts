/** 顶栏图标钮的黑底 ghost 语法 —— 实用工具三颗钮共用。
 *
 * Why 单独一处：同一段 className 要出现在支持／中英／账号三件上（>3 行须抽取）。
 * 出处＝App.tsx「重新加载」那颗的同款——即样张 `.topbar .btn.ghost` 的等价实现：
 * 文字/hover 走 `--header-fg` 的透明度派生，active 白块黑字反向反转（黑顶上
 * 墨黑块会隐形）。「重新加载」本身是带字宽钮、留在 App.tsx，不并进来。
 */

export const TOPBAR_ICON_BUTTON_CLASS =
  "text-header-foreground/60 hover:bg-header-foreground/10 hover:text-header-foreground active:bg-header-foreground active:text-header";
