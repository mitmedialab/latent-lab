import { useState, useCallback } from 'react';
import { useWebSocket, WebSocketMessage } from '@/contexts/WebSocketProvider';
import { useWebSocketSubscription } from './useWebSocketSubscription';
import { BASE_URL } from '@/constants';

// Control verbs (rerunUMAP, updateKMeans, updateClusterList,
// getProcessorStatus) are rejected by the processing server unless the
// message carries a token minted by the app server — the browser can't
// read the httpOnly session cookie, so this bridges the NextAuth session
// into the WS protocol. Cached module-wide and refreshed shortly before
// expiry.
let wsTokenCache: { token: string; expiresAt: number } | null = null;
let wsTokenInflight: Promise<string | null> | null = null;

async function getWsControlToken(): Promise<string | null> {
    const now = Date.now();
    if (wsTokenCache && wsTokenCache.expiresAt - 30_000 > now) {
        return wsTokenCache.token;
    }
    if (!wsTokenInflight) {
        wsTokenInflight = (async () => {
            try {
                const res = await fetch(`${BASE_URL}/v1/auth/ws-token`, {
                    method: 'POST',
                    credentials: 'include',
                });
                if (!res.ok) return null;
                const data = await res.json();
                wsTokenCache = {
                    token: data.token,
                    expiresAt: Date.now() + (data.expires_in ?? 600) * 1000,
                };
                return data.token as string;
            } catch {
                return null;
            } finally {
                wsTokenInflight = null;
            }
        })();
    }
    return wsTokenInflight;
}

export interface DatasetProgress {
    step: number;
    total_steps: number;
    progress: number;
    message: string;
}

interface DatasetUpdateEvent {
    type: 'new_files' | 'deleted_files' | 'renamed_files' | 'data_updated';
    dataset_id: number;
    data?: any;
    timestamp?: string;
}

interface UseDatasetUpdatesOptions {
    datasetId?: number;
    onNewFiles?: (files: string[]) => void;
    onDeletedFiles?: (files: string[]) => void;
    onRenamedFiles?: (renamedFiles: Array<[string, string]>) => void;
    onDataUpdated?: () => void;
    onProcessingComplete?: (success: boolean) => void;
    onProcessingStart?: () => void;
    onProgressUpdate?: (progress: DatasetProgress) => void;
}

/**
 * Hook for handling dataset-specific WebSocket updates
 */
export function useDatasetUpdates({
    datasetId,
    onNewFiles,
    onDeletedFiles,
    onRenamedFiles,
    onDataUpdated,
    onProcessingComplete,
    onProcessingStart,
    onProgressUpdate,
}: UseDatasetUpdatesOptions = {}) {
    const { sendMessage } = useWebSocket();
    const [lastUpdate, setLastUpdate] = useState<DatasetUpdateEvent | null>(
        null
    );
    const [updateCount, setUpdateCount] = useState(0);
    const [processingProgress, setProcessingProgress] = useState<DatasetProgress | null>(null);
    const [isProcessing, setIsProcessing] = useState(false);

    // Handle dataset-specific messages
    const handleDatasetMessage = useCallback(
        (message: WebSocketMessage) => {
            if (!datasetId || message.dataset_id !== datasetId) return;

            const updateEvent: DatasetUpdateEvent = {
                type: message.type as DatasetUpdateEvent['type'],
                dataset_id: message.dataset_id,
                data: message.data,
                timestamp: new Date().toISOString(),
            };

            setLastUpdate(updateEvent);
            setUpdateCount((prev) => prev + 1);

            // Handle specific update types
            switch (message.type) {
                case 'new_files':
                    if (onNewFiles && message.new_files) {
                        onNewFiles(message.new_files);
                    }
                    break;
                case 'deleted_files':
                    if (onDeletedFiles && message.deleted_files) {
                        onDeletedFiles(message.deleted_files);
                    }
                    break;
                case 'renamed_files':
                    if (onRenamedFiles && message.renamed_files) {
                        onRenamedFiles(message.renamed_files);
                    }
                    break;
                case 'data_updated':
                    if (onDataUpdated) {
                        onDataUpdated();
                    }
                    break;
                case 'dataset_processing_start':
                    setIsProcessing(true);
                    setProcessingProgress(null);
                    if (onProcessingStart) {
                        onProcessingStart();
                    }
                    break;
                case 'dataset_processing_progress': {
                    const progress: DatasetProgress = message.data ?? message;
                    setProcessingProgress(progress);
                    setIsProcessing(true);
                    if (onProgressUpdate) {
                        onProgressUpdate(progress);
                    }
                    break;
                }
                case 'dataset_processing_complete':
                    setIsProcessing(false);
                    setProcessingProgress(null);
                    if (onProcessingComplete) {
                        onProcessingComplete(message.success ?? true);
                    }
                    break;
            }
        },
        [datasetId, onNewFiles, onDeletedFiles, onRenamedFiles, onDataUpdated, onProcessingComplete, onProcessingStart, onProgressUpdate]
    );

    // Subscribe to general dataset updates
    const { isConnected, connectionState } = useWebSocketSubscription(
        'message',
        handleDatasetMessage,
        [handleDatasetMessage]
    );

    // Send a control message with the auth token attached. Token fetch is
    // async but callers expect a synchronous boolean, so this optimistically
    // reports whether the socket is open and sends once the token resolves.
    const sendControlMessage = useCallback(
        (message: WebSocketMessage) => {
            void getWsControlToken().then((token) => {
                sendMessage(token ? { ...message, token } : message);
            });
            return true;
        },
        [sendMessage]
    );

    // Send cluster update message
    const updateClusterList = useCallback(
        (clusterList: any) => {
            if (!datasetId) return false;

            return sendControlMessage({
                type: 'updateClusterList',
                dataset_id: datasetId,
                clusterList,
            });
        },
        [datasetId, sendControlMessage]
    );

    // Send K-means update message
    const updateKMeans = useCallback(
        (k: number) => {
            if (!datasetId) return false;

            return sendControlMessage({
                type: 'updateKMeans',
                dataset_id: datasetId,
                k,
            });
        },
        [datasetId, sendControlMessage]
    );

    // Send UMAP rerun message
    const rerunUMAP = useCallback(() => {
        if (!datasetId) return false;

        return sendControlMessage({
            type: 'rerunUMAP',
            dataset_id: datasetId,
        });
    }, [datasetId, sendControlMessage]);

    // Get processor status
    const getProcessorStatus = useCallback(() => {
        return sendControlMessage({
            type: 'getProcessorStatus',
        });
    }, [sendControlMessage]);

    return {
        isConnected,
        connectionState,
        lastUpdate,
        updateCount,
        updateClusterList,
        updateKMeans,
        rerunUMAP,
        getProcessorStatus,
        processingProgress,
        isProcessing,
    };
}
