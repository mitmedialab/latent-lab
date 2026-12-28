import { ACTIVE_SURFACE, type SurfaceName } from '@/lib/brand/registry';

/**
 * Links that come out of a dataset (`Object.link`, a citation's `link`, a
 * search source's `link`) are data a user uploaded, a live source produced
 * or a model wrote. Rendered unchecked as `href` or handed to
 * `window.open`, a `javascript:` or `data:` URL in that column runs in the
 * viewer's session (stored XSS) — so every such sink goes through here.
 *
 * Only `http:` and `https:` are ever links. `file:` is allowed ONLY on the
 * desktop surface (the DMG), where the folder and Mail landscapes link
 * items to files on the user's own Mac and the launcher's IPC validates
 * the path before anything opens. Anything else — `javascript:`, `data:`,
 * `blob:`, `vbscript:`, a relative path, an unparseable string — is null,
 * and the caller renders plain text instead of a link.
 */
export function safeHref(url: unknown, surface: SurfaceName = ACTIVE_SURFACE): string | null {
    if (typeof url !== 'string') return null;
    const trimmed = url.trim();
    if (!trimmed) return null;
    let parsed: URL;
    try {
        parsed = new URL(trimmed);
    } catch {
        return null;
    }
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return trimmed;
    if (parsed.protocol === 'file:' && surface === 'electron') return trimmed;
    return null;
}

/** Whether `url` is a `file:` URL (case-insensitive scheme), parsed, not pattern-matched. */
export function isFileUrl(url: unknown): url is string {
    if (typeof url !== 'string') return false;
    try {
        return new URL(url.trim()).protocol === 'file:';
    } catch {
        return false;
    }
}

/**
 * A link to a file on this machine — a `file:` URL or an absolute POSIX
 * path — which the desktop app opens through its validated IPC, never
 * through `href` or `window.open`.
 */
export function isLocalFileLink(url: unknown): url is string {
    return isFileUrl(url) || (typeof url === 'string' && url.trim().startsWith('/'));
}

/**
 * Open a dataset-supplied link in a new tab (or, in the desktop app, in the
 * system browser through the launcher's window-open handler). Only an
 * `http:`/`https:` link is ever passed to `window.open`; `file:` links go
 * through the desktop IPC, never through here. Returns whether it opened.
 */
export function openExternalLink(url: unknown): boolean {
    const href = safeHref(url, 'web');
    if (!href || typeof window === 'undefined') return false;
    window.open(href, '_blank', 'noopener,noreferrer');
    return true;
}
