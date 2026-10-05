import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import React from 'react';

import DatasetTileName, {
    DATASET_NAME_MAX_LENGTH,
} from '@/components/HomeApp/DatasetTileName';

const renderName = (
    props: Partial<React.ComponentProps<typeof DatasetTileName>> = {}
) => {
    const onRename = vi.fn().mockResolvedValue(undefined);
    const onEditingChange = vi.fn();
    const utils = render(
        <div data-testid="tile">
            <DatasetTileName
                name="Research Projects"
                canEdit
                onRename={onRename}
                onEditingChange={onEditingChange}
                {...props}
            />
        </div>
    );
    return { ...utils, onRename, onEditingChange };
};

const renameButton = () =>
    screen.getByRole('button', { name: 'Rename Research Projects' });

describe('DatasetTileName inline rename', () => {
    it('shows the name and, for owners, a pencil button that opens the editor', () => {
        const { onEditingChange } = renderName();
        expect(screen.getByText('Research Projects')).toBeInTheDocument();
        expect(onEditingChange).toHaveBeenLastCalledWith(false);

        fireEvent.click(renameButton());

        const input = screen.getByRole('textbox', { name: 'Dataset name' });
        expect(input).toHaveValue('Research Projects');
        expect(input).toHaveFocus();
        expect(onEditingChange).toHaveBeenLastCalledWith(true);
        expect(
            screen.getByRole('button', { name: 'Save name' })
        ).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Cancel renaming' })
        ).toBeInTheDocument();
    });

    it('hides the pencil for viewers who do not own the dataset', () => {
        renderName({ canEdit: false });
        expect(screen.getByText('Research Projects')).toBeInTheDocument();
        expect(screen.queryByRole('button')).toBeNull();
    });

    it('saves a trimmed name on Enter and closes the editor on success', async () => {
        const { onRename, onEditingChange } = renderName();
        fireEvent.click(renameButton());
        const input = screen.getByRole('textbox', { name: 'Dataset name' });
        fireEvent.change(input, {
            target: { value: '  Research   Projects 2026  ' },
        });
        fireEvent.submit(input.closest('form')!);

        await waitFor(() =>
            expect(onRename).toHaveBeenCalledWith('Research Projects 2026')
        );
        await waitFor(() =>
            expect(
                screen.queryByRole('textbox', { name: 'Dataset name' })
            ).toBeNull()
        );
        expect(onEditingChange).toHaveBeenLastCalledWith(false);
    });

    it('saves via the check button too', async () => {
        const { onRename } = renderName();
        fireEvent.click(renameButton());
        fireEvent.change(
            screen.getByRole('textbox', { name: 'Dataset name' }),
            {
                target: { value: 'Renamed' },
            }
        );
        fireEvent.click(screen.getByRole('button', { name: 'Save name' }));
        await waitFor(() => expect(onRename).toHaveBeenCalledWith('Renamed'));
    });

    it('cancels on Escape and on the cross button without calling onRename', () => {
        const { onRename } = renderName();
        fireEvent.click(renameButton());
        const input = screen.getByRole('textbox', { name: 'Dataset name' });
        fireEvent.change(input, { target: { value: 'Throwaway' } });
        fireEvent.keyDown(input, { key: 'Escape' });
        expect(screen.queryByRole('textbox')).toBeNull();
        expect(screen.getByText('Research Projects')).toBeInTheDocument();

        fireEvent.click(renameButton());
        fireEvent.click(
            screen.getByRole('button', { name: 'Cancel renaming' })
        );
        expect(screen.queryByRole('textbox')).toBeNull();
        expect(onRename).not.toHaveBeenCalled();
    });

    it('rejects an empty or over-long name inline without calling onRename', () => {
        const { onRename } = renderName();
        fireEvent.click(renameButton());
        const input = screen.getByRole('textbox', { name: 'Dataset name' });

        fireEvent.change(input, { target: { value: '   ' } });
        fireEvent.submit(input.closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent(
            'Name cannot be empty.'
        );

        fireEvent.change(input, {
            target: { value: 'x'.repeat(DATASET_NAME_MAX_LENGTH + 1) },
        });
        fireEvent.submit(input.closest('form')!);
        expect(screen.getByRole('alert')).toHaveTextContent(
            `at most ${DATASET_NAME_MAX_LENGTH} characters`
        );
        expect(onRename).not.toHaveBeenCalled();
        // Still editing so the viewer can fix the value.
        expect(
            screen.getByRole('textbox', { name: 'Dataset name' })
        ).toBeInTheDocument();
    });

    it('treats an unchanged name as a cancel', () => {
        const { onRename } = renderName();
        fireEvent.click(renameButton());
        const input = screen.getByRole('textbox', { name: 'Dataset name' });
        fireEvent.submit(input.closest('form')!);
        expect(onRename).not.toHaveBeenCalled();
        expect(screen.queryByRole('textbox')).toBeNull();
    });

    it('keeps the editor open and shows the message when persisting fails', async () => {
        const onRename = vi
            .fn()
            .mockRejectedValue(new Error('HTTP 403: not the owner'));
        renderName({ onRename });
        fireEvent.click(renameButton());
        const input = screen.getByRole('textbox', { name: 'Dataset name' });
        fireEvent.change(input, { target: { value: 'Renamed' } });
        fireEvent.submit(input.closest('form')!);

        await waitFor(() =>
            expect(screen.getByRole('alert')).toHaveTextContent(
                'HTTP 403: not the owner'
            )
        );
        expect(
            screen.getByRole('textbox', { name: 'Dataset name' })
        ).toHaveValue('Renamed');
    });

    it('never lets editor clicks bubble to the tile', () => {
        const tileClick = vi.fn();
        const onRename = vi.fn().mockResolvedValue(undefined);
        render(
            <div onClick={tileClick}>
                <DatasetTileName
                    name="Research Projects"
                    canEdit
                    onRename={onRename}
                />
            </div>
        );
        fireEvent.click(renameButton());
        fireEvent.click(screen.getByRole('textbox', { name: 'Dataset name' }));
        fireEvent.click(
            screen.getByRole('button', { name: 'Cancel renaming' })
        );
        expect(tileClick).not.toHaveBeenCalled();
    });
});
