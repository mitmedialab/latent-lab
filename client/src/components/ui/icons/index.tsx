import React from 'react';

import { icons } from './library';

interface IconProps {
  name: IconName;
  className?: string;
  size?: number;
}

export type IconName = keyof typeof icons;

export const Icon = ({ name, className, size = 20 }: IconProps) => {
  const icon = icons[name];

  if (!icon) {
    console.warn(`Icon "${name}" not found`);
    return null;
  }

  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox={`0 0 ${icon.viewBox.width} ${icon.viewBox.height}`}
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      {icon.content}
    </svg>
  );
};
