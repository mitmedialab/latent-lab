'use client';

import { useEffect } from 'react';
import { useSearchParams, useRouter } from 'next/navigation';
import { useSession } from 'next-auth/react';

import {
    MAX_UPLOAD_ROWS,
    MIN_UPLOAD_ROWS,
    MIN_UPLOAD_FILES,
} from '@/constants/files';
import { useToast } from '@/contexts/ToastContext';
import FolderUpload from '@/components/features/upload/FolderUpload';
import { LimitBanner } from '@/components/features/upload/LimitBanner';
import SheetUpload from '@/components/features/upload/SheetUpload';
import Tabs, { Tab } from '@/components/ui/tabs';
import { useDatasetUpload } from '@/hooks/useDatasetUpload';
import { useIsElectron } from '@/hooks/useIsElectron';
import LiveFolderUpload from '@/components/features/upload/LiveFolderUpload';
import LiveUrlUpload from '@/components/features/upload/LiveUrlUpload';
import SocialMediaUpload from '@/components/features/upload/SocialMediaUpload';
import GenerateUpload from '@/components/features/upload/generate/GenerateUpload';
import NewLandscape from '@/components/brand/filescape/NewLandscape';
import MirrorUpload from '@/components/brand/mirror/Upload';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import '@/styles/upload-theme.css';

const DEFAULT_TAB = 'sheet';

interface UploadPageClientProps {
    liveFoldersAvailable: boolean;
    generateAvailable: boolean;
    /** Upload-tab values this deployment exposes (server-published, ADR-074). */
    allowedUploadMethods: string[];
    /** The deployment can send mail (GET /v1/app `email_notifications`). */
    emailNotifications?: boolean;
}

export default function UploadPageClient({
    liveFoldersAvailable,
    generateAvailable,
    allowedUploadMethods,
    emailNotifications,
}: UploadPageClientProps) {
    const router = useRouter();
    const searchParams = useSearchParams();
    const { showToast } = useToast();
    const isElectron = useIsElectron();
    const { data: session } = useSession();

    const {
        isLoading,
        handleSheetSubmit,
        handleCSVUpload,
        handleFolderUpload,
        handleSocialMediaFileDrop,
        handleSocialMediaProceed,
        uploadProgress,
        uploadedSlug,
        errorType,
        errorMessage,
        errorStatus,
    } = useDatasetUpload();

    const handleLiveFolderUpload = () => {
        // This will be handled by the LiveFolderUpload component itself
        console.log('Live folder dataset created');
    };

    // 'max_files' is rendered as the LimitBanner below instead of a toast
    useEffect(() => {
        if (errorType === 'unknown') {
            showToast({
                title: 'Something went wrong',
                description: 'Please try again.',
                variant: 'error',
            });
        } else if (errorType === 'max_rows') {
            showToast({
                title: 'Too many rows',
                description: `You can only upload up to ${MAX_UPLOAD_ROWS} rows.`,
                variant: 'error',
            });
        } else if (errorType === 'min_rows') {
            showToast({
                title: 'Not enough rows',
                description: `You must upload at least ${MIN_UPLOAD_ROWS} rows.`,
                variant: 'error',
            });
        } else if (errorType === 'server') {
            // A 4xx with the server's own reason. 400/422 are about the
            // files (wrong type, no watch history in the export); any other
            // 4xx — the ADR-074 deployment gate's 404 — is not, so don't
            // blame the files for it.
            const aboutTheFiles = errorStatus === 400 || errorStatus === 422;
            showToast({
                title: aboutTheFiles ? "Couldn't read your files" : 'Upload refused',
                description: errorMessage ?? 'Please check the files and try again.',
                variant: 'error',
            });
        } else if (errorType === 'auth') {
            // The dataset needs an owner, so the server refuses an
            // anonymous upload. Reachable when a session expires while
            // files are being picked; send them to sign in and back.
            showToast({
                title: 'Please sign in',
                description:
                    'Your session has ended. Sign in to build your map, then upload again.',
                variant: 'error',
            });
            router.push(`/app?login=true&next=${encodeURIComponent('/upload')}`);
        } else if (errorType === 'min_files') {
            showToast({
                title: 'Not enough files',
                description: `You must upload at least ${MIN_UPLOAD_FILES} files.`,
                variant: 'error',
            });
        }
    }, [errorType, errorMessage, errorStatus, showToast, router]);

    const handleTabChange = (value: string) => {
        const newUrl = `?tab=${value}`;
        router.push(newUrl);
    };

    const baseTabs: Tab[] = [
        {
            value: 'sheet',
            label: 'Sheet Upload',
            icon: 'sheet',
            content: (
                <SheetUpload
                    isLoading={isLoading}
                    onCSVUpload={handleCSVUpload}
                    onSheetUpload={handleSheetSubmit}
                />
            ),
        },
        {
            value: 'folder',
            label: 'Folder Upload',
            icon: 'folder',
            content: <FolderUpload onUpload={handleFolderUpload} />,
        },
        {
            value: 'live-url',
            label: 'Live URL',
            icon: 'code',
            content: <LiveUrlUpload onUpload={handleLiveFolderUpload} />,
        },
        {
            value: 'mirror',
            label: 'Algorithmic Mirror',
            icon: 'mirror',
            content: (
                <SocialMediaUpload
                    onSocialMediaFileDrop={handleSocialMediaFileDrop}
                    onProceed={handleSocialMediaProceed}
                    isLoading={isLoading}
                />
            ),
        },
    ];

    // Conditionally add Live Folder tab if available
    const tabsWithLiveFolder: Tab[] = liveFoldersAvailable
        ? [
            ...baseTabs,
            {
                value: 'live-folder',
                label: 'Live Folder',
                icon: 'cogwheel',
                content: <LiveFolderUpload onUpload={handleLiveFolderUpload} />,
            },
        ]
        : baseTabs;

    // Conditionally add Generate tab if the deployment supports it. The
    // server component probes GET /generate/availability; belt-and-braces
    // skip on Electron (no generate workers in the native stack).
    const candidateTabs: Tab[] =
        generateAvailable && !isElectron
            ? [
                ...tabsWithLiveFolder,
                {
                    value: 'generate',
                    label: 'Generate',
                    icon: 'asterisk',
                    content: <GenerateUpload generateAvailable />,
                },
            ]
            : tabsWithLiveFolder;

    // Show only the doors this branded deployment exposes (ADR-074). The
    // server enforces the same allowlist at the HTTP boundary; this keeps
    // the UI from offering a tab whose upload would 404.
    const tabs: Tab[] = candidateTabs.filter((tab) =>
        allowedUploadMethods.includes(tab.value),
    );

    // Deep-linked ?tab= values must name a rendered trigger: the Radix
    // Tabs are uncontrolled, and a defaultValue matching no trigger (e.g.
    // ?tab=generate when the tab is unavailable or on Electron) renders
    // an empty pane. Fall back to the first rendered tab — 'sheet' is not
    // guaranteed to exist on every deployment.
    const fallbackTab = tabs[0]?.value ?? DEFAULT_TAB;
    const requestedTab = searchParams.get('tab') || fallbackTab;
    const activeTab = tabs.some((tab) => tab.value === requestedTab)
        ? requestedTab
        : fallbackTab;

    // Filescape in the DMG replaces the tab strip with its "New Landscape"
    // sheet over the local-folder door (ADR-074). Only in Electron: on the
    // web surface filescape opens no ingest door at all.
    if (ACTIVE_BRAND.slug === 'filescape' && isElectron) {
        return <NewLandscape />;
    }

    // Algorithmic Mirror replaces the tab strip with its upload screen over
    // the same social-media door and the same handlers (ADR-074).
    if (ACTIVE_BRAND.slug === 'mirror') {
        return (
            <MirrorUpload
                onSocialMediaFileDrop={handleSocialMediaFileDrop}
                onProceed={handleSocialMediaProceed}
                isLoading={isLoading}
                progress={uploadProgress}
                uploadedSlug={uploadedSlug}
                email={session?.user?.email ?? null}
                emailNotifications={!!emailNotifications}
            />
        );
    }

    return (
        <main className="llUpload flex flex-row flex-wrap w-full gap-6 pt-[72px] h-screen overflow-y-auto content-start pb-32">
            <div className="w-full max-w-3xl mx-auto">
                {/* Restyle only (the home screen's design language, see
                    styles/upload-theme.css): the tabs, forms and handlers
                    below are exactly what they were. */}
                <div className="llUploadHead">
                    <span className="llUploadEyebrow">
                        <span className="llUploadEyebrowDot" aria-hidden="true" />
                        {ACTIVE_BRAND.displayName} · new dataset
                    </span>
                    <h1 className="llUploadTitle">Create a New Dataset</h1>
                </div>
                <Tabs
                    defaultValue={activeTab}
                    tabs={tabs}
                    onValueChange={handleTabChange}
                />
                {errorType === 'max_files' && <LimitBanner className="mt-6" />}

                <div className="flex justify-center mt-12">
                    <button
                        type="button"
                        className="llUploadBack"
                        onClick={() => router.push('/app')}
                    >
                        ← Back to datasets
                    </button>
                </div>
                <div className="h-48" /> {/* Adjust h-32 to h-40, h-48, etc., if needed */}
            </div>
        </main>
    );
}
