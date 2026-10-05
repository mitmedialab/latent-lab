export type ConceptStatus = 'pending' | 'processing' | 'ready' | 'failed';
export type ConceptSource = 'auto_seeded' | 'user_defined';

export interface ConceptProjection {
    id: number;
    dataset_id: number;
    name: string;
    description: string;
    source: ConceptSource;
    status: ConceptStatus;
    error_message: string | null;
    embedding_model: string;
    exemplar_spec: Record<string, unknown> | null;
    procrustes_transform: { R: number[][]; s: number; t: number[] } | null;
    created_at: string | null;
    created_by: string | null;
}

export interface ConceptVariant {
    id: number;
    concept_projection_id: number;
    k: number;
    reducer_id: number;
    created_at: string | null;
}
