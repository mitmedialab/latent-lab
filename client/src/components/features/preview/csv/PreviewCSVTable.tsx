import {
  createColumnHelper,
  getCoreRowModel,
  useReactTable,
  getPaginationRowModel,
  PaginationState,
  OnChangeFn,
  getFilteredRowModel,
  ColumnFiltersState,
} from '@tanstack/react-table';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useMemo, useRef, memo, useState, useCallback } from 'react';

import { Button } from '@/components/ui/button';
import { useSkipper } from '@/hooks/useSkipper';
import { DataValue } from '@/types/Dataset';
import { PreviewColumn } from '@/types/table';
import {
  columnIsFilterable,
  incompleteFilter,
  rangeColumnFilter,
} from '@/utils/table';

import { DeleteColCell } from './components/DeleteColCell';
import { FilterColCell } from './components/FilterColCell';
import { RowsMessage } from './components/RowsMessage';
import { TableCell } from './components/TableCell';
import { TableHeaderCell } from './components/TableHeaderCell';
import { TableHeaderRow } from '../common/TableHeaderRow';
import { TableRow } from './components/TableRow';

interface PreviewTableProps {
  data: DataValue[];
  onRenameColumn: (oldName: string, newName: string) => void;
  columns: PreviewColumn[];
  columnFilters: ColumnFiltersState;
  onSetColumnFilters: (filters: ColumnFiltersState) => void;
  removeIncompleteRowsFilter: boolean;
  onSetRemoveIncompleteRowsFilter: (
    removeIncompleteRowsFilter: boolean
  ) => void;
}

const COLUMN_HEIGHT = 30;
const ROWS_PER_PAGE = 100;

export const PreviewCSVTable = memo(
  ({
    data,
    columns,
    onRenameColumn,
    columnFilters,
    onSetColumnFilters,
    removeIncompleteRowsFilter,
    onSetRemoveIncompleteRowsFilter,
  }: PreviewTableProps) => {
    const tableContainerRef = useRef<HTMLDivElement>(null);
    const [autoResetPageIndex, skipAutoResetPageIndex] = useSkipper();

    const [pagination, setPagination] = useState<PaginationState>(() => ({
      pageIndex: 0,
      pageSize: ROWS_PER_PAGE,
    }));

    const handleColumnFilterChange: OnChangeFn<ColumnFiltersState> = (
      updater
    ) => {
      onSetColumnFilters(
        typeof updater === 'function' ? updater(columnFilters) : updater
      );
    };

    const tableColumns = useMemo(() => {
      if (columns.length === 0) return [];

      const columnHelper = createColumnHelper<DataValue>();

      const prefixColumns = [
        columnHelper.display({
          id: 'delete',
          header: FilterColCell,
          cell: DeleteColCell,
        }),
      ];

      const dataColumns = columns.map((column) => {
        // Use a function accessor with an explicit id rather than a string
        // accessorKey: TanStack treats a string key containing "." as a
        // nested path (row["a"]["b"]), so headers with periods — common in
        // survey-question / free-text columns — would resolve to undefined
        // and render blank. A function accessor looks the key up literally.
        return columnHelper.accessor((row) => row[column.name], {
          id: column.name,
          header: TableHeaderCell,
          cell: TableCell,
          meta: {
            columnType: column.type,
            isFilterable: columnIsFilterable(column.type),
          },
          filterFn: rangeColumnFilter,
          minSize: 45,
        });
      });

      return [...prefixColumns, ...dataColumns];
    }, [columns]);

    const table = useReactTable({
      data,
      columns: tableColumns,
      getCoreRowModel: getCoreRowModel(),
      getPaginationRowModel: getPaginationRowModel(),
      getFilteredRowModel: getFilteredRowModel(),
      autoResetPageIndex,
      onPaginationChange: setPagination,
      globalFilterFn: incompleteFilter,
      filterFns: {
        range: rangeColumnFilter,
        incomplete: incompleteFilter,
      },
      state: {
        pagination,
        columnFilters,
        globalFilter: removeIncompleteRowsFilter,
      },
      onColumnFiltersChange: handleColumnFilterChange,
      onGlobalFilterChange: onSetRemoveIncompleteRowsFilter,
      meta: {
        renameColumn: (columnId: string, newName: string) => {
          skipAutoResetPageIndex();
          onRenameColumn(columnId, newName);
        },
      },
    });

    const onShowMore = useCallback(() => {
      setPagination((prev) => ({
        ...prev,
        pageSize: Math.min(
          prev.pageSize + ROWS_PER_PAGE,
          table.getFilteredRowModel().rows.length
        ),
      }));
    }, [table]);

    const { rows } = table.getRowModel();

    const rowVirtualizer = useVirtualizer({
      count: rows.length,
      getScrollElement: () => tableContainerRef.current,
      estimateSize: () => COLUMN_HEIGHT,
    });

    return (
      <div className="col-span-2">
        <div className="min-h-[700px] grid gap-4">
          <div className="grid grid-cols-2 items-center bg-white rounded-lg py-[3px] px-[6px]">
            <h2 className="p-0 m-0 text-xl text-[#0F0F0F] font-semibold">
              Data Preview
            </h2>
            <div className="flex items-center gap-3 justify-self-end">
              <RowsMessage
                pageSize={pagination.pageSize}
                totalRows={table.getFilteredRowModel().rows.length}
              />
              {pagination.pageSize <
                table.getFilteredRowModel().rows.length && (
                <Button onClick={onShowMore} variant="tertiary" size="small">
                  Show More
                </Button>
              )}
            </div>
          </div>
          <div className="bg-white rounded-lg min-h-[700px] max-h-[700px] overflow-auto">
            <div
              ref={tableContainerRef}
              className="w-full h-[700px] overflow-auto grid grid-rows-[auto_1fr] bg-white relative [&_*]:box-border [&_table]:border-collapse [&_td]:border [&_td]:border-solid [&_td]:border-custom-gray-100"
            >
              <div className="sticky top-0 bg-white z-[40]">
                {table.getHeaderGroups().map((headerGroup) => (
                  <TableHeaderRow
                    key={headerGroup.id}
                    headerGroup={headerGroup}
                    gridTemplateColumns={`28px repeat(${headerGroup.headers.length - 1}, minmax(180px, 270px))`}
                  />
                ))}
              </div>
              {rows.length === 0 ? (
                <div className="absolute inset-0 top-[47px] grid place-items-center bg-white">
                  <div className="text-gray-500">No data found</div>
                </div>
              ) : (
                <div
                  className="grid auto-rows-[30px] relative"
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
      </div>
    );
  }
);

PreviewCSVTable.displayName = 'PreviewCSVTable';
