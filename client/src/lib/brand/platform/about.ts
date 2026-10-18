/**
 * The platform's "about" sheet (InfoModal), expanded from the landing's
 * copy so the two never drift: the hero lead, the About paragraphs, the
 * three investigations, the publications and the learn-more links all come
 * from `landing.ts`. Only the research and engine paragraphs below are
 * written here. Data only — a fork edits this file.
 */
import {
    ABOUT,
    HERO,
    INVESTIGATIONS,
    LEARN,
    ORG,
    PROJECT_PAGE,
    PUBLICATIONS,
} from './landing';

export const ABOUT_STORY = {
    eyebrow: ORG.eyebrow,
    heading: ABOUT.heading,
    lead: HERO.lead,
    paragraphs: ABOUT.paragraphs,
    research: {
        heading: 'The research',
        paragraphs: [
            'Latent Lab began as a master’s thesis in the Viral Communications group and ' +
                'continues there as doctoral research into how people can see, steer and build ' +
                'on the latent space of large language models: the geometry in which a model ' +
                'holds what it knows. A chat answers one question at a time. A map shows the ' +
                'whole space at once, and with it the negative space: the regions no document ' +
                'yet occupies.',
            'The work runs as three investigations on one instrument. Overlay several ' +
                'collections into a single landscape and reconcile them. Watch a body of ' +
                'knowledge move over time. Find the white space between what exists and ask ' +
                'what belongs there. Algorithmic Mirror, a companion study built on the same ' +
                'engine, turns the instrument on a person’s own media diet.',
        ],
    },
    investigations: INVESTIGATIONS,
    engine: {
        heading: 'The engine',
        paragraphs: [
            'Every item is embedded, laid out in two dimensions, clustered and labelled by a ' +
                'language model, so a map carries its topics, a timeline and a semantic search ' +
                'from the first load. Collections come from spreadsheets, folders, live ' +
                'repositories and drives, push streams and agent-planned web collection; ' +
                'the same API and MCP tools let an agent build and read maps directly.',
        ],
    },
    publications: PUBLICATIONS,
    learn: LEARN,
    projectPage: PROJECT_PAGE,
} as const;
