import React from 'react';
import styles from './Spinner.module.css';

interface SpinnerProps {
  className?: string;
  style?: React.CSSProperties;
}

const Spinner: React.FC<SpinnerProps> = ({ className = '', style }) => (
  <div
    className={`${styles.spinner} ${className}`}
    style={style}
    aria-label="Loading"
    role="status"
  />
);

export default Spinner;
