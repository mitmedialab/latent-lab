import { afterEach, describe, expect, it, vi } from 'vitest';

import {
    RUNTIME_GLOBAL,
    readRuntimeConfig,
    renderRuntimeConfigScript,
    resolveApiUrl,
    resolveWebsocketUrl,
    runtimeConfigFromEnv,
} from '../runtimeConfig';

// What electron-app/scripts/build-client.sh bakes into every DMG.
const BAKED_API = 'http://localhost:8000';
const BAKED_WS = 'ws://localhost:8765';

// What the launcher passes when 8000 / 8765 were taken.
const SHIFTED_ENV = {
    LATENTLAB_RUNTIME_API_URL: 'http://localhost:8001',
    LATENTLAB_RUNTIME_WEBSOCKET_URL: 'ws://localhost:8767',
};

/** Run the served script against a fake window, as the browser would. */
function runScript(script: string): Record<string, unknown> {
    const win: Record<string, unknown> = {};
    new Function('window', script)(win);
    return win;
}

describe('the served script', () => {
    it('carries the launcher URLs on the electron surface', () => {
        const win = runScript(renderRuntimeConfigScript('electron', SHIFTED_ENV));
        expect(win[RUNTIME_GLOBAL]).toEqual({
            apiUrl: 'http://localhost:8001',
            websocketUrl: 'ws://localhost:8767',
        });
    });

    it('sets nothing on a web build, whatever the environment says', () => {
        const win = runScript(renderRuntimeConfigScript('web', SHIFTED_ENV));
        expect(win).toEqual({});
        expect(runtimeConfigFromEnv('web', SHIFTED_ENV)).toEqual({});
    });

    it('sets nothing when the launcher passed no URLs', () => {
        expect(runScript(renderRuntimeConfigScript('electron', {}))).toEqual({});
    });

    it('drops values that are not URLs of the right scheme', () => {
        expect(
            runtimeConfigFromEnv('electron', {
                LATENTLAB_RUNTIME_API_URL: 'javascript:alert(1)',
                LATENTLAB_RUNTIME_WEBSOCKET_URL: 'http://localhost:8767',
            }),
        ).toEqual({});
        expect(
            runtimeConfigFromEnv('electron', {
                LATENTLAB_RUNTIME_API_URL: ' http://localhost:8001/ ',
                LATENTLAB_RUNTIME_WEBSOCKET_URL: 'not a url',
            }),
        ).toEqual({ apiUrl: 'http://localhost:8001' });
    });
});

describe('readRuntimeConfig', () => {
    const win = { [RUNTIME_GLOBAL]: { apiUrl: 'http://localhost:8001', websocketUrl: 'ws://localhost:8767' } };

    it('reads the global on the electron surface', () => {
        expect(readRuntimeConfig('electron', win)).toEqual(win[RUNTIME_GLOBAL]);
    });

    it('ignores the global on a web build', () => {
        expect(readRuntimeConfig('web', win)).toEqual({});
    });

    it('is empty without a window or with a malformed global', () => {
        expect(readRuntimeConfig('electron', undefined)).toEqual({});
        expect(readRuntimeConfig('electron', {})).toEqual({});
        expect(readRuntimeConfig('electron', { [RUNTIME_GLOBAL]: 'x' })).toEqual({});
        expect(readRuntimeConfig('electron', { [RUNTIME_GLOBAL]: { apiUrl: 7 } })).toEqual({});
    });
});

describe('resolveApiUrl', () => {
    const base = { isDev: false, isServer: false, runtime: {} };

    it('prefers the run-time URL over the baked one in the browser', () => {
        expect(
            resolveApiUrl({ ...base, runtime: { apiUrl: 'http://localhost:8001' }, publicApiUrl: BAKED_API }),
        ).toBe('http://localhost:8001');
        expect(
            resolveApiUrl({ ...base, isDev: true, runtime: { apiUrl: 'http://localhost:8001' }, publicApiUrl: BAKED_API }),
        ).toBe('http://localhost:8001');
    });

    it('keeps today’s web behaviour when there is no run-time URL', () => {
        expect(resolveApiUrl({ ...base })).toBe('/api');
        expect(resolveApiUrl({ ...base, publicApiUrl: 'https://x.test/api' })).toBe('https://x.test/api');
        expect(resolveApiUrl({ ...base, isDev: true })).toBe('http://localhost:8000');
        expect(resolveApiUrl({ ...base, isDev: true, publicApiUrl: 'http://localhost:9999' })).toBe('http://localhost:9999');
        expect(resolveApiUrl({ ...base, isServer: true })).toBe('http://app-server:8000');
        expect(resolveApiUrl({ ...base, isServer: true, publicApiUrl: 'https://x.test/api' })).toBe('https://x.test/api');
        expect(
            resolveApiUrl({ ...base, isServer: true, internalApiUrl: 'http://app-server:8000', publicApiUrl: 'https://x.test/api' }),
        ).toBe('http://app-server:8000');
    });

    it('uses INTERNAL_API_URL server-side, which the launcher sets to the resolved port', () => {
        expect(
            resolveApiUrl({ ...base, isServer: true, internalApiUrl: 'http://localhost:8001', publicApiUrl: BAKED_API }),
        ).toBe('http://localhost:8001');
    });
});

describe('resolveWebsocketUrl', () => {
    const base = { isDev: false, isServer: false, runtime: {} };
    const location = { protocol: 'https:', host: 'x.test' };

    it('prefers the run-time URL over the baked one in the browser', () => {
        expect(
            resolveWebsocketUrl({ ...base, runtime: { websocketUrl: 'ws://localhost:8767' }, publicWebsocketUrl: BAKED_WS, location }),
        ).toBe('ws://localhost:8767');
    });

    it('keeps today’s web behaviour when there is no run-time URL', () => {
        expect(resolveWebsocketUrl({ ...base, location })).toBe('wss://x.test/ws');
        expect(resolveWebsocketUrl({ ...base, location: { protocol: 'http:', host: 'localhost:3000' } })).toBe('ws://localhost:3000/ws');
        expect(resolveWebsocketUrl({ ...base, publicWebsocketUrl: 'wss://y.test/ws', location })).toBe('wss://y.test/ws');
        expect(resolveWebsocketUrl({ ...base, isDev: true, location })).toBe('ws://localhost:8000/ws');
        expect(resolveWebsocketUrl({ ...base, isDev: true, publicWebsocketUrl: BAKED_WS, location })).toBe(BAKED_WS);
        expect(resolveWebsocketUrl({ ...base, isServer: true })).toBe('ws://processing-server:8765');
    });
});

// The constants every browser request is built from, end to end: a bundle
// baked with the preferred ports, loaded in a page the launcher's script
// has already run in.
describe('constants on a desktop app with shifted ports', () => {
    afterEach(() => {
        vi.unstubAllEnvs();
        vi.resetModules();
        delete (window as unknown as Record<string, unknown>)[RUNTIME_GLOBAL];
    });

    async function loadConstants(surface: string, withScript: boolean) {
        vi.resetModules();
        vi.stubEnv('NODE_ENV', 'production');
        vi.stubEnv('NEXT_PUBLIC_LATENTLAB_SURFACE', surface);
        vi.stubEnv('NEXT_PUBLIC_API_URL', BAKED_API);
        vi.stubEnv('NEXT_PUBLIC_WEBSOCKET_URL', BAKED_WS);
        if (withScript) {
            new Function('window', renderRuntimeConfigScript('electron', SHIFTED_ENV))(window);
        }
        return import('@/constants');
    }

    it('points the API and the WebSocket at the shifted ports', async () => {
        const c = await loadConstants('electron', true);
        expect(c.BASE_URL).toBe('http://localhost:8001');
        expect(c.WEBSOCKET_PROCESSING_SERVER_URL).toBe('ws://localhost:8767');
    });

    it('falls back to the baked ports when the script did not run', async () => {
        const c = await loadConstants('electron', false);
        expect(c.BASE_URL).toBe(BAKED_API);
        expect(c.WEBSOCKET_PROCESSING_SERVER_URL).toBe(BAKED_WS);
    });

    it('a web build ignores the global entirely', async () => {
        const c = await loadConstants('web', true);
        expect(c.BASE_URL).toBe(BAKED_API);
        expect(c.WEBSOCKET_PROCESSING_SERVER_URL).toBe(BAKED_WS);
    });
});
