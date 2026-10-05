import React from 'react';

import { Icon, IconName } from '@/components/ui/icons';

interface UploadHeaderProps {
  icon: IconName;
  title: string;
  subtitle: string;
}

export const UploadHeader = ({ icon, title, subtitle }: UploadHeaderProps) => {
  return (
    <div className="flex pt-8 px-[22px] text-white gap-4">
      <Icon size={44} name={icon} />
      <div className="flex flex-col">
        <p className="p-0 m-0 text-lg font-medium font-inter">{title}</p>
        <p className="p-0 m-0 text-[14px] leading-4 font-medium text-custom-gray-400">
          {subtitle}
        </p>
      </div>
    </div>
  );
};
