'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useState } from 'react';

import { Button } from '@/components/ui/button';
import { Icon } from '@/components/ui/icons';
import { BASE_URL } from '@/constants';
import { useUploadWithProgress } from '@/hooks/useUploadWithProgress';
import { useUploadStore } from '@/stores/useUploadStore';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import MirrorProcess from '@/components/brand/mirror/Process';
import FilescapeProgress from '@/components/brand/filescape/Progress';
import { UploadCSVFormData } from '@/types/UploadFormData';
import {
    CSVMetaDataFields,
    FileMetaDataFields,
    UploadFileFormData,
} from '@/types/UploadFormData';

const FALLBACK_SECONDS = 10;

export default function UploadProgressClient() {
    const router = useRouter();
    const searchParams = useSearchParams();
    const slug = searchParams.get('slug');
    const { dataToUpload, formData, metadata, reset, type } = useUploadStore();
    const { progress, uploadCSV, uploadFiles, cancelUpload } =
        useUploadWithProgress({
            onCancel: reset,
            onComplete: () => {
                router.push('/app');
            },
        });

    // Fallback timer state
    const [isFallback, setIsFallback] = useState(false);
    const [secondsLeft, setSecondsLeft] = useState(FALLBACK_SECONDS);

    useEffect(() => {
        let timer: NodeJS.Timeout | null = null;
        let countdown: NodeJS.Timeout | null = null;

        if (dataToUpload.length > 0 && formData) {
            if (type === 'csv') {
                uploadCSV(dataToUpload as string, {
                    formData: formData as UploadCSVFormData,
                    metadata: metadata as CSVMetaDataFields,
                });
            } else {
                uploadFiles(dataToUpload as File[], {
                    formData: formData as UploadFileFormData,
                    metadata: metadata as FileMetaDataFields,
                });
            }
        } else {
            setIsFallback(true);
            setSecondsLeft(FALLBACK_SECONDS);

            countdown = setInterval(() => {
                setSecondsLeft((sec) => (sec > 0 ? sec - 1 : 0));
            }, 1000);

            timer = setTimeout(() => {
                router.push('/app');
            }, FALLBACK_SECONDS * 1000);

            return () => {
                if (timer) clearTimeout(timer);
                if (countdown) clearInterval(countdown);
            };
        }

        return () => {
            cancelUpload();
        };
    }, []);

    // Safety net: poll for the dataset by slug and redirect once it exists,
    // independently of the upload XHR. A large folder upload can run for
    // many minutes — longer than the front proxy's timeout — so the upload
    // POST can come back as a 504 to the browser (firing handleUploadError,
    // never onComplete) even though the server finished the upload and
    // created the dataset. Without this poll the page would then sit on
    // "Upload In Progress" forever (the XHR was the only signal it waited
    // on). The dataset row only appears after the server-side upload fully
    // completes and commits, so its presence is a reliable "done" signal.
    useEffect(() => {
        if (!slug) return;
        let cancelled = false;
        const id = setInterval(poll, 5000);

        async function poll() {
            try {
                const res = await fetch(`${BASE_URL}/dataset/slug/${slug}`, {
                    credentials: 'include',
                    cache: 'no-store',
                });
                if (!cancelled && res.ok) {
                    clearInterval(id);
                    router.push('/app');
                }
            } catch {
                // transient network error — keep polling
            }
        }

        poll(); // also check immediately (handles a refresh after completion)

        return () => {
            cancelled = true;
            clearInterval(id);
        };
    }, [slug, router]);

    // Algorithmic Mirror wears its own processing screen (mirror-design/
    // mirror-process.html); the upload, poll and redirects above are shared.
    if (ACTIVE_BRAND.slug === 'mirror') {
        return (
            <MirrorProcess
                slug={slug}
                sending={dataToUpload.length > 0}
                percent={progress}
                empty={isFallback && !slug}
                secondsLeft={secondsLeft}
                onHome={() => router.push('/app')}
            />
        );
    }

    // filescape: the New Landscape sheet's second step, in its own words
    // (no upload, no email — the files are read in place).
    if (ACTIVE_BRAND.slug === 'filescape') {
        return (
            <FilescapeProgress
                slug={slug}
                secondsLeft={secondsLeft}
                showCountdown={isFallback}
                onHome={() => router.push('/app')}
            />
        );
    }

    return (
        <main className="flex flex-col min-h-screen bg-black text-white">
            <div className="w-full max-w-[800px] flex flex-col items-center gap-10 pt-[120px] mx-auto">
                <div className="flex items-center gap-4">
                    <Icon name="loading" size={48} className="animate-spin" />
                    <h1 className="text-5xl font-bold p-0 m-0">
                        Upload In Progress
                    </h1>
                </div>
                {slug && (
                    <div className="flex justify-center w-full mt-2">
                        <div
                            className="flex items-center px-6 py-2 rounded-2xl border-2"
                            style={{
                                borderColor: 'var(--custom-blue-500, #2563eb)',
                            }}
                        >
                            <span className="font-semibold mr-2">
                                Your Upload ID:
                            </span>
                            <span className="font-mono font-bold text-custom-blue-500">
                                {slug}
                            </span>
                        </div>
                    </div>
                )}
                <div className="flex flex-col items-center gap-8">
                    <div className="w-full bg-custom-gray-800 rounded-3xl p-10">
                        <div className="flex flex-col gap-9">
                            <div className="flex items-center gap-3">
                                <Icon name="clock" size={24} />
                                <p className="text-xl p-0 m-0">
                                    We're preparing your space, which may take a
                                    few minutes
                                </p>
                            </div>

                            <div className="flex items-center gap-3">
                                <Icon name="email" size={24} />
                                <p className="text-xl p-0 m-0">
                                    You'll receive an email when it's ready
                                </p>
                            </div>

                            <div className="flex items-start gap-3">
                                <Icon
                                    name="redirect"
                                    size={24}
                                    className="mt-2"
                                />
                                <div className="flex flex-col">
                                    <p className="text-xl p-0 m-0">
                                        This page will redirect to your map when
                                        it is available
                                    </p>
                                    <p className="text-xl p-0 m-0">
                                        Otherwise, you can access it from the
                                        homepage
                                    </p>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>

                {isFallback && (
                    <div className="text-lg text-center text-white">
                        This page will redirect to the home page in:{' '}
                        <span className="font-mono font-bold">
                            {secondsLeft}
                        </span>{' '}
                        sec.
                    </div>
                )}

                <Button
                    variant="default"
                    size="default"
                    onClick={() => router.push('/app')}
                    className="py-2 min-w-[350px] font-bold text-xl"
                >
                    <Icon name="home" size={20} className="mr-2" />
                    Home
                </Button>
            </div>
        </main>
    );
}
