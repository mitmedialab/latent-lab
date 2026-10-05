import { DataTransformation } from '@/types/Dataset';
import { ColumnFilter } from '@/types/table';

import { isRowComplete , rangeColumnFilter } from './table';

export const createRenameColumnTransformation = (
  oldName: string,
  newName: string
): DataTransformation => ({
  id: `rename-column-${oldName}-${newName}`,
  name: `Rename Column ${oldName} to ${newName}`,
  isReversible: true,
  apply: (data) => {
    return data.map((row) => {
      const keys = Object.keys(row);
      const newRow: Record<string, any> = {};

      keys.forEach((key) => {
        if (key === oldName) {
          newRow[newName] = row[key];
        } else {
          newRow[key] = row[key];
        }
      });

      return newRow;
    });
  },
});

export const createSelectionTransformation = (
  selectedRows: Set<number>,
  selectedColumns: Set<string>
): DataTransformation => ({
  id: 'remove-selections',
  name: 'Remove Selected Items',
  isReversible: true,
  apply: (data) => {
    return data
      .filter((_, index) => !selectedRows.has(index))
      .map((row) => {
        const newRow = { ...row };
        selectedColumns.forEach((col) => delete newRow[col]);
        return newRow;
      });
  },
});

export const createFilterTransformation = (
  columnFilters: ColumnFilter[]
): DataTransformation => {
  return {
    id: 'filter-dataset',
    name: 'Filter Dataset',
    isReversible: true,
    apply: (data) => {
      return data.filter((row) => {
        return columnFilters.every((filter) => {
          const tableInterface = {
            getValue: (columnId: string) => row[columnId],
          };

          return rangeColumnFilter(
            tableInterface as any,
            filter.id,
            filter.value,
            undefined
          );
        });
      });
    },
  };
};

export const createRemoveIncompleteTransformation = (): DataTransformation => ({
  id: 'remove-incomplete',
  name: 'Remove Incomplete Entries',
  isReversible: true,
  apply: (data) => {
    return data.filter(isRowComplete);
  },
});
