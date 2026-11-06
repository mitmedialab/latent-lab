import { create } from 'zustand';
import SearchResult from '@/types/SearchResult';
import QaSearchResult from '@/types/QaSearchResult';

// Set by Visualization while a QA answer's map highlight is in document-trace
// mode (first chunk of each document highlighted; a line joins its chunks in
// order); the Qa chat renders it as a terse note under the answer. null =
// inactive (no highlight, or nothing multi-chunk to trace).
export interface QaDocHighlightNote {
    docCount: number; // distinct highlighted documents
    linkedDocCount: number; // multi-chunk documents traced by a line
    chunkCount: number; // highlighted chunks in total
}

interface SearchQAState {
    // Search state
    searchResult: SearchResult | undefined;
    searchType: string;
    keywordMatchIds: number[] | null;

    // QA state
    qaSearchResults: QaSearchResult;

    // One-shot request to focus + select an object by id (e.g. clicking an
    // inline Q&A citation). Visualization consumes it via onDataClick — same
    // camera fly-to + Selection panel as clicking the point — then clears it.
    focusObjectId: number | null;

    qaDocHighlightNote: QaDocHighlightNote | null;

    // One-shot question for the chat to ask, set by a surface outside the
    // chat panel (the Algorithmic Mirror map's Ask box). Qa consumes and
    // clears it. Nothing on the platform build sets it.
    pendingQuestion: string | null;
}

interface SearchQAStore extends SearchQAState {
    // Search actions
    setSearchResult: (result: SearchResult | undefined) => void;
    setSearchType: (type: string) => void;
    setKeywordMatchIds: (ids: number[] | null) => void;

    // QA actions
    setQaSearchResults: (results: QaSearchResult) => void;
    setFocusObjectId: (id: number | null) => void;
    setQaDocHighlightNote: (note: QaDocHighlightNote | null) => void;
    setPendingQuestion: (question: string | null) => void;

    // Utility actions
    clearSearchResult: () => void;
    resetQaResults: () => void;
    clearAllResults: () => void;
    setSemanticSearch: () => void;
    setKeywordSearch: () => void;
}

const DEFAULT_QA_RESULTS: QaSearchResult = {
    top_object_ids: [],
    generated_answer: 'Answer will appear here...',
    sources: [],
};

export const useSearchQAStore = create<SearchQAStore>((set) => ({
    // Initial state
    searchResult: undefined,
    searchType: 'Semantic',
    keywordMatchIds: null,
    qaSearchResults: DEFAULT_QA_RESULTS,
    focusObjectId: null,
    qaDocHighlightNote: null,
    pendingQuestion: null,

    // Search actions
    setSearchResult: (result) => set({ searchResult: result }),
    setSearchType: (type) => set({ searchType: type, keywordMatchIds: null }),
    setKeywordMatchIds: (ids) => set({ keywordMatchIds: ids }),

    // QA actions
    setQaSearchResults: (results) => set({ qaSearchResults: results }),
    setFocusObjectId: (id) => set({ focusObjectId: id }),
    // No-op when unchanged-null so the Visualization's per-render publish
    // effect doesn't churn subscribers while the outline mode is inactive.
    setQaDocHighlightNote: (note) =>
        set((state) =>
            state.qaDocHighlightNote === null && note === null
                ? state
                : { qaDocHighlightNote: note }
        ),

    setPendingQuestion: (question) => set({ pendingQuestion: question }),

    // Utility actions
    clearSearchResult: () =>
        set({ searchResult: undefined, keywordMatchIds: null }),

    resetQaResults: () =>
        set({ qaSearchResults: DEFAULT_QA_RESULTS, qaDocHighlightNote: null }),

    clearAllResults: () =>
        set({
            searchResult: undefined,
            searchType: 'Semantic',
            keywordMatchIds: null,
            qaSearchResults: DEFAULT_QA_RESULTS,
            qaDocHighlightNote: null,
        }),

    setSemanticSearch: () => set({ searchType: 'Semantic', keywordMatchIds: null }),

    setKeywordSearch: () => set({ searchType: 'Keyword' }),
}));
