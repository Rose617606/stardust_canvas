import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * 仓库根按本文件位置反推，不写仓库目录名。
 *
 * `web/e2e/helpers/packageDefaults.ts` 往上三层：helpers → e2e → web → 仓库根。
 * 仓库目录改名、worktree 路径变化都不会影响这个判据。
 */
export const REPO_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../..",
);

/** 产品包内缺省的 ComfyUI 工作流库（`<repo>/comfyui-workflows`）。 */
export const PACKAGE_DEFAULT_WORKFLOW_LIBRARY = path.join(
  REPO_ROOT,
  "comfyui-workflows",
);

/** 拒绝把工作流库指到包内缺省库；相对路径按仓库根解析，不受 cwd 影响。 */
export function assertNotPackageDefault(target: string, label: string): void {
  const absolute = path.resolve(
    path.isAbsolute(target) ? target : path.resolve(REPO_ROOT, target),
  );
  if (absolute === PACKAGE_DEFAULT_WORKFLOW_LIBRARY) {
    throw new Error(`${label} 指向仓库内缺省工作流库：${absolute}`);
  }
}
