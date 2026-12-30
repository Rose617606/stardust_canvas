/** shadcn/ui Skeleton —— 拷贝式手写（new-york-v4 官方源码，两处差别）。
 *
 * 来源：`https://ui.shadcn.com/r/styles/new-york-v4/skeleton.json`
 * （registry 官方源码；官方类名照实为 `animate-pulse rounded-md bg-accent`）。
 *
 * 与官方源码的差别（记录，惯例照 `ui/tooltip.tsx` 头注）：
 * 1. **`bg-accent` → `bg-muted`**：本仓 `--accent` 是 apimart 橙信号灯（#f26a2e，
 *    `theme.css` 的「橙禁大底」一节），拿它当骨架底会闪橙色、且违背「橙只作信号」的
 *    契约；弱底在本仓是 `--muted`（与所有封面槽同色）。依据＝
 *    卡片预览学习笔记（2026-10-23，不入本仓） 第 2.3/6.1 节（“本项目要用自己的 token 覆盖”）。
 * 2. `cn` 走相对路径 `../../lib/utils`（本仓不配 `cn` 别名，同 `ui/button.tsx` 惯例）。
 *
 * 注意：本文件只提供“一块脉冲占位”，不负责比例/尺寸；卡片里请走
 * `components/preview-slot.tsx` 的 `PreviewSkeleton`（它带 `motion-reduce`）。
 */

import type { ComponentProps } from "react";

import { cn } from "../../lib/utils";

function Skeleton({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      className={cn("animate-pulse rounded-md bg-muted", className)}
      {...props}
    />
  );
}

export { Skeleton };
