'use client';

import { useState, useEffect } from 'react';
import { useIsAdmin } from '@/hooks/useIsAdmin';
import { useRouter } from 'next/navigation';
import classNames from 'classnames';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Icon } from '@/components/ui/icons';
import { UploadHeader } from './components/UploadHeader';
import { BASE_URL } from '@/constants';

interface LiveFolder {
    name: string;
    path: string;
    file_count: number;
    folder_count?: number;
}

interface Breadcrumb {
    name: string;
    path: string;
}

interface LiveFolderUploadProps {
    onUpload?: () => void;
}

export default function LiveFolderUpload({ onUpload }: LiveFolderUploadProps) {
    const router = useRouter();
    const [folders, setFolders] = useState<LiveFolder[]>([]);
    const [breadcrumbs, setBreadcrumbs] = useState<Breadcrumb[]>([]);
    const [currentPath, setCurrentPath] = useState<string | null>(null);
    const [rootPath, setRootPath] = useState<string | null>(null);
    const [rootEditable, setRootEditable] = useState(false);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [selectedFolder, setSelectedFolder] = useState<LiveFolder | null>(null);
    const [isCreating, setIsCreating] = useState(false);
    const [isRefreshing, setIsRefreshing] = useState(false);

    // Root ("starting folder") editor state
    const [isEditingRoot, setIsEditingRoot] = useState(false);
    const [rootDraft, setRootDraft] = useState('');
    const [isSavingRoot, setIsSavingRoot] = useState(false);
    const [rootError, setRootError] = useState<string | null>(null);

    // Form state
    const [datasetName, setDatasetName] = useState('');
    const [description, setDescription] = useState('');
    const [isPublic, setIsPublic] = useState(false);
    // Only admins may publish; everyone else's datasets are created private.
    const isAdmin = useIsAdmin();

    useEffect(() => {
        fetchFolders();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    const fetchFolders = async (path?: string, isManualRefresh = false) => {
        try {
            setError(null);
            if (isManualRefresh) {
                setIsRefreshing(true);
            } else {
                setLoading(true);
            }

            const url = path
                ? `${BASE_URL}/live-folders?path=${encodeURIComponent(path)}`
                : `${BASE_URL}/live-folders`;
            const response = await fetch(url, {
                credentials: 'include',
            });

            if (!response.ok) {
                const errorData = await response.json().catch(() => null);
                throw new Error(
                    typeof errorData?.detail === 'string'
                        ? errorData.detail
                        : 'Failed to fetch available folders'
                );
            }

            const data = await response.json();
            setFolders(data.folders);
            setBreadcrumbs(data.breadcrumbs ?? []);
            setCurrentPath(data.current_path ?? null);
            setRootPath(data.root_path ?? null);
            setRootEditable(Boolean(data.editable));
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Failed to load folders');
        } finally {
            setLoading(false);
            setIsRefreshing(false);
        }
    };

    const navigateTo = (path: string) => {
        setSelectedFolder(null);
        fetchFolders(path);
    };

    const handleSaveRoot = async () => {
        const path = rootDraft.trim();
        if (!path) return;

        try {
            setIsSavingRoot(true);
            setRootError(null);
            const response = await fetch(`${BASE_URL}/live-folders/root`, {
                method: 'PATCH',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ path }),
            });

            if (!response.ok) {
                const errorData = await response.json().catch(() => null);
                throw new Error(
                    typeof errorData?.detail === 'string'
                        ? errorData.detail
                        : 'Failed to update starting folder'
                );
            }

            const data = await response.json();
            setIsEditingRoot(false);
            setSelectedFolder(null);
            await fetchFolders(data.root_path);
        } catch (err) {
            setRootError(err instanceof Error ? err.message : 'Failed to update starting folder');
        } finally {
            setIsSavingRoot(false);
        }
    };

    const generateSlug = (name: string) => {
        return name
            .toLowerCase()
            .replace(/[^a-z0-9]/g, '-')
            .replace(/-+/g, '-')
            .replace(/^-|-$/g, '');
    };

    const handleCreateDataset = async () => {
        if (!selectedFolder || !datasetName) return;

        try {
            setIsCreating(true);
            const response = await fetch(`${BASE_URL}/create-live-dataset`, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    folder_path: selectedFolder.path,
                    name: datasetName,
                    slug: generateSlug(datasetName),
                    description,
                    public: isPublic,
                }),
            });

            if (!response.ok) {
                const errorData = await response.json().catch(() => null);
                let errorMsg = 'Failed to create live dataset';
                if (errorData?.detail) {
                    if (typeof errorData.detail === 'string') {
                        errorMsg = errorData.detail;
                    } else if (Array.isArray(errorData.detail)) {
                        errorMsg = errorData.detail.map((e: { msg?: string }) => e.msg || String(e)).join('; ');
                    }
                }
                throw new Error(errorMsg);
            }

            onUpload?.();
            router.push('/app');
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Failed to create dataset');
        } finally {
            setIsCreating(false);
        }
    };

    return (
        <div className="flex flex-col">
            <UploadHeader
                icon="folder"
                title="Live Folder Dataset"
                subtitle="Connect a local folder to continuously monitor for changes"
            />

            <div className="border-[1.5px] border-custom-gray-300 border-solid my-3" />

            <div className="pb-12 px-12">
                {loading && (
                    <div className="flex items-center justify-center py-12">
                        <Icon name="loading" size={32} className="animate-spin text-white" />
                        <span className="ml-3 text-white">Loading available folders...</span>
                    </div>
                )}

                {error && (
                    <div className="bg-red-900/20 border border-red-500 rounded-lg p-6">
                        <div className="flex items-center">
                            <Icon name="close" size={20} className="text-red-400 mr-3" />
                            <span className="text-red-400">Error: {error}</span>
                        </div>
                        <div className="flex gap-3 mt-4">
                            <Button onClick={() => fetchFolders(currentPath ?? undefined)} variant="outline">
                                Retry
                            </Button>
                            {currentPath && rootPath && currentPath !== rootPath && (
                                <Button onClick={() => navigateTo(rootPath)} variant="outline">
                                    Back to starting folder
                                </Button>
                            )}
                        </div>
                    </div>
                )}

                {!loading && !error && (
                    <div className="space-y-8">
                        <div>
                            {rootEditable && (
                                <div className="mb-4">
                                    {isEditingRoot ? (
                                        <div className="flex items-center gap-2">
                                            <span className="text-custom-gray-200 text-sm whitespace-nowrap">
                                                Starting folder:
                                            </span>
                                            <div className="flex-1">
                                                <Input
                                                    type="text"
                                                    value={rootDraft}
                                                    placeholder="/Users/you/Desktop"
                                                    onChange={(e) => setRootDraft(e.target.value)}
                                                    onKeyDown={(e) => {
                                                        if (e.key === 'Enter') handleSaveRoot();
                                                        if (e.key === 'Escape') {
                                                            setIsEditingRoot(false);
                                                            setRootError(null);
                                                        }
                                                    }}
                                                    className="w-full"
                                                />
                                            </div>
                                            <Button
                                                onClick={handleSaveRoot}
                                                disabled={isSavingRoot || !rootDraft.trim()}
                                                variant="outline"
                                            >
                                                {isSavingRoot ? 'Saving...' : 'Save'}
                                            </Button>
                                            <Button
                                                onClick={() => {
                                                    setIsEditingRoot(false);
                                                    setRootError(null);
                                                }}
                                                variant="outline"
                                            >
                                                Cancel
                                            </Button>
                                        </div>
                                    ) : (
                                        <div className="flex items-center gap-2 text-sm">
                                            <span className="text-custom-gray-200">
                                                Starting folder:
                                            </span>
                                            <span className="text-white font-mono truncate">{rootPath}</span>
                                            <button
                                                onClick={() => {
                                                    setRootDraft(rootPath ?? '');
                                                    setRootError(null);
                                                    setIsEditingRoot(true);
                                                }}
                                                className="text-custom-blue-400 hover:text-custom-blue-300 underline whitespace-nowrap"
                                            >
                                                Change
                                            </button>
                                        </div>
                                    )}
                                    {rootError && (
                                        <p className="text-red-400 text-sm mt-2">{rootError}</p>
                                    )}
                                </div>
                            )}

                            {breadcrumbs.length > 0 && (
                                <nav
                                    aria-label="Folder path"
                                    className="flex items-center flex-wrap gap-1 mb-4 px-3 py-2 bg-gray-800/40 border border-custom-gray-200 rounded-md text-sm font-mono"
                                >
                                    {breadcrumbs.map((crumb, i) => {
                                        const isLast = i === breadcrumbs.length - 1;
                                        return (
                                            <span key={crumb.path} className="flex items-center gap-1">
                                                {i > 0 && (
                                                    <span className="text-custom-gray-200">/</span>
                                                )}
                                                {isLast ? (
                                                    <span className="text-white font-semibold">
                                                        {crumb.name}
                                                    </span>
                                                ) : (
                                                    <button
                                                        onClick={() => navigateTo(crumb.path)}
                                                        className="text-custom-blue-400 hover:text-custom-blue-300 hover:underline"
                                                        title={`Go to ${crumb.path}`}
                                                    >
                                                        {crumb.name}
                                                    </button>
                                                )}
                                            </span>
                                        );
                                    })}
                                </nav>
                            )}

                            <div className="flex items-center gap-3 mb-6">
                                <h3 className="text-xl font-semibold text-white">
                                    Folders ({folders.length})
                                </h3>
                                <button
                                    onClick={() => fetchFolders(currentPath ?? undefined, true)}
                                    disabled={isRefreshing}
                                    className={classNames(
                                        'p-1.5 rounded-md transition-colors',
                                        {
                                            'hover:bg-gray-700 text-gray-400 hover:text-white cursor-pointer': !isRefreshing,
                                            'text-gray-600 cursor-not-allowed': isRefreshing,
                                        }
                                    )}
                                    title="Refresh folder list"
                                >
                                    <Icon name="refresh" size={18} className={classNames( { 'animate-spin': isRefreshing })} />
                                </button>
                                <span className="text-custom-gray-200 text-sm">
                                    Click to select · Double-click to open
                                </span>
                            </div>

                            {folders.length === 0 ? (
                                <div className="border-2 border-dashed border-custom-gray-200 rounded-lg py-16 text-center">
                                    <Icon name="folder" size={48} className="mx-auto mb-4 text-custom-gray-200" />
                                    <p className="text-white text-lg mb-2">No subfolders here</p>
                                    <p className="text-custom-gray-200 text-sm">
                                        Use the path above to navigate back up.
                                    </p>
                                </div>
                            ) : (
                                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                                    {folders.map((folder) => (
                                        <div
                                            key={folder.path}
                                            className={classNames(
                                                'border-2 rounded-lg p-6 cursor-pointer transition-all duration-200 hover:border-gray-300 select-none',
                                                {
                                                    'border-custom-blue-400 bg-custom-blue-400/10': selectedFolder?.path === folder.path,
                                                    'border-custom-gray-200 bg-gray-800/40 hover:bg-gray-800/60': selectedFolder?.path !== folder.path,
                                                }
                                            )}
                                            onClick={() => setSelectedFolder(folder)}
                                            onDoubleClick={() => navigateTo(folder.path)}
                                        >
                                            <div className="flex items-start justify-between">
                                                <div className="flex-1 min-w-0">
                                                    <h4 className="font-medium text-white text-lg truncate">{folder.name}</h4>
                                                    <p className="text-custom-gray-200 text-sm mt-2">
                                                        {folder.file_count} {folder.file_count === 1 ? 'file' : 'files'}
                                                        {typeof folder.folder_count === 'number' && folder.folder_count > 0 && (
                                                            <> · {folder.folder_count} {folder.folder_count === 1 ? 'folder' : 'folders'}</>
                                                        )}
                                                    </p>
                                                </div>
                                                <Icon
                                                    name="folder"
                                                    size={24}
                                                    className={classNames(
                                                        'flex-shrink-0 ml-3',
                                                        selectedFolder?.path === folder.path ? 'text-custom-blue-400' : 'text-custom-gray-200'
                                                    )}
                                                />
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>

                        {selectedFolder && (
                            <div className="bg-gray-900/50 border border-custom-gray-200 rounded-lg p-8 relative">
                                <button
                                    onClick={() => setSelectedFolder(null)}
                                    className="absolute p-1 pb-0 top-4 right-4 text-custom-gray-200"
                                >
                                    <Icon name="close" size={16} />
                                </button>

                                <h3 className="text-xl font-semibold text-white mb-6">Dataset Configuration</h3>
                                <p className="text-custom-gray-200 text-sm mb-6 font-mono truncate">
                                    {selectedFolder.path}
                                </p>

                                <div className="flex flex-col max-w-xl mx-auto gap-6">
                                    <div className="flex flex-col gap-[2px]">
                                        <label className="text-white flex items-center gap-1">
                                            <Icon
                                                size={10}
                                                name="asterisk"
                                                className="text-custom-blue-500"
                                            />
                                            Dataset Name
                                        </label>
                                        <Input
                                            type="text"
                                            placeholder="Enter dataset name"
                                            value={datasetName}
                                            onChange={(e) => setDatasetName(e.target.value)}
                                        />
                                    </div>

                                    <div className="flex flex-col gap-[2px]">
                                        <label className="text-white">
                                            Description
                                        </label>
                                        <Input
                                            type="text"
                                            placeholder="Describe your dataset"
                                            value={description}
                                            onChange={(e) => setDescription(e.target.value)}
                                        />
                                    </div>

                                    {isAdmin && (
                                    <div className="flex items-center space-x-3">
                                        <input
                                            type="checkbox"
                                            id="public"
                                            checked={isPublic}
                                            onChange={(e) => setIsPublic(e.target.checked)}
                                            className="w-4 h-4 text-custom-blue-400 bg-gray-800 border-custom-gray-200 rounded focus:ring-custom-blue-400 focus:ring-2"
                                        />
                                        <label htmlFor="public" className="text-white">
                                            Make this dataset public
                                        </label>
                                    </div>
                                    )}

                                    <Button
                                        onClick={handleCreateDataset}
                                        disabled={!datasetName || isCreating}
                                        className={classNames(
                                            'w-full py-3 text-base font-medium transition-all duration-200',
                                            {
                                                'opacity-50 cursor-not-allowed': !datasetName || isCreating,
                                            }
                                        )}
                                    >
                                        {isCreating ? (
                                            <>
                                                <Icon name="loading" size={20} className="animate-spin mr-3" />
                                                Creating Live Dataset...
                                            </>
                                        ) : (
                                            <>
                                                <Icon name="folder" size={20} className="mr-3" />
                                                Create Live Dataset
                                            </>
                                        )}
                                    </Button>
                                </div>
                            </div>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
}
