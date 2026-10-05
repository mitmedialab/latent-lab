import React from 'react';

import styles from './TopicControl.module.css';

interface TopicControlProps {
    numTopics: number;
    setNumTopics: (numTopics: number) => void;
    maxTopics: number;
}

const TopicControl: React.FC<TopicControlProps> = ({
    numTopics,
    setNumTopics,
    maxTopics,
}) => {
    const handleSliderChange = (event: React.ChangeEvent<HTMLInputElement>) => {
        setNumTopics(parseInt(event.target.value, 10));
    };

    return (
        <div className={styles.topicControl}>
            <label htmlFor="numTopicsSlider" className={styles.label}>
                Number of Topics: {numTopics}
            </label>
            <div className={styles.sliderWrapper}>
                <input
                    type="range"
                    id="numTopicsSlider"
                    min="1"
                    max={maxTopics}
                    value={numTopics}
                    onChange={handleSliderChange}
                    className={styles.slider}
                />
            </div>
        </div>
    );
};

export default TopicControl;
