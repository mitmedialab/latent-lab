import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider, useToast } from './ToastContext';

const TOAST_TIMEOUT = 5000;
const ANIMATION_DURATION = 150;

function ToastTrigger() {
    const { showToast } = useToast();

    return (
        <button
            onClick={() =>
                showToast({
                    title: 'Upload failed',
                    description: 'Something went wrong',
                    variant: 'error',
                })
            }
        >
            trigger
        </button>
    );
}

function renderWithProvider() {
    return render(
        <ToastProvider>
            <ToastTrigger />
        </ToastProvider>
    );
}

describe('ToastContext', () => {
    afterEach(() => {
        vi.useRealTimers();
    });

    it('throws when useToast is used outside a ToastProvider', () => {
        const consoleError = vi
            .spyOn(console, 'error')
            .mockImplementation(() => {});

        expect(() => render(<ToastTrigger />)).toThrow(
            'useToast must be used within a ToastProvider'
        );

        consoleError.mockRestore();
    });

    it('shows a toast with the given title and description', () => {
        vi.useFakeTimers();
        renderWithProvider();

        fireEvent.click(screen.getByText('trigger'));

        expect(screen.getByText('Upload failed')).toBeTruthy();
        expect(screen.getByText('Something went wrong')).toBeTruthy();
    });

    it('removes the toast after the auto-hide timeout', () => {
        vi.useFakeTimers();
        renderWithProvider();

        fireEvent.click(screen.getByText('trigger'));
        expect(screen.getByText('Upload failed')).toBeTruthy();

        act(() => {
            vi.advanceTimersByTime(TOAST_TIMEOUT + ANIMATION_DURATION);
        });

        expect(screen.queryByText('Upload failed')).toBeNull();
    });

    it('clears the pending auto-hide timeout when a toast is closed manually', () => {
        vi.useFakeTimers();
        renderWithProvider();

        fireEvent.click(screen.getByText('trigger'));
        fireEvent.click(screen.getByRole('button', { name: 'Close' }));

        act(() => {
            vi.advanceTimersByTime(ANIMATION_DURATION);
        });

        expect(screen.queryByText('Upload failed')).toBeNull();
        // Regression: the 5s auto-hide timeout used to be orphaned in
        // timeoutRefs when a toast was dismissed manually, leaving it to
        // fire a redundant removeToast and escape the unmount cleanup.
        expect(vi.getTimerCount()).toBe(0);
    });
});
