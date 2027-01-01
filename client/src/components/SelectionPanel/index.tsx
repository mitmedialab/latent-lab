import React from 'react';
import { FaChevronRight } from 'react-icons/fa';

import styles from './SelectionPanel.module.css';
import { colorArrayToString } from '../Sidebar/utils';

import Dataset from '@/types/Dataset';
import FullData from '@/types/FullData';
import { BASE_URL } from '@/constants';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useIsMobile } from '@/hooks/useIsMobile';
import { emitTelemetryEvent } from '@/stores/useKioskTelemetryStore';
import NearbyItems from './NearbyItems';
import { datasetLinkHref, isLocalFileLink, openExternalLink } from '@/utils/safeHref';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import TmdbAttribution from '@/components/brand/mirror/TmdbAttribution';

const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';

/** A Mirror item whose title and image came from TMDB (the Netflix platform). */
function isTmdbSourced(item: { group?: string | null }): boolean {
    return String(item.group ?? '').trim().toLowerCase() === 'netflix';
}

interface SelectionPanelProps {
    sidebarObject: FullData | undefined;
    colorMap: Map<string, Uint8Array>;
    datasetColorMap: Map<number, Uint8Array>;
    groupByDataset: boolean;
    selectedDataset: Dataset;
    allDatasets: Array<Dataset>;
}

const SUMMARY_TOP_DESKTOP = 70; // Summary panel's CSS top
const SUMMARY_TOP_MOBILE = 52; // Mobile landscape CSS top
const GAP_ABOVE = 10; // Gap between summary bottom and selection top (matches search→summary gap)
const GAP_BELOW = 10; // Gap between selection bottom and legend top

const SelectionPanel = ({
    sidebarObject,
    colorMap,
    datasetColorMap,
    groupByDataset,
    selectedDataset,
    allDatasets,
}: SelectionPanelProps) => {
    const { selectionPanelOpen, setSelectionPanelOpen, listViewSelected, tableHeight, legendHeight, summaryHeight } = useUIPanelStore();
    const { isMobileLandscape } = useIsMobile();

    // Dynamic top: below the summary box + gap
    const summaryTop = isMobileLandscape ? SUMMARY_TOP_MOBILE : SUMMARY_TOP_DESKTOP;
    const selectionTop = summaryTop + summaryHeight + GAP_ABOVE;
    // Dynamic bottom: above the legend + gap
    const legendBottomOffset = listViewSelected ? tableHeight + 80 : 80;
    const selectionBottom = legendBottomOffset + legendHeight + GAP_BELOW + 12; // +12 for legend margin-bottom

    // An Apple Mail landscape (ADR-082, filescape desktop only): an item's
    // link is its .emlx file, and the useful destination is the message in
    // Apple Mail, not the file in Finder. Older desktop builds have no
    // `openMailMessage`; they keep the file behaviour below.
    const canOpenInMail =
        selectedDataset?.source_type === 'apple_mail' &&
        typeof window !== 'undefined' &&
        typeof window.electronAPI?.openMailMessage === 'function';
    const openInMail = (filePath: string) => {
        window.electronAPI?.openMailMessage?.(filePath);
    };

    // The link is dataset data (a column, a live source's path), so it is
    // never handed to window.open or an href unchecked (utils/safeHref).
    const openFile = (link: string) => {
        if (canOpenInMail) {
            openInMail(link);
        } else if (window.electronAPI && isLocalFileLink(link)) {
            // A file on this Mac: the launcher's open-file IPC checks the
            // path against the allowed roots before anything opens.
            window.electronAPI.openFile(link.replace('file://', ''));
        } else {
            // A web link opens in a new tab (the system browser on the
            // desktop); anything that is not http(s) is not opened at all.
            openExternalLink(link);
        }
    };

    const isLiveFolderDataset = selectedDataset?.data_type === 'live_folder';

    // "Reveal in Finder" exists only in the Electron build (ADR-074); in a
    // browser there is nothing to reveal, so the button is not rendered.
    const canRevealInFinder =
        isLiveFolderDataset &&
        !canOpenInMail &&
        typeof window !== 'undefined' &&
        typeof window.electronAPI?.revealInFinder === 'function';
    const revealInFinder = (filePath: string) => {
        window.electronAPI?.revealInFinder?.(filePath.replace('file://', ''));
    };

    // Nearby items are served by the v2 engine's pgvector index; a legacy
    // dataset has no such endpoint, so the list is only offered on v2.
    const isV2Dataset = selectedDataset?.settings?.engine === 'v2';
    // Selecting a neighbour goes through the same path as a Q&A citation:
    // Visualization consumes focusObjectId and selects the point on the map.
    const setFocusObjectId = useSearchQAStore((s) => s.setFocusObjectId);

    // document.opened telemetry (kiosk mode only; no-op otherwise). Fired when
    // the visitor clicks the title in the map's selection box to open the
    // document. title is free text and is stripped under the `counts` tier.
    // The title's href: a stored file's API path resolved against the app
    // server (ADR-083), or an http(s) link (or, on the desktop, a file: link
    // the launcher validates) is rendered as a link; anything else is plain
    // text.
    const titleHref = sidebarObject ? datasetLinkHref(sidebarObject.link) : null;

    const emitDocumentOpened = () => {
        if (!sidebarObject) return;
        emitTelemetryEvent({
            name: 'document.opened',
            payload: {
                document_id: sidebarObject.id,
                source: 'map_selection',
                title: sidebarObject.title,
            },
        });
    };

    return (
        <div
            className={`${styles.selectionPanel} ${
                selectionPanelOpen ? styles.panelOpen : styles.panelClosed
            }`}
            style={{ top: selectionTop, bottom: selectionBottom }}
        >
            <div className={styles.panelInner} data-selection-panel>
                <div className={styles.panelHeader}>
                    <button
                        className={styles.closeButton}
                        onClick={() => setSelectionPanelOpen(false)}
                        title="Close selection panel"
                    >
                        <FaChevronRight />
                    </button>
                    <div className={styles.sectionTitle}>Selection</div>
                </div>
                <div className={styles.panelContent}>
                    

                    <div className={styles.sectionContent}>
                    {sidebarObject !== undefined ? (
                        <>
                            <div className={styles.header}>
                                <div className={styles.title}>
                                    {isLiveFolderDataset ? (
                                        <a
                                            onClick={() => {
                                                emitDocumentOpened();
                                                openFile(sidebarObject.link);
                                            }}
                                            className={styles.link}
                                            title={canOpenInMail ? 'Open in Mail' : 'Open file'}
                                        >
                                            {sidebarObject.title}
                                        </a>
                                    ) : titleHref ? (
                                        <a
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className={styles.link}
                                            href={titleHref}
                                            onClick={emitDocumentOpened}
                                        >
                                            {sidebarObject.title}
                                        </a>
                                    ) : (
                                        <span>{sidebarObject.title}</span>
                                    )}
                                </div>
                                {(sidebarObject.image || sidebarObject.thumbnail_url) && (
                                    <img
                                        className={styles.image}
                                        src={(() => {
                                            const url = sidebarObject.image || sidebarObject.thumbnail_url || '';
                                            return url.startsWith('/') ? `${BASE_URL}${url}` : url;
                                        })()}
                                        width="200"
                                        height="200"
                                        alt={sidebarObject.title}
                                        onError={(e) => {
                                            (e.target as HTMLImageElement).style.display = 'none';
                                        }}
                                    />
                                )}
                                <div className={styles.imageCover}></div>
                            </div>

                            {canOpenInMail && sidebarObject.link && (
                                <button
                                    type="button"
                                    className={styles.revealButton}
                                    onClick={() => openInMail(sidebarObject.link)}
                                    title="Open this message in Apple Mail"
                                >
                                    Open in Mail
                                </button>
                            )}

                            {canRevealInFinder && sidebarObject.link && (
                                <button
                                    type="button"
                                    className={styles.revealButton}
                                    onClick={() => revealInFinder(sidebarObject.link)}
                                    title="Show this file in Finder"
                                >
                                    Reveal in Finder
                                </button>
                            )}

                            <div className={styles.information}>
                                {sidebarObject.text}
                            </div>

                            {isV2Dataset && (
                                <NearbyItems
                                    datasetId={sidebarObject.datasetId ?? selectedDataset.id}
                                    itemId={sidebarObject.id}
                                    onSelect={(id) => setFocusObjectId(id)}
                                />
                            )}

                            <span
                                className={styles.groupBubble}
                                // `--dot` carries the same colour for the
                                // brand sheet (Algorithmic Mirror renders the
                                // bubble as a glowing dot + mono label);
                                // inert on every other brand.
                                style={(() => {
                                    const color = colorArrayToString(
                                        groupByDataset
                                            ? datasetColorMap.get(
                                                  sidebarObject.datasetId
                                              )
                                            : colorMap.get(sidebarObject.group)
                                    );
                                    return {
                                        backgroundColor: color,
                                        ['--dot' as string]: color,
                                    } as React.CSSProperties;
                                })()}
                            >
                                {groupByDataset
                                    ? allDatasets.find(
                                          (dataset) =>
                                              dataset.id ===
                                              sidebarObject.datasetId
                                      )?.name
                                    : sidebarObject.group}
                            </span>
                            {IS_MIRROR && isTmdbSourced(sidebarObject) && (
                                // Netflix rows are described from TMDB
                                // (title lookup, poster), and TMDB's terms
                                // want their notice wherever that data shows
                                // (docs/third-party-terms.md).
                                <div className={styles.attribution}>
                                    <TmdbAttribution />
                                </div>
                            )}
                        </>
                    ) : (
                        <div className={styles.instructions}>
                            Select a data point to explore the details here...
                        </div>
                    )}
                    </div>
                </div>
            </div>
        </div>
    );
};

export default SelectionPanel;
