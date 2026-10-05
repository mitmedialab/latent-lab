import { ColumnFilter, Table } from '@tanstack/react-table';
import { DateTime } from 'luxon';
import { useCallback, useMemo, useState } from 'react';

import { Button } from '@/components/ui/button';
import { Modal } from '@/components/ui/modal';
import { DataValue } from '@/types/Dataset';
import { RangeFilterState } from '@/types/filters';
import { ColumnType } from '@/types/table';
import { arrayExtent } from '@/utils';
import { isFilterActive } from '@/utils/table';

import { RangeSlider } from './RangeSlider';

interface FilterDatasetModalProps {
  onClose: () => void;
  table: Table<DataValue>;
}

interface ColumnRange {
  min: number;
  max: number;
  current: [number, number];
  type: ColumnType;
}

type RangeMap = Record<string, ColumnRange>;

export function FilterDatasetModal({
  onClose,
  table,
}: FilterDatasetModalProps) {
  const filterableColumns = useMemo(() => {
    return table
      .getAllColumns()
      .filter((column) => {
        const columnType = column.columnDef.meta?.columnType;
        return columnType === 'number' || columnType === 'date';
      })
      .map((column) => ({
        name: column.id,
        type: column.columnDef.meta?.columnType || 'unknown',
      }));
  }, [table]);

  const { columnFilters: currentFilters } = table.getState();

  const getInitialRanges = useCallback(
    (filters: ColumnFilter[]) => {
      const initialRanges: RangeMap = {};

      filterableColumns.forEach((column) => {
        const values = table
          .getCoreRowModel()
          .rows.map((row) => {
            const value = row.getValue(column.name);
            if (column.type === 'date') {
              return DateTime.fromISO(String(value)).toMillis();
            }
            return Number(value);
          })
          .filter((val) => !isNaN(val));

        // Single-pass extent — values holds one entry per CSV row, which would
        // overflow Math.min(...values) on a large upload.
        const [min, max] = arrayExtent(values);

        const existingFilter = filters.find((f) => f.id === column.name)
          ?.value as RangeFilterState;

        initialRanges[column.name] = {
          min,
          max,
          current: existingFilter ? existingFilter.current : [min, max],
          type: column.type,
        };
      });

      return initialRanges;
    },
    [table, filterableColumns]
  );

  const [ranges, setRanges] = useState<RangeMap>(() =>
    getInitialRanges(currentFilters)
  );

  const handleResetRanges = useCallback(() => {
    setRanges(getInitialRanges([]));
  }, [getInitialRanges]);

  const handleRangeChange = (columnName: string, values: [number, number]) => {
    setRanges((prev) => ({
      ...prev,
      [columnName]: {
        ...prev[columnName],
        current: values,
      },
    }));
  };

  const handleResetFilters = () => {
    table.resetColumnFilters();
    handleResetRanges();
  };

  const handleApplyFilters = () => {
    const activeFilters = Object.entries(ranges)
      .filter(([_, range]) => isFilterActive(range))
      .map(([columnId, range]) => ({
        id: columnId,
        value: range,
      }));

    table.setColumnFilters(activeFilters);
    onClose();
  };

  return (
    <Modal modalId="filter-dataset" title="Filter Dataset" onClose={onClose}>
      <div className="flex flex-col min-w-[600px] normal-case gap-4">
        <p className="text-custom-gray-600 font-normal p-0 m-0 text-sm">
          Adjust the ranges for number and date fields to customize the data
          points included in your map.
        </p>

        <div className="flex flex-col gap-5">
          {filterableColumns.map((column) => {
            const range = ranges[column.name];
            if (!range) return null;

            return (
              <RangeSlider
                key={column.name}
                columnName={column.name}
                columnType={column.type}
                range={range}
                onRangeChange={handleRangeChange}
              />
            );
          })}

          <div className="flex gap-2 mt-4">
            <Button
              className="w-full"
              onClick={handleResetFilters}
              variant="secondary"
            >
              Reset Filters
            </Button>
            <Button className="w-full" onClick={handleApplyFilters}>
              Apply Filters
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}
