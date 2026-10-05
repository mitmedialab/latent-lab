'use client';

// Markdown renderer for model-written text (the Generate planning agent's
// replies and plan descriptions). GitHub-flavoured: tables, task lists,
// strikethrough, autolinks; single newlines keep their line breaks so a
// chat reply keeps its shape. Raw HTML in the source is dropped, links open
// in a new tab, and images are rendered as links — the text comes from a
// model that reads untrusted pages, so nothing here loads remote content.

import React, { createContext, useContext } from 'react';
import classNames from 'classnames';
import ReactMarkdown, { Components } from 'react-markdown';
import remarkBreaks from 'remark-breaks';
import remarkGfm from 'remark-gfm';

const externalLinkProps = {
    target: '_blank',
    rel: 'noopener noreferrer',
} as const;

// `code` renders differently inside a fenced block than inline; react-
// markdown no longer passes an `inline` flag, so `pre` marks its subtree.
const InPreContext = createContext(false);

const components: Components = {
    p: ({ children }) => (
        <p className="m-0 break-words [&:not(:last-child)]:mb-2">{children}</p>
    ),
    h1: ({ children }) => (
        <h1 className="text-base font-semibold text-white mt-3 mb-1 first:mt-0">{children}</h1>
    ),
    h2: ({ children }) => (
        <h2 className="text-base font-semibold text-white mt-3 mb-1 first:mt-0">{children}</h2>
    ),
    h3: ({ children }) => (
        <h3 className="text-sm font-semibold text-white mt-2 mb-1 first:mt-0">{children}</h3>
    ),
    h4: ({ children }) => (
        <h4 className="text-sm font-semibold text-white mt-2 mb-1 first:mt-0">{children}</h4>
    ),
    h5: ({ children }) => <h5 className="text-sm font-semibold mt-2 mb-1">{children}</h5>,
    h6: ({ children }) => <h6 className="text-sm font-semibold mt-2 mb-1">{children}</h6>,
    ul: ({ children }) => (
        <ul className="list-disc pl-5 my-1 flex flex-col gap-0.5">{children}</ul>
    ),
    ol: ({ children }) => (
        <ol className="list-decimal pl-5 my-1 flex flex-col gap-0.5">{children}</ol>
    ),
    li: ({ children }) => <li className="break-words">{children}</li>,
    strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
    em: ({ children }) => <em className="italic">{children}</em>,
    del: ({ children }) => <del className="line-through opacity-70">{children}</del>,
    blockquote: ({ children }) => (
        <blockquote className="border-l-2 border-custom-gray-400 border-solid pl-3 my-2 text-custom-gray-200 italic">
            {children}
        </blockquote>
    ),
    hr: () => <hr className="border-0 border-t border-solid border-custom-gray-400 my-3" />,
    a: ({ href, children }) => {
        const url = typeof href === 'string' ? href : '';
        if (!/^https?:\/\//i.test(url)) {
            // Relative and non-web links have nowhere safe to go — keep the text.
            return <span className="underline">{children}</span>;
        }
        return (
            <a
                href={url}
                {...externalLinkProps}
                className="text-custom-blue-400 underline break-all"
            >
                {children}
            </a>
        );
    },
    img: ({ src, alt }) => {
        const url = typeof src === 'string' ? src : '';
        return /^https?:\/\//i.test(url) ? (
            <a href={url} {...externalLinkProps} className="text-custom-blue-400 underline break-all">
                {alt || url}
            </a>
        ) : (
            <span>{alt || ''}</span>
        );
    },
    pre: ({ children }) => (
        <InPreContext.Provider value>
            <pre className="bg-black/50 rounded-md p-3 my-2 overflow-x-auto text-xs leading-relaxed whitespace-pre font-mono">
                {children}
            </pre>
        </InPreContext.Provider>
    ),
    code: ({ children }) => {
        const inPre = useContext(InPreContext);
        return inPre ? (
            <code className="font-mono">{children}</code>
        ) : (
            <code className="font-mono text-[0.9em] bg-white/10 rounded px-1 py-0.5 break-words">
                {children}
            </code>
        );
    },
    table: ({ children }) => (
        <div className="overflow-x-auto my-2">
            <table className="border-collapse text-xs w-full">{children}</table>
        </div>
    ),
    thead: ({ children }) => <thead className="bg-white/5">{children}</thead>,
    tbody: ({ children }) => <tbody>{children}</tbody>,
    tr: ({ children }) => <tr className="align-top">{children}</tr>,
    th: ({ children }) => (
        <th className="border border-solid border-custom-gray-400 px-2 py-1 text-left font-semibold text-white">
            {children}
        </th>
    ),
    td: ({ children }) => (
        <td className="border border-solid border-custom-gray-400 px-2 py-1 text-left break-words">
            {children}
        </td>
    ),
};

export interface MarkdownProps {
    text: string;
    className?: string;
}

/** Render model-written markdown with the app's chat styling. */
export function Markdown({ text, className }: MarkdownProps): JSX.Element {
    return (
        <div className={classNames('markdown min-w-0', className)} data-testid="markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm, remarkBreaks]} components={components} skipHtml>
                {text}
            </ReactMarkdown>
        </div>
    );
}

export default Markdown;
