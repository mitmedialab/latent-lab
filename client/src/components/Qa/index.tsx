import React, { useState, useEffect } from 'react';
import { IoMdChatbubbles } from 'react-icons/io';
import { BsArrowUpCircleFill } from 'react-icons/bs';
import { IoClose } from 'react-icons/io5';
import { getQAResults } from './utils';
import Dataset from '@/types/Dataset';
import QaSearchResult, { Citation, TopicRef } from '@/types/QaSearchResult';
import { useUIPanelStore } from '@/stores/useUIPanelStore';
import { useSearchQAStore } from '@/stores/useSearchQAStore';
import { useAgentActionsStore } from '@/stores/useAgentActionsStore';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { undoAgentActions } from '@/lib/applyUiActions';
import ToolbarPanel, { toolbarPanelStyles } from '../ToolbarPanel';
import styles from './Qa.module.css';
import { datasetLinkHref, isLocalFileLink, openExternalLink } from '@/utils/safeHref';

type Source = QaSearchResult['sources'][number];

// In-flight tool badge text while the agent streams (one entry per tool the
// backend exposes; unknown tools fall back to their raw name).
function getToolBadgeLabel(
    toolName: string,
    preview: string | null
): string {
    switch (toolName) {
        case 'search_documents':
            return `Searching${preview ? ` for "${preview}"` : ''}…`;
        case 'run_semantic_search':
            return `Searching the map${preview ? ` for "${preview}"` : ''}…`;
        case 'keyword_search':
            return `Keyword-matching${preview ? ` "${preview}"` : ''}…`;
        case 'read_document':
            return `Reading${preview ? ` ${preview}` : ''}…`;
        case 'list_documents':
            return 'Listing documents…';
        case 'count_documents':
            return 'Counting documents…';
        case 'search_field_values':
            return `Checking metadata values${preview ? ` for ${preview}` : ''}…`;
        case 'find_topics':
            return `Looking up topics${preview ? ` for "${preview}"` : ''}…`;
        case 'get_ui_capabilities':
            return 'Checking map options…';
        case 'describe_map':
            return 'Analyzing map structure…';
        case 'rank_documents_by_field':
            return 'Ranking documents…';
        case 'find_convergence':
            return 'Analyzing dataset convergence…';
        case 'set_timeline_range':
            return 'Updating timeline…';
        case 'play_timeline':
            return 'Starting timeline animation…';
        case 'set_color_by':
            return 'Updating colors…';
        case 'set_size_by':
            return 'Updating sizes…';
        case 'apply_metadata_filter':
            return `Filtering${preview ? ` by ${preview}` : ''}…`;
        case 'clear_metadata_filters':
            return 'Clearing filters…';
        case 'highlight_topic':
            return 'Highlighting a topic…';
        case 'focus_object':
            return 'Zooming to a document…';
        case 'set_semantic_axes':
            return 'Re-plotting on semantic axes…';
        case 'set_clustering_view':
            return 'Switching clustering…';
        case 'reset_view':
            return 'Resetting the view…';
        case 'list_datasets':
            return 'Listing datasets…';
        case 'get_dataset_info':
            return 'Checking dataset info…';
        case 'get_processing_status':
            return 'Checking processing status…';
        case 'get_system_info':
            return 'Checking system configuration…';
        case 'search_other_dataset':
            return `Searching another dataset${preview ? ` for "${preview}"` : ''}…`;
        case 'read_other_document':
            return 'Reading from another dataset…';
        case 'open_panel':
            return 'Opening a panel…';
        case 'navigate_to_dataset':
            return 'Preparing to open another dataset…';
        default:
            return `${toolName}…`;
    }
}

interface QaProps {
    dataset: Dataset;
    fullscreen?: boolean;
    // Chat-only kiosk mode (?kiosk=chat): there is no map, so inline citations
    // render as plain-text links to the source document (open in a new tab,
    // like the SelectionPanel title) and topic references render as plain
    // prose instead of clickable pills.
    chatOnly?: boolean;
    onTelemetryEvent?: (event: {
        name: string;
        payload?: Record<string, any>;
    }) => void;
    // Click an inline citation → select that object (set it as the Selection).
    // Absent in chat-only kiosk mode (no map), where citations become links.
    onCitationClick?: (objectId: number) => void;
    // Click an inline topic chip → highlight that cluster's points on the map.
    // Absent in chat-only kiosk mode (no map), where topics become plain text.
    onTopicClick?: (topic: TopicRef) => void;
}

interface RenderAnswerOptions {
    chatOnly: boolean;
    isLiveFolder: boolean;
    openDocument: (link: string) => void;
    onCitationClick: ((objectId: number) => void) | undefined;
    onTopicClick: ((topic: TopicRef) => void) | undefined;
    onCiteEvent: (objectId: number, title: string) => void;
}

// Render the answer with lightweight inline markdown (**bold**, *italic*,
// `code`), "- " bullets and line breaks, plus inline [n] citations and topic
// references. The model is instructed to emit only this subset (see
// SYSTEM_PROMPT). In `chatOnly` mode citations become document-title links and
// topic references become plain text (no map affordances).
function renderAnswerWithCitations(
    answer: string,
    citations: Citation[],
    topicRefs: TopicRef[],
    opts: RenderAnswerOptions
): React.ReactNode {
    const {
        chatOnly,
        isLiveFolder,
        openDocument,
        onCitationClick,
        onTopicClick,
        onCiteEvent,
    } = opts;
    const byN = new Map((citations ?? []).map((c) => [c.n, c]));
    const byTopicN = new Map((topicRefs ?? []).map((t) => [t.n, t]));

    // Chat-only citation: the document title as a link that opens the source
    // in a new tab, mirroring the SelectionPanel title link. Plain text when
    // the object has no link.
    const renderCitationLink = (cite: Citation, key: string): React.ReactNode => {
        if (!cite.link) {
            return (
                <span key={key} className={styles.citeLink}>
                    {cite.title}
                </span>
            );
        }
        if (isLiveFolder) {
            return (
                <a
                    key={key}
                    className={styles.citeLink}
                    title="Open document"
                    onClick={() => {
                        onCiteEvent(cite.object_id, cite.title);
                        openDocument(cite.link as string);
                    }}
                >
                    {cite.title}
                </a>
            );
        }
        // Object.link is dataset data: a stored file's API path (resolved
        // against the app server, ADR-083) or an http(s) URL becomes a link
        // (utils/safeHref); anything else keeps the title as plain text.
        const href = datasetLinkHref(cite.link);
        if (!href) {
            return (
                <span key={key} className={styles.citeLink}>
                    {cite.title}
                </span>
            );
        }
        return (
            <a
                key={key}
                className={styles.citeLink}
                title="Open document"
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => onCiteEvent(cite.object_id, cite.title)}
            >
                {cite.title}
            </a>
        );
    };

    // Tokenize a single line of text into bold/italic/code/citation/topic/plain
    // runs.
    const renderInline = (text: string, kp: string): React.ReactNode[] => {
        const nodes: React.ReactNode[] = [];
        // 1=bold 2=italic 3=code 4=citation 5=topic. Bold before italic.
        const re =
            /\*\*([^*]+?)\*\*|\*([^*\n]+?)\*|`([^`]+?)`|\[(\d+)\]|\[\[T:(\d+)\]\]/g;
        let last = 0;
        let k = 0;
        let m: RegExpExecArray | null;
        while ((m = re.exec(text)) !== null) {
            if (m.index > last) nodes.push(text.slice(last, m.index));
            if (m[1] != null) {
                nodes.push(<strong key={`${kp}b${k++}`}>{m[1]}</strong>);
            } else if (m[2] != null) {
                nodes.push(<em key={`${kp}i${k++}`}>{m[2]}</em>);
            } else if (m[3] != null) {
                nodes.push(
                    <code key={`${kp}c${k++}`} className={styles.inlineCode}>
                        {m[3]}
                    </code>
                );
            } else if (m[4] != null) {
                const cite = byN.get(parseInt(m[4], 10));
                if (cite) {
                    if (chatOnly) {
                        nodes.push(renderCitationLink(cite, `${kp}cite${k++}`));
                    } else {
                        nodes.push(
                            <sup
                                key={`${kp}cite${k++}`}
                                className={styles.citeChip}
                                title={cite.title}
                                role={onCitationClick ? 'button' : undefined}
                                onClick={
                                    onCitationClick
                                        ? () => {
                                              onCitationClick(cite.object_id);
                                              onCiteEvent(cite.object_id, cite.title);
                                          }
                                        : undefined
                                }
                            >
                                {cite.n}
                            </sup>
                        );
                    }
                } else {
                    nodes.push(m[0]); // [n] that isn't a real citation — plain text
                }
            } else if (m[5] != null) {
                const topic = byTopicN.get(parseInt(m[5], 10));
                if (topic) {
                    if (chatOnly) {
                        // No map in the chat-only mode: topic pills are a
                        // spatial affordance with no meaning here. Render the
                        // label as plain prose so the sentence still reads.
                        nodes.push(topic.label);
                    } else {
                        nodes.push(
                            <span
                                key={`${kp}topic${k++}`}
                                className={styles.topicChip}
                                title={`Highlight ${topic.label} on the map`}
                                role={onTopicClick ? 'button' : undefined}
                                onClick={
                                    onTopicClick ? () => onTopicClick(topic) : undefined
                                }
                            >
                                {topic.label}
                            </span>
                        );
                    }
                } else {
                    nodes.push(m[0]); // [[T:n]] without a matching ref — plain text
                }
            }
            last = m.index + m[0].length;
        }
        if (last < text.length) nodes.push(text.slice(last));
        return nodes;
    };

    const lines = answer.split('\n');
    return lines.map((line, i) => {
        const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
        if (bullet) {
            return (
                <div key={i} className={styles.answerBullet}>
                    {renderInline(bullet[1], `l${i}`)}
                </div>
            );
        }
        // Strip any stray markdown heading markers; keep the text.
        const stripped = line.replace(/^#{1,6}\s+/, '');
        if (stripped.trim() === '') return <div key={i} className={styles.answerSpacer} />;
        return (
            <div key={i} className={styles.answerLine}>
                {renderInline(stripped, `l${i}`)}
            </div>
        );
    });
}

const Qa = ({
    dataset,
    fullscreen = false,
    chatOnly = false,
    onTelemetryEvent,
    onCitationClick,
    onTopicClick,
}: QaProps) => {
    // UI Panel store
    const { qaSelected } = useUIPanelStore();

    const isLiveFolder = dataset?.data_type === 'live_folder';

    // Open a cited document's source. Mirrors SelectionPanel's title link:
    // live-folder files go through the Electron bridge (or a browser tab),
    // everything else is a normal http(s) link handled inline via <a href>.
    // The link is dataset data, so it is never passed to window.open
    // unchecked (utils/safeHref): a local file goes through the desktop
    // IPC, which validates the path; an http(s) link opens in a new tab;
    // anything else is not opened.
    const openDocument = (link: string) => {
        if (window.electronAPI && isLocalFileLink(link)) {
            window.electronAPI.openFile(link.replace('file://', ''));
        } else {
            openExternalLink(link);
        }
    };

    // Search QA store
    const { qaSearchResults, setQaSearchResults, setSearchResult } =
        useSearchQAStore();
    // Set by the map while the latest answer's highlight outlines multi-chunk
    // documents as polygons; rendered as an explicit note under that answer so
    // the user knows what the map is showing. Null when inactive.
    const qaDocHighlightNote = useSearchQAStore((s) => s.qaDocHighlightNote);

    // Agent view-action state: the gray "what the agent changed on the map"
    // summary for the latest answer + its snapshot-based Undo (ADR-065).
    const agentActionsUndone = useAgentActionsStore((s) => s.undone);
    const agentActionsSnapshot = useAgentActionsStore((s) => s.snapshot);
    const [qaHistory, setQaHistory] = useState<
        {
            query: string;
            answer: string;
            sources: Source[];
            citations: Citation[];
            topicRefs: TopicRef[];
            // User-facing one-liners of the view changes this answer applied
            // (from each ui_action's rationale). Empty when none.
            actionSummary: string[];
        }[]
    >([]);
    const searchQueryRef = React.useRef<string>('');

    const qaScrollRef = React.useRef<HTMLDivElement>(null);

    useEffect(() => {
        const answer = qaSearchResults?.generated_answer;
        const sources = qaSearchResults?.sources ?? [];
        const lastQuery = searchQueryRef.current;

        if (answer && answer !== 'Answer will appear here...' && lastQuery) {
            const citations = qaSearchResults?.citations ?? [];
            const topicRefs = qaSearchResults?.topic_refs ?? [];
            const actionSummary = (qaSearchResults?.ui_actions ?? [])
                .map((a) => a.rationale ?? '')
                .filter(Boolean);
            setQaHistory((prev) => [
                ...prev,
                {
                    query: lastQuery,
                    answer,
                    sources,
                    citations,
                    topicRefs,
                    actionSummary,
                },
            ]);
            const toolTrace = qaSearchResults?.tool_trace ?? [];
            onTelemetryEvent?.({
                name: 'qa.answer',
                payload: {
                    answer_length: answer.length,
                    answer_text: answer,
                    source_count: sources.length,
                    cited_count: qaSearchResults?.cited_object_ids?.length ?? 0,
                    tool_call_count: toolTrace.length,
                    iterations: qaSearchResults?.iterations,
                    stop: qaSearchResults?.stop,
                    model_id: qaSearchResults?.model_id,
                },
            });
            // One event per tool the model invoked. Name only — tool inputs can
            // contain user-derived query text, so they're omitted to keep the
            // `counts` consent tier free of free text.
            for (const t of toolTrace) {
                onTelemetryEvent?.({ name: 'tool.call', payload: { tool: t.name } });
            }
        }
    }, [qaSearchResults, onTelemetryEvent]);

    const [searchQuery, setSearchQuery] = useState('');
    const [searchLoading, setSearchLoading] = useState(false);
    const [streamingText, setStreamingText] = useState('');
    const [activeToolName, setActiveToolName] = useState<string | null>(null);
    const [activeToolPreview, setActiveToolPreview] = useState<string | null>(null);
    const [isGenerating, setIsGenerating] = useState(false);

    // Auto-scroll to the newest message on any content change: a new answer
    // landing in history, the user submitting (searchLoading flips on), tool
    // activity badges appearing, and each streaming chunk arriving. Without
    // the streaming/loading deps the chat would only scroll once the final
    // answer was committed to history.
    useEffect(() => {
        if (qaScrollRef.current) {
            qaScrollRef.current.scrollTop = qaScrollRef.current.scrollHeight;
        }
    }, [qaHistory, searchLoading, streamingText, activeToolName, activeToolPreview]);

    const runSearch = async (query?: string) => {
        const actualQuery = query !== undefined ? query : searchQuery;
        if (!actualQuery.trim()) return;
        setSearchLoading(true);
        setStreamingText('');
        setActiveToolName(null);
        setActiveToolPreview(null);
        setIsGenerating(false);
        searchQueryRef.current = actualQuery;
        // Clear the input immediately on submit so the question "moves" from
        // the box into the chat (it renders from searchQueryRef.current below)
        // rather than lingering greyed-out in the disabled input while the
        // response streams. The input stays disabled via `searchLoading`
        // until the answer completes.
        setSearchQuery('');
        onTelemetryEvent?.({
            name: 'qa.submit',
            payload: { query_length: actualQuery.length, query_text: actualQuery },
        });

        try {
            await getQAResults(
                dataset,
                actualQuery,
                qaHistory.map((h) => ({ query: h.query, answer: h.answer })),
                setQaSearchResults,
                setSearchLoading,
                {
                    onToolEvent: (name, preview) => {
                        setActiveToolName(name || null);
                        setActiveToolPreview(preview || null);
                        setIsGenerating(false);
                    },
                    onTextDelta: (chunk) => {
                        setIsGenerating(true);
                        setActiveToolName(null);
                        setActiveToolPreview(null);
                        setStreamingText((prev) => prev + chunk);
                    },
                    onDone: () => {
                        setStreamingText('');
                        setActiveToolName(null);
                        setActiveToolPreview(null);
                        setIsGenerating(false);
                    },
                    onError: (message) => {
                        setStreamingText('');
                        setActiveToolName(null);
                        setActiveToolPreview(null);
                        setIsGenerating(false);
                        setSearchLoading(false);
                        if (message) {
                            setQaSearchResults({
                                top_object_ids: [],
                                generated_answer: 'Sorry — something went wrong. Please try again.',
                                sources: [],
                            });
                        }
                    },
                },
                chatOnly ? 'chat' : 'full',
                // Current overlay state (primary + comparative datasets), read
                // non-reactively at submit time so overlay-aware agent tools
                // (find_convergence) see what the user sees. The chat-only
                // kiosk mode has no map, so it reports nothing.
                chatOnly
                    ? undefined
                    : useVisualizationDataStore.getState().displayedDatasetIds,
            );
        } catch (error) {
            console.error('Error during Q&A search:', error);
            setSearchResult(undefined);
            setSearchLoading(false);
            setStreamingText('');
            setActiveToolName(null);
            setIsGenerating(false);
        }
    };

    const handleKeyDown = (key: string) => {
        if (key === 'Enter') {
            runSearch();
        }
    };

    // A question asked from outside the panel (the Mirror map's Ask box):
    // run it here, once, like a typed one. Waits while an answer streams.
    const pendingQuestion = useSearchQAStore((s) => s.pendingQuestion);
    useEffect(() => {
        if (!pendingQuestion || searchLoading) return;
        useSearchQAStore.getState().setPendingQuestion(null);
        runSearch(pendingQuestion);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [pendingQuestion, searchLoading]);

    return (
        <ToolbarPanel
            isOpen={qaSelected}
            title="Chat"
            icon={<IoMdChatbubbles size={20} />}
            description={
                chatOnly
                    ? 'Ask questions about the collection using natural language. Type a question and press Enter or click the arrow to search. Answers cite the documents they draw on.'
                    : 'Ask questions about your dataset using natural language. Type a question and press Enter or click the arrow to search. Results will highlight relevant data points in the visualization.'
            }
            className={fullscreen ? styles.panelFullscreen : ''}
        >
            <div ref={qaScrollRef} className={styles.qaSectionContainer}>
                {qaHistory.map((pair, idx) => (
                    <React.Fragment key={idx}>
                        <div className={styles.promptBubble}>
                            <div className={styles.outputInside}>
                                {pair.query}
                            </div>
                        </div>
                        <div className={styles.responseBubble}>
                            <div className={styles.outputInside}>
                                {renderAnswerWithCitations(
                                    pair.answer,
                                    pair.citations,
                                    pair.topicRefs,
                                    {
                                        chatOnly,
                                        isLiveFolder,
                                        openDocument,
                                        onCitationClick,
                                        onTopicClick,
                                        onCiteEvent: (objectId, title) =>
                                            onTelemetryEvent?.({
                                                name: 'document.opened',
                                                payload: {
                                                    document_id: objectId,
                                                    source: 'chat_citation',
                                                    title,
                                                },
                                            }),
                                    }
                                )}
                            </div>
                            {pair.sources.length > 0 && (
                                <div className={styles.sourcesSection}>
                                    <span className={styles.sourcesLabel}>Sources</span>
                                    {pair.sources.slice(0, 3).map((source) => {
                                        const sourceHref = datasetLinkHref(source.link);
                                        return (
                                            <div key={source.id} className={styles.sourceChip}>
                                                <span className={styles.sourceTitle}>
                                                    {sourceHref ? (
                                                        <a href={sourceHref} target="_blank" rel="noopener noreferrer">
                                                            {source.title}
                                                        </a>
                                                    ) : (
                                                        source.title
                                                    )}
                                                </span>
                                                <span className={styles.sourceSimilarity}>
                                                    {Math.round(source.similarity * 100)}%
                                                </span>
                                            </div>
                                        );
                                    })}
                                </div>
                            )}
                            {/* Gray note of the view changes this answer
                                applied to the map, with an explicit Undo for
                                the latest answer (snapshot restore). */}
                            {!chatOnly && pair.actionSummary.length > 0 && (
                                <div className={styles.mapModeNote}>
                                    Map: {pair.actionSummary.join(' ')}
                                    {idx === qaHistory.length - 1 &&
                                        agentActionsSnapshot &&
                                        (agentActionsUndone ? (
                                            <span className={styles.undoneNote}>
                                                {' '}
                                                (undone)
                                            </span>
                                        ) : (
                                            <button
                                                className={styles.undoButton}
                                                onClick={() => undoAgentActions()}
                                                title="Revert the view changes the assistant just made"
                                            >
                                                Undo
                                            </button>
                                        ))}
                                </div>
                            )}
                            {/* Terse map-state note for THIS answer's
                                highlight (document-trace mode). Only on the
                                latest answer and only in the full (map) mode. */}
                            {!chatOnly &&
                                qaDocHighlightNote &&
                                idx === qaHistory.length - 1 &&
                                !searchLoading && (
                                    <div className={styles.mapModeNote}>
                                        Map: {qaDocHighlightNote.docCount}{' '}
                                        {qaDocHighlightNote.docCount === 1
                                            ? 'document'
                                            : 'documents'}{' '}
                                        — one highlighted dot each (its first chunk); a
                                        line traces the document&apos;s chunks in order.
                                        Hover any chunk to light up the whole document.
                                    </div>
                                )}
                        </div>
                    </React.Fragment>
                ))}
                {/* In-flight response: tool badge → streaming text */}
                {searchLoading && (
                    <>
                        <div className={styles.promptBubble}>
                            <div className={styles.outputInside}>
                                {searchQueryRef.current}
                            </div>
                        </div>
                        <div className={styles.responseBubble}>
                            {activeToolName && (
                                <div className={styles.toolActivityBadge}>
                                    {getToolBadgeLabel(
                                        activeToolName,
                                        activeToolPreview
                                    )}
                                </div>
                            )}
                            {isGenerating && streamingText && (
                                <div className={styles.outputInside}>
                                    {renderAnswerWithCitations(
                                        streamingText
                                            .replace(/\[\[id:\d+\]\]/g, '')
                                            .replace(/\[\[topic:\d+\]\]/g, ''),
                                        [],
                                        [],
                                        {
                                            chatOnly,
                                            isLiveFolder,
                                            openDocument,
                                            onCitationClick: undefined,
                                            onTopicClick: undefined,
                                            onCiteEvent: () => {},
                                        }
                                    )}
                                </div>
                            )}
                            {!activeToolName && !isGenerating && (
                                <div className={styles.toolActivityBadge}>Thinking…</div>
                            )}
                        </div>
                    </>
                )}
            </div>

            <div className={styles.inputRow}>
                <div className={styles.inputContainer}>
                    {/* Unlike the Search bar, the chat stays usable while
                        semantic axes are active: the agent itself can apply,
                        replace, or reset the axes, so locking the input here
                        would strand the user in an agent-created view
                        (ADR-065). */}
                    <input
                        type="text"
                        className={styles.inputText}
                        placeholder="Ask a question..."
                        disabled={searchLoading}
                        value={searchQuery}
                        onChange={(event) => {
                            const value = event.target.value;
                            setSearchQuery(value);

                            // Reset visualization when the search field is cleared
                            if (value.trim() === '') {
                                setQaSearchResults({
                                    top_object_ids: [],
                                    generated_answer: 'Answer will appear here...',
                                    sources: [],
                                });
                                setSearchResult(undefined);
                            }
                        }}
                        onKeyDown={(event) => handleKeyDown(event.key)}
                    />
                    {searchLoading ? (
                        <div className={toolbarPanelStyles.spinner}></div>
                    ) : (
                        <button
                            className={styles.arrowIcon}
                            onClick={() => runSearch()}
                        >
                            <BsArrowUpCircleFill />
                        </button>
                    )}
                </div>
                {/* Clears the map point-highlight — no map exists in the
                    chat-only kiosk mode, so the control is hidden there. */}
                {!chatOnly && (
                    <button
                        className={`${styles.clearSelectionButton} ${
                            qaSearchResults?.top_object_ids?.length > 0
                                ? styles.clearSelectionButtonActive
                                : styles.clearSelectionButtonDisabled
                        }`}
                        onClick={() => {
                            setQaSearchResults({
                                top_object_ids: [],
                                generated_answer: 'Answer will appear here...',
                                sources: [],
                            });
                            setSearchResult(undefined);
                        }}
                        disabled={!qaSearchResults?.top_object_ids?.length}
                        title="Clear point selection in the map"
                    >
                        <IoClose />
                    </button>
                )}
            </div>
        </ToolbarPanel>
    );
};

export default Qa;
