export default interface Queue {
    id: number;
    status: string;
    created_at: string;
    name: string;
    slug: string;
    description: string;
    key_field: string;
    title_field: string;
    embedding_field: string;
    created_field: string;
    dot_field: string;
    url_field: string;
    image_field: string;
    preset_topics?: string[];
}
