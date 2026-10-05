// Minimal next/navigation stand-in for the perf harness (no app router).
const noop = () => {};

export function useRouter() {
    return {
        push: noop,
        replace: noop,
        back: noop,
        forward: noop,
        refresh: noop,
        prefetch: noop,
    };
}

export function usePathname(): string {
    return '/';
}

export function useSearchParams(): URLSearchParams {
    return new URLSearchParams(window.location.search);
}

export function notFound(): never {
    throw new Error('notFound()');
}

export function redirect(): never {
    throw new Error('redirect()');
}
