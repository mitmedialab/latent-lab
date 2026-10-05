export default interface Polygondata {
    id: string,
    path: Array<[number, number]>,
    color: Uint8Array;
    dataset_id: number;
    group: string;
    date: string;
    title: string;
    cluster?: number; // Majority vote of cluster for this sister group
    clusters?: number[]; // Individual cluster values for each point in path
}