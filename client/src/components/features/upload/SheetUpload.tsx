import React, { useState } from 'react';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Icon } from '@/components/ui/icons';
import { useSheetUploadForm } from '@/hooks/useSheetUploadForm';

import { UploadCSVArea } from './components/UploadCSVArea';
import { UploadHeader } from './components/UploadHeader';

interface SheetUploadFormValues {
  sheetUrl: string;
  sheetName: string;
}

interface SheetUploadProps {
  isLoading: boolean;
  onSheetUpload: (values: SheetUploadFormValues) => void;
  onCSVUpload: (files: File[]) => void;
}

const SheetUpload = ({ isLoading, onSheetUpload, onCSVUpload }: SheetUploadProps) => {
  const [uploadType, setUploadType] = React.useState<'csv' | 'sheet'>('sheet');

  const { values, errors, handleOnFieldChange, handleSubmit } =
    useSheetUploadForm({
      onSheetUpload,
    });

  const handleUploadTypeChange = (type: 'csv' | 'sheet') => {
    setUploadType(type);
  };

  if (uploadType === 'csv') {
    return (
      <div className="flex flex-col">
        <UploadHeader
          icon="sheetInCircle"
          title="Upload a CSV file"
          subtitle="Select and upload the file of your choice"
        />

        <div className="border-[1.5px] border-solid border-custom-gray-300 my-3" />

        <div className="pt-9 pb-12 px-12">
          <UploadCSVArea
            acceptText="CSV"
            accept={{
              'text/csv': ['.csv']
            }}
            onDrop={onCSVUpload}
            isLoading={isLoading}
          />

          <div className="mt-6 flex justify-center">
            <Button
              variant="secondary"
              onClick={() => handleUploadTypeChange('sheet')}
            >
              Google Sheets Upload
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col">
      <UploadHeader
        icon="google"
        title="Upload Google Sheet File"
        subtitle="Enter the information for you file"
      />

      <div className="border-[1.5px] border-custom-gray-300 my-3 border-solid" />

      <div className="pt-9 pb-12">
        <form
          className="flex flex-col max-w-xl mx-auto gap-6"
          onSubmit={handleSubmit}
        >
          <div className="flex flex-col gap-[2px]">
            <label className="text-white flex items-center gap-1">
              <Icon
                size={10}
                name="asterisk"
                className="text-custom-blue-500"
              />
              Google Sheet URL
            </label>
            <Input
              type="text"
              placeholder="https://docs.google.com/spreadsheets/..."
              value={values.sheetUrl}
              onChange={handleOnFieldChange('sheetUrl')}
              error={errors.sheetUrl}
            />
          </div>

          <div className="flex flex-col">
            <label className="text-white flex items-center gap-1">
              <Icon
                size={10}
                name="asterisk"
                className="text-custom-blue-500"
              />
              Sheet Name (i.e. Sheet1)
            </label>
            <Input
              type="text"
              placeholder="Spreadsheet Name"
              value={values.sheetName}
              onChange={handleOnFieldChange('sheetName')}
              error={errors.sheetName}
            />
          </div>

          <p className="p-0 m-0 font-sans text-white text-base italic font-normal text-center">
            Please ensure your Google Sheet is publicly visible
          </p>

          <div className="flex mx-auto gap-6">
            <Button
              type="button"
              variant="secondary"
              onClick={() => handleUploadTypeChange('csv')}
            >
              CSV Upload
            </Button>
            <Button type="submit">Proceed</Button>
          </div>
        </form>
      </div>
    </div>
  );
};

export default SheetUpload;
