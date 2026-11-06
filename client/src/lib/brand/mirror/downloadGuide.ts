/**
 * How to download your data — the one source for the export steps the
 * Mirror landing (#download), the guide's "Downloading your data" tab and
 * the upload screen's help show, so the three never disagree.
 *
 * Checked against each service's flow in November 2026 (Google Takeout,
 * TikTok, Netflix, Amazon, Spotify, Letterboxd, Apple Health, Meta,
 * Google My Ad Center, LinkedIn, Claude), from the services' help pages
 * where they exist and from export guides where they do not. Menu labels
 * move; when one changes, change it here.
 * The file names are the ones the server's parsers read
 * (app_server/main.py parse_youtube_* / parse_tiktok_* / parse_netflix_*).
 */
import type { PlatformKey } from './cloud';

export interface DownloadLink {
    label: string;
    /** Omitted where there is no page to open (an app on the phone). */
    href?: string;
}

export interface PlatformDownload {
    key: PlatformKey;
    name: string;
    /** How long the service takes to prepare the file. */
    wait: string;
    /** Where to start. */
    start: DownloadLink;
    steps: string[];
    /** The file to upload, and where it sits in the archive. */
    file: string;
    where: string;
    /** A second file the mirror also reads. */
    alt?: string;
    note?: string;
}

/**
 * Another export worth requesting, which the mirror does not read (yet):
 * a trace you left (orders, listening, health) or what a platform wrote
 * about you (its ad profile).
 */
export interface OtherDownload {
    name: string;
    group: 'traces' | 'profiles';
    /** The card's dot (traces) or ring (inferences). */
    color: string;
    wait: string;
    start: DownloadLink;
    steps: string[];
    /** The file (or page) worth keeping. */
    file: string;
    note: string;
}

export const DOWNLOAD_CHECKED = 'November 2026';

export const PLATFORM_DOWNLOADS: PlatformDownload[] = [
    {
        key: 'youtube',
        name: 'YouTube',
        wait: 'A few hours to 2 days',
        start: { label: 'takeout.google.com', href: 'https://takeout.google.com/' },
        steps: [
            'Open Google Takeout on a computer, signed in to the Google account you watch YouTube with.',
            'Click Deselect all, then scroll down and tick YouTube and YouTube Music.',
            'Click All YouTube data included, choose Deselect all, tick only history and click OK.',
            'Click Multiple formats, set History to JSON and click OK.',
            'Click Next step, keep Export once and .zip, and click Create export.',
            'When Google emails you, download the .zip and unzip it.',
        ],
        file: 'watch-history.json',
        where: 'Takeout › YouTube and YouTube Music › history',
        alt: 'watch-history.html, if you kept the HTML format',
        note: 'Only what YouTube kept: if your watch history was paused, those videos are not in the file.',
    },
    {
        key: 'tiktok',
        name: 'TikTok',
        wait: 'Usually 1 to 4 days',
        start: {
            label: 'tiktok.com/setting/download-your-data',
            href: 'https://www.tiktok.com/setting/download-your-data',
        },
        steps: [
            'In the TikTok app, open Profile, then the ☰ menu → Settings and privacy → Account → Download your data. On a computer, use the link above.',
            'Choose JSON as the file format and request your data.',
            'The request shows as pending on the Download data tab. TikTok tells you when it is ready.',
            'Download it from the Download data tab within a few days, before the link expires, and unzip it.',
        ],
        file: 'user_data_tiktok.json',
        where: 'the unzipped folder (older exports call it user_data.json)',
        alt: 'Watch History.txt, from the TXT format',
    },
    {
        key: 'netflix',
        name: 'Netflix',
        wait: 'Instant',
        start: { label: 'netflix.com/viewingactivity', href: 'https://www.netflix.com/viewingactivity' },
        steps: [
            'Sign in at netflix.com on a computer; the app cannot download it.',
            'Open Account → Profiles, choose your profile and open Viewing activity, or use the link above.',
            'Scroll to the bottom and click Download all.',
        ],
        file: 'NetflixViewingHistory.csv',
        where: 'your Downloads folder, one profile at a time',
        alt: 'ViewingActivity.csv, from the full personal-information request (it can take up to 30 days)',
    },
];

export const OTHER_DOWNLOAD_GROUPS: Record<OtherDownload['group'], string> = {
    traces: 'Your Traces',
    profiles: 'Your Inferences',
};

export const OTHER_DOWNLOADS: OtherDownload[] = [
    {
        name: 'Amazon',
        color: '#FF8C42',
        group: 'traces',
        wait: 'Usually a few days; up to a month',
        start: {
            label: 'Request your data',
            href: 'https://www.amazon.com/hz/privacy-central/data-requests/preview.html',
        },
        steps: [
            'Sign in on a computer and open Account → Data and privacy → Request your data.',
            'Choose Your Orders, or Request all your data to also get the products you viewed and searched for.',
            'Submit, then click Confirm data request in the email Amazon sends; nothing starts until you do.',
            'When the "Your data is ready" email arrives, download the .zip and unzip it.',
        ],
        file: 'Order History.csv (older exports: Retail.OrderHistory.1.csv)',
        note: 'Each Amazon site is a separate account: amazon.co.jp and amazon.co.uk need their own request.',
    },
    {
        name: 'Chrome history and searches',
        color: '#4C9DFF',
        group: 'traces',
        wait: 'A few hours to 2 days',
        start: { label: 'takeout.google.com', href: 'https://takeout.google.com/' },
        steps: [
            'Open Google Takeout, click Deselect all and tick Chrome (browser history must be syncing to your Google account).',
            'For your searches, also tick My Activity and keep only Search under its options.',
            'Click Next step, then Create export, and download the .zip when Google emails you.',
        ],
        file: 'Chrome › History.json (every page you visited, searches included)',
        note: 'Location history is no longer in Takeout: Google Maps keeps Timeline on your phone.',
    },
    {
        name: 'Spotify',
        color: '#C6F05A',
        group: 'traces',
        wait: 'Account data about 5 days; extended history up to 30',
        start: { label: 'spotify.com/account/privacy', href: 'https://www.spotify.com/account/privacy/' },
        steps: [
            'Open your account privacy page and scroll to Download your data.',
            'Tick Account data (the last year) and, for every play since you joined, Extended streaming history. Request each.',
            'Confirm each request from the email Spotify sends, then download from the next email.',
        ],
        file: 'StreamingHistory_music_*.json (extended: Streaming_History_Audio_*.json)',
        note: 'The plays carry the minute you listened, so they show when you sleep as well as what you like.',
    },
    {
        name: 'Letterboxd',
        color: '#33D1C4',
        group: 'traces',
        wait: 'Instant',
        start: { label: 'letterboxd.com/data/export', href: 'https://letterboxd.com/data/export/' },
        steps: [
            'Sign in on the website and open Settings → Data → Export your data.',
            'A .zip downloads straight away; unzip it.',
        ],
        file: 'diary.csv, ratings.csv, reviews.csv, watched.csv',
        note: 'Dates, ratings and your own reviews: taste in your words, next to what Netflix saw you watch.',
    },
    {
        name: 'Apple Health',
        color: '#F5A3FF',
        group: 'traces',
        wait: 'A few minutes, on the phone',
        start: { label: 'the Health app on your iPhone' },
        steps: [
            'Open the Health app and tap your profile picture.',
            'Tap Export All Health Data, then Export. Keep the app open and the phone unlocked until it finishes.',
            'Save export.zip to Files or AirDrop it to your computer, then unzip it.',
        ],
        file: 'apple_health_export › export.xml',
        note: 'Health data is among the most sensitive there is. It is all or nothing: you cannot pick categories.',
    },
    {
        name: 'Claude',
        color: '#D97757',
        group: 'traces',
        wait: 'Minutes; the link lasts 24 hours',
        start: { label: 'claude.ai/settings', href: 'https://claude.ai/settings' },
        steps: [
            'On claude.ai or Claude Desktop (not the phone app), click your initials and open Settings.',
            'Open Privacy and click Export data, then download the file from the email within 24 hours.',
        ],
        file: 'conversations.json',
        note: 'Your conversations. What Claude remembers about you is separate: see Claude memory.',
    },
    {
        name: 'Instagram and Facebook',
        color: '#A98BFF',
        group: 'profiles',
        wait: 'Usually hours; up to a few days',
        start: { label: 'accountscenter.instagram.com', href: 'https://accountscenter.instagram.com/' },
        steps: [
            'In Instagram, open Settings → Accounts Center → Your information and permissions → Export your information.',
            'Choose your Instagram account, Some of your information, and tick Ads information.',
            'Set the date range to All time and the format to JSON, then create the export.',
            'Download it from the same page when Meta tells you it is ready.',
        ],
        file: 'ads_information › advertisers_using_your_activity_or_information.json',
        note: 'Who uploaded a list with you on it. Accounts Center → Ad preferences shows the categories Meta uses to reach you.',
    },
    {
        name: 'Google My Ad Center',
        color: '#4C9DFF',
        group: 'profiles',
        wait: 'Instant, a page to read',
        start: { label: 'myadcenter.google.com', href: 'https://myadcenter.google.com/' },
        steps: [
            'Open My Ad Center signed in to your Google account.',
            'Open the section that lists your profile information: the age, gender, relationship, income, education and industry Google uses for ads.',
            'There is no download: take a screenshot or copy the page.',
        ],
        file: 'the page itself',
        note: 'Google’s guess, which you can turn off. Compare it with what the others think.',
    },
    {
        name: 'LinkedIn',
        color: '#5EE0FF',
        group: 'profiles',
        wait: 'Usually within a day; up to 72 hours',
        start: {
            label: 'LinkedIn help: download your data',
            href: 'https://www.linkedin.com/help/linkedin/answer/50191',
        },
        steps: [
            'Open Me → Settings & Privacy → Data privacy → Get a copy of your data.',
            'Choose the larger data archive and request it.',
            'Download the .zip from the email LinkedIn sends.',
        ],
        file: 'Ad_Targeting.csv',
        note: 'How LinkedIn sorts you for advertisers: age, degree, seniority, skills.',
    },
    {
        name: 'Claude memory',
        color: '#D97757',
        group: 'profiles',
        wait: 'Instant',
        start: { label: 'claude.ai/settings', href: 'https://claude.ai/settings' },
        steps: [
            'Open Settings and find your memory (under Capabilities, or its own Memory page).',
            'Open View and edit your memory and copy it, or ask Claude to write out its memory of you word for word.',
        ],
        file: 'the memory text',
        note: 'What an assistant chose to remember about you, in its own words.',
    },
];

export const DOWNLOAD_TIPS: string[] = [
    'You only need one platform to build a mirror; all three give the fullest picture.',
    'Request all three at once: the slowest decides when you can start.',
    'Exports hold more than your watch history. Algorithmic Mirror reads only the file named for each platform.',
];
