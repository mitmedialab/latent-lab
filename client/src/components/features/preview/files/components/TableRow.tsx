import { flexRender, Row } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo } from 'react';

import { useFilesSelectionStore } from '@/stores/useFilesSelectionStore';
import { FileTableData } from '@/types/files';

interface TableRowProps {
  row: Row<FileTableData>;
}

export const TableRow = memo(({ row }: TableRowProps) => {
  const { selectedRows } = useFilesSelectionStore();

  const isRowPendingRemoval = selectedRows.has(row.original.id);

  const visibleCells = row.getVisibleCells();

  return (
    <div
      className={classNames('grid h-[48px] w-full', {
        'bg-custom-red-100': isRowPendingRemoval,
      })}
      style={{
        gridTemplateColumns: `28px 480px 85px 180px 180px`,
      }}
    >
      {visibleCells.map((cell) => {
        const isDeleteColumn = cell.column.id === 'delete';

        return (
          <div
            key={cell.id}
            className={classNames(
              'text-sm text-custom-gray-900 flex bg-white',
              {
                'sticky left-0 z-40': isDeleteColumn,
                truncate: !isDeleteColumn,
                '!bg-custom-red-100': isRowPendingRemoval,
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

TableRow.displayName = 'TableRow';
