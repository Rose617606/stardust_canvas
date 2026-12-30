/** 显存不足提示行（P-267）——只在入口**提示**，不禁用。
 *
 * 判据与文案都来自 `vramWarningText`（后端 `vram.ok`／`vram.hint`）；本文件不改写句子。
 */

import type { EnvironmentReport } from "./environmentConstants";
import { VRAM_WARNING_TESTID, vramWarningText } from "./vramWarning";

export interface VramHintProps {
  readonly report: EnvironmentReport | null;
}

export function VramHint({ report }: VramHintProps) {
  const text = vramWarningText(report);
  if (text === null) return null;
  return (
    <p
      data-testid={VRAM_WARNING_TESTID}
      role="status"
      className="box-border w-full rounded-sm border border-warning/30 bg-warning/10 px-2 py-1 text-[11px] leading-[1.5] break-words text-warning"
    >
      {text}
    </p>
  );
}
