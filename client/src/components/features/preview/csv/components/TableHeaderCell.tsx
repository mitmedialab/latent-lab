import { HeaderContext } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo, useState } from 'react';

import { Icon } from '@/components/ui/icons';
import { useDatasetStore } from '@/stores/useDatasetStore';
import { useFilterStore } from '@/stores/useFilterStore';
import { useSelectionStore } from '@/stores/useSelectionStore';
import { DataValue } from '@/types/Dataset';
import { ColumnType } from '@/types/table';

import { EditableHeader } from './EditableHeader';
import { FilterDatasetModal } from './FilterDatasetModal';

const TYPE_TO_ICON_MAP: Record<ColumnType, 'text' | 'number' | 'date'> = {
  string: 'text',
  number: 'number',
  date: 'date',
  unknown: 'text',
};

export const TableHeaderCell = memo(
  ({ column, table }: HeaderContext<DataValue, any>) => {
    const { columnFilters } = useFilterStore();
    const [isFilterModalOpen, setIsFilterModalOpen] = useState(false);
    const { selectedColumns, toggleColumnSelection } = useSelectionStore();
    const { embeddingField } = useDatasetStore();

    const isColumnSelected = selectedColumns.has(column.id);

    const onRename = (oldName: string, newName: string) => {
      table.options.meta.renameColumn(oldName, newName);
    };

    const onRemove = (columnId: string) => {
      toggleColumnSelection(columnId);
    };

    const handleCloseFilterModal = () => {
      setIsFilterModalOpen(false);
    };

    const handleOpenFilterModal = () => {
      setIsFilterModalOpen(true);
    };

    const isColumnFiltered = columnFilters.some(
      (filter) => filter.id === column.id && filter.active
    );

    const columnType = column.columnDef.meta.columnType ?? 'unknown';
    const isEmbeddingField = column.id === embeddingField;
    const isFilterable = column.columnDef.meta.isFilterable ?? false;

    return (
      <>
        <div
          className={classNames('flex flex-col gap-1 px-2 pt-2 pb-1', {
            'bg-custom-red-100': isColumnSelected,
          })}
        >
          <EditableHeader
            initialValue={column.id}
            onSave={(newValue) => onRename(column.id, newValue)}
            disabled={isColumnSelected}
          />
          <div className="flex items-center justify-between h-[15px]">
            <div
              className={classNames('flex items-center gap-[2px]', {
                'text-custom-gray-500': !isEmbeddingField,
                'text-custom-blue-400': isEmbeddingField,
              })}
            >
              {isEmbeddingField && <Icon size={7} name="asterisk" />}
              <Icon size={10} name={TYPE_TO_ICON_MAP[columnType]} />
              <div className="text-[10px] font-semibold uppercase leading-none">
                {columnType}
              </div>
            </div>
            <div className="flex items-center gap-1">
              {isFilterable && (
                <button
                  onClick={handleOpenFilterModal}
                  className={classNames('hover:text-custom-blue-400 m-0 p-0 bg-transparent text-custom-gray-500 flex shrink-0', {
                    'text-custom-blue-400': isColumnFiltered,
                  })}
                >
                  <Icon size={15} name="filter" />
                </button>
              )}
              <button
                onClick={() => onRemove(column.id)}
                className={classNames('hover:text-red-600 m-0 p-[2.5px] bg-transparent text-custom-gray-500 flex shrink-0', {
                  'text-red-500': isColumnSelected,
                })}
              >
                <Icon size={10} name="remove" />
              </button>
            </div>
          </div>
        </div>

        {isFilterModalOpen && (
          <FilterDatasetModal table={table} onClose={handleCloseFilterModal} />
        )}
      </>
    );
  }
);
