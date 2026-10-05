import { useRouter } from 'next/navigation';

import { useFilesSelectionStore } from '@/stores/useFilesSelectionStore';
import { useFilesStore } from '@/stores/useFilesStore';
import { useUploadStore } from '@/stores/useUploadStore';
import { FileMetaDataFields, UploadFileFormData } from '@/types/UploadFormData';
import { generateRandomSlug } from '@/utils/slugs';

export interface UploadFilesFormValues {
    name: string;
    description: string;
    private: boolean;
}

export function useFilesManager() {
    const router = useRouter();
    const { tableData, files, excludedFiles } = useFilesStore();
    const { selectedRows } = useFilesSelectionStore();
    const { setUploadData } = useUploadStore();

    const handleFilesSubmit = async (values: UploadFilesFormValues) => {
        try {
            const transformedFiles = files.filter(
                (file) => !selectedRows.has((file as any).path)
            );

            const formData: UploadFileFormData = {
                name: values.name,
                slug: generateRandomSlug(),
                description: values.description,
                public: !values.private,
            };

            const metadata: Partial<FileMetaDataFields> = {
                creationDates: transformedFiles.map(
                    (file) => file.lastModified
                ),
            };

            setUploadData(transformedFiles, formData, metadata, {
                type: 'file',
            });
            router.push('/upload-progress');
        } catch (error) {
            console.error('Error submitting files:', error);
        }
    };

    return {
        data: tableData,
        handleFilesSubmit,
        excludedFiles,
    };
}
