import { ChangeEvent } from 'react';

import { Select } from '@/components/ui/form/select';
import { Input } from '@/components/ui/form/input';
import { Modal } from '@/components/ui/modal';
import { AdvancedSettings, PreviewColumn } from '@/types/table';

interface AdvancedSettingsModalProps {
  onClose: () => void;
  columns: PreviewColumn[];
  advancedSettings: AdvancedSettings;
  onChange: (key: keyof AdvancedSettings, value: string | null) => void;
}

export function AdvancedSettingsModal({
  onClose,
  columns,
  advancedSettings,
  onChange,
}: AdvancedSettingsModalProps) {
  const options = columns.map((col) => ({
    label: col.name,
    value: col.name,
  }));

  const handleImageUrlChange = (event: ChangeEvent<HTMLSelectElement>) => {
    onChange('imageUrl', event.target.value);
  };

  const handleLinkUrlChange = (event: ChangeEvent<HTMLSelectElement>) => {
    onChange('linkUrl', event.target.value);
  };

  const handleTitleChange = (event: ChangeEvent<HTMLSelectElement>) => {
    onChange('title', event.target.value);
  };

  const handleDateChange = (event: ChangeEvent<HTMLSelectElement>) => {
    onChange('date', event.target.value);
  };

  const handleGroupChange = (event: ChangeEvent<HTMLSelectElement>) => {
    onChange('group', event.target.value);
  };

  const handleTopicsChange = (event: ChangeEvent<HTMLInputElement>) => {
    onChange('topics', event.target.value);
  };

  return (
    <Modal
      modalId="advanced-settings"
      title="Advanced Settings"
      onClose={onClose}
      className="!w-[500px]"
    >
      <div className="flex flex-col gap-4 mt-3">
        <div className="flex flex-col gap-0.5">
          <label htmlFor="title" className="text-custom-gray-900">
            Title Field
          </label>
          <Select
            id="title"
            placeholder="Select title field"
            options={options}
            value={advancedSettings.title}
            defaultValue={advancedSettings.title}
            onChange={handleTitleChange}
          />
        </div>

        <div className="flex flex-col gap-0.5">
          <label htmlFor="group" className="text-custom-gray-900">
            Color assignment
          </label>
          <Select
            id="group"
            placeholder="Select dot color field"
            options={options}
            value={advancedSettings.group}
            defaultValue={advancedSettings.group}
            onChange={handleGroupChange}
          />
        </div>

        <div className="flex flex-col gap-0.5">
          <label htmlFor="image-url" className="text-custom-gray-900">
            Image URL
          </label>
          <Select
            id="image-url"
            placeholder="Select image field"
            options={options}
            value={advancedSettings.imageUrl}
            defaultValue={advancedSettings.imageUrl}
            onChange={handleImageUrlChange}
            showClearButton
          />
        </div>


        <div className="flex flex-col gap-0.5">
          <label htmlFor="link-url" className="text-custom-gray-900">
            Link URL
          </label>
          <Select
            id="link-url"
            placeholder="Select link field"
            options={options}
            value={advancedSettings.linkUrl}
            defaultValue={advancedSettings.linkUrl}
            onChange={handleLinkUrlChange}
            showClearButton
          />
        </div>

        <div className="flex flex-col gap-0.5">
          <label htmlFor="date" className="text-custom-gray-900">
            Date
          </label>
          <Select
            id="date"
            placeholder="Select date field"
            options={options}
            value={advancedSettings.date}
            defaultValue={advancedSettings.date}
            onChange={handleDateChange}
            showClearButton
          />
        </div>

        <div className="flex flex-col gap-0.5">
          <label htmlFor="topics" className="text-custom-gray-900">
            Topics (comma separated)
          </label>
          <Input
            id="topics"
            placeholder="Enter topics (e.g. AI, Technology, Science)"
            value={advancedSettings.topics}
            onChange={handleTopicsChange}
          />
        </div>
      </div>
    </Modal>
  );
}