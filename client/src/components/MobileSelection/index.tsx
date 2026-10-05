'use client';

import React from 'react';
import { CgCloseO } from 'react-icons/cg';
import styles from './MobileSelection.module.css';
import { colorArrayToString } from '../Sidebar/utils';
import Dataset from '@/types/Dataset';
import FullData from '@/types/FullData';

interface MobileSelectionProps {
    sidebarObject: FullData | undefined;
    colorMap: Map<string, Uint8Array>;
    datasetColorMap: Map<number, Uint8Array>;
    groupByDataset: boolean;
    allDatasets: Dataset[];
    topOffset: number;
    onClose: () => void;
}

const MobileSelection = ({
    sidebarObject,
    colorMap,
    datasetColorMap,
    groupByDataset,
    allDatasets,
    topOffset,
    onClose,
}: MobileSelectionProps) => {
    if (!sidebarObject) return null;

    const groupLabel = groupByDataset
        ? allDatasets.find((d) => d.id === sidebarObject.datasetId)?.name
        : sidebarObject.group;

    const groupColor = colorArrayToString(
        groupByDataset
            ? datasetColorMap.get(sidebarObject.datasetId)
            : colorMap.get(sidebarObject.group)
    );

    return (
        <div className={styles.container} style={{ top: topOffset }}>
            <span className={styles.title} title={sidebarObject.title}>
                {sidebarObject.title}
            </span>
            {groupLabel && (
                <span
                    className={styles.group}
                    style={{ backgroundColor: groupColor }}
                >
                    {groupLabel}
                </span>
            )}
            <button className={styles.closeButton} onClick={onClose} title="Clear selection">
                <CgCloseO size={14} />
            </button>
        </div>
    );
};

export default MobileSelection;
