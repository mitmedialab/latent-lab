import React from 'react';

interface SwitchProps extends React.InputHTMLAttributes<HTMLInputElement> {
  id: string;
}

export function Switch({ id, ...props }: SwitchProps) {
  return (
    <div className="relative inline-block w-10 h-5 flex-shrink-0">
      <input
        type="checkbox"
        id={id}
        className="peer opacity-0 w-0 h-0 absolute"
        {...props}
      />
      <label
        htmlFor={id}
        className="block w-10 h-5 bg-custom-gray-200 rounded-full cursor-pointer transition-colors peer-checked:bg-custom-blue-400 after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:h-4 after:w-4 after:transition-transform peer-checked:after:translate-x-5"
      />
    </div>
  );
}
