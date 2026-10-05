import { useEffect, useMemo, useRef, useState } from 'react';

import FormattedData from '../types/FormattedData';
import Range from '../types/Range';
import {
    ContourFeature,
    contourExtent,
    createContourDataFromArrays,
    EMPTY_CONTOURS,
    toContourPoints,
} from '../utils/contours';
import type {
    ContourWorkerRequest,
    ContourWorkerResponse,
} from '../utils/contour.worker';

interface ComputeParams {
    padding: number;
    range: Range | undefined;
}

// Decided once per environment (SSR / jsdom have no Worker), so the hook
// order below is constant.
const WORKER_SUPPORTED = typeof Worker !== 'undefined';

/**
 * Density contours for the given points and timeline window.
 *
 * Computed in a Web Worker (utils/contour.worker.ts) so the ~300 ms d3
 * marching-squares pass at 100k points never blocks pan / zoom / the slider:
 * requests are latest-wins with one in flight, the previous contours stay on
 * screen until the new ones arrive, and a stale result is dropped. Where
 * workers are unavailable (or the worker fails to start) the same code runs
 * synchronously, exactly as before.
 */
export function useContourData(
    points: readonly FormattedData[],
    padding: number,
    timelineRange: Range | undefined
): ContourFeature[] {
    const [workerFeatures, setWorkerFeatures] = useState<ContourFeature[]>(EMPTY_CONTOURS);
    const [workerFailed, setWorkerFailed] = useState(false);
    const useWorker = WORKER_SUPPORTED && !workerFailed;

    const workerRef = useRef<Worker | null>(null);
    const seqRef = useRef(0);
    const inFlightRef = useRef(false);
    const pendingRef = useRef<ComputeParams | null>(null);
    const paramsRef = useRef<ComputeParams>({ padding, range: timelineRange });
    paramsRef.current = { padding, range: timelineRange };

    const flush = () => {
        const worker = workerRef.current;
        const next = pendingRef.current;
        if (!worker || !next || inFlightRef.current) return;
        pendingRef.current = null;
        inFlightRef.current = true;
        seqRef.current += 1;
        const msg: ContourWorkerRequest = {
            type: 'compute',
            seq: seqRef.current,
            padding: next.padding,
            range: next.range,
        };
        worker.postMessage(msg);
    };
    const requestCompute = () => {
        pendingRef.current = paramsRef.current;
        flush();
    };

    // Worker lifecycle.
    useEffect(() => {
        if (!useWorker) return undefined;
        let worker: Worker;
        try {
            worker = new Worker(new URL('../utils/contour.worker.ts', import.meta.url));
        } catch (err) {
            console.warn('[contours] worker unavailable, computing on the main thread', err);
            setWorkerFailed(true);
            return undefined;
        }
        worker.onmessage = (e: MessageEvent<ContourWorkerResponse>) => {
            const msg = e.data;
            if (!msg || msg.type !== 'result') return;
            inFlightRef.current = false;
            if (msg.seq === seqRef.current) setWorkerFeatures(msg.features);
            flush();
        };
        worker.onerror = (err) => {
            console.warn('[contours] worker failed, computing on the main thread', err);
            worker.terminate();
            if (workerRef.current === worker) workerRef.current = null;
            inFlightRef.current = false;
            setWorkerFailed(true);
        };
        workerRef.current = worker;
        return () => {
            worker.terminate();
            if (workerRef.current === worker) workerRef.current = null;
            inFlightRef.current = false;
            pendingRef.current = null;
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [useWorker]);

    // New points: hand the worker flat copies (zero-copy transfer) and
    // recompute for the current window.
    useEffect(() => {
        if (!useWorker) return;
        const worker = workerRef.current;
        if (!worker) return;
        const { xs, ys, dates } = toContourPoints(points);
        const msg: ContourWorkerRequest = { type: 'data', xs, ys, dates };
        worker.postMessage(msg, [xs.buffer, ys.buffer, dates.buffer]);
        requestCompute();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [useWorker, points]);

    // Window / padding change: recompute (latest-wins, one in flight).
    useEffect(() => {
        if (!useWorker) return;
        requestCompute();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [useWorker, timelineRange, padding]);

    // Synchronous fallback — the pre-worker behaviour.
    const syncFeatures = useMemo(() => {
        if (useWorker) return EMPTY_CONTOURS;
        if (points.length === 0) return EMPTY_CONTOURS;
        const pts = toContourPoints(points);
        const { width, height } = contourExtent(pts.xs, pts.ys);
        return createContourDataFromArrays(pts, width, height, padding, timelineRange);
    }, [useWorker, points, padding, timelineRange]);

    return useWorker ? workerFeatures : syncFeatures;
}
