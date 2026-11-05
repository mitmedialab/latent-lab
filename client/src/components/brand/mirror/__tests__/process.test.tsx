/**
 * The Mirror processing screen (mirror-design/mirror-process.html) shows
 * only what it knows: stage 1 sending or running, the mirror ID, and the
 * "nothing to process" countdown. It never animates the later stages.
 */
import { describe, expect, it } from 'vitest';
import React from 'react';
import { render, screen } from '@testing-library/react';

import MirrorProcess from '../Process';

describe('Mirror processing screen', () => {
    it('shows the upload percent on Parse while sending, and the mirror ID', () => {
        render(<MirrorProcess slug="neat-panda" sending percent={40} empty={false} secondsLeft={10} onHome={() => {}} />);
        expect(screen.getByRole('heading', { level: 1, name: 'Building your mirror.' })).toBeInTheDocument();
        expect(screen.getByText('neat-panda')).toBeInTheDocument();
        expect(screen.getByText('Sending · 40%')).toBeInTheDocument();
        expect(screen.queryByText('Running')).toBeNull();
    });

    it('counts down home when there is nothing to process', () => {
        render(<MirrorProcess slug={null} sending={false} percent={0} empty secondsLeft={7} onHome={() => {}} />);
        expect(screen.getByRole('heading', { level: 1, name: 'Nothing to process.' })).toBeInTheDocument();
        expect(screen.getByText('No upload is in progress. Returning home in 7 s.')).toBeInTheDocument();
        expect(screen.queryByText('Mirror ID')).toBeNull();
    });
});
