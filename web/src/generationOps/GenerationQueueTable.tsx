/** 生成队列表 —— 六列真表格（成片台改版计划第 5.2 节）。
 *
 * 为什么用表不用列表：这一页要**横向比**四列数字（模型/类型/来源 + 三个计数），
 * 列表读不出对齐（计划第 4.1 节的「List/simple 查过但没选」）。
 *
 * 横向滚动只发生在 `Table` 自带的 `table-container`，页面本身不横滚（第 5.3 节）。
 */

import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";
import {
  GENERATION_OPS_TABLE_HEADERS,
  type GenerationQueueItem,
} from "./generationOpsConstants";
import {
  generationQueueMediaTypeLabel,
  generationQueueSourceLabel,
} from "./generationOpsView";

export interface GenerationQueueTableProps {
  readonly items: readonly GenerationQueueItem[];
}

const COUNT_CELL_CLASS = "text-right tabular-nums";

export function GenerationQueueTable({ items }: GenerationQueueTableProps) {
  return (
    <Table>
      <TableCaption className="sr-only">生成队列</TableCaption>
      <TableHeader>
        <TableRow>
          <TableHead scope="col">{GENERATION_OPS_TABLE_HEADERS.model}</TableHead>
          <TableHead scope="col">{GENERATION_OPS_TABLE_HEADERS.mediaType}</TableHead>
          <TableHead scope="col">{GENERATION_OPS_TABLE_HEADERS.source}</TableHead>
          <TableHead scope="col" className="text-right">
            {GENERATION_OPS_TABLE_HEADERS.queued}
          </TableHead>
          <TableHead scope="col" className="text-right">
            {GENERATION_OPS_TABLE_HEADERS.running}
          </TableHead>
          <TableHead scope="col" className="text-right">
            {GENERATION_OPS_TABLE_HEADERS.total}
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow
            key={`${item.model}\u0000${item.mediaType}\u0000${item.source}`}
            data-testid="generation-ops-queue-item"
          >
            <TableCell className="max-w-[260px] truncate" title={item.model}>
              {item.model}
            </TableCell>
            <TableCell>{generationQueueMediaTypeLabel(item.mediaType)}</TableCell>
            <TableCell>{generationQueueSourceLabel(item.source)}</TableCell>
            <TableCell className={COUNT_CELL_CLASS}>{item.queued}</TableCell>
            <TableCell className={COUNT_CELL_CLASS}>{item.running}</TableCell>
            <TableCell className={COUNT_CELL_CLASS}>{item.total}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
