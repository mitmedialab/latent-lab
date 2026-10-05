import { CellContext } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo } from 'react';

import { Icon } from '@/components/ui/icons';
import { useSelectionStore } from '@/stores/useSelectionStore';
import { DataValue } from '@/types/Dataset';

export const DeleteColCell = memo(
  ({ cell }: CellContext<DataValue, unknown>) => {
    const { selectedRows, toggleRowSelection } = useSelectionStore();

    const isPendingRemoval = selectedRows.has(cell.row.index);

    const handleOnClick = () => {
      toggleRowSelection(cell.row.index);
    };

    return (
      <div className="flex flex-1 items-center justify-center">
        <button
          onClick={handleOnClick}
          className={classNames('inline-flex transition-colors m-0 bg-transparent text-custom-gray-500 shrink-0', {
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
