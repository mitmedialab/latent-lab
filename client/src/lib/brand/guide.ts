/**
 * The homescreen guide (ADR-074 brands) — the copy behind the "Guide"
 * button on the left of `/app`, per deployment.
 *
 * Data only: every string the GuideModal renders lives here so a fork or a
 * brand edits one file. The three products describe the same engine
 * (clustered map, labels at every scale, click-through, timeline, colours)
 * in their own words — Algorithmic Mirror talks about videos and
 * platforms, filescape about files on your Mac — and each one's "your own
 * data" note states what that deployment actually does with an upload:
 * since ADR-077 nothing a user uploads is public unless an administrator
 * publishes it, Mirror maps are private to the account that made them,
 * and filescape never sends a file anywhere.
 *
 * The demo recording is a static asset per brand under
 * `client/public/brand/<slug>/` (`demo.webm` + `demo-poster.jpg`),
 * produced by `client/perf/record-demo.mjs` from the perf harness; the
 * modal falls back to a placeholder when a deployment ships without it.
 */

import type { BrandSlug, BrandSpec } from './registry';
import { PLATFORM_DISCLAIMER } from './mirror/cloud';

export interface GuideTip {
    /** Short lead-in, rendered bold. */
    title: string;
    body: string;
}

export interface GuideDemo {
    /** Public path of the recording (served from `client/public`). */
    src: string;
    /** Still frame shown before playback. */
    poster: string;
    /** One line under the player. */
    caption: string;
    /** Shown in place of the player when the recording is missing. */
    unavailable: string;
}

export interface GuideContent {
    /** Dialog heading. Never opens with the lower-case filescape wordmark. */
    title: string;
    /** Opening paragraph: what the product does with a dataset. */
    intro: string;
    tips: GuideTip[];
    /** How to bring your own data, and what happens to it. */
    ownData: string;
    /** Optional footnote (the Mirror non-affiliation line). */
    footnote?: string;
    demo: GuideDemo;
    closeLabel: string;
}

const demoFor = (slug: BrandSlug, caption: string): GuideDemo => ({
    src: `/brand/${slug}/demo.webm`,
    poster: `/brand/${slug}/demo-poster.jpg`,
    caption,
    unavailable: 'The demo recording is not available on this deployment yet.',
});

const NAVIGATE: GuideTip = {
    title: 'Navigate.',
    body:
        'Click a dataset to load it. The logo in the upper left takes you back to the list ' +
        'of all available datasets.',
};

export const GUIDE_REGISTRY: Record<BrandSlug, GuideContent> = {
    platform: {
        title: 'Welcome to Latent Lab',
        intro:
            'Latent Lab takes a dataset and presents it as a clustered map with labels: items ' +
            'about similar things sit close together.',
        tips: [
            {
                title: 'Explore freely.',
                body:
                    'Zoom and pan anywhere on the map. Cluster names appear at different scales ' +
                    'as you move in and out.',
            },
            {
                title: 'Open a point.',
                body:
                    'Click any point to read a summary, and follow the link straight to the ' +
                    'original item.',
            },
            {
                title: 'Travel in time.',
                body:
                    'The timeline at the bottom replays how the dataset evolved, one window at a ' +
                    'time.',
            },
            {
                title: 'Change the colours.',
                body:
                    'Choose what the colours mean from the legend, and switch off the categories ' +
                    'you would rather not see.',
            },
            NAVIGATE,
            {
                title: 'Watch the demo.',
                body: 'The demo recording walks through all of this in under a minute; watch it for some hints.',
            },
        ],
        ownData:
            'You can also set up an account and load your own data. Datasets you upload stay ' +
            'private to your account; an administrator can publish one to the shared list ' +
            'everyone sees here.',
        demo: demoFor('platform', 'A dataset in Latent Lab: zooming, labels, a point, the timeline.'),
        closeLabel: 'Close',
    },
    mirror: {
        title: 'Welcome to Algorithmic Mirror',
        intro:
            'Algorithmic Mirror takes your watch history and lays it out as a map of clustered ' +
            'videos with labels: what you watched about similar things sits close together.',
        tips: [
            {
                title: 'Explore freely.',
                body:
                    'Zoom and pan anywhere on the map. Cluster names appear at different scales ' +
                    'as you move in and out.',
            },
            {
                title: 'Open a video.',
                body:
                    'Click any dot to read a summary of the video, and follow the link to it on ' +
                    'its platform.',
            },
            {
                title: 'Travel in time.',
                body:
                    'The timeline at the bottom replays your viewing as it happened, one window ' +
                    'at a time.',
            },
            {
                title: 'Change the colours.',
                body:
                    'Dots are coloured by platform to begin with. The legend lets you colour by ' +
                    'something else, and switch off what you would rather not see.',
            },
            NAVIGATE,
            {
                title: 'Watch the demo.',
                body: 'The demo recording walks through all of this in under a minute; watch it for some hints.',
            },
        ],
        ownData:
            'Sign in to upload your own history export from YouTube, TikTok or Netflix and see ' +
            'your reflection. The map it makes is private to your account.',
        footnote: PLATFORM_DISCLAIMER,
        demo: demoFor('mirror', 'A watch history in Algorithmic Mirror: zooming, labels, a video, the timeline.'),
        closeLabel: 'Close',
    },
    filescape: {
        title: 'Welcome to filescape',
        intro:
            'A folder becomes a map. Each file is read in place and laid out as a clustered ' +
            'landscape with labels: documents about similar things sit close together.',
        tips: [
            {
                title: 'Explore freely.',
                body:
                    'Zoom and pan anywhere on the map. Cluster names appear at different scales ' +
                    'as you move in and out.',
            },
            {
                title: 'Open a file.',
                body: 'Click any point to read a summary, and open the file itself from there.',
            },
            {
                title: 'Travel in time.',
                body:
                    'The timeline at the bottom walks through the folder by date, one window at ' +
                    'a time.',
            },
            {
                title: 'Change the colours.',
                body:
                    'Choose what the colours mean from the legend, and switch off the groups you ' +
                    'would rather not see.',
            },
            {
                title: 'Navigate.',
                body:
                    'Click a landscape to load it. The logo in the upper left takes you back to ' +
                    'the list of everything you have mapped.',
            },
            {
                title: 'Watch the demo.',
                body: 'The demo recording walks through all of this in under a minute; watch it for some hints.',
            },
        ],
        ownData:
            'Sign in, then click Upload to point filescape at a folder on your Mac. Files stay ' +
            'where they are and, with the default local models, nothing leaves your machine.',
        demo: demoFor('filescape', 'A folder in filescape: zooming, labels, a file, the timeline.'),
        closeLabel: 'Close',
    },
};

/** The guide for a brand (the active one, through `useBrand()`). */
export function getGuide(brand: Pick<BrandSpec, 'slug'>): GuideContent {
    return GUIDE_REGISTRY[brand.slug] ?? GUIDE_REGISTRY.platform;
}
