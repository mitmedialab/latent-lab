'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useState, useRef, useMemo, useCallback } from 'react';
import { useSession, signOut } from 'next-auth/react';
import { useQueryClient } from '@tanstack/react-query';

import LogoBlack from '@/assets/ll_logo_black.png';
import LogoWhite from '@/assets/ll_logo_white.png';
import styles from '@/styles/Home.module.css';
import { ACTIVE_BRAND, type BrandSlug } from '@/lib/brand/registry';
import BrandLogo from '@/components/brand/BrandLogo';
import Atmosphere from '@/components/brand/mirror/Atmosphere';
import PlatformGlyph from '@/components/brand/mirror/PlatformGlyph';
import { PLATFORMS, PLATFORM_DISCLAIMER, PLATFORM_KEYS } from '@/lib/brand/mirror/cloud';

import InfoModal from '@/components/InfoModal';
import GuideModal from '@/components/GuideModal';
import GuideButton from '@/components/GuideModal/GuideButton';
import LoginModal from '@/components/LoginModal';
import AISettingsModal from '@/components/AISettingsModal';
import DatasetTileName from '@/components/HomeApp/DatasetTileName';
import {
    bulkControlState,
    bulkDeleteConfirmMessage,
    bulkDeleteFailureMessage,
    canSelectForDelete,
    deleteDatasetsSequentially,
    pruneSelection,
    selectableIds,
    type Viewer,
} from '@/components/HomeApp/bulkSelection';
import { FaGear, FaLock, FaLockOpen, FaArrowsRotate, FaPause, FaPlay } from 'react-icons/fa6';
import Dataset from '@/types/Dataset';
import { BASE_URL } from '@/constants';
import { useThemeStore } from '@/stores/useThemeStore';
import { useTenantSession } from '@/hooks/useTenantSession';
import { safeNextPath } from '@/lib/routeGuard';
import { useIsAdmin } from '@/hooks/useIsAdmin';

// Fetch helpers
async function getJSONFromAPI<ResponseType>(url: string): Promise<ResponseType> {
    const response = await fetch(url, { cache: 'no-store', credentials: 'include' });
    if (!response.ok) {
        throw new Error(`HTTP error! Status: ${response.status}`);
    }
    return response.json();
}

async function fetchAllDatasets(): Promise<Array<Dataset>> {
    console.log('Fetching all datasets on HOME...');
    console.log(BASE_URL);
    try {
        return await getJSONFromAPI<Array<Dataset>>(BASE_URL + '/dataset');
    } catch (error) {
        console.error('Error fetching all datasets:', error);
        return [];
    }
}

// The upload tile's eyebrow names the doors this product opens (ADR-074).
const UPLOAD_EYEBROW: Record<BrandSlug, string> = {
    platform: 'csv · sheet · folder · url',
    mirror: 'youtube · tiktok · netflix',
    filescape: 'folder',
};

interface DatasetProgress {
    step: number;
    total_steps: number;
    progress: number;
    message: string;
}

export default function HomeClient({ initialDatasets }: { initialDatasets: Array<Dataset> }) {
    const [infoModalTriggered, setInfoModalTriggered] = useState(false);
    const [guideOpen, setGuideOpen] = useState(false);
    const [loginModalTriggered, setLoginModalTriggered] = useState(false);
    const [settingsModalOpen, setSettingsModalOpen] = useState(false);
    const [datasets, setDatasets] = useState<Array<Dataset>>(initialDatasets);
    const [isLoading, setIsLoading] = useState(false);
    const [backendReady, setBackendReady] = useState(false);
    const [backendCheckStatus, setBackendCheckStatus] = useState<string>('Checking if backend is up...');
    const [deletingStatus, setDeletingStatus] = useState<string | null>(null);
    const [deletingError, setDeletingError] = useState<string | null>(null);
    const [datasetProgress, setDatasetProgress] = useState<Record<number, DatasetProgress>>({});
    const [pollingIntervals, setPollingIntervals] = useState<Record<number, number>>({});
    const [searchQuery, setSearchQuery] = useState('');
    const [sortMode, setSortMode] = useState<string>('newest');
    // Tile whose inline rename editor is open; its click must not navigate.
    const [renamingId, setRenamingId] = useState<number | null>(null);
    // Tiles ticked for bulk deletion (owner-only; see bulkSelection.ts).
    const [selectedIds, setSelectedIds] = useState<ReadonlySet<number>>(
        () => new Set<number>(),
    );
    const theme = useThemeStore((s) => s.theme);
    const queryClient = useQueryClient();

    // Track active polling to prevent duplicates
    const activePollingRef = useRef<Set<number>>(new Set());
    const pollingIntervalsRef = useRef<Record<number, number>>({});
    const lastDatasetRefreshRef = useRef<number>(0);

    const { data: session, status } = useSession();
    const userLoggedIn = status === 'authenticated';
    const userEmail = session?.user?.email;
    const { isTenantUser, tenantSlug } = useTenantSession();
    const userID = session?.user?.id;
    // Publishing is admin-only (PATCH /dataset/{id}/visibility): admins get
    // the lock button on every tile, owners only to make a public dataset private.
    const isAdmin = useIsAdmin();
    const router = useRouter();
    const searchParams = useSearchParams();
    const viewer = useMemo<Viewer>(
        () => ({ loggedIn: userLoggedIn, userID, userEmail }),
        [userLoggedIn, userID, userEmail],
    );

    // Keep the selection honest against the list: a dataset that was
    // deleted elsewhere, flipped to 'deleting', or belongs to a viewer who
    // just signed out drops out. `pruneSelection` returns the same set when
    // nothing changed, so this never re-renders needlessly.
    useEffect(() => {
        setSelectedIds((prev) => pruneSelection(prev, datasets, viewer));
    }, [datasets, viewer]);

    // The middleware sends anyone who asked for a session-only route here
    // as `/app?login=true&next=<path>`. Honour both halves: open the login
    // modal on arrival, and hand the visitor back to where they were going
    // once they're signed in. Without this the redirect was a dead end —
    // the Algorithmic Mirror landing links straight to /upload, so its
    // whole flow ended on the homescreen with no prompt and no way back.
    const loginRequested = searchParams.get('login') === 'true';
    const nextAfterLogin = safeNextPath(searchParams.get('next'));
    useEffect(() => {
        if (!loginRequested || isTenantUser || status === 'loading') return;
        if (status === 'authenticated') {
            if (nextAfterLogin) router.replace(nextAfterLogin);
            return;
        }
        setLoginModalTriggered(true);
    }, [loginRequested, isTenantUser, status, nextAfterLogin, router]);

    const fetchDatasets = async () => {
        try {
            setIsLoading(true);
            const allDatasets = await fetchAllDatasets();
            if (userLoggedIn) {
                // Show all public datasets and user-owned datasets
                const userDatasets = allDatasets.filter(
                    (dataset) =>
                        dataset.public ||
                        dataset.owner_id === userID ||
                        dataset.email === userEmail // TODO: Remove after full migration
                );
                setDatasets(userDatasets);
            } else {
                setDatasets(allDatasets.filter((dataset) => dataset.public));
            }
        } catch (error) {
            console.error('Error fetching datasets:', error);
            setDatasets([]);
        } finally {
            setIsLoading(false);
        }
    };

    // Update ref when state changes
    useEffect(() => {
        pollingIntervalsRef.current = pollingIntervals;
    }, [pollingIntervals]);

    // Poll progress for processing datasets with sticky state and exponential backoff
    const fetchProgress = async (datasetId: number) => {
        try {
            const response = await fetch(`${BASE_URL}/dataset/${datasetId}/progress`, {
                credentials: 'include',
            });
            if (response.ok) {
                const progress: DatasetProgress = await response.json();

                // Check if processing is complete (backend now returns status: "complete")
                const isComplete = progress.progress === 100 ||
                                   (progress as any).status === "complete" ||
                                   progress.message === "Processing complete";

                // Check if this is an error/no-data response
                const isErrorMessage = progress.message === "No progress information available" ||
                                      progress.message === "Unable to fetch progress";
                const hasNoProgress = progress.step === 0 && progress.progress === 0;

                // Helper to debounce dataset list refreshes (max once per 2 seconds)
                const refreshDatasetList = () => {
                    const now = Date.now();
                    const timeSinceLastRefresh = now - lastDatasetRefreshRef.current;
                    if (timeSinceLastRefresh > 2000) {
                        lastDatasetRefreshRef.current = now;
                        fetchDatasets();
                    }
                };

                // If complete, update progress and trigger dataset list refresh
                if (isComplete) {
                    setDatasetProgress(prev => ({ ...prev, [datasetId]: progress }));
                    // Trigger dataset list refresh to get updated status
                    setTimeout(refreshDatasetList, 500);
                    return;
                }

                // Only update if we got meaningful progress data
                if (!isErrorMessage || !hasNoProgress) {
                    setDatasetProgress(prev => ({ ...prev, [datasetId]: progress }));
                    // Reset polling interval to base rate on successful update
                    setPollingIntervals(prev => ({ ...prev, [datasetId]: 10000 }));
                } else {
                    // Error or no data - might indicate completion, refresh dataset list
                    const dataset = datasets.find(d => d.id === datasetId);
                    if (dataset && (dataset.status === 'processing' || dataset.status === 'pending')) {
                        // If we think it's processing but got no progress, refresh dataset list
                        setTimeout(refreshDatasetList, 1000);
                    }
                    // Increase backoff
                    setPollingIntervals(prev => {
                        const currentInterval = prev[datasetId] || 10000;
                        const nextInterval = Math.min(currentInterval * 1.5, 60000); // Cap at 60s
                        return { ...prev, [datasetId]: nextInterval };
                    });
                }
            }
        } catch (error) {
            console.error(`Error fetching progress for dataset ${datasetId}:`, error);
            // On error, keep existing progress (sticky) and increase backoff interval
            setPollingIntervals(prev => {
                const currentInterval = prev[datasetId] || 10000;
                const nextInterval = Math.min(currentInterval * 1.5, 60000);
                return { ...prev, [datasetId]: nextInterval };
            });
        }
    };

    const handleLogout = async () => {
        await signOut({ redirect: false });
        fetchDatasets();
    };

    const handleToggleVisibility = async (
        datasetId: number,
        nextPublic: boolean,
        event: React.MouseEvent,
    ) => {
        event.stopPropagation();

        // Optimistic update
        setDatasets((prev) =>
            prev.map((d) => (d.id === datasetId ? { ...d, public: nextPublic } : d)),
        );

        try {
            const response = await fetch(`${BASE_URL}/dataset/${datasetId}/visibility`, {
                method: 'PATCH',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ public: nextPublic }),
            });

            if (!response.ok) {
                const errorData = await response.json().catch(() => ({}));
                throw new Error(errorData.detail || 'Failed to update visibility');
            }
        } catch (error) {
            console.error('Error toggling dataset visibility:', error);
            // Revert on failure
            setDatasets((prev) =>
                prev.map((d) => (d.id === datasetId ? { ...d, public: !nextPublic } : d)),
            );
            setDeletingError(
                `Failed to update visibility: ${error instanceof Error ? error.message : 'Unknown error'}`,
            );
        }
    };

    // Rename a dataset the viewer owns. Optimistic on the tile; the server
    // (PATCH /dataset/{id}/name) trims/validates and never touches the slug,
    // so the dataset URL is stable. Every other surface (top nav, page
    // title, comparative panel) reads the name off the dataset record, so
    // invalidating the react-query dataset list is all the propagation the
    // client needs.
    const handleRenameDataset = useCallback(
        async (datasetId: number, previousName: string, nextName: string) => {
            setDatasets((prev) =>
                prev.map((d) => (d.id === datasetId ? { ...d, name: nextName } : d)),
            );
            try {
                const response = await fetch(`${BASE_URL}/dataset/${datasetId}/name`, {
                    method: 'PATCH',
                    credentials: 'include',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: nextName }),
                });
                if (!response.ok) {
                    const errorData = await response.json().catch(() => ({}));
                    throw new Error(
                        errorData.detail || `Failed to rename dataset (HTTP ${response.status})`,
                    );
                }
                const saved = (await response.json().catch(() => ({}))) as { name?: string };
                if (saved.name && saved.name !== nextName) {
                    // The server may normalize whitespace; show what it kept.
                    setDatasets((prev) =>
                        prev.map((d) => (d.id === datasetId ? { ...d, name: saved.name! } : d)),
                    );
                }
                queryClient.invalidateQueries({ queryKey: ['datasets'] });
            } catch (error) {
                // Revert on failure; the tile editor shows the message.
                setDatasets((prev) =>
                    prev.map((d) => (d.id === datasetId ? { ...d, name: previousName } : d)),
                );
                throw error instanceof Error ? error : new Error('Failed to rename dataset');
            }
        },
        [queryClient],
    );

    // ADR-059: pause / resume a live URL dataset. PATCH /dataset/{id}/source
    // is the same endpoint used by the settings drawer; tile-level toggle
    // is just a convenience for owner-owned live datasets in terminal
    // pipeline states.
    const handleTogglePause = async (
        datasetId: number,
        nextPaused: boolean,
        event: React.MouseEvent,
    ) => {
        event.stopPropagation();
        // Optimistic update on the tile.
        setDatasets((prev) =>
            prev.map((d) => (d.id === datasetId ? { ...d, sync_paused: nextPaused } : d)),
        );
        try {
            const response = await fetch(`${BASE_URL}/dataset/${datasetId}/source`, {
                method: 'PATCH',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ sync_paused: nextPaused }),
            });
            if (!response.ok) {
                const errorData = await response.json().catch(() => ({}));
                throw new Error(errorData.detail || 'Failed to toggle pause');
            }
        } catch (error) {
            // Revert on failure.
            setDatasets((prev) =>
                prev.map((d) =>
                    d.id === datasetId ? { ...d, sync_paused: !nextPaused } : d,
                ),
            );
            setDeletingError(
                `Failed to ${nextPaused ? 'pause' : 'resume'} live sync: ${
                    error instanceof Error ? error.message : 'Unknown error'
                }`,
            );
        }
    };

    // The one DELETE the × button and the bulk delete both issue.
    const deleteDatasetRequest = async (datasetId: number) => {
        const response = await fetch(`${BASE_URL}/dataset/${datasetId}`, {
            method: 'DELETE',
            credentials: 'include',
        });
        if (!response.ok) {
            const errorData = await response.json().catch(() => ({}));
            throw new Error(errorData.detail || `Failed to delete dataset (HTTP ${response.status})`);
        }
    };

    const handleDeleteDataset = async (datasetId: number, datasetName: string, event: React.MouseEvent, isBusy: boolean = false) => {
        // Prevent navigation when clicking delete button
        event.stopPropagation();

        // A delete is already in flight — the overlay blocks most input, but
        // don't rely on it to serialize two DELETE requests.
        if (deletingStatus) {
            return;
        }

        const confirmMessage = isBusy
            ? `"${datasetName}" is still processing. Deleting will stop processing and remove all its data. This action cannot be undone. Continue?`
            : `Are you sure you want to delete "${datasetName}"? This action cannot be undone.`;
        if (!confirm(confirmMessage)) {
            return;
        }

        try {
            setDeletingError(null);
            setDeletingStatus(
                isBusy
                    ? `Stopping processing and deleting "${datasetName}"...`
                    : `Deleting "${datasetName}"...`,
            );

            await deleteDatasetRequest(datasetId);

            setDeletingStatus(`Refreshing datasets...`);
            await fetchDatasets();
            setDeletingStatus(null);
        } catch (error) {
            console.error('Error deleting dataset:', error);
            setDeletingStatus(null);
            setDeletingError(`Failed to delete dataset: ${error instanceof Error ? error.message : 'Unknown error'}`);
        }
    };

    // --- Multi-select delete -------------------------------------------
    // One owner-only checkbox per tile; "Select all" / "Deselect all" /
    // "Delete selected" beside the gear. The batch is the same per-dataset
    // DELETE the × button issues, run one after another (each is the
    // server's full cascade), so the server contract is unchanged.
    const toggleSelected = (datasetId: number, checked: boolean) => {
        setSelectedIds((prev) => {
            if (prev.has(datasetId) === checked) return prev;
            const next = new Set(prev);
            if (checked) next.add(datasetId);
            else next.delete(datasetId);
            return next;
        });
    };

    const handleSelectAllVisible = (visibleIds: ReadonlyArray<number>) => {
        setSelectedIds((prev) => {
            const next = new Set(prev);
            visibleIds.forEach((id) => next.add(id));
            return next.size === prev.size ? prev : next;
        });
    };

    const handleDeselectAll = () => {
        setSelectedIds((prev) => (prev.size === 0 ? prev : new Set<number>()));
    };

    const handleDeleteSelected = async () => {
        if (deletingStatus) return;
        const targets = datasets.filter(
            (d) => selectedIds.has(d.id) && canSelectForDelete(d, viewer),
        );
        if (targets.length === 0) return;
        if (!confirm(bulkDeleteConfirmMessage(targets))) return;

        setDeletingError(null);
        const outcome = await deleteDatasetsSequentially(
            targets,
            (d) => deleteDatasetRequest(d.id),
            ({ index, total, dataset }) =>
                setDeletingStatus(`Deleting ${index} of ${total}: "${dataset.name}"...`),
        );
        // Failed ones stay ticked so a retry is one click away.
        if (outcome.deleted.length > 0) {
            setSelectedIds((prev) => {
                const next = new Set(prev);
                outcome.deleted.forEach((id) => next.delete(id));
                return next;
            });
        }
        setDeletingStatus('Refreshing datasets...');
        await fetchDatasets();
        setDeletingStatus(null);
        if (outcome.failed.length > 0) {
            console.error('Bulk delete failures:', outcome.failed);
            setDeletingError(bulkDeleteFailureMessage(outcome.failed));
        }
    };

    // Check backend health on mount
    useEffect(() => {
        const checkBackendHealth = async () => {
            try {
                setBackendCheckStatus('System is starting up...');
                const response = await fetch(`${BASE_URL}/health`, {
                    method: 'GET',
                    cache: 'no-store',
                    credentials: 'include',
                });
                if (response.ok) {
                    setBackendReady(true);
                    setBackendCheckStatus('');
                } else {
                    throw new Error('Backend not ready');
                }
            } catch (error) {
                console.error('Backend health check failed:', error);
                // Retry after a delay
                setTimeout(() => {
                    checkBackendHealth();
                }, 2000);
            }
        };
        checkBackendHealth();
    }, []);

    useEffect(() => {
        if (status !== 'loading' && backendReady) {
            fetchDatasets();
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [status, backendReady]);

    // Poll progress for processing datasets with per-dataset intervals
    useEffect(() => {
        const processingDatasets = datasets.filter(d => d.status === 'processing' || d.status === 'pending');

        if (processingDatasets.length === 0) {
            // Clear all active polling when no datasets are processing
            activePollingRef.current.clear();
            return;
        }

        // Initialize intervals for new datasets
        processingDatasets.forEach(dataset => {
            if (!pollingIntervalsRef.current[dataset.id]) {
                pollingIntervalsRef.current[dataset.id] = 10000;
                setPollingIntervals(prev => ({ ...prev, [dataset.id]: 10000 }));
            }
        });

        // Set up per-dataset polling with their specific intervals
        const timeouts: NodeJS.Timeout[] = [];

        const scheduleNext = (datasetId: number) => {
            // Skip if already polling this dataset
            if (activePollingRef.current.has(datasetId)) {
                return;
            }

            activePollingRef.current.add(datasetId);
            const interval = pollingIntervalsRef.current[datasetId] || 10000;

            const timeout = setTimeout(async () => {
                await fetchProgress(datasetId);

                // Remove from active set
                activePollingRef.current.delete(datasetId);

                // Schedule next poll if dataset is still processing
                const dataset = datasets.find(d => d.id === datasetId);
                if (dataset && (dataset.status === 'processing' || dataset.status === 'pending')) {
                    scheduleNext(datasetId);
                }
            }, interval);
            timeouts.push(timeout);
        };

        // Start polling for each processing dataset
        processingDatasets.forEach(dataset => {
            scheduleNext(dataset.id);
        });

        return () => {
            // Clear timeouts and reset active polling for these datasets
            timeouts.forEach(timeout => clearTimeout(timeout));
            processingDatasets.forEach(dataset => {
                activePollingRef.current.delete(dataset.id);
            });
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [datasets]);

    // Auto-refresh when a dataset completes
    useEffect(() => {
        const completedDatasets = datasets.filter(d => {
            const progress = datasetProgress[d.id];
            return progress && progress.progress === 100 && (d.status === 'processing' || d.status === 'pending' || d.status === 'updating');
        });

        if (completedDatasets.length > 0) {
            // Wait a bit to ensure backend has updated the status
            setTimeout(() => {
                fetchDatasets();
            }, 1000);
        }
    }, [datasetProgress, datasets]);

    // Status coloring/prioritization logic
    function getTileClassAndState(dataset: Dataset) {
        if (dataset.status === 'pending' || dataset.status === 'processing') {
            return {
                className: `${styles.tile} ${styles.pendingTile}`,
                clickable: false,
                tooltip: 'Dataset is still processing, please check back later.',
            };
        }
        // "updating" datasets are accessible — incremental processing on existing data
        if (dataset.status === 'updating') {
            const isUserDataset = dataset.owner_id === userID || dataset.email === userEmail;
            return {
                className: `${styles.tile} ${isUserDataset ? styles.userDataset : ''}`,
                clickable: true,
                tooltip: 'Dataset is syncing new files...',
            };
        }
        if (dataset.status === 'error' || dataset.status === 'failed') {
            return {
                className: `${styles.tile} ${styles.errorTile}`,
                clickable: false,
                tooltip:
                    'There was an error processing this dataset, please try again or email viral-grads@media.mit.edu.',
            };
        }
        // Mid-delete (the server marks 'deleting' before the cascade). Not
        // clickable — the underlying data is being torn down. The delete
        // button stays rendered so a delete that died half-way can be retried.
        if (dataset.status === 'deleting') {
            return {
                className: `${styles.tile} ${styles.pendingTile}`,
                clickable: false,
                tooltip: 'This dataset is being deleted...',
            };
        }
        // "complete" or other/unknown
        const isUserDataset = dataset.owner_id === userID || dataset.email === userEmail;
        if (dataset.status === 'complete' && isUserDataset) {
            return {
                className: `${styles.tile} ${styles.userDataset}`,
                clickable: true,
                tooltip: undefined,
            };
        }
        // Default (complete, not user-owned)
        return {
            className: styles.tile,
            clickable: true,
            tooltip: undefined,
        };
    }

    // Generate a unique amorphous purple gradient per dataset (theme-aware)
    function getTileGradient(dataset: Dataset): string | undefined {
        if (dataset.status !== 'complete' && dataset.status !== 'updating') return undefined;
        const isLight = theme === 'light';
        // Simple hash from id, num_objects, and created_at timestamp
        const ts = dataset.created_at ? new Date(dataset.created_at).getTime() : 0;
        const pts = dataset.num_objects ?? 0;
        const seed = dataset.id * 2654435761; // Knuth multiplicative hash
        const s1 = ((seed ^ (ts & 0xffff)) % 360);
        const s2 = (((seed >>> 8) ^ (pts * 7)) % 360);
        const s3 = (((seed >>> 16) ^ ((ts >>> 16) & 0xffff)) % 360);
        // Derive blob positions from seed components
        const x1 = (Math.abs(seed % 80)) + 10;
        const y1 = (Math.abs((seed >>> 4) % 80)) + 10;
        const x2 = (Math.abs((seed >>> 8) % 80)) + 10;
        const y2 = (Math.abs((seed >>> 12) % 80)) + 10;
        const x3 = (Math.abs((seed >>> 16) % 80)) + 10;
        const y3 = (Math.abs((seed >>> 20) % 80)) + 10;
        // Derive radii from points count and timestamp
        const r1 = 30 + (pts % 40);
        const r2 = 25 + ((ts >>> 8) % 35);
        const r3 = 20 + ((seed >>> 5) % 45);
        // Purple hues: mix between deep purple, violet, and magenta
        const hue1 = 260 + (s1 % 40) - 20; // 240-300 range
        const hue2 = 270 + (s2 % 50) - 25;
        const hue3 = 280 + (s3 % 30) - 15;
        // Light mode: brighter purples on white base; dark mode: deeper purples on black base
        // Dark: deep indigo / violet glows sinking into near-black, the way
        // the landing's space tiles read. Light: the same glows as pale
        // washes on warm paper.
        if (ACTIVE_BRAND.slug === 'mirror') {
            // The landing's aurora: one violet glow, one cyan, a second
            // violet, over the deep indigo — translucent, so the backdrop
            // shows through the tile.
            return [
                `radial-gradient(ellipse ${r1}% ${r1 + 15}% at ${x1}% ${y1}%, hsla(${285 + (s1 % 25)}, 70%, 60%, 0.28) 0%, transparent 100%)`,
                `radial-gradient(ellipse ${r2 + 10}% ${r2}% at ${x2}% ${y2}%, hsla(${215 + (s2 % 25)}, 80%, 62%, 0.16) 0%, transparent 100%)`,
                `radial-gradient(ellipse ${r3}% ${r3 + 20}% at ${x3}% ${y3}%, hsla(${270 + (s3 % 25)}, 60%, 50%, 0.22) 0%, transparent 100%)`,
                'linear-gradient(135deg, rgba(27, 20, 56, 0.86) 0%, rgba(17, 13, 40, 0.9) 55%, rgba(12, 9, 30, 0.94) 100%)',
            ].join(', ');
        }
        const l1 = isLight ? 78 : 30;
        const l2 = isLight ? 72 : 22;
        const l3 = isLight ? 82 : 34;
        const a1 = isLight ? 0.55 : 0.7;
        const a2 = isLight ? 0.45 : 0.6;
        const a3 = isLight ? 0.4 : 0.5;
        const base = isLight
            ? 'linear-gradient(135deg, #f3effa 0%, #ebe6f4 50%, #f8f6f2 100%)'
            : 'linear-gradient(135deg, #0b0916 0%, #120b26 50%, #06060a 100%)';
        return [
            `radial-gradient(ellipse ${r1}% ${r1 + 15}% at ${x1}% ${y1}%, hsla(${hue1}, 62%, ${l1}%, ${a1}) 0%, transparent 100%)`,
            `radial-gradient(ellipse ${r2 + 10}% ${r2}% at ${x2}% ${y2}%, hsla(${hue2}, 55%, ${l2}%, ${a2}) 0%, transparent 100%)`,
            `radial-gradient(ellipse ${r3}% ${r3 + 20}% at ${x3}% ${y3}%, hsla(${hue3}, 70%, ${l3}%, ${a3}) 0%, transparent 100%)`,
            base,
        ].join(', ');
    }

    // The tile shows the day ("Feb 6, 2026"); the full timestamp is the
    // span's tooltip. The time used to be inline and wrapped the line
    // beside the action buttons.
    function formatDate(dateStr: string): string {
        const d = new Date(dateStr);
        if (isNaN(d.getTime())) return '';
        const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
        return `${months[d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}`;
    }

    function formatDateTime(dateStr: string): string {
        const d = new Date(dateStr);
        if (isNaN(d.getTime())) return '';
        const hours = String(d.getHours()).padStart(2, '0');
        const minutes = String(d.getMinutes()).padStart(2, '0');
        return `${formatDate(dateStr)} · ${hours}:${minutes}`;
    }

    const filteredAndSortedDatasets = useMemo(() => {
        let result = datasets;

        // Filter by search query
        if (searchQuery.trim()) {
            const q = searchQuery.toLowerCase();
            result = result.filter((d) => d.name.toLowerCase().includes(q));
        }

        // Sort
        result = [...result].sort((a, b) => {
            switch (sortMode) {
                case 'newest':
                    return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
                case 'oldest':
                    return new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
                case 'points-most':
                    return (b.num_objects ?? 0) - (a.num_objects ?? 0);
                case 'points-least':
                    return (a.num_objects ?? 0) - (b.num_objects ?? 0);
                case 'alpha-az':
                    return a.name.localeCompare(b.name);
                case 'alpha-za':
                    return b.name.localeCompare(a.name);
                default:
                    return 0;
            }
        });

        return result;
    }, [datasets, searchQuery, sortMode]);

    // "Select all" is scoped to the tiles currently shown (after the
    // search filter); the selection itself survives a search change.
    const visibleSelectable = useMemo(
        () => selectableIds(filteredAndSortedDatasets, viewer),
        [filteredAndSortedDatasets, viewer],
    );
    const bulkDeleteBusy = Boolean(deletingStatus) || !backendReady;
    const bulk = bulkControlState({
        visibleSelectable,
        selected: selectedIds,
        busy: bulkDeleteBusy,
    });
    const showBulkControls = userLoggedIn;

    // Algorithmic Mirror wears its landing (ADR-074): the aurora backdrop,
    // the serif wordmark with its italic violet word, the platform band.
    // Every other brand renders byte-identically to before.
    const isMirror = ACTIVE_BRAND.slug === 'mirror';
    const [brandFirstWord, ...brandRestWords] = ACTIVE_BRAND.displayName.split(' ');

    return (
        <div className={styles.container}>
            {isMirror && (
                <div className={styles.mirrorAtmosphere} aria-hidden="true">
                    <Atmosphere seed={5} intensity={0.8} />
                </div>
            )}
            {!backendReady && (
                <div className={styles.backendCheckOverlay}>
                    <div className={styles.backendCheckSpinner}></div>
                    <div className={styles.backendCheckText}>{backendCheckStatus}</div>
                </div>
            )}
            {deletingStatus && (
                <div className={styles.backendCheckOverlay}>
                    <div className={styles.backendCheckSpinner}></div>
                    <div className={styles.backendCheckText}>{deletingStatus}</div>
                </div>
            )}
            {deletingError && (
                <div className={styles.backendCheckOverlay}>
                    <div className={styles.backendCheckText}>{deletingError}</div>
                    <button
                        className={styles.overlayDismissButton}
                        onClick={() => setDeletingError(null)}
                    >
                        OK
                    </button>
                </div>
            )}
            <div className={`${styles.tile} ${styles.double} ${styles.header}`}>
                <div className={styles.headerTopRow}>
                    {/* Eyebrow pill in the landing's voice: a status dot and
                        the count of datasets on screen. The wordmark below
                        already names the brand, so the pill does not. */}
                    <span className={styles.eyebrow}>
                        <span className={styles.eyebrowDot} aria-hidden="true" />
                        {filteredAndSortedDatasets.length}{' '}
                        {filteredAndSortedDatasets.length === 1 ? 'dataset' : 'datasets'}
                    </span>
                    <div className={styles.headerActions}>
                        {/* The guide (viewing a map, uploading data) sits
                            beside the gear. Shown to every visitor — tenant
                            users included, minus the Uploading tab. */}
                        <GuideButton
                            onClick={() => setGuideOpen(true)}
                            disabled={!backendReady}
                        />
                        {!isTenantUser && (
                            <FaGear
                                className={styles.settingsGear}
                                onClick={backendReady ? () => setSettingsModalOpen(true) : undefined}
                                title="AI Settings"
                            />
                        )}
                        <BrandLogo
                            size={34}
                            platformSrc={theme === 'light' ? LogoBlack : LogoWhite}
                            className={styles.logo}
                        />
                    </div>
                </div>
                <div className={styles.headerBrand}>
                    {/* The wordmark, lowercase, one line — on Mirror the
                        landing's serif with its italic violet word. */}
                    <div className={styles.headerBrandLine}>
                        {isMirror && brandRestWords.length > 0 ? (
                            <>
                                {brandFirstWord} <em>{brandRestWords.join(' ')}</em>
                            </>
                        ) : (
                            ACTIVE_BRAND.displayName
                        )}
                    </div>
                </div>
                {showBulkControls && (
                    <div
                        className={styles.bulkControls}
                        role="group"
                        aria-label="Bulk dataset actions"
                    >
                        <button
                            type="button"
                            className={styles.bulkButton}
                            disabled={!bulk.canSelectAll}
                            onClick={() => handleSelectAllVisible(visibleSelectable)}
                            title={
                                bulk.canSelectAll
                                    ? `Select the ${bulk.unselectedVisible} dataset${
                                          bulk.unselectedVisible === 1 ? '' : 's'
                                      } you own shown here`
                                    : visibleSelectable.length === 0
                                      ? 'No datasets you own are shown'
                                      : 'Every dataset you own shown here is already selected'
                            }
                        >
                            Select all
                        </button>
                        <span className={styles.bulkSeparator} aria-hidden="true">
                            ·
                        </span>
                        <button
                            type="button"
                            className={styles.bulkButton}
                            disabled={!bulk.canDeselectAll}
                            onClick={handleDeselectAll}
                            title={bulk.canDeselectAll ? 'Clear the selection' : 'Nothing is selected'}
                        >
                            Deselect all
                        </button>
                        <span className={styles.bulkSeparator} aria-hidden="true">
                            ·
                        </span>
                        <button
                            type="button"
                            className={`${styles.bulkButton} ${styles.bulkDeleteButton}`}
                            disabled={!bulk.canDeleteSelected}
                            onClick={handleDeleteSelected}
                            title={
                                bulk.canDeleteSelected
                                    ? `Delete the ${selectedIds.size} selected dataset${
                                          selectedIds.size === 1 ? '' : 's'
                                      }`
                                    : 'Select datasets to delete first'
                            }
                        >
                            <span className={styles.bulkDot} aria-hidden="true" />
                            Delete selected
                            {selectedIds.size > 0 ? ` (${selectedIds.size})` : ''}
                        </button>
                    </div>
                )}
                <div className={styles.headerControlsRow}>
                    <input
                        className={styles.searchBar}
                        type="text"
                        placeholder="Search datasets..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                    />
                    <select
                        className={styles.sortSelect}
                        value={sortMode}
                        onChange={(e) => setSortMode(e.target.value)}
                    >
                        <option value="newest">Newest first</option>
                        <option value="oldest">Oldest first</option>
                        <option value="points-most">Most points</option>
                        <option value="points-least">Least points</option>
                        <option value="alpha-az">A → Z</option>
                        <option value="alpha-za">Z → A</option>
                    </select>
                </div>
            </div>
            {/* Self-served chrome (login / upload / about) is suppressed
                for tenant-provisioned users: the iframe consumer drives
                identity from their own app, owns their own user base,
                and shouldn't see LatentLab login/upload affordances. */}
            {!isTenantUser && (
                <>
                    {userLoggedIn ? (
                        <div
                            className={`${styles.tile} ${styles.uploadTile}`}
                            onClick={backendReady ? handleLogout : undefined}
                            style={{ cursor: backendReady ? 'pointer' : 'not-allowed', opacity: backendReady ? 1 : 0.5 }}
                        >
                            <span className={styles.actionEyebrow}>
                                logged in as: <span className={styles.actionEmail}>{userEmail}</span>
                            </span>
                            <span className={styles.actionLabel}>LOGOUT</span>
                        </div>
                    ) : (
                        <div
                            className={`${styles.tile} ${styles.uploadTile}`}
                            onClick={backendReady ? () => setLoginModalTriggered(true) : undefined}
                            style={{ cursor: backendReady ? 'pointer' : 'not-allowed', opacity: backendReady ? 1 : 0.5 }}
                        >
                            <span className={styles.actionEyebrow}>account</span>
                            <span className={styles.actionLabel}>LOGIN</span>
                        </div>
                    )}
                    <div
                        className={`${styles.tile} ${styles.uploadTile}`}
                        onClick={backendReady ? () => {
                            if (userLoggedIn) {
                                router.push('/upload');
                            } else {
                                setLoginModalTriggered(true);
                            }
                        } : undefined}
                        style={{ cursor: backendReady ? 'pointer' : 'not-allowed', opacity: backendReady ? 1 : 0.5 }}
                    >
                        <span className={styles.actionEyebrow}>{UPLOAD_EYEBROW[ACTIVE_BRAND.slug]}</span>
                        {isMirror ? (
                            // The landing's call to action, word for word.
                            <span className={`${styles.actionLabel} ${styles.actionCta}`}>
                                Upload your data
                                <svg width="15" height="9" viewBox="0 0 15 9" aria-hidden="true">
                                    <path
                                        d="M1 4.5 H13 M9.5 1 L13 4.5 L9.5 8"
                                        stroke="currentColor"
                                        strokeWidth="1.5"
                                        fill="none"
                                        strokeLinecap="round"
                                        strokeLinejoin="round"
                                    />
                                </svg>
                            </span>
                        ) : (
                            <span className={styles.actionLabel}>
                                UPLOAD <span className={styles.actionPlus}>+</span>
                            </span>
                        )}
                    </div>
                    <div
                        className={`${styles.tile} ${styles.uploadTile}`}
                        onClick={backendReady ? () => setInfoModalTriggered(true) : undefined}
                        style={{ cursor: backendReady ? 'pointer' : 'not-allowed', opacity: backendReady ? 1 : 0.5 }}
                    >
                        <span className={styles.actionEyebrow}>project</span>
                        <span className={styles.actionLabel}>ABOUT</span>
                    </div>
                </>
            )}
            {isTenantUser && tenantSlug && (
                <div
                    className={`${styles.tile} ${styles.uploadTile}`}
                    title={`Signed in via ${tenantSlug}`}
                    style={{ cursor: 'default' }}
                >
                    <span className={styles.actionEyebrow}>tenant</span>
                    <span className={styles.actionLabel}>{tenantSlug}</span>
                </div>
            )}
            {isLoading ? (
                <div className={styles.tile}>Loading datasets...</div>
            ) : (
                filteredAndSortedDatasets.map((dataset) => {
                    const { className, clickable, tooltip } = getTileClassAndState(dataset);
                    const isUserDataset = dataset.owner_id === userID || dataset.email === userEmail;
                    const gradient = getTileGradient(dataset);
                    const isBusy = dataset.status === 'processing' || dataset.status === 'pending' || dataset.status === 'updating';
                    const isDeleting = dataset.status === 'deleting';
                    const selectable = canSelectForDelete(dataset, viewer);
                    const selected = selectable && selectedIds.has(dataset.id);

                    return (
                        <div
                            className={`${className}${selected ? ` ${styles.selectedTile}` : ''}`}
                            key={dataset.slug}
                            title={tooltip}
                            style={{
                                cursor: clickable && backendReady ? 'pointer' : 'not-allowed',
                                opacity: clickable && backendReady ? 1 : 0.5,
                                position: 'relative',
                                ...(gradient ? { background: gradient } : {}),
                            }}
                            onClick={() => {
                                if (clickable && backendReady && renamingId !== dataset.id) {
                                    router.push(`/${dataset.slug}`);
                                }
                            }}
                        >
                            <div className={styles.tileTop}>
                                {!isBusy && (
                                    <div className={styles.tileMetadata}>
                                        {dataset.created_at && (
                                            <span title={formatDateTime(dataset.created_at)}>
                                                {formatDate(dataset.created_at)}
                                            </span>
                                        )}
                                        {dataset.num_objects != null && (
                                            <span>Points: {dataset.num_objects.toLocaleString()}</span>
                                        )}
                                        <span
                                            className={styles.tileId}
                                            title={`Dataset id ${dataset.id}`}
                                        >
                                            id {dataset.id}
                                        </span>
                                        {dataset.data_type === 'live_folder' && dataset.source_type && (
                                            <span
                                                className={styles.liveSourceBadge}
                                                title={
                                                    dataset.source_url
                                                        ? `${dataset.source_type} → ${dataset.source_url}${dataset.source_ref ? `#${dataset.source_ref}` : ''}`
                                                        : `Live ${dataset.source_type} source`
                                                }
                                            >
                                                <FaArrowsRotate size={10} style={{ marginRight: 4 }} />
                                                {dataset.source_type === 'git' && dataset.source_ref
                                                    ? `live · ${dataset.source_ref}`
                                                    : `live · ${dataset.source_type}`}
                                            </span>
                                        )}
                                    </div>
                                )}
                                {isUserDataset && userLoggedIn && (
                                    <div className={styles.tileActions}>
                                        {selectable && (
                                            // Ticking must never open the dataset:
                                            // the label swallows the click before
                                            // the tile's navigation handler sees it.
                                            <label
                                                className={styles.tileSelect}
                                                onClick={(e) => e.stopPropagation()}
                                                title={
                                                    selected
                                                        ? 'Selected for deletion — click to deselect'
                                                        : 'Select for deletion'
                                                }
                                            >
                                                <input
                                                    type="checkbox"
                                                    className={styles.tileSelectInput}
                                                    checked={selected}
                                                    disabled={bulkDeleteBusy}
                                                    onChange={(e) =>
                                                        toggleSelected(dataset.id, e.target.checked)
                                                    }
                                                    aria-label={`Select ${dataset.name} for deletion`}
                                                />
                                                <span className={styles.tileSelectRing} aria-hidden="true" />
                                            </label>
                                        )}
                                        {!isBusy && !isDeleting && dataset.data_type === 'live_folder' && dataset.source_type && (
                                            <button
                                                className={`${styles.tileActionButton} ${styles.pauseButton}`}
                                                onClick={(e) =>
                                                    handleTogglePause(dataset.id, !dataset.sync_paused, e)
                                                }
                                                title={
                                                    dataset.sync_paused
                                                        ? 'Paused — click to resume automatic syncing'
                                                        : 'Syncing — click to pause'
                                                }
                                                aria-label={`${
                                                    dataset.sync_paused ? 'Resume' : 'Pause'
                                                } syncing for ${dataset.name}`}
                                            >
                                                {dataset.sync_paused ? <FaPlay /> : <FaPause />}
                                            </button>
                                        )}
                                        {!isBusy && !isDeleting && (isAdmin || dataset.public) && (
                                            <button
                                                className={`${styles.tileActionButton} ${styles.visibilityButton}`}
                                                onClick={(e) => handleToggleVisibility(dataset.id, !dataset.public, e)}
                                                title={dataset.public ? 'Public — click to make private' : 'Private — click to make public'}
                                                aria-label={`Make ${dataset.name} ${dataset.public ? 'private' : 'public'}`}
                                            >
                                                {dataset.public ? <FaLockOpen /> : <FaLock />}
                                            </button>
                                        )}
                                        <button
                                            className={`${styles.tileActionButton} ${styles.deleteButton}`}
                                            onClick={(e) => handleDeleteDataset(dataset.id, dataset.name, e, isBusy)}
                                            title={
                                                isDeleting
                                                    ? 'Deletion in progress — click to retry if it stalled'
                                                    : isBusy
                                                      ? 'Stop processing and delete this dataset'
                                                      : 'Delete this dataset'
                                            }
                                            aria-label={`Delete ${dataset.name}`}
                                        >
                                            ×
                                        </button>
                                    </div>
                                )}
                                {!isUserDataset && isAdmin && userLoggedIn && !isBusy && !isDeleting && (
                                    <div className={styles.tileActions}>
                                        <button
                                            className={`${styles.tileActionButton} ${styles.visibilityButton}`}
                                            onClick={(e) => handleToggleVisibility(dataset.id, !dataset.public, e)}
                                            title={
                                                dataset.public
                                                    ? 'Public — click to make private (admin)'
                                                    : 'Private — click to make public (admin)'
                                            }
                                            aria-label={`Make ${dataset.name} ${dataset.public ? 'private' : 'public'}`}
                                        >
                                            {dataset.public ? <FaLockOpen /> : <FaLock />}
                                        </button>
                                    </div>
                                )}
                            </div>
                            <DatasetTileName
                                name={dataset.name}
                                canEdit={isUserDataset && userLoggedIn && !isBusy && !isDeleting}
                                onRename={(next) => handleRenameDataset(dataset.id, dataset.name, next)}
                                onEditingChange={(editing) =>
                                    setRenamingId((current) =>
                                        editing ? dataset.id : current === dataset.id ? null : current,
                                    )
                                }
                            />
                            {isBusy && datasetProgress[dataset.id] && (
                                <div className={styles.progressContainer}>
                                    <div className={styles.progressBar}>
                                        <div
                                            className={styles.progressFill}
                                            style={{ width: `${datasetProgress[dataset.id].progress}%` }}
                                        />
                                    </div>
                                    <div className={styles.progressText}>
                                        {datasetProgress[dataset.id].message} ({datasetProgress[dataset.id].step}/{datasetProgress[dataset.id].total_steps})
                                    </div>
                                </div>
                            )}
                        </div>
                    );
                })
            )}
            {isMirror && (
                // The landing's base band: which exports the product reads,
                // and the non-affiliation line.
                <footer className={styles.mirrorBand}>
                    <div className={styles.mirrorBandLeft}>
                        <span className={styles.mirrorBandLabel}>reads exports from</span>
                        <div className={styles.mirrorPlatforms}>
                            {PLATFORM_KEYS.map((k) => (
                                <span key={k} className={styles.mirrorPlatform}>
                                    <PlatformGlyph id={k} size={18} />
                                    {PLATFORMS[k].name}
                                </span>
                            ))}
                        </div>
                    </div>
                    <span className={styles.mirrorDisclaimer}>{PLATFORM_DISCLAIMER}</span>
                </footer>
            )}
            {infoModalTriggered && <InfoModal setInfoTriggerd={setInfoModalTriggered} />}
            {guideOpen && (
                <GuideModal
                    onClose={() => setGuideOpen(false)}
                    showUploading={!isTenantUser}
                />
            )}
            {loginModalTriggered && (
                <LoginModal
                    handleCloseClick={() => setLoginModalTriggered(false)}
                    setLoginModalTriggered={setLoginModalTriggered}
                    homePageLogin={true}
                    datasetID={null}
                />
            )}
            {settingsModalOpen && (
                <AISettingsModal onClose={() => setSettingsModalOpen(false)} />
            )}
        </div>
    );
}
