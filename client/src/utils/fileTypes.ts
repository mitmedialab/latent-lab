/**
 * File type utilities for the Universal File Parser
 */

// File categories
export type FileCategory = 'pdf' | 'txt' | 'code' | 'spreadsheet' | 'image' | 'document' | 'unknown';

// Extension to category mapping
const EXTENSION_CATEGORY_MAP: Record<string, FileCategory> = {
  // PDF
  pdf: 'pdf',
  
  // Text
  txt: 'txt',
  md: 'txt',
  
  // Code files
  py: 'code',
  js: 'code',
  ts: 'code',
  jsx: 'code',
  tsx: 'code',
  json: 'code',
  html: 'code',
  css: 'code',
  scss: 'code',
  yaml: 'code',
  yml: 'code',
  xml: 'code',
  sh: 'code',
  bash: 'code',
  c: 'code',
  cpp: 'code',
  h: 'code',
  hpp: 'code',
  java: 'code',
  go: 'code',
  rs: 'code',
  rb: 'code',
  php: 'code',
  swift: 'code',
  kt: 'code',
  scala: 'code',
  r: 'code',
  sql: 'code',
  lua: 'code',
  pl: 'code',
  
  // Spreadsheets
  csv: 'spreadsheet',
  xlsx: 'spreadsheet',
  xls: 'spreadsheet',
  
  // Documents (non-PDF)
  docx: 'document',
  doc: 'document',
  pptx: 'document',
  ppt: 'document',
  
  // Images
  png: 'image',
  jpg: 'image',
  jpeg: 'image',
  gif: 'image',
  webp: 'image',
  bmp: 'image',
  tiff: 'image',
  tif: 'image',
  heic: 'image',
  heif: 'image',
};

// Category to icon name mapping
const CATEGORY_ICON_MAP: Record<FileCategory, string> = {
  pdf: 'pdf',
  txt: 'txt',
  code: 'code',
  spreadsheet: 'spreadsheet',
  image: 'image',
  document: 'document',
  unknown: 'document',
};

// Category display names
const CATEGORY_DISPLAY_NAMES: Record<FileCategory, string> = {
  pdf: 'PDF',
  txt: 'Text',
  code: 'Code',
  spreadsheet: 'Spreadsheet',
  image: 'Image',
  document: 'Document',
  unknown: 'File',
};

/**
 * Get the file extension from a filename
 */
export function getFileExtension(filename: string): string {
  const parts = filename.split('.');
  if (parts.length > 1) {
    return parts[parts.length - 1].toLowerCase();
  }
  return '';
}

/**
 * Get the file category from a filename or extension
 */
export function getFileCategory(filenameOrExt: string): FileCategory {
  const ext = filenameOrExt.includes('.') 
    ? getFileExtension(filenameOrExt) 
    : filenameOrExt.toLowerCase();
  
  return EXTENSION_CATEGORY_MAP[ext] || 'unknown';
}

/**
 * Get the icon name for a file type/category
 */
export function getFileIcon(filenameOrExt: string): string {
  const category = getFileCategory(filenameOrExt);
  return CATEGORY_ICON_MAP[category];
}

/**
 * Get the display name for a file category
 */
export function getCategoryDisplayName(category: FileCategory): string {
  return CATEGORY_DISPLAY_NAMES[category];
}

/**
 * Check if a file type is supported by the parser
 */
export function isSupported(filenameOrExt: string): boolean {
  return getFileCategory(filenameOrExt) !== 'unknown';
}

/**
 * Get all supported file extensions
 */
export function getSupportedExtensions(): string[] {
  return Object.keys(EXTENSION_CATEGORY_MAP);
}

/**
 * Group files by category
 */
export function groupFilesByCategory<T extends { fileType: string }>(
  files: T[]
): Record<FileCategory, T[]> {
  const groups: Record<FileCategory, T[]> = {
    pdf: [],
    txt: [],
    code: [],
    spreadsheet: [],
    image: [],
    document: [],
    unknown: [],
  };
  
  for (const file of files) {
    const category = getFileCategory(file.fileType);
    groups[category].push(file);
  }
  
  return groups;
}

