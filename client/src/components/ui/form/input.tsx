import classNames from 'classnames';
import React from 'react';

interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  value?: string;
  onChange?: (e: React.ChangeEvent<HTMLInputElement>) => void;
  placeholder?: string;
  error?: string;
}

export const Input = ({
  value,
  onChange,
  placeholder,
  className,
  error,
  ...props
}: InputProps) => {
  return (
    <div className="flex flex-col gap-1">
      <input
        value={value}
        onChange={onChange}
        placeholder={placeholder}
        className={classNames(
          'box-border border-none text-base placeholder:italic font-normal leading-4 h-10 min-w-[240px] pl-4 pr-3 rounded text-black placeholder:text-custom-gray-200 shadow-[0_0_0_1px_#D9D9D9]',
          {
            'shadow-[0_0_0_1px_rgba(239,68,68,1)]': error,
          },
          className
        )}
        {...props}
      />
      {error && <span className="text-red-500 text-sm">{error}</span>}
    </div>
  );
};
