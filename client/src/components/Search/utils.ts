import Dataset from '@/types/Dataset';
import SearchResult from '@/types/SearchResult';
import { BASE_URL } from '@/constants';

export async function getKeywordMatches(
    dataset: Dataset,
    search: string,
    setMatches: (ids: number[] | null) => void,
    setLoading: (val: boolean) => void
) {
    try {
        const response = await fetch(
            `${BASE_URL}/dataset/${dataset.id}/keyword-search?query=${encodeURIComponent(search)}`,
            { credentials: 'include' }
        );
        if (!response.ok) {
            const errorText = await response.text();
            throw new Error(`${response.status}: ${errorText}`);
        }
        const data = await response.json();
        setMatches(Array.isArray(data?.matching_ids) ? data.matching_ids : []);
    } catch (error) {
        console.error('Error fetching keyword search results:', error);
        setMatches([]);
    } finally {
        setLoading(false);
    }
}

// Existing Semantic Search Function
export async function getSearchEmbedding(
    dataset: Dataset,
    search: string,
    setSearch: (val: SearchResult) => void,
    setLoading: (val: boolean) => void
) {
    try {
        const response = await fetch(
            `${BASE_URL}/dataset/${dataset.id}/search?query=${encodeURIComponent(search)}`,
            { credentials: 'include' }
        );
        if (!response.ok) {
            const errorText = await response.text();
            throw new Error(`${response.status}: ${errorText}`);
        }
        const coords = await response.json();
        setSearch({
            title: search,
            x: coords[0],
            y: coords[1],
        });
    } catch (error) {
        console.error('Error fetching semantic search results:', error);
    } finally {
        setLoading(false);
    }
}
