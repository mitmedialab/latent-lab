import { interpolateRainbow } from 'd3-scale-chromatic';
import { BucketsData } from '../types/BucketsData';
import FormattedData from '../types/FormattedData';
import { d3ColorToRgbArray } from './data';
import Data from '@/types/Data';
import Range from '../types/Range';

export const calculateBoundingBox = (
    formattedData: FormattedData[] | Data[]
): BoundingBox => {
    // Track extents in the same pass instead of Math.min(...xValues): spreading
    // an ~800k-element array as call args overflows the V8 argument limit
    // (RangeError: Maximum call stack size exceeded).
    let xMin = Infinity;
    let xMax = -Infinity;
    let yMin = Infinity;
    let yMax = -Infinity;
    for (const project of formattedData) {
        const { x, y } = project;
        if (x < xMin) xMin = x;
        if (x > xMax) xMax = x;
        if (y < yMin) yMin = y;
        if (y > yMax) yMax = y;
    }

    return { xMin, xMax, yMin, yMax };
};

const combineBoundingBoxes = (
    parentBoundingBox: BoundingBox,
    childBoundingBox: BoundingBox
) => {
    parentBoundingBox.xMin = Math.min(
        parentBoundingBox.xMin,
        childBoundingBox.xMin
    );
    parentBoundingBox.xMax = Math.max(
        parentBoundingBox.xMax,
        childBoundingBox.xMax
    );
    parentBoundingBox.yMin = Math.min(
        parentBoundingBox.yMin,
        childBoundingBox.yMin
    );
    parentBoundingBox.yMax = Math.max(
        parentBoundingBox.yMax,
        childBoundingBox.yMax
    );
};

type BoundingBox = {
    xMin: number;
    xMax: number;
    yMin: number;
    yMax: number;
};

export const createBucketData = (
    topicHierarchy: Record<string, any>,
    timelineRange: Range | undefined,
    maxWidthAtDepth: Map<number, number>,
    interpolationFn: (t: number) => string,
) => {
    let currentIndex = 0;
    const leafBucketPadding = 0.75;
    const parentBucketPadding = 0.75;
    const yBuffer = 5; // see moveTopicsGrids in useLapJV.ts for this value

    // determine the color for each parent topic
    const numOfColumns = Object.keys(topicHierarchy).length;
    const colorMap = new Map<string, Uint8Array>();
    Object.entries(topicHierarchy).forEach(([topic, value], i) => {
        const color = interpolationFn(i / numOfColumns);
        colorMap.set(topic, d3ColorToRgbArray(color));
    });

    const createTopicBucketData = (
        topicNode: Record<string, any>,
        color: Uint8Array | null = null,
        depth: number = 0
    ) => {
        const topicBucketData: BucketsData[] = [];
        const topicBoundingBox: BoundingBox = {
            xMin: Infinity,
            xMax: 0,
            yMin: Infinity,
            yMax: 0,
        };
        for (const topic in topicNode) {
            const childNode: {} | FormattedData[] = topicNode[topic];

            // topic grid (leaf)
            if (Array.isArray(childNode)) {
                let formattedData = childNode;
                // remove projects that are not within the timeline range
                if (timelineRange) {
                    formattedData = formattedData.filter(
                        (item) =>
                            item.date >= timelineRange.min &&
                            item.date <= timelineRange.max
                    );
                }

                const index = currentIndex;
                currentIndex += 1;
                if (formattedData.length > 0) {
                    // get bounding box for the projects in the topic and create the initial GeoJSON object
                    const leafBucketBoundingBox =
                        calculateBoundingBox(formattedData);
                    const leafBucketData = getTopicGeoJSON(
                        topic,
                        leafBucketBoundingBox,
                        index,
                        leafBucketPadding,
                        color
                    );
                    combineBoundingBoxes(
                        topicBoundingBox,
                        leafBucketBoundingBox
                    );
                    topicBucketData.push(leafBucketData);
                }
            }

            // subtopic
            else if (typeof childNode === 'object') {
                const color = colorMap.get(topic);
                // recursively call the function on the child topic, returns the bounding box that contains all child topics
                const {
                    topicBucketData: childTopicBucketData,
                    boundingBox: childBoundingBox,
                } = createTopicBucketData(childNode, color, depth + 1);
                topicBucketData.push(...childTopicBucketData);
                combineBoundingBoxes(topicBoundingBox, childBoundingBox);

                // create the parent topic GeoJSON object using the childBoundingBox
                const childNodeDepth = depth + 1;
                childBoundingBox.xMax = maxWidthAtDepth.get(childNodeDepth);
                childBoundingBox.xMin = 0;
                // if there are no projects in any subtopic create an empty bucket
                if (childTopicBucketData.length == 0) {
                    const nextRowY = topicBoundingBox.yMax + yBuffer;
                    childBoundingBox.yMin = nextRowY + parentBucketPadding;
                    childBoundingBox.yMax = nextRowY - parentBucketPadding;
                    combineBoundingBoxes(topicBoundingBox, childBoundingBox);
                }

                const index = currentIndex;
                currentIndex += 1;
                const parentTopicBucketData = getTopicGeoJSON(
                    topic,
                    childBoundingBox,
                    index,
                    parentBucketPadding,
                    color
                );
                computeParentTopicLabelProperties(parentTopicBucketData);
                computeChildrenTopicsLabelProperties(
                    childTopicBucketData,
                    childBoundingBox
                );
                topicBucketData.push(parentTopicBucketData);
            }
        }
        return {
            topicBucketData,
            boundingBox: topicBoundingBox,
            topicBoundingBox,
        };
    };

    const {
        topicBucketData: bucketData,
        topicBoundingBox: overallBoundingBox,
    } = createTopicBucketData(topicHierarchy);

    // change the bucket bounds so it aligns with the bottom instead of containing all other buckets
    const nextRowY = overallBoundingBox.yMax + yBuffer;
    overallBoundingBox.yMin = nextRowY + parentBucketPadding;
    overallBoundingBox.yMax = nextRowY - parentBucketPadding;
    overallBoundingBox.xMax = -parentBucketPadding;
    overallBoundingBox.xMin = parentBucketPadding;

    // add a bucket at the bottom for adding a new parent topic
    const newParentTopicBucketData = getTopicGeoJSON(
        '',
        overallBoundingBox,
        currentIndex,
        parentBucketPadding,
        new Uint8Array(3)
    );
    computeParentTopicLabelProperties(newParentTopicBucketData, false);
    bucketData.push(newParentTopicBucketData);

    return bucketData;
};

/**
 * Given a topic bounding bounding box returning the object for deck gl
 */
const getTopicGeoJSON = (
    groupName: string,
    boundingBox: BoundingBox,
    index: number,
    padding: number,
    color: Uint8Array
): BucketsData => {
    const { xMin, xMax, yMin, yMax } = boundingBox;
    const adjustedXMin = xMin - padding;
    const adjustedXMax = xMax + padding;
    const adjustedYMin = yMin - padding;
    const adjustedYMax = yMax + padding;
    const bucketBounds = {
        xMin: adjustedXMin,
        xMax: adjustedXMax,
        yMin: adjustedYMin,
        yMax: adjustedYMax,
    };
    return {
        type: 'Feature',
        geometry: {
            type: 'Polygon',
            // need to start and stop at the same coordinate
            coordinates: [
                [
                    [adjustedXMin, adjustedYMin],
                    [adjustedXMin, adjustedYMax],
                    [adjustedXMax, adjustedYMax],
                    [adjustedXMax, adjustedYMin],
                    [adjustedXMin, adjustedYMin],
                ],
            ],
        },
        properties: {
            color: color,
            index: index,
            label: groupName,
            bucketBounds: bucketBounds,
        },
    };
};

/**
 * For parent topic buckets, place the label at the top of the bucket
 */
const computeParentTopicLabelProperties = (
    bucket: BucketsData,
    hasRemoveIcon: boolean = true
) => {
    const properties = bucket.properties;
    const { bucketBounds } = properties;
    const labelOffset = 1.5;
    const iconOffset = 2;
    const labelPosition: [number, number] = [
        bucketBounds.xMin + 2 * iconOffset,
        bucketBounds.yMin - labelOffset,
    ];
    const removeIconPosition: [number, number] = [
        bucketBounds.xMin + iconOffset,
        bucketBounds.yMin - labelOffset,
    ];
    const addIconPosition: [number, number] = [
        bucketBounds.xMin,
        bucketBounds.yMin - labelOffset,
    ];
    const bucketLabelSide = BucketLabelSides.Right;
    properties.labelPosition = labelPosition;
    properties.bucketLabelSide = bucketLabelSide;
    properties.addIconPosition = addIconPosition;
    if (hasRemoveIcon) {
        properties.removeIconPosition = removeIconPosition;
    }
};

/**
 * Determine the arrowStarPosition, arrowEndPosition, labelPosition, bucketLabelSide for each child bucket given parent bounding box
 */
const computeChildrenTopicsLabelProperties = (
    buckets: BucketsData[],
    outerBounds: BoundingBox
) => {
    const numOfSides = 2;
    const numOfLabelsTotal = buckets.length;

    buckets.map((bucket, index) => {
        const properties = bucket.properties;
        const { labelPosition, bucketLabelSide, removeIconPosition } =
            getBucketLabelAndArrowPosition(
                outerBounds,
                index,
                numOfSides,
                numOfLabelsTotal
            );

        properties.labelPosition = labelPosition;
        properties.bucketLabelSide = bucketLabelSide;
        properties.removeIconPosition = removeIconPosition;
    });
};

const getBucketLabelAndArrowPosition = (
    outerBounds: BoundingBox,
    index: number,
    numOfSides: number,
    numOfLabelsTotal: number
) => {
    const labelOffset = 5;
    const removeIconOffset = 1;
    const topicsPerSide = Math.ceil(numOfLabelsTotal / numOfSides);
    const side = index < topicsPerSide ? 0 : 1; // fill left then right side
    const sideSlot = index % topicsPerSide;
    // NaN edge case when the outerBounds has a yDiff of 1 and there is only 1 topicsPerSide
    // Infinite edge case when there is 1 topicsPerSide (topicsPerSide - 1 = 0) but the yDiff is non-zero
    let ySpacing = (outerBounds.yMax - outerBounds.yMin) / (topicsPerSide - 1);
    ySpacing = !isFinite(ySpacing) ? 0 : ySpacing;

    let bucketLabelSide: BucketLabelSides;
    let labelPosition: [number, number], removeIconPosition: [number, number];
    // determine the label position based on whether it lands on the right or left side of the square
    switch (side) {
        // left edge
        case 0:
            labelPosition = [
                outerBounds.xMin - labelOffset,
                outerBounds.yMin + ySpacing * sideSlot,
            ];
            removeIconPosition = [
                labelPosition[0] + removeIconOffset,
                labelPosition[1],
            ];
            bucketLabelSide = BucketLabelSides.Left;
            break;
        // right edge
        case 1:
            labelPosition = [
                outerBounds.xMax + labelOffset,
                outerBounds.yMin + ySpacing * sideSlot,
            ];
            removeIconPosition = [
                labelPosition[0] - removeIconOffset,
                labelPosition[1],
            ];
            bucketLabelSide = BucketLabelSides.Right;
            break;
        default:
            throw new Error('Invalid side index');
    }

    return {
        labelPosition,
        bucketLabelSide,
        removeIconPosition,
    };
};

export enum BucketLabelSides {
    Left,
    Right,
}

export const isInBoundingBox = (
    project: { x: number; y: number; [key: string]: any },
    bounds: BoundingBox
): boolean => {
    const x: number = project?.x;
    const y: number = project?.y;
    if (
        bounds?.xMin <= x &&
        x <= bounds?.xMax &&
        bounds?.yMin <= y &&
        y <= bounds?.yMax
    ) {
        return true;
    }
    return false;
};
