import { CellContext } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo } from 'react';

import { DataValue } from '@/types/Dataset';

export const TableCell = memo(({ cell }: CellContext<DataValue, any>) => {
  return (
    <div
      className={classNames(
        'text-sm text-custom-gray-900 px-2 py-[5px] h-[30px] min-w-[180px] max-w-[270px] truncate'
      )}
    >
      {cell.getValue()}
    </div>
  );
});
