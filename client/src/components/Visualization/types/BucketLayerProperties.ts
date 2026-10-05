import { BucketLabelSides } from '../utils/buckets';

export interface BucketsLayerProperties {
    color: Uint8Array;
    index: number;
    label: string;
    bucketBounds: {
        xMin: number;
        xMax: number;
        yMin: number;
        yMax: number;
    };
    labelPosition?: [number, number];
    bucketLabelSide?: BucketLabelSides;
    numOfBucketProjects?: number;
    removeIconPosition?: number[];
    addIconPosition?: number[];
}
