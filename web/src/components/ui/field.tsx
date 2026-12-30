/** shadcn/ui Field —— 官方 `field` 注册项（new-york-v4）的**裁剪版**（2026-10-30 取）。
 *
 * 取官方的结构与语义（`fieldset/legend`、`data-slot`、`Field`/`FieldContent`/
 * `FieldLabel`/`FieldDescription`），裁掉本仓用不到的部分（`FieldSeparator` 的组合
 * 变体、`FieldError` 的 errors 数组聚合、cva 的 horizontal/responsive 两档）——
 * 「详细编辑」窗里只用**竖向表单**这一档。`FieldLabel` 走官方同源的 `ui/label`。
 *
 * Why 用官方件而不是手搓分组：用户 2026-10-30 要求「多搜 shadcn，不要自己原创，
 * 把编辑页排版弄弄好」；分组标题/说明/控件的层级与间距按官方的语义落。
 */
import * as React from "react";
import { cn } from "../../lib/utils";
import { Label } from "./label";

function FieldSet({ className, ...props }: React.ComponentProps<"fieldset">) {
  return <fieldset data-slot="field-set" className={cn("flex min-w-0 flex-col gap-3", className)} {...props} />;
}

function FieldLegend({
  className,
  variant = "legend",
  ...props
}: React.ComponentProps<"legend"> & { variant?: "legend" | "label" }) {
  return (
    <legend
      data-slot="field-legend"
      data-variant={variant}
      className={cn(
        "mb-1.5 font-medium",
        variant === "legend" ? "text-[13px]" : "text-[12px]",
        className,
      )}
      {...props}
    />
  );
}

function FieldGroup({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="field-group"
      className={cn("group/field-group flex w-full min-w-0 flex-col gap-3", className)}
      {...props}
    />
  );
}

function Field({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      role="group"
      data-slot="field"
      data-orientation="vertical"
      className={cn("group/field flex w-full min-w-0 flex-col gap-1.5", className)}
      {...props}
    />
  );
}

function FieldContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="field-content"
      className={cn("group/field-content flex flex-1 flex-col gap-1 leading-snug", className)}
      {...props}
    />
  );
}

function FieldLabel({ className, ...props }: React.ComponentProps<typeof Label>) {
  return (
    <Label
      data-slot="field-label"
      className={cn(
        "group/field-label flex w-fit gap-2 text-[11px] leading-snug font-normal text-muted-foreground group-data-[disabled=true]/field:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

function FieldDescription({ className, ...props }: React.ComponentProps<"p">) {
  return (
    <p
      data-slot="field-description"
      className={cn("m-0 text-[11px] leading-[1.4] font-normal text-muted-foreground", className)}
      {...props}
    />
  );
}

export {
  Field,
  FieldContent,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
};
