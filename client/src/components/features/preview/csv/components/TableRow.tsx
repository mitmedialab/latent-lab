import { flexRender, Row } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo } from 'react';

import { useSelectionStore } from '@/stores/useSelectionStore';
import { DataValue } from '@/types/Dataset';

interface TableRowProps {
  row: Row<DataValue>;
}

export const TableRow = memo(({ row }: TableRowProps) => {
  const { selectedColumns, selectedRows } = useSelectionStore();

  const isRowPendingRemoval = selectedRows.has(row.index);

  const visibleCells = row.getVisibleCells();

  return (
    <div
      className={classNames('grid h-[30px] w-full', {
        'bg-custom-red-100': isRowPendingRemoval,
      })}
      style={{
        gridTemplateColumns: `28px repeat(${visibleCells.length - 1}, minmax(180px, 270px))`,
      }}
    >
      {visibleCells.map((cell) => {
        const shouldHighlightCell =
          isRowPendingRemoval ||
          (!isRowPendingRemoval && selectedColumns.has(cell.column.id));

        const isDeleteColumn = cell.column.id === 'delete';

        return (
          <div
            key={cell.id}
            className={classNames(
              'text-sm text-custom-gray-900 flex bg-white border-0',
              {
                'sticky left-0 z-40': isDeleteColumn,
                truncate: !isDeleteColumn,
                '!bg-custom-red-100': shouldHighlightCell,
                '!bg-red-200': cell.getValue() === '',
              }
            )}
            style={{
              borderRight: '1px solid #E5E7EB',
              borderBottom: '1px solid #E5E7EB',
            }}
          >
            {flexRender(cell.column.columnDef.cell, cell.getContext())}
          </div>
        );
      })}
    </div>
  );
});
