interface Window {
    electronAPI?: {
        openFile: (filePath: string) => void;
        /** Reveal a file in Finder (Electron ≥ this build; optional for older DMGs). */
        revealInFinder?: (filePath: string) => Promise<{ success: boolean; error?: string }>;
        /** Native folder picker; resolves to an absolute path or null on cancel. */
        chooseFolder?: () => Promise<string | null>;
        /** Absolute path of a dropped File (webUtils.getPathForFile), or null. */
        pathForFile?: (file: File) => string | null;
    };
}
