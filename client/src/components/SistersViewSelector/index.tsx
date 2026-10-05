import React from 'react';
import styles from './SistersViewSelector.module.css';
import { GEOMETRY_OPTIONS, GeometryMode } from './utils';

export interface GeometrySelectorProps {
  /**
   * The current selection, controlled by the parent.
   */
  mode: GeometryMode;
  /**
   * Callback when user changes the selection.
   */
  onModeChange: (mode: GeometryMode) => void;
}

const GeometrySelector: React.FC<GeometrySelectorProps> = ({
  mode,
  onModeChange,
}) => {
  const handleChange = (newMode: GeometryMode) => {
    onModeChange(newMode);
  };

  return (
    <div className={styles.geometry_container}>
      <div className={styles.title}>Geometry</div>

      <div className={styles.options}>
        {GEOMETRY_OPTIONS.map((opt) => (
          <label
            key={opt.value}
            className={`${styles.option} ${
              mode === opt.value ? styles.option_selected : ''
            }`}
          >
            <input
              type="radio"
              name="geometry-mode"
              value={opt.value}
              checked={mode === opt.value}
              onChange={() => handleChange(opt.value)}
              className={styles.radio_input}
            />
            <span className={styles.option_label}>{opt.label}</span>
          </label>
        ))}
      </div>
    </div>
  );
};

export default GeometrySelector;
