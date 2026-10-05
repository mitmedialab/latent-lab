import { CellContext } from '@tanstack/react-table';
import { memo } from 'react';

import { Icon } from '@/components/ui/icons';
import { FileTableData } from '@/types/files';
import { getFileIcon } from '@/utils/fileTypes';

interface FileNameCellProps {
  cell: CellContext<FileTableData, any>;
  onFileClick: (file: FileTableData) => void;
}

export const FileNameCell = memo(({ cell, onFileClick }: FileNameCellProps) => {
  const fileType = cell.row.original.fileType;
  const iconName = getFileIcon(fileType);

  const handleClick = () => {
    onFileClick(cell.row.original);
  };

  return (
    <div
      className="flex flex-1 px-2 py-[5px] truncate gap-2 items-center cursor-pointer"
      onClick={handleClick}
    >
      <div className="flex items-center justify-center">
        <Icon
          name={iconName as any}
          size={20}
          className="text-custom-gray-900"
        />
      </div>
      <div className="text-xs font-normal text-custom-gray-900">
        {cell.getValue()}
      </div>
    </div>
  );
});

FileNameCell.displayName = 'FileNameCell';
