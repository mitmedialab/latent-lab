import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import MetadataCategoricalField, { CATEGORY_RENDER_LIMIT } from '../MetadataCategoricalField';

const noop = vi.fn();
const values = (n: number) => Array.from({ length: n }, (_, i) => `US${String(i).padStart(7, '0')}`);

function mount(all: string[], extra: Partial<React.ComponentProps<typeof MetadataCategoricalField>> = {}) {
    return render(
        <MetadataCategoricalField
            field="patent id"
            allValues={all}
            selectedValues={new Set(all)}
            enabled={false}
            objectCount={all.length}
            onToggleValue={noop}
            onSelectAll={noop}
            onDeselectAll={noop}
            onToggle={noop}
            {...extra}
        />
    );
}

describe('MetadataCategoricalField', () => {
    it('renders a small list whole, with no search box', () => {
        mount(['a', 'b', 'c']);
        expect(screen.getAllByRole('checkbox')).toHaveLength(4); // enable + 3 values
        expect(screen.queryByRole('searchbox')).toBeNull();
    });

    it('renders at most CATEGORY_RENDER_LIMIT rows of a huge list and narrows by search', () => {
        const all = values(5000);
        mount(all);
        // 1 enable checkbox + the window — never one node per value.
        expect(screen.getAllByRole('checkbox')).toHaveLength(CATEGORY_RENDER_LIMIT + 1);
        expect(screen.getByText(/Showing 200 of 5,000 matching values/)).toBeDefined();
        fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'US0004999' } });
        expect(screen.getAllByRole('checkbox')).toHaveLength(2);
        expect(screen.getByText('US0004999')).toBeDefined();
    });

    it('says when the server capped the list', () => {
        mount(values(1000), { uniqueCount: 93412, truncated: true });
        expect(screen.getByPlaceholderText('Search 93,412 values…')).toBeDefined();
        expect(screen.getByText(/first 1,000 of 93,412 distinct values/)).toBeDefined();
    });
});
