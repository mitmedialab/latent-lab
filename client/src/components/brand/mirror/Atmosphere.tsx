/**
 * Atmospheric backdrop for Mirror's landing and upload screens (ADR-074):
 * aurora gradients that drift slowly, film grain, and a vignette. Never
 * used on the map canvas.
 */
export default function Atmosphere({ seed = 7, intensity = 1 }: { seed?: number; intensity?: number }) {
    const a = `am-aurA-${seed}`;
    const b = `am-aurB-${seed}`;
    return (
        <div className="am-atmosphere" aria-hidden>
            <div className="am-pan">
                <svg width="100%" height="100%" viewBox="0 0 1280 820" preserveAspectRatio="xMidYMid slice">
                    <defs>
                        <radialGradient id={a} cx="0.25" cy="0.3" r="0.5">
                            <stop offset="0%" stopColor="var(--am-violet)" stopOpacity={0.2 * intensity} />
                            <stop offset="100%" stopColor="var(--am-violet)" stopOpacity="0" />
                        </radialGradient>
                        <radialGradient id={b} cx="0.78" cy="0.72" r="0.55">
                            <stop offset="0%" stopColor="var(--am-cyan)" stopOpacity={0.13 * intensity} />
                            <stop offset="100%" stopColor="var(--am-cyan)" stopOpacity="0" />
                        </radialGradient>
                    </defs>
                    <rect width="1280" height="820" fill={`url(#${a})`} />
                    <rect width="1280" height="820" fill={`url(#${b})`} />
                </svg>
            </div>
            <div className="am-grain" />
            <div className="am-vignette" />
        </div>
    );
}
