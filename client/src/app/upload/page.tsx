import { BASE_URL } from '@/constants';
import { cookies } from 'next/headers';
import UploadPageClient from './UploadPage';
import { Suspense } from 'react';

async function checkLiveFoldersAvailability(): Promise<boolean> {
    try {
        const response = await fetch(`${BASE_URL}/live-folders`, {
            headers: {
                'Content-Type': 'application/json',
                Cookie: cookies().toString(),
            },
            cache: 'no-store',
        });

        // Simply return whether the request was successful
        // 404 (DATASETS_PATH not set) or any other error = not available
        return response.ok;
    } catch {
        // Any fetch error = not available
        return false;
    }
}

async function checkGenerateAvailability(): Promise<{ available: boolean }> {
    try {
        const response = await fetch(`${BASE_URL}/generate/availability`, {
            headers: {
                'Content-Type': 'application/json',
                Cookie: cookies().toString(),
            },
            cache: 'no-store',
        });

        // Any non-OK response (route missing on older servers, etc.)
        // = not available
        if (!response.ok) return { available: false };
        const data = await response.json();
        return { available: data?.available === true };
    } catch {
        // Any fetch error = not available
        return { available: false };
    }
}

// Every upload-tab value the platform opens; used only when the server's
// allowlist can't be fetched, so the page degrades to the platform's own
// tab set (the server still gates every door regardless of what the
// client shows). The social-media door is the Mirror product's and never
// a tab here.
const ALL_UPLOAD_METHODS = [
    'sheet',
    'folder',
    'live-url',
    'live-folder',
    'generate',
];

/**
 * Which ingest doors this branded deployment exposes (ADR-074). The server
 * publishes the same allowlist it enforces, so the tab set here is exactly
 * what an upload will be accepted through.
 */
async function fetchAllowedUploadMethods(): Promise<string[]> {
    try {
        const response = await fetch(`${BASE_URL}/v1/app`, {
            headers: { 'Content-Type': 'application/json' },
            cache: 'no-store',
        });
        if (!response.ok) return ALL_UPLOAD_METHODS;
        const data = await response.json();
        return Array.isArray(data?.allowed_upload_methods)
            ? data.allowed_upload_methods
            : ALL_UPLOAD_METHODS;
    } catch {
        return ALL_UPLOAD_METHODS;
    }
}

export default async function UploadPage() {
    // Default to false and ensure page always renders
    const [liveFoldersAvailable, availability, allowedUploadMethods] =
        await Promise.all([
            checkLiveFoldersAvailability().catch(() => false),
            checkGenerateAvailability().catch(() => ({ available: false })),
            fetchAllowedUploadMethods().catch(() => ALL_UPLOAD_METHODS),
        ]);

    return (
        <Suspense fallback={<div>Loading...</div>}>
            <UploadPageClient
                liveFoldersAvailable={liveFoldersAvailable}
                generateAvailable={availability.available}
                allowedUploadMethods={allowedUploadMethods}
            />
        </Suspense>
    );
}
