/** 页壳 —— **每页共用的那一层**：页头（标题）＋ 内容区。
 *
 * 为什么单独抽：方案第三节 定的形状是"**每页自带页头**"（顶栏那 19 颗钮将来要撤掉，
 * 页面名与工具条归各页自己）。八页若各写一遍页头，改一次要改八处。
 *
 * ★ 首版只给页头：**内容区先空着**。每页的区块顺序、三态（空/加载/失败）、
 * 批量操作条的位置都是后续逐页补的活（方案第八节）。
 * 所以这里**不放假按钮、不放假空态**——假的比没有更糟。
 *
 * ★ 成片台改版（计划第 5.4/12 节 决策 3）：增**可选** `description`。
 * 不传时类名与 DOM 与今天完全一致（存量 8 页零影响）；传时页头两行
 * （标题 13px medium + 说明 11px muted，`min-h-11`）。为什么放在共用壳而不是页内：
 * 页内说明会随页面滚走，而它是这一页的身份说明，应该钉在页头。
 */

import type { ReactNode } from "react";

import type { ShellRoutePageId } from "../shellConstants";

export function ShellPageFrame({
  pageId,
  title,
  description,
  children,
}: {
  /** 侧栏页或隐藏页（登录／我的账号／订阅）——只落 `data-shell-page`，不查侧栏表。 */
  readonly pageId: ShellRoutePageId;
  readonly title: string;
  /** 可选身份说明；不传时页头保持单行（存量 8 页零影响）。 */
  readonly description?: ReactNode;
  readonly children?: ReactNode;
}) {
  return (
    <section
      data-shell-page={pageId}
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
    >
      <header
        className={
          description === undefined
            ? "flex h-11 shrink-0 items-center border-b border-border px-4"
            : "flex min-h-11 shrink-0 flex-col justify-center gap-0.5 border-b border-border px-4 py-2"
        }
      >
        <h1 className="font-sans text-page-title font-[550] text-foreground">
          {title}
        </h1>
        {description === undefined ? null : (
          <p className="text-caption leading-snug text-muted-foreground">{description}</p>
        )}
      </header>
      {/* ★ 内容槽**必须是 flex 列**（早先那条阻断的修法 A）。
          为什么：搬进来的件里有靠 `flex-1` 吃饭的——最要紧的就是工作台那整块画布
          （`canvas/CanvasView.tsx:548` 根是 `relative min-h-0 flex-1`）。内容槽若是
          `display:block`，`flex-1` 在里面**不生效**、高度落回 auto，而 ReactFlow 的根是
          `height:100%` ⇒ 对 auto 高的父级解析成 auto ⇒ **画布 0 高**（真浏览器静态复现：
          旧链 848px → 断裂后 0px → 加 `flex flex-col` 后 804px）。
          `overflow-auto` 留着：子件带 `min-height:auto` 时撑不下仍能滚（如将来的长列表页）。
          这一条 jsdom 看不见，牙在 `ShellPageFrame.test.tsx`（结构断言）。 */}
      <div className="flex min-h-0 flex-1 flex-col overflow-auto">{children}</div>
    </section>
  );
}
