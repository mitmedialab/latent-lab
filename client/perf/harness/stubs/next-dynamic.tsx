import React from 'react';

// next/dynamic stand-in: React.lazy behind a Suspense boundary.
export default function dynamic(loader: () => Promise<any>, _opts?: any) {
    const Lazy = React.lazy(() =>
        loader().then((m) => (m && m.default ? m : { default: m }))
    );
    return function Dynamic(props: any) {
        return (
            <React.Suspense fallback={null}>
                <Lazy {...props} />
            </React.Suspense>
        );
    };
}
