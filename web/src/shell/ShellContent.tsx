/** 页 id ⇒ 页组件。
 *
 * 为什么用 `Record<ShellPageId, ReactNode>` 而不是 `switch`：**漏一页是编译期错误**。
 * switch 少一个 case 只会走进 fallback，八页少一页看不出来——而这里"少一页"＝白屏。
 *
 * ★ **各页只改自己那一页的文件**，本文件与侧边栏都不必动；
 * 这也是八页各占一个文件（而不是塞在一个大文件里）的理由——**各页文件不相交**。
 */

import type { ReactNode } from "react";

import { AssetsPage } from "./pages/AssetsPage";
import { HomePage } from "./pages/HomePage";
import { ModelsPage } from "./pages/ModelsPage";
import { OutputsPage } from "./pages/OutputsPage";
import { PreferencesPage } from "./pages/PreferencesPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { SkillsPage } from "./pages/SkillsPage";
import { WorkflowsPage } from "./pages/WorkflowsPage";
import { WorkspacePage } from "./pages/WorkspacePage";
import {
  isHiddenShellPageId,
  type ShellPageId,
  type ShellRoutePageId,
} from "./shellConstants";

export function ShellContent({
  pageId,
  workspace,
}: {
  /** 侧栏页 id（导出版无授权隐藏页）。 */
  readonly pageId: ShellRoutePageId;
  readonly workspace: ReactNode;
}) {
  const byPage: Record<ShellPageId, ReactNode> = {
    home: <HomePage />,
    workspace: <WorkspacePage workspace={workspace} />,
    assets: <AssetsPage />,
    outputs: <OutputsPage />,
    workflows: <WorkflowsPage />,
    models: <ModelsPage />,
    skills: <SkillsPage />,
    projects: <ProjectsPage />,
    preferences: <PreferencesPage />,
  };

  // 导出版已移除授权三页；hash 仍可能落到这些 id（路由表未动）——如实返回空。
  if (isHiddenShellPageId(pageId)) return null;
  return <>{byPage[pageId]}</>;
}
