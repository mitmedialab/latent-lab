import { cva, type VariantProps } from 'class-variance-authority';
import classnames from 'classnames';
import * as React from 'react';


const buttonVariants = cva(
    'inline-flex items-center justify-center text-base disabled:pointer-events-none disabled:opacity-50',
    {
        variants: {
            variant: {
                default: 'bg-custom-blue-500 text-white',
                secondary: 'bg-custom-gray-200 text-black',
                tertiary: 'bg-custom-blue-100 text-custom-blue-400',
                outline:
                    'bg-transparent border-solid border border-custom-gray-100 text-custom-gray-100',
                outlinePrimary:
                    'bg-transparent border border-custom-blue-500 text-custom-blue-500',
                contrast: 'bg-white text-black',
                destructive: 'bg-[rgba(255,0,0,0.1)] text-black',
            },
            size: {
                default: 'px-14 py-[6px]',
                medium: 'px-[10px] py-[9px]',
                small: 'px-2 py-[6px] text-xs',
            },
        },
        defaultVariants: {
            variant: 'default',
            size: 'default',
        },
    }
);

export interface ButtonProps
    extends React.ButtonHTMLAttributes<HTMLButtonElement>,
        VariantProps<typeof buttonVariants> {}

const Button = ({
    className,
    variant = 'default',
    size = 'default',
    ...props
}: ButtonProps) => {
    return (
        <button
            className={classnames(buttonVariants({ variant, size }), className)}
            {...props}
        />
    );
};

Button.displayName = 'Button';

export { Button, buttonVariants };
