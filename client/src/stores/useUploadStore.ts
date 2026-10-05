import { create } from 'zustand';
import {
    UploadCSVFormData,
    UploadFileFormData,
    CSVMetaDataFields,
    FileMetaDataFields,
} from '@/types/UploadFormData';

type UploadType = 'file' | 'csv';

interface UploadTypeConfig {
    file: {
        data: File[];
    };
    csv: {
        data: string;
    };
}

const DEFAULT_FORM_DATA: UploadCSVFormData = {
    name: '',
    slug: '',
    description: '',
    email: '',
    password: '',
    public: false,
    topics: [],
};

interface UploadState {
    dataToUpload: UploadTypeConfig[UploadType]['data'];
    metadata: Partial<CSVMetaDataFields | FileMetaDataFields>;
    type: UploadType;
    setUploadData: <T extends UploadType>(
        data: UploadTypeConfig[T]['data'],
        formData: UploadCSVFormData | UploadFileFormData,
        metadata: Partial<CSVMetaDataFields | FileMetaDataFields>,
        config: { type: T }
    ) => void;
    formData: UploadCSVFormData | UploadFileFormData;
    reset: () => void;
}

export const useUploadStore = create<UploadState>((set) => ({
    type: 'file',

    formData: DEFAULT_FORM_DATA,

    metadata: {},
    dataToUpload: [],

    setUploadData: (data, formData, metadata, { type }) =>
        set({ dataToUpload: data, formData, metadata, type }),
    reset: () => set({ dataToUpload: [], type: 'file' }),
}));
