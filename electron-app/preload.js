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
    // Apple Mail door (ADR-082): whether macOS lets this app read
    // ~/Library/Mail ({status: granted|denied|missing|unsupported, path}),
    // and a shortcut to the Full Disk Access pane when it does not.
    mailAccess: () => ipcRenderer.invoke('mail-access'),
    openFullDiskAccessSettings: () => ipcRenderer.invoke('open-full-disk-access-settings'),
    // Open a mail item's message in Apple Mail (ADR-082): the .emlx path
    // of an item of an Apple Mail landscape.
    openMailMessage: (filePath) => ipcRenderer.invoke('open-mail-message', filePath),
    pathForFile: (file) => {
        try {
            return webUtils.getPathForFile(file) || null;
        } catch (_) {
            return null;
        }
    },
});
