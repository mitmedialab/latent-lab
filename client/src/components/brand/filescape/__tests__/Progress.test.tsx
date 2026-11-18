/**
 * filescape's "building your landscape" screen (/upload-progress): its own
 * words — no upload, no email — and the way back home.
 */
import { describe, expect, it, vi } from 'vitest';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

import FilescapeProgress from '../Progress';

describe('filescape build progress', () => {
    it('speaks of a landscape being built from files that stay put, and promises no email', () => {
        const { container } = render(
            <FilescapeProgress slug="my-folder" secondsLeft={7} showCountdown onHome={() => {}} />
        );
        expect(
            screen.getByRole('heading', { level: 1, name: 'Building your landscape' })
        ).toBeInTheDocument();
        expect(screen.getByText('my-folder')).toBeInTheDocument();
        expect(screen.getByText(/Files stay where they are on your Mac/)).toBeInTheDocument();
        expect(screen.getByText(/Returning to your landscapes in/)).toBeInTheDocument();
        expect(container.textContent).not.toMatch(/email|upload|Filescape|Latent Lab/i);
    });

    it('goes home from the button and hides the countdown when none is running', () => {
        const onHome = vi.fn();
        render(<FilescapeProgress slug={null} secondsLeft={0} showCountdown={false} onHome={onHome} />);
        expect(screen.queryByText(/Returning to your landscapes/)).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Back to landscapes' }));
        expect(onHome).toHaveBeenCalled();
    });
});
