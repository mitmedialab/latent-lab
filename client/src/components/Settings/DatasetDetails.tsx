import React, { useId, useMemo, useState } from 'react';
import { FaChevronRight } from 'react-icons/fa6';

import Dataset, { DatasetSettings } from '@/types/Dataset';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import { BUILT_IN_COLOR_BY_FIELD } from '@/utils/colorBy';
import { toolbarPanelStyles } from '../ToolbarPanel';
import { buildDatasetDetails, DetailRow } from './datasetDetailsRows';
import styles from './Settings.module.css';

interface DatasetDetailsProps {
    dataset: Dataset;
    /** The record's settings merged with the owner's live-edited copy. */
    settings: DatasetSettings;
    /** Open on mount (tests); collapsed by default. */
    defaultOpen?: boolean;
}

const GROUP_LABEL = ACTIVE_BRAND.slug === 'mirror' ? 'Platform' : 'Group';

const renderValue = (row: DetailRow) => {
    if (Array.isArray(row.value)) {
        return (
            <span className={styles.detailChips}>
                {row.value.map((v) => (
                    <span key={v} className={styles.detailChip}>
                        {v}
                    </span>
                ))}
            </span>
        );
    }
    return (
        <span className={row.mono ? styles.detailMono : undefined}>
            {row.value}
        </span>
    );
};

/**
 * "Dataset Details" (ADR-079): an expandable, read-only summary of every
 * choice that mapped this dataset — source and engine, the models, the
 * topic / clustering knobs, image handling, ingest filters and the owner's
 * viewing defaults — grouped and labelled in plain words. Collapsed by
 * default so the panel's controls stay where they were.
 */
const DatasetDetails = ({
    dataset,
    settings,
    defaultOpen = false,
}: DatasetDetailsProps) => {
    const [open, setOpen] = useState(defaultOpen);
    const bodyId = useId();

    const groups = useMemo(
        () =>
            buildDatasetDetails(dataset, settings, {
                groupLabel: GROUP_LABEL,
                builtInColorBy: BUILT_IN_COLOR_BY_FIELD,
            }),
        [dataset, settings]
    );

    return (
        <div className={toolbarPanelStyles.sectionContainer}>
            <button
                type="button"
                className={`${styles.detailsToggle} ${open ? styles.detailsToggleOpen : ''}`}
                onClick={() => setOpen((v) => !v)}
                aria-expanded={open}
                aria-controls={bodyId}
            >
                <span className={toolbarPanelStyles.sectionTitle}>
                    Dataset Details
                </span>
                <span className={styles.detailsToggleHint}>
                    {open ? 'hide' : 'how this map was made'}
                </span>
                <FaChevronRight
                    className={styles.detailsChevron}
                    size={11}
                    aria-hidden="true"
                />
            </button>
            {open && (
                <div
                    id={bodyId}
                    className={styles.detailsBody}
                    data-testid="dataset-details"
                >
                    <div className={styles.detailsName} title={dataset.name}>
                        {dataset.name}
                    </div>
                    {groups.map((group) => (
                        <section
                            key={group.key}
                            className={styles.detailsGroup}
                            aria-label={group.title}
                        >
                            <div className={styles.detailsGroupTitle}>
                                {group.title}
                            </div>
                            <dl className={styles.detailsRows}>
                                {group.rows.map((row) => (
                                    <React.Fragment key={row.label}>
                                        <dt>{row.label}</dt>
                                        <dd>{renderValue(row)}</dd>
                                    </React.Fragment>
                                ))}
                            </dl>
                        </section>
                    ))}
                </div>
            )}
        </div>
    );
};

export default DatasetDetails;
