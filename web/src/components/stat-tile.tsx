/** 数字块 —— 标签在上、数字在下（Ant `Statistic/card` 只作版式参考，不引运行时）。
 *
 * Why 单独抽：成片台改版把“排队中 X · 运行中 Y · 合计 Z”从一句话拆成三块，
 * 三块必须同形同高；抽成一件后，数字档位与标签档位只写一处。
 */

import type { ReactNode } from "react";

import { cn } from "../lib/utils";

export interface StatTileProps {
  readonly label: string;
  readonly value: ReactNode;
  /** 数字下面的补充内容（例如已知量占比条）。 */
  readonly children?: ReactNode;
  readonly className?: string;
  readonly testId?: string;
}

export function StatTile({ label, value, children, className, testId }: StatTileProps) {
  return (
    <div
      className={cn(
        "flex min-w-0 flex-col gap-1.5 rounded-lg border border-border bg-card px-3 py-2.5",
        className,
      )}
      data-testid={testId}
    >
      <span className="text-[11px] leading-none text-muted-foreground">{label}</span>
      <span className="font-sans text-[22px] leading-none font-medium tabular-nums text-foreground">
        {value}
      </span>
      {children}
    </div>
  );
}
