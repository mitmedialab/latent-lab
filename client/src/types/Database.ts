import { AutoplayScale } from './AutoplayScale';

export enum DatabaseType {
    MediaLab,
    Patent,
    Social,
    CompBio,
}

export default interface Database {
    name: string;
    type: DatabaseType;
    slug: string;
    dataRoute: string;
    topicRoute: string;
    linkRoute: string;
    searchRoute: string;
    summaryRoute: string;
    autoplayScale: AutoplayScale;
}
