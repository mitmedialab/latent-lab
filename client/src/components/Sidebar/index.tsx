import React, { useState, useEffect, useRef } from 'react';
import Image from 'next/image';

import RecipeIngredient from '../RecipeIngredient';
import ToolbarPanel, { toolbarPanelStyles } from '../ToolbarPanel';
import styles from './Sidebar.module.css';
import {
    buildPrompt,
    generateNewIdea,
    stringToTitleCase,
} from './utils';

import Dataset from '@/types/Dataset';
import FullData from '@/types/FullData';
import GeneratedIdea from '@/types/GeneratedIdea';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { HiSparkles } from 'react-icons/hi2';

interface SidebarProps {
    setSidebarObject: (data: FullData) => void;
    sidebarObject: FullData | undefined;
    colorMap: Map<string, Uint8Array>;
    datasetColorMap: Map<number, Uint8Array>;
    groupByDataset: boolean;
    selectedDataset: Dataset;
    generationRecipe: Array<FullData>;
    setGenerationRecipe: React.Dispatch<React.SetStateAction<Array<FullData>>>;
    considerationDict: Map<string, string>;
    setConsiderationDict: React.Dispatch<React.SetStateAction<Map<string, string>>>;
}

const Sidebar = ({
    sidebarObject,
    colorMap,
    datasetColorMap,
    groupByDataset,
    selectedDataset,
    setSidebarObject,
    generationRecipe,
    setGenerationRecipe,
    considerationDict,
    setConsiderationDict,
}: SidebarProps) => {
    // Local generation state
    const [generatedProject, setGeneratedProject] = useState<
        GeneratedIdea | undefined
    >();

    // UI Panel store
    const { workbenchOpen } = useUIPanelStore();

    // Visualization Data store
    const { generatedProjects, setGeneratedProjects } =
        useVisualizationDataStore();

    const [generationLoading, setGenerationLoading] = useState(false);
    const [showPrompt, setShowPrompt] = useState(false);
    const [prompt, setPrompt] = useState('');
    const [sentPrompt, setSentPrompt] = useState('');
    const manuallyEdited = useRef(false);

    // Auto-build prompt when recipe or considerations change
    useEffect(() => {
        if (generationRecipe.length > 1 && !manuallyEdited.current) {
            setPrompt(buildPrompt(generationRecipe, selectedDataset, considerationDict));
        }
    }, [generationRecipe, considerationDict, selectedDataset]);

    const isSelectionInRecipe = sidebarObject
        ? generationRecipe.some((item) => item.id === sidebarObject.id)
        : true;

    const handleAddSelectionToRecipe = () => {
        if (sidebarObject && !isSelectionInRecipe) {
            setGenerationRecipe([...generationRecipe, sidebarObject]);
            considerationDict.set(sidebarObject.title, 'entirety');
            setConsiderationDict(new Map(considerationDict));
        }
    };

    return (
        <ToolbarPanel
            isOpen={workbenchOpen}
            title="Synthesis Workbench"
            icon={<HiSparkles size={20} />}
            description="Generate new ideas by combining selected data points. Click on items in the visualization to select them, then add them to your recipe. Choose what aspect to consider for each item, then click Generate to create AI-powered synthesis."
        >
            <button
                onClick={handleAddSelectionToRecipe}
                className={toolbarPanelStyles.primaryButton}
                disabled={!sidebarObject || isSelectionInRecipe}
            >
                {isSelectionInRecipe && sidebarObject
                    ? 'Selection already in recipe'
                    : 'Add current selection to recipe +'}
            </button>
            <div className={styles.generationSectionTitles}>Recipe</div>
            <div className={styles.sidebarSection}>
                <div id="recipeList" className={styles.recipeList}>
                    {generationRecipe.map((ingredient) => (
                        <RecipeIngredient
                            key={ingredient.title}
                            ingredient={ingredient}
                            colorMap={colorMap}
                            datasetColorMap={datasetColorMap}
                            groupByDataset={groupByDataset}
                            setSidebarObject={setSidebarObject}
                            considerationDict={considerationDict}
                            setConsiderationDict={setConsiderationDict}
                            remove={() =>
                                setGenerationRecipe(
                                    generationRecipe.filter(
                                        (recipeIngredient) =>
                                            recipeIngredient.title !==
                                            ingredient.title
                                    )
                                )
                            }
                        />
                    ))}
                </div>
                {generationRecipe.length <= 1 && (
                    <div className={styles.generationInstructions}>
                        {' '}
                        {'Select at least 2 '}
                        {selectedDataset.description}
                        {'s to start a generation...'}
                    </div>
                )}
            </div>
            {generationRecipe.length > 1 && (
                <>
                    <div className={styles.generationSectionTitles}>
                        Prompt
                    </div>
                    <div className={styles.promptSection}>
                        <textarea
                            className={styles.promptTextarea}
                            value={prompt}
                            onChange={(e) => {
                                manuallyEdited.current = true;
                                setPrompt(e.target.value);
                            }}
                            rows={6}
                        />
                        {generationLoading ? (
                            <button
                                className={toolbarPanelStyles.primaryButton}
                                disabled={true}
                            >
                                {'Loading...'}
                            </button>
                        ) : (
                            <button
                                onClick={() => {
                                    setSentPrompt(prompt);
                                    manuallyEdited.current = false;
                                    generateNewIdea(
                                        prompt,
                                        selectedDataset,
                                        considerationDict,
                                        setGeneratedProject,
                                        setGenerationLoading,
                                        generatedProjects,
                                        setGeneratedProjects
                                    );
                                }}
                                className={toolbarPanelStyles.primaryButton}
                            >
                                Generate{' '}
                                {stringToTitleCase(
                                    selectedDataset.description
                                )}{' '}
                                {'Idea'}
                            </button>
                        )}
                    </div>
                </>
            )}
            <div className={styles.generationSectionTitles}>
                {'Generation'}
            </div>

            <div
                className={`${styles.sidebarSection} ${styles.lastSection}`}
            >
                {generatedProject ? (
                    <>
                        <div className={styles.generationHeader}>
                            <div
                                style={{ marginTop: '10px' }}
                                className={styles.workbenchTitle}
                            >
                                {generatedProject.title}
                            </div>
                        </div>
                        {generatedProject.heroImageUrl && (
                            <img
                                className={styles.workbenchImage}
                                src={generatedProject.heroImageUrl}
                                width="100"
                                height="100"
                                alt={generatedProject.title}
                                onError={(e) => {
                                    console.error(
                                        'Image failed to load:',
                                        generatedProject.heroImageUrl
                                    );
                                    (
                                        e.target as HTMLImageElement
                                    ).style.display = 'none';
                                }}
                            />
                        )}
                        <div
                            className={styles.workbenchImageCover}
                        ></div>

                        <div className={styles.workbenchInformation}>
                            {generatedProject.description}
                        </div>

                        {showPrompt ? (
                            <>
                                <button
                                    onClick={() =>
                                        setShowPrompt(!showPrompt)
                                    }
                                    className={`${styles.addButton}`}
                                >
                                    {'Close'}
                                </button>
                                <div
                                    className={styles.promptInspection}
                                >
                                    {sentPrompt}
                                </div>{' '}
                            </>
                        ) : (
                            <>
                                <button
                                    onClick={() =>
                                        setShowPrompt(!showPrompt)
                                    }
                                    className={`${styles.addButton}`}
                                >
                                    {
                                        'What was used to generate this?'
                                    }
                                </button>
                                <div
                                    className={styles.promptClosed}
                                ></div>{' '}
                            </>
                        )}
                    </>
                ) : (
                    <div className={styles.generationInstructions}>
                        <i>
                            Generated{' '}
                            {selectedDataset.description.toLowerCase()}{' '}
                            {'ideas will appear here...'}
                        </i>
                    </div>
                )}
            </div>
        </ToolbarPanel>
    );
};

export default Sidebar;
