import { HeaderContext } from '@tanstack/react-table';
import { memo } from 'react';

import { FileTableData } from '@/types/files';

const TABLE_HEADER_CELL_NAME_MAP: Record<keyof FileTableData, string> = {
  id: '',
  rawFile: '',
  size: '',
  fileName: 'File',
  fileType: 'Type',
  lastModified: 'Last Modified',
  source: 'Source',
};

export const TableHeaderCell = memo(
  ({ column }: HeaderContext<FileTableData, any>) => {
    return (
      <div className="flex flex-1 gap-1 px-2 py-3 justify-center">
        <div className="text-base font-semibold text-custom-gray-900 normal-case">
          {TABLE_HEADER_CELL_NAME_MAP[column.id] || column.id}
        </div>
      </div>
    );
  }
);
