import { useRouter } from 'next/navigation';
import { useState } from 'react';

import {
    MAX_UPLOAD_ROWS,
    MIN_UPLOAD_ROWS,
    MAX_UPLOAD_FILES,
    MIN_UPLOAD_FILES,
} from '@/constants/files';
import { useDatasetStore } from '@/stores/useDatasetStore';
import { useFilesStore } from '@/stores/useFilesStore';
import { useColumnMappingStore } from '@/stores/useColumnMappingStore';
import { parseCSVFile } from '@/utils/csv';
import { BASE_URL } from '@/constants';
import { detectColumnTypes } from '@/utils/table';
import { generateRandomSlug } from '@/utils/slugs';
import { serverDetail } from '@/lib/serverDetail';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

interface SheetSubmitValues {
    sheetUrl: string;
    sheetName: string;
}

/** Bytes of the social-media upload sent so far (Algorithmic Mirror). */
export interface UploadProgress {
    loaded: number;
    total: number;
}

type ErrorType =
    | 'min_rows'
    | 'max_rows'
    | 'min_files'
    | 'max_files'
    | 'auth'
    | 'server'
    | 'unknown'
    | null;

export function useDatasetUpload() {
    const router = useRouter();
    const [isLoading, setIsLoading] = useState(false);
    const [errorType, setErrorType] = useState<ErrorType>(null);
    // Set alongside errorType === 'server': the server's own explanation
    // and the status it came with (400/422 are about the files; anything
    // else — the deployment gate's 404, say — is not).
    const [errorMessage, setErrorMessage] = useState<string | null>(null);
    const [errorStatus, setErrorStatus] = useState<number | null>(null);

    // The Mirror upload shows how far the POST has got, then — instead of
    // jumping to the progress page — a "we'll email you" confirmation that
    // names the new mirror's slug.
    const [uploadProgress, setUploadProgress] =
        useState<UploadProgress | null>(null);
    const [uploadedSlug, setUploadedSlug] = useState<string | null>(null);

    const [socialMediaFiles, setSocialMediaFiles] = useState<{
        tiktok?: File;
        youtube?: File;
        netflix?: File;
    }>({});

    const { setInitialData } = useDatasetStore();
    const { setFiles } = useFilesStore();
    const { setColumnMappings } = useColumnMappingStore();

    const handleSheetSubmit = async (values: SheetSubmitValues) => {
        try {
            setIsLoading(true);
            setErrorType(null);

            // First, verify the sheet is accessible and get its fields
            const queryParams = new URLSearchParams({
                url: values.sheetUrl,
                sheet_name: values.sheetName,
            });

            const response = await fetch(
                `${BASE_URL}/upload/sheet/preview?${queryParams.toString()}`,
                {
                    method: 'GET',
                    credentials: 'include',
                    headers: {
                        'Content-Type': 'application/json',
                    },
                }
            );

            if (!response.ok) {
                throw new Error('Failed to fetch sheet data');
            }

            const { raw_csv, name } = await response.json();

            if (raw_csv.length > MAX_UPLOAD_ROWS) {
                setErrorType('max_rows');
                return;
            }

            if (raw_csv.length < MIN_UPLOAD_ROWS) {
                setErrorType('min_rows');
                return;
            }

            const fields = Object.keys(raw_csv[0] || {});
            const fieldTypes = detectColumnTypes(raw_csv, fields);

            setInitialData(raw_csv, fieldTypes, name);
            router.push('/csv-preview');
        } catch (err) {
            setErrorType('unknown');
        } finally {
            setIsLoading(false);
        }
    };

    const handleCSVUpload = async (files: File[]) => {
        try {
            setIsLoading(true);
            setErrorType(null);

            const file = files[0];
            const { data, fieldTypes, name } = await parseCSVFile(file);

            const fields = Object.keys(data[0] || {});
            const rows = data;

            const response = await fetch(`${BASE_URL}/infer_columns`, {
                method: 'POST',
                credentials: 'include',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({ columns: fields, rows: rows }),
            });

            if (!response.ok) {
                throw new Error('Failed to infer columns');
            }

            const { column_mappings } = await response.json();
            setColumnMappings(column_mappings);

            if (data.length > MAX_UPLOAD_ROWS) {
                setErrorType('max_rows');
                return;
            }

            if (data.length < MIN_UPLOAD_ROWS) {
                setErrorType('min_rows');
                return;
            }

            setInitialData(data, fieldTypes, name);
            router.push('/csv-preview');
        } catch (err) {
            setErrorType('unknown');
        } finally {
            setIsLoading(false);
        }
    };

    const handleFolderUpload = async (files: File[]) => {
        try {
            setIsLoading(true);
            setErrorType(null);

            if (files.length > MAX_UPLOAD_FILES) {
                setErrorType('max_files');
                return;
            }

            if (files.length < MIN_UPLOAD_FILES) {
                setErrorType('min_files');
                return;
            }

            setFiles(files);
            router.push('/files-preview');
        } catch (err) {
            setErrorType('unknown');
        } finally {
            setIsLoading(false);
        }
    };

    const handleSocialMediaFileDrop =
        (platform: 'tiktok' | 'youtube' | 'netflix') => (files: File[]) => {
            setSocialMediaFiles((prev) => ({
                ...prev,
                [platform]: files[0],
            }));
        };

    const handleSocialMediaProceed = async () => {
        console.log('Uploaded files:', socialMediaFiles);

        const allPlatforms = ['netflix', 'tiktok', 'youtube'] as const;
        const uploadedPlatforms = allPlatforms.filter(
            (platform) => !!socialMediaFiles[platform]
        );

        if (uploadedPlatforms.length === 0) {
            setErrorType('unknown');
            return;
        }

        const uploadPaths: Record<string, string> = Object.fromEntries(
            uploadedPlatforms.map((platform) => {
                const file = socialMediaFiles[platform]!;
                const extMatch = file.name.match(/\.[^.]+$/);
                const extension = extMatch ? extMatch[0] : '';
                return [platform, `${platform}_upload${extension}`];
            })
        );

        console.log('Backend upload paths:', uploadPaths);

        const endpoint = `${BASE_URL}/merge_social_media_files_to_sparse_csv`;
        const formData = new FormData();

        const slug = generateRandomSlug();
        formData.append('slug', slug);

        for (const platform of uploadedPlatforms) {
            const file = socialMediaFiles[platform]!;
            formData.append(platform, file, uploadPaths[platform]);
        }

        try {
            setIsLoading(true);
            setErrorType(null);

            const xhr = new XMLHttpRequest();
            xhr.withCredentials = true;
            xhr.open('POST', endpoint, true);

            setUploadProgress({ loaded: 0, total: 0 });
            xhr.upload.onprogress = (e) => {
                if (e.lengthComputable) {
                    setUploadProgress({ loaded: e.loaded, total: e.total });
                }
            };

            xhr.onload = () => {
                if (xhr.status === 200) {
                    console.log('Merge successful!', xhr.responseText);
                    setUploadProgress(null);
                    if (ACTIVE_BRAND.slug === 'mirror') {
                        // The build takes up to an hour: confirm in place
                        // and let the visitor leave (they get an email).
                        setUploadedSlug(slug);
                        setIsLoading(false);
                    } else {
                        router.push(`/upload-progress?slug=${slug}`);
                    }
                } else {
                    console.error('Error merging files:', xhr.responseText);
                    // A dataset is owned by the account that created it, so
                    // the server refuses an anonymous upload. Say that
                    // instead of "something went wrong" — the session can
                    // have expired while the files were being picked.
                    // Any other 4xx carries the server's reason (wrong file
                    // type, nothing parseable in the export): show that.
                    const detail = serverDetail(xhr.status, xhr.responseText);
                    if (xhr.status === 401) {
                        setErrorType('auth');
                    } else if (detail) {
                        setErrorMessage(detail);
                        setErrorStatus(xhr.status);
                        setErrorType('server');
                    } else {
                        setErrorType('unknown');
                    }
                    setUploadProgress(null);
                    setIsLoading(false);
                }
            };

            xhr.onerror = () => {
                console.error('Network/server error');
                setErrorType('unknown');
                setUploadProgress(null);
                setIsLoading(false);
            };

            xhr.send(formData);
        } catch (err) {
            console.error('Unexpected error:', err);
            setErrorType('unknown');
            setIsLoading(false);
        }
    };

    return {
        isLoading,
        errorType,
        errorMessage,
        errorStatus,
        handleSheetSubmit,
        handleCSVUpload,
        handleFolderUpload,
        handleSocialMediaFileDrop,
        handleSocialMediaProceed,
        uploadProgress,
        uploadedSlug,
    };
}
