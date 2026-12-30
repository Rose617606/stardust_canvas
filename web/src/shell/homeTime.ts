/** 首页时间列的两个口径（P-408）。
 *
 * - **Hero「上次打开」**：版式基线写「10 月 30 日 14:29」——绝对日期到分钟。
 * - **最近作品卡**：版式基线写「今天 14:18 / 昨天 20:16」——当天/隔天用相对词，
 *   更早用绝对日期。
 *
 * 所有值都是**本地时区**（用户的机器时间），不转 UTC：首页是给人看的，不是日志。
 * `ms <= 0` / 非有限数 / 坏日期一律回空串——调用方据此不画这一格（**不编 1970**）。
 */

const MS_PER_DAY = 86_400_000;
const PAD_WIDTH = 2;

function pad2(value: number): string {
  return String(value).padStart(PAD_WIDTH, "0");
}

function clockOf(date: Date): string {
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

function isValidTimestamp(ms: number): boolean {
  return Number.isFinite(ms) && ms > 0 && !Number.isNaN(new Date(ms).getTime());
}

/** 本地零点的时间戳（用来按"日历日"算今天/昨天，不受 DST 的 23/25 小时干扰）。 */
function startOfLocalDay(ms: number): number {
  const date = new Date(ms);
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/** 「10 月 30 日 14:29」——Hero 的「上次打开」。 */
export function formatHomeAbsoluteTimestamp(ms: number): string {
  if (!isValidTimestamp(ms)) return "";
  const date = new Date(ms);
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${clockOf(date)}`;
}

/** 「今天 14:18」／「昨天 20:16」／更早「10 月 30 日 14:29」。 */
export function formatHomeRelativeTimestamp(ms: number, now: number = Date.now()): string {
  if (!isValidTimestamp(ms) || !isValidTimestamp(now)) return "";
  const date = new Date(ms);
  // 用日历日差而不是毫秒差：今天 00:05 与昨天 23:55 只差 10 分钟，但必须是「今天／昨天」。
  const dayDifference = Math.round(
    (startOfLocalDay(now) - startOfLocalDay(ms)) / MS_PER_DAY,
  );
  if (dayDifference === 0) return `今天 ${clockOf(date)}`;
  if (dayDifference === 1) return `昨天 ${clockOf(date)}`;
  return formatHomeAbsoluteTimestamp(ms);
}
