/**
 * How to download your data — the one source for the export steps the
 * Mirror landing (#download), the guide's "Downloading your data" tab and
 * the upload screen's help show, so the three never disagree.
 *
 * Checked against each service's flow in November 2026 (Google Takeout,
 * TikTok "Download your data", Netflix "Viewing activity", Claude
 * Settings → Privacy). Menu labels move; when one changes, change it here.
 * The file names are the ones the server's parsers read
 * (app_server/main.py parse_youtube_* / parse_tiktok_* / parse_netflix_*).
 */
import type { PlatformKey } from './cloud';

export interface DownloadLink {
    label: string;
    href: string;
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

/** Another export worth requesting, which the mirror does not read (yet). */
export interface OtherDownload {
    name: string;
    wait: string;
    start: DownloadLink;
    steps: string[];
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

export const OTHER_DOWNLOADS: OtherDownload[] = [
    {
        name: 'Claude',
        wait: 'Minutes; the link lasts 24 hours',
        start: { label: 'claude.ai/settings', href: 'https://claude.ai/settings' },
        steps: [
            'On claude.ai or Claude Desktop (not the phone app), click your initials and open Settings.',
            'Open Privacy and click Export data.',
            'Download the file from the email within 24 hours; after that, request a new one.',
        ],
        note: 'Your conversations, as JSON. Algorithmic Mirror does not read this file yet.',
    },
];

export const DOWNLOAD_TIPS: string[] = [
    'You only need one platform to build a mirror; all three give the fullest picture.',
    'Request all three at once: the slowest decides when you can start.',
    'Exports hold more than your watch history. Algorithmic Mirror reads only the file named for each platform.',
];
