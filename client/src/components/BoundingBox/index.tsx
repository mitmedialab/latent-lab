// BoundingBox.tsx — Rectangular selection tool
import React, { useState, useRef } from 'react';
import { DeckGLRef } from '@deck.gl/react';
import styles from '../Lasso/Lasso.module.css';

export interface BoundingBoxProps {
  deckRef: React.RefObject<DeckGLRef>;
  data: Array<{ x: number; y: number; [key: string]: any }>;
  onComplete: (selectedData: any[]) => void;
  theme?: 'dark' | 'light';
}

const BoundingBox: React.FC<BoundingBoxProps> = ({ deckRef, data, onComplete, theme = 'dark' }) => {
  const [origin, setOrigin] = useState<{ x: number; y: number } | null>(null);
  const [current, setCurrent] = useState<{ x: number; y: number } | null>(null);
  const [isDrawing, setIsDrawing] = useState(false);
  const overlayRef = useRef<HTMLDivElement>(null);

  const strokeColor = theme === 'dark' ? 'white' : 'black';
  const fillColor = 'rgba(59, 130, 246, 0.15)';

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const rect = overlayRef.current?.getBoundingClientRect();
    if (!rect) return;
    const pt = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    setOrigin(pt);
    setCurrent(pt);
    setIsDrawing(true);
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isDrawing) return;
    e.preventDefault();
    e.stopPropagation();
    const rect = overlayRef.current?.getBoundingClientRect();
    if (!rect) return;
    setCurrent({ x: e.clientX - rect.left, y: e.clientY - rect.top });
  };

  const handleMouseUp = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isDrawing || !origin || !current) return;
    e.preventDefault();
    e.stopPropagation();
    setIsDrawing(false);

    // Compute bounding rect in screen coords
    const minSX = Math.min(origin.x, current.x);
    const maxSX = Math.max(origin.x, current.x);
    const minSY = Math.min(origin.y, current.y);
    const maxSY = Math.max(origin.y, current.y);

    // Need minimum size to count as a selection
    if (maxSX - minSX < 5 && maxSY - minSY < 5) return;

    const deck = deckRef.current?.deck;
    if (!deck) {
      console.warn('Deck instance not found in BoundingBox.');
      return;
    }
    const viewport = deck.getViewports()[0];

    const selected = data.filter((obj) => {
      const [sx, sy] = viewport.project([obj.x, obj.y]);
      return sx >= minSX && sx <= maxSX && sy >= minSY && sy <= maxSY;
    });

    onComplete(selected);
  };

  // Compute rect dimensions for rendering
  const rectX = origin && current ? Math.min(origin.x, current.x) : 0;
  const rectY = origin && current ? Math.min(origin.y, current.y) : 0;
  const rectW = origin && current ? Math.abs(current.x - origin.x) : 0;
  const rectH = origin && current ? Math.abs(current.y - origin.y) : 0;

  return (
    <div
      ref={overlayRef}
      className={styles.lassoOverlay}
      onMouseDown={handleMouseDown}
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onClick={(e) => e.stopPropagation()}
    >
      <svg className={styles.lassoSvg}>
        {(isDrawing || (origin && current)) && rectW > 0 && rectH > 0 && (
          <rect
            x={rectX}
            y={rectY}
            width={rectW}
            height={rectH}
            style={{
              fill: fillColor,
              stroke: strokeColor,
              strokeWidth: 2,
              strokeDasharray: '6 4',
            }}
          />
        )}
      </svg>
    </div>
  );
};

export default BoundingBox;
