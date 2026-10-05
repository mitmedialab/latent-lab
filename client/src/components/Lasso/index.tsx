// Lasso.tsx
import React, { useState, useRef } from 'react';
import { DeckGLRef } from '@deck.gl/react';
import styles from './Lasso.module.css';

export interface LassoProps {
  deckRef: React.RefObject<DeckGLRef>;
  /** Array of data in world coordinates, e.g. {x, y} or [lon, lat], etc. */
  data: Array<{ x: number; y: number; [key: string]: any }>;
  /** Called with the array of data points that fall inside the lasso. */
  onComplete: (selectedData: any[]) => void;
  /** Theme for styling: 'dark' or 'light' */
  theme?: 'dark' | 'light';
}

const Lasso: React.FC<LassoProps> = ({ deckRef, data, onComplete, theme = 'dark' }) => {
  const [points, setPoints] = useState<{ x: number; y: number }[]>([]);
  const [isDrawing, setIsDrawing] = useState(false);
  const overlayRef = useRef<HTMLDivElement>(null);

  const strokeColor = theme === 'dark' ? 'white' : 'black';
  const fillColor = 'rgba(59, 130, 246, 0.15)';

  // ---- MOUSE EVENT HANDLERS ----
  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    // Start a new lasso: clear existing points.
    setPoints([]);
    setIsDrawing(true);
    const rect = overlayRef.current?.getBoundingClientRect();
    if (!rect) return;
    const start = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    setPoints([start]);
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isDrawing) return;
    e.preventDefault();
    e.stopPropagation();
    const rect = overlayRef.current?.getBoundingClientRect();
    if (!rect) return;
    const point = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    setPoints((prev) => [...prev, point]);
  };

  const handleMouseUp = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isDrawing) return;
    e.preventDefault();
    e.stopPropagation();
    setIsDrawing(false);

    // Only proceed if we have at least 3 points.
    if (points.length < 3) return;

    // Close the polygon if needed.
    let closedPoints = points;
    const first = points[0];
    const last = points[points.length - 1];
    if (first.x !== last.x || first.y !== last.y) {
      closedPoints = [...points, first];
    }
    setPoints(closedPoints); // so it draws visually as closed

    // 1. Get deck instance + viewport
    const deck = deckRef.current?.deck;
    if (!deck) {
      console.warn('Deck instance not found in Lasso.');
      return;
    }
    const viewport = deck.getViewports()[0]; // single-view scenario

    // 2. Project each data point into screen space. We assume data = [{x, y}, ... world coords].
    //    If your world coords are something else (like [lon, lat]), adjust accordingly.
    function projectPoint(pt: { x: number; y: number }) {
      // deck.gl expects [longitude, latitude] for geospatial, or [x, y] in linear.
      // If your data is in some other shape, adapt here.
      // The viewport.project returns [screenX, screenY].
      return viewport.project([pt.x, pt.y]);
    }

    // 3. Standard ray-casting point-in-polygon:
    function pointInPolygon(screenPt: { x: number; y: number }, poly: { x: number; y: number }[]) {
      let inside = false;
      for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
        const xi = poly[i].x, yi = poly[i].y;
        const xj = poly[j].x, yj = poly[j].y;
        const intersect =
          (yi > screenPt.y) !== (yj > screenPt.y) &&
          screenPt.x < ((xj - xi) * (screenPt.y - yi)) / (yj - yi) + xi;
        if (intersect) inside = !inside;
      }
      return inside;
    }

    // 4. For each data point, project to screen coords, check if inside closedPoints.
    const selected = data.filter((obj) => {
      const [sx, sy] = projectPoint(obj);
      return pointInPolygon({ x: sx, y: sy }, closedPoints);
    });

    // 5. Call onComplete with the selected data
    onComplete(selected);
  };

  // ---- RENDERING THE POLYGON OR POLYLINE ----
  // If not drawing and we have 3+ points, ensure the polygon is closed visually.
  let renderPoints = points;
  if (!isDrawing && points.length >= 3) {
    const first = points[0];
    const last = points[points.length - 1];
    if (first.x !== last.x || first.y !== last.y) {
      renderPoints = [...points, first];
    }
  }

  const shapeStyle = {
    fill: fillColor,
    stroke: strokeColor,
    strokeWidth: 2,
    strokeDasharray: '6 4',
  };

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
        {renderPoints.length > 0 &&
          (!isDrawing && renderPoints.length >= 3 ? (
            <polygon
              points={renderPoints.map((p) => `${p.x},${p.y}`).join(' ')}
              style={shapeStyle}
            />
          ) : (
            <polyline
              points={renderPoints.map((p) => `${p.x},${p.y}`).join(' ')}
              style={shapeStyle}
            />
          ))}
      </svg>
    </div>
  );
};

export default Lasso;
