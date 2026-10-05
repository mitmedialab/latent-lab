// Web Worker that computes the map's density contours off the main thread.
// Driven by hooks/useContourData.ts; same d3 code as the synchronous path.
import {
    ContourPoints,
    ContourFeature,
    contourExtent,
    createContourDataFromArrays,
} from './contours';
import Range from '../types/Range';

export type ContourWorkerRequest =
    | { type: 'data'; xs: Float64Array; ys: Float64Array; dates: Float64Array }
    | { type: 'compute'; seq: number; padding: number; range: Range | undefined };

export type ContourWorkerResponse = {
    type: 'result';
    seq: number;
    features: ContourFeature[];
};

const ctx = self as unknown as {
    onmessage: ((e: MessageEvent<ContourWorkerRequest>) => void) | null;
    postMessage: (m: ContourWorkerResponse) => void;
};

let points: ContourPoints | null = null;

ctx.onmessage = (e: MessageEvent<ContourWorkerRequest>) => {
    const msg = e.data;
    if (msg.type === 'data') {
        points = { xs: msg.xs, ys: msg.ys, dates: msg.dates };
        return;
    }
    if (msg.type === 'compute') {
        let features: ContourFeature[] = [];
        if (points && points.xs.length > 0) {
            const { width, height } = contourExtent(points.xs, points.ys);
            features = createContourDataFromArrays(
                points,
                width,
                height,
                msg.padding,
                msg.range
            );
        }
        ctx.postMessage({ type: 'result', seq: msg.seq, features });
    }
};
