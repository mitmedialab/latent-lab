import React, { useEffect } from 'react';
import { createPortal } from 'react-dom';
import Link from 'next/link';
import Tooltip from '@mui/material/Tooltip';
import styles from './Toolbar.module.css';
import BrandLogo from '@/components/brand/BrandLogo';

import LogoBlack from '../../assets/ll_logo_black.png';
import { IoMdChatbubbles } from 'react-icons/io';
import { PiCursor } from 'react-icons/pi';
import { HiCursorClick } from 'react-icons/hi';
import { HiSparkles } from "react-icons/hi2";
import { LuLasso } from 'react-icons/lu';
import { PiSelectionPlusBold } from 'react-icons/pi';
import { FaPlus, FaMinus, FaCodeCompare, FaFilter } from 'react-icons/fa6';
import { MdOutlineListAlt } from 'react-icons/md';
import { FaGear } from "react-icons/fa6";
import { GiTransform } from 'react-icons/gi';
import { FiDownload, FiPlusCircle } from 'react-icons/fi';

import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useToolSelectionStore } from '@/stores/useToolSelectionStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import { useTableViewStore } from '@/stores/useTableViewStore';
import { useMetadataMap } from '@/hooks/useMetadataMap';
import { useKioskLockdown } from '@/hooks/useKioskLockdown';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { useMirrorMapStore } from '@/stores/useMirrorMapStore';

const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';


interface ToolbarProps {
    datasetName: string;
    metadata: any[];
}

const Toolbar = ({ datasetName, metadata }: ToolbarProps) => {
    const { objectsInList } = useVisualizationSelectionStore();
    const { columns } = useTableViewStore();
    const metadataMap = useMetadataMap(metadata);

    // Kiosk visitors are restricted to the cursor, chat, settings, and
    // metadata-filters tools; other selection tools and panels are disabled.
    const kioskLocked = useKioskLockdown();
    const toolsHost = useMirrorMapStore((s) => s.toolsHost);

    // UI Panel store
    const {
        qaSelected,
        setQaSelected,
        settingsSelected,
        setSettingsSelected,
        listViewSelected,
        setListViewSelected,
        workbenchOpen,
        setWorkbenchOpen,
        comparativeDatasetPanelOpen,
        setComparativeDatasetPanelOpen,
        metadataFiltersPanelOpen,
        setMetadataFiltersPanelOpen,
        projectionTransformPanelOpen,
        setProjectionTransformPanelOpen,
    } = useUIPanelStore();

    // Tool Selection store
    const {
        cursorSelected,
        lassoSelected,
        boxSelectSelected,
        addSelected,
        setAddSelected,
        exportSelected,
        setExportSelected,
        selectCursorOnly,
        selectLassoOnly,
        selectBoxSelectOnly,
        selectSinglePointOnly,
    } = useToolSelectionStore();
    useEffect(() => {
        const handleGlobalKeyDown = (event) => {
            const activeElement = document.activeElement;
            const isTyping =
                activeElement instanceof HTMLInputElement ||
                activeElement instanceof HTMLTextAreaElement;

            if (isTyping) {
                // Ignore keypresses if typing in an input or textarea
                return;
            }

            if (event.key === 'c' || event.key === 'C') {
                selectCursorOnly();
            } else if (event.key === 'p' || event.key === 'P') {
                if (kioskLocked) return;
                selectSinglePointOnly();
            } else if (event.key === 'l' || event.key === 'L') {
                if (kioskLocked) return;
                selectLassoOnly();
            } else if (event.key === 'b' || event.key === 'B') {
                if (kioskLocked) return;
                selectBoxSelectOnly();
            } else if (event.key === '+') {
                setAddSelected(!addSelected);
            } else if (event.key === '-') {
                setAddSelected(!addSelected);
            } else if (event.key === 'o' || event.key === 'O') {
                setQaSelected(!qaSelected);
                setSettingsSelected(false);
                setWorkbenchOpen(false);
                setComparativeDatasetPanelOpen(false);
                setMetadataFiltersPanelOpen(false);
                setProjectionTransformPanelOpen(false);
            } else if (event.key === 't' || event.key === 'T') {
                setSettingsSelected(!settingsSelected);
                setQaSelected(false);
                setWorkbenchOpen(false);
                setComparativeDatasetPanelOpen(false);
                setMetadataFiltersPanelOpen(false);
                setProjectionTransformPanelOpen(false);
            } else if (event.key === 'v' || event.key === 'V') {
                if (kioskLocked) return;
                setListViewSelected(!listViewSelected);
            } else if (event.key === 'w' || event.key === 'W') {
                if (kioskLocked) return;
                setWorkbenchOpen(!workbenchOpen);
                setQaSelected(false);
                setSettingsSelected(false);
                setComparativeDatasetPanelOpen(false);
                setMetadataFiltersPanelOpen(false);
                setProjectionTransformPanelOpen(false);
            } else if (event.key === 'd' || event.key === 'D') {
                if (kioskLocked) return;
                setComparativeDatasetPanelOpen(!comparativeDatasetPanelOpen);
                setQaSelected(false);
                setSettingsSelected(false);
                setWorkbenchOpen(false);
                setMetadataFiltersPanelOpen(false);
                setProjectionTransformPanelOpen(false);
            } else if (event.key === 'f' || event.key === 'F') {
                if (kioskLocked) return;
                setMetadataFiltersPanelOpen(!metadataFiltersPanelOpen);
                setQaSelected(false);
                setSettingsSelected(false);
                setWorkbenchOpen(false);
                setComparativeDatasetPanelOpen(false);
                setProjectionTransformPanelOpen(false);
            } else if (event.key === 'r' || event.key === 'R') {
                if (kioskLocked) return;
                setProjectionTransformPanelOpen(!projectionTransformPanelOpen);
                setQaSelected(false);
                setSettingsSelected(false);
                setWorkbenchOpen(false);
                setComparativeDatasetPanelOpen(false);
                setMetadataFiltersPanelOpen(false);
            } else if (event.key === 's' || event.key === 'S') {
                if (kioskLocked) return;
                setExportSelected(true);
                exportToCSV();
            }
        };

        const handleKeyUp = (event) => {
            if (event.key.toLowerCase() === 's') {
                setExportSelected(false);
            }
        };

        window.addEventListener('keydown', handleGlobalKeyDown);
        window.addEventListener('keyup', handleKeyUp);

        return () => {
            window.removeEventListener('keydown', handleGlobalKeyDown);
            window.removeEventListener('keyup', handleKeyUp);
        };
    }, [
        cursorSelected,
        lassoSelected,
        boxSelectSelected,
        addSelected,
        qaSelected,
        settingsSelected,
        listViewSelected,
        workbenchOpen,
        comparativeDatasetPanelOpen,
        metadataFiltersPanelOpen,
        projectionTransformPanelOpen,
        kioskLocked,
    ]);

    const exportToCSV = () => {
        if (columns.length === 0 || objectsInList.size === 0) return;

        const headers = columns
            .filter((col) => col.id !== 'action')
            .map((col) => col.label)
            .join(',');

        const filteredRows = Array.from(objectsInList);

        const rows = filteredRows
            .map((row) => {
                const metadata = metadataMap.get(row.id);

                return columns
                    .filter((col) => col.id !== 'action')
                    .map((col) => {
                        let value = '';

                        if (metadata) {
                            value = metadata[col.id] || ''; // Get from metadataMap
                        } else {
                            value = row[col.id] || ''; // Get from objectsInList
                        }

                        return value
                            .toString()
                            .replace(/,/g, '')
                            .replace(/\n/g, '');
                    })
                    .join(',');
            })
            .join('\n');

        const csvContent = `data:text/csv;charset=utf-8,${headers}\n${rows}`;
        const encodedUri = encodeURI(csvContent);
        const link = document.createElement('a');
        link.setAttribute('href', encodedUri);
        link.setAttribute('download', `${datasetName}.csv`);
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
    };

    const rail = (
        <>
            <div className={styles.wrapper} data-fs-surface="toolbar">
                <Tooltip title="Home" placement="right">
                    {kioskLocked ? (
                        <span
                            className={styles.logoLink}
                            aria-disabled="true"
                            style={{ opacity: 0.35, cursor: 'not-allowed', pointerEvents: 'none' }}
                        >
                            <BrandLogo
                                size={40}
                                platformSrc={LogoBlack}
                                className={styles.logo}
                                style={{ borderRadius: 5 }}
                            />
                        </span>
                    ) : (
                        <Link href="/app" className={styles.logoLink}>
                            <BrandLogo
                                size={40}
                                platformSrc={LogoBlack}
                                className={styles.logo}
                                style={{ borderRadius: 5 }}
                            />
                        </Link>
                    )}
                </Tooltip>
                <div className={styles.line}></div>
                <Tooltip title="Cursor (C)" placement="right">
                    <button
                        className={
                            cursorSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        onClick={() => selectCursorOnly()}
                    >
                        {' '}
                        <PiCursor size={30} />
                    </button>
                </Tooltip>
                <Tooltip title="Single Point (P)" placement="right">
                    <button
                        className={
                            !cursorSelected && !lassoSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            if (!lassoSelected && !cursorSelected) {
                                selectCursorOnly();
                            } else {
                                selectSinglePointOnly();
                            }
                        }}
                    >
                        {' '}
                        <HiCursorClick size={30} />
                    </button>
                </Tooltip>
                <Tooltip title="Lasso (L)" placement="right">
                    <button
                        className={
                            !cursorSelected && lassoSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            if (lassoSelected) {
                                selectCursorOnly();
                            } else {
                                selectLassoOnly();
                            }
                        }}
                    >
                        {' '}
                        <LuLasso size={30} />
                    </button>
                </Tooltip>
                <Tooltip title="Box Select (B)" placement="right">
                    <button
                        className={
                            !cursorSelected && boxSelectSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            if (boxSelectSelected) {
                                selectCursorOnly();
                            } else {
                                selectBoxSelectOnly();
                            }
                        }}
                    >
                        {' '}
                        <PiSelectionPlusBold size={30} />
                    </button>
                </Tooltip>
                {!cursorSelected && (
                    <>
                        <div className={styles.line}></div>
                        <Tooltip title="Add (+)" placement="right">
                            <button
                                className={
                                    addSelected
                                        ? `${styles.selected}`
                                        : `${styles.iconButton}`
                                }
                                onClick={() => setAddSelected(!addSelected)}
                            >
                                {' '}
                                <FaPlus size={30} />
                            </button>
                        </Tooltip>
                        <Tooltip title="Remove (-)" placement="right">
                            <button
                                className={
                                    !addSelected
                                        ? `${styles.selected}`
                                        : `${styles.iconButton}`
                                }
                                onClick={() => setAddSelected(!addSelected)}
                            >
                                {' '}
                                <FaMinus />
                            </button>
                        </Tooltip>
                    </>
                )}
                <div className={styles.line}></div>
                <Tooltip title="Chat (O)" placement="right">
                    <button
                        className={
                            qaSelected && !settingsSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        onClick={() => {
                            setQaSelected(!qaSelected);
                            setSettingsSelected(false);
                            setWorkbenchOpen(false);
                            setComparativeDatasetPanelOpen(false);
                            setMetadataFiltersPanelOpen(false);
                            setProjectionTransformPanelOpen(false);
                        }}
                    >
                        {' '}
                        <IoMdChatbubbles size={30} />
                    </button>
                </Tooltip>
                <Tooltip title="Settings (T)" placement="right">
                    <button
                        className={
                            settingsSelected && !qaSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        onClick={() => {
                            setSettingsSelected(!settingsSelected);
                            setQaSelected(false);
                            setWorkbenchOpen(false);
                            setComparativeDatasetPanelOpen(false);
                            setMetadataFiltersPanelOpen(false);
                            setProjectionTransformPanelOpen(false);
                        }}
                    >
                        {' '}
                        <FaGear size={30} />
                    </button>
                </Tooltip>
                <Tooltip title="Metadata Filters (F)" placement="right">
                    <button
                        className={
                            metadataFiltersPanelOpen
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            setMetadataFiltersPanelOpen(!metadataFiltersPanelOpen);
                            setQaSelected(false);
                            setSettingsSelected(false);
                            setWorkbenchOpen(false);
                            setComparativeDatasetPanelOpen(false);
                            setProjectionTransformPanelOpen(false);
                        }}
                    >
                        {' '}
                        <FaFilter size={26} />
                    </button>
                </Tooltip>
                <Tooltip title="Add Comparative Dataset (D)" placement="right">
                    <button
                        className={
                            comparativeDatasetPanelOpen
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            setComparativeDatasetPanelOpen(!comparativeDatasetPanelOpen);
                            setQaSelected(false);
                            setSettingsSelected(false);
                            setWorkbenchOpen(false);
                            setMetadataFiltersPanelOpen(false);
                            setProjectionTransformPanelOpen(false);
                        }}
                    >
                        {' '}
                        <FaCodeCompare size={28} />
                    </button>
                </Tooltip>
                <Tooltip title="Projection Transform (R)" placement="right">
                    <button
                        className={
                            projectionTransformPanelOpen
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            setProjectionTransformPanelOpen(!projectionTransformPanelOpen);
                            setQaSelected(false);
                            setSettingsSelected(false);
                            setWorkbenchOpen(false);
                            setComparativeDatasetPanelOpen(false);
                            setMetadataFiltersPanelOpen(false);
                        }}
                    >
                        {' '}
                        <GiTransform size={28} />
                    </button>
                </Tooltip>
                <Tooltip title="Workbench (W)" placement="right">
                    <button
                        className={
                            workbenchOpen
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            setWorkbenchOpen(!workbenchOpen);
                            setQaSelected(false);
                            setSettingsSelected(false);
                            setComparativeDatasetPanelOpen(false);
                            setMetadataFiltersPanelOpen(false);
                            setProjectionTransformPanelOpen(false);
                        }}
                    >
                        <HiSparkles size={30} />
                    </button>
                </Tooltip>
                <div className={styles.line}></div>
                                <Tooltip title="List View (V)" placement="right">
                    <button
                        className={
                            listViewSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={() => {
                            setListViewSelected(!listViewSelected);
                        }}
                    >
                        {' '}
                        <MdOutlineListAlt />
                    </button>
                </Tooltip>
                <Tooltip title="Export (S)" placement="right">
                    <button
                        className={
                            exportSelected
                                ? `${styles.selected}`
                                : `${styles.iconButton}`
                        }
                        disabled={kioskLocked}
                        onClick={exportToCSV}
                        onMouseDown={() => setExportSelected(true)}
                        onMouseUp={() => setExportSelected(false)}
                        onMouseLeave={() => setExportSelected(false)}
                    >
                        <FiDownload size={30} />
                    </button>
                </Tooltip>
            </div>
        </>
    );

    // Algorithmic Mirror (ADR-074): the map has no rail; the same tools sit
    // in the settings popover of the HUD (brand/mirror/MapHud), which hands
    // its slot over through the store. The shortcuts above stay live either
    // way, since this component stays mounted.
    if (IS_MIRROR) return toolsHost ? createPortal(rail, toolsHost) : null;
    return rail;
};

export default Toolbar;
