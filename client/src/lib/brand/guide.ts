/**
 * The guide (ADR-074 brands) — the copy behind the "?" button in the home
 * screen's header and in the map's timeline bar, per deployment.
 *
 * Data only: every string the GuideModal renders lives here so a fork or a
 * brand edits one file. Two tabs: **Viewing** (what a map is and how to
 * explore it) and **Uploading** (how to bring your own data, and what the
 * deployment does with it). The three products describe the same engine in
 * their own words — Algorithmic Mirror talks about videos and platforms,
 * filescape about files on your Mac — and each uploading tab states what
 * that deployment actually does with an upload: since ADR-077 nothing a
 * user uploads is public unless an administrator publishes it, Mirror maps
 * are private to the account that made them, and filescape never sends a
 * file anywhere.
 */

import type { BrandSlug, BrandSpec } from './registry';
import { PLATFORM_DISCLAIMER } from './mirror/cloud';
import { MIRROR_ABOUT } from './mirror/about';
import { PLATFORM_DOWNLOADS } from './mirror/downloadGuide';

export interface GuideTip {
    /** Short lead-in, rendered bold. */
    title: string;
    body: string;
}

export interface GuideLink {
    title: string;
    href: string;
    meta: string;
}

/** The guide's tabs; a brand lists the ones it has, in order. */
export type GuideTab = 'viewing' | 'uploading' | 'about';

export interface GuideSection {
    /** Tab label. */
    label: string;
    /** Section heading. Never opens with the lower-case filescape wordmark. */
    title: string;
    /** Opening paragraph (or paragraphs). */
    intro: string | string[];
    /** The tips (Viewing) or steps (Uploading), rendered in order. */
    tips: GuideTip[];
    /** Optional closing paragraph (for Uploading: what happens to the data). */
    outro?: string;
    /** Optional links, after the outro (About: the engine and the partners). */
    links?: GuideLink[];
}

export interface GuideContent {
    /** Dialog heading. Never opens with the lower-case filescape wordmark. */
    title: string;
    viewing: GuideSection;
    uploading: GuideSection;
    /** Optional third tab: what the product is (Mirror folds its About here). */
    about?: GuideSection;
    /** Tab order; defaults to Viewing, Uploading (then About when present). */
    order?: GuideTab[];
    /**
     * Optional attribution line rendered above the footnote: `'tmdb'` draws the
     * TMDB sentence with the logo TMDB's terms ask for
     * (components/brand/mirror/TmdbAttribution.tsx).
     */
    attribution?: 'tmdb';
    /** Optional footnote (the Mirror non-affiliation line). */
    footnote?: string;
    closeLabel: string;
}

const EXPLORE: GuideTip = {
    title: 'Explore freely.',
    body:
        'Zoom and pan anywhere on the map. Cluster names appear at different scales as you ' +
        'move in and out.',
};

const TIMELINE: GuideTip = {
    title: 'Travel in time.',
    body: 'The timeline at the bottom replays how the dataset evolved, one window at a time.',
};

const COLOURS: GuideTip = {
    title: 'Change the colours.',
    body:
        'Choose what the colours mean from the legend, and switch off the categories you ' +
        'would rather not see.',
};

const NAVIGATE: GuideTip = {
    title: 'Navigate.',
    body:
        'Click a dataset to load it. The logo in the upper left takes you back to the list ' +
        'of all available datasets.',
};

const SEARCH: GuideTip = {
    title: 'Search by meaning.',
    body:
        'The search box at the top finds items by what they are about, not just the words ' +
        'they contain.',
};

export const GUIDE_REGISTRY: Record<BrandSlug, GuideContent> = {
    platform: {
        title: 'Welcome to Latent Lab',
        viewing: {
            label: 'Viewing',
            title: 'Viewing a map',
            intro:
                'Latent Lab takes a dataset and presents it as a clustered map with labels: ' +
                'items about similar things sit close together.',
            tips: [
                EXPLORE,
                {
                    title: 'Open a point.',
                    body:
                        'Click any point to read a summary, and follow the link straight to ' +
                        'the original item.',
                },
                TIMELINE,
                COLOURS,
                SEARCH,
                NAVIGATE,
            ],
        },
        uploading: {
            label: 'Uploading',
            title: 'Loading your own data',
            intro:
                'You can set up an account and map your own data. Latent Lab takes a ' +
                'spreadsheet, a folder of files, or a live source, and builds the map for you.',
            tips: [
                {
                    title: 'Sign in.',
                    body:
                        'Use the Login tile to create an account or sign in. Uploading needs an ' +
                        'account so the dataset has an owner.',
                },
                {
                    title: 'Choose a source.',
                    body:
                        'Click Upload and pick what you have: a CSV or Google Sheet, a folder ' +
                        'of documents and images, a live URL such as a git repository or a ' +
                        'Google Drive folder, or let the agent collect a dataset for you.',
                },
                {
                    title: 'Describe the columns.',
                    body:
                        'For a spreadsheet, say which column holds the text, and optionally a ' +
                        'title, a date, a link and an image. Everything else becomes metadata ' +
                        'you can colour and filter by.',
                },
                {
                    title: 'Wait for the build.',
                    body:
                        'The new tile shows progress while the items are embedded, clustered ' +
                        'and labelled. Click it when it is done to open the map.',
                },
            ],
            outro:
                'Datasets you upload stay private to your account. An administrator can ' +
                'publish one to the shared list everyone sees here.',
        },
        closeLabel: 'Close',
    },
    mirror: {
        title: 'Welcome to Algorithmic Mirror',
        // One guide for everything: the export instructions first (what a
        // new visitor needs), then the map, then what the project is — the
        // About sheet's story, so the header carries Guide alone.
        order: ['uploading', 'viewing', 'about'],
        uploading: {
            label: 'Downloading your data',
            title: 'Downloading your data',
            intro:
                'Every platform has to give you a copy of your own watch history. Request ' +
                'it, upload it here, and Algorithmic Mirror turns it into a map.',
            tips: PLATFORM_DOWNLOADS.map((d) => ({
                title: `${d.name} (${d.wait.toLowerCase()}).`,
                body: `${d.steps.join(' ')} Upload ${d.file}.`,
            })).concat([
                {
                    title: 'Upload.',
                    body:
                        'Sign in, choose Upload and drop the files. One platform is enough; ' +
                        'bring all three for the full picture.',
                },
                {
                    title: 'Wait for it.',
                    body:
                        'Building a mirror takes a while, up to an hour for a long history. ' +
                        'You can close the page: the mirror appears in Your mirrors when it ' +
                        'is ready, and we email you.',
                },
            ]),
            outro:
                'Your files build your mirror and nothing else. It is private to your ' +
                'account, and you can delete it, and the files, at any time.',
            links: [
                {
                    title: 'How to download your data',
                    href: '/#download',
                    meta: 'The same steps on the start page, with links to each service.',
                },
            ],
        },
        viewing: {
            label: 'Exploring your mirror',
            title: 'Exploring your mirror',
            intro:
                'Each dot is a video you watched. Videos about similar things sit close ' +
                'together, and each cluster is named.',
            tips: [
                {
                    title: 'Move around.',
                    body:
                        'Drag to pan, scroll or pinch to zoom, or use − / + and fit in the ' +
                        'corner. More cluster names appear as you zoom in.',
                },
                {
                    title: 'Open a cluster.',
                    body:
                        'Click a cluster name or any dot. The panel on the left shows how many ' +
                        'videos it holds, the platform split, when you watched them and the ' +
                        'clusters nearby.',
                },
                {
                    title: 'Colors are platforms.',
                    body:
                        'Pink is YouTube, green is TikTok, yellow is Netflix. The platform keys ' +
                        'hide one or bring it back.',
                },
                {
                    title: 'Travel in time.',
                    body:
                        'The timeline at the bottom replays your viewing. Drag its two ends to ' +
                        'pick a range, or press play.',
                },
                {
                    title: 'Ask.',
                    body: 'Type a topic in Ask to light up the clusters that match it.',
                },
                {
                    title: 'Settings.',
                    body:
                        'The ⚙ shows the top names or all of them, switches the dots to mono, ' +
                        'and opens the engine’s own tools.',
                },
                {
                    title: 'Navigate.',
                    body:
                        'The Algorithmic Mirror wordmark takes you back to the start page; ' +
                        'Your mirrors lists every mirror you have made.',
                },
            ],
        },
        about: {
            label: 'About',
            title: 'About Algorithmic Mirror',
            intro: [...MIRROR_ABOUT.what.paragraphs],
            tips: MIRROR_ABOUT.how.stages.map((st) => ({
                title: `${st.name}.`,
                body: st.body,
            })),
            links: MIRROR_ABOUT.links.map((l) => ({
                title: l.title,
                href: l.href,
                meta: l.meta,
            })),
        },
        attribution: 'tmdb',
        footnote: PLATFORM_DISCLAIMER,
        closeLabel: 'Close',
    },
    filescape: {
        title: 'Welcome to filescape',
        viewing: {
            label: 'Viewing',
            title: 'Viewing a landscape',
            intro:
                'A folder becomes a map. Each file is read in place and laid out as a ' +
                'clustered landscape with labels: documents about similar things sit close ' +
                'together.',
            tips: [
                EXPLORE,
                {
                    title: 'Open a file.',
                    body: 'Click any point to read a summary, and open the file itself from there.',
                },
                {
                    title: 'Travel in time.',
                    body:
                        'The timeline at the bottom walks through the folder by date, one ' +
                        'window at a time.',
                },
                {
                    title: 'Change the colours.',
                    body:
                        'Choose what the colours mean from the legend, and switch off the ' +
                        'groups you would rather not see.',
                },
                SEARCH,
                {
                    title: 'Navigate.',
                    body:
                        'Click a landscape to load it. The logo in the upper left takes you ' +
                        'back to the list of everything you have mapped.',
                },
            ],
        },
        uploading: {
            label: 'Uploading',
            title: 'Mapping a folder',
            intro:
                'Point filescape at any folder on your Mac and it indexes the files where ' +
                'they are.',
            tips: [
                {
                    title: 'Sign in.',
                    body: 'Use the Sign in tile to create a local account or sign in.',
                },
                {
                    title: 'Choose a folder.',
                    body:
                        'Click New landscape and pick a folder. Documents, spreadsheets, code and ' +
                        'images are all read; keep watching a folder to pick up new files as ' +
                        'they arrive.',
                },
                {
                    title: 'Wait for the build.',
                    body:
                        'The new tile shows progress while the files are read, embedded and ' +
                        'clustered. Click it when it is done to open the landscape.',
                },
            ],
            outro:
                'Files stay where they are and, with the default local models, nothing leaves ' +
                'your machine.',
        },
        closeLabel: 'Close',
    },
};

/** The guide for a brand (the active one, through `useBrand()`). */
export function getGuide(brand: Pick<BrandSpec, 'slug'>): GuideContent {
    return GUIDE_REGISTRY[brand.slug] ?? GUIDE_REGISTRY.platform;
}
