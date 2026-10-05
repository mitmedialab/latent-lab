import { useEffect, useCallback, useRef } from 'react';
import { useWebSocket, WebSocketMessage } from '@/contexts/WebSocketProvider';

/**
 * Hook for subscribing to specific WebSocket channels
 * @param channel - The channel to subscribe to
 * @param onMessage - Callback function when a message is received
 * @param dependencies - Optional dependencies array for the callback
 */
export function useWebSocketSubscription(
    channel: string,
    onMessage: (data: WebSocketMessage) => void,
    dependencies: React.DependencyList = []
) {
    const { subscribe, unsubscribe, isConnected, connectionState } =
        useWebSocket();
    const callbackRef = useRef(onMessage);

    // Update callback ref when dependencies change
    useEffect(() => {
        callbackRef.current = onMessage;
    }, dependencies);

    // Stable callback that doesn't change on re-renders
    const stableCallback = useCallback((data: WebSocketMessage) => {
        callbackRef.current(data);
    }, []);

    useEffect(() => {
        if (channel) {
            subscribe(channel, stableCallback);

            return () => {
                unsubscribe(channel, stableCallback);
            };
        }
    }, [channel, subscribe, unsubscribe, stableCallback]);

    return {
        isConnected,
        connectionState,
    };
}
