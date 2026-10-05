import { describe, it, expect } from 'vitest';

import { requiresAuth, safeNextPath } from './routeGuard';

describe('requiresAuth', () => {
    it('gates the upload flow', () => {
        // The regression: every one of these is a single-segment path and
        // used to be mistaken for a dataset slug, so the gate never fired.
        expect(requiresAuth('/upload')).toBe(true);
        expect(requiresAuth('/upload-progress')).toBe(true);
        expect(requiresAuth('/csv-preview')).toBe(true);
        expect(requiresAuth('/files-preview')).toBe(true);
    });

    it('gates nested paths under a protected route', () => {
        expect(requiresAuth('/upload/step-2')).toBe(true);
    });

    it('leaves dataset pages, the landing and the app open', () => {
        expect(requiresAuth('/')).toBe(false);
        expect(requiresAuth('/my-dataset')).toBe(false);
        expect(requiresAuth('/app')).toBe(false);
        expect(requiresAuth('/app/anything')).toBe(false);
        expect(requiresAuth('/embed')).toBe(false);
        expect(requiresAuth('/login')).toBe(false);
    });

    it('does not gate a dataset whose slug merely starts like a protected path', () => {
        expect(requiresAuth('/uploads-of-2024')).toBe(false);
        expect(requiresAuth('/upload-progress-report')).toBe(false);
    });
});

describe('safeNextPath', () => {
    it('keeps same-origin paths', () => {
        expect(safeNextPath('/upload')).toBe('/upload');
        expect(safeNextPath('/upload?tab=mirror')).toBe('/upload?tab=mirror');
    });

    it('rejects anything that could leave the origin', () => {
        expect(safeNextPath(null)).toBeNull();
        expect(safeNextPath('')).toBeNull();
        expect(safeNextPath('//evil.example')).toBeNull();
        expect(safeNextPath('https://evil.example')).toBeNull();
        expect(safeNextPath('/\\evil.example')).toBeNull();
        expect(safeNextPath('upload')).toBeNull();
    });
});
