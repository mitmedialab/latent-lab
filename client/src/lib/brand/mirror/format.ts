/**
 * Algorithmic Mirror display formatting (ADR-074) — the handoff's mono
 * readouts: lowercase month names, `mar 2019 → sep 2026` ranges, and the
 * map crumb, which drops the "Algorithmic Mirror: " the server prefixes to
 * every dataset name on this deployment (the crumb already says it).
 *
 * Display only — nothing here is written back anywhere.
 */

const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];

/** `mar 2023` for a timestamp, in the viewer's local time (like the timeline). */
export function monthYear(ms: number): string {
    const d = new Date(ms);
    return `${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
}

/**
 * `mar 2019 → sep 2026` over the points that carry a parseable date, a
 * single `sep 2026` when they all fall in one month, null when none do.
 */
export function dateRangeLabel(
    points: ReadonlyArray<{ date?: string | null }>,
): string | null {
    let earliest = Infinity;
    let latest = -Infinity;
    for (const p of points) {
        if (!p.date) continue;
        const t = Date.parse(p.date);
        if (Number.isNaN(t)) continue;
        if (t < earliest) earliest = t;
        if (t > latest) latest = t;
    }
    if (!Number.isFinite(earliest) || !Number.isFinite(latest)) return null;
    const from = monthYear(earliest);
    const to = monthYear(latest);
    return from === to ? from : `${from} → ${to}`;
}

/**
 * "Algorithmic Mirror: 20250314-amber-lake" → "20250314-amber-lake".
 * Case-insensitive on the brand; a name that is nothing but the prefix is
 * returned unchanged rather than emptied.
 */
export function stripBrandPrefix(name: string, brand: string): string {
    const trimmed = (name ?? '').trim();
    const prefix = `${brand}:`.toLowerCase();
    if (trimmed.toLowerCase().startsWith(prefix)) {
        const rest = trimmed.slice(prefix.length).trim();
        if (rest) return rest;
    }
    return trimmed;
}
