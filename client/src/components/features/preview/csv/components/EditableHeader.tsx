import classNames from 'classnames';
import { useState } from 'react';

interface EditableHeaderProps {
  initialValue: string;
  onSave: (value: string) => void;
  disabled?: boolean;
}

export function EditableHeader({
  initialValue,
  onSave,
  disabled,
}: EditableHeaderProps) {
  const [value, setValue] = useState(initialValue);

  const handleBlur = () => {
    if (value !== initialValue) {
      onSave(value);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') {
      handleBlur();
    }

    if (e.key === 'Escape') {
      setValue(initialValue);
    }
  };

  return (
    <input
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onBlur={handleBlur}
      onKeyDown={handleKeyDown}
      disabled={disabled}
      className={classNames(
        'p-0 m-0 shadow-none border-solid box-border',
        'border rounded border-custom-gray-100 h-5 py-[2.5px] px-1 text-sm font-semibold w-full',
        {
          'text-custom-gray-900': !disabled,
          'text-custom-gray-400 bg-custom-gray-50': disabled,
        }
      )}
    />
  );
}
