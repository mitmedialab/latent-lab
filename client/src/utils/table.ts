import { FilterFn } from '@tanstack/react-table';
import { DateTime } from 'luxon';

import { DataValue } from '@/types/Dataset';
import { RangeFilterState } from '@/types/filters';
import { ColumnType } from '@/types/table';

import { isValidDateString } from './date';

export function detectColumnTypes(
  data: DataValue[],
  fields: string[]
): Record<string, ColumnType> {
  const types: Record<string, ColumnType> = {};

  const couldBeNumber: Record<string, boolean> = {};
  const couldBeDate: Record<string, boolean> = {};

  for (const field of fields) {
    types[field] = 'string';
    couldBeNumber[field] = true;
    couldBeDate[field] = true;
  }

  for (const row of data) {
    for (const field of fields) {
      if (!couldBeNumber[field] && !couldBeDate[field]) continue;

      const value = row[field];
      if (value === null || value === undefined || value === '') continue;

      const strValue = String(value).trim();

      if (couldBeNumber[field]) {
        const num = Number(strValue);
        if (isNaN(num)) {
          couldBeNumber[field] = false;
        } else {
          // If it's a number, keep the possibility of it being a date open
          couldBeDate[field] = true;
          types[field] = 'number';
        }
      }

      if (couldBeDate[field]) {
        if (!isValidDateString(strValue)) {
          couldBeDate[field] = false;
        } else if (types[field] !== 'number') {
          types[field] = 'date'; // Update type to date only if it wasn't identified as a number
        } else if (couldBeNumber[field] && couldBeDate[field]) {
          // If it was identified as a number but also a valid date, mark as date
          types[field] = 'date';
        }
      }
    }
  }

  return types;
}

export const countIncompleteEntries = (data: DataValue[]): number => {
  return data.filter((item) =>
    Object.values(item).some(
      (value) => value === null || value === undefined || value === ''
    )
  ).length;
};

export const getFirstColumnName = (data: DataValue[]) => {
  if (data.length === 0) return '';
  const firstColumn = data[0];
  return Object.keys(firstColumn)[0];
};

export const isRowComplete = (row: DataValue) =>
  Object.values(row).every(
    (value) => value !== null && value !== undefined && value !== ''
  );

export const rangeColumnFilter: FilterFn<DataValue> = (
  row,
  columnId,
  filterValue: RangeFilterState
) => {
  const value = row.getValue(columnId);

  if (!filterValue) return true;

  if (!value || value === '') return false;

  let numValue: number;

  if (filterValue.type === 'date') {
    numValue = DateTime.fromISO(String(value)).toMillis();
  } else {
    numValue = Number(value);
  }

  if (isNaN(numValue)) return false;

  return (
    numValue >= filterValue.current[0] && numValue <= filterValue.current[1]
  );
};

export const columnIsFilterable = (columnType: ColumnType) => {
  return columnType === 'number' || columnType === 'date';
};

export const isFilterActive = (range: RangeFilterState) => {
  return range.current[0] !== range.min || range.current[1] !== range.max;
};

export const incompleteFilter: FilterFn<DataValue> = (
  row,
  _columnId,
  filterValue: boolean
) => {
  if (!filterValue) return true;
  return isRowComplete(row.original);
};
