import type { ColumnType } from '@/types/table';
import type { DataValue } from '@/types/Dataset';
import type { FilterFn, RowData } from '@tanstack/react-table';

declare module '@tanstack/react-table' {
  interface TableMeta<TData extends RowData> {
    renameColumn: (columnId: string, newName: string) => void;
  }

  interface ColumnMeta<TData extends RowData, TValue> {
    columnType?: ColumnType;
    isFilterable?: boolean;
  }

  interface FilterFns {
    range?: FilterFn<DataValue>;
    incomplete?: FilterFn<DataValue>;
  }

  interface TableOptions<TData extends RowData> {
    filterFns?: Record<string, FilterFn<TData>>;
  }
}

