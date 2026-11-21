/**
 * filescape (ADR-074): item titles on the map are white pills with ink text
 * and a hairline in the cluster's colour, not the platform's colour-filled
 * pills with white text — the brand keeps saturated colour for the dots.
 *
 * Each function takes what the platform's accessor returned for the same
 * point, so every highlight rule (legend search, keyword / Q&A matches,
 * topic selection, hidden points) carries over unchanged:
 *   - alpha 0        → still invisible
 *   - the dim grey   → a dim, still legible pill
 *   - anything else  → the brand's regular pill
 */
export type RGBA = [number, number, number, number];

const DIM = 213;
export const FS_TITLE_INK: RGBA = [18, 32, 46, 255];
export const FS_TITLE_INK_DIM: RGBA = [140, 146, 156, 255];
export const FS_TITLE_FILL: RGBA = [255, 255, 255, 242];
export const FS_TITLE_FILL_DIM: RGBA = [241, 243, 246, 230];
export const FS_TITLE_RIM_DIM: RGBA = [213, 216, 222, 255];
const NONE: RGBA = [0, 0, 0, 0];

const isHidden = (c: readonly number[]) => (c[3] ?? 255) === 0;
const isDim = (c: readonly number[]) => c[0] === DIM && c[1] === DIM && c[2] === DIM;

/** Text colour, from the platform's text colour for the point. */
export function filescapeTitleText(platformText: readonly number[]): RGBA {
    if (isHidden(platformText)) return NONE;
    return isDim(platformText) ? FS_TITLE_INK_DIM : FS_TITLE_INK;
}

/** Pill fill, from the platform's pill fill (the cluster colour) for the point. */
export function filescapeTitleFill(platformFill: readonly number[]): RGBA {
    if (isHidden(platformFill)) return NONE;
    return isDim(platformFill) ? FS_TITLE_FILL_DIM : FS_TITLE_FILL;
}

/** Pill rim: the cluster colour the platform would have filled the pill with. */
export function filescapeTitleRim(platformFill: readonly number[]): RGBA {
    if (isHidden(platformFill)) return NONE;
    if (isDim(platformFill)) return FS_TITLE_RIM_DIM;
    return [platformFill[0], platformFill[1], platformFill[2], 255];
}
