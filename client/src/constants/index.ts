import { ACTIVE_SURFACE } from '@/lib/brand/registry';
import {
    readRuntimeConfig,
    resolveApiUrl,
    resolveWebsocketUrl,
} from '@/lib/runtimeConfig';

const isDev = process.env.NODE_ENV === 'development';
const isServer = typeof window === 'undefined';

// Desktop app only: the service URLs the launcher resolved at start-up,
// set on `window` by the /api/runtime-config script the root layout loads
// before any bundle. Always empty on a web build. See lib/runtimeConfig.ts.
const runtime = readRuntimeConfig(
    ACTIVE_SURFACE,
    isServer ? undefined : window,
);

// `process.env.NEXT_PUBLIC_*` must stay a literal member access here: that
// is what `next build` inlines.
export const BASE_URL = resolveApiUrl({
    isDev,
    isServer,
    runtime,
    internalApiUrl: process.env.INTERNAL_API_URL,
    publicApiUrl: process.env.NEXT_PUBLIC_API_URL,
});

export const WEBSOCKET_PROCESSING_SERVER_URL = resolveWebsocketUrl({
    isDev,
    isServer,
    runtime,
    publicWebsocketUrl: process.env.NEXT_PUBLIC_WEBSOCKET_URL,
    location: isServer ? undefined : window.location,
});

export const N = 440;
export const EXTENT: [number, number] = [0.5, 12];
export const MARGIN = { top: 50, right: 150, bottom: 50, left: 150 };

export const LABEL_HEIGHT = 30;
export const LABEL_WIDTH = 140;
export const LABEL_CORNER = 5;

export const COLOR_RANGE_5 = [
    '#ff4040',
    '#3749ff',
    '#db9f05',
    '#53fd2e',
    '#f61b6e',
];
export const COLOR_RANGE_50 = [
    '#ff4040',
    '#fe4e32',
    '#fb5e26',
    '#f66e1b',
    '#ef7e12',
    '#e68e0a',
    '#db9f05',
    '#cfae01',
    '#c2bd00',
    '#b3cb01',
    '#a4d704',
    '#94e208',
    '#84ec0f',
    '#73f418',
    '#63f922',
    '#53fd2e',
    '#45ff3b',
    '#37ff49',
    '#2afc59',
    '#1ef868',
    '#15f179',
    '#0de989',
    '#06df99',
    '#02d3a9',
    '#00c6b8',
    '#00b8c6',
    '#02a9d3',
    '#0699df',
    '#0d89e9',
    '#1579f1',
    '#1e68f8',
    '#2a59fc',
    '#3749ff',
    '#453bff',
    '#532efd',
    '#6322f9',
    '#7318f4',
    '#840fec',
    '#9408e2',
    '#a404d7',
    '#b301cb',
    '#c200bd',
    '#cf01ae',
    '#db059f',
    '#e60a8e',
    '#ef127e',
    '#f61b6e',
    '#fb265e',
    '#fe324e',
    '#ff4040',
];

export const MONTH = [
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
];

export const Z_INDEX = {
  background: 0,
  default: 10,
  overlay: 20,
  modal: 30,
  tooltip: 40,
  cover: 100,
};

// Check if OCR parsing is enabled (enables all file types)
export const OCR_PARSING_ENABLED = process.env.NEXT_PUBLIC_OCR_PARSING === 'true';

// Which branded app this build is (ADR-074): platform | mirror | filescape.
// Baked at build time like the other NEXT_PUBLIC_* values; see lib/brand.
export const LATENTLAB_APP = process.env.NEXT_PUBLIC_LATENTLAB_APP || 'platform';

// Basic file extensions (when OCR is disabled)
const basicUploadExtensions = [".pdf", ".txt"];

// All file extensions accepted when OCR is enabled.
//
// MUST stay in sync with SUPPORTED_EXTENSIONS in
// shared/utils/file_types.py (the canonical server-side allowlist that
// both folder-upload validation and live-URL/gdrive ingest derive from).
// This list can't import the Python module, so it's kept in sync by hand
// — if you add an extension here, add it there too (and vice versa) or
// folder upload and gdrive will accept different sets again.
const allUploadExtensions = [
  // Documents
  ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".rtf",
  // Text
  ".txt", ".md", ".mdx",
  // Code
  ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".jsonl", ".html", ".css", ".scss",
  ".yaml", ".yml", ".xml", ".sh", ".bash", ".c", ".cpp", ".h", ".hpp",
  ".java", ".go", ".rs", ".rb", ".php", ".swift", ".kt", ".scala", ".r",
  ".sql", ".lua", ".pl", ".m", ".mm", ".toml", ".ini", ".cfg", ".conf", ".env",
  // Spreadsheets
  ".csv", ".xlsx", ".xls",
  // Images
  ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif",
];

// Dynamic allowed extensions based on OCR_PARSING setting
export const allowedUploadExtensions = OCR_PARSING_ENABLED 
  ? allUploadExtensions 
  : basicUploadExtensions;
