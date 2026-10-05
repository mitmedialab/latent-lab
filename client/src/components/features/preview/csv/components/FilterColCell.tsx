import { HeaderContext } from '@tanstack/react-table';
import { memo, useState } from 'react';

import { Icon } from '@/components/ui/icons';
import { DataValue } from '@/types/Dataset';

import { FilterDatasetModal } from './FilterDatasetModal';

export const FilterColCell = memo(
  ({ table }: HeaderContext<DataValue, any>) => {
    const [isFilterModalOpen, setIsFilterModalOpen] = useState(false);

    const handleCloseFilterModal = () => {
      setIsFilterModalOpen(false);
    };

    const handleOpenFilterModal = () => {
      setIsFilterModalOpen(true);
    };

    return (
      <>
        <div className="flex flex-1 items-center justify-center">
          <button
            onClick={handleOpenFilterModal}
            className="rounded bg-custom-blue-400 text-white p-[2px] m-0 inline-flex shrink-0"
          >
            <Icon size={15} name="filter" />
          </button>
        </div>

        {isFilterModalOpen && (
          <FilterDatasetModal table={table} onClose={handleCloseFilterModal} />
        )}
      </>
    );
  }
);
