/** 媒体挑选那一屏 —— 上传页 ＋ 清单的**最小面**。
 *
 * 对齐的行为面：
 * - 隐藏 `<input type="file">`：`accept` 按支取 `MEDIA_FILE_ACCEPT`、`className="hidden"`、
 *   `onChange` 处理完把 `input.value` 清空；
 * - 「选择文件」按钮点一下 = 触发文件框（`pick()`）；
 * - `accept` 只是提示，选完**再判一次**类型：不在范围内就报
 *   `{{name}} 类型不在允许范围内`；
 * - 上传中禁用按钮、按钮文案换 `上传中…` + 转圈。
 *
 * 两处取舍（都是"本菜单"这个宿主造成的，已记录在案）：
 * 1. 上传成功 = 卡建成 = 菜单关闭（与文本 / 生成任务同一节奏，`AddNodeMenu` 模块头差异 1）——
 *    所以这里没有"已上传"清单；
 * 2. 报错不走 toast（本仓没有 toast 层）：类型拒收那一格就地显示在按钮下面
 *    （上传失败由父级那份 `role="alert"` 收）。
 *
 * ★ P-162：v1 建节点菜单**只留「选择文件」**——早先底部的
 * 「从磁盘路径导入 / 从链接导入」两块入口已撤下。**底层导入链一律保留**（`mediaImport.ts`、
 * 网关导入路由、后端 `files_import.import_urls`、MCP `import-url`），`onImport` 契约也
 * 留在 props 上（改可选，本文件不消费）；后续恢复入口时不必重接。
 *
 * ★ P-359（根 P-271）：补齐**空节点那一路**——`onCreateBlankCard` 给了就
 * 在资产清单上方画「新建空白卡」，点它只回调（宿主建本地空卡），不碰文件框、不碰资产行。
 * 这一条与「选择文件」**并存**（P-271 判据：两条路、三类型一致）；不给这个 prop 的
 * 宿主（其他排版/单测）渲染结果一字不变。
 *
 * ★ P-161：菜单会在系统文件框打开时先卸载（焦点外移）。宿主注入
 * `openFilePicker` 时，「选择文件」走菜单外的稳定输入口，选中的文件不再依赖本文件
 * 的生命周期；没有注入时仍用内建 input（独立宿主/单测的兜底）。
 */

import { useCallback, useRef, useState } from "react";
import { FilePlus2, LoaderCircle, Upload } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { MediaImportMode } from "./mediaImport";
import type { OpenFilePicker } from "./stableFilePicker";
import {
  MEDIA_KIND_ACCEPT,
  MEDIA_KIND_LABELS,
  fileMatchesAccept,
  type MediaAssetOption,
  type MediaKind,
} from "./mediaKinds";
import {
  MEDIA_PICKER_CHOOSE_FILE,
  MEDIA_PICKER_CREATE_BLANK,
  MEDIA_PICKER_CREATE_BLANK_UI_ID,
  MEDIA_PICKER_EMPTY,
  MEDIA_PICKER_TITLE,
  MEDIA_PICKER_TYPE_REJECTED_SUFFIX,
  MEDIA_PICKER_UPLOAD_HINT,
  MEDIA_PICKER_UPLOADING,
} from "./uploadConstants";

export interface MediaAssetPickerProps {
  kind: MediaKind;
  /** 列回来的行；`null` = **还没列过**（与"列回来是空的"必须分得开）。 */
  assets: readonly MediaAssetOption[] | null;
  /** 列 / 建 / 传 任一在进行中 —— 按钮与行都不可点。 */
  busy: boolean;
  /** 挑一行：成功关菜单、失败留菜单（由父级收口）。 */
  onPick: (asset: MediaAssetOption) => void;
  /** 选好文件：交给父级去走"传 → 建卡"那条链（成功即关菜单）。 */
  onUploadFile: (file: File) => void;
  /** 菜单外的稳定文件框（P-161：宿主注入后，选择结果不随菜单卸载丢失）。
   *  缺省＝用本文件内建 input（独立宿主的兜底）。 */
  openFilePicker?: OpenFilePicker;
  /** H2/H3：贴路径 / 贴链接导入（父级负责跑链与收口）。
   *
   * ★ P-162：v1 菜单只留「选择文件」，本文件不再渲染那两块入口，因此不消费本 prop；
   * **改为可选但保留契约**（底层链与测试的接线不动）。 */
  onImport?: (mode: MediaImportMode, text: string) => void;
  /** ★ P-359（根 P-271）：**空节点那一路**——点击直接回调，宿主去建
   *  一张空白媒体卡（不选文件）。缺省＝不画这一条（其他宿主与单测一格不动）。
   *
   *  Why 与「选择文件」并存而不是替换：P-271 / P-359 的判据是「添加入口给出两条路
   *  （空节点／选文件），三类型一致」——用户两种意图都有（先建卡再填 / 直接选素材）。
   *  本按钮放在**资产清单之外**（清单容器 `.add-node-menu-list` 的直接子元素必须
   *  仍然只有资产行——那是 `MediaAssetPicker.test.tsx` 钉住的锚）。 */
  onCreateBlankCard?: () => void;
}

export function MediaAssetPicker({
  kind,
  assets,
  busy,
  onPick,
  onUploadFile,
  openFilePicker,
  onCreateBlankCard,
}: MediaAssetPickerProps): React.JSX.Element {
  const inputRef = useRef<HTMLInputElement | null>(null);
  /** 类型拒收那一格的消息（本仓就地显示，见模块头第 2 条）。 */
  const [rejected, setRejected] = useState<string | null>(null);

  /** 选中的文件（内建 input 与宿主稳定输入口共用这一条）：先判类型，再交父级。 */
  const handleFiles = useCallback(
    (files: readonly File[]): void => {
      if (files.length === 0) return;
      setRejected(null);
      const accept = MEDIA_KIND_ACCEPT[kind];
      const file = files[0];
      if (!fileMatchesAccept(file, accept)) {
        // `accept` 只是选择框的提示（可以选"所有文件"）——这一步再判一次。
        setRejected(`${file.name} ${MEDIA_PICKER_TYPE_REJECTED_SUFFIX}`);
        return;
      }
      onUploadFile(file);
    },
    [kind, onUploadFile],
  );

  const pick = useCallback((): void => {
    if (busy) return;
    if (openFilePicker !== undefined) {
      // P-161：input 挂在菜单外，菜单先卸载也收得到 change。
      openFilePicker({
        accept: MEDIA_KIND_ACCEPT[kind],
        onFile: (file) => {
          handleFiles([file]);
        },
      });
      return;
    }
    inputRef.current?.click();
  }, [busy, handleFiles, kind, openFilePicker]);

  const handleChange = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>): void => {
      const files = Array.from(event.target.files ?? []);
      // 清空 input 的值（`event.target.value = ""`）：同一条文件连选两次也要再触发一次 change。
      event.target.value = "";
      handleFiles(files);
    },
    [handleFiles],
  );

  return (
    <div className="flex flex-col gap-0.5">
      <div className="px-2 pb-1.5 text-[12px] font-semibold text-muted-foreground">
        {MEDIA_PICKER_TITLE}
        <span className="font-normal"> · {MEDIA_KIND_LABELS[kind]}</span>
      </div>
      {/* ★ P-359：空节点那一路（不选文件）。摆在资产清单**之外**——清单容器的
          直接子元素只有资产行（测试锚），这一颗不属于清单。 */}
      {onCreateBlankCard !== undefined && (
        <div className="px-2 pt-1">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              if (busy) return;
              onCreateBlankCard();
            }}
            disabled={busy}
            data-action-ui-id={MEDIA_PICKER_CREATE_BLANK_UI_ID}
            className="w-full justify-start border border-dashed border-border"
          >
            <FilePlus2 aria-hidden="true" />
            {MEDIA_PICKER_CREATE_BLANK}
          </Button>
        </div>
      )}
      {/* ★ `add-node-menu-list` 是测试锚不是样式类（与工作流那一屏同一个锚）：
          直接子元素就是那几行按钮。布局数值与那一屏一致（gap 2px / 上限 240px / 纵向可滚）。 */}
      <div className="add-node-menu-list flex max-h-60 flex-col gap-0.5 overflow-y-auto">
        {assets === null && (
          <div className="px-2 py-2 text-[12px] text-muted-foreground">正在读工作区的资产…</div>
        )}
        {assets !== null && assets.length === 0 && (
          <div className="px-2 py-2 text-[12px] text-muted-foreground">{MEDIA_PICKER_EMPTY}</div>
        )}
        {assets?.map((asset) => (
          <Button
            key={asset.assetId}
            type="button"
            variant="ghost"
            disabled={busy}
            onClick={() => onPick(asset)}
            className="h-auto w-full justify-start gap-2 rounded-sm px-2 py-2 text-left whitespace-normal"
          >
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="text-[14px] leading-tight font-medium">{asset.name}</span>
              {/* assetPath 走 mono：它就是建卡时写进节点的那一格（同工作流 id 的理由，
                  MASTER 第三节"等宽仅三处"）。 */}
              <span className="font-mono text-[11px] leading-tight font-normal text-muted-foreground">
                {asset.path}
              </span>
            </span>
          </Button>
        ))}
      </div>
      <div className="mt-1 flex flex-col items-center gap-1 border-t border-border px-2 pt-2">
        {/* 内建 input：没有宿主注入稳定文件框时走它（独立宿主/单测的兜底）；
            画布宿主注入后，「选择文件」走菜单外的稳定 input（P-161）。 */}
        <input
          ref={inputRef}
          type="file"
          // 单张卡的入口 ⇒ 单选（本菜单不做多选，见模块头第 1 条）。
          multiple={false}
          accept={MEDIA_KIND_ACCEPT[kind]}
          className="hidden"
          onChange={handleChange}
        />
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={pick}
          disabled={busy}
          data-action-ui-id="asset-picker.upload.pick"
          className="border border-border"
        >
          {busy ? (
            <>
              <LoaderCircle aria-hidden="true" className="animate-spin" />
              {MEDIA_PICKER_UPLOADING}
            </>
          ) : (
            <>
              <Upload aria-hidden="true" />
              {MEDIA_PICKER_CHOOSE_FILE}
            </>
          )}
        </Button>
        <p className="text-center text-[11px] text-muted-foreground">{MEDIA_PICKER_UPLOAD_HINT}</p>
        {rejected !== null && (
          <p role="alert" className="text-center text-[11px] break-all text-destructive">
            {rejected}
          </p>
        )}
      </div>
    </div>
  );
}
