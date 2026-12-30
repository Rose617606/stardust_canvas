/** 框选层的**文案常量**（纯数据，无 React / import.meta 依赖）。
 *
 * Why 单独一格：Playwright spec 也要断言同一句文案。若从
 * `RegionSelectOverlay.tsx` import，Node 侧会沿模块图拉到 `import.meta.env`
 *（`src/canvas/constants.ts`）而当场崩——所以把**纯字符串**放这里，组件与 spec
 * 都从这里 import，单一来源、不复制。
 *
 * ★ 2026-11-11：擦除的框已收口——这格是唯一输入且必填，占位符不再提"可不框"。
 */

/** 擦除层的提示词标签（说人话：这格描述"擦什么"）。 */
export const REGION_SELECT_ERASE_PROMPT_LABEL = "要擦掉什么";

/** 擦除层的提示词占位符（框已收口，只描述要擦掉的对象）。 */
export const REGION_SELECT_ERASE_PROMPT_PLACEHOLDER =
  "用文字说明要擦掉的对象，例如：画面左侧的行人";
