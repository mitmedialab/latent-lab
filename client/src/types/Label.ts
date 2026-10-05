export default interface Labels {
    features: Feature[];
    name: string;
    type: string;
}

export interface Feature {
    geometry: Geometry;
    properties: Properties;
}

interface Geometry {
    type: string;
    coordinates: number[];
}

interface Properties {
    all_titles: string[];
    topic: string;
}
