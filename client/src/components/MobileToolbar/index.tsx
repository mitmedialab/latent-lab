'use client';

import React, { useState } from 'react';
import Image from 'next/image';
import Link from 'next/link';
import styles from './MobileToolbar.module.css';

import LogoBlack from '../../assets/ll_logo_black.png';
import { IoMdChatbubbles } from 'react-icons/io';
import { PiCursor } from 'react-icons/pi';
import { HiCursorClick } from 'react-icons/hi';
import { HiSparkles } from 'react-icons/hi2';
import { LuLasso } from 'react-icons/lu';
import { PiSelectionPlusBold } from 'react-icons/pi';
import { FaPlus, FaMinus, FaCodeCompare, FaFilter } from 'react-icons/fa6';
import { MdOutlineListAlt, MdMenu, MdClose } from 'react-icons/md';
import { FaGear } from 'react-icons/fa6';
import { GiTransform } from 'react-icons/gi';
import { FiDownload } from 'react-icons/fi';

import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useToolSelectionStore } from '@/stores/useToolSelectionStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import { useTableViewStore } from '@/stores/useTableViewStore';
import { useMetadataMap } from '@/hooks/useMetadataMap';

interface MobileToolbarProps {
    datasetName: string;
    metadata: any[];
}

const MobileToolbar = ({ datasetName, metadata }: MobileToolbarProps) => {
    const [isOpen, setIsOpen] = useState(false);
    const { objectsInList } = useVisualizationSelectionStore();
    const { columns } = useTableViewStore();
    const metadataMap = useMetadataMap(metadata);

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

    const closeAllToolbarPanels = () => {
        setQaSelected(false);
        setSettingsSelected(false);
        setWorkbenchOpen(false);
        setComparativeDatasetPanelOpen(false);
        setMetadataFiltersPanelOpen(false);
        setProjectionTransformPanelOpen(false);
    };

    const openPanel = (
        setter: (val: boolean) => void,
        current: boolean
    ) => {
        closeAllToolbarPanels();
        setter(!current);
        setIsOpen(false);
    };

    const exportToCSV = () => {
        if (columns.length === 0 || objectsInList.size === 0) return;
        const headers = columns
            .filter((col) => col.id !== 'action')
            .map((col) => col.label)
            .join(',');
        const filteredRows: any[] = Array.from(objectsInList);
        const rows = filteredRows
            .map((row: any) => {
                const md = metadataMap.get(row.id);
                return columns
                    .filter((col) => col.id !== 'action')
                    .map((col) => {
                        let value = '';
                        if (md) {
                            value = md[col.id] || '';
                        } else {
                            value = row[col.id] || '';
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

    return (
        <>
            {/* Backdrop when menu is open */}
            {isOpen && (
                <div
                    className={styles.backdrop}
                    onClick={() => setIsOpen(false)}
                />
            )}

            {/* FAB toggle button */}
            <button
                className={styles.fab}
                onClick={() => setIsOpen(!isOpen)}
                aria-label="Toggle toolbar"
            >
                {isOpen ? <MdClose size={24} /> : <MdMenu size={24} />}
            </button>

            {/* Expanded menu */}
            {isOpen && (
                <div className={styles.menu}>
                    {/* Home */}
                    <Link href="/app" className={styles.menuItem}>
                        <Image
                            src={LogoBlack}
                            alt="Home"
                            width={22}
                            height={22}
                            className={styles.logo}
                            style={{ borderRadius: 3 }}
                        />
                        <span>Home</span>
                    </Link>

                    <div className={styles.divider} />

                    {/* Selection tools */}
                    <div className={styles.sectionLabel}>Selection</div>
                    <button
                        className={`${styles.menuItem} ${cursorSelected ? styles.active : ''}`}
                        onClick={() => {
                            selectCursorOnly();
                            setIsOpen(false);
                        }}
                    >
                        <PiCursor size={20} />
                        <span>Cursor</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${!cursorSelected && !lassoSelected && !boxSelectSelected ? styles.active : ''}`}
                        onClick={() => {
                            if (!lassoSelected && !cursorSelected) {
                                selectCursorOnly();
                            } else {
                                selectSinglePointOnly();
                            }
                            setIsOpen(false);
                        }}
                    >
                        <HiCursorClick size={20} />
                        <span>Single Point</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${!cursorSelected && lassoSelected ? styles.active : ''}`}
                        onClick={() => {
                            lassoSelected ? selectCursorOnly() : selectLassoOnly();
                            setIsOpen(false);
                        }}
                    >
                        <LuLasso size={20} />
                        <span>Lasso</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${!cursorSelected && boxSelectSelected ? styles.active : ''}`}
                        onClick={() => {
                            boxSelectSelected
                                ? selectCursorOnly()
                                : selectBoxSelectOnly();
                            setIsOpen(false);
                        }}
                    >
                        <PiSelectionPlusBold size={20} />
                        <span>Box Select</span>
                    </button>

                    {!cursorSelected && (
                        <>
                            <div className={styles.divider} />
                            <button
                                className={`${styles.menuItem} ${addSelected ? styles.active : ''}`}
                                onClick={() => {
                                    setAddSelected(true);
                                    setIsOpen(false);
                                }}
                            >
                                <FaPlus size={18} />
                                <span>Add</span>
                            </button>
                            <button
                                className={`${styles.menuItem} ${!addSelected ? styles.active : ''}`}
                                onClick={() => {
                                    setAddSelected(false);
                                    setIsOpen(false);
                                }}
                            >
                                <FaMinus size={18} />
                                <span>Remove</span>
                            </button>
                        </>
                    )}

                    <div className={styles.divider} />

                    {/* Panels */}
                    <div className={styles.sectionLabel}>Panels</div>
                    <button
                        className={`${styles.menuItem} ${qaSelected ? styles.active : ''}`}
                        onClick={() => openPanel(setQaSelected, qaSelected)}
                    >
                        <IoMdChatbubbles size={20} />
                        <span>Chat</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${settingsSelected ? styles.active : ''}`}
                        onClick={() =>
                            openPanel(setSettingsSelected, settingsSelected)
                        }
                    >
                        <FaGear size={20} />
                        <span>Settings</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${metadataFiltersPanelOpen ? styles.active : ''}`}
                        onClick={() =>
                            openPanel(
                                setMetadataFiltersPanelOpen,
                                metadataFiltersPanelOpen
                            )
                        }
                    >
                        <FaFilter size={18} />
                        <span>Filters</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${comparativeDatasetPanelOpen ? styles.active : ''}`}
                        onClick={() =>
                            openPanel(
                                setComparativeDatasetPanelOpen,
                                comparativeDatasetPanelOpen
                            )
                        }
                    >
                        <FaCodeCompare size={18} />
                        <span>Compare</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${projectionTransformPanelOpen ? styles.active : ''}`}
                        onClick={() =>
                            openPanel(
                                setProjectionTransformPanelOpen,
                                projectionTransformPanelOpen
                            )
                        }
                    >
                        <GiTransform size={18} />
                        <span>Projection</span>
                    </button>
                    <button
                        className={`${styles.menuItem} ${workbenchOpen ? styles.active : ''}`}
                        onClick={() =>
                            openPanel(setWorkbenchOpen, workbenchOpen)
                        }
                    >
                        <HiSparkles size={20} />
                        <span>Workbench</span>
                    </button>

                    <div className={styles.divider} />

                    {/* Utilities */}
                    <button
                        className={`${styles.menuItem} ${listViewSelected ? styles.active : ''}`}
                        onClick={() => {
                            setListViewSelected(!listViewSelected);
                            setIsOpen(false);
                        }}
                    >
                        <MdOutlineListAlt size={20} />
                        <span>List View</span>
                    </button>
                    <button
                        className={styles.menuItem}
                        onClick={() => {
                            exportToCSV();
                            setIsOpen(false);
                        }}
                    >
                        <FiDownload size={20} />
                        <span>Export</span>
                    </button>
                </div>
            )}
        </>
    );
};

export default MobileToolbar;
