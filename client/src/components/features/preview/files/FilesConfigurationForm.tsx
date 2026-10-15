import classNames from 'classnames';
import { useRouter } from 'next/navigation';
import React, { useMemo, useState } from 'react';
import { useIsAdmin } from '@/hooks/useIsAdmin';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Switch } from '@/components/ui/form/switch';
import { Icon } from '@/components/ui/icons';
import {
  FilesConfigurationFormValues,
  useFilesConfigurationForm,
} from '@/hooks/useFilesConfigurationForm';
import { useFilesSelectionStore } from '@/stores/useFilesSelectionStore';
import { FileTableData } from '@/types/files';
import { getFileCategory, getCategoryDisplayName, FileCategory } from '@/utils/fileTypes';

import { FileDetailsModal } from './components/FileDetailsModal';
import { ViewFilesModal } from './components/ViewFilesModal';

interface FilesConfigurationFormProps {
  onSubmit: (values: FilesConfigurationFormValues) => void;
  data: FileTableData[];
  excludedFiles: File[];
}

export function FilesConfigurationForm({
  onSubmit,
  data,
  excludedFiles,
}: FilesConfigurationFormProps) {
  const isAdmin = useIsAdmin();
  const [removeDuplicates, setRemoveDuplicates] = useState(false);

  const [selectedFile, setSelectedFile] = useState<FileTableData | null>(null);
  const [isViewFilesModalOpen, setIsViewFilesModalOpen] = useState(false);
  const { selectedRows, selectDuplicateRows, clearDuplicateSelections } =
    useFilesSelectionStore();

  const router = useRouter();

  // Group files by category and count
  const fileCounts = useMemo(() => {
    const counts: Record<FileCategory, number> = {
      pdf: 0,
      txt: 0,
      code: 0,
      spreadsheet: 0,
      image: 0,
      document: 0,
      unknown: 0,
    };
    
    for (const file of data) {
      const category = getFileCategory(file.fileType);
      counts[category]++;
    }
    
    return counts;
  }, [data]);

  // Get non-zero category counts for display
  const displayCounts = useMemo(() => {
    const categories: FileCategory[] = ['pdf', 'document', 'txt', 'code', 'spreadsheet', 'image'];
    return categories
      .filter(cat => fileCounts[cat] > 0)
      .map(cat => ({
        category: cat,
        label: getCategoryDisplayName(cat),
        count: fileCounts[cat],
      }));
  }, [fileCounts]);

  const {
    values,
    errors,
    handleInputChange,
    handleSwitchChange,
    handleSubmit,
    isValid,
  } = useFilesConfigurationForm({
    onSubmit,
  });

  const handleChangeFiles = () => {
    router.push('/upload?tab=folder');
  };

  const handleRemoveDuplicates = (e: React.ChangeEvent<HTMLInputElement>) => {
    setRemoveDuplicates(e.target.checked);

    if (e.target.checked) {
      // TODO: Implement correct types
      selectDuplicateRows(data as any);
    } else {
      clearDuplicateSelections(data as any);
    }
  };

  const handleOpenViewFilesModal = () => {
    setIsViewFilesModalOpen(true);
  };

  const handleCloseViewFilesModal = () => {
    setIsViewFilesModalOpen(false);
  };

  const handleFileClick = (file: FileTableData) => {
    setSelectedFile(file);
  };

  const handleCloseFileDetails = () => {
    setSelectedFile(null);
  };

  return (
    <div className="py-4 px-[14px] flex flex-col flex-1">
      <h2 className="text-xl text-custom-gray-900 font-semibold m-0 mb-2 p-0">
        Configure Map Data
      </h2>

      <div className="text-custom-gray-900 gap-1 flex flex-col">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-normal m-0 p-0">Uploaded Files</h3>
          <div className="flex gap-2">
            <Button
              variant="outlinePrimary"
              size="small"
              onClick={handleOpenViewFilesModal}
            >
              View Files
            </Button>
            <Button variant="tertiary" size="small" onClick={handleChangeFiles}>
              Change Files
            </Button>
          </div>
        </div>

        {isViewFilesModalOpen && (
          <ViewFilesModal
            onClose={handleCloseViewFilesModal}
            onFileClick={handleFileClick}
          />
        )}

        {selectedFile && (
          <FileDetailsModal
            file={selectedFile}
            onClose={handleCloseFileDetails}
          />
        )}

        <div className="flex flex-col gap-1">
          {displayCounts.map(({ category, label, count }) => (
            <p key={category} className="text-custom-gray-900 leading-tight m-0 p-0 text-sm">
              {label}: <strong>{count}</strong>
            </p>
          ))}
          {excludedFiles.length > 0 && (
            <p className="text-custom-gray-900 m-0 p-0 text-sm">
              Excluded Files:&nbsp;
              <strong className="text-red-500">
                {excludedFiles.length}
              </strong>
            </p>
          )}
          <p className="text-custom-gray-600 m-0 p-0 text-xs mt-1">
            Total: <strong>{data.length}</strong> files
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
              Private Map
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
              Remove Duplicate Files
            </label>
          </div>
        </div>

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
