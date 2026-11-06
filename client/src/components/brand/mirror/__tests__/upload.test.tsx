/**
 * The Mirror upload while the POST is in flight (bytes sent, then the server
 * reading the files) and after the server accepted them: a confirmation that
 * stays on this page and promises an email only when the deployment can
 * send one.
 */
import { describe, expect, it } from 'vitest';
import React from 'react';
import { render, screen } from '@testing-library/react';

import MirrorUpload, { describeProgress } from '../Upload';

const noop = () => () => {};

describe('describeProgress', () => {
    it('is null with nothing in flight', () => {
        expect(describeProgress(null)).toBeNull();
    });

    it('counts sent bytes as a percentage', () => {
        const s = describeProgress({ loaded: 5 * 1024 * 1024, total: 20 * 1024 * 1024 });
        expect(s?.label).toBe('Uploading · 25%');
        expect(s?.detail).toBe('5.0 MB of 20.0 MB');
        expect(s?.fraction).toBe(0.25);
    });

    it('says the server is reading once every byte is sent', () => {
        const s = describeProgress({ loaded: 100, total: 100 });
        expect(s?.label).toBe('Reading your files');
        expect(s?.fraction).toBeNull();
    });
});

describe('Mirror upload', () => {
    it('shows a progress bar while uploading', () => {
        render(
            <MirrorUpload
                onSocialMediaFileDrop={noop}
                onProceed={() => {}}
                isLoading
                progress={{ loaded: 30, total: 120 }}
            />
        );
        expect(screen.getByText('Uploading · 25%')).toBeInTheDocument();
        expect(screen.getByRole('progressbar', { name: 'Upload progress' })).toHaveAttribute(
            'aria-valuenow',
            '25'
        );
    });

    it('confirms in place and promises an email when the deployment can send one', () => {
        render(
            <MirrorUpload
                onSocialMediaFileDrop={noop}
                onProceed={() => {}}
                uploadedSlug="20261105-rapid-umbrella-kvvy"
                email="you@example.com"
                emailNotifications
            />
        );
        expect(
            screen.getByRole('heading', { level: 1, name: 'Your mirror is on its way.' })
        ).toBeInTheDocument();
        expect(screen.getByText('you@example.com')).toBeInTheDocument();
        expect(screen.getByText(/so you can close this page/)).toBeInTheDocument();
        expect(screen.getByRole('link', { name: /Go to your mirrors/ })).toHaveAttribute('href', '/app');
        expect(screen.getByRole('link', { name: 'Watch it being built' })).toHaveAttribute(
            'href',
            '/upload-progress?slug=20261105-rapid-umbrella-kvvy'
        );
    });

    it('never promises an email the deployment cannot send', () => {
        render(
            <MirrorUpload
                onSocialMediaFileDrop={noop}
                onProceed={() => {}}
                uploadedSlug="s"
                email="you@example.com"
                emailNotifications={false}
            />
        );
        expect(screen.queryByText(/email/i)).not.toBeInTheDocument();
        expect(screen.getByText(/waiting in Your mirrors/)).toBeInTheDocument();
    });
});

describe('the download steps', () => {
    it('name a file the upload screen accepts for each platform', async () => {
        const { PLATFORM_DOWNLOADS } = await import('@/lib/brand/mirror/downloadGuide');
        const { detectPlatform } = await import('../Upload');
        for (const d of PLATFORM_DOWNLOADS) {
            expect(detectPlatform(new File([''], d.file))).toBe(d.key);
        }
    });
});
