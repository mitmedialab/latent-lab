'use client';

import {
    createContext,
    useContext,
    useState,
    useCallback,
    useEffect,
    useRef,
} from 'react';
import { ToastProvider as RadixToastProvider } from '@radix-ui/react-toast';

import { Toast, ToastProps, ToastViewport } from '@/components/ui/toast';

interface ToastContextType {
    showToast: (props: Omit<ToastProps, 'open' | 'onOpenChange'>) => void;
}

interface ToastWithId extends ToastProps {
    id: string;
    removing?: boolean;
}

const TOAST_TIMEOUT = 5000;
const ANIMATION_DURATION = 150; // Match the duration in tailwind.config.js
const ToastContext = createContext<ToastContextType | undefined>(undefined);

export function ToastProvider({ children }: { children: React.ReactNode }) {
    const [toasts, setToasts] = useState<ToastWithId[]>([]);
    const timeoutRefs = useRef<Map<string, NodeJS.Timeout[]>>(new Map());

    const removeToast = useCallback((id: string) => {
        setToasts((prev) =>
            prev.map((toast) =>
                toast.id === id
                    ? { ...toast, removing: true, open: false }
                    : toast
            )
        );

        const removeTimeout = setTimeout(() => {
            setToasts((prev) => prev.filter((toast) => toast.id !== id));
            timeoutRefs.current.delete(id);
        }, ANIMATION_DURATION);

        // A manual dismiss can land while the auto-hide timeout is still
        // pending; clear whatever is tracked for this id before replacing it,
        // so no orphaned timeout fires later or survives unmount.
        timeoutRefs.current.get(id)?.forEach(clearTimeout);
        timeoutRefs.current.set(id, [removeTimeout]);
    }, []);

    const showToast = useCallback(
        (props: Omit<ToastProps, 'open' | 'onOpenChange'>) => {
            const id = Math.random().toString(36).substring(2);

            setToasts((prev) => [
                ...prev,
                {
                    ...props,
                    id,
                    open: true,
                    onOpenChange: (open) => {
                        if (!open) removeToast(id);
                    },
                },
            ]);

            const hideTimeout = setTimeout(() => {
                removeToast(id);
            }, TOAST_TIMEOUT);

            timeoutRefs.current.set(id, [hideTimeout]);
        },
        [removeToast]
    );

    useEffect(() => {
        const refs = timeoutRefs.current;
        return () => {
            refs.forEach((timeouts) => {
                timeouts.forEach(clearTimeout);
            });
        };
    }, []);

    return (
        <RadixToastProvider swipeDirection="right">
            <ToastContext.Provider value={{ showToast }}>
                {children}
                {toasts.map((toast) => (
                    <Toast key={toast.id} {...toast} />
                ))}
                <ToastViewport />
            </ToastContext.Provider>
        </RadixToastProvider>
    );
}

export function useToast() {
    const context = useContext(ToastContext);
    if (!context) {
        throw new Error('useToast must be used within a ToastProvider');
    }
    return context;
}
