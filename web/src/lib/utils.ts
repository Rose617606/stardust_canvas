import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/**
 * shadcn 标准类名合并器：clsx 处理条件拼接，tailwind-merge 去掉冲突的
 * Tailwind 工具类（后者优先），让调用方可以安全地「默认类 + 覆盖类」叠加。
 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
