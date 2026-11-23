/**
 * Conversation lines (ADR-082 addendum). On a mail landscape the server
 * gives every message of a conversation the same `sisters` id and places it
 * by the conversation so far (shared/analysis/threads.py), so joining a
 * thread's messages in date order traces how the conversation moved across
 * the map. This is the pure half: which datasets draw lines, the segments,
 * and the look of the one thread in focus.
 */

/** Datasets whose `sisters` are conversations. Legacy `sisters` (the chunks
 *  of one long document) keep their own View Sisters mode and get no lines. */
export function isThreadDataset(
    dataset: { source_type?: string | null } | null | undefined
): boolean {
    return dataset?.source_type === 'apple_mail';
}

export interface ThreadPoint {
    id: number;
    x: number;
    y: number;
    /** The timeline value the dots are filtered by. */
    date: number;
    /** Real time, epoch ms; NaN when undated. */
    rawDate?: number;
}

export interface ThreadSegment<T extends ThreadPoint = ThreadPoint> {
    thread: number;
    /** The later message of the pair (the focus line takes its colour). */
    to: T;
    /** 0-based position of this segment in its thread, and how many. */
    step: number;
    of: number;
    fromId: number;
    toId: number;
    source: [number, number];
    target: [number, number];
    /** Both ends' timeline values: a segment shows only while both do. */
    dates: [number, number];
}

const when = (p: ThreadPoint) => {
    const t = p.rawDate ?? p.date;
    return Number.isFinite(t) ? t : Number.POSITIVE_INFINITY;
};

/**
 * One segment per consecutive pair of a thread's loaded messages, oldest
 * first (ties by id). `positionOf` lets the caller substitute the position a
 * dot is actually drawn at. Threads with a single loaded message (the rest
 * still streaming) yield nothing.
 */
export function buildThreadSegments<T extends ThreadPoint>(
    points: readonly T[],
    threadOf: ReadonlyMap<number, number>,
    positionOf?: (point: T) => [number, number] | undefined
): { segments: ThreadSegment<T>[]; byThread: Map<number, ThreadSegment<T>[]> } {
    const members = new Map<number, T[]>();
    if (threadOf.size > 0) {
        for (const point of points) {
            const thread = threadOf.get(point.id);
            if (thread == null) continue;
            const list = members.get(thread);
            if (list) list.push(point);
            else members.set(thread, [point]);
        }
    }
    const segments: ThreadSegment<T>[] = [];
    const byThread = new Map<number, ThreadSegment<T>[]>();
    members.forEach((list, thread) => {
        if (list.length < 2) return;
        list.sort((a, b) => when(a) - when(b) || a.id - b.id);
        const own: ThreadSegment<T>[] = [];
        for (let i = 1; i < list.length; i++) {
            const a = list[i - 1];
            const b = list[i];
            const segment: ThreadSegment<T> = {
                thread,
                to: b,
                step: i - 1,
                of: list.length - 1,
                fromId: a.id,
                toId: b.id,
                source: positionOf?.(a) ?? [a.x, a.y],
                target: positionOf?.(b) ?? [b.x, b.y],
                dates: [a.date, b.date],
            };
            own.push(segment);
            segments.push(segment);
        }
        byThread.set(thread, own);
    });
    return { segments, byThread };
}

/** Resting lines: quiet enough that thousands of threads read as texture. */
export const THREAD_LINE_ALPHA = 48;
export const THREAD_LINE_WIDTH = 1;
/** The thread under the cursor or of the selected message. */
export const THREAD_FOCUS_WIDTH = 2.5;
const FOCUS_ALPHA_FROM = 90;
const FOCUS_ALPHA_TO = 255;

/** Opacity of a segment of the thread in focus: faint at the first message,
 *  solid at the latest, so the direction of the conversation reads at a
 *  glance. */
export function focusAlpha(segment: Pick<ThreadSegment, 'step' | 'of'>): number {
    if (segment.of <= 1) return FOCUS_ALPHA_TO;
    const t = segment.step / (segment.of - 1);
    return Math.round(FOCUS_ALPHA_FROM + (FOCUS_ALPHA_TO - FOCUS_ALPHA_FROM) * t);
}
