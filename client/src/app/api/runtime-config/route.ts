import { ACTIVE_SURFACE } from '@/lib/brand/registry';
import { renderRuntimeConfigScript } from '@/lib/runtimeConfig';

// Read the launcher's environment on every request, never at build time.
export const dynamic = 'force-dynamic';

/**
 * The desktop app's resolved service URLs, as a script the root layout
 * loads before any bundle (lib/runtimeConfig.ts). An empty script on a web
 * build, where the layout does not reference it either.
 */
export function GET(): Response {
    return new Response(renderRuntimeConfigScript(ACTIVE_SURFACE, process.env), {
        headers: {
            'Content-Type': 'application/javascript; charset=utf-8',
            'Cache-Control': 'no-store',
        },
    });
}
