// CPU-profile summariser shared by run.mjs and longtasks.mjs: top functions
// by self and inclusive sampled time, keyed by `name file:line`.
export function summarizeProfile(profile, limit = 14) {
    if (!profile) return { self: [], inclusive: [], totalMs: 0 };
    const nodes = new Map(profile.nodes.map((n) => [n.id, n]));
    const parent = new Map();
    for (const n of profile.nodes) for (const c of n.children || []) parent.set(c, n.id);
    const selfMs = new Map();
    const inclMs = new Map();
    let totalMs = 0;
    const keyOf = (n) => {
        const cf = n.callFrame;
        const file = cf.url ? cf.url.split('/').slice(-2).join('/') : '';
        return `${cf.functionName || '(anonymous)'} ${file}${cf.lineNumber >= 0 ? ':' + (cf.lineNumber + 1) : ''}`;
    };
    const { samples, timeDeltas } = profile;
    for (let i = 0; i < samples.length; i++) {
        const dt = (timeDeltas[i] || 0) / 1000;
        totalMs += dt;
        const n = nodes.get(samples[i]);
        if (!n) continue;
        const k = keyOf(n);
        selfMs.set(k, (selfMs.get(k) || 0) + dt);
        const seen = new Set();
        let cur = n.id;
        while (cur !== undefined) {
            const nn = nodes.get(cur);
            const kk = keyOf(nn);
            if (!seen.has(kk)) {
                seen.add(kk);
                inclMs.set(kk, (inclMs.get(kk) || 0) + dt);
            }
            cur = parent.get(cur);
        }
    }
    const top = (m) =>
        Array.from(m.entries())
            .filter(([k]) => !k.startsWith('(root)') && !k.startsWith('(idle)') && !k.startsWith('(program)'))
            .sort((a, b) => b[1] - a[1])
            .slice(0, limit)
            .map(([k, v]) => ({ fn: k, ms: Math.round(v * 10) / 10 }));
    return { self: top(selfMs), inclusive: top(inclMs), totalMs: Math.round(totalMs) };
}

