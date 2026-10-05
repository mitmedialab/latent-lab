import React, { useMemo } from 'react';
import { CgCloseO } from 'react-icons/cg';
import { FiCheckCircle, FiRefreshCw } from 'react-icons/fi';

import styles from './TopNav.module.css';

import Dataset from '@/types/Dataset';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { DatasetProgress } from '@/hooks/useDatasetUpdates';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { dateRangeLabel, stripBrandPrefix } from '@/lib/brand/mirror/format';

// Algorithmic Mirror (ADR-074): the handoff's top bar reads
// `Algorithmic Mirror / your map · 18,204 videos · mar 2019 → sep 2026`.
// The crumb names the brand once, so the "Algorithmic Mirror: " the server
// prefixes to every dataset name on that deployment is dropped for display,
// and the count line is a mono readout over the loaded points. Other brands
// render exactly what they did.
const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';

interface TopNavProps {
    selectedDataset: Dataset;
    allDatasets: Dataset[];
    selectedDatasets: number[];
    setSelectedDatasets: React.Dispatch<React.SetStateAction<number[]>>;
    addDatasets: (datasetIds: number[]) => void;
    loadingNewDatasets: boolean;
    syncStatus?: 'synced' | 'processing';
    processingProgress?: DatasetProgress | null;
    // Progressive-load state: total point count (from /data/bounds) and
    // whether the stream is still running. Drives the loading spinner and
    // the per-dataset load progress bar under the Items count.
    streamTotal?: number;
    isStreaming?: boolean;
}

const TopNav = ({
    selectedDataset,
    allDatasets,
    selectedDatasets,
    setSelectedDatasets,
    addDatasets,
    loadingNewDatasets,
    syncStatus,
    processingProgress,
    streamTotal = 0,
    isStreaming = false,
}: TopNavProps) => {
    const { dataPoints } = useVisualizationDataStore();

    const loadedCount = dataPoints.length;
    const showLoadProgress = isStreaming && streamTotal > 0;
    const loadPercent = showLoadProgress
        ? Math.min(100, Math.round((loadedCount / streamTotal) * 100))
        : 100;

    // Mirror only: the watched range over the loaded points, computed once
    // the stream has settled (a chunk-by-chunk recompute over a large
    // dataset would buy nothing the final pass does not).
    const mirrorRange = useMemo(
        () => (IS_MIRROR && !isStreaming ? dateRangeLabel(dataPoints) : null),
        [dataPoints, isStreaming]
    );
    const displayName = IS_MIRROR
        ? stripBrandPrefix(selectedDataset.name, ACTIVE_BRAND.displayName)
        : selectedDataset.name;
    const countLine = IS_MIRROR
        ? `${
              showLoadProgress
                  ? `${loadedCount.toLocaleString()} of ${streamTotal.toLocaleString()}`
                  : loadedCount.toLocaleString()
          } videos${mirrorRange ? ` · ${mirrorRange}` : ''}`
        : showLoadProgress
          ? `Items: ${loadedCount.toLocaleString()} / ${streamTotal.toLocaleString()}`
          : `Items: ${dataPoints.length.toLocaleString()}`;

    const handleOnChange = (datasetId: number) => {
        if (loadingNewDatasets) return;
        let newSelectedDatasets = [];
        if (selectedDatasets.includes(datasetId)) {
            newSelectedDatasets = selectedDatasets.filter(
                (id) => id !== datasetId
            );
        } else {
            newSelectedDatasets = [...selectedDatasets, datasetId];
        }
        setSelectedDatasets(newSelectedDatasets);
        addDatasets(newSelectedDatasets);
    };

    return (
        <div className={styles.topLeftNavContainer}>
            <div className={styles.contentContainer} data-fs-surface="topnav">
                {/* Left: Dataset name and points */}
                <div className={styles.datasetSectionContainer}>
                    <div className={styles.datasetTypeContainer}>
                        {IS_MIRROR && (
                            <>
                                <span className={styles.crumbBrand}>
                                    {ACTIVE_BRAND.displayName}
                                </span>
                                <span className={styles.crumbSep} aria-hidden="true">
                                    /
                                </span>
                            </>
                        )}
                        <div className={styles.datasetTypeItemText}>
                            {displayName}
                        </div>
                    </div>
                    <div className={styles.pointsCount}>{countLine}</div>
                    {showLoadProgress && (
                        <div
                            className={styles.loadProgressBarContainer}
                            role="progressbar"
                            aria-valuemin={0}
                            aria-valuemax={100}
                            aria-valuenow={loadPercent}
                            aria-label="Dataset load progress"
                        >
                            <div className={styles.progressBar}>
                                <div
                                    className={styles.progressFill}
                                    style={{ width: `${loadPercent}%` }}
                                />
                            </div>
                        </div>
                    )}
                </div>

                {/* Divider + Sync status on the right. While points are still
                    streaming in, the synced checkmark becomes the spinner with
                    a "loading" caption; a server-side reprocess (syncStatus
                    "processing") keeps its richer step progress display. */}
                {syncStatus && (
                    <>
                        <div className={styles.divider} />
                        <div className={styles.syncSection}>
                            <span
                                className={`${styles.syncIcon} ${
                                    syncStatus === 'processing' || showLoadProgress
                                        ? styles.syncIconProcessing
                                        : styles.syncIconSynced
                                }`}
                                title={
                                    syncStatus === 'processing'
                                        ? processingProgress
                                            ? `Syncing: ${processingProgress.message} (${processingProgress.step}/${processingProgress.total_steps})`
                                            : 'Syncing new files...'
                                        : showLoadProgress
                                            ? `Loading points… ${loadPercent}%`
                                            : 'Dataset is up to date'
                                }
                            >
                                {syncStatus === 'processing' || showLoadProgress ? (
                                    <FiRefreshCw />
                                ) : (
                                    <FiCheckCircle />
                                )}
                            </span>
                            {syncStatus !== 'processing' && showLoadProgress && (
                                <div className={styles.loadingCaption}>loading</div>
                            )}
                            {syncStatus === 'processing' && processingProgress && (
                                <div className={styles.progressContainer}>
                                    <div className={styles.progressBar}>
                                        <div
                                            className={styles.progressFill}
                                            style={{ width: `${processingProgress.progress}%` }}
                                        />
                                    </div>
                                    <div className={styles.progressText}>
                                        {processingProgress.message} ({processingProgress.step}/{processingProgress.total_steps})
                                    </div>
                                </div>
                            )}
                        </div>
                    </>
                )}
            </div>
        </div>
    );
};

export default TopNav;
