import React, { useRef } from 'react';
import { GiTransform } from 'react-icons/gi';
import { DisplayModeOptions } from '../Settings/types/DisplayMode';
import SettingsProperties from '../Settings/types/Settings';
import SettingsDropdown from '../Settings/settingsDropdown';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import SemanticAxes, { SemanticAxesHandle } from '@/components/SemanticAxes';
import SistersViewSelector from '@/components/SistersViewSelector';
import LatentManipulation from '@/components/LatentManipulation';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useVisualizationConfigStore } from '@/stores/useVisualizationConfigStore';
import { useVisualizationSelectionStore } from '@/stores/useVisualizationSelectionStore';
import ToolbarPanel, { toolbarPanelStyles } from '../ToolbarPanel';
import styles from '../Settings/Settings.module.css';

interface ProjectionTransformProps {
    dataset: Dataset;
    data: Array<Data>;
    setData: (data: Array<Data>) => void;
}

const ProjectionTransform = ({ dataset, data, setData }: ProjectionTransformProps) => {
    const { projectionTransformPanelOpen } = useUIPanelStore();

    const {
        displayMode,
        setDisplayMode,
        setUseClusterTopic,
        setUseClustering,
    } = useVisualizationConfigStore();

    const settingsRef = useRef<SettingsProperties>({
        displayMode: displayMode,
    });

    const { geometryMode, setGeometryMode } = useVisualizationSelectionStore();

    const semanticAxesRef = useRef<SemanticAxesHandle | null>(null);

    return (
        <ToolbarPanel
            isOpen={projectionTransformPanelOpen}
            title="Projection Transform"
            icon={<GiTransform size={20} />}
            description="Change the projection layout including topological map, organized grid, semantic axes, and sisters view."
        >
            <div className={toolbarPanelStyles.sectionContainer}>
                <div className={toolbarPanelStyles.sectionTitle}>
                    Visualization Options
                </div>
                <SettingsDropdown
                    title={'Display Mode'}
                    updateSettingsRef={(newValue) => {
                        settingsRef.current.displayMode = newValue;
                    }}
                    options={DisplayModeOptions}
                    initialSelected={settingsRef.current.displayMode}
                    tooltipContent={
                        <div style={{ padding: '8px', maxWidth: '300px' }}>
                            <p style={{ margin: '0 0 8px 0' }}><strong>Topological Map:</strong> Default view showing data points positioned by their semantic similarity. Similar items cluster together naturally.</p>
                            <p style={{ margin: '0 0 8px 0' }}><strong>Organized Grid:</strong> Data organized into a structured grid layout based on topics, making it easier to browse by category.</p>
                            <p style={{ margin: '0 0 8px 0' }}><strong>Semantic Axes:</strong> Position data along custom semantic dimensions. Define your own X and Y axes to explore relationships.</p>
                            <p style={{ margin: '0' }}><strong>View Sisters:</strong> Visualize related data points (sisters) that share common attributes, shown as connected groups.</p>
                        </div>
                    }
                />
                <button
                    onClick={() => {
                        if (
                            settingsRef.current.displayMode !== 'Semantic Axes'
                        ) {
                            semanticAxesRef.current?.reset();
                        }
                        if (
                            settingsRef.current.displayMode !==
                            'Topological Map'
                        ) {
                            setUseClusterTopic(false);
                            setUseClustering(false);
                        }
                        setDisplayMode(settingsRef.current.displayMode);
                    }}
                    className={toolbarPanelStyles.applyButton}
                >
                    Apply
                </button>
                {settingsRef.current.displayMode === 'Semantic Axes' && (
                    <div className={styles.semanticAxesBox}>
                        <SemanticAxes
                            ref={semanticAxesRef}
                            dataset={dataset}
                            data={data}
                            setData={setData}
                        />
                    </div>
                )}
                {settingsRef.current.displayMode === 'View Sisters' && (
                    <div className={styles.semanticAxesBox}>
                        <SistersViewSelector
                            mode={geometryMode}
                            onModeChange={setGeometryMode}
                        />
                    </div>
                )}
            </div>

            {displayMode === 'Topological Map' && (
                <>
                    <div className={toolbarPanelStyles.divisor}></div>
                    <div className={toolbarPanelStyles.sectionContainer}>
                        <LatentManipulation dataset={dataset} />
                    </div>
                </>
            )}

            <div className={toolbarPanelStyles.divisor}></div>
        </ToolbarPanel>
    );
};

export default ProjectionTransform;
