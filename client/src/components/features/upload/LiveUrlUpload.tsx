'use client';

import { useEffect, useState } from 'react';
import { useIsAdmin } from '@/hooks/useIsAdmin';
import { useRouter } from 'next/navigation';
import classNames from 'classnames';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Icon } from '@/components/ui/icons';
import { UploadHeader } from './components/UploadHeader';
import { BASE_URL } from '@/constants';

interface LiveUrlUploadProps {
    onUpload?: () => void;
}

interface SourceTypeSpec {
    source_type: string;
    label: string;
    description: string;
    default_sync_interval_seconds: number;
    supports_webhooks: boolean;
    materialises_on_disk: boolean;
}

interface CreateResponse {
    status: string;
    dataset_id: number;
    slug: string;
    source_type: string;
    webhook_secret?: string;
    webhook_path?: string;
}

export default function LiveUrlUpload({ onUpload }: LiveUrlUploadProps) {
    const router = useRouter();

    const [sourceTypes, setSourceTypes] = useState<SourceTypeSpec[]>([]);
    const [sourceType, setSourceType] = useState<string>('git');

    const [name, setName] = useState('');
    const [description, setDescription] = useState('');
    const [sourceUrl, setSourceUrl] = useState('');
    const [sourceRef, setSourceRef] = useState('main');
    const [authToken, setAuthToken] = useState('');
    const [syncIntervalSeconds, setSyncIntervalSeconds] = useState<number>(300);
    const [isPublic, setIsPublic] = useState(false);
    // Only admins may publish; everyone else's datasets are created private.
    const isAdmin = useIsAdmin();
    // ADR-058: opt-in author-region chunking for git sources. Off by default.
    const [authorChunking, setAuthorChunking] = useState(false);
    // ADR-059: textarea contents, one extension per line. Parsed on submit.
    // Server-side normalizer handles case, leading-dot, dedup; this state is
    // just whatever the user typed.
    const [excludeExtensionsRaw, setExcludeExtensionsRaw] = useState('');

    // Google Drive (source_type='gdrive'): per-user OAuth. The refresh
    // token returned by the consent popup is submitted as auth_token.
    const [driveRefreshToken, setDriveRefreshToken] = useState('');
    const [driveEmail, setDriveEmail] = useState<string | null>(null);
    const [driveConnecting, setDriveConnecting] = useState(false);
    const [driveError, setDriveError] = useState<string | null>(null);
    const [exportNative, setExportNative] = useState(false);

    const isGoogleDrive = sourceType === 'gdrive';

    const [isCreating, setIsCreating] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [created, setCreated] = useState<CreateResponse | null>(null);

    const isGithub = /^https:\/\/github\.com\//i.test(sourceUrl.trim());
    const activeSpec = sourceTypes.find((s) => s.source_type === sourceType);

    useEffect(() => {
        let cancelled = false;
        (async () => {
            try {
                const r = await fetch(`${BASE_URL}/live-source-types`, {
                    credentials: 'include',
                });
                if (!r.ok) return;
                const data = await r.json();
                if (!cancelled && Array.isArray(data?.source_types)) {
                    setSourceTypes(data.source_types);
                    if (data.source_types[0]?.source_type) {
                        setSourceType(data.source_types[0].source_type);
                        setSyncIntervalSeconds(
                            data.source_types[0].default_sync_interval_seconds || 300,
                        );
                    }
                }
            } catch {
                // Best-effort — fall back to the hardcoded "git" default.
            }
        })();
        return () => {
            cancelled = true;
        };
    }, []);

    const connectGoogleDrive = () => {
        setDriveError(null);
        setDriveConnecting(true);
        const popup = window.open(
            `${BASE_URL}/v1/auth/gdrive/start`,
            'gdrive-oauth',
            'width=520,height=640',
        );
        if (!popup) {
            setDriveConnecting(false);
            setDriveError('Popup blocked. Allow popups and try again.');
            return;
        }
        const onMessage = (event: MessageEvent) => {
            // The consent-relay page is served same-origin (app server
            // sits behind the same host), so reject anything else.
            if (event.origin !== window.location.origin) return;
            const data = event.data as
                | {
                      type?: string;
                      ok?: boolean;
                      refresh_token?: string;
                      email?: string | null;
                      error?: string;
                  }
                | undefined;
            if (!data || data.type !== 'gdrive-oauth') return;
            window.removeEventListener('message', onMessage);
            setDriveConnecting(false);
            if (data.ok && data.refresh_token) {
                setDriveRefreshToken(data.refresh_token);
                setDriveEmail(data.email ?? null);
            } else {
                setDriveError(data.error || 'Google Drive authorization failed.');
            }
        };
        window.addEventListener('message', onMessage);
    };

    const handleCreate = async () => {
        if (!name || !sourceUrl) return;
        if (isGoogleDrive && !driveRefreshToken) {
            setError('Connect your Google account before creating the dataset.');
            return;
        }
        try {
            setIsCreating(true);
            setError(null);
            const response = await fetch(`${BASE_URL}/create-live-url-dataset`, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name,
                    description,
                    source_type: sourceType,
                    source_url: sourceUrl.trim(),
                    source_ref: sourceRef.trim() || 'main',
                    auth_token:
                        (isGoogleDrive ? driveRefreshToken : authToken) || null,
                    sync_interval_seconds: syncIntervalSeconds,
                    public: isPublic,
                    settings: (() => {
                        const s: Record<string, unknown> = {};
                        if (sourceType === 'git' && authorChunking) {
                            s.code_chunking_method = 'author';
                        }
                        if (isGoogleDrive && exportNative) {
                            s.gdrive_export_native = true;
                        }
                        const exts = excludeExtensionsRaw
                            .split(/[\n,]/)
                            .map((x) => x.trim())
                            .filter(Boolean);
                        if (exts.length > 0) {
                            s.exclude_extensions = exts;
                        }
                        return Object.keys(s).length > 0 ? s : undefined;
                    })(),
                }),
            });
            if (!response.ok) {
                const errorData = await response.json().catch(() => null);
                let errorMsg = 'Failed to create live URL dataset';
                if (errorData?.detail) {
                    if (typeof errorData.detail === 'string') {
                        errorMsg = errorData.detail;
                    } else if (Array.isArray(errorData.detail)) {
                        errorMsg = errorData.detail
                            .map((e: { msg?: string }) => e.msg || String(e))
                            .join('; ');
                    }
                }
                throw new Error(errorMsg);
            }
            const data = (await response.json()) as CreateResponse;
            setCreated(data);
            onUpload?.();
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Failed to create dataset');
        } finally {
            setIsCreating(false);
        }
    };

    return (
        <div className="flex flex-col">
            <UploadHeader
                icon="code"
                title="Live URL Dataset"
                subtitle="Follow a remote git repository and reflect changes as they're pushed"
            />

            <div className="border-[1.5px] border-custom-gray-300 border-solid my-3" />

            <div className="pb-12 px-12">
                {error && (
                    <div className="bg-red-900/20 border border-red-500 rounded-lg p-4 mb-6">
                        <div className="flex items-center">
                            <Icon name="close" size={20} className="text-red-400 mr-3" />
                            <span className="text-red-400">Error: {error}</span>
                        </div>
                    </div>
                )}

                {created ? (
                    <div className="space-y-6">
                        <div className="bg-green-900/20 border border-green-500 rounded-lg p-6">
                            <h3 className="text-lg font-semibold text-green-300 mb-2">
                                Dataset created
                            </h3>
                            <p className="text-white text-sm">
                                Initial setup & ingest will start within a few seconds.
                                {created.webhook_secret
                                    ? ` Add the webhook below to your source for near-realtime updates; otherwise the server will poll every ${syncIntervalSeconds}s.`
                                    : ` The server will poll every ${syncIntervalSeconds}s for changes.`}
                            </p>
                        </div>
                        {created.webhook_secret && created.webhook_path && (
                            <div className="space-y-3">
                                <div>
                                    <label className="text-white text-sm">Webhook URL</label>
                                    <div className="font-mono text-xs bg-black/40 border border-custom-gray-200 rounded p-3 break-all text-white">
                                        {`${BASE_URL}${created.webhook_path}`}
                                    </div>
                                </div>
                                <div>
                                    <label className="text-white text-sm">
                                        Webhook secret (paste into GitHub → Settings → Webhooks →
                                        Secret)
                                    </label>
                                    <div className="font-mono text-xs bg-black/40 border border-custom-gray-200 rounded p-3 break-all text-white">
                                        {created.webhook_secret}
                                    </div>
                                </div>
                                <div className="text-xs text-custom-gray-200">
                                    Set Content type to <code>application/json</code>, send only the
                                    <code> push</code> event, and select your branch.
                                </div>
                            </div>
                        )}
                        <Button
                            onClick={() => router.push('/app')}
                            className="w-full py-3 text-base font-medium"
                        >
                            <Icon name="home" size={20} className="mr-3" />
                            Go to app
                        </Button>
                    </div>
                ) : (
                    <div className="flex flex-col max-w-xl mx-auto gap-6">
                        {sourceTypes.length > 1 && (
                            <div className="flex flex-col gap-[2px]">
                                <label className="text-white">Source type</label>
                                <select
                                    value={sourceType}
                                    onChange={(e) => {
                                        setSourceType(e.target.value);
                                        const next = sourceTypes.find(
                                            (s) => s.source_type === e.target.value,
                                        );
                                        if (next) {
                                            setSyncIntervalSeconds(
                                                next.default_sync_interval_seconds,
                                            );
                                        }
                                    }}
                                    className="bg-gray-800 text-white border border-custom-gray-200 rounded px-3 py-2"
                                >
                                    {sourceTypes.map((s) => (
                                        <option key={s.source_type} value={s.source_type}>
                                            {s.label}
                                        </option>
                                    ))}
                                </select>
                                {activeSpec && (
                                    <span className="text-custom-gray-200 text-xs mt-1">
                                        {activeSpec.description}
                                    </span>
                                )}
                            </div>
                        )}

                        <div className="flex flex-col gap-[2px]">
                            <label className="text-white flex items-center gap-1">
                                <Icon
                                    size={10}
                                    name="asterisk"
                                    className="text-custom-blue-500"
                                />
                                {sourceType === 'git'
                                    ? 'Repository URL'
                                    : isGoogleDrive
                                      ? 'Google Drive folder URL'
                                      : 'Source URL'}
                            </label>
                            <Input
                                type="text"
                                placeholder={
                                    sourceType === 'git'
                                        ? 'https://github.com/owner/repo.git'
                                        : isGoogleDrive
                                          ? 'https://drive.google.com/drive/folders/…'
                                          : 'https://example.com/api/feed'
                                }
                                value={sourceUrl}
                                onChange={(e) => setSourceUrl(e.target.value)}
                            />
                            {sourceType === 'git' && sourceUrl && !isGithub && (
                                <span className="text-yellow-400 text-xs mt-1">
                                    Non-GitHub remotes work, but file links will fall back to
                                    file:// paths.
                                </span>
                            )}
                        </div>

                        {sourceType === 'git' && (
                            <div className="flex flex-col gap-[2px]">
                                <label className="text-white">Branch / ref</label>
                                <Input
                                    type="text"
                                    placeholder="main"
                                    value={sourceRef}
                                    onChange={(e) => setSourceRef(e.target.value)}
                                />
                            </div>
                        )}

                        <div className="flex flex-col gap-[2px]">
                            <label className="text-white flex items-center gap-1">
                                <Icon
                                    size={10}
                                    name="asterisk"
                                    className="text-custom-blue-500"
                                />
                                Dataset name
                            </label>
                            <Input
                                type="text"
                                placeholder="Enter dataset name"
                                value={name}
                                onChange={(e) => setName(e.target.value)}
                            />
                        </div>

                        <div className="flex flex-col gap-[2px]">
                            <label className="text-white">Description</label>
                            <Input
                                type="text"
                                placeholder="Describe your dataset"
                                value={description}
                                onChange={(e) => setDescription(e.target.value)}
                            />
                        </div>

                        {!isGoogleDrive && (
                            <div className="flex flex-col gap-[2px]">
                                <label className="text-white">
                                    Access token (optional)
                                </label>
                                <Input
                                    type="password"
                                    placeholder={
                                        sourceType === 'git'
                                            ? 'ghp_… or github_pat_…'
                                            : 'Bearer token for the source'
                                    }
                                    value={authToken}
                                    onChange={(e) => setAuthToken(e.target.value)}
                                    autoComplete="new-password"
                                />
                                <span className="text-custom-gray-200 text-xs mt-1">
                                    Required for private sources. Encrypted at rest;
                                    never returned by the API and never echoed in logs.
                                    {sourceType === 'git' &&
                                        ' For GitHub, use a fine-grained PAT scoped to this repo with Contents: Read-only.'}
                                </span>
                            </div>
                        )}

                        {isGoogleDrive && (
                            <div className="flex flex-col gap-2">
                                <label className="text-white flex items-center gap-1">
                                    <Icon
                                        size={10}
                                        name="asterisk"
                                        className="text-custom-blue-500"
                                    />
                                    Google account
                                </label>
                                {driveRefreshToken ? (
                                    <div className="flex items-center gap-2 text-green-400 text-sm">
                                        <Icon name="google" size={16} />
                                        <span>
                                            Connected
                                            {driveEmail ? ` as ${driveEmail}` : ''}
                                        </span>
                                        <button
                                            type="button"
                                            className="text-custom-gray-200 underline text-xs ml-2"
                                            onClick={() => {
                                                setDriveRefreshToken('');
                                                setDriveEmail(null);
                                            }}
                                        >
                                            disconnect
                                        </button>
                                    </div>
                                ) : (
                                    <Button
                                        onClick={connectGoogleDrive}
                                        disabled={driveConnecting}
                                        className="w-fit px-4 py-2 text-sm"
                                    >
                                        {driveConnecting ? (
                                            <>
                                                <Icon
                                                    name="loading"
                                                    size={16}
                                                    className="animate-spin mr-2"
                                                />
                                                Waiting for Google…
                                            </>
                                        ) : (
                                            'Connect Google Drive'
                                        )}
                                    </Button>
                                )}
                                {driveError && (
                                    <span className="text-red-400 text-xs">
                                        {driveError}
                                    </span>
                                )}
                                <span className="text-custom-gray-200 text-xs">
                                    Grants read-only access to your Drive. Share the
                                    folder with your own account. The token is
                                    encrypted at rest and never returned by the API.
                                </span>
                                <div className="flex items-center space-x-3 mt-2">
                                    <input
                                        type="checkbox"
                                        id="gdrive-export-native"
                                        checked={exportNative}
                                        onChange={(e) =>
                                            setExportNative(e.target.checked)
                                        }
                                        className="w-4 h-4 text-custom-blue-400 bg-gray-800 border-custom-gray-200 rounded focus:ring-custom-blue-400 focus:ring-2"
                                    />
                                    <label
                                        htmlFor="gdrive-export-native"
                                        className="text-white"
                                    >
                                        Export Google Docs / Sheets / Slides
                                    </label>
                                </div>
                                <span className="text-custom-gray-200 text-xs ml-7">
                                    Native Google files have no downloadable bytes;
                                    when on, Docs &amp; Slides export to text and
                                    Sheets to CSV (first tab only). When off they're
                                    skipped; regular files (PDF, images, .txt, …)
                                    always ingest.
                                </span>
                            </div>
                        )}

                        <div className="flex flex-col gap-[2px]">
                            <label className="text-white">Sync interval (seconds)</label>
                            <Input
                                type="number"
                                value={String(syncIntervalSeconds)}
                                onChange={(e) =>
                                    setSyncIntervalSeconds(Math.max(60, Number(e.target.value) || 300))
                                }
                            />
                            <span className="text-custom-gray-200 text-xs mt-1">
                                How often to poll for changes. Webhook deliveries trigger a
                                sync within seconds regardless of this value.
                            </span>
                        </div>

                        {sourceType === 'git' && (
                            <div className="flex flex-col gap-1">
                                <div className="flex items-center space-x-3">
                                    <input
                                        type="checkbox"
                                        id="author-chunking"
                                        checked={authorChunking}
                                        onChange={(e) => setAuthorChunking(e.target.checked)}
                                        className="w-4 h-4 text-custom-blue-400 bg-gray-800 border-custom-gray-200 rounded focus:ring-custom-blue-400 focus:ring-2"
                                    />
                                    <label htmlFor="author-chunking" className="text-white">
                                        Split files by author region (git blame)
                                    </label>
                                </div>
                                {authorChunking && (
                                    <span className="text-custom-gray-200 text-xs ml-7">
                                        Each contiguous same-author run of lines becomes its own
                                        point. Requires a full clone (slower initial sync) and
                                        produces ~2&ndash;4&times; more embeddings per repo.
                                        Author, commit, and line range land in the metadata so
                                        you can color and filter by them.
                                    </span>
                                )}
                            </div>
                        )}

                        <div className="flex flex-col gap-[2px]">
                            <label className="text-white">
                                Exclude file extensions (optional)
                            </label>
                            <textarea
                                placeholder={".json\n.csv\n.lock"}
                                value={excludeExtensionsRaw}
                                onChange={(e) => setExcludeExtensionsRaw(e.target.value)}
                                rows={3}
                                className="bg-gray-800 text-white border border-custom-gray-200 rounded px-3 py-2 font-mono text-sm"
                            />
                            <span className="text-custom-gray-200 text-xs mt-1">
                                One per line (commas also work). Lock files, generated
                                JSON, fixtures, etc. Case-insensitive; the leading dot is
                                added if you omit it.
                            </span>
                        </div>

                        {isAdmin && (
                        <div className="flex items-center space-x-3">
                            <input
                                type="checkbox"
                                id="public-url"
                                checked={isPublic}
                                onChange={(e) => setIsPublic(e.target.checked)}
                                className="w-4 h-4 text-custom-blue-400 bg-gray-800 border-custom-gray-200 rounded focus:ring-custom-blue-400 focus:ring-2"
                            />
                            <label htmlFor="public-url" className="text-white">
                                Make this dataset public
                            </label>
                        </div>
                        )}

                        <Button
                            onClick={handleCreate}
                            disabled={
                                !name ||
                                !sourceUrl ||
                                isCreating ||
                                (isGoogleDrive && !driveRefreshToken)
                            }
                            className={classNames(
                                'w-full py-3 text-base font-medium transition-all duration-200',
                                {
                                    'opacity-50 cursor-not-allowed':
                                        !name ||
                                        !sourceUrl ||
                                        isCreating ||
                                        (isGoogleDrive && !driveRefreshToken),
                                }
                            )}
                        >
                            {isCreating ? (
                                <>
                                    <Icon name="loading" size={20} className="animate-spin mr-3" />
                                    Creating Live URL Dataset...
                                </>
                            ) : (
                                <>
                                    <Icon name="code" size={20} className="mr-3" />
                                    Create Live URL Dataset
                                </>
                            )}
                        </Button>
                    </div>
                )}
            </div>
        </div>
    );
}
