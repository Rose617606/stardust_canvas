/** 二次加工卡的外壳与出料行（成片台改版计划第 4.2 节、第 5.2 节、第 6 节）。
 *
 * 卡壳三段：头（图标 + 动词标题 + 一句“把 X 变成 Y”）／体（素材槽与参数）／
 * 出料行（成功：状态 + 文件名 + 复制；转写：文本预览；失败：原因——已知码翻中文，未知保留原始报错）。
 *
 * 骨架与 MediaEditPanel 的 ASR 卡同形：标题 13px、说明一行、
 * 主按钮在右下。卡形态是第 G 节自定，
 * 槽位/角标/状态词照计划第 2.4 节的零件口径。
 *
 * ★ 卡影一律无（`shadow-none`）；发丝线 + 卡底分层（Pre-Delivery Checklist）。
 */

import { useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { cn } from "../lib/utils";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card } from "../components/ui/card";
import {
  MEDIA_EDIT_COPIED_LABEL,
  MEDIA_EDIT_COPY_FAILED_LABEL,
  MEDIA_EDIT_COPY_LABEL,
  MEDIA_EDIT_COPY_TEXT_LABEL,
  MEDIA_EDIT_OK_LABEL,
} from "../edit/mediaEditOps";
import {
  fileNameFromPath,
  mediaTypeBadge,
  type MediaSlotKind,
} from "../components/media-slot/mediaSlotDisplay";

export interface MediaEditOperationCardProps {
  readonly title: string;
  readonly description: string;
  readonly icon: LucideIcon;
  readonly testId: string;
  readonly className?: string;
  readonly children: ReactNode;
  /** 主按钮行（动词 + 本地拦截/失败的 alert）。 */
  readonly footer: ReactNode;
  /** 出料行；缺省时给一句“提交后在这里看到产物”。 */
  readonly output?: ReactNode;
}

export function MediaEditOperationCard({
  title,
  description,
  icon: Icon,
  testId,
  className,
  children,
  footer,
  output,
}: MediaEditOperationCardProps) {
  return (
    <Card
      className={cn("gap-0 rounded-xl py-0 shadow-none", className)}
      data-testid={testId}
    >
      <div className="flex items-start gap-2 border-b border-border px-3 py-2.5">
        <Icon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <div className="flex min-w-0 flex-col gap-0.5">
          <h3 className="font-sans text-[13px] leading-none font-medium text-foreground">
            {title}
          </h3>
          <p className="text-[11px] leading-relaxed text-muted-foreground">{description}</p>
        </div>
      </div>
      <div className="flex min-w-0 flex-col gap-2 px-3 py-3">{children}</div>
      <div className="flex flex-wrap items-center gap-2 border-t border-border px-3 py-2.5">
        {footer}
      </div>
      <div className="border-t border-border px-3 py-2.5">
        {output ?? (
          <span className="text-[11px] text-muted-foreground">
            出料：提交后在这里看到产物。
          </span>
        )}
      </div>
    </Card>
  );
}

type CopyState = "idle" | "copied" | "failed";

/** 复制钮；读不到剪贴板也不静默（按钮文字直接说“复制失败，请手动选择”）。 */
function CopyButton({
  value,
  ariaLabel,
  idleLabel,
}: {
  value: string;
  ariaLabel: string;
  idleLabel: string;
}) {
  const [state, setState] = useState<CopyState>("idle");

  const handleCopy = async (): Promise<void> => {
    if (typeof navigator === "undefined" || navigator.clipboard === undefined) {
      setState("failed");
      return;
    }
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      setState("failed");
    }
  };

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-label={ariaLabel}
      title={ariaLabel}
      onClick={() => void handleCopy()}
    >
      {state === "copied"
        ? MEDIA_EDIT_COPIED_LABEL
        : state === "failed"
          ? MEDIA_EDIT_COPY_FAILED_LABEL
          : idleLabel}
    </Button>
  );
}

export interface MediaEditOutputRowProps {
  readonly testId: string;
  /** 失败行：已翻译的原因（P-261：已知引擎码/已知原始报错 → 中文；未知保留原始报错）；有它就不出成功行。 */
  readonly error: string | null;
  /** 产物路径（拼接/合音/抽音/对口型）。 */
  readonly path?: string | null;
  /** 转写文本（ASR）。 */
  readonly text?: string | null;
  /** 路径产物的类型（决定角标与复制语义）。 */
  readonly kind?: MediaSlotKind;
}

/** 出料行：失败 `role=alert`；成功 `role=status`；转写把全文放进可滚动文本框。 */
export function MediaEditOutputRow({
  testId,
  error,
  path = null,
  text = null,
  kind = "video",
}: MediaEditOutputRowProps) {
  if (error !== null) {
    return (
      <div
        className="flex items-start gap-1.5 text-destructive"
        data-testid={testId}
        role="alert"
      >
        <AlertTriangle aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
        <span className="min-w-0 text-[11px] leading-[1.5] break-words">{error}</span>
      </div>
    );
  }

  if (text !== null) {
    return (
      <div
        className="flex flex-col gap-1.5"
        data-testid={testId}
        role="status"
      >
        <div className="flex flex-wrap items-center gap-2">
          <CheckCircle2 aria-hidden="true" className="size-3.5 text-success" />
          <span className="text-[11px] font-medium text-foreground">
            {MEDIA_EDIT_OK_LABEL}
          </span>
          <CopyButton
            key={text}
            value={text}
            ariaLabel={MEDIA_EDIT_COPY_TEXT_LABEL}
            idleLabel={MEDIA_EDIT_COPY_TEXT_LABEL}
          />
        </div>
        <pre className="max-h-40 overflow-auto rounded-sm border border-border bg-background px-2 py-1.5 font-sans text-[11px] leading-relaxed whitespace-pre-wrap break-words text-foreground">
          {text}
        </pre>
      </div>
    );
  }

  if (path !== null && path.trim() !== "") {
    const trimmed = path.trim();
    const fileName = fileNameFromPath(trimmed);
    return (
      <div
        className="flex min-w-0 flex-wrap items-center gap-2"
        data-testid={testId}
        role="status"
      >
        <CheckCircle2 aria-hidden="true" className="size-3.5 shrink-0 text-success" />
        <span className="text-[11px] font-medium text-foreground">
          {MEDIA_EDIT_OK_LABEL}
        </span>
        <span
          className="min-w-0 truncate font-mono text-[11px] text-foreground"
          title={trimmed}
        >
          {fileName}
        </span>
        <Badge
          variant="outline"
          className="rounded-sm px-1 py-0.5 font-mono text-[10px] leading-none uppercase text-muted-foreground"
        >
          {mediaTypeBadge(trimmed, kind)}
        </Badge>
        <CopyButton
          key={trimmed}
          value={trimmed}
          ariaLabel={`${MEDIA_EDIT_COPY_LABEL}：${fileName}`}
          idleLabel={MEDIA_EDIT_COPY_LABEL}
        />
      </div>
    );
  }

  return (
    <span className="text-[11px] text-muted-foreground">
      出料：提交后在这里看到产物。
    </span>
  );
}
