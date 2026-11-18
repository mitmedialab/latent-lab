/**
 * Run-time service URLs for the desktop (Electron) surface.
 *
 * `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WEBSOCKET_URL` are inlined by
 * `next build`, in the browser bundle AND in server code, so a DMG always
 * carries the launcher's preferred ports (8000 / 8765). The launcher may
 * start its services elsewhere when those are taken (a second desktop app,
 * a dev stack), and a window that kept the baked URLs would then talk to
 * another program's servers.
 *
 * On the electron surface only, the launcher hands the ports it actually
 * resolved to the Next server as `LATENTLAB_RUNTIME_API_URL` /
 * `LATENTLAB_RUNTIME_WEBSOCKET_URL` (not `NEXT_PUBLIC_`, so they are read
 * when the server runs). The root layout loads `RUNTIME_CONFIG_PATH` as a
 * blocking script, which sets `window.__LATENTLAB_RUNTIME__` before any
 * bundle evaluates, and `constants/index.ts` reads that before the baked
 * value. It is served by the Next server rather than injected by the
 * Electron preload so the page behaves the same when the desktop app is
 * opened in an ordinary browser (the device-code approval page is).
 *
 * Web / Docker builds never render the script, never read the global and
 * the route answers an empty script there: their behaviour is unchanged.
 *
 * Everything here is pure; the callers pass in `process.env` values and
 * `window`, which is what the unit tests exercise.
 */

export const RUNTIME_GLOBAL = '__LATENTLAB_RUNTIME__';
export const RUNTIME_CONFIG_PATH = '/api/runtime-config';

export interface RuntimeConfig {
    apiUrl?: string;
    websocketUrl?: string;
}

type Surface = 'web' | 'electron';

/** `value` as an absolute URL with one of `protocols`, else undefined. */
function cleanUrl(value: unknown, protocols: string[]): string | undefined {
    if (typeof value !== 'string') return undefined;
    const trimmed = value.trim();
    if (!trimmed) return undefined;
    try {
        const parsed = new URL(trimmed);
        if (!protocols.includes(parsed.protocol)) return undefined;
    } catch {
        return undefined;
    }
    return trimmed.replace(/\/+$/, '');
}

function cleanConfig(raw: {
    apiUrl?: unknown;
    websocketUrl?: unknown;
}): RuntimeConfig {
    const config: RuntimeConfig = {};
    const apiUrl = cleanUrl(raw.apiUrl, ['http:', 'https:']);
    const websocketUrl = cleanUrl(raw.websocketUrl, ['ws:', 'wss:']);
    if (apiUrl) config.apiUrl = apiUrl;
    if (websocketUrl) config.websocketUrl = websocketUrl;
    return config;
}

/** What the launcher handed the Next server (server side). */
export function runtimeConfigFromEnv(
    surface: Surface,
    env: Record<string, string | undefined>,
): RuntimeConfig {
    if (surface !== 'electron') return {};
    return cleanConfig({
        apiUrl: env.LATENTLAB_RUNTIME_API_URL,
        websocketUrl: env.LATENTLAB_RUNTIME_WEBSOCKET_URL,
    });
}

/** Body of the script served at `RUNTIME_CONFIG_PATH`. */
export function renderRuntimeConfigScript(
    surface: Surface,
    env: Record<string, string | undefined>,
): string {
    const config = runtimeConfigFromEnv(surface, env);
    if (!config.apiUrl && !config.websocketUrl) {
        return '/* no run-time service URLs on this deployment */\n';
    }
    return `window.${RUNTIME_GLOBAL}=${JSON.stringify(config)};\n`;
}

/** What the page was given (browser side). Empty off the electron surface. */
export function readRuntimeConfig(
    surface: Surface,
    win: unknown,
): RuntimeConfig {
    if (surface !== 'electron' || !win || typeof win !== 'object') return {};
    const raw = (win as Record<string, unknown>)[RUNTIME_GLOBAL];
    if (!raw || typeof raw !== 'object') return {};
    return cleanConfig(raw as Record<string, unknown>);
}

export function resolveApiUrl(input: {
    isDev: boolean;
    isServer: boolean;
    runtime: RuntimeConfig;
    internalApiUrl?: string;
    publicApiUrl?: string;
}): string {
    const { isDev, isServer, runtime, internalApiUrl, publicApiUrl } = input;
    // Desktop app, in the browser: the port the launcher resolved.
    if (!isServer && runtime.apiUrl) return runtime.apiUrl;
    if (isDev) return publicApiUrl || 'http://localhost:8000';
    if (isServer) {
        // Server-side (Next.js SSR / Server Components): prefer INTERNAL_API_URL
        // so SSR fetches stay inside the Docker network. Without this, a
        // NEXT_PUBLIC_API_URL pointing at the public hostname makes the
        // server hairpin out through the TLS proxy and back in, which
        // truncates large responses (e.g. 30k-row dataset payloads).
        // The Electron launcher sets INTERNAL_API_URL to the resolved app
        // server port (NEXT_PUBLIC_API_URL is inlined at build time, here
        // too). Falls back to the baked NEXT_PUBLIC_API_URL, then to the
        // compose service name as the in-network default.
        return internalApiUrl || publicApiUrl || 'http://app-server:8000';
    }
    // Client-side: the baked value if provided (local direct access),
    // otherwise a relative path (behind proxy deployment).
    return publicApiUrl || '/api';
}

export function resolveWebsocketUrl(input: {
    isDev: boolean;
    isServer: boolean;
    runtime: RuntimeConfig;
    publicWebsocketUrl?: string;
    location?: { protocol: string; host: string };
}): string {
    const { isDev, isServer, runtime, publicWebsocketUrl, location } = input;
    if (!isServer && runtime.websocketUrl) return runtime.websocketUrl;
    if (isDev) return publicWebsocketUrl || 'ws://localhost:8000/ws';
    if (!isServer && location) {
        // Client-side: the baked value if provided (local direct access),
        // otherwise the host the page is served from (behind proxy).
        if (publicWebsocketUrl) return publicWebsocketUrl;
        const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
        return `${protocol}://${location.host}/ws`;
    }
    // Should not be reached server-side, but provide a fallback
    return publicWebsocketUrl || 'ws://processing-server:8765';
}
