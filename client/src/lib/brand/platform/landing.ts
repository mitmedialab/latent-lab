/**
 * Latent Lab landing content (ADR-074, platform brand).
 *
 * Everything on the platform's `/` page that is data rather than layout lives
 * here, so a deployment that forks the project edits one file: the contact
 * address, the social accounts, the publications and resources, and the
 * consortium members whose logos the page shows. The MIT Media Lab and Viral
 * Communications group ship these as the project's own attribution; the
 * member logos are shown with the members' permission as Media Lab consortium
 * members.
 */

import type { StaticImageData } from 'next/image';

import bp from '@/components/brand/platform/assets/bp.png';
import comcast from '@/components/brand/platform/assets/comcast.png';
import dell from '@/components/brand/platform/assets/dell.png';
import deloitte from '@/components/brand/platform/assets/Deloitte.png';
import dsta from '@/components/brand/platform/assets/dsta.png';
import hp from '@/components/brand/platform/assets/hp.png';

export interface LandingLink {
    title: string;
    href: string;
}

export interface PartnerLogo {
    name: string;
    src: StaticImageData;
}

/** The team's mailbox: every "Contact us" and "Explore use cases" button. */
export const CONTACT_EMAIL = 'viral-grads@media.mit.edu';

export const SOCIAL = {
    x: { handle: '@LatentLab', href: 'https://x.com/LatentLab' },
    linkedin: { label: 'LinkedIn', href: 'https://www.linkedin.com/company/latentlab-ai/' },
} as const;

export const ORG = {
    name: 'Viral Communications Group at MIT Media Lab',
    mediaLabUrl: 'https://www.media.mit.edu',
    groupUrl: 'https://www.media.mit.edu/groups/viral-communications/overview/',
} as const;

export const TAGLINE = 'Knowledge exploration powered by artificial intelligence';

export const USE_CASES = [
    {
        id: 'harmonization',
        title: 'Data Harmonization',
        body:
            'Overlay diverse datasets, creating a unified, coherent data landscape. ' +
            'Align and reconcile information from varied sources for analysis and decision-making.',
        video: '/brand/platform/multi-dataset.mp4',
        poster: '/brand/platform/multi-dataset.jpg',
        alt: 'Several datasets overlaid on one Latent Lab map',
    },
    {
        id: 'trends',
        title: 'Trend Analysis',
        body:
            'Analyze vast amounts of data to uncover emerging patterns and trends for ' +
            'strategic planning and innovation.',
        video: '/brand/platform/landscape-evolution.mp4',
        poster: '/brand/platform/landscape-evolution.jpg',
        alt: 'A Latent Lab map changing as the timeline is scrubbed',
    },
    {
        id: 'whitespace',
        title: 'White Space Exploration',
        body: 'Identify gaps and uncover new areas of opportunity that were previously overlooked.',
        video: '/brand/platform/idea-synthesis.mp4',
        poster: '/brand/platform/idea-synthesis.jpg',
        alt: 'Latent Lab synthesising a new idea from two selected points',
    },
] as const;

export const HERO_VIDEO = {
    src: '/brand/platform/timeline-evolution.mp4',
    poster: '/brand/platform/timeline-evolution.jpg',
} as const;

export const ABOUT =
    'Latent Lab is an AI-driven graphical knowledge exploration system designed to help ' +
    'visualize and understand complex datasets. The platform enables users to explore idea ' +
    'spaces, simulate alternate realities with speculative AI, and extract insights from ' +
    'high-dimensional data.';

export const JOIN =
    'Are you intrigued by the future of human-AI interaction? Help us upgrade our channels ' +
    'of thinking and refine the way people engage with complex systems. Join us in exposing ' +
    'latent knowledge and expanding the human capacity to grasp higher dimensions of information.';

/** Media Lab consortium members shown in the logo carousel. */
export const PARTNERS: readonly PartnerLogo[] = [
    { name: 'BP', src: bp },
    { name: 'Comcast', src: comcast },
    { name: 'Dell', src: dell },
    { name: 'Deloitte', src: deloitte },
    { name: 'DSTA', src: dsta },
    { name: 'HP', src: hp },
];

export const PUBLICATIONS: readonly LandingLink[] = [
    { title: "Master's Thesis", href: 'https://dspace.mit.edu/handle/1721.1/151986' },
    {
        title: "ICCC'23 Paper",
        href: 'https://computationalcreativity.net/iccc23/papers/ICCC-2023_paper_127.pdf',
    },
    {
        title: 'Forbes Article',
        href: 'https://www.forbes.com/sites/johnwerner/2024/05/21/maybe-we-can-use-ai-to-make-text-more-interactive/',
    },
];

export const RESOURCES: readonly LandingLink[] = [
    { title: 'Media Lab Project Page', href: 'https://www.media.mit.edu/projects/latent-lab/overview/' },
    { title: 'Demo Video', href: 'https://youtu.be/iI3Oyc2t76Y' },
    { title: 'MIT GenAI Talk', href: 'https://www.youtube.com/watch?v=bL9KF5iXb4I&t=7m38s' },
    {
        title: 'How to Upload Your Own Data',
        href: 'https://drive.google.com/file/d/1LmsZ1DNCuxeteYZwm7CmNoLCeEgVlFHy/view?usp=sharing',
    },
];
