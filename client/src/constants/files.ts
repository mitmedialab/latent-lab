const DEFAULT_MAX_UPLOAD_FILES = 5000;
const DEFAULT_MAX_UPLOAD_ROWS = 5000;
const DEFAULT_MIN_UPLOAD_ROWS = 75;
const DEFAULT_MIN_UPLOAD_FILES = 75;

export const MAX_UPLOAD_FILES = process.env.NEXT_PUBLIC_MAX_UPLOAD_FILES
    ? parseInt(process.env.NEXT_PUBLIC_MAX_UPLOAD_FILES)
    : DEFAULT_MAX_UPLOAD_FILES;

export const MAX_UPLOAD_ROWS = process.env.NEXT_PUBLIC_MAX_UPLOAD_ROWS
    ? parseInt(process.env.NEXT_PUBLIC_MAX_UPLOAD_ROWS)
    : DEFAULT_MAX_UPLOAD_ROWS;

export const MIN_UPLOAD_ROWS = process.env.NEXT_PUBLIC_MIN_UPLOAD_ROWS
    ? parseInt(process.env.NEXT_PUBLIC_MIN_UPLOAD_ROWS)
    : DEFAULT_MIN_UPLOAD_ROWS;

export const MIN_UPLOAD_FILES = process.env.NEXT_PUBLIC_MIN_UPLOAD_FILES
    ? parseInt(process.env.NEXT_PUBLIC_MIN_UPLOAD_FILES)
    : DEFAULT_MIN_UPLOAD_FILES;

import { OCR_PARSING_ENABLED } from './index';

// Basic MIME types (when OCR is disabled)
const basicFileTypeMap: Record<string, string> = {
    'application/pdf': 'pdf',
    'text/plain': 'txt',
};

// All MIME types supported by the Universal File Parser (when OCR is enabled)
const allFileTypeMap: Record<string, string> = {
    // Documents
    'application/pdf': 'pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
    'application/msword': 'doc',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'pptx',
    'application/vnd.ms-powerpoint': 'ppt',
    // Text
    'text/plain': 'txt',
    'text/markdown': 'md',
    // Code
    'text/x-python': 'py',
    'application/x-python-code': 'py',
    'text/javascript': 'js',
    'application/javascript': 'js',
    'text/typescript': 'ts',
    'application/json': 'json',
    'text/html': 'html',
    'text/css': 'css',
    'text/x-yaml': 'yaml',
    'application/x-yaml': 'yaml',
    'text/xml': 'xml',
    'application/xml': 'xml',
    'application/x-sh': 'sh',
    'text/x-c': 'c',
    'text/x-c++': 'cpp',
    'text/x-java': 'java',
    'text/x-go': 'go',
    'text/x-rust': 'rs',
    'text/x-ruby': 'rb',
    'text/x-php': 'php',
    'text/x-sql': 'sql',
    // Spreadsheets
    'text/csv': 'csv',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx',
    'application/vnd.ms-excel': 'xls',
    // Images
    'image/png': 'png',
    'image/jpeg': 'jpg',
    'image/gif': 'gif',
    'image/webp': 'webp',
    'image/bmp': 'bmp',
    'image/tiff': 'tiff',
    'image/heic': 'heic',
    'image/heif': 'heif',
};

// Dynamic MIME type map based on OCR_PARSING setting
export const PREVIEW_SUPPORTED_FILES_TYPE_MAP: Record<string, string> = OCR_PARSING_ENABLED 
    ? allFileTypeMap 
    : basicFileTypeMap;
