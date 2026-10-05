export interface FileTableData {
  id: string;
  fileName: string;
  fileType: string;
  lastModified: number;
  source: string;
  size: number;
  rawFile: File;
}
