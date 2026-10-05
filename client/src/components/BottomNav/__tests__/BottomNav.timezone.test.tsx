import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';
import {
    fireEvent,
    render,
    screen,
    waitFor,
    within,
} from '@testing-library/react';
import React from 'react';

// A custom timeline field pins its values to UTC (a `year` column maps to
// Jan 1 00:00 UTC), so the slider must label and pick in UTC too — the
// default vitest clock runs in UTC and cannot see a local-time regression.
// Pin the process to a zone west of Greenwich before any Date is read;
// `vi.hoisted` runs ahead of the imports below.
const { originalTZ } = vi.hoisted(() => {
    const originalTZ = process.env.TZ;
    process.env.TZ = 'America/New_York';
    return { originalTZ };
});

import BottomNav from '@/components/BottomNav';
import RangeSlider from '@/components/shared/RangeSlider';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { AutoplayScale } from '@/types/AutoplayScale';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import { resolveTimelineFieldByName } from '@/utils/timeline';

vi.mock('next-auth/react', () => ({
    useSession: () => ({ data: null, status: 'unauthenticated' }),
}));

vi.mock('@/lib/api', () => ({
    default: { patch: vi.fn() },
}));

afterAll(() => {
    if (originalTZ === undefined) {
        delete process.env.TZ;
    } else {
        process.env.TZ = originalTZ;
    }
});

const dataset = {
    id: 42,
    name: 'Papers',
    slug: 'papers',
    owner_id: '7',
    settings: {},
} as unknown as Dataset;

const makePoints = (): Data[] =>
    [1, 2, 3, 4, 5].map((id) => ({
        id,
        object_id: id,
        x: id,
        y: -id,
        title: `p${id}`,
        group: '',
        date: '',
        dataset_id: 42,
        reducer_id: 1,
        sisters: 0,
    })) as unknown as Data[];

const metadata = [
    {
        name: 'year',
        type: 'numeric',
        is_numeric: true,
        is_categorical: false,
        values: [
            { object_id: 1, value: 2001 },
            { object_id: 2, value: 2005 },
            { object_id: 3, value: 2010 },
            { object_id: 4, value: 1999 },
            { object_id: 5, value: 2015 },
        ],
    },
];

// The slider labels only render on hover; the hover target is the
// RangeSlider wrapper two levels above the range inputs.
const hoverSlider = () => {
    const wrapper =
        screen.getAllByRole('slider')[0].parentElement!.parentElement!;
    fireEvent.mouseEnter(wrapper);
    return wrapper;
};

describe('timeline slider in UTC for a custom field (viewer west of UTC)', () => {
    beforeEach(() => {
        useTimelineStore.getState().resetTimeline();
        useVisualizationDataStore.getState().resetStore();
        useVisualizationDataStore.getState().initializeData(makePoints());
    });

    it('runs the test process in a zone where local getters lag UTC', () => {
        expect(new Date(Date.UTC(2010, 0, 1)).getFullYear()).toBe(2009);
    });

    it('labels a year field with the UTC year, not the previous local year', () => {
        const store = useTimelineStore.getState();
        store.setTimelineField('year', 'user');
        store.setTimelineFieldData(
            resolveTimelineFieldByName(metadata, 'year')
        );
        store.initializeTimeline(makePoints());

        const state = useTimelineStore.getState();
        expect(state.timelineMode).toBe('date');
        expect(state.minMaxYears).toEqual({
            min: Date.UTC(1999, 0, 1),
            max: Date.UTC(2015, 0, 1),
        });
        expect(state.autoplayScale).toBe(AutoplayScale.Year);

        render(
            <BottomNav
                maxRange={state.minMaxYears}
                dataset={dataset}
                metadata={metadata}
            />
        );
        const wrapper = hoverSlider();

        expect(within(wrapper).getByText('1999')).toBeInTheDocument();
        expect(within(wrapper).getByText('2015')).toBeInTheDocument();
        expect(within(wrapper).queryByText('1998')).toBeNull();
        expect(within(wrapper).queryByText('2014')).toBeNull();
    });

    it('formats every date scale from the UTC fields when `utc` is set', () => {
        const value = Date.UTC(2021, 2, 15); // Mar 15 2021 00:00Z = Mar 14 local
        const onChange = vi.fn();
        for (const [scale, expected] of [
            [AutoplayScale.Day, 'Mar 15, 2021'],
            [AutoplayScale.Month, 'Mar 2021'],
            [AutoplayScale.Hour, 'Mar 15, 2021 00:00'],
        ] as Array<[AutoplayScale, string]>) {
            const view = render(
                <RangeSlider
                    min={value}
                    max={Date.UTC(2022, 0, 1)}
                    step={1}
                    labelScale={scale}
                    mode="date"
                    utc
                    onChange={onChange}
                />
            );
            const wrapper = hoverSlider();
            expect(within(wrapper).getByText(expected)).toBeInTheDocument();
            view.unmount();
        }
    });

    it('translates a year picked in the date picker back to Jan 1 00:00 UTC', async () => {
        const onChange = vi.fn();
        render(
            <RangeSlider
                min={Date.UTC(2010, 0, 1)}
                max={Date.UTC(2020, 0, 1)}
                step={1}
                labelScale={AutoplayScale.Year}
                mode="date"
                utc
                onChange={onChange}
            />
        );
        const wrapper = hoverSlider();

        // Clicking the min label opens the year picker.
        fireEvent.click(within(wrapper).getByText('2010'));
        const yearCell = await waitFor(() => {
            const cells = Array.from(
                document.querySelectorAll('.react-datepicker__year-text')
            );
            const cell = cells.find((el) => el.textContent === '2015');
            if (!cell) throw new Error('year 2015 not rendered');
            return cell;
        });
        fireEvent.click(yearCell);

        // The pick lands exactly on the 2015 items' value, so a window
        // starting there still contains them (a local-midnight pick would
        // be 05:00Z and exclude every 2015 item).
        await waitFor(() => expect(onChange).toHaveBeenCalled());
        const { min, max } = onChange.mock.calls.at(-1)![0];
        expect(min).toBe(Date.UTC(2015, 0, 1));
        expect(max).toBe(Date.UTC(2020, 0, 1));
    });

    it('keeps local-time labels for the built-in date path (no `utc`)', () => {
        // Object.date is served as a naive ISO datetime that Date.parse reads
        // as LOCAL time, so local getters are the ones that agree with it.
        const local = new Date(2012, 5, 1).getTime();
        render(
            <RangeSlider
                min={local}
                max={new Date(2019, 0, 1).getTime()}
                step={1}
                labelScale={AutoplayScale.Day}
                mode="date"
                onChange={vi.fn()}
            />
        );
        const wrapper = hoverSlider();
        expect(within(wrapper).getByText('Jun 1, 2012')).toBeInTheDocument();
    });
});
