import React from 'react';

import { colorArrayToString } from '../Sidebar/utils';

import styles from './RecipeIngredient.module.css';

import FullData from '@/types/FullData';

interface RecipeIngredientProps {
    ingredient: FullData;
    remove: () => void;
    considerationDict: Map<string, string>;
    setConsiderationDict: (val: Map<string, string>) => void;
    colorMap: Map<string, Uint8Array>;
    datasetColorMap: Map<number, Uint8Array>;
    groupByDataset: boolean;
    setSidebarObject: (data: FullData) => void;
}

const RecipeIngredient = ({
    ingredient,
    colorMap,
    datasetColorMap,
    groupByDataset,
    remove,
    considerationDict,
    setConsiderationDict,
    setSidebarObject,
}: RecipeIngredientProps) => {
    const handleChange = (target: string) => {
        const updated = new Map(considerationDict);
        updated.set(ingredient.title, target);
        setConsiderationDict(updated);
    };

    return (
        <div className={styles.bubble}>
            <div className={styles.titleRow}>
                <span
                    className={styles.colorIndicator}
                    style={{
                        backgroundColor: colorArrayToString(
                            groupByDataset
                                ? datasetColorMap.get(ingredient.datasetId)
                                : colorMap.get(ingredient.group)
                        ),
                    }}
                />
                <span
                    className={styles.title}
                    onClick={() => setSidebarObject(ingredient)}
                >
                    {ingredient.title}
                </span>
                <button className={styles.removeButton} onClick={remove}>
                    X
                </button>
            </div>
            <div className={styles.controlsRow}>
                <span className={styles.considerLabel}>Consider the</span>
                <select
                    onChange={(event) => handleChange(event.target.value)}
                    className={styles.select}
                >
                    <option value="entirety">Entirety</option>
                    <option value="technology">Technology</option>
                    <option value="problem statement">Problem Statement</option>
                    <option value="community">Community</option>
                </select>
            </div>
        </div>
    );
};

export default RecipeIngredient;
