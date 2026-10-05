import { BASE_URL } from '@/constants';
import { readSseStream } from '@/lib/sse';
import QaSearchResult, { Citation, TopicRef, UiAction } from '@/types/QaSearchResult';
import Dataset from '@/types/Dataset';

export interface QAStreamCallbacks {
    onToolEvent: (name: string, preview: string) => void;
    onTextDelta: (chunk: string) => void;
    onDone: (result: QaSearchResult) => void;
    onError: (message: string) => void;
}

async function postQa(endpoint: string, datasetId: number, body: object): Promise<Response> {
    // credentials: the QA endpoints enforce the same public-or-owner dataset
    // check as the rest of the API (ADR-065), so send the session cookie even
    // when the API runs on another origin in dev — same as Search/utils.ts.
    return fetch(`${BASE_URL}/dataset/${datasetId}/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        credentials: 'include',
    });
}

export async function getQAResults(
    dataset: Dataset,
    question: string,
    chatHistory: { query: string; answer: string }[],
    setQaSearchResults: (val: QaSearchResult) => void,
    setLoading: (val: boolean) => void,
    callbacks?: Partial<QAStreamCallbacks>,
    kioskMode?: 'chat' | 'full',
    displayedDatasetIds?: number[],
): Promise<void> {
    // kiosk_mode is sent so the backend can restrict the agent's tool set
    // in the chat-only kiosk mode (no map → no view-control or map-structure
    // tools). Document retrieval — both semantic and keyword search — is
    // identical across modes. See build_qa_tools() in app_server/agentic_qa.py.
    const body: Record<string, unknown> = {
        query: question,
        chat_history: chatHistory,
    };
    if (kioskMode) body.kiosk_mode = kioskMode;
    // displayed_dataset_ids tells the agent about the map's overlay state so
    // overlay-aware tools (find_convergence) know which datasets are on
    // screen. The backend auth-checks every id on receipt.
    if (displayedDatasetIds && displayedDatasetIds.length > 0) {
        body.displayed_dataset_ids = displayedDatasetIds;
    }

    const onToolEvent = callbacks?.onToolEvent ?? (() => {});
    const onTextDelta = callbacks?.onTextDelta ?? (() => {});
    const onError = callbacks?.onError ?? (() => {});
    const onDone = (result: QaSearchResult) => {
        setQaSearchResults(result);
        setLoading(false);
        callbacks?.onDone?.(result);
    };

    try {
        // Try streaming endpoint first.
        const streamResp = await postQa('qa-agent-stream', dataset.id, body);

        if (streamResp.ok && streamResp.body) {
            await readSseStream(streamResp, { onToolEvent, onTextDelta, onDone, onError });
            return;
        }

        // 501 → provider doesn't support tool use; fall back to blocking agent.
        if (streamResp.status === 501) {
            const blockingResp = await postQa('qa-agent', dataset.id, body);
            if (blockingResp.status === 501) {
                // Provider doesn't support tools at all; use basic RAG.
                const ragResp = await postQa('qa-search', dataset.id, body);
                if (!ragResp.ok) throw new Error(`qa-search: ${ragResp.status}`);
                onDone(await ragResp.json());
                return;
            }
            if (!blockingResp.ok) throw new Error(`qa-agent: ${blockingResp.status}`);
            onDone(await blockingResp.json());
            return;
        }

        throw new Error(`qa-agent-stream: ${streamResp.status}`);
    } catch (error) {
        console.error('Error fetching Q&A results:', error);
        const msg = error instanceof Error ? error.message : String(error);
        onError(msg);
        setQaSearchResults({
            top_object_ids: [],
            generated_answer: 'Sorry — something went wrong. Please try again.',
            sources: [],
        });
        setLoading(false);
    }
}
