import { DateTime } from 'luxon';
import { memo, useState, useCallback, useEffect } from 'react';

import { Slider } from '@/components/ui/slider';
import { ColumnType } from '@/types/table';

interface RangeSliderProps {
  columnName: string;
  columnType: ColumnType;
  range: {
    min: number;
    max: number;
    current: [number, number];
  };
  onRangeChange: (columnName: string, values: [number, number]) => void;
}

const formatValue = (value: number, type: ColumnType) => {
  if (type === 'date') {
    return DateTime.fromMillis(value).toFormat('M/d/yyyy');
  }
  return value.toString();
};

export const RangeSlider = memo(
  ({ columnName, columnType, range, onRangeChange }: RangeSliderProps) => {
    const [localValue, setLocalValue] = useState<[number, number]>(
      range.current
    );

    const handleValueChange = useCallback((value: number[]) => {
      setLocalValue(value as [number, number]);
    }, []);

    const handleValueCommit = useCallback(
      (value: number[]) => {
        onRangeChange(columnName, value as [number, number]);
      },
      [columnName, onRangeChange]
    );

    useEffect(() => {
      setLocalValue(range.current);
    }, [range.current]);

    return (
      <div className="flex flex-col">
        <label className="text-base text-custom-gray-600 mb-2">
          {columnName}
        </label>
        <div className="flex justify-between text-sm text-black mb-1 font-normal">
          <span>{formatValue(localValue[0], columnType)}</span>
          <span>{formatValue(localValue[1], columnType)}</span>
        </div>
        <Slider
          value={localValue}
          min={range.min}
          max={range.max}
          step={columnType === 'date' ? 86400000 : 1}
          onValueChange={handleValueChange}
          onValueCommit={handleValueCommit}
        />
      </div>
    );
  }
);

RangeSlider.displayName = 'RangeSlider';
