import * as ToastPrimitive from '@radix-ui/react-toast';
import classNames from 'classnames';
import React from 'react';

import { Icon } from '@/components/ui/icons';

export interface ToastProps {
    title?: string;
    description?: string;
    variant?: 'default' | 'success' | 'error';
    open?: boolean;
    onOpenChange?: (open: boolean) => void;
}

export function ToastViewport() {
    return (
        <ToastPrimitive.Viewport className="fixed bottom-0 right-0 flex flex-col p-4 gap-2 w-[390px] max-w-[100vw] m-0 list-none z-[100] outline-none" />
    );
}

export function Toast({
    title,
    description,
    variant = 'default',
    open,
    onOpenChange,
}: ToastProps) {
    return (
        <ToastPrimitive.Root
            className={classNames(
                'box-border',
                'flex items-start justify-between gap-4 rounded-lg p-3 shadow-lg',
                'transition-all duration-150 ease-in-out',
                'data-[swipe=move]:transition-none',
                'data-[swipe=move]:translate-x-[var(--radix-toast-swipe-move-x)]',
                'data-[swipe=cancel]:translate-x-0',
                'data-[swipe=end]:translate-x-[var(--radix-toast-swipe-end-x)]',
                'data-[state=open]:animate-in',
                'data-[state=closed]:animate-out',
                {
                    'bg-white text-black': variant === 'default',
                    'bg-custom-blue-500 text-white': variant === 'success',
                    'bg-custom-red-500 text-white': variant === 'error',
                }
            )}
            open={open}
            onOpenChange={onOpenChange}
        >
            <div className="flex gap-3">
                <div className="flex flex-col gap-1">
                    {title && (
                        <ToastPrimitive.Title className="text-sm font-semibold">
                            {title}
                        </ToastPrimitive.Title>
                    )}
                    {description && (
                        <ToastPrimitive.Description className="text-sm">
                            {description}
                        </ToastPrimitive.Description>
                    )}
                </div>
            </div>

            <ToastPrimitive.Close
                aria-label="Close"
                className="rounded-md p-1 opacity-70 transition-opacity hover:opacity-100 inline-flex m-0"
            >
                <Icon name="close" size={12} />
            </ToastPrimitive.Close>
        </ToastPrimitive.Root>
    );
}
