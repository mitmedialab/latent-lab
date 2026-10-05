import { ColumnType } from './table';

export interface RangeFilterState {
  min: number;
  max: number;
  current: [number, number];
  type: ColumnType;
}
