/** 工作台 —— 画布本体（方案第 4 节 组一「干活」）。
 *
 * 默认落地页。第 5 节定：**本页页头最薄**（只放页面名、不带工具条）——
 * 因为画布自己就是全部内容，页头再厚就是抢地方。
 */

import type { ReactNode } from "react";

import { ShellPageFrame } from "./ShellPageFrame";

export function WorkspacePage({
  workspace,
}: {
  readonly workspace: ReactNode;
}) {
  return (
    <ShellPageFrame pageId="workspace" title="工作台">
      {workspace}
    </ShellPageFrame>
  );
}
