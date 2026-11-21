// @vitest-environment jsdom
/**
 * Apple Mail landscapes (ADR-082): a mail item opens its message in Apple
 * Mail — from the title and from an "Open in Mail" button — instead of
 * being revealed in Finder. File landscapes keep "Reveal in Finder", and a
 * desktop build without the IPC keeps the old behaviour.
 */
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';

vi.mock('../NearbyItems', () => ({ default: () => null }));
vi.mock('@/hooks/useIsMobile', () => ({ useIsMobile: () => ({ isMobileLandscape: false }) }));

import SelectionPanel from '../index';

const LINK = 'file:///Users/someone/Library/Mail/V10/A/INBOX.mbox/D/Messages/7.emlx';
const item: any = { id: 1, title: 'Lunch on Friday', text: 'See you there.', link: LINK, group: 'INBOX', datasetId: 3 };
const dataset = (source_type: string): any => ({
    id: 3,
    name: 'Mail',
    data_type: 'live_folder',
    source_type,
    settings: {},
});

function mount(source_type: string) {
    return render(
        <SelectionPanel
            sidebarObject={item}
            colorMap={new Map()}
            datasetColorMap={new Map()}
            groupByDataset={false}
            selectedDataset={dataset(source_type)}
            allDatasets={[]}
        />
    );
}

afterEach(() => {
    cleanup();
    delete (window as any).electronAPI;
});

describe('SelectionPanel on an Apple Mail landscape', () => {
    it('opens the message in Mail from the button and from the title', () => {
        const api = { openFile: vi.fn(), revealInFinder: vi.fn(), openMailMessage: vi.fn() };
        (window as any).electronAPI = api;
        mount('apple_mail');

        expect(screen.queryByText('Reveal in Finder')).toBeNull();
        fireEvent.click(screen.getByText('Open in Mail'));
        fireEvent.click(screen.getByText('Lunch on Friday'));

        expect(api.openMailMessage).toHaveBeenCalledTimes(2);
        expect(api.openMailMessage).toHaveBeenCalledWith(LINK);
        expect(api.openFile).not.toHaveBeenCalled();
        expect(api.revealInFinder).not.toHaveBeenCalled();
    });

    it('keeps Reveal in Finder for a folder landscape', () => {
        const api = { openFile: vi.fn(), revealInFinder: vi.fn(), openMailMessage: vi.fn() };
        (window as any).electronAPI = api;
        mount('folder');

        expect(screen.queryByText('Open in Mail')).toBeNull();
        fireEvent.click(screen.getByText('Reveal in Finder'));
        fireEvent.click(screen.getByText('Lunch on Friday'));

        expect(api.revealInFinder).toHaveBeenCalledTimes(1);
        expect(api.openFile).toHaveBeenCalledTimes(1);
        expect(api.openMailMessage).not.toHaveBeenCalled();
    });

    it('falls back to the file behaviour on a desktop build without the IPC', () => {
        const api = { openFile: vi.fn(), revealInFinder: vi.fn() };
        (window as any).electronAPI = api;
        mount('apple_mail');

        expect(screen.queryByText('Open in Mail')).toBeNull();
        expect(screen.getByText('Reveal in Finder')).toBeTruthy();
        fireEvent.click(screen.getByText('Lunch on Friday'));
        expect(api.openFile).toHaveBeenCalledTimes(1);
    });
});
