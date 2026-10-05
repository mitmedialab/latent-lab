import {
  createColumnHelper,
  getCoreRowModel,
  useReactTable,
  getFilteredRowModel,
} from '@tanstack/react-table';
import { useVirtualizer } from '@tanstack/react-virtual';
import { memo, useMemo, useRef, useState } from 'react';

import { FileTableData } from '@/types/files';

import { DeleteColCell } from './components/DeleteColCell';
import { FileDetailsModal } from './components/FileDetailsModal';
import { FileNameCell } from './components/FileNameCell';
import { TableCell } from './components/TableCell';
import { TableHeaderCell } from './components/TableHeaderCell';
import { TableHeaderRow } from '../common/TableHeaderRow';
import { TableRow } from './components/TableRow';

interface PreviewFilesTableProps {
  data: FileTableData[];
}

const COLUMN_HEIGHT = 48;

export const PreviewFilesTable = memo(({ data }: PreviewFilesTableProps) => {
  const tableContainerRef = useRef<HTMLDivElement>(null);
  const [selectedFile, setSelectedFile] = useState<FileTableData | null>(null);

  const handleFileClick = (file: FileTableData) => {
    setSelectedFile(file);
  };

  const handleCloseModal = () => {
    setSelectedFile(null);
  };

  const tableColumns = useMemo(() => {
    if (data.length === 0) return [];

    const columnHelper = createColumnHelper<FileTableData>();

    const prefixColumns = [
      columnHelper.display({
        id: 'delete',
        header: null,
        cell: DeleteColCell,
      }),
    ];

    const columns = [
      columnHelper.accessor('fileName', {
        header: TableHeaderCell,
        cell: (props) => (
          <FileNameCell cell={props} onFileClick={handleFileClick} />
        ),
        size: 480,
      }),
      columnHelper.accessor('fileType', {
        header: TableHeaderCell,
        cell: TableCell,
        size: 80,
      }),
      columnHelper.accessor('lastModified', {
        header: TableHeaderCell,
        cell: TableCell,
        size: 180,
      }),
      columnHelper.accessor('source', {
        header: TableHeaderCell,
        cell: TableCell,
        size: 180,
      }),
    ];

    return [...prefixColumns, ...columns];
  }, [data]);

  const table = useReactTable({
    data,
    columns: tableColumns,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
  });

  const { rows } = table.getRowModel();

  const rowVirtualizer = useVirtualizer({
    count: table.getFilteredRowModel().rows.length,
    getScrollElement: () => tableContainerRef.current,
    estimateSize: () => COLUMN_HEIGHT,
  });

  return (
    <div className="col-span-2">
      <div className="min-h-[700px] grid gap-4">
        <div className="grid grid-cols-2 items-center bg-white rounded-lg py-[3px] px-[6px]">
          <h2 className="text-xl text-[#0F0F0F] font-semibold p-0 m-0">
            Data Preview
          </h2>
          <div className="flex items-center gap-3 justify-self-end">
            <span className="text-sm text-black">{rows.length} Files</span>
          </div>
        </div>
        <div className="bg-white rounded-lg min-h-[700px] max-h-[700px] overflow-auto">
          <div
            ref={tableContainerRef}
            className="w-full h-[700px] overflow-auto grid grid-rows-[auto_1fr] border-l border-t border-custom-gray-100 bg-white relative"
          >
            <div className="sticky top-0 bg-white z-[40]">
              {table.getHeaderGroups().map((headerGroup) => (
                <TableHeaderRow
                  headerGroup={headerGroup}
                  gridTemplateColumns="28px 480px 85px 180px 180px"
                />
              ))}
            </div>
            {rows.length === 0 ? (
              <div className="absolute inset-0 top-[47px] grid place-items-center bg-white">
                <div className="text-gray-500">No data found</div>
              </div>
            ) : (
              <div
                className="grid relative"
                style={{ height: `${rowVirtualizer.getTotalSize()}px` }}
              >
                {rowVirtualizer.getVirtualItems().map((virtualRow) => {
                  const row = rows[virtualRow.index];
                  return (
                    <div
                      className="absolute top-0 w-full"
                      key={row.id}
                      style={{
                        transform: `translateY(${virtualRow.start}px)`,
                      }}
                    >
                      <TableRow row={row} />
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      {selectedFile && (
        <FileDetailsModal file={selectedFile} onClose={handleCloseModal} />
      )}
    </div>
  );
});

PreviewFilesTable.displayName = 'PreviewFilesTable';
