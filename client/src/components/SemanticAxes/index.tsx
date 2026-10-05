import React, {
    useState,
    useImperativeHandle,
    forwardRef,
} from 'react';
import styles from './SemanticAxes.module.css';
import { changeAxes, fetchTimeSeriesData } from './utils';
import Data from '@/types/Data';
import Dataset from '@/types/Dataset';
import { useTimelineStore } from '@/stores/useTimelineStore';
import { useSemanticAxesStore } from '@/stores/useSemanticAxesStore';
import { useUIPanelStore } from '@/stores/useUIPanelStore';

interface SemanticAxesProps {
    dataset: Dataset;
    data: Array<Data>;
    setData: (data: Array<Data>) => void;
}

export interface SemanticAxesHandle {
    reset: () => void;
}

const SemanticAxes = forwardRef<SemanticAxesHandle, SemanticAxesProps>(
    ({ dataset, data, setData }, ref) => {
        // Timeline store
        const { timeWindow, setTimeWindow } = useTimelineStore();

        // UI Panel store
        const { tableHeight, listViewSelected } = useUIPanelStore();

        // Semantic Axes store. The pre-projection snapshot (originalData)
        // lives in the store so the chat agent's set_semantic_axes action and
        // this panel share it — Reset works no matter which of the two
        // applied the projection (ADR-065).
        const {
            semanticAxesActive,
            setSemanticAxesActive,
            setXAxis,
            setYAxis,
            isSemanticAxesSubmitting: isSubmitting,
            setIsSemanticAxesSubmitting: setIsSubmitting,
            captureOriginalData,
            clearOriginalData,
        } = useSemanticAxesStore();
        useImperativeHandle(ref, () => ({
            reset: handleReset,
        }));
        const [localXAxis, setLocalXAxis] = useState('');
        const [localYAxis, setLocalYAxis] = useState('');
        const [useTimeAxis, setUseTimeAxis] = useState(false);

        const handleToggleTimeAxis = () => {
            setUseTimeAxis(!useTimeAxis);
            setLocalXAxis('');
        };

        const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
            e.preventDefault();
            setIsSubmitting(true);

            // Save original coordinates before transformation (no-op if a
            // snapshot already exists from an earlier projection).
            captureOriginalData(data);

            if (useTimeAxis) {
                setSemanticAxesActive(true);
                setXAxis('time');
                setYAxis(localYAxis);

                console.log('Fetching time series data...');

                const newData = await fetchTimeSeriesData(
                    dataset,
                    localYAxis,
                    timeWindow
                );
                setData(newData);
            } else {
                let updatedXAxis = localXAxis;
                let updatedYAxis = localYAxis;

                if (!updatedXAxis && !updatedYAxis) {
                    setSemanticAxesActive(false);
                    setIsSubmitting(false);
                    return;
                }

                if (!updatedXAxis) updatedXAxis = updatedYAxis;
                if (!updatedYAxis) updatedYAxis = updatedXAxis;

                setSemanticAxesActive(true);
                setXAxis(updatedXAxis);
                setYAxis(updatedYAxis);

                const newData = await changeAxes(
                    dataset,
                    updatedXAxis,
                    updatedYAxis,
                    data
                );
                const updatedData = data.map((d) => {
                    const match = newData.find(
                        (nd) => nd.object_id === d.object_id
                    );
                    return match ? { ...d, x: match.x, y: match.y } : d;
                });
                setData(updatedData);
            }

            setIsSubmitting(false);
        };

        const handleReset = () => {
            const original = useSemanticAxesStore.getState().originalData;
            if (original) {
                setData(original.map((d) => ({ ...d })));
            }
            clearOriginalData();

            setSemanticAxesActive(false);
            setXAxis('');
            setYAxis('');
            setLocalXAxis('');
            setLocalYAxis('');
            setUseTimeAxis(false);
            setTimeWindow('years');
        };

        return (
            <div className={styles.semantic_axes_container}>
                <form onSubmit={handleSubmit} className={styles.form}>
                    <label className={styles.checkbox_label}>
                        <input
                            type="checkbox"
                            checked={useTimeAxis}
                            onChange={handleToggleTimeAxis}
                        />
                        Use Time for X Axis
                        {isSubmitting && <div className={styles.spinner}></div>}
                    </label>

                    <label className={styles.label}>
                        X
                        {useTimeAxis ? (
                            <select
                                value={timeWindow}
                                onChange={(e) =>
                                    setTimeWindow(
                                        e.target.value as 'years' | 'months'
                                    )
                                }
                                className={styles.input_box}
                                style={{
                                    height: '27.5px',
                                    margin: '0px',
                                    marginLeft: '14px',
                                }}
                            >
                                <option value="years">Years</option>
                                <option value="months">Months</option>
                            </select>
                        ) : (
                            <input
                                type="text"
                                placeholder="'digital'"
                                value={localXAxis}
                                onChange={(e) => setLocalXAxis(e.target.value)}
                                className={styles.input_box}
                            />
                        )}
                    </label>

                    <label className={styles.label}>
                        Y
                        <input
                            type="text"
                            placeholder="'impactful'"
                            value={localYAxis}
                            onChange={(e) => setLocalYAxis(e.target.value)}
                            className={styles.input_box}
                        />
                    </label>

                    <div className={styles.buttons}>
                        <button
                            type="submit"
                            className={styles.submit_button}
                            disabled={isSubmitting}
                        >
                            Submit
                        </button>
                        <button
                            type="button"
                            className={styles.reset_button}
                            onClick={handleReset}
                            disabled={!semanticAxesActive || isSubmitting}
                        >
                            Reset
                        </button>
                    </div>
                </form>
            </div>
        );
    }
);

export default SemanticAxes;
