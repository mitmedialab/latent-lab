export interface CSVMetaDataFields {
    title: string;
    group: string;
    text: string; // embedding field
    date?: string;
    link?: string;
    image?: string;
}

export interface FileMetaDataFields {
    creationDates: number[];
}

interface BaseUploadFormData {
    name: string;
    slug: string;
    description: string;
    public: boolean;
    email?: string;
    password?: string;
}

export interface UploadCSVFormData extends BaseUploadFormData {
    topics: string[];
}

export interface UploadFileFormData extends BaseUploadFormData {
}
