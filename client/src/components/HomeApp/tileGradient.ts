/**
 * The seeded glow behind a finished dataset's home tile: three blobs whose
 * positions, sizes and hues derive from the dataset's id, point count and
 * creation time, so a tile always looks the same.
 *
 * Platform (and any other brand): deep indigo / violet glows on near-black,
 * pale washes on warm paper in light mode. filescape (ADR-074): its cluster
 * tones — moss, teal, ocean — as quiet blooms on the white canvas ground.
 */
import type Dataset from '@/types/Dataset';

export function tileGradient(
    dataset: Pick<Dataset, 'id' | 'status' | 'created_at' | 'num_objects'>,
    { light, filescape }: { light: boolean; filescape: boolean },
): string | undefined {
    if (dataset.status !== 'complete' && dataset.status !== 'updating') return undefined;
    const isLight = light;
    // Simple hash from id, num_objects, and created_at timestamp
    const ts = dataset.created_at ? new Date(dataset.created_at).getTime() : 0;
    const pts = dataset.num_objects ?? 0;
    const seed = dataset.id * 2654435761; // Knuth multiplicative hash
    const s1 = ((seed ^ (ts & 0xffff)) % 360);
    const s2 = (((seed >>> 8) ^ (pts * 7)) % 360);
    const s3 = (((seed >>> 16) ^ ((ts >>> 16) & 0xffff)) % 360);
    // Derive blob positions from seed components
    const x1 = (Math.abs(seed % 80)) + 10;
    const y1 = (Math.abs((seed >>> 4) % 80)) + 10;
    const x2 = (Math.abs((seed >>> 8) % 80)) + 10;
    const y2 = (Math.abs((seed >>> 12) % 80)) + 10;
    const x3 = (Math.abs((seed >>> 16) % 80)) + 10;
    const y3 = (Math.abs((seed >>> 20) % 80)) + 10;
    // Derive radii from points count and timestamp
    const r1 = 30 + (pts % 40);
    const r2 = 25 + ((ts >>> 8) % 35);
    const r3 = 20 + ((seed >>> 5) % 45);
    // Purple hues: mix between deep purple, violet, and magenta.
    // filescape: its cluster tones instead — moss, teal and ocean
    // (styles/brands/filescape.css), the wash behind its other screens.
    const hue1 = filescape ? 125 + (s1 % 30) - 15 : 260 + (s1 % 40) - 20; // 240-300 range
    const hue2 = filescape ? 186 + (s2 % 24) - 12 : 270 + (s2 % 50) - 25;
    const hue3 = filescape ? 214 + (s3 % 24) - 12 : 280 + (s3 % 30) - 15;
    // Light mode: brighter purples on white base; dark mode: deeper purples on black base
    // Dark: deep indigo / violet glows sinking into near-black, the way
    // the landing's space tiles read. Light: the same glows as pale
    // washes on warm paper.
    const l1 = isLight ? 78 : 30;
    const l2 = isLight ? 72 : 22;
    const l3 = isLight ? 82 : 34;
    const a1 = isLight ? 0.55 : 0.7;
    const a2 = isLight ? 0.45 : 0.6;
    const a3 = isLight ? 0.4 : 0.5;
    if (filescape) {
        // Quieter than the platform's glows: tone blooms on the white
        // canvas ground, as in the brand's gradient wash.
        return [
            `radial-gradient(ellipse ${r1}% ${r1 + 15}% at ${x1}% ${y1}%, hsla(${hue1}, 26%, 62%, 0.26) 0%, transparent 100%)`,
            `radial-gradient(ellipse ${r2 + 10}% ${r2}% at ${x2}% ${y2}%, hsla(${hue2}, 36%, 58%, 0.2) 0%, transparent 100%)`,
            `radial-gradient(ellipse ${r3}% ${r3 + 20}% at ${x3}% ${y3}%, hsla(${hue3}, 46%, 60%, 0.22) 0%, transparent 100%)`,
            'linear-gradient(180deg, #fff, #fcfdfe 40%, #f7fafc)',
        ].join(', ');
    }
    const base = isLight
        ? 'linear-gradient(135deg, #f3effa 0%, #ebe6f4 50%, #f8f6f2 100%)'
        : 'linear-gradient(135deg, #0b0916 0%, #120b26 50%, #06060a 100%)';
    return [
        `radial-gradient(ellipse ${r1}% ${r1 + 15}% at ${x1}% ${y1}%, hsla(${hue1}, 62%, ${l1}%, ${a1}) 0%, transparent 100%)`,
        `radial-gradient(ellipse ${r2 + 10}% ${r2}% at ${x2}% ${y2}%, hsla(${hue2}, 55%, ${l2}%, ${a2}) 0%, transparent 100%)`,
        `radial-gradient(ellipse ${r3}% ${r3 + 20}% at ${x3}% ${y3}%, hsla(${hue3}, 70%, ${l3}%, ${a3}) 0%, transparent 100%)`,
        base,
    ].join(', ');
}
