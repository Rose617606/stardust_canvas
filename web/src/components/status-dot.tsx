/** 状态点 + 词 —— 颜色只作辅助，词才是判据。
 *
 * 色档：
 * - `running` 用项目唯一的信号橙 `--accent`（只给进行中，不做大面积底色）；
 * - `success` 用 `--success`，`failed` 用 `--destructive`；
 * - `queued` / `neutral` 用 `--muted-foreground`（不抢眼）。
 */

import { cn } from "../lib/utils";

export type StatusTone = "queued" | "running" | "success" | "failed" | "neutral";

const TONE_DOT_CLASS: Readonly<Record<StatusTone, string>> = {
  queued: "bg-muted-foreground",
  running: "bg-accent animate-pulse motion-reduce:animate-none",
  success: "bg-success",
  failed: "bg-destructive",
  neutral: "bg-muted-foreground",
};

export interface StatusDotProps {
  readonly tone: StatusTone;
  readonly label: string;
  readonly className?: string;
  readonly testId?: string;
}

export function StatusDot({ tone, label, className, testId }: StatusDotProps) {
  return (
    <span
      className={cn("inline-flex items-center gap-1.5 text-[11px] leading-none", className)}
      data-testid={testId}
    >
      <span
        aria-hidden="true"
        className={cn("size-1.5 shrink-0 rounded-full", TONE_DOT_CLASS[tone])}
      />
      <span className="text-foreground">{label}</span>
    </span>
  );
}
