/** shadcn/ui Label —— 官方 `registry/new-york-v4/ui/label.tsx` 源码取回。
 *
 * 与官方源码的差别只有一处（记录，惯例照 ui/button.tsx 头注）：
 * `cn` 走本仓相对路径（官方 `cn` 包名）。
 */
import * as React from "react";
import { Label as LabelPrimitive } from "radix-ui";
import { cn } from "../../lib/utils";

function Label({ className, ...props }: React.ComponentProps<typeof LabelPrimitive.Root>) {
  return (
    <LabelPrimitive.Root
      data-slot="label"
      className={cn(
        "flex items-center gap-2 text-sm leading-none font-medium select-none group-data-[disabled=true]:pointer-events-none group-data-[disabled=true]:opacity-50 peer-disabled:cursor-not-allowed peer-disabled:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export { Label };
