import { useRouter } from 'next/navigation';
import { useState, useCallback, useRef } from 'react';
import { BASE_URL } from '@/constants';
import {
    CSVMetaDataFields,
    UploadCSVFormData,
    FileMetaDataFields,
    UploadFileFormData,
} from '@/types/UploadFormData';
interface UseUploadProgressProps {
    onCancel: () => void;
    onComplete: () => void;
}

interface UploadCSVPayload {
    metadata: Partial<CSVMetaDataFields>;
    formData: UploadCSVFormData;
}

interface UploadFilePayload {
    metadata: FileMetaDataFields;
    formData: UploadFileFormData;
}

export function useUploadWithProgress({
    onCancel,
    onComplete,
}: UseUploadProgressProps) {
    const router = useRouter();
    const xhrRef = useRef<XMLHttpRequest | null>(null);
    const [progress, setProgress] = useState(0);

    const handleProgressUpdate = useCallback((progressValue: number) => {
        setProgress(progressValue);
    }, []);

    const handleUploadError = useCallback(() => {
        setProgress(0);
    }, []);

    const uploadFiles = useCallback(
        (files: File[], { formData, metadata }: UploadFilePayload) => {
            if (!files.length) {
                router.push('/');
                return;
            }

            try {
                const dataToUpload = new FormData();

                files.forEach((file) => {
                    dataToUpload.append('files', file);
                });

                metadata.creationDates.forEach((date) => {
                    dataToUpload.append('creation_dates', date.toString());
                });

                dataToUpload.append('name', formData.name);
                dataToUpload.append('slug', formData.slug);
                dataToUpload.append('description', formData.description);
                dataToUpload.append('email', formData.email);
                dataToUpload.append('password', formData.password);
                dataToUpload.append('public', formData.public.toString());

                xhrRef.current = new XMLHttpRequest();
                xhrRef.current.withCredentials = true;
                xhrRef.current.open('POST', `${BASE_URL}/upload/folder`, true);

                xhrRef.current.upload.onprogress = (event) => {
                    if (event.lengthComputable) {
                        const percentComplete = Math.round(
                            (event.loaded / event.total) * 100
                        );
                        handleProgressUpdate(percentComplete);
                    }
                };

                xhrRef.current.onload = () => {
                    if (xhrRef.current?.status === 201) {
                        onComplete?.();
                    } else {
                        handleUploadError();
                    }
                };

                xhrRef.current.onerror = () => {
                    console.error('Upload failed');
                    handleUploadError();
                };

                xhrRef.current.send(dataToUpload);
            } catch (error) {
                console.error('Error uploading files:', error);
                handleUploadError();
            }
        },
        [handleProgressUpdate, onComplete, handleUploadError, router]
    );

    const uploadCSV = useCallback(
        (csvString: string, { formData, metadata }: UploadCSVPayload) => {
            try {
                xhrRef.current = new XMLHttpRequest();
                xhrRef.current.withCredentials = true;
                xhrRef.current.open('POST', `${BASE_URL}/upload/sheet`, true);
                xhrRef.current.setRequestHeader(
                    'Content-Type',
                    'application/json'
                );

                xhrRef.current.upload.onprogress = (event) => {
                    if (event.lengthComputable) {
                        const percentComplete = Math.round(
                            (event.loaded / event.total) * 100
                        );
                        handleProgressUpdate(percentComplete);
                    }
                };

                xhrRef.current.onload = () => {
                    if (xhrRef.current?.status === 200) {
                        onComplete?.();
                    } else {
                        console.error(
                            'Upload failed with status:',
                            xhrRef.current?.status
                        );
                        console.error(
                            'Response:',
                            xhrRef.current?.responseText
                        );
                        handleUploadError();
                    }
                };

                xhrRef.current.onerror = () => {
                    console.error('CSV upload failed');
                    handleUploadError();
                };

                const payload = {
                    csv_string: csvString,
                    field_map: metadata,
                    ...formData,
                };

                xhrRef.current.send(JSON.stringify(payload));
            } catch (error) {
                console.error('Error uploading CSV:', error);
                handleUploadError();
            }
        },
        [handleProgressUpdate, onComplete, handleUploadError]
    );

    const cancelUpload = useCallback(() => {
        if (xhrRef.current) {
            xhrRef.current.abort();
            xhrRef.current = null;
            onCancel?.();
        }
    }, [onCancel]);

    return {
        progress,
        uploadFiles,
        uploadCSV,
        cancelUpload,
    };
}
