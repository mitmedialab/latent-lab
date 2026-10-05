const isDev = process.env.NODE_ENV === 'development';

export const BASE_URL = (() => {
    if (isDev) {
        return process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
    }

    // Check if we're running on the client or server side
    const isServer = typeof window === 'undefined';

    if (isServer) {
        // Server-side (Next.js SSR / Server Components): prefer INTERNAL_API_URL
        // so SSR fetches stay inside the Docker network. Without this, a
        // NEXT_PUBLIC_API_URL pointing at the public hostname makes the
        // server hairpin out through the TLS proxy and back in, which
        // truncates large responses (e.g. 30k-row dataset payloads).
        // Falls back to NEXT_PUBLIC_API_URL for native deployments
        // (Electron) where there is no Docker DNS, then to the compose
        // service name as the in-network default.
        return (
            process.env.INTERNAL_API_URL ||
            process.env.NEXT_PUBLIC_API_URL ||
            'http://app-server:8000'
        );
    } else {
        // Client-side: Use runtime env var if provided (local direct access),
        // otherwise default to relative path (behind proxy deployment)
        return process.env.NEXT_PUBLIC_API_URL || '/api';
    }
})();

export const WEBSOCKET_PROCESSING_SERVER_URL = (() => {
    if (isDev) {
        return (
            process.env.NEXT_PUBLIC_WEBSOCKET_URL || 'ws://localhost:8000/ws'
        );
    }

    // This should only run on the client-side
    const isClient = typeof window !== 'undefined';
    if (isClient) {
        // Client-side: Use runtime env var if provided (local direct access),
        // otherwise construct relative path (behind proxy deployment)
        if (process.env.NEXT_PUBLIC_WEBSOCKET_URL) {
            return process.env.NEXT_PUBLIC_WEBSOCKET_URL;
        } else {
            const protocol =
                window.location.protocol === 'https:' ? 'wss' : 'ws';
            const host = window.location.host; // Use the same host the page is served from
            return `${protocol}://${host}/ws`;
        }
    }
    // Should not be reached server-side, but provide a fallback
    return process.env.NEXT_PUBLIC_WEBSOCKET_URL || 'ws://processing-server:8765';
})();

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
