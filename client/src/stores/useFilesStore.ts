import { DateTime } from 'luxon';
import { create } from 'zustand';

import { PREVIEW_SUPPORTED_FILES_TYPE_MAP } from '@/constants/files';
import { allowedUploadExtensions } from '@/constants';
import { FileTableData } from '@/types/files';
import { stripFileExtension, getSourceFolderFromPath } from '@/utils/files';
import { getFileCategory } from '@/utils/fileTypes';

interface FilesState {
  files: File[];
  excludedFiles: File[];
  tableData: FileTableData[];
  setFiles: (files: File[]) => void;
  reset: () => void;
}

// Get file type from MIME type or extension
const getFileType = (file: File): string | null => {
  // First check MIME type
  if (file.type && PREVIEW_SUPPORTED_FILES_TYPE_MAP[file.type]) {
    return PREVIEW_SUPPORTED_FILES_TYPE_MAP[file.type];
  }
  
  // Fallback to extension check
  const ext = '.' + file.name.split('.').pop()?.toLowerCase();
  if (ext && allowedUploadExtensions.includes(ext)) {
    // Return the extension without the dot as the file type
    return ext.slice(1);
  }
  
  return null;
};

export const useFilesStore = create<FilesState>((set, get) => ({
  files: [],
  excludedFiles: [],

  tableData: [],

  setFiles: (files) => {
    const supportedFiles: File[] = [];
    const excludedFiles: File[] = [];
    const tableData: FileTableData[] = [];

    files.forEach((file) => {
      const filePath = (file as any).path || file.name;
      const fileType = getFileType(file);

      if (fileType) {
        supportedFiles.push(file);
        tableData.push({
          id: filePath,
          fileName: stripFileExtension(file.name),
          fileType: fileType,
          lastModified: DateTime.fromMillis(file.lastModified).toFormat(
            'MMMM d, yyyy'
          ),
          source: getSourceFolderFromPath(filePath),
          size: file.size,
          rawFile: file,
        });
      } else {
        excludedFiles.push(file);
      }
    });

    set({ files: supportedFiles, excludedFiles, tableData });
  },

  reset: () => {
    set({ files: [], excludedFiles: [], tableData: [] });
  },
}));
