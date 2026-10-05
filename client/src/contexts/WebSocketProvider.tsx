'use client';

import React, {
    createContext,
    useContext,
    useRef,
    useEffect,
    ReactNode,
    useCallback,
} from 'react';
import { WEBSOCKET_PROCESSING_SERVER_URL } from '@/constants';

// Types for WebSocket messages
export interface WebSocketMessage {
    type: string;
    dataset_id?: number;
    data?: any;
    [key: string]: any;
}

// Types for subscription callbacks
type SubscriptionCallback = (data: WebSocketMessage) => void;
type Subscriptions = Record<string, SubscriptionCallback[]>;

// WebSocket context interface
interface WebSocketContextType {
    isConnected: boolean;
    subscribe: (channel: string, callback: SubscriptionCallback) => void;
    unsubscribe: (channel: string, callback: SubscriptionCallback) => void;
    sendMessage: (message: WebSocketMessage) => boolean;
    connectionState:
        | 'connecting'
        | 'connected'
        | 'disconnected'
        | 'reconnecting';
}

// Create context
const WebSocketContext = createContext<WebSocketContextType | null>(null);

interface WebSocketProviderProps {
    children: ReactNode;
}

export function WebSocketProvider({ children }: WebSocketProviderProps) {
    const wsRef = useRef<WebSocket | null>(null);
    const subscriptionsRef = useRef<Subscriptions>({});
    const reconnectTimeoutRef = useRef<NodeJS.Timeout>();
    const reconnectAttemptsRef = useRef(0);
    const isConnectedRef = useRef(false);
    const connectionStateRef = useRef<
        'connecting' | 'connected' | 'disconnected' | 'reconnecting'
    >('disconnected');

    // Constants for reconnection logic
    const MAX_RECONNECT_ATTEMPTS = 5;
    const INITIAL_RECONNECT_DELAY = 1000; // 1 second
    const MAX_RECONNECT_DELAY = 30000; // 30 seconds

    // Calculate exponential backoff delay
    const getReconnectDelay = useCallback(() => {
        const delay = Math.min(
            INITIAL_RECONNECT_DELAY * Math.pow(2, reconnectAttemptsRef.current),
            MAX_RECONNECT_DELAY
        );
        return delay;
    }, []);

    // Execute subscription callbacks for a specific channel
    const executeCallbacks = useCallback(
        (channel: string, data: WebSocketMessage) => {
            const callbacks = subscriptionsRef.current[channel];
            if (callbacks) {
                callbacks.forEach((callback) => {
                    try {
                        callback(data);
                    } catch (error) {
                        console.error(
                            `Error executing WebSocket callback for channel ${channel}:`,
                            error
                        );
                    }
                });
            }
        },
        []
    );

    // Connect to WebSocket
    const connect = useCallback(() => {
        if (
            wsRef.current?.readyState === WebSocket.OPEN ||
            wsRef.current?.readyState === WebSocket.CONNECTING
        ) {
            return;
        }

        connectionStateRef.current =
            reconnectAttemptsRef.current > 0 ? 'reconnecting' : 'connecting';

        try {
            wsRef.current = new WebSocket(WEBSOCKET_PROCESSING_SERVER_URL);

            wsRef.current.onopen = () => {
                console.log('WebSocket connected');
                isConnectedRef.current = true;
                connectionStateRef.current = 'connected';
                reconnectAttemptsRef.current = 0;

                // Execute 'connect' callbacks
                executeCallbacks('connect', { type: 'connect' });
            };

            wsRef.current.onmessage = (event) => {
                try {
                    const data: WebSocketMessage = JSON.parse(event.data);

                    // Route message to appropriate subscribers
                    if (data.type) {
                        // Execute callbacks for specific message type
                        executeCallbacks(data.type, data);

                        // Execute callbacks for dataset-specific channels if dataset_id is present
                        if (data.dataset_id) {
                            executeCallbacks(
                                `${data.type}_${data.dataset_id}`,
                                data
                            );
                        }
                    }

                    // Execute generic 'message' callbacks
                    executeCallbacks('message', data);
                } catch (error) {
                    console.error('Error parsing WebSocket message:', error);
                }
            };

            wsRef.current.onerror = (error) => {
                console.error('WebSocket error:', error);
                executeCallbacks('error', { type: 'error', data: error });
            };

            wsRef.current.onclose = (event) => {
                console.log(`WebSocket closed: ${event.code} ${event.reason}`);
                isConnectedRef.current = false;
                connectionStateRef.current = 'disconnected';
                wsRef.current = null;

                // Execute 'disconnect' callbacks
                executeCallbacks('disconnect', {
                    type: 'disconnect',
                    data: { code: event.code, reason: event.reason },
                });

                // Attempt reconnection if within limits
                if (reconnectAttemptsRef.current < MAX_RECONNECT_ATTEMPTS) {
                    const delay = getReconnectDelay();
                    console.log(
                        `Attempting to reconnect in ${delay}ms (attempt ${reconnectAttemptsRef.current + 1}/${MAX_RECONNECT_ATTEMPTS})`
                    );

                    reconnectTimeoutRef.current = setTimeout(() => {
                        reconnectAttemptsRef.current++;
                        connect();
                    }, delay);
                } else {
                    console.warn('Max reconnection attempts reached');
                }
            };
        } catch (error) {
            console.error('Failed to create WebSocket connection:', error);
            connectionStateRef.current = 'disconnected';
        }
    }, [executeCallbacks, getReconnectDelay]);

    // Disconnect WebSocket
    const disconnect = useCallback(() => {
        if (reconnectTimeoutRef.current) {
            clearTimeout(reconnectTimeoutRef.current);
            reconnectTimeoutRef.current = undefined;
        }

        if (wsRef.current) {
            wsRef.current.close(1000, 'Component unmounting');
            wsRef.current = null;
        }

        isConnectedRef.current = false;
        connectionStateRef.current = 'disconnected';
        reconnectAttemptsRef.current = 0;
    }, []);

    // Subscribe to a channel
    const subscribe = useCallback(
        (channel: string, callback: SubscriptionCallback) => {
            if (!subscriptionsRef.current[channel]) {
                subscriptionsRef.current[channel] = [];
            }
            subscriptionsRef.current[channel].push(callback);
        },
        []
    );

    // Unsubscribe from a channel
    const unsubscribe = useCallback(
        (channel: string, callback: SubscriptionCallback) => {
            if (subscriptionsRef.current[channel]) {
                subscriptionsRef.current[channel] = subscriptionsRef.current[
                    channel
                ].filter((cb) => cb !== callback);

                // Clean up empty channel arrays
                if (subscriptionsRef.current[channel].length === 0) {
                    delete subscriptionsRef.current[channel];
                }
            }
        },
        []
    );

    // Send message
    const sendMessage = useCallback((message: WebSocketMessage): boolean => {
        if (wsRef.current?.readyState === WebSocket.OPEN) {
            try {
                wsRef.current.send(JSON.stringify(message));
                return true;
            } catch (error) {
                console.error('Error sending WebSocket message:', error);
                return false;
            }
        }
        console.warn('WebSocket is not connected. Message not sent:', message);
        return false;
    }, []);

    // Initialize connection on mount
    useEffect(() => {
        connect();

        // Cleanup on unmount
        return () => {
            disconnect();
        };
    }, [connect, disconnect]);

    // Handle visibility change (reconnect when tab becomes visible)
    useEffect(() => {
        const handleVisibilityChange = () => {
            if (
                document.visibilityState === 'visible' &&
                !isConnectedRef.current
            ) {
                console.log(
                    'Tab became visible, attempting to reconnect WebSocket'
                );
                connect();
            }
        };

        document.addEventListener('visibilitychange', handleVisibilityChange);

        return () => {
            document.removeEventListener(
                'visibilitychange',
                handleVisibilityChange
            );
        };
    }, [connect]);

    const contextValue: WebSocketContextType = {
        isConnected: isConnectedRef.current,
        subscribe,
        unsubscribe,
        sendMessage,
        connectionState: connectionStateRef.current,
    };

    return (
        <WebSocketContext.Provider value={contextValue}>
            {children}
        </WebSocketContext.Provider>
    );
}

// Custom hook to use WebSocket context
export function useWebSocket() {
    const context = useContext(WebSocketContext);

    if (!context) {
        throw new Error('useWebSocket must be used within a WebSocketProvider');
    }

    return context;
}
