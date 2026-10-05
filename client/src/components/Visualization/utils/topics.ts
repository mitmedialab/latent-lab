import FormattedTopic from '../types/FormattedTopic';

import ClusterLabel from '@/types/ClusterLabel';
import Data from '@/types/Data';
import Topic from '@/types/Topic';

export const createdFormattedTopics = (
    topics: Topic[],
    showUnknown: boolean,
    transformX: (x: number) => number,
    transformY: (y: number) => number,
    maxTopics: number = topics.length
) => {
    let formattedTopics: FormattedTopic[] = [];

    for (const topic of topics) {
        const newFormattedTopic = {
            text: topic.text,
            x: transformX(topic.x),
            y: transformY(topic.y),
            ix: ((maxTopics - topic.ranking - 1) / maxTopics) * 2000 - 1000, //- 1, // Range is from -1000 to 1000 for deckgl getCollisionPriority
            fontSize: 0,
            start: topic.start ? Date.parse(topic.start) : 0,
            end: topic.end ? Date.parse(topic.end) : 0,
            topic_id: topic.topic_id,
        };
        formattedTopics.push(newFormattedTopic);
    }

    formattedTopics = formattedTopics.sort((a, b) => b.ix - a.ix);
    formattedTopics = formattedTopics.slice(0, maxTopics);

    formattedTopics = formattedTopics.map((topic, i) => {
        if (i < formattedTopics.length / 3) {
            topic.fontSize = 32;
        } else if (i < (formattedTopics.length / 3) * 2) {
            topic.fontSize = 24;
        } else {
            topic.fontSize = 16;
        }
        return topic;
    });

    return formattedTopics;
};

const HIERARCHY_FONT_SIZES = [32, 24, 18, 14];

export const createFormattedHierarchyLabels = (
    labels: ClusterLabel[],
    transformX: (x: number) => number,
    transformY: (y: number) => number
): Map<number, FormattedTopic[]> => {
    const result = new Map<number, FormattedTopic[]>();
    if (labels.length === 0) return result;

    // Group by hierarchy level
    const byLevel = new Map<number, ClusterLabel[]>();
    for (const label of labels) {
        if (label.centroid_x == null || label.centroid_y == null) continue;
        const list = byLevel.get(label.hierarchy_level) || [];
        list.push(label);
        byLevel.set(label.hierarchy_level, list);
    }

    Array.from(byLevel.entries()).forEach(([level, levelLabels]) => {
        // Normalize collision priority from member_count
        const counts = levelLabels.map((l) => l.member_count ?? 0);
        const minCount = Math.min(...counts);
        const maxCount = Math.max(...counts);
        const countRange = maxCount - minCount || 1;

        const fontSize = HIERARCHY_FONT_SIZES[Math.min(level, HIERARCHY_FONT_SIZES.length - 1)];

        const formatted: FormattedTopic[] = levelLabels.map((label) => ({
            text: label.label,
            x: transformX(label.centroid_x!),
            y: transformY(label.centroid_y!),
            ix: ((label.member_count ?? 0) - minCount) / countRange * 2000 - 1000,
            fontSize,
            start: null,
            end: null,
            topic_id: label.id,
            hierarchy_level: level,
        }));

        result.set(level, formatted);
    });

    return result;
};

/** Sentinel key for HDBSCAN noise / outlier points */
export const OUTLIER_KEY = '__outlier__';

/**
 * Build per-object sub-cluster assignments at each hierarchy level
 * from exact member_object_ids stored on each ClusterLabel.
 *
 * Points not claimed by any sub-cluster at a given level are marked as outliers.
 *
 * Returns: Map<hierarchyLevel, Map<objectId, subClusterKey>>
 */
export const computeSubClusterAssignments = (
    data: Data[],
    clusterLabels: ClusterLabel[]
): Map<number, Map<number, string>> => {
    const result = new Map<number, Map<number, string>>();
    if (clusterLabels.length === 0 || data.length === 0) return result;

    // Group labels by hierarchy level
    const byLevel = new Map<number, ClusterLabel[]>();
    for (const label of clusterLabels) {
        const list = byLevel.get(label.hierarchy_level) || [];
        list.push(label);
        byLevel.set(label.hierarchy_level, list);
    }

    // Level 0: use member_object_ids from cluster labels (exact HDBSCAN membership)
    const level0Labels = byLevel.get(0) || [];
    const level0Map = new Map<number, string>();
    for (const label of level0Labels) {
        if (!label.member_object_ids) continue;
        const key = `L0_${label.id}`;
        for (const oid of label.member_object_ids) {
            level0Map.set(oid, key);
        }
    }
    // Mark any data points not in any cluster as outliers
    for (const item of data) {
        if (!level0Map.has(item.object_id)) {
            level0Map.set(item.object_id, OUTLIER_KEY);
        }
    }
    result.set(0, level0Map);

    // Deeper levels: use member_object_ids directly
    const maxLevel = Math.max(...Array.from(byLevel.keys()));
    for (let level = 1; level <= maxLevel; level++) {
        const levelLabels = byLevel.get(level);
        if (!levelLabels || levelLabels.length === 0) continue;

        const prevMap = result.get(level - 1);
        if (!prevMap) continue;

        // Start with previous level's assignments (points keep their parent color
        // if they're not subdivided at this level)
        const levelMap = new Map<number, string>(prevMap);

        // Overwrite with this level's exact membership
        for (const label of levelLabels) {
            if (!label.member_object_ids) continue;
            const key = `L${level}_${label.id}`;
            for (const oid of label.member_object_ids) {
                levelMap.set(oid, key);
            }
        }

        result.set(level, levelMap);
    }

    return result;
};

/**
 * Compute the set of cluster-label ids that lie on the same hierarchy
 * lineage as the current topic selection — i.e. the selected label(s)
 * themselves plus all of their ancestors and descendants. Used to filter
 * which hierarchy topic labels stay visible on the map: when a parent topic
 * is selected only its sub-topics (descendants) and parent topics
 * (ancestors) remain; sibling/cousin branches are hidden. Selecting a
 * sub-topic symmetrically keeps just its ancestor chain (and any of its own
 * descendants). See ADR-062.
 *
 * The lineage is derived purely from `member_object_ids` (the highlighted
 * object set), so it needs no separate "selected label id" state and stays
 * in sync with the points/thumbnails subset automatically. It relies on the
 * HDBSCAN top-down hierarchy invariant that a child cluster's
 * `member_object_ids` are a subset of its parent's and that siblings are
 * disjoint. Under that invariant a label L is on the lineage of the
 * selection set M_sel exactly when:
 *
 *   - M_L ⊆ M_sel  → L is the selected label or a descendant of it, or
 *   - M_sel ⊆ M_L  → L is an ancestor of the selected label.
 *
 * Off-lineage labels (sibling / cousin branches) are disjoint from M_sel and
 * fail both tests, so they are dropped.
 *
 * @param selectedObjectIds Union of `member_object_ids` across every
 *   currently-selected topic label (the same set that drives point/thumbnail
 *   highlighting).
 * @returns the on-lineage label ids, or `null` when nothing is selected
 *   (caller should then show every label, i.e. apply no filter).
 *
 * Note on multi-select: with several labels selected, M_sel is their union,
 * so the ancestor test keeps only labels that contain *all* of them (their
 * common ancestors). Each selection's own descendants are still kept. This is
 * exact for the common single-select drill-down and intentionally
 * declutters cross-branch ancestors when multiple branches are pinned.
 */
export const computeLineageLabelIds = (
    clusterLabels: ClusterLabel[],
    selectedObjectIds: Set<number>
): Set<number> | null => {
    if (selectedObjectIds.size === 0) return null;

    const onLineage = new Set<number>();
    const selSize = selectedObjectIds.size;
    // Materialize the selection once for the ancestor test — iterating a Set
    // directly with for...of needs downlevelIteration, which this project's
    // tsconfig target doesn't enable.
    const selectedArr = Array.from(selectedObjectIds);

    for (const label of clusterLabels) {
        const members = label.member_object_ids;
        if (!members || members.length === 0) continue;

        // Descendant-or-self test (M_L ⊆ M_sel): only possible when the label
        // is no larger than the selection.
        if (members.length <= selSize) {
            let isSubset = true;
            for (const id of members) {
                if (!selectedObjectIds.has(id)) {
                    isSubset = false;
                    break;
                }
            }
            if (isSubset) {
                onLineage.add(label.id);
                continue;
            }
        }

        // Ancestor test (M_sel ⊆ M_L): only possible when the label is at
        // least as large as the selection.
        if (members.length >= selSize) {
            const memberSet = new Set(members);
            let isSuperset = true;
            for (const id of selectedArr) {
                if (!memberSet.has(id)) {
                    isSuperset = false;
                    break;
                }
            }
            if (isSuperset) {
                onLineage.add(label.id);
            }
        }
    }

    return onLineage;
};

// Shade a base RGB toward black (t<1) or white (t>1), preserving hue. t===1
// returns the base color unchanged.
const shadeColor = (r: number, g: number, b: number, t: number): Uint8Array => {
    const clamp = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
    if (t <= 1) return Uint8Array.from([clamp(r * t), clamp(g * t), clamp(b * t)]);
    const f = Math.min(t - 1, 1);
    return Uint8Array.from([
        clamp(r + (255 - r) * f),
        clamp(g + (255 - g) * f),
        clamp(b + (255 - b) * f),
    ]);
};

/**
 * Build a color map for sub-cluster keys at all hierarchy levels, DERIVED from
 * each point's base cluster color so cluster identity is preserved across zoom
 * AND a region's color evolves coherently as you drill in (no flickering).
 *
 * Colors are computed top-down through the hierarchy:
 *
 * - Level-0 keys (points not subdivided at the active level) get their EXACT
 *   base cluster color, so they NEVER change with zoom and always match the
 *   legend / the zoomed-out dots.
 * - A deeper key is coloured from ITS PARENT's colour (the key its members
 *   carried one level up), not from a flat per-base palette. Within each
 *   parent, the LARGEST child keeps the parent's exact colour — so the dominant
 *   mass of a category stays that category's colour at every zoom level — and
 *   smaller siblings get spread shades of the parent hue. Because a child is
 *   always a shade of its own parent, drilling from level N to N+1 keeps a
 *   region on the same hue instead of jumping to an unrelated shade (the old
 *   flat-index scheme mixed all levels together, so a region's active key
 *   flipped between unrelated light/dark shades as the level advanced).
 * - Outlier points get a neutral gray.
 *
 * `baseColorByObjectId` maps each point's object id to its base cluster color
 * (formattedData[].color when coloring by cluster). All members of a key share
 * one top-level cluster, hence one base color, so a representative member id
 * suffices to look it up; the same representative resolves the parent key one
 * level up.
 */
export const buildSubClusterColorMap = (
    assignments: Map<number, Map<number, string>>,
    baseColorByObjectId: Map<number, Uint8Array>
): Map<string, Uint8Array> => {
    const colorMap = new Map<string, Uint8Array>();
    colorMap.set(OUTLIER_KEY, Uint8Array.from([160, 160, 160]));

    // Per-key info: the level it was created at, a representative member id, its
    // size at that level (for stable sibling ranking), and its parent key (the
    // key its members carried one level up). Computed once over all levels, so
    // a key's colour is fixed regardless of which level is currently displayed.
    const keyInfo = new Map<
        string,
        { level: number; rep: number; size: number; parent: string | null }
    >();
    const levels = Array.from(assignments.keys()).sort((a, b) => a - b);
    levels.forEach((level) => {
        const levelMap = assignments.get(level);
        if (!levelMap) return;
        const entries = Array.from(levelMap.entries());
        const sizeAtLevel = new Map<string, number>();
        entries.forEach(([, key]) => {
            if (key === OUTLIER_KEY) return;
            sizeAtLevel.set(key, (sizeAtLevel.get(key) ?? 0) + 1);
        });
        entries.forEach(([oid, key]) => {
            if (key === OUTLIER_KEY || keyInfo.has(key)) return;
            const m = /^L(\d+)_/.exec(key);
            const lvl = m ? Number(m[1]) : 0;
            if (lvl !== level) return; // record a key only at its own level
            let parent: string | null = null;
            if (level > 0) {
                const p = assignments.get(level - 1)?.get(oid);
                parent = p && p !== OUTLIER_KEY ? p : null;
            }
            keyInfo.set(key, { level, rep: oid, size: sizeAtLevel.get(key) ?? 0, parent });
        });
    });

    // Group keys by level so parents (lower levels) are coloured before their
    // children.
    const byLevel = new Map<number, string[]>();
    Array.from(keyInfo.entries()).forEach(([key, info]) => {
        const arr = byLevel.get(info.level) ?? [];
        arr.push(key);
        byLevel.set(info.level, arr);
    });

    Array.from(byLevel.keys())
        .sort((a, b) => a - b)
        .forEach((level) => {
            const keys = byLevel.get(level) ?? [];
            if (level === 0) {
                keys.forEach((key) => {
                    const base = baseColorByObjectId.get(keyInfo.get(key)!.rep);
                    if (base) colorMap.set(key, base);
                });
                return;
            }
            // Group this level's keys by parent; largest sibling keeps the
            // parent colour, others get spread shades of it.
            const byParent = new Map<string | null, string[]>();
            keys.forEach((key) => {
                const p = keyInfo.get(key)!.parent;
                const arr = byParent.get(p) ?? [];
                arr.push(key);
                byParent.set(p, arr);
            });
            Array.from(byParent.entries()).forEach(([parent, siblings]) => {
                const parentColor =
                    (parent ? colorMap.get(parent) : undefined) ??
                    baseColorByObjectId.get(keyInfo.get(siblings[0])!.rep);
                if (!parentColor) return;
                const [r, g, b] = [parentColor[0], parentColor[1], parentColor[2]];
                // Largest first (stable: size desc, lexical tiebreak).
                siblings.sort(
                    (a, b2) =>
                        keyInfo.get(b2)!.size - keyInfo.get(a)!.size ||
                        (a < b2 ? -1 : a > b2 ? 1 : 0)
                );
                const n = siblings.length;
                siblings.forEach((key, i) => {
                    if (i === 0) {
                        colorMap.set(key, Uint8Array.from([r, g, b])); // largest = parent
                        return;
                    }
                    // Remaining siblings spread around the parent hue.
                    const t = 0.72 + ((i - 1) / Math.max(n - 1, 1)) * 0.56;
                    colorMap.set(key, shadeColor(r, g, b, t));
                });
            });
        });

    return colorMap;
};
