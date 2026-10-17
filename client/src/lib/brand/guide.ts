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

export interface GuideTip {
    /** Short lead-in, rendered bold. */
    title: string;
    body: string;
}

export interface GuideSection {
    /** Tab label. */
    label: string;
    /** Section heading. Never opens with the lower-case filescape wordmark. */
    title: string;
    /** Opening paragraph. */
    intro: string;
    /** The tips (Viewing) or steps (Uploading), rendered in order. */
    tips: GuideTip[];
    /** Optional closing paragraph (for Uploading: what happens to the data). */
    outro?: string;
}

export interface GuideContent {
    /** Dialog heading. Never opens with the lower-case filescape wordmark. */
    title: string;
    viewing: GuideSection;
    uploading: GuideSection;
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
        viewing: {
            label: 'Viewing',
            title: 'Viewing your map',
            intro:
                'Algorithmic Mirror takes your watch history and lays it out as a map of ' +
                'clustered videos with labels: what you watched about similar things sits ' +
                'close together.',
            tips: [
                EXPLORE,
                {
                    title: 'Open a video.',
                    body:
                        'Click any dot to read a summary of the video, and follow the link to ' +
                        'it on its platform.',
                },
                {
                    title: 'Travel in time.',
                    body:
                        'The timeline at the bottom replays your viewing as it happened, one ' +
                        'window at a time.',
                },
                {
                    title: 'Change the colours.',
                    body:
                        'Dots are coloured by platform to begin with. The legend lets you ' +
                        'colour by something else, and switch off what you would rather not see.',
                },
                SEARCH,
                NAVIGATE,
            ],
        },
        uploading: {
            label: 'Uploading',
            title: 'Mapping your own history',
            intro:
                'Every platform has to give you a copy of your own watch history. Request it, ' +
                'and Algorithmic Mirror turns it into a map.',
            tips: [
                {
                    title: 'Request your export.',
                    body:
                        'YouTube: Google Takeout, YouTube and YouTube Music, watch history. ' +
                        'TikTok: Settings, Account, Download your data. Netflix: Account, ' +
                        'Profile, Viewing activity, Download all.',
                },
                {
                    title: 'Sign in and upload.',
                    body:
                        'Create an account or sign in, click Upload, and drop one file per ' +
                        'platform. You can bring one platform or all three.',
                },
                {
                    title: 'Explore the map.',
                    body:
                        'The build fetches titles, sorts the videos into clusters and names ' +
                        'them. The tile shows progress; open it when it is done.',
                },
            ],
            outro: 'The map it makes is private to your account.',
        },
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
                    body: 'Use the Login tile to create a local account or sign in.',
                },
                {
                    title: 'Choose a folder.',
                    body:
                        'Click Upload and pick a folder. Documents, spreadsheets, code and ' +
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
