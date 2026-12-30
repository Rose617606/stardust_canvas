/** 空态 —— 图标 + 一句“这里该有什么” + 可选动作（官方无 Empty 件，自研）。
 *
 * Why 不用一句话了事：Ant `research-empty.zh-CN.md` 的空态要说明该有什么并给一个
 * 能立刻做起的动作；本页的真实空态（“暂无生成排队”）没有服务端动作可给，动作位留空。
 */

import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "../lib/utils";

export interface EmptyStateProps {
  readonly icon: LucideIcon;
  readonly title: string;
  readonly description?: string;
  readonly action?: ReactNode;
  readonly className?: string;
  readonly testId?: string;
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
  testId,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center gap-2 rounded-lg border border-dashed border-border px-4 py-8 text-center",
        className,
      )}
      data-testid={testId}
    >
      <Icon aria-hidden="true" className="size-5 text-muted-foreground" />
      <span className="text-[12px] font-medium text-foreground">{title}</span>
      {description === undefined ? null : (
        <span className="max-w-md text-[11px] leading-relaxed text-muted-foreground">
          {description}
        </span>
      )}
      {action}
    </div>
  );
}
