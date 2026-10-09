/**
 * Latent Lab landing content (ADR-074, platform brand).
 *
 * Everything on the platform's `/` page that is data rather than layout lives
 * here, so a deployment that forks the project edits one file: the contact
 * mailbox, the social accounts, publications and resources, and the Media Lab
 * consortium members whose logos the partner strip shows (with their
 * permission). Copy strings follow the design handoff v2 verbatim.
 */

import type { StaticImageData } from 'next/image';

import bp from '@/components/brand/platform/assets/bp.png';
import comcast from '@/components/brand/platform/assets/comcast.png';
import dell from '@/components/brand/platform/assets/dell.png';
import deloitte from '@/components/brand/platform/assets/Deloitte.png';
import dsta from '@/components/brand/platform/assets/dsta.png';
import hp from '@/components/brand/platform/assets/hp.png';

/** The team's mailbox: every "Contact us" and "Explore investigations" action. */
export const CONTACT_EMAIL = 'viral-grads@media.mit.edu';
export const MAILTO = `mailto:${CONTACT_EMAIL}`;

export const SOCIAL = {
    x: { handle: '@LatentLab', href: 'https://x.com/LatentLab' },
    linkedin: { handle: 'latentlab-ai', href: 'https://www.linkedin.com/company/latentlab-ai/' },
} as const;

export const PROJECT_PAGE = {
    label: 'media.mit.edu/projects/latent-lab',
    href: 'https://www.media.mit.edu/projects/latent-lab/overview/',
} as const;

export const ORG = {
    eyebrow: 'MIT Media Lab · Viral Communications',
    contactSub: 'viral comm · media lab',
    groupUrl: 'https://www.media.mit.edu/groups/viral-communications/overview/',
    mediaLabUrl: 'https://www.media.mit.edu',
} as const;

export const HERO = {
    h1Line1: 'See the Big Picture',
    h1Line2Prefix: '& ',
    h1Gradient: 'Negative Space',
    lead:
        'Latent Lab turns a body of knowledge into a navigable semantic landscape. Where a chat ' +
        'interface answers one question at a time, the map shows the whole space at once: how ' +
        'ideas cluster, how they move over time, and where the open ground lies. Overlay datasets, ' +
        'steer the view with a phrase, and synthesize new ideas from the regions you select.',
    version: 'v0.7.3 · engine ready',
    sources: ['file', 'csv', 'folder', 'api', 'mcp'],
} as const;

export const INVESTIGATIONS = [
    {
        n: '01',
        title: 'Information Overlays',
        body:
            'Overlay diverse datasets, creating a unified, coherent data landscape. Align and ' +
            'reconcile information from varied sources for analysis and decision-making.',
    },
    {
        n: '02',
        title: 'Data Evolution',
        body:
            'Analyze vast amounts of data to uncover emerging patterns and trends for strategic ' +
            'planning and innovation.',
    },
    {
        n: '03',
        title: 'White Space Exploration',
        body:
            'Identify gaps and uncover new areas of opportunity that were previously overlooked. ' +
            'Surface the questions no one has asked yet.',
    },
] as const;

export const ABOUT = {
    heading: 'An instrument for latent knowledge.',
    paragraphs: [
        'We build cartographies of meaning: interactive maps that let researchers, designers, and ' +
            'strategists see what a body of text, code, or imagery is shaped like.',
        'Latent Lab is a research project of the Viral Communications group at the MIT Media Lab, ' +
            'with pilots across publishing, energy, telecom, defense, and consulting.',
    ],
} as const;

export interface PartnerLogo {
    name: string;
    src: StaticImageData;
}
/** Media Lab consortium members shown in the partner strip. */
export const PARTNERS: readonly PartnerLogo[] = [
    { name: 'BP', src: bp },
    { name: 'Comcast', src: comcast },
    { name: 'Dell', src: dell },
    { name: 'Deloitte', src: deloitte },
    { name: 'DSTA', src: dsta },
    { name: 'HP', src: hp },
];

export interface Publication {
    kind: string;
    title: string;
    meta: string;
    href: string;
}
export const PUBLICATIONS: readonly Publication[] = [
    {
        kind: 'Master’s thesis',
        title: 'Latent Lab: Large language models for knowledge exploration',
        meta: 'MIT DSpace · 2023',
        href: 'https://dspace.mit.edu/handle/1721.1/151986',
    },
    {
        kind: 'Conference paper',
        title: 'Embedding-driven creative coordination across collaborators',
        meta: 'ICCC ’23 · paper 127',
        href: 'https://computationalcreativity.net/iccc23/papers/ICCC-2023_paper_127.pdf',
    },
    {
        kind: 'Press',
        title: 'How AI Is Making Text And Multimodal Data More Interactive',
        meta: 'Forbes · John Werner · May 2024',
        href: 'https://www.forbes.com/sites/johnwerner/2024/05/21/maybe-we-can-use-ai-to-make-text-more-interactive/',
    },
];

export const JOIN = {
    heading: 'Help us upgrade the channels of thinking.',
    body:
        'We’re looking for researchers, designers, and engineers intrigued by the future of ' +
        'human–AI interaction, people who want to expose latent knowledge and expand the human ' +
        'capacity to grasp higher dimensions of information.',
} as const;

export interface Resource {
    kind: string;
    title: string;
    meta: string;
    href: string;
}
export const LEARN: readonly Resource[] = [
    { kind: 'project page', title: 'Media Lab · Latent Lab overview', meta: 'media.mit.edu', href: PROJECT_PAGE.href },
    { kind: 'demo video', title: 'Latent Lab in motion', meta: 'youtu.be/iI3Oyc2t76Y', href: 'https://youtu.be/iI3Oyc2t76Y' },
    { kind: 'talk', title: 'MIT GenAI talk — 7:38', meta: 'youtube.com', href: 'https://www.youtube.com/watch?v=bL9KF5iXb4I&t=7m38s' },
];
