import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { FaGear } from "react-icons/fa6";
import { FaCircleInfo } from "react-icons/fa6";
import { Tooltip } from '@mui/material';
import Data from '@/types/Data';
import Topic from '@/types/Topic';
import Dataset from '@/types/Dataset';
import { DatasetSettings, LiveSourceInfo } from '@/types/Dataset';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationConfigStore, ContourRenderMode, ClusteringViewMethod, LabellingMethod, THUMBNAIL_FILL_MIN, THUMBNAIL_FILL_MAX } from '@/stores/useVisualizationConfigStore';
import { labellingToggleAvailable } from './labellingToggle';
import { useThemeStore } from '@/stores/useThemeStore';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { useDatasetUpdates } from '@/hooks/useDatasetUpdates';
import { useKioskLockdown } from '@/hooks/useKioskLockdown';
import { useIsDatasetOwner } from '@/hooks/useIsDatasetOwner';
import { BASE_URL } from '@/constants';
import {
    BUILT_IN_COLOR_BY_FIELD,
    buildDefaultColorByOptions,
    ColorByMetadataField,
} from '@/utils/colorBy';
import ToolbarPanel, { toolbarPanelStyles } from '../ToolbarPanel';
import DatasetDetails from './DatasetDetails';
import { isMailCardDataset } from '../Visualization/utils/mailCards';
import { isThreadDataset } from '../Visualization/utils/threadLines';
import styles from './Settings.module.css';

interface SettingsProps {
    dataset: Dataset;
    data: Array<Data>;
    setData: (data: Array<Data>) => void;
    colorSchemes: Record<string, (t: number) => string>;
    // The legend's colour-by field list (ADR-079): what the owner may pick
    // as the dataset's default colouring.
    metadata?: ColorByMetadataField[];
    // The dataset's topics, tagged by producer: the Labelling Method
    // toggle is offered only when both producers have labels.
    topics?: Topic[];
}

const Settings = ({ dataset, data, setData, colorSchemes, metadata, topics }: SettingsProps) => {
    // UI Panel store
    const { settingsSelected } = useUIPanelStore();

    // Kiosk visitors must not touch dataset-source or perf knobs.
    const kioskLocked = useKioskLockdown();

    // ADR-079: only the owner persists dataset-wide viewing defaults.
    const { isOwner } = useIsDatasetOwner(dataset);

    // Visualization Config store
    const {
        displayMode,
        selectedPalette,
        setSelectedPalette,
        forceThumbnailsVisible,
        clusteringViewMethod,
        setClusteringViewMethod,
        useClusterTopic,
        setUseClusterTopic,
        useClustering,
        setUseClustering,
        enableTopicSelection,
        setEnableTopicSelection,
        labellingMethod,
        setLabellingMethod,
        toggleThumbnailsVisible,
        contourRenderMode,
        setContourRenderMode,
        contourRenderInterval,
        setContourRenderInterval,
        autoSummarization,
        setAutoSummarization,
        snapToGrid,
        toggleSnapToGrid,
        thumbnailFill,
        setThumbnailFill,
        setColorByField,
    } = useVisualizationConfigStore();

    // Theme store
    const { theme, setTheme } = useThemeStore();

    // Live folder settings
    const mailCards = isMailCardDataset(dataset);
    const threadDataset = isThreadDataset(dataset);
    const showThreads = useVisualizationConfigStore((s) => s.showThreads);
    const setShowThreads = useVisualizationConfigStore((s) => s.setShowThreads);
    const isLiveFolder = dataset.data_type === 'live_folder';
    const isFolder = dataset.data_type === 'folder';
    const isUrlSource = isLiveFolder && !!dataset.source_type;
    const [datasetSettings, setDatasetSettings] = useState<DatasetSettings>({});
    // Free-text frontmatter date key — edited locally, persisted on blur so
    // we don't PATCH on every keystroke (ADR-064).
    const [dateKeyInput, setDateKeyInput] = useState('');
    const [isRerunning, setIsRerunning] = useState(false);
    const [isReprocessing, setIsReprocessing] = useState(false);
    const { rerunUMAP } = useDatasetUpdates({ datasetId: dataset.id });

    // Live URL source management (ADR-052).
    const [sourceInfo, setSourceInfo] = useState<LiveSourceInfo | null>(null);
    const [sourceError, setSourceError] = useState<string | null>(null);
    const [isSyncing, setIsSyncing] = useState(false);
    const [syncFeedback, setSyncFeedback] = useState<string | null>(null);
    const [editOpen, setEditOpen] = useState(false);
    const [editRef, setEditRef] = useState('');
    const [editInterval, setEditInterval] = useState<number>(300);
    // Write-only token field. The server never returns the value, so this
    // is empty unless the user is replacing the token. `null` means "no
    // change"; `''` means "clear the token"; anything else is a new token.
    const [editAuthToken, setEditAuthToken] = useState<string | null>(null);
    // ADR-059: pause toggle + extension exclusion textarea in the edit drawer.
    // editPaused is loaded from sourceInfo on reload. excludeExtensionsRaw is
    // the textarea contents (one per line); parsed + canonicalized server-side.
    const [editPaused, setEditPaused] = useState(false);
    const [excludeExtensionsRaw, setExcludeExtensionsRaw] = useState('');
    const [editSaving, setEditSaving] = useState(false);
    const [rotating, setRotating] = useState(false);
    const [rotatedSecret, setRotatedSecret] = useState<string | null>(null);

    useEffect(() => {
        // Loaded for all datasets: besides the live-folder toggle, the
        // Cluster Detail + Article Dates sections below read/write these
        // per-dataset settings for plain folder uploads too.
        fetch(`${BASE_URL}/dataset/${dataset.id}/settings`, { credentials: 'include' })
            .then(res => res.json())
            .then(data => {
                const s = data.settings || {};
                setDatasetSettings(s);
                setDateKeyInput(s.date_frontmatter_key ?? '');
            })
            .catch(() => {});
    }, [dataset.id]);

    const reloadSourceInfo = useCallback(async () => {
        if (!isUrlSource) return;
        try {
            const r = await fetch(`${BASE_URL}/dataset/${dataset.id}/source`, {
                credentials: 'include',
            });
            if (!r.ok) {
                setSourceError(`Failed to load source info (HTTP ${r.status})`);
                return;
            }
            const data = (await r.json()) as LiveSourceInfo;
            setSourceInfo(data);
            setSourceError(null);
            setEditRef(data.source_ref || '');
            setEditInterval(data.sync_interval_seconds || 300);
            setEditAuthToken(null);
            setEditPaused(Boolean(data.sync_paused));
            setExcludeExtensionsRaw((data.exclude_extensions || []).join('\n'));
        } catch (e) {
            setSourceError(e instanceof Error ? e.message : 'Failed to load source info');
        }
    }, [dataset.id, isUrlSource]);

    useEffect(() => {
        reloadSourceInfo();
    }, [reloadSourceInfo]);

    // Determine which clustering methods are available for this dataset
    const dsSettings = dataset.settings || {};
    const hasHdbscan = (dsSettings.clustering_methods || []).includes('hdbscan')
        || data.some(d => d.hdbscan_cluster != null);
    const hasKmeans = (dsSettings.clustering_methods || []).includes('kmeans')
        || data.some(d => d.cluster != null);
    // Both producers must have labels for the Top-Down / Bottom-Up toggle
    // to mean anything: a single-producer dataset viewed in the other mode
    // falls back to the same labels, re-sized.
    const hasBottomUpTopics = labellingToggleAvailable(topics, dsSettings, data);

    const handleToggleRerunUmap = useCallback(async () => {
        const newValue = !datasetSettings.rerun_umap_on_new_files;
        const updated = { ...datasetSettings, rerun_umap_on_new_files: newValue };
        setDatasetSettings(updated);
        try {
            await fetch(`${BASE_URL}/dataset/${dataset.id}/settings`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ rerun_umap_on_new_files: newValue }),
            });
        } catch {}
    }, [dataset.id, datasetSettings]);

    const handleRerunUMAP = useCallback(() => {
        setIsRerunning(true);
        rerunUMAP();
        setTimeout(() => setIsRerunning(false), 60000);
    }, [rerunUMAP]);

    // Merge a partial settings patch into dataset.settings. Used by the
    // Cluster Detail + Article Dates controls; changes take effect on the
    // next Reprocess.
    const patchDatasetSettings = useCallback(async (partial: Partial<DatasetSettings>) => {
        setDatasetSettings((prev) => ({ ...prev, ...partial }));
        try {
            await fetch(`${BASE_URL}/dataset/${dataset.id}/settings`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify(partial),
            });
        } catch (e) {
            console.error('Failed to save dataset settings:', e);
        }
    }, [dataset.id]);

    const handleDateKeyBlur = useCallback(() => {
        const next = dateKeyInput.trim();
        if (next === (datasetSettings.date_frontmatter_key ?? '')) return;
        patchDatasetSettings({ date_frontmatter_key: next });
    }, [dateKeyInput, datasetSettings.date_frontmatter_key, patchDatasetSettings]);

    const handleReprocess = useCallback(async () => {
        setIsReprocessing(true);
        try {
            await fetch(`${BASE_URL}/dataset/${dataset.id}/reprocess`, {
                method: 'POST',
                credentials: 'include',
            });
        } catch (e) {
            console.error('Failed to trigger reprocessing:', e);
        }
        setTimeout(() => setIsReprocessing(false), 60000);
    }, [dataset.id]);

    const handleSyncNow = useCallback(async () => {
        setIsSyncing(true);
        setSyncFeedback(null);
        try {
            const r = await fetch(`${BASE_URL}/dataset/${dataset.id}/sync-now`, {
                method: 'POST',
                credentials: 'include',
            });
            if (!r.ok) {
                const err = await r.json().catch(() => ({}));
                setSyncFeedback(`Failed: ${err.detail || r.statusText}`);
            } else {
                const data = await r.json();
                setSyncFeedback(
                    data.dispatched
                        ? 'Queued — the next sync tick (~2s) will run.'
                        : 'Queued, but the processor was unreachable. The next poll will pick it up.',
                );
                // Refresh metadata shortly so last_synced_* repopulates.
                setTimeout(() => reloadSourceInfo(), 4000);
            }
        } catch (e) {
            setSyncFeedback(e instanceof Error ? e.message : 'Sync request failed');
        } finally {
            setIsSyncing(false);
        }
    }, [dataset.id, reloadSourceInfo]);

    const handleSaveEdits = useCallback(async () => {
        if (!sourceInfo) return;
        const body: Record<string, unknown> = {};
        if (editRef.trim() && editRef.trim() !== (sourceInfo.source_ref || '')) {
            body.source_ref = editRef.trim();
        }
        if (editInterval !== sourceInfo.sync_interval_seconds) {
            body.sync_interval_seconds = editInterval;
        }
        if (editAuthToken !== null) {
            // Empty string clears the stored token; any other value
            // re-encrypts and replaces it. `null` means the user didn't
            // touch the field, so we omit the key entirely.
            body.auth_token = editAuthToken;
        }
        // ADR-059: pause toggle.
        if (editPaused !== Boolean(sourceInfo.sync_paused)) {
            body.sync_paused = editPaused;
        }
        // ADR-059: exclude_extensions. Compare parsed-raw to server-canonical
        // form. Sending [] explicitly clears; omitting leaves untouched.
        const parsedExts = excludeExtensionsRaw
            .split(/[\n,]/)
            .map((x) => x.trim())
            .filter(Boolean);
        const currentExts = sourceInfo.exclude_extensions || [];
        // Cheap structural comparison: both lists are canonical-sorted on the
        // server side, but parsedExts is whatever the user typed (possibly
        // not canonical). We send if either: lengths differ, or any visible
        // difference. Server will re-canonicalize.
        const extsChanged =
            parsedExts.length !== currentExts.length ||
            parsedExts.some((v, i) => v.toLowerCase() !== (currentExts[i] || '').toLowerCase());
        if (extsChanged) {
            body.exclude_extensions = parsedExts;
        }
        if (Object.keys(body).length === 0) {
            setEditOpen(false);
            return;
        }
        setEditSaving(true);
        try {
            const r = await fetch(`${BASE_URL}/dataset/${dataset.id}/source`, {
                method: 'PATCH',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            if (!r.ok) {
                const err = await r.json().catch(() => ({}));
                setSourceError(`Save failed: ${err.detail || r.statusText}`);
            } else {
                setEditOpen(false);
                await reloadSourceInfo();
                const data = await r.json().catch(() => ({}));
                if (data?.resync_enqueued) {
                    setSyncFeedback('Ref changed — resync enqueued.');
                }
            }
        } catch (e) {
            setSourceError(e instanceof Error ? e.message : 'Save failed');
        } finally {
            setEditSaving(false);
        }
    }, [
        dataset.id,
        editRef,
        editInterval,
        editAuthToken,
        editPaused,
        excludeExtensionsRaw,
        sourceInfo,
        reloadSourceInfo,
    ]);

    const handleRotateSecret = useCallback(async () => {
        if (!confirm('Rotate the webhook secret? The old secret stops verifying immediately — you will need to paste the new value into the source\'s webhook config before the next push.')) {
            return;
        }
        setRotating(true);
        try {
            const r = await fetch(
                `${BASE_URL}/dataset/${dataset.id}/source/rotate-webhook-secret`,
                { method: 'POST', credentials: 'include' },
            );
            if (!r.ok) {
                const err = await r.json().catch(() => ({}));
                setSourceError(`Rotation failed: ${err.detail || r.statusText}`);
            } else {
                const data = await r.json();
                setRotatedSecret(data.webhook_secret);
            }
        } catch (e) {
            setSourceError(e instanceof Error ? e.message : 'Rotation failed');
        } finally {
            setRotating(false);
        }
    }, [dataset.id]);

    const handleToggleThumbnails = () => {
        toggleThumbnailsVisible();
    };

    // ADR-079: the Dataset Details card reads the record's (redacted,
    // public) settings under the owner's live copy from GET /settings, so
    // an owner's edits in this panel show up in the card at once and a
    // non-owner (whose GET /settings is refused) still sees the record.
    const detailSettings = useMemo<DatasetSettings>(
        () => ({ ...(dataset.settings || {}), ...datasetSettings }),
        [dataset.settings, datasetSettings]
    );

    // ADR-079: what the owner may set as the colouring everyone opens on.
    const defaultColorByOptions = useMemo(
        () => buildDefaultColorByOptions(metadata),
        [metadata]
    );
    const savedDefaultColorBy =
        (detailSettings.default_color_by ?? '').trim() || BUILT_IN_COLOR_BY_FIELD;
    // A saved column the metadata list no longer carries is still shown,
    // so the owner can see (and change) what is on the record.
    const defaultColorByValue = defaultColorByOptions.some(
        (o) => o.value === savedDefaultColorBy
    )
        ? savedDefaultColorBy
        : '';
    const handleDefaultColorByChange = useCallback(
        (e: React.ChangeEvent<HTMLSelectElement>) => {
            const value = e.target.value;
            if (!value) return;
            const option = defaultColorByOptions.find((o) => o.value === value);
            // The built-in default is stored as null (= "unset"), so a
            // later change of the built-in follows the deployment.
            patchDatasetSettings({
                default_color_by: value === BUILT_IN_COLOR_BY_FIELD ? null : value,
            });
            // The owner sees the effect right away, as their own choice.
            setColorByField(value, option?.type ?? null);
        },
        [defaultColorByOptions, patchDatasetSettings, setColorByField]
    );

    return (
        <ToolbarPanel
            isOpen={settingsSelected}
            title="Settings"
            icon={<FaGear size={20} />}


            description="Customize visualization options including display mode, clustering method, color palette, and thumbnail visibility. Select a display mode and click Apply to update the view."
        >
            {/* ADR-079: how this map was made — every processing choice,
                read-only, collapsed until asked for. */}
            <DatasetDetails dataset={dataset} settings={detailSettings} />

            <div className={toolbarPanelStyles.divisor}></div>

            {/* A theme-locked brand (filescape, the light-only glass brand)
                ships one theme; the switch would be a dead control. */}
            {!ACTIVE_BRAND.themeLocked && (
                <>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Appearance
                        </div>
                        <div className={toolbarPanelStyles.toggleContainer}>
                            <label>
                                <input
                                    type="radio"
                                    name="themeMode"
                                    checked={theme === 'dark'}
                                    onChange={() => setTheme('dark')}
                                    style={{ marginLeft: '0px' }}
                                />
                                Dark Mode
                            </label>
                            <label>
                                <input
                                    type="radio"
                                    name="themeMode"
                                    checked={theme === 'light'}
                                    onChange={() => setTheme('light')}
                                    style={{ marginLeft: '0px' }}
                                />
                                Light Mode
                            </label>
                        </div>
                    </div>

                    <div className={toolbarPanelStyles.divisor}></div>
                </>
            )}

            <div className={toolbarPanelStyles.toggleContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>
                    Clustering Method
                </div>
                {hasHdbscan && (
                    <label>
                        <input
                            type="radio"
                            name="clustering"
                            checked={clusteringViewMethod === 'hdbscan'}
                            onChange={() => setClusteringViewMethod('hdbscan')}
                            style={{ marginLeft: '0px' }}
                            disabled={
                                displayMode !== 'Topological Map' &&
                                displayMode !== 'View Sisters'
                            }
                        />
                        HDBSCAN
                    </label>
                )}
                {hasKmeans && (
                    <label>
                        <input
                            type="radio"
                            name="clustering"
                            checked={clusteringViewMethod === 'kmeans'}
                            onChange={() => setClusteringViewMethod('kmeans')}
                            style={{ marginLeft: '0px' }}
                            disabled={
                                displayMode !== 'Topological Map' &&
                                displayMode !== 'View Sisters'
                            }
                        />
                        K-Means
                    </label>
                )}
            </div>

            {/* Recursive sub-clustering knobs (top-down + HDBSCAN). Applied on Reprocess. */}
            {!kioskLocked && hasHdbscan && (
                <>
                    <div className={toolbarPanelStyles.divisor}></div>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Cluster Detail
                            <Tooltip
                                title={
                                    <div style={{ padding: '8px', maxWidth: '280px' }}>
                                        <p style={{ margin: '0 0 8px 0' }}>Controls recursive HDBSCAN sub-clustering (top-down mode). Zooming into a cluster reveals these finer sub-topics.</p>
                                        <p style={{ margin: '0 0 8px 0' }}><strong>Hierarchy depth:</strong> Auto scales with dataset size (~100+ items for 2 levels). Force a depth to sub-divide a smaller dataset.</p>
                                        <p style={{ margin: '0 0 8px 0' }}><strong>Min sub-cluster size:</strong> A cluster must have at least this many items to split. Lower it (e.g. 8) for small datasets.</p>
                                        <p style={{ margin: '0' }}><strong>Selection method:</strong> Leaf yields more, finer clusters than EOM.</p>
                                    </div>
                                }
                                placement="bottom"
                                arrow
                            >
                                <span style={{ marginLeft: '8px', cursor: 'help' }}>
                                    <FaCircleInfo size={14} />
                                </span>
                            </Tooltip>
                        </div>

                        <div className={styles.intervalInputContainer}>
                            <label htmlFor="hierarchyDepth" className={styles.intervalLabel}>
                                Hierarchy depth:
                            </label>
                            <select
                                id="hierarchyDepth"
                                className={toolbarPanelStyles.dropdownSelector}
                                value={String(datasetSettings.topdown_hierarchy_depth ?? 'auto')}
                                onChange={(e) => patchDatasetSettings({ topdown_hierarchy_depth: e.target.value })}
                            >
                                <option value="auto">Auto (by size)</option>
                                {[1, 2, 3, 4].map((d) => (
                                    <option key={d} value={String(d)}>{d}</option>
                                ))}
                            </select>
                        </div>

                        <div className={styles.intervalInputContainer}>
                            <label htmlFor="minSubclusterSize" className={styles.intervalLabel}>
                                Min sub-cluster size:
                            </label>
                            <input
                                type="number"
                                id="minSubclusterSize"
                                className={styles.intervalInput}
                                value={datasetSettings.topdown_min_subcluster_size ?? 20}
                                onChange={(e) => patchDatasetSettings({ topdown_min_subcluster_size: parseInt(e.target.value) || 20 })}
                                min={2}
                                max={200}
                                step={1}
                            />
                        </div>

                        <div className={styles.intervalInputContainer}>
                            <label htmlFor="clusterSelectionMethod" className={styles.intervalLabel}>
                                Selection method:
                            </label>
                            <select
                                id="clusterSelectionMethod"
                                className={toolbarPanelStyles.dropdownSelector}
                                value={datasetSettings.cluster_selection_method ?? 'eom'}
                                onChange={(e) => patchDatasetSettings({ cluster_selection_method: e.target.value })}
                            >
                                <option value="eom">EOM (fewer, larger)</option>
                                <option value="leaf">Leaf (more, finer)</option>
                            </select>
                        </div>

                        <div style={{ fontSize: 12, opacity: 0.7, margin: '4px 0 8px' }}>
                            Changes apply on the next <strong>Reprocess</strong>. Requires top-down topics + HDBSCAN.
                        </div>
                        <div className={styles.buttonRow}>
                            <button
                                onClick={handleReprocess}
                                disabled={isReprocessing}
                                className={styles.rerunButton}
                            >
                                {isReprocessing ? 'Reprocessing...' : 'Reprocess'}
                            </button>
                        </div>
                    </div>
                </>
            )}

            {/* Article dating from YAML frontmatter (ADR-064). Folder / live-folder only. */}
            {!kioskLocked && (isFolder || isLiveFolder) && (
                <>
                    <div className={toolbarPanelStyles.divisor}></div>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Article Dates
                            <Tooltip
                                title={
                                    <div style={{ padding: '8px', maxWidth: '280px' }}>
                                        <p style={{ margin: '0 0 8px 0' }}>Files are dated from their YAML frontmatter automatically — common keys (<code>date</code>, <code>issue_date</code>, …) are tried, falling back to the file&apos;s modification date when none is present.</p>
                                        <p style={{ margin: '0' }}>Leave blank for that automatic behaviour. Enter a specific key like <code>issue_date</code> (or a comma-separated list) to override, or <code>off</code> to always use the file date. Applies on the next Reprocess.</p>
                                    </div>
                                }
                                placement="bottom"
                                arrow
                            >
                                <span style={{ marginLeft: '8px', cursor: 'help' }}>
                                    <FaCircleInfo size={14} />
                                </span>
                            </Tooltip>
                        </div>
                        <div className={styles.intervalInputContainer}>
                            <label htmlFor="dateFrontmatterKey" className={styles.intervalLabel}>
                                Frontmatter date key:
                            </label>
                            <input
                                type="text"
                                id="dateFrontmatterKey"
                                className={styles.intervalInput}
                                value={dateKeyInput}
                                onChange={(e) => setDateKeyInput(e.target.value)}
                                onBlur={handleDateKeyBlur}
                                placeholder="auto"
                                style={{ width: 140 }}
                            />
                        </div>
                        <div style={{ fontSize: 12, opacity: 0.7, margin: '4px 0 8px' }}>
                            Auto-reads dates from YAML frontmatter (blank = auto; a key overrides; <code>off</code> = file date). Applies on the next <strong>Reprocess</strong>.
                        </div>
                        <div className={styles.buttonRow}>
                            <button
                                onClick={handleReprocess}
                                disabled={isReprocessing}
                                className={styles.rerunButton}
                            >
                                {isReprocessing ? 'Reprocessing...' : 'Reprocess'}
                            </button>
                        </div>
                    </div>
                </>
            )}

            {hasBottomUpTopics && (
                <>
                    <div className={toolbarPanelStyles.divisor}></div>
                    <div className={toolbarPanelStyles.toggleContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Labelling Method
                        </div>
                        <label>
                            <input
                                type="radio"
                                name="labellingMethod"
                                checked={labellingMethod === 'top_down'}
                                onChange={() => setLabellingMethod('top_down')}
                                style={{ marginLeft: '0px' }}
                            />
                            Top-Down
                        </label>
                        <label>
                            <input
                                type="radio"
                                name="labellingMethod"
                                checked={labellingMethod === 'bottom_up'}
                                onChange={() => setLabellingMethod('bottom_up')}
                                style={{ marginLeft: '0px' }}
                            />
                            Bottom-Up
                        </label>
                    </div>
                </>
            )}

            <div className={toolbarPanelStyles.divisor}></div>
            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>
                    Map Options
                </div>
                <div className={toolbarPanelStyles.checkboxContainer}>
                    <input
                        type="checkbox"
                        id="enableTopicSelection"
                        name="enableTopicSelection"
                        checked={enableTopicSelection}
                        onChange={() =>
                            setEnableTopicSelection(!enableTopicSelection)
                        }
                    />
                    <label htmlFor="enableTopicSelection">
                        Enable Label Selection
                    </label>
                </div>

                {/* Conversation lines: only a mail landscape has threads. */}
                {threadDataset && (
                <div className={toolbarPanelStyles.checkboxContainer}>
                    <input
                        type="checkbox"
                        id="showThreads"
                        name="showThreads"
                        checked={showThreads}
                        onChange={() => setShowThreads(!showThreads)}
                    />
                    <label htmlFor="showThreads">Show Threads</label>
                </div>
                )}

                {/* A filescape Mail landscape draws a card for each message
                    in view and has no tiles to force (ADR-082 addendum). */}
                {!mailCards && (
                <div className={toolbarPanelStyles.checkboxContainer}>
                    <input
                        type="checkbox"
                        id="enableThumbnails"
                        name="enableThumbnails"
                        checked={forceThumbnailsVisible}
                        onChange={handleToggleThumbnails}
                    />
                    <label htmlFor="enableThumbnails">Show Thumbnails</label>
                </div>
                )}

                <div className={toolbarPanelStyles.checkboxContainer}>
                    <input
                        type="checkbox"
                        id="autoSummarization"
                        name="autoSummarization"
                        checked={autoSummarization}
                        onChange={() => setAutoSummarization(!autoSummarization)}
                    />
                    <label htmlFor="autoSummarization">Enable Auto Summarization</label>
                </div>

                <div className={toolbarPanelStyles.checkboxContainer}>
                    <input
                        type="checkbox"
                        id="snapToGrid"
                        name="snapToGrid"
                        checked={snapToGrid}
                        onChange={toggleSnapToGrid}
                    />
                    <label htmlFor="snapToGrid">
                        Snap to Grid
                    </label>
                    <Tooltip
                        title={
                            <div style={{ padding: '8px', maxWidth: '280px' }}>
                                <p style={{ margin: '0' }}>Repositions all items so none overlap, minimizing movement from original positions. Contours are hidden while active.</p>
                            </div>
                        }
                        placement="bottom"
                        arrow
                    >
                        <span style={{ marginLeft: '6px', cursor: 'help' }}>
                            <FaCircleInfo size={12} />
                        </span>
                    </Tooltip>
                </div>

                {!mailCards && (
                <div className={styles.thumbFillContainer}>
                    <div className={styles.thumbFillLabelRow}>
                        <label htmlFor="thumbnailFill" className={styles.thumbFillLabel}>
                            Thumbnail Size: {Math.round(thumbnailFill * 100)}%
                        </label>
                        <Tooltip
                            title={
                                <div style={{ padding: '8px', maxWidth: '280px' }}>
                                    <p style={{ margin: '0' }}>Controls how much of the space between neighboring items each thumbnail fills. Dial up to grow the images and shrink the black space between them (at 100% neighbors touch); dial down for smaller images and more space. Requires Show Thumbnails.</p>
                                </div>
                            }
                            placement="bottom"
                            arrow
                        >
                            <span style={{ marginLeft: '6px', cursor: 'help' }}>
                                <FaCircleInfo size={12} />
                            </span>
                        </Tooltip>
                    </div>
                    <input
                        type="range"
                        id="thumbnailFill"
                        name="thumbnailFill"
                        className={styles.thumbFillSlider}
                        min={THUMBNAIL_FILL_MIN}
                        max={THUMBNAIL_FILL_MAX}
                        step={0.01}
                        value={thumbnailFill}
                        disabled={!forceThumbnailsVisible}
                        onChange={(e) =>
                            setThumbnailFill(parseFloat(e.target.value))
                        }
                    />
                </div>
                )}
            </div>

            <div className={toolbarPanelStyles.divisor}></div>

            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>
                    Color Palette
                </div>
                <select
                    className={toolbarPanelStyles.dropdownSelector}
                    value={selectedPalette}
                    onChange={(e) => setSelectedPalette(e.target.value)}
                >
                    {Object.keys(colorSchemes).map((name) => (
                        <option key={name} value={name}>
                            {name}
                        </option>
                    ))}
                </select>
            </div>

            {/* ADR-079: the owner's dataset-wide default for the legend's
                "Color by". Persisted; every viewer opens the map on it. */}
            {!kioskLocked && isOwner && (
                <>
                    <div className={toolbarPanelStyles.divisor}></div>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Default Colouring
                            <Tooltip
                                title={
                                    <div style={{ padding: '8px', maxWidth: '280px' }}>
                                        <p style={{ margin: '0 0 8px 0' }}>The legend&apos;s <strong>Color by</strong> field this dataset opens on, for everyone who views it. Viewers can still switch colourings from the legend for their own session.</p>
                                        <p style={{ margin: '0' }}>Cluster is the built-in default. Metadata columns colour discretely or on a gradient depending on whether they are numeric.</p>
                                    </div>
                                }
                                placement="bottom"
                                arrow
                            >
                                <span style={{ marginLeft: '8px', cursor: 'help' }}>
                                    <FaCircleInfo size={14} />
                                </span>
                            </Tooltip>
                        </div>
                        <select
                            className={toolbarPanelStyles.dropdownSelector}
                            aria-label="Default colouring"
                            value={defaultColorByValue}
                            onChange={handleDefaultColorByChange}
                        >
                            {defaultColorByValue === '' && (
                                <option value="" disabled>
                                    {savedDefaultColorBy} (column not in this dataset)
                                </option>
                            )}
                            {defaultColorByOptions.map((o) => (
                                <option key={o.value} value={o.value}>
                                    {o.label}
                                </option>
                            ))}
                        </select>
                        <div className={styles.defaultColorNote}>
                            Saved to this dataset — everyone opens the map coloured this way.
                        </div>
                    </div>
                </>
            )}

            {!kioskLocked && (
            <>
            <div className={toolbarPanelStyles.divisor}></div>

            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>
                    Timeline Contour Rendering
                    <Tooltip
                        title={
                            <div style={{ padding: '8px', maxWidth: '280px' }}>
                                <p style={{ margin: '0 0 8px 0' }}><strong>Throttle:</strong> Updates contours at regular intervals while dragging the timeline slider, providing continuous visual feedback.</p>
                                <p style={{ margin: '0 0 8px 0' }}><strong>Debounce:</strong> Waits until you stop dragging for the specified interval before updating contours, resulting in smoother slider movement but delayed visual feedback.</p>
                                <p style={{ margin: '0' }}><strong>Interval:</strong> Lower values = more frequent updates (may cause lag). Higher values = smoother performance but less responsive contours.</p>
                            </div>
                        }
                        placement="bottom"
                        arrow
                    >
                        <span style={{ marginLeft: '8px', cursor: 'help' }}>
                            <FaCircleInfo size={14} />
                        </span>
                    </Tooltip>
                </div>
                <div className={toolbarPanelStyles.toggleContainer}>
                    <label>
                        <input
                            type="radio"
                            name="contourMode"
                            checked={contourRenderMode === 'throttle'}
                            onChange={() => setContourRenderMode('throttle')}
                            style={{ marginLeft: '0px' }}
                        />
                        Throttle (updates while dragging)
                    </label>
                    <label>
                        <input
                            type="radio"
                            name="contourMode"
                            checked={contourRenderMode === 'debounce'}
                            onChange={() => setContourRenderMode('debounce')}
                            style={{ marginLeft: '0px' }}
                        />
                        Debounce (updates after stopping)
                    </label>
                </div>
                <div className={styles.intervalInputContainer}>
                    <label htmlFor="contourInterval" className={styles.intervalLabel}>
                        Interval (ms):
                    </label>
                    <input
                        type="number"
                        id="contourInterval"
                        className={styles.intervalInput}
                        value={contourRenderInterval}
                        onChange={(e) => setContourRenderInterval(parseInt(e.target.value) || 200)}
                        min={50}
                        max={1000}
                        step={50}
                    />
                </div>
            </div>

            <div className={toolbarPanelStyles.divisor}></div>
            </>
            )}

            {/* Live Folder / Reprocess Section */}
            {!kioskLocked && isLiveFolder && (
                <>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Live Folder
                            <Tooltip
                                title={
                                    <div style={{ padding: '8px', maxWidth: '280px' }}>
                                        <p style={{ margin: '0 0 8px 0' }}><strong>Incremental (default):</strong> New files are projected onto the existing UMAP layout using .transform(). Fast (~seconds) but new points may not be optimally placed.</p>
                                        <p style={{ margin: '0' }}><strong>Full retrain:</strong> Rebuilds the entire UMAP from scratch whenever new files are added. Produces a better layout but takes much longer (~minutes for large datasets).</p>
                                    </div>
                                }
                                placement="bottom"
                                arrow
                            >
                                <span style={{ marginLeft: '8px', cursor: 'help' }}>
                                    <FaCircleInfo size={14} />
                                </span>
                            </Tooltip>
                        </div>
                        <div className={toolbarPanelStyles.checkboxContainer}>
                            <input
                                type="checkbox"
                                id="rerunUmapOnNewFiles"
                                checked={datasetSettings.rerun_umap_on_new_files || false}
                                onChange={handleToggleRerunUmap}
                            />
                            <label htmlFor="rerunUmapOnNewFiles">
                                Full UMAP retrain on new files
                            </label>
                        </div>
                        <div className={styles.buttonRow}>
                            <button
                                onClick={handleRerunUMAP}
                                disabled={isRerunning}
                                className={styles.rerunButton}
                            >
                                {isRerunning ? 'Rerunning...' : 'Rerun UMAP'}
                            </button>
                            <button
                                onClick={handleReprocess}
                                disabled={isReprocessing}
                                className={styles.rerunButton}
                            >
                                {isReprocessing ? 'Reprocessing...' : 'Reprocess'}
                            </button>
                        </div>
                    </div>
                    <div className={toolbarPanelStyles.divisor}></div>
                </>
            )}

            {!kioskLocked && isUrlSource && (
                <>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            URL Source
                            <Tooltip
                                title={
                                    <div style={{ padding: '8px', maxWidth: '280px' }}>
                                        <p style={{ margin: '0 0 8px 0' }}>
                                            This dataset follows a remote URL source (ADR-052).
                                            The processor polls every <strong>sync interval</strong>{' '}
                                            and reflects upstream changes. If a webhook is
                                            configured, deliveries trigger a sync within seconds.
                                        </p>
                                        <p style={{ margin: '0' }}>
                                            <strong>Resync now</strong> asks the processor to fetch
                                            immediately. <strong>Edit</strong> changes the ref,
                                            poll interval, or auth env var without recreating the
                                            dataset.
                                        </p>
                                    </div>
                                }
                                placement="bottom"
                                arrow
                            >
                                <span style={{ marginLeft: '8px', cursor: 'help' }}>
                                    <FaCircleInfo size={14} />
                                </span>
                            </Tooltip>
                        </div>

                        {sourceError && (
                            <div className={styles.sourceError}>{sourceError}</div>
                        )}

                        {sourceInfo && (
                            <dl className={styles.sourceFields}>
                                <dt>Type</dt>
                                <dd>{sourceInfo.source_type}</dd>
                                <dt>URL</dt>
                                <dd className={styles.sourceMono}>
                                    {sourceInfo.source_url || '—'}
                                </dd>
                                {sourceInfo.source_ref && (
                                    <>
                                        <dt>Ref</dt>
                                        <dd className={styles.sourceMono}>
                                            {sourceInfo.source_ref}
                                        </dd>
                                    </>
                                )}
                                <dt>Interval</dt>
                                <dd>
                                    {sourceInfo.sync_interval_seconds
                                        ? `${sourceInfo.sync_interval_seconds}s`
                                        : '—'}
                                </dd>
                                <dt>Last synced</dt>
                                <dd>
                                    {sourceInfo.last_synced_at
                                        ? new Date(sourceInfo.last_synced_at).toLocaleString()
                                        : 'never'}
                                </dd>
                                {sourceInfo.last_synced_sha && (
                                    <>
                                        <dt>Token</dt>
                                        <dd className={styles.sourceMono}>
                                            {sourceInfo.last_synced_sha.slice(0, 12)}
                                        </dd>
                                    </>
                                )}
                                <dt>Access token</dt>
                                <dd className={styles.sourceMono}>
                                    {sourceInfo.has_auth_token ? 'configured' : 'none'}
                                </dd>
                                {sourceInfo.webhook_path && (
                                    <>
                                        <dt>Webhook</dt>
                                        <dd className={styles.sourceMono}>
                                            {`${BASE_URL}${sourceInfo.webhook_path}`}
                                        </dd>
                                    </>
                                )}
                            </dl>
                        )}

                        {syncFeedback && (
                            <div className={styles.sourceFeedback}>{syncFeedback}</div>
                        )}

                        <div className={styles.buttonRow}>
                            <button
                                onClick={handleSyncNow}
                                disabled={isSyncing}
                                className={styles.rerunButton}
                                title="Trigger an immediate sync — wakes the watcher within ~2s instead of waiting for the next poll interval."
                            >
                                {isSyncing ? 'Syncing...' : 'Resync now'}
                            </button>
                            <button
                                onClick={() => setEditOpen((v) => !v)}
                                className={styles.rerunButton}
                                title="Edit ref / interval / auth env var."
                            >
                                {editOpen ? 'Close edit' : 'Edit'}
                            </button>
                            {sourceInfo?.supports_webhooks && (
                                <button
                                    onClick={handleRotateSecret}
                                    disabled={rotating}
                                    className={styles.rerunButton}
                                    title="Mint a new webhook HMAC secret. The old one stops verifying immediately."
                                >
                                    {rotating ? 'Rotating...' : 'Rotate secret'}
                                </button>
                            )}
                        </div>

                        {editOpen && (
                            <div className={styles.sourceEditForm}>
                                {sourceInfo?.source_type === 'git' && (
                                    <label className={styles.sourceField}>
                                        <span>Ref (branch)</span>
                                        <input
                                            type="text"
                                            value={editRef}
                                            onChange={(e) => setEditRef(e.target.value)}
                                            placeholder="main"
                                        />
                                    </label>
                                )}
                                <label className={styles.sourceField}>
                                    <span>Sync interval (s, ≥30)</span>
                                    <input
                                        type="number"
                                        min={30}
                                        value={editInterval}
                                        onChange={(e) =>
                                            setEditInterval(
                                                Math.max(30, Number(e.target.value) || 300),
                                            )
                                        }
                                    />
                                </label>
                                <label className={styles.sourceField}>
                                    <span>
                                        Access token (leave blank to keep current
                                        {sourceInfo?.has_auth_token ? '' : ' (none)'})
                                    </span>
                                    <input
                                        type="password"
                                        value={editAuthToken ?? ''}
                                        onChange={(e) => setEditAuthToken(e.target.value)}
                                        autoComplete="new-password"
                                        placeholder={
                                            sourceInfo?.has_auth_token
                                                ? '••••••••  (paste to replace, empty + Clear to remove)'
                                                : 'ghp_… or github_pat_…'
                                        }
                                    />
                                </label>
                                {sourceInfo?.has_auth_token && (
                                    <div className={styles.buttonRow}>
                                        <button
                                            type="button"
                                            onClick={() => setEditAuthToken('')}
                                            className={styles.rerunButton}
                                            title="Clear the stored token on save."
                                        >
                                            Clear token
                                        </button>
                                    </div>
                                )}
                                {/* ADR-059: pause + extension exclusion. */}
                                <label className={styles.sourceField}>
                                    <span>
                                        <input
                                            type="checkbox"
                                            checked={editPaused}
                                            onChange={(e) => setEditPaused(e.target.checked)}
                                            style={{ marginRight: 6 }}
                                        />
                                        Pause automatic syncing
                                    </span>
                                </label>
                                {editPaused && (
                                    <div style={{ fontSize: 12, opacity: 0.7, marginTop: -8 }}>
                                        Watcher polls and webhook pushes are skipped while
                                        paused. Manual "Reprocess" still works as an explicit
                                        override.
                                    </div>
                                )}
                                <label className={styles.sourceField}>
                                    <span>Exclude file extensions (one per line)</span>
                                    <textarea
                                        rows={3}
                                        value={excludeExtensionsRaw}
                                        onChange={(e) => setExcludeExtensionsRaw(e.target.value)}
                                        placeholder={".json\n.csv\n.lock"}
                                        style={{ fontFamily: 'monospace', fontSize: 12 }}
                                    />
                                </label>
                                <div style={{ fontSize: 12, opacity: 0.7, marginTop: -8 }}>
                                    Skipped during ingest. Existing objects stay until the
                                    next backfill. Case-insensitive; leading dot optional.
                                </div>
                                <div className={styles.buttonRow}>
                                    <button
                                        onClick={handleSaveEdits}
                                        disabled={editSaving}
                                        className={styles.rerunButton}
                                    >
                                        {editSaving ? 'Saving...' : 'Save'}
                                    </button>
                                </div>
                            </div>
                        )}

                        {rotatedSecret && (
                            <div className={styles.rotatedSecret}>
                                <strong>New webhook secret (shown once):</strong>
                                <code>{rotatedSecret}</code>
                                <p>
                                    Paste this into the source's webhook configuration before
                                    the next push. Closing this panel will discard the value.
                                </p>
                                <button
                                    className={styles.rerunButton}
                                    onClick={() => setRotatedSecret(null)}
                                >
                                    I've copied it
                                </button>
                            </div>
                        )}
                    </div>
                    <div className={toolbarPanelStyles.divisor}></div>
                </>
            )}
        </ToolbarPanel>
    );
};

export default Settings;
