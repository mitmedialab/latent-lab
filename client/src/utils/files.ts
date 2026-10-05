export const getSourceFolderFromPath = (filePath: string): string => {
  const pathParts = filePath.split('/').filter(Boolean);

  if (pathParts.length === 1) {
    return pathParts[0];
  } else if (pathParts.length >= 2) {
    return pathParts[pathParts.length - 2];
  }

  return 'root';
};

export const stripFileExtension = (fileName: string) => {
  return fileName.replace(/\.[^/.]+$/, '');
};

export const getFileExtension = (fileName: string): string => {
  return fileName.split('.').pop()?.toUpperCase() || 'UNKNOWN';
};

export const formatFileSize = (bytes: number): string => {
  const mb = bytes / (1024 * 1024);
  return `${mb.toFixed(2)} MB`;
};
