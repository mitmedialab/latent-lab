import { Suspense } from 'react';
import UploadProgressClient from './UploadProgressClient';

export default function UploadProgressPage() {
    return (
        <Suspense fallback={<div className="text-white p-10 text-2xl">Loading upload progress…</div>}>
            <UploadProgressClient />
        </Suspense>
    );
}
