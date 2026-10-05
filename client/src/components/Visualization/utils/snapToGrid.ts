import FormattedData from '../types/FormattedData';
import FormattedTopic from '../types/FormattedTopic';

interface SnappedPositions {
    /** Map from data point id to snapped [x, y] */
    dataPositions: Map<number, [number, number]>;
    /** Map from original data point id to displacement [dx, dy] */
    displacements: Map<number, [number, number]>;
    /** World-space size of one grid cell (icons are sized to fit this). */
    cellSize: number;
}

/**
 * Compute the effective item size in world-space coordinates.
 *
 * Thumbnails: rendered via IconLayer with sizeScale that grows with zoom
 * past thumbnailCutOff (sizeScale = 150 * pow(2, extraZoom * 0.6)).
 * The cell size must track this growth so that at every zoom level
 * the grid cells are large enough to prevent overlap, including the
 * title text above each thumbnail.
 *
 * Dots: rendered via ScatterplotLayer with radiusUnits='pixels'.
 * Their visual size stays constant on screen, so at higher zoom levels
 * they occupy less world space — we shrink cell size by 2^zoom.
 */
function computeItemSize(
    dataCount: number,
    thumbnailsVisible: boolean,
    zoom: number,
    thumbnailCutOff: number = 5
): number {
    if (thumbnailsVisible) {
        // Match the thumbnail layer's sizeScale formula exactly:
        // sizeScale = 150 * pow(2, max(0, zoom - thumbnailCutOff) * 0.6)
        const extraZoom = Math.max(0, zoom - thumbnailCutOff);
        const sizeScale = 150 * Math.pow(2, extraZoom * 0.6);
        // Add vertical padding for the title text above the thumbnail
        // (title height ~12px * zoomGrowth in world units, plus gap)
        const titlePadding = 20 * Math.pow(2, extraZoom * 0.6);
        return sizeScale + titlePadding;
    }
    // Dots use pixel-sized radii, so they shrink in world space at higher zoom.
    // Clamp the low end at zoom 0: below it the grid is already fully spread
    // (dots just touching), so growing the cells further would scale the whole
    // grid up in lock-step with the shrinking viewport — a "treadmill" where
    // zooming out never reveals more of the grid. Holding the layout fixed
    // at/below zoom 0 lets zoom-out actually shrink the grid on screen so the
    // user can frame the entire thing.
    const layoutZoom = Math.max(zoom, 0);
    const zoomScale = Math.pow(2, layoutZoom);
    const baseRadius = Math.min(10000 / dataCount + 6, 20) + 4;
    return (baseRadius * 2) / zoomScale;
}

/**
 * Snap data points to a non-overlapping grid while minimizing displacement.
 *
 * Algorithm:
 * 1. Determine cell size from item display size.
 * 2. For each point, compute its "ideal" grid cell (nearest cell center).
 * 3. Sort points by distance-to-ideal-cell (smallest first) so close points
 *    get priority for their preferred cell.
 * 4. Greedily assign each point to the nearest unoccupied cell using a
 *    spiral search from the ideal cell.
 */
export function computeSnapToGridPositions(
    data: FormattedData[],
    thumbnailsVisible: boolean,
    zoom: number = 0,
    thumbnailCutOff: number = 5
): SnappedPositions {
    const dataPositions = new Map<number, [number, number]>();
    const displacements = new Map<number, [number, number]>();

    if (data.length === 0) {
        return { dataPositions, displacements, cellSize: 0 };
    }

    // Find data bounds to establish grid origin + extent.
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const d of data) {
        if (d.x < minX) minX = d.x;
        if (d.y < minY) minY = d.y;
        if (d.x > maxX) maxX = d.x;
        if (d.y > maxY) maxY = d.y;
    }

    let cellSize: number;
    if (thumbnailsVisible) {
        // FIXED world-space cell, independent of zoom, so the snapped
        // layout is stable as the user zooms (no reflow — an earlier
        // attempt coupled cell size to zoom and the arrangement visibly
        // reshuffled while zooming). Icons are then sized in WORLD units to
        // fit this cell (see index.tsx), so they shrink to fit when zoomed
        // out and grow to their natural pixel size when zoomed in, never
        // overlapping. Sized so the grid covers roughly the data's own
        // footprint: cell ≈ sqrt(area / count), with a spacing factor for
        // the gap between thumbnails.
        const width = Math.max(maxX - minX, 1e-6);
        const height = Math.max(maxY - minY, 1e-6);
        const SPACING = 1.3;
        cellSize = Math.sqrt((width * height) / data.length) * SPACING;
        // Guard against a degenerate (near-zero) extent.
        if (!isFinite(cellSize) || cellSize <= 0) cellSize = 1;
    } else {
        cellSize = computeItemSize(data.length, false, zoom, thumbnailCutOff);
    }

    // Offset origin by half cell so points near the edge aren't clipped
    const originX = minX - cellSize / 2;
    const originY = minY - cellSize / 2;

    // Map each point to its ideal grid cell
    const pointCells = data.map((d) => {
        const idealCol = Math.round((d.x - originX) / cellSize);
        const idealRow = Math.round((d.y - originY) / cellSize);
        const idealX = originX + idealCol * cellSize;
        const idealY = originY + idealRow * cellSize;
        const dist = Math.hypot(d.x - idealX, d.y - idealY);
        return { d, idealCol, idealRow, dist };
    });

    // Sort by distance to ideal cell — points closest to their cell center get priority
    pointCells.sort((a, b) => a.dist - b.dist);

    // Occupied cell set (key: "col,row")
    const occupied = new Set<string>();

    for (const { d, idealCol, idealRow } of pointCells) {
        const [col, row] = findNearestFreeCell(idealCol, idealRow, occupied);
        occupied.add(`${col},${row}`);

        const snappedX = originX + col * cellSize;
        const snappedY = originY + row * cellSize;
        dataPositions.set(d.id, [snappedX, snappedY]);
        displacements.set(d.id, [snappedX - d.x, snappedY - d.y]);
    }

    return { dataPositions, displacements, cellSize };
}

/**
 * Spiral search outward from (startCol, startRow) to find the nearest
 * unoccupied cell. Searches in expanding rings.
 */
function findNearestFreeCell(
    startCol: number,
    startRow: number,
    occupied: Set<string>
): [number, number] {
    const key = `${startCol},${startRow}`;
    if (!occupied.has(key)) return [startCol, startRow];

    // Search in expanding rings up to a reasonable max
    for (let radius = 1; radius <= 200; radius++) {
        let bestCol = startCol;
        let bestRow = startRow;
        let bestDist = Infinity;

        // Check all cells at Manhattan distance = radius (square ring)
        for (let dc = -radius; dc <= radius; dc++) {
            for (let dr = -radius; dr <= radius; dr++) {
                // Only check the perimeter of the square
                if (Math.abs(dc) !== radius && Math.abs(dr) !== radius) continue;
                const c = startCol + dc;
                const r = startRow + dr;
                const k = `${c},${r}`;
                if (!occupied.has(k)) {
                    const dist = dc * dc + dr * dr; // Euclidean squared
                    if (dist < bestDist) {
                        bestDist = dist;
                        bestCol = c;
                        bestRow = r;
                    }
                }
            }
        }

        if (bestDist < Infinity) {
            return [bestCol, bestRow];
        }
    }

    // Fallback (should never happen with reasonable data sizes)
    return [startCol, startRow];
}

/**
 * Apply snap-to-grid displacements to topic labels.
 *
 * For bottom-up topics: each topic has its own embedding position that was
 * transformed the same way as data points. We find the nearest data points
 * and apply their average displacement.
 *
 * For top-down / hierarchy labels: positions are cluster centroids. We compute
 * the average displacement of all points belonging to that cluster and apply it.
 */
export function snapTopicPositions(
    topics: FormattedTopic[],
    dataPositions: Map<number, [number, number]>,
    displacements: Map<number, [number, number]>,
    originalData: FormattedData[]
): FormattedTopic[] {
    if (topics.length === 0 || displacements.size === 0) return topics;

    return topics.map((topic) => {
        // Find K nearest data points and average their displacement
        const k = Math.min(10, originalData.length);
        const sorted = [...originalData]
            .map((d) => ({
                id: d.id,
                dist: Math.hypot(d.x - topic.x, d.y - topic.y),
            }))
            .sort((a, b) => a.dist - b.dist)
            .slice(0, k);

        let sumDx = 0, sumDy = 0, count = 0;
        for (const { id } of sorted) {
            const disp = displacements.get(id);
            if (disp) {
                sumDx += disp[0];
                sumDy += disp[1];
                count++;
            }
        }

        if (count === 0) return topic;

        return {
            ...topic,
            x: topic.x + sumDx / count,
            y: topic.y + sumDy / count,
        };
    });
}

/**
 * Snap hierarchy label positions based on the average displacement of their
 * member points (top-down cluster labels whose position is the cluster centroid).
 */
export function snapHierarchyLabelPositions(
    hierarchyLabels: Map<number, FormattedTopic[]>,
    displacements: Map<number, [number, number]>,
    originalData: FormattedData[],
    clusterAssignments: Map<number, Map<number, string>>
): Map<number, FormattedTopic[]> {
    if (hierarchyLabels.size === 0 || displacements.size === 0) return hierarchyLabels;

    const result = new Map<number, FormattedTopic[]>();

    Array.from(hierarchyLabels.entries()).forEach(([level, topics]) => {
        // Build reverse map: label text/id -> set of object IDs at this level
        const levelAssignments = clusterAssignments.get(level);

        const snapped = topics.map((topic) => {
            // Gather displacements of points assigned to this cluster label
            let sumDx = 0, sumDy = 0, count = 0;

            if (levelAssignments) {
                // Group by the cluster key that matches this topic
                const targetKey = `L${level}_${topic.topic_id}`;
                Array.from(levelAssignments.entries()).forEach(([objId, key]) => {
                    if (key === targetKey) {
                        const disp = displacements.get(objId);
                        if (disp) {
                            sumDx += disp[0];
                            sumDy += disp[1];
                            count++;
                        }
                    }
                });
            }

            // Fallback to nearest-neighbor approach if no members found
            if (count === 0) {
                const k = Math.min(10, originalData.length);
                const sorted = [...originalData]
                    .map((d) => ({
                        id: d.id,
                        dist: Math.hypot(d.x - topic.x, d.y - topic.y),
                    }))
                    .sort((a, b) => a.dist - b.dist)
                    .slice(0, k);

                for (const { id } of sorted) {
                    const disp = displacements.get(id);
                    if (disp) {
                        sumDx += disp[0];
                        sumDy += disp[1];
                        count++;
                    }
                }
            }

            if (count === 0) return topic;

            return {
                ...topic,
                x: topic.x + sumDx / count,
                y: topic.y + sumDy / count,
            };
        });

        result.set(level, snapped);
    });

    return result;
}
