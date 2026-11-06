/**
 * The Algorithmic Mirror "about" sheet (InfoModal), in the landing's words
 * so the two never drift: the hero lede, the five processing stages, the
 * export instructions and the privacy line are the landing's and the
 * upload screen's; the enrichment and partner lines come from the ADRs
 * (025, 074) and `docs/third-party-terms.md`. Data only — a fork edits
 * this file. Nothing here promises what the engine does not do.
 */
import { PLATFORM_DISCLAIMER } from './cloud';

/** One processing stage, as the landing's "How it works" lists them. */
export interface MirrorStage {
    name: string;
    body: string;
}

/** One platform export: where to request it, what you get, how long. */
export interface MirrorExport {
    platform: string;
    file: string;
    how: string;
    wait: string;
}

export interface MirrorLink {
    kind: string;
    title: string;
    href: string;
    meta: string;
}

export const MIRROR_ABOUT = {
    eyebrow: 'MIT Media Lab × Oxford Internet Institute · built on Latent Lab',
    /** The landing's headline; `em` is the italic violet word. */
    heading: { before: 'See the ', em: 'reflection', after: ' of your digital diet.' },
    lead:
        'YouTube, TikTok and Netflix have been building a profile of you for years. Algorithmic ' +
        'Mirror turns your own data export into a map of everything you’ve watched — the same ' +
        'material the algorithms read, arranged so that you can read it too.',
    what: {
        heading: 'What it is',
        paragraphs: [
            'Algorithmic Mirror uses the engine of Latent Lab to reveal the hidden profiling ' +
                'practices of social media platforms. Developed in collaboration with Oxford’s ' +
                'Synthetic Society Lab and Oxford’s Child-Centred AI Lab, the tool uses large ' +
                'language model–based sentence embeddings to reimagine how online activity might ' +
                'be categorized and interpreted.',
            'The project constructs mirrors of algorithmic judgment based on actual media use. ' +
                'By turning opaque inferences into interactive spatial metaphors, the tool invites ' +
                'reflection on how adolescents’ online footprints may be silently transformed ' +
                'into profiles, and how exploring such mirrors might alter one’s sense of self.',
        ],
    },
    how: {
        heading: 'How it works',
        stages: [
            { name: 'Parse', body: 'Every record is read from three very different export formats.' },
            {
                name: 'Enrich',
                body:
                    'The titles and descriptions the exports leave out are fetched: from the YouTube ' +
                    'Data API, from TikTok’s public video pages and, for Netflix, from TMDB.',
            },
            {
                name: 'Harmonise',
                body:
                    'Netflix synopses, TikTok captions and YouTube descriptions are written very ' +
                    'differently, even about the same subject. This step rewrites them into one ' +
                    'common form so the map clusters by meaning instead of by platform.',
            },
            { name: 'Embed', body: 'Each harmonised description becomes a vector.' },
            {
                name: 'Reduce',
                body: 'The vectors are projected to two dimensions and the clusters are named.',
            },
        ] as MirrorStage[],
    },
    reads: {
        heading: 'What it reads',
        exports: [
            {
                platform: 'YouTube',
                file: 'watch-history.json or .html',
                how: 'Google Takeout → YouTube and YouTube Music → history → JSON',
                wait: 'about 2 days',
            },
            {
                platform: 'TikTok',
                file: 'user_data.json or the TXT export',
                how: 'Settings and privacy → Account → Download your data → JSON',
                wait: 'about 4 days',
            },
            {
                platform: 'Netflix',
                file: 'ViewingActivity.csv',
                how: 'Account → Profile → Viewing activity → Download all',
                wait: 'instant',
            },
        ] as MirrorExport[],
        note: 'One file per platform; any one of the three is enough to build a map.',
    },
    privacy: {
        heading: 'Your files build your map and nothing else.',
        paragraphs: [
            'The exports you upload are used to build your map. You can delete them, and the map, ' +
                'at any time from your home screen. A map is private to your account; only an ' +
                'administrator can publish one.',
        ],
    },
    links: [
        {
            kind: 'engine',
            title: 'Latent Lab',
            href: 'https://www.media.mit.edu/projects/latent-lab/',
            meta: 'The engine this map runs on: embeddings, projection, clustering, the map.',
        },
        {
            kind: 'group',
            title: 'Viral Communications · MIT Media Lab',
            href: 'https://www.media.mit.edu/groups/viral-communications/overview/',
            meta: 'Where Latent Lab and Algorithmic Mirror are built.',
        },
        {
            kind: 'partner',
            title: 'Oxford Internet Institute',
            href: 'https://www.oii.ox.ac.uk/',
            meta: 'Research partner on the study.',
        },
    ] as MirrorLink[],
    /** Required wherever TMDB-sourced data is shown (docs/third-party-terms.md). */
    tmdbNotice: 'This product uses the TMDB API but is not endorsed or certified by TMDB.',
    disclaimer: PLATFORM_DISCLAIMER,
} as const;
