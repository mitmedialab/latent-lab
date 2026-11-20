interface Window {
    electronAPI?: {
        openFile: (filePath: string) => void;
        /** Reveal a file in Finder (Electron ≥ this build; optional for older DMGs). */
        revealInFinder?: (filePath: string) => Promise<{ success: boolean; error?: string }>;
        /** Native folder picker; resolves to an absolute path or null on cancel. */
        chooseFolder?: () => Promise<string | null>;
        /** Absolute path of a dropped File (webUtils.getPathForFile), or null. */
        pathForFile?: (file: File) => string | null;
        /** Whether macOS lets the app read ~/Library/Mail (ADR-082). */
        mailAccess?: () => Promise<{
            status: 'granted' | 'denied' | 'missing' | 'unsupported';
            path: string;
            store?: string;
        }>;
        /** Opens System Settings → Privacy & Security → Full Disk Access. */
        openFullDiskAccessSettings?: () => Promise<{ success: boolean; error?: string }>;
        /** Opens a mail item's message in Apple Mail (ADR-082); the item's `.emlx` link. */
        openMailMessage?: (
            filePath: string
        ) => Promise<{ success: boolean; via?: 'message-id' | 'file'; error?: string }>;
    };
}
