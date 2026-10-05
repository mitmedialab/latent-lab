import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { toolbarPanelStyles } from '../ToolbarPanel';
import styles from './ComparativeDatasetPanel.module.css';

import { useConvergence } from '@/hooks/useConvergence';
import {
    ConvergenceItem,
    ConvergenceRegion,
    ConvergenceRegionStats,
} from '@/types/Convergence';
import api, { ApiError } from '@/lib/api';
import {
    useVisualizationConfigStore,
    ConvergenceMode,
} from '@/stores/useVisualizationConfigStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';

interface ConvergenceLensSectionProps {
    primaryDatasetId: number;
    primaryDatasetName: string;
    overlayDatasetIds: number[];
    overlayDatasetName: string;
}

// Pull the FastAPI `detail` string out of an ApiError message like
// `API error (422): {"detail": "Embedding models differ: …"}` so the
// model-mismatch guidance reads as a sentence, not raw JSON.
function errorDetail(error: ApiError | null): string | null {
    if (!error) return null;
    const raw = error.message || '';
    const jsonStart = raw.indexOf('{');
    if (jsonStart >= 0) {
        try {
            const parsed = JSON.parse(raw.slice(jsonStart));
            if (typeof parsed?.detail === 'string') return parsed.detail;
        } catch {
            // fall through to the raw message
        }
    }
    return raw || 'Failed to compute the convergence field.';
}

// Compact stat formatting (addendum A5): $1.2B / $340M for currency-style
// *_usd fields; the flagship value_usd field is an LLM estimate, so it is
// always suffixed "est.".
function formatStatValue(field: string, value: number): string {
    const compact = (v: number): string => {
        const abs = Math.abs(v);
        if (abs >= 1e12) return `${(v / 1e12).toFixed(1)}T`;
        if (abs >= 1e9) return `${(v / 1e9).toFixed(1)}B`;
        if (abs >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
        if (abs >= 1e3) return `${(v / 1e3).toFixed(1)}k`;
        return `${Math.round(v * 100) / 100}`;
    };
    const usd = field.toLowerCase().endsWith('usd');
    let out = `${usd ? '$' : ''}${compact(value)}`;
    if (field === 'value_usd') out += ' est.';
    return out;
}

// Region stat badges from the generic median_*/total_* stat keys.
function statBadges(stats?: ConvergenceRegionStats): string[] {
    if (!stats) return [];
    const badges: string[] = [];
    for (const [key, value] of Object.entries(stats)) {
        if (key === 'count' || typeof value !== 'number') continue;
        const sep = key.indexOf('_');
        if (sep < 0) continue;
        const kind = key.slice(0, sep);
        const field = key.slice(sep + 1);
        if (kind === 'total') {
            badges.push(`${formatStatValue(field, value)} ${field}`);
        } else if (kind === 'median') {
            badges.push(`median ${field} ${Math.round(value * 10) / 10}`);
        }
    }
    return badges;
}

interface MetadataField {
    name: string;
    is_numeric?: boolean;
}

// Numeric metadata fields of a dataset (drives the Weight-by dropdowns).
function useNumericFields(datasetId: number): string[] {
    const { data } = useQuery({
        queryKey: ['convergenceNumericFields', datasetId],
        // Names only — the summary view skips every value.
        queryFn: () =>
            api.get<MetadataField[]>(`/dataset/${datasetId}/metadata`, {
                params: { fields: 'summary' },
            }),
        staleTime: 10 * 60 * 1000,
        retry: 1,
    });
    return (data ?? [])
        .filter((f) => f.is_numeric)
        .map((f) => f.name)
        .sort();
}

/**
 * Convergence Lens controls (Convergence Lens spec §4.3 + addendum A5):
 * toggle, mode select, opacity slider, per-dataset Weight-by dropdowns with
 * the Opportunity-mode preset, and the ranked region list with score bars,
 * value/readiness stats, and representative items from both datasets.
 * Rendered by ComparativeDatasetPanel only when exactly two datasets are
 * displayed.
 */
const ConvergenceLensSection = ({
    primaryDatasetId,
    primaryDatasetName,
    overlayDatasetIds,
    overlayDatasetName,
}: ConvergenceLensSectionProps) => {
    const convergenceVisible = useVisualizationConfigStore(
        (s) => s.convergenceVisible
    );
    const convergenceMode = useVisualizationConfigStore(
        (s) => s.convergenceMode
    );
    const convergenceOpacity = useVisualizationConfigStore(
        (s) => s.convergenceOpacity
    );
    const weightFieldA = useVisualizationConfigStore(
        (s) => s.convergenceWeightFieldA
    );
    const weightFieldB = useVisualizationConfigStore(
        (s) => s.convergenceWeightFieldB
    );
    const opportunityMode = useVisualizationConfigStore(
        (s) => s.convergenceOpportunityMode
    );
    const setConvergenceVisible = useVisualizationConfigStore(
        (s) => s.setConvergenceVisible
    );
    const setConvergenceMode = useVisualizationConfigStore(
        (s) => s.setConvergenceMode
    );
    const setConvergenceOpacity = useVisualizationConfigStore(
        (s) => s.setConvergenceOpacity
    );
    const setWeightFieldA = useVisualizationConfigStore(
        (s) => s.setConvergenceWeightFieldA
    );
    const setWeightFieldB = useVisualizationConfigStore(
        (s) => s.setConvergenceWeightFieldB
    );
    const setOpportunityMode = useVisualizationConfigStore(
        (s) => s.setConvergenceOpportunityMode
    );
    const setFocusObjectId = useSearchQAStore((s) => s.setFocusObjectId);

    const [expandedRegionId, setExpandedRegionId] = useState<number | null>(
        null
    );

    const { convergence, isLoading, error } = useConvergence(
        primaryDatasetId,
        overlayDatasetIds
    );
    const numericFieldsA = useNumericFields(primaryDatasetId);
    const numericFieldsB = useNumericFields(overlayDatasetIds[0]);

    // Clicking a representative item behaves exactly like clicking a chat
    // citation: fly to the point and open its details panel.
    const handleItemClick = (item: ConvergenceItem) => {
        setFocusObjectId(item.object_id);
    };

    const renderItems = (label: string, items: ConvergenceItem[]) => (
        <div className={styles.convergenceItemsGroup}>
            <div className={styles.convergenceItemsLabel}>{label}</div>
            {items.length === 0 ? (
                <div className={styles.convergenceItemsEmpty}>
                    No nearby items
                </div>
            ) : (
                items.map((item) => (
                    <div
                        key={item.object_id}
                        className={styles.convergenceItem}
                        onClick={() => handleItemClick(item)}
                        title={item.title ?? undefined}
                    >
                        {item.title || `Item ${item.object_id}`}
                    </div>
                ))
            )}
        </div>
    );

    const renderWeightSelect = (
        label: string,
        fields: string[],
        value: string | null,
        onChange: (field: string | null) => void
    ) => (
        <div className={styles.convergenceControlRow}>
            <span
                className={styles.convergenceControlLabel}
                title={`Weight ${label}'s density by a numeric metadata field`}
            >
                {label}
            </span>
            <select
                className={toolbarPanelStyles.dropdownSelector}
                value={value ?? ''}
                disabled={opportunityMode}
                onChange={(e) => onChange(e.target.value || null)}
            >
                <option value="">Unweighted</option>
                {fields.map((field) => (
                    <option key={field} value={field}>
                        {field}
                    </option>
                ))}
            </select>
        </div>
    );

    const renderRegion = (region: ConvergenceRegion) => {
        const expanded = expandedRegionId === region.id;
        const badges = [
            ...statBadges(region.stats_b),
            ...statBadges(region.stats_a),
        ];
        return (
            <div key={region.id} className={styles.convergenceRegion}>
                <div
                    className={styles.convergenceRegionHeader}
                    onClick={() =>
                        setExpandedRegionId(expanded ? null : region.id)
                    }
                >
                    <div className={styles.convergenceRegionLabel}>
                        {region.id}. {region.label}
                    </div>
                    <div className={styles.convergenceScoreTrack}>
                        <div
                            className={styles.convergenceScoreFill}
                            style={{
                                width: `${Math.round(
                                    Math.max(0, Math.min(1, region.score)) *
                                        100
                                )}%`,
                            }}
                        />
                    </div>
                    {badges.length > 0 && (
                        <div className={styles.convergenceStatsRow}>
                            {badges.map((badge) => (
                                <span
                                    key={badge}
                                    className={styles.convergenceStatBadge}
                                    title="Aggregates over this region's points; value figures are model-generated estimates"
                                >
                                    {badge}
                                </span>
                            ))}
                        </div>
                    )}
                </div>
                {expanded && (
                    <div className={styles.convergenceRegionBody}>
                        {region.synthesis && (
                            <div className={styles.convergenceSynthesis}>
                                {region.synthesis}
                            </div>
                        )}
                        {renderItems(primaryDatasetName, region.items_a)}
                        {renderItems(overlayDatasetName, region.items_b)}
                    </div>
                )}
            </div>
        );
    };

    return (
        <>
            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>
                    Convergence Lens
                </div>
                <label className={styles.convergenceToggleRow}>
                    <input
                        type="checkbox"
                        checked={convergenceVisible}
                        onChange={(e) =>
                            setConvergenceVisible(e.target.checked)
                        }
                    />
                    Highlight convergent regions
                </label>
                {convergenceVisible && (
                    <>
                        <div className={styles.convergenceControlRow}>
                            <span className={styles.convergenceControlLabel}>
                                Mode
                            </span>
                            <select
                                className={toolbarPanelStyles.dropdownSelector}
                                value={convergenceMode}
                                onChange={(e) =>
                                    setConvergenceMode(
                                        e.target.value as ConvergenceMode
                                    )
                                }
                            >
                                <option value="convergence">
                                    Convergence
                                </option>
                                <option value="gap">Gap (white space)</option>
                            </select>
                        </div>
                        <div className={styles.convergenceControlRow}>
                            <span className={styles.convergenceControlLabel}>
                                Opacity
                            </span>
                            <input
                                type="range"
                                min={0.05}
                                max={1}
                                step={0.05}
                                value={convergenceOpacity}
                                onChange={(e) =>
                                    setConvergenceOpacity(
                                        parseFloat(e.target.value)
                                    )
                                }
                                className={styles.convergenceOpacitySlider}
                            />
                        </div>
                        {/* Weight by (addendum A5): value/readiness weighting */}
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Weight by
                        </div>
                        <label
                            className={styles.convergenceToggleRow}
                            title="Weight the overlay by its value-at-stake field and the primary by a mid-readiness sweet spot, then rank regions by value × readiness (fields are detected; missing ones fall back with a note)"
                        >
                            <input
                                type="checkbox"
                                checked={opportunityMode}
                                onChange={(e) =>
                                    setOpportunityMode(e.target.checked)
                                }
                            />
                            Opportunity mode
                        </label>
                        {renderWeightSelect(
                            primaryDatasetName,
                            numericFieldsA,
                            weightFieldA,
                            setWeightFieldA
                        )}
                        {renderWeightSelect(
                            overlayDatasetName,
                            numericFieldsB,
                            weightFieldB,
                            setWeightFieldB
                        )}
                        {(convergence?.warnings?.length ?? 0) > 0 && (
                            <div className={styles.convergenceWarnings}>
                                {convergence!.warnings!.map((warning) => (
                                    <div key={warning}>{warning}</div>
                                ))}
                            </div>
                        )}
                        {isLoading && (
                            <span className={toolbarPanelStyles.loadingText}>
                                Computing convergence…
                            </span>
                        )}
                        {!isLoading && error && (
                            <div className={styles.convergenceError}>
                                {errorDetail(error)}
                            </div>
                        )}
                        {!isLoading &&
                            !error &&
                            convergence &&
                            (convergence.regions.length === 0 ? (
                                <div className={styles.convergenceItemsEmpty}>
                                    No {convergenceMode === 'gap' ? 'gap' : 'convergent'}{' '}
                                    regions found for this pair.
                                </div>
                            ) : (
                                <div className={styles.convergenceRegionList}>
                                    {convergence.regions.map(renderRegion)}
                                </div>
                            ))}
                    </>
                )}
            </div>
            <div className={toolbarPanelStyles.divisor}></div>
        </>
    );
};

export default ConvergenceLensSection;
