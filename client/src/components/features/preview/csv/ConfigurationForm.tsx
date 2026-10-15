import { useRouter } from 'next/navigation';
import React, { useEffect, useMemo, useState, useCallback } from 'react';
import { useIsAdmin } from '@/hooks/useIsAdmin';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Select } from '@/components/ui/form/select';
import { Switch } from '@/components/ui/form/switch';
import { Icon } from '@/components/ui/icons';
import {
  useCSVConfigurationForm,
  ConfigurationFormValues,
} from '@/hooks/useCSVConfigurationForm';
import { useDatasetStore } from '@/stores/useDatasetStore';
import { useFilterStore } from '@/stores/useFilterStore';
import { useSelectionStore } from '@/stores/useSelectionStore';
import { useColumnMappingStore } from '@/stores/useColumnMappingStore';
import { DataValue } from '@/types/Dataset';
import { AdvancedSettings, PreviewColumn } from '@/types/table';
import { countIncompleteEntries } from '@/utils/table';

import { AdvancedSettingsModal } from './components/AdvancedSettingsModal';

interface ConfigurationFormProps {
  data: DataValue[];
  columns: PreviewColumn[];
  onSubmit: (values: ConfigurationFormValues & AdvancedSettings) => void;
}

export function ConfigurationForm({
  columns,
  onSubmit,
  data,
}: ConfigurationFormProps) {
  const isAdmin = useIsAdmin();
  const [removeDuplicates, setRemoveDuplicates] = useState(false);
  const [isAdvancedSettingsOpen, setIsAdvancedSettingsOpen] = useState(false);
  const [advancedSettings, setAdvancedSettings] = useState<AdvancedSettings>({
    imageUrl: '',
    linkUrl: '',
    title: '',
    date: '',
    group: '',
    topics: '',
  });
  const { selectDuplicateRows, clearDuplicateSelections } = useSelectionStore();
  const { removeIncompleteRowsFilter, setRemoveIncompleteRowsFilter } =
    useFilterStore();
  const { name, embeddingField, setEmbeddingField, originalData } =
    useDatasetStore();
  const { columnMappings } = useColumnMappingStore();

  const {
    values,
    errors,
    handleInputChange,
    handleSelectChange,
    handleSwitchChange,
    handleSubmit,
    isValid,
    _setFieldValue,
  } = useCSVConfigurationForm({
    onSubmit: (values) => {
      onSubmit({
        ...values,
        ...advancedSettings,
      });
    },
    initialEmbeddingField: embeddingField,
  });

  const router = useRouter();

  const handleChangeFile = () => {
    router.push('/upload?tab=sheet');
  };

  const handleSelectEmbeddingField = (value: string) => {
    setEmbeddingField(value);
  };

  const handleRemoveIncomplete = (e: React.ChangeEvent<HTMLInputElement>) => {
    setRemoveIncompleteRowsFilter(e.target.checked);
  };

  const handleRemoveDuplicates = (e: React.ChangeEvent<HTMLInputElement>) => {
    setRemoveDuplicates(e.target.checked);

    if (e.target.checked) {
      selectDuplicateRows(data);
    } else {
      clearDuplicateSelections(data);
    }
  };

  const onOpenAdvancedSettings = () => {
    setIsAdvancedSettingsOpen(true);
  };

  const onCloseAdvancedSettings = () => {
    setIsAdvancedSettingsOpen(false);
  };

  const handleAdvancedSettingsChange = (
    key: keyof AdvancedSettings,
    value: string | null
  ) => {
    setAdvancedSettings((prev) => ({ ...prev, [key]: value }));
  };

  useEffect(() => {
    if (embeddingField !== values.embeddingField) {
      _setFieldValue('embeddingField', embeddingField);
    }
  }, [embeddingField, values.embeddingField, _setFieldValue]);

  useEffect(() => {
    if (columns.length > 0) {
      setAdvancedSettings((prev) => ({
        ...prev,
        title: columnMappings?.title || columns[0]?.name || '',
        group: columnMappings?.color_assignment || columns[1]?.name || '',
        imageUrl: columnMappings?.image_url || '',
        linkUrl: columnMappings?.link_url || '',
        date: columnMappings?.date || '',
      }));
    }
  }, [columns, columnMappings]);

  const removedEntriesCount = useMemo(() => {
    return removeIncompleteRowsFilter
      ? countIncompleteEntries(originalData)
      : 0;
  }, [removeIncompleteRowsFilter, originalData]);

  return (
    <div className="py-4 px-[14px] flex flex-col flex-1">
      <h2 className="p-0 m-0 text-xl text-custom-gray-900 font-semibold mb-2">
        Configure Map Data
      </h2>

      <div className="text-custom-gray-900 gap-1 flex flex-col">
        <div className="flex items-center justify-between">
          <h3 className="p-0 m-0 text-base font-normal">Uploaded File</h3>
          <Button variant="tertiary" size="small" onClick={handleChangeFile}>
            Change file
          </Button>
        </div>

        <div className="max-w-[300px]">
          <p className="p-0 m-0 text-custom-gray-900 font-semibold truncate">
            {name}
          </p>
        </div>
      </div>

      <div className="border-0 border-b border-solid border-custom-gray-100 my-5" style={{ borderBottomWidth: '1.5px' }} />

      <form className="flex flex-col flex-1" onSubmit={handleSubmit}>
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-[2px]">
            <label
              htmlFor="name"
              className="text-custom-gray-900 flex items-center gap-1"
            >
              <Icon
                size={10}
                name="asterisk"
                className="text-custom-blue-500"
              />
              Name
            </label>
            <Input
              id="name"
              placeholder="Enter dataset name"
              value={values.name}
              onChange={handleInputChange('name')}
              error={errors.name}
            />
          </div>

          <div className="flex flex-col gap-[2px]">
            <label
              htmlFor="embedding-field"
              className="text-custom-gray-900 flex items-center gap-1"
            >
              <Icon
                size={10}
                name="asterisk"
                className="text-custom-blue-500"
              />
              Embedding Field
            </label>
            <Select
              id="embedding-field"
              placeholder="Select embedding field"
              value={values.embeddingField}
              defaultValue={values.embeddingField}
              onChange={handleSelectChange(
                'embeddingField',
                handleSelectEmbeddingField
              )}
              options={columns.map((col) => ({
                label: col.name,
                value: col.name,
              }))}
            />
          </div>

          <div className="flex flex-col gap-[2px]">
            <label htmlFor="search-terms" className="text-custom-gray-900 flex items-center gap-1">
            <Icon
                size={10}
                name="asterisk"
                className="text-custom-blue-500"
              />
              Datum Description
            </label>
            <Input
              id="search-terms"
              placeholder="Enter description"
              value={values.description}
              onChange={handleInputChange('description')}
              error={errors.description}
            />
          </div>
        </div>

        <div className="border-0 border-b border-solid border-custom-gray-100 my-5" style={{ borderBottomWidth: '1.5px' }} />

        <div className="flex flex-col gap-3">
          {/* Only admins may publish; everyone else's maps are always private. */}
          {isAdmin && (
          <div className="flex items-center justify-between">
            <Switch
              id="private"
              checked={values.private}
              onChange={handleSwitchChange('private')}
            />
            <label
              htmlFor="private"
              className="text-custom-gray-900 flex-1 ml-3 font-semibold"
            >
              Private map
            </label>
          </div>
          )}

          <div className="flex items-center justify-between">
            <Switch
              id="removeDuplicates"
              checked={removeDuplicates}
              onChange={handleRemoveDuplicates}
            />
            <label
              htmlFor="removeDuplicates"
              className="text-custom-gray-900 flex-1 ml-3 font-semibold"
            >
              Remove duplicated entries
            </label>
          </div>

          <div className="flex items-center justify-between">
            <div className="flex items-center flex-1">
              <Switch
                id="removeIncomplete"
                checked={removeIncompleteRowsFilter}
                onChange={handleRemoveIncomplete}
              />
              <label
                htmlFor="removeIncomplete"
                className="text-custom-gray-900 ml-3 font-semibold"
              >
                Remove incomplete entries
              </label>
            </div>
          </div>
        </div>

        {removeIncompleteRowsFilter && removedEntriesCount > 0 && (
          <div className="flex items-center gap-2 bg-custom-red-100 border border-red-200 rounded-lg p-4 mt-5">
            <Icon
              name="remove"
              size={20}
              className="text-red-500 flex-shrink-0 self-start"
            />
            <p className="text-sm text-custom-gray-900 p-0 m-0">
              {removedEntriesCount} incomplete{' '}
              {removedEntriesCount === 1 ? 'entry' : 'entries'} will be removed
              from your dataset.
            </p>
          </div>
        )}

        <div className="border-b border-[1.5px] border-custom-gray-100 my-5" />

        <div
          className="flex items-center gap-2 text-custom-gray-700 cursor-pointer hover:text-custom-gray-800"
          onClick={onOpenAdvancedSettings}
        >
          <Icon name="cogwheel" size={20} />
          <span className="font-semibold">Advanced Settings</span>
        </div>

        {isAdvancedSettingsOpen && (
          <AdvancedSettingsModal
            onClose={onCloseAdvancedSettings}
            columns={columns}
            advancedSettings={advancedSettings}
            onChange={handleAdvancedSettingsChange}
          />
        )}

        <div className="flex mt-auto">
          <Button
            type="submit"
            className="w-full"
            size="default"
            disabled={!isValid}
          >
            Upload Dataset
          </Button>
        </div>
      </form>
    </div>
  );
}
