import { CellContext } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo } from 'react';

import { Icon } from '@/components/ui/icons';
import { useFilesSelectionStore } from '@/stores/useFilesSelectionStore';
import { FileTableData } from '@/types/files';

export const DeleteColCell = memo(
  ({ cell }: CellContext<FileTableData, unknown>) => {
    const { selectedRows, toggleRowSelection } = useFilesSelectionStore();

    const isPendingRemoval = selectedRows.has(cell.row.original.id);

    const handleOnClick = () => {
      toggleRowSelection(cell.row.original.id);
    };

    return (
      <div className="flex flex-1 items-center justify-center">
        <button
          onClick={handleOnClick}
          className={classNames('p-1 transition-colors inline-flex m-0 bg-transparent text-custom-gray-500 shrink-0', {
            'text-red-500': isPendingRemoval,
            'hover:text-red-600': !isPendingRemoval,
          })}
        >
          <Icon size={12} name="remove" />
        </button>
      </div>
    );
  }
);

DeleteColCell.displayName = 'DeleteColCell';
