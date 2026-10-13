import { describe, it, expect, beforeEach, vi } from 'vitest';
import {
    fireEvent,
    render,
    screen,
    waitFor,
    within,
} from '@testing-library/react';
import React from 'react';

import BottomNav from '@/components/BottomNav';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import { resolveTimelineFieldByName } from '@/utils/timeline';

// --- mocks ---------------------------------------------------------------

const { mockSessionRef, mockPatch } = vi.hoisted(() => ({
    mockSessionRef: {
        current: {
            data: null as null | { user: { id: string } },
            status: 'unauthenticated' as
                | 'authenticated'
                | 'unauthenticated'
                | 'loading',
        },
    },
    mockPatch: vi.fn(),
}));

vi.mock('next-auth/react', () => ({
    useSession: () => mockSessionRef.current,
}));

vi.mock('@/lib/api', () => ({
    default: {
        patch: mockPatch,
    },
}));

// --- fixtures ------------------------------------------------------------

const OWNER_ID = '7';

const dataset = {
    id: 42,
    name: 'Papers',
    slug: 'papers',
    owner_id: OWNER_ID,
    settings: {},
} as unknown as Dataset;

const makePoints = (): Data[] =>
    (
        [
            [1, '2020-01-01'],
            [2, '2021-06-01'],
            [3, ''],
            [4, '2019-07-15'],
            [5, ''],
        ] as Array<[number, string]>
    ).map(([id, date]) => ({
        id,
        object_id: id,
        x: id,
        y: -id,
        title: `p${id}`,
        group: '',
        date,
        dataset_id: 42,
        reducer_id: 1,
        sisters: 0,
    })) as unknown as Data[];

const values = (entries: Array<[number, string | number]>) =>
    entries.map(([object_id, value]) => ({ object_id, value }));

// Metadata as served by /dataset/slug/{slug}/metadata: numeric fields carry
// floats, categorical fields carry trimmed strings.
const metadata = [
    {
        name: 'score',
        type: 'numeric',
        is_numeric: true,
        is_categorical: false,
        values: values([
            [1, 10],
            [2, 20],
            [3, 35],
            [4, 5],
            [5, 50],
        ]),
    },
    {
        name: 'weight',
        type: 'numeric',
        is_numeric: true,
        is_categorical: false,
        values: values([
            [1, 0.5],
            [2, 1.75],
            [3, 3],
            [4, 2.25],
            [5, 4.5],
        ]),
    },
    {
        name: 'year',
        type: 'numeric',
        is_numeric: true,
        is_categorical: false,
        values: values([
            [1, 2001],
            [2, 2005],
            [3, 2010],
            [4, 1999],
            [5, 2015],
        ]),
    },
    {
        name: 'published',
        type: 'categorical',
        is_numeric: false,
        is_categorical: true,
        values: values([
            // 4 of 5 parse — exactly the 80% eligibility threshold.
            [1, '2019-03-04'],
            [2, '2020-11-30'],
            [3, 'n/a'],
            [4, '2018-05-01'],
            [5, '2021-02-02'],
        ]),
    },
    {
        name: 'color',
        type: 'categorical',
        is_numeric: false,
        is_categorical: true,
        values: values([
            [1, 'red'],
            [2, 'blue'],
            [3, 'green'],
            [4, 'teal'],
            [5, 'pink'],
        ]),
    },
    {
        name: 'constant',
        type: 'numeric',
        is_numeric: true,
        is_categorical: false,
        values: values([
            [1, 5],
            [2, 5],
            [3, 5],
            [4, 5],
            [5, 5],
        ]),
    },
];

const signInAs = (id: string) => {
    mockSessionRef.current = {
        data: { user: { id } },
        status: 'authenticated',
    };
};

const signOut = () => {
    mockSessionRef.current = { data: null, status: 'unauthenticated' };
};

const openPicker = () => {
    fireEvent.click(
        screen.getByRole('button', { name: 'Choose timeline field' })
    );
    return screen.getByRole('dialog', { name: 'Timeline field' });
};

const optionRow = (dialog: HTMLElement, label: string) =>
    within(dialog).getByRole('radio', { name: label });

const renderNav = (
    props: Partial<React.ComponentProps<typeof BottomNav>> = {}
) =>
    render(
        <BottomNav
            maxRange={useTimelineStore.getState().minMaxYears}
            dataset={dataset}
            metadata={metadata}
            {...props}
        />
    );

// Puts the store into the state features/visualization.tsx would produce
// for a viewer who selected `name`: selection + resolved value map + the
// slider re-initialised from the loaded points.
const activateField = (name: string, points: Data[]) => {
    const store = useTimelineStore.getState();
    store.setTimelineField(name, 'user');
    store.setTimelineFieldData(resolveTimelineFieldByName(metadata, name));
    store.initializeTimeline(points);
};

describe('BottomNav timeline field picker', () => {
    beforeEach(() => {
        useTimelineStore.getState().resetTimeline();
        useVisualizationDataStore.getState().resetStore();
        useUIPanelStore.getState().setTimeNavOpen(false);
        useVisualizationDataStore.getState().initializeData(makePoints());
        useTimelineStore.getState().initializeTimeline(makePoints());
        mockPatch.mockReset();
        mockPatch.mockResolvedValue({ settings: {} });
        signOut();
    });

    it('renders the picker button and opens a modal listing the built-in date plus every metadata field', () => {
        renderNav();

        const button = screen.getByRole('button', {
            name: 'Choose timeline field',
        });
        expect(button.getAttribute('title')).toBe('Timeline: Date');

        const dialog = openPicker();
        expect(dialog.getAttribute('aria-modal')).toBe('true');
        expect(
            within(dialog).getByText(
                'Choose which field positions items on the timeline slider.'
            )
        ).toBeInTheDocument();

        // Built-in date first, active by default, with its range + coverage.
        const builtin = optionRow(dialog, 'Date (built-in)');
        expect(builtin.getAttribute('aria-checked')).toBe('true');
        expect(builtin).not.toBeDisabled();
        expect(within(builtin).getByText('date')).toBeInTheDocument();
        expect(
            within(builtin).getByText('Jul 15, 2019 – Jun 1, 2021')
        ).toBeInTheDocument();
        expect(within(builtin).getByText('3 of 5 items')).toBeInTheDocument();

        // Eligible metadata fields carry a kind badge and a range preview.
        const score = optionRow(dialog, 'score');
        expect(score).not.toBeDisabled();
        expect(within(score).getByText('number')).toBeInTheDocument();
        expect(within(score).getByText('5 – 50')).toBeInTheDocument();
        expect(within(score).getByText('5 of 5 items')).toBeInTheDocument();

        const year = optionRow(dialog, 'year');
        // Label and badge both read "year" — target the badge specifically.
        expect(
            within(year).getByText('year', { selector: '[class*="badge"]' })
        ).toBeInTheDocument();
        expect(within(year).getByText('1999 – 2015')).toBeInTheDocument();

        const published = optionRow(dialog, 'published');
        expect(within(published).getByText('date')).toBeInTheDocument();
        expect(
            within(published).getByText('May 1, 2018 – Feb 2, 2021')
        ).toBeInTheDocument();
        expect(within(published).getByText('4 of 5 items')).toBeInTheDocument();

        // Ineligible fields are disabled and explain why.
        const color = optionRow(dialog, 'color');
        expect(color).toBeDisabled();
        expect(
            within(color).getByText(/values are not dates/)
        ).toBeInTheDocument();

        const constant = optionRow(dialog, 'constant');
        expect(constant).toBeDisabled();
        expect(
            within(constant).getByText(/only one value/)
        ).toBeInTheDocument();

        // Nothing custom is active yet, so there is no reset action.
        expect(
            within(dialog).queryByRole('button', { name: 'Reset to Date' })
        ).toBeNull();
    });

    it('owner: selecting a field updates the store and persists it through PATCH /dataset/{id}/settings', async () => {
        signInAs(OWNER_ID);
        renderNav();
        const dialog = openPicker();

        expect(
            within(dialog).getByText(/Saved to this dataset/)
        ).toBeInTheDocument();

        fireEvent.click(optionRow(dialog, 'score'));

        expect(useTimelineStore.getState().timelineField).toBe('score');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');

        await waitFor(() => expect(mockPatch).toHaveBeenCalledTimes(1));
        expect(mockPatch).toHaveBeenCalledWith('/dataset/42/settings', {
            timeline_field: 'score',
        });

        // The row is now the checked one and the reset action appears.
        await waitFor(() =>
            expect(
                optionRow(dialog, 'score').getAttribute('aria-checked')
            ).toBe('true')
        );
        expect(
            optionRow(dialog, 'Date (built-in)').getAttribute('aria-checked')
        ).toBe('false');
        expect(
            within(dialog).getByRole('button', { name: 'Reset to Date' })
        ).toBeInTheDocument();
        expect(
            within(dialog).getByText(/Saved to this dataset/)
        ).toBeInTheDocument();

        // The trigger button reflects the active field.
        expect(
            screen
                .getByRole('button', { name: 'Choose timeline field' })
                .getAttribute('title')
        ).toBe('Timeline: score');
    });

    it('signed-in non-owner: selecting a field is session-only (no PATCH)', async () => {
        signInAs('8');
        renderNav();
        const dialog = openPicker();

        expect(
            within(dialog).getByText(/Applies to this session only/)
        ).toBeInTheDocument();

        fireEvent.click(optionRow(dialog, 'year'));

        expect(useTimelineStore.getState().timelineField).toBe('year');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');
        // Give any stray async persistence a chance to run before asserting.
        await waitFor(() =>
            expect(optionRow(dialog, 'year').getAttribute('aria-checked')).toBe(
                'true'
            )
        );
        expect(mockPatch).not.toHaveBeenCalled();
        expect(
            within(dialog).getByText(/Applies to this session only/)
        ).toBeInTheDocument();
    });

    it('anonymous viewer: selecting a field is session-only (no PATCH)', async () => {
        signOut();
        renderNav();
        const dialog = openPicker();

        fireEvent.click(optionRow(dialog, 'published'));

        expect(useTimelineStore.getState().timelineField).toBe('published');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');
        await waitFor(() =>
            expect(
                optionRow(dialog, 'published').getAttribute('aria-checked')
            ).toBe('true')
        );
        expect(mockPatch).not.toHaveBeenCalled();
        expect(
            within(dialog).getByText(/Applies to this session only/)
        ).toBeInTheDocument();
    });

    it('Reset to Date clears the selection and (owner) persists null', async () => {
        signInAs(OWNER_ID);
        activateField('score', makePoints());
        renderNav();
        const dialog = openPicker();

        fireEvent.click(
            within(dialog).getByRole('button', { name: 'Reset to Date' })
        );

        expect(useTimelineStore.getState().timelineField).toBeNull();
        await waitFor(() => expect(mockPatch).toHaveBeenCalledTimes(1));
        expect(mockPatch).toHaveBeenCalledWith('/dataset/42/settings', {
            timeline_field: null,
        });
        await waitFor(() =>
            expect(
                optionRow(dialog, 'Date (built-in)').getAttribute(
                    'aria-checked'
                )
            ).toBe('true')
        );
        expect(
            within(dialog).queryByRole('button', { name: 'Reset to Date' })
        ).toBeNull();
    });

    it('keeps the local selection and shows an inline error when persistence fails', async () => {
        signInAs(OWNER_ID);
        mockPatch.mockRejectedValueOnce(new Error('API error (500): boom'));
        renderNav();
        const dialog = openPicker();

        fireEvent.click(optionRow(dialog, 'score'));

        await waitFor(() =>
            expect(
                within(dialog).getByText(/Could not save this choice/)
            ).toBeInTheDocument()
        );
        expect(within(dialog).getByText(/boom/)).toBeInTheDocument();
        expect(useTimelineStore.getState().timelineField).toBe('score');
        expect(useTimelineStore.getState().timelineFieldSource).toBe('user');
    });

    it('numeric mode shows the field name in the unit slot, no unit dropdown, and a free-stepping slider', () => {
        activateField('weight', makePoints());
        expect(useTimelineStore.getState().timelineMode).toBe('numeric');

        renderNav();

        // The unit slot names the field (full name in the title attribute).
        const slot = screen.getByTitle('weight');
        expect(slot).toHaveTextContent('weight');
        expect(screen.queryByText('Year')).toBeNull();
        expect(screen.queryByText('Row')).toBeNull();

        // Clicking the slot does not open the time-unit dropdown.
        fireEvent.click(slot);
        expect(useUIPanelStore.getState().timeNavOpen).toBe(false);
        expect(screen.queryByText('Month')).toBeNull();

        // The step comes from the resolved field: (4.5 - 0.5) / 1000. A
        // fractional step is only used to clamp the two thumbs apart; the
        // native inputs get step="any" so the browser's step grid can
        // never clip the max thumb short of the field max.
        expect(useTimelineStore.getState().timelineStep).toBe(4 / 1000);
        const sliders = screen.getAllByRole('slider');
        expect(sliders.length).toBe(2);
        for (const input of sliders) {
            expect(input.getAttribute('step')).toBe('any');
        }

        // The picker button carries the active indicator.
        expect(
            screen
                .getByRole('button', { name: 'Choose timeline field' })
                .getAttribute('title')
        ).toBe('Timeline: weight');
    });

    it('date mode keeps the unit dropdown and a unit slider step', () => {
        renderNav();
        expect(useTimelineStore.getState().timelineMode).toBe('date');

        // `div`: the Range / Week / Month window toggle buttons also carry
        // unit-like labels.
        const slot = screen.getByText(/^(Year|Month|Week|Day|Hour|Minute)/, {
            selector: 'div',
        });
        fireEvent.click(slot);
        expect(useUIPanelStore.getState().timeNavOpen).toBe(true);
        expect(screen.getByText('Minute')).toBeInTheDocument();

        for (const input of screen.getAllByRole('slider')) {
            expect(input.getAttribute('step')).toBe('1');
        }
    });

    it('offers Range / Week / Month windows in date mode, Range active', () => {
        renderNav();
        const group = screen.getByRole('group', { name: 'Timeline window' });
        const range = within(group).getByRole('button', { name: 'Range' });
        expect(range.getAttribute('aria-pressed')).toBe('true');
        expect(screen.getAllByRole('slider').length).toBe(2);
    });

    it('a Month window swaps in a one-thumb slider that steps whole months', () => {
        // Local-noon dates: the built-in path windows in local time, and
        // the runner's zone is not pinned.
        const localIso = (y: number, m: number, d: number) =>
            new Date(y, m, d, 12).toISOString();
        useTimelineStore.getState().initializeTimeline(
            makePoints().map((p, i) => ({
                ...p,
                date: [
                    localIso(2019, 6, 15),
                    localIso(2020, 0, 10),
                    localIso(2021, 5, 10),
                    '',
                    '',
                ][i],
            }))
        );
        renderNav();
        const group = screen.getByRole('group', { name: 'Timeline window' });
        fireEvent.click(within(group).getByRole('button', { name: 'Month' }));

        expect(useTimelineStore.getState().windowSize).toBe('month');
        const sliders = screen.getAllByRole('slider');
        expect(sliders.length).toBe(1);
        // 2019-07 … 2021-06 → 24 months; opens on the first.
        expect(sliders[0].getAttribute('max')).toBe('23');
        expect(screen.getByText('Jul 2019')).toBeInTheDocument();
        // The time-unit dropdown is replaced by the window toggle.
        expect(
            screen.queryByText(/^(Year|Day|Hour|Minute)/, { selector: 'div' })
        ).toBeNull();

        expect(
            screen.getByRole('button', { name: 'Previous month with items' })
        ).toBeDisabled();
        fireEvent.click(screen.getByRole('button', { name: 'Next month with items' }));
        expect(screen.getByText('Aug 2019')).toBeInTheDocument();

        fireEvent.change(sliders[0], { target: { value: '23' } });
        expect(screen.getByText('Jun 2021')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Next month with items' })).toBeDisabled();

        // Back to Range restores the full two-thumb span.
        fireEvent.click(within(group).getByRole('button', { name: 'Range' }));
        expect(screen.getAllByRole('slider').length).toBe(2);
        const { timelineRange, minMaxYears } = useTimelineStore.getState();
        expect(timelineRange).toEqual(minMaxYears);
    });

    it('Month windows show item counts and the arrows skip empty months', () => {
        const localIso = (y: number, m: number, d: number) =>
            new Date(y, m, d, 12).toISOString();
        const points = makePoints().map((p, i) => ({
            ...p,
            date: [
                localIso(2020, 0, 10),
                localIso(2020, 0, 20),
                localIso(2020, 3, 5),
                '',
                '',
            ][i],
        }));
        useTimelineStore.getState().initializeTimeline(points);
        renderNav({ dataPoints: points });
        fireEvent.click(screen.getByRole('button', { name: 'Month' }));

        expect(screen.getByText('Jan 2020')).toBeInTheDocument();
        // Undated rows are not counted.
        expect(screen.getByText('2 items')).toBeInTheDocument();

        // Feb and Mar are empty: › goes straight to April.
        fireEvent.click(
            screen.getByRole('button', { name: 'Next month with items' })
        );
        expect(screen.getByText('Apr 2020')).toBeInTheDocument();
        expect(screen.getByText('1 item')).toBeInTheDocument();

        // Dragging still reaches an empty month, and says so.
        fireEvent.change(screen.getByRole('slider'), {
            target: { value: '1' },
        });
        expect(screen.getByText('Feb 2020')).toBeInTheDocument();
        expect(screen.getByText('no items')).toBeInTheDocument();
        fireEvent.click(
            screen.getByRole('button', { name: 'Previous month with items' })
        );
        expect(screen.getByText('Jan 2020')).toBeInTheDocument();
    });

    it('hides the window toggle outside date mode', () => {
        activateField('weight', makePoints());
        renderNav();
        expect(
            screen.queryByRole('group', { name: 'Timeline window' })
        ).toBeNull();
    });

    it('explains when the active field is missing from the metadata', () => {
        useTimelineStore.getState().setTimelineField('ghost', 'user');
        renderNav();
        // The trigger must not claim a field the slider is not using.
        expect(
            screen
                .getByRole('button', { name: 'Choose timeline field' })
                .getAttribute('title')
        ).toBe('Timeline: ghost (unavailable — using Date)');
        const dialog = openPicker();

        expect(
            within(dialog).getByText(/“ghost” is unavailable/)
        ).toBeInTheDocument();
        expect(within(dialog).getByText(/using Date/)).toBeInTheDocument();
        expect(
            within(dialog).getByRole('button', { name: 'Reset to Date' })
        ).toBeInTheDocument();
    });

    it('closes on Escape, on the close button, and on a backdrop click', () => {
        renderNav();

        openPicker();
        fireEvent.keyDown(document, { key: 'Escape' });
        expect(screen.queryByRole('dialog')).toBeNull();

        openPicker();
        fireEvent.click(screen.getByRole('button', { name: 'Close' }));
        expect(screen.queryByRole('dialog')).toBeNull();

        openPicker();
        fireEvent.click(screen.getByTestId('timeline-field-backdrop'));
        expect(screen.queryByRole('dialog')).toBeNull();

        // A click inside the panel does not close it.
        const dialog = openPicker();
        fireEvent.click(dialog);
        expect(screen.getByRole('dialog')).toBeInTheDocument();
    });

    it('renders the picker even when the slider has no range', () => {
        useTimelineStore.getState().resetTimeline();
        renderNav({ maxRange: undefined, metadata: [] });

        expect(screen.queryAllByRole('slider')).toHaveLength(0);
        const dialog = openPicker();
        expect(
            within(dialog).getByText(/No metadata field in this dataset/)
        ).toBeInTheDocument();
    });

    it('says the fields are loading — not "no eligible field" / "unavailable" — while metadata is pending', () => {
        // The SSR path renders the map with metadata=[] and fetches
        // /metadata client-side; an owner-persisted field must not be
        // reported missing before the list has arrived.
        useTimelineStore.getState().setTimelineField('year', 'default');
        const view = renderNav({ metadata: [], metadataLoading: true });
        const dialog = openPicker();

        expect(
            within(dialog).queryByText(/No metadata field in this dataset/)
        ).toBeNull();
        expect(within(dialog).queryByText(/is unavailable/)).toBeNull();
        expect(within(dialog).getByText(/Loading fields/)).toBeInTheDocument();
        expect(
            within(dialog).getByRole('radiogroup').getAttribute('aria-busy')
        ).toBe('true');

        // The built-in row stays selectable, but the persisted field
        // cannot be wiped on false information.
        expect(optionRow(dialog, 'Date (built-in)')).not.toBeDisabled();
        expect(
            within(dialog).getByRole('button', { name: 'Reset to Date' })
        ).toBeDisabled();

        // Once the list arrives the loading row goes away and the
        // persisted field is simply the checked one.
        view.rerender(
            <BottomNav
                maxRange={useTimelineStore.getState().minMaxYears}
                dataset={dataset}
                metadata={metadata}
                metadataLoading={false}
            />
        );
        expect(within(dialog).queryByText(/Loading fields/)).toBeNull();
        expect(
            within(dialog).getByRole('radiogroup').getAttribute('aria-busy')
        ).toBeNull();
        expect(within(dialog).queryByText(/is unavailable/)).toBeNull();
        expect(optionRow(dialog, 'year').getAttribute('aria-checked')).toBe(
            'true'
        );
        expect(
            within(dialog).getByRole('button', { name: 'Reset to Date' })
        ).not.toBeDisabled();
    });
});
