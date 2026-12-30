/** 工作流详情/加工面共用的分区壳 —— 小标题 ＋ 一条 hairline；折叠版默认收起。
 *
 * 为什么单独抽：详情抽屉与加工面两侧都要同一套"分区"观感。元数据类分区
 * （模型依赖/资源/兼容性/许可）走 `ComfyUiCollapsibleSection`（默认收），
 * 这类信息不必主动展示、按需展开即可；首屏只留"能调试什么、操作什么"。
 *
 * 折叠无障碍由 Radix `Collapsible` 保证（原生 button、aria-expanded/aria-controls、
 * 键盘可切）；手搓一份只会少几项。箭头只是余光信号，开合状态本身由 aria-expanded 表达。
 */

import type { ReactNode } from "react";
import { ChevronRight } from "lucide-react";

import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "../components/ui/collapsible";

export function ComfyUiSection({
  title,
  testId,
  children,
}: {
  readonly title: string;
  readonly testId: string;
  readonly children: ReactNode;
}) {
  return (
    <section className="flex flex-col gap-1.5" data-testid={testId}>
      {/* 小标题：11px 半粗 + 一条 hairline——分区靠线，不靠色块（本仓无卡片阴影）。 */}
      <h3 className="m-0 text-[11px] font-medium tracking-[0.01em] text-muted-foreground">
        {title}
      </h3>
      <div className="flex flex-col gap-1.5 border-t border-border pt-2">{children}</div>
    </section>
  );
}

export function ComfyUiCollapsibleSection({
  title,
  contentTestId,
  toggleTestId,
  children,
}: {
  readonly title: string;
  /** 内容区 testid（收起时不挂载 ⇒ 查询不到）。 */
  readonly contentTestId: string;
  /** 开合按钮 testid（测试用它查 aria-expanded 并点开）。 */
  readonly toggleTestId: string;
  readonly children: ReactNode;
}) {
  return (
    <Collapsible className="flex flex-col gap-1.5">
      <CollapsibleTrigger
        type="button"
        data-testid={toggleTestId}
        className="group flex w-full cursor-pointer items-center justify-between gap-2 border-0 bg-transparent p-0 text-left text-[11px] font-medium tracking-[0.01em] text-muted-foreground hover:text-foreground"
      >
        <span>{title}</span>
        <ChevronRight
          aria-hidden="true"
          className="size-3.5 shrink-0 transition-transform group-data-[state=open]:rotate-90 motion-reduce:transition-none"
        />
      </CollapsibleTrigger>
      <CollapsibleContent
        data-testid={contentTestId}
        className="flex flex-col gap-1.5 border-t border-border pt-2"
      >
        {children}
      </CollapsibleContent>
    </Collapsible>
  );
}
