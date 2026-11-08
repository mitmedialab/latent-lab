import Data from '@/types/Data';
import Topic from '@/types/Topic';

/**
 * Whether the Settings panel offers the Labelling Method toggle
 * (Top-Down / Bottom-Up) for this dataset.
 *
 * The map draws the topics of the active mode and, when none carry that
 * mode's tag, falls back to drawing everything — so a toggle on a
 * single-producer dataset only re-sizes the same labels (the v2 map of
 * the Daily Show clips: 50 top-down clusters, no bottom-up set, and a
 * Bottom-Up option that showed those 50 again). The toggle is offered
 * only when BOTH producers have labels:
 *
 * - tagged topics (every v2 dataset, legacy datasets since ADR-066): both
 *   `extraction_method` values must be present;
 * - untagged topics (pre-migration legacy rows, no `extraction_method`
 *   anywhere): the old heuristic — the dataset's `topic_methods` lists
 *   bottom-up, or a row carries a cluster topic.
 */
export function labellingToggleAvailable(
    topics: ReadonlyArray<Pick<Topic, 'extraction_method'>> | undefined,
    datasetSettings: { topic_methods?: string[] } | null | undefined,
    data: ReadonlyArray<Pick<Data, 'cluster_topic'>>
): boolean {
    const tags = new Set<string>();
    for (const t of topics ?? []) {
        if (t.extraction_method) tags.add(t.extraction_method);
    }
    if (tags.size > 0) {
        return tags.has('top_down') && tags.has('bottom_up');
    }
    const methods = datasetSettings?.topic_methods ?? [];
    return methods.includes('bottom_up') || data.some((d) => d.cluster_topic != null);
}
