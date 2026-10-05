import { Button } from '@/components/ui/button';
import { Icon } from '@/components/ui/icons';
import { Modal } from '@/components/ui/modal';
import { useFilesSelectionStore } from '@/stores/useFilesSelectionStore';
import { FileTableData } from '@/types/files';
import { formatFileSize } from '@/utils/files';
import { getFileCategory, getCategoryDisplayName, getFileIcon } from '@/utils/fileTypes';

import { PDFPreview } from './PDFPreview';
import { TextPreview } from './TextPreview';

interface FileDetailsModalProps {
  file: FileTableData;
  onClose: () => void;
}

function ImagePreview({ rawFile }: { rawFile: File }) {
  const imageUrl = URL.createObjectURL(rawFile);
  return (
    <div className="w-full h-full flex items-center justify-center bg-custom-gray-50 p-4">
      <img 
        src={imageUrl} 
        alt="Preview" 
        className="max-w-full max-h-full object-contain rounded"
        onLoad={() => URL.revokeObjectURL(imageUrl)}
      />
    </div>
  );
}

function NoPreview({ fileType }: { fileType: string }) {
  const iconName = getFileIcon(fileType);
  const categoryName = getCategoryDisplayName(getFileCategory(fileType));
  
  return (
    <div className="w-full h-full flex flex-col items-center justify-center bg-custom-gray-50 text-custom-gray-600">
      <Icon name={iconName as any} size={64} className="mb-4 opacity-50" />
      <p className="text-lg font-medium">{categoryName} File</p>
      <p className="text-sm mt-1">Preview not available</p>
    </div>
  );
}

export function FileDetailsModal({ file, onClose }: FileDetailsModalProps) {
  const { toggleRowSelection } = useFilesSelectionStore();
  const fileCategory = getFileCategory(file.fileType);

  const handleRemove = () => {
    toggleRowSelection(file.id);
    onClose();
  };

  const handleDownload = () => {
    const url = URL.createObjectURL(file.rawFile);
    const a = document.createElement('a');
    a.href = url;
    a.download = file.fileName;
    a.click();
  };

  // Determine which preview to show based on file category
  const renderPreview = () => {
    if (!file.rawFile) {
      return <NoPreview fileType={file.fileType} />;
    }

    switch (fileCategory) {
      case 'pdf':
        return <PDFPreview rawFile={file.rawFile} />;
      case 'txt':
      case 'code':
        return <TextPreview rawFile={file.rawFile} />;
      case 'image':
        return <ImagePreview rawFile={file.rawFile} />;
      default:
        return <NoPreview fileType={file.fileType} />;
    }
  };

  return (
    <Modal modalId="file-details" onClose={onClose}>
      <div className="flex gap-6">
        <div className="w-[515px] h-[750px] rounded-lg shadow overflow-hidden">
          {renderPreview()}
        </div>

        <div className="flex-1 flex flex-col">
          <h1 className="text-[32px] leading-tight font-semibold normal-case text-black h-auto mb-4 p-0">
            {file.fileName}
          </h1>
          <div className="flex flex-col gap-4">
            <div>
              <h3 className="text-custom-gray-900 p-0 m-0 mb-0.5 text-sm">TYPE</h3>
              <div className="flex items-center gap-2">
                <Icon 
                  name={getFileIcon(file.fileType) as any} 
                  size={20} 
                  className="text-custom-gray-600"
                />
                <p className="text-custom-gray-900 font-semibold uppercase leading-tight p-0 m-0">
                  {file.fileType}
                </p>
              </div>
            </div>

            <div>
              <h3 className="text-custom-gray-900 p-0 m-0 mb-0.5 text-sm">CATEGORY</h3>
              <p className="text-custom-gray-900 font-semibold leading-tight p-0 m-0">
                {getCategoryDisplayName(fileCategory)}
              </p>
            </div>

            <div>
              <h3 className="text-custom-gray-900 p-0 m-0 mb-0.5">SOURCE</h3>
              <p className="text-custom-gray-900 font-semibold leading-tight p-0 m-0">
                {file.source}
              </p>
            </div>

            <div>
              <h3 className="text-custom-gray-900 p-0 m-0 mb-0.5 text-sm">SIZE</h3>
              <p className="text-custom-gray-900 font-semibold leading-tight p-0 m-0">
                {formatFileSize(file.size)}
              </p>
            </div>

            <div>
              <h3 className="text-custom-gray-900 p-0 m-0 mb-0.5 text-sm">
                LAST MODIFIED
              </h3>
              <p className="text-custom-gray-900 font-semibold leading-tight p-0 m-0">
                {file.lastModified}
              </p>
            </div>
          </div>

          <div className="flex mt-auto justify-center gap-2">
            <Button
              className="flex items-center gap-2"
              variant="secondary"
              size="medium"
              onClick={handleDownload}
            >
              <Icon name="download" size={18} />
              Download
            </Button>
            <Button
              className="flex items-center gap-2"
              variant="destructive"
              size="medium"
              onClick={handleRemove}
            >
              <Icon className="text-custom-red-500" name="remove" size={16} />
              Remove
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}
