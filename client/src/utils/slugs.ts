import { format } from 'date-fns';

const adjectives = [
    'swift',
    'bright',
    'cosmic',
    'deep',
    'eager',
    'fresh',
    'gentle',
    'happy',
    'icy',
    'jolly',
    'kind',
    'lucky',
    'mighty',
    'neat',
    'orange',
    'proud',
    'quiet',
    'rapid',
    'smart',
    'tall',
    'unique',
    'vivid',
    'warm',
    'yellow',
    'zesty',
];

const nouns = [
    'apple',
    'bird',
    'cloud',
    'deer',
    'eagle',
    'fish',
    'goat',
    'hawk',
    'iris',
    'jazz',
    'koala',
    'lion',
    'moon',
    'nest',
    'ocean',
    'panda',
    'quail',
    'river',
    'star',
    'tiger',
    'umbrella',
    'valley',
    'wave',
    'xenon',
    'zebra',
];

const getRandomElement = (array: string[]): string => {
    return array[Math.floor(Math.random() * array.length)];
};

export const generateRandomSlug = (): string => {
    const now = new Date();
    // Format date as YYYYMMDD
    const dateStr = format(now, 'yyyyMMdd');

    // Keep a short timestamp for uniqueness within the same day
    const shortTimestamp = Date.now().toString(36).slice(-4);

    return `${dateStr}-${getRandomElement(adjectives)}-${getRandomElement(nouns)}-${shortTimestamp}`;
};
