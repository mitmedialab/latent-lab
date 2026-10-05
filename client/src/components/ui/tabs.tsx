import * as RadixTabs from '@radix-ui/react-tabs';
import React from 'react';

import { Icon, IconName } from './icons';

export interface Tab {
  value: string;
  label: string;
  icon: IconName;
  content: React.ReactNode;
}

interface TabsProps {
  defaultValue: string;
  tabs: Tab[];
  onValueChange?: (value: string) => void;
}

const Tabs = ({ defaultValue, tabs, onValueChange }: TabsProps) => {
  return (
    <RadixTabs.Root
      className="flex flex-col"
      defaultValue={defaultValue}
      onValueChange={onValueChange}
    >
      <RadixTabs.List
        className="flex flex-wrap shrink-0 mb-12 rounded-lg gap-2 justify-center bg-custom-gray-600/50 py-2 px-3 max-w-full w-fit self-center"
        aria-label="Tabs"
      >
        {tabs.map((tab) => (
          <RadixTabs.Trigger
            key={tab.value}
            className="rounded-md px-3 py-1.5 bg-custom-gray-600 text-black transition hover:brightness-110 data-[state=active]:bg-white data-[state=active]:text-custom-gray-900"
            value={tab.value}
          >
            <div className="flex flex-row items-center gap-2 text-sm font-medium whitespace-nowrap">
              <Icon name={tab.icon} size={16} />
              {tab.label}
            </div>
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>

      {tabs.map((tab) => (
        <RadixTabs.Content
          key={tab.value}
          className="rounded-3xl bg-[rgba(30,30,30,1)]"
          value={tab.value}
        >
          {tab.content}
        </RadixTabs.Content>
      ))}
    </RadixTabs.Root>
  );
};

export default Tabs;
