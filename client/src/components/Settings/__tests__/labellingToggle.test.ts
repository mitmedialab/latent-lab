import { describe, expect, it } from 'vitest';

import { labellingToggleAvailable } from '../labellingToggle';

const td = { extraction_method: 'top_down' as const };
const bu = { extraction_method: 'bottom_up' as const };
const untagged = { extraction_method: null };

describe('labellingToggleAvailable', () => {
    it('needs both producers when topics are tagged', () => {
        expect(labellingToggleAvailable([td, td, td], {}, [])).toBe(false);
        expect(labellingToggleAvailable([bu, bu], {}, [])).toBe(false);
        expect(labellingToggleAvailable([td, bu], {}, [])).toBe(true);
    });

    it('ignores the cluster-topic heuristic once topics carry tags', () => {
        // The v2 regression: every row has a cluster_topic (the top-down
        // cluster label) and the dataset lists only top_down.
        const rows = [{ cluster_topic: 'daily show segments' }];
        expect(labellingToggleAvailable([td], { topic_methods: ['top_down'] }, rows)).toBe(false);
        expect(labellingToggleAvailable([td], { topic_methods: ['top_down', 'bottom_up'] }, rows)).toBe(false);
    });

    it('keeps the legacy heuristic for untagged topics', () => {
        expect(labellingToggleAvailable([untagged], { topic_methods: ['bottom_up'] }, [])).toBe(true);
        expect(labellingToggleAvailable([untagged], {}, [{ cluster_topic: 'x' }])).toBe(true);
        expect(labellingToggleAvailable([untagged], {}, [{ cluster_topic: null }])).toBe(false);
        expect(labellingToggleAvailable(undefined, null, [])).toBe(false);
    });
});
