// Static-asset module declarations for `tsc` on a fresh checkout.
//
// Next.js writes these same two references into next-env.d.ts on the first
// `next dev` / `next build`, but that file is gitignored, so `pnpm
// type-check` before any build (CI's client-checks job, a fresh clone)
// cannot resolve `import logo from './logo.png'` and fails with TS2307 on
// every image import. Referencing the types from a tracked file closes
// that gap; the generated next-env.d.ts stays harmlessly redundant.
/// <reference types="next" />
/// <reference types="next/image-types/global" />
