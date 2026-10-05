import React, { useState } from 'react';
import { useRouter } from 'next/navigation';
import Tooltip from '@mui/material/Tooltip';
import { FaCirclePlus, FaArrowRightArrowLeft } from 'react-icons/fa6';
import { FaCodeCompare } from "react-icons/fa6";
import { FaSearch } from 'react-icons/fa';
import { CgCloseO } from 'react-icons/cg';

import ToolbarPanel, { toolbarPanelStyles } from '../ToolbarPanel';
import ConvergenceLensSection from './ConvergenceLensSection';
import styles from './ComparativeDatasetPanel.module.css';

import Dataset from '@/types/Dataset';
import { useUIPanelStore } from '@/stores/useUIPanelStore';

interface ComparativeDatasetPanelProps {
    selectedDataset: Dataset;
    allDatasets: Dataset[];
    addDatasets: (datasetIds: number[]) => void;
    loadingNewDatasets: boolean;
    selectedDatasets: number[];
    setSelectedDatasets: React.Dispatch<React.SetStateAction<number[]>>;
}

enum DatasetSelectionTabs {
    All = 'All',
    Private = 'Private',
    Public = 'Public',
}

const ComparativeDatasetPanel = ({
    selectedDataset,
    allDatasets,
    addDatasets,
    loadingNewDatasets,
    selectedDatasets,
    setSelectedDatasets,
}: ComparativeDatasetPanelProps) => {
    const { comparativeDatasetPanelOpen } = useUIPanelStore();
    const router = useRouter();

    const [datasetSelectionTabs, setDatasetSelectionTab] =
        useState<DatasetSelectionTabs>(DatasetSelectionTabs.All);
    const [searchQuery, setSearchQuery] = useState('');

    // Invert the comparison: the clicked overlay becomes the base map. We
    // navigate to that dataset's page and carry the current base (plus any
    // other overlaid datasets) along as ?overlay= params, which
    // features/visualization.tsx re-applies as overlays after the new page
    // loads.
    const handleInvert = (overlayDataset: Dataset) => {
        if (loadingNewDatasets) return;
        const carriedSlugs = [
            selectedDataset.slug,
            ...selectedDatasets
                .filter((id) => id !== overlayDataset.id)
                .map((id) => allDatasets.find((d) => d.id === id)?.slug)
                .filter((slug): slug is string => Boolean(slug)),
        ];
        const params = new URLSearchParams();
        carriedSlugs.forEach((slug) => params.append('overlay', slug));
        router.push(`/${overlayDataset.slug}?${params.toString()}`);
    };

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
        <ToolbarPanel
            isOpen={comparativeDatasetPanelOpen}
            title="Add Comparative Dataset"
            icon={<FaCodeCompare size={20} />}
            description="Overlay additional datasets onto your current visualization for comparison. Select datasets from the list below to add them. Click the X next to a dataset to remove it from the comparison."
        >
            {/* Target Dataset */}
            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>Target Dataset</div>
                <div className={styles.datasetItem}>
                    <div className={styles.datasetItemText}>
                        {selectedDataset.name}
                    </div>
                </div>
            </div>

            <div className={toolbarPanelStyles.divisor}></div>

            {/* Selected Comparison Datasets */}
            {selectedDatasets.length > 0 && (
                <>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <div className={toolbarPanelStyles.sectionTitle}>
                            Comparison Datasets
                        </div>
                        <div className={styles.selectedDatasetsContainer}>
                            {selectedDatasets.map((datasetId) => {
                                const dataset = allDatasets.find(
                                    (d) => d.id === datasetId
                                );
                                return (
                                    dataset && (
                                        <div
                                            key={dataset.id}
                                            className={styles.datasetItem}
                                        >
                                            <div
                                                className={
                                                    styles.datasetItemText
                                                }
                                            >
                                                {dataset.name}
                                            </div>
                                            <div
                                                className={
                                                    styles.datasetItemActions
                                                }
                                            >
                                                <Tooltip
                                                    title="Make base map"
                                                    placement="top"
                                                >
                                                    <button
                                                        className={
                                                            styles.invertButton
                                                        }
                                                        onClick={() =>
                                                            handleInvert(
                                                                dataset
                                                            )
                                                        }
                                                        disabled={
                                                            loadingNewDatasets
                                                        }
                                                        aria-label={`Make ${dataset.name} the base map`}
                                                    >
                                                        <FaArrowRightArrowLeft
                                                            size={13}
                                                        />
                                                    </button>
                                                </Tooltip>
                                                <CgCloseO
                                                    size={14}
                                                    onClick={() =>
                                                        handleOnChange(
                                                            dataset.id
                                                        )
                                                    }
                                                    className={
                                                        styles.removeIcon
                                                    }
                                                />
                                            </div>
                                        </div>
                                    )
                                );
                            })}
                        </div>
                    </div>
                    <div className={toolbarPanelStyles.divisor}></div>
                </>
            )}

            {/* Convergence Lens — only meaningful for exactly one overlay
                (two datasets displayed); >1 overlay is out of v1 scope. */}
            {selectedDatasets.length === 1 && (
                <ConvergenceLensSection
                    primaryDatasetId={selectedDataset.id}
                    primaryDatasetName={selectedDataset.name}
                    overlayDatasetIds={selectedDatasets}
                    overlayDatasetName={
                        allDatasets.find((d) => d.id === selectedDatasets[0])
                            ?.name ?? 'Comparison dataset'
                    }
                />
            )}

            {/* Dataset Selection Tabs */}
            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>Available Datasets</div>
                <div className={styles.tabsContainer}>
                    {Object.values(DatasetSelectionTabs).map((tab) => (
                        <div
                            key={tab}
                            className={`${styles.tab} ${
                                datasetSelectionTabs === tab
                                    ? styles.tabActive
                                    : styles.tabInactive
                            }`}
                            onClick={() => setDatasetSelectionTab(tab)}
                        >
                            {tab}
                        </div>
                    ))}
                </div>

                {/* Search Bar */}
                <div className={styles.searchContainer}>
                    <FaSearch className={styles.searchIcon} />
                    <input
                        type="text"
                        className={styles.searchInput}
                        placeholder="Search datasets..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                    />
                    {searchQuery && (
                        <CgCloseO
                            className={styles.searchClear}
                            onClick={() => setSearchQuery('')}
                        />
                    )}
                </div>

                {/* Dataset List */}
                <div className={styles.datasetList}>
                    {loadingNewDatasets ? (
                        <span className={toolbarPanelStyles.loadingText}>Loading...</span>
                    ) : (
                        allDatasets.map((dataset) => {
                            let shouldDisplay =
                                !selectedDatasets.includes(dataset.id) &&
                                selectedDataset.id !== dataset.id;

                            // Filter by tab selection
                            switch (datasetSelectionTabs) {
                                case DatasetSelectionTabs.Private:
                                    shouldDisplay =
                                        shouldDisplay &&
                                        dataset.public === false;
                                    break;
                                case DatasetSelectionTabs.Public:
                                    shouldDisplay =
                                        shouldDisplay &&
                                        dataset.public === true;
                                    break;
                                default:
                                    break;
                            }

                            // Filter by search query
                            if (searchQuery.trim()) {
                                shouldDisplay =
                                    shouldDisplay &&
                                    dataset.name.toLowerCase().includes(searchQuery.toLowerCase().trim());
                            }

                            if (shouldDisplay) {
                                return (
                                    <div
                                        key={dataset.id}
                                        onClick={() =>
                                            handleOnChange(dataset.id)
                                        }
                                        className={styles.datasetListItem}
                                    >
                                        <div
                                            className={
                                                styles.datasetListItemText
                                            }
                                        >
                                            {dataset.name}
                                        </div>
                                        <FaCirclePlus
                                            size={14}
                                            className={styles.addIcon}
                                        />
                                    </div>
                                );
                            }
                            return null;
                        })
                    )}
                </div>
            </div>
        </ToolbarPanel>
    );
};

export default ComparativeDatasetPanel;
