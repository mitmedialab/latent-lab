import { BASE_URL } from '@/constants';
import FormattedData from '../types/FormattedData';
import { useQuery } from '@tanstack/react-query';
import { getMillisecondsFromMinutes } from './useTopicProjects';
import { getXAndYCenter } from '../utils/data';
import { useMemo } from 'react';

// O(1) stand-in for putting a huge object in a react-query queryKey.
// react-query hashes every key element with JSON.stringify on EVERY render
// of the component that owns the query; serializing the full formattedData
// array (and the topic→object-ids assignment) cost seconds per render at
// 100k+ points — the dominant cause of the map's pan/zoom/timeline lag.
// Each distinct object identity gets a stable, globally-unique version
// number instead: any rebuild of these objects also changed their
// serialized hash before, so refetch-on-change behavior is preserved.
const EMPTY_LAPJV_RESULTS: { topicText: string; gridData: FormattedData[] }[] = [];
const versionByIdentity = new WeakMap<object, number>();
let nextIdentityVersion = 0;
const identityVersion = (obj: object | null | undefined): number => {
    if (!obj) return -1;
    let v = versionByIdentity.get(obj);
    if (v === undefined) {
        v = ++nextIdentityVersion;
        versionByIdentity.set(obj, v);
    }
    return v;
};

export const fetchLapJV = async (
    data: FormattedData[],
    totalDataLength: number,
    oldXCenter: number,
    oldYCenter: number
): Promise<number[]> => {
    const currPositions = data.map((data) => [data.x, data.y]);
    const datasetId = data[0].dataset_id;
    const response = await fetch(`${BASE_URL}/dataset/${datasetId}/lapjv`, {
        method: 'POST',
        credentials: 'include',
        headers: {
            'Content-Type': 'application/json',
        },
        body: JSON.stringify({
            curr_positions: currPositions,
            n: totalDataLength,
            old_x_center: oldXCenter,
            old_y_center: oldYCenter,
        }),
    });
    if (!response.ok) {
        throw new Error(`HTTP error! Status: ${response.status}`);
    }
    return await response.json();
};

const fetchProjectTopicsAssignment = async (
    datasetIds: Array<number>,
    targetDatasetId: number,
    branchingFactor: number,
    leavesDepth: number,
    removedTopics: Array<string>,
    addedTopics: Record<string, any>
) => {
    const response = await fetch(
        `${BASE_URL}/dataset/${targetDatasetId}/grid-topic-assignment`,
        {
            method: 'POST',
            credentials: 'include',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                dataset_ids: datasetIds,
                target_dataset_id: targetDatasetId,
                branching_factor: branchingFactor,
                leaves_depth: leavesDepth,
                removed_topics: removedTopics,
                added_topics: addedTopics,
            }),
        }
    );

    if (!response.ok) {
        throw new Error(`HTTP error! Status: ${response.status}`);
    }
    return await response.json();
};

export const fetchLapJVForEachTopic = async (
    projectTopicsAssignment: Record<string, number[]>,
    formattedData: FormattedData[]
) => {
    const formattedDataMap = new Map(
        formattedData.map((item) => [item.id, item])
    );

    return Promise.all(
        Object.entries(projectTopicsAssignment).map(
            async ([topicText, projectIds]) => {
                // The assignment covers EVERY object of the dataset; while
                // the stream is still delivering points a topic's members
                // may be partly missing. Such a topic gets an empty grid
                // (it is re-solved once the data is complete) instead of
                // throwing on `undefined.x` — which used to reject the
                // whole Promise.all after the complete topics' POSTs had
                // already been sent, and then be retried three times.
                const projectData: FormattedData[] = [];
                for (const projectId of projectIds) {
                    const item = formattedDataMap.get(projectId);
                    if (!item) return { topicText, gridData: [] as FormattedData[] };
                    projectData.push(item);
                }
                if (projectData.length === 0) {
                    return { topicText, gridData: [] as FormattedData[] };
                }
                const totalDataLength = projectData.length;
                const { XCenter, YCenter } = getXAndYCenter(projectData);
                const row = await fetchLapJV(
                    projectData,
                    totalDataLength,
                    XCenter,
                    YCenter
                );

                let gridData: FormattedData[] = [];
                if (row) {
                    const sideLength = Math.ceil(Math.sqrt(totalDataLength));
                    gridData = projectData.map((obj) => ({
                        ...obj,
                    }));
                    gridData.forEach((_, i) => {
                        const lapJV_x = row[i] % sideLength;
                        const lapJV_y = Math.floor(row[i] / sideLength);
                        gridData[i].x = lapJV_x;
                        gridData[i].y = lapJV_y;
                    });
                }
                return { topicText: topicText, gridData: gridData };
            }
        )
    );
};

export const EMPTY_LAPJV_DATA: [Record<string, number[]>, Record<string, any>] = [{}, {}];

/**
 * Topic grid layout for the Organized Grid display mode.
 *
 * `enabled` MUST be false unless that mode is showing and the point stream
 * is complete. Both queries are expensive on the SERVER, not the client:
 * `grid-topic-assignment` scores every object embedding of the dataset
 * against the topic tree (a full embedding scan — gigabytes of JSON out of
 * Postgres at 100k rows), and the per-topic `lapjv` POST solves an n×n
 * linear assignment (O(n³)). Before this flag existed they ran on every
 * page view in every display mode, and the lapjv burst re-fired on every
 * data commit of the progressive stream, which is what tied up the app
 * server's workers for every other viewer of the deployment.
 */
export const useLapJVOnTopics = (
    formattedData: FormattedData[],
    targetDatasetId: number,
    uniqueRemovedTopics: Set<string>,
    addedTopics: Record<string, any>,
    enabled: boolean = true
) => {
    // This hook runs inside <Visualization>, which re-renders on every
    // pan/zoom frame (viewState is React state) and on every timeline tick.
    // Everything per-render in here must therefore be O(1): the previous
    // unconditional formattedData.forEach was a full-dataset scan per frame.
    const datasetIds = useMemo(() => {
        const uniqueDatasetIds = new Set<number>();
        formattedData.forEach((data) => uniqueDatasetIds.add(data.dataset_id));
        return Array.from(uniqueDatasetIds);
    }, [formattedData]);
    const numOfColumns = 8;
    const leavesDepth = 2;
    const removedTopics = useMemo(
        () => Array.from(uniqueRemovedTopics),
        [uniqueRemovedTopics]
    );

    const { data = EMPTY_LAPJV_DATA } = useQuery<
        [Record<string, number[]>, Record<string, any>]
    >({
        queryKey: [
            'project topics assignment',
            datasetIds,
            numOfColumns,
            leavesDepth,
            targetDatasetId,
            removedTopics,
            addedTopics,
        ],
        queryFn: () =>
            fetchProjectTopicsAssignment(
                datasetIds,
                targetDatasetId,
                numOfColumns,
                leavesDepth,
                removedTopics,
                addedTopics
            ),
        staleTime: getMillisecondsFromMinutes(10), // refetch every 10 minutes
        enabled: enabled && datasetIds.length > 0 && !!targetDatasetId,
        retry: 3, // retry failed queries 3 times
        placeholderData: EMPTY_LAPJV_DATA,
    });
    const [projectTopicsAssignment, topicHierarchy] = data;

    // Key the lapjv query on O(1) identity versions of its two big inputs
    // (see identityVersion above) instead of the raw objects. The
    // placeholder [{}, {}] above is a fresh array identity each render, so
    // version the assignment only once it has real content — while empty it
    // stays pinned at 0 (matching the old stable hash of "{}").
    const fdVersion = identityVersion(formattedData);
    const assignVersion =
        projectTopicsAssignment &&
        Object.keys(projectTopicsAssignment).length > 0
            ? identityVersion(projectTopicsAssignment)
            : 0;

    const { data: topicsLapJV } = useQuery({
        queryKey: ['lap jv topics', targetDatasetId, assignVersion, fdVersion],
        queryFn: () =>
            fetchLapJVForEachTopic(projectTopicsAssignment, formattedData),
        staleTime: getMillisecondsFromMinutes(10), // refetch every 10 minutes
        enabled: enabled && assignVersion !== 0 && formattedData.length > 0,
        retry: 3, // retry failed queries 3 times
        placeholderData: EMPTY_LAPJV_RESULTS,
    });

    const { topicsGridData, maxWidthAtDepth, allTopics } = useMemo(() => {
        // place the formatted data at the leafs of the topic tree
        const allTopics = combineTopicsTreeWithGridData(
            topicsLapJV ?? [],
            topicHierarchy
        );

        // moves each topic grid so they don't overlap and are in rows of parent topics
        const maxWidthAtDepth = new Map<number, number>();
        const topicsGridData = moveTopicsGrids(topicHierarchy, maxWidthAtDepth);
        return { topicsGridData, maxWidthAtDepth, allTopics };
    }, [topicsLapJV, topicHierarchy, numOfColumns]);

    return {
        topicHierarchy,
        topicsGridData,
        maxWidthAtDepth,
        allTopics,
    };
};

/**
 * Combines the leaves of topicHierarchy with the moved projects from results
 */
const combineTopicsTreeWithGridData = (
    results: {
        topicText: string;
        gridData: FormattedData[];
    }[],
    topicHierarchy: Record<string, any>
) => {
    const topicsGridData = new Map<any, FormattedData[]>();
    results.forEach(({ topicText, gridData }) => {
        if (gridData?.length > 0) {
            topicsGridData.set(topicText, gridData);
        }
    });
    const allTopics: Set<string> = new Set();

    const findAndAssignLeafTopics = (topicNode: Record<string, any>) => {
        for (const topic in topicNode) {
            allTopics.add(topic);
            const childNode = topicNode[topic];
            if (topicsGridData.has(topic)) {
                topicNode[topic] = topicsGridData.get(topic) || [];
            } else if (typeof childNode === 'object') {
                findAndAssignLeafTopics(childNode);
            }
        }
    };
    findAndAssignLeafTopics(topicHierarchy);
    return allTopics;
};

const getDiff = (arr: number[]) => {
    // Single-pass min/max: a topic leaf can hold enough points that
    // Math.max(...arr) would overflow the V8 argument limit.
    if (arr.length === 0) return 0;
    let min = Infinity;
    let max = -Infinity;
    for (let i = 0; i < arr.length; i++) {
        if (arr[i] < min) min = arr[i];
        if (arr[i] > max) max = arr[i];
    }
    return max - min;
};

/**
 * Move the x, y values for the formattedData to ensure that the dots do not overlap
 */
export const moveTopicsGrids = (
    topicNode: Record<string, any>,
    maxWidthAtDepth: Map<number, number>,
    depth: number = 0,
    parentNodeInfo: {
        xOffset: number;
        yOffset: number;
        maxHeightInRow: number;
        currentRowLength: number;
    } = {
        xOffset: 0,
        yOffset: 5,
        maxHeightInRow: 0,
        currentRowLength: 0,
    }
): FormattedData[][] => {
    const topicGrids: FormattedData[][] = [];
    const yBuffer = 5;
    const xBuffer = 4;

    for (const topic in topicNode) {
        const childNode = topicNode[topic];
        // topic grid (leaf)
        if (Array.isArray(childNode)) {
            const xOffset = parentNodeInfo.xOffset;
            const yOffset = parentNodeInfo.yOffset;

            // determine the x and y difference for the current grid
            let xValues = [],
                yValues = [];
            for (const project of childNode) {
                xValues.push(project.x);
                yValues.push(project.y);
            }
            const xDiff = getDiff(xValues);
            const yDiff = getDiff(yValues);

            // update the tallest grid in the row, and determine the next xOffset
            parentNodeInfo.maxHeightInRow = Math.max(
                yDiff,
                parentNodeInfo.maxHeightInRow
            );
            parentNodeInfo.xOffset += xDiff + xBuffer;

            const newChildNode: FormattedData[] = childNode.map(
                (data: FormattedData) => {
                    const newData = { ...data };
                    newData.x = newData.x + xOffset;
                    newData.y = newData.y + yOffset;
                    return newData;
                }
            );
            topicNode[topic] = newChildNode;
            topicGrids.push(newChildNode);
        }
        // subtopic
        else if (typeof childNode === 'object') {
            const newDepth = depth + 1;
            topicGrids.push(
                ...moveTopicsGrids(
                    childNode,
                    maxWidthAtDepth,
                    newDepth,
                    parentNodeInfo
                )
            );

            // start a new row after each recursive call
            // update the max width for the current depth
            const existingMaxWidth = maxWidthAtDepth.get(newDepth) || 0;
            const subTopicWidth = parentNodeInfo.xOffset - xBuffer;
            maxWidthAtDepth.set(
                newDepth,
                Math.max(existingMaxWidth, subTopicWidth)
            );
            parentNodeInfo.yOffset += parentNodeInfo.maxHeightInRow + yBuffer;

            // reset the values in parentNodeInfo
            parentNodeInfo.xOffset = 0;
            parentNodeInfo.maxHeightInRow = 0;
        }
    }
    return topicGrids;
};
