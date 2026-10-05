import { useRef } from 'react';

interface WordProps {
    x: number;
    y: number;
    text: string;
}

const Word = ({ text }: WordProps) => {
    const ref = useRef<SVGTextElement>(null);

    return (
        <text
            ref={ref}
            fill="black"
            fontSize="4"
            stroke="black"
            strokeWidth="0.2"
        >
            {text}
        </text>
    );
};

export default Word;
