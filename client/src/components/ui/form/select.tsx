import classNames from 'classnames';
import React from 'react';

import { Icon } from '../icons';

interface SelectOption {
  label: string;
  value: string;
}

interface SelectProps
  extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, 'children'> {
  options: SelectOption[];
  placeholder?: string;
  showClearButton?: boolean;
}

export function Select({
  options,
  placeholder,
  className,
  defaultValue,
  value,
  onChange,
  showClearButton = false,
  ...props
}: SelectProps) {

  const handleClear = (e: React.MouseEvent) => {
    e.stopPropagation();

    const event = {
      target: {
        value: '',
      },
    } as React.ChangeEvent<HTMLSelectElement>;

    if (onChange) {
      onChange(event);
    }
  };

  return (
    <div className="relative">
      <select
        className={classNames(
          'box-border p-0 m-0',
          'appearance-none text-base font-normal leading-4 h-10 w-full min-w-[240px] py-2 pl-4 pr-10 rounded bg-white border border-custom-gray-100',
          defaultValue === '' ? 'text-custom-gray-200 italic' : 'text-black',
          className
        )}
        value={value}
        onChange={onChange}
        {...props}
      >
        {placeholder && (
          <option value="" disabled selected={defaultValue === ''}>
            {placeholder}
          </option>
        )}
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      <div className="pointer-events-none absolute inset-y-0 right-0 flex items-center px-3 text-black">
        <Icon name="chevronDown" size={17} />
      </div>
      {showClearButton && value && (
        <div className='absolute inset-y-0 right-8 flex items-center'>
          <button
          type="button"
          onClick={handleClear}
          className="m-0 p-0 inline-flex items-center px-1 py-1 hover:text-red-500 bg-transparent text-custom-gray-500 shrink-0"
        >
          <Icon name="remove" size={14} />
        </button>
        </div>
      )}
    </div>
  );
}
