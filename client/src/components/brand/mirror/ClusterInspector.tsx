'use client';

import { useMemo } from 'react';

import { PLATFORM_GROUP_COLORS } from '@/lib/brand/mirror/cloud';
import { monthYear } from '@/lib/brand/mirror/format';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import Data from '@/types/Data';
import styles from './ClusterInspector.module.css';

/**
 * Algorithmic Mirror cluster inspector (ADR-074) — the real subset of the
 * handoff's inspector. Everything shown is computed from the points already
 * loaded on the map, keyed the same way the colour map keys them:
 * count, share of everything watched, platform split (the merge writes
 * platform into `group`), first → last watched, and the heaviest weekday.
 *
 * Left out because the engine does not produce them: the generated
 * paragraph, subgroups, "zoom into this cluster" re-projection, and "why
 * are these grouped together?".
 */

const WEEKDAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];

// Where the summary panel sits (SummaryMap.module.css) and the gap kept
// under it — the same constants the point panel uses, so whichever of the
// two is open lands in the same place.
const SUMMARY_TOP = 70;
const GAP_BELOW_SUMMARY = 10;

/**
 * The key each point is grouped by, mirroring createColorMap: the legend's
 * "Platform" colouring (the `group` field, Mirror's default) wins while it
 * is active; otherwise the clustering flags decide, as before.
 */
function keyOf(p: Data, colorByField: string, useClustering: boolean, useClusterTopic: boolean): string | undefined {
    if (colorByField === 'group') return p.group;
    if (useClustering) return p.cluster === undefined ? undefined : String(p.cluster);
    if (useClusterTopic) return p.cluster_topic;
    return p.group;
}

export default function MirrorClusterInspector() {
    const dataPoints = useVisualizationDataStore((s) => s.dataPoints);
    const selectedGroups = useVisualizationSelectionStore((s) => s.selectedGroups);
    const useClustering = useVisualizationConfigStore((s) => s.useClustering);
    const useClusterTopic = useVisualizationConfigStore((s) => s.useClusterTopic);
    const colorByField = useVisualizationConfigStore((s) => s.colorByField);
    const selectionPanelOpen = useUIPanelStore((s) => s.selectionPanelOpen);
    const summaryHeight = useUIPanelStore((s) => s.summaryHeight);
    const byPlatform = colorByField === 'group';

    const stats = useMemo(() => {
        if (!selectedGroups.size || !dataPoints.length) return null;
        const selected = new Set(Array.from(selectedGroups).map(String));
        const members: Data[] = [];
        const sizes = new Map<string, number>();
        for (const p of dataPoints) {
            const k = keyOf(p, colorByField, useClustering, useClusterTopic);
            if (k === undefined) continue;
            sizes.set(k, (sizes.get(k) ?? 0) + 1);
            if (selected.has(k)) members.push(p);
        }
        if (!members.length) return null;

        // Phrase: the selected topic label(s); in cluster-id mode, the
        // members' own topic text; by platform, the platform. Lowercase per
        // the handoff.
        const labels = new Set<string>();
        for (const p of members) {
            const t = byPlatform
                ? p.group
                : useClustering
                  ? p.cluster_topic || p.hdbscan_cluster_topic || p.kmeans_cluster_topic
                  : useClusterTopic
                    ? p.cluster_topic
                    : p.group;
            if (t) labels.add(String(t).toLowerCase());
        }
        const phrase = Array.from(labels).slice(0, 2).join(' · ') || Array.from(selected).join(' · ');

        // Rank among clusters by size: "03 of 13"
        const ordered = Array.from(sizes.entries()).sort((a, b) => b[1] - a[1]).map(([k]) => k);
        const first = Array.from(selected).find((k) => sizes.has(k));
        const rank = first ? ordered.indexOf(first) + 1 : 0;

        const mix = new Map<string, number>();
        let earliest = Infinity;
        let latest = -Infinity;
        const weekdays = new Array(7).fill(0);
        for (const p of members) {
            mix.set(p.group, (mix.get(p.group) ?? 0) + 1);
            const t = p.date ? Date.parse(p.date) : NaN;
            if (!Number.isNaN(t)) {
                if (t < earliest) earliest = t;
                if (t > latest) latest = t;
                weekdays[new Date(t).getDay()]++;
            }
        }
        const heaviest = weekdays.some((n) => n > 0) ? WEEKDAYS[weekdays.indexOf(Math.max(...weekdays))] : null;

        return {
            phrase,
            rank,
            clusterCount: sizes.size,
            count: members.length,
            share: members.length / dataPoints.length,
            mix: Array.from(mix.entries()).sort((a, b) => b[1] - a[1]).map(([platform, n]) => ({ platform, n, pct: n / members.length })),
            range: Number.isFinite(earliest) && Number.isFinite(latest) ? `${monthYear(earliest)} → ${monthYear(latest)}` : null,
            heaviest,
        };
    }, [dataPoints, selectedGroups, colorByField, byPlatform, useClustering, useClusterTopic]);

    // The point-selection panel owns the right edge when it is open.
    if (!stats || selectionPanelOpen) return null;

    return (
        <aside
            className={styles.inspector}
            data-mirror-inspector
            // Below the summary panel, like the point panel.
            style={{ top: SUMMARY_TOP + summaryHeight + GAP_BELOW_SUMMARY }}
        >
            <div className={styles.head}>
                <span className="am-mono">{byPlatform ? 'platform' : 'cluster'}</span>
                {stats.rank > 0 && (
                    <span className="am-mono">
                        {String(stats.rank).padStart(2, '0')} of {stats.clusterCount}
                    </span>
                )}
            </div>
            <h3 className={`am-serif ${styles.phrase}`}>{stats.phrase}</h3>
            <div className={styles.count}>
                {stats.count.toLocaleString()} videos · {Math.round(stats.share * 100)}% of everything you&rsquo;ve watched
            </div>
            {/* The split bar says nothing when the selection IS one platform. */}
            {!byPlatform && (
                <div className={styles.bar}>
                    {stats.mix.map((m) => (
                        <span
                            key={m.platform}
                            style={{ width: `${m.pct * 100}%`, background: PLATFORM_GROUP_COLORS[m.platform] ?? 'var(--am-fog-3)' }}
                        />
                    ))}
                </div>
            )}
            <div className={styles.mix}>
                {stats.mix.map((m) => (
                    <span key={m.platform} className={styles.mixItem}>
                        <i style={{ background: PLATFORM_GROUP_COLORS[m.platform] ?? 'var(--am-fog-3)' }} />
                        {m.platform} {Math.round(m.pct * 100)}%
                    </span>
                ))}
            </div>
            {(stats.range || stats.heaviest) && (
                <div className={styles.meta}>
                    {stats.range}
                    {stats.range && stats.heaviest ? ' · ' : ''}
                    {stats.heaviest ? `heaviest ${stats.heaviest}` : ''}
                </div>
            )}
        </aside>
    );
}
