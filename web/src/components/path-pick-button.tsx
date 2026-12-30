/** P-140 / P-140b：路径输入的「点选」钮 —— 文件框／文件夹框的**统一入口**。
 *
 * Why 抽成一件：P-140 收敛的 **16 处**路径输入（归档面板 3、成片台 6、语音面板 3、
 * 资产中心 2、资产面缺件 1、项目资产 1）要有**同一颗钮、同一句文案、同一条触发
 * 路径**；各写一份隐藏 input 迟早长歪（共性问题）。
 *
 * ## 触发哪一种选择器
 *
 * - **文件档**：隐藏 `<input type="file">`（与 `upload/MediaAssetPicker` 同一条：浏览器
 *   最小面，普通浏览器与 Electron 都能开系统框）。选中后优先把 File 交给桌面桥
 *   `getPathForFile`（`desktop/preload.js` 的 `webUtils.getPathForFile`）换绝对路径；
 *   纯浏览器没有桥时退回旧 `File.path`／空表。
 * - **目录档（Electron）**：走桌面桥 `pickDirectory()` → 主进程
 *   `dialog.showOpenDialog({properties:["openDirectory"]})`。系统对话框直接回目录绝对
 *   路径，**不再**用 `webkitdirectory` 选一堆文件再反推目录根（Electron 32+ 已无
 *   `File.path`，那条路根本推不出来）。
 * - **目录档（纯浏览器回退）**：没有桥时保留原生 `webkitdirectory` input，行为与
 *   P-140 相同；标准 File API 拿不到绝对路径就交空表，**不拿 `file.name` 冒充路径**。
 * - **保存档（P-140b）**：走桌面桥 `pickSaveFile()` → 主进程
 *   `dialog.showSaveDialog({ filters: [zip] })`。**Why 不复用文件档**：文件档是
 *   `<input type="file">` 的"打开"对话框，只能选已有文件；导出落点要的是"保存到哪个
 *   新 .zip"，两者语义不同（0.2.0 真机拿目录选择器去填 zip 路径，后端直接 400）。
 *   纯浏览器没有绝对路径回执，**不伪造路径**，只给可见提示让用户手填（契约 3）。
 *
 * ## 为什么纯浏览器仍然无法回填目录绝对路径
 *
 * 标准 File API 不暴露绝对路径（安全限制）。纯浏览器下"选区后的路径回填"仍不可达，
 * 宿主保留手打入口（P-140 契约 3）；这里的回退只保证按钮**可用、不崩、不伪造**。
 *
 * ## 空回执必须有可见提示（P-140b 测试线追加）
 *
 * 「读不到路径」不能等价于「用户什么也没选」——前者必须让用户看见，否则填不进去还
 * 以为选好了。判据分三档：
 *   - 文件选了但桥与旧 `File.path` 都拿不到 → 钮旁显示「无法读取绝对路径」提示；
 *   - 目录桥抛错／返回空回执 → 同样显示可见提示；
 *   - **用户主动取消 → 不报错**（取消是正常结果，不是失败）。
 * 提示在下次点选时清空；成功后也清空。
 */

import { useCallback, useRef, useState } from "react";

import { Button, type ButtonProps } from "./ui/button";

/** 文件档／目录档／保存档——决定文案与触发路径。 */
export type PathPickKind = "file" | "directory" | "save";

export const PATH_PICK_FILE_LABEL = "选择文件";
export const PATH_PICK_DIRECTORY_LABEL = "选择文件夹";
export const PATH_PICK_SAVE_LABEL = "选择保存位置";

/** 空回执的可见提示——读不到路径时不让用户误以为"选好了"。 */
export const PATH_PICK_FILE_UNREADABLE_HINT = "无法读取绝对路径，请手填";
export const PATH_PICK_PARTIAL_UNREADABLE_HINT = "部分文件读不到路径，请手补";
export const PATH_PICK_DIRECTORY_FAILED_HINT = "无法读取目录路径，请手填";
/** 保存档在纯浏览器里拿不到绝对路径（标准 File API 的安全边界）——明说，不假装成功。 */
export const PATH_PICK_SAVE_UNAVAILABLE_HINT = "无法打开保存对话框，请手填 .zip 路径";
/** 桥接成功但回执不是路径（异常回执）——同样不许静默。 */
export const PATH_PICK_SAVE_FAILED_HINT = "保存对话框未返回路径，请手填 .zip 路径";
/** 上一次选择还没回来时再点：不叠开第二个系统框，但**不能静默**。 */
export const PATH_PICK_PENDING_HINT = "选择器已打开，请先完成上一个选择";

/** 选中回执：`files` 是原生文件表；`paths` 是可读到的绝对路径（读不到就不进表）。 */
export interface PathPickSelection {
  files: readonly File[];
  /** 文件档＝每个能读到绝对路径的文件；目录档＝选中的目录根（0 或 1 条）。 */
  paths: readonly string[];
}

export interface PathPickButtonProps {
  kind: PathPickKind;
  /** 文件档的 `accept` 提示（目录档忽略）。 */
  accept?: string;
  /** 文件档是否多选（目录档天然多文件，恒为 true）。 */
  multiple?: boolean;
  disabled?: boolean;
  /** 覆盖默认按钮文案（覆盖用语的宿主；缺省按 kind 取标准文案）。 */
  label?: string;
  /** 可访问名与可见文案不同时用（例如「更改目录」）；缺省不额外挂 aria-label。 */
  ariaLabel?: string;
  /** 测试锚；隐藏 input 另用 `${testId}-input`。 */
  testId?: string;
  onPicked?: (selection: PathPickSelection) => void;
  variant?: ButtonProps["variant"];
}

/** 较早的 Chromium 把本地绝对路径挂在 File 上；标准类型没有这一格，只读不猜。 */
interface FileWithPath extends File {
  path?: unknown;
}

/**
 * 桌面桥（`desktop/preload.js`）暴露的最小面：纯浏览器里 `window.stardustDesktop`
 * 不存在，两格都为 undefined。只声明本组件用到的方法，不把桥的其他格当成契约。
 */
interface DesktopPathBridge {
  getPathForFile?: (file: File) => unknown;
  pickDirectory?: () => unknown;
  /** 保存档：主进程开 `showSaveDialog`，返回目标绝对路径（取消 → null）。 */
  pickSaveFile?: () => unknown;
}

function desktopPathBridge(): DesktopPathBridge | null {
  const candidate = (window as Window & { stardustDesktop?: unknown }).stardustDesktop;
  if (typeof candidate !== "object" || candidate === null) {
    return null;
  }
  return candidate as DesktopPathBridge;
}

/** 读一个文件的本地绝对路径：桌面桥优先，旧 `File.path` 兜底；都拿不到 → null。 */
export function fileSystemPath(file: File): string | null {
  const getPathForFile = desktopPathBridge()?.getPathForFile;
  if (typeof getPathForFile === "function") {
    try {
      const viaBridge = getPathForFile(file);
      if (typeof viaBridge === "string" && viaBridge.trim() !== "") {
        return viaBridge;
      }
    } catch (error) {
      // Why 回退而不是抛：Electron 升级把桥换形时，页面仍应能用旧 File.path（若有）
      // 或至少不崩；失败必须留痕，不许静默。
      console.warn("[PathPickButton] 桌面桥读取文件路径失败，回退 File.path", error);
    }
  }
  const candidate = (file as FileWithPath).path;
  if (typeof candidate !== "string") return null;
  return candidate.trim() === "" ? null : candidate;
}

/**
 * 纯浏览器目录档的回执：`webkitdirectory` 给的每个 File 都带 `webkitRelativePath`
 * （形如 `所选目录/子目录/文件.ext`）。绝对路径减掉这段相对尾巴的层数，剩下的
 * 就是所选目录根——**只在**运行环境同时给了 `file.path` 时成立。Electron 有桥时
 * 根本不会走到这里（目录按钮直连系统对话框）。
 */
function directoryRootPath(files: readonly File[]): string | null {
  const first = files[0];
  if (first === undefined) return null;
  const absolute = fileSystemPath(first);
  if (absolute === null) return null;
  const relative = first.webkitRelativePath;
  if (relative === "") return null;
  const relativeDepth = relative.split("/").length;
  let root = absolute;
  for (let depth = 1; depth < relativeDepth; depth += 1) {
    const parent = root.replace(/[\\/][^\\/]*$/, "");
    // 剥不动了（盘符根）或尾巴不是相对路径的形状 ⇒ 宁可不回，也不回半个路径。
    if (parent === root || parent === "") return null;
    root = parent;
  }
  return root === absolute ? null : root;
}

function selectionPaths(kind: PathPickKind, files: readonly File[]): readonly string[] {
  if (kind === "directory") {
    const root = directoryRootPath(files);
    return root === null ? [] : [root];
  }
  return files
    .map((file) => fileSystemPath(file))
    .filter((path): path is string => path !== null);
}

export function PathPickButton({
  kind,
  accept,
  multiple = false,
  disabled = false,
  label,
  ariaLabel,
  testId,
  onPicked,
  variant = "secondary",
}: PathPickButtonProps): React.JSX.Element {
  const inputRef = useRef<HTMLInputElement | null>(null);
  /** 目录对话框是异步的；在它回来之前再点一次不许叠开第二个系统框。 */
  const directoryPickPendingRef = useRef(false);
  /** 保存对话框同理（与目录分开计：两种框各自可能有一次未回）。 */
  const savePickPendingRef = useRef(false);
  /** 空回执的可见提示；`null` ＝ 没有提示（取消不报错）。 */
  const [notice, setNotice] = useState<string | null>(null);

  const setInput = useCallback(
    (node: HTMLInputElement | null): void => {
      inputRef.current = node;
      if (node === null || kind !== "directory") return;
      // React 的 InputHTMLAttributes 没有 webkitdirectory：用原生属性挂上。
      // 这是**纯浏览器回退**路径；Electron 有桥时目录按钮走主进程对话框，不点这个 input。
      node.setAttribute("webkitdirectory", "");
      node.setAttribute("directory", "");
    },
    [kind],
  );

  /**
   * 目录档／保存档走桌面桥。返回 true 表示「这次点击已由桥接管」（无论最终是否选中），
   * 调用方不得再点隐藏 input——否则会同时开两个系统框。
   * 浏览器没有桥 → 返回 false：目录档走 `webkitdirectory` 回退；保存档没有可信回退
   * （不能让用户以为选好了却没有绝对路径），由 `handleClick` 给可见提示。
   */
  const pickViaBridge = useCallback(
    (pickKind: "directory" | "save"): boolean => {
      const bridge = desktopPathBridge();
      const pick =
        pickKind === "directory" ? bridge?.pickDirectory : bridge?.pickSaveFile;
      if (typeof pick !== "function") {
        return false;
      }
      const pendingRef =
        pickKind === "directory" ? directoryPickPendingRef : savePickPendingRef;
      if (pendingRef.current) {
        // Why 给提示而不是静默 return：0.2.0 真机把「已有一个选择器未回」误读成
        // 「按钮坏了」——重复点击必须有可见解释。
        setNotice(PATH_PICK_PENDING_HINT);
        return true;
      }
      pendingRef.current = true;
      const failedHint =
        pickKind === "directory"
          ? PATH_PICK_DIRECTORY_FAILED_HINT
          : PATH_PICK_SAVE_FAILED_HINT;
      let pending: unknown;
      try {
        pending = pick();
      } catch (error) {
        pendingRef.current = false;
        console.warn(
          pickKind === "directory"
            ? "[PathPickButton] 桌面桥打开目录选择器失败"
            : "[PathPickButton] 桌面桥打开保存对话框失败",
          error,
        );
        setNotice(failedHint);
        // 目录档还有原生 input 这条回退；保存档没有等价回退（文件 input 只会开
        // "打开"框，语义相反），交用户手填。
        return pickKind !== "directory";
      }
      void Promise.resolve(pending)
        .then((selected) => {
          // Why 先认 null：用户主动取消是**正常结果**，不是失败——清掉提示、保留原值，
          // 不弹任何错误。空串/undefined 才是异常回执，必须让用户看见。
          if (selected === null) {
            setNotice(null);
            return;
          }
          if (typeof selected !== "string" || selected.trim() === "") {
            setNotice(failedHint);
            return;
          }
          setNotice(null);
          onPicked?.({ files: [], paths: [selected] });
        })
        .catch((error: unknown) => {
          console.warn(
            pickKind === "directory"
              ? "[PathPickButton] 目录选择失败"
              : "[PathPickButton] 保存对话框失败",
            error,
          );
          setNotice(failedHint);
        })
        .finally(() => {
          pendingRef.current = false;
        });
      return true;
    },
    [onPicked],
  );

  const handleClick = useCallback((): void => {
    // 新一次点选先清旧提示：成功或取消都以本次结果为准。
    setNotice(null);
    if (kind === "directory" && pickViaBridge("directory")) {
      return;
    }
    if (kind === "save") {
      if (pickViaBridge("save")) return;
      // 纯浏览器没有保存对话框的绝对路径回执（P-140 契约 3 的手填入口仍然在）。
      setNotice(PATH_PICK_SAVE_UNAVAILABLE_HINT);
      return;
    }
    inputRef.current?.click();
  }, [kind, pickViaBridge]);

  const handleChange = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>): void => {
      const files = Array.from(event.target.files ?? []);
      // 清空 value：同一条文件连选两次也要再触发 change（照 MediaAssetPicker 既有做法）。
      event.target.value = "";
      if (files.length === 0 || kind === "save") return;
      const paths = selectionPaths(kind, files);
      if (paths.length === 0) {
        setNotice(
          kind === "file" ? PATH_PICK_FILE_UNREADABLE_HINT : PATH_PICK_DIRECTORY_FAILED_HINT,
        );
      } else if (kind === "file" && paths.length < files.length) {
        setNotice(PATH_PICK_PARTIAL_UNREADABLE_HINT);
      } else {
        setNotice(null);
      }
      // 回执照旧交出去：调用方只在 `paths` 非空时写回输入（P-140 契约），
      // 提示是额外可见反馈，不改变既有回填语义。
      onPicked?.({ files, paths });
    },
    [kind, onPicked],
  );

  return (
    <span className="flex flex-none items-center gap-2">
      <input
        ref={setInput}
        type="file"
        className="hidden"
        data-testid={testId === undefined ? undefined : `${testId}-input`}
        accept={kind === "file" ? accept : undefined}
        multiple={kind === "file" ? multiple : true}
        onChange={handleChange}
      />
      <Button
        type="button"
        variant={variant}
        size="sm"
        aria-label={ariaLabel}
        data-testid={testId}
        disabled={disabled}
        onClick={handleClick}
      >
        {label ??
          (kind === "file"
            ? PATH_PICK_FILE_LABEL
            : kind === "directory"
              ? PATH_PICK_DIRECTORY_LABEL
              : PATH_PICK_SAVE_LABEL)}
      </Button>
      {notice !== null && (
        // Why 固定 96px：提示与输入框同处一行，宽度再大会把输入框挤到不可用
        //（420px 窗口实测：长文案 + max-w-xs 时输入框只剩 8px）。96px 下换行仍可读，
        // 输入框保留约 110px；提示本身不参与交互，读屏靠 role 播报。
        // 错误用 alert（ui-ux 检查单：失败必须被读屏立刻播报）；「选择器已打开」是
        // 正常状态，用 status 礼貌播报，不打断。
        <span
          role={notice === PATH_PICK_PENDING_HINT ? "status" : "alert"}
          data-testid={testId === undefined ? undefined : `${testId}-hint`}
          className="flex-none w-24 text-xs leading-tight text-destructive"
        >
          {notice}
        </span>
      )}
    </span>
  );
}
