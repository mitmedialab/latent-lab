import { RangeFilterState } from './filters';

export type ColumnType = 'string' | 'number' | 'date' | 'unknown';

export interface PreviewColumn {
    name: string;
    type: ColumnType;
}

export interface ColumnFilter {
    id: string;
    value: RangeFilterState;
    active: boolean;
}

export interface AdvancedSettings {
    imageUrl: string | null;
    linkUrl: string | null;
    topics: string;
    title: string | null;
    date: string | null;
    group: string | null;
}
