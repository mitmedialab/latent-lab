import { CellContext } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo } from 'react';

import { Icon } from '@/components/ui/icons';
import { FileTableData } from '@/types/files';
import { getFileIcon } from '@/utils/fileTypes';

export const TableCell = memo(({ cell }: CellContext<FileTableData, any>) => {
  const tableCellId = cell.column.id as keyof FileTableData;
  const fileType = cell.row.original.fileType;
  const iconName = getFileIcon(fileType);

  return (
    <div
      className={classNames(
        'flex flex-1 px-2 py-[5px] truncate gap-2 items-center',
        {
          uppercase: tableCellId === 'fileType',
          'justify-center': tableCellId === 'fileType',
        }
      )}
    >
      {tableCellId === 'fileName' && (
        <div className="flex items-center justify-center">
          <Icon
            name={iconName as any}
            size={20}
            className="text-custom-gray-900"
          />
        </div>
      )}
      <div className="text-xs font-normal text-custom-gray-900">
        {cell.getValue()}
      </div>
    </div>
  );
});

TableCell.displayName = 'TableCell';
