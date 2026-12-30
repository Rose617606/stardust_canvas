/** 卡上参数那几件共用的读取 / 写法。
 *
 * Why 单开一件：`cardDuration.ts` 与 `cardParams.ts` 都要做同样两件事——从
 * `data.params` 读一格、按「键名规则」合并写回。第二份拷贝＝第二套标准
 * （同 `generationTaskCard.ts` / `cardGeneration.ts` 的 Why）。
 *
 * 本文件只管**形状**，不管哪张卡有哪一格——那张表在各参数模块里（`cardDuration.ts`
 * 的 `CARD_DURATION_SPECS`、`cardParams.ts` 的 `CARD_PARAM_SPECS`）。
 */

/** 与建卡同一套标准（`hasNonEmptyString`：`trim` 后非空才算有值）。 */
export function readNonBlankString(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** `data.params` → 普通对象；数组 / 字符串 / `null` 一律当「没写过」。
 *
 * Why 不收数组：执行口 `read_string_record` 会按下标收字符串值，但卡上这一格
 * 按对象读——别把「看起来像」当「就是」（#29）。
 */
export function readParamsObject(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return {};
  return value as Record<string, unknown>;
}

/**
 * 合并写回一格参数：**不动别的键**。
 *
 * Why 合并而不是覆盖：`updateNodeData` 那一口是 `data` 的**浅合并**
 * （`useCanvasDocument.ts`），传 `{ params }` 进去会把整张参数表换掉——卡上原有的
 * 别的参数会连同这一次改动一起消失。这里是那一层前面唯一的闸。
 *
 * Why 空串删键：协调者对齐单暗雷 #3——空串注入 `PrimitiveFloat` 不是「回默认值」，
 * 而是一条不合法的值。删键才是「这一格没给」。
 *
 * Why 要清 `legacyParamKeys`：同一个落点可能同时有 manifest 名与旧键约定名
 * （`duration` 与 `140:133.value`）。`inject` 按 dict 序先后写同一落点，
 * **后写的静默赢**——切到 manifest 名之后旧键必须删掉（暗雷 #2）。
 */
export function mergeCardParam(
  params: unknown,
  paramKey: string,
  value: string,
  legacyParamKeys: readonly string[] = [],
): Record<string, unknown> {
  const next = { ...readParamsObject(params) };
  if (value === "") {
    delete next[paramKey];
  } else {
    next[paramKey] = value;
  }
  for (const legacyKey of legacyParamKeys) delete next[legacyKey];
  return next;
}
