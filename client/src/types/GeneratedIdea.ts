import Project from './Data';

export default interface GeneratedIdea {
    considerationDict: Map<string, string>; // maps `title` to `consideration`
    description: string;
    projectInfluences: Array<Project>;
    title: string;
    x: string;
    y: string;
    prompt: string;
    heroImageUrl: string;
}
