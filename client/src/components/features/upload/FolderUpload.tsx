import React from 'react';

import { OCR_PARSING_ENABLED } from '@/constants';
import { UploadFolderArea } from './components/UploadFolderArea';
import { UploadHeader } from './components/UploadHeader';

interface FolderUploadProps {
  onUpload: (files: File[]) => void;
}

const FolderUpload = ({ onUpload }: FolderUploadProps) => {
  // Dynamic accept text based on OCR_PARSING setting
  const acceptText = OCR_PARSING_ENABLED
    ? "All supported files (PDF, TXT, Code, Spreadsheets, Images, Documents)"
    : "PDF and TXT files only";

  const subtitle = OCR_PARSING_ENABLED
    ? "Upload PDFs, images, code files, spreadsheets, and documents"
    : "Upload PDF and TXT files from your folder";

  return (
    <div className="flex flex-col">
      <UploadHeader
        icon="sheetInCircle"
        title="Upload a Folder"
        subtitle={subtitle}
      />

      <div className="border-[1.5px] border-custom-gray-300 border-solid my-3" />

      <div className="pt-9 pb-12 px-12">
        <UploadFolderArea
          acceptText={acceptText}
          onDrop={onUpload}
        />
      </div>
    </div>
  );
};

export default FolderUpload;
