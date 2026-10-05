import React, { useState } from 'react';
import { IoMdSearch } from 'react-icons/io';
import { MdTextFields } from 'react-icons/md';
import styles from './Search.module.css';
import { getKeywordMatches, getSearchEmbedding } from './utils';
import Dataset from '@/types/Dataset';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useSemanticAxesStore } from '@/stores/useSemanticAxesStore';
import { useKioskLockdown } from '@/hooks/useKioskLockdown';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

interface SearchProps {
    dataset: Dataset;
}

// Algorithmic Mirror (ADR-074): the handoff's field reads "search your
// history by meaning…". Copy only — the search itself is unchanged.
const IS_MIRROR = ACTIVE_BRAND.slug === 'mirror';

const Search = ({ dataset }: SearchProps) => {
    // Search QA store
    const {
        searchType,
        setSearchType,
        setSearchResult,
        setKeywordMatchIds,
    } = useSearchQAStore();

    // Semantic Axes store
    const { semanticAxesActive } = useSemanticAxesStore();
    const kioskLocked = useKioskLockdown();
    const inputsDisabled = semanticAxesActive || kioskLocked;
    const [searchQuery, setSearchQuery] = useState('');
    const [searchLoading, setSearchLoading] = useState(false);

    const runSearch = async (query?: string) => {
        const actualQuery = query !== undefined ? query : searchQuery;
        if (!actualQuery.trim()) return;
        setSearchLoading(true);

        try {
            switch (searchType) {
                case 'Semantic':
                    await getSearchEmbedding(
                        dataset,
                        actualQuery,
                        setSearchResult,
                        setSearchLoading
                    );
                    break;
                case 'Keyword':
                    await getKeywordMatches(
                        dataset,
                        actualQuery,
                        setKeywordMatchIds,
                        setSearchLoading
                    );
                    break;
                default:
                    setSearchLoading(false);
                    break;
            }
        } catch (error) {
            console.error(`Error during ${searchType} search:`, error);
            setSearchResult(undefined);
            setKeywordMatchIds(null);
            setSearchLoading(false);
        }
    };

    const handleKeyDown = (key: string) => {
        if (key === 'Enter') {
            runSearch();
        }
    };

    const handlePredefinedQuestionClick = (question: string) => {
        setSearchQuery(question);
        runSearch(question);
    };

    const getPlaceholderText = () => {
        if (semanticAxesActive) {
            return IS_MIRROR
                ? 'reset semantic axes to search'
                : '*Reset Semantic Axes to Search*';
        }
        if (IS_MIRROR) {
            return searchType === 'Keyword'
                ? 'filter your history by keyword…'
                : 'search your history by meaning…';
        }
        switch (searchType) {
            case 'Semantic':
                return 'Provide a phrase...';
            case 'Keyword':
                return 'Filter by keywords...';
            default:
                return 'What ideas are you looking for?';
        }
    };

    // Inline SVG icons (via react-icons) so they inherit `currentColor` from
    // the button and adapt to the active theme. The previous flaticon PNGs
    // were hard-coded black and disappeared against the dark background.
    const getButtonIcon = () => {
        switch (searchType) {
            case 'Semantic':
                return <IoMdSearch size={20} />;
            case 'Keyword':
                return <MdTextFields size={20} />;
            default:
                return <IoMdSearch size={20} />;
        }
    };

    return (
        <div className={styles.searchContainer} data-fs-surface="search">
            <div className={styles.searchDiv}>
                <select
                    className={styles.searchTypeSelect}
                    value={searchType}
                    onChange={(e) => setSearchType(e.target.value)}
                    disabled={inputsDisabled}
                >
                    <option value="Semantic">Semantic</option>
                    <option value="Keyword">Keyword</option>
                </select>
                <input
                    type="text"
                    className={styles.searchBar}
                    placeholder={getPlaceholderText()}
                    disabled={inputsDisabled}
                    value={searchQuery}
                    onChange={(event) => {
                        const value = event.target.value;
                        setSearchQuery(value);
                    }}
                    onKeyDown={(event) => handleKeyDown(event.key)}
                />
                {searchLoading ? (
                    <div className={styles.spinner}></div> // Use the spinner class here
                ) : (
                    <button
                        className={styles.searchSubmit}
                        onClick={() => runSearch()}
                        disabled={inputsDisabled}
                        aria-label="Search"
                    >
                        {getButtonIcon()}
                    </button>
                )}
            </div>
        </div>
    );
};

export default Search;
