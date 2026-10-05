const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
    openFile: (filePath) => ipcRenderer.invoke('open-file', filePath),
    // Reveal a file in Finder (the inspector's "Reveal in Finder", ADR-074).
    revealInFinder: (filePath) => ipcRenderer.invoke('reveal-in-finder', filePath),
    // Native folder picker (NSOpenPanel). Resolves to an absolute path, or
    // null when the user cancels.
    chooseFolder: () => ipcRenderer.invoke('choose-folder'),
    // Absolute path of a File dropped onto the window. Electron ≥ 32 removed
    // File.path; webUtils.getPathForFile is the sanctioned replacement and
    // is only callable from the preload's isolated world.
    pathForFile: (file) => {
        try {
            return webUtils.getPathForFile(file) || null;
        } catch (_) {
            return null;
        }
    },
});
