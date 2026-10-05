/** @type {import('tailwindcss').Config} */
module.exports = {
    content: [
        './src/pages/**/*.{js,ts,jsx,tsx,mdx}',
        './src/components/**/*.{js,ts,jsx,tsx,mdx}',
        './src/app/**/*.{js,ts,jsx,tsx,mdx}',
    ],
    theme: {
        extend: {
            fontFamily: {
                sans: ['var(--font-inter)'],
            },
            colors: {
                custom: {
                    blue: {
                        100: 'rgba(0,122,255,0.15)',
                        400: '#7499F0',
                        500: 'rgba(116,153,240,1)',
                    },
                    gray: {
                        50: '#F5F5F5',
                        100: '#D5D5D5',
                        150: '#E6E6E6',
                        200: '#bbbbbb',
                        300: 'rgba(187,187,187,1)',
                        400: 'rgba(115,115,115,1)',
                        500: '#606060',
                        600: '#747474',
                        700: '#5B5B5B',
                        800: '#1E1E1E',
                        900: '#0F0F0F',
                    },
                    purple: {
                        100: 'rgba(117,0,233,0.4)',
                        200: '#8a2be2',
                    },
                    red: {
                        100: '#ffeded',
                        500: '#ff0000',
                    },
                },
            },
            fontSize: {
                base: '15px',
            },
            animation: {
                in: 'in 150ms cubic-bezier(0.16, 1, 0.3, 1)',
                out: 'out 150ms cubic-bezier(0.16, 1, 0.3, 1)',
            },
            keyframes: {
                in: {
                    from: { transform: 'translateX(100%)', opacity: 0 },
                    to: { transform: 'translateX(0)', opacity: 1 },
                },
                out: {
                    from: { transform: 'translateX(0)', opacity: 1 },
                    to: { transform: 'translateX(100%)', opacity: 0 },
                },
            },
        },
    },
    corePlugins: {
        preflight: false,
    },
    plugins: [],
};
