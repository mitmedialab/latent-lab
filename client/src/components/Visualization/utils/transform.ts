import FormattedData from '../types/FormattedData';

import Data from '@/types/Data';

function getMin(arr: number[]) {
    let len = arr.length;
    let min = Infinity;

    while (len--) {
        min = arr[len] < min ? arr[len] : min;
    }
    return min;
}

function getMax(arr: number[]) {
    let len = arr.length;
    let max = -Infinity;

    while (len--) {
        max = arr[len] > max ? arr[len] : max;
    }
    return max;
}

const removeOutliers = (data: Data[], standardDeviations: number) => {
    const xVals = [];
    const yVals = [];
    for (const item of data) {
        xVals.push(+item.x);
        yVals.push(+item.y);
    }
    const xMean = xVals.reduce((a, b) => a + b, 0) / xVals.length;
    const yMean = yVals.reduce((a, b) => a + b, 0) / yVals.length;
    const xStd = Math.sqrt(
        xVals.map((x) => Math.pow(x - xMean, 2)).reduce((a, b) => a + b, 0) /
            xVals.length
    );
    const yStd = Math.sqrt(
        yVals.map((y) => Math.pow(y - yMean, 2)).reduce((a, b) => a + b, 0) /
            yVals.length
    );
    const xMin = xMean - standardDeviations * xStd;
    const xMax = xMean + standardDeviations * xStd;
    const yMin = yMean - standardDeviations * yStd;
    const yMax = yMean + standardDeviations * yStd;
    return data.filter(
        (item) =>
            +item.x >= xMin &&
            +item.x <= xMax &&
            +item.y >= yMin &&
            +item.y <= yMax
    );
};

const getClippedBounds = (data: Data[]) => {
    data = removeOutliers(data, 3);
    const xVals = [];
    const yVals = [];
    for (const item of data) {
        xVals.push(+item.x);
        yVals.push(+item.y);
    }
    return {
        xMin: getMin(xVals),
        xMax: getMax(xVals),
        yMin: getMin(yVals),
        yMax: getMax(yVals),
    };
};

export const createScaleFunctions = (
    data: Data[],
    windowSize: { width: number | undefined; height: number | undefined },
    padding: number,
    uniformScale: boolean = false,
    explicitBounds?: { xMin: number; xMax: number; yMin: number; yMax: number },
    // Raw-coordinate centre to frame on (the server-computed median during
    // progressive loading). When given, `data` is not consulted for the
    // centre at all — so the caller can pass [] and this stays O(1).
    explicitCenter?: { x: number; y: number },
    // Vertical padding when it differs from the horizontal one (the
    // Algorithmic Mirror map leaves room for its HUD rows); defaults to
    // `padding`.
    paddingY: number = padding
) => {
    const bounds = explicitBounds ?? getClippedBounds(data);
    const xRange = bounds.xMax - bounds.xMin;
    const yRange = bounds.yMax - bounds.yMin;
    let xScale = ((windowSize.width || 0) - padding) / xRange;
    let yScale = ((windowSize.height || 0) - paddingY) / yRange;
    // Use uniform scaling to preserve data aspect ratio (prevents squishing on mobile)
    if (uniformScale) {
        const minScale = Math.min(xScale, yScale);
        xScale = minScale;
        yScale = minScale;
    }
    // explicitBounds skips the data reduce (safe when data=[] during progressive loading)
    const minScaledX = explicitBounds
        ? bounds.xMin * xScale
        : data.reduce(
              (minVal, item) =>
                  +item.x * xScale < minVal ? +item.x * xScale : minVal,
              Infinity
          );
    const minScaledY = explicitBounds
        ? bounds.yMin * yScale
        : data.reduce(
              (minVal, item) =>
                  +item.y * yScale < minVal ? +item.y * yScale : minVal,
              Infinity
          );
    const transformX = (x: number) => xScale * x - minScaledX + padding;
    const transformY = (y: number) => yScale * y - minScaledY + padding;

    // Center on the median of loaded points — robust to halo outliers.
    // Fall back to bounds midpoint when no points are loaded yet (progressive loading start).
    const median = (values: number[]): number => {
        if (values.length === 0) return 0;
        const sorted = [...values].sort((a, b) => a - b);
        const mid = Math.floor(sorted.length / 2);
        return sorted.length % 2 === 0
            ? (sorted[mid - 1] + sorted[mid]) / 2
            : sorted[mid];
    };
    const medianX = explicitCenter
        ? explicitCenter.x
        : data.length > 0
          ? median(data.map((item) => +item.x))
          : (bounds.xMin + bounds.xMax) / 2;
    const medianY = explicitCenter
        ? explicitCenter.y
        : data.length > 0
          ? median(data.map((item) => +item.y))
          : (bounds.yMin + bounds.yMax) / 2;

    return {
        // Subtract minimum values after scaling from each data point to ensure non-negative values.
        transformX,
        transformY,
        centerX: transformX(medianX),
        centerY: transformY(medianY),
    };
};

export function getFormattedDataSize(data: FormattedData[]) {
    if (!data || data.length === 0) return { width: 0, height: 0 };

    const xs = data.map(d => d.x).filter(x => isFinite(x));
    const ys = data.map(d => d.y).filter(y => isFinite(y));

    if (xs.length === 0 || ys.length === 0) return { width: 0, height: 0 };

    // Use the loop-based getMin/getMax (not Math.min(...xs)): spreading an
    // ~800k-element array as call args overflows the V8 argument limit.
    const minX = getMin(xs);
    const maxX = getMax(xs);
    const minY = getMin(ys);
    const maxY = getMax(ys);

    return {
        width: maxX - minX,
        height: maxY - minY,
    };
}
